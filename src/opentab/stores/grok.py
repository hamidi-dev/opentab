"""Grok Build (xAI's coding CLI) session reader."""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import math
import os

from opentab.accounting.models import Workflow
from opentab.accounting.tiers import attach_node_pricing, attach_pricing
from opentab.demo import demo_config, scramble_node, scramble_workflow
from opentab.presentation.formatting import (
    _clean_prompt,
    iso_to_epoch,
    iso_to_local,
    worked_seconds,
)
from opentab.util import (
    LazyStatusRoot,
    git_root,
    read_files_parallel,
    safe_int,
    tool_rows_from_turns,
)

# `grok usage` documents costUsdTicks as 10^10 ticks per USD.
TICKS_PER_USD = 1e10
UPDATES = "updates.jsonl"
USAGE = "usage.json"
SUMMARY = "summary.json"
UNKNOWN_MODEL = "unknown (not recorded)"


def default_grok_dir() -> str:
    # Grok resolves everything under $GROK_HOME, defaulting to ~/.grok.
    env = (os.environ.get("GROK_HOME") or "").strip()
    return env or os.path.expanduser("~/.grok")


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _ms_to_iso(ms) -> str:
    # The ACP log stamps records in epoch ms/us; turn rows carry ISO strings like the
    # other JSON backends so iso_to_local/iso_to_epoch stay the only time parsers.
    try:
        value = float(ms)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(value) or value <= 0:
        return ""
    try:
        dt = datetime.datetime.fromtimestamp(value / 1000.0, tz=datetime.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    return dt.isoformat().replace("+00:00", "Z")


def _us_to_ms(us) -> float:
    if isinstance(us, bool) or not isinstance(us, (int, float)):
        return 0.0
    return us / 1000.0


def _tokens(usage: dict) -> tuple[int, int, int, int]:
    """(uncached input, output, cache read, cache write) for one usage bucket.

    Grok's ``inputTokens`` INCLUDES ``cachedReadTokens`` and ``outputTokens`` includes
    ``reasoningTokens``: ``totalTokens == inputTokens + outputTokens`` on every recorded
    turn, and ``grok -p --output-format json`` reports ``input_tokens`` as exactly the
    difference. ``cacheCreationTokens`` has only ever been 0; it is treated as another
    subset of input, capped so the categories never exceed the recorded budget.
    """
    prompt = safe_int(usage.get("inputTokens"))
    read = min(safe_int(usage.get("cachedReadTokens")), prompt)
    write = min(safe_int(usage.get("cacheCreationTokens")), prompt - read)
    return prompt - read - write, safe_int(usage.get("outputTokens")), read, write


def _cost(usage: dict) -> float:
    ticks = usage.get("costUsdTicks")
    if isinstance(ticks, bool) or not isinstance(ticks, (int, float)):
        return 0.0
    value = float(ticks) / TICKS_PER_USD
    return value if math.isfinite(value) and value > 0 else 0.0


def _model_buckets(usage: dict, fallback_model: str) -> list[tuple[str, dict]]:
    # modelUsage splits a turn by model and carries each model's own cost. A turn without
    # it (or with an unreadable one) is one bucket under the session's recorded model.
    per_model = usage.get("modelUsage")
    out = []
    if isinstance(per_model, dict):
        for name, bucket in per_model.items():
            if isinstance(name, str) and name and isinstance(bucket, dict):
                out.append((name, bucket))
    return out or [(fallback_model or UNKNOWN_MODEL, usage)]


class GrokStore:
    """Read Grok Build's per-session directories under ``$GROK_HOME/sessions``.

    Each ``sessions/<url-encoded cwd>/<session id>/`` holds ``summary.json`` (title,
    cwd, fork parent), ``updates.jsonl`` (the ACP log: prompts, tool calls and one
    ``turn_completed`` per turn with per-model usage and dollars) and ``usage.json``
    (the same turns as ``grok usage`` prints them). A subagent is an ordinary session
    directory; only its parent's ``subagents/<child id>/meta.json`` names the link.
    A fork copies its parent's turns, so inherited turns are dropped by prompt id.
    """

    combined = False
    source_name = "Grok"
    records_cost = True
    records_reasoning = False

    def __init__(self, root_dir: str, args: argparse.Namespace):
        self.root_dir = root_dir
        self.args = args
        self.demo, self.demo_scale, self.demo_cats = demo_config(args)
        self._sessions: dict[str, dict] | None = None
        self._git_root_cache: dict[str, str] = {}

    # ---- discovery -----------------------------------------------------------

    def _sessions_root(self) -> str:
        return os.path.join(self.root_dir, "sessions")

    def _session_dirs(self) -> list[str]:
        pattern = os.path.join(glob.escape(self._sessions_root()), "*", "*", SUMMARY)
        return sorted(os.path.dirname(p) for p in glob.glob(pattern))

    def has_sessions(self) -> bool:
        pattern = os.path.join(glob.escape(self._sessions_root()), "*", "*", SUMMARY)
        return next(glob.iglob(pattern), None) is not None

    def _dir_of(self, session_id: str) -> str | None:
        if not session_id or "/" in session_id or "\\" in session_id or session_id in (".", ".."):
            return None
        pattern = os.path.join(
            glob.escape(self._sessions_root()), "*", glob.escape(session_id), SUMMARY
        )
        hits = sorted(glob.glob(pattern))
        return os.path.dirname(hits[0]) if hits else None

    def cache_inputs(self) -> list[str]:
        out: list[str] = []
        for d in self._session_dirs():
            out.extend(os.path.join(d, name) for name in (SUMMARY, UPDATES, USAGE))
            out.extend(
                sorted(glob.glob(os.path.join(glob.escape(d), "subagents", "*", "meta.json")))
            )
        return out

    def _git_root(self, cwd: str) -> str:
        if cwd not in self._git_root_cache:
            self._git_root_cache[cwd] = git_root(cwd)
        return self._git_root_cache[cwd]

    @staticmethod
    def _summary_id(summary, fallback: str) -> str:
        info = summary.get("info") if isinstance(summary, dict) else None
        sid = info.get("id") if isinstance(info, dict) else None
        return sid if isinstance(sid, str) and sid else fallback

    def _index(self) -> tuple[dict[str, str], dict[str, str], dict[str, dict]]:
        """`({sid: dir}, {child sid: parent sid}, {child sid: meta})` from small files only.

        The subagent link exists only on the parent side: a child's summary names no
        parent. A meta.json that names a different parent than the directory it sits in
        is not trusted, so a copied directory cannot adopt another tree's child.
        """
        dirs: dict[str, str] = {}
        for d in self._session_dirs():
            dirs.setdefault(os.path.basename(d), d)
        parents: dict[str, str] = {}
        metas: dict[str, dict] = {}
        for sid, d in dirs.items():
            for meta_path in sorted(
                glob.glob(os.path.join(glob.escape(d), "subagents", "*", "meta.json"))
            ):
                meta = _read_json(meta_path)
                if not isinstance(meta, dict):
                    continue
                child = meta.get("child_session_id") or os.path.basename(os.path.dirname(meta_path))
                parent = meta.get("parent_session_id") or sid
                if not isinstance(child, str) or parent != sid or child == sid:
                    continue
                parents.setdefault(child, sid)
                metas.setdefault(child, meta)
        return dirs, parents, metas

    @staticmethod
    def _walk_to_root(sid: str, parents: dict[str, str], dirs: dict[str, str]) -> str:
        # Stop at the last ancestor that still has a directory, and refuse a cycle, so a
        # status lookup prices the same root the browser lists.
        seen = {sid}
        while sid in parents:
            nxt = parents[sid]
            if nxt in seen or nxt not in dirs:
                break
            sid = nxt
            seen.add(sid)
        return sid

    # ---- status one-shot -----------------------------------------------------

    @staticmethod
    def _last_active(d: str) -> int | None:
        best = None
        for name in (UPDATES, USAGE, SUMMARY):
            try:
                ms = int(os.stat(os.path.join(d, name)).st_mtime * 1000)
            except OSError:
                continue
            best = ms if best is None or ms > best else best
        return best

    def _head_cwd(self, d: str) -> str:
        summary = _read_json(os.path.join(d, SUMMARY))
        info = summary.get("info") if isinstance(summary, dict) else None
        cwd = info.get("cwd") if isinstance(info, dict) else None
        return self._git_root(cwd) if isinstance(cwd, str) and cwd else "(unknown)"

    def recent_roots(self) -> list[dict]:
        dirs, parents, _metas = self._index()
        newest: dict[str, tuple[int, str]] = {}
        for sid, d in dirs.items():
            last = self._last_active(d)
            if last is None:
                continue
            root = self._walk_to_root(sid, parents, dirs)
            prev = newest.get(root)
            if prev is None or last > prev[0]:
                newest[root] = (last, dirs[root])
        rows = [
            LazyStatusRoot(
                {"id": sid, "last_active": last},
                {"directory": lambda p=d: self._head_cwd(p)},
            )
            for sid, (last, d) in newest.items()
        ]
        rows.sort(key=lambda r: r["last_active"], reverse=True)
        return rows

    def root_of(self, session_id: str) -> str | None:
        if self._dir_of(session_id) is None:
            return None
        dirs, parents, _metas = self._index()
        return self._walk_to_root(session_id, parents, dirs)

    def status_nodes(self, workflow_id: str) -> list[dict]:
        if self._sessions is not None and workflow_id in self._sessions:
            return self.workflow_nodes(workflow_id)
        dirs, parents, metas = self._index()
        if workflow_id not in dirs:
            return []
        children: dict[str, list[str]] = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)
        wanted, queue = {workflow_id}, [workflow_id]
        while queue:
            for child in children.get(queue.pop(), []):
                if child in dirs and child not in wanted:
                    wanted.add(child)
                    queue.append(child)
        sessions = self._parse_dirs({sid: dirs[sid] for sid in wanted}, dirs, parents, metas)
        return self._tree_nodes(sessions, workflow_id)

    # ---- parsing -------------------------------------------------------------

    def _parse(self) -> dict[str, dict]:
        if self._sessions is None:
            dirs, parents, metas = self._index()
            self._sessions = self._parse_dirs(dirs, dirs, parents, metas)
        return self._sessions

    def _parse_dirs(
        self,
        selected: dict[str, str],
        dirs: dict[str, str],
        parents: dict[str, str],
        metas: dict[str, dict],
    ) -> dict[str, dict]:
        paths = [os.path.join(d, UPDATES) for d in selected.values()]
        texts = {os.path.dirname(p): t for p, t in read_files_parallel(paths)}
        raw: dict[str, dict] = {}
        for sid, d in selected.items():
            raw[sid] = self._read_session(sid, d, texts.get(d, ""), metas.get(sid))
        # Fork ancestry is needed to drop inherited turns even when only one subtree
        # is being priced, so the chain is read here (prompt ids only) when absent.
        for s in raw.values():
            self._drop_inherited(s, raw, dirs)
        sessions = raw
        for sid, s in sessions.items():
            parent = parents.get(sid)
            s["parent_id"] = parent if parent in sessions and parent != sid else None
        self._break_cycles(sessions)
        kept = self._keep_spending(sessions)
        for s in kept.values():
            self._finalize(s)
        self._link(kept)
        return kept

    def _read_session(self, sid: str, d: str, text: str, meta: dict | None) -> dict:
        summary = _read_json(os.path.join(d, SUMMARY))
        summary = summary if isinstance(summary, dict) else {}
        info = summary.get("info") if isinstance(summary.get("info"), dict) else {}
        model = str(summary.get("current_model_id") or "") or UNKNOWN_MODEL
        s = {
            "sid": sid,
            "dir": d,
            "cwd": info.get("cwd") if isinstance(info.get("cwd"), str) else "",
            "summary": summary,
            "fork_parent": summary.get("parent_session_id")
            if isinstance(summary.get("parent_session_id"), str)
            else None,
            "forked_at": iso_to_epoch(str(summary.get("forked_at") or "")) or None,
            "agent": "",
            "task": "",
            "turns_raw": [],  # (prompt id | None, iso ts, usage dict)
            "prompts": [],
            "tools": {},  # prompt id -> [tool names]
            "tool_ts": [],
            "turns": [],
            "models": {},
        }
        if meta:
            s["agent"] = str(meta.get("subagent_type") or "") or "subagent"
            s["task"] = " ".join(str(meta.get("description") or meta.get("prompt") or "").split())
        self._read_updates(s, text, model)
        if not s["turns_raw"]:
            self._read_usage_json(s, d)
        return s

    def _read_updates(self, s: dict, text: str, model: str) -> None:
        seen_calls: set[str] = set()
        prompt_at: dict[object, int] = {}
        for line in text.split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue  # a torn final line while Grok is mid-write
            params = rec.get("params") if isinstance(rec, dict) else None
            update = params.get("update") if isinstance(params, dict) else None
            if not isinstance(update, dict):
                continue
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            kind = update.get("sessionUpdate")
            ms = meta.get("agentTimestampMs") or _us_to_ms(rec.get("timestamp_us"))
            if kind == "user_message_chunk":
                content = update.get("content")
                piece = content.get("text") if isinstance(content, dict) else None
                if not isinstance(piece, str):
                    continue
                umeta = update.get("_meta") if isinstance(update.get("_meta"), dict) else {}
                index = umeta.get("promptIndex", len(s["prompts"]))
                if index in prompt_at:
                    s["prompts"][prompt_at[index]]["title"] += piece
                else:
                    prompt_at[index] = len(s["prompts"])
                    s["prompts"].append({"ts": _ms_to_iso(ms), "id": "", "title": piece})
            elif kind == "tool_call":
                call_id = update.get("toolCallId")
                name = update.get("title")
                if not isinstance(name, str) or not name or call_id in seen_calls:
                    continue
                if isinstance(call_id, str):
                    seen_calls.add(call_id)
                pid = meta.get("promptId")
                s["tools"].setdefault(pid if isinstance(pid, str) else None, []).append(name)
                if _ms_to_iso(ms):
                    s["tool_ts"].append(_ms_to_iso(ms))
            elif kind == "turn_completed":
                usage = update.get("usage")
                pid = update.get("prompt_id")
                if isinstance(usage, dict):
                    ts = _ms_to_iso(_us_to_ms(rec.get("timestamp_us"))) or _ms_to_iso(ms)
                    s["turns_raw"].append((pid if isinstance(pid, str) else None, ts, usage))
        s["default_model"] = model

    def _read_usage_json(self, s: dict, d: str) -> None:
        # Older Grok builds write no turn_completed records; usage.json's turns are the
        # same accounting without prompt ids, so fork inheritance falls back to time.
        doc = _read_json(os.path.join(d, USAGE))
        turns = doc.get("turns") if isinstance(doc, dict) else None
        for t in turns if isinstance(turns, list) else []:
            if isinstance(t, dict):
                s["turns_raw"].append((None, str(t.get("endedAt") or ""), t))

    def _fork_prompt_ids(self, sid: str, raw: dict[str, dict], dirs: dict[str, str]) -> set[str]:
        # Every prompt id the fork's ancestors already own. An ancestor outside this
        # parse (a status lookup reads one subtree) is read here, prompt ids only.
        ids: set[str] = set()
        seen: set[str] = set()
        while sid and sid not in seen and sid in dirs:
            seen.add(sid)
            s = raw.get(sid)
            if s is None:
                try:
                    with open(
                        os.path.join(dirs[sid], UPDATES), encoding="utf-8", errors="replace"
                    ) as fh:
                        text = fh.read()
                except OSError:
                    text = ""
                s = self._read_session(sid, dirs[sid], text, None)
            ids |= {pid for pid, _ts, _u in s["turns_raw"] if pid}
            sid = s["fork_parent"]
        return ids

    def _drop_inherited(self, s: dict, raw: dict[str, dict], dirs: dict[str, str]) -> None:
        parent = s["fork_parent"]
        if not parent or parent == s["sid"] or parent not in dirs:
            return  # not a fork, or its source is gone: the copy is the only record
        inherited = self._fork_prompt_ids(parent, raw, dirs)
        cutoff = s["forked_at"]
        kept = []
        for pid, ts, usage in s["turns_raw"]:
            if pid is not None and pid in inherited:
                continue
            if pid is None and cutoff is not None and (iso_to_epoch(ts) or 0) <= cutoff:
                continue
            kept.append((pid, ts, usage))
        s["turns_raw"] = kept
        if cutoff is not None:
            s["prompts"] = [p for p in s["prompts"] if (iso_to_epoch(p["ts"]) or 0) > cutoff]

    @staticmethod
    def _break_cycles(sessions: dict[str, dict]) -> None:
        for sid, s in sessions.items():
            parent, seen = s["parent_id"], {sid}
            while parent is not None and parent in sessions and parent not in seen:
                seen.add(parent)
                parent = sessions[parent]["parent_id"]
            if parent == sid or (parent is not None and parent in seen):
                s["parent_id"] = None

    @staticmethod
    def _keep_spending(sessions: dict[str, dict]) -> dict[str, dict]:
        # Launching grok and quitting writes a usage-less session; drop those, but keep
        # a usage-less ancestor of one that spent, so the child does not become a root
        # that root_of never names.
        keep: set[str] = set()
        for sid, s in sessions.items():
            if not s["turns_raw"]:
                continue
            keep.add(sid)
            parent, seen = s["parent_id"], {sid}
            while parent is not None and parent in sessions and parent not in seen:
                seen.add(parent)
                keep.add(parent)
                parent = sessions[parent]["parent_id"]
        kept = {sid: s for sid, s in sessions.items() if sid in keep}
        for s in kept.values():
            if s["parent_id"] not in kept:
                s["parent_id"] = None
        return kept

    @staticmethod
    def _new_acc() -> dict:
        return {
            "runs": 0,
            "input": 0,
            "output": 0,
            "reasoning": 0,  # inside output for Grok
            "cache_read": 0,
            "cache_write": 0,
            "tokens_total": 0,
            "cost": 0.0,
            "unpriced_input": 0,
            "unpriced_output": 0,
            "unpriced_cache_read": 0,
            "unpriced_cache_write": 0,
        }

    def _finalize(self, s: dict) -> None:
        for pid, ts, usage in s["turns_raw"]:
            buckets = _model_buckets(usage, s["default_model"])
            # Tools ride on the turn's largest bucket so a multi-model turn does not
            # split one call's usage share across models it never ran on.
            lead = max(
                range(len(buckets)), key=lambda i: safe_int(buckets[i][1].get("totalTokens"))
            )
            for i, (model, bucket) in enumerate(buckets):
                inp, out, read, write = _tokens(bucket)
                cost = _cost(bucket)
                calls = safe_int(bucket.get("modelCalls")) or 1
                total = inp + out + read + write
                if total == 0 and cost == 0:
                    continue
                s["turns"].append(
                    {
                        "ts": ts,
                        "depth": 0,
                        "agent": "-",
                        "effort": "",
                        "model_name": model,
                        "cost": cost,
                        "input": inp,
                        "output": out,
                        "reasoning": 0,
                        "cache_read": read,
                        "cache_write": write,
                        "tokens_total": total,
                        # One row is a whole turn, often several requests: no honest
                        # per-request prompt size, so no long-context tier or curve.
                        "context_tokens": None,
                        "tools": list(s["tools"].get(pid, [])) if i == lead and pid else [],
                        "calls": calls,
                    }
                )
                acc = s["models"].setdefault(model, self._new_acc())
                acc["runs"] += calls
                acc["input"] += inp
                acc["output"] += out
                acc["cache_read"] += read
                acc["cache_write"] += write
                acc["tokens_total"] += total
                acc["cost"] += cost
                if cost == 0:
                    acc["unpriced_input"] += inp
                    acc["unpriced_output"] += out
                    acc["unpriced_cache_read"] += read
                    acc["unpriced_cache_write"] += write
        summary = s["summary"]
        prompts = [p for p in s["prompts"] if p["title"].strip()]
        s["prompts"] = prompts
        first = " ".join(prompts[0]["title"].split())[:80] if prompts else ""
        if s["agent"]:
            title = s["task"] or first
        else:
            title = str(summary.get("generated_title") or summary.get("session_summary") or "")
            title = " ".join(title.split()) or first
        s["title"] = title or "(untitled)"
        s["directory"] = self._git_root(s["cwd"]) if s["cwd"] else "(unknown)"
        stamps = [t["ts"] for t in s["turns"] if t["ts"]] + [p["ts"] for p in prompts if p["ts"]]
        created = str(summary.get("created_at") or "") or (min(stamps) if stamps else "")
        ended = max(stamps) if stamps else str(summary.get("updated_at") or "")
        s["ts_min"], s["ts_max"] = created, ended
        s["created_at"] = iso_to_local(created) if created else ""
        s["ended_at"] = iso_to_local(ended) if ended else ""

    # ---- tree ----------------------------------------------------------------

    def _link(self, sessions: dict[str, dict]) -> None:
        for s in sessions.values():
            s["children"] = []
            s["is_child"] = False
        for sid in sorted(sessions, key=lambda k: (sessions[k]["ts_min"], k)):
            pid = sessions[sid]["parent_id"]
            if pid and pid in sessions:
                sessions[pid]["children"].append(sid)
                sessions[sid]["is_child"] = True
        for sid, s in sessions.items():
            own = s["models"]
            total: dict[str, dict] = {}
            turns = list(s["turns"])
            for model, acc in own.items():
                total[model] = dict(acc)
            for child, depth in self._descendants(sessions, sid):
                cs = sessions[child]
                for model, acc in cs["models"].items():
                    t = total.setdefault(model, self._new_acc())
                    for k in t:
                        t[k] += acc[k]
                turns.extend({**t, "depth": depth} for t in cs["turns"])
            s["model_rows"] = [
                self._model_row(sid, model, acc, own.get(model, self._new_acc()))
                for model, acc in total.items()
            ]
            attach_pricing(s["model_rows"], turns, per_request=False)
            rows = s["model_rows"]
            s["total_cost"] = sum(r["cost"] for r in rows)
            s["root_cost"] = sum(r["root_cost"] for r in rows)
            s["total_tokens"] = sum(r["tokens_total"] for r in rows)
            s["unpriced_tokens"] = sum(
                r["unpriced_input"]
                + r["unpriced_output"]
                + r["unpriced_cache_read"]
                + r["unpriced_cache_write"]
                for r in rows
            )

    @staticmethod
    def _descendants(sessions: dict[str, dict], sid: str) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        queue, seen = [(sid, 0)], {sid}
        while queue:
            cur, depth = queue.pop(0)
            for child in sessions[cur]["children"]:
                if child in seen:
                    continue
                seen.add(child)
                out.append((child, depth + 1))
                queue.append((child, depth + 1))
        return out

    @staticmethod
    def _model_row(sid: str, model: str, acc: dict, own: dict) -> dict:
        return {
            "root_id": sid,
            "model_name": model,
            "runs": acc["runs"],
            "cost": acc["cost"],
            "root_cost": own["cost"],
            "tokens_total": acc["tokens_total"],
            "input": acc["input"],
            "reasoning": 0,
            "cache_read": acc["cache_read"],
            "cache_write": acc["cache_write"],
            "output": acc["output"],
            "unpriced_input": acc["unpriced_input"],
            "unpriced_reasoning": 0,
            "unpriced_cache_read": acc["unpriced_cache_read"],
            "unpriced_cache_write": acc["unpriced_cache_write"],
            "unpriced_output": acc["unpriced_output"],
            "root_unpriced_input": own["unpriced_input"],
            "root_unpriced_reasoning": 0,
            "root_unpriced_cache_read": own["unpriced_cache_read"],
            "root_unpriced_cache_write": own["unpriced_cache_write"],
            "root_unpriced_output": own["unpriced_output"],
        }

    # ---- public contract -----------------------------------------------------

    def workflows(self) -> list[Workflow]:
        self._sessions = None  # reload (r) re-reads fresh
        self._git_root_cache.clear()
        sessions = self._parse()
        rows = []
        for sid, s in sessions.items():
            if s["is_child"]:
                continue
            kids = self._descendants(sessions, sid)
            ends = [s["ts_max"]] + [sessions[k]["ts_max"] for k, _d in kids]
            ended = max((t for t in ends if t), default="")
            prompt_epochs = [iso_to_epoch(p["ts"]) for p in s["prompts"]]
            events = [t["ts"] for t in s["turns"]] + s["tool_ts"]
            for k, _d in kids:
                events += [t["ts"] for t in sessions[k]["turns"]] + sessions[k]["tool_ts"]
            worked = worked_seconds(
                [iso_to_epoch(t) for t in events] + prompt_epochs, prompt_epochs
            )
            rows.append(
                Workflow(
                    id=sid,
                    title=s["title"],
                    directory=s["directory"],
                    created_at=s["created_at"],
                    root_cost=s["root_cost"],
                    total_cost=s["total_cost"],
                    subagents=len(kids),
                    model_count=0,  # filled by App._load_model_cache
                    total_tokens=s["total_tokens"],
                    unpriced_tokens=s["unpriced_tokens"],
                    source=self.source_name,
                    ended_at=iso_to_local(ended) if ended else s["ended_at"],
                    worked_seconds=worked,
                )
            )
        if self.demo:
            rows = [scramble_workflow(w, self.demo_scale, self.demo_cats) for w in rows]
        rows.sort(key=lambda w: (w.total_cost, w.total_tokens, w.id), reverse=True)
        return rows

    def summary(self, workflows: list[Workflow]) -> dict[str, int | float]:
        return {
            "workflows": len(workflows),
            "cost": sum(w.total_cost for w in workflows),
            "tokens": sum(w.total_tokens for w in workflows),
            "subagents": sum(w.subagents for w in workflows),
            "unpriced_tokens": sum(w.unpriced_tokens for w in workflows),
            "paid_workflows": sum(1 for w in workflows if w.total_cost > 0),
        }

    def model_breakdown(self) -> list[dict]:
        out: list[dict] = []
        for s in self._parse().values():
            if not s["is_child"]:
                out.extend(s["model_rows"])
        return out

    def workflow_nodes(self, workflow_id: str) -> list[dict]:
        return self._tree_nodes(self._parse(), workflow_id)

    def _node(self, s: dict, depth: int, agent: str, cost: float) -> dict:
        acc = self._new_acc()
        best, best_runs = UNKNOWN_MODEL, -1
        for model, m in s["models"].items():
            for k in ("input", "output", "cache_read", "cache_write", "tokens_total"):
                acc[k] += m[k]
            if m["runs"] > best_runs:
                best_runs, best = m["runs"], model
        return {
            "id": s["sid"],
            "depth": depth,
            "agent": agent,
            "title": s["title"],
            "created_at": s["created_at"],
            "cost": round(cost, 6),
            "model_name": best,
            "tokens_input": acc["input"],
            "tokens_output": acc["output"],
            "tokens_reasoning": 0,
            "tokens_cache_read": acc["cache_read"],
            "tokens_cache_write": acc["cache_write"],
            "tokens_total": acc["tokens_total"],
        }

    def _tree_nodes(self, sessions: dict[str, dict], workflow_id: str) -> list[dict]:
        s = sessions.get(workflow_id)
        if not s:
            return []
        own_cost = sum(m["cost"] for m in s["models"].values())
        nodes = [self._node(s, 0, "-", own_cost)]
        for child, depth in self._descendants(sessions, workflow_id):
            cs = sessions[child]
            cost = sum(m["cost"] for m in cs["models"].values())
            nodes.append(self._node(cs, depth, cs["agent"] or "subagent", cost))
        if self.demo:
            return [scramble_node(n, self.demo_scale, self.demo_cats) for n in nodes]
        for node in nodes:
            attach_node_pricing(node, sessions[node["id"]]["turns"], per_request=False)
        return nodes

    def _subtree_turns(self, workflow_id: str) -> list[dict]:
        sessions = self._parse()
        s = sessions.get(workflow_id)
        if not s:
            return []
        turns = list(s["turns"])
        for child, depth in self._descendants(sessions, workflow_id):
            cs = sessions[child]
            turns.extend(
                {**t, "depth": depth, "agent": cs["agent"] or "subagent"} for t in cs["turns"]
            )
        return turns

    def message_timeline(self, workflow_id: str) -> list[dict]:
        # A turn row closes the prompt it answers, so each row takes the latest root
        # prompt at or before its own time (a child's spawn task is not a human prompt).
        s = self._parse().get(workflow_id)
        if not s:
            return []
        prompts = sorted(s["prompts"], key=lambda p: p["ts"])
        out = []
        pi, cur_id, cur_title, cur_full = 0, "", "", ""
        for t in sorted(self._subtree_turns(workflow_id), key=lambda r: r["ts"]):
            while pi < len(prompts) and prompts[pi]["ts"] <= t["ts"]:
                cur_id = f"{workflow_id}:{pi}"
                cur_full = prompts[pi]["title"]
                cur_title = _clean_prompt(cur_full)
                pi += 1
            r = dict(t)
            r.pop("calls", None)
            r["time"] = iso_to_local(r.pop("ts"))
            r["prompt_id"] = cur_id
            r["prompt_title"] = cur_title
            r["prompt_full"] = cur_full
            out.append(r)
        return out

    def supports_turns(self, workflow_id: str) -> bool:
        return True

    def supports_context_curve(self, workflow_id: str) -> bool:
        # A turn row sums every request of the turn, so its input + cache read is not a
        # prompt size: a curve (and the compaction markers drawn from it) would be
        # invented. Codex has the same shape and makes the same call.
        return False

    def tool_breakdown(self, workflow_id: str) -> list[dict]:
        return tool_rows_from_turns(self._subtree_turns(workflow_id))

    def supports_tools(self, workflow_id: str) -> bool:
        return True

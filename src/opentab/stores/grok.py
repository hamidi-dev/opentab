"""Grok Build (xAI's coding CLI) session reader."""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import math
import os
from pathlib import Path
from typing import NamedTuple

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
    TRACE_OUTPUT_CAP,
    TRACE_TEXT_CAP,
    LazyStatusRoot,
    TraceContent,
    context_add,
    context_rows,
    est_tokens,
    git_root,
    read_files_parallel,
    safe_int,
    tool_rows_from_turns,
)

UPDATES = "updates.jsonl"
CHAT_HISTORY = "chat_history.jsonl"
USAGE = "usage.json"
SUMMARY = "summary.json"
UNKNOWN_MODEL = "unknown (not recorded)"
# How far apart usage.json's endedAt and the log's turn_completed may be and still be
# one turn. Measured: ~10 ms.
USAGE_MATCH_SECONDS = 5.0


def default_grok_dir() -> str:
    # Grok resolves everything under $GROK_HOME, defaulting to ~/.grok.
    env = (os.environ.get("GROK_HOME") or "").strip()
    return env or os.path.expanduser("~/.grok")


GROK_RETENTION_WARNING_ID = "grok-history-retention"
_CONFIG_LAYERS = ("config.toml", "managed_config.toml", "requirements.toml")


class GrokRetention(NamedTuple):
    days: int | None  # the shortest cleanup any layer sets; None = cleanup off
    path: str  # the file that set it (or the user config.toml, when none did)
    unknown: bool  # a layer sets it to something OpenTab cannot read

    @property
    def needs_warning(self) -> bool:
        return self.unknown or self.days is not None


def _toml_cleanup_days(text: str) -> tuple[bool, int | None, bool]:
    """(found, days, unreadable) for ``[storage] cleanup_ttl_days`` in one TOML file.

    Python 3.9 has no tomllib, and only one key matters, so this reads table headers
    and that key (also its dotted ``storage.cleanup_ttl_days`` spelling) by line.
    """
    table = ""
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            table = line.strip("[] ").strip()
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip().strip('"')
        if (table, key) not in (("storage", "cleanup_ttl_days"), ("", "storage.cleanup_ttl_days")):
            continue
        value = value.strip()
        try:
            days = int(value)
        except ValueError:
            return True, None, True
        return True, (days if days > 0 else None), False
    return False, None, False


def grok_retention(root_dir: str | None = None) -> GrokRetention:
    """Whether Grok deletes idle sessions, read from its config layers, never changed.

    Grok keeps sessions forever unless ``storage.cleanup_ttl_days`` is set (shell route
    only). Any layer that sets it counts, and the shortest wins the warning; a value
    that cannot be read is unknown, which warns too: the cost of a needless warning is
    small, the cost of silent deletion is the history itself.
    """
    root = root_dir or default_grok_dir()
    days, where, unknown = None, os.path.join(root, "config.toml"), False
    for name in _CONFIG_LAYERS:
        path = os.path.join(root, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                found, value, bad = _toml_cleanup_days(fh.read())
        except OSError:
            continue
        if bad:
            unknown, where = True, path
        elif found and value is not None and (days is None or value < days):
            days, where = value, path
    return GrokRetention(days, where, unknown)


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


def _stream_of(meta: dict, ms) -> tuple[object, float | None]:
    """(prompt id, epoch seconds of the request stream) an ACP record belongs to.

    Every chunk and tool call of one model request carries that request's
    ``streamStartMs``; it is what ties a trace event to its Turns row.
    """
    pid = meta.get("promptId")
    start = meta.get("streamStartMs")
    # No fallback to the record's own time: a chunk can land on either side of its
    # request's logged end, so without the stream start its request is unknown.
    if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start):
        return (pid if isinstance(pid, str) else None), None
    return (pid if isinstance(pid, str) else None), start / 1000.0


def _message_text(content) -> str:
    # chat_history content is a string or a list of {"type": "text", "text": ...} parts.
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def _chunk_text(update: dict) -> str:
    content = update.get("content")
    text = content.get("text") if isinstance(content, dict) else None
    return text if isinstance(text, str) else ""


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

    Grok also writes a price per turn (``costUsdTicks``), but it is the API list price,
    not what a SuperGrok subscriber paid. So, like Claude Code, every token is unpriced
    and the ``$`` view estimates it; ``pricing`` maps the wire ids (``grok-4.7-build``,
    ``-build-fast``) onto their cards, which reproduces Grok's own figure exactly.
    """

    combined = False
    source_name = "Grok"
    # Tokens only, as far as spend goes: $0 normally, a list-price estimate under "$".
    records_cost = False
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

    def _log_files(self) -> list[str]:
        pattern = os.path.join(glob.escape(os.path.join(self.root_dir, "logs")), "unified*.jsonl*")
        return sorted(p for p in glob.glob(pattern) if not p.endswith((".gz", ".zst", ".lock")))

    def _read_calls(self, sids: set[str]) -> dict[str, list[tuple]]:
        """`{sid: [(epoch, prompt tokens, cached, completion)]}`, oldest first.

        Grok's shared log (``logs/unified.jsonl``) records each model request as
        ``shell.turn.inference_done``: prompt tokens INCLUDING the cache read, and
        completion tokens INCLUDING reasoning, with no model and no price. It is the
        only per-request record, so it is what splits a turn into calls; a turn uses it
        only when its calls add up to the turn exactly (see _call_rows). It rotates and
        a headless run can log fewer calls than it made, so it is never the ledger.
        """
        # A rotated file repeats lines of its successor, so each distinct line counts
        # as often as the file holding it MOST often, never the sum: two genuine
        # identical requests in one file both stay.
        best: dict[tuple, int] = {}
        for path in self._log_files():
            here: dict[tuple, int] = {}
            try:
                fh = open(path, encoding="utf-8", errors="replace")
            except OSError:
                continue
            with fh:
                for line in fh:
                    if "shell.turn.inference_done" not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(rec, dict) or rec.get("msg") != "shell.turn.inference_done":
                        continue
                    sid, ctx = rec.get("sid"), rec.get("ctx")
                    if not isinstance(sid, str) or sid not in sids or not isinstance(ctx, dict):
                        continue
                    epoch = iso_to_epoch(str(rec.get("ts") or ""))
                    if epoch is None:
                        continue
                    row = (
                        epoch,
                        safe_int(ctx.get("prompt_tokens")),
                        safe_int(ctx.get("cached_prompt_tokens")),
                        safe_int(ctx.get("completion_tokens")),
                    )
                    key = (sid, *row)
                    here[key] = here.get(key, 0) + 1
            for key, count in here.items():
                best[key] = max(best.get(key, 0), count)
        out: dict[str, list[tuple]] = {}
        for (sid, *row), count in best.items():
            out.setdefault(sid, []).extend([tuple(row)] * count)
        for rows in out.values():
            rows.sort()
        return out

    @staticmethod
    def _dir_inputs(d: str) -> list[str]:
        out = [os.path.join(d, name) for name in (SUMMARY, UPDATES, USAGE)]
        out.extend(sorted(glob.glob(os.path.join(glob.escape(d), "subagents", "*", "meta.json"))))
        return out

    def cache_inputs(self) -> list[str]:
        # The shared request log is deliberately not an input. It changes on every Grok
        # request, so fingerprinting it would make every start a full parse (and tie
        # every session into one splice component). Each logged request is followed by
        # a write to its own session's updates.jsonl (its turn_completed lands 0.06-3.3
        # s later), which is what invalidates the rows the request can change.
        # Trade-off, on purpose: when the log rotates away an INACTIVE session's
        # requests, a warm cache keeps that session's per-request split (and its
        # long-context pricing) while a full parse falls back to one aggregate row. The
        # cached answer is the more accurate one, like rows that outlive a harness's
        # own history deletion.
        out: list[str] = []
        for d in self._session_dirs():
            out.extend(self._dir_inputs(d))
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
        # Break any hand-made cycle once, here, in a fixed order: root_of, recent_roots
        # and the parse all read this map, so they agree on which session is the root.
        for sid in sorted(parents):
            cur, seen = parents.get(sid), {sid}
            while cur is not None and cur not in seen:
                seen.add(cur)
                cur = parents.get(cur)
            if cur == sid:
                del parents[sid]
        return dirs, parents, metas

    @staticmethod
    def _subtree(root: str, dirs: dict[str, str], parents: dict[str, str]) -> set[str]:
        children: dict[str, list[str]] = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)
        wanted, queue = {root}, [root]
        while queue:
            for child in children.get(queue.pop(), []):
                if child in dirs and child not in wanted:
                    wanted.add(child)
                    queue.append(child)
        return wanted

    def _lists(self, sid: str, dirs: dict[str, str]) -> bool:
        """Whether the parse keeps this session's own turns: the lookup gate.

        A fork's copied turns are dropped by the parse, so a fork that never ran a turn
        of its own must not be offered either; only forks pay for the full read.
        """
        d = dirs[sid]
        if not self._has_usage(sid, d):
            return False
        summary = _read_json(os.path.join(d, SUMMARY))
        parent = summary.get("parent_session_id") if isinstance(summary, dict) else None
        if not isinstance(parent, str) or parent == sid or parent not in dirs:
            return True
        try:
            with open(os.path.join(d, UPDATES), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            text = ""
        s = self._read_session(sid, d, text, None)
        self._drop_inherited(s, {sid: s}, dirs)
        if s["turns_raw"]:
            return True
        # Its first own turn still running: the parse keeps it (_keep_spending), so must we.
        s["calls"] = self._read_calls({sid}).get(sid, [])
        return bool(self._open_turn(s)[1])

    def _has_usage(self, sid: str, d: str) -> bool:
        # The same gate as the parse's "usage-less sessions are dropped", from the small
        # file first: launching grok and quitting writes a session with neither. A
        # first turn still running has a prompt and logged requests (_open_turn).
        doc = _read_json(os.path.join(d, USAGE))
        if isinstance(doc, dict) and isinstance(doc.get("turns"), list) and doc["turns"]:
            return True
        asked = False
        try:
            with open(os.path.join(d, UPDATES), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"turn_completed"' in line:
                        return True
                    asked = asked or '"user_message_chunk"' in line
        except OSError:
            return False
        return asked and bool(self._read_calls({sid}).get(sid))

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
            if last is None or not self._lists(sid, dirs):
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
        root = self._walk_to_root(session_id, parents, dirs)
        # A tree without usage is not listed, so naming it would send --goto and
        # `cost` to a session the browser does not have.
        if not any(self._lists(sid, dirs) for sid in self._subtree(root, dirs, parents)):
            return None
        return root

    def status_nodes(self, workflow_id: str) -> list[dict]:
        if self._sessions is not None and workflow_id in self._sessions:
            return self.workflow_nodes(workflow_id)
        dirs, parents, metas = self._index()
        if workflow_id not in dirs:
            return []
        wanted = self._subtree(workflow_id, dirs, parents)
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
        calls = self._read_calls(set(selected))
        for sid, d in selected.items():
            raw[sid] = self._read_session(sid, d, texts.get(d, ""), metas.get(sid))
            raw[sid]["calls"] = calls.get(sid, [])
        # Fork ancestry is needed to drop inherited turns even when only one subtree
        # is being priced, so the chain is read here (prompt ids only) when absent.
        for s in raw.values():
            self._drop_inherited(s, raw, dirs)
        sessions = raw
        for sid, s in sessions.items():
            parent = parents.get(sid)
            s["parent_id"] = parent if parent in sessions and parent != sid else None
            s["open_turn"] = self._open_turn(s)
        kept = self._keep_spending(sessions)
        for s in kept.values():
            self._finalize(s)
            self._mark_content(s)
            self._describe(s)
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
            "tool_events": [],  # (epoch, prompt id, name): which call asked for it
            "calls": [],  # per-request rows from the shared log, see _read_calls
            "streams": {},  # (prompt id, stream epoch) -> {"text", "reasoning", "tool"}
            "call_ends": {},  # prompt id -> [request end epochs] when the turn was split
            "turns": [],
            "models": {},
        }
        if meta:
            s["agent"] = str(meta.get("subagent_type") or "") or "subagent"
            s["task"] = " ".join(str(meta.get("description") or meta.get("prompt") or "").split())
        self._read_updates(s, text, model)
        self._read_usage_json(s, d)
        # The window the session actually ran with (grok-4.7 offers 256k or 500k; the
        # catalog knows only the larger), and the reasoning effort its calls used.
        signals = _read_json(os.path.join(d, "signals.json"))
        window = signals.get("contextWindowTokens") if isinstance(signals, dict) else None
        s["context_window"] = (
            window
            if isinstance(window, int) and not isinstance(window, bool) and window > 0
            else None
        )
        s["effort"] = self._session_effort(d)
        return s

    @staticmethod
    def _session_effort(d: str) -> str:
        # chat_history.jsonl stamps each assistant message with its reasoning effort but
        # carries no prompt id to join it to a turn. One value across the whole session
        # labels every turn; a session that changed effort stays unknown rather than
        # guessing which turn ran at which.
        efforts: set[str] = set()
        try:
            with open(
                os.path.join(d, "chat_history.jsonl"), encoding="utf-8", errors="replace"
            ) as fh:
                for line in fh:
                    if '"assistant"' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(rec, dict) or rec.get("type") != "assistant":
                        continue
                    value = rec.get("reasoning_effort")
                    # A message without one is a disagreement, not an abstention.
                    efforts.add(value if isinstance(value, str) and value else "")
        except OSError:
            return ""
        return efforts.pop() if len(efforts) == 1 else ""  # "" also when none had one

    def _read_updates(self, s: dict, text: str, model: str) -> None:
        seen_calls: set[tuple] = set()
        seen_events: set[tuple[str, object]] = set()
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
                index = umeta.get("promptIndex")
                if isinstance(index, bool) or not isinstance(index, int):
                    index = ("chunk", len(s["prompts"]))  # unreadable: its own prompt
                if index in prompt_at:
                    s["prompts"][prompt_at[index]]["title"] += piece
                else:
                    prompt_at[index] = len(s["prompts"])
                    s["prompts"].append({"ts": _ms_to_iso(ms), "id": "", "title": piece})
            elif kind in ("agent_message_chunk", "agent_thought_chunk"):
                # Only whether a request said or thought anything; the text itself is
                # read again, lazily, by turn_content.
                if _chunk_text(update).strip():
                    flag = "text" if kind == "agent_message_chunk" else "reasoning"
                    s["streams"].setdefault(_stream_of(meta, ms), set()).add(flag)
            elif kind == "tool_call":
                s["streams"].setdefault(_stream_of(meta, ms), set()).add("tool")
                call_id = update.get("toolCallId")
                name = update.get("title")
                if not isinstance(call_id, str):
                    call_id = None
                pid = meta.get("promptId")
                # A replay repeats (id, prompt); an id reused after a resume is a new call.
                opening = (call_id, pid if isinstance(pid, str) else None)
                if not isinstance(name, str) or not name or (call_id and opening in seen_calls):
                    continue
                if call_id:
                    seen_calls.add(opening)
                s["tools"].setdefault(pid if isinstance(pid, str) else None, []).append(name)
                epoch = iso_to_epoch(_ms_to_iso(ms))
                if epoch is not None and isinstance(pid, str):
                    s["tool_events"].append((epoch, pid, name))
                if _ms_to_iso(ms):
                    s["tool_ts"].append(_ms_to_iso(ms))
            elif kind == "turn_completed":
                usage = update.get("usage")
                pid = update.get("prompt_id")
                # A replayed record repeats its event id and time. The id alone is not
                # unique: its counter restarts when a session is resumed.
                event = meta.get("eventId")
                if isinstance(event, str) and event:
                    key = (event, ms)
                    if key in seen_events:
                        continue
                    seen_events.add(key)
                if isinstance(usage, dict):
                    ts = _ms_to_iso(_us_to_ms(rec.get("timestamp_us"))) or _ms_to_iso(ms)
                    s["turns_raw"].append((pid if isinstance(pid, str) else None, ts, usage))
        s["default_model"] = model

    @staticmethod
    def _turn_identity(usage: dict) -> tuple:
        return tuple(
            usage.get(k)
            for k in (
                "inputTokens",
                "outputTokens",
                "cachedReadTokens",
                "totalTokens",
                "costUsdTicks",
            )
        )

    def _read_usage_json(self, s: dict, d: str) -> None:
        # usage.json keeps the same turns as the log's turn_completed records, without
        # prompt ids. Older Grok builds write only usage.json, and a session they started
        # keeps those early turns only there after a newer build resumes it. So every
        # usage.json turn the log does not already hold (matched on its exact counters
        # and price) is added; fork inheritance then falls back to forked_at for them.
        doc = _read_json(os.path.join(d, USAGE))
        turns = doc.get("turns") if isinstance(doc, dict) else None
        # Counters alone can repeat (two identical turns), so a match must also be close
        # in time (usage.json's endedAt and the log record are ~10 ms apart), and pairs
        # are taken closest first: a neighbouring identical turn must not claim a record.
        logged = [
            (self._turn_identity(usage), iso_to_epoch(ts)) for _pid, ts, usage in s["turns_raw"]
        ]
        rows = [t for t in (turns if isinstance(turns, list) else []) if isinstance(t, dict)]
        pairs = []
        for j, t in enumerate(rows):
            key, ended = self._turn_identity(t), iso_to_epoch(str(t.get("endedAt") or ""))
            for i, (k, at) in enumerate(logged):
                if k != key:
                    continue
                gap = 0.0 if ended is None or at is None else abs(at - ended)
                if gap <= USAGE_MATCH_SECONDS:
                    pairs.append((gap, j, i))
        used_rows: set[int] = set()
        used_logged: set[int] = set()
        for _gap, j, i in sorted(pairs):
            if j not in used_rows and i not in used_logged:
                used_rows.add(j)
                used_logged.add(i)
        for j, t in enumerate(rows):
            if j not in used_rows:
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
    def _keep_spending(sessions: dict[str, dict]) -> dict[str, dict]:
        # Launching grok and quitting writes a usage-less session; drop those, but keep
        # a usage-less ancestor of one that spent, so the child does not become a root
        # that root_of never names. A turn still running has spent (its logged
        # requests), so it stays: a long headless run must not vanish until it ends.
        keep: set[str] = set()
        for sid, s in sessions.items():
            if not s["turns_raw"] and not s.get("open_turn", (None, []))[1]:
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

    def _call_rows(self, s: dict, pid, usage: dict, start: float | None, end: float | None):
        """The turn split into its requests, or None when the log does not prove it.

        Calls belong to the turn when they fall in (previous turn's end, this turn's end]
        and only when their count equals modelCalls and their prompt, cache-read and
        completion sums equal the turn's: anything less (a rotated log, a call the log
        missed, a multi-model turn whose split is unknown) keeps the one aggregate row.
        """
        if pid is None or end is None:
            return None
        buckets = _model_buckets(usage, s["default_model"])
        if len(buckets) != 1:
            return None
        model, bucket = buckets[0]
        # No slack past the turn's end: every logged request lands before its
        # turn_completed (measured 0.06-3.3 s), and slack would steal the next turn's.
        mine = [c for c in s["calls"] if (start is None or c[0] > start) and c[0] <= end]
        if not mine or len(mine) != (safe_int(bucket.get("modelCalls")) or 1):
            return None
        sums = (sum(c[1] for c in mine), sum(c[2] for c in mine), sum(c[3] for c in mine))
        want = (
            safe_int(bucket.get("inputTokens")),
            safe_int(bucket.get("cachedReadTokens")),
            safe_int(bucket.get("outputTokens")),
        )
        if sums != want or safe_int(bucket.get("cacheCreationTokens")):
            return None
        return self._request_rows(s, pid, model, mine)

    def _request_rows(self, s: dict, pid, model: str, mine: list[tuple]):
        """One row per logged request of a turn, with the tools each one asked for."""
        # A tool call is announced just after the request that asked for it.
        tools: list[list[str]] = [[] for _ in mine]
        for at, tool_pid, name in s["tool_events"]:
            if tool_pid != pid:
                continue
            idx = max((i for i, c in enumerate(mine) if c[0] <= at), default=0)
            tools[idx].append(name)
        if pid is not None:
            s["call_ends"][pid] = [c[0] for c in mine]
        rows = []
        for n, ((at, prompt, cached, completion), names) in enumerate(zip(mine, tools)):
            read = min(cached, prompt)
            rows.append(
                (
                    model,
                    {
                        "ts": _ms_to_iso(at * 1000.0),
                        "input": prompt - read,
                        "output": completion,
                        "cache_read": read,
                        "cache_write": 0,
                        "context_tokens": prompt,  # one request: its real prompt size
                        "tools": names,
                        "calls": 1,
                        "content_key": f"{s['sid']}:{pid}:{n}" if pid is not None else "",
                    },
                )
            )
        return rows

    @staticmethod
    def _open_turn(s: dict) -> tuple[str | None, list[tuple]]:
        """(prompt id, logged requests) of a turn Grok has not completed yet.

        Grok writes a turn's usage only when it ends, so a long turn (a headless
        ``--prompt-file`` run is one turn) would show nothing while it spends. Until its
        ``turn_completed`` arrives, the requests the shared log recorded since the
        prompt stand in for it: a running turn can read low (the log rotates, and a
        headless run can log fewer requests than it made), never high, and the real
        usage replaces them on the next read once the turn completes.

        A turn killed before its ``turn_completed`` counts only while no later turn has
        completed: once one has, the floor passes its prompt and its requests drop out
        again, as before running turns showed. Keeping them would mean splitting the
        calls between two prompts, and a prompt sent while a turn runs looks the same as
        a killed turn, so the split could double-count; none occurred in real data
        (2026-12-06, 15 sessions).
        """
        ends = [iso_to_epoch(ts) for _pid, ts, _usage in s["turns_raw"]]
        floor = max([e for e in ends if e is not None] + [s["forked_at"] or 0.0])
        asked = [iso_to_epoch(p["ts"]) for p in s["prompts"]]
        asked = [a for a in asked if a is not None and a > floor]
        if not asked:
            return None, []
        start = min(asked)
        calls = [c for c in s["calls"] if c[0] >= start]
        if not calls:
            return None, []
        done = {pid for pid, _ts, _usage in s["turns_raw"]}
        # Headless prompts carry no id; the run's tool events and request id do.
        pid = next(
            (tp for at, tp, _n in reversed(s["tool_events"]) if at >= start and tp not in done),
            None,
        )
        request = s["summary"].get("request_id")
        if pid is None and isinstance(request, str) and request and request not in done:
            pid = request
        return pid, calls

    def _finalize(self, s: dict) -> None:
        s["per_call"] = bool(s["turns_raw"])
        prev_end = s["forked_at"]
        for pid, ts, usage in s["turns_raw"]:
            end = iso_to_epoch(ts)
            split = self._call_rows(s, pid, usage, prev_end, end)
            prev_end = end if end is not None else prev_end
            if split is None:
                s["per_call"] = False
                split = self._aggregate_rows(s, pid, ts, usage)
            self._add_rows(s, split)
        pid, calls = s["open_turn"]
        if calls:  # a turn still running: its logged requests until turn_completed
            if not s["turns_raw"]:
                s["per_call"] = True
            self._add_rows(s, self._request_rows(s, pid, s["default_model"], calls))

    def _add_rows(self, s: dict, split: list[tuple[str, dict]]) -> None:
        for model, row in split:
            total = row["input"] + row["output"] + row["cache_read"] + row["cache_write"]
            if total == 0:
                continue
            window = {"context_window": s["context_window"]} if s["context_window"] else {}
            s["turns"].append(
                {
                    "depth": 0,
                    "agent": "-",
                    "effort": s["effort"],
                    **window,
                    "model_name": model,
                    "cost": 0.0,  # Grok's price is list price, not spend; "$" estimates it
                    "reasoning": 0,
                    "tokens_total": total,
                    **row,
                }
            )
            acc = s["models"].setdefault(model, self._new_acc())
            acc["runs"] += row["calls"]
            acc["tokens_total"] += total
            for k in ("input", "output", "cache_read", "cache_write"):
                acc[k] += row[k]
                acc["unpriced_" + k] += row[k]

    @staticmethod
    def _content_key(s: dict, stream: tuple[object, float | None]) -> str:
        """The Turns row a request stream belongs to: the first split request that ended
        after the stream started, or the turn's one aggregate row; "" when unknown (a
        split turn's record without a stream start, or one starting after every end)."""
        pid, start = stream
        if not isinstance(pid, str):
            return ""
        ends = s["call_ends"].get(pid)
        if not ends:
            return f"{s['sid']}:{pid}"
        if start is None or start > ends[-1]:
            return ""
        n = next(
            (i for i, end in enumerate(ends) if start is not None and end >= start), len(ends) - 1
        )
        return f"{s['sid']}:{pid}:{n}"

    def _mark_content(self, s: dict) -> None:
        flags: dict[str, set] = {}
        for stream, kinds in s["streams"].items():
            flags.setdefault(self._content_key(s, stream), set()).update(kinds)
        for row in s["turns"]:
            got = flags.get(row.get("content_key") or "", set())
            row["has_text"] = "text" in got
            row["has_reasoning"] = "reasoning" in got
            if not got:
                row["content_key"] = ""  # nothing to open

    def _aggregate_rows(self, s: dict, pid, ts: str, usage: dict) -> list[tuple[str, dict]]:
        buckets = _model_buckets(usage, s["default_model"])
        # Tools ride on the turn's largest bucket so a multi-model turn does not split
        # one call's usage share across models it never ran on.
        lead = max(range(len(buckets)), key=lambda i: safe_int(buckets[i][1].get("totalTokens")))
        rows = []
        for i, (model, bucket) in enumerate(buckets):
            inp, out, read, write = _tokens(bucket)
            rows.append(
                (
                    model,
                    {
                        "ts": ts,
                        "input": inp,
                        "output": out,
                        "cache_read": read,
                        "cache_write": write,
                        # A whole turn, often several requests: no honest prompt size,
                        # so no long-context tier and no point on a context curve.
                        "context_tokens": None,
                        "tools": list(s["tools"].get(pid, [])) if i == lead and pid else [],
                        "calls": safe_int(bucket.get("modelCalls")) or 1,
                        # One trace for the whole turn, on its lead row only.
                        "content_key": f"{s['sid']}:{pid}" if i == lead and pid else "",
                    },
                )
            )
        return rows

    def _describe(self, s: dict) -> None:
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
        return self._workflow_rows(self._parse())

    @staticmethod
    def sort_workflows(rows: list[Workflow]) -> list[Workflow]:
        # The one row order, shared by a full parse and CachedStore's splice.
        return sorted(rows, key=lambda w: (w.total_cost, w.total_tokens, w.id), reverse=True)

    def _tree_files(self, root: str, sessions: dict, dirs: dict[str, str]) -> list[str]:
        # Every file a root's rows were built from: its whole tree, plus each fork
        # ancestor's files, since inherited turns are dropped by what the parent owns.
        files: set[str] = set()
        members = [root] + [k for k, _d in self._descendants(sessions, root)]
        for sid in members:
            files.update(self._dir_inputs(sessions[sid]["dir"]))
            parent, seen = sessions[sid]["fork_parent"], {sid}
            while isinstance(parent, str) and parent in dirs and parent not in seen:
                seen.add(parent)
                files.update(self._dir_inputs(dirs[parent]))
                summary = _read_json(os.path.join(dirs[parent], SUMMARY))
                parent = summary.get("parent_session_id") if isinstance(summary, dict) else None
        return sorted(f for f in files if os.path.exists(f))

    def cache_provenance(self) -> dict[str, list[str]]:
        """root id -> the files that produced its rows, for the last full parse."""
        if not self._sessions:
            return {}
        dirs = {os.path.basename(d): d for d in self._session_dirs()}
        return {
            sid: self._tree_files(sid, self._sessions, dirs)
            for sid, s in self._sessions.items()
            if not s["is_child"]
        }

    def parse_subset(self, paths: list[str]) -> tuple[list[Workflow], list[dict], dict] | None:
        """(workflows, model rows, provenance) for the trees the changed files touch,
        or None to make the caller parse everything. Never fills self._sessions."""
        if self.demo:
            return None
        dirs, parents, metas = self._index()
        by_dir = {d: sid for sid, d in dirs.items()}
        touched: set[str] = set()
        for path in paths:
            d = os.path.dirname(path)
            if os.path.basename(path) == "meta.json":
                d = os.path.dirname(os.path.dirname(os.path.dirname(path)))
            sid = by_dir.get(d)
            if sid is None:
                return None  # a file outside every known session: not a slice we can make
            touched.add(sid)
        roots = {self._walk_to_root(sid, parents, dirs) for sid in touched}
        wanted: set[str] = set()
        for root in roots:
            wanted |= self._subtree(root, dirs, parents)
        # Every session the slice parses must be one whose files the caller handed
        # over. One that is not was pulled in from outside -- a cached root that a new
        # subagent link just made someone's child -- and its own cached row would
        # survive beside the tree that now contains it. Parse everything instead.
        given = {os.path.abspath(p) for p in paths}
        for sid in wanted:
            if not any(os.path.abspath(f) in given for f in self._dir_inputs(dirs[sid])):
                return None
        sessions = self._parse_dirs({sid: dirs[sid] for sid in wanted}, dirs, parents, metas)
        # A session another tree's fork depends on changed: that fork's rows changed too,
        # and it is outside this slice. Rare; parse everything rather than miss it.
        for sid, d in dirs.items():
            if sid in wanted:
                continue
            summary = _read_json(os.path.join(d, SUMMARY))
            parent = summary.get("parent_session_id") if isinstance(summary, dict) else None
            if parent in wanted:
                return None
        rows = self._workflow_rows(sessions)
        models = [r for s in sessions.values() if not s["is_child"] for r in s["model_rows"]]
        prov = {
            sid: self._tree_files(sid, sessions, dirs)
            for sid, s in sessions.items()
            if not s["is_child"]
        }
        return rows, models, prov

    def _workflow_rows(self, sessions: dict[str, dict]) -> list[Workflow]:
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
        return self.sort_workflows(rows)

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
        return self._timeline(workflow_id, s["prompts"], self._subtree_turns(workflow_id))

    @staticmethod
    def _timeline(owner: str, prompts: list[dict], turns: list[dict]) -> list[dict]:
        prompts = sorted(prompts, key=lambda p: p["ts"])
        out = []
        pi, cur_id, cur_title, cur_full = 0, "", "", ""
        for t in sorted(turns, key=lambda r: r["ts"]):
            while pi < len(prompts) and prompts[pi]["ts"] <= t["ts"]:
                cur_id = f"{owner}:{pi}"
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

    # ---- what filled the window ----------------------------------------------

    def supports_context(self, workflow_id: str) -> bool:
        s = self._parse().get(workflow_id)
        return bool(s and os.path.exists(os.path.join(s["dir"], CHAT_HISTORY)))

    def context_breakdown(self, workflow_id: str) -> list[dict]:
        """Estimated composition of the root's current model input (a lazy read).

        chat_history.jsonl is the message list Grok sends, compaction included, so it
        describes the window as it stands, not everything ever said. Unlike transcript
        harnesses it holds the system prompt, and tool_definitions.json the tool
        schemas, so those are counted too. Only token estimates leave this method.
        """
        s = self._parse().get(workflow_id)
        if not s:
            return []
        ctx: dict = {}
        prompts = {" ".join(p["title"].split()) for p in s["prompts"]}
        names: dict[str, str] = {}
        try:
            fh = open(os.path.join(s["dir"], CHAT_HISTORY), encoding="utf-8", errors="replace")
        except OSError:
            return []
        with fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                kind = rec.get("type")
                if kind == "system":
                    context_add(
                        ctx, "system prompt", "", est_tokens(_message_text(rec.get("content")))
                    )
                elif kind == "user":
                    # Grok wraps the typed prompt in injected context (environment,
                    # rules, reminders) inside one user message: split the two.
                    text = _message_text(rec.get("content"))
                    flat = " ".join(text.split())
                    typed = max((p for p in prompts if p and p in flat), key=len, default="")
                    context_add(ctx, "user prompts", "", est_tokens(typed))
                    rest = len(flat) - len(typed)
                    if rest > 0:
                        context_add(ctx, "injected context", "", est_tokens("x" * rest))
                elif kind == "assistant":
                    context_add(
                        ctx, "assistant text", "", est_tokens(_message_text(rec.get("content")))
                    )
                    calls = rec.get("tool_calls")
                    for call in calls if isinstance(calls, list) else []:
                        if not isinstance(call, dict):
                            continue
                        name = (
                            call.get("name") if isinstance(call.get("name"), str) else "(unknown)"
                        )
                        if isinstance(call.get("id"), str):
                            names[call["id"]] = name
                        args = call.get("arguments")
                        args = args if isinstance(args, str) else json.dumps(args)
                        context_add(ctx, "tool call params", name, est_tokens(args))
                elif kind == "tool_result":
                    call_id = rec.get("tool_call_id")
                    name = (
                        names.get(call_id, "(unknown)") if isinstance(call_id, str) else "(unknown)"
                    )
                    context_add(
                        ctx, "tool results", name, est_tokens(_message_text(rec.get("content")))
                    )
                elif kind == "reasoning":
                    summary = rec.get("summary")
                    text = "".join(
                        part.get("text") or ""
                        for part in (summary if isinstance(summary, list) else [])
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    )
                    context_add(ctx, "reasoning", "", est_tokens(text))
        tools = _read_json(os.path.join(s["dir"], "tool_definitions.json"))
        if isinstance(tools, list):
            for tool in tools:
                fn = tool.get("function") if isinstance(tool, dict) else None
                name = (
                    fn.get("name")
                    if isinstance(fn, dict) and isinstance(fn.get("name"), str)
                    else "(unknown)"
                )
                context_add(ctx, "tool definitions", name, est_tokens(json.dumps(tool)))
        return context_rows(ctx)

    # ---- one execution (the nested Subagents drill) ----------------------------

    def _node_session(self, root_id: str, node_id: str) -> dict | None:
        """The exact execution under exactly this root, or None: ownership is the
        parent chain from the node to the root, never a name or a sibling."""
        if self.demo or not isinstance(root_id, str) or not isinstance(node_id, str):
            return None
        sessions = self._subtree_sessions(root_id)
        if root_id not in sessions or node_id not in sessions:
            return None
        current, seen = node_id, set()
        while current != root_id:
            if current in seen or current not in sessions:
                return None
            seen.add(current)
            current = sessions[current]["parent_id"]
        return sessions[node_id]

    def node_prompt(self, workflow_id: str, node_id: str) -> str | None:
        """The task a subagent was spawned with, verbatim from its own log."""
        if node_id == workflow_id:
            return None
        s = self._node_session(workflow_id, node_id)
        if s is None or not s["prompts"]:
            return None
        return min(s["prompts"], key=lambda p: p["ts"])["title"]

    def node_timeline(self, root_id: str, node_id: str) -> list[dict] | None:
        """Own execution turns at depth 0, not the descendant-inclusive timeline."""
        s = self._node_session(root_id, node_id)
        if s is None:
            return None
        return self._timeline(node_id, s["prompts"], s["turns"])

    def node_turn_content(self, root_id: str, node_id: str, content_key: str | None = None) -> dict:
        s = self._node_session(root_id, node_id)
        if s is None:
            return {}
        keys = {t["content_key"] for t in s["turns"] if t.get("content_key")}
        if content_key is not None and content_key not in keys:
            return {}
        try:
            with open(os.path.join(s["dir"], UPDATES), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return {}
        trace = TraceContent(content_key)
        self._trace_session(s, text, trace)
        out = {key: events for key, events in trace.items() if key in keys}
        for events in out.values():
            for event in events:
                event.pop("_call", None)
        return out

    def supports_turns(self, workflow_id: str) -> bool:
        return True

    def _subtree_sessions(self, workflow_id: str) -> dict[str, dict]:
        if self._sessions is not None and workflow_id in self._sessions:
            sessions = self._sessions
            return {
                sid: sessions[sid]
                for sid in [workflow_id] + [k for k, _d in self._descendants(sessions, workflow_id)]
            }
        dirs, parents, metas = self._index()
        if workflow_id not in dirs:
            return {}
        wanted = self._subtree(workflow_id, dirs, parents)
        return self._parse_dirs({sid: dirs[sid] for sid in wanted}, dirs, parents, metas)

    def turn_content(
        self, workflow_id: str, content_key: str | None = None
    ) -> dict[str, list[dict]]:
        """Narration, readable thinking and tool calls with their results, per Turns row.

        Read lazily from each session's log; nothing here enters the accounting parse.
        Thinking is Grok's readable summary (the raw reasoning is encrypted).
        """
        trace = TraceContent(content_key)
        for s in self._subtree_sessions(workflow_id).values():
            try:
                with open(
                    os.path.join(s["dir"], UPDATES), encoding="utf-8", errors="replace"
                ) as fh:
                    text = fh.read()
            except OSError:
                continue
            self._trace_session(s, text, trace)
        for events in trace.values():
            for event in events:
                event.pop("_call", None)
        return dict(trace)

    def _trace_session(self, s: dict, text: str, trace: TraceContent) -> None:
        calls: dict[str, dict] = {}
        openings: set[tuple] = set()  # (tool call id, prompt id) already opened
        open_text: dict[str, dict] = {}  # content key -> the event chunks append to
        owned = {row.get("content_key") for row in s["turns"] if row.get("content_key")}
        for line in text.split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            params = rec.get("params") if isinstance(rec, dict) else None
            update = params.get("update") if isinstance(params, dict) else None
            if not isinstance(update, dict):
                continue
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            kind = update.get("sessionUpdate")
            ms = meta.get("agentTimestampMs") or _us_to_ms(rec.get("timestamp_us"))
            if kind == "tool_call_update":
                event = (
                    calls.get(update.get("toolCallId"))
                    if isinstance(update.get("toolCallId"), str)
                    else None
                )
                if event is None:
                    continue
                raw_input = update.get("rawInput")
                if raw_input and not event["args"] and not event["params"]:
                    # The opening record's rawInput is empty; the arguments follow here.
                    event["args"], event["params"] = trace.arguments(raw_input)
                status = str(update.get("status") or "").lower()
                if status:
                    event["status"] = {"completed": "completed", "failed": "error"}.get(
                        status, status
                    )
                parts = update.get("content")
                pieces = [
                    p["content"].get("text")
                    for p in (parts if isinstance(parts, list) else [])
                    if isinstance(p, dict) and isinstance(p.get("content"), dict)
                ]
                body = "\n".join(t for t in pieces if isinstance(t, str))
                if body:
                    event["output"], event["output_dropped"] = trace.clip(body, TRACE_OUTPUT_CAP)
                continue
            if kind not in ("agent_message_chunk", "agent_thought_chunk", "tool_call"):
                continue
            key = self._content_key(s, _stream_of(meta, ms))
            if kind == "tool_call" and isinstance(update.get("toolCallId"), str):
                # An id can come back after a resume. Its newest opening owns the later
                # updates, even when that opening is not collected: unbind the old one.
                if (update.get("toolCallId"), meta.get("promptId")) not in openings:
                    calls.pop(update.get("toolCallId"), None)
            # A fork replays its parent's log: only rows this session owns get a trace.
            if key not in owned or not trace.accepts(key):
                continue
            events = trace.setdefault(key, [])
            if kind == "tool_call":
                open_text.pop(key, None)
                call_id = update.get("toolCallId")
                opening = (call_id, meta.get("promptId"))
                # A replayed record repeats (id, prompt); a reused id has a new prompt.
                if (
                    not isinstance(call_id, str)
                    or opening in openings
                    or len(events) >= trace.event_limit
                ):
                    continue
                openings.add(opening)
                head, params_ = trace.arguments(update.get("rawInput"))
                event = {
                    "kind": "tool",
                    "name": update.get("title")
                    if isinstance(update.get("title"), str)
                    else "(unknown)",
                    "args": head,
                    "params": params_,
                    "output": "",
                    "output_dropped": 0,
                    "status": "",
                }
                events.append(event)
                calls[call_id] = event
                continue
            piece = _chunk_text(update)
            if not piece:
                continue
            flavour = "text" if kind == "agent_message_chunk" else "reasoning"
            current = open_text.get(key)
            if current is None or current["kind"] != flavour:
                if len(events) >= trace.event_limit:
                    continue
                current = {"kind": flavour, "_raw": ""}
                events.append(current)
                open_text[key] = current
            current["_raw"] += piece
        for events in trace.values():
            for event in events:
                if "_raw" in event:
                    event["text"], event["dropped"] = trace.clip(event.pop("_raw"), TRACE_TEXT_CAP)
        for key in [k for k, v in trace.items() if not v]:
            del trace[key]

    # ---- conversation reads -------------------------------------------------
    # A separate, fresh path for search, `y` copy and the MCP conversation tools: it
    # never touches the accounting parse, and nothing it reads is cached.

    def _conversation_tree(self, root_id: str) -> tuple[dict[str, str], dict]:
        """({sid: dir} of the root's tree, {sid: parent or None}) when root_id is a root."""
        from opentab.conversations.reader import ConversationError

        if not isinstance(root_id, str) or self._dir_of(root_id) is None:
            raise ConversationError("not_found", "The exact root session was not found.")
        dirs, parents, _metas = self._index()
        if self._walk_to_root(root_id, parents, dirs) != root_id:
            raise ConversationError("invalid_execution", "The session is a subagent, not a root.")
        members = self._subtree(root_id, dirs, parents)
        tree = {sid: (parents.get(sid) if sid != root_id else None) for sid in members}
        return {sid: dirs[sid] for sid in members}, tree

    def supports_conversation(self, sid: str) -> bool:
        return bool(not self.demo and isinstance(sid, str) and self._dir_of(sid))

    def conversation_manifest(self, root_id: str):
        from opentab.conversations.reader import ConversationError, source_manifest

        if self.demo:
            return None
        try:
            dirs, _tree = self._conversation_tree(root_id)
        except ConversationError:
            return None
        all_dirs = {os.path.basename(d): d for d in self._session_dirs()}
        paths = []
        for d in dirs.values():
            paths += [os.path.join(d, UPDATES), os.path.join(d, SUMMARY)]
            paths += glob.glob(os.path.join(glob.escape(d), "subagents", "*", "meta.json"))
            # A fork's read drops its replay only while its parent exists, so each fork
            # ancestor's summary is a dependency: deleting it changes the text returned
            # (and a missing file makes the manifest unknown, which forces a re-read).
            summary = _read_json(os.path.join(d, SUMMARY))
            parent, seen = (
                (summary.get("parent_session_id") if isinstance(summary, dict) else None),
                set(),
            )
            while isinstance(parent, str) and parent in all_dirs and parent not in seen:
                seen.add(parent)
                paths.append(os.path.join(all_dirs[parent], SUMMARY))
                up = _read_json(os.path.join(all_dirs[parent], SUMMARY))
                parent = up.get("parent_session_id") if isinstance(up, dict) else None
        return source_manifest([p for p in paths if os.path.exists(p)])

    def conversation_source(self, root_id: str, execution_id: str | None = None) -> dict:
        """The selected execution's own prompts and answers, one record per prompt and
        per model request (chunks joined), from its log as it stands now."""
        from opentab.conversations.reader import (
            ConversationError,
            execution_tree,
            finish_source,
            read_jsonl,
            source_key,
        )

        if self.demo:
            raise ConversationError("unavailable", "Conversation content is disabled in demo mode.")
        selected = root_id if execution_id is None else execution_id
        if not isinstance(selected, str) or not selected:
            raise ConversationError("invalid_execution", "An exact session ID is required.")
        dirs, tree = self._conversation_tree(root_id)
        executions = execution_tree(tree, root_id, selected)
        path = os.path.join(dirs[selected], UPDATES)
        summary = _read_json(os.path.join(dirs[selected], SUMMARY))
        summary = summary if isinstance(summary, dict) else {}
        fork_parent = summary.get("parent_session_id")
        forked_at = iso_to_epoch(str(summary.get("forked_at") or ""))
        all_dirs, _parents, _metas = self._index()
        cutoff_ms = (
            forked_at * 1000.0
            if isinstance(fork_parent, str) and fork_parent in all_dirs and forked_at
            else None
        )
        located, _digest, limitations = read_jsonl([path])
        limitations = list(limitations) + [
            "Prompts and answer text only; tool calls, tool results and thinking are omitted.",
            "An answer is one model request's text; a turn can hold several.",
            "User-role text is what the harness recorded as the prompt, not necessarily typed.",
        ]
        if cutoff_ms is not None:
            limitations.append("A fork's copy of its parent's history is omitted; read the parent.")
        origin = source_key(Path(path))
        records: list[dict] = []
        open_at: dict[tuple, dict] = {}
        for _path, line_no, rec in located:
            params = rec.get("params")
            update = params.get("update") if isinstance(params, dict) else None
            if not isinstance(update, dict):
                continue
            kind = update.get("sessionUpdate")
            if kind not in ("user_message_chunk", "agent_message_chunk"):
                continue
            if params.get("sessionId") != selected:
                raise ConversationError(
                    "ambiguous_execution", "A record has foreign session ownership."
                )
            piece = _chunk_text(update)
            if not piece:
                continue
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            ms = meta.get("agentTimestampMs")
            ms = ms if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None
            if cutoff_ms is not None and (ms is None or ms <= cutoff_ms):
                continue
            if kind == "user_message_chunk":
                umeta = update.get("_meta") if isinstance(update.get("_meta"), dict) else {}
                index = umeta.get("promptIndex")
                group = (
                    "user",
                    index if isinstance(index, int) and not isinstance(index, bool) else line_no,
                )
                role = "user"
            else:
                pid, start = _stream_of(meta, ms)
                group = ("assistant", pid, start if start is not None else line_no)
                role = "assistant"
            current = open_at.get(group)
            if current is None:
                # The first chunk's line is a stable anchor for as long as the log is
                # only appended to, which is how Grok writes it.
                mid = f"{selected}:{line_no}"
                record_id = "grok:" + mid
                current = {
                    "id": record_id,
                    "message_id": mid,
                    "record_id": mid,
                    "execution_id": selected,
                    "role": role,
                    "timestamp": ms,
                    "origin": "recorded-message",
                    "source": {"source_key": origin, "line": line_no},
                    "parts": [{"id": record_id + ":text", "text": ""}],
                }
                open_at[group] = current
                records.append(current)
            current["parts"][0]["text"] += piece
        return finish_source(
            records, selected, executions, limitations, "updates.jsonl: line", binding=origin
        )

    def supports_turn_content(self, workflow_id: str) -> bool:
        return any(row.get("content_key") for row in self._subtree_turns(workflow_id))

    def supports_context_curve(self, workflow_id: str) -> bool:
        # Only when every root turn was split into its requests by the shared log: an
        # aggregate row sums several prompts, so a curve (and the compaction markers
        # drawn from it) would be invented there. Codex makes the same call.
        s = self._parse().get(workflow_id)
        return bool(s and s.get("per_call"))

    def tool_breakdown(self, workflow_id: str) -> list[dict]:
        return tool_rows_from_turns(self._subtree_turns(workflow_id))

    def supports_tools(self, workflow_id: str) -> bool:
        return True

"""Codex CLI rollout backend."""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
from pathlib import Path
from typing import cast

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
    git_root,
    read_files_parallel,
    safe_int,
    tool_rows_from_turns,
)

# Codex's own ARCHIVED_SESSIONS_SUBDIR, a sibling of the sessions/ tree it moves into.
ARCHIVED_SUBDIR = "archived_sessions"


def codex_archive_dirs(sessions_dir: str) -> list[str]:
    """The archive beside a Codex sessions tree, if it exists -- else nothing.

    ``abspath`` first: ``--codex-dir sessions`` is a valid relative invocation from
    ~/.codex, and ``dirname`` of it is "", which would silently drop the sibling.
    Shared with ``sources`` so availability cannot disagree with what the store reads.
    """
    root = os.path.abspath(os.path.expanduser(sessions_dir or ""))
    archived = os.path.join(os.path.dirname(root), ARCHIVED_SUBDIR)
    if archived == root or not os.path.isdir(archived):
        return []
    return [archived]


RATE_LIMIT_TAIL_BYTES = 256 * 1024
RATE_LIMIT_FILES = 8
_RATE_LIMIT_NAMES = {300: "5h", 10080: "7d"}


def latest_codex_rate_limits(sessions_dir: str) -> dict | None:
    """The newest ChatGPT plan reading Codex logged, as a plans-shaped report.

    Codex writes ``token_count.rate_limits`` (5-hour and weekly percent, reset epoch,
    plan type) on every turn. Only the tails of the most recently modified rollouts are
    read, and only that numeric object leaves this function. ``None`` when no rollout
    carries one.
    """
    root = os.path.abspath(os.path.expanduser(sessions_dir or ""))
    if not os.path.isdir(root):
        return None
    files = sorted(
        glob.glob(os.path.join(root, "*", "*", "*", "rollout-*.jsonl")),
        key=lambda path: os.path.getmtime(path) if os.path.exists(path) else 0.0,
        reverse=True,
    )[:RATE_LIMIT_FILES]
    for path in files:
        try:
            with open(path, "rb") as fh:
                fh.seek(max(0, os.path.getsize(path) - RATE_LIMIT_TAIL_BYTES))
                tail = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in reversed(tail.splitlines()):
            if '"rate_limits"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue  # the tail's first line can be cut mid-record
            payload = record.get("payload") if isinstance(record, dict) else None
            limits = payload.get("rate_limits") if isinstance(payload, dict) else None
            report = _rate_limit_report(limits)
            if report is not None:
                report["plans"][0]["observed_at"] = str(record.get("timestamp") or "")
                return report
    return None


def _rate_limit_report(limits) -> dict | None:
    if not isinstance(limits, dict):
        return None
    out = []
    for key in ("primary", "secondary"):
        meter = limits.get(key)
        if not isinstance(meter, dict):
            continue
        name = _RATE_LIMIT_NAMES.get(meter.get("window_minutes"))
        pct = meter.get("used_percent")
        if name is None or isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        reset = meter.get("resets_at")
        out.append(
            {
                "limit": name,
                "used_pct": float(pct),
                "resets_at": reset if isinstance(reset, (int, float)) else None,
            }
        )
    if not out:
        return None
    tier = str(limits.get("plan_type") or "").strip().lower()
    return {"plans": [{"vendor": "ChatGPT", "tier": tier, "limits": out}]}


class CodexStore:
    """Read Codex CLI rollout transcripts.

    Usage is cumulative and duplicated: growth is a turn delta, equality an echo, and
    shrinkage a compaction reset. Inclusive input is split into uncached, cache-read,
    and cache-write tokens; reasoning remains inside output. Spawned rollouts fold into
    the parent thread's tree. Codex records no cost, so all usage remains unpriced.
    """

    records_cost = False  # cost is $0 until "$" reprices the (all-unpriced) tokens
    records_reasoning = True  # readable summaries when Codex does not leave them encrypted
    combined = False
    source_name = "Codex"

    def __init__(self, root_dir: str, args: argparse.Namespace):
        self.root_dir = root_dir
        self.args = args
        self.demo, self.demo_scale, self.demo_cats = demo_config(args)
        self._sessions: dict[str, dict] | None = None
        self._git_root_cache: dict[str, str] = {}
        self._head_meta_cache: dict[str, dict | None] = {}  # path -> head metadata
        self._conversation_catalog_cache = None

    @staticmethod
    def _new_acc() -> dict[str, int]:
        return {
            "runs": 0,
            "input": 0,  # uncached input (OpenAI input minus cache reads/writes)
            "output": 0,
            "reasoning": 0,  # folded into output; kept 0 so it is never priced twice
            "cache_read": 0,
            "cache_write": 0,
            "tokens_total": 0,
        }

    def _git_root(self, cwd: str) -> str:
        if cwd not in self._git_root_cache:
            self._git_root_cache[cwd] = git_root(cwd)
        return self._git_root_cache[cwd]

    @staticmethod
    def _id_from_name(path: str) -> str | None:
        # rollout-<timestamp>-<uuid>.jsonl -- the uuid is the session id (verified to
        # match session_meta.id), so the filename is a reliable key even for the rare
        # legacy file whose first record is an unwrapped session-meta blob.
        m = re.search(
            r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
            os.path.basename(path),
        )
        return m.group(1) if m else None

    @staticmethod
    def _new_session() -> dict:
        return {
            "cwd": None,
            "ts_min": None,
            "ts_max": None,
            "ts_meta": None,  # session_meta.timestamp, preferred for created_at
            "title_prompt": None,
            "models": {},  # model_name -> acc (a session's own usage; trees fold later)
            "turns": [],  # one per accepted token_count delta, for the Turns tab
            "prompts": [],  # user_message events, for the Turns tab's ▸ grouping
            "event_ts": [],  # every record's raw ISO ts, for worked_seconds
            "parent_id": None,  # ThreadSpawn.parent_thread_id for a spawned thread
            "parent_ids": set(),  # all observed ownership claims, for exact content reads
            "agent": None,  # the spawned thread's nickname/role, for the tree label
        }

    @staticmethod
    def _spawn_source(src) -> tuple[str, str] | None:
        # session_meta.source for a thread Codex spawned as a subagent (its
        # collab / multi-agent mode): serde's external tagging of
        # SessionSource::SubAgent(SubAgentSource::ThreadSpawn{..}) gives
        #   {"subagent": {"thread_spawn": {"parent_thread_id": ...,
        #                 "agent_nickname"/"agent_role": ...}}}
        # -> (parent thread id, agent label). Review/compact subagents
        # ({"subagent": "review"}) carry no parent id and stay standalone roots.
        sub = src.get("subagent") if isinstance(src, dict) else None
        spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
        parent = spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
        if not parent:
            return None
        spawn = cast(dict, spawn)
        agent = spawn.get("agent_nickname") or spawn.get("agent_role") or "subagent"
        return str(parent), str(agent)

    def cache_inputs(self) -> list[str]:
        return self._files()

    def _roots(self) -> list[str]:
        """The sessions tree, plus the sibling archive Codex moves a thread into.

        Archiving a thread MOVES its rollout out of ``sessions/`` into
        ``<codex home>/archived_sessions/`` (flat, same filename) rather than deleting
        it, so scanning only the sessions tree drops an archived session's spend from
        every view while Codex still has the file.
        """
        return [self.root_dir] + codex_archive_dirs(self.root_dir)

    def _scan(self, pattern: str) -> list[str]:
        """Glob every root, keeping one path per rollout FILENAME, live copy first.

        Per-turn usage is a delta off each file's own cumulative counter, so the same
        rollout read twice adds its tokens twice (measured: 1,100 -> 2,200). A copy in
        both trees is not something Codex produces -- archiving is a rename, and its
        rollback renames back -- but a restored backup is, and the filename carries the
        timestamp and the session id, so it is an exact key. A resumed session's second
        rollout has a different timestamp and is kept.
        """
        seen: dict[str, str] = {}
        for root in self._roots():
            for path in glob.glob(os.path.join(root, "**", pattern), recursive=True):
                seen.setdefault(os.path.basename(path), path)
        return list(seen.values())

    def _files(self) -> list[str]:
        return self._scan("*.jsonl")

    def _session_files(self, session_id: str) -> list[str]:
        # A session's rollout is rollout-<timestamp>-<uuid>.jsonl somewhere in the
        # YYYY/MM/DD tree; glob for the uuid so an id resolves without a parse.
        return self._scan("*" + glob.escape(session_id) + ".jsonl")

    @classmethod
    def _conversation_metadata(cls, record):
        if not isinstance(record, dict):
            return None
        typ = record.get("type")
        meta = (
            record.get("payload")
            if typ == "session_meta"
            else (record if typ is None and "git" in record else None)
        )
        if not isinstance(meta, dict) or not isinstance(meta.get("id"), str) or not meta["id"]:
            return None
        spawn = cls._spawn_source(meta.get("source"))
        return meta["id"], spawn[0] if spawn else None

    @staticmethod
    def _conversation_stamp(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def _read_conversation_head(self, name):
        head = head_hash = before = None
        try:
            with Path(name).open("rb") as fh:
                before = self._conversation_stamp(os.fstat(fh.fileno()))
                remaining = 65536
                while remaining:
                    line = fh.readline(remaining + 1)
                    if not line or len(line) > remaining:
                        break
                    remaining -= len(line)
                    try:
                        record = json.loads(line.decode("utf-8"))
                        head = self._conversation_metadata(record)
                    except (ValueError, RecursionError):
                        continue
                    if head is not None:
                        head_hash = hashlib.sha256(line).hexdigest()
                        break
                    if isinstance(record, dict) and record.get("type") == "session_meta":
                        break
        except OSError:
            pass
        return head, head_hash, before

    def _conversation_catalog(self):
        from opentab.conversations.reader import source_key

        paths = sorted({os.path.abspath(name) for name in self._files()})
        heads, hashes, stamps, sessions = {}, {}, {}, {}
        for name in paths:
            head, hashes[name], stamps[name] = self._read_conversation_head(name)
            heads[name] = head
            if head is not None:
                sid, parent = head
                session = sessions.setdefault(sid, {"paths": [], "parents": set()})
                session["paths"].append(Path(name))
                session["parents"].add(parent)
        final_paths = sorted({os.path.abspath(name) for name in self._files()})
        final_stamps = {}
        try:
            final_stamps = {name: self._conversation_stamp(os.stat(name)) for name in final_paths}
        except OSError:
            pass
        valid = paths == final_paths and all(
            stamps.get(name) is not None and stamps[name] == final_stamps.get(name)
            for name in paths
        )
        return {
            "paths": paths,
            "heads": heads,
            "hashes": hashes,
            "stamps": stamps,
            "sessions": sessions,
            "files_manifest": [
                [source_key(Path(name)), *final_stamps[name]] for name in final_paths
            ]
            if valid
            else None,
            "valid": valid,
        }

    def prepare_conversation_refresh(self):
        self._conversation_catalog_cache = self._conversation_catalog()

    def finish_conversation_refresh(self):
        self._conversation_catalog_cache = None

    def conversation_manifest(self, root_id: str):
        from opentab.conversations.reader import source_key

        catalog = self._conversation_catalog_cache or self._conversation_catalog()
        if not catalog["valid"]:
            return None
        heads, hashes, sessions = catalog["heads"], catalog["hashes"], catalog["sessions"]
        if root_id not in sessions:
            return None
        ancestors, current, seen = set(), root_id, set()
        while current in sessions and current not in seen:
            seen.add(current)
            parents = sessions[current]["parents"]
            if len(parents) != 1:
                return None
            ancestors.add(current)
            current = next(iter(parents))
        if current:
            # A filename candidate for a missing ancestor can change ownership proof.
            ancestors.add(current)
        descendants = {root_id}
        while True:
            added = {head[0] for head in heads.values() if head and head[1] in descendants}
            if added <= descendants:
                break
            descendants.update(added)
        relevant = descendants | ancestors
        rows = []
        for name, head in sorted(heads.items()):
            if (head and head[0] in relevant) or (
                head is None and any(name.endswith(sid + ".jsonl") for sid in relevant)
            ):
                stamp = catalog["stamps"].get(name)
                if stamp is None:
                    return None
                stable_head = list(head) if head is not None else None
                rows.append([source_key(Path(name)), stable_head, hashes.get(name), *stamp])
        return rows

    def supports_conversation(self, sid: str) -> bool:
        """Static format capability, not a probe of retained history or usage."""
        return not self.demo

    def conversation_source(self, root_id: str, execution_id: str | None = None) -> dict:
        """Read original text occurrences for exactly one metadata-owned execution.

        Accounting's pending events and token-count boundaries deliberately play no
        part here. Only the selected execution's text is retained. Other heads
        establish addressing; required ancestors get a streaming metadata-only scan.
        """
        from opentab.conversations.reader import (
            MAX_LINE_BYTES,
            MAX_SOURCE_BYTES,
            ConversationError,
            read_jsonl,
            source_key,
        )

        if self.demo:
            raise ConversationError("unsupported", "Conversation content is disabled in demo mode.")
        selected = root_id if execution_id is None else execution_id
        if (
            not isinstance(root_id, str)
            or not root_id
            or not isinstance(selected, str)
            or not selected
        ):
            raise ConversationError("invalid_execution", "An exact session ID is required.")

        metadata = self._conversation_metadata
        fingerprint = self._conversation_stamp
        # A refresh reuses one global head/ownership scan across every selected root.
        catalog = self._conversation_catalog_cache or self._conversation_catalog()
        if not catalog["valid"]:
            if catalog is self._conversation_catalog_cache:
                self._conversation_catalog_cache = None
            # Disable shared-head reuse, then let the original per-root postscan decide
            # whether the instability was relevant to this root.
        paths = catalog["paths"]
        requested = {
            sid: {name for name in paths if name.endswith(sid + ".jsonl")}
            for sid in {root_id, selected}
        }
        heads = catalog["heads"]
        head_hashes = catalog["hashes"]
        stamps = catalog["stamps"]
        sessions = catalog["sessions"]
        limitations = [
            "Only user and assistant text is included; tools, reasoning, and attachments are omitted.",
            "Prompt events and model-input echoes are separate representations, not deduplicated messages.",
            "Same-name rollout copies use the live tree first, then the first discovered copy; other copies are not read.",
            "Distinct resumed rollouts are retained in filename/path order; replayed text is not deduplicated.",
            "Execution discovery requires session metadata within the first 64 KiB; unidentifiable files are not addressable.",
        ]

        if any(stamps[name] is None for name in paths):
            limitations.append(
                "Some rollout metadata could not be read; execution discovery may be incomplete."
            )

        for sid, candidates in requested.items():
            if any(heads.get(name) is None for name in candidates):
                raise ConversationError(
                    "source_unavailable", "Rollout metadata does not verify the requested session."
                )
            if any(heads[name][0] != sid for name in candidates):
                limitations.append(
                    "Filename candidates with a different metadata session ID are excluded."
                )
            if sid not in sessions:
                raise ConversationError(
                    "source_unavailable", "The requested session has no readable rollout metadata."
                )

        unidentified = [name for name, head in heads.items() if head is None]

        def incomplete(sid):
            return any(name.endswith(sid + ".jsonl") for name in unidentified)

        def owned(sid):
            current, seen = sid, set()
            while current in sessions and current not in seen:
                seen.add(current)
                parents = sessions[current]["parents"]
                if len(parents) != 1 or incomplete(current):
                    return False
                if current == root_id:
                    return True
                current = next(iter(parents))
            return False

        # An anchor can itself be an execution, but never one in a corrupt cycle
        # or one whose resumed metadata makes its ancestry ambiguous.
        current, seen = root_id, set()
        while current in sessions:
            parents = sessions[current]["parents"]
            if current in seen or len(parents) != 1 or incomplete(current):
                raise ConversationError(
                    "invalid_execution", "Session ownership is cyclic or conflicting."
                )
            seen.add(current)
            current = next(iter(parents))
        ancestors = seen | ({current} if current else set())
        if not owned(selected):
            raise ConversationError(
                "invalid_execution",
                "The selected execution is not unambiguously owned by this root.",
            )
        current = selected
        while current != root_id:
            current = next(iter(sessions[current]["parents"]))
            ancestors.add(current)
        ancestor_paths = sorted(
            path
            for sid in ancestors
            if sid != selected and sid in sessions
            for path in sessions[sid]["paths"]
        )

        def validate_ancestry(code):
            # A head authorizes discovery, not descendant content access: later
            # session_meta records in the same ancestor must agree too. Stream
            # only this authorization chain and retain no message bodies or hashes.
            total = 0
            try:
                for path in ancestor_paths:
                    found = False
                    with path.open("rb") as stream:
                        initial = fingerprint(os.fstat(stream.fileno()))
                        if total + initial[2] > MAX_SOURCE_BYTES:
                            raise ConversationError(
                                "conversation_too_large", "Ancestry sources exceed the read budget."
                            )
                        while True:
                            line = stream.readline(MAX_LINE_BYTES + 1)
                            if not line:
                                break
                            total += len(line)
                            if len(line) > MAX_LINE_BYTES or total > MAX_SOURCE_BYTES:
                                raise ConversationError(
                                    "conversation_too_large",
                                    "Ancestry records exceed the read budget.",
                                )
                            if not line.strip():
                                continue
                            try:
                                record = json.loads(line)
                                if not isinstance(record, dict):
                                    raise ValueError
                            except (ValueError, UnicodeError, RecursionError):
                                limitations.append("malformed_jsonl_records_skipped")
                                continue
                            if record.get("type") == "session_meta" or (
                                record.get("type") is None and "git" in record
                            ):
                                if metadata(record) != heads[str(path)]:
                                    raise ConversationError(
                                        code, "Ancestor rollout metadata is conflicting."
                                    )
                                found = True
                        if (
                            fingerprint(os.fstat(stream.fileno())) != initial
                            or fingerprint(path.stat()) != initial
                        ):
                            raise ConversationError(
                                "source_changed", "Ancestry source changed during the read; retry."
                            )
                    if not found:
                        raise ConversationError(code, "Ancestor rollout metadata is unavailable.")
            except OSError:
                raise ConversationError(
                    "source_unavailable", "An ancestor source is missing or unreadable."
                ) from None

        validate_ancestry("invalid_execution")
        executions = [
            {"id": sid, "parent_id": next(iter(sessions[sid]["parents"]))}
            for sid in [root_id] + sorted(sid for sid in sessions if sid != root_id and owned(sid))
        ]
        if any(len(session["parents"]) != 1 for session in sessions.values()):
            limitations.append(
                "Executions with conflicting ownership metadata are not addressable."
            )

        def ownership_heads(all_heads, hashes):
            # Include all copies of candidate descendants, even conflicting ones:
            # a changed claim could admit or remove a declared execution. Ancestors
            # validate the anchor but do not pull their other children into scope.
            descendants = {root_id}
            while True:
                added = {head[0] for head in all_heads.values() if head and head[1] in descendants}
                if added <= descendants:
                    break
                descendants.update(added)
            relevant = descendants | ancestors | {selected}
            return [
                [source_key(Path(name)), head, hashes.get(name)]
                for name, head in sorted(all_heads.items())
                if (head and head[0] in relevant)
                or (head is None and any(name.endswith(sid + ".jsonl") for sid in relevant))
            ]

        ownership = ownership_heads(heads, head_hashes)
        chosen = sorted(sessions[selected]["paths"], key=lambda p: (p.name, str(p)))
        located, snapshot, warnings = read_jsonl(chosen)
        limitations.extend(warnings)
        verified = set()
        records = []
        for path, line, record in located:
            meta = metadata(record)
            if isinstance(record, dict) and record.get("type") == "session_meta" and meta is None:
                raise ConversationError(
                    "source_unavailable", "Selected rollout session metadata is invalid."
                )
            if meta is not None:
                if meta != (selected, next(iter(sessions[selected]["parents"]))):
                    raise ConversationError(
                        "invalid_execution", "Selected rollout metadata is conflicting."
                    )
                verified.add(path)
            if not isinstance(record, dict):
                continue
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            typ, kind = record.get("type"), payload.get("type")
            message = payload
            if (
                typ == "response_item"
                and kind == "message"
                and payload.get("role") in ("user", "assistant")
            ):
                role = payload["role"]
                origin = "recorded-message" if role == "assistant" else "model-input"
                content = payload.get("content")
                text_types = (
                    ("output_text", "text") if role == "assistant" else ("input_text", "text")
                )
            elif typ == "event_msg" and kind == "user_message":
                role, origin = "user", "prompt-event"
                content = [{"type": "text", "text": payload.get("message")}]
                text_types = ("text",)
            elif typ == "event_msg" and kind == "item_completed":
                message = payload.get("item")
                if not isinstance(message, dict) or message.get("type") != "UserMessage":
                    continue
                role, origin = "user", "prompt-event"
                content, text_types = message.get("content"), ("text",)
            else:
                continue
            parts = [
                {"id": str(index), "text": block["text"], "source": {"block_index": index}}
                for index, block in enumerate(content if isinstance(content, list) else [])
                if isinstance(block, dict)
                and block.get("type") in text_types
                and isinstance(block.get("text"), str)
            ]
            if not parts:
                continue
            key = source_key(path)
            records.append(
                {
                    "id": f"cx:{key}:{line}",
                    "message_id": message.get("id")
                    if message.get("id") is not None
                    else f"line:{line}",
                    "record_id": record.get("id"),
                    "parent_id": record.get("parent_id"),
                    "execution_id": selected,
                    "role": role,
                    "timestamp": record.get("timestamp"),
                    "origin": origin,
                    "source": {"source_id": key, "file": path.name, "line": line},
                    "parts": parts,
                }
            )
        if verified != set(chosen):
            raise ConversationError(
                "source_unavailable", "Selected rollouts lack valid session metadata."
            )
        # Other sessions can keep streaming. Recheck their head claims to discover
        # new descendants/resumed copies, not their content fingerprints. Only the
        # selected execution's full source contents must remain unchanged.
        validate_ancestry("source_changed")
        fresh_heads, fresh_hashes = {}, {}
        if self._conversation_catalog_cache is not None:
            current_files = sorted({os.path.abspath(name) for name in self._files()})
            from opentab.conversations.reader import source_manifest

            if source_manifest(current_files) == catalog["files_manifest"]:
                fresh_heads, fresh_hashes = heads, head_hashes
            else:
                self._conversation_catalog_cache = None
        if not fresh_heads:
            for name in sorted({os.path.abspath(name) for name in self._files()}):
                fresh_heads[name], fresh_hashes[name], _stamp = self._read_conversation_head(name)
        try:
            changed = ownership_heads(fresh_heads, fresh_hashes) != ownership or any(
                fingerprint(path.stat()) != stamps[str(path)] for path in chosen
            )
        except OSError:
            changed = True
        if changed:
            raise ConversationError(
                "source_changed", "Conversation sources changed during the read; retry."
            )
        binding = [
            snapshot,
            root_id,
            selected,
            executions,
            ownership,
        ]
        return {
            "records": records,
            "snapshot": hashlib.sha256(
                json.dumps(binding, sort_keys=True).encode("utf-8")
            ).hexdigest(),
            "execution_id": selected,
            "executions": executions,
            "limitations": list(dict.fromkeys(limitations)),
            "ordering": "rollout filename/path order, then physical line and content block order; not global timestamp order",
        }

    def _head_meta(self, path: str) -> dict | None:
        # The session_meta at a rollout's head (or the rare legacy bare blob --
        # _parse_file's two shapes) without parsing the file: {id, cwd, parent_id,
        # agent}, the currency of the --status trio. cwd can be missing from the
        # meta and appear on the first turn_context instead, so scanning continues
        # (within the byte budget) until one supplies it. Memoized per path: one
        # status call touches the same heads from recent_roots, root_of, and
        # status_nodes.
        if path in self._head_meta_cache:
            return self._head_meta_cache[path]
        meta = None
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                remaining = 65536
                while remaining > 0:
                    line = fh.readline()
                    if not line:
                        break
                    remaining -= len(line)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(o, dict):
                        continue
                    typ = o.get("type")
                    p = o.get("payload") if isinstance(o.get("payload"), dict) else None
                    m = p if typ == "session_meta" else (o if typ is None and "git" in o else None)
                    if m is not None and meta is None:
                        spawn = self._spawn_source(m.get("source"))
                        meta = {
                            "id": m.get("id"),
                            "cwd": m.get("cwd"),
                            "parent_id": spawn[0] if spawn else None,
                            "agent": spawn[1] if spawn else None,
                        }
                        if meta["cwd"]:
                            break
                    elif meta is not None and typ == "turn_context" and p and p.get("cwd"):
                        meta["cwd"] = p["cwd"]
                        break
        except OSError:
            pass
        self._head_meta_cache[path] = meta
        return meta

    def _walk_root(self, session_id: str) -> str | None:
        # Resolve a session id to the root of its spawned-thread tree by following
        # session_meta parent ids while the parent's rollout exists on disk (an
        # orphaned child stays its own root, matching _link_subagents). None when
        # the id has no rollout at all -- the cheap membership answer the --status
        # backend probe relies on.
        paths = self._session_files(session_id)
        if not paths:
            return None
        cur, seen = session_id, {session_id}
        while True:
            meta = None
            for path in paths:
                meta = self._head_meta(path)
                if meta:
                    break
            pid = (meta or {}).get("parent_id")
            if not pid or pid in seen:
                return cur
            paths = self._session_files(pid)
            if not paths:
                return cur  # parent rollout deleted or in another dir -> child stands alone
            seen.add(pid)
            cur = pid

    def _parse(self, *, include_empty: bool = False) -> dict[str, dict]:
        if self._sessions is not None and not include_empty:
            return self._sessions
        sessions: dict[str, dict] = {}
        for path, text in read_files_parallel(self._files()):
            self._parse_file(path, text.split("\n"), sessions)
        for sid, s in sessions.items():
            self._finalize(sid, s)
        if include_empty:
            # Content remains readable before a child records any usage.
            self._link_subagents(sessions)
            return sessions
        # Drop sessions with no recorded token usage (legacy rollouts, aborted runs):
        # they would only add a pile of $0 / 0-token rows to a spend browser.
        self._sessions = {sid: s for sid, s in sessions.items() if s["model_rows"]}
        self._link_subagents(self._sessions)
        return self._sessions

    def _link_subagents(self, sessions: dict[str, dict]) -> None:
        # Fold spawned threads (collab / multi-agent mode) under their parent: a
        # child rollout is its own file whose session_meta carries the parent
        # thread id (_spawn_source). Children leave the top-level workflows list;
        # each root's model_rows are rebuilt to cover the whole subtree (total)
        # while the root_* splits keep the root's own usage -- the ClaudeStore
        # root-vs-total accounting. A child whose parent isn't on disk (deleted,
        # different --codex-dir) stays a standalone root.
        for s in sessions.values():
            s["children"] = []
            s["is_child"] = False
        for sid, s in sessions.items():
            pid = s["parent_id"]
            if pid and pid != sid and pid in sessions:
                sessions[pid]["children"].append(sid)
                s["is_child"] = True
        for sid, s in sessions.items():
            if s["is_child"] or not s["children"]:
                continue  # a child, or a flat root whose _finalize rows already fit
            self._fold_tree_rows(sid, s, sessions)

    @staticmethod
    def _descendants(sessions: dict[str, dict], sid: str) -> list[tuple[str, int]]:
        # (child sid, depth) breadth-first below sid; a cycle (corrupt metadata)
        # is cut by the seen-set rather than looping.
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

    def _fold_tree_rows(self, sid: str, s: dict, sessions: dict[str, dict]) -> None:
        # Rebuild the root's model_rows so `total` covers root + every descendant
        # while `root_*` keeps only the root's own usage (all of it unpriced --
        # Codex records no cost -- so unpriced_* mirrors total and root_unpriced_*
        # the root's own share, exactly like ClaudeStore._finalize).
        total: dict[str, dict] = {}
        own: dict[str, dict] = {}

        def add(bucket: dict[str, dict], model: str, acc: dict) -> None:
            t = bucket.setdefault(model, self._new_acc())
            for k in t:
                t[k] += acc[k]

        for model, acc in s["models"].items():
            add(total, model, acc)
            add(own, model, acc)
        for child, _depth in self._descendants(sessions, sid):
            for model, acc in sessions[child]["models"].items():
                add(total, model, acc)
        rows: list[dict] = []
        for model, acc in total.items():
            r = own.get(model, self._new_acc())
            rows.append(
                {
                    "root_id": sid,
                    "model_name": model,
                    "runs": acc["runs"],
                    "cost": 0.0,
                    "root_cost": 0.0,
                    "tokens_total": acc["tokens_total"],
                    "input": acc["input"],
                    "reasoning": acc["reasoning"],
                    "cache_read": acc["cache_read"],
                    "cache_write": acc["cache_write"],
                    "output": acc["output"],
                    "unpriced_input": acc["input"],
                    "unpriced_reasoning": acc["reasoning"],
                    "unpriced_cache_read": acc["cache_read"],
                    "unpriced_cache_write": acc["cache_write"],
                    "unpriced_output": acc["output"],
                    "root_unpriced_input": r["input"],
                    "root_unpriced_reasoning": r["reasoning"],
                    "root_unpriced_cache_read": r["cache_read"],
                    "root_unpriced_cache_write": r["cache_write"],
                    "root_unpriced_output": r["output"],
                }
            )
        turns = list(s["turns"])
        for child, depth in self._descendants(sessions, sid):
            turns.extend({**t, "depth": depth} for t in sessions[child]["turns"])
        attach_pricing(rows, turns, per_request=False)
        s["model_rows"] = rows
        s["unpriced_tokens"] = sum(r["tokens_total"] for r in rows)

    @staticmethod
    def _trace_output(value) -> str:
        """Flatten one Responses API tool output without retaining binary payloads."""
        if isinstance(value, str):
            return value
        if not isinstance(value, list):
            if value is None:
                return ""
            try:
                return json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                return str(value)
        parts = []
        for item in value:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            kind = item.get("type")
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
            elif kind in ("input_image", "image"):
                parts.append("(image)")
            elif kind in ("input_audio", "audio"):
                parts.append("(audio)")
            else:
                try:
                    parts.append(json.dumps(item, ensure_ascii=False))
                except (TypeError, ValueError):
                    parts.append(str(item))
        return "\n".join(parts)

    def _parse_file(
        self,
        path: str,
        lines: list[str],
        sessions: dict[str, dict],
        trace: TraceContent | None = None,
    ) -> None:
        sid = self._id_from_name(path)
        s = sessions.setdefault(sid, self._new_session()) if sid else None
        cur_model: str | None = None
        cur_effort = ""  # the reasoning effort turn_context last put in force
        # cumulative (input, output, cache read, total, cache write) seen so far
        prev = (0, 0, 0, 0, 0)
        pending_tools: list[str] = []  # tool calls since the last accepted turn delta
        pending_events: list[dict] = []
        pending_has_text = pending_has_reasoning = False
        trace_at: dict[str, dict] = {}
        accepted_turns = 0
        trace_prefix = os.path.basename(path)
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if not isinstance(o, dict):
                continue  # `[]` / `"x"` / `0` parse fine; .get() would kill the backend
            typ = o.get("type")
            p = o.get("payload") if isinstance(o.get("payload"), dict) else None
            # session metadata: wrapped (type session_meta) or a rare legacy file
            # whose first record is the bare {id, timestamp, git, ...} blob.
            meta = p if typ == "session_meta" else (o if typ is None and "git" in o else None)
            if meta is not None:
                if s is None and meta.get("id"):
                    sid = meta["id"]
                    s = sessions.setdefault(sid, self._new_session())
                if s is not None:
                    if meta.get("cwd") and not s["cwd"]:
                        s["cwd"] = meta["cwd"]
                    if meta.get("timestamp") and not s["ts_meta"]:
                        s["ts_meta"] = meta["timestamp"]
                    spawn = self._spawn_source(meta.get("source"))
                    s["parent_ids"].add(spawn[0] if spawn else None)
                    if s["parent_id"] is None:
                        if spawn:
                            s["parent_id"], s["agent"] = spawn
            if s is None:
                continue  # nothing to attribute usage to yet
            ts = o.get("timestamp")
            if ts and (s["ts_min"] is None or ts < s["ts_min"]):
                s["ts_min"] = ts
            if ts and (s["ts_max"] is None or ts > s["ts_max"]):
                s["ts_max"] = ts  # ISO strings order lexicographically
            if ts:
                s["event_ts"].append(ts)  # an activity point for worked_seconds
            if p is None:
                continue
            item_type = p.get("type")
            collect = (
                trace is not None
                and trace.accepts(f"{trace_prefix}:{accepted_turns + 1}")
                and len(pending_events) < trace.event_limit
            )
            if typ == "turn_context":
                if p.get("model"):
                    cur_model = p["model"]
                # Codex writes a turn_context per turn, so effort is a genuinely running
                # value: measured on 138 rollouts, one of them switched mid-session.
                if isinstance(p.get("effort"), str):
                    cur_effort = p["effort"]
                if p.get("cwd") and not s["cwd"]:
                    s["cwd"] = p["cwd"]
            elif typ == "response_item" and item_type in (
                "function_call",
                "custom_tool_call",
                "local_shell_call",
                "tool_search_call",
            ):
                # A tool call belongs to the turn whose token_count closes it; queue
                # it for the next accepted delta (the duplicate echo doesn't consume).
                name = p.get("name") or {
                    "local_shell_call": "shell",
                    "tool_search_call": "tool_search",
                }.get(item_type, item_type)
                pending_tools.append(name)
                if trace is not None:
                    trace_at.pop(p.get("call_id"), None)
                if collect:
                    args = {
                        "function_call": p.get("arguments"),
                        "custom_tool_call": p.get("input"),
                        "local_shell_call": p.get("action"),
                        "tool_search_call": p.get("arguments"),
                    }.get(item_type)
                    head, params = trace.arguments(args)
                    event = {
                        "kind": "tool",
                        "name": name,
                        "args": head,
                        "params": params,
                        "output": "",
                        "output_dropped": 0,
                    }
                    pending_events.append(event)
                    if p.get("call_id"):
                        trace_at[p["call_id"]] = event
            elif typ == "response_item" and item_type in (
                "function_call_output",
                "custom_tool_call_output",
                "tool_search_output",
            ):
                event = trace_at.pop(p.get("call_id"), None) if trace is not None else None
                if event is not None:
                    raw = p.get("tools") if item_type == "tool_search_output" else p.get("output")
                    output, dropped = trace.clip(self._trace_output(raw), TRACE_OUTPUT_CAP)
                    event["output"] = output
                    event["output_dropped"] = dropped
            elif typ == "response_item" and item_type == "message" and p.get("role") == "assistant":
                content = p.get("content")
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict) or block.get("type") != "output_text":
                        continue
                    raw = block.get("text")
                    if isinstance(raw, str) and raw.strip():
                        pending_has_text = True
                    if collect and len(pending_events) < trace.event_limit:
                        text, dropped = trace.clip(raw, TRACE_TEXT_CAP)
                        if text:
                            pending_events.append(
                                {"kind": "text", "text": text, "dropped": dropped}
                            )
            elif typ == "response_item" and item_type == "reasoning":
                blocks = []
                for field in ("summary", "content"):
                    value = p.get(field)
                    if isinstance(value, list):
                        blocks.extend(value)
                for block in blocks:
                    if not isinstance(block, dict) or block.get("type") not in (
                        "summary_text",
                        "reasoning_text",
                        "text",
                    ):
                        continue
                    raw = block.get("text")
                    if isinstance(raw, str) and raw.strip():
                        pending_has_reasoning = True
                    if collect and len(pending_events) < trace.event_limit:
                        text, dropped = trace.clip(raw, TRACE_TEXT_CAP)
                        if text:
                            pending_events.append(
                                {"kind": "reasoning", "text": text, "dropped": dropped}
                            )
            elif typ == "event_msg" and item_type in ("user_message", "item_completed"):
                txt = p.get("message")
                if item_type == "item_completed":
                    # Newer Codex emits UserMessage items instead of user_message.
                    # Do not use response_item user messages: they include injected
                    # environment/plugin instructions as well as prompt echoes.
                    item = p.get("item")
                    if not isinstance(item, dict) or item.get("type") != "UserMessage":
                        continue
                    content = item.get("content")
                    if not isinstance(content, list):
                        continue
                    txt = "\n".join(
                        block["text"]
                        for block in content
                        if isinstance(block, dict)
                        and block.get("type") == "text"
                        and isinstance(block.get("text"), str)
                    )
                if isinstance(txt, str) and txt.strip():
                    # First user prompt = title, collapsed to fit one table line.
                    if not s["title_prompt"]:
                        s["title_prompt"] = " ".join(txt.split())[:80]
                    # Every prompt is kept (raw, line breaks intact) for the Turns
                    # tab's ▸ grouping; the record timestamp doubles as its id.
                    s["prompts"].append({"ts": ts or "", "id": ts or txt, "title": txt})
            elif typ == "event_msg" and item_type == "token_count":
                before = len(s["turns"])
                next_prev = self._apply_token_count(
                    s, p.get("info"), cur_model, prev, ts, pending_tools, cur_effort
                )
                if len(s["turns"]) > before:
                    accepted_turns += 1
                    key = f"{os.path.basename(path)}:{accepted_turns}"
                    s["turns"][-1].update(
                        content_key=key,
                        has_text=pending_has_text,
                        has_reasoning=pending_has_reasoning,
                    )
                    if trace is not None and pending_events:
                        trace[key] = pending_events
                    pending_events = []
                    pending_has_text = pending_has_reasoning = False
                prev = next_prev

    @staticmethod
    def _int(value) -> int:
        # A usage field is whatever the rollout says it is, and a bare int() takes the
        # WHOLE backend down on a string, a nested object, or a number JSON allows and
        # float cannot hold. util.safe_int is the one rule the file backends coerce
        # through.
        return safe_int(value)

    # The cumulative components of `total_token_usage`, in the order `prev` holds them.
    # Keep total at index 3: it drives the established growth/reset/echo state machine.
    _USAGE_FIELDS = (
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "total_tokens",
        "cache_write_input_tokens",
    )

    @classmethod
    def _cumulative(cls, value) -> int | None:
        """One cumulative component as a trustworthy count, or None to distrust it.

        `safe_int` cannot answer this on its own: its 0 covers both a field that is
        genuinely 0 and one that is a word, a nested object, an inf or a 400-digit
        integer. Everywhere else that conflation is harmless -- here the value becomes a
        cumulative BASELINE for every later turn, so the two have to be told apart (see
        _apply_token_count). Hence a whole coercion of its own rather than a "did
        safe_int give up?" predicate beside it: the predicate had to re-guess what
        safe_int had done, and guessed wrong three ways -- JSON `false` and `null` both
        collapsed to a valid 0, and a fractional 1.5 silently truncated to 1.

        Measured against the real corpus (3,408 token_count records over 171 rollouts):
        every one carries all four components as plain ints, so none of the shapes
        rejected here is something Codex writes. A MISSING key is the one exception and
        stays a valid 0 -- absence is how an older schema differs, and rejecting it
        would drop a whole session's usage over a field that was never there.
        """
        if value is None or isinstance(value, bool):
            return None  # JSON null / true / false are not counts
        try:
            num = float(value)  # an int, a float, or a digit string
        except (TypeError, ValueError, OverflowError):
            return None  # a nested object, a word, an integer float() cannot hold
        if not num.is_integer() or num < 0:
            return None  # NaN and inf (neither is_integer), a fraction, a negative
        # The bound is applied to the ORIGINAL value, never to `num`: float() is lossy
        # exactly where the ceiling sits, so 2**53+1 arrives here as 2**53 and would
        # pass a check its true value fails -- the rounding defeating the guard.
        bounded = cls._int(value)  # the backend's own coercer: one magnitude rule
        return bounded if bounded or num == 0 else None

    def _apply_token_count(
        self,
        s: dict,
        info,
        cur_model: str | None,
        prev: tuple,
        ts=None,
        pending_tools: list[str] | None = None,
        cur_effort: str = "",
    ) -> tuple:
        # Returns the new cumulative tuple; folds one turn's delta into the session.
        if not isinstance(info, dict):
            return prev
        tt = info.get("total_token_usage")
        if not isinstance(tt, dict):
            return prev
        # A malformed component must SKIP the record, not coerce to 0 and become the new
        # baseline. Every figure here is CUMULATIVE, so `prev` is not this record's own
        # concern -- it is the subtrahend for every turn after it. Coercing junk to 0
        # reads as a compaction reset (total went down), books a 0-token turn, and then
        # bills the next real turn its whole running total as one delta: measured on
        # [100, junk, 400] the last turn came out 400 instead of 300. Skipping keeps the
        # last trustworthy baseline, so the next valid record's delta spans the gap --
        # the same "return prev" the duplicate echo takes, and it likewise does not
        # consume the pending tool calls.
        raw_cur = tuple(self._cumulative(tt.get(k, 0)) for k in self._USAGE_FIELDS)
        if any(v is None for v in raw_cur):
            return prev
        cur = cast(tuple[int, ...], raw_cur)
        # An old/downgraded writer can append a keyless record after this file already
        # established a write baseline. During ordinary cumulative growth, absence
        # means "no newly observable writes", not "the cumulative counter reset to 0".
        # A shrinking total is a real compaction reset and intentionally keeps the 0.
        if "cache_write_input_tokens" not in tt and cur[3] >= prev[3] and prev[4]:
            cur = cur[:4] + (prev[4],)
        if cur[3] > prev[3]:  # new turn: usage is the growth in the running total
            d_in, d_out, d_cached, d_write = (
                cur[0] - prev[0],
                cur[1] - prev[1],
                cur[2] - prev[2],
                cur[4] - prev[4],
            )
        elif cur[3] < prev[3]:  # context compaction reset: the new total is fresh usage
            d_in, d_out, d_cached, d_write = cur[0], cur[1], cur[2], cur[4]
        else:  # equal total == the duplicate echo Codex writes after each turn_context
            return prev
        model = cur_model or "unknown"
        # Bare Codex models ("gpt-5-codex"); prefix the provider so model_price strips
        # it the same way and the Providers tab rolls up under "openai".
        model_name = model if "/" in model else "openai/" + model
        acc = s["models"].get(model_name)
        if acc is None:
            acc = s["models"][model_name] = self._new_acc()
        input_tokens = max(0, d_in)
        # Reads and writes partition inclusive input. Cap a malformed/schema-transition
        # delta to that budget so the categories can never exceed tokens_total.
        #
        # The cap has a known residual, and it is the deliberate side of the trade: a
        # keyless record in the MIDDLE of a keyed file hides its own writes, so the
        # delta that arrives when the field returns can outgrow the returning turn's
        # input, and the excess -- which belonged to the hidden turn and cannot be
        # booked retroactively -- stays in uncached input (billed at the input rate,
        # not the 1.25x write one, so it under-states). Booking it as a write instead
        # would mean a NEGATIVE uncached for that turn, breaking the per-turn identity
        # input == uncached + read + write that every token column, total and export is
        # built on. Needs an old writer to append to a file a newer one started:
        # measured over 177 real rollouts / 3,465 usage records, zero files mix the two
        # shapes. Pinned by test_codex_a_write_that_outgrows_its_own_turns_input_....
        cache_read = min(max(0, d_cached), input_tokens)
        cache_write = min(max(0, d_write), input_tokens - cache_read)
        uncached = input_tokens - cache_read - cache_write
        last = info.get("last_token_usage")
        context_tokens = None
        if isinstance(last, dict) and all(
            self._cumulative(last.get(k, 0)) == value
            for k, value in (
                ("input_tokens", d_in),
                ("output_tokens", d_out),
                ("cached_input_tokens", d_cached),
                ("cache_write_input_tokens", d_write),
            )
        ):
            context_tokens = input_tokens
        acc["runs"] += 1
        acc["input"] += uncached  # input_tokens includes both cache categories
        acc["cache_read"] += cache_read
        acc["cache_write"] += cache_write
        acc["output"] += max(0, d_out)
        acc["tokens_total"] += input_tokens + max(0, d_out)
        # One Turns row per accepted delta -- the per-turn slice of the cumulative
        # total the block above just attributed. Cost stays $0 (Codex records none);
        # the Turns tab's "$" view reprices each row from its token columns.
        # An accepted delta consumes the tool calls queued since the last one --
        # they're the calls this turn made, and tool_breakdown splits the turn's
        # tokens across them.
        tools = list(pending_tools) if pending_tools else []
        if pending_tools:
            pending_tools.clear()
        s["turns"].append(
            {
                "ts": ts or "",
                "depth": 0,  # Codex has no subagent tree
                "agent": "-",
                "effort": cur_effort,  # reasoning level in force for this turn
                "model_name": model_name,
                "cost": 0.0,
                "input": uncached,
                "context_tokens": context_tokens,
                "output": max(0, d_out),
                "reasoning": 0,
                "cache_read": cache_read,
                "cache_write": cache_write,
                "tokens_total": input_tokens + max(0, d_out),
                "tools": tools,
            }
        )
        return cur

    def supports_context_curve(self, workflow_id: str) -> bool:
        # The Context tab's growth curve reads a turn row's input+cacheRead as the
        # live prompt size -- true for the per-API-request backends, but a Codex
        # turn row is the *delta of the cumulative total* across every model
        # request the turn made (all its tool rounds), so a tool-heavy turn sums
        # many prompts and dwarfs the real context. No tab rather than a wrong
        # chart. (Rollouts also log last_token_usage -- the turn's final request --
        # which could feed a genuine curve one day.)
        return False

    def supports_cache_misses(self, workflow_id: str) -> bool:
        # A row whose delta matches last_token_usage is exactly one request, so the main
        # thread can be compared turn by turn even without a context curve.
        s = self._parse().get(workflow_id)
        turns = s["turns"] if s else []
        return bool(turns) and all(t.get("context_tokens") is not None for t in turns)

    def _finalize(self, sid: str, s: dict) -> None:
        s["title"] = s["title_prompt"] or "(untitled)"
        s["directory"] = self._git_root(s["cwd"]) if s["cwd"] else "(unknown)"
        s["created_at"] = iso_to_local(s["ts_meta"] or s["ts_min"])
        rows: list[dict] = []
        for model_name, acc in s["models"].items():
            # Recorded cost is $0 (Codex logs none); every token is "unpriced", so the
            # unpriced_* splits carry the full counts. root == total here: a session
            # that turns out to have spawned children gets these rows rebuilt by
            # _fold_tree_rows once the tree is linked.
            rows.append(
                {
                    "root_id": sid,
                    "model_name": model_name,
                    "runs": acc["runs"],
                    "cost": 0.0,
                    "root_cost": 0.0,
                    "tokens_total": acc["tokens_total"],
                    "input": acc["input"],
                    "reasoning": acc["reasoning"],
                    "cache_read": acc["cache_read"],
                    "cache_write": acc["cache_write"],
                    "output": acc["output"],
                    "unpriced_input": acc["input"],
                    "unpriced_reasoning": acc["reasoning"],
                    "unpriced_cache_read": acc["cache_read"],
                    "unpriced_cache_write": acc["cache_write"],
                    "unpriced_output": acc["output"],
                    "root_unpriced_input": acc["input"],
                    "root_unpriced_reasoning": acc["reasoning"],
                    "root_unpriced_cache_read": acc["cache_read"],
                    "root_unpriced_cache_write": acc["cache_write"],
                    "root_unpriced_output": acc["output"],
                }
            )
        attach_pricing(rows, s["turns"], per_request=False)
        s["model_rows"] = rows
        s["unpriced_tokens"] = sum(r["tokens_total"] for r in rows)  # all of it

    @staticmethod
    def _node(
        node_id: str,
        depth: int,
        agent: str,
        title: str,
        created_at: str,
        model_name: str,
        cost: float,
        acc: dict[str, int],
    ) -> dict:
        return {
            "id": node_id,
            "depth": depth,
            "agent": agent,
            "title": title,
            "created_at": created_at,
            "cost": round(cost, 6),
            "model_name": model_name,
            "tokens_input": acc["input"],
            "tokens_output": acc["output"],
            "tokens_reasoning": acc["reasoning"],
            "tokens_cache_read": acc["cache_read"],
            "tokens_cache_write": acc["cache_write"],
            "tokens_total": acc["tokens_total"],
        }

    def workflows(self) -> list[Workflow]:
        self._sessions = None  # reload (r) re-reads fresh; model methods reuse cache
        sessions = self._parse()
        rows = []
        for sid, s in sessions.items():
            if s["is_child"]:
                continue  # a spawned thread rolls up into its parent's row
            model_rows = s["model_rows"]
            kids = self._descendants(sessions, sid)
            # A spawned thread can outlive its parent's last event, so the row's end
            # is the max across the whole folded tree (ISO strings compare cleanly).
            ends = [s["ts_max"]] + [sessions[k]["ts_max"] for k, _d in kids]
            ended = max((t for t in ends if t), default=None)
            # Worked time over the folded tree: the root's events plus every spawned
            # thread's (a subagent still running is the agent working, and can outlive
            # the root's last event). Only the root's *human* prompts mark idle -- a
            # child's user_message is the Task instruction the agent wrote, not a wait.
            kid_events = [t for k, _d in kids for t in sessions[k]["event_ts"]]
            worked = worked_seconds(
                [iso_to_epoch(t) for t in s["event_ts"] + kid_events],
                [iso_to_epoch(p["ts"]) for p in s["prompts"]],
            )
            rows.append(
                Workflow(
                    id=sid,
                    title=s["title"],
                    directory=s["directory"],
                    created_at=s["created_at"],
                    root_cost=0.0,  # recorded cost is $0; "$" reprices the tokens
                    total_cost=0.0,
                    subagents=len(kids),
                    model_count=0,  # filled by App._load_model_cache
                    total_tokens=sum(r["tokens_total"] for r in model_rows),
                    unpriced_tokens=s["unpriced_tokens"],
                    source=self.source_name,
                    ended_at=iso_to_local(ended) if ended else "",
                    worked_seconds=worked,
                )
            )
        if self.demo:
            rows = [self._demo_workflow(w) for w in rows]
        rows.sort(key=lambda w: (w.total_cost, w.total_tokens), reverse=True)
        return rows

    def _demo_workflow(self, w: Workflow) -> Workflow:
        # Mirror ClaudeStore._demo_workflow: anonymize, backfill a synthetic price for
        # the (all-unpriced) tokens, then scale by the hidden per-process factor.
        return scramble_workflow(w, self.demo_scale, self.demo_cats)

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
            if s["is_child"]:
                continue  # its usage is already inside the root's folded rows
            out.extend(s["model_rows"])
        return out

    @staticmethod
    def _session_rollup(s: dict) -> tuple[dict, str]:
        # One session's own usage rolled across models -> (acc, busiest model).
        acc_out = CodexStore._new_acc()
        best, best_runs = "unknown (not recorded)", -1
        for model_name, acc in s["models"].items():
            for k in acc_out:
                acc_out[k] += acc[k]
            if acc["runs"] > best_runs:
                best_runs, best = acc["runs"], model_name
        return acc_out, best

    def recent_roots(self) -> list[dict]:
        # Root sessions newest-activity-first, the cheap sibling of
        # Store.recent_roots for the one-shot --status command. No parse: Codex
        # appends every record to the session's own rollout, so the file mtime IS
        # the session's last activity and the uuid in its name is the id. The two
        # lazy fields pay a file-head read only when accessed: "directory" is the
        # session_meta cwd, and "id" walks a spawned thread up to its root -- so a
        # child rollout still streaming surfaces its parent workflow, matching the
        # subtree-activity ordering of Store.recent_roots.
        newest: dict[str, tuple[int, str]] = {}
        for path in self._files():
            sid = self._id_from_name(path)
            if not sid:
                continue
            try:
                last_active = int(os.stat(path).st_mtime * 1000)  # ms, like Store's
            except OSError:
                continue  # deleted mid-scan
            prev = newest.get(sid)
            if prev is None or last_active > prev[0]:
                newest[sid] = (last_active, path)
        rows = []
        for sid, (last_active, path) in newest.items():
            rows.append(
                LazyStatusRoot(
                    {"last_active": last_active},
                    {
                        "id": lambda s=sid: self._walk_root(s) or s,
                        "directory": lambda p=path: (self._head_meta(p) or {}).get("cwd")
                        or "(unknown)",
                    },
                )
            )
        rows.sort(key=lambda r: r["last_active"], reverse=True)
        return rows

    def root_of(self, session_id: str) -> str | None:
        # Resolve any session id to its root: a spawned thread's id walks up its
        # parent chain; None when no rollout carries the id (the id belongs to
        # some other backend, or the file is gone).
        return self._walk_root(session_id)

    def status_nodes(self, workflow_id: str) -> list[dict]:
        # workflow_nodes for the --status one-shot: identical rows, but off a
        # parse of just this session's subtree when nothing is loaded yet -- a
        # status poll must never trigger the full-tree parse. Children reference
        # their parent (not vice versa), so candidate descendants -- rollouts whose
        # filename timestamp is at or after the root's own (a thread is spawned
        # after its parent started) -- have their heads scanned for a thread_spawn
        # source pointing into the subtree; only the matched files are parsed.
        # Walking candidates in filename order guarantees a parent's file is
        # admitted before any of its children's.
        if self._sessions is not None:
            return self.workflow_nodes(workflow_id)
        own = self._session_files(workflow_id)
        if not own:
            return []
        root_base = min(os.path.basename(p) for p in own)
        chosen = dict.fromkeys(own)  # ordered set of files to parse
        subtree = {workflow_id}
        for path in sorted(self._files(), key=os.path.basename):
            if path in chosen or os.path.basename(path) < root_base:
                continue
            sid = self._id_from_name(path)
            if not sid or sid in subtree:
                continue
            meta = self._head_meta(path)
            if meta and meta.get("parent_id") in subtree:
                subtree.add(sid)
                chosen[path] = None
        sessions: dict[str, dict] = {}
        for path, text in read_files_parallel(list(chosen)):
            self._parse_file(path, text.split("\n"), sessions)
        for sid, s in sessions.items():
            self._finalize(sid, s)
        # Keep the target even when usage-less (unlike _parse's drop): a root that
        # only spawned threads must still price its children's subtree.
        sessions = {sid: s for sid, s in sessions.items() if s["model_rows"] or sid == workflow_id}
        self._link_subagents(sessions)
        return self._nodes_from(sessions, workflow_id)

    def workflow_nodes(self, workflow_id: str) -> list[dict]:
        return self._nodes_from(self._parse(), workflow_id)

    def node_prompt(self, workflow_id: str, node_id: str) -> str | None:
        """The selected descendant's first recorded user prompt, never its label."""
        if self.demo or node_id == workflow_id:
            return None
        session = self._node_session(workflow_id, node_id)
        if session is None:
            return None
        for prompt in sorted(session["prompts"], key=lambda p: p["ts"]):
            text = prompt["title"]  # Actual user-message event text, not the session title.
            if isinstance(text, str) and text.strip():
                return text
        return None

    def _node_session(self, workflow_id: str, node_id: str) -> dict | None:
        if self.demo or not workflow_id or not node_id:
            return None
        sessions = self._sessions
        if sessions is None or workflow_id not in sessions or node_id not in sessions:
            sessions = self._parse(include_empty=True)
        if workflow_id not in sessions or node_id not in sessions:
            return None
        current = node_id
        seen = set()
        while current != workflow_id:
            if current in seen or current not in sessions:
                return None
            seen.add(current)
            session = sessions[current]
            if len(session["parent_ids"]) != 1:
                return None  # resumed rollouts must agree about the entire ownership chain
            current = session["parent_id"]
        return sessions[node_id]

    def node_timeline(self, root_id: str, node_id: str) -> list[dict] | None:
        """Own execution turns, with its own prompts and unchanged content keys."""
        session = self._node_session(root_id, node_id)
        return self._timeline(session, session["turns"]) if session is not None else None

    def node_turn_content(self, root_id: str, node_id: str, content_key: str | None = None) -> dict:
        session = self._node_session(root_id, node_id)
        if session is None:
            return {}
        keys = {t["content_key"] for t in session["turns"] if t.get("content_key")}
        if content_key is not None and content_key not in keys:
            return {}
        trace = TraceContent(content_key)
        scratch: dict[str, dict] = {}
        for path, text in read_files_parallel(self._session_files(node_id)):
            self._parse_file(path, text.split("\n"), scratch, trace=trace)
        return {key: events for key, events in trace.items() if key in keys}

    def _nodes_from(self, sessions: dict[str, dict], workflow_id: str) -> list[dict]:
        s = sessions.get(workflow_id)
        if not s:
            return []
        # cost 0 (recorded); _priced_nodes reprices from the token columns under "$".
        acc, best = self._session_rollup(s)
        nodes = [self._node(workflow_id, 0, "-", s["title"], s["created_at"], best, 0.0, acc)]
        for child, depth in self._descendants(sessions, workflow_id):
            cs = sessions[child]
            acc, best = self._session_rollup(cs)
            nodes.append(
                self._node(
                    child,
                    depth,
                    cs["agent"] or "subagent",
                    cs["title"],
                    cs["created_at"],
                    best,
                    0.0,
                    acc,
                )
            )
        if not self.demo:
            for node in nodes:
                attach_node_pricing(node, sessions[node["id"]]["turns"], per_request=False)
        if self.demo:
            nodes = [self._demo_node(n) for n in nodes]
        return nodes

    def _demo_node(self, n: dict) -> dict:
        return scramble_node(n, self.demo_scale, self.demo_cats)

    def _subtree_turns(self, workflow_id: str) -> list[dict]:
        # The session's own turn rows plus every spawned descendant's, the child
        # rows tagged with their depth/agent so the Turns tab marks them like
        # Claude's sidechains (and tool_breakdown covers the whole tree).
        sessions = self._parse()
        s = sessions.get(workflow_id)
        if not s:
            return []
        turns = list(s["turns"])
        for child, depth in self._descendants(sessions, workflow_id):
            cs = sessions[child]
            agent = cs["agent"] or "subagent"
            for t in cs["turns"]:
                turns.append({**t, "depth": depth, "agent": agent})
        return turns

    def message_timeline(self, workflow_id: str) -> list[dict]:
        # Chronological per-turn rows for the Turns tab (the ClaudeStore pattern):
        # ISO timestamps sort lexicographically, and walking the two time-sorted
        # streams in lockstep tags each turn with the latest prompt at ts <= the
        # turn's ts. Spawned threads' turns are interleaved by time, tagged with
        # their agent (prompts stay the root's own -- a child's user_message is
        # the spawn instruction, not something the user typed). Real rows --
        # App._scale_demo_turns hides magnitudes in demo.
        s = self._parse().get(workflow_id)
        if not s:
            return []
        return self._timeline(s, self._subtree_turns(workflow_id))

    @staticmethod
    def _timeline(s: dict, turns: list[dict]) -> list[dict]:
        prompts = sorted(s["prompts"], key=lambda p: p["ts"])
        out = []
        pi, cur_id, cur_title, cur_full = 0, "", "", ""
        for t in sorted(turns, key=lambda r: r["ts"]):
            while pi < len(prompts) and prompts[pi]["ts"] <= t["ts"]:
                cur_id, cur_full = prompts[pi]["id"], prompts[pi]["title"]
                cur_title = _clean_prompt(cur_full)
                pi += 1
            r = dict(t)
            r["time"] = iso_to_local(r.pop("ts"))
            r["prompt_id"] = cur_id
            r["prompt_title"] = cur_title
            r["prompt_full"] = cur_full
            out.append(r)
        return out

    def turn_content(
        self, workflow_id: str, content_key: str | None = None
    ) -> dict[str, list[dict]]:
        """Read one root's trace content lazily, including spawned descendants."""
        sessions = self._parse()
        if workflow_id not in sessions:
            return {}
        session_ids = [workflow_id] + [
            sid for sid, _depth in self._descendants(sessions, workflow_id)
        ]
        paths = [path for sid in session_ids for path in self._session_files(sid)]
        trace = TraceContent(content_key)
        scratch: dict[str, dict] = {}
        for path, text in read_files_parallel(list(dict.fromkeys(paths))):
            self._parse_file(path, text.split("\n"), scratch, trace=trace)
        return trace

    def supports_turn_content(self, workflow_id: str) -> bool:
        return bool(self._session_files(workflow_id))

    def supports_turns(self, workflow_id: str) -> bool:
        return True

    def tool_breakdown(self, workflow_id: str) -> list[dict]:
        # Per-(tool, model) token attribution for the Tools tab: each accepted
        # token_count delta is one turn, and the function_call/custom_tool_call
        # records since the previous delta are the calls that turn made -- its
        # tokens split evenly across them (Store.tool_breakdown semantics),
        # spawned descendants included. Cost stays $0 (Codex records none); the
        # "$" view reprices per row.
        return tool_rows_from_turns(self._subtree_turns(workflow_id))

    def supports_tools(self, workflow_id: str) -> bool:
        # Rollouts always record the turn's tool calls, so the tab applies to every
        # session; one without tool calls shows the honest empty message.
        return True

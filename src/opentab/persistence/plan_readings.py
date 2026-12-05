"""Read-only access to Claude plan readings OpenTab has already stored.

Claude Code writes its 5-hour and weekly percentages nowhere on disk. Builds with the
Plans feature record them from the status-line tap or the opt-in usage endpoint into
OpenTab's own state files; Home only reads the newest line. Nothing here makes a
network call, reads a credential, or writes.
"""

from __future__ import annotations

import json
import os

from opentab.persistence import paths

TAIL_BYTES = 16 * 1024
READING_FILES = ("claude-api.jsonl", "claude-tap.jsonl")


def limits_dir() -> str:
    return os.path.join(paths.state_dir(), "limits")


def _last_reading(path: str) -> dict | None:
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, os.path.getsize(path) - TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        try:
            record = json.loads(line)
        except ValueError:
            continue  # the tail's first line can be cut mid-record
        if isinstance(record, dict) and isinstance(record.get("limits"), dict):
            return record
    return None


def latest_claude_reading(root: str | None = None) -> dict | None:
    """The newest stored Claude reading as a plans-shaped entry, or None."""
    folder = root or limits_dir()
    found = [_last_reading(os.path.join(folder, name)) for name in READING_FILES]
    readings = [r for r in found if r is not None and isinstance(r.get("ts"), (int, float))]
    if not readings:
        return None
    newest = max(readings, key=lambda r: r["ts"])
    limits = []
    for name in ("5h", "7d"):
        value = newest["limits"].get(name)
        if not isinstance(value, (list, tuple)) or not value:
            continue
        pct = value[0]
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        reset = value[1] if len(value) > 1 and isinstance(value[1], (int, float)) else None
        limits.append({"limit": name, "used_pct": float(pct), "resets_at": reset})
    if not limits:
        return None
    return {
        "vendor": "Claude",
        "tier": str(newest.get("tier") or ""),
        "limits": limits,
        "observed_at": float(newest["ts"]),
    }

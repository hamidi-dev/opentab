"""Read-only access to Claude plan readings OpenTab has already stored.

Claude Code writes its 5-hour and weekly percentages nowhere on disk. Builds with the
Plans feature record them from the status-line tap or the opt-in usage endpoint into
OpenTab's own state files; Home reads the newest line. The only writer is the opt-in
usage endpoints (api/claude_usage.py, api/codex_usage.py, api/copilot_usage.py,
api/grok_usage.py), which
keep numbers and a tier name per line: no credential, account name or response body
reaches these files.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile

from opentab.persistence import paths

TAIL_BYTES = 16 * 1024
READING_FILES = ("claude-api.jsonl", "claude-tap.jsonl")
READINGS_MAX_BYTES = 2 * 1024 * 1024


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
    return _entry("Claude", max(readings, key=lambda r: r["ts"]))


def _entry(vendor: str, newest: dict) -> dict | None:
    limits = []
    for name in ("5h", "7d", "month"):
        value = newest["limits"].get(name)
        if not isinstance(value, (list, tuple)) or not value:
            continue
        pct = value[0]
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            continue
        reset = value[1] if len(value) > 1 and isinstance(value[1], (int, float)) else None
        limits.append({"limit": name, "used_pct": float(pct), "resets_at": reset})
    counts = newest.get("counts")
    if limits and isinstance(counts, dict) and limits[-1]["limit"] == "month":
        limits[-1]["counts"] = counts  # Copilot's credits or premium requests behind it
    if not limits:
        return None
    return {
        "vendor": vendor,
        "tier": str(newest.get("tier") or ""),
        "limits": limits,
        "observed_at": float(newest["ts"]),
    }


PROVIDERS = ("claude", "codex", "copilot", "grok")


def api_path(root: str | None = None, provider: str = "claude") -> str:
    return os.path.join(root or limits_dir(), f"{provider}-api.jsonl")


def attempt_path(root: str | None = None, provider: str = "claude") -> str:
    return os.path.join(root or limits_dir(), f"{provider}-api.last")


def latest_codex_reading(root: str | None = None) -> dict | None:
    """The newest ChatGPT reading the Codex usage endpoint stored, plans-shaped, or None."""
    record = _last_reading(api_path(root, "codex"))
    if record is None or not isinstance(record.get("ts"), (int, float)):
        return None
    return _entry("ChatGPT", record)


def latest_copilot_reading(root: str | None = None) -> dict | None:
    """The newest Copilot reading the usage endpoint stored, plans-shaped, or None."""
    record = _last_reading(api_path(root, "copilot"))
    if record is None or not isinstance(record.get("ts"), (int, float)):
        return None
    return _entry("Copilot", record)


def latest_grok_reading(root: str | None = None) -> dict | None:
    """The newest Grok reading the billing endpoint stored, plans-shaped, or None."""
    record = _last_reading(api_path(root, "grok"))
    if record is None or not isinstance(record.get("ts"), (int, float)):
        return None
    return _entry("Grok", record)


def last_attempt(
    root: str | None = None, provider: str = "claude"
) -> tuple[float | None, str | None]:
    """When the endpoint was last tried, and the error it gave (or None)."""
    try:
        with open(attempt_path(root, provider), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    ts, error = data.get("ts"), data.get("error")
    ts = float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None
    return ts, error if isinstance(error, str) and error else None


def mark_attempt(
    now: float, error: str | None, root: str | None = None, provider: str = "claude"
) -> None:
    path = attempt_path(root, provider)
    tmp = ""
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=os.path.dirname(path),
            prefix=f".{provider}-api-",
            delete=False,
        ) as fh:
            tmp = fh.name
            json.dump({"ts": round(now, 3), "error": error}, fh)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def append_reading(
    limits: dict,
    tier: str | None,
    now: float,
    root: str | None = None,
    provider: str = "claude",
    counts: dict | None = None,
) -> None:
    """Keep one reading: ``limits`` maps "5h"/"7d"/"month" to ``[used_pct, resets_at]``.

    ``counts`` holds the numbers behind a monthly quota (unit, used, entitlement).
    """
    path = api_path(root, provider)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with contextlib.suppress(OSError):
        if os.path.getsize(path) >= READINGS_MAX_BYTES:
            os.replace(path, path + ".1")
    record = {"ts": round(now, 3), "tier": tier, "limits": limits}
    if counts:
        record["counts"] = counts
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")

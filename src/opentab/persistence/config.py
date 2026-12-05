"""OpenTab's settings file, ``$XDG_CONFIG_HOME/opentab/config``.

Plain ``key = value`` lines, ``#`` comments. It is the user's file: OpenTab reads it
at startup and, when a key in the app changes a setting (``!`` on a tab sets
``start``), rewrites only that one line, keeping every comment, unknown key and the
order. A file it cannot read is treated as empty, and a malformed one is never
overwritten.
"""

from __future__ import annotations

import os
import tempfile

from opentab.persistence import paths
from opentab.persistence.state import _locked

# Where OpenTab starts: Home or one of the explorer's browse modes.
START_VIEWS = ("home", "time", "projects", "harnesses", "machines")

HEADER = "# OpenTab settings: `key = value`, one per line. See docs/keys.md.\n"


def config_path() -> str:
    return os.path.join(paths.config_dir(), "config")


def _parse(line: str) -> tuple[str, str] | None:
    text = line.strip()
    if not text or text.startswith("#") or "=" not in text:
        return None
    key, value = text.split("=", 1)
    return key.strip().lower(), value.strip().strip("\"'")


def read_config(path: str | None = None) -> dict[str, str]:
    """The settings as a dict; empty when the file is missing or unreadable."""
    try:
        # -sig: an editor that saved a BOM must not hide the first key.
        with open(path or config_path(), encoding="utf-8-sig") as fh:
            lines = fh.readlines()
    except (OSError, UnicodeDecodeError):
        return {}
    out: dict[str, str] = {}
    for line in lines:
        pair = _parse(line)
        if pair is not None:
            out.setdefault(*pair)  # the first one wins, as the writer edits the first
    return out


def start_view(settings: dict[str, str]) -> tuple[str | None, str]:
    """(the configured start view, or None; a warning when the value is not valid)."""
    value = settings.get("start", "").lower()
    if not value:
        return None, ""
    if value in START_VIEWS:
        return value, ""
    return None, f"config: start = {value} is not one of {', '.join(START_VIEWS)}"


def set_value(key: str, value: str, path: str | None = None) -> str:
    """Set ``key = value`` in place (or append it) and return the file's path.

    Raises OSError when the file exists but cannot be read as text, so a file
    OpenTab does not understand is left alone rather than replaced.
    """
    path = path or config_path()
    # Locked like state.json: two OpenTabs saving different keys must not lose one.
    with _locked(path):
        try:
            with open(path, encoding="utf-8-sig") as fh:
                lines = fh.readlines()
        except FileNotFoundError:
            lines = [HEADER]
        except UnicodeDecodeError as exc:
            raise OSError(f"{path} is not text") from exc
        entry = f"{key} = {value}\n"
        for i, line in enumerate(lines):
            pair = _parse(line)
            if pair is not None and pair[0] == key:
                lines[i] = entry
                break
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(entry)
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".config.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    return path

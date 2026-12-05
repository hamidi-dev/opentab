"""Offline metadata for saved fleet connections and summary files."""

from __future__ import annotations

import json
import os
from urllib.parse import unquote


def read_document(path: str) -> tuple[dict, bool]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError, RecursionError):
        return {}, False
    machines = data.get("machines") if isinstance(data, dict) else None
    if not isinstance(machines, dict):
        return {}, False
    return data, True


def cached_pulls(directory: str) -> dict[str, float]:
    """Pull keys and local mtimes, without opening or parsing the summaries."""
    out = {}
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.endswith(".json"):
                    continue
                try:
                    if entry.is_file():
                        out[unquote(entry.name[:-5])] = entry.stat().st_mtime
                except OSError:
                    continue  # a pull or removal can race the scan
    except OSError:
        pass
    return out

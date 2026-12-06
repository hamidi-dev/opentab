"""Reading/writing the saved-prefs state.json (in $XDG_STATE_HOME/opentab)."""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import tempfile
import time
from typing import TYPE_CHECKING

from opentab.persistence import paths
from opentab.presentation import themes
from opentab.presentation.heatmap import HEAT_MAX_LEVELS, HEAT_MIN_LEVELS
from opentab.presentation.whats_new import marker_to_save

if TYPE_CHECKING:
    from opentab.tui.app import App

try:
    import fcntl  # POSIX advisory locks; native Windows has none
except ImportError:
    fcntl = None


MUTABLE_SET_KEYS = frozenset({"bookmarks", "ignored_projects", "ignored_sessions", "pinned_models"})
SET_OPERATIONS = frozenset({"set-add", "set-remove"})


def state_path(migrate: bool = True) -> str:
    # migrate=False lets doctor inspect preferences without moving them.
    target = os.path.join(paths.state_dir(), "state.json")
    return paths.migrated(target) if migrate else paths.resolved(target)


@contextlib.contextmanager
def _locked(path: str):
    """Lock a read-modify-write using a stable sidecar inode when available."""
    if fcntl is None:
        yield
        return
    lock_path = path + ".lock"
    try:
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        handle = open(lock_path, "w")
    except OSError:
        yield
        return
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except OSError:
            pass
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()


def read_state(path: str | None = None) -> tuple[dict, bool]:
    """Return raw state and whether the file is safe to update.

    A missing file is readable and empty. An existing unreadable, malformed, or
    non-object file is not safe to replace.
    """
    path = path or state_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError):
        return {}, False
    return (data, True) if isinstance(data, dict) else ({}, False)


def load_state(path: str | None = None) -> dict:
    return read_state(path)[0]


def tags_enabled(path: str | None = None) -> bool:
    """Session tags are on unless ``"tags_enabled": false``; any doubt means on.

    Hand-set only: save_state never writes the key and its merge preserves it. Read
    without migrating, because tag mutations recheck it on every write.
    """
    value = read_state(path or state_path(migrate=False))[0].get("tags_enabled", True)
    return value if isinstance(value, bool) else True


def update_star_request(
    action: str, path: str | None = None, *, now: float | None = None
) -> tuple[bool, str]:
    """Record a TUI launch or choice; return (offer_due, error).

    This field is updated immediately, independently of App's exit-time save, so
    an older window cannot undo a dismissal or shorten another window's snooze.
    """
    if action not in ("launch", "remind", "dismiss"):
        return False, "invalid action"
    now = time.time() if now is None else now
    path = path or state_path()
    with _locked(path):
        data, readable = read_state(path)
        if not readable:
            return False, "unreadable state"
        request = data.get("star_request", {})
        if not isinstance(request, dict):
            return False, "invalid star request state"
        launches = request.get("launches", 0)
        remind_after = request.get("remind_after", 0)
        dismissed = request.get("dismissed", False)
        if (
            not isinstance(launches, int)
            or isinstance(launches, bool)
            or launches < 0
            or type(remind_after) not in (int, float)
            or (isinstance(remind_after, float) and not math.isfinite(remind_after))
            or remind_after < 0
            or not isinstance(dismissed, bool)
        ):
            return False, "invalid star request state"
        if dismissed:
            return False, ""
        if action == "launch":
            request["launches"] = min(3, launches + 1)
        elif action == "remind":
            request["remind_after"] = max(remind_after, now + 30 * 24 * 60 * 60)
        else:
            request["dismissed"] = True
        data["star_request"] = request
        if not _write_state(data, path):
            return False, "unwritable state"
        return action == "launch" and request["launches"] >= 3 and now >= remind_after, ""


# The plan-limits opt-in, per provider. "claude_usage_api" is the key the Plans
# feature already uses, so a yes given there carries over.
USAGE_KEYS = {
    "claude": "claude_usage_api",
    "codex": "codex_usage_api",
    "copilot": "copilot_usage_api",
    "grok": "grok_usage_api",
}
USAGE_ASK_KEY = "plan_limits_ask_after"
USAGE_SNOOZE = 7 * 24 * 60 * 60


def read_usage_choices(path: str | None = None) -> dict[str, bool | None]:
    """Each provider's saved choice: True, False, or None (never answered)."""
    data, readable = read_state(path or state_path())
    out: dict[str, bool | None] = {}
    for provider, key in USAGE_KEYS.items():
        value = data.get(key) if readable else None
        out[provider] = value if isinstance(value, bool) else None
    return out


def usage_ask_due(path: str | None = None, *, now: float | None = None) -> bool:
    """Whether "remind me later" has run out (or was never chosen)."""
    data, readable = read_state(path or state_path())
    if not readable:
        return False
    after = data.get(USAGE_ASK_KEY, 0)
    if type(after) not in (int, float) or not math.isfinite(after):
        after = 0
    return (time.time() if now is None else now) >= after


def update_usage(
    choice: str, providers, path: str | None = None, *, now: float | None = None
) -> str:
    """Record "on", "off" or "later" for ``providers``; returns an error word, or "".

    Only an explicit user action calls this, never the exit-time save or MCP, because
    "on" lets OpenTab use a harness's login.
    """
    providers = tuple(providers)
    if choice not in ("on", "off", "later") or any(p not in USAGE_KEYS for p in providers):
        return "invalid operation"
    now = time.time() if now is None else now
    path = path or state_path()
    with _locked(path):
        data, readable = read_state(path)
        if not readable:
            return "unreadable"
        if choice == "later":
            data[USAGE_ASK_KEY] = now + USAGE_SNOOZE
        else:
            for provider in providers:
                data[USAGE_KEYS[provider]] = choice == "on"
        return "" if _write_state(data, path) else "unwritable"


def _write_state(data: dict, path: str) -> bool:
    tmp = ""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=os.path.dirname(path),
            prefix=f".{os.path.basename(path)}.",
            delete=False,
        ) as fh:
            tmp = fh.name
            json.dump(data, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return True


def save_state(app: App) -> None:
    data = {
        "sort_by": app.sort_by,
        "project_sort_by": app.project_sort_by,
        "harness_sort_by": app.harness_sort_by,
        "model_sort_by": app.model_sort_by,
        "source_sort_by": app.source_sort_by,
        "subagent_sort_by": app.subagent_sort_by,
        "prices_sort": app.prices_sort,
        "trend_sort": app.trend_sort,
        "prices_view": app.prices_view,
        "sort_reverse": app.sort_reverse,
        "project_sort_reverse": app.project_sort_reverse,
        "harness_sort_reverse": app.harness_sort_reverse,
        "model_sort_reverse": app.model_sort_reverse,
        "source_sort_reverse": app.source_sort_reverse,
        "subagent_sort_reverse": app.subagent_sort_reverse,
        "prices_sort_reverse": app.prices_sort_reverse,
        "trend_sort_reverse": app.trend_sort_reverse,
        "browse_mode": app.browse_mode,
        "focus": app.focus,
        "zoom_maximized": app.zoom_maximized,
        "home_on_start": app.home_on_start,
        "home_widgets": app.home_widgets,
        "change_side_by_side": app.change_side_by_side,
        "show_api_prices": app.show_api_prices,
        "chart_tokens": app.chart_tokens,
        "source": app.source_key,
        "theme": app.theme_id,
        "cal_levels": app.cal_levels,
        "prices_prompt_dismissed": app.prices_prompt_dismissed,
        "dismissed_startup_warnings": sorted(app.dismissed_startup_warnings),
    }
    local_sets = {key: set(getattr(app, key)) for key in MUTABLE_SET_KEYS}
    # Apps saved without a restore start from empty sets, just like a missing file.
    baseline = getattr(app, "_state_set_baseline", {})
    path = state_path()
    with _locked(path):
        current, readable = read_state(path)
        if not readable:
            return
        for key, local in local_sets.items():
            saved = current.get(key, [])
            if not isinstance(saved, list) or any(
                not isinstance(item, str) or not item for item in saved
            ):
                return  # Do not normalize away malformed authored data.
            original = baseline.get(key, set())
            data[key] = sorted((set(saved) - (original - local)) | (local - original))
        marker = app.whats_new_marker_to_save
        # An older open TUI must not undo another window's acknowledgement.
        if app.search_intro_seen:
            data["search_intro_seen"] = True
        if getattr(app, "home_layout_seen", False):
            data["home_layout_seen"] = True
        if marker is not None:
            data["last_announced_version"] = marker_to_save(
                current.get("last_announced_version"), marker
            )
        # A range written by an older build is dead weight now; drop it on the next save.
        current.pop("range", None)
        # Home's layout is written only when this App changed it: an unchanged copy from
        # startup must not undo a layout the served browser (or another window) saved.
        home_baseline = getattr(app, "_home_widgets_baseline", None)  # None: never restored
        if home_baseline is not None and app.home_widgets == home_baseline:
            data.pop("home_widgets")
        current.update(data)
        if _write_state(current, path):
            # Track what this App saved, not the merged disk sets: importing external
            # edits into the baseline alone would undo them on the next unchanged save.
            app._state_set_baseline = local_sets
            app._home_widgets_baseline = json.loads(json.dumps(app.home_widgets))


def update_home_widgets(build, path: str | None = None) -> list | None:
    """Replace only `home_widgets` in state.json; the new list or None when refused.

    `build` maps the saved list (as found, possibly malformed) to the one to store, so
    entries a newer version wrote survive. Everything else in the file stays as it is:
    a browser edit must not rewrite the sorts or theme a running TUI owns.
    """
    path = path or state_path()
    with _locked(path):
        current, readable = read_state(path)
        if not readable:
            return None
        widgets = build(current.get("home_widgets"))
        current["home_widgets"] = widgets
        return widgets if _write_state(current, path) else None


def update_state(
    operation: str,
    key: str,
    value: str,
    path: str | None = None,
    *,
    qualified_value: str | None = None,
) -> tuple[dict, str]:
    """Apply one semantic set mutation without replacing unrelated state.

    Supply qualified_value only when both values safely identify the same entry.
    Prefer the qualified alias if present; removal clears both aliases under lock.
    Errors are returned as ``unreadable``, ``unwritable``, or ``invalid operation``.
    """
    if (
        not isinstance(operation, str)
        or operation not in SET_OPERATIONS
        or not isinstance(key, str)
        or key not in MUTABLE_SET_KEYS
        or not isinstance(value, str)
        or not value
        or (
            qualified_value is not None
            and (not isinstance(qualified_value, str) or not qualified_value)
        )
    ):
        return {}, "invalid operation"
    path = path or state_path()
    with _locked(path):
        data, readable = read_state(path)
        if not readable:
            return {}, "unreadable"
        current = data.get(key, [])
        if not isinstance(current, list) or any(
            not isinstance(item, str) or not item for item in current
        ):
            return data, "invalid operation"
        values = set(current)
        if operation == "set-add":
            values.add(qualified_value if qualified_value in values else value)
        else:
            values.discard(value)
            if qualified_value is not None:
                values.discard(qualified_value)
        data[key] = sorted(values)
        if not _write_state(data, path):
            return data, "unwritable"
        return data, ""


def apply_state(app: App, args: argparse.Namespace, state: dict) -> None:
    # The date range is deliberately not remembered: every launch starts at the
    # default window (or whatever --since/--until/--days asked for), so a range
    # narrowed for one look never silently hides spend on the next run.
    saved_sort = state.get("sort_by")
    if saved_sort in app.sort_options:
        app.sort_by = saved_sort
    elif saved_sort in app.subagent_sort_options:
        # Migrate legacy subagent-only values formerly stored in sort_by.
        app.subagent_sort_by = saved_sort
    if state.get("project_sort_by") in app.project_sort_options:
        app.project_sort_by = state["project_sort_by"]
    if state.get("harness_sort_by") in app.harness_sort_options:
        app.harness_sort_by = state["harness_sort_by"]
    for target in ("model", "source"):
        field = f"{target}_sort_by"
        if state.get(field) in getattr(app, f"{target}_sort_options"):
            setattr(app, field, state[field])
            reverse = f"{target}_sort_reverse"
            if isinstance(state.get(reverse), bool):
                setattr(app, reverse, state[reverse])
    if state.get("subagent_sort_by") in app.subagent_sort_options:
        app.subagent_sort_by = state["subagent_sort_by"]
    if state.get("prices_sort") in app.prices_sort_options:
        app.prices_sort = state["prices_sort"]
    # Validate against the overlay-wide vocabulary. Guard the set lookup because a
    # hand-edited unhashable value would otherwise abort startup.
    saved_trend_sort = state.get("trend_sort")
    trend_sort_ok = isinstance(saved_trend_sort, str) and saved_trend_sort in app.TREND_SORT_KEYS
    if trend_sort_ok:
        app.trend_sort = saved_trend_sort
    saved_prices_view = state.get("prices_view")
    if isinstance(saved_prices_view, str) and saved_prices_view in {
        k for k, _label in app.prices_views
    }:
        app.prices_view = saved_prices_view
    # A direction without its validated column must not flip the fallback column.
    if isinstance(state.get("sort_reverse"), bool) and saved_sort in app.sort_options:
        app.sort_reverse = state["sort_reverse"]
    if isinstance(state.get("project_sort_reverse"), bool):
        app.project_sort_reverse = state["project_sort_reverse"]
    if isinstance(state.get("harness_sort_reverse"), bool):
        app.harness_sort_reverse = state["harness_sort_reverse"]
    if isinstance(state.get("subagent_sort_reverse"), bool):
        app.subagent_sort_reverse = state["subagent_sort_reverse"]
    if isinstance(state.get("prices_sort_reverse"), bool):
        app.prices_sort_reverse = state["prices_sort_reverse"]
    if isinstance(state.get("trend_sort_reverse"), bool) and trend_sort_ok:
        app.trend_sort_reverse = state["trend_sort_reverse"]
    mode = state.get("browse_mode")
    if mode in app.BROWSE_MODE_KEYS:
        app.browse_mode = mode
    # Assign directly: set_focus() has live-navigation side effects not wanted at restore.
    # Keep Time focus even while another browse mode is active for a later switch back.
    if state.get("focus") in app.FOCUS_CYCLE:
        app.focus = state["focus"]
    if isinstance(state.get("zoom_maximized"), bool):
        app.zoom_maximized = state["zoom_maximized"]
    if isinstance(state.get("home_on_start"), bool):
        app.home_on_start = state["home_on_start"]
    if isinstance(state.get("home_widgets"), list):
        app.home_widgets = state["home_widgets"]  # kept whole: widget_order reads it
    if isinstance(state.get("change_side_by_side"), bool):
        app.change_side_by_side = state["change_side_by_side"]
    pinned = state.get("pinned_models")
    if isinstance(pinned, list):
        app.pinned_models = {m for m in pinned if isinstance(m, str) and m}
    ignored = state.get("ignored_projects")
    if isinstance(ignored, list):
        app.ignored_projects = {p for p in ignored if isinstance(p, str) and p}
        app._invalidate_workflow_cache()
    ignored_sessions = state.get("ignored_sessions")
    if isinstance(ignored_sessions, list):
        app.ignored_sessions = {s for s in ignored_sessions if isinstance(s, str) and s}
        app._invalidate_workflow_cache()
    # Keep vanished bookmark ids; their source may return later.
    marks = state.get("bookmarks")
    if isinstance(marks, list):
        app.bookmarks = {m for m in marks if isinstance(m, str) and m}
    app._state_set_baseline = {key: set(getattr(app, key)) for key in MUTABLE_SET_KEYS}
    app._home_widgets_baseline = json.loads(json.dumps(app.home_widgets))  # a deep copy
    # Repricing remains deferred to the model scan; restore only an explicit saved flag.
    saved_api = state.get("show_api_prices")
    if saved_api is not None and not app.store.demo:
        app.show_api_prices = bool(saved_api)
    saved_chart_tokens = state.get("chart_tokens")
    if isinstance(saved_chart_tokens, bool):
        app.chart_tokens = saved_chart_tokens
    # An explicit non-default CLI theme wins over saved state.
    if getattr(args, "theme", themes.DEFAULT_THEME) in (None, themes.DEFAULT_THEME):
        saved_theme = state.get("theme")
        if isinstance(saved_theme, str) and saved_theme in themes.THEMES:
            app.theme_id = saved_theme
            app.theme = themes.resolve_theme(saved_theme)
    saved_levels = state.get("cal_levels")
    if isinstance(saved_levels, int):
        app.cal_levels = max(HEAT_MIN_LEVELS, min(HEAT_MAX_LEVELS, saved_levels))
    app.prices_prompt_dismissed = bool(state.get("prices_prompt_dismissed", False))
    app.search_intro_seen = state.get("search_intro_seen") is True
    # A layout saved before this flag existed was chosen with e: that person knows it.
    app.home_layout_seen = state.get("home_layout_seen") is True or isinstance(
        state.get("home_widgets"), list
    )
    dismissed_warnings = state.get("dismissed_startup_warnings")
    if isinstance(dismissed_warnings, list):
        app.dismissed_startup_warnings = {
            item for item in dismissed_warnings if isinstance(item, str) and item
        }
    marker = state.get("last_announced_version")
    app.last_announced_version = marker if isinstance(marker, str) else None
    app.notice = ""

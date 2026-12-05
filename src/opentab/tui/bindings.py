"""Registry, configuration, and resolver for user-configurable TUI bindings.

The registry generates the default config and supplies missing actions. User overrides
beat defaults; an empty value unbinds, conflicting user claims warn and resolve last-one-
wins, while invalid entries fall back safely. Subcontexts inherit actions from family
contexts unless they define their own. Help and footer labels read the composed map.

Ctrl-C remains a hardwired panic exit and cannot be rebound.
"""

from __future__ import annotations

import os
from typing import NamedTuple

from opentab.persistence import paths

try:
    import curses
except ImportError:  # native Windows has no stdlib curses; specs fall back to ncurses codes
    curses = None


def keymap_path() -> str:
    return os.path.join(paths.config_dir(), "keymap.conf")


# A spec is what the conf file says ("j", "enter", "ctrl-u", "shift-tab", "ö"); a code
# is what _read_key hands the handlers (an int, or a str for one non-ASCII character).
# One spec can carry several codes -- Enter really is three different codes at the
# terminal -- and the pretty form is what the help overlay and footer print for it.


# Internal event, deliberately outside curses' nonnegative key-code range.
SHIFT_SPACE = -2


def _kc(name: str, fallback: int) -> int:
    # The resolver is also imported on native Windows before curses is available.
    return getattr(curses, name, fallback) if curses else fallback


_NAMED: dict[str, tuple[int, ...]] = {
    "enter": (10, 13, _kc("KEY_ENTER", 343)),
    "esc": (27,),
    "space": (32,),
    "shift-space": (SHIFT_SPACE,),
    "tab": (9,),
    "shift-tab": (_kc("KEY_BTAB", 353),),
    "backspace": (_kc("KEY_BACKSPACE", 263), 127, 8),
    "delete": (_kc("KEY_DC", 330),),
    "insert": (_kc("KEY_IC", 331),),
    "up": (_kc("KEY_UP", 259),),
    "down": (_kc("KEY_DOWN", 258),),
    "left": (_kc("KEY_LEFT", 260),),
    "right": (_kc("KEY_RIGHT", 261),),
    "pgup": (_kc("KEY_PPAGE", 339),),
    "pgdn": (_kc("KEY_NPAGE", 338),),
    "home": (_kc("KEY_HOME", 262),),
    "end": (_kc("KEY_END", 360),),
    "comma": (44,),  # Bare comma separates config values.
}
_ALIASES = {
    "escape": "esc",
    "return": "enter",
    "backtab": "shift-tab",
    "s-tab": "shift-tab",
    "s-space": "shift-space",
    "bksp": "backspace",
    "del": "delete",
    "ins": "insert",
    "pageup": "pgup",
    "pagedown": "pgdn",
    "npage": "pgdn",
    "ppage": "pgup",
}
for _n in range(1, 13):
    _NAMED[f"f{_n}"] = (_kc("KEY_F0", 264) + _n,)

_PRETTY: dict[str, str] = {
    "enter": "Enter",
    "esc": "Esc",
    "space": "Space",
    "shift-space": "S-Space",
    "tab": "Tab",
    "shift-tab": "S-Tab",
    "backspace": "Bksp",
    "delete": "Del",
    "insert": "Ins",
    "up": "↑",
    "down": "↓",
    "left": "←",
    "right": "→",
    "pgup": "PgUp",
    "pgdn": "PgDn",
    "home": "Home",
    "end": "End",
    "comma": ",",
}

RESERVED_CTRL_C = 3


def parse_key(spec: str) -> tuple[int | str, ...]:
    token = spec.strip()
    if not token:
        raise ValueError("empty key")
    low = token.lower()
    low = _ALIASES.get(low, low)
    if low in _NAMED:
        return _NAMED[low]
    if low.startswith("ctrl-") or low.startswith("^"):
        ch = token[5:] if low.startswith("ctrl-") else token[1:]
        if len(ch) != 1 or not ch.isalpha() or not ch.isascii():
            raise ValueError(f"ctrl- takes one letter, got {spec!r}")
        code = ord(ch.lower()) & 0x1F
        if code == RESERVED_CTRL_C:
            raise ValueError("ctrl-c is the hardwired quit; it cannot be rebound")
        return (code,)
    if len(token) == 1 and not token.isspace():
        # Match _read_key: ASCII is int, non-ASCII remains str; letters are case-sensitive.
        return (ord(token),) if token.isascii() else (token,)
    raise ValueError(f"unknown key {spec!r}")


def pretty_key(spec: str) -> str:
    token = spec.strip()
    low = _ALIASES.get(token.lower(), token.lower())
    if low in _PRETTY:
        return _PRETTY[low]
    if low.startswith("f") and low[1:].isdigit():
        return low.upper()
    if low.startswith("ctrl-") or low.startswith("^"):
        ch = token[5:] if low.startswith("ctrl-") else token[1:]
        return f"^{ch.upper()}"
    return token


# Order matters twice: it is the order the generated conf file lists things in, and
# the order actions claim keys during composition (user lines still beat defaults).


class Action(NamedTuple):
    name: str
    keys: tuple[str, ...]  # () means deliberately unbound by default.
    doc: str  # Emitted above the action in generated config.


class Context(NamedTuple):
    name: str
    doc: str
    fallback: str | None
    actions: tuple[Action, ...]


_SCROLL = (
    Action("down", ("j", "down"), "move / scroll down"),
    Action("up", ("k", "up"), "move / scroll up"),
    Action("page_down", ("pgdn", "ctrl-d", "space"), "half a page down"),
    Action("page_up", ("pgup", "ctrl-u", "shift-space"), "half a page up"),
    Action("top", ("g",), "jump to the top"),
    Action("bottom", ("G",), "jump to the bottom"),
)

_SCROLL_WITHOUT_SPACE = tuple(
    Action(action.name, tuple(key for key in action.keys if key != "space"), action.doc)
    if action.name == "page_down"
    else action
    for action in _SCROLL
)

REGISTRY: tuple[Context, ...] = (
    Context(
        "main",
        "The main views: browse -> zoom -> session. Everything outside an overlay.",
        None,
        (
            Action(
                "select",
                ("enter",),
                "drill in — a Turns prompt, then one turn's own trace",
            ),
            Action("back", ("esc", "backspace"), "step back out — session → zoom → browse → Home"),
            Action("trace_prev", ("[",), "previous turn or recorded edit"),
            Action("trace_next", ("]",), "next turn or recorded edit"),
            Action("trace_expand", ("z",), "expand / collapse this turn's content"),
            Action("trace_call_prev", ("{",), "select the previous tool call"),
            Action("trace_call_next", ("}",), "select the next tool call"),
            Action("trace_calls", ("c",), "pick a tool call in this turn"),
            Action("trace_copy_args", ("Y",), "copy the selected command / arguments"),
            Action("trace_copy_output", ("O",), "copy the selected tool output"),
            *_SCROLL,
            Action("tab_prev", ("h", "left"), "previous detail tab"),
            Action("tab_next", ("l", "right"), "next detail tab"),
            Action("cycle_panel", ("tab",), "cycle the sidebar panels"),
            Action("cycle_panel_back", ("shift-tab",), "cycle panels back / step out"),
            Action("panel_1", ("1",), "jump to sidebar panel 1"),
            Action("panel_2", ("2",), "jump to sidebar panel 2"),
            Action("panel_3", ("3",), "jump to sidebar panel 3"),
            Action("panel_detail", ("0",), "jump to the detail pane"),
            Action("mode_time", ("t",), "Time browse mode"),
            Action("mode_projects", ("p",), "Projects browse mode"),
            Action("mode_harnesses", ("u",), "Harnesses browse mode"),
            Action("mode_machines", ("m",), "Machines browse mode"),
            Action(
                "toggle_start", ("!",), "start OpenTab on this mode (`start` in the config file)"
            ),
            Action("maximize", ("+",), "maximize / restore the detail pane"),
            Action("sort", ("s", "S"), "sort this list"),
            Action("sort_reverse", ("~",), "reverse the sort order of this list"),
            Action(
                "filter", ("f", "/"), "filter — fuzzy over titles, projects, notes; #tag by tag"
            ),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("clear_filter", ("x",), "clear the filter"),
            Action("ignore", ("i",), "ignore / unignore the selection"),
            Action("show_ignored", ("I",), "show ignored rows"),
            Action("bookmark", ("b",), "bookmark ★ this session"),
            Action("edit_tags", ("ctrl-t",), "edit this session's tags (when tags are on)"),
            Action("select_root", ("insert",), "select / deselect this root for bulk tags"),
            Action("clear_selection", ("ctrl-x",), "clear explicitly selected roots"),
            Action("bulk_add_tags", ("ctrl-b",), "add tags to selected roots, retain other tags"),
            Action("bulk_remove_tags", ("ctrl-r",), "remove tags from selected roots"),
            Action("export_annotated", ("E",), "export displayed sessions with authored tags"),
            Action("work", ("ctrl-w",), "open the Work list (when work items are on)"),
            Action("work_from_session", ("ctrl-n",), "create a work item from this session"),
            Action("assign_work", ("A",), "attach / move this session to a work item"),
            Action("show_bookmarks", ("B",), "show only bookmarked sessions"),
            Action("note", ("n",), "note ✎ this session"),
            Action("export", ("e",), "export this list to CSV"),
            Action(
                "copy_conversation", ("y",), "copy session chat / selected tool call and output"
            ),
            Action("open_dir", ("o",), "open the selection's directory"),
            Action("launch", ("L",), "resume this session in its own tool"),
            Action(
                "whatif",
                ("w",),
                "compare model — reprice one session at another model's list rates",
            ),
            Action("range", ("R",), "set the date range"),
            Action("all_time", ("a",), "all time"),
            Action("reload", ("r",), "reload the data"),
            Action("refresh_machines", ("F",), "re-pull machine summaries over ssh (fleet)"),
            Action("harness", ("H",), "switch harness / filter harness (fleet)"),
            Action("machine", ("M",), "filter every view to selected machines (fleet)"),
            Action("theme", ("C",), "colour theme picker"),
            Action("demo", ("D",), "anonymize for a screenshot"),
            Action("hide_prompts", ("ctrl-p",), "scramble prompt text without entering demo"),
            Action("api_prices", ("$",), "price subscription usage at API list rates"),
            Action("chart_metric", ("#",), "chart cost or tokens over time"),
            Action("trends", ("T",), "trends — charts, calendar heatmap, rankings"),
            Action("home", (".", "home"), "home — live cockpit and dashboard tiles"),
            Action("prices", ("P",), "model prices overlay"),
            Action("notices", ("N",), "notifications — reread the toasts that faded"),
            Action("whats_new", ("W",), "what's new in this release"),
            Action("help", ("?",), "the key cheat sheet"),
            Action("edit_keymap", ("K",), "edit these bindings in $EDITOR"),
            Action("diff_pager", ("d",), "open the loaded patch in $OPENTAB_DIFF_PAGER"),
            Action("diff_layout", ("v",), "toggle unified / side-by-side diff"),
            Action("quit", ("q",), "quit"),
        ),
    ),
    Context(
        "org",
        "Transient Org keymap layer on browsing screens; editors and traces take precedence.",
        None,
        (
            Action("toggle", ("O",), "enter / leave Org mode (not saved)"),
            Action("work", ("w",), "open the all-date Work list"),
            Action("work_from_session", ("c",), "create work from the selected session"),
            Action("assign_work", ("a",), "attach / move the selected session"),
            Action("work_state", ("s",), "choose the selected session's work-item state"),
            Action("edit_tags", ("t",), "edit the selected session's tags"),
            Action("select_root", ("insert",), "select a root for bulk tags"),
            Action("clear_selection", ("ctrl-x",), "clear selected roots"),
            Action("bulk_add_tags", ("ctrl-b",), "add tags to selected roots"),
            Action("bulk_remove_tags", ("ctrl-r",), "remove tags from selected roots"),
            Action("export_annotated", ("E",), "export displayed sessions with tags"),
        ),
    ),
    Context(
        "help",
        "The ? cheat-sheet overlay (a pager; it swallows what it doesn't bind).",
        None,
        (
            *_SCROLL,
            Action("theme", ("C",), "the colour picker floats above help"),
            Action("harness", ("H",), "the harness picker floats above help"),
            Action("machine", ("M",), "the machine filter floats above help"),
            Action("demo", ("D",), "the demo picker floats above help"),
            Action("edit_keymap", ("K",), "edit these bindings in $EDITOR"),
            Action("whats_new", ("W",), "what's new in this release"),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("close", ("esc", "q", "?"), "close the cheat sheet"),
        ),
    ),
    Context(
        "whats-new",
        "The W release highlights pager.",
        None,
        (
            Action("older", ("l", "right"), "previous release"),
            Action("newer", ("h", "left"), "next release"),
            *_SCROLL,
            Action("open_release", ("o",), "open the full GitHub release"),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("close", ("esc", "q", "W"), "close the release highlights"),
        ),
    ),
    Context(
        "notices",
        "The N notifications scrollback (a pager).",
        None,
        (
            *_SCROLL,
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("close", ("esc", "q", "N"), "close the scrollback"),
        ),
    ),
    Context(
        "home",
        "Home: the live strip and the tiles below it. Every cell opens the view behind it.",
        None,
        (
            *_SCROLL,
            Action(
                "left", ("h", "left"), "the tile column to the left; in a chart, the day before"
            ),
            Action(
                "right", ("l", "right"), "the tile column to the right; in a chart, the day after"
            ),
            Action("next_panel", ("tab",), "next panel"),
            Action("prev_panel", ("shift-tab",), "previous panel"),
            Action("panel_1", ("1",), "jump to panel 1, counting what shows"),
            Action("panel_2", ("2",), "jump to panel 2, counting what shows"),
            Action("panel_3", ("3",), "jump to panel 3, counting what shows"),
            Action("panel_4", ("4",), "jump to panel 4, counting what shows"),
            Action("panel_5", ("5",), "jump to panel 5, counting what shows"),
            Action("panel_6", ("6",), "jump to panel 6, counting what shows"),
            Action("panel_7", ("7",), "jump to panel 7, counting what shows"),
            Action("panel_8", ("8",), "jump to panel 8, counting what shows"),
            Action("panel_9", ("9",), "jump to panel 9, counting what shows"),
            Action("widgets", ("e",), "choose which panels Home shows, and their order"),
            Action(
                "maximize",
                ("+",),
                "maximise the selected panel to fill Home, or restore; in the calendar grid, more shades",
            ),
            Action("shades_more", ("=",), "in the calendar grid, more heat shades"),
            Action("shades_less", ("-", "_"), "in the calendar grid, fewer heat shades"),
            Action("restore", ("esc",), "back to every panel from a maximised one"),
            Action("select", ("enter",), "open the view behind this cell — Esc comes back"),
            Action("launch", ("L",), "resume the selected session in its own tool"),
            Action("close", (".", "home"), "the full explorer"),
            Action("quit", ("q",), "quit"),
            Action("toggle_start", ("!",), "start OpenTab on Home (`start` in the config file)"),
            Action("mode_time", ("t",), "explorer, by time"),
            Action("mode_projects", ("p",), "explorer, by project"),
            Action("mode_harnesses", ("u",), "explorer, by harness"),
            Action("mode_machines", ("m",), "explorer, by machine"),
            Action("trends", ("T",), "trends, floating above"),
            Action("prices", ("P",), "the price table, floating above"),
            Action("range", ("R",), "set the date range"),
            Action("reload", ("r",), "reload the data, and Claude's limits when they are on"),
            Action(
                "plan_limits",
                ("a",),
                "turn live Claude / ChatGPT plan limits on (asks first) or off",
            ),
            Action("api_prices", ("$",), "price subscription usage at API list rates"),
            Action("help", ("?",), "the cheat sheet, floating above"),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("whats_new", ("W",), "what's new in this release, floating above"),
            Action("notices", ("N",), "notifications — reread the toasts that faded"),
            Action("theme", ("C",), "colour theme picker"),
            Action("harness", ("H",), "harness picker / fleet filter"),
            Action("machine", ("M",), "machine filter (fleet)"),
            Action("demo_toggle", ("D",), "flip demo anonymization in place"),
        ),
    ),
    Context(
        "trends",
        "The T overlay: tab strip, bar charts, calendar, ranked rows. Sub-states\n"
        "(a focused chart, a drilled row's session list) have their own sections\n"
        "below and fall back here for anything they don't name.",
        None,
        (
            Action("tab_prev", ("h", "left"), "previous Trends tab"),
            Action("tab_next", ("l", "right"), "next Trends tab"),
            Action("select", ("enter",), "focus the chart / drill into a row"),
            Action("down", ("j", "down"), "page the shown month/week/year · move the row cursor"),
            Action("up", ("k", "up"), "page newer · move the row cursor"),
            Action("older", ("[",), "page older (alias)"),
            Action("newer", ("]",), "page newer (alias)"),
            Action("shades_more", ("+", "="), "more heat shades (Calendar)"),
            Action("shades_less", ("-", "_"), "fewer heat shades (Calendar)"),
            Action("sort", ("s", "S"), "sort a ranked tab (Models/Providers/…)"),
            Action("sort_reverse", ("~",), "reverse a ranked tab's sort order"),
            Action("back", ("esc",), "leave the focused chart / drill, else close"),
            Action("close", ("q", "T"), "close the overlay"),
            Action("api_prices", ("$",), "re-price the charts at API list rates"),
            Action("chart_metric", ("#",), "chart cost or tokens"),
            Action("help", ("?",), "the cheat sheet, floating above"),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("prices", ("P",), "the price table, floating above"),
            Action("whats_new", ("W",), "what's new in this release, floating above"),
            Action("theme", ("C",), "colour theme picker"),
            Action("harness", ("H",), "harness picker / fleet filter"),
            Action("machine", ("M",), "machine filter (fleet)"),
            Action("demo_toggle", ("D",), "flip demo anonymization in place"),
        ),
    ),
    Context(
        "trends.chart",
        "A focused Daily/Weekly/Monthly chart or the Calendar grid (Enter focused it).",
        "trends",
        (
            Action("cursor_left", ("left",), "walk the bar / day cursor left"),
            Action("cursor_right", ("right",), "walk the bar / day cursor right"),
            Action("cursor_up", ("up",), "cursor up (a day · a week on Daily)"),
            Action("cursor_down", ("down",), "cursor down (a day · a week on Daily)"),
            Action("select", ("enter",), "drill into the highlighted bar / day"),
            Action("back", ("esc",), "unfocus — back to tab navigation"),
        ),
    ),
    Context(
        "trends.drill",
        "A ranked row's drill (Models: Economics/Sessions; other rows: sessions).",
        "trends",
        (
            *_SCROLL,
            Action("select", ("enter",), "show Sessions / open the selected session"),
            Action("tab_prev", ("h",), "previous model subtab, else leave the drill, previous tab"),
            Action("tab_next", ("l", "right"), "next model subtab, else leave the drill, next tab"),
            Action("back", ("esc", "left", "backspace"), "back to the ranked rows"),
            Action("export_annotated", ("E",), "export displayed sessions with authored tags"),
        ),
    ),
    Context(
        "prices",
        "The P overlay's model table. The per-model session drill falls back here.",
        None,
        (
            Action("cycle_view", ("p",), "cycle the view: flat · vendor · provider · models.dev"),
            Action("tab_prev", ("h", "left"), "previous view"),
            Action("tab_next", ("l", "right"), "next view"),
            Action("pin", ("space",), "pin this model ★"),
            *_SCROLL_WITHOUT_SPACE,
            Action("select", ("enter",), "the sessions that used this model"),
            Action("sort", ("s", "S"), "sort the price table"),
            Action("sort_reverse", ("~",), "reverse the price table's sort order"),
            Action("filter", ("f", "/"), "filter the model list"),
            Action("refresh", ("r", "R"), "refresh the rates from models.dev"),
            Action("export", ("e",), "export the price table to CSV"),
            Action("back", ("esc",), "close (from the model list)"),
            Action("close", ("q", "P"), "close the overlay"),
            Action("trends", ("T",), "trends, floating above"),
            Action("whats_new", ("W",), "what's new in this release, floating above"),
            Action("help", ("?",), "the cheat sheet, floating above"),
            Action("conversation_search", ("ctrl-f",), "search retained conversation text"),
            Action("theme", ("C",), "colour theme picker"),
            Action("harness", ("H",), "harness picker / fleet filter"),
            Action("machine", ("M",), "machine filter (fleet)"),
            Action("demo_toggle", ("D",), "flip demo anonymization in place"),
            Action(
                "api_prices",
                ("$",),
                "toggle $ estimates: recorded vs recorded + list-price estimates",
            ),
        ),
    ),
    Context(
        "prices.sessions",
        "A model's session list inside P (it only scrolls and steps back out).",
        "prices",
        (
            # The parent table owns Space for pinning; the session drill replaces
            # that action so its local page-down binding can own Space instead.
            Action("pin", (), "pinning is available only in the model table"),
            *_SCROLL,
            Action("back", ("esc", "left", "backspace"), "back to the model list"),
            Action("export_annotated", ("E",), "export displayed sessions with authored tags"),
        ),
    ),
    Context(
        "menu",
        "Every small picker shares these: the H harness/source menus, M machines,\n"
        "s sort, C themes, D demo, L launch, w compare model. A per-picker section below\n"
        "overrides one picker; this section re-teaches all of them at once.",
        None,
        (
            Action("down", ("j", "down"), "move the highlight down"),
            Action("up", ("k", "up"), "move the highlight up"),
            Action("first", ("g",), "jump to the first row"),
            Action("last", ("G",), "jump to the last row"),
            Action("select", ("enter",), "apply the highlighted row"),
            Action("cancel", ("esc", "backspace", "q"), "cancel, change nothing"),
        ),
    ),
    Context(
        "menu.search-project",
        "Search projects by typing; arrows select and printable keys stay in the query.",
        "menu",
        (
            Action("down", ("down",), "move the highlight down"),
            Action("up", ("up",), "move the highlight up"),
            Action("first", ("home",), "jump to the first row"),
            Action("last", ("end",), "jump to the last row"),
            Action("cancel", ("esc",), "back to filters"),
        ),
    ),
    Context(
        "menu.source",
        "The H data-source picker (off a fleet).",
        "menu",
        (
            Action("advance", ("H",), "H again walks the list"),
            Action("mode", ("tab", "h", "l", "left", "right"), "single ↔ multiple harnesses"),
            Action("toggle", ("space", "x"), "check / uncheck a harness in Multiple"),
            Action("check_all", ("a",), "check all · clear all in Multiple"),
        ),
    ),
    Context(
        "menu.harness",
        "The H harness filter (in a fleet).",
        "menu",
        (
            Action("advance", ("H",), "H again walks the list"),
            Action("mode", ("tab", "h", "l", "left", "right"), "single ↔ multiple harnesses"),
            Action("toggle", ("space", "x"), "check / uncheck a harness in Multiple"),
            Action("check_all", ("a",), "check all · clear all in Multiple"),
        ),
    ),
    Context(
        "menu.machine",
        "The M machine filter.",
        "menu",
        (
            Action("advance", ("M",), "M again walks the list"),
            Action("mode", ("tab", "h", "l", "left", "right"), "single ↔ multiple machines"),
            Action("toggle", ("space", "x"), "check / uncheck a machine in Multiple"),
            Action("check_all", ("a",), "check all · clear all in Multiple"),
        ),
    ),
    Context(
        "menu.sort",
        "The s sort picker.",
        "menu",
        (Action("advance", ("s",), "s again walks the list"),),
    ),
    Context(
        "menu.range",
        "R date-range presets; unbound printable keys type into the range field.",
        "menu",
        (
            Action("next_field", ("tab",), "next field: From / To, then the range"),
            Action("previous_field", ("shift-tab",), "previous field"),
            Action("quick_expression", ("/",), "back to the range field"),
            Action("all_time", ("a",), "reset to all time"),
        ),
    ),
    Context(
        "menu.theme",
        "The C theme picker (j/k live-preview; Esc reverts).",
        "menu",
        (
            Action("advance", ("C",), "C again walks the list"),
            Action("cancel", ("esc", "q"), "cancel and revert the preview"),
        ),
    ),
    Context(
        "menu.home",
        "The e picker on Home: which panels show, and in what order.",
        "menu",
        (
            Action("toggle", ("space", "x"), "show / hide the panel"),
            Action("wider", (">", "l", "right"), "make the panel wider, where it allows"),
            Action("narrower", ("<", "h", "left"), "make the panel narrower, where it allows"),
            Action("move_up", ("K",), "move the panel up"),
            Action("move_down", ("J",), "move the panel down"),
            Action("defaults", ("d",), "back to the default panels"),
            Action("cancel", ("esc", "q", "e"), "cancel, Home unchanged"),
        ),
    ),
    Context(
        "menu.demo",
        "The D anonymize picker (a multi-check list).",
        "menu",
        (
            Action("toggle", ("space", "x"), "check / uncheck the category"),
            Action("check_all", ("a",), "check all · clear all"),
            Action("cancel", ("esc", "q", "D"), "cancel, demo state unchanged"),
        ),
    ),
    Context(
        "menu.launch",
        "The L launch picker. Each target also answers to its first letter --\n"
        "those shortcuts follow the target names and are not remappable.",
        "menu",
        (Action("cancel", ("esc", "backspace", "q"), "cancel the launch"),),
    ),
    Context(
        "menu.whatif",
        "The w compare-model picker.",
        "menu",
        (
            Action("advance", ("w",), "w again walks the list"),
            Action("catalog", ("tab", "h", "l", "left", "right"), "your models ↔ the catalog"),
            Action("filter", ("f", "/"), "filter the model list"),
        ),
    ),
    Context(
        "menu.whatif.filter",
        "Typing in the compare-model picker's filter (printable keys edit the query).",
        None,
        (
            Action("select", ("enter",), "pick the highlighted model"),
            Action("cancel", ("esc",), "drop the query, back to the list keys"),
            Action("erase", ("backspace",), "delete the last character"),
            Action("clear", ("ctrl-u",), "clear the query"),
            Action("down", ("down", "ctrl-n"), "move the highlight down"),
            Action("up", ("up", "ctrl-p"), "move the highlight up"),
        ),
    ),
    Context(
        "menu.tags",
        "The tag editor and bulk tag menus (printable keys type into the search).",
        None,
        (
            Action("select", ("enter",), "apply; a typed unchecked match is checked first"),
            Action("cancel", ("esc",), "cancel, change nothing"),
            Action("toggle", ("tab",), "check / uncheck the highlighted tag"),
            Action("rename", ("ctrl-e",), "rename the highlighted tag everywhere"),
            Action("delete_tag", ("ctrl-d",), "delete the highlighted tag everywhere (confirms)"),
            Action("down", ("down", "ctrl-n"), "move the highlight down"),
            Action("up", ("up", "ctrl-p"), "move the highlight up"),
            Action("erase", ("backspace",), "delete the last character"),
            Action("clear", ("ctrl-u",), "clear the search"),
        ),
    ),
    Context(
        "filter",
        "Typing in the live / filter line (printable keys edit the query).",
        None,
        (
            Action("confirm", ("enter",), "keep the filter and leave the line"),
            Action("cancel", ("esc",), "restore the query from before"),
            Action("erase", ("backspace",), "delete the last character"),
            Action("clear", ("ctrl-u",), "clear the query"),
            Action("complete", ("tab",), "complete the #tag being typed"),
            Action("down", ("down",), "move the selection down, filter stays live"),
            Action("up", ("up",), "move the selection up"),
        ),
    ),
    Context(
        "work",
        "The experimental Work list and an open work item (other keys are swallowed).",
        None,
        (
            Action("select", ("enter",), "open the item / resume the selected session"),
            Action("back", ("esc", "backspace"), "close a dialog, the item, then Work"),
            *_SCROLL_WITHOUT_SPACE,
            Action(
                "section_next", ("l", "right", "tab"), "next section: open, done, unknown, archived"
            ),
            Action("section_prev", ("h", "left", "shift-tab"), "previous section"),
            Action("create", ("c",), "create an empty work item"),
            Action("title", ("t",), "rename the item"),
            Action("next_step", ("e",), "edit the next step"),
            Action("view_step", ("v",), "read the full next step"),
            Action("state", ("s",), "choose the item's state"),
            Action("cycle_state", ("S",), "cycle to the next configured state"),
            Action("archive", ("a",), "archive / unarchive the item"),
            Action("reopen", ("o",), "reopen a done or archived item"),
            Action("attach", ("A",), "attach a session to this item"),
            Action("detach", ("d",), "detach the selected session"),
            Action("move", ("m",), "move the selected session to another item"),
            Action("resume", ("L",), "resume a linked session in its own tool"),
            Action("note", ("n",), "note the selected linked session"),
            Action("filter", ("f", "/"), "search titles and next steps"),
            Action("clear_filter", ("x",), "clear the search"),
            Action("scope", ("F",), "follow / ignore session filters"),
            Action("show_ignored", ("I",), "include ignored sessions"),
            Action("reload", ("r",), "reload work items"),
            Action("api_prices", ("$",), "recorded cost / API estimate"),
        ),
    ),
    Context(
        "input",
        "Text prompts and date-range fields (printables type).",
        None,
        (
            Action("confirm", ("enter",), "accept the value"),
            Action("cancel", ("esc",), "cancel, keep what was there"),
            Action("erase", ("backspace",), "delete the last character"),
            Action("kill_line", ("ctrl-u",), "clear the whole line"),
            Action("kill_word", ("ctrl-w",), "delete the last word"),
        ),
    ),
    Context(
        "input.range",
        "The R range field (focused on open) and From / To; empty bounds stay open.",
        "input",
        (
            Action("next_field", ("tab",), "next field: range, presets, From, To"),
            Action("previous_field", ("shift-tab",), "previous field"),
            Action("presets", ("down", "up"), "move to the preset list"),
        ),
    ),
    Context(
        "search",
        "Full-screen retained conversation search and reader.",
        None,
        (
            Action("edit", ("ctrl-f", "/"), "focus the query input"),
            Action("filters", ("ctrl-g",), "open search filters"),
            Action("prev_tab", ("h", "left"), "switch Results / Conversation tabs"),
            Action("next_tab", ("l", "right"), "switch Results / Conversation tabs"),
            Action("focus_next", ("tab",), "finish editing / move focus to results or preview"),
            Action("focus_previous", ("shift-tab",), "finish editing / move focus back"),
            Action("open", ("enter",), "commit the query / open the selected hit"),
            Action("back", ("esc",), "leave reader / close search"),
            Action("down", ("j", "down"), "move or scroll down"),
            Action("up", ("k", "up"), "move or scroll up"),
            Action(
                "preview_down", ("J",), "scroll the conversation preview without changing focus"
            ),
            Action(
                "preview_up", ("K",), "scroll the conversation preview up without changing focus"
            ),
            Action("page_down", ("pgdn",), "page down"),
            Action("page_up", ("pgup",), "page up"),
            Action("scope_session", ("s",), "search only the selected session"),
            Action("scope_all", ("a",), "search all sessions, keeping other filters"),
            Action("scope_menu", ("S",), "choose all sessions or this session"),
            Action(
                "reset_filters",
                ("R",),
                "clear project, harness and dates; keep session scope and query",
            ),
            Action("scope_project", ("p",), "choose a project"),
            Action("scope_harness", ("H",), "choose the harness filter"),
            Action("scope_date", ("d",), "choose UTC message dates"),
            Action("index", ("I",), "explicitly refresh the plaintext index"),
            Action("previous", ("[",), "read earlier messages or text"),
            Action("next", ("]",), "read later messages or text"),
            Action("help", ("?",), "search keys and privacy help"),
            Action("launch", ("L",), "launch / copy the selected session resume command"),
        ),
    ),
    Context(
        "search.edit",
        "Conversation query or scope text entry; printable keys are reserved for text.",
        None,
        (
            Action("open", ("enter",), "focus results / apply the scope field"),
            Action("edit", ("ctrl-f",), "focus the query input"),
            Action("filters", ("ctrl-g",), "open search filters without leaving the query"),
            Action("back", ("esc",), "finish query editing / cancel the scope field"),
            Action("erase", ("backspace",), "delete the last character"),
            Action("clear", ("ctrl-u",), "clear the text"),
            Action("focus_next", ("tab",), "finish editing and focus results"),
            Action("focus_previous", ("shift-tab",), "finish editing and focus preview"),
            Action("down", ("down",), "move or scroll down"),
            Action("up", ("up",), "move or scroll up"),
            Action("page_down", ("pgdn",), "page down"),
            Action("page_up", ("pgup",), "page up"),
        ),
    ),
    Context(
        "prompt.warning",
        "A startup warning about source data that can disappear (other keys are swallowed).",
        None,
        (
            Action("continue", ("enter", "esc"), "continue; show again next run"),
            Action("never", ("d", "D"), "don't show this warning again"),
        ),
    ),
    Context(
        "prompt.star",
        "Optional GitHub star request after three TUI launches (other keys are swallowed).",
        None,
        (
            Action("open", ("o",), "open the repository and stop asking"),
            Action("remind", ("r", "esc"), "remind me in 30 days"),
            Action("dismiss", ("d",), "dismiss permanently"),
        ),
    ),
    Context(
        "prompt.plan-limits",
        "Home's one-time 'show your plan limits?' prompt (other keys are swallowed).",
        None,
        (
            Action("accept", ("y", "Y", "enter"), "turn on and read now"),
            Action("later", ("l", "esc"), "remind me in a week"),
            Action("decline", ("n", "N"), "no thanks — a on Home turns it on later"),
        ),
    ),
    Context(
        "prompt.prices",
        "The one-time 'fetch model prices?' prompt (any other key = not now).",
        None,
        (
            Action("accept", ("y", "Y", "enter"), "fetch now"),
            Action("never", ("d", "D"), "never ask again"),
            Action("decline", ("n", "esc"), "not now, ask next run"),
        ),
    ),
)

BY_NAME: dict[str, Context] = {c.name: c for c in REGISTRY}


class Keymap:
    def __init__(
        self,
        overrides: dict[tuple[str, str], list[str]] | None = None,
        warnings: list[str] | None = None,
    ):
        # Empty override lists explicitly unbind. _table dispatches; _specs labels the UI.
        self.overrides = overrides or {}
        self.warnings = list(warnings or [])
        self._specs: dict[tuple[str, str], tuple[str, ...]] = {}
        self._table: dict[str, dict[int | str, str]] = {}
        for ctx in REGISTRY:
            self._compose(ctx)

    def _rows(self, ctx: Context) -> list[tuple[Action, tuple[str, ...], int]]:
        # Collision precedence: local override, local default, inherited override,
        # inherited default. Local defaults intentionally shadow family bindings.
        rows: list[tuple[Action, tuple[str, ...], int]] = []
        for a in ctx.actions:
            if (ctx.name, a.name) in self.overrides:
                rows.append((a, tuple(self.overrides[(ctx.name, a.name)]), 0))
            else:
                rows.append((a, a.keys, 1))
        if ctx.fallback:
            parent = BY_NAME[ctx.fallback]
            named = {a.name for a in ctx.actions}
            for a in parent.actions:
                if a.name in named:
                    continue
                if (ctx.name, a.name) in self.overrides:
                    rows.append((a, tuple(self.overrides[(ctx.name, a.name)]), 0))
                elif (parent.name, a.name) in self.overrides:
                    rows.append((a, tuple(self.overrides[(parent.name, a.name)]), 2))
                else:
                    rows.append((a, a.keys, 3))
        return rows

    def _compose(self, ctx: Context) -> None:
        rows = self._rows(ctx)
        table: dict[int | str, str] = {}
        explicit_codes: set[int | str] = set()
        for tier in (0, 1, 2, 3):
            for action, specs, at in rows:
                if at != tier:
                    continue
                for spec in specs:
                    try:
                        codes = parse_key(spec)
                    except ValueError as exc:
                        self.warnings.append(f"[{ctx.name}] {action.name}: {exc}")
                        continue
                    for code in codes:
                        if code in table:
                            # Two local user claims warn and resolve by registry order.
                            if tier == 0 and code in explicit_codes:
                                self.warnings.append(
                                    f"[{ctx.name}] {pretty_key(spec)} is bound to both "
                                    f"{table[code]} and {action.name}; {action.name} wins"
                                )
                            else:
                                continue
                        table[code] = action.name
                        if tier == 0:
                            explicit_codes.add(code)
                self._specs.setdefault((ctx.name, action.name), tuple(specs))
        # Warn only when explicit competing claims make an action unreachable. Deliberate
        # empty unbinds and registry-level fallback shadowing are not conflicts.
        for action, specs, _tier in rows:
            live = {c for spec in specs for c in _codes_or_empty(spec)}
            if not live or any(table.get(c) == action.name for c in live):
                continue
            if any(c in explicit_codes for c in live):
                self.warnings.append(
                    f"[{ctx.name}] {action.name} has no key left — all its keys are "
                    "bound to other actions"
                )
        self._table[ctx.name] = table

    def action(self, context: str, key: int | str) -> str | None:
        return self._table[context].get(key)

    def is_action(self, context: str, key: int | str, action: str) -> bool:
        return self._table[context].get(key) == action

    def specs(self, context: str, action: str) -> tuple[str, ...]:
        """Return only effective specs whose codes still dispatch to this action."""
        got = self._specs.get((context, action))
        if got is None:
            parent = BY_NAME[context].fallback
            got = self._specs.get((parent or "", action), ())
        table = self._table.get(context, {})
        return tuple(s for s in got if any(table.get(c) == action for c in _codes_or_empty(s)))

    def label(self, context: str, action: str) -> str:
        specs = self.specs(context, action)
        return pretty_key(specs[0]) if specs else ""

    def labels(self, context: str, action: str) -> list[str]:
        return [pretty_key(s) for s in self.specs(context, action)]

    def chip(self, context: str, *actions: str) -> str:
        return ",".join(p for a in actions if (p := self.label(context, a)))


def typed_char(key: int | str) -> str | None:
    """Return printable input after the keymap has had first chance to bind it."""
    if key == SHIFT_SPACE:
        return " "
    if isinstance(key, int):
        return chr(key) if 32 <= key <= 126 else None
    if isinstance(key, str) and key.isprintable():
        return key
    return None


def _codes_or_empty(spec: str) -> tuple[int | str, ...]:
    try:
        return parse_key(spec)
    except ValueError:
        return ()


DEFAULT = Keymap()


_HEADER = """\
# opentab keymap — every key the TUI answers to, remappable.
#
# Edit, save, and it takes effect on the next start — or press K inside opentab
# to open this file in $EDITOR and have it reloaded the moment you return.
#
# One line per action:            action = key, key, key
#   - the FIRST key is what the footer and the ? cheat sheet print
#   - an empty value unbinds:     export =
#   - a missing line (or file) means the built-in default — delete anything
#     you don't want to change, and new opentab releases can add keys without
#     touching this file.
#
# Key syntax (case-sensitive for letters: S is shift-s):
#   j  G  /  $  1  ö            a single character, ASCII or not
#   enter esc space tab shift-tab backspace delete insert up down left
#   right pgup pgdn home end f1..f12   named keys
#   shift-space                 requires a distinct terminal key sequence
#   ctrl-u  (or ^u)             control chords (letters only)
#   comma                       a literal "," (the bare comma separates keys)
#
# Contexts: each [section] owns the keyboard while its screen is up. The
# pickers share [menu]; a [menu.xxx] line overrides just that picker. The
# Trends sub-states fall back to [trends], the P model drill to [prices].
#
# Ctrl-C always quits and cannot be rebound. Typos here never break the TUI:
# bad lines fall back to the default and land a warning in the N notices.
"""


# Ignore retired user bindings without warnings, and never reuse their names for a new
# meaning. Existing config must not become noisy or silently change behavior on upgrade.
RETIRED_ACTIONS = frozenset({"fold_turns"})


def default_conf_text() -> str:
    out = [_HEADER]
    for ctx in REGISTRY:
        out.append("")
        for line in ctx.doc.splitlines():
            out.append(f"# {line}")
        out.append(f"[{ctx.name}]")
        for action in ctx.actions:
            out.append(f"# {action.doc}")
            keys = ", ".join(action.keys)
            out.append(f"{action.name} =" + (f" {keys}" if keys else ""))
    return "\n".join(out) + "\n"


def ensure_user_keymap(path: str | None = None) -> str:
    path = path or keymap_path()
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(default_conf_text())
        except OSError:
            pass  # Read-only config must not stop the TUI; K can retry and report it.
    return path


def load_user_keymap(path: str | None = None) -> Keymap:
    """Compose user config without letting malformed input block the TUI."""
    path = path or keymap_path()
    overrides: dict[tuple[str, str], list[str]] = {}
    warnings: list[str] = []
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return Keymap()
    except UnicodeDecodeError:
        # UnicodeDecodeError is not an OSError; convert it into the same safe fallback.
        return Keymap(warnings=[f"{path}: not valid UTF-8; using the built-in keys"])
    import configparser

    # Disable interpolation because `%` may be a key; duplicate lines are last-one-wins,
    # and no inline comments keeps `#` and `;` bindable.
    parser = configparser.RawConfigParser(
        delimiters=("=",), comment_prefixes=("#", ";"), strict=False, interpolation=None
    )
    try:
        parser.read_string(text, source=os.path.basename(path))
    except configparser.Error as exc:
        warnings.append(f"keymap unreadable, using defaults: {exc}")
        return Keymap(warnings=warnings)
    for section in parser.sections():
        ctx = BY_NAME.get(section)
        if ctx is None:
            warnings.append(f"unknown section [{section}] ignored")
            continue
        known = {a.name for a in ctx.actions}
        if ctx.fallback:
            known |= {a.name for a in BY_NAME[ctx.fallback].actions}
        for option, value in parser.items(section):
            if option not in known:
                # Retired actions are valid stale config; genuine unknown names still warn.
                if option not in RETIRED_ACTIONS:
                    warnings.append(f"[{section}] unknown action {option!r} ignored")
                continue
            specs = [t.strip() for t in value.split(",") if t.strip()]
            good = []
            for token in specs:
                try:
                    parse_key(token)
                except ValueError as exc:
                    warnings.append(f"[{section}] {option}: {exc} — token dropped")
                else:
                    good.append(token)
            if specs and not good:
                warnings.append(f"[{section}] {option}: no valid key left, using the default")
                continue  # All invalid means fallback, not an accidental unbind.
            overrides[(section, option)] = good
    return Keymap(overrides, warnings)

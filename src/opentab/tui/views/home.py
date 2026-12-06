"""Pure Home cockpit: a live strip over a grid of numbered tiles.

[1] NOW is the cockpit: sessions running now (model, turns, cost, context fill and
how soon it fills), subscription plan meters when a plans report is available, and
today's spend against a usual day with burn and cache hit rate. Below it the
dashboard: the last 30 days as a bar chart with a day cursor, models, projects, what
is worth a look, this month's days, the input-side token mix and 30-day averages;
opt-in panels add today's session lanes, machines, a year's calendar, harnesses and
the weekly rhythm of spend. Every selectable cell names a destination
(`HomeItem.kind` / `key`) that App resolves into an existing view, plus a one-line
hint saying what Enter does there.

Nothing here reads stores or content. Values that need the deferred model scan or a
session's turn rows arrive as None and render as a dash until they are known.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import NamedTuple

from opentab.presentation.formatting import (
    display_width,
    human_duration,
    money,
    pad,
    short_path,
    shorten,
    token_label,
)
from opentab.presentation.heatmap import heat_level

SPARK = "▁▂▃▄▅▆▇█"
# Every cell a meter or chart bar can draw: the TUI keeps these out of reverse video.
METER_CELLS = frozenset(" ▏▎▍▌▋▊▉█━╸─=." + SPARK)
# TODAY lanes: the agent at work, a wait inside the session, your message, running now.
LANE_GLYPHS = {"work": "━", "idle": "─", "prompt": "▲", "live": "●"}
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
LIVE_MINUTES = 20
WORKING_SECONDS = 90  # activity this recent means the agent is still at it
PLAN_STALE_SECONDS = 30 * 60
LIVE_LIMIT = 5
SPLIT_LIMIT = 4
CHART_ROWS = 4
CHART_DAYS = 30
TWO_COLUMNS_MIN = 96
ALERT_LIMIT = 4
LOOK_WRAP = 3  # lines one Worth a look alert may take before it is cut
LANE_LIMIT = 6
# A maximised panel (+ on Home) shows every row; the renderer scrolls past the screen.
ZOOM_LIMIT = 10_000
ZOOM_NAME_CAP = 48
LANE_GAP_SECONDS = 30 * 60  # the Worked column's burst cap: a longer silence is idle
LANE_MIN_SPAN = 3600  # the axis shows at least an hour, so a quick start still reads
LANE_DORMANT_SECONDS = 2 * 3600  # a longer pause is a session left alone, not a wait

# Alert thresholds: loud enough to be worth a line, quiet when nothing stands out.
SESSION_RATIO = 3.0
SESSION_MIN_COST = 1.0
SESSION_BASELINE_MIN = 0.25  # sessions cheaper than this do not define "typical"
SESSION_MIN_HISTORY = 5
RATIO_CAP = 20.0
DAY_RATIO = 2.5
DAY_MIN_HISTORY = 5
MODEL_SHARE_JUMP = 0.25
MODEL_MIN_COST = 1.0
CONTEXT_ALERT = 0.8
CACHE_DROP = 0.15
CACHE_MIN_PROMPT = 200_000
PACE_RATIO = 1.3
RETENTION_SOON_DAYS = 7
PLAN_WARN_PCT = 80.0
# The opt-in panels look at fixed windows ending today, like the 30-day chart: Home is
# about now, so they do not stretch or shrink with the explorer's date range.
CALENDAR_WEEKS = 53
AVERAGE_DAYS = 30
RHYTHM_DAYS = 84
HEAT_LEVELS = 4

# "fill", "half" and "track" draw the plan gauges: a thin line over a dim track, so
# stacked meters stay apart and an empty one still shows its scale.
HEAVY_GLYPHS = {
    **{"tl": "┏", "tr": "┓", "bl": "┗", "br": "┛", "h": "━", "v": "┃"},
    **{"fill": "━", "half": "╸", "track": "─"},
    # Empty, then HEAT_LEVELS cells. Colour carries the level: a full block or shade
    # fills the line gap, so stacked rows merge into bars; a square keeps its cell.
    "heat": "·■■■■",
}
ASCII_GLYPHS = {
    **{"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|"},
    **{"fill": "=", "half": "=", "track": "."},
    "heat": ".:+*#",
}


# Widget sizes in twelfths of a row: quarters, thirds, halves and two-thirds share one grid.
ROW_UNITS = 12
SIZES = {"full": 12, "2/3": 8, "1/2": 6, "1/3": 4, "1/4": 3}
SIZE_MARKS = {"full": "full", "2/3": "⅔", "1/2": "½", "1/3": "⅓", "1/4": "¼"}
LISTS = ("full", "2/3", "1/2", "1/3")
COMPACT = (*LISTS, "1/4")  # panels whose lists and cards still read at a quarter


@dataclass(frozen=True)
class Widget:
    """A Home panel people can show, hide, reorder and (within `sizes`) resize."""

    key: str  # saved in state.json; never rename one
    name: str  # the panel title
    sizes: tuple[str, ...]  # the shares of a row it can take, widest first
    size: str  # the default
    label: str  # what the picker calls it
    min_width: int = 0  # narrower than this, it takes a wider share or a row of its own
    default_show: bool = True


WIDGETS = (
    Widget(
        "now", "NOW", ("full", "2/3", "1/2"), "2/3", "Now: today's spend and running sessions", 56
    ),
    Widget(
        "plans",
        "PLANS",
        ("2/3", "1/2", "1/3", "1/4"),
        "1/3",
        "Plans: subscription limit meters",
        36,
    ),
    Widget("days", "LAST 30 DAYS", LISTS, "2/3", "Last 30 days: chart and pace", 36),
    Widget("models", "MODELS", COMPACT, "1/3", "Models: spend by model", 38),
    Widget("projects", "PROJECTS", COMPACT, "1/3", "Projects: spend by project", 38),
    Widget("look", "WORTH A LOOK", COMPACT, "2/3", "Worth a look", 30),
    Widget(
        "month", "MONTH", COMPACT, "1/3", "Month: this month's days and pace", 32
    ),  # 7 x 4 inside
    Widget(
        "tokens",
        "TOKENS",
        COMPACT,
        "1/3",
        "Tokens: cache hit and token mix",
        40,
    ),
    Widget(
        "averages",
        "AVERAGES",
        COMPACT,
        "1/3",
        "Averages: per day and session",
        30,  # the card shortens its labels to fit a third of a 96-column terminal
    ),
    Widget("today", "TODAY", ("full",), "full", "Today: one lane per session", 0, False),
    Widget("machines", "MACHINES", COMPACT, "1/3", "Machines: local and cached fleet", 30, False),
    Widget(
        "calendar",
        "CALENDAR",
        ("full", "2/3"),
        "full",
        "Calendar: a year of daily spend",
        62,
        False,
    ),
    Widget("harnesses", "HARNESSES", COMPACT, "1/3", "Harnesses: spend by harness", 38, False),
    Widget(
        "rhythm",
        "RHYTHM",
        ("full", "2/3", "1/2"),
        "1/2",
        "Rhythm: spend by weekday and hour",
        36,
        False,
    ),
)
WIDGET_BY_KEY = {w.key: w for w in WIDGETS}
PINNED_WIDGET = "now"  # Home opens on its today line, so it always shows, first


class Slot(NamedTuple):
    key: str
    show: bool
    size: str


def widget_order(saved: object) -> tuple[Slot, ...]:
    """Each widget's slot in display order, from a saved `home_widgets` list.

    Known entries keep their saved order, visibility and size (a size the widget does
    not allow falls back to its default); widgets the list lacks (new in this version)
    join at the end with their default visibility. Malformed entries are skipped here, but the caller keeps
    the raw list, so a newer version's widgets survive a downgrade.
    """
    out: list[Slot] = []
    seen: set[str] = set()
    for entry in saved if isinstance(saved, list) else ():
        key = entry.get("widget") if isinstance(entry, dict) else None
        # A hand-edited list or dict here is unhashable: skip it, never crash Home.
        if (
            isinstance(key, str)
            and key in WIDGET_BY_KEY
            and key not in seen
            and isinstance(entry.get("show"), bool)
        ):
            seen.add(key)
            w = WIDGET_BY_KEY[key]
            size = entry.get("size") if entry.get("size") in w.sizes else w.size
            out.append(Slot(key, entry["show"] or key == PINNED_WIDGET, size))
    out += [Slot(w.key, w.default_show, w.size) for w in WIDGETS if w.key not in seen]
    out.sort(key=lambda slot: slot.key != PINNED_WIDGET)  # stable: Now first, rest in order
    return tuple(out)


def save_widget_order(order: Sequence[Slot], saved: object) -> list[dict]:
    """The `home_widgets` list to store: this order, then unknown entries kept as found."""
    # A known entry keeps any field this version does not write (a newer one's).
    found = {
        e["widget"]: e
        for e in reversed(saved if isinstance(saved, list) else ())
        if isinstance(e, dict) and isinstance(e.get("widget"), str)
    }
    known = [
        {**found.get(k, {}), "widget": k, "show": bool(on), "size": size} for k, on, size in order
    ]
    keep = [
        e
        for e in (saved if isinstance(saved, list) else ())
        if not (
            isinstance(e, dict)
            and isinstance(e.get("widget"), str)
            and e["widget"] in WIDGET_BY_KEY
        )
    ]
    return known + keep


def resize(slot: Slot, step: int) -> Slot:
    """The slot one size wider (step -1) or narrower (+1), staying within its sizes."""
    sizes = WIDGET_BY_KEY[slot.key].sizes
    i = sizes.index(slot.size) if slot.size in sizes else 0
    return slot._replace(size=sizes[max(0, min(len(sizes) - 1, i + step))])


def pack_rows(slots: Sequence[tuple[str, str]], width: int) -> list[list[tuple[str, int]]]:
    """Rows of (widget, columns): shares fill a row in order, the last row's slack and
    any leftover go to its panels, and a share narrower than its widget's minimum
    starts a row instead. A row's panels split all of its width, so a ⅔ NOW alone (no
    plan data, so no PLANS) still fills it. On a narrow screen every panel takes the
    whole width."""
    rows: list[list[tuple[str, str]]] = []
    used = 0
    for key, size in slots:
        if width < TWO_COLUMNS_MIN:
            rows.append([(key, "full")])
            continue
        units = SIZES.get(size, ROW_UNITS)
        row = rows[-1] if rows else []
        # A share's narrowest width is its fraction of the row (slack only widens it).
        fits = (
            row
            and used + units <= ROW_UNITS
            and all(s in SIZES for _k, s in row)
            and all(
                width * SIZES[s] // ROW_UNITS >= WIDGET_BY_KEY[k].min_width
                for k, s in (*row, (key, size))
            )
        )
        if fits:
            row.append((key, size))
            used += units
        else:
            rows.append([(key, size)])
            used = units
    out = []
    for row in rows:
        total = sum(SIZES.get(s, ROW_UNITS) for _k, s in row)
        widths = [width * SIZES.get(s, ROW_UNITS) // total for _k, s in row]
        widths[-1] += width - sum(widths)
        out.append([(k, w) for (k, _s), w in zip(row, widths)])
    return out


@dataclass(frozen=True)
class HomeSession:
    id: str
    started: str  # created_at, naive local "YYYY-MM-DD HH:MM:SS"
    last_active: str  # ended_at, falling back to started
    cost: float
    harness: str  # short harness tag ("cc", "cx"), "" for a single harness
    title: str
    worked_seconds: float | None = None
    source: str = ""  # full harness name, for retention
    project: str = ""  # short project name


@dataclass(frozen=True)
class LiveSession:
    session: HomeSession
    context: float | None  # last turn's context fill, 0..1; None when unknown
    model: str = ""
    turns: int = 0
    trend: str = ""  # "↑" growing, "→" flat, "" unknown
    turns_left: int | None = None  # turns until the window fills at the recent growth
    history: tuple[float, ...] = ()  # context fill per recent turn, oldest first, 0..1


@dataclass(frozen=True)
class Lane:
    """One session's day: when the agent ran and when you wrote, as local epochs."""

    session: HomeSession
    times: tuple[float, ...]  # every model request, sorted
    prompts: tuple[float, ...] = ()  # your messages
    live: bool = False


@dataclass(frozen=True)
class PlanGauge:
    name: str  # "Plus", "Max"
    week: float | None  # weekly meter percent
    week_approx: bool
    week_reset: str  # countdown to the reset: "3d5h", "2h14m", "reset"
    short: float | None  # 5-hour meter percent
    short_reset: str
    runs_out: str  # "Thu 14:00" when the week runs out before it resets, else ""
    vendor: str = ""  # "ChatGPT", "Claude"
    observed: str = ""  # age of the reading: "12m ago", "just now"
    stale: bool = False  # the reading is old enough that the meter may have moved
    hint: str = ""  # a dim line under a stale meter: how to read it live
    month: float | None = None  # a monthly quota's percent (Copilot), when it has one
    month_reset: str = ""
    month_detail: str = ""  # what the percent counts: "$2.27 of $15.00 AI credits"

    @property
    def label(self) -> str:
        return f"{self.vendor} {self.name}".strip() if self.vendor else self.name


@dataclass(frozen=True)
class Outlier:
    kind: str  # destination kind: "session", "day", "model", "note"
    key: str
    text: str


@dataclass(frozen=True)
class HomeMachine:
    name: str
    status: str
    loaded: bool
    pulled_at: float | None = None  # local file mtime as epoch seconds, not exported_at

    def freshness(self, now: datetime) -> str:
        if self.pulled_at is None:
            return self.status
        age = now.timestamp() - self.pulled_at
        if age < 60:
            return "pulled just now"
        for seconds, unit in ((86400, "d"), (3600, "h"), (60, "m")):
            if age >= seconds:
                return f"pulled {int(age // seconds)}{unit} ago"
        return self.status


@dataclass(frozen=True)
class TokenWindow:
    """Prompt-side tokens and output over a window ending today."""

    label: str  # "today", "7 days", "30 days"
    uncached: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0

    @property
    def total_input(self) -> int:
        return self.uncached + self.cache_read + self.cache_write


@dataclass(frozen=True)
class Averages:
    """The last `days` days: spend per day and per session, sessions and worked time."""

    days: int
    active_days: int  # days a session started
    sessions: int
    spend: float
    median_session: float | None
    mean_session: float | None
    worked_seconds: float | None  # None when no session in the window logs working time


@dataclass(frozen=True)
class Cockpit:
    now: datetime
    live: tuple[LiveSession, ...]
    last: HomeSession | None  # newest session, for the strip when nothing runs
    today: float
    usual_day: float | None
    burn: float | None  # today's spend per worked hour
    cache_hit: float | None  # today's cache reads / prompt tokens
    spark: tuple[float, ...]  # the last 30 days, oldest first
    week: float
    usual_week: float | None
    month: float
    usual_month: float | None
    models: tuple[tuple[str, float], ...] | None  # None until the model scan ran
    projects: tuple[tuple[str, float], ...] = ()
    outliers: tuple[Outlier, ...] = ()
    range_label: str = "all time"
    plans: tuple[PlanGauge, ...] = ()
    pace: float | None = None  # this calendar month at its current pace
    chart_day: int = CHART_DAYS - 1  # the chart cursor, 0 = 29 days ago
    estimated: bool = False  # dollars are API-equivalent estimates, not recorded spend
    # (vendor, note) lines in PLANS for a plan without meters: how to turn its live
    # limits on, or what the read is doing ("reading…", an error).
    plan_notes: tuple[tuple[str, str], ...] = ()
    scope: str = ""  # the one harness Home shows ("Grok Build"), "" when several
    lanes: tuple[Lane, ...] | None = None  # today's sessions; None while they are read
    machines: tuple[HomeMachine, ...] = ()
    calendar: tuple[float, ...] = ()  # daily spend from a Monday CALENDAR_WEEKS back to today
    calendar_back: int = 0  # the calendar cursor, in days before today
    month_day: int = 0  # the MONTH cursor, a day of this month; 0 is today
    last_month: float = 0.0  # last calendar month's spend, for the MONTH pace line
    calendar_levels: int = HEAT_LEVELS  # shades in the calendar, shared with Trends · Calendar
    focus: str = ""  # the grid stepped into with Enter ("calendar", "chart"): arrows move it
    harnesses: tuple[tuple[str, float], ...] = ()
    tokens: tuple[TokenWindow, ...] | None = None  # None until the model scan ran
    averages: Averages | None = None
    rhythm: tuple[tuple[float, ...], ...] = ()  # spend by weekday (Mon first) × start hour


@dataclass(frozen=True)
class HomeItem:
    line: int
    column: int
    length: int
    kind: str  # destination, e.g. "explorer", "session", "chartday", "machine", "note"
    key: str
    panel: int = 0
    hint: str = ""


@dataclass(frozen=True)
class Pick:
    """A clickable grid cell (a calendar day) that moves a cursor rather than an item."""

    line: int
    column: int
    kind: str  # "calday" or "monthday"
    value: int  # "calday": days before today; "monthday": the day of the month
    width: int = 1  # columns a click lands on


@dataclass(frozen=True)
class Span:
    line: int
    column: int
    length: int
    role: str  # "bar", "title", "dim", "alert", "warn", "sel", "pick", "heat1".., "cal1"..


@dataclass(frozen=True)
class Box:
    panel: int
    top: int  # first line (the titled border)
    bottom: int  # last line (the closing border)
    left: int
    right: int  # last column, inclusive
    widget: str = ""  # the WIDGETS key it shows


@dataclass(frozen=True)
class HomeLayout:
    lines: tuple[str, ...]
    items: tuple[HomeItem, ...] = ()
    spans: tuple[Span, ...] = ()
    boxes: tuple[Box, ...] = ()
    picks: tuple[Pick, ...] = ()


# --- Digest ------------------------------------------------------------------


def _day(value: str) -> str:
    return value[:10]


def _parse(ts: str) -> datetime | None:
    try:
        return datetime.strptime(ts[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def local_age(ts: str, now: datetime) -> str:
    """Age of a store timestamp, which is naive local time."""
    then = _parse(ts)
    if then is None:
        return ""
    secs = (now - then).total_seconds()
    if secs < 60:
        return "now"
    if secs < 3600:
        return f"{int(secs // 60)}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    return f"{int(secs // 86400)}d"


def _countdown(epoch: float | None, now: float) -> str:
    """Time left to a reset, to the minute: "42m", "2h14m", "3d5h".

    Home's cockpit is rebuilt each minute, so the countdown moves on its own.
    """
    if epoch is None:
        return ""
    secs = epoch - now
    if secs <= 0:
        return "reset"
    mins = int(secs // 60)
    if mins < 60:
        return f"{mins}m"
    hours, mins = divmod(mins, 60)
    if hours < 24:
        return f"{hours}h{mins:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours}h" if hours else f"{days}d"


def activity(session: HomeSession, now: datetime) -> str:
    """ "working" while the agent logged something in the last moments, else "idle 7m"."""
    then = _parse(session.last_active or session.started)
    if then is None:
        return ""
    secs = (now - then).total_seconds()
    if secs <= WORKING_SECONDS:
        return "working"
    return f"idle {local_age(session.last_active, now)}"


def is_live(session: HomeSession, now: datetime, minutes: int = LIVE_MINUTES) -> bool:
    then = _parse(session.last_active or session.started)
    # A clock a little ahead of ours (another machine) still counts as running.
    return then is not None and now - then <= timedelta(minutes=minutes)


def context_outlook(sizes: Sequence[int], window: int) -> tuple[float | None, str, int | None]:
    """(fill, trend, turns until full) from a session's per-turn prompt sizes."""
    sizes = [s for s in sizes if s > 0]
    if not sizes or window <= 0:
        return None, "", None
    fill = min(1.0, sizes[-1] / window)  # a misread window must not show 140%
    if fill >= 1.0:
        return fill, "↑", 0
    recent = sizes[-6:]
    if len(recent) < 2:
        return fill, "", None
    growth = (recent[-1] - recent[0]) / (len(recent) - 1)
    if growth <= window * 0.002:
        return fill, "→", None
    left = max(0, int((window - sizes[-1]) / growth))
    return fill, "↑", left


def lane_points(rows: Sequence[Mapping]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """(request times, message times) from turn rows; subagent requests count as work."""
    times: list[float] = []
    prompts: list[float] = []
    seen: set = set()
    for row in rows:
        then = _parse(str(row.get("time") or ""))
        if then is None:
            continue
        epoch = then.timestamp()
        times.append(epoch)
        prompt = row.get("prompt_id")
        if not row.get("depth") and prompt and prompt not in seen:
            seen.add(prompt)
            prompts.append(epoch)  # the first request answers the message
    return tuple(sorted(times)), tuple(sorted(prompts))


def lane_cells(lane: Lane, start: float, end: float, cells: int) -> list[str]:
    """Each cell's state over [start, end): "work", "prompt", "idle", "live" or ""."""
    out = [""] * cells
    if cells <= 0 or end <= start or not lane.times:
        return out
    step = (end - start) / cells

    def cell(t: float) -> int:
        return int((t - start) // step)

    def mark(a: float, b: float, state: str) -> None:
        if b < start or a >= end:
            return
        for i in range(max(0, cell(a)), min(cells - 1, cell(b)) + 1):
            if not out[i] or (state == "work" and out[i] == "idle"):
                out[i] = state

    times = lane.times
    prompts = set(lane.prompts)
    for a, b in zip(times, times[1:]):
        if b not in prompts and b - a <= LANE_GAP_SECONDS:
            mark(a, b, "work")
        elif b - a <= LANE_DORMANT_SECONDS:
            mark(a, b, "idle")  # waiting on you, or a pause short of leaving it
    if lane.live:
        mark(times[-1], end, "idle")
    for t in times:
        mark(t, t, "work")
    for t in lane.prompts:
        if start <= t < end:
            out[cell(t)] = "prompt"
    if lane.live:
        out[cells - 1] = "live"
    return out


def daily_spend(sessions: Sequence[HomeSession]) -> dict[str, float]:
    """Spend per start day; a session counts on the day it started, like the Days panel."""
    out: dict[str, float] = {}
    for session in sessions:
        day = _day(session.started)
        if len(day) == 10:
            out[day] = out.get(day, 0.0) + session.cost
    return out


def _window(daily: Mapping[str, float], end: date, days: int) -> float:
    return sum(daily.get((end - timedelta(days=i)).isoformat(), 0.0) for i in range(days))


def _usual(values: Sequence[float]) -> float | None:
    # No history is "unknown", not "usually free": callers print a dash.
    return median(values) if any(v > 0 for v in values) else None


def spend_windows(daily: Mapping[str, float], today: date) -> dict:
    """Today, 7 and 30 days against the median of the periods just before them."""
    prior_days = [
        daily[d]
        for i in range(1, 29)
        if daily.get(d := (today - timedelta(days=i)).isoformat(), 0.0) > 0
    ]
    weeks = [_window(daily, today - timedelta(days=7 * k), 7) for k in range(1, 5)]
    months = [_window(daily, today - timedelta(days=30 * k), 30) for k in range(1, 4)]
    return {
        "today": daily.get(today.isoformat(), 0.0),
        "usual_day": median(prior_days) if prior_days else None,
        "week": _window(daily, today, 7),
        "usual_week": _usual(weeks),
        "month": _window(daily, today, 30),
        "usual_month": _usual(months),
        "spark": tuple(
            daily.get((today - timedelta(days=i)).isoformat(), 0.0)
            for i in range(CHART_DAYS - 1, -1, -1)
        ),
    }


def calendar_days(daily: Mapping[str, float], today: date) -> tuple[float, ...]:
    """Daily spend from the Monday CALENDAR_WEEKS - 1 weeks before this one to today."""
    start = today - timedelta(days=today.weekday() + 7 * (CALENDAR_WEEKS - 1))
    return tuple(
        daily.get((start + timedelta(days=i)).isoformat(), 0.0)
        for i in range((today - start).days + 1)
    )


def harness_spend(sessions: Sequence[HomeSession]) -> tuple[tuple[str, float], ...]:
    totals: dict[str, float] = {}
    for s in sessions:
        name = s.source or "unknown"
        totals[name] = totals.get(name, 0.0) + s.cost
    return tuple(sorted(((n, c) for n, c in totals.items() if c > 0), key=lambda kv: -kv[1]))


def token_windows(per_day: Mapping[str, Sequence[int]], today: date) -> tuple[TokenWindow, ...]:
    """Today, 7 and 30 days from per-day (uncached, cache read, cache write, output)."""
    out = []
    for label, days in (("today", 1), ("7 days", 7), ("30 days", 30)):
        sums = [0, 0, 0, 0]
        for i in range(days):
            row = per_day.get((today - timedelta(days=i)).isoformat())
            if row:
                sums = [a + int(b) for a, b in zip(sums, row)]
        out.append(TokenWindow(label, *sums))
    return tuple(out)


def range_averages(
    sessions: Sequence[HomeSession], today: date, days: int = AVERAGE_DAYS
) -> Averages:
    first = (today - timedelta(days=days - 1)).isoformat()
    last = today.isoformat()
    inside = [s for s in sessions if first <= _day(s.started) <= last]
    costs = [s.cost for s in inside]
    worked = [s.worked_seconds for s in inside if s.worked_seconds is not None]
    return Averages(
        days,
        len({_day(s.started) for s in inside}),
        len(inside),
        sum(costs),
        median(costs) if costs else None,
        sum(costs) / len(costs) if costs else None,
        sum(worked) if worked else None,
    )


def week_rhythm(
    sessions: Sequence[HomeSession], today: date, days: int = RHYTHM_DAYS
) -> tuple[tuple[float, ...], ...]:
    """Spend by weekday and the hour a session started, over the last `days` days."""
    grid = [[0.0] * 24 for _ in range(7)]
    first = (today - timedelta(days=days - 1)).isoformat()
    for s in sessions:
        started = _parse(s.started)
        if started is None or not first <= started.date().isoformat() <= today.isoformat():
            continue
        grid[started.weekday()][started.hour] += s.cost
    return tuple(tuple(row) for row in grid)


def month_pace(daily: Mapping[str, float], today: date) -> tuple[float | None, float]:
    """(this calendar month at its current pace, last month's total)."""
    month = today.strftime("%Y-%m")
    so_far = sum(v for d, v in daily.items() if d.startswith(month))
    first = today.replace(day=1)
    last_month = (first - timedelta(days=1)).strftime("%Y-%m")
    previous = sum(v for d, v in daily.items() if d.startswith(last_month))
    if so_far <= 0 or today.day < 3:  # two days say little about a month
        return None, previous
    days = calendar.monthrange(today.year, today.month)[1]
    return so_far / today.day * days, previous


def burn_rate(sessions: Sequence[HomeSession], today: date) -> float | None:
    """Today's spend per worked hour; None without recorded working time."""
    todays = [s for s in sessions if _day(s.started) == today.isoformat()]
    worked = sum(s.worked_seconds or 0.0 for s in todays)
    if worked < 60:
        return None
    return sum(s.cost for s in todays) / (worked / 3600)


def _ratio(value: float, usual: float) -> str:
    ratio = value / usual
    if ratio >= RATIO_CAP:
        return f">{RATIO_CAP:.0f}×"
    return f"{ratio:.0f}×" if ratio >= 10 else f"{ratio:.1f}×"


def _epoch(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


reading_epoch = _epoch  # a plan reading's observed_at (ISO or epoch) as an epoch


def _until(epoch: float | None, now: float) -> str:
    if epoch is None:
        return ""
    secs = epoch - now
    if secs <= 0:
        return "reset"
    if secs < 3600:
        return f"{int(secs // 60)}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    return f"{int(secs // 86400)}d"


def plan_gauges(report: Mapping | None, now: float) -> tuple[PlanGauge, ...]:
    """Plan meters from a plans report (`opentab limits` shape), as of `now`.

    A cached report can be hours old: a meter whose reset has passed reads as reset,
    and the estimate since the last reading wins over the reading itself.
    """
    out = []
    for entry in (report or {}).get("plans") or ():
        limits = {x.get("limit"): x for x in entry.get("limits") or () if isinstance(x, dict)}

        def read(name: str, limits: dict = limits) -> tuple[float | None, bool, str, dict]:
            lim = limits.get(name)
            if lim is None:
                return None, False, "", {}
            reset_at = _epoch(lim.get("resets_at"))
            if lim.get("reset_since_observed") or (reset_at is not None and reset_at <= now):
                return None, False, "reset", lim
            estimate = lim.get("used_pct_estimate")
            if isinstance(estimate, (int, float)):
                return float(estimate), True, _countdown(reset_at, now), lim
            return float(lim.get("used_pct") or 0.0), False, _countdown(reset_at, now), lim

        week, approx, week_reset, week_lim = read("7d")
        short, _approx, short_reset, _short_lim = read("5h")
        month, _approx, month_reset, month_lim = read("month")
        # A window whose reset has passed still shows ("reset"): a 5h-only plan must
        # not drop out of PLANS between its reset and the next reading.
        if (
            week is None
            and short is None
            and month is None
            and not (week_reset or short_reset or month_reset)
        ):
            continue
        runs_out = ""
        hits = _epoch(((week_lim or {}).get("pace") or {}).get("hits_limit_at"))
        reset_at = _epoch((week_lim or {}).get("resets_at"))
        if hits is not None and hits > now and (reset_at is None or hits < reset_at):
            when = datetime.fromtimestamp(hits)
            runs_out = f"{WEEKDAYS[when.weekday()]} {when:%H:%M}"
        tier = str(entry.get("tier") or "")
        names = {
            "claude_pro": "Pro",
            "plus": "Plus",
            "pro": "Pro",
            "team": "Team",
            "free": "Free",
            "individual": "Individual",
            "business": "Business",
            "enterprise": "Enterprise",
        }
        name = "Max" if tier.startswith("claude_max") else names.get(tier, "")
        if not name and tier.startswith("supergrok"):  # supergrok_lite -> SuperGrok Lite
            name = " ".join(["SuperGrok", *(w.title() for w in tier.split("_")[1:])])
        name = name or str(entry.get("plan") or "plan")
        observed = _epoch(entry.get("observed_at") or (report or {}).get("observed_at"))
        if observed is None:
            age = ""
        elif now - observed < 60:
            age = "just now"
        else:
            age = _until(now + (now - observed), now) + " ago"
        out.append(
            PlanGauge(
                name,
                week,
                approx,
                week_reset,
                short,
                short_reset,
                runs_out,
                vendor=str(entry.get("vendor") or ""),
                observed="" if age.startswith("reset") else age,
                stale=observed is not None and now - observed > PLAN_STALE_SECONDS,
                month=month,
                month_reset=month_reset,
                month_detail=_month_detail((month_lim or {}).get("counts")),
            )
        )
    return tuple(out)


def _month_detail(counts: object) -> str:
    """ "$2.27 of $15.00 AI credits" (100 credits = $1) or "227 of 300 premium requests"."""
    if not isinstance(counts, dict):
        return ""
    used, cap = counts.get("used"), counts.get("entitlement")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (used, cap)):
        return ""
    if counts.get("unit") == "credits":
        return f"{money(used / 100)} of {money(cap / 100)} AI credits"
    return f"{used:.0f} of {cap:.0f} premium requests"


def plan_source_note(key: str) -> str:
    """Where a plan cell's meters come from, for its Enter note (`key` is plan:<vendor>)."""
    vendor = key.split(":", 1)[1] if ":" in key else ""
    if vendor == "ChatGPT":
        return "ChatGPT's own 5-hour and weekly meters, as Codex last logged them"
    if vendor == "Claude":
        return "Claude's own meters, from OpenTab's last stored reading (usage endpoint or tap)"
    if vendor == "Copilot":
        return "Copilot's monthly premium quota, from GitHub's usage endpoint"
    if vendor == "Grok":
        return "Grok's weekly credit meter, from Grok's own log or its billing endpoint"
    return "the plan's own 5-hour and weekly meters"


def demo_plans_report(now: float) -> dict:
    """An invented plan for demo mode: a weekly meter that runs out before it resets."""
    return {
        "plans": [
            {
                "vendor": "ChatGPT",
                "tier": "plus",
                "limits": [
                    {
                        "limit": "7d",
                        "used_pct": 71.0,
                        "used_pct_estimate": 74.0,
                        "resets_at": now + 2.5 * 86400,
                        "pace": {"hits_limit_at": now + 1.6 * 86400},
                    },
                    {"limit": "5h", "used_pct": 38.0, "resets_at": now + 2.2 * 3600},
                ],
            },
            {
                "vendor": "Copilot",
                "tier": "individual",
                "limits": [
                    {
                        "limit": "month",
                        "used_pct": 15.1,
                        "resets_at": now + 12 * 86400,
                        "counts": {"unit": "credits", "used": 227, "entitlement": 1500},
                    }
                ],
            },
        ]
    }


def find_outliers(
    sessions: Sequence[HomeSession],
    daily: Mapping[str, float],
    today: date,
    recent_models: Sequence[tuple[str, float]] = (),
    earlier_models: Sequence[tuple[str, float]] = (),
    cash: Callable[[float], str] = money,
) -> list[Outlier]:
    """Spend that stands out this week; an ordinary week returns none."""
    out: list[Outlier] = []
    week_start = (today - timedelta(days=6)).isoformat()
    history_start = (today - timedelta(days=36)).isoformat()
    this_week = [s for s in sessions if _day(s.started) >= week_start]
    # Typical means a real session: crumbs (a one-line question) would make any work
    # look like a 300× outlier.
    history = [
        s.cost
        for s in sessions
        if history_start <= _day(s.started) < week_start and s.cost >= SESSION_BASELINE_MIN
    ]
    if this_week and len(history) >= SESSION_MIN_HISTORY:
        top = max(this_week, key=lambda s: s.cost)
        typical = median(history)
        if top.cost >= SESSION_MIN_COST and typical > 0 and top.cost >= SESSION_RATIO * typical:
            out.append(
                Outlier(
                    "session",
                    top.id,
                    f"{cash(top.cost)} session, {_ratio(top.cost, typical)} typical · {top.title}",
                )
            )
    usual_days = [
        daily[d]
        for i in range(7, 35)
        if daily.get(d := (today - timedelta(days=i)).isoformat(), 0.0) > 0
    ]
    if len(usual_days) >= DAY_MIN_HISTORY:
        usual = median(usual_days)
        week = [(today - timedelta(days=i)).isoformat() for i in range(7)]
        peak = max(week, key=lambda d: daily.get(d, 0.0))
        cost = daily.get(peak, 0.0)
        if usual > 0 and cost >= DAY_RATIO * usual:
            # Weekday by table, not strftime: the TUI runs under the user's locale.
            weekday = WEEKDAYS[datetime.strptime(peak, "%Y-%m-%d").weekday()]
            text = f"{weekday} {peak[5:]}: {cash(cost)}, {_ratio(cost, usual)} a usual day"
            out.append(Outlier("day", peak, text))
    recent_total = sum(cost for _name, cost in recent_models)
    earlier_total = sum(cost for _name, cost in earlier_models)
    if recent_total > 0 and earlier_total > 0:
        earlier = dict(earlier_models)
        for name, cost in sorted(recent_models, key=lambda kv: kv[1], reverse=True):
            share = cost / recent_total
            before = earlier.get(name, 0.0) / earlier_total
            if cost >= MODEL_MIN_COST and share - before >= MODEL_SHARE_JUMP:
                short = name.rsplit("/", 1)[-1]
                text = f"{short}: {share:.0%} of this week (was {before:.0%})"
                out.append(Outlier("model", name, text))
                break
    return out


def cockpit_alerts(
    live: Sequence[LiveSession],
    plans: Sequence[PlanGauge],
    *,
    today: date,
    cache_hit: float | None = None,
    cache_usual: float | None = None,
    cache_prompt: int = 0,
    pace: float | None = None,
    last_month: float = 0.0,
    retention: Sequence[tuple[str, int, int]] = (),
    cash: Callable[[float], str] = money,
) -> list[Outlier]:
    """Things that need attention now: full contexts, plans, cache, pace, retention.

    `retention` holds (harness, days kept, sessions expiring within a week).
    """
    out: list[Outlier] = []
    for item in live:
        if item.context is not None and item.context >= CONTEXT_ALERT:
            soon = (
                ", full now"
                if item.turns_left == 0
                else f", full in ~{item.turns_left} turns"
                if item.turns_left is not None
                else ""
            )
            text = f"context {item.context:.0%}{soon} · {item.session.title}"
            out.append(Outlier("session", item.session.id, text))
    for plan in plans:
        if plan.runs_out:
            out.append(
                Outlier(
                    "note", f"plan:{plan.vendor}", f"{plan.label} week runs out {plan.runs_out}"
                )
            )
        elif plan.short is not None and plan.short >= PLAN_WARN_PCT:
            text = f"{plan.label} 5h window at {plan.short:.0f}%, resets in {plan.short_reset}"
            out.append(Outlier("note", f"plan:{plan.vendor}", text))
        elif plan.month is not None and plan.month >= PLAN_WARN_PCT:
            text = f"{plan.label} month at {plan.month:.0f}%, resets in {plan.month_reset}"
            out.append(Outlier("note", f"plan:{plan.vendor}", text))
    for harness, days, expiring in retention:
        if expiring > 0:
            noun = "session" if expiring == 1 else "sessions"
            text = f"{harness} deletes history after {days} days: {expiring} {noun} go this week"
            out.append(Outlier("note", f"retention:{harness}", text))
    if (
        cache_hit is not None
        and cache_usual is not None
        and cache_prompt >= CACHE_MIN_PROMPT
        and cache_usual - cache_hit >= CACHE_DROP
    ):
        text = f"cache hit {cache_hit:.0%} today, usually {cache_usual:.0%}"
        out.append(Outlier("day", today.isoformat(), text))
    if pace is not None and last_month > 0 and pace >= PACE_RATIO * last_month:
        text = f"on pace for {cash(pace)} this month, {_ratio(pace, last_month)} last month"
        out.append(Outlier("trends", "Monthly", text))
    return out


# --- Drawing helpers -----------------------------------------------------------


def meter(fraction: float, cells: int) -> str:
    """A horizontal gauge in eighths, clamped to its cells."""
    eighths = max(0, min(cells * 8, int(fraction * cells * 8 + 0.5)))
    full, rest = divmod(eighths, 8)
    partial = " ▏▎▍▌▋▊▉"[rest] if rest else ""
    return ("█" * full + partial).ljust(cells)


def track_meter(fraction: float, cells: int, glyphs: Mapping[str, str]) -> tuple[str, int]:
    """(gauge, filled cells): a line in half cells over a track; any use shows a tick."""
    halves = max(0, min(cells * 2, round(fraction * cells * 2)))
    if fraction > 0 and halves == 0:
        halves = 1
    full, half = divmod(halves, 2)
    filled = full + half
    text = glyphs["fill"] * full + glyphs["half"] * half + glyphs["track"] * (cells - filled)
    return text, filled


def column_chart(values: Sequence[float], rows: int) -> list[str]:
    """Vertical bars `rows` tall, top row first, one cell per value."""
    peak = max(values, default=0.0)
    if peak <= 0:
        return [" " * len(values)] * (rows - 1) + ["▁" * len(values)]
    out = []
    for row in range(rows - 1, -1, -1):
        cells = []
        for v in values:
            fill = v / peak * rows * 8 - row * 8  # eighths of this row's cell
            if fill >= 8:
                cells.append("█")
            elif fill > 0:
                cells.append(SPARK[max(0, min(7, -int(-fill // 1) - 1))])
            else:
                cells.append(" ")
        out.append("".join(cells))
    return out


def _versus(value: float, usual: float | None) -> str:
    if usual is None or usual <= 0:
        return "building your baseline…" if value > 0 else ""
    ratio = value / usual
    if 0.85 <= ratio <= 1.15:
        return "≈ usual"
    return f"{'▲' if ratio > 1 else '▼'}{_ratio(value, usual)} usual"


class _Tile:
    """A framed box being built: lines without frame, with item/span offsets."""

    def __init__(self, name: str, width: int, title: str | None = None):
        self.panel = 0  # numbered by the layout, in the order the panels show
        self.key = ""  # the widget it shows, set by the layout
        self.heading = title or name
        self.width = width
        self.rows: list[str] = []
        self.items: list[tuple[int, int, int, str, str, str]] = []
        self.spans: list[tuple[int, int, int, str]] = []
        self.picks: list[tuple] = []  # (row, column, kind, value[, width])

    @property
    def title(self) -> str:
        return f"[{self.panel}] {self.heading}"

    @property
    def inner(self) -> int:
        return self.width - 4

    def add(self, text: str, item: tuple[str, str, str] | None = None, spans=()) -> None:
        row = len(self.rows)
        text = shorten(text, self.inner)
        self.rows.append(text)
        if item is not None:
            kind, key, hint = item
            self.items.append((row, 0, max(1, display_width(text)), kind, key, hint))
        for col, length, role in spans:
            if col < self.inner and length > 0:
                self.spans.append((row, col, min(length, self.inner - col), role))

    def render(self, height: int, glyphs: Mapping[str, str]) -> list[str]:
        g = glyphs
        # A long range label ("since … until …") must not push the corner past the tile.
        head = f"{g['tl']}{g['h']} {shorten(self.title, max(1, self.width - 5))} "
        top = head + g["h"] * max(0, self.width - display_width(head) - 1) + g["tr"]
        body = [f"{g['v']} {pad(r, self.inner)} {g['v']}" for r in self.rows]
        body += [f"{g['v']} {' ' * self.inner} {g['v']}"] * max(0, height - 2 - len(body))
        return [top, *body, g["bl"] + g["h"] * (self.width - 2) + g["br"]]


def _bar_rows(
    tile: _Tile,
    rows: Sequence[tuple[str, str, float]],
    kind: str,
    empty: str,
    hint: str,
    limit: int = SPLIT_LIMIT,
    cash: Callable[[float], str] = money,
    name_cap: int = 22,
) -> None:
    total = sum(cost for _key, _label, cost in rows)
    shown = [(k, lbl, c) for k, lbl, c in rows if c > 0][:limit]
    if total <= 0 or not shown:
        tile.add(empty, spans=[(0, len(empty), "dim")])
        return
    name_w = max(8, min(name_cap, tile.inner // 2 - 4))
    money_w = max(9, max(len(cash(c)) for _k, _l, c in shown))
    bar_w = max(4, tile.inner - name_w - money_w - 8)
    top = shown[0][2]  # bars scale to the biggest row; the percentage stays of the total
    for key, label, cost in shown:
        share = cost / total
        bar = meter(cost / top, bar_w)
        text = f"{pad(shorten(label, name_w), name_w)} {bar} {share:>4.0%} {cash(cost):>{money_w}}"
        tile.add(text, (kind, key, f"{hint} · {label}"), spans=[(name_w + 1, bar_w, "bar")])


def _runs(cells: Sequence[tuple[str, str]], col0: int) -> list[tuple[int, int, str]]:
    """Collapse per-cell roles into (column, length, role) spans."""
    out: list[tuple[int, int, str]] = []
    for i, (_ch, role) in enumerate(cells):
        if not role:
            continue
        if out and out[-1][2] == role and out[-1][0] + out[-1][1] == col0 + i:
            out[-1] = (out[-1][0], out[-1][1] + 1, role)
        else:
            out.append((col0 + i, 1, role))
    return out


def compact_money(value: float, width: int = 5) -> str:
    """A chart label: whole dollars, then 1.2k / 12k, at most `width` cells, no $."""
    if value <= 0:
        return "0"
    if value < 1:
        return f"{value:.1f}".lstrip("0")  # .4
    if value < 999.5:
        return f"{value:.0f}"
    if value < 9950 and width >= 4:
        return f"{value / 1000:.1f}k"
    if value < 999_500:
        return f"{value / 1000:.0f}k"
    return f"{value / 1_000_000:.0f}M"


def _chart(
    tile: _Tile, c: Cockpit, rows: int, keys: Mapping[str, str], cash: Callable[[float], str]
) -> None:
    days = len(c.spark) or CHART_DAYS
    peak = max(c.spark, default=0.0)
    tilde = "~" if c.estimated else ""
    # The scale: the peak at the top right, the usual day at its dashed line.
    scale_top = f"{tilde}${compact_money(peak)}" if peak > 0 else ""
    usual_label = f"{tilde}${compact_money(c.usual_day or 0)}"
    gutter = max(len(scale_top), len(usual_label)) + 1 if peak > 0 else 0
    pitch = max(1, (tile.inner - gutter) // days)
    bar_w = pitch - 1 if pitch >= 3 else pitch  # a gap between bars once there is room
    cursor = max(0, min(c.chart_day, days - 1))
    # Every bar gets its rounded value once all of them fit with a gap between; the
    # bars then give up their top row to the labels. Otherwise only the cursor's bar.
    labels = [compact_money(v, pitch - 1) if v > 0 else "" for v in c.spark]
    every = peak > 0 and rows >= 4 and all(len(lab) <= pitch - 1 for lab in labels)
    bars = column_chart(c.spark, rows - 1 if every else rows)
    if every:
        bars = [" " * days] + bars
    usual_row = None
    if c.usual_day and peak > 0 and c.usual_day < peak:
        drawn = rows - 1 if every else rows
        usual_row = rows - 1 - min(drawn - 1, int(c.usual_day / peak * drawn))
    grid: list[list[tuple[str, str]]] = []
    for r, row in enumerate(bars):
        cells: list[tuple[str, str]] = []
        for d, ch in enumerate(row):
            # The cursor's bar changes colour; an inverse pair would draw its glyphs
            # hollow (the filled part in the background colour).
            role = "pick" if d == cursor and ch != " " else "bar" if ch != " " else ""
            fill = ch
            if ch == " " and r == usual_row:
                fill, role = "┄", "dim"
            cells.extend([(fill, role)] * bar_w)
            if pitch > bar_w:
                cells.append(("┄", "dim") if r == usual_row else (" ", ""))
        grid.append(cells)

    def top_of(d: int) -> int:
        return next((r for r in range(rows) if bars[r][d] != " "), rows)

    def put(d: int, text: str, role: str, need_clear: bool) -> None:
        # Centre `text` over bar d, just above its top. With need_clear it slides
        # sideways (still touching the bar) or up until it lands on free cells.
        centre = d * pitch + (bar_w - len(text)) // 2
        shifts = [0] + [s for k in range(1, len(text)) for s in (-k, k)]
        for r in range(top_of(d) - 1, -1 if need_clear else top_of(d) - 2, -1):
            for shift in shifts:
                x = max(0, min(centre + shift, days * pitch - len(text)))
                span = grid[r][x : x + len(text)]
                if need_clear and any(ch not in " ┄" for ch, _role in span):
                    continue
                grid[r][x : x + len(text)] = [(ch, role) for ch in text]
                return

    if every:
        for d, text in enumerate(labels):
            put(d, text, "pick" if d == cursor else "dim", False)
    elif peak > 0 and c.spark[cursor] > 0:
        put(cursor, compact_money(c.spark[cursor]), "pick", True)
    for r, cells in enumerate(grid):
        text = "".join(ch for ch, _role in cells)
        spans = _runs(cells, 0)
        side = scale_top if r == 0 else usual_label if r == usual_row else ""
        if side and gutter:
            col = days * pitch + 1
            text = pad(text, col) + side
            spans.append((col, len(side), "dim"))
        tile.add(text, spans=spans)
    # Axis: the first date at the left, "today" under the last bar, ▲ under the cursor.
    axis = [" "] * (days * pitch)
    first = (c.now.date() - timedelta(days=days - 1)).strftime("%m-%d")
    mark = cursor * pitch + bar_w // 2
    if mark >= len(first):  # the cursor on the oldest days: ▲ alone, the date gives way
        axis[: len(first)] = first
    end = len(axis) - (pitch - bar_w)
    if mark >= end - 6:
        end = mark - 1  # the cursor sits on the last days: "today" moves left of it
    if end - 5 > len(first):
        axis[end - 5 : end] = "today"
    if mark < len(axis):
        axis[mark] = "▲"
    tile.add("".join(axis), spans=[(0, len(first), "dim"), (end - 5, 5, "dim"), (mark, 1, "pick")])
    day = c.now.date() - timedelta(days=days - 1 - cursor)
    value = c.spark[cursor] if c.spark else 0.0
    weekday = WEEKDAYS[day.weekday()]
    detail = f"{weekday} {day:%m-%d}  {cash(value):>10}"
    if c.usual_day:
        detail += f"  {_versus(value, c.usual_day)}"
    walk = keys.get("days", "")
    open_key = keys.get("select", "")
    if c.focus == "chart":
        # Stepped into the chart (Enter): left/right walk its days, as in the calendar.
        hint = f"{walk + ' walk the days · ' if walk else ''}{open_key} opens {day.isoformat()}"
        hint += f" · {keys.get('back', 'Esc')} leaves the chart"
    else:
        hint = f"{open_key} steps into the chart to pick a day"
    tile.add(detail, ("chartday", day.isoformat(), hint), spans=[(0, len(weekday) + 6, "sel")])
    tile.add(
        f"week  {cash(c.week):>10}  {_versus(c.week, c.usual_week)}",
        ("trends", "Weekly", f"{open_key} opens Trends · Weekly"),
    )
    tile.add(
        f"month {cash(c.month):>10}  {_versus(c.month, c.usual_month)}",
        ("trends", "Daily", f"{open_key} opens Trends · Daily"),
    )
    if c.pace is not None:
        text = f"pace  {cash(c.pace):>10}  this month at today's rate"
        tile.add(text, ("trends", "Monthly", f"{open_key} opens Trends · Monthly"))


def fill_spark(values: Sequence[float], cells: int) -> str:
    """The last `cells` context fills as a sparkline from their own low to high.

    A large window keeps real sessions in its bottom eighth on an absolute scale, and
    a peak scale draws a flat session as full. The shape is the point (growth, the
    drop of a compaction, flat); the percent beside it says how full it really is.
    """
    recent = list(values)[-cells:]
    if not recent:
        return " " * cells
    low = min(recent)
    span = max(max(recent) - low, 0.05)  # wobble under 5 points stays a flat line
    marks = "".join(SPARK[max(0, min(7, int((v - low) / span * 8 - 1e-9)))] for v in recent)
    return marks.rjust(cells)


def _lane_window(lanes: Sequence[Lane], now: datetime) -> tuple[float, float]:
    end = now.timestamp()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    first = min((t for lane in lanes for t in lane.times if t >= midnight), default=end)
    # From the day's first request, not the whole hour: no empty run before it.
    start = max(midnight, min(first, end - LANE_MIN_SPAN))
    return start, max(end, start + 1)  # exactly midnight: a one-second axis, not a zero one


def _today_tile(
    c: Cockpit,
    width: int,
    open_key: str,
    launch: str,
    cash: Callable[[float], str],
    lane_limit: int = LANE_LIMIT,
    label_cap: int = 26,
) -> _Tile:
    """[3] TODAY: one lane per session on a time axis, oldest start at the top."""
    tile = _Tile("TODAY", width)
    if c.lanes is None:
        tile.add("reading today's sessions…", spans=[(0, 25, "dim")])
        return tile
    lanes = [lane for lane in c.lanes if lane.times]
    if not lanes:
        msg = "No sessions today."
        tile.add(msg, spans=[(0, len(msg), "dim")])
        return tile
    shown = sorted(lanes, key=lambda x: x.times[-1], reverse=True)[:lane_limit]
    shown.sort(key=lambda x: x.times[0])
    start, end = _lane_window(shown, c.now)
    label_w = max(10, min(label_cap, tile.inner // 4))
    money_w = max(len(cash(lane.session.cost)) for lane in shown)
    cells = max(10, tile.inner - label_w - money_w - 2)
    lane_x = label_w + 1
    # Axis: whole hours where they fall, as many as fit without touching, "now" last.
    axis = [" "] * cells
    step = (end - start) / cells
    first_hour = datetime.fromtimestamp(start).replace(minute=0, second=0, microsecond=0)
    if first_hour.timestamp() < start:
        first_hour += timedelta(hours=1)
    hours = int((end - first_hour.timestamp()) // 3600) + 1
    every = next(n for n in (1, 2, 3, 4, 6, 12, 24) if 3600 * n / step >= 4 or n == 24)
    taken = cells - 3  # "now" owns the right end
    for h in range(0, hours, every):
        moment = first_hour + timedelta(hours=h)
        col = int((moment.timestamp() - start) // step)
        label = f"{moment.hour:02d}"
        if col + 2 < taken and (col == 0 or axis[col - 1] == " "):
            axis[col : col + 2] = label
    axis[cells - 3 :] = "now"
    if "".join(axis[:7]).strip() == "":  # no hour near the left edge: say when it starts
        axis[:5] = datetime.fromtimestamp(start).strftime("%H:%M")
    tile.add(
        " " * lane_x + "".join(axis),
        spans=[(lane_x, cells, "dim")],
    )
    roles = {"work": "bar", "idle": "dim", "prompt": "title", "live": "bar"}
    for lane in shown:
        s = lane.session
        label = shorten(f"{s.harness} {s.title}".strip(), label_w)
        states = lane_cells(lane, start, end, cells)
        drawn = [(LANE_GLYPHS[st] if st else " ", roles.get(st, "")) for st in states]
        text = f"{pad(label, label_w)} {''.join(ch for ch, _r in drawn)} {cash(s.cost):>{money_w}}"
        hint = f"{open_key} opens the session · {s.title}"
        if launch and lane.live:
            hint += f" · {launch} resumes it"
        tile.add(text, spans=_runs(drawn, lane_x))
        # Only the label is the cell: the lane stays readable under the selection.
        row, _col, _len, kind, key, h = len(tile.rows) - 1, 0, 0, "session", s.id, hint
        tile.items.append((row, 0, max(1, display_width(label)), kind, key, h))
    extra = len(lanes) - len(shown)
    if extra > 0:
        more = f"+{extra} more today"
        tile.add(more, spans=[(0, len(more), "dim")])
    return tile


def _plans_tile(
    plans: Sequence[PlanGauge],
    width: int,
    open_key: str,
    notes: Sequence[tuple[str, str]] = (),
    glyphs: Mapping[str, str] = HEAVY_GLYPHS,
) -> _Tile:
    """PLANS: each subscription's 5-hour and weekly meters, or its monthly quota."""
    tile = _Tile("PLANS", width)
    lw = 6  # the row label column: "5h", "week", "month" and a space
    gauge = max(8, tile.inner - 21)
    for vendor, note in notes:
        text = f"{vendor}  {note}"
        tile.add(
            text,
            ("note", f"plan:{vendor}:usage", f"{open_key} sets up {vendor}'s live limits"),
            spans=[(0, len(vendor), "title"), (len(vendor) + 2, len(note), "dim")],
        )
    for plan in plans:
        heading = plan.label
        if plan.observed:
            heading += f" · read {plan.observed}"
        if plan.stale:
            heading += " · stale"  # fits the narrow tile; meters below dim too
        tile.add(
            heading,
            ("note", f"plan:{plan.vendor}", f"{open_key} explains where these meters come from"),
            spans=[(0, len(plan.label), "title")],
        )
        # A monthly quota (Copilot) has no 5-hour or weekly window: show only its row.
        monthly = plan.month is not None or bool(plan.month_reset)
        rows = (
            [("month", plan.month, False, plan.month_reset)]
            if monthly
            else [
                ("5h", plan.short, False, plan.short_reset),
                ("week", plan.week, plan.week_approx, plan.week_reset),
            ]
        )
        for label, pct, approx, reset in rows:
            if pct is None:
                text = f"{label:<{lw}}{'reset' if reset == 'reset' else '—'}"
                tile.add(text, spans=[(lw, len(text) - lw, "dim")])
                continue
            role = "alert" if pct >= 100 else "warn" if pct >= PLAN_WARN_PCT else "bar"
            if plan.stale:
                role = "dim"  # an old reading should not shout
            mark = "~" if approx else " "
            bar, filled = track_meter(pct / 100, gauge, glyphs)
            text = f"{label:<{lw}}{bar} {mark}{pct:>3.0f}%  {reset:>6}"
            tile.add(text, spans=[(lw, filled, role), (lw + filled, gauge - filled, "dim")])
        if monthly and plan.month_detail:
            tile.add(" " * lw + plan.month_detail, spans=[(lw, len(plan.month_detail), "dim")])
        if plan.runs_out:
            text = f"runs out {plan.runs_out}"
            tile.add(text, spans=[(0, len(text), "alert")])
        if plan.hint and plan.stale:
            tile.add(
                plan.hint,
                ("note", f"plan:{plan.vendor}:usage", f"{open_key} sets up live limits"),
                spans=[(0, len(plan.hint), "dim")],
            )
    return tile


@dataclass(frozen=True)
class _Ctx:
    keys: Mapping[str, str]
    open_key: str
    launch: str
    cash: Callable[[float], str]
    glyphs: Mapping[str, str]
    chart_rows: int
    split_limit: int
    # Maximised (+): one panel owns Home, so lists show every row and names get room.
    zoomed: bool = False

    @property
    def name_cap(self) -> int:
        return ZOOM_NAME_CAP if self.zoomed else 22


def _now_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    """NOW: today against a usual day, then the running sessions or the last one."""
    now = _Tile("NOW", width, "NOW · ~ API-equivalent estimates" if c.estimated else None)
    cash, open_key, launch = ctx.cash, ctx.open_key, ctx.launch
    # Today leads NOW and is the cell Home opens on: Enter goes straight to the explorer.
    gauge_w = max(8, min(24, now.inner // 5))
    frac = (c.today / c.usual_day) if c.usual_day else 0.0
    head = f"today {cash(c.today):>10}  "
    gauge = meter(min(frac, 1.0), gauge_w)
    # Longest wording that fits the tile: a narrow NOW (⅔ or ½ of a row) drops words first.
    burn_v = cash(c.burn) if c.burn is not None else "—"
    cache_v = f"{c.cache_hit:.0%}" if c.cache_hit is not None else "—"
    pct = f"{frac:.0%}" if c.usual_day else ""
    variants = (
        f"{pct} of a usual day   burn {burn_v}/worked h   cache hit {cache_v}",
        f"{pct} of usual · burn {burn_v}/h · cache {cache_v}",
        f"{pct} of usual · {burn_v}/h",
        f"{pct} of usual",
    )
    if not c.usual_day:
        variants = tuple(
            v.replace(" of a usual day", "building your baseline…").replace(
                " of usual", "baseline…"
            )
            for v in variants
        )
    room = now.inner - display_width(head) - gauge_w - 1
    tail = next((v for v in variants if display_width(v) <= room), variants[-1])
    today_line = f"{head}{gauge} {tail}"
    today_role = "alert" if frac > 1.5 else "bar"
    now.add(
        today_line,
        ("explorer", c.now.date().isoformat(), f"{open_key} opens the full explorer on today"),
        spans=[(display_width(head), gauge_w, today_role)],
    )
    if c.live:
        cells = max(6, min(14, now.inner // 8))
        for live in c.live:
            s = live.session
            model = shorten(live.model.rsplit("/", 1)[-1], 16) if live.model else ""
            turns = f"{live.turns} turns" if live.turns else ""
            left = live.turns_left
            state = activity(s, c.now)
            # Widest row that still leaves the title room; context and working/idle
            # outlast the model name, then the long words, then the meter itself.
            pct = "  —" if live.context is None else f"{live.context:>4.0%}"
            for level in (0, 1, 2):
                ctx_cells = (cells, max(4, min(cells, 6)), 0)[level]
                if live.context is None:
                    ctx = f"ctx {'·' * ctx_cells}    —"
                else:
                    # The recent turns as a sawtooth: growth, and the drop of a compaction.
                    bars = (
                        fill_spark(live.history, ctx_cells)
                        if live.history
                        else meter(live.context, ctx_cells)
                    )
                    ctx = f"ctx {bars} {pct} {live.trend or ' '}"
                if level == 0:
                    eta = "full now" if left == 0 else f"full ~{left}t" if left is not None else ""
                    tail = f"{pad(model, 16)} {turns:>9} {cash(s.cost):>10}  {ctx} {eta:>10} {state:>9}"
                    room = 16
                else:
                    eta = "full" if left == 0 else f"~{left}t" if left is not None else ""
                    n = f"{live.turns}t" if live.turns else ""
                    if level == 1:
                        tail = f"{n:>5} {cash(s.cost):>9} {ctx} {eta:>5} {state:>9}"
                    else:
                        ctx = f"ctx{pct}"
                        tail = f"{cash(s.cost):>8} {ctx} {eta:>4} {state:>8}"
                    room = 16 if level == 1 else 6
                if now.inner - display_width(tail) - 6 >= room:
                    break
            title_w = max(6, now.inner - display_width(tail) - 6)
            where = f" · {s.project}" if s.project else ""
            label = shorten(s.title, max(4, title_w - len(where))) + where
            prefix = f"● {pad(s.harness, 3) if s.harness else ''}{pad(shorten(label, title_w), title_w)} "
            text = prefix + tail
            ctx_at = display_width(prefix) + display_width(tail[: tail.index("ctx")]) + 3
            ctx_at += 1 if ctx_cells else 0  # past "ctx " to the meter, or onto the percent
            hot = (live.context or 0) >= CONTEXT_ALERT
            state_at = display_width(text) - len(state)
            hint = f"{open_key} opens the session · {s.title}"
            if launch:
                hint += f" · {launch} resumes it"
            now.add(
                text,
                ("session", s.id, hint),
                spans=[
                    (0, 1, "bar" if state == "working" else "dim"),
                    (ctx_at, ctx_cells or len(pct), "alert" if hot else "bar"),
                    (state_at, len(state), "sel" if state == "working" else "dim"),
                ],
            )
    elif c.last is not None:
        # Home follows the harness picker: say which one is idle, not the whole machine.
        idle = f"Nothing running in {c.scope}" if c.scope else "Nothing running"
        text = (
            f"{idle} · last: {shorten(c.last.title, max(10, now.inner - 40 - len(idle) + 15))} "
            f"{cash(c.last.cost)}, {local_age(c.last.last_active, c.now)} ago"
        )
        hint = f"{open_key} opens the session · {c.last.title}"
        now.add(text, ("session", c.last.id, hint), spans=[(0, len(idle), "dim")])
    else:
        now.add("No sessions recorded yet.", spans=[(0, 25, "dim")])
    return now


def _days_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    peak = max(c.spark, default=0.0)
    title = f"LAST 30 DAYS · peak {ctx.cash(peak)}" if peak > 0 else None
    tile = _Tile("LAST 30 DAYS", width, title)
    _chart(tile, c, ctx.chart_rows, ctx.keys, ctx.cash)
    return tile


def _split_limit(ctx: _Ctx) -> int:
    # Lists grow with spare height (home_layout), not to the chart's: a list paired
    # with anything but the chart would otherwise stretch its partner empty.
    return ctx.split_limit


def _models_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("MODELS", width, f"MODELS · {c.range_label}")
    if c.models is None:
        tile.add("loading…", spans=[(0, 8, "dim")])
        return tile
    _bar_rows(
        tile,
        [(n, n.rsplit("/", 1)[-1], cost) for n, cost in c.models],
        "model",
        "No priced model usage.",
        f"{ctx.open_key} opens Trends · Models",
        limit=_split_limit(ctx),
        cash=ctx.cash,
        name_cap=ctx.name_cap,
    )
    return tile


def _projects_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("PROJECTS", width, f"PROJECTS · {c.range_label}")
    _bar_rows(
        tile,
        [(p, _project_label(p, ctx.zoomed), cost) for p, cost in c.projects],
        "project",
        "No project spend.",
        f"{ctx.open_key} opens Trends · Projects",
        limit=_split_limit(ctx),
        cash=ctx.cash,
        name_cap=ctx.name_cap,
    )
    return tile


def _project_label(path: str, zoomed: bool) -> str:
    # Maximised, the whole (home-shortened) path fits; in a tile, the last folder.
    if zoomed:
        return short_path(path, ZOOM_NAME_CAP) or path
    return short_path(path, 22).rsplit("/", 1)[-1] or path


def _machines_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("MACHINES", width)
    if not c.machines:
        tile.add("No machine history.", spans=[(0, 19, "dim")])
    for machine in c.machines[: ctx.split_limit]:
        status = machine.freshness(c.now)
        # Protect the freshness text when a long name hits a narrow tile.
        label = shorten(
            "".join(ch if ch.isprintable() else " " for ch in machine.name),
            tile.inner - display_width(status) - 3,
        )
        hint = (
            f"{ctx.open_key} filters the explorer to this machine"
            if machine.loaded
            else "No history open for this machine"
        )
        tile.add(
            f"{label} · {status}",
            ("machine" if machine.loaded else "machine-info", machine.name, hint),
            spans=[(display_width(label) + 3, display_width(status), "dim")],
        )
    return tile


def _heat_cells(
    values: Sequence[float | None],
    peak: float,
    pitch: int,
    glyphs: Mapping[str, str],
    levels: int = HEAT_LEVELS,
    role: str = "heat",
) -> list[tuple[str, str]]:
    """One heat glyph per value, `pitch` cells apart; None (a future day) stays blank.

    Roles are f"{role}{level}": "heat" levels are out of HEAT_LEVELS, "cal" ones out of
    the calendar's own shade count (the renderer maps each onto the heat ramp).
    """
    ramp = glyphs.get("heat", HEAVY_GLYPHS["heat"])
    cells: list[tuple[str, str]] = []
    for v in values:
        if v is None:
            cells.append((" ", ""))
        else:
            level = heat_level(v, peak, levels)
            glyph = ramp[-(-level * (len(ramp) - 1) // levels)]  # the glyph ramp has 4 steps
            cells.append((glyph, f"{role}{level}" if level else "dim"))
        cells.extend([(" ", "")] * (pitch - 1))
    return cells


CALENDAR_PITCH = 2  # a gap between weeks: a glyph that fills its cell must not join a bar


def _calendar_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    """A year of days; Enter steps into the grid, where the arrows move by week and day."""
    tile = _Tile("CALENDAR", width)
    values = list(c.calendar)
    pitch = CALENDAR_PITCH
    fit = (tile.inner - 4) // pitch  # every week keeps the gap after it: the cursor's "]"
    weeks = max(1, min(CALENDAR_WEEKS, -(-len(values) // 7), fit))
    today = c.now.date()
    start = today - timedelta(days=today.weekday() + 7 * (weeks - 1))
    skip = len(values) - ((today - start).days + 1)  # weeks that do not fit, oldest first
    values = values[max(0, skip) :]
    total = sum(values)
    tile.heading = f"CALENDAR · {weeks} weeks" + (f" · {ctx.cash(total)}" if total > 0 else "")
    peak = max(values, default=0.0)
    # Month names over the column of the week they start in, where they fit.
    months = [" "] * (weeks * pitch)
    free = 0
    for w in range(weeks):
        first = start + timedelta(days=7 * w)
        at = w * pitch
        if w == 0 or first.month != (first - timedelta(days=7)).month:
            name = MONTHS[first.month - 1]  # not %b: curses sets the locale
            if at >= free and at + len(name) <= len(months):
                months[at : at + len(name)] = name
                free = at + len(name) + 1
    tile.add("    " + "".join(months).rstrip(), spans=[(4, len(months), "dim")])
    # The cursor: days before today, kept on the drawn weeks when the tile is narrow.
    cursor = max(0, len(values) - 1 - max(0, c.calendar_back))
    for day in range(7):
        row = [values[w * 7 + day] if w * 7 + day < len(values) else None for w in range(weeks)]
        cells = _heat_cells(row, peak, pitch, ctx.glyphs, c.calendar_levels, "cal")
        # The label, then a one-cell gutter that holds a cursor's "[" in the first week.
        cells = [(" ", ""), *cells]
        if cursor % 7 == day:
            at = 1 + cursor // 7 * pitch
            ch = cells[at][0]
            # Brackets in the gaps beside the cell: a colour alone is lost on a small
            # square. Stepped into the grid, bracket and cell take the pick colour;
            # outside, dim brackets mark where Enter lands and the cell keeps its heat
            # (the "sel" pair has a background and would draw the square hollow).
            inside = c.focus == "calendar"
            mark = "pick" if inside else "dim"
            if inside:
                cells[at] = (ch if ch.strip() else "·", "pick")
            cells[at - 1] = ("[", mark)
            if at + 1 < len(cells):
                cells[at + 1] = ("]", mark)
            else:
                cells.append(("]", mark))
        line = len(tile.rows)
        tile.add(
            WEEKDAYS[day] + "".join(ch for ch, _r in cells).rstrip(),
            spans=[(0, 3, "dim"), *_runs(cells, 3)],
        )
        for w, v in enumerate(row):
            if v is not None:
                back = len(values) - 1 - (w * 7 + day)
                tile.picks.append((line, 4 + w * pitch, "calday", back))
    active = sum(1 for v in values if v > 0)
    open_key = ctx.open_key
    picked = start + timedelta(days=cursor)
    label = f"▸ {WEEKDAYS[picked.weekday()]} {picked.isoformat()}"
    if c.focus == "calendar":
        moves = " · ".join(
            f"{k} {what}"
            for k, what in ((ctx.keys.get("days", ""), "weeks"), (ctx.keys.get("rows", ""), "days"))
            if k
        )
        shades = ctx.keys.get("shades", "")
        hint = f"{moves} · {open_key} opens {picked.isoformat()}"
        if shades:
            hint += f" · {shades} shades ({c.calendar_levels})"
        hint += f" · {ctx.keys.get('back', 'Esc')} leaves the grid"
    else:
        hint = f"{open_key} steps into the grid to pick a day"
    tile.add(
        f"{label}  {ctx.cash(values[cursor]) if values else ''}",
        ("calday", picked.isoformat(), hint),
        [(0, len(label), "sel")],
    )
    if total <= 0:
        msg = "No spend in this window."
        tile.add(
            msg,
            ("trends", "Calendar", f"{open_key} opens Trends · Calendar"),
            [(0, len(msg), "dim")],
        )
        return tile
    summary = f"{ctx.cash(total)} · {active} active days · {ctx.cash(total / max(1, active))} a day"
    tile.add(summary, ("trends", "Calendar", f"{open_key} opens Trends · Calendar"))
    best = max(range(len(values)), key=values.__getitem__)
    day = start + timedelta(days=best)
    text = f"busiest {WEEKDAYS[day.weekday()]} {day.isoformat()} · {ctx.cash(values[best])}"
    tile.add(
        text,
        ("day", day.isoformat(), f"{open_key} opens that day in the explorer"),
        [(0, 7, "dim")],
    )
    return tile


def _month_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    """This month as a Monday-first grid: a heat square and the date for each day.

    The date stays in ink (a dark heat shade would hide it); the square carries the
    spend. Enter steps into the grid as in CALENDAR; a wide tile adds each day's spend.
    """
    today = c.now.date()
    first = today.replace(day=1)
    days_in = calendar.monthrange(today.year, today.month)[1]
    # The year calendar starts on a Monday CALENDAR_WEEKS back and ends today.
    start = today - timedelta(days=len(c.calendar) - 1)

    def spend(day: int) -> float | None:
        at = (first.replace(day=day) - start).days
        return c.calendar[at] if 0 <= at < len(c.calendar) and day <= today.day else None

    values = {d: spend(d) for d in range(1, days_in + 1)}
    total = sum(v for v in values.values() if v)
    peak = max((v for v in values.values() if v), default=0.0)
    tile = _Tile("MONTH", width, f"MONTH · {MONTHS[today.month - 1]} {today.year}")
    if total > 0:
        tile.heading += f" · {ctx.cash(total)}"
    cell_w = max(4, min(14, tile.inner // 7))  # wider tiles spread the week out
    wide = cell_w >= 8  # room for each day's rounded spend after its date
    ramp = ctx.glyphs.get("heat", HEAVY_GLYPHS["heat"])
    cursor = c.month_day if 1 <= c.month_day <= today.day else today.day
    inside = c.focus == "month"
    head = "".join(f"{name[:2]:>3}" + " " * (cell_w - 3) for name in WEEKDAYS).rstrip()
    tile.add(head, spans=[(0, len(head), "dim")])
    offset = first.weekday()
    for week in range(-(-(offset + days_in) // 7)):
        text, spans, line = "", [], len(tile.rows)
        for col in range(7):
            day = week * 7 + col - offset + 1
            x = col * cell_w
            if not 1 <= day <= days_in:
                text += " " * cell_w
                continue
            v = values[day]
            future = v is None
            square = " " if future else ramp[-1] if v > 0 else ramp[0]
            level = heat_level(v, peak, HEAT_LEVELS) if v else 0
            cell = f"{square}{day:>2}"
            amount = f"{'~' if c.estimated else ''}${compact_money(v, cell_w - 7)}" if v else ""
            if len(cell) + 1 + len(amount) >= cell_w:
                amount = ""  # it would touch the next day's square
            if wide and amount:
                cell += " " + amount
            text += pad(cell, cell_w)
            if not future:
                spans.append((x, 1, f"heat{level}" if level else "dim"))
            role = (
                "pick"
                if day == cursor and inside
                else "sel"
                if day == cursor
                else "dim"
                if future
                else ""
            )
            if role:
                spans.append((x + 1, 2, role))
            if wide and amount:
                spans.append((x + 4, len(amount), "dim"))
            if not future:
                tile.picks.append((line, x, "monthday", day, 3))  # the square and both digits
        tile.add(text.rstrip(), spans=spans)
    picked = first.replace(day=cursor)
    label = f"▸ {WEEKDAYS[picked.weekday()]} {picked:%m-%d}"
    open_key = ctx.open_key
    if inside:
        moves = " · ".join(
            f"{k} {what}"
            for k, what in ((ctx.keys.get("days", ""), "days"), (ctx.keys.get("rows", ""), "weeks"))
            if k
        )
        hint = f"{moves} · {open_key} opens {picked.isoformat()} · {ctx.keys.get('back', 'Esc')} leaves the month"
    else:
        hint = f"{open_key} steps into the month to pick a day"
    tile.add(
        f"{label}  {ctx.cash(values[cursor] or 0.0)}",
        ("monthday", picked.isoformat(), hint),
        [(0, len(label), "sel")],
    )
    before = MONTHS[(today.month - 2) % 12]
    if c.pace is not None:
        text = f"pace {ctx.cash(c.pace)} · {before} {ctx.cash(c.last_month)}"
        if c.last_month > 0:
            text += f" {_versus(c.pace, c.last_month).replace(' usual', '')}"
    else:
        text = f"so far {ctx.cash(total)} · {before} {ctx.cash(c.last_month)}"
    tile.add(text, ("trends", "Monthly", f"{open_key} opens Trends · Monthly"))
    return tile


def _harnesses_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("HARNESSES", width, f"HARNESSES · {c.range_label}")
    if c.scope:
        msg = f"Only {c.scope} in scope."
        tile.add(msg, spans=[(0, len(msg), "dim")])
        return tile
    _bar_rows(
        tile,
        [(n, n, cost) for n, cost in c.harnesses],
        "harness",
        "No harness spend.",
        f"{ctx.open_key} opens Trends · Harnesses",
        limit=_split_limit(ctx),
        cash=ctx.cash,
        name_cap=ctx.name_cap,
    )
    return tile


def _share(part: int, whole: int) -> str:
    if whole <= 0:
        return "—"
    frac = part / whole
    return "<1%" if 0 < frac < 0.005 else f"{frac:.0%}"


def _tokens_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("TOKENS", width)
    if c.tokens is None:
        tile.add("loading…", spans=[(0, 8, "dim")])
        return tile
    label_w, col_w = 12, 9
    windows = list(c.tokens)[: max(1, (tile.inner - label_w) // col_w)]
    rows: list[tuple[str, Callable[[TokenWindow], str]]] = [
        ("cache hit", lambda t: _share(t.cache_read, t.total_input)),
        ("cache write", lambda t: _share(t.cache_write, t.total_input)),
        # Shares of the total input: what the cache served, what it stored, the rest.
        ("uncached", lambda t: _share(t.uncached, t.total_input)),
        ("total input", lambda t: token_label(t.total_input) or "0"),
        ("output", lambda t: token_label(t.output) or "0"),
    ]
    head = " " * label_w + "".join(f"{t.label:>{col_w}}" for t in windows)
    tile.add(head, spans=[(0, len(head), "dim")])
    hint = f"{ctx.open_key} opens Trends · Summary, with the token economics"
    for name, cell in rows:
        text = pad(name, label_w) + "".join(f"{cell(t):>{col_w}}" for t in windows)
        tile.add(text, ("trends", "Summary", hint), spans=[(0, label_w, "dim")])
    return tile


def _averages_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    """A stat card: spend per active day over a 30-day sparkline, then the figures."""
    a = c.averages
    tile = _Tile("AVERAGES", width, f"AVERAGES · {a.days if a else AVERAGE_DAYS} days")
    if a is None or a.sessions == 0:
        msg = f"No sessions in the last {AVERAGE_DAYS} days."
        tile.add(msg, spans=[(0, len(msg), "dim")])
        return tile
    cash = ctx.cash
    item = ("trends", "Summary", f"{ctx.open_key} opens Trends · Summary")
    head = cash(a.spend / a.active_days)
    tail = f" per active day · {cash(a.spend / a.days)} per day"
    # Every day active: the two figures are one; a narrow tile keeps only the first.
    if a.active_days >= a.days or display_width(head + tail) > tile.inner:
        tail = " per active day"
    tile.add(head + tail, item, spans=[(0, len(head), "sel"), (len(head), len(tail), "dim")])
    # The days behind it: spend per day as a sparkline, a dot where nothing ran.
    days = list(c.spark)[-a.days :]
    count = f"  {a.active_days}/{a.days} days"
    room = tile.inner - len(count)
    days = days[-room:] if room < len(days) else days
    peak = max(days, default=0.0)
    wide = max(1, min(3, room // max(1, len(days))))  # a wide tile draws each day wider
    cells = []
    for v in days:
        if v > 0 and peak > 0:
            cells += [(SPARK[max(0, min(7, int(v / peak * 8 - 1e-9)))], "bar")] * wide
        else:
            cells += [("·", "dim")] + [(" ", "")] * (wide - 1)
    tile.add(
        "".join(ch for ch, _r in cells) + count,
        spans=[*_runs(cells, 0), (len(cells), len(count), "dim")],
    )
    tile.add("")
    figures = [
        ("sessions/day", f"{a.sessions / a.active_days:.1f}"),
        (
            ("worked/day", human_duration(a.worked_seconds / a.active_days))
            if a.worked_seconds is not None
            else ("per day", cash(a.spend / a.days))
        ),
        # Session costs are heavy-tailed: the median is the typical one, the mean the tail.
        ("typical session", cash(a.median_session or 0.0)),
        ("mean session", cash(a.mean_session or 0.0)),
    ]
    cols = 4 if tile.inner >= 4 * 18 else 2  # 2×2 or one row: never a stray fourth
    col_w = tile.inner // cols
    if col_w < 17:  # a narrow third: the short names, still one space apart
        short = {"typical session": "typical", "mean session": "mean"}
        figures = [(short.get(name, name), value) for name, value in figures]
    for at in range(0, len(figures), cols):
        group = figures[at : at + cols]
        labels = "".join(pad(name, col_w) for name, _v in group).rstrip()
        tile.add(labels, spans=[(0, len(labels), "dim")])
        values = "".join(pad(value, col_w) for _n, value in group).rstrip()
        tile.add(values, item)
    median_cost, mean_cost = a.median_session or 0.0, a.mean_session or 0.0
    if median_cost > 0 and mean_cost >= 2 * median_cost:
        note = f"mean is {mean_cost / median_cost:.0f}× typical: a few big sessions"
        tile.add(note, spans=[(0, len(note), "dim")])
    return tile


def _rhythm_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("RHYTHM", width, f"RHYTHM · {RHYTHM_DAYS // 7} weeks")
    grid = c.rhythm or tuple((0.0,) * 24 for _ in range(7))
    peak = max((v for row in grid for v in row), default=0.0)
    pitch = 2 if tile.inner >= 4 + 48 else 1
    axis = [" "] * (24 * pitch)
    for hour in range(0, 24, 6):
        axis[hour * pitch : hour * pitch + 2] = f"{hour:02d}"
    tile.add("    " + "".join(axis).rstrip(), spans=[(4, 24 * pitch, "dim")])
    for day in range(7):
        cells = _heat_cells(grid[day], peak, pitch, ctx.glyphs)
        tile.add(
            WEEKDAYS[day] + " " + "".join(ch for ch, _r in cells),
            spans=[(0, 3, "dim"), *_runs(cells, 4)],
        )
    if peak <= 0:
        msg = "No spend in these weeks."
        tile.add(
            msg,
            ("info", "rhythm", "Spend by the weekday and hour sessions started"),
            [(0, len(msg), "dim")],
        )
        return tile
    day, hour = max(
        ((d, h) for d in range(7) for h in range(24)), key=lambda dh: grid[dh[0]][dh[1]]
    )
    total = sum(v for row in grid for v in row)
    text = f"busiest {WEEKDAYS[day]} {hour:02d}h · {ctx.cash(grid[day][hour])} of {ctx.cash(total)}"
    hint = "A session counts at the hour it started, its whole cost in that cell"
    tile.add(text, ("info", "rhythm", hint), spans=[(0, 7, "dim")])
    return tile


def _wrap_cells(text: str, cells: int) -> list[str]:
    """Wrap at spaces by display width, so wide (CJK) characters count as two columns;
    a word wider than a line is split."""
    lines: list[str] = []
    line = ""
    for word in text.split():
        joined = f"{line} {word}" if line else word
        if display_width(joined) <= cells:
            line = joined
            continue
        if line:
            lines.append(line)
        line = ""
        for ch in word:
            if display_width(line + ch) > cells:
                lines.append(line)
                line = ""
            line += ch
    return [*lines, line] if line or not lines else lines


def _look_tile(c: Cockpit, width: int, ctx: _Ctx) -> _Tile:
    tile = _Tile("WORTH A LOOK", width)
    if not c.outliers:
        msg = "Nothing unusual this week."
        tile.add(msg, spans=[(0, len(msg), "dim")])
        return tile
    for o in c.outliers[: max(ALERT_LIMIT, ctx.split_limit)]:
        hint = {
            "session": f"{ctx.open_key} opens the session",
            "day": f"{ctx.open_key} opens that day in the explorer",
            "model": f"{ctx.open_key} opens Trends · Models",
            "trends": f"{ctx.open_key} opens Trends · {o.key}",
            "note": f"{ctx.open_key} explains how to fix it",
        }.get(o.kind, "")
        # A narrow tile wraps an alert instead of cutting off its point: up to
        # LOOK_WRAP lines, indented under the "!", and only the first is the cell.
        lines = _wrap_cells(o.text, max(10, tile.inner - 2))
        if len(lines) > LOOK_WRAP:
            lines = [*lines[: LOOK_WRAP - 1], " ".join(lines[LOOK_WRAP - 1 :])]
        tile.add(f"! {lines[0]}", (o.kind, o.key, hint), spans=[(0, 1, "alert")])
        for line in lines[1:]:
            tile.add(f"  {line}")
    return tile


_BUILDERS: dict[str, Callable[[Cockpit, int, _Ctx], _Tile]] = {
    "now": _now_tile,
    "plans": lambda c, w, ctx: _plans_tile(c.plans, w, ctx.open_key, c.plan_notes, ctx.glyphs),
    "today": lambda c, w, ctx: _today_tile(
        c,
        w,
        ctx.open_key,
        ctx.launch,
        ctx.cash,
        ZOOM_LIMIT if ctx.zoomed else LANE_LIMIT,
        ZOOM_NAME_CAP if ctx.zoomed else 26,
    ),
    "days": _days_tile,
    "models": _models_tile,
    "projects": _projects_tile,
    "look": _look_tile,
    "machines": _machines_tile,
    "calendar": _calendar_tile,
    "month": lambda c, w, ctx: _month_tile(c, w, ctx),
    "harnesses": _harnesses_tile,
    "tokens": _tokens_tile,
    "averages": _averages_tile,
    "rhythm": _rhythm_tile,
}


def _shown(c: Cockpit, widgets: Sequence[tuple[str, str]] | None) -> list[tuple[str, str]]:
    """The (widget, size) panels Home draws, in panel-number order."""
    chosen = (
        widgets if widgets is not None else [(w.key, w.size) for w in WIDGETS if w.default_show]
    )
    shown = [(k, size) for k, size in chosen if k in WIDGET_BY_KEY]
    # Now always shows, first, at the size chosen for it (or its default).
    pinned = WIDGET_BY_KEY[PINNED_WIDGET]
    size = next((z for k, z in shown if k == PINNED_WIDGET), pinned.size)
    size = size if size in pinned.sizes else pinned.size
    shown = [(PINNED_WIDGET, size)] + [(k, z) for k, z in shown if k != PINNED_WIDGET]
    # No plan data, no PLANS panel (and no gap in the numbering).
    return [(k, z) for k, z in shown if k != "plans" or c.plans or c.plan_notes]


def shown_widgets(c: Cockpit, widgets: Sequence[tuple[str, str]] | None = None) -> list[str]:
    """The widgets Home shows, in order: panel N is entry N-1."""
    return [k for k, _z in _shown(c, widgets)]


def home_layout(
    cockpit: Cockpit,
    width: int,
    glyphs: Mapping[str, str] = HEAVY_GLYPHS,
    keys: Mapping[str, str] | None = None,
    height: int | None = None,
    widgets: Sequence[tuple[str, str]] | None = None,
    zoom: str | None = None,
) -> HomeLayout:
    """Lay out the cockpit; with a height, the chart and lists grow to fill it.

    `widgets` is the (widget, size) panels to show, in order (default: WIDGETS).
    `zoom` maximises one of them: it alone fills Home, at full width, its chart as
    tall as the screen and its lists uncapped (the renderer scrolls them). A widget
    that is not showing leaves the grid as it is.
    """
    keys = keys or {}
    if zoom is not None and zoom in shown_widgets(cockpit, widgets):
        args = (cockpit, width, glyphs, keys)
        layout = _layout(*args, CHART_ROWS, ZOOM_LIMIT, widgets, zoom)
        if zoom != "days" or height is None or len(layout.lines) >= height:
            return layout
        rows = CHART_ROWS + height - len(layout.lines)
        return _layout(*args, rows, ZOOM_LIMIT, widgets, zoom)
    layout = _layout(cockpit, width, glyphs, keys, CHART_ROWS, SPLIT_LIMIT, widgets)
    if height is None or len(layout.lines) >= height:
        return layout
    spare = height - len(layout.lines)
    two = max(60, width) >= TWO_COLUMNS_MIN
    # Side by side both grid rows grow; stacked, the chart takes the room.
    grow = min(8, spare // 2 if two else spare)
    split = SPLIT_LIMIT + (min(6, spare - grow) if two else 0)
    return _layout(cockpit, width, glyphs, keys, CHART_ROWS + grow, split, widgets)


def _layout(
    cockpit: Cockpit,
    width: int,
    glyphs: Mapping[str, str],
    keys: Mapping[str, str],
    chart_rows: int,
    split_limit: int,
    widgets: Sequence[tuple[str, str]] | None = None,
    zoom: str | None = None,
) -> HomeLayout:
    width = max(60, width)
    c = cockpit
    open_key = keys.get("select", "")
    # Subscription usage records $0: Home then shows list-price estimates, marked ~.
    cash: Callable[[float], str] = (lambda v: "~" + money(v)) if c.estimated else money
    lines: list[str] = []
    items: list[HomeItem] = []
    spans: list[Span] = []
    boxes: list[Box] = []
    picks: list[Pick] = []

    def place(tiles: Sequence[_Tile], x0s: Sequence[int]) -> None:
        height = max(len(t.rows) for t in tiles) + 2
        rendered = [t.render(height, glyphs) for t in tiles]
        base = len(lines)
        for r in range(height):
            lines.append("".join(rendered[i][r] for i in range(len(tiles))))
        for tile, x0 in zip(tiles, x0s):
            for row, col, length, kind, key, hint in tile.items:
                items.append(
                    HomeItem(base + 1 + row, x0 + 2 + col, length, kind, key, tile.panel, hint)
                )
            for row, col, length, role in tile.spans:
                spans.append(Span(base + 1 + row, x0 + 2 + col, length, role))
            for row, col, kind, value, *span in tile.picks:
                picks.append(Pick(base + 1 + row, x0 + 2 + col, kind, value, *span))
            title_w = min(display_width(tile.title), max(1, tile.width - 5))  # as render() cuts it
            spans.append(Span(base, x0 + 3, title_w, "title"))
            boxes.append(
                Box(tile.panel, base, base + height - 1, x0, x0 + tile.width - 1, tile.key)
            )

    zoomed = zoom is not None
    ctx = _Ctx(
        keys, open_key, keys.get("launch", ""), cash, glyphs, chart_rows, split_limit, zoomed
    )
    shown = _shown(c, widgets)
    if zoomed:
        # The maximised panel keeps the number it has in the grid.
        panel = [k for k, _z in shown].index(zoom) + 1
        tile = _BUILDERS[zoom](c, width, ctx)
        tile.panel, tile.key = panel, zoom
        restore = keys.get("maximize", "")
        tile.heading += f" · maximised · {restore} restores" if restore else " · maximised"
        place([tile], [0])
        return HomeLayout(tuple(lines), tuple(items), tuple(spans), tuple(boxes), tuple(picks))
    panel = 0
    for row in pack_rows(shown, width):
        tiles = []
        for key, w in row:
            tile = _BUILDERS[key](c, w, ctx)
            panel += 1
            tile.panel, tile.key = panel, key
            tiles.append(tile)
        x0s = [sum(w for _k, w in row[:i]) for i in range(len(row))]
        place(tiles, x0s)
    return HomeLayout(tuple(lines), tuple(items), tuple(spans), tuple(boxes), tuple(picks))

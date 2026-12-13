"""Renderer: all drawing."""
from __future__ import annotations

import contextlib
import textwrap
import time
from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from itertools import groupby
from typing import TYPE_CHECKING

from opentab import __version__
from opentab import util as util_ops
from opentab.accounting import pricing as pricing_ops
from opentab.accounting.models import (
    DaySummary,
    HarnessSummary,
    MachineSummary,
    MonthSummary,
    ProjectSummary,
    Workflow,
    YearSummary,
)
from opentab.accounting.tiers import detail_api_cost
from opentab.presentation.themes import (
    STATE_COLOR_HEX,
    button_surfaces,
    hex_rgb,
    hex_rgb1000,
    ink_on,
    mix,
    nearest_8,
    nearest_256,
    ramp,
    state_color_hex,
)
from opentab.sources import SOURCE_LABELS
from opentab.tui import bindings, keymap
from opentab.tui.components import menus
from opentab.tui.components.bars import (
    legend_lines,
    segment_glyph,
    stack_line,
    stack_widths,
)
from opentab.tui.components.boxes import (
    BOX_CHROME as COMPONENT_BOX_CHROME,
)
from opentab.tui.components.boxes import (
    TABLE_GLYPHS,
    TABLE_GLYPHS_ASCII,
    ruled_box,
    sectioned_box,
)
from opentab.tui.components.boxes import (
    box_row as component_box_row,
)
from opentab.tui.components.boxes import (
    box_rule as component_box_rule,
)
from opentab.tui.components.boxes import (
    box_top as component_box_top,
)
from opentab.tui.components.buttons import Button, button_bar_layout, button_bar_width
from opentab.tui.components.charts import bar_chart, treemap_rects
from opentab.tui.components.modal import StyledLine, modal_layout
from opentab.tui.components.navigation import (
    keybar_layout,
    pager_layout,
    scrollbar_layout,
    scrollbar_thumb,
    tab_strip_layout,
)
from opentab.tui.components.notifications import (
    NOTIFICATION_STYLES,
    Notification,
    history_rows,
    toast_age,
    toast_cards,
    toast_history_viewport,
    wrap_notice,
)
from opentab.tui.components.tables import (
    PICKER_CHROME as COMPONENT_PICKER_CHROME,
)
from opentab.tui.components.tables import (
    SESSION_PROJECT_MAX as COMPONENT_SESSION_PROJECT_MAX,
)
from opentab.tui.components.tables import (
    SESSION_TITLE_MIN as COMPONENT_SESSION_TITLE_MIN,
)
from opentab.tui.components.tables import (
    ProjectHeadings,
    ProjectRow,
    SessionHeadings,
    SessionRow,
    group_token_columns,
    picker_box_width,
    picker_frame,
    picker_row,
    picker_window,
    project_table_text,
)
from opentab.tui.components.tables import (
    group_header as table_group_header,
)
from opentab.tui.components.tables import (
    group_row as table_group_row,
)
from opentab.tui.components.tables import (
    group_table_layout as table_group_table_layout,
)
from opentab.tui.components.tables import (
    group_widths as table_group_widths,
)
from opentab.tui.components.tables import (
    project_header_text as table_project_header_text,
)
from opentab.tui.components.tables import (
    project_name_width as table_project_name_width,
)
from opentab.tui.components.tables import (
    project_row_text as table_project_row_text,
)
from opentab.tui.components.tables import (
    project_total_text as table_project_total_text,
)
from opentab.tui.components.tables import (
    session_columns as table_session_columns,
)
from opentab.tui.components.tables import (
    session_header_text as table_session_header_text,
)
from opentab.tui.components.tables import (
    session_row_text as table_session_row_text,
)
from opentab.tui.components.token_cards import (
    EconomicsCategory,
    TokenCard,
    token_breakdown_card,
    token_economics_card,
)
from opentab.tui.search_layout import conversation_layout, snippet_lines
from opentab.tui.trace import TraceLine, call_label
from opentab.tui.views import home as home_views
from opentab.tui.views import prices as price_view
from opentab.tui.views import subagents as subagents_view
from opentab.tui.views import tools as tools_view
from opentab.tui.views import trends as trend_views
from opentab.tui.views import turns as turns_view
from opentab.tui.views import work as views_work
from opentab.tui.views.changes import (
    DIFF_BACKGROUNDS,
    DIFF_FOREGROUNDS,
    ChangeLine,
    diff_layout,
    files_layout,
    safe_text,
)
from opentab.tui.views.tags import tag_drill_summary, tag_suggestion_lines

if TYPE_CHECKING:
    from opentab.tui.app import App

try:
    import curses
except ImportError:  # native Windows has no stdlib curses
    curses = None

from opentab.accounting.models import ALL_YEARS, year_label
from opentab.accounting.pricing import (
    TOKEN_TYPES,
    is_local_provider,
    model_context_window,
    model_price,
    price_source_meta,
    reasoning_price,
    row_context_window,
)
from opentab.presentation.formatting import (
    BAR_CELLS,
    BAR_GLYPH_PATTERN,
    MONEY_PATTERN,
    TOKEN_PATTERN,
    clip,
    clip_tail,
    cost_bar,
    display_width,
    human_duration,
    human_tokens,
    iso_to_local,
    money,
    money_label,
    money_whole,
    pad,
    pct,
    relative_age,
    short_path,
    shorten,
    split_cells,
    tokens,
    wrap_cells,
    wrap_lines,
)
from opentab.presentation.heatmap import (
    BLOCKS_UP,
    HEAT_EMPTY_GLYPH,
    PRICE_HEAT_BASE_PAIR,
    PRICE_HEAT_LEVELS,
    TOKEN_SERIES_BASE_PAIR,
    TOOL_HEAT_BASE_PAIR,
    TOOL_HEAT_LEVELS,
    heat_glyph,
    heat_palette,
    token_series,
    token_series_ansi,
)
from opentab.presentation.whats_new import RELEASES_URL
from opentab.util import (
    CONTEXT_COMPACT_FLOOR,
    CONTEXT_COMPACT_RATIO,
    context_size,
    fuzzy_score,
    model_row_split,
    unicode_screen,
)


def _turn_read_mark(row) -> str:
    return turns_view.turn_read_mark(row)


def _turn_agent(row) -> str:
    return turns_view.turn_agent(row)


class Renderer:
    """Terminal drawing, delegating state and logic reads to the App."""

    # Must match the labels emitted by the header builders for click hit-testing.
    SESSION_SORT_COLUMNS = (
        ("cost", "Cost"),
        ("tokens", "Tokens"),
        ("subagents", "Subagents"),
        ("title", "Title"),
    )
    PROJECT_SORT_COLUMNS = (
        ("project", "Project"),
        ("cost", "Cost"),
        ("tokens", "Tokens"),
        ("sessions", "Ses"),
        ("subagents", "Subagents"),
    )
    HARNESS_SORT_COLUMNS = (
        ("harness", "Harness"),
        ("cost", "Cost"),
        ("tokens", "Tokens"),
        ("sessions", "Ses"),
    )
    SUBAGENT_SORT_COLUMNS = (
        ("date", "Started"),
        ("depth", "D"),
        ("agent", "Agent"),
        ("model", "Model"),
        ("cost", "Cost"),
        ("tokens", "Tokens"),
        ("context", "Ctx"),
        ("title", "Title"),
    )

    def _key(self, ctx: str, action: str) -> str:
        # Painted hints must follow live keymap remappings.
        return self.app.keymap.label(ctx, action)

    def _keys(self, ctx: str, *actions: str) -> str:
        return "/".join(filter(None, (self.app.keymap.label(ctx, a) for a in actions)))

    def _menu_buttons(
        self, ctx: str, select: str = "Select", cancel: str = "Cancel", extra=(), status=()
    ) -> dict:
        # A picker's bottom border: its own actions, the choice, then Cancel last.
        return {
            "buttons": [
                *extra,
                self._button(ctx, "select", select, primary=True),
                self._button(ctx, "cancel", cancel),
            ],
            "status": list(status),
        }

    def __init__(self, app: App) -> None:
        self.app = app
        # Drawers use content coordinates. Only write/hline/frame add the app-frame
        # origin; it remains zero for headless tests that call drawers directly.
        self.oy = 0
        self.ox = 0
        # Where a painted text field wants the terminal's own (blinking) cursor, in
        # content coordinates; None keeps it hidden.
        self.text_cursor: tuple[int, int] | None = None
        # Paint side channels are initialized here for headless line-builder tests.
        self._token_runs: dict[str, list[tuple[int, int, int]]] = {}
        self._theme_color_cache: dict[str, int] = {}
        self._fallback_used: set[int] = set()
        # Treemap lines are mostly spaces, so line text is not a unique paint key.
        self._tool_tree_runs: dict[int, list[tuple[int, int, int]]] = {}
        # Rebuilt each frame in content coordinates; App removes the origin once.
        # Row regions map y to start + offset; other regions carry a direct index.
        self.regions: list[tuple] = []
        self.home_picks: tuple = ()  # the last Home frame's clickable grid cells
        # (y, x0, x1, key, target), rebuilt with regions each frame.
        self.sort_regions: list[tuple] = []
        # Draw-time trend geometry used for hit-testing and row highlights.
        self._bar_slots: list[tuple[int, int, str]] | None = None
        self._bar_click_rows = 0
        self._trend_rows_at: tuple[int, int, int] | None = None
        self._turn_header_at: dict[int, int] = {}
        self._turn_layout_cache: tuple | None = None
        self._tool_layout_cache: tuple | None = None
        self._trace_layout_cache: tuple | None = None
        self._trace_tool_at: dict[int, int] = {}
        self._trace_output_ends: list[tuple[int, int]] = []
        # Selected prompt header line, recomputed each paint for scroll/highlight.
        self._turn_cursor_line: int | None = None
        self._tool_header_at: dict[int, int] = {}
        self._tool_call_at: dict[int, int] = {}
        self._tool_cursor_line: int | None = None
        self._trace_calls: dict[int, tuple[str, int]] = {}
        self._subagent_header_at: dict[int, int] = {}
        self._subagent_cursor_line: int | None = None
        self._change_row_at: dict[int, int] = {}
        self._change_cursor_line: int | None = None
        self._change_layout_cache: tuple | None = None
        # Logical header lines become screen-coordinate sort regions during paint.
        self._line_sort_headers: dict[int, tuple[tuple, str]] = {}
        # Models remain plain strings; line-to-row mapping adds selection at paint time.
        self._model_row_at: dict[int, int] = {}
        self._model_cursor_line: int | None = None
        # Derive body offsets while building: empty bodies change box prologue length.
        self._ruled_body_start: int | None = None
        # Header identity is textual because independently built boxes are later stacked.
        self._box_headers: set[str] = set()
        # Years/Months/Days column widths, measured once per frame.
        self._period_cols: tuple[int, int, int] | None = None

    def __getattr__(self, name: str):
        return getattr(self.app, name)

    def _add_rows_region(
        self, kind: str, y_first: int, x0: int, x1: int, start: int, drawn: int
    ) -> None:
        if drawn > 0:
            self.regions.append(("rows", kind, y_first, y_first + drawn - 1, x0, x1, start))

    def hit(self, my: int, mx: int) -> tuple[str, int] | None:
        # First match wins, allowing broad catch-all regions to be appended last.
        for region in self.regions:
            if region[0] == "rows":
                _, kind, y0, y_last, x0, x1, start = region
                if y0 <= my <= y_last and x0 <= mx <= x1:
                    return kind, start + (my - y0)
            else:
                kind, y, x0, x1, index = region  # ("tab"|"trend", y, x0, x1, index)
                if my == y and x0 <= mx <= x1:
                    return kind, index
        return None

    def _register_sort_header(
        self, y: int, x_base: int, header: str, columns, target: str, max_w: int
    ) -> None:
        # Locate labels in the clipped, arrow-bearing text so hit zones match pixels.
        drawn = shorten(header, max_w)
        pos = 0
        for key, label in columns:
            i = drawn.find(label, pos)
            if i < 0:
                continue
            self.sort_regions.append((y, x_base + i, x_base + i + len(label) - 1, key, target))
            pos = i + len(label)

    def sort_hit(self, my: int, mx: int) -> tuple[str, str] | None:
        for y, x0, x1, key, target in self.sort_regions:
            if my == y and x0 <= mx <= x1:
                return key, target
        return None

    def _mark_box_header(self, text: str, width: int) -> None:
        # Text survives later box stacking; local line indices do not. Position is also
        # insufficient because sectioned boxes may place charts before their headers.
        self._box_headers.add(self.box_row(text, width))

    def box_header_lines(self, lines: list[str]) -> set[int]:
        # A stale textual match is harmless: byte-identical framed text is still a header.
        return {i for i, line in enumerate(lines) if line in self._box_headers}

    # Text-only accent avoids stacking multiple filled chrome bands in Overview panes.
    HEADER_PAIR = 6

    def _paint_box_header(
        self, stdscr: curses.window, y: int, x: int, line: str, width: int
    ) -> None:
        # Keep frame gutters plain; only column labels receive the header attribute.
        row = shorten(line, width)
        attr = curses.color_pair(self.HEADER_PAIR) | curses.A_BOLD
        if len(row) > self.BOX_CHROME and row[:1] in ("│", "|") and row[-1:] in ("│", "|"):
            head, cells, tail = row[:2], row[2:-2], row[-2:]
            self.write(stdscr, y, x, head, curses.A_NORMAL)
            self.write(stdscr, y, x + display_width(head), cells, attr)
            self.write(stdscr, y, x + display_width(head + cells), tail, curses.A_NORMAL)
            return
        self.write(stdscr, y, x, row, attr)

    def _register_line_sort_header(
        self, sy: int, sx: int, line_index: int, line: str, max_w: int
    ) -> None:
        meta = self._line_sort_headers.get(line_index)
        if meta:
            self._register_sort_header(sy, sx, line, meta[0], meta[1], max_w)

    def _paint_detail_lines(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        h: int,
        w: int,
        lines: list[str],
        active: bool,
    ) -> None:
        visible = h - 4
        # Gate model cursor state on the active tab; its line map persists until the
        # model table is rebuilt and is therefore stale while another tab is visible.
        models = self.view == "zoom" and self.on_models_tab
        if models:
            # Model scrolling moves the cursor, so always keep the selection visible.
            self._scroll_line_into_view(self._model_cursor_line, visible)
        self.app.scroll = max(0, min(self.app.scroll, max(0, len(lines) - visible)))
        drawn = lines[self.scroll : self.scroll + visible]
        headers = self.box_header_lines(lines) | set(self._line_sort_headers)
        for offset, line in enumerate(drawn):
            index = self.scroll + offset
            if models and index == self._model_cursor_line:
                self._paint_model_cursor(stdscr, y + 3 + offset, x + 2, line, w - 4)
                continue
            if index in headers:
                self._paint_box_header(stdscr, y + 3 + offset, x + 2, line, w - 4)
                self._register_line_sort_header(y + 3 + offset, x + 2, index, line, w - 4)
                continue
            self.write_rich(
                stdscr, y + 3 + offset, x + 2, shorten(line, w - 4), self.line_attr(line)
            )
            self._paint_token_runs(stdscr, y + 3 + offset, x + 2, line, w - 4)
            owner = self._work_lines.get(line)
            if owner is not None:
                self.paint_work_keyword(stdscr, y + 3 + offset, x + 2, shorten(line, w - 4), owner)
            self._register_line_sort_header(y + 3 + offset, x + 2, index, line, w - 4)
        if models:
            self._add_rows_region("zoommodel", y + 3, x + 2, x + w - 3, self.scroll, len(drawn))
        self._paint_scrollbar(
            stdscr, y + 3, x + w - 1, len(lines), visible, self.scroll, active=active
        )

    def paint_cursor_row(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        line: str,
        width: int,
        attr: int | None = None,
        bars: bool = False,
    ) -> None:
        # Use write(), not write_rich(): rich token/money overpainting shreds reverse
        # highlights. `bars` restores block glyphs hidden by reverse video.
        attr = curses.color_pair(6) | curses.A_BOLD | curses.A_REVERSE if attr is None else attr
        row = shorten(line, width)
        if len(row) > self.BOX_CHROME and row[:1] in ("│", "|") and row[-1:] in ("│", "|"):
            # Reverse only cells between gutters so the cursor does not erase the frame.
            head, cells, tail = row[:2], row[2:-2], row[-2:]
            frame = self.line_attr(line)
            self.write(stdscr, y, x, head, frame)
            self.write(stdscr, y, x + display_width(head), cells, attr)
            if bars:
                self.write_selected_bars(stdscr, y, x + display_width(head), cells)
            self.write(stdscr, y, x + display_width(head + cells), tail, frame)
            return
        row = pad(row, width)
        self.write(stdscr, y, x, row, attr)
        if bars:
            self.write_selected_bars(stdscr, y, x, row)

    def _paint_model_cursor(
        self, stdscr: curses.window, y: int, x: int, line: str, width: int
    ) -> None:
        self.paint_cursor_row(stdscr, y, x, line, width)

    # The three panels stack in one column, so they share a grid: the label field holds a
    # full date, and each numeric column is measured, not reserved, so no row carries
    # padding for a digit none of the data has.
    PERIOD_LABEL_W = len("2026-06-01")

    def period_columns(self) -> tuple[int, int, int]:
        if self._period_cols is None:
            rows = [*self.years, *self.months, *self.panel_days]
            self._period_cols = (
                max((len(money_whole(r.cost)) for r in rows), default=1),
                max((len(human_tokens(r.tokens)) for r in rows), default=1),
                max((len(str(r.workflows)) for r in rows), default=1),
            )
        return self._period_cols

    def period_row_width(self) -> int:
        # marker, label, the three measured columns, and the " ses" unit.
        cost_w, token_w, count_w = self.period_columns()
        return 2 + self.PERIOD_LABEL_W + 1 + cost_w + 1 + token_w + 1 + count_w + 4

    def _period_row_text(
        self, label: str, marker: str, cost: float, token_count: int, sessions: int
    ) -> str:
        cost_w, token_w, count_w = self.period_columns()
        return (
            f"{marker} {label:<{self.PERIOD_LABEL_W}} {money_whole(cost):>{cost_w}} "
            f"{human_tokens(token_count):>{token_w}} {sessions:>{count_w}} ses"
        )

    def period_bar_value(self, row: YearSummary | MonthSummary | DaySummary) -> float:
        # The sidebar bars follow the chart metric; the row text keeps both figures.
        return float(row.tokens) if self.chart_tokens else row.cost

    def year_row_text(self, year: YearSummary, marker: str) -> str:
        return self._period_row_text(
            year_label(year.year), marker, year.cost, year.tokens, year.workflows
        )

    def month_row_text(self, month: MonthSummary, marker: str) -> str:
        return self._period_row_text(month.month, marker, month.cost, month.tokens, month.workflows)

    def day_row_text(self, day: DaySummary, marker: str) -> str:
        return self._period_row_text(day.day, marker, day.cost, day.tokens, day.workflows)

    @staticmethod
    def project_name_width(width: int) -> int:
        return table_project_name_width(width)

    def _project_headings(self) -> ProjectHeadings:
        return ProjectHeadings(
            project=self.project_sort_heading("project", "Project"),
            cost=self.project_sort_heading("cost", "Cost"),
            tokens=self.project_sort_heading("tokens", "Tokens"),
            sessions=self.project_sort_heading("sessions", "Ses"),
            subagents=self.project_sort_heading("subagents", "Subagents"),
        )

    @staticmethod
    def _project_row(project: ProjectSummary) -> ProjectRow:
        return ProjectRow(
            name=project.directory,
            cost=money_whole(project.cost),
            tokens=human_tokens(project.tokens),
            sessions=project.workflows,
            subagents=project.subagents,
            ignored=project.ignored,
        )

    @staticmethod
    def _project_total_row(rows: list[ProjectSummary]) -> ProjectRow:
        return ProjectRow(
            name="TOTAL",
            cost=money_whole(sum(project.cost for project in rows)),
            tokens=human_tokens(sum(project.tokens for project in rows)),
            sessions=sum(project.workflows for project in rows),
            subagents=sum(project.subagents for project in rows),
        )

    def project_row_text(self, project: ProjectSummary, marker: str, width: int) -> str:
        return table_project_row_text(self._project_row(project), marker, width)

    def project_total_text(self, rows: list[ProjectSummary], width: int) -> str:
        # Pickers omit totals because a fixed footer would appear to sum only the window.
        return table_project_total_text(self._project_total_row(rows), width)

    def project_header_text(self, width: int) -> str:
        return table_project_header_text(self._project_headings(), width)

    def list_width(self, content: int, width: int) -> int:
        # Content plus the two box borders, never past the detail pane's 44-column floor.
        return max(24, min(content + 2, max(24, width - 44)))

    def projects_left_width(self, width: int) -> int:
        # Leave at least half the screen, and 44 columns, for detail.
        longest = max(
            (display_width(short_path(p.directory, 999)) for p in self.projects), default=8
        )
        natural = max(longest, len("Project")) + 39  # marker + Cost/Tokens/Ses/Subagents
        return max(24, min(natural, width // 2, max(24, width - 44)))

    @staticmethod
    def machine_name_width(width: int) -> int:
        return max(8, width - 27)

    @staticmethod
    def machine_badge(machine: MachineSummary) -> str:
        # Match the web frontend: live, pulled snapshot, synthetic fleet total.
        if machine.fleet:
            return "∑"
        return "●" if machine.live else "○"

    def machine_row_text(self, machine: MachineSummary, marker: str, width: int) -> str:
        name_width = self.machine_name_width(width)
        name = shorten(f"{self.machine_badge(machine)} {machine.name}", name_width)
        return (
            f"{marker} {pad(name, name_width)} "
            f"{money_whole(machine.cost):>7} {human_tokens(machine.tokens):>6} "
            f"{machine.workflows:>3} ses"
        )

    def machine_header_text(self, width: int) -> str:
        name_width = self.machine_name_width(width)
        return f"  {'Machine':{name_width}} " f"{'Cost':>7} {'Tokens':>6} {'Ses':>7}"

    def machines_left_width(self, width: int) -> int:
        longest = max((display_width(m.name) for m in self.machines), default=8)
        # Include the badge and its space inside the name field budget.
        natural = max(longest, len("Machine")) + 31
        return max(24, min(natural, width // 2, max(24, width - 44)))

    @staticmethod
    def harness_name_width(width: int) -> int:
        return max(8, width - (25 if width >= 40 else 18))

    def harness_row_text(self, harness: HarnessSummary, marker: str, width: int) -> str:
        name_width = self.harness_name_width(width)
        badge = "∑ " if harness.aggregate else ""
        name = shorten(badge + harness.name, name_width)
        token_cell = f" {human_tokens(harness.tokens):>6}" if width >= 40 else ""
        return (
            f"{marker} {pad(name, name_width)} "
            f"{money_whole(harness.cost):>7}{token_cell} "
            f"{harness.workflows:>7}"
        )

    def harness_header_text(self, width: int) -> str:
        name_width = self.harness_name_width(width)
        token_cell = f" {self.harness_sort_heading('tokens', 'Tokens'):>6}" if width >= 40 else ""
        return (
            f"  {self.harness_sort_heading('harness', 'Harness'):{name_width}} "
            f"{self.harness_sort_heading('cost', 'Cost'):>7}{token_cell} "
            f"{self.harness_sort_heading('sessions', 'Ses'):>7}"
        )

    def harnesses_left_width(self, width: int) -> int:
        longest = max((display_width(h.name) for h in self.harnesses), default=8)
        natural = max(longest + 2, len("Harness")) + 31
        return max(24, min(natural, width // 2, max(24, width - 44)))

    def browse_left_width(self, width: int) -> int:
        if self.browse_mode == "machines":
            return self.machines_left_width(width)
        if self.browse_mode == "harnesses":
            return self.harnesses_left_width(width)
        if self.browse_mode == "projects":
            return self.projects_left_width(width)
        # Reserve the spend-bar lane without starving the detail pane below 44 columns.
        base = self.list_width(self.period_row_width(), width)
        return max(24, min(base + BAR_CELLS + 2, max(24, width - 44)))

    def draw_time_panels(
        self, stdscr: curses.window, top: int, avail: int, left: int, focus: str | None
    ) -> None:
        # Panels render h-3 rows. Cap Years so a long history cannot starve Months/Days.
        years_h = max(4, min(len(self.years) + 3, max(4, avail // 3)))
        remaining = avail - years_h
        months_h = max(4, min(len(self.months) + 3, remaining // 2))
        days_h = remaining - months_h
        self.draw_year_list(stdscr, top, 0, years_h, left, active=focus == "years")
        self.draw_month_list(stdscr, top + years_h, 0, months_h, left, active=focus == "months")
        self.draw_day_list(
            stdscr, top + years_h + months_h, 0, days_h, left, active=focus == "days"
        )

    def bar_lane(self, w: int) -> tuple[int, int]:
        # Keep bars outside row highlights, and drop the lane rather than clip a row: on a
        # cramped screen the numbers matter more than their bars.
        if (w - 2) - (BAR_CELLS + 2) < self.period_row_width():
            return 0, w - 2
        return BAR_CELLS, (w - 2) - (BAR_CELLS + 2)

    # App._page_step must use the same frame/header/footer/detail chrome budget.
    CHROME_ROWS = 11
    CHROME_COLS = 2

    def pager_height(self, stdscr: curses.window) -> int:
        height, _width = stdscr.getmaxyx()
        return max(1, height - self.CHROME_ROWS)

    def max_scroll(self, stdscr: curses.window) -> int:
        _height, width = stdscr.getmaxyx()
        lines = self.current_pager_lines(width - self.CHROME_COLS)
        return max(0, len(lines) - self.pager_height(stdscr))

    @staticmethod
    def _scrollbar_thumb(total: int, visible: int, offset: int) -> tuple[int, int] | None:
        """Return the thumb's row and height within a viewport-sized track."""
        return scrollbar_thumb(total, visible, offset)

    def _paint_scrollbar(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        total: int,
        visible: int,
        offset: int,
        active: bool = True,
    ) -> None:
        """Turn a pane's right border into a scrollbar without costing content width."""
        layout = scrollbar_layout(total, visible, offset)
        if layout is None:
            return
        track_glyph = getattr(curses, "ACS_VLINE", "|")
        thumb_glyph = getattr(curses, "ACS_BLOCK", getattr(curses, "ACS_CKBOARD", "#"))
        track_attr = curses.color_pair(4)
        thumb_attr = curses.color_pair(6 if active else 1) | curses.A_BOLD
        sy, sx = y + self.oy, x + self.ox
        try:
            # Keep this to three native runs; per-cell addch lets key-repeat outrun paint.
            for run in layout.runs:
                glyph = thumb_glyph if run.style == "thumb" else track_glyph
                attr = thumb_attr if run.style == "thumb" else track_attr
                stdscr.vline(sy + run.y, sx, glyph, run.length, self._ink(attr))
        except curses.error:
            pass

    def current_pager_lines(self, width: int) -> list[str]:
        content_width = max(1, width - 4)
        if self.view == "session":
            workflow = self.current_session()
            if workflow is None:
                return []
            # Optional session tabs make name-based dispatch mandatory.
            tabs = self.current_tabs()
            current = tabs[self.tab % len(tabs)]
            if current == "Subagents" or self.app._on_turns_tab():
                lines = (
                    self.detail_subagents(workflow, content_width)
                    if current == "Subagents"
                    else self.detail_turns(workflow, content_width)
                )
                return (
                    lines[2:]
                    if self.app._on_turns_tab() and self.app.active_trace_drill is not None
                    else lines
                )
            if current == "Tools":
                return self.detail_tools(workflow, content_width)
            if current == "Changes":
                return self.detail_changes(workflow, content_width)
            if current == "Context":
                return self.detail_context(workflow, content_width)
            return self.detail_overview(workflow, content_width)

        if self.view == "zoom":
            if self.browse_mode == "machines":
                machine = self.selected_machine_summary
                if machine is None:
                    return []
                current = self.current_tabs()[self.tab % len(self.current_tabs())]
                if current == "Overview":
                    return self.machine_overview(machine, content_width)
                if current == "Harnesses":
                    return self.machine_sources(machine, content_width)
                if current == "Models":
                    return self.machine_models(machine, content_width)
                if current == "Projects":
                    return self.machine_projects(machine, content_width)
                return self.machine_workflows(machine, content_width)
            if self.browse_mode == "harnesses":
                harness = self.selected_harness_summary
                if harness is None:
                    return []
                current = self.current_tabs()[self.tab % len(self.current_tabs())]
                if current == "Overview":
                    return self.harness_overview(harness, content_width)
                if current == "Models":
                    return self.harness_models(harness, content_width)
                if current == "Projects":
                    return self.harness_projects(harness, content_width)
                if current == "Machines":
                    return self.harness_machines(harness, content_width)
                return self.harness_workflows(harness, content_width)
            if self.browse_mode == "projects":
                project = self.selected_project_summary
                if project is None:
                    return []
                current = self.current_tabs()[self.tab % len(self.current_tabs())]
                if current == "Overview":
                    return self.project_overview(project, content_width)
                if current == "Harnesses":
                    return self.project_sources(project, content_width)
                if current == "Machines":
                    return self.project_machines(project, content_width)
                if current == "Models":
                    return self.project_models(project, content_width)
                return self.project_workflows(project, content_width)

            if self.focus == "years":
                year = self.selected_year_summary
                if year is None:
                    return []
                current = self.current_tabs()[self.tab % len(self.current_tabs())]
                if current == "Overview":
                    return self.year_overview(year, content_width)
                if current == "Harnesses":
                    return self.year_sources(year, content_width)
                if current == "Machines":
                    return self.year_machines(year, content_width)
                if current == "Models":
                    return self.year_models(year, content_width)
                if current == "Projects":
                    return self.year_projects(year, content_width)
                return self.year_workflows(year, content_width)

            if self.focus == "months":
                month = self.selected_month_summary
                if month is None:
                    return []
                current = self.current_tabs()[self.tab % len(self.current_tabs())]
                if current == "Overview":
                    return self.month_overview(month, content_width)
                if current == "Harnesses":
                    return self.month_sources(month, content_width)
                if current == "Machines":
                    return self.month_machines(month, content_width)
                if current == "Models":
                    return self.month_models(month, content_width)
                if current == "Projects":
                    return self.month_projects(month, content_width)
                return self.month_workflows(month, content_width)

            day = self.selected_day_summary
            if day is None:
                return []
            current = self.current_tabs()[self.tab % len(self.current_tabs())]
            if current == "Overview":
                return self.day_overview(day, content_width)
            if current == "Harnesses":
                return self.day_sources(day, content_width)
            if current == "Machines":
                return self.day_machines(day, content_width)
            if current == "Models":
                return self.day_models(day, content_width)
            if current == "Projects":
                return self.day_projects(day, content_width)
            return self.day_workflows(day, content_width)

        return []

    def draw(self, stdscr: curses.window) -> None:
        # Settle before painting so breadcrumbs cannot name a drill the session list drops.
        self.app.settle_drills()
        with self.app.session_selection():
            self._draw(stdscr)

    def _draw(self, stdscr: curses.window) -> None:
        self.app.settle_changes()
        if not self.app._on_turns_tab() or self.app.active_trace_drill is None:
            self.app._clear_trace_expansion()
        if not self.app._on_subagents_tab():
            self.app._clear_subagent_prompt()
        self.apply_background(stdscr)  # theme bg fills the screen (before erase reads it)
        stdscr.erase()
        self.regions = []  # rebuilt for this frame's clicks
        self.sort_regions = []
        self.text_cursor = None
        self._line_sort_headers = {}
        self._box_headers = set()
        self._period_cols = None
        # Paint side channels must not color geometry from an earlier frame.
        self._token_runs: dict[str, list[tuple[int, int, int]]] = {}
        self._tool_tree_runs = {}
        self.oy = self.ox = 0  # screen coordinates until the app frame is up
        self._dimmed = False
        height, width = stdscr.getmaxyx()
        if height < 20 or width < 80:
            self.write(
                stdscr, 0, 0, "Terminal too small. Need at least 80x20.", curses.color_pair(1)
            )
            self.place_text_cursor(stdscr)
            stdscr.refresh()
            return

        # A popup stands on a dimmed view: everything up to the popup paints faded.
        searching = keymap.in_conversation_search(self.app)
        self._begin_scrim(self.launch_menu is not None if searching else self.backdrop_dims())
        # Paint the outer frame in screen coordinates, then switch to its inner viewport.
        self.frame_app(stdscr, height, width)
        self.oy = self.ox = 1
        height -= 2
        width -= 2

        if searching:
            self.draw_conversation_search(stdscr, height, width)
            self._begin_scrim(False)
            if self.launch_menu is not None:
                self.text_cursor = None
                self.draw_launch_menu(stdscr, height, width)
            self.draw_toasts(stdscr, height, width)
            self.place_text_cursor(stdscr)
            stdscr.refresh()
            return
        self._search_layout_cache = None
        self.draw_header(stdscr, width)

        top = 3
        bottom = height - 2
        avail = bottom - top
        # Help floats over the body so its key context remains visible.
        # Whichever overlay was opened last paints; the other stays open underneath.
        if self.app.overlay_top == "prices":
            self.draw_prices(stdscr, top, bottom, width)
        elif self.app.overlay_top == "trends":
            self.draw_trends(stdscr, top, bottom, width)
        elif self.app.overlay_top == "home":
            self.draw_home(stdscr, top, bottom, width)
        elif self.view == "session":
            self.draw_detail(stdscr, top, 0, avail, width)
        elif self.view == "zoom":
            # Keep the inactive sidebar clickable while zoomed; `+` maximizes detail.
            zx, zw = 0, width
            if not self.zoom_maximized:
                left = self.browse_left_width(width)
                if self.browse_mode == "machines":
                    self.draw_machine_list(stdscr, top, 0, avail, left, active=False)
                elif self.browse_mode == "harnesses":
                    self.draw_harness_list(stdscr, top, 0, avail, left, active=False)
                elif self.browse_mode == "projects":
                    self.draw_project_list(stdscr, top, 0, avail, left, active=False)
                else:
                    self.draw_time_panels(stdscr, top, avail, left, focus=None)
                zx, zw = left, width - left
            if self.browse_mode == "machines":
                self.draw_machine_detail(stdscr, top, zx, avail, zw)
            elif self.browse_mode == "harnesses":
                self.draw_harness_detail(stdscr, top, zx, avail, zw)
            elif self.browse_mode == "projects":
                self.draw_project_detail(stdscr, top, zx, avail, zw)
            elif self.focus == "years":
                self.draw_year_detail(stdscr, top, zx, avail, zw)
            elif self.focus == "months":
                self.draw_month_detail(stdscr, top, zx, avail, zw)
            else:
                self.draw_day_detail(stdscr, top, zx, avail, zw)
        elif self.browse_mode == "machines":
            left = self.browse_left_width(width)
            self.draw_machine_list(stdscr, top, 0, avail, left)
            self.draw_machine_detail(stdscr, top, left, avail, width - left, active=False)
            self._add_rows_region("detail", top, left, width - 1, 0, avail)
        elif self.browse_mode == "harnesses":
            left = self.browse_left_width(width)
            self.draw_harness_list(stdscr, top, 0, avail, left)
            self.draw_harness_detail(stdscr, top, left, avail, width - left, active=False)
            self._add_rows_region("detail", top, left, width - 1, 0, avail)
        elif self.browse_mode == "projects":
            left = self.browse_left_width(width)
            self.draw_project_list(stdscr, top, 0, avail, left)
            self.draw_project_detail(stdscr, top, left, avail, width - left, active=False)
            # Append catch-all last because hit() uses first match.
            self._add_rows_region("detail", top, left, width - 1, 0, avail)
        else:
            left = self.browse_left_width(width)
            self.draw_time_panels(stdscr, top, avail, left, focus=self.focus)
            rx, rw = left, width - left
            if self.focus == "years":
                self.draw_year_detail(stdscr, top, rx, avail, rw, active=False)
            elif self.focus == "months":
                self.draw_month_detail(stdscr, top, rx, avail, rw, active=False)
            else:
                self.draw_day_detail(stdscr, top, rx, avail, rw, active=False)
            self._add_rows_region("detail", top, rx, width - 1, 0, avail)

        # Reader actions depend on the output sections just laid out in the body.
        self.draw_footer(stdscr, height, width)
        self._begin_scrim(False)
        if self.help and self.app.work_workspace is None:
            self.draw_help(stdscr, top, bottom, width)
        if self.toast_history:
            self.draw_toast_history(stdscr, top, bottom, width)
        if self.whats_new and self.app.work_workspace is None:
            self.draw_whats_new(stdscr, top, bottom, width)

        if self.startup_warning is not None:
            self.draw_startup_warning(stdscr, height, width)
        elif self.price_prompt:
            self.draw_price_prompt(stdscr, height, width)
        elif self.star_prompt:
            self.draw_star_prompt(stdscr, height, width)
        elif self.app.usage_prompt:
            self.draw_usage_prompt(stdscr, height, width)
        elif self.app.range_picker is not None:
            self.draw_range_picker(stdscr, height, width)
        elif self.theme_menu:
            self.draw_theme_menu(stdscr, height, width)
        elif self.app.home_widget_menu:
            self.draw_home_widget_menu(stdscr, height, width)
        elif self.demo_menu:
            self.draw_demo_menu(stdscr, height, width)
        elif self.source_menu:
            self.draw_source_menu(stdscr, height, width)
        elif self.machine_menu:
            self.draw_machine_menu(stdscr, height, width)
        elif self.harness_menu:
            self.draw_harness_menu(stdscr, height, width)
        elif self.app.work_workspace is not None:
            # A popup over Work fades Work too.
            self._begin_scrim(bool(self.help or self.whats_new or self.launch_menu is not None))
            self.draw_work(stdscr, height, width)
            self._begin_scrim(False)
            if self.help:
                self.draw_help(stdscr, top, bottom, width)
            if self.whats_new:
                self.draw_whats_new(stdscr, top, bottom, width)
            if self.launch_menu is not None:  # Resume floats above its Work item
                self.draw_launch_menu(stdscr, height, width)
        elif self.tag_menu:
            self.draw_tag_menu(stdscr, height, width)
        elif self.whatif_menu:
            self.draw_whatif_menu(stdscr, height, width)
        elif self.sort_menu:
            self.draw_sort_menu(stdscr, height, width)
        elif self.launch_menu is not None:
            self.draw_launch_menu(stdscr, height, width)
        elif self.app._trace_call_menu is not None:
            self.draw_trace_call_menu(stdscr, height, width)

        # Range previews must stay readable, especially when reopened after Apply.
        # Suppress only painting; notifications and their history remain intact.
        if self.app.range_picker is None:
            self.draw_toasts(stdscr, height, width)

        self.place_text_cursor(stdscr)
        stdscr.refresh()

    def place_text_cursor(self, stdscr: curses.window) -> None:
        # The terminal's cursor blinks (or not) as its own settings say, like the
        # bottom-line prompts; every frame without a focused field hides it again.
        cursor = self.text_cursor
        with contextlib.suppress(curses.error):
            curses.curs_set(1 if cursor else 0)
        if cursor is not None:
            with contextlib.suppress(curses.error, AttributeError):
                stdscr.move(cursor[0] + self.oy, cursor[1] + self.ox)

    def draw_conversation_search(self, stdscr, height: int, width: int) -> None:
        ws = self.app.conversation_search
        accent = curses.color_pair(6) | curses.A_BOLD
        muted = curses.color_pair(4)

        if ws.consent == "intro":
            lines = [
                ("1  Build an index before your first search", accent),
                ("   opentab conversations index --allow-raw-content", curses.A_NORMAL),
                ("", 0),
                ("2  Keep it fresh: updates are manual", accent),
                ("   New chats aren't added automatically. Re-run the command", curses.A_NORMAL),
                ("   from time to time, or schedule it with cron / your OS.", curses.A_NORMAL),
                (
                    f"   In search: leave the query, then {self._key('search', 'index')} updates its scope.",
                    muted,
                ),
                ("   The index stores conversation text locally as plaintext.", muted),
            ]
            self.draw_modal(
                stdscr,
                height,
                width,
                "Search your past conversations",
                lines,
                buttons=self._menu_buttons("menu", "Got it", "Back"),
            )
            return

        if ws.consent:
            building = ws.status.get("exists") is False
            scope = f"Scope: {ws.source_key or 'current harness'} / {ws.scope_label}"
            lines = [
                ("Store sensitive messages as local plaintext.", curses.A_NORMAL),
                (snippet_lines(scope, 62, max_lines=1)[0].text, muted),
                ("Project / harness / session apply; dates do NOT.", muted),
                (
                    "Saved ignores are disabled (--no-state)."
                    if getattr(ws.args, "no_state", False)
                    else "Saved project and session ignores apply.",
                    muted,
                ),
                ("Source records stay read-only.", muted),
                ("Running updates may finish after search closes.", muted),
            ]
            self.draw_modal(
                stdscr,
                height,
                width,
                "Build search index?" if building else "Update search index?",
                lines,
                center=True,
                buttons=self._menu_buttons("menu", "Build index" if building else "Update index"),
            )
            return

        def clean(value, cells):
            line = snippet_lines(str(value), max(1, cells), max_lines=1)
            return line[0].text if line else ""

        def text(y, value, attr=0):
            line = snippet_lines(str(value), width - 4, max_lines=1)
            if line:
                self.write(stdscr, y, 2, line[0].text, attr)

        selected_title = clean((ws.selected_hit or {}).get("title", ""), max(1, width - 30))
        conversation_available = ws.conversation_available
        conversation_tab = "Conversation"
        if selected_title and conversation_available:
            conversation_tab += f" · {selected_title}"
        self.draw_tabs(
            stdscr,
            0,
            1,
            width - 2,
            ("Results", conversation_tab),
            int(bool(ws.reader)),
            kind="searchtab",
            disabled={1} if not conversation_available else None,
        )

        value = ws.filter_text if ws.filter_field else ws.query
        prefix = (
            "Message dates (UTC): > "
            if ws.filter_field
            else "Search: > "
            if ws.editing
            else "Search:   "
        )
        query = snippet_lines(value, max(1, display_width(value)), max_lines=1)[0].text
        shown = prefix + clip_tail(query, width - display_width(prefix) - 4)
        text(1, shown, accent)
        if ws.editing or ws.filter_field:
            self.text_cursor = (1, min(width - 3, 2 + display_width(shown)))
        self.regions.append(("search-query", 1, 0, width - 1, 0))

        scope = ws.scope
        scope_text = ("This session: " if scope.get("session") else "") + ws.session_label
        controls = ["[" + clean(scope_text, max(12, width - 22)) + " ▾]", "[Filters]"]
        cx = 2
        for index, label in enumerate(controls):
            self.write(stdscr, 2, cx, label, muted | curses.A_UNDERLINE)
            self.regions.append(("searchfilter", 2, cx, cx + display_width(label) - 1, index))
            cx += display_width(label) + 2

        active_filters = []
        if scope.get("project"):
            name = str(scope["project"]).rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1]
            active_filters.append((0, "Project: ", clean(name or scope["project"], width)))
        if scope.get("harness"):
            label = SOURCE_LABELS.get(scope["harness"], scope["harness"])
            active_filters.append((1, "", clean(label, width)))
        if scope.get("since") or scope.get("until"):
            active_filters.append((2, "", ws.date_label))
        if active_filters:
            # Reserve every remove target and Clear before sharing the space for values.
            available = (
                width - 4 - len("[Clear]") - sum(len(prefix) + 5 for _, prefix, _ in active_filters)
            )
            budgets = [1] * len(active_filters)
            while sum(budgets) < available:
                grew = False
                for offset, (_index, _prefix, value) in enumerate(active_filters):
                    if budgets[offset] < display_width(value):
                        budgets[offset] += 1
                        grew = True
                        if sum(budgets) >= available:
                            break
                if not grew:
                    break
            cx = 2
            for (index, prefix, value), budget in zip(active_filters, budgets):
                label = f"[{prefix}{shorten(value, budget)} x]"
                self.write(stdscr, 3, cx, label, muted | curses.A_UNDERLINE)
                self.regions.append(
                    ("searchfilter-remove", 3, cx, cx + display_width(label) - 1, index)
                )
                cx += display_width(label) + 1
            self.write(stdscr, 3, cx, "[Clear]", muted | curses.A_UNDERLINE)
            self.regions.append(("searchfilter", 3, cx, cx + 6, 2))

        status_row = 4 if active_filters else 3
        self.hline(stdscr, status_row + 1, 0, width)

        diagnostics = []
        response = ws.response
        if ws.busy:
            diagnostics.append(
                {
                    "search": "Searching",
                    "conversation": "Loading message",
                    "index": "Updating index",
                    "status": "Checking index",
                }.get(ws.busy, ws.busy)
                + "..."
            )
        gaps = response.get("unindexed_roots", 0)
        stale = response.get("stale_executions_skipped", 0) + response.get(
            "stale_metadata_roots_skipped", 0
        )
        if gaps:
            diagnostics.append(f"{gaps} session{'s' if gaps != 1 else ''} not searchable yet")
        if stale:
            diagnostics.append("Changed or unavailable text skipped")
        if response.get("limited"):
            diagnostics.append("Results limited: add words or filters")
        if response.get("match_mode") == "any_term":
            diagnostics.append("Matching any search word")
        if not diagnostics:
            index = response.get("index") or ws.status
            diagnostics.append(
                f"{index.get('roots', 0)} sessions indexed"
                if index.get("exists")
                else (
                    "No index yet: leave typing with Tab, then use "
                    + (self._key("search", "index") or "the index action")
                    if index
                    else "Search checks for missing or changed conversations; updates are manual"
                )
            )
        text(
            status_row,
            " | ".join(diagnostics) + f"  /  Harness: {ws.source_key or 'current harness'}",
            muted,
        )
        top, bottom = status_row + 2, height - 3
        if ws.reader:
            self._draw_search_preview(stdscr, top, 0, bottom - top, width)
        elif width >= 108:
            left = min(58, width * 2 // 5)
            self._draw_search_results(stdscr, top, 0, bottom - top, left)
            self._draw_search_preview(stdscr, top, left, bottom - top, width - left)
        else:
            # One compact result above the preview at the app's 80x20 minimum.
            results_h = max(4, (bottom - top) // 2)
            self._draw_search_results(stdscr, top, 0, results_h, width, compact=True)
            self._draw_search_preview(stdscr, top + results_h, 0, bottom - top - results_h, width)
        if ws.error:
            text(height - 3, ws.error, curses.color_pair(1) | curses.A_BOLD)
        elif ws.filter_field:
            text(
                height - 3,
                f"{self._key('search.edit', 'open')}: apply / {self._key('search.edit', 'back')}: back. YYYY-MM-DD..YYYY-MM-DD; '..' clears.",
                muted,
            )
        elif (gaps or stale) and not ws.busy and not ws.reader:
            action = self._key("search", "index") or "the index action"
            prefix = f"{self._key('search.edit', 'focus_next')}, then " if ws.editing else ""
            text(
                height - 3,
                f"{prefix}{action}: update the search index to include new or changed text.",
                muted,
            )
        else:
            text(height - 3, ws.notice, muted)

        self.draw_footer(stdscr, height, width)
        filter_menu = ws.filter_menu
        if filter_menu:
            self.regions.clear()
            self.text_cursor = None  # the project menu's query claims it back
            self._draw_search_filter_menu(stdscr, height, width, filter_menu)
        elif ws.filter_field:
            self.regions.clear()
        elif ws.help:
            self.regions.clear()
            self.text_cursor = None
            self.draw_help(stdscr, 3, height - 2, width)

    def _draw_search_filter_menu(self, stdscr, height: int, width: int, menu: str) -> None:
        ws = self.app.conversation_search
        options = list(ws.filter_options())
        index = max(0, min(ws.filter_menu_index, max(0, len(options) - 1)))
        visible_count = max(1, height - (12 if menu == "project" else 10))
        start = max(0, min(index - visible_count // 2, max(0, len(options) - visible_count)))
        visible = options[start : start + visible_count]
        muted = curses.color_pair(4)
        headings = {
            "filters": "Choose a filter; changes apply immediately.",
            "scope": "Search across sessions or within one:",
            "harness": "Include conversations from:",
            "date": "Message dates (UTC), not session start dates:",
        }
        intro = headings.get(menu, "")
        if menu == "project":
            query = snippet_lines(
                ws.project_query, max(1, display_width(ws.project_query)), max_lines=1
            )[0].text
            intro = "Find project: " + clip_tail(query, max(1, width - 27))
        lines = [(intro, muted), ("", 0)]
        current = ws.filter_current
        for offset, (value, label, enabled) in enumerate(visible, start=start):
            marker = ">" if offset == index else " "
            suffix = "  (current)" if value == current else ""
            if not enabled:
                suffix += "  (unavailable)"
            attr = curses.A_REVERSE | curses.A_BOLD if offset == index else curses.A_NORMAL
            if not enabled:
                attr |= muted | curses.A_DIM
            safe_label = snippet_lines(str(label), max(1, width - 12 - len(suffix)), max_lines=1)[
                0
            ].text
            lines.append((f" {marker}  {safe_label}{suffix}", attr))
        if not options:
            lines.append(("No projects match. Try fewer letters.", muted))
        if menu == "project":
            lines.append(("", 0))
            lines.append(
                (f"Type to find projects. {index + 1 if options else 0}/{len(options)}", muted)
            )
        title = (
            "Filters"
            if menu == "filters"
            else "Search scope"
            if menu == "scope"
            else f"Filter {menu}"
        )
        ctx = "menu.search-project" if menu == "project" else "menu"
        y, x, _h, w = self.draw_modal(
            stdscr, height, width, title, lines, buttons=self._menu_buttons(ctx)
        )
        if menu == "project":
            self.regions.append(("searchfilter-query", y + 2, x, x + w - 1, 0))
            self.text_cursor = (y + 2, min(x + w - 3, x + 2 + display_width(intro)))
        for row, option_index in enumerate(range(start, start + len(visible)), start=y + 4):
            if options[option_index][2]:
                self.regions.append(("searchfilter-option", row, x, x + w - 1, option_index))

    def _draw_search_results(self, stdscr, y, x, height, width, compact=False):
        ws = self.app.conversation_search
        if height < 3:
            return
        title = f"MATCHES  {ws.selected + 1 if ws.hits else 0}/{len(ws.hits)}"
        self.box(
            stdscr, y, x, height, width, title, active=ws.focus == "results" and not ws.editing
        )
        inner = width - 6
        card = 3 if compact else 5
        ws.page_size = max(1, (height - 2) // card)
        ws.result_scroll = max(0, min(ws.result_scroll, ws.selected))
        if ws.selected >= ws.result_scroll + ws.page_size:
            ws.result_scroll = ws.selected - ws.page_size + 1
        # Register cards before the pane's catch-all, using the shared hit tester.
        for row_offset in range(1, min(height - 1, 1 + ws.page_size * card)):
            index = ws.result_scroll + (row_offset - 1) // card
            if index < len(ws.hits):
                self.regions.append(("search-result", y + row_offset, x, x + width - 1, index))
        self._add_rows_region("search-results", y, x, x + width - 1, 0, height)
        if not ws.hits:
            if ws.busy == "search" or ws._deadline is not None:
                message = "Searching conversations..."
            elif not ws.query.strip():
                message = "Type a few distinctive words to search."
            else:
                message = "No matches in searchable text. Try fewer words, fewer filters or an index update."
            for offset, line in enumerate(snippet_lines(message, inner, max_lines=height - 2)):
                self._write_search_line(stdscr, y + 1 + offset, x + 3, line)
            return
        row = y + 1
        for index in range(ws.result_scroll, min(len(ws.hits), ws.result_scroll + ws.page_size)):
            hit = ws.hits[index]
            selected = index == ws.selected
            attr = curses.color_pair(6) | curses.A_BOLD if selected else curses.A_BOLD
            title = snippet_lines(hit.get("title") or "Untitled session", inner, ws.query, 1)[0]
            self.write(stdscr, row, x + 1, ">" if selected else " ", attr)
            self._write_search_line(stdscr, row, x + 3, title, attr)
            if row + 1 < y + height - 1:
                stamp = hit.get("timestamp")
                if isinstance(stamp, (int, float)):
                    try:
                        stamp = datetime.fromtimestamp(stamp / 1000).strftime("%Y-%m-%d")
                    except (OSError, ValueError, OverflowError):
                        stamp = ""
                meta = f"{hit.get('harness', '')} / {str(stamp or '')[:10]} / {short_path(hit.get('project') or '', 24)}"
                if hit.get("match_fields") == ["title"]:
                    meta += " / title match"
                self._write_search_line(
                    stdscr,
                    row + 1,
                    x + 3,
                    snippet_lines(meta, inner, max_lines=1)[0],
                    curses.color_pair(4),
                )
            for offset, line in enumerate(
                snippet_lines(hit.get("excerpt") or "", inner, ws.query, 1 if compact else 2)
            ):
                if row + 2 + offset < y + height - 1:
                    self._write_search_line(stdscr, row + 2 + offset, x + 3, line)
            row += card

    def _draw_search_preview(self, stdscr, y, x, height, width):
        ws = self.app.conversation_search
        if height < 3:
            return
        self._add_rows_region("search-preview", y, x, x + width - 1, 0, height)
        title = "CONVERSATION" if ws.reader else "MESSAGE PREVIEW"
        if ws.reader and ws.selected_hit:
            session_title = snippet_lines(
                str(ws.selected_hit.get("title") or ""), max(1, width - 24), max_lines=1
            )[0].text
            if session_title:
                title += f" · {session_title}"
        self.box(
            stdscr,
            y,
            x,
            height,
            width,
            title,
            active=ws.reader or (ws.focus == "preview" and not ws.editing),
        )
        inner = width - 6
        ws.preview_height = max(1, height - 2)
        cache_key = (id(ws.preview), inner, ws.query)
        cache = getattr(self, "_search_layout_cache", None)
        if cache is None or cache[0] != cache_key:
            layout = conversation_layout(ws.preview, inner, ws.query)
            anchor = ws.preview_anchor or (cache[3] if cache and cache[2] is ws.preview else None)
            self._search_layout_cache = (cache_key, layout, ws.preview, anchor)
        else:
            layout = cache[1]
            anchor = ws.preview_anchor or cache[3]
            self._search_layout_cache = (cache_key, layout, ws.preview, anchor)
        ws.preview_lines = len(layout.lines)
        if ws.preview_anchor:
            ws.preview_scroll = layout.anchors.get(ws.preview_anchor, 0)
            ws.preview_anchor = None
        # Keep the requested message at the top even when the page ends below it.
        # Ordinary bottom clamping would pull unrelated retention notices into view.
        max_scroll = max(
            0,
            len(layout.lines) - ws.preview_height,
            layout.anchors.get(anchor or (ws.selected_hit or {}).get("anchor"), 0),
        )
        ws.preview_scroll = max(0, min(ws.preview_scroll, max_scroll))
        if not layout.lines:
            message = (
                "Loading matched message..."
                if ws.busy == "conversation"
                else "Select a match to read its conversation."
            )
            lines = snippet_lines(message, inner, max_lines=ws.preview_height)
        else:
            lines = layout.lines[ws.preview_scroll : ws.preview_scroll + ws.preview_height]
        for offset, line in enumerate(lines):
            self._write_search_line(stdscr, y + 1 + offset, x + 3, line)
        if layout.lines:
            position = f" {ws.preview_scroll + 1}-{min(len(layout.lines), ws.preview_scroll + ws.preview_height)}/{len(layout.lines)} "
            self.write(
                stdscr,
                y + height - 1,
                x + max(2, width - len(position) - 2),
                position,
                curses.color_pair(4),
            )

    def _write_search_line(self, stdscr, y, x, line, attr=None):
        if attr is None:
            attr = {
                "user": curses.color_pair(6) | curses.A_BOLD,
                "assistant": curses.color_pair(2) | curses.A_BOLD,
                "meta": curses.color_pair(4),
                "code": curses.color_pair(3),
            }.get(line.role, 0)
        self.write(stdscr, y, x, line.text, attr)
        for start, end in line.highlights:
            self.write(
                stdscr,
                y,
                x + display_width(line.text[:start]),
                line.text[start:end],
                attr | curses.A_BOLD | curses.A_UNDERLINE,
            )

    def draw_header(self, stdscr: curses.window, width: int) -> None:
        summary = self.store.summary(self.all_workflows)
        title = " OpenTab "
        info = (
            f" {summary['workflows']} sessions "
            f"cost {money(float(summary['cost']))} "
            f"tokens {human_tokens(int(summary['tokens']))} "
            f"subagents {summary['subagents']} "
        )
        self.write(stdscr, 0, 0, title, curses.color_pair(2) | curses.A_BOLD)
        chip = f" {self.store.source_name} "
        self.write(stdscr, 0, len(title), chip, curses.color_pair(7) | curses.A_BOLD)
        # Session-scoped what-if does not alter these aggregate header figures.
        if self.store.demo:
            tag = " DEMO — synthetic "
        elif self.show_api_prices:
            if getattr(self.store, "records_cost", True):
                tag = " ESTIMATED — recorded / list-price mix "
            else:
                # With no recorded dollars, list-price spend is an estimate, not a delta.
                tag = " ESTIMATED — usage × API list prices "
        elif summary.get("unpriced_tokens", 0) > 0:
            tag = f" $0 = no recorded cost · press {self._key('main', 'api_prices')} to estimate "
        else:
            tag = ""
        info_x = len(title) + len(chip)
        self.write(
            stdscr,
            0,
            info_x,
            shorten(info, max(0, width - info_x - len(tag) - 1)),
            curses.color_pair(3),
        )
        if tag:
            self.write(
                stdscr,
                0,
                max(0, width - len(tag) - 1),
                tag,
                curses.color_pair(2) | curses.A_REVERSE | curses.A_BOLD,
            )
        # Home shows the explorer's chrome, but not where the explorer is: no zoom, crumb,
        # sort or filter -- only the range and the narrowing limits Home's numbers obey.
        on_home = self.app.home
        drilled = self.view in ("zoom", "session") and not on_home
        sort_by = None if on_home else self.effective_sort_by()
        # Accent only persistent narrowing modifiers; scope and sort remain neutral.
        # The live filter appears in the command line and is shown here only when committed.
        x = 0
        if self.org_active:
            chip = " ORG "
            self.write(stdscr, 1, x, chip, curses.color_pair(6) | curses.A_REVERSE | curses.A_BOLD)
            x += len(chip) + 1
        if drilled:
            chip = " ZOOM "
            self.write(stdscr, 1, x, chip, curses.color_pair(2) | curses.A_REVERSE | curses.A_BOLD)
            x += len(chip) + 1
        base = curses.color_pair(1) | (curses.A_BOLD if drilled else 0)
        active = curses.color_pair(6) | curses.A_BOLD
        range_lbl = self.range_label()
        bc = self.breadcrumb()  # always starts with range_lbl (its root segment)
        rest_bc = bc[len(range_lbl) :] if bc.startswith(range_lbl) else bc
        if on_home:
            rest_bc = ""
        segs = [(range_lbl, active if range_lbl != "all time" else base), (rest_bc, base)]
        if sort_by:
            # Display the visible column label, not a shared internal sort key.
            direction = " desc" if self.effective_sort_descending() else " asc"
            segs.append((f"  ·  sort: {self.sort_label(sort_by).lower()}{direction}", base))
        if self.query and not self.filter_active and not on_home:
            segs.append((f"  ·  filter: {self.query}", active))
        ignored_count = len(self.ignored_projects) + len(self.ignored_sessions)
        if ignored_count:
            segs.append((f"  ·  ignored: {ignored_count}", active))
        if self.machine_filter:  # the `M` global narrowing -- a LIMIT, so accented
            segs.append((f"  ·  machine: {self.machine_filter_label}", active))
        if self.harness_filter:  # the fleet `H` harness narrowing -- likewise a LIMIT
            segs.append((f"  ·  harness: {self.harness_filter_label}", active))
        if self.show_bookmarks_only and not on_home:
            segs.append(("  ·  ★ bookmarks only", active))
        for text, attr in segs:
            x = self.write_seg(stdscr, 1, x, text, attr, width)
        self.draw_mode_tabs(stdscr, 2, width)

    def draw_mode_tabs(self, stdscr: curses.window, y: int, width: int) -> None:
        # Home is the first tab: active while it is open, under Trends or Prices too.
        tabs = self.strip_tab_list()
        modes = [m for _lbl, m in tabs]
        current = "home" if self.app.home else self.browse_mode
        active_index = modes.index(current) if current in modes else 0
        # A start tab other than Home (! on a tab, or `start` in the config) is marked.
        start = self.app.start_view
        mark = "▸" if unicode_screen() else ">"
        labels = tuple(f"{mark}{lbl}" if m == start and start != "home" else lbl for lbl, m in tabs)
        self.draw_tabs(
            stdscr,
            y,
            0,
            width,
            labels,
            active_index,
            kind="modetab",
            rule=True,
        )

    def write_seg(
        self, stdscr: curses.window, y: int, x: int, text: str, attr: int, width: int
    ) -> int:
        if not text or x >= width - 1:
            return x
        clipped = shorten(text, width - x - 1)
        self.write(stdscr, y, x, clipped, attr)
        return x + display_width(clipped)

    @staticmethod
    def machine_crumb(machine: MachineSummary) -> str:
        # Preserve the fleet sigil where the breadcrumb may be the only locator.
        return f"∑ {machine.name}" if machine.fleet else machine.name

    def breadcrumb(self) -> str:
        sep = " › "
        tabs = self.current_tabs()
        tab_name = tabs[self.tab % len(tabs)]
        segs = [self.range_label()]
        if self.app.active_subagent_turns:
            # Keep execution identity ahead of inherited scope so narrow readers retain it.
            segs += ["Subagents", shorten(self.app.subagent_turns_title(), 28), "Turns"]
            if self.app.active_turn_drill is not None:
                segs.append(f"Prompt {self.app.active_turn_drill + 1}")
            return sep.join(segs)
        if self.view == "session" and tab_name == "Tools" and self.app.active_tool_drill:
            kind, name = self.app.active_tool_drill
            segs += ["Tools", f"{kind}: {shorten(name, 28)}"]
            return sep.join(segs)
        # Machine drills are mutually exclusive and need no additional crumb.
        if self.browse_mode == "machines" and self.view != "session":
            machine = self.selected_machine_summary
            segs.append("machines")
            if machine:
                segs.append(self.machine_crumb(machine))
            if self.zoom_model:
                segs.append(self.zoom_model)
            segs.append(tab_name)
            return sep.join(s for s in segs if s)
        if self.browse_mode == "harnesses" and self.view != "session":
            harness = self.selected_harness_summary
            segs.append("harnesses")
            if harness:
                segs.append(f"∑ {harness.name}" if harness.aggregate else harness.name)
            segs.extend(self._drill_crumbs(self.on_sessions_tab or bool(self.zoom_model)))
            segs.append(tab_name)
            return sep.join(s for s in segs if s)
        if self.browse_mode == "projects" and self.view != "session":
            project = self.selected_project_summary
            segs.append("projects")
            if project:
                segs.append(short_path(project.directory, 34))
            segs.extend(self._drill_crumbs(self.on_sessions_tab or bool(self.zoom_model)))
            segs.append(tab_name)
            return sep.join(s for s in segs if s)
        if self.view == "session":
            if self.browse_mode == "machines":
                machine = self.selected_machine_summary
                if machine:
                    segs.append(self.machine_crumb(machine))
            elif self.browse_mode == "harnesses":
                harness = self.selected_harness_summary
                if harness:
                    segs.append(f"∑ {harness.name}" if harness.aggregate else harness.name)
            elif self.browse_mode == "projects":
                project = self.selected_project_summary
                if project:
                    segs.append(short_path(project.directory, 34))
            elif self.focus == "years":
                if self.focused_year:  # month label already carries the year, so only
                    segs.append(self.focused_year)  # show a bare year when that's the scope
            elif self.focused_month:
                segs.append(self.focused_month)
            # Do not leak inherited time-sidebar state into machine breadcrumbs.
            if self.browse_mode == "time" and self.focus == "days" and self.active_day:
                segs.append(self.active_day)
            if self.browse_mode == "time" and self.zoom_project:
                segs.append(short_path(self.zoom_project, 24))
            segs.extend(self._drill_crumbs())
            sess = self.current_session()
            segs.append(shorten(sess.title, 28) if sess else "session")
            segs.append(tab_name)
            if tab_name == "Turns" and self.app.active_trace_drill is not None:
                segs.append(f"Prompt {self.app.active_turn_drill + 1}")
        elif self.focus == "years":
            if self.focused_year:
                segs.append(self.focused_year)
            if self.zoom_project and (self.on_sessions_tab or self.zoom_model):
                segs.append(short_path(self.zoom_project, 24))
            segs.extend(self._drill_crumbs(self.on_sessions_tab or bool(self.zoom_model)))
            segs.append(tab_name)
        elif self.focus == "months":
            if self.focused_month:
                segs.append(self.focused_month)
            if self.zoom_project and (self.on_sessions_tab or self.zoom_model):
                segs.append(short_path(self.zoom_project, 24))
            segs.extend(self._drill_crumbs(self.on_sessions_tab or bool(self.zoom_model)))
            segs.append(tab_name)
        else:
            if self.focused_month:
                segs.append(self.focused_month)
            if self.active_day:
                segs.append(self.active_day)
            if self.zoom_project and (self.on_sessions_tab or self.zoom_model):
                segs.append(short_path(self.zoom_project, 24))
            segs.extend(self._drill_crumbs(self.on_sessions_tab or bool(self.zoom_model)))
            segs.append(tab_name)
        return sep.join(s for s in segs if s)

    def _drill_crumbs(self, armed: bool = True) -> list[str]:
        # Model membership layers over partition drills, so it is the innermost crumb
        # and the first one Esc removes.
        if not armed:
            return []
        return [c for c in (self.zoom_source, self.zoom_machine, self.zoom_model) if c]

    def draw_footer(self, stdscr: curses.window, height: int, width: int) -> None:
        # Show only contextual actions; omit conventional movement keys to save space.
        if self.filter_active and not keymap.in_conversation_search(self.app):
            # Accent the input field, not its key hints.
            self.hline(stdscr, height - 2, 0, width)
            x = self.write_seg(
                stdscr,
                height - 1,
                0,
                f" filter: {self.query}",
                curses.color_pair(6) | curses.A_BOLD,
                width,
            )
            self.text_cursor = (height - 1, min(x, width - 1))
            if self.tag_filter_label() and not self.tag_filter_applies():
                self.write_seg(
                    stdscr,
                    height - 1,
                    x,
                    "   #tag filters session lists",
                    curses.color_pair(4),
                    width,
                )
                return
            if self.draw_tag_suggestions(stdscr, height, width):
                self.write_seg(
                    stdscr,
                    height - 1,
                    x,
                    f"   {self._key('filter', 'complete')} complete"
                    f"  {self._keys('filter', 'up', 'down')} choose"
                    f"  {self._key('filter', 'confirm')} keep"
                    f"  {self._key('filter', 'cancel')} cancel",
                    curses.color_pair(4),
                    width,
                )
                return
            self.write_seg(
                stdscr,
                height - 1,
                x,
                f"   {self._keys('filter', 'up', 'down')} select"
                f"  {self._key('filter', 'confirm')} keep"
                f"  {self._key('filter', 'cancel')} cancel"
                f"  {self._key('filter', 'clear')} clear",
                curses.color_pair(4),
                width,
            )
            return
        # Footer and help share keymap.KEYS so advertised actions cannot diverge.
        # Active toggle segments use the accent; less common actions remain help-only.
        parts, trailing = keymap.footer_hints(self.app)
        self.hline(stdscr, height - 2, 0, width)
        self.draw_keybar(stdscr, height - 1, width, parts, trailing=trailing)

    def draw_keybar(self, stdscr: curses.window, y: int, width: int, parts, *, trailing=()) -> None:
        # Entries may contain contiguous sub-segments so only the active token is accented.
        attrs = {
            "key": curses.color_pair(4),
            "label": curses.A_NORMAL,
            "separator": curses.color_pair(1),
            "active": curses.color_pair(6) | curses.A_BOLD,
            # Home's idle wake repaints every second: the chip swaps in and out of reverse.
            "pulse": curses.color_pair(6)
            | curses.A_BOLD
            | (curses.A_REVERSE if int(time.monotonic()) % 2 else curses.A_NORMAL),
        }
        layout = keybar_layout(parts, width, trailing=trailing)
        for span in layout.spans:
            self.write(stdscr, y, span.x, span.text, attrs[span.style])

    def _button(
        self, ctx: str, action: str, label: str, enabled: bool = True, primary: bool = False
    ) -> Button:
        return Button(self._key(ctx, action), label, action, ctx, enabled, primary)

    def draw_buttons(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        width: int,
        *,
        buttons: list[Button] = (),
        status: list[str] = (),
    ) -> None:
        # Centered in [x, x + width), usually an overlay's bottom border. A click on a
        # button presses its key: App.press_clicked_button reads the ("button", ...,
        # (ctx, action)) region registered here.
        ok = self._buttons_ok
        layout = button_bar_layout(
            width, buttons=buttons, status=status, pressed=self.pressed_button if ok else None
        )
        reverse = curses.A_REVERSE
        key = curses.color_pair(self._BUTTON_KEY_PAIR) if ok else reverse
        label = curses.color_pair(self._BUTTON_LABEL_PAIR) if ok else reverse
        primary = curses.color_pair(self._BUTTON_PRIMARY_PAIR) if ok else reverse
        attrs = {
            "gap": curses.A_NORMAL,
            "text": curses.color_pair(1),
            "key": key | curses.A_BOLD,
            "label": label,
            "primary-key": primary | curses.A_BOLD,
            "primary-label": primary,
            "off": curses.color_pair(self._BUTTON_OFF_PAIR) if ok else curses.A_DIM,
            "cap": curses.color_pair(self._BUTTON_SHADOW_PAIR),
        }
        for span in layout.spans:
            # Without the button colours a shadow glyph would be a stray block.
            if ok or span.style != "cap":
                self.write(stdscr, y, x + span.x, span.text, attrs[span.style])
        if ok:
            shade = curses.color_pair(self._BUTTON_SHADOW_PAIR)
            for span in layout.shadow:
                for dx, glyph in enumerate(span.text):
                    # The shadow row lies outside the box: draw only on empty cells, so
                    # a frame line or text below keeps running under the button.
                    if self._blank_cell(stdscr, y + 1, x + span.x + dx):
                        self.write(stdscr, y + 1, x + span.x + dx, glyph, shade)
        for hit in layout.hits:
            self.regions.append(("button", y, x + hit.x0, x + hit.x1, (hit.context, hit.action)))

    def _blank_cell(self, stdscr: curses.window, y: int, x: int) -> bool:
        # A space in that content cell? inch only returns a codepoint's low byte, so a
        # box-drawing glyph reads as non-blank, which is the side to err on.
        try:
            return stdscr.inch(y + self.oy, x + self.ox) & curses.A_CHARTEXT == ord(" ")
        except (curses.error, AttributeError):
            return False

    # Each visible list owns its sort arrow; shared screens must not use effective_sort_by.
    def sort_heading(self, key: str, label: str) -> str:
        if self.session_sort_key() != key:
            return label
        desc = self.sort_descending(key, self.session_sort_reverse())
        return f"{label} {'v' if desc else '^'}"

    def project_sort_heading(self, key: str, label: str) -> str:
        if self.project_sort_key() != key:
            return label
        desc = self.sort_descending(key, self.project_sort_reverse)
        return f"{label} {'v' if desc else '^'}"

    def harness_sort_heading(self, key: str, label: str) -> str:
        if self.harness_sort_key() != key:
            return label
        desc = self.sort_descending(key, self.harness_sort_reverse)
        return f"{label} {'v' if desc else '^'}"

    def spend_sort_heading(self, target: str, key: str, label: str) -> str:
        if self.spend_sort_key(target) != key:
            return label
        desc = self.sort_descending(key, getattr(self.app, f"{target}_sort_reverse"))
        return f"{label} {'v' if desc else '^'}"

    def subagent_sort_heading(self, key: str, label: str) -> str:
        if self.subagent_sort_key() != key:
            return label
        desc = self.sort_descending(key, self.subagent_sort_reverse)
        return f"{label} {'v' if desc else '^'}"

    def trend_sort_heading(self, key: str, label: str, tab: str) -> str:
        # Explicit tab keeps direct rendering independent of overlay selection state.
        if self.app.trend_sort_key(tab) != key:
            return label
        desc = self.sort_descending(key, self.app.trend_sort_reverse_for(tab))
        return f"{label} {'v' if desc else '^'}"

    def _scope_spans_days(self) -> bool:
        return self.browse_mode in ("projects", "harnesses", "machines") or self.focus != "days"

    def session_started(self, workflow: Workflow) -> str:
        return workflow.created_at[:10] if self._scope_spans_days() else workflow.created_at[11:16]

    def session_date_label(self) -> str:
        return "Started" if self._scope_spans_days() else "Time"

    def session_date_column(self) -> tuple[str, str]:
        # Show the timestamp being sorted. "Last act" leaves room for the arrow in
        # the fixed 10-cell field; a longer label shifts every following column.
        if self.session_sort_key() == "last_activity":
            return ("last_activity", "Last act")
        return ("date", self.session_date_label())

    def session_date_cell(self, workflow: Workflow) -> str:
        if self.session_sort_key() != "last_activity":
            return self.session_started(workflow)
        activity = workflow.ended_at or workflow.created_at
        # Same-day activity is easier to compare by time; resumed sessions need
        # their actual activity date rather than an ambiguous later-day clock time.
        if not self._scope_spans_days() and activity[:10] == workflow.created_at[:10]:
            return activity[11:16]
        return activity[:10]

    BOX_HEADER_LINE = 1

    TOP_SESSIONS_LIMIT = 20

    def top_sessions(self, rows: list[Workflow]) -> list[Workflow]:
        ranked = sorted(rows, key=lambda item: (item.total_cost, item.total_tokens), reverse=True)
        return ranked[: self.TOP_SESSIONS_LIMIT]

    @staticmethod
    def _source_abbrev(workflow: Workflow) -> str:
        return {
            "OpenCode": "oc",
            "Claude Code": "cc",
            "Codex": "cx",
            "Hermes": "hm",
            "CSV": "csv",
            "JSONL": "jl",
            "Copilot": "cp",
            "VS Code": "vs",
            "Pi": "pi",
            "Omp": "omp",
            "OpenClaw": "ocl",
            "Zaly": "zy",
        }.get(workflow.source, (workflow.source or "??")[:2].lower())

    def source_tag(self, workflow: Workflow) -> str:
        if not getattr(self.store, "combined", False) or not workflow.source:
            return ""
        return f"[{self._source_abbrev(workflow)}] "

    def bookmark_tag(self, workflow: Workflow) -> str:
        return "★ " if workflow.id in self.bookmarks else ""

    def note_tag(self, workflow: Workflow) -> str:
        return "✎ " if self.note_for(workflow.id) else ""

    TAG_PREVIEW_CELLS = 14

    def tag_preview(self, workflow: Workflow) -> str:
        # One bounded label, then +N. It trails the title, so a narrow column clips the
        # tags first and the title keeps its budget.
        labels = self.session_tag_labels(workflow)
        if not labels:
            return ""
        first = shorten(f"#{labels[0]}", self.TAG_PREVIEW_CELLS)
        more = f" +{len(labels) - 1}" if len(labels) > 1 else ""
        return f"  {first}{more}"

    def session_marks(self, workflow: Workflow) -> str:
        return self.bookmark_tag(workflow) + self.note_tag(workflow)

    def work_state(self, workflow: Workflow):
        """(item, state or None) for a session in a work item, else None."""
        item = self.app.session_work_item(workflow)
        return None if item is None else (item, self.app.work_items.state(item.state_id))

    def work_keyword(self, workflow: Workflow) -> str:
        # Org-style: the item's state keyword leads the title; the item name is in Overview.
        owned = self.work_state(workflow)
        if owned is None:
            return ""
        item, state = owned
        return state.label if state else f"?{item.state_id}"

    def titled(self, workflow: Workflow) -> str:
        keyword = self.work_keyword(workflow)
        return (f"{keyword} " if keyword else "") + workflow.title + self.tag_preview(workflow)

    def state_attr(self, state) -> int:
        """Bold keyword in its configured colour; unknown/default/white use theme ink."""
        color = state.color if state else "red"
        names = tuple(STATE_COLOR_HEX)
        if color in names and self._state_colors_ok:
            return curses.color_pair(self._STATE_PAIR + names.index(color)) | curses.A_BOLD
        return curses.A_BOLD

    def paint_work_keyword(self, stdscr, y: int, x: int, content: str, workflow: Workflow) -> None:
        # Recolour the keyword where titled() placed it in an already-painted row.
        owned = self.work_state(workflow)
        if owned is None:
            return
        keyword = self.work_keyword(workflow)
        at = content.find(f"{keyword} {workflow.title[:12]}")
        if at < 0:
            at = content.find(f"{keyword} ")
        if at >= 0:
            self.write(
                stdscr, y, x + display_width(content[:at]), keyword, self.state_attr(owned[1])
            )

    def no_sessions_text(self) -> str:
        parsed = self.tag_query()
        if parsed is not None and parsed.unknown:
            return f"No tag named {', '.join(parsed.unknown)} — edit the filter."
        if self.tag_filter is not None:
            return f"No sessions match {self.tag_filter_label()} — edit the filter."
        return "No sessions."

    def ignored_session_tag(self, workflow: Workflow) -> str:
        return "ignored: " if workflow.id in self.ignored_sessions else ""

    def session_project(self, workflow: Workflow) -> str:
        root = self.project_root(workflow.directory)
        return root.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or root

    def sessions_span_projects(self) -> bool:
        return self.browse_mode != "projects" and not self.zoom_project

    def src_col(self, workflow: Workflow | None = None) -> str:
        if not getattr(self.store, "combined", False):
            return ""
        if workflow is None:
            return "Hns "
        return f"{self._source_abbrev(workflow):<3} "

    MACHINE_COL_W = 8

    def mach_col(self, workflow: Workflow | None = None) -> str:
        if not self.machines_present:
            return ""
        w = self.MACHINE_COL_W
        if workflow is None:
            return f"{'Machine':<{w}} "
        return f"{pad(shorten(workflow.machine or '?', w), w)} "

    # Preview and picker must use these same builders so entering zoom only adds a cursor.
    SESSION_TITLE_MIN = COMPONENT_SESSION_TITLE_MIN
    SESSION_PROJECT_MAX = COMPONENT_SESSION_PROJECT_MAX

    def session_columns(self, sessions: list[Workflow], width: int) -> tuple[bool, int, bool]:
        span_projects = self.sessions_span_projects()
        return table_session_columns(
            [self.session_project(workflow) for workflow in sessions] if span_projects else (),
            width,
            span_projects,
            self.view == "zoom" and bool(self.zoom_model),
            self._session_headings(),
        )

    def session_metric_labels(self) -> tuple[str, str]:
        # A model scope attributes the two metric columns to the selected model, so they
        # are renamed. One source for the printed heading AND the click hit-test label:
        # _register_sort_header finds a column by searching the DRAWN header for its
        # label, so a renamed column whose SESSION_SORT_COLUMNS entry still said "Cost"
        # silently lost its sort zone -- the header stayed clickable-looking and did
        # nothing, on the two columns this scope exists to rank by.
        if self.view == "zoom" and bool(self.zoom_model):
            return "Model list", "Model tok"
        return "Cost", "Tokens"

    def session_metric_headings(self) -> tuple[str, str, int, int]:
        model_scope = self.view == "zoom" and bool(self.zoom_model)
        cost_label, token_label = self.session_metric_labels()
        cost = self.sort_heading("cost", cost_label)
        token = self.sort_heading("tokens", token_label)
        return (
            cost,
            token,
            max(10 if model_scope else 9, len(cost)),
            max(9 if model_scope else 8, len(token)),
        )

    def _session_headings(self) -> SessionHeadings:
        cost, token, cost_w, token_w = self.session_metric_headings()
        return SessionHeadings(
            date=self.sort_heading(*self.session_date_column()),
            duration=self.sort_heading("duration", "Worked"),
            cost=cost,
            tokens=token,
            subagents=self.sort_heading("subagents", "Subagents"),
            project=self.sort_heading("project", "Project"),
            title=self.sort_heading("title", "Title"),
            cost_width=cost_w,
            token_width=token_w,
            source_column=self.src_col(),
            machine_column=self.mach_col(),
        )

    def session_header_text(self, models: bool, proj_w: int, dur: bool = True) -> str:
        return table_session_header_text(self._session_headings(), models, proj_w, dur)

    def _worked_suffix(self, workflow: Workflow) -> str:
        # Worked time excludes idle waits. Keep the date when activity crosses a day.
        seconds = workflow.worked_seconds
        if seconds is None:
            return ""
        ended = workflow.ended_at
        if not ended:
            return f"   · worked {human_duration(seconds)}"
        until = ended[11:16] if ended[:10] == workflow.created_at[:10] else ended[:16]
        return f"   · worked {human_duration(seconds)} (until {until})"

    def session_duration(self, workflow: Workflow) -> str:
        # Unknown active time stays blank rather than becoming a fake 0s.
        seconds = workflow.worked_seconds
        return human_duration(seconds) if seconds is not None else ""

    def session_row_text(
        self, workflow: Workflow, marker: str, models: bool, proj_w: int, dur: bool = True
    ) -> str:
        if self.view == "zoom" and self.zoom_model:
            usage = self.model_session_usage(workflow.id, self.zoom_model)
            cost, token_count = float(usage["list_cost"]), int(usage["tokens"])
            cost_text = ("~" if usage["estimated"] else "") + money(cost)
        else:
            cost, token_count = workflow.total_cost, workflow.total_tokens
            cost_text = money(cost)
        _cost, _token, cost_w, token_w = self.session_metric_headings()
        return table_session_row_text(
            SessionRow(
                date=self.session_date_cell(workflow),
                duration=self.session_duration(workflow) if dur else "",
                cost=cost_text,
                tokens=human_tokens(token_count),
                subagents=workflow.subagents,
                model_count=workflow.model_count,
                source_column=self.src_col(workflow),
                machine_column=self.mach_col(workflow),
                project=self.session_project(workflow) if proj_w else "",
                marks=self.session_marks(workflow),
                ignored=self.ignored_session_tag(workflow),
                title=(
                    "[x] "
                    if self.tags_active and self.session_tag_key(workflow) in self.tag_selected
                    else ""
                )
                + self.titled(workflow),
            ),
            marker,
            models,
            proj_w,
            cost_w,
            token_w,
            dur,
        )

    def session_total_text(
        self, sessions: list[Workflow], models: bool, proj_w: int, dur: bool = True
    ) -> str:
        # Sum only quantitative fields. Worked excludes unknown values and stays blank
        # when no backend supplied it.
        worked = [wf.worked_seconds for wf in sessions if wf.worked_seconds is not None]
        if self.view == "zoom" and self.zoom_model:
            usage = self.model_scope_usage(sessions, self.zoom_model)
            total_cost = float(usage["list_cost"])
            total_tokens = int(usage["tokens"])
            cost_text = ("~" if usage["estimated"] else "") + money(total_cost)
        else:
            total_cost = sum(wf.total_cost for wf in sessions)
            total_tokens = sum(wf.total_tokens for wf in sessions)
            cost_text = money(total_cost)
        _cost_head, _token_head, cost_w, token_w = self.session_metric_headings()
        text = f"  {pad('TOTAL', 10)} "
        if dur:
            text += f"{human_duration(sum(worked)) if worked else '':>8} "
        text += (
            f"{cost_text:>{cost_w}} "
            f"{human_tokens(total_tokens):>{token_w}} "
            f"{sum(wf.subagents for wf in sessions):>11} "
        )
        if models:
            text += f"{'':>6}  "
        text += " " * display_width(self.src_col() + self.mach_col())
        if proj_w:
            text += f"{'':<{proj_w}}  "
        return text

    def session_sort_columns(self, proj_w: int, dur: bool = True) -> tuple:
        # Take the two metric labels from the header builder rather than the constant:
        # in a model scope they read "Model list"/"Model tok" and a hard-coded "Cost"
        # is a label no drawn header contains.
        metrics = dict(zip(("cost", "tokens"), self.session_metric_labels()))
        columns = [
            self.session_date_column(),
            *((key, metrics.get(key, label)) for key, label in self.SESSION_SORT_COLUMNS),
        ]
        if dur:
            columns.insert(1, ("duration", "Worked"))  # right after the date cell
        if proj_w:
            columns.insert(-1, ("project", "Project"))  # between Subagents and Title
        return tuple(columns)

    def preview_session_source(self) -> list[Workflow] | None:
        # Preview and picker must widen identically when ignored sessions are visible.
        # None selects the default all_workflows source.
        return self.ranged_workflows if self._showing_ignored_workflows() else None

    def preview_project_source(self) -> list[Workflow] | None:
        # Project preview and picker must widen identically under `i`.
        return self.ranged_workflows if self.show_ignored_projects else None

    def scoped_sessions(self, rows: list[Workflow]) -> list[Workflow]:
        # Aggregate the filtered rows that Enter can actually open.
        return self.filtered_sessions(rows)

    def sessions_box_title(self, sessions: list) -> str:
        title = f"Sessions · {len(sessions)}" if sessions else "Sessions"
        if self.tags_active and self.tag_selected:
            title += f" · {len(self.tag_selected)} selected roots"
        return title

    @staticmethod
    def projects_box_title(projects: list) -> str:
        return f"Projects · {len(projects)}" if projects else "Projects"

    def session_table(self, rows: list[Workflow], width: int) -> list[str]:
        # Put the title in the border so adding the picker cursor cannot shift rows.
        sessions = self.filtered_sessions(rows)
        inner = max(1, width - self.BOX_CHROME)
        models, proj_w, dur = self.session_columns(sessions, inner)
        header = self.session_header_text(models, proj_w, dur)
        title = self.sessions_box_title(sessions)
        if not sessions:
            lines = self._ruled_box(title, header, [self.no_sessions_text()], None, [], width)
        else:
            body = [self.session_row_text(wf, " ", models, proj_w, dur) for wf in sessions]
            total = (
                self.session_total_text(sessions, models, proj_w, dur)
                if len(sessions) > 1
                else None
            )
            lines = self._ruled_box(title, header, body, total, [], width)
            self._note_work_lines(lines, body, sessions)
        # Register against rendered framed text so gutter offsets match paint.
        self._line_sort_headers[self.BOX_HEADER_LINE] = (
            self.session_sort_columns(proj_w, dur),
            "session",
        )
        return lines

    def _note_work_lines(self, lines: list[str], body: list[str], sessions: list) -> None:
        # Text-only tables lose row identity; remember which framed line holds which
        # owned session so the line painter can colour its state keyword.
        self._work_lines = {}
        if not self.app.work_items_active:
            return
        j = 0
        for line in lines:
            if j < len(body) and body[j][:24] in line:
                if self.work_state(sessions[j]) is not None:
                    self._work_lines[line] = sessions[j]
                j += 1

    def unpriced_hint(self) -> str:
        # Do not describe estimated dollars as unbilled.
        if self.show_api_prices:
            return "! estimates — subscription tokens at API list prices"
        return (
            "! $0.00 = subscription tokens — press "
            f"{self._key('main', 'api_prices')} to estimate"
        )

    def line_attr(self, line: str) -> int:
        if isinstance(line, ChangeLine):
            if line.role == "add":
                return curses.color_pair(3)
            if line.role == "delete":
                return curses.color_pair(5)
            if line.role == "hunk":
                return curses.color_pair(6) | curses.A_BOLD
            if line.role in ("heading", "diff-meta"):
                return curses.color_pair(2) | curses.A_BOLD
            if line.role in ("meta", "empty"):
                return curses.color_pair(1)
            if line.role == "warning":
                return curses.color_pair(4) | curses.A_BOLD
            return curses.A_NORMAL
        if isinstance(line, TraceLine):
            if line.role == "error":
                return curses.color_pair(4) | curses.A_BOLD
            if line.role == "tool":
                return curses.color_pair(6) | curses.A_BOLD
            if line.role == "heading":
                return curses.A_BOLD
            if line.role in ("reasoning", "output", "meta"):
                return curses.color_pair(1)
            return curses.A_NORMAL
        # Prefixes carry semantic styling: headings, caveats, and dim explanations.
        if line.startswith("# "):
            return curses.color_pair(2) | curses.A_BOLD
        if line.startswith("! "):
            return curses.color_pair(2)
        if line.startswith("▼ "):
            # Match Context-tab compaction styling.
            return curses.color_pair(2) | curses.A_BOLD
        if line.startswith("❄ ") or line.startswith("⚙ "):
            # Cache repurchases are waste, distinct from informational compactions.
            return curses.color_pair(4) | curses.A_BOLD
        if line.startswith("▸ "):
            # A trace's tool call: it labels the block beneath it, so it reads like the
            # box headers do rather than like the prose it introduces.
            return curses.color_pair(6) | curses.A_BOLD
        if line.startswith("✻ ") or line.startswith("→ "):
            # Reasoning and tool output are secondary to the narration between them:
            # bulk you skim, not the voice you read.
            return curses.color_pair(1)
        if line.startswith("· "):
            return curses.color_pair(1)
        if line.startswith("TOTAL"):
            # Unboxed what-if total.
            return curses.A_BOLD
        # Box styling keys off frame glyphs; an ASCII '+' is a title only when text follows.
        first = line[:1]
        if first == "┌" or (first == "+" and line.strip("+- ") != ""):
            return curses.color_pair(2) | curses.A_BOLD
        if first in ("├", "└", "+"):
            return curses.A_NORMAL
        if first in ("│", "|"):
            content = line[2:].lstrip()
            # Reach past box gutters for timeline event styling.
            if content[:1] in ("▼", "❄", "⚙"):
                return self.line_attr(content)
            # Separate counterfactual rows from recorded-cost rows.
            if content.startswith("★"):
                return curses.color_pair(6) | curses.A_BOLD
            # Match TOTAL as a word so names such as "TOTALizer" stay ordinary rows.
            return curses.A_BOLD if content.startswith("TOTAL ") else curses.A_NORMAL
        return curses.A_NORMAL

    def money_attr(self, cost_text: str) -> int:
        # $0.00/$0 mean zero/unpriced; <$0.01 is real spend and must remain emphasized.
        if cost_text in ("$0.00", "$0"):
            return curses.color_pair(1)
        return curses.color_pair(3) | curses.A_BOLD

    def token_attr(self, token_text: str) -> int:
        if token_text.endswith("B"):
            return curses.color_pair(5) | curses.A_BOLD
        if token_text.endswith("M"):
            return curses.color_pair(2) | curses.A_BOLD
        if token_text.endswith("k"):
            return curses.color_pair(1) | curses.A_BOLD
        return curses.color_pair(1)

    def write_colored_summary_row(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        text: str,
        cost: str,
        token_text: str,
        width: int,
    ) -> None:
        rendered = pad(shorten(text, width), width)
        self.write(stdscr, y, x, rendered, curses.A_NORMAL)
        cost_pos = rendered.find(cost)
        if cost_pos >= 0:
            self.write(
                stdscr, y, x + display_width(rendered[:cost_pos]), cost, self.money_attr(cost)
            )
        token_pos = rendered.find(token_text)
        if token_pos >= 0:
            self.write(
                stdscr,
                y,
                x + display_width(rendered[:token_pos]),
                token_text,
                self.token_attr(token_text),
            )

    # Top border, header, rule, bottom border.
    PICKER_CHROME = COMPONENT_PICKER_CHROME

    def picker_box_width(self, w: int) -> int:
        return picker_box_width(w)

    def draw_picker_frame(
        self,
        stdscr: curses.window,
        cy: int,
        x: int,
        w: int,
        title: str,
        header: str,
        nrows: int,
        sort_columns: tuple = (),
        sort_target: str = "",
    ) -> tuple[int, int, int]:
        frame = picker_frame(cy, x, w, title, header, nrows, self.box_glyphs())
        self.write(
            stdscr,
            frame.top_y,
            frame.frame_x,
            frame.top,
            curses.color_pair(2) | curses.A_BOLD,
        )
        self._paint_box_header(
            stdscr, frame.header_y, frame.frame_x, frame.header, frame.outer_width
        )
        if sort_columns:
            self._register_sort_header(
                frame.header_y,
                frame.content_x,
                header,
                sort_columns,
                sort_target,
                frame.inner_width,
            )
        self.write(stdscr, frame.rule_y, frame.frame_x, frame.rule, curses.A_NORMAL)
        self.write(stdscr, frame.bottom_y, frame.frame_x, frame.bottom, curses.A_NORMAL)
        return frame.body_y, frame.content_x, frame.inner_width

    def paint_picker_row(
        self,
        stdscr: curses.window,
        ry: int,
        x: int,
        cx: int,
        inner: int,
        text: str,
        selected: bool,
        cost: str = "",
        token_text: str = "",
        bars: bool = False,
    ) -> None:
        row = picker_row(ry, x, cx, inner, text, selected, self.box_glyphs())
        self.write(stdscr, row.y, row.left_x, row.left, curses.A_NORMAL)
        self.write(stdscr, row.y, row.right_x, row.right, curses.A_NORMAL)
        if row.selected:
            self.paint_cursor_row(stdscr, row.y, row.content_x, row.content, inner, bars=bars)
        elif cost or token_text:
            self.write_colored_summary_row(
                stdscr, row.y, row.content_x, row.content, cost, token_text, inner
            )
        else:
            self.write_rich(stdscr, row.y, row.content_x, row.content)

    def draw_sessions_picker(self, stdscr: curses.window, y: int, x: int, h: int, w: int) -> None:
        sessions = self.current_sessions()
        cy = y + 3
        if self.tag_filter is not None and sessions:
            cost_label = "API estimate" if self.show_api_prices else "recorded"
            summary = tag_drill_summary(sessions, cost_label, max(1, w - 4))
            for offset, line in enumerate(summary):
                self.write(
                    stdscr, cy + offset, x + 2, clip(line, max(1, w - 4)), curses.color_pair(1)
                )
            cy += len(summary)
            h -= len(summary)
        models, proj_w, dur = self.session_columns(sessions, self.picker_box_width(w))
        header = self.session_header_text(models, proj_w, dur)
        columns = self.session_sort_columns(proj_w, dur)
        if not sessions:
            body_y, cx, inner = self.draw_picker_frame(
                stdscr, cy, x, w, self.sessions_box_title(sessions), header, 1, columns, "session"
            )
            self.paint_picker_row(stdscr, body_y, x, cx, inner, self.no_sessions_text(), False)
            return
        idx, start, count = picker_window(len(sessions), self.workflow_index, h)
        shown = sessions[start : start + count]
        body_y, cx, inner = self.draw_picker_frame(
            stdscr,
            cy,
            x,
            w,
            self.sessions_box_title(sessions),
            header,
            len(shown),
            columns,
            "session",
        )
        self._add_rows_region("session", body_y, x, x + w - 1, start, len(shown))
        for off, wf in enumerate(shown):
            marker = ">" if start + off == idx else " "
            if self.zoom_model:
                usage = self.model_session_usage(wf.id, self.zoom_model)
                cost_text = ("~" if usage["estimated"] else "") + money(float(usage["list_cost"]))
                token_text = human_tokens(int(usage["tokens"]))
            else:
                cost_text = money(wf.total_cost)
                token_text = human_tokens(wf.total_tokens)
            text = self.session_row_text(wf, marker, models, proj_w, dur)
            self.paint_picker_row(
                stdscr,
                body_y + off,
                x,
                cx,
                inner,
                text,
                start + off == idx,
                cost_text,
                token_text,
            )
            if start + off != idx:  # the cursor row keeps its uniform highlight
                row = picker_row(body_y + off, x, cx, inner, text, False, self.box_glyphs())
                self.paint_work_keyword(stdscr, row.y, row.content_x, row.content, wf)
        self._paint_scrollbar(stdscr, body_y, x + w - 3, len(sessions), len(shown), start)

    def draw_projects_picker(self, stdscr: curses.window, y: int, x: int, h: int, w: int) -> None:
        projects = self.zoom_projects()
        cy = y + 3
        inner_w = self.picker_box_width(w)
        header = self.project_header_text(inner_w)
        title = self.projects_box_title(projects)
        if not projects:
            body_y, cx, inner = self.draw_picker_frame(
                stdscr, cy, x, w, title, header, 1, self.PROJECT_SORT_COLUMNS, "project"
            )
            self.paint_picker_row(stdscr, body_y, x, cx, inner, "No projects.", False)
            return
        idx, start, count = picker_window(len(projects), self.project_index, h)
        shown = projects[start : start + count]
        body_y, cx, inner = self.draw_picker_frame(
            stdscr, cy, x, w, title, header, len(shown), self.PROJECT_SORT_COLUMNS, "project"
        )
        self._add_rows_region("zoomproject", body_y, x, x + w - 1, start, len(shown))
        for off, project in enumerate(shown):
            marker = ">" if start + off == idx else " "
            self.paint_picker_row(
                stdscr,
                body_y + off,
                x,
                cx,
                inner,
                self.project_row_text(project, marker, inner_w),
                start + off == idx,
                money(project.cost),
                human_tokens(project.tokens),
            )
        self._paint_scrollbar(stdscr, body_y, x + w - 3, len(projects), len(shown), start)

    def draw_sources_picker(self, stdscr: curses.window, y: int, x: int, h: int, w: int) -> None:
        self._draw_dimension_picker(
            stdscr, y, x, h, w, self.zoom_source_rows(), self.source_index, "Harness", "zoomsource"
        )

    def draw_machines_picker(self, stdscr: curses.window, y: int, x: int, h: int, w: int) -> None:
        self._draw_dimension_picker(
            stdscr,
            y,
            x,
            h,
            w,
            self.zoom_machine_rows(),
            self.machine_pick_index,
            "Machine",
            "zoommachine",
        )

    def _draw_dimension_picker(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        h: int,
        w: int,
        rows: list,
        sel_index: int,
        col: str,
        region_kind: str,
    ) -> None:
        cy = y + 3
        inner_w = self.picker_box_width(w)
        title = f"Spend by {col.lower()}"
        if not rows:
            nw, bw = self._group_widths([], col, inner_w)
            body_y, cx, inner = self.draw_picker_frame(
                stdscr, cy, x, w, title, self._group_header(col, nw, bw), 1
            )
            self.paint_picker_row(stdscr, body_y, x, cx, inner, "No sessions in this scope.", False)
            return
        total = sum(float(it["cost"]) for _, it in rows)
        peak = max((float(it["cost"]) for _, it in rows), default=0.0) or 1.0
        namew, barw = self._group_widths(rows, col, inner_w)
        token_columns = group_token_columns(rows)
        header = self._group_header(col, namew, barw, token_columns=token_columns)
        if region_kind == "zoomsource":
            headings = self._source_sort_headings(token_columns)
            token_columns = tuple((key, headings[key]) for key, _ in token_columns)
            namew, barw = table_group_widths(rows, col, inner_w, token_columns=token_columns)
            header = table_group_header(col, namew, barw, headings, token_columns)
        idx, start, count = picker_window(len(rows), sel_index, h)
        shown = rows[start : start + count]
        body_y, cx, inner = self.draw_picker_frame(stdscr, cy, x, w, title, header, len(shown))
        if region_kind == "zoomsource":
            self._register_sort_header(
                body_y - 2,
                cx,
                header,
                self.SOURCE_SORT_COLUMNS + group_token_columns(rows),
                "source",
                inner,
            )
        self._add_rows_region(region_kind, body_y, x, x + w - 1, start, len(shown))
        for off, (source, it) in enumerate(shown):
            marker = ">" if start + off == idx else " "
            cost = money(float(it["cost"]))
            tok = human_tokens(int(it["tokens"]))
            self.paint_picker_row(
                stdscr,
                body_y + off,
                x,
                cx,
                inner,
                self._group_row(
                    source, it, marker, namew, barw, peak, total, token_columns=token_columns
                ),
                start + off == idx,
                cost,
                tok,
                bars=True,
            )
        self._paint_scrollbar(stdscr, body_y, x + w - 3, len(rows), len(shown), start)
        if not self.show_api_prices and any(
            float(it["cost"]) == 0 and int(it["tokens"]) for _, it in rows
        ):
            caption = (
                f"· {self._key('main', 'api_prices')} prices subscription/credit "
                "usage at API list rates"
            )
            note_y = body_y + len(shown) + 2  # clear of the box's bottom border
            if note_y < y + h - 1:
                self.write(stdscr, note_y, x + 2, shorten(caption, w - 4), curses.color_pair(1))

    def draw_tabs(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        width: int,
        tabs: tuple[str, ...],
        active_index: int,
        kind: str = "tab",
        center: bool = False,
        rule: bool = False,
        disabled: set[int] | None = None,
    ) -> None:
        # Brackets preserve active-tab state in monochrome or pair-starved terminals.
        # `rule` is the browse-mode bar's shape -- chips centered in a horizontal rule,
        # which fills the row instead of leaving it to a key hint. It implies centering
        # and the tighter one-cell gap, so the chips read as one band.
        layout = tab_strip_layout(
            tabs,
            active_index,
            width,
            center=center,
            rule=rule,
            disabled=disabled or (),
        )
        if not layout.spans and not layout.rules:
            return
        attrs = {
            "separator": curses.A_NORMAL,
            "disabled": curses.color_pair(4) | curses.A_DIM,
            "active": curses.color_pair(7) | curses.A_BOLD,
            "inactive": curses.color_pair(self._TAB_PAIR),
        }
        for rule_x, length in layout.rules:
            self.hline(stdscr, y, x + rule_x, length)
        for span in layout.spans:
            self.write(stdscr, y, x + span.x, span.text, attrs[span.style])
        for hit in layout.hits:
            self.regions.append((kind, y, x + hit.x0, x + hit.x1, hit.index))

    @staticmethod
    def panel_title(number: int, title: str, active: bool = False) -> str:
        return f"[{number}] {title}" + (" ▸" if active else "")

    def draw_year_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        self.box(stdscr, y, x, h, w, self.panel_title(1, "Years", active), active=active)
        rows = self.years
        if not rows:
            self.write(stdscr, y + 2, x + 2, "No years in range.", curses.color_pair(1))
            return

        # Exclude the synthetic sum from the bar scale.
        peak = max((self.period_bar_value(yr) for yr in rows if yr.year != ALL_YEARS), default=0.0)
        bar_cells, text_w = self.bar_lane(w)
        visible = h - 3
        start = max(0, min(self.year_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region(
            "year", y + 2, x, x + w - 1, start, len(rows[start : start + visible])
        )
        for row_y, year in enumerate(rows[start : start + visible], y + 2):
            selected = start + row_y - (y + 2) == self.year_index
            marker = ">" if selected else " "
            cost = money_whole(year.cost)
            tok = human_tokens(year.tokens)
            text = self.year_row_text(year, marker)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(stdscr, row_y, x + 1, text, cost, tok, text_w)
            if bar_cells:
                self.write(
                    stdscr,
                    row_y,
                    x + w - 1 - bar_cells,
                    cost_bar(self.period_bar_value(year), peak, bar_cells),
                    curses.color_pair(1),
                )

    def draw_month_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        self.box(stdscr, y, x, h, w, self.panel_title(2, "Months", active), active=active)
        rows = self.months
        if not rows:
            self.write(stdscr, y + 2, x + 2, "No months in range.", curses.color_pair(1))
            return

        peak = max((self.period_bar_value(m) for m in rows), default=0.0)
        bar_cells, text_w = self.bar_lane(w)
        visible = h - 3
        start = max(0, min(self.month_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region(
            "month", y + 2, x, x + w - 1, start, len(rows[start : start + visible])
        )
        for row_y, month in enumerate(rows[start : start + visible], y + 2):
            selected = start + row_y - (y + 2) == self.month_index
            marker = ">" if selected else " "
            cost = money_whole(month.cost)
            tok = human_tokens(month.tokens)
            text = self.month_row_text(month, marker)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(stdscr, row_y, x + 1, text, cost, tok, text_w)
            if bar_cells:
                self.write(
                    stdscr,
                    row_y,
                    x + w - 1 - bar_cells,
                    cost_bar(self.period_bar_value(month), peak, bar_cells),
                    curses.color_pair(1),
                )

    def draw_project_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        self.box(stdscr, y, x, h, w, self.panel_title(1, "Projects", active), active=active)
        rows = self.projects
        if not rows:
            self.write(stdscr, y + 2, x + 2, "No projects in range.", curses.color_pair(1))
            return

        # Reuse header styling without nesting another frame inside the sidebar panel.
        header = self.project_header_text(w - 2)
        self._paint_box_header(stdscr, y + 1, x + 1, header, w - 2)
        self._register_sort_header(
            y + 1, x + 1, header, self.PROJECT_SORT_COLUMNS, "project", w - 2
        )

        visible = h - 4
        start = max(0, min(self.project_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region(
            "project", y + 3, x, x + w - 1, start, len(rows[start : start + visible])
        )
        for row_y, project in enumerate(rows[start : start + visible], y + 3):
            selected = start + row_y - (y + 3) == self.project_index
            marker = ">" if selected else " "
            cost = money_whole(project.cost)
            tok = human_tokens(project.tokens)
            text = self.project_row_text(project, marker, w - 2)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(stdscr, row_y, x + 1, text, cost, tok, w - 2)

    def draw_project_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        project = self.selected_project_summary
        title = (
            "Project"
            if project is None
            else f"Project {short_path(project.directory, max(10, w - 14))}"
        )
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if project is None:
            self.write(stdscr, y + 2, x + 2, "No project selected.", curses.color_pair(1))
            return

        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)

        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Harnesses" and self.view == "zoom":
            self.draw_sources_picker(stdscr, y, x, h, w)
            return
        if current == "Machines" and self.view == "zoom":
            self.draw_machines_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.project_overview(project, w - 4)
        elif current == "Harnesses":
            lines = self.project_sources(project, w - 4)
        elif current == "Machines":
            lines = self.project_machines(project, w - 4)
        elif current == "Models":
            lines = self.project_models(project, w - 4)
        else:
            lines = self.project_workflows(project, w - 4)

        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def draw_machine_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        self.box(stdscr, y, x, h, w, self.panel_title(1, "Machines", active), active=active)
        rows = self.machines
        if not rows:
            self.write(stdscr, y + 2, x + 2, "No machines in range.", curses.color_pair(1))
            return
        header = self.machine_header_text(w - 2)
        self._paint_box_header(stdscr, y + 1, x + 1, header, w - 2)
        visible = h - 4
        start = max(0, min(self.machine_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region(
            "machine", y + 3, x, x + w - 1, start, len(rows[start : start + visible])
        )
        for row_y, machine in enumerate(rows[start : start + visible], y + 3):
            selected = start + row_y - (y + 3) == self.machine_index
            text = self.machine_row_text(machine, ">" if selected else " ", w - 2)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(
                    stdscr,
                    row_y,
                    x + 1,
                    text,
                    money_whole(machine.cost),
                    human_tokens(machine.tokens),
                    w - 2,
                )

    def draw_harness_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        self.box(stdscr, y, x, h, w, self.panel_title(1, "Harnesses", active), active=active)
        rows = self.harnesses
        header = self.harness_header_text(w - 2)
        self._paint_box_header(stdscr, y + 1, x + 1, header, w - 2)
        self._register_sort_header(
            y + 1, x + 1, header, self.HARNESS_SORT_COLUMNS, "harness", w - 2
        )
        visible = h - 4
        start = max(0, min(self.harness_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region(
            "harness", y + 3, x, x + w - 1, start, len(rows[start : start + visible])
        )
        for row_y, harness in enumerate(rows[start : start + visible], y + 3):
            selected = start + row_y - (y + 3) == self.harness_index
            text = self.harness_row_text(harness, ">" if selected else " ", w - 2)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, w - 2), w - 2),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(
                    stdscr,
                    row_y,
                    x + 1,
                    text,
                    money_whole(harness.cost),
                    human_tokens(harness.tokens),
                    w - 2,
                )

    def draw_harness_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        harness = self.selected_harness_summary
        title = (
            "Harness"
            if harness is None
            else "All harnesses"
            if harness.aggregate
            else f"Harness {shorten(harness.name, max(8, w - 12))}"
        )
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if harness is None:
            self.write(stdscr, y + 2, x + 2, "No harness selected.", curses.color_pair(1))
            return
        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)
        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Projects" and self.view == "zoom":
            self.draw_projects_picker(stdscr, y, x, h, w)
            return
        if current == "Machines" and self.view == "zoom":
            self.draw_machines_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.harness_overview(harness, w - 4)
        elif current == "Models":
            lines = self.harness_models(harness, w - 4)
        elif current == "Projects":
            lines = self.harness_projects(harness, w - 4)
        elif current == "Machines":
            lines = self.harness_machines(harness, w - 4)
        else:
            lines = self.harness_workflows(harness, w - 4)
        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def harness_overview(self, harness: HarnessSummary, width: int) -> list[str]:
        workflows = self.harness_scope(harness, include_ignored=self.show_ignored_projects)
        if harness.aggregate:
            lines = self._stat_card(
                "# Harnesses",
                [
                    f"Harnesses:     {max(0, len(self.harnesses) - 1)}",
                    f"Cost:          {money(harness.cost)}",
                    f"Tokens:        {tokens(harness.tokens)}",
                    f"Sessions:      {harness.workflows}",
                    f"Subagents:     {harness.subagents}",
                    f"Last active:   {harness.last_active[:16]}",
                ],
                width,
            )
            lines += ["", *self.source_table(workflows, width)]
        else:
            share_total = (
                sum(w.total_cost for w in self.ranged_workflows)
                if self.show_ignored_projects
                else self.range_cost_total()
            )
            lines = self._stat_card(
                "# Harness",
                [
                    f"Harness:       {harness.name}",
                    f"Cost:          {money(harness.cost)}",
                    f"Share:         {pct(harness.cost, share_total)}",
                    f"Tokens:        {tokens(harness.tokens)}",
                    f"Sessions:      {harness.workflows}",
                    f"Subagents:     {harness.subagents}",
                    f"Last active:   {harness.last_active[:16]}",
                ],
                width,
                [self.unpriced_hint()] if harness.unpriced_tokens else [],
            )
        if not getattr(self.store, "combined", False):
            key = self._key("main", "harness")
            lines += [
                "",
                *textwrap.wrap(
                    f"Only this harness is loaded. Use {key} to combine detected tools when available.",
                    max(12, width),
                ),
            ]
        lines += ["", *self._token_economics_box(workflows, width)]
        if self.projects_for_workflows(workflows):
            lines += ["", *self._top_projects_box(workflows, harness.cost, width)]
        lines += [
            "",
            *self._model_table(
                self._agg_rows(self.aggregate_models(workflows)), "# Top Models", width
            ),
        ]
        return lines

    def harness_models(self, harness: HarnessSummary, width: int) -> list[str]:
        rows = self.compose_zoom_drills(
            self.harness_scope(harness, include_ignored=self.show_ignored_projects)
        )
        return self._models_tab(self.aggregate_models(rows), "# Harness Model Spend", width)

    def harness_projects(self, harness: HarnessSummary, width: int) -> list[str]:
        rows = self.harness_scope(harness, include_ignored=self.show_ignored_projects)
        return self.project_table(
            self.projects_for_workflows(rows, include_ignored=self.show_ignored_projects), width
        )

    def harness_machines(self, harness: HarnessSummary, width: int) -> list[str]:
        return self.machine_table(
            self.scoped_sessions(
                self.harness_scope(harness, include_ignored=self.show_ignored_projects)
            ),
            width,
        )

    def harness_workflows(self, harness: HarnessSummary, width: int) -> list[str]:
        return self.session_table(
            self.harness_scope(harness, include_ignored=self.show_ignored_projects), width
        )

    def draw_machine_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        machine = self.selected_machine_summary
        title = (
            "Machine"
            if machine is None
            else "All machines"
            if machine.fleet
            else f"Machine {shorten(machine.name, max(8, w - 12))}"
        )
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if machine is None:
            self.write(stdscr, y + 2, x + 2, "No machine selected.", curses.color_pair(1))
            return

        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)

        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Harnesses" and self.view == "zoom":
            self.draw_sources_picker(stdscr, y, x, h, w)
            return
        if current == "Projects" and self.view == "zoom":
            self.draw_projects_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.machine_overview(machine, w - 4)
        elif current == "Harnesses":
            lines = self.machine_sources(machine, w - 4)
        elif current == "Models":
            lines = self.machine_models(machine, w - 4)
        elif current == "Projects":
            lines = self.machine_projects(machine, w - 4)
        else:
            lines = self.machine_workflows(machine, w - 4)

        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def machine_overview(self, machine: MachineSummary, width: int) -> list[str]:
        workflows = self.machine_scope(machine)
        if machine.fleet:
            return self._fleet_overview(machine, workflows, width)
        rows = [
            f"Machine:      {machine.name}",
            f"Status:       {'● live — full drill-in' if machine.live else '○ pulled summary'}",
        ]
        if not machine.live:
            when = iso_to_local(machine.exported_at)
            age = relative_age(machine.exported_at)
            if when:
                rows.append(f"Pulled:       {when}" + (f"  ({age})" if age else ""))
            if machine.opentab_version:
                rows.append(f"opentab:      {machine.opentab_version}")
        rows += [
            f"Cost:         {money(machine.cost)}",
            f"Share:        {pct(machine.cost, self.range_cost_total())}",
            f"Tokens:       {tokens(machine.tokens)}",
            f"Sessions:     {machine.workflows}",
            f"Subagents:    {machine.subagents}",
            f"Last active:  {machine.last_active[:16]}",
        ]
        lines = self._stat_card("# Machine", rows, width)
        if not machine.live:
            lines += [
                "",
                "Summary only — Turns/Tools/Context aren't exported. "
                f"Press {self._key('main', 'refresh_machines')} to re-pull.",
            ]
        elif not self.machines_present:
            # Detail lines clip rather than wrap, so keep this discovery hint short.
            lines += ["", "Only this machine. `opentab machines pull HOST` adds another."]
        if machine.live:
            # Pulled summaries contain no per-model rows to decompose.
            lines.append("")
            lines.extend(self._token_economics_box(workflows, width))
        if self.projects_for_workflows(workflows):
            lines.append("")
            lines.extend(self._top_projects_box(workflows, machine.cost, width))
        lines.append("")
        agg = self.aggregate_models(workflows)
        lines.extend(self._model_table(self._agg_rows(agg), "# Top Models", width))
        return lines

    def _fleet_overview(
        self, machine: MachineSummary, workflows: list[Workflow], width: int
    ) -> list[str]:
        # The synthetic fleet row has no per-box status; decompose it by machine instead.
        lines = self._stat_card(
            "# Fleet",
            [
                f"Machines:     {sum(1 for m in self.machines if not m.fleet)}",
                f"Cost:         {money(machine.cost)}",
                f"Tokens:       {tokens(machine.tokens)}",
                f"Sessions:     {machine.workflows}",
                f"Subagents:    {machine.subagents}",
                f"Last active:  {machine.last_active[:16]}",
            ],
            width,
        )
        lines.append("")
        lines.extend(self.machine_table(workflows, width))
        # Decompose the priceable fleet subset even when pulled boxes lack model rows.
        lines.append("")
        lines.extend(self._token_economics_box(workflows, width))
        if self.projects_for_workflows(workflows):
            lines.append("")
            lines.extend(self._top_projects_box(workflows, machine.cost, width))
        lines.append("")
        agg = self.aggregate_models(workflows)
        lines.extend(self._model_table(self._agg_rows(agg), "# Top Models", width))
        return lines

    def machine_models(self, machine: MachineSummary, width: int) -> list[str]:
        agg = self.aggregate_models(self.compose_zoom_drills(self.machine_scope(machine)))
        title = "# Fleet Model Spend" if machine.fleet else "# Machine Model Spend"
        return self._models_tab(agg, title, width)

    def machine_sources(self, machine: MachineSummary, width: int) -> list[str]:
        return self.source_table(self.scoped_sessions(self.machine_scope(machine)), width)

    def machine_projects(self, machine: MachineSummary, width: int) -> list[str]:
        return self.project_table(self.projects_for_workflows(self.machine_scope(machine)), width)

    def machine_workflows(self, machine: MachineSummary, width: int) -> list[str]:
        return self.session_table(self.machine_scope(machine), width)

    def draw_year_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        year = self.selected_year_summary
        title = (
            "Year"
            if year is None
            else f"Range · {self.range_label()}"
            if year.year == ALL_YEARS
            else f"Year {year.year}"
        )
        if year is not None and year.year != ALL_YEARS and self.range_input_value() != "all":
            title += f" · {self.range_label()}"
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if year is None:
            self.write(stdscr, y + 2, x + 2, "No year selected.", curses.color_pair(1))
            return

        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)

        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Projects" and self.view == "zoom":
            self.draw_projects_picker(stdscr, y, x, h, w)
            return
        if current == "Harnesses" and self.view == "zoom":
            self.draw_sources_picker(stdscr, y, x, h, w)
            return
        if current == "Machines" and self.view == "zoom":
            self.draw_machines_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.year_overview(year, w - 4)
        elif current == "Harnesses":
            lines = self.year_sources(year, w - 4)
        elif current == "Machines":
            lines = self.year_machines(year, w - 4)
        elif current == "Models":
            lines = self.year_models(year, w - 4)
        elif current == "Projects":
            lines = self.year_projects(year, w - 4)
        else:
            lines = self.year_workflows(year, w - 4)

        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def draw_month_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        month = self.selected_month_summary
        title = "Month" if month is None else f"Month {month.month}"
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if month is None:
            self.write(stdscr, y + 2, x + 2, "No month selected.", curses.color_pair(1))
            return

        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)

        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Projects" and self.view == "zoom":
            self.draw_projects_picker(stdscr, y, x, h, w)
            return
        if current == "Harnesses" and self.view == "zoom":
            self.draw_sources_picker(stdscr, y, x, h, w)
            return
        if current == "Machines" and self.view == "zoom":
            self.draw_machines_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.month_overview(month, w - 4)
        elif current == "Harnesses":
            lines = self.month_sources(month, w - 4)
        elif current == "Machines":
            lines = self.month_machines(month, w - 4)
        elif current == "Models":
            lines = self.month_models(month, w - 4)
        elif current == "Projects":
            lines = self.month_projects(month, w - 4)
        else:
            lines = self.month_workflows(month, w - 4)

        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def draw_day_list(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        month = self.focused_month
        self.box(
            stdscr,
            y,
            x,
            h,
            w,
            self.panel_title(3, f"Days · {month}" if month else "Days", active),
            active=active,
        )
        rows = self.panel_days
        if not rows:
            self.write(stdscr, y + 2, x + 2, "No days in month.", curses.color_pair(1))
            return

        peak = max((self.period_bar_value(d) for d in rows), default=0.0)
        bar_cells, text_w = self.bar_lane(w)
        visible = h - 3
        start = max(0, min(self.day_index - visible // 2, max(0, len(rows) - visible)))
        self._add_rows_region("day", y + 2, x, x + w - 1, start, len(rows[start : start + visible]))
        for row_y, day in enumerate(rows[start : start + visible], y + 2):
            selected = start + row_y - (y + 2) == self.day_index
            marker = ">" if selected else " "
            cost = money_whole(day.cost)
            tok = human_tokens(day.tokens)
            text = self.day_row_text(day, marker)
            if selected and active:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.A_REVERSE | curses.A_BOLD,
                )
            elif selected:
                self.write(
                    stdscr,
                    row_y,
                    x + 1,
                    pad(shorten(text, text_w), text_w),
                    curses.color_pair(1) | curses.A_BOLD,
                )
            else:
                self.write_colored_summary_row(stdscr, row_y, x + 1, text, cost, tok, text_w)
            if bar_cells:
                self.write(
                    stdscr,
                    row_y,
                    x + w - 1 - bar_cells,
                    cost_bar(self.period_bar_value(day), peak, bar_cells),
                    curses.color_pair(1),
                )

    def draw_day_detail(
        self, stdscr: curses.window, y: int, x: int, h: int, w: int, active: bool = True
    ) -> None:
        day = self.selected_day_summary
        title = "Day" if day is None else f"Day {day.day}"
        self.box(stdscr, y, x, h, w, self.panel_title(0, title), active=active)
        if day is None:
            self.write(stdscr, y + 2, x + 2, "No day selected.", curses.color_pair(1))
            return

        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, self.current_tabs(), self.tab, rule=True)

        current = self.current_tabs()[self.tab % len(self.current_tabs())]
        if current == "Sessions" and self.view == "zoom":
            self.draw_sessions_picker(stdscr, y, x, h, w)
            return
        if current == "Projects" and self.view == "zoom":
            self.draw_projects_picker(stdscr, y, x, h, w)
            return
        if current == "Harnesses" and self.view == "zoom":
            self.draw_sources_picker(stdscr, y, x, h, w)
            return
        if current == "Machines" and self.view == "zoom":
            self.draw_machines_picker(stdscr, y, x, h, w)
            return
        if current == "Economics":
            lines = self.model_scope_overview(w - 4)
        elif current == "Overview":
            lines = self.day_overview(day, w - 4)
        elif current == "Models":
            lines = self.day_models(day, w - 4)
        elif current == "Harnesses":
            lines = self.day_sources(day, w - 4)
        elif current == "Machines":
            lines = self.day_machines(day, w - 4)
        elif current == "Projects":
            lines = self.day_projects(day, w - 4)
        else:
            lines = self.day_workflows(day, w - 4)

        self._paint_detail_lines(stdscr, y, x, h, w, lines, active)

    def detail_changes(self, workflow: Workflow, width: int = 80) -> list[str]:
        self.app.settle_changes()
        scope = self.app._change_scope()
        if scope is None:
            self._change_row_at = {}
            self._change_cursor_line = None
            return [ChangeLine("Change metadata is unavailable for this session.", "empty")]
        self.app._changes_scope = scope
        data = self.app.changes_data()
        if data is None:
            self._change_row_at = {}
            self._change_cursor_line = None
            if self.app.changes_error():
                return [
                    ChangeLine("Could not read session change metadata.", "warning"),
                    ChangeLine(safe_text(self.app.changes_error()), "meta"),
                    ChangeLine("Leave and reopen Changes, or reload, to retry.", "meta"),
                ]
            self.app.load_changes()
            return [ChangeLine("Loading changes - reading retained metadata...", "heading")]
        if not self.app._change_drill:
            layout = files_layout(data, self.app._change_file_cursor, width, self.box_glyphs())
            self._change_row_at = layout.row_map
            self._change_cursor_line = layout.cursor_line
            return layout.lines

        self._change_row_at = {}
        self._change_cursor_line = None
        file = self.app.selected_change_file()
        edit = self.app.selected_change_edit()
        if file is None or edit is None:
            return [ChangeLine("No retained edit occurrence is selected.", "empty")]
        key = edit.get("key")
        if not isinstance(key, str) or not key:
            return diff_layout(file, self.app._change_edit_cursor, None, width)
        if not edit.get("available"):
            return diff_layout(file, self.app._change_edit_cursor, None, width)
        if not self.app.change_diff_ready():
            if self.app.change_diff_error():
                lines = diff_layout(file, self.app._change_edit_cursor, None, width)
                lines.extend(
                    [
                        "",
                        ChangeLine(safe_text(self.app.change_diff_error()), "warning"),
                        ChangeLine("Leave and reopen this file, or reload, to retry.", "meta"),
                    ]
                )
                return lines
            self.app._change_diff_loading = (scope, key)
            self.app.load_change_diff()
            return [
                ChangeLine(safe_text(file.get("file") or "(unknown file)"), "heading"),
                ChangeLine("Loading selected recorded patch...", "heading"),
            ]
        diff = self.app.change_diff()
        cache_key = (
            scope,
            key,
            id(diff),
            width,
            self.app.change_side_by_side,
            unicode_screen(),
        )
        if self._change_layout_cache is None or self._change_layout_cache[0] != cache_key:
            self._change_layout_cache = (
                cache_key,
                diff_layout(
                    file,
                    self.app._change_edit_cursor,
                    diff,
                    width,
                    side_by_side=self.app.change_side_by_side,
                    glyphs=self.box_glyphs(),
                ),
            )
        anchor = self.app._change_scroll_anchor
        if anchor is not None:
            candidates = [
                (abs(line.anchor - anchor), i)
                for i, line in enumerate(self._change_layout_cache[1])
                if getattr(line, "anchor", None) is not None
            ]
            if candidates:
                self.app.scroll = min(candidates)[1]
            self.app._change_scroll_anchor = None
        return self._change_layout_cache[1]

    def draw_detail(self, stdscr: curses.window, y: int, x: int, h: int, w: int) -> None:
        workflow = self.current_session()
        title = (
            "Detail"
            if workflow is None
            else shorten(self.session_marks(workflow) + self.titled(workflow), max(10, w - 12))
        )
        reading = self.app._on_turns_tab() and self.app.active_trace_drill is not None
        if reading:
            self.draw_frame(stdscr, y, x, h, w, curses.color_pair(1))
            self.write(stdscr, y, x + 2, f" {title} ", curses.color_pair(1))
        else:
            self.box(stdscr, y, x, h, w, title, active=True)
        if workflow is None:
            self.write(stdscr, y + 2, x + 2, "No session selected.", curses.color_pair(1))
            return
        if not self.app.session_data_ready(workflow.id):
            # Lazy extras may parse an entire backend. Paint first, then let run() prefetch;
            # even current_tabs() is skipped because supports_* may trigger that parse.
            self.app._session_loading = workflow.id
            src = getattr(workflow, "source", "") or self.store.source_name
            self.write(
                stdscr,
                y + 2,
                x + 2,
                f"Loading session — reading {src} records…",
                curses.color_pair(6) | curses.A_BOLD,
            )
            return

        tabs = self.current_tabs()
        self.draw_tabs(stdscr, y + 1, x + 1, w - 2, tabs, self.tab, rule=True)

        current = tabs[self.tab % len(tabs)]
        visible = h - 4
        if (
            self.app._on_turns_tab()
            and self.app.active_trace_drill is not None
            and not self.app.trace_data_ready(workflow.id)
            and not self.app.trace_expanded
            and self.app.session_supports_trace(workflow.id)
            and not self.app.remote_trace_reader(workflow.id)
        ):
            self.app._trace_loading = (workflow.id, "")
        if current == "Subagents":
            lines = self.detail_subagents(workflow, w - 4)
        elif self.app._on_turns_tab():
            lines = self.detail_turns(workflow, w - 4)
        elif current == "Tools":
            # Budget the treemap's largest chrome form so the first exact row stays visible.
            lines = self.detail_tools(workflow, w - 4, max(0, visible - 12))
        elif current == "Changes":
            lines = self.detail_changes(workflow, w - 4)
        elif current == "Context":
            lines = self.detail_context(workflow, w - 4)
        else:
            lines = self.detail_overview(workflow, w - 4)

        turns = self.app._on_turns_tab()
        tracing = turns and self.app.active_trace_drill is not None
        body_start = 0
        body_y = y + 3
        if tracing and lines:
            # The turn's identity stays above the scrolling transcript, below the tabs.
            self.write(stdscr, y + 2, x + 2, shorten(lines[0], w - 4), curses.A_BOLD)
            body_start = 2
            visible = max(0, visible - 1)
            body_y += 1
            target = self.trace_call_target()
            calls = self._trace_calls
            if target is not None:
                number = list(calls).index(target) + 1
                label = f"▸ Call {number}/{len(calls)} · {calls[target][0]}"
            elif self.app._trace_loading is not None:
                label = "Tool calls loading…"
            else:
                label = "No tool call selected"
            if not self.app.trace_expanded and len(calls):
                label += " · preview"
            self.write(
                stdscr, y + 3, x + 2, shorten(label, w - 4), curses.color_pair(6) | curses.A_BOLD
            )
            if self.app._trace_call_follow and target is not None:
                self.app.scroll = calls[target][1]
                self.app._trace_call_follow = False

        if turns and self.app._turn_follow:
            # Follow is one-shot and must run before the scroll clamp.
            self._scroll_turn_cursor_into_view(visible)
            self.app._turn_follow = False
        if current == "Tools" and self.app._tool_follow:
            self._scroll_line_into_view(self._tool_cursor_line, visible)
            self.app._tool_follow = False
        if current == "Changes" and not self.app._change_drill and self.app._change_follow:
            self._scroll_line_into_view(self._change_cursor_line, visible)
            self.app._change_follow = False
        if current == "Subagents" and not turns and self.app._subagent_follow:
            self._scroll_line_into_view(self._subagent_cursor_line, visible)
            self.app._subagent_follow = False
        loading_content = (
            (tracing and self.app._trace_loading is not None)
            or (
                current == "Subagents"
                and not turns
                and self.app._subagent_prompt_loading is not None
            )
            or (
                current == "Changes"
                and (
                    self.app._changes_loading is not None
                    or self.app._change_diff_loading is not None
                )
            )
        )
        # A temporary prompt placeholder must not clamp the restored detail scroll.
        if not loading_content:
            self.app.scroll = max(
                0, min(self.app.scroll, max(0, len(lines) - body_start - visible))
            )
        paint_scroll = 0 if loading_content else self.scroll
        drawn = lines[body_start + paint_scroll : body_start + paint_scroll + visible]
        target = self.trace_call_target() if tracing else None
        for offset, line in enumerate(drawn):
            attr = self.line_attr(line)
            if (
                (turns and self.scroll + offset == self._turn_cursor_line)
                or (
                    current == "Subagents"
                    and not turns
                    and self.scroll + offset == self._subagent_cursor_line
                )
                or (current == "Tools" and self.scroll + offset == self._tool_cursor_line)
                or (
                    current == "Changes"
                    and not self.app._change_drill
                    and self.scroll + offset == self._change_cursor_line
                )
            ):
                # Select by line index, not a display glyph. paint_cursor_row preserves
                # gutters and prevents rich number colors from shredding the highlight.
                self.paint_cursor_row(stdscr, body_y + offset, x + 2, line, w - 4)
                continue
            if not tracing and (
                line in self._box_headers or self.scroll + offset in self._line_sort_headers
            ):
                self._paint_box_header(stdscr, body_y + offset, x + 2, line, w - 4)
                self._register_line_sort_header(
                    body_y + offset, x + 2, self.scroll + offset, line, w - 4
                )
                continue
            if current == "Context":
                # Resolve plain heat levels to curses pairs only at paint time.
                lvl = self._ctx_line_heat.get(self.scroll + offset)
                if lvl == self._CTX_MARK:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif lvl is not None:
                    attr = curses.color_pair(PRICE_HEAT_BASE_PAIR + lvl) | curses.A_BOLD
            if tracing:
                if isinstance(line, TraceLine) and line.event is not None:
                    if line.role in ("tool", "error"):
                        if line.event == target:
                            attr |= curses.A_REVERSE | curses.A_BOLD
                        line = ("▸" if line.event == target else "·") + line[1:]
                    elif (
                        line.role == "meta"
                        and line.event != target
                        and line.startswith("│  Output ·")
                    ):
                        line = " · ".join(line.split(" · ")[:2])
                # $1 in a shell script is not money, and 1.0M in output is not a token count.
                self.write(stdscr, body_y + offset, x + 2, shorten(line, w - 4), attr)
                event = getattr(drawn[offset], "event", None)
                if event is not None and event == target and line.startswith(("│", "╰")):
                    self.write(
                        stdscr,
                        body_y + offset,
                        x + 2,
                        line[0],
                        curses.color_pair(6) | curses.A_BOLD,
                    )
                # Trace prose deliberately bypasses write_rich, but numeric token bands
                # still need their semantic colors overpainted explicitly.
                self._paint_token_runs(stdscr, body_y + offset, x + 2, line, w - 4)
                if event is not None:
                    kind = (
                        "trace-output"
                        if drawn[offset].role == "meta" and line.startswith("│  Output ·")
                        else "trace-call"
                    )
                    self._add_rows_region(kind, body_y + offset, x + 2, x + w - 3, event, 1)
                continue
            if isinstance(line, ChangeLine):
                # Source paths and patches are inert text: no money/token/heading parser.
                self.paint_change_line(stdscr, body_y + offset, x + 2, line, w - 4)
                continue
            self.write_rich(stdscr, body_y + offset, x + 2, shorten(line, w - 4), attr)
            self._paint_token_runs(stdscr, body_y + offset, x + 2, line, w - 4)
            if current == "Tools":
                self._paint_tool_tree_runs(
                    stdscr, body_y + offset, x + 2, self.scroll + offset, line, w - 4
                )
            self._register_line_sort_header(
                body_y + offset, x + 2, self.scroll + offset, line, w - 4
            )
        if turns and not tracing:
            self._add_rows_region("turnline", body_y, x + 2, x + w - 3, self.scroll, len(drawn))
        if current == "Subagents" and not turns:
            self._add_rows_region("subagentline", y + 3, x + 2, x + w - 3, self.scroll, len(drawn))
        if current == "Tools":
            kind = "toolcallline" if self.app.active_tool_drill is not None else "toolline"
            self._add_rows_region(kind, y + 3, x + 2, x + w - 3, self.scroll, len(drawn))
        if current == "Changes" and not self.app._change_drill:
            self._add_rows_region("changeline", y + 3, x + 2, x + w - 3, self.scroll, len(drawn))
        if not loading_content:
            self._paint_scrollbar(
                stdscr, body_y, x + w - 1, len(lines) - body_start, visible, self.scroll
            )

    def _scroll_turn_cursor_into_view(self, visible: int) -> None:
        self._scroll_line_into_view(self._turn_cursor_line, visible)

    def _scroll_line_into_view(self, line: int | None, visible: int) -> None:
        # Do not re-anchor an already visible row.
        if line is None or visible <= 0:
            return
        top = self.app.scroll
        if line < top:
            self.app.scroll = line
        elif line >= top + visible:
            self.app.scroll = line - visible + 1

    def _model_table(
        self,
        rows: list[tuple],
        title: str,
        width: int,
        name_label: str = "Model",
        count_label: str = "Msgs",
        price_split: bool = True,
        selectable: bool = False,
        sortable: bool = False,
    ) -> list[str]:
        # rows: (name, count, cost, tokens, cache_read, cache_write, output,
        #        list_parts, input, reasoning). Legacy rows omit the last three fields.
        # `selectable` only adds a cursor; browse and zoom must retain identical columns.
        # Size the count column from its TOTAL, which is at least as wide as any row.
        def heading(key: str, label: str) -> str:
            return self.spend_sort_heading("model", key, label) if sortable else label

        count_heading = heading("runs", count_label)
        name_heading = heading("model", name_label)
        cw_ = max(4, len(count_heading), len(str(sum(int(r[1]) for r in rows))) if rows else 0)
        longest = max([len(str(r[0])) for r in rows] + [len(name_heading)])
        # Keep the common 2-cell marker gutter so stacked table columns align.
        lead = "  "
        inner = max(1, width - self.BOX_CHROME - len(lead))
        counts = [self._model_token_counts(row) for row in rows]
        labels = ["Input", "CacheR", "CacheW", "Output"]
        if any(tok[4] for tok in counts):
            labels.append("Reason")
        token_columns = tuple(
            zip(("input", "cache_read", "cache_write", "output", "reasoning"), labels)
        )
        labels = [heading(key, label) for key, label in token_columns]
        # Prefer complete counts over dollar subcolumns. Reserve a readable model name
        # before enabling wide cells; compact counts keep Input visible in small panes.
        n = len(labels)
        split_block = cw_ + 10 + 5 + 9 + n * 14 + (4 + n) * 2
        split = price_split and any(float(r[2]) > 0 for r in rows) and inner - split_block >= 20
        # Split cells need two-space gutters; the narrow fallback needs every spare cell.
        sep = "  " if split else " "
        tw = (
            9 if inner - (cw_ + 10 + 5 + 9 + n * 9 + 4 + n) >= 20 else max(6, max(map(len, labels)))
        )
        block = split_block if split else cw_ + 10 + 5 + 9 + n * tw + 4 + n
        mw = min(longest, max(1, inner - block))
        total_cost = sum(float(r[2]) for r in rows)
        if split:
            # Split cells use fixed token and dollar sub-columns.
            tail_head = sep.join(f"{h:>{max(6, len(h))}}{'':{14 - max(6, len(h))}}" for h in labels)
        else:
            tail_head = sep.join(f"{h:>{tw}}" for h in labels)
        header = (
            f"{lead}{name_heading:{mw}}{sep}{count_heading:>{cw_}}{sep}{heading('cost', 'Cost'):>10}{sep}"
            f"{'Share':>5}{sep}{heading('tokens', 'Tokens'):>9}{sep}{tail_head}"
        )
        body = []
        dollars = []

        def token_tail(tok, amounts):
            if split:
                return sep.join(self._split_cell(t, d) for t, d in zip(tok[:n], amounts))
            return sep.join(f"{human_tokens(t):>{tw}}" for t in tok[:n])

        for row, token_counts in zip(rows, counts):
            name, runs, cost, tok, cr, cw, out = row[:7]
            amounts = (
                self._price_split_dollars(
                    str(name),
                    float(cost),
                    int(tok),
                    int(cr),
                    int(cw),
                    int(out),
                    row[7] if len(row) > 7 else None,
                    inp=token_counts[0],
                    reasoning=token_counts[4],
                )
                if split
                else (0.0,) * 5
            )
            dollars.append(amounts)
            tail = token_tail(token_counts, amounts)
            body.append(
                f"{lead}{pad(shorten(name, mw), mw)}{sep}{int(runs):>{cw_}}{sep}{money(float(cost)):>10}{sep}"
                f"{pct(float(cost), total_cost):>5}{sep}"
                f"{human_tokens(int(tok)):>9}{sep}{tail}"
            )
        total = None
        if len(rows) > 1:
            # Sum attributed dollars per row at each model's own rates. A single row is
            # already its total, and aggregate Share is definitionally blank.
            truns, ttok = (sum(int(r[i]) for r in rows) for i in (1, 3))
            tail = token_tail(
                tuple(sum(col) for col in zip(*counts)),
                tuple(sum(col) for col in zip(*dollars)),
            )
            total = (
                f"{lead}{pad('TOTAL', mw)}{sep}{truns:>{cw_}}{sep}{money(total_cost):>10}{sep}{'':>5}{sep}"
                f"{human_tokens(ttok):>9}{sep}{tail}"
            )
        notes = []
        if any(str(name).startswith("unknown") for name, *_ in rows):
            notes = [
                "",
                "! unknown (not recorded) means provider/model metadata was not stored for these rows.",
            ]
        # Clamp exactly like App.zoom_selected_model so filtering cannot make highlight
        # and Enter resolve to different rows.
        picked = min(max(0, self.app.model_pick_index), len(body) - 1) if body else 0
        if selectable and body:
            # Preserve a non-color selection cue for screenshots and accessibility.
            body[picked] = ">" + body[picked][1:]
        lines = self._ruled_box(title, header, body, total, notes, width)
        if sortable:
            self._line_sort_headers[self.BOX_HEADER_LINE] = (
                (
                    ("model", name_label),
                    ("runs", count_label),
                    ("cost", "Cost"),
                    ("tokens", "Tokens"),
                )
                + token_columns,
                "model",
            )
        self._model_row_at = {}
        self._model_cursor_line = None
        if selectable and self._ruled_body_start is not None:
            start = self._ruled_body_start
            self._model_row_at = {start + i: i for i in range(len(body))}
            self._model_cursor_line = start + picked
        return lines

    # Content strings cannot use curses ACS; use ASCII when the screen is not UTF-8.
    _TABLE_GLYPHS = TABLE_GLYPHS
    _TABLE_GLYPHS_ASCII = TABLE_GLYPHS_ASCII

    # Static tables and scrolling pickers share these pieces despite building at different
    # times. BOX_CHROME is the width callers must reserve for the frame.

    BOX_CHROME = COMPONENT_BOX_CHROME

    @classmethod
    def box_glyphs(cls) -> dict:
        return cls._TABLE_GLYPHS if unicode_screen() else cls._TABLE_GLYPHS_ASCII

    @classmethod
    def box_top(cls, title: str, width: int) -> str:
        return component_box_top(title, width, cls.box_glyphs())

    @classmethod
    def box_rule(cls, width: int, left: str = "lt", right: str = "rt") -> str:
        return component_box_rule(width, cls.box_glyphs(), left, right)

    @classmethod
    def box_row(cls, text: str, width: int) -> str:
        return component_box_row(text, width, cls.box_glyphs())

    def _ruled_box(
        self,
        title: str,
        header: str,
        body: list[str],
        total: str | None,
        notes: list[str],
        width: int,
    ) -> list[str]:
        layout = ruled_box(title, header, body, total, notes, width, self.box_glyphs())
        self._ruled_body_start = layout.body_start
        if layout.header_line is not None:
            self._box_headers.add(layout.lines[layout.header_line])
        return list(layout.lines)

    def _sectioned_box(
        self, title: str, groups: list[list[str]], width: int, notes: list[str]
    ) -> list[str]:
        return list(sectioned_box(title, groups, width, notes, self.box_glyphs()).lines)

    @staticmethod
    def _model_token_counts(row: tuple) -> tuple[int, int, int, int, int]:
        _, _, _, total, cr, cw, out = row[:7]
        reason = int(row[9]) if len(row) > 9 else 0
        inp = int(row[8]) if len(row) > 8 else max(0, int(total) - cr - cw - out - reason)
        return inp, int(cr), int(cw), int(out), reason

    @staticmethod
    def _price_split_dollars(
        name: str,
        cost: float,
        tok: int,
        cr: int,
        cw: int,
        out: int,
        parts: tuple | None = None,
        *,
        inp: int | None = None,
        reasoning: int = 0,
    ) -> tuple[float, float, float, float, float]:
        # Weight token categories at list rates, then scale to recorded Cost. This is exact
        # for list-price estimates and proportional for historical recorded costs.
        if parts is not None:
            raw = (parts[0], parts[3], parts[4], parts[1], parts[2])
        else:
            ir, orr, crr, cwr = model_price(name)
            if inp is None:
                inp = max(0, tok - cr - cw - out - reasoning)
            rr = reasoning_price(name) if reasoning else orr
            raw = (inp * ir, cr * crr, cw * cwr, out * orr, reasoning * rr)
        total = sum(raw)
        scale = cost / total if cost > 0 and total > 0 else 0.0
        return tuple(value * scale for value in raw)

    @staticmethod
    def _split_cell(tokens_n: int, dollars: float) -> str:
        label = f"({money_label(dollars)})" if dollars > 0 else ""
        return f"{human_tokens(tokens_n):>6}{label:>8}"

    def _models_tab(self, rows: list[tuple], title: str, width: int) -> list[str]:
        # Share the sort with zoom_model_rows so Enter opens the row being drawn.
        rows = self.sorted_spend_rows(rows, "model")
        if self.query:
            rows = [r for r in rows if fuzzy_score(self.query, str(r[0])) is not None]
            if not rows:
                self._model_row_at = {}
                self._model_cursor_line = None
                return [title, f"No models match the filter: {self.query}"]
        return self._model_table(
            self._agg_rows(rows), title, width, selectable=self.view == "zoom", sortable=True
        )

    @staticmethod
    def _agg_rows(aggregate: list[tuple[str, dict]]) -> list[tuple]:
        return [
            (
                m,
                it["runs"],
                it["cost"],
                it["tokens"],
                it["cache_read"],
                it["cache_write"],
                it["output"],
                it.get("list_parts"),
                it["input"],
                it["reasoning"],
            )
            for m, it in aggregate
        ]

    def _mix_rows(self, model_rows: list[dict]) -> list[tuple]:
        return [
            (
                r["model_name"],
                r["runs"],
                r["cost"],
                r["tokens_total"],
                r["cache_read"],
                r["cache_write"],
                r["output"],
                self.app.model_row_economics(r).cost if "pricing" in r else None,
                int(model_row_split(r)[0]),
                int(r.get("reasoning") or 0),
            )
            for r in model_rows
        ]

    def _paint_token_runs(
        self, stdscr: curses.window, y: int, x: int, line: str, width: int
    ) -> None:
        # Overpaint recorded spans after write_rich; unrelated lines cost one dict miss.
        runs, shift = self._token_runs.get(line), 0
        if runs is None and len(line) > 4 and line[0] in "│|" and line[-1] in "│|":
            # Builders cannot predict their later box offset. Strip exact gutters and
            # padding only; trailing `|` may be real label content.
            runs, shift = self._token_runs.get(line[2:-2].rstrip(" ")), 2
        if not runs:
            return
        for col, length, slot in runs:
            col += shift
            if col >= width:
                break
            self.write(
                stdscr,
                y,
                x + col,
                line[col : col + min(length, width - col)],
                curses.color_pair(TOKEN_SERIES_BASE_PAIR + slot) | curses.A_BOLD,
            )

    def _paint_tool_tree_runs(
        self, stdscr: curses.window, y: int, x: int, index: int, line: str, width: int
    ) -> None:
        # Repaint complete tiles so rich dollar coloring cannot override contrast-safe ink.
        if not self._tool_heat_ok:
            return
        for col, length, level in self._tool_tree_runs.get(index, []):
            if col >= width:
                break
            self.write(
                stdscr,
                y,
                x + col,
                line[col : col + min(length, width - col)],
                curses.color_pair(TOOL_HEAT_BASE_PAIR + level) | curses.A_BOLD,
            )

    def _token_glyph(self, slot: int) -> str:
        return segment_glyph(slot, colored=self._token_series_ok)

    @staticmethod
    def _stack_widths(rows, total: float, cells: int) -> list[int]:
        return stack_widths(rows, total, cells)

    def _token_stack_line(self, rows, total: float, cells: int, labels=None, share_fmt=None) -> str:
        line = stack_line(
            rows,
            total,
            cells,
            colored=self._token_series_ok,
            labels=labels,
            share_formatter=share_fmt,
        )
        self._token_runs[line.text] = [(span.column, span.length, span.slot) for span in line.spans]
        return line.text

    def _token_legend_lines(self, rows, inner: int) -> list[str]:
        lines = legend_lines(
            [(label, slot) for label, _toks, _cost, slot in rows],
            inner,
            colored=self._token_series_ok,
        )
        for line in lines:
            self._token_runs[line.text] = [
                (span.column, span.length, span.slot) for span in line.spans
            ]
        return [line.text for line in lines]

    def _adopt_token_card(self, card) -> list[list[str]]:
        groups = []
        for group in card.groups:
            lines = []
            for line in group:
                if line.spans:
                    self._token_runs[line.text] = [
                        (span.column, span.length, span.slot) for span in line.spans
                    ]
                lines.append(line.text)
            groups.append(lines)
        return groups

    def _token_breakdown_box(
        self,
        usage: dict,
        title: str,
        width: int,
        *,
        attributed: bool = False,
        calls: int = 0,
        notes: tuple[str, ...] = (),
    ) -> list[str]:
        inner = max(1, width - self.BOX_CHROME)
        card = token_breakdown_card(
            title=title,
            inner_width=inner,
            note_width=width,
            input_tokens=usage.get("input") or 0,
            output_tokens=usage.get("output") or 0,
            reasoning_tokens=usage.get("reasoning") or 0,
            cache_read_tokens=usage.get("cache_read") or 0,
            cache_write_tokens=usage.get("cache_write") or 0,
            cache_write_1h=usage.get("cache_write_1h") or 0,
            recorded_total=usage.get("tokens_total") or 0,
            attributed=attributed,
            calls=calls,
            notes=notes,
            colored=self._token_series_ok,
        )
        return self._sectioned_box(
            card.title, self._adopt_token_card(card), width, list(card.notes)
        )

    def _token_economics_box(
        self, workflows: list[Workflow], width: int, model: str | None = None
    ) -> list[str]:
        # Compare token volume with list-price spend using one color per token type.
        # Recorded cost is not decomposable, so this box always uses list rates.
        econ = self.app.token_economics(workflows, model)
        if econ is None:
            return self._ruled_box(
                "# Token economics", "no priceable usage here", [], None, [], width
            )
        inner = max(1, width - 4)
        categories = [
            EconomicsCategory(label, econ.tokens[i], econ.cost[i], i)
            for i, label in enumerate(TOKEN_TYPES)
            if econ.tokens[i] > 0 or econ.cost[i] > 0
        ]
        card = token_economics_card(
            categories=categories,
            total_tokens=econ.total_tokens,
            total_cost=econ.total_cost,
            inner_width=inner,
            estimated=econ.estimated,
            missing_cache_rate=econ.missing_cache_rate,
            local_tokens=econ.local_tokens,
            tier_context_missing=econ.tier_context_missing,
            estimate_reasons=econ.estimate_reasons,
            colored=self._token_series_ok,
        )
        if card.header:
            self._mark_box_header(card.header, width)
        return self._sectioned_box(
            card.title, self._adopt_token_card(card), width, list(card.notes)
        )

    def model_scope_overview(self, width: int) -> list[str]:
        """Show one selected model's contribution inside the current zoom scope."""
        model = self.zoom_model
        if not model:
            return ["No model selected."]
        return self.model_economics(self.current_sessions(), model, width)

    def model_economics(self, workflows: list[Workflow], model: str, width: int) -> list[str]:
        usage = self.model_scope_usage(workflows, model)
        if is_local_provider(model):
            list_cost = "- (local model)"
        else:
            approx = "~" if usage["estimated"] else ""
            list_cost = approx + money(float(usage["list_cost"]))
        card = min(width, self.CARD_WIDTH)
        lines = self._stat_card(
            "# Model scope",
            [
                f"Model:      {shorten(model, max(20, card - 16))}",
                f"Sessions:   {len(workflows)}",
                f"Messages:   {int(usage['runs'])}",
                f"Tokens:     {human_tokens(int(usage['tokens']))}",
                f"List cost:  {list_cost}",
            ],
            width,
        )
        lines.append("")
        lines.extend(self._token_economics_box(workflows, width, model))
        return lines

    def _top_sessions_box(
        self, workflows: list[Workflow], scope_cost: float, width: int
    ) -> list[str]:
        # A top-N slice has no TOTAL because it would not represent the full scope.
        rows = self.top_sessions(workflows)
        if not rows:
            return self._ruled_box("# Top Sessions", "no sessions in range", [], None, [], width)
        inner = max(1, width - self.BOX_CHROME - 2)  # -2: the shared marker gutter
        # Size numeric columns from data to prevent overflow shifting later columns.
        cost_w = max(10, *(len(money(w.total_cost)) for w in rows))
        subs_w = max(4, *(len(str(w.subagents)) for w in rows))
        prefix = cost_w + 2 + 5 + 2 + 8 + 2 + subs_w + 2  # Cost·Share·Tokens·Subs + gaps
        title_w = max(10, inner - prefix)
        header = f"  {'Cost':>{cost_w}}  {'Share':>5}  {'Tokens':>8}  {'Subs':>{subs_w}}  Title"
        body = [
            f"  {money(w.total_cost):>{cost_w}}  {pct(w.total_cost, scope_cost):>5}  "
            f"{human_tokens(w.total_tokens):>8}  {w.subagents:>{subs_w}}  "
            f"{shorten(self.source_tag(w) + self.session_marks(w) + self.titled(w), title_w)}"
            for w in rows
        ]
        return self._ruled_box("# Top Sessions", header, body, None, [], width)

    def _top_projects_box(
        self, workflows: list[Workflow], scope_cost: float, width: int
    ) -> list[str]:
        # Cost-ranked top-N, independent of Projects-tab sort/filter; no partial TOTAL.
        grouped: dict[str, list[Workflow]] = defaultdict(list)
        for w in workflows:
            grouped[self.project_root(w.directory)].append(w)
        ranked = sorted(
            grouped.items(),
            key=lambda kv: (
                sum(w.total_cost for w in kv[1]),
                sum(w.total_tokens for w in kv[1]),
            ),
            reverse=True,
        )[: self.TOP_SESSIONS_LIMIT]
        if not ranked:
            return self._ruled_box("# Top Projects", "no projects in range", [], None, [], width)
        # Aggregate once so width calculation and rows use identical sums.
        agg = [
            (
                directory,
                sum(w.total_cost for w in ws),
                sum(w.total_tokens for w in ws),
                len(ws),
            )
            for directory, ws in ranked
        ]
        inner = max(1, width - self.BOX_CHROME - 2)  # -2: the shared marker gutter
        cost_w = max(10, *(len(money(cost)) for _, cost, _, _ in agg))
        sess_w = max(4, *(len(str(n)) for _, _, _, n in agg))
        prefix = cost_w + 2 + 5 + 2 + 8 + 2 + sess_w + 2  # Cost·Share·Tokens·Sess + gaps
        path_w = max(10, inner - prefix)
        header = f"  {'Cost':>{cost_w}}  {'Share':>5}  {'Tokens':>8}  {'Sess':>{sess_w}}  Project"
        body = [
            f"  {money(cost):>{cost_w}}  {pct(cost, scope_cost):>5}  "
            f"{human_tokens(toks):>8}  {n:>{sess_w}}  {short_path(directory, path_w)}"
            for directory, cost, toks, n in agg
        ]
        return self._ruled_box("# Top Projects", header, body, None, [], width)

    def month_overview(self, month: MonthSummary, width: int) -> list[str]:
        lines = self._stat_card(
            "# Monthly Insight",
            [
                f"Month:           {month.month}",
                f"Cost:            {money(month.cost)}",
                f"Share of range:  {pct(month.cost, self.range_cost_total())}",
                f"Tokens:          {tokens(month.tokens)}",
                f"Sessions:        {month.workflows}",
                f"Subagents:       {month.subagents}",
                f"Unpriced tokens: {tokens(month.unpriced_tokens)}",
            ],
            width,
            [self.unpriced_hint()] if month.unpriced_tokens else [],
        )
        month_ws = self.workflows_for_month(month.month)
        lines.append("")
        lines.extend(self._token_economics_box(month_ws, width))
        lines.append("")
        lines.extend(self._top_projects_box(month_ws, month.cost, width))
        lines.append("")
        lines.extend(self._top_sessions_box(month_ws, month.cost, width))
        lines.append("")
        agg = self.aggregate_models(month_ws)
        lines.extend(self._model_table(self._agg_rows(agg), "# Top Models", width))
        return lines

    def month_models(self, month: MonthSummary, width: int) -> list[str]:
        agg = self.aggregate_models(self.compose_zoom_drills(self.workflows_for_month(month.month)))
        return self._models_tab(agg, "# Monthly Model Spend", width)

    def month_sources(self, month: MonthSummary, width: int) -> list[str]:
        return self.source_table(
            self.scoped_sessions(
                self.workflows_for_month(month.month, self.preview_session_source())
            ),
            width,
        )

    def month_machines(self, month: MonthSummary, width: int) -> list[str]:
        return self.machine_table(
            self.scoped_sessions(
                self.workflows_for_month(month.month, self.preview_session_source())
            ),
            width,
        )

    def month_workflows(self, month: MonthSummary, width: int) -> list[str]:
        return self.session_table(
            self.workflows_for_month(month.month, self.preview_session_source()), width
        )

    def year_overview(self, year: YearSummary, width: int) -> list[str]:
        aggregate = year.year == ALL_YEARS
        ranged = aggregate or self.range_input_value() != "all"
        scope_rows = [f"Range:           {self.range_label()}"] if ranged else []
        if not aggregate:
            scope_rows.append(f"Year:            {year.year}")
        lines = self._stat_card(
            "# Range Insight" if ranged else "# Yearly Insight",
            scope_rows
            + [
                f"Cost:            {money(year.cost)}",
                f"Share of range:  {pct(year.cost, self.range_cost_total())}",
                f"Tokens:          {tokens(year.tokens)}",
                f"Sessions:        {year.workflows}",
                f"Subagents:       {year.subagents}",
                f"Unpriced tokens: {tokens(year.unpriced_tokens)}",
            ],
            width,
            [self.unpriced_hint()] if year.unpriced_tokens else [],
        )
        year_ws = self.workflows_for_year(year.year)
        by_month: dict[str, list[Workflow]] = defaultdict(list)
        for w in year_ws:
            by_month[w.created_at[:7]].append(w)
        ranked = sorted(
            by_month, key=lambda m: sum(w.total_cost for w in by_month[m]), reverse=True
        )
        month_rows = []
        for month in ranked:
            ws = by_month[month]
            cost = sum(w.total_cost for w in ws)
            month_rows.append(
                f"  {month:<10} {money(cost):>10} {pct(cost, year.cost):>5} "
                f"{human_tokens(sum(w.total_tokens for w in ws)):>9} "
                f"{len(ws):>4} sess"
            )
        month_total = None
        if len(ranked) > 1:
            month_total = (
                f"  {pad('TOTAL', 10)} {money(year.cost):>10} {'':>5} "
                f"{human_tokens(year.tokens):>9} {year.workflows:>4} sess"
            )
        lines.append("")
        lines.extend(
            self._ruled_box(
                "# Top Months",
                f"  {'Month':<10} {'Cost':>10} {'Share':>5} {'Tokens':>9} {'Sess':>9}",
                month_rows,
                month_total,
                [],
                width,
            )
        )
        lines.append("")
        lines.extend(self._token_economics_box(year_ws, width))
        lines.append("")
        lines.extend(self._top_projects_box(year_ws, year.cost, width))
        lines.append("")
        lines.extend(self._top_sessions_box(year_ws, year.cost, width))
        lines.append("")
        agg = self.aggregate_models(year_ws)
        lines.extend(self._model_table(self._agg_rows(agg), "# Top Models", width))
        return lines

    def year_models(self, year: YearSummary, width: int) -> list[str]:
        agg = self.aggregate_models(self.compose_zoom_drills(self.workflows_for_year(year.year)))
        title = "# Range Model Spend" if year.year == ALL_YEARS else "# Yearly Model Spend"
        return self._models_tab(agg, title, width)

    def year_sources(self, year: YearSummary, width: int) -> list[str]:
        return self.source_table(
            self.scoped_sessions(self.workflows_for_year(year.year, self.preview_session_source())),
            width,
        )

    def year_machines(self, year: YearSummary, width: int) -> list[str]:
        return self.machine_table(
            self.scoped_sessions(self.workflows_for_year(year.year, self.preview_session_source())),
            width,
        )

    def year_projects(self, year: YearSummary, width: int) -> list[str]:
        return self.project_table(
            self.projects_for_workflows(
                self.workflows_for_year(year.year, self.preview_project_source()),
                include_ignored=self.show_ignored_projects,
            ),
            width,
        )

    def year_workflows(self, year: YearSummary, width: int) -> list[str]:
        return self.session_table(
            self.workflows_for_year(year.year, self.preview_session_source()), width
        )

    def day_overview(self, day: DaySummary, width: int) -> list[str]:
        lines = self._stat_card(
            "# Day Burn",
            [
                f"Day:             {day.day}",
                f"Cost:            {money(day.cost)}",
                f"Share of range:  {pct(day.cost, self.range_cost_total())}",
                f"Tokens:          {tokens(day.tokens)}",
                f"Sessions:        {day.workflows}",
                f"Subagents:       {day.subagents}",
                f"Unpriced tokens: {tokens(day.unpriced_tokens)}",
            ],
            width,
            [self.unpriced_hint()] if day.unpriced_tokens else [],
        )
        day_ws = self.workflows_for_day(day.day)
        lines.append("")
        lines.extend(self._token_economics_box(day_ws, width))
        lines.append("")
        lines.extend(self._top_sessions_box(day_ws, day.cost, width))
        lines.append("")
        agg = self.aggregate_models(day_ws)
        lines.extend(self._model_table(self._agg_rows(agg), "# Model Mix", width))
        return lines

    def day_models(self, day: DaySummary, width: int) -> list[str]:
        agg = self.aggregate_models(self.compose_zoom_drills(self.workflows_for_day(day.day)))
        return self._models_tab(agg, "# Daily Model Spend", width)

    def day_sources(self, day: DaySummary, width: int) -> list[str]:
        return self.source_table(
            self.scoped_sessions(self.workflows_for_day(day.day, self.preview_session_source())),
            width,
        )

    def day_machines(self, day: DaySummary, width: int) -> list[str]:
        return self.machine_table(
            self.scoped_sessions(self.workflows_for_day(day.day, self.preview_session_source())),
            width,
        )

    def day_workflows(self, day: DaySummary, width: int) -> list[str]:
        return self.session_table(
            self.workflows_for_day(day.day, self.preview_session_source()), width
        )

    def project_overview(self, project: ProjectSummary, width: int) -> list[str]:
        include_ignored = self.include_ignored_for_project(project)
        workflows = self.workflows_for_project(project.directory, include_ignored=include_ignored)
        share_total = (
            sum(w.total_cost for w in self.ranged_workflows)
            if include_ignored
            else self.range_cost_total()
        )
        card = min(width, self.CARD_WIDTH)
        lines = self._stat_card(
            "# Project Spend",
            [
                f"Project:         {short_path(project.directory, max(20, card - 21))}",
                f"Ignored:         {'yes' if project.ignored else 'no'}",
                f"Cost:            {money(project.cost)}",
                f"Share of range:  {pct(project.cost, share_total)}",
                f"Tokens:          {tokens(project.tokens)}",
                f"Sessions:        {project.workflows}",
                f"Subagents:       {project.subagents}",
                f"Unpriced tokens: {tokens(project.unpriced_tokens)}",
            ],
            width,
            [self.unpriced_hint()] if project.unpriced_tokens else [],
        )
        lines.append("")
        lines.extend(self._token_economics_box(workflows, width))
        lines.append("")
        lines.extend(self._top_sessions_box(workflows, project.cost, width))
        lines.append("")
        agg = self.aggregate_models(workflows)
        lines.extend(self._model_table(self._agg_rows(agg), "# Top Models", width))
        return lines

    def project_models(self, project: ProjectSummary, width: int) -> list[str]:
        agg = self.aggregate_models(
            self.compose_zoom_drills(
                self.workflows_for_project(
                    project.directory,
                    include_ignored=self.include_ignored_for_project(project),
                )
            )
        )
        return self._models_tab(agg, "# Project Model Spend", width)

    def project_sources(self, project: ProjectSummary, width: int) -> list[str]:
        return self.source_table(
            self.scoped_sessions(
                self.workflows_for_project(
                    project.directory,
                    include_ignored=self.include_ignored_for_project(project),
                )
            ),
            width,
        )

    def project_machines(self, project: ProjectSummary, width: int) -> list[str]:
        return self.machine_table(
            self.scoped_sessions(
                self.workflows_for_project(
                    project.directory,
                    include_ignored=self.include_ignored_for_project(project),
                )
            ),
            width,
        )

    def project_table(self, rows: list[ProjectSummary], width: int) -> list[str]:
        # The browse preview of a Projects tab: draw_projects_picker's table minus the
        # cursor — same builders, same ruled box, so the picker takes over in place on
        # Enter without a single row shifting.
        inner = max(1, width - self.BOX_CHROME)
        table = project_table_text(
            [self._project_row(project) for project in rows],
            self._project_headings(),
            inner,
            self._project_total_row(rows) if len(rows) > 1 else None,
        )
        title = self.projects_box_title(rows)
        lines = self._ruled_box(title, table.header, list(table.body), table.total, [], width)
        self._line_sort_headers[self.BOX_HEADER_LINE] = (self.PROJECT_SORT_COLUMNS, "project")
        return lines

    def month_projects(self, month: MonthSummary, width: int) -> list[str]:
        return self.project_table(
            self.projects_for_workflows(
                self.workflows_for_month(month.month, self.preview_project_source()),
                include_ignored=self.show_ignored_projects,
            ),
            width,
        )

    def day_projects(self, day: DaySummary, width: int) -> list[str]:
        return self.project_table(
            self.projects_for_workflows(
                self.workflows_for_day(day.day, self.preview_project_source()),
                include_ignored=self.show_ignored_projects,
            ),
            width,
        )

    def project_workflows(self, project: ProjectSummary, width: int) -> list[str]:
        return self.session_table(
            self.workflows_for_project(
                project.directory,
                include_ignored=self.include_ignored_for_project(project),
            ),
            width,
        )

    def tag_lines(self, workflow: Workflow, width: int) -> list[str]:
        labels = self.session_tag_labels(workflow)
        if not labels:
            return []
        wrapped = wrap_cells("  ".join(f"#{label}" for label in labels), max(20, width - 12))
        return [f"Tags:     {wrapped[0]}"] + [f"          {line}" for line in wrapped[1:]]

    def note_lines(self, workflow: Workflow, width: int) -> list[str]:
        note = self.note_for(workflow.id)
        if not note:
            return []
        # Wrap by display cells so wide Unicode cannot be clipped from the on-screen note.
        wrapped = wrap_cells(note, max(20, width - 12)) or [note]
        return [f"Note:     {wrapped[0]}"] + [f"          {line}" for line in wrapped[1:]]

    def _money_overview(self, workflow: Workflow, width: int) -> list[str]:
        # Keep recorded cost and list-rate what-if in separate sections; their figures have
        # different semantics even when displayed in one card.
        root, total = workflow.root_cost, workflow.total_cost
        sub = total - root
        # Cap label/value cards so wide panes do not strand values far from labels.
        width = min(width, 76)
        inner = max(10, width - 4)

        def kv(label: str, value: str) -> str:
            return f"{label}{value:>{max(1, inner - display_width(label))}}"

        money_rows = []
        # Glyph density keeps the proportion readable without color. Omit undefined or
        # trivial splits for solo and $0 sessions.
        if workflow.subagents and total > 0:
            cells = max(8, min(28, inner - 26))
            rc = max(0, min(cells, round(cells * root / total)))
            bar = "█" * rc + "░" * (cells - rc)
            money_rows.append(kv(f"Root {bar} Sub", f"{pct(root, total)} / {pct(sub, total)}"))
        money_rows += [
            kv("Root", money(root)),
            kv("Subagents", money(sub)),
            kv("Total", money(total)),
            kv("Share of range", pct(total, self.range_cost_total())),
            kv("Tokens", tokens(workflow.total_tokens)),
            kv("Models · Subagents", f"{workflow.model_count} · {workflow.subagents}"),
        ]
        title = "# Money card"
        notes: list[str] = []
        if workflow.usage_seconds is not None:
            money_rows.append(
                kv(
                    "Voice/API duration",
                    f"{workflow.usage_seconds:g}s · {workflow.usage_status or 'reported'}",
                )
            )
            notes.append(
                "! Duration charges are estimates at the logged rate ($ view); recorded dollars remain separate."
            )
        # Session-level what-if must also cover solo sessions with no Subagents table.
        whatif_rows: list[str] = []
        totals = self.whatif_session_totals(workflow)
        if self.whatif_model and totals:
            target = self.whatif_model
            actual, whatif = totals
            delta = whatif - actual
            sign = "+" if delta >= 0 else "-"
            approx = "~" if self.whatif_baseline_is_estimated(workflow) else ""
            title = f"# Money card · compare {target}"
            whatif_rows = [
                kv("★ Your models (list)", f"{approx}{money(actual)}"),
                kv(f"★ All at {shorten(target, max(4, inner - 22))}", money(whatif)),
                kv(
                    "★ Change",
                    f"{sign}{money(abs(delta))} ({self.signed_pct(delta, actual, sign)})",
                ),
            ]
            notes.append(
                "! Compared sides are list rates — the apples-to-apples basis; recorded "
                "spend above and everywhere else is unchanged."
            )
            if approx:
                notes.append(
                    "! ~ a model in your mix has no known list rate — its tokens use a "
                    "generic estimate, so that baseline is not a real list price."
                )
        if workflow.unpriced_tokens and not whatif_rows:
            notes.append(self.unpriced_hint())
        return self._sectioned_box(title, [money_rows, whatif_rows], width, notes)

    CARD_WIDTH = 76

    def _stat_card(
        self, title: str, rows: list[str], width: int, notes: list[str] = ()
    ) -> list[str]:
        return self._sectioned_box(title, [list(rows)], min(width, self.CARD_WIDTH), list(notes))

    def detail_overview(self, workflow: Workflow, width: int) -> list[str]:
        card = min(width, self.CARD_WIDTH)
        rows = [
            f"ID:       {workflow.id}",
            f"Started:  {workflow.created_at}{self._worked_suffix(workflow)}",
            f"Project:  {short_path(workflow.directory, max(20, card - 14))}",
            f"Title:    {workflow.title}",
        ]
        if workflow.source:
            rows.append(f"Harness:  {workflow.source}")
        client = self.session_client(workflow.id)
        if client:
            rows.append(f"Client:   {client}")
        if workflow.machine:
            rows.append(f"Machine:  {workflow.machine}")
        owned = self.work_state(workflow)
        if owned is not None:
            rows.append(f"Work:     {self.work_keyword(workflow)} · {owned[0].title}")
        rows += self.tag_lines(workflow, card - self.BOX_CHROME)
        rows += self.note_lines(workflow, card - self.BOX_CHROME)
        lines = self._stat_card("# Session", rows, width)
        lines.append("")
        lines += self._money_overview(workflow, width)
        lines.append("")
        lines.extend(self._token_economics_box([workflow], width))
        lines.append("")
        model_rows = self.model_mix(workflow.id)
        lines.extend(self._model_table(self._mix_rows(model_rows), "# Top Models", width))
        return lines

    _FLAME_LEGEND_MAX = 6  # past this the legend is noise; the table below has them all
    _FLAME_MIN_INNER = 30  # below this five segments stop being distinguishable at all

    @staticmethod
    def _flame_pct(frac: float) -> str:
        return subagents_view.flame_pct(frac)

    @staticmethod
    def _legend_names(segments, with_model: bool = False) -> list[str]:
        return subagents_view.legend_names(segments, with_model)

    def _flame_label_line(self, segments, widths, text_of) -> tuple[str, list[int]]:
        text, placed, spans = subagents_view.flame_label_line(segments, widths, text_of)
        if text:
            self._token_runs[text] = [(span.column, span.length, span.slot) for span in spans]
        return text, placed

    def _adopt_subagent_layout(self, layout) -> list[str]:
        self._box_headers.update(layout.headers)
        self._subagent_header_at = dict(layout.row_map)
        self._subagent_cursor_line = layout.cursor_line
        for line, spans in layout.token_spans:
            self._token_runs[line] = [(span.column, span.length, span.slot) for span in spans]
        for line, columns, target in layout.sort_headers:
            self._line_sort_headers[line] = (columns, target)
        if layout.selected_node_index is not None:
            self.app._subagent_selected = layout.selected_node_index
        return list(layout.lines)

    def _flamegraph_box(self, workflow: Workflow, width: int) -> list[str]:
        layout = subagents_view.flamegraph_layout(
            self.app.session_flame(workflow),
            width,
            glyphs=self.box_glyphs(),
            colored=self._token_series_ok,
            api_prices_key=self._key("main", "api_prices"),
        )
        return self._adopt_subagent_layout(layout)

    def detail_subagents(self, workflow: Workflow, width: int) -> list[str]:
        self._subagent_header_at = {}
        self._subagent_cursor_line = None
        nodes = self.session_node_rows(workflow.id)
        rows = self.app.subagent_rows(workflow)
        if self.app.active_subagent_turns:
            return self.detail_turns(workflow, width)
        if not any(row["depth"] > 0 for row in nodes):
            return ["# Subagents", "No subagents used in this workflow."]
        selected = next(
            (row for row in rows if row["_node_index"] == self.app.active_subagent_drill), None
        )
        if selected is not None:
            return self._subagent_detail(selected, nodes, width)
        priced = self._priced_nodes(nodes)
        totals = self.whatif_session_totals(workflow)
        target = self.whatif_model if self.whatif_model and totals else ""
        whatif_prices = (
            {row["_node_index"]: self.whatif_node_price(row, target) for row in rows}
            if target
            else {}
        )
        headings = {
            key: self.subagent_sort_heading(key, label) for key, label in self.SUBAGENT_SORT_COLUMNS
        }
        layout = subagents_view.subagents_overview_layout(
            priced_nodes=priced,
            rows=rows,
            flame=self.app.session_flame(workflow),
            width=width,
            glyphs=self.box_glyphs(),
            colored=self._token_series_ok,
            api_prices_key=self._key("main", "api_prices"),
            select_key=self.keymap.label("main", "select"),
            sort_headings=headings,
            sort_columns=self.SUBAGENT_SORT_COLUMNS,
            selected_node_index=self.app._subagent_selected,
            target=target,
            whatif_totals=totals if target else None,
            whatif_prices=whatif_prices,
            baseline_estimated=self.whatif_baseline_is_estimated(workflow) if target else False,
        )
        return self._adopt_subagent_layout(layout)

    @staticmethod
    def _subagent_wrap(lines: list[str], width: int) -> list[str]:
        return wrap_lines(lines, width)

    def _subagent_table(
        self, rows: list[dict], width: int, offset: int, tree_cost: float, target: str = ""
    ) -> list[str]:
        layout = subagents_view.execution_table_layout(
            rows,
            width,
            offset=offset,
            tree_cost=tree_cost,
            glyphs=self.box_glyphs(),
            sort_headings={
                key: self.subagent_sort_heading(key, label)
                for key, label in self.SUBAGENT_SORT_COLUMNS
            },
            sort_columns=self.SUBAGENT_SORT_COLUMNS,
            selected_node_index=self.app._subagent_selected,
            target=target,
            whatif_prices={row["_node_index"]: self.whatif_node_price(row, target) for row in rows}
            if target
            else {},
        )
        return self._adopt_subagent_layout(layout)

    def _subagent_detail(
        self, row: dict, nodes: list[dict], width: int, *, include_intro: bool = True
    ) -> list[str]:
        priced = self._priced_nodes(nodes)
        unavailable = self.app.subagent_turns_unavailable()
        prompt = self.app.subagent_prompt_text()
        target = self.whatif_model or ""
        layout = subagents_view.subagent_detail_layout(
            row,
            priced,
            width,
            glyphs=self.box_glyphs(),
            back_key=self.keymap.label("main", "back"),
            select_key=self.keymap.label("main", "select"),
            turns_unavailable=unavailable,
            prompt_text=prompt,
            cost_label="API-equivalent"
            if self.show_api_prices and not self.store.demo
            else "Recorded",
            colored=self._token_series_ok,
            target=target,
            target_cost=self.whatif_node_price(row, target) if target else 0.0,
            include_intro=include_intro,
        )
        return self._adopt_subagent_layout(layout)

    @staticmethod
    def signed_pct(part: float, whole: float, sign: str) -> str:
        # A zero denominator is undefined; do not turn pct()'s "-" into "+-".
        share = pct(abs(part), whole)
        return share if share == "-" else f"{sign}{share}"

    def detail_whatif_summary(self, workflow: Workflow) -> list[str]:
        # Keep the session comparison neutral so it also applies to solo sessions.
        # Both sides come from per-model rows at list rates via whatif_session_totals.
        totals = self.whatif_session_totals(workflow)
        if not totals:
            return []
        target = self.whatif_model
        actual, whatif = totals
        delta = whatif - actual
        sign = "+" if delta >= 0 else "-"
        approx = "~" if self.whatif_baseline_is_estimated(workflow) else ""
        lines = [
            "",
            f"# Compare · {target}",
            f"Your models:  {approx}{money(actual)}   (list rates, each model its own)",
            f"All at {target}:  {money(whatif)}",
            f"Change:       {sign}{money(abs(delta))} "
            f"({self.signed_pct(delta, actual, sign)} vs your models)",
            "! Both sides priced at list rates — the only apples-to-apples basis for a rate "
            "substitution. Recorded spend is unchanged, here and everywhere else.",
        ]
        if approx:
            lines.append(
                "! ~ your models include one with no known list rate — its tokens are priced at a "
                "generic estimate, so the baseline is not a real list price."
            )
        return lines

    def _subagents_whatif(
        self,
        rows: list[dict],
        target: str,
        totals: tuple[float, float],
        workflow: Workflow,
        width: int,
        head: list[str] | None = None,
    ) -> list[str]:
        prefix = list(head or [])
        prices = {row["_node_index"]: self.whatif_node_price(row, target) for row in rows}
        table = subagents_view.execution_table_layout(
            rows,
            width,
            offset=len(prefix),
            tree_cost=sum(row["cost"] for row in rows),
            glyphs=self.box_glyphs(),
            sort_headings={
                key: self.subagent_sort_heading(key, label)
                for key, label in self.SUBAGENT_SORT_COLUMNS
            },
            sort_columns=self.SUBAGENT_SORT_COLUMNS,
            selected_node_index=self.app._subagent_selected,
            target=target,
            whatif_prices=prices,
        )
        layout = subagents_view.whatif_footer_layout(
            table,
            rows=rows,
            target=target,
            totals=totals,
            whatif_prices=prices,
            baseline_estimated=self.whatif_baseline_is_estimated(workflow),
        )
        return prefix + self._adopt_subagent_layout(layout)

    @staticmethod
    def _treemap_rects(
        items: list[tuple[str, float]], width: int, height: int
    ) -> list[tuple[str, float, int, int, int, int]]:
        return treemap_rects(items, width, height)

    @staticmethod
    def _heat_position(value: float, lo: float, hi: float, levels: int) -> int:
        return tools_view.heat_position(value, lo, hi, levels)

    def _tool_treemap_box(
        self, bucket: dict[str, dict], width: int, max_height: int | None = None
    ) -> list[str]:
        layout = tools_view.tool_treemap_layout(
            bucket,
            width,
            tools_view.ToolsOptions(
                treemap_height=max_height,
                api_prices=self.show_api_prices,
                demo=self.store.demo,
                api_price_label=self._key("main", "api_prices"),
                unicode=unicode_screen(),
                tool_heat_colored=self._tool_heat_ok,
            ),
        )
        self._tool_tree_runs = {line: list(spans) for line, spans in layout.heat_spans.items()}
        return list(layout.lines)

    def detail_tools(
        self, workflow: Workflow, width: int, treemap_height: int | None = None
    ) -> list[str]:
        self._tool_header_at = {}
        self._tool_call_at = {}
        self._tool_cursor_line = None
        self._tool_tree_runs = {}
        supports_tools = self.session_supports_tools(workflow.id)
        if not supports_tools:
            return list(
                tools_view.build_tools_layout(
                    None,
                    width,
                    tools_view.ToolsOptions(supports_tools=False),
                ).lines
            )
        tool_rows = self.session_tool_rows(workflow.id)
        if not tool_rows:
            return list(
                tools_view.build_tools_layout(
                    None,
                    width,
                    tools_view.ToolsOptions(has_tool_rows=False),
                ).lines
            )
        projection = self.app.tool_projection(workflow.id)
        drill = self.app.active_tool_drill
        api_price_label = self._key("main", "api_prices")
        layout_key = (
            projection["key"],
            drill,
            width,
            treemap_height,
            self._key("main", "select"),
            self._key("main", "back"),
            api_price_label,
            unicode_screen(),
            self._tool_heat_ok,
            self._token_series_ok,
        )
        cached = self._tool_layout_cache
        if cached is None or cached[0] != layout_key:
            options = tools_view.ToolsOptions(
                drill=drill,
                treemap_height=treemap_height,
                supports_turns=self.session_supports_turns(workflow.id),
                select_label=self._key("main", "select"),
                back_label=self._key("main", "back"),
                api_price_label=api_price_label,
                api_prices=self.show_api_prices,
                demo=self.store.demo,
                unicode=unicode_screen(),
                tool_heat_colored=self._tool_heat_ok,
                token_series_colored=self._token_series_ok,
            )
            layout = tools_view.build_tools_layout(projection, width, options)
            lines = list(layout.lines)
            cached = (
                layout_key,
                lines,
                dict(layout.row_map),
                dict(layout.call_map),
                {line: list(spans) for line, spans in layout.heat_spans.items()},
                set(layout.box_headers),
                {
                    line: [(span.column, span.length, span.slot) for span in spans]
                    for line, spans in layout.token_spans.items()
                },
            )
            self._tool_layout_cache = cached
        self._tool_header_at, self._tool_call_at, self._tool_tree_runs = cached[2:5]
        self._box_headers.update(cached[5])
        self._token_runs.update(cached[6])
        mapping = (
            self._tool_call_at if self.app.active_tool_drill is not None else self._tool_header_at
        )
        cursor = (
            self.app._tool_call_cursor
            if self.app.active_tool_drill is not None
            else self.app._tool_cursor
        )
        self._tool_cursor_line = next(
            (line for line, ordinal in mapping.items() if ordinal == cursor), None
        )
        return cached[1]

    def _build_detail_tools(
        self, workflow: Workflow, width: int, treemap_height: int | None, projection: dict
    ) -> list[str]:
        options = tools_view.ToolsOptions(
            drill=self.app.active_tool_drill,
            treemap_height=treemap_height,
            supports_turns=self.session_supports_turns(workflow.id),
            select_label=self._key("main", "select"),
            back_label=self._key("main", "back"),
            api_price_label=self._key("main", "api_prices"),
            api_prices=self.show_api_prices,
            demo=self.store.demo,
            unicode=unicode_screen(),
            tool_heat_colored=self._tool_heat_ok,
            token_series_colored=self._token_series_ok,
        )
        layout = tools_view.build_tools_layout(projection, width, options)
        self._tool_header_at = dict(layout.row_map)
        self._tool_call_at = dict(layout.call_map)
        self._tool_tree_runs = {line: list(spans) for line, spans in layout.heat_spans.items()}
        self._box_headers.update(layout.box_headers)
        for line, spans in layout.token_spans.items():
            self._token_runs[line] = [(span.column, span.length, span.slot) for span in spans]
        return list(layout.lines)

    def _tool_ranking_box(
        self, rows: list[dict], title: str, width: int, ordinal: int, offset: int
    ) -> list[str]:
        layout = tools_view.tool_ranking_layout(
            rows,
            title,
            width,
            ordinal,
            tools_view.ToolsOptions(unicode=unicode_screen()),
        )
        self._box_headers.update(layout.box_headers)
        self._tool_header_at.update(
            {offset + line: value for line, value in layout.row_map.items()}
        )
        return list(layout.lines)

    def _tool_detail(self, workflow: Workflow, width: int, projection: dict) -> list[str]:
        return self._build_detail_tools(workflow, width, None, projection)

    def turn_costs(self, rows) -> list[float]:
        # `$` estimates wholly unpriced turns, including long-TTL cache writes.
        api = self.show_api_prices and not self.store.demo
        out = []
        for row in rows:
            cost = row["cost"]
            if api:
                cost = detail_api_cost(row)
            out.append(cost)
        return out

    def detail_turn_trace(self, workflow: Workflow, width: int) -> list[str]:
        rows = self.reader_turn_rows(workflow.id)
        idx = self.app.active_trace_drill
        if not rows or idx is None or not 0 <= idx < len(rows):
            return []
        if self.app._trace_loading is not None or self.app._remote_trace_error:
            return self._build_turn_trace(workflow, width, rows, idx, [])
        events = self.app.turn_trace_events(workflow.id, rows[idx])
        full = self.app._trace_full
        key = (
            workflow.id,
            id(rows),
            len(rows),
            idx,
            width,
            id(events),
            id(full),
            self.show_api_prices,
            self.store.demo,
            self.app.trace_expanded,
            frozenset(self.app._trace_open_outputs),
            self.session_records_reasoning(workflow.id),
            self.app.session_supports_trace(workflow.id),
            self._key("main", "select"),
            workflow.machine,
            self.app.active_subagent_turns,
        )
        cached = self._trace_layout_cache
        if cached is None or cached[0] != key:
            lines = self._build_turn_trace(workflow, width, rows, idx, events)
            # Retain source references with one layout, never raw text in the table cache.
            cached = (
                key,
                rows,
                events,
                full,
                lines,
                self._trace_tool_at,
                self._trace_output_ends,
                dict(self._token_runs),
                self._trace_call_ends,
                self._trace_calls,
            )
            self._trace_layout_cache = cached
        self._trace_tool_at, self._trace_output_ends = cached[5:7]
        self._token_runs.update(cached[7])
        self._trace_call_ends = cached[8]
        self._trace_calls = cached[9]
        if self.app._trace_selected_call is None and self._trace_calls:
            self.app._trace_selected_call = next(iter(self._trace_calls))
        return cached[4]

    def _build_turn_trace(
        self, workflow: Workflow, width: int, rows, idx: int, events
    ) -> list[str]:
        self._trace_tool_at = {}
        self._trace_output_ends = []
        self._trace_call_ends = []
        self._trace_calls = {}
        siblings = self.app.drilled_turn_indices()
        if idx not in siblings:
            return []
        row = rows[idx]
        cost = self.turn_costs([row])[0]
        remote = self.app.remote_trace_reader(workflow.id) is not None
        loading = self.app._trace_loading is not None
        supports_trace = True if loading else self.app.session_supports_trace(workflow.id)
        full_events = self.app._trace_full[2] if self.app._trace_full is not None else None
        layout = turns_view.build_turn_trace(
            rows=rows,
            index=idx,
            siblings=siblings,
            events=events,
            width=width,
            cost=cost,
            glyphs=self.box_glyphs(),
            colored=self._token_series_ok,
            scoped=self.app.active_subagent_turns,
            remote_machine=workflow.machine if remote else None,
            loading=loading,
            expanded=self.app.trace_expanded,
            open_outputs=frozenset(self.app._trace_open_outputs),
            full_events=full_events,
            select_key=self._key("main", "select"),
            supports_trace=supports_trace,
            unavailable_reason=(
                self.app.trace_unavailable_reason(workflow.id)
                if not loading and not supports_trace
                else None
            ),
            remote_error=self.app._remote_trace_error,
            records_reasoning=(
                True if loading else self.app.session_records_reasoning(workflow.id)
            ),
        )
        self._trace_tool_at = layout.tool_lines
        self._trace_output_ends = layout.output_ends
        self._trace_call_ends = layout.call_ends
        self._trace_calls = {
            line.event: (call_label(events[line.event]), index - 2)
            for index, line in enumerate(layout.lines)
            if isinstance(line, TraceLine)
            and line.role in ("tool", "error")
            and line.event is not None
        }
        self._token_runs.update(layout.token_runs)
        return layout.lines

    def trace_output_target(self) -> int | None:
        """Expansion and copying always address the same explicitly selected call."""
        target = self.trace_call_target()
        return target if any(event == target for _end, event in self._trace_output_ends) else None

    def trace_call_target(self) -> int | None:
        """Scrolling never changes the selected call."""
        target = self.app._trace_selected_call
        return target if target in self._trace_calls else None

    def detail_turn_drill(self, workflow: Workflow, width: int) -> list[str]:
        """Render one prompt's full text, totals, and turns."""
        rows = self.reader_turn_rows(workflow.id)
        if not rows:
            return []
        i = self.app.active_turn_drill
        if not isinstance(i, int) or not 0 <= i < len(self.app.turn_runs(workflow.id)):
            return []
        if self.app.active_trace_drill is not None:
            # Clear FIRST: draw_detail lays a turnline region over whatever this returns,
            # so keeping the drill's map would make the trace's prose clickable and
            # highlight a line that is no longer a row.
            self._turn_header_at = {}
            self._turn_cursor_line = None
            traced = self.detail_turn_trace(workflow, width)
            if traced:
                return traced
            self.app.trace_drill = None
        costs = self.turn_costs(rows)
        groups = self.turn_group_rows(rows, costs)
        self._turn_header_at = {}
        self._turn_cursor_line = None
        layout = turns_view.build_turn_drill(
            rows=rows,
            costs=costs,
            groups=groups,
            drill=i,
            width=width,
            context_curve=self.session_supports_context_curve(workflow.id),
            traceable=self.app.session_supports_trace(workflow.id),
            scoped=self.app.active_subagent_turns,
            glyphs=self.box_glyphs(),
            colored=self._token_series_ok,
        )
        self._box_headers.update(layout.box_headers)
        self._turn_header_at = layout.row_map
        self._token_runs.update(layout.token_runs)
        self._turn_cursor_line = layout.cursor_lines.get(self.app._trace_cursor)
        return layout.lines

    @staticmethod
    def turn_group_rows(rows, costs):
        return turns_view.turn_group_rows(rows, costs)

    @staticmethod
    def _turn_metric_strips(
        rows, costs, width: int, context_curve: bool, *, unit: str = "turn", first_index: int = 1
    ) -> list[str]:
        return turns_view.turn_metric_strips(
            rows, costs, width, context_curve, unit=unit, first_index=first_index
        )

    def detail_turns(self, workflow: Workflow, width: int) -> list[str]:
        # Only the current table layout is retained. Turn rows are immutable snapshots
        # until reload; keeping their reference also prevents id reuse after replacement.
        # Traces have scroll-dependent output markers and their own content lifetime.
        scoped = self.app.active_subagent_turns
        if (
            (scoped and (self.app._subagent_turn_rows is None or self.app._subagent_turns_error))
            or (not scoped and not self.session_supports_turns(workflow.id))
            or self.app.active_trace_drill is not None
        ):
            self._turn_header_at = {}
            self._turn_cursor_line = None
            return self._build_turns(workflow, width)
        rows = self.reader_turn_rows(workflow.id)
        drill = self.app.active_turn_drill
        key = (
            workflow.id,
            id(rows),
            len(rows),
            width,
            drill,
            self.show_api_prices,
            self.store.demo,
            self.session_supports_context_curve(workflow.id),
            self.session_supports_trace(workflow.id),
            unicode_screen(),
            scoped,
            self.app.subagent_expanded if scoped else False,
            self.app.subagent_prompt_text() if scoped else None,
            self._key("main", "trace_expand") if scoped else None,
            self.whatif_model if scoped else None,
        )
        cached = self._turn_layout_cache
        if cached is None or cached[0] != key:
            self._turn_header_at = {}
            self._turn_cursor_line = None
            lines = self._build_turns(workflow, width)
            headers = {line for line in lines if line in self._box_headers}
            cursor_lines = {ordinal: line for line, ordinal in self._turn_header_at.items()}
            cached = (
                key,
                rows,
                lines,
                headers,
                self._turn_header_at,
                cursor_lines,
                dict(self._token_runs),
            )
            self._turn_layout_cache = cached
        _, _, lines, headers, self._turn_header_at, cursor_lines, token_runs = cached
        # draw() clears paint metadata each frame; selection is deliberately not cached.
        self._box_headers.update(headers)
        self._token_runs.update(token_runs)
        cursor = self.app._trace_cursor if self.app.reading_turn_list else self.app._turn_cursor
        self._turn_cursor_line = cursor_lines.get(cursor)
        return lines

    def _build_turns(self, workflow: Workflow, width: int) -> list[str]:
        scoped = self.app.active_subagent_turns
        label = "Execution turns" if scoped else "Turns"
        if scoped:
            if self.app.active_trace_drill is not None:
                traced = self.detail_turn_trace(workflow, width)
                if traced:
                    return traced
            rows = self.reader_turn_rows(workflow.id)
            nodes = self.session_node_rows(workflow.id)
            node = self._priced_nodes([nodes[self.app.active_subagent_drill]])[0]
            status = self.app._subagent_turns_error
            if self.app._subagent_turn_rows is None:
                status = "Loading execution turns..."
            layout = turns_view.build_execution_turns(
                node=node,
                rows=rows,
                costs=self.turn_costs(rows),
                prompt=self.app.subagent_prompt_text(),
                width=width,
                glyphs=self.box_glyphs(),
                expanded=self.app.subagent_expanded,
                expand_key=self._key("main", "trace_expand"),
                status=status,
            )
            self._box_headers.update(layout.box_headers)
            self._turn_header_at = layout.row_map
            self._turn_cursor_line = layout.cursor_lines.get(self.app._trace_cursor)
            lines = layout.lines
            if self.app.subagent_expanded:
                lines += [""] + self._subagent_detail(node, nodes, width, include_intro=False)
            return lines
        elif not self.session_supports_turns(workflow.id):
            return [
                "# Turns",
                "This session's source records no per-turn usage.",
            ]
        rows = self.reader_turn_rows(workflow.id)
        if not rows:
            scope = "execution" if scoped else "session"
            return [f"# {label}", f"No turns recorded for this {scope}."]
        if self.app.active_turn_drill is not None:
            drilled = self.detail_turn_drill(workflow, width)
            if drilled:
                return drilled
            self.app.turn_drill = None
        costs = self.turn_costs(rows)
        curve = self.session_supports_context_curve(workflow.id)
        layout = turns_view.build_turns(
            rows=rows,
            costs=costs,
            width=width,
            compactions=util_ops.context_compactions(rows) if curve else {},
            cache_events=(
                pricing_ops.cache_misses(rows)
                if self.session_supports_cache_misses(workflow.id)
                else ()
            ),
            scoped=scoped,
            glyphs=self.box_glyphs(),
        )
        self._box_headers.update(layout.box_headers)
        self._turn_header_at = layout.row_map
        self._token_runs.update(layout.token_runs)
        self._turn_cursor_line = layout.cursor_lines.get(self.app._turn_cursor)
        return layout.lines

    # Fixed chart height and right-aligned y-axis gutter.
    _CTX_CHART_ROWS = 9
    _CTX_GUTTER = 8

    # Negative sentinel keeps compaction markers distinct from nonnegative heat levels.
    _CTX_MARK = -1

    @staticmethod
    def _ctx_heat_level(value: float, window: int) -> int:
        frac = value / window if window > 0 else 0.0
        return max(0, min(PRICE_HEAT_LEVELS - 1, int(frac * PRICE_HEAT_LEVELS)))

    @staticmethod
    def _turn_dt(row: dict) -> datetime | None:
        # Local naive timestamps make DST-crossing display durations approximate. They do
        # not affect accounting; malformed or absent times simply omit enrichments.
        try:
            return datetime.strptime((row.get("time") or "")[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None

    @staticmethod
    def _ctx_clock(row: dict, multiday: bool) -> str:
        t = row.get("time") or ""
        return t[5:16] if multiday else t[11:16]

    def detail_context(self, workflow: Workflow, width: int) -> list[str]:
        # Measured context is input + cacheRead + cacheWrite per main-thread turn.
        # Composition is an optional chars/4 estimate; unlogged system/tool schemas can
        # only appear as part of the measured first-turn baseline.
        self._ctx_line_heat: dict[int, int] = {}
        rows = self.session_turn_rows(workflow.id)
        main = [r for r in rows if not r.get("depth")]
        pts = [(r, context_size(r)) for r in main]
        pts = [(r, v) for r, v in pts if v > 0]
        if not pts:
            return ["# Context", "No per-turn context usage recorded for this session."]
        vals = [v for _r, v in pts]
        n = len(vals)
        model = pts[-1][0]["model_name"]
        window = row_context_window(pts[-1][0])
        final, peakv, start = vals[-1], max(vals), vals[0]
        peak_i = vals.index(peakv)
        peak_at = peak_i + 1
        # Peak percentage uses its turn's model window. Heat rows have one attribute per
        # line, so mixed-model charts scale to the final window and disclose that choice.
        peak_window = row_context_window(pts[peak_i][0])
        windows = {row_context_window(r) for r, _v in pts}
        # Apply the shared compaction rule to this filtered series so indices match chart columns.
        comps = [
            (j, vals[j - 1], vals[j])
            for j in range(1, n)
            if vals[j - 1] > CONTEXT_COMPACT_FLOOR and vals[j] < vals[j - 1] * CONTEXT_COMPACT_RATIO
        ]
        freed = sum(before - after for _j, before, after in comps)

        lines = [
            f"# Context — {shorten(model, max(16, width - 24))} · {human_tokens(window)} window"
        ]
        bar = cost_bar(final, window, 22)
        lines.append(f"  end  {human_tokens(final):>7}  ▕{bar}▏ {pct(final, window)} of the window")
        self._ctx_line_heat[len(lines) - 1] = self._ctx_heat_level(final, window)
        lines.append(
            f"  peak {human_tokens(peakv):>7}  ({pct(peakv, peak_window)}) at turn {peak_at} · "
            f"session start {human_tokens(start)} · {n} turns"
        )
        # Color peak against its own model window.
        self._ctx_line_heat[len(lines) - 1] = self._ctx_heat_level(peakv, peak_window)
        start_dt, end_dt = self._turn_dt(pts[0][0]), self._turn_dt(pts[-1][0])
        elapsed = (end_dt - start_dt).total_seconds() if start_dt and end_dt else 0.0
        multiday = bool(start_dt and end_dt and start_dt.date() != end_dt.date())
        spent = workflow.total_cost
        if spent > 0:
            rate = f" · ~{money(spent / (elapsed / 3600))}/h" if elapsed >= 60 else ""
            lines.append(f"  spent {money(spent):>8}  ~{money(spent / n)}/turn{rate}")
        if elapsed >= 1:
            lines.append(
                f"  over  {human_duration(elapsed):>8}  "
                f"{self._ctx_clock(pts[0][0], multiday)} → {self._ctx_clock(pts[-1][0], multiday)}"
            )
        if comps:
            lines.append(
                f"  compacted {len(comps)}× — freed ~{human_tokens(freed)} of context along the way"
            )
            self._ctx_line_heat[len(lines) - 1] = self._CTX_MARK
        if len(windows) > 1:
            lines.append(
                "! this session switched between models with different windows — the "
                f"chart and heat scale to the last one ({human_tokens(window)})"
            )
        lines.append("")

        # Bucket by max when turns outgrow the pane, preserving peaks and compactions.
        gut, chart_h = self._CTX_GUTTER, self._CTX_CHART_ROWS
        plot_w = max(10, width - gut - 1)
        rep = max(1, min(4, plot_w // n))
        cols = min(plot_w, n * rep)
        ymax = float(peakv)

        def bucket(c: int) -> int:
            lo = c * n // cols
            hi = max(lo + 1, (c + 1) * n // cols)
            return max(vals[lo:hi])

        colv = [bucket(c) for c in range(cols)]
        if comps:
            marker = [" "] * cols
            for j, _b, _a in comps:
                marker[min(cols - 1, j * cols // n)] = "▼"
            lines.append(" " * (gut + 1) + "".join(marker))
            self._ctx_line_heat[len(lines) - 1] = self._CTX_MARK
        for r in range(chart_h):
            cells = []
            for c in range(cols):
                eighths = round(colv[c] / ymax * chart_h * 8)
                filled = max(0, min(8, eighths - (chart_h - 1 - r) * 8))
                cells.append("█" if filled >= 8 else BLOCKS_UP[filled])
            if r == 0:
                ylab = human_tokens(int(ymax))
            elif r == chart_h // 2:
                ylab = human_tokens(int(ymax * (chart_h - chart_h // 2) / chart_h))
            else:
                ylab = ""
            axis = "┤" if ylab else "│"
            lines.append(f"{ylab:>{gut}}{axis}" + "".join(cells))
            band_mid = ymax * (chart_h - r - 0.5) / chart_h
            self._ctx_line_heat[len(lines) - 1] = self._ctx_heat_level(band_mid, window)
        lines.append(" " * gut + "└" + "─" * cols)
        # Add edge clocks only when they fit without obscuring turn indices.
        sc, ec = self._ctx_clock(pts[0][0], multiday), self._ctx_clock(pts[-1][0], multiday)
        xl = f"turn 1 · {sc}" if sc else "turn 1"
        xr = f"{ec} · turn {n}" if ec else str(n)
        if len(xl) + len(xr) + 1 > cols:
            xl, xr = "turn 1", str(n)
        lines.append(" " * (gut + 1) + xl + " " * max(1, cols - len(xl) - len(xr)) + xr)
        for j, before, after in comps[:4]:
            ct = self._turn_dt(pts[j][0])
            when = self._ctx_clock(pts[j][0], multiday)
            into = (
                f" (+{human_duration((ct - start_dt).total_seconds())})" if ct and start_dt else ""
            )
            lines.append(
                f"  ▼ turn {j + 1} · {when}{into} — {human_tokens(before)} → {human_tokens(after)}"
            )
            self._ctx_line_heat[len(lines) - 1] = self._CTX_MARK
        if len(comps) > 4:
            lines.append(f"  ▼ … and {len(comps) - 4} more")
            self._ctx_line_heat[len(lines) - 1] = self._CTX_MARK

        comp_rows = (
            self.session_context_rows(workflow.id)
            if self.session_supports_context(workflow.id)
            else []
        )
        if comp_rows:
            snapshot = all(cr.get("basis") == "reported_snapshot" for cr in comp_rows)
            approx = "" if snapshot else "~"
            by_cat: dict[str, list[dict]] = {}
            for cr in comp_rows:
                by_cat.setdefault(cr["category"], []).append(cr)
            cats = sorted(
                by_cat.items(), key=lambda kv: sum(x["est_tokens"] for x in kv[1]), reverse=True
            )
            total_est = sum(cr["est_tokens"] for cr in comp_rows)
            top = sum(x["est_tokens"] for x in cats[0][1])
            # Keep category width three cells wider than its indented kind rows.
            kw = max(19, min(34, width - 62))
            cw = kw + 3
            heading = "Reported context snapshot" if snapshot else "What filled it"
            suffix = "tokens" if snapshot else "of content sent"
            lines += ["", f"# {heading} — {approx}{human_tokens(total_est)} {suffix}"]
            for cat, crs in cats:
                ctot = sum(x["est_tokens"] for x in crs)
                ccount = sum(x["count"] for x in crs)
                cbar = cost_bar(ctot, top, 12)
                lines.append(
                    f"  {pad(cat, cw)} {ccount:>6}× {approx + human_tokens(ctot):>8}  "
                    f"▕{cbar}▏ {pct(ctot, total_est):>4}"
                )
                kinds = sorted(
                    (x for x in crs if x["kind"]), key=lambda x: x["est_tokens"], reverse=True
                )
                for x in kinds[:6]:
                    lines.append(
                        f"    · {pad(shorten(x['kind'], kw), kw)} {x['count']:>5}× "
                        f"{approx + human_tokens(x['est_tokens']):>8}  {pct(x['est_tokens'], total_est):>17}"
                    )
                if len(kinds) > 6:
                    rest = sum(x["est_tokens"] for x in kinds[6:])
                    lines.append(
                        f"    · {pad(f'… {len(kinds) - 6} more', kw)} {'':>5}  "
                        f"{approx + human_tokens(rest):>8}  {pct(rest, total_est):>17}"
                    )
            if not snapshot:
                lines.append(
                    f"  {pad('fixed overhead', cw)} {'':>6}  {human_tokens(start):>8}  "
                    "measured at turn 1 (system prompt + tools + first prompt)"
                )

        lines += [
            "",
            "· Measured per-turn prompt tokens; green → red = window fullness. Subagents excluded.",
        ]
        if comp_rows:
            lines.append(
                "· Snapshot sizes reported by the harness at shutdown; separate from per-call usage."
                if snapshot
                else "· What-filled-it is a ~chars/4 estimate of everything sent, compacted or not."
            )
        return lines

    def help_sections(self) -> list[tuple[str, list]]:
        # What the `?` overlay lists, straight off the keymap table: the keys that work
        # HERE (this view, this tab, this overlay) first, then how to move, then the
        # globals. draw_footer reads the same table, so the two can't disagree about
        # what is available.
        return keymap.sections(self.app)

    # No prose block here any more. A keymap lists keys; what a $0.00 means is a fact
    # about the numbers, and it is already said where the numbers are (unpriced_hint,
    # under the tables that carry them) and in full in docs/keys.md. A paragraph nobody
    # reads is worse than no paragraph -- it makes the panel scroll.

    def help_lines(self, inner_w: int) -> list[list[tuple[int, str, int]]]:
        # The key list as paint-ready segment lists ([(dx, text, attr), …] per line, a
        # blank line being []), laid out inside a panel `inner_w` wide. One short line
        # per key, keys right-aligned in their own column (lazygit's shape) so the eye
        # runs down the keys and stops at the one it wants -- anything that needs a
        # paragraph belongs in docs/keys.md, not here.
        sections = self.help_sections()
        key_w = max(
            (display_width(e.label(self.app)) for _t, rows in sections for e in rows), default=9
        )
        desc_x = key_w + 2

        head = curses.color_pair(6) | curses.A_BOLD
        rule = curses.color_pair(4)
        key_attr = curses.color_pair(2) | curses.A_BOLD

        lines: list[list[tuple[int, str, int]]] = []
        for title, rows in sections:
            # Centered section title with a rule filling both sides.
            label = f" {title} "
            label_w = display_width(label)
            left = max(1, (inner_w - label_w) // 2)
            lines.append(
                [
                    (0, "─" * left, rule),
                    (left, label, head),
                    (left + label_w, "─" * max(0, inner_w - left - label_w), rule),
                ]
            )
            for entry in rows:
                keys = entry.label(self.app)
                lines.append(
                    [
                        (key_w - display_width(keys), keys, key_attr),
                        (desc_x, shorten(entry.text(self.app), max(8, inner_w - desc_x)), 0),
                    ]
                )
            lines.append([])
        if lines and not lines[-1]:
            lines.pop()  # no trailing blank inside the panel
        return lines

    def help_width(self) -> int:
        # Sized to the longest line it has to print -- the panel is as big as the keys
        # need and no bigger.
        sections = self.help_sections()
        key_w = max(
            (display_width(e.label(self.app)) for _t, rows in sections for e in rows), default=9
        )
        desc = max(
            (display_width(e.text(self.app)) for _t, rows in sections for e in rows), default=20
        )
        titles = max((display_width(t) + 4 for t, _rows in sections), default=12)
        return max(key_w + 2 + desc, titles, 52)

    def draw_help(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        # A panel, not a view: it floats centered over whatever is behind it (draw()
        # paints the body first), sized to its own content -- a full-screen box holding
        # six lines is what a manual looks like, not a cheat sheet.
        inner_w = max(20, min(self.help_width(), width - 8))
        lines = self.help_lines(inner_w)
        workspace = (
            self.app.conversation_search if keymap.in_conversation_search(self.app) else None
        )
        pager = workspace or self.app
        layout = pager_layout(
            top=y,
            bottom=bottom,
            width=width,
            inner_width=inner_w,
            horizontal_chrome=4,
            total_rows=len(lines),
            scroll=pager.help_scroll,
            content_sized=True,
        )
        box_y, box_x, box_h, box_w = layout.y, layout.x, layout.height, layout.width

        # Clear the footprint first (draw_modal's rule) so the view behind doesn't bleed
        # through the gaps between segments.
        for row in range(box_y, box_y + box_h):
            self.write(stdscr, row, box_x, " " * box_w)
        self.box(
            stdscr,
            box_y,
            box_x,
            box_h,
            box_w,
            f"Keys · v{__version__}",
            active=True,
        )

        visible = layout.viewport.visible
        if workspace is not None:
            workspace.help_page_size = visible
        scroll = layout.viewport.offset
        pager.help_scroll = scroll
        for offset, segments in enumerate(lines[scroll : scroll + visible]):
            row_y = box_y + 1 + offset
            for dx, text, attr in segments:
                self.write(stdscr, row_y, box_x + 2 + dx, text, attr)
        self._paint_scrollbar(stdscr, box_y + 1, box_x + box_w - 1, len(lines), visible, scroll)
        scroll_keys = self._keys("help", "down", "up")
        self.draw_buttons(
            stdscr,
            box_y + box_h - 1,
            box_x + 2,
            box_w - 4,
            buttons=[self._button("help", "close", "Close", primary=True)],
            # Only a clipped page has anything to scroll.
            status=[f"{scroll_keys} scroll" if len(lines) > visible and scroll_keys else ""],
        )

    def whats_new_lines(self, inner_w: int) -> list[list[tuple[int, str, int]]]:
        notes = self.app.whats_new_notes
        accent = curses.color_pair(6)
        muted = curses.color_pair(4)
        bold = curses.A_BOLD
        lines: list[list[tuple[int, str, int]]] = []

        def text_rows(text: str, attr: int = 0, indent: int = 0) -> None:
            room = max(8, inner_w - indent)
            for part in wrap_cells(text, room) or [""]:
                lines.append([(indent, part, attr)] if part else [])

        if not notes:
            text_rows("Release highlights are unavailable in this installation.", bold)
            text_rows("Open the official releases page for the published notes.")
            lines.append([])
            text_rows(RELEASES_URL, accent)
            return lines

        for section in notes["sections"]:
            if lines:
                lines.append([])
            title = section["title"]
            rule_x = len(title) + 2
            lines.append(
                [
                    (0, title, accent | bold),
                    (rule_x, ("─" if unicode_screen() else "-") * (inner_w - rule_x), muted),
                ]
            )
            for item in section["items"]:
                availability = item.get("availability", "both")
                suffix = f" ({availability.upper()})" if availability != "both" else ""
                parts = wrap_cells(item["text"] + suffix, inner_w - 2)
                for index, part in enumerate(parts):
                    lines.append([(0, "·" if index == 0 else " ", muted), (2, part, 0)])
                hint = item.get("hint")
                if hint:
                    binding = hint.get("binding")
                    key = (
                        self.app.keymap.label(binding["context"], binding["action"])
                        if binding
                        else ""
                    )
                    text_rows(f"{key}  {hint['text']}" if key else hint["text"], muted, 4)
        return lines

    def draw_whats_new(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        inner_w = max(20, min(72, width - 8))
        lines = self.whats_new_lines(inner_w)
        layout = pager_layout(
            top=y,
            bottom=bottom,
            width=width,
            inner_width=inner_w,
            horizontal_chrome=6,
            total_rows=len(lines),
            scroll=self.app.whats_new_scroll,
            content_sized=False,
            center_vertical=False,
        )
        box_y, box_x, box_h, box_w = layout.y, layout.x, layout.height, layout.width
        for row in range(box_y, box_y + box_h):
            self.write(stdscr, row, box_x, " " * box_w)
        viewed_version = (self.app.whats_new_notes or {}).get("version", self.app.whats_new_version)
        title = f"What's New · v{viewed_version}"
        border = curses.color_pair(6) | curses.A_BOLD
        self.draw_frame(stdscr, box_y, box_x, box_h, box_w, border)
        label = f" {shorten(title, box_w - 6)} "
        self.write(stdscr, box_y, box_x + (box_w - display_width(label)) // 2, label, border)
        visible = layout.viewport.visible
        scroll = layout.viewport.offset
        self.app.whats_new_scroll = scroll
        for offset, segments in enumerate(lines[scroll : scroll + visible]):
            row_y = box_y + 1 + offset
            for dx, text, attr in segments:
                self.write(stdscr, row_y, box_x + 3 + dx, text, attr)
        self._paint_scrollbar(stdscr, box_y + 1, box_x + box_w - 1, len(lines), visible, scroll)
        scroll_keys = self._keys("whats-new", "down", "up")
        history = len(self.app.whats_new_history)
        position = f"{self.app.whats_new_index + 1}/{history}" if history else ""
        index = self.app.whats_new_index
        # Newer/Older keep their places at either end of the history, greyed out.
        self.draw_buttons(
            stdscr,
            box_y + box_h - 1,
            box_x + 2,
            box_w - 4,
            buttons=[
                self._button("whats-new", "newer", "Newer", index > 0),
                self._button("whats-new", "older", "Older", index + 1 < history),
                self._button("whats-new", "open_release", "Full release"),
                self._button("whats-new", "close", "Close"),
            ],
            status=[
                f"{scroll_keys} scroll" if len(lines) > visible and scroll_keys else "",
                position,
            ],
        )

    def _price_source_description(self) -> str:
        # Catalog metadata remains a pricing lookup; the view only receives display text.
        meta = price_source_meta()
        if meta:
            kind = "refreshed" if meta.get("kind") == "cache" else "bundled"
            return f"models.dev {(meta.get('fetched_at') or '?')[:10]} ({kind})"
        return "no models.dev catalog — fallback rates"

    def price_intro_lines(self) -> list[str]:
        return list(
            price_view.intro_lines(self._price_source_description(), self.app.price_token_mix())
        )

    def _price_eff_cell(self, entry) -> str:
        return price_view.eff_cell(entry)

    def _price_use_cell(self, entry, peak: float) -> str:
        return price_view.use_cell(entry, peak)

    def _price_raw_cells(self, entry) -> list[str]:
        return price_view.raw_cells(entry)

    def _price_core_text(self, entry, namew: int, peak: float) -> str:
        return price_view.core_text(entry, namew, peak)

    def _price_header(self, namew: int) -> str:
        return price_view.header_text(
            namew,
            self.app.prices_sort,
            self.sort_descending(self.app.prices_sort, self.app.prices_sort_reverse),
        )

    def _price_column_ranges(self, entries) -> list[tuple[float, float] | None]:
        return price_view.column_ranges(entries)

    def _price_heat_level(self, value: float, rng: tuple[float, float] | None) -> int | None:
        return price_view.heat_level(value, rng)

    def price_table_lines(self, width: int) -> list[str]:
        entries = self.priced_model_entries()
        return price_view.table_lines(
            entries,
            source=self._price_source_description(),
            token_mix=self.app.price_token_mix(),
            view=self.app.prices_view,
            sort=self.app.prices_sort,
            descending=self.sort_descending(self.app.prices_sort, self.app.prices_sort_reverse),
            query=self.query,
            width=width,
        )

    def draw_prices(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        # Reference overlay (toggled with P) so the rates behind the "$" what-if
        # number are visible. Laid out by the active view (p cycles by vendor / by
        # provider / flat); j/k moves a cursor over models, Enter drills into sessions.
        if self.app.prices_model is not None:
            self.draw_price_sessions(stdscr, y, bottom, width)
            return
        # Trends-style chrome: a plain box title, the view modes as clickable tabs
        # (h/l or a click switches, p still cycles) centered in a rule, and one dim
        # context line -- everything else is table. The keys live in the keybar.
        self.box(stdscr, y, 0, bottom - y, width, "Model prices", active=True)
        labels = tuple(label for _key, label in self.app.prices_views)
        keys = [key for key, _label in self.app.prices_views]
        active = keys.index(self.app.prices_view) if self.app.prices_view in keys else 0
        self.draw_tabs(stdscr, y + 1, 1, width - 2, labels, active, kind="pricetab", rule=True)
        inner_w = width - 4
        entries = self.priced_model_entries()
        source = self._price_source_description()
        token_mix = self.app.price_token_mix()
        top = y + 3
        head_y = top + 2
        list_top = head_y + 1
        visible = max(1, bottom - list_top - 1)
        layout = price_view.table_layout(
            entries,
            source=source,
            token_mix=token_mix,
            view=self.app.prices_view,
            sort=self.app.prices_sort,
            descending=self.sort_descending(self.app.prices_sort, self.app.prices_sort_reverse),
            query=self.query,
            width=inner_w,
            selection=self.app.prices_index,
            scroll=self.app.prices_scroll,
            visible=visible,
        )
        for offset, line in enumerate(layout.intro):
            self.write(
                stdscr, top + offset, 2, shorten(line, inner_w), curses.color_pair(1) | curses.A_DIM
            )
        if layout.empty_message:
            self.write(stdscr, head_y, 2, shorten(layout.empty_message, inner_w))
            return
        self.app.prices_index = layout.selected_index
        self.app.prices_scroll = layout.scroll
        self._paint_box_header(stdscr, head_y, 2, layout.header, inner_w)
        for span in layout.sort_spans:
            self.sort_regions.append(
                (head_y, 2 + span.start, 2 + span.start + span.width - 1, span.key, "prices")
            )
        for offset, row in enumerate(layout.rows):
            row_y = list_top + offset
            if row.kind == "header":
                self.write(stdscr, row_y, 2, row.text, curses.color_pair(6) | curses.A_BOLD)
                continue
            selected = row.selected
            attr = curses.A_REVERSE | curses.A_BOLD if selected else curses.A_NORMAL
            self.write(stdscr, row_y, 2, row.text, attr)
            if row.entry_index is not None:
                self.regions.append(("pricerow", row_y, 2, width - 3, row.entry_index))
            if selected:
                self.write_selected_bars(stdscr, row_y, 2, row.text)
            for span in row.spans:
                if span.role == "muted":
                    style = curses.color_pair(1) | curses.A_DIM
                elif span.role == "heat":
                    style = curses.color_pair(PRICE_HEAT_BASE_PAIR + span.level) | curses.A_BOLD
                elif span.role == "normal":
                    style = curses.A_NORMAL
                elif span.role == "selected":
                    style = attr
                else:
                    continue
                self.write(stdscr, row_y, 2 + span.start, span.text, style)
        self._paint_scrollbar(
            stdscr, list_top, width - 1, layout.total_rows, visible, layout.scroll
        )

    def price_card_lines(self) -> list[str]:
        """The drilled row's model card, or nothing when the drill came from elsewhere."""
        # The drill's own row, checked by the name it was opened under: a refresh may
        # pick another alias spelling to represent the same rebuilt row.
        captured = self.app.prices_entry
        if captured is None or captured.bare != self.app.prices_model:
            return []
        entry = self.app.drilled_price_entry() or captured
        tiers = (entry.card or {}).get("tiers")
        route = entry.group if self.app.prices_view == "provider" else None
        return price_view.card_lines(
            entry,
            context_window=model_context_window(entry.bare),
            exposure=self.app.price_tier_exposure(entry.canon, route) if tiers else None,
            cheapest=self.app.price_cheapest_route(entry),
        )

    def price_session_lines(self, model: str, width: int) -> list[str]:
        card = self.price_card_lines()
        rows = [
            price_view.PriceSessionEntry(
                workflow.created_at,
                cost,
                tokens,
                f"{self.src_col(workflow)}{self.session_marks(workflow)}{self.titled(workflow)}",
            )
            for workflow, cost, tokens in self.price_model_sessions(model)
        ]
        body = price_view.session_lines(rows, model, self.src_col())
        return [*card, "", *body] if card else body

    def draw_price_sessions(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        # The P overlay's per-model drill-in (Enter on a model). The subtotal +
        # column header stay pinned; only the session rows scroll. Esc backs out to
        # the model list; a close key shuts the overlay.
        model = self.app.prices_model
        self.box(
            stdscr,
            y,
            0,
            bottom - y,
            width,
            f"Model prices · {shorten(model, max(8, width - 30))}",
            active=True,
        )
        hint = (
            f"{self._keys('prices.sessions', 'down', 'up')} scroll · "
            f"{self._key('prices.sessions', 'back')} back · "
            f"{self._key('prices.sessions', 'close')} closes"
        )
        self.write(stdscr, y + 1, width - len(hint) - 2, hint, curses.color_pair(4))
        inner_w = width - 4
        top = y + 2
        card = self.price_card_lines()
        if card and bottom - top > len(card) + 4:
            label_w = price_view.CARD_LABEL_W
            for offset, line in enumerate(card):
                label, rest = line[:label_w], line[label_w:]
                self.write(
                    stdscr,
                    top + offset,
                    2,
                    shorten(label, inner_w),
                    curses.color_pair(1) | curses.A_DIM,
                )
                if inner_w > label_w:
                    self.write(stdscr, top + offset, 2 + label_w, shorten(rest, inner_w - label_w))
            top += len(card) + 1
        rows = [
            price_view.PriceSessionEntry(
                workflow.created_at,
                cost,
                tokens,
                f"{self.src_col(workflow)}{self.session_marks(workflow)}{self.titled(workflow)}",
            )
            for workflow, cost, tokens in self.price_model_sessions(model)
        ]
        list_top = top + 2
        visible = max(1, bottom - list_top - 1)
        layout = price_view.session_layout(
            rows,
            model=model,
            source_header=self.src_col(),
            scroll=self.app.prices_scroll,
            visible=visible,
        )
        if layout.empty_message:
            self.write(stdscr, top, 2, shorten(layout.empty_message, inner_w))
            return
        self.app.prices_scroll = layout.scroll
        self.write(stdscr, top, 2, shorten(layout.summary, inner_w), curses.color_pair(4))
        self._paint_box_header(stdscr, top + 1, 2, layout.header, inner_w)
        for offset, line in enumerate(layout.rows):
            self.write_rich(stdscr, list_top + offset, 2, shorten(line, inner_w))
        self._paint_scrollbar(
            stdscr, list_top, width - 1, layout.total_rows, visible, layout.scroll
        )

    # Per-kind toast styling: (colour pair, sigil, header word). Reuses the one
    # restrained palette -- slate info, green success, amber warn, red error -- so a
    # toast reads the same as the cost/alert colours everywhere else; the sigil + word
    # give a non-colour cue too.
    TOAST_STYLE = {
        kind: (pair, NOTIFICATION_STYLES[kind].sigil, NOTIFICATION_STYLES[kind].label)
        for kind, pair in (
            ("info", 4),
            ("success", 3),
            ("warn", 2),
            ("error", 5),
            ("release", 6),
        )
    }
    TOAST_WIDTH = 46  # card width the message wraps within
    TOAST_MAX_LINES = 4  # cap wrapped message lines so a card can't fill the screen

    @staticmethod
    def _wrap_notice(text: str, width: int) -> list[str]:
        return wrap_notice(text, width)

    def draw_toasts(self, stdscr: curses.window, height: int, width: int) -> None:
        # Severity belongs to the frame/title, not the message background. Release
        # announcements use the same card with extra vertical breathing room.
        if self.toast_history:
            return
        toasts = self.active_toasts()
        if not toasts:
            return
        key = self._key("main", "whats_new") or self._key("help", "whats_new")
        cards = toast_cards(
            [Notification(toast.text, toast.kind, toast.born) for toast in toasts],
            height=height,
            width=width,
            release_version=self.app.whats_new_version,
            release_key=key,
            fallback_sigil=None if unicode_screen() else "*",
            card_width=self.TOAST_WIDTH,
            max_lines=self.TOAST_MAX_LINES,
        )
        # Inside the outer frame, lift the stack one row: the first card's title sits on
        # the frame line and its message on the header's own text row.
        lift = 1 if self.oy >= 1 else 0
        cards = [replace(card, y=card.y - lift) for card in cards]
        for card in cards:
            if card.y <= 0 < card.y + card.height:
                # The header's right-hand badge runs past the card's edge; clear the
                # sliver so the card fully takes its place.
                tail = card.x + card.width
                self.write(stdscr, 0, tail, " " * max(0, width - 1 - tail))
            pair = self.TOAST_STYLE.get(card.kind, self.TOAST_STYLE["info"])[0]
            accent = curses.color_pair(pair) | curses.A_BOLD
            for dy in range(card.height):
                self.write(stdscr, card.y + dy, card.x, " " * card.width)
            self.draw_frame(stdscr, card.y, card.x, card.height, card.width, accent)
            title_attr = accent | curses.A_REVERSE if card.kind == "release" else accent
            self.write(stdscr, card.y, card.x + 2, clip(card.title, card.width - 4), title_attr)
            for dy, line in enumerate(card.lines):
                self.write(stdscr, card.y + card.padding + dy, card.x + 3, line)
            if card.shortcut:
                dy, offset, shortcut = card.shortcut
                self.write(
                    stdscr,
                    card.y + card.padding + dy,
                    card.x + 3 + offset,
                    shortcut,
                    accent | curses.A_REVERSE,
                )

    @staticmethod
    def _toast_age(seconds: float) -> str:
        return toast_age(seconds)

    def toast_history_lines(self, width: int) -> list[tuple[str, str]]:
        # Newest first, with hanging indents so complete messages remain readable
        # even when a path or error was too long for its live card.
        rows = history_rows(
            [Notification(toast.text, toast.kind, toast.born) for toast in self.app.toast_log],
            current_time=self.toast_now(),
            width=width,
            fallback_sigil=None if unicode_screen() else "*",
        )
        return [(row.text, row.kind) for row in rows]

    def draw_toast_history(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        # The `N` overlay: a pager over the notices scrollback (App.toast_log), floating
        # centered over the view like help -- but sized tall, since the log runs long.
        # Newest first; only the age/sigil gutter carries severity colour.
        # j/k/g/G/page scroll (handle_key); Esc/q/N close.
        layout = toast_history_viewport(
            [Notification(toast.text, toast.kind, toast.born) for toast in self.app.toast_log],
            current_time=self.toast_now(),
            y=y,
            bottom=bottom,
            width=width,
            scroll=self.app.toast_history_scroll,
            scroll_keys=self._keys("notices", "down", "up"),
            fallback_sigil=None if unicode_screen() else "*",
        )
        if layout is None:
            return
        for row in range(layout.y, layout.y + layout.height):
            self.write(stdscr, row, layout.x, " " * layout.width)
        self.box(stdscr, layout.y, layout.x, layout.height, layout.width, layout.title, active=True)
        self.app.toast_history_scroll = layout.scroll
        count = len(self.app.toast_log)
        for offset, row in enumerate(layout.rows):
            pair = self.TOAST_STYLE.get(row.kind, self.TOAST_STYLE["info"])[0]
            self.write(stdscr, layout.y + 1 + offset, layout.x + 2, row.text)
            if count:
                self.write(
                    stdscr,
                    layout.y + 1 + offset,
                    layout.x + 2,
                    row.gutter,
                    curses.color_pair(pair),
                )
        self._paint_scrollbar(
            stdscr,
            layout.y + 1,
            layout.x + layout.width - 1,
            layout.total_rows,
            layout.visible_rows,
            layout.scroll,
        )
        self.draw_buttons(
            stdscr,
            layout.y + layout.height - 1,
            layout.x + 2,
            layout.width - 4,
            buttons=[self._button("notices", "close", "Close", primary=True)],
            status=[layout.scroll_hint],
        )

    @staticmethod
    def _menu_attr(style: str) -> int:
        attrs = {
            menus.NORMAL: curses.A_NORMAL,
            menus.MUTED: curses.color_pair(4),
            menus.DIM: curses.A_DIM,
            menus.SELECTED: curses.A_REVERSE | curses.A_BOLD,
            menus.NOTICE: curses.color_pair(2),
            menus.SUBTLE: curses.color_pair(1),
        }
        return attrs[style]

    def _menu_lines(self, layout: menus.MenuLayout) -> list[tuple[str, int]]:
        return [(line.text, self._menu_attr(line.style)) for line in layout.lines]

    def draw_modal(
        self,
        stdscr: curses.window,
        scr_h: int,
        scr_w: int,
        title: str,
        lines: list,
        center: bool = False,
        alert: bool = False,
        buttons: dict | None = None,
    ) -> tuple[int, int, int, int]:
        # A small centered popup box floating over the current view (cleared interior so
        # the view doesn't bleed through). `lines` is a list of (text, attr); the caller
        # styles each row (header tint, A_REVERSE for a selected entry). Alert modals use
        # the bad-role border; callers can center their rows instead of picker-aligning them.
        # Returns the box geometry (y, x, h, w) so a caller can post-paint richer rows --
        # the `w` picker lays its tier tab strip over a placeholder line this way.
        # `buttons` holds draw_buttons' left/center/right zones for the bottom border.
        content = [
            line if isinstance(line, StyledLine) else StyledLine(str(line[0]), line[1])
            for line in lines
        ]
        layout = modal_layout(
            scr_h,
            scr_w,
            title,
            content,
            center_rows=center,
            footer_width=button_bar_width(**buttons) if buttons else 0,
        )
        for row in range(layout.y, layout.y + layout.height):  # clear the footprint first
            self.write(stdscr, row, layout.x, " " * layout.width)
        if alert:
            border = curses.color_pair(5) | curses.A_BOLD
            self.draw_frame(stdscr, layout.y, layout.x, layout.height, layout.width, border)
            self.write(stdscr, layout.y, layout.title_x, layout.title, border)
        else:
            self.box(
                stdscr,
                layout.y,
                layout.x,
                layout.height,
                layout.width,
                title,
                active=True,
            )
        for row in layout.rows:
            self.write(stdscr, row.y, row.x, row.text, row.style)
        if buttons:
            bottom = layout.y + layout.height - 1
            self.draw_buttons(stdscr, bottom, layout.x + 2, layout.width - 4, **buttons)
        return layout.y, layout.x, layout.height, layout.width

    def draw_source_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        self._draw_scope_picker(stdscr, scr_h, scr_w, "source")

    def _draw_scope_picker(self, stdscr, scr_h, scr_w, kind: str) -> None:
        context = f"menu.{kind}"
        entries = self.scope_picker_entries(kind)
        index = getattr(self, f"{kind}_menu_index")
        multiple = self.scope_picker_multiple
        noun = "machine" if kind == "machine" else "harness"
        intro = {
            "source": "Browse spend recorded by:",
            "harness": "Filter harnesses across machines:",
            "machine": "Filter machines across harnesses:",
        }[kind]
        extra = []
        if multiple:
            count = sum(checked for _key, _label, checked in entries)
            intro = f"{count} selected" if count else f"Select at least one {noun}."
            extra = [
                self._button(context, "toggle", "Toggle"),
                self._button(context, "check_all", "All/none"),
            ]
        layout = menus.windowed_radio_menu(
            [
                StyledLine(" " * 20, menus.NORMAL),  # room for the post-painted, centered tabs
                StyledLine(f"{self._key(context, 'mode')} mode · {intro}", menus.MUTED),
                StyledLine("", menus.NORMAL),
            ],
            [(label, checked) for _key, label, checked in entries],
            index,
            menus.option_budget(scr_h, 13),  # chrome, headings, both more-markers
            checkboxes=multiple,
        )
        my, mx, mh, mw = self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Machines" if kind == "machine" else "Harnesses",
            self._menu_lines(layout),
            buttons=self._menu_buttons(context, "Apply", extra=extra),
        )
        if mh > 4:
            self.draw_tabs(
                stdscr,
                my + 2,
                mx + 2,
                mw - 4,
                ("Single", "Multiple"),
                int(multiple),
                kind="scopepickertab",
                center=True,
            )
        for row, option in layout.option_rows:
            if row < mh - 4:
                self.regions.append(("scopepickerrow", my + 2 + row, mx + 2, mx + mw - 3, option))

    def draw_demo_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `D` picker: a multi-check list of what --demo scrambles. Space toggles a
        # row's [x], `a` all/none, Enter applies (nothing checked = back to real data),
        # Esc cancels. A checkbox list where draw_source_menu is a radio one.
        entries = self.demo_menu_entries()
        intro = (
            "Anonymize which parts (for a shareable screen):"
            if self.demo_menu_sel
            else f"Nothing checked — {self._key('menu.demo', 'select')} shows real data again."
        )
        layout = menus.check_menu(
            intro,
            [(label, checked) for _cat, label, checked in entries],
            self.demo_menu_index,
        )
        extra = [
            self._button("menu.demo", "toggle", "Toggle"),
            self._button("menu.demo", "check_all", "All/none"),
        ]
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Demo",
            self._menu_lines(layout),
            buttons=self._menu_buttons("menu.demo", "Apply", extra=extra),
        )

    def draw_home_widget_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `e` picker on Home: a check list of its panels in display order. Space
        # shows or hides one, K/J move it, Enter keeps the new Home, Esc drops it.
        # Home behind it is drawn from the draft, so every change previews live.
        draft = self.app.home_widget_draft
        # Moves and defaults ride in the intro: a wide button bar would hide the preview.
        move = self._keys("menu.home", "move_up", "move_down")
        size = self._keys("menu.home", "narrower", "wider")
        reset = self._key("menu.home", "defaults")
        intro = " · ".join(
            filter(
                None,
                (
                    "Home, top to bottom",
                    move and f"{move} move",
                    size and f"{size} size",
                    reset and f"{reset} defaults",
                ),
            )
        )
        label_w = max(len(home_views.WIDGET_BY_KEY[slot.key].label) for slot in draft)

        def entry(slot: home_views.Slot) -> str:
            widget = home_views.WIDGET_BY_KEY[slot.key]
            mark = home_views.SIZE_MARKS.get(slot.size, slot.size)
            arrows = "‹ ›" if len(widget.sizes) > 1 else "   "  # resizable panels say so
            return f"{widget.label:<{label_w}}  {arrows[0]}{mark:^6}{arrows[2]}"

        # Thirteen panels outgrow a 24-row terminal: the list windows around the cursor.
        layout = menus.windowed_radio_menu(
            [StyledLine(intro, menus.MUTED), StyledLine("", menus.NORMAL)],
            [(slot, slot.show) for slot in draft],
            self.app.home_widget_menu_index,
            menus.option_budget(scr_h, 12),  # chrome, intro, buttons, both more-markers
            label_formatter=entry,
            checkboxes=True,
        )
        extra = [self._button("menu.home", "toggle", "Show/hide")]
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Home",
            self._menu_lines(layout),
            buttons=self._menu_buttons("menu.home", "Keep", extra=extra),
        )

    def draw_tag_suggestions(self, stdscr: curses.window, height: int, width: int) -> bool:
        """Tag completions with their scoped totals, floating just above the filter line."""
        rows = self.tag_suggestions()
        if not rows:
            return False
        box_w = max(30, min(width, 72))
        shown = min(len(rows), 8, max(1, height - 8))
        more = len(rows) - shown
        box_h = shown + 2 + (1 if more > 0 else 0)
        top = max(0, height - 2 - box_h)
        index = self.tag_suggest_index % len(rows)
        start = max(0, min(index - shown + 1, len(rows) - shown))
        for row in range(top, top + box_h):
            self.write(stdscr, row, 0, " " * box_w)
        self.box(stdscr, top, 0, box_h, box_w, "Tags", active=True)
        inner = box_w - 4
        visible = rows[start : start + shown]
        lines = tag_suggestion_lines(
            [("#untagged" if r.tag_id is None else f"#{r.label}", r) for r in visible], inner
        )
        for offset, line in enumerate(lines):
            attr = curses.A_REVERSE if start + offset == index else curses.color_pair(1)
            self.write(stdscr, top + 1 + offset, 2, line, attr)
        if more > 0:
            self.write(stdscr, top + 1 + shown, 2, f"+{more} more", curses.color_pair(4))
        return True

    def draw_tag_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        ctx = "menu.tags"
        entries = self.tag_menu_entries()
        query = self.tag_menu_query
        intro = [StyledLine(f"Search: {query}▏", menus.NORMAL)]
        if self.tag_menu in ("rename", "delete"):
            target = self._tag_maintenance
            tag_id, _revision, _document, count = target if target else ("", 0, 0, 0)
            title = "Delete tag globally?" if self.tag_menu == "delete" else "Rename tag"
            intro = [
                StyledLine(
                    f"#{self.tag_label(tag_id)} · {count} affected assignments", menus.NORMAL
                ),
                StyledLine(
                    "Includes retained missing/unloaded roots, across all dates and machines.",
                    menus.MUTED,
                ),
            ]
            if self.tag_menu == "rename":
                intro.append(StyledLine(f"New label: {query}▏", menus.NORMAL))
                intro.append(
                    StyledLine("Stable tag ID and memberships are preserved.", menus.MUTED)
                )
            else:
                intro.append(StyledLine("Removes it from every assignment.", menus.NOTICE))
        elif self.tag_menu in ("bulk_add", "bulk_remove"):
            verb = "Remove" if self.tag_menu == "bulk_remove" else "Add"
            title = f"{verb} tags · {len(self._tag_bulk_targets)} selected roots"
            intro.append(
                StyledLine(
                    "Exact captured roots, including hidden selections; unrelated tags stay.",
                    menus.MUTED,
                )
            )
            intro.append(
                StyledLine(
                    "Checks choose tags to modify; this is not membership replacement.", menus.MUTED
                )
            )
        else:
            target = self._tag_menu_target
            name = shorten(target[0].title, 40) if target else ""
            intro.append(StyledLine(f"Tags for {name}", menus.MUTED))
            title = "Session tags"
        if self.tag_menu_error:
            intro.append(StyledLine(self.tag_menu_error, menus.NOTICE))
        intro.append(StyledLine("", menus.NORMAL))
        check = self._button(ctx, "toggle", "Check")
        if self.tag_menu == "edit":
            buttons = self._menu_buttons(
                ctx,
                "Apply",
                extra=[
                    check,
                    self._button(ctx, "rename", "Rename"),
                    self._button(ctx, "delete_tag", "Delete"),
                ],
            )
        elif self.tag_menu in ("rename", "delete"):
            confirm = "Delete" if self.tag_menu == "delete" else "Rename"
            buttons = self._menu_buttons(ctx, confirm)
        else:
            buttons = self._menu_buttons(ctx, "Apply", extra=[check])
        empty = StyledLine(
            "No tags yet — type a name to create one."
            if self.tag_menu == "edit"
            else "No tags match.",
            menus.DIM,
        )

        def marker(entry) -> str:
            kind, _value, label, _checked = entry
            if kind in ("create", "invalid"):
                return f"+ {label}" if kind == "create" else f"! {label}"
            return label

        layout = menus.windowed_radio_menu(
            intro,
            [(entry, entry[3]) for entry in entries],
            self.tag_menu_index,
            menus.option_budget(scr_h, 12 + len(intro)),
            empty=empty,
            label_formatter=marker,
            checkboxes=self.tag_menu not in ("rename", "delete"),
        )
        my, mx, mh, mw = self.draw_modal(
            stdscr, scr_h, scr_w, title, self._menu_lines(layout), buttons=buttons
        )
        for line_index, option_index in layout.option_rows:
            if line_index < mh - 4:
                self.regions.append(
                    ("tag-option", my + 2 + line_index, mx + 2, mx + mw - 3, option_index)
                )

    def draw_work(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        app, ws = self.app, self.app.work_workspace
        work, ctx = app.work_items, "work"
        width, height = max(20, min(scr_w - 8, 100)), max(8, scr_h - 6)
        cost_label = "API estimate" if app.show_api_prices else "Recorded cost"
        totals = app.work_totals()

        def state_label(item) -> str:
            state = work.state(item.state_id)
            label = state.label if state else f"Unknown · {item.state_id}"
            return label + (" · archived" if item.archived else "")

        def root_lines(key: str) -> tuple[str, ...]:
            row, reason = ws.root(key), ws.root_reason(key)
            if row is None:
                return (key, reason)
            where = f"{row.source or 'unknown'} · {app.machine_of(row) or 'local'} · {row.created_at[:10]}"
            return (row.title or "(untitled)", f"{where} · {reason or 'resumable'}")

        item = ws.item()
        intro: list[str] = []
        options: list[tuple[str, ...]] = []
        selection: int | None = None
        empty = "No work items in this view."

        def bar(*actions: tuple[str, str], back: str = "Cancel", status=()) -> dict:
            # Primary actions are buttons; the rest stay muted hint lines (too many
            # for one row). Work dismisses with `back`, not the menus' `cancel`.
            pressed = [self._button(ctx, action, label) for action, label in actions]
            return {"buttons": [*pressed, self._button(ctx, "back", back)], "status": status}

        buttons = bar(("select", "Choose"))
        hint: tuple[str, ...] = ()
        if ws.dialog in ("create", "title", "next_step"):
            label = {"create": "Title", "title": "Title", "next_step": "Next step"}[ws.dialog]
            title = (
                "New work item" if ws.dialog == "create" else f"Edit · {item.title if item else ''}"
            )
            intro = wrap_cells(f"{label}: {ws.draft}▏", max(1, width - 4))
            if ws.dialog == "create" and ws.target_root:
                intro.append("The selected session is attached when you save.")
            buttons = {
                "buttons": [
                    self._button("input", "confirm", "Save"),
                    self._button("input", "cancel", "Cancel"),
                ]
            }
            empty = ""
        elif ws.dialog == "step_view" and item is not None:
            title = f"Next step · {item.title}"
            rows = wrap_cells(item.next_step or "—", max(1, width - 4))
            ws.text_scroll = min(ws.text_scroll, max(0, len(rows) - (height - 6)))
            intro = rows[ws.text_scroll : ws.text_scroll + height - 6]
            scroll = self._keys(ctx, "down", "up")
            buttons = bar(back="Close", status=[f"{scroll} scroll" if scroll else ""])
            empty = ""
        elif ws.dialog:
            title = {
                "state": "Choose state",
                "reopen": "Reopen with state",
                "assign": "Attach / move session to",
                "roots": "Attach session (all dates)",
                "resume": "Resume which session?",
                "confirm": "Confirm",
            }.get(ws.dialog, "Work")
            if ws.dialog == "confirm" and ws.pending:
                verb, dest = ws.pending
                target = work.snapshot.items.get(dest) if dest else None
                intro.append(f"{verb.capitalize()}" + (f" → {target.title}" if target else ""))
            if ws.dialog == "resume":
                intro.append("Pick the exact session; nothing is chosen for you.")
                options = [root_lines(key) for key, _ in ws.options()]
            else:
                options = [(label,) for _value, label in ws.options()]
            selection = ws.dialog_index
            empty = "Nothing to choose."
        elif ws.item_id:
            if item is None:
                title, empty = "Work item unavailable", "This item is not in the current snapshot."
            else:
                title = item.title
                t = totals.get(item.id)
                intro.append(state_label(item))
                if t is not None:
                    intro.extend(views_work.totals_lines(t, cost_label))
                intro.extend(views_work.next_step_preview(item.next_step, width - 4))
                intro.append("Linked sessions")
                keys = ws.roots()
                options = [root_lines(key) for key in keys]
                selection = keys.index(ws.root_key) if ws.root_key in keys else None
                empty = f"No linked sessions — {self._key(ctx, 'attach')} attach one."
            buttons = bar(
                ("resume", "Resume"), ("state", "State"), ("next_step", "Next step"), back="Back"
            )
            hint = (
                f"{self._key(ctx, 'attach')} attach · {self._key(ctx, 'detach')} detach · "
                f"{self._key(ctx, 'move')} move · {self._key(ctx, 'archive')} archive · "
                f"{self._key(ctx, 'note')} note",
                f"{self._key(ctx, 'title')} rename · {self._key(ctx, 'view_step')} read step · "
                f"{self._key(ctx, 'cycle_state')} cycle state · {self._key(ctx, 'reopen')} reopen",
            )
        else:
            title = f"Work · {ws.section} · all dates"
            intro.append("All dates: the accounting range never hides work.")
            if ws.query or ws.query_edit:
                intro.append(f"Search: {ws.query}" + ("▏" if ws.query_edit else ""))
            if ws.follow_scope and app.work_matching_keys() is not None:
                intro.append(
                    f"Only items with a session matching the current filters · {self._key(ctx, 'scope')} show all"
                )
            rows = ws.items()
            for row in rows:
                t = totals.get(row.id)
                time = (
                    "—"
                    if t is None or t.worked_seconds is None
                    else human_duration(t.worked_seconds)
                )
                cost = "—" if t is None or t.cost is None else money(t.cost)
                linked = t.linked if t is not None else 0
                options.append(
                    (
                        f"{row.title}  [{state_label(row)}]",
                        f"{linked} sessions · Agent time {time} · {cost_label} {cost}",
                    )
                )
            ids = [row.id for row in rows]
            selection = ids.index(ws.selected_id) if ws.selected_id in ids else None
            empty = f"No {ws.section} items. {self._key(ctx, 'create')} creates one."
            buttons = bar(("create", "New"), ("filter", "Search"), ("select", "Open"), back="Close")
            hint = (
                f"{self._keys(ctx, 'section_prev', 'section_next')} section · "
                f"{self._key(ctx, 'scope')} follow filters · {self._key(ctx, 'show_ignored')} ignored · "
                f"{self._key(ctx, 'reload')} reload · {self._key(ctx, 'api_prices')} cost mode",
            )
        if app.org_active:
            title = "ORG · " + title
        if not ws.dialog and not ws.query_edit:
            toggle = self._key("org", "toggle") if app.org_available else ""
            mode_hint = (
                f"{toggle} {'leave ORG' if app.org_active else 'Org mode'} · " if toggle else ""
            )
            hint = (mode_hint + f"{self._key('main', 'help')} help",) + hint
        layout = views_work.work_layout(
            intro, options, selection, list(hint), ws.error, width - 4, height, empty=empty
        )
        my, mx, mh, mw = self.draw_modal(
            stdscr, scr_h, scr_w, title, self._menu_lines(layout), buttons=buttons
        )
        for line_index, option_index in layout.option_rows:
            if line_index < mh - 4:
                self.regions.append(
                    ("work-option", my + 2 + line_index, mx + 2, mx + mw - 3, option_index)
                )

    def draw_machine_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        self._draw_scope_picker(stdscr, scr_h, scr_w, "machine")

    def draw_harness_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        self._draw_scope_picker(stdscr, scr_h, scr_w, "harness")

    WHATIF_TIERS = ("your models", "models.dev")  # the picker's two row sets, Tab-flipped

    def draw_whatif_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `w` picker: arm ONE model as a comparison target -- "what if this model
        # had done all of a session's work?" -- and a session's Subagents tab prices
        # that session's tree at its list rates. Two tiers, Tab flips between them:
        # your own models (most-used first, with the tokens they burned) and the whole
        # models.dev catalog (cheapest-for-your-mix first, with the eff $/M blend the
        # P overlay computes -- ~ marks a missing cache-read rate billed at the input
        # rate). j/k moves the highlight, Enter arms, `f` narrows the list (word-anchored,
        # the P overlay's filter), Esc cancels (handle_whatif_menu_key); `w` again with
        # a target set clears it. Scrolled around the selection like the theme picker --
        # the catalog runs to thousands of rows, which is what the filter is for.
        entries = self.whatif_rows()
        idx = menus.selected_index(self.whatif_menu_index, len(entries))
        # Reserve rows for every non-entry line the modal carries, so draw_modal never
        # clips the SELECTED entry off the bottom -- even at the 80x20 minimum, where this
        # is handed scr_h=18. draw_modal paints at most scr_h-8 content rows; the worst-case
        # non-entry lines before the list are 7 (two intro + the two-line tier strip + the
        # filter and its blank + the "↑ more" marker), so entries must stay <= scr_h-15.
        # The floor is 1, not 4: at scr_h=18 only three rows fit, and a floor of 4 would put
        # the selected last row past the paint budget (Enter then arms an off-screen model).
        max_rows = menus.option_budget(scr_h, 15)
        # The model-id column widens to fit the longest row, capped so the box still fits
        # the terminal (and the eff/tokens cell isn't clipped off the right edge): 36% of
        # catalog ids overflow a fixed 34 ("github-copilot/claude-sonnet-4.5", the whole
        # "names don't fit" complaint). Sized off `entries` (the filtered set), not the
        # scroll window, so the width tracks the filter and never jumps as j/k scrolls.
        longest = max((len(str(r[0])) for r in entries), default=24)
        name_cap = max(24, scr_w - 4) - 19  # modal width cap − "| |" gutters(4) − prefix+cell(15)
        namew = max(24, min(longest, name_cap))
        intro = [
            StyledLine("Compare a session's tree against one model's list rates:", menus.MUTED),
            StyledLine("(the Subagents tab; every other view keeps its actual cost)", menus.DIM),
            StyledLine("", menus.NORMAL),  # post-painted tier tab strip
            StyledLine("", menus.NORMAL),
        ]
        tier_line = 2
        filter_line = None
        if self.whatif_query or self.whatif_filter_active:
            # The terminal cursor sits after a live query, so it reads as an input.
            filter_line = len(intro)
            intro.append(StyledLine(f" filter: {self.whatif_query} ", menus.MUTED))
            intro.append(StyledLine("", menus.NORMAL))

        def format_entry(row):
            name = row[0]
            if self.whatif_catalog:
                _name, eff, approx = row
                cell = f"{'~' if approx else ''}${eff:,.2f}/M"
            else:
                cell = human_tokens(row[1])
            return f"{pad(shorten(name, namew), namew)} {cell:>10}"

        menu_entries = [(row, row[0] == self.whatif_model) for row in entries]
        erase = self._key("menu.whatif.filter", "erase")
        layout = menus.windowed_radio_menu(
            intro,
            menu_entries,
            idx,
            max_rows,
            empty=StyledLine(f"    no model matches — {erase} to widen", menus.NOTICE),
            label_formatter=format_entry,
            current_suffix="",
        )
        catalog_specs = self.app.keymap.specs("menu.whatif", "catalog")
        if self.whatif_filter_active:
            catalog_specs = tuple(
                spec
                for spec in catalog_specs
                if any(
                    bindings.typed_char(code) is None
                    and self.app.keymap.action("menu.whatif.filter", code) is None
                    for code in bindings.parse_key(spec)
                )
            )
        catalog = "/".join(bindings.pretty_key(spec) for spec in catalog_specs[:3])
        tier_hint = f"{catalog} tier" if catalog else ""
        if self.whatif_filter_active:
            buttons = self._menu_buttons(
                "menu.whatif.filter", cancel="Drop filter", status=[tier_hint]
            )
        else:
            buttons = self._menu_buttons(
                "menu.whatif",
                extra=[self._button("menu.whatif", "filter", "Filter")],
                status=[tier_hint],
            )
        my, mx, mh, mw = self.draw_modal(
            stdscr, scr_h, scr_w, "Compare model rates", self._menu_lines(layout), buttons=buttons
        )
        if self.whatif_filter_active and filter_line is not None and filter_line < mh - 4:
            text = f" filter: {self.whatif_query}"
            self.text_cursor = (
                my + 2 + filter_line,
                min(mx + mw - 3, mx + 2 + display_width(text)),
            )
        # The tier switch is a real tab strip (the P overlay's view tabs, same renderer,
        # same clickable regions -- handle_mouse routes "whatiftab" hits to the flip):
        # [your models]  models.dev, with the tier's column meaning dimmed beside it.
        if tier_line < mh - 4:
            ty, tx, field = my + 2 + tier_line, mx + 2, mw - 4
            tabs = self.WHATIF_TIERS
            self.draw_tabs(stdscr, ty, tx, field, tabs, int(self.whatif_catalog), kind="whatiftab")
            tabs_w = sum(len(t) + 2 for t in tabs) + 2 * (len(tabs) - 1)
            note = "eff $/M at your mix" if self.whatif_catalog else "tokens you ran through each"
            if tabs_w + 2 + len(note) <= field:
                self.write(stdscr, ty, tx + field - len(note), note, curses.A_DIM)

    # The Tab button names where focus lands next.
    RANGE_NEXT_LABELS = {
        "expression": "Presets",
        "presets": "Dates",
        "since": "To",
        "until": "Range",
    }

    def draw_range_picker(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        from opentab.tui.range_picker import PRESETS

        picker = self.app.range_picker
        if picker is None:
            return
        # Own hit testing, including outside clicks: no table behind the popup is live.
        self.regions.clear()
        focus = picker.focus
        # Fields look like the bottom-line prompts: the focused one is orange with a
        # cursor, the placeholder slate, and no row-wide reverse bar.
        typed = curses.color_pair(6) | curses.A_BOLD
        hint = curses.color_pair(4)

        def field(label: str, name: str, width: int, placeholder: str) -> list:
            # (text, attr, the terminal cursor follows this text)
            focused = focus == name
            value = clip_tail(getattr(picker, name), width)
            parts = [(f"{label}: {value}", typed if focused else curses.A_NORMAL, focused)]
            if not value:
                parts.append(((" " if focused else "") + placeholder, hint, False))
            elif focused:
                parts.append((" ", curses.A_NORMAL, False))  # the cursor's own cell
            return parts

        range_parts = field(
            "Range", "expression", max(1, scr_w - 20), "e.g. 30d · 2m · 2026-05 · a..b"
        )
        since_parts = field("From", "since", 10, "open")
        until_parts = field("To", "until", 10, "open")
        # Spare height buys breathing room around the preset list.
        spacer = [StyledLine("", menus.NORMAL)] if scr_h - 14 - len(PRESETS) >= 2 else []
        current = "All time" if picker.current == "all" else picker.current
        heading = [
            # Padded to a full two-date preview so the box keeps its width while
            # focus, the Tab label and the preview change underneath it.
            StyledLine(f"Current: {current}".ljust(46), menus.MUTED),
            StyledLine("".join(part[0] for part in range_parts), menus.NORMAL),
            *spacer,
        ]
        gap = [("   ", curses.A_NORMAL, False)]
        bounds_parts = since_parts + gap + until_parts
        since_w = sum(len(part[0]) for part in since_parts)
        # A half-typed range is not an error yet; Enter reports why it fails.
        preview = picker.preview()
        if picker.error:
            status = StyledLine(picker.error, menus.NORMAL)
        elif preview.startswith("Invalid:"):
            status = StyledLine("Preview: invalid range", menus.MUTED)
        else:
            status = StyledLine(f"Preview: {preview}", menus.NOTICE)
        layout = menus.windowed_radio_menu(
            heading,
            [(label, picker.is_current(i)) for i, label in enumerate(PRESETS)],
            picker.index,
            menus.option_budget(scr_h, 14 + len(spacer) * 2),
            footer=[
                *spacer,
                StyledLine("".join(part[0] for part in bounds_parts), menus.NORMAL),
                status,
            ],
        )
        lines = self._menu_lines(layout)
        if focus != "presets":  # the highlight only shows where keys go
            for row, index in layout.option_rows:
                if index == picker.index:
                    lines[row] = (lines[row][0], self._menu_attr(menus.NORMAL))
        if picker.error:
            lines[-1] = (picker.error, curses.color_pair(5))
        ctx = "menu.range" if focus == "presets" else "input.range"
        buttons = {
            "buttons": [
                self._button(ctx, "next_field", self.RANGE_NEXT_LABELS[focus]),
                self._button(
                    ctx, "select" if focus == "presets" else "confirm", "Apply", primary=True
                ),
                self._button(ctx, "cancel", "Cancel"),
            ]
        }
        y, x, height, width = self.draw_modal(
            stdscr, scr_h, scr_w, "Date range", lines, buttons=buttons
        )
        x0, x1 = max(0, x + 1), min(scr_w - 1, x + width - 2)
        bottom = min(y + height - 2, scr_h)

        def region(row: int, index: int, kind: str, left: int, right: int) -> None:
            if y + 2 + row < bottom and left <= right:
                self._add_rows_region(kind, y + 2 + row, left, right, index, 1)

        for row, index in layout.option_rows:
            region(row, index, "range-preset", x0, x1)
        # Field indices follow FOCUSES: 0 range, 2 From, 3 To.
        region(1, 0, "range-field", x0, x1)
        bounds_row = len(lines) - 2
        split = min(x1, x + 2 + since_w + 1)
        region(bounds_row, 2, "range-field", x0, split)
        region(bounds_row, 3, "range-field", split + 1, x1)
        for row, parts in ((1, range_parts), (bounds_row, bounds_parts)):
            if y + 2 + row >= bottom:
                continue
            col, end = x + 2, x + width - 2
            for text, attr, cursor in parts:
                if col >= end:
                    break
                text = shorten(text, end - col)
                self.write(stdscr, y + 2 + row, col, text, attr)
                col += display_width(text)
                if cursor:
                    self.text_cursor = (y + 2 + row, min(col, end - 1))

    def draw_theme_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `C` (Colours) picker: a modal list of the themes (shared with the web
        # browser). j/k live-previews each (the whole UI is the swatch), Enter keeps it,
        # Esc reverts to the theme active on open. Colours re-map via init_theme_colors.
        entries = self.theme_menu_entries()
        # The list outgrew small terminals: scroll a window around the selection so
        # j/k live-preview never walks the highlight off the modal's visible rows
        # (draw_modal itself just truncates; ↑/↓ counts show what's clipped).
        layout = menus.windowed_radio_menu(
            [
                StyledLine("Colour theme (also the web browser's):", menus.MUTED),
                StyledLine("", menus.NORMAL),
            ],
            [(name, is_current) for _tid, name, is_current in entries],
            self.theme_menu_index,
            max(4, scr_h - 12),
        )
        preview = self._keys("menu.theme", "down", "up")
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Theme",
            self._menu_lines(layout),
            buttons=self._menu_buttons(
                "menu.theme", "Keep", "Revert", status=[f"{preview} preview" if preview else ""]
            ),
        )

    # Friendlier one-word names for the raw sort keys shown in the `s` picker.
    SORT_LABELS = {
        "cost": "Cost",
        "tokens": "Tokens",
        "date": "Start Date",
        "last_activity": "Last Activity",
        "duration": "Worked",
        "recency": "Recency",
        "subagents": "Subagents",
        "sessions": "Sessions",
        "title": "Title",
        "project": "Project",
        "harness": "Harness",
        "model": "Model",
        "agent": "Agent",
        "depth": "Depth",
        "context": "Context (latest call)",
        "eff": "eff $/M (your mix)",
        "use": "use (token share)",
        "input": "Input price",
        "output": "Output price",
        "cache_read": "Cache-read price",
        "cache_write": "Cache-write price",
        "window": "Context window (largest offered)",
        "name": "Name",
        "count": "Count",
    }

    def sort_label(self, key: str) -> str:
        # What the `s` picker calls a sort key. The Trends rankings share two keys
        # across four tables ("name"/"count"), so they name them per tab -- the picker
        # must read as the column you can see ("Harness", "Sessions"), not as the
        # internal key. Everything else takes the flat table above.
        if self.app.in_trend_sort_context():
            return self.app.trend_sort_labels().get(key, self.SORT_LABELS.get(key, key))
        if not self.app.in_prices_sort_context() and self.app.spend_sort_target():
            labels = {
                "runs": "Messages",
                "input": "Input",
                "output": "Output",
                "cache_read": "Cache read",
                "cache_write": "Cache write",
                "reasoning": "Reasoning",
            }
            return labels.get(key, self.SORT_LABELS.get(key, key))
        return self.SORT_LABELS.get(key, key)

    def draw_sort_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `s` picker: a small modal list of the sort keys valid for the current
        # list. j/k moves the highlight, Enter applies, Esc cancels (handled in
        # handle_sort_menu_key).
        options = self.sort_menu_options()
        current = self.effective_sort_by()
        direction = "descending" if self.effective_sort_descending() else "ascending"
        layout = menus.radio_menu(
            "Order this list by:",
            [(self.sort_label(key), key == current) for key in options],
            self.sort_menu_index,
            current_suffix=f"  ({direction} · again reverses)",
        )
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Sort by",
            self._menu_lines(layout),
            buttons=self._menu_buttons("menu.sort"),
        )

    def draw_trace_call_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        calls = list(self._trace_calls.items())
        if not calls:
            return
        index = max(0, min(self.app._trace_call_menu, len(calls) - 1))
        visible = max(1, scr_h - 10)
        start = max(0, min(index - visible // 2, len(calls) - visible))
        lines = []
        for pos in range(start, min(len(calls), start + visible)):
            event, (label, _line) = calls[pos]
            marker = "▸" if event == self.app._trace_selected_call else " "
            attr = curses.A_REVERSE | curses.A_BOLD if pos == index else curses.A_NORMAL
            lines.append((shorten(f"{marker} {pos + 1:02}  {label}", max(12, scr_w - 12)), attr))
        lines += [
            ("", 0),
            (
                f"{index + 1}/{len(calls)} · {'full turn' if self.app.trace_expanded else 'preview calls; expand turn for all'}",
                curses.color_pair(1),
            ),
        ]
        # This modal owns hit testing; never let a row click reach the transcript behind it.
        self.regions.clear()
        y, x, _h, w = self.draw_modal(
            stdscr, scr_h, scr_w, "Tool calls", lines, buttons=self._menu_buttons("menu")
        )
        for offset, (event, _row) in enumerate(calls[start : start + visible]):
            self._add_rows_region("trace-call-pick", y + 2 + offset, x + 1, x + w - 2, event, 1)

    def draw_launch_menu(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The `L` picker: a small modal of launch targets. One keystroke picks (handled in
        # handle_launch_key); anything else cancels.
        session = self.launch_menu
        targets = self.launch_targets()
        # A session pulled from another box reopens THERE, over ssh -- so the picker says
        # where it is about to land before you pick, rather than after.
        remote = self.machine_ssh_target(session)
        unreachable = self.unreachable_machine()
        if unreachable:
            headline = f"pulled from {unreachable} — no ssh target, copy instead:"
        elif not self.launch_available():
            headline = "no tmux / herdr / launcher hook — copy instead:"
        else:
            via = (
                "launcher hook" if self.launch_menu_backend == "hook" else self.launch_menu_backend
            )
            headline = f"open in {via}:" if not remote else f"open on {remote} (ssh) in {via}:"
        heading = [
            StyledLine(shorten(session.title or "(untitled)", 52), menus.MUTED),
            StyledLine(headline, menus.NORMAL),
            StyledLine("", menus.NORMAL),
        ]
        rows = []
        for kc, kind, label in targets:
            # The yank is the one row whose CONTENT changes with the machine: for a
            # pulled session it copies the ssh line, not a cd into a path that isn't here.
            if kind == "copy" and remote:
                label = "copy ssh command"
            if self.app.keymap.action("menu.launch", ord(kc)) is not None:
                kc = " "  # A configured menu action takes precedence over target letters.
            rows.append((kc, label))
        layout = menus.select_menu(
            heading,
            rows,
            self.launch_menu_index,
        )
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            "Launch session",
            self._menu_lines(layout),
            buttons=self._menu_buttons("menu.launch", "Launch"),
        )

    def draw_price_prompt(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # Startup prompt when used models have no built-in price: offer a models.dev fetch.
        names = self.unknown_models
        shown = names[:5]
        lines = [
            (f"{len(names)} model(s) here have no built-in price:", curses.color_pair(4)),
            ("", 0),
        ]
        lines += [(f"  • {n}", curses.A_NORMAL) for n in shown]
        if len(names) > len(shown):
            lines.append((f"  … and {len(names) - len(shown)} more", curses.A_NORMAL))
        lines += [
            ("", 0),
            ("Fetch current list prices from models.dev?", curses.A_NORMAL),
            ("Not now asks again next run.", curses.color_pair(1)),
            ("", 0),
            (
                "anytime: --refresh-models, or "
                f"{self._key('prices', 'refresh')} in the {self._key('main', 'prices')} "
                "prices view",
                curses.color_pair(1),
            ),
        ]
        buttons = [
            self._button("prompt.prices", "accept", "Fetch now"),
            self._button("prompt.prices", "never", "Never ask"),
            self._button("prompt.prices", "decline", "Not now"),
        ]
        self.draw_modal(
            stdscr, scr_h, scr_w, "Unpriced models found", lines, buttons={"buttons": buttons}
        )

    def draw_usage_prompt(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        # The only credential use in OpenTab asks first and names exactly what happens.
        muted = curses.color_pair(1)
        accent = curses.color_pair(6) | curses.A_BOLD
        a = self._key("home", "plan_limits")
        r = self._key("home", "reload")
        asked = [self.app.USAGE_PROVIDERS[p] for p in self.app.usage_prompt]
        vendors = [vendor for _m, vendor, _h in asked]
        names = " and ".join(filter(None, (", ".join(vendors[:-1]), vendors[-1])))
        # Short lines, what matters first: it must fit 80x20 with both logins listed.
        lines = [
            (f"Live plan limits for {names}.", accent),
            ("", 0),
            ("It asks each vendor with the login your tool already has:", 0),
        ]
        if len(asked) > 3:  # four logins fit 80x20 only without the spacer
            del lines[1]
        for module, vendor, harness in asked:
            # The full path fits 80 columns; a query string (Grok's) is left out.
            url = module.USAGE_URL.split("://", 1)[-1].split("?", 1)[0]
            lines.append((f"  {vendor} · {harness}'s login · {url}", accent))
        lines += [
            # No blank line here: three logins must still fit 80x20 with every line.
            ("The token is read at call time and never stored; only the", muted),
            ("percentages, reset times, plan type and credit counts are kept.", muted),
            (f"Off anytime with {a} on Home. These endpoints are undocumented.", muted),
            (f"Reads when Home opens, every 5 min while it's open, and on {r}.", muted),
        ]
        buttons = [
            self._button("prompt.plan-limits", "accept", "Turn on", primary=True),
            self._button("prompt.plan-limits", "later", "Remind me later"),
            self._button("prompt.plan-limits", "decline", "No thanks"),
        ]
        self.draw_modal(
            stdscr, scr_h, scr_w, "Show your plan limits?", lines, buttons={"buttons": buttons}
        )

    def draw_star_prompt(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        accent = curses.color_pair(6) | curses.A_BOLD
        lines = [
            ("Finding OpenTab useful?", accent),
            ("A GitHub star helps others discover the project.", curses.A_NORMAL),
            ("", 0),
            ("For new releases, choose on GitHub:", curses.A_NORMAL),
            ("Watch > Custom > Releases", curses.A_NORMAL),
            ("", 0),
            ("Later asks again in 30 days.", curses.color_pair(1)),
        ]
        buttons = [
            self._button("prompt.star", "open", "Open repository"),
            self._button("prompt.star", "dismiss", "Don't ask again"),
            self._button("prompt.star", "remind", "Later"),
        ]
        self.draw_modal(
            stdscr, scr_h, scr_w, "Support OpenTab", lines, buttons={"buttons": buttons}
        )

    def draw_startup_warning(self, stdscr: curses.window, scr_h: int, scr_w: int) -> None:
        warning = self.startup_warning or {}
        danger = curses.color_pair(5) | curses.A_BOLD
        lines = [
            (" DATA LOSS RISK ", danger | curses.A_REVERSE),
            ("", 0),
            (
                warning.get("headline", "History may expire"),
                danger,
            ),
            ("", 0),
        ]
        lines += [(text, curses.A_NORMAL) for text in warning.get("lines", [])]
        queued = len(self.startup_warnings()) - 1
        never = "Don't warn again" if self.startup_warning_can_persist else "Close for this run"
        self.draw_modal(
            stdscr,
            scr_h,
            scr_w,
            warning.get("title", "WARNING · Data retention"),
            lines,
            center=True,
            alert=True,
            buttons={
                "buttons": [
                    self._button("prompt.warning", "never", never),
                    self._button("prompt.warning", "continue", "Continue for now"),
                ],
                "status": [
                    f"{queued} more warning{'s' if queued > 1 else ''}" if queued > 0 else ""
                ],
            },
        )

    # --- Trends overlay -------------------------------------------------------
    def draw_home(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        # The cockpit and its tiles: views.home lays them out with cell and colour
        # spans; this paints them, highlights the selected cell and keeps it on screen.
        # The last row says what Enter does on the selected cell.
        hint_y = bottom - 1
        h = max(1, bottom - y - 1)
        self.app._home_size = (width, h)
        layout = self.app.home_layout(width, h)
        lines, items = layout.lines, layout.items
        self.home_picks = layout.picks
        if items:
            self.app.home_index = max(0, min(self.app.home_index, len(items) - 1))
        sel = items[self.app.home_index] if items else None
        scroll = 0
        if sel is not None and sel.line >= h - 1:
            scroll = min(sel.line - h + 2, max(0, len(lines) - h))
        roles = {
            "bar": curses.color_pair(6) | curses.A_BOLD,
            "alert": curses.color_pair(2) | curses.A_BOLD,
            "title": curses.color_pair(1) | curses.A_BOLD,
            "dim": curses.color_pair(4),
            "warn": curses.color_pair(3) | curses.A_BOLD,
            "sel": curses.color_pair(7) | curses.A_BOLD,
            "pick": curses.color_pair(2) | curses.A_BOLD,  # the chart cursor's bar
        }
        # Home's calendar changes its shade count with +/- in its grid: re-init the ramp's
        # colour pairs then, as Trends · Calendar does on each frame it draws.
        if getattr(self, "_home_heat_levels", None) != self.cal_levels:
            self._sync_heat_palette()
            self._home_heat_levels = self.cal_levels
        # Home's heat panels use four shades on the calendar's colour ramp.
        for level in range(1, home_views.HEAT_LEVELS + 1):
            scaled = max(1, -(-level * self.cal_levels // home_views.HEAT_LEVELS))
            roles[f"heat{level}"] = self._heat_cell(scaled, self.cal_levels)[1]
        for level in range(1, self.cal_levels + 1):  # the calendar's own shade count
            roles[f"cal{level}"] = self._heat_cell(level, self.cal_levels)[1]
        if sel is not None and sel.hint:
            self.write(stdscr, hint_y, 1, "› " + shorten(sel.hint, width - 4), curses.color_pair(4))
        frame_chars = set("┏┓┗┛━┃+|")
        picked = None
        if self.app.home_widget_menu and self.app.home_widget_draft:
            draft, i = self.app.home_widget_draft, self.app.home_widget_menu_index
            picked = draft[max(0, min(i, len(draft) - 1))].key
        frame = curses.color_pair(4)
        active_frame = curses.color_pair(6) | curses.A_BOLD
        for i, text_line in enumerate(lines[scroll : scroll + h]):
            ly = y + i
            index = scroll + i
            # Columns are terminal cells; a wide title glyph takes two of them.
            cells = split_cells(text_line)

            def at(start: int, length: int, cells: list[str] = cells) -> str:
                return "".join(cells[max(0, start) : max(0, start + length)])

            # Frames grey, body copy in ink: split each line into runs of the two.
            x = 0
            for is_frame, run in groupby(cells[:width], key=lambda ch: ch in frame_chars):
                run = list(run)
                self.write(stdscr, ly, x, "".join(run), frame if is_frame else curses.A_NORMAL)
                x += len(run)
            for k, pick in enumerate(layout.picks):
                if pick.line == index:  # before the rows: a cell inside an item line wins
                    self.regions.append(
                        ("homepick", ly, pick.column, pick.column + pick.width - 1, k)
                    )
            for k, item in enumerate(items):
                if item.line == index:
                    cell = at(item.column, item.length)
                    self.write_rich(stdscr, ly, item.column, cell)
                    self._add_rows_region(
                        "homerow", ly, item.column, item.column + item.length - 1, k, 1
                    )
            # The selected cell's panel wears the active border, like every focused box;
            # with the e picker open, the panel under its cursor does instead.
            for box in layout.boxes:
                active = (
                    box.widget == picked
                    if picked is not None
                    else sel is not None and box.panel == sel.panel
                )
                if not active or not box.top <= index <= box.bottom:
                    continue
                if index in (box.top, box.bottom):
                    edge = at(box.left, box.right + 1 - box.left)
                    self.write(stdscr, ly, box.left, edge, active_frame)
                else:
                    self.write(stdscr, ly, box.left, at(box.left, 1), active_frame)
                    self.write(stdscr, ly, box.right, at(box.right, 1), active_frame)
            for span in layout.spans:
                if span.line == index:
                    text = at(span.column, span.length)
                    role = span.role
                    attr = roles.get(role, 0)
                    if role == "title" and any(
                        sel is not None
                        and b.panel == sel.panel
                        and b.top == index
                        and b.left <= span.column <= b.right
                        for b in layout.boxes
                    ):
                        attr = active_frame  # the active title matches its border
                    self.write(stdscr, ly, span.column, text, attr)
            if sel is not None and sel.line == index:
                text = at(sel.column, sel.length)
                attr = curses.color_pair(6) | curses.A_BOLD | curses.A_REVERSE
                self.write(stdscr, ly, sel.column, text, attr)
                # Reverse video turns a block bar into a hole: meters keep their own
                # colours, so the highlight wraps the label and numbers around the bar.
                for span in layout.spans:
                    if span.line != index or span.role == "sel":
                        continue
                    text = at(span.column, span.length)
                    if text.strip() and set(text) <= home_views.METER_CELLS:
                        self.write(stdscr, ly, span.column, text, roles.get(span.role, 0))

    def draw_trends(self, stdscr: curses.window, y: int, bottom: int, width: int) -> None:
        h = bottom - y
        self.box(stdscr, y, 0, h, width, f"Trends · {self.range_label()}", active=True)
        tabs = self.trend_tabs
        current = tabs[self.trend_tab % len(tabs)]
        self.app._trend_bar_geom = None  # rebuilt below when a bar chart draws
        self._trend_rows_at = None  # rebuilt below when a selectable list draws
        # The tabs get the whole row, in the browse-mode bar's shape. There is no key
        # hint beside them: the keybar two rows below is painted from the same keymap
        # table and already says what h/l, j/k, Enter and Esc do here, per tab and per
        # focus/drill state. Reserving ~49 cells for a second copy of that clipped the
        # right-hand tabs off every terminal under ~143 columns.
        if self.trend_model_drill:
            self.draw_tabs(
                stdscr,
                y + 1,
                1,
                width - 2,
                ("Economics", "Sessions"),
                self.trend_drill_tab,
                kind="trendmodel",
                rule=True,
            )
        else:
            self.draw_tabs(
                stdscr, y + 1, 1, width - 2, tabs, self.trend_tab, kind="trend", rule=True
            )
        inner_w = width - 4
        content_h = h - 4
        if self.trend_economics:
            workflows = [w for w, _cost, _tokens in self.trend_drill_sessions()]
            model = self.trend_drill[1]
            usage = self.model_scope_usage(workflows, model)
            if is_local_provider(model):
                list_cost = "- (local model)"
            else:
                list_cost = ("~" if usage["estimated"] else "") + money(float(usage["list_cost"]))
            economics = self.app.token_economics(workflows, model)
            token_card = None
            if economics is not None:
                categories = [
                    EconomicsCategory(label, economics.tokens[i], economics.cost[i], i)
                    for i, label in enumerate(TOKEN_TYPES)
                    if economics.tokens[i] > 0 or economics.cost[i] > 0
                ]
                token_card = token_economics_card(
                    categories=categories,
                    total_tokens=economics.total_tokens,
                    total_cost=economics.total_cost,
                    inner_width=max(1, inner_w - self.BOX_CHROME),
                    estimated=economics.estimated,
                    missing_cache_rate=economics.missing_cache_rate,
                    local_tokens=economics.local_tokens,
                    tier_context_missing=economics.tier_context_missing,
                    estimate_reasons=economics.estimate_reasons,
                    colored=self._token_series_ok,
                )
            lines = self._adopt_trend_layout(
                trend_views.model_economics_layout(
                    model,
                    len(workflows),
                    int(usage["runs"]),
                    int(usage["tokens"]),
                    list_cost,
                    token_card,
                    inner_w,
                    self.box_glyphs(),
                )
            )
        elif self.trend_drill is not None:
            lines = self.trend_drill_lines(inner_w, content_h)
        elif current == "Summary":
            lines = self.trend_summary(inner_w)
        elif current == "Calendar":
            # The heat map paints itself: its cells carry per-cell color attributes,
            # so it bypasses the generic string -> write_rich path the other tabs use.
            self.draw_calendar(stdscr, y + 3, 2, content_h, inner_w)
            return
        elif current == "Daily":
            lines = self.trend_daily(inner_w, content_h)
        elif current == "Weekly":
            lines = self.trend_weekly(inner_w, content_h)
        elif current == "Monthly":
            lines = self.trend_monthly(inner_w, content_h)
        elif current == "Providers":
            lines = self.trend_providers(inner_w, content_h)
        elif current == "Projects":
            lines = self.trend_projects(inner_w, content_h)
        elif current == "Harnesses":
            lines = self.trend_sources(inner_w, content_h)
        elif current == "Machines":
            lines = self.trend_machines(inner_w, content_h)
        else:
            lines = self.trend_models(inner_w, content_h)
        scroll = 0
        summary = self.trend_drill is None and current == "Summary"
        if self.trend_economics:
            scroll = max(0, min(self.trend_drill_scroll, len(lines) - content_h))
            self.app.trend_drill_scroll = scroll
        elif summary:
            scroll = max(0, min(self.trend_summary_scroll, len(lines) - content_h))
            self.app.trend_summary_scroll = scroll
        content = lines[scroll : scroll + content_h]
        # Center the chart in the panel instead of hugging the left edge: the
        # graph lines (everything but the "# title") move as one block so the
        # bars stay aligned, split the slack evenly so narrow charts (a week, a
        # handful of months) sit in the middle. Each title line is then centered
        # on the graph's center, so it sits above the middle of the chart rather
        # than left-aligned to the block's edge.
        graph_w = max((len(line) for line in content if not line.startswith("# ")), default=0)
        graph_off = max(0, (inner_w - graph_w) // 2)
        graph_center = graph_off + graph_w // 2
        # The selected row of a ranked/sessions list, as a content-line index.
        sel_line = None
        if self._trend_rows_at is not None:
            line0, drawn, start = self._trend_rows_at
            cursor = self.trend_drill_index if self.trend_drill else self.trend_row_index
            if start <= cursor < start + drawn:
                sel_line = line0 + (cursor - start)
        headers = self.box_header_lines(content)
        for i, line in enumerate(content):
            is_title = line.startswith("# ")
            is_marker = line.lstrip().startswith("▲")  # the bar cursor's pointer line
            if i == sel_line:
                # The same cursor every table in the app wears: reversed BETWEEN the box
                # gutters, bars overdrawn so a spend bar isn't a hole in the highlight.
                self.paint_cursor_row(
                    stdscr, y + 3 + i, 2 + graph_off, line, inner_w - graph_off, bars=True
                )
                continue
            if i in headers:
                # A ranking's header is also its sort control: the zones are placed at
                # the y and x this frame actually painted it on, centering offset and
                # all, so the click lands on the label the user aimed at.
                self._register_line_sort_header(
                    y + 3 + i, 2 + graph_off, i, line, inner_w - graph_off
                )
                self._paint_box_header(stdscr, y + 3 + i, 2 + graph_off, line, inner_w - graph_off)
                continue
            if is_title:
                attr = curses.color_pair(4) | curses.A_BOLD
            elif is_marker:
                attr = curses.color_pair(6) | curses.A_BOLD
            else:
                attr = curses.A_NORMAL
            x = max(0, graph_center - len(line) // 2) if is_title else graph_off
            self.write_rich(stdscr, y + 3 + i, 2 + x, shorten(line, inner_w - x), attr)
            self._paint_token_runs(stdscr, y + 3 + i, 2 + x, line, inner_w - x)
        # Hand the mouse handler this frame's geometry: the bar slots (shifted by
        # the centering offset) and the selectable rows' screen band.
        if self._bar_slots and current in ("Daily", "Weekly", "Monthly"):
            xoff = 2 + graph_off
            y0 = y + 3 + 2  # the chart block starts after its title + blank line
            y1 = min(y0 + self._bar_click_rows - 1, y + 3 + len(content) - 1)
            self.app._trend_bar_geom = (
                y0,
                y1,
                [(x0 + xoff, x1 + xoff, key) for x0, x1, key in self._bar_slots],
            )
        if self._trend_rows_at is not None:
            line0, drawn, start = self._trend_rows_at
            kind = "trendses" if self.trend_drill else "trendrow"
            self._add_rows_region(kind, y + 3 + line0, 2, width - 3, start, drawn)
        if self.trend_economics or summary:
            self._paint_scrollbar(stdscr, y + 3, width - 1, len(lines), content_h, scroll)

    def range_token_card(self, workflows: list[Workflow], width: int) -> TokenCard | None:
        # The shared token-economics card at list rates over every model in `workflows`.
        economics = self.app.token_economics(workflows)
        if economics is None:
            return None
        categories = [
            EconomicsCategory(label, economics.tokens[i], economics.cost[i], i)
            for i, label in enumerate(TOKEN_TYPES)
            if economics.tokens[i] > 0 or economics.cost[i] > 0
        ]
        return token_economics_card(
            categories=categories,
            total_tokens=economics.total_tokens,
            total_cost=economics.total_cost,
            inner_width=max(1, width - self.BOX_CHROME),
            estimated=economics.estimated,
            missing_cache_rate=economics.missing_cache_rate,
            local_tokens=economics.local_tokens,
            tier_context_missing=economics.tier_context_missing,
            estimate_reasons=economics.estimate_reasons,
            colored=self._token_series_ok,
        )

    def trend_summary(self, width: int) -> list[str]:
        workflows = self.all_workflows
        notes = []
        if not self.show_api_prices and any(w.unpriced_tokens for w in workflows):
            key = self._key("trends", "api_prices")
            notes.append(f"Unpriced subscription usage counts as $0: press {key} to estimate it.")
        return self._adopt_trend_layout(
            trend_views.summary_layout(
                self.app.trend_summary_averages(),
                "Est. cost" if self.show_api_prices else "Cost",
                self.range_token_card(workflows, min(width, trend_views.SUMMARY_WIDTH)),
                width,
                self.box_glyphs(),
                notes,
            )
        )

    def _bar_chart(
        self,
        pairs: list[tuple[str, float]],
        width: int,
        height: int,
        keys: list[str] | None = None,
        selected: str | None = None,
    ) -> list[str]:
        layout = bar_chart(pairs, width, height, keys=keys, selected=selected)
        self._bar_slots = list(layout.slots) if layout.slots is not None else None
        self._bar_click_rows = layout.click_rows
        return list(layout.lines)

    def _adopt_trend_layout(self, layout: trend_views.TrendsLayout) -> list[str]:
        self._bar_slots = list(layout.bar_slots) if layout.bar_slots is not None else None
        self._bar_click_rows = layout.bar_click_rows
        self._trend_rows_at = (
            (layout.rows.line, layout.rows.count, layout.rows.start) if layout.rows else None
        )
        for header in layout.headers:
            if 0 <= header.line < len(layout.lines):
                self._box_headers.add(layout.lines[header.line])
                if header.columns:
                    self._line_sort_headers[header.line] = (header.columns, header.target)
        token_runs: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
        for span in layout.spans:
            if span.role == "token" and 0 <= span.line < len(layout.lines):
                token_runs[layout.lines[span.line]].append((span.column, span.length, span.value))
        self._token_runs.update(token_runs)
        return list(layout.lines)

    def _bar_selection(self, tab: str, data: list[tuple[str, float]]) -> str | None:
        # The bucket to mark with the ▲ cursor: only when this chart is the focused
        # Trends tab (a direct trend_* call from a detail context never selects).
        active = self.trend_tabs[self.trend_tab % len(self.trend_tabs)]
        if not (self.trends and self.trend_focus and active == tab):
            return None
        return self._effective_bar_cursor(data)

    def trend_daily(self, width: int, height: int) -> list[str]:
        month, data = self.trend_daily_data()
        return self._adopt_trend_layout(
            trend_views.daily_layout(
                month,
                data,
                self.trend_months(),
                width,
                height,
                navigation_keys=self._keys("trends", "down", "up"),
                selected=self._bar_selection("Daily", data),
                tokens=self.chart_tokens,
            )
        )

    def trend_weekly(self, width: int, height: int) -> list[str]:
        monday, data = self.trend_weekly_data()
        return self._adopt_trend_layout(
            trend_views.weekly_layout(
                monday,
                data,
                self.trend_weeks(),
                width,
                height,
                navigation_keys=self._keys("trends", "down", "up"),
                selected=self._bar_selection("Weekly", data),
                tokens=self.chart_tokens,
            )
        )

    def trend_monthly(self, width: int, height: int) -> list[str]:
        data = self.trend_monthly_data()
        return self._adopt_trend_layout(
            trend_views.monthly_layout(
                data,
                width,
                height,
                selected=self._bar_selection("Monthly", data),
                tokens=self.chart_tokens,
            )
        )

    def draw_calendar(
        self, stdscr: curses.window, top: int, left: int, height: int, width: int
    ) -> None:
        self.app._cal_geom = None
        years = self.calendar_years()
        index = max(0, min(self.trend_year_index, len(years) - 1)) if years else 0
        year = years[index] if years else None
        levels = self.cal_levels
        renderable = year is not None and height >= 13 and width >= 24
        if renderable:
            by_date = self._calendar_by_date(year)
            sessions_by_date: dict[str, int] = defaultdict(int)
            for workflow in self.all_workflows:
                if workflow.created_at[:4] == year:
                    sessions_by_date[workflow.created_at[:10]] += 1
            self._sync_heat_palette()
            cursor = self._effective_cursor(year, by_date)
            heat_glyphs = [self._heat_cell(level, levels)[0] for level in range(levels + 1)]
        else:
            by_date = {}
            sessions_by_date = {}
            cursor = None
            heat_glyphs = ()
        layout = trend_views.calendar_layout(
            year,
            index,
            len(years),
            by_date,
            sessions_by_date,
            levels,
            self.trend_focus,
            cursor,
            height,
            width,
            navigation_keys=self._keys("trends", "down", "up"),
            select_key=self._key("trends.chart" if self.trend_focus else "trends", "select"),
            arrows=" ".join(
                self.app.keymap.label("trends.chart", action)
                for action in ("cursor_left", "cursor_up", "cursor_down", "cursor_right")
            ),
            price_key=self._key("trends", "api_prices"),
            show_api_prices=self.show_api_prices,
            heat_glyphs=heat_glyphs,
            tokens=self.chart_tokens,
        )
        if layout.calendar:
            geometry = layout.calendar
            self.app._cal_geom = (
                top + geometry.grid_y,
                geometry.row_pitch,
                left + geometry.grid_x,
                geometry.column_pitch,
                geometry.start_column,
                geometry.shown_columns,
                geometry.year,
                geometry.grid_start,
            )
        for line_index, line in enumerate(layout.lines):
            self.write_rich(stdscr, top + line_index, left, line, curses.A_NORMAL)
        for span in layout.spans:
            text = layout.lines[span.line][span.column : span.column + span.length]
            if span.role == "heat":
                _glyph, attr = self._heat_cell(span.value, levels)
                if not self.trend_focus and span.line != (
                    layout.calendar.grid_y + 6 * layout.calendar.row_pitch + 2
                    if layout.calendar
                    else -1
                ):
                    attr = (attr & ~curses.A_BOLD) | curses.A_DIM
            elif span.role in ("cursor", "accent"):
                attr = curses.color_pair(6) | curses.A_BOLD
            elif span.role == "title":
                attr = curses.color_pair(4) | curses.A_BOLD
            else:
                attr = curses.color_pair(1)
            self.write(stdscr, top + span.line, left + span.column, text, attr)

    # Custom-color SLOT NUMBERS (only touched when the terminal can redefine colors):
    # roles allocate up from 0, the heat ramps get fixed numbers so they can be
    # re-init_color'd every frame without exhausting the palette. A slot number is not
    # a palette index -- `_slot()` maps it to one, and every colour is written TWICE.
    # See `_slot`/`_write_color` for why.
    _THEME_COLOR_BASE = 16  # palette index the first slot maps to
    _ROLE_SLOTS = 16  # slots 0..15 for the theme roles (11 used); the ramps start after
    _HEAT_COLOR_BASE = 16  # calendar heat colours (up to HEAT_MAX_LEVELS)
    _PRICE_COLOR_BASE = 32  # price-heat colours (PRICE_HEAT_LEVELS)
    _TOKEN_COLOR_BASE = 40  # the token-type categorical ramp (TOKEN_SERIES)
    _TOOL_COLOR_BASE = 48  # Tools treemap fill colours (TOOL_HEAT_LEVELS)
    _DIFF_COLOR_BASE = 56  # four diff surfaces + string ink, after the Tools ramp
    _DIFF_PAIR = 40  # 5 surfaces x 8 foregrounds; clear of all heat/token pairs
    _BASE_PAIR = 32  # the window background pair (ink on theme bg); clear of heat/price
    _TAB_PAIR = 25  # inactive-tab chip (ink2 on panel2); free slot after the price ramp
    _BUTTON_KEY_PAIR = 31  # a button's key (accent_bright on its face); after the token ramp
    _BUTTON_OFF_PAIR = 39  # a disabled, flat button (mut on panel2); after the Tools ramp
    _BUTTON_LABEL_PAIR = 80  # a button's label (ink on its face); past the diff pairs
    _BUTTON_PRIMARY_PAIR = 81  # the default button (ink_on(accent) on accent)
    _BUTTON_SHADOW_PAIR = 82  # the cast shadow (shadow on bg), drawn in half blocks
    _BUTTON_COLOR_BASE = 64  # button face + shadow colour slots, after the diff colours
    pressed_button: tuple[str, str] | None = None  # (context, action) held down this frame
    _buttons_ok = False  # every button pair took; otherwise buttons paint in reverse video
    _STATE_COLOR_BASE = 66  # work-state keyword colours, after the button slots
    _STATE_PAIR = 83  # one pair per STATE_COLOR_HEX name, after the button pairs
    _state_colors_ok = False
    # The scrim behind a popup: dimmed copies of whatever colours are on screen. Slots
    # 72..119 (slot 119 is the last whose bold twin still fits in 256 colours); pairs
    # 128..255, because an attribute's colour field holds pair numbers below 256 only.
    _SCRIM_COLOR_BASE = 72
    _SCRIM_COLOR_SLOTS = 48
    _SCRIM_PAIR_BASE = 128
    _SCRIM_PAIRS = 128
    _SCRIM_WEIGHT = 0.5  # how far each colour moves toward the theme background
    _index_hex: dict = {}  # palette index -> the hex it was loaded with (per theme)
    _scrim_colors: dict = {}
    _scrim_pairs: dict = {}
    _scrim_next_color = 0
    _scrim_next_pair = 0
    _dimmed = False  # painting a popup's backdrop: every write goes through _scrim_attr
    _work_lines: dict = {}  # framed session-table line -> owning session (per build)
    _bg_index = -1  # the theme's background colour index (set in init_theme_colors)
    # Did the five token-type pairs take? False on a pair-starved terminal, where the
    # bar falls back to per-type glyphs. Class-level so a Renderer built without curses
    # (the line-builders are unit-tested headless) still answers.
    _token_series_ok = True
    _tool_heat_ok = True

    @classmethod
    def _slot(cls, number: int) -> int:
        # Slot number -> palette index, kept in the half-blocks whose BIT 3 IS CLEAR:
        # 16..23, 32..39, 48..55, ... The gaps are not waste, they are the point.
        #
        # A terminal with "bold is bright" applies the classic fg -> fg|8 bump, and some
        # apply it across the whole 256-palette rather than just the 8 base colours.
        # Every index we hand out therefore needs its |8 twin (== +8 here, bit 3 being
        # clear, so it covers a terminal that adds instead of ors) to hold the SAME
        # colour -- otherwise a bold cell silently reads whichever slot happens to sit
        # 8 higher. Measured on a real report: roles landed at 16..26, so bold ink2
        # (18) read slot 26, which `_init_tool_heat` had loaded with `ink_on`'s near
        # black -- the breadcrumb, inactive panel titles and the selected row of an
        # unfocused sidebar panel all rendered #101014 on a #1a1b26 background, i.e.
        # invisible. Bold accent/good/accent_bright (19/20/23) likewise read the
        # untouched cube colours at 27/28/31.
        return cls._THEME_COLOR_BASE + (number // 8) * 16 + (number % 8)

    def _write_color(self, number: int, hexcolor: str) -> int | None:
        # init_color one slot AND its bold twin, returning the palette index to use
        # (None when the terminal can't take it). Writing the twin is what makes a
        # bold-is-bright terminal render bold text in the theme's colour instead of an
        # unrelated slot's; a terminal that doesn't do the bump never reads it.
        idx = self._slot(number)
        if idx + 8 >= getattr(curses, "COLORS", 0):
            return None
        rgb = hex_rgb1000(hexcolor)
        try:
            curses.init_color(idx, *rgb)
        except (curses.error, ValueError):
            return None
        try:
            curses.init_color(idx + 8, *rgb)
        except (curses.error, ValueError):
            pass  # no twin: bold may shift hue, but the un-bolded colour is still right
        self._index_hex[idx] = hexcolor
        return idx

    def _color_index(self, hexcolor: str) -> int:
        # A curses color index for a hex: a fresh init_color slot on truecolor
        # terminals (cached per hex), else the nearest xterm-256 -- but never past
        # what the terminal has: on an 8-color screen (TERM=linux) init_pair raises
        # ValueError for any index >= COLORS, so there the nearest basic ANSI color
        # is the whole palette. Falls back to the nearest lookup if init_color is
        # refused, so a partial terminal never crashes.
        cache = self._theme_color_cache
        if hexcolor in cache:
            return cache[hexcolor]
        # Roles get slots 0.._ROLE_SLOTS-1; past that the ramps' fixed slots begin, so a
        # theme that grew more roles than the block holds falls back to nearest-256
        # rather than overwriting the calendar's colours.
        if self._can_change and self._next_color < self._ROLE_SLOTS:
            written = self._write_color(self._next_color, hexcolor)
            if written is not None:
                self._next_color += 1
                cache[hexcolor] = written
                return written
        if getattr(curses, "COLORS", 256) < 256:
            idx = nearest_8(hexcolor)  # 8 colours for ~9 roles: collisions are inevitable
        else:
            # Approximating: claim a distinct index per role, so two roles that both
            # round to the same entry stay tellable apart (a focused border must not
            # look like ordinary accent text). Allocation order gives the earlier role
            # the better match, and bg -- which fills every cell -- goes first.
            idx = nearest_256(hexcolor, frozenset(self._fallback_used))
            self._fallback_used.add(idx)
        cache[hexcolor] = idx
        self._index_hex[idx] = hexcolor
        return idx

    def init_theme_colors(self) -> None:
        # Map the active theme's role hexes onto the fixed color-pair layout the whole
        # renderer draws against (pairs 1..7 + the two heat ramps). Re-run on a live
        # theme switch. 8-colour terminals map roles to the nearest of the 8.
        #
        # Every pair paints an *explicit* theme background (not "-1"/terminal default),
        # and draw() sets the window background to _BASE_PAIR (ink on bg) before each
        # erase -- so the theme's bg fills every cell the way neovim's Normal group does,
        # and a light theme actually shows a light screen instead of coloured text on the
        # terminal's own dark background. (assume_default_colors only changes what "-1"
        # *means*; ncurses still erases to the terminal default, which is why it stayed
        # dark -- so we colour every cell instead.)
        self._theme_color_cache = {}
        self._index_hex = {}
        self._reset_scrim()
        self._next_color = 0  # slot NUMBER, not a palette index -- see _slot()
        self._fallback_used = set()  # indices claimed on the nearest-256 path this theme
        self._themed_bg = False
        self._can_change = False
        self._tool_heat_ok = False
        self._diff_pairs = {}
        if not self.colors_ok:  # monochrome: every pair stays "terminal default"
            return
        # `can_change_color()` only reports what terminfo CLAIMS (the `ccc` capability).
        # A terminal can advertise it, accept every init_color without error, and drop
        # the palette write on the floor -- then all eleven roles paint as whatever the
        # default cube holds at 16.., i.e. one blue mush, identically under every theme
        # (issue #12). Nothing readable back from ncurses distinguishes that case
        # (color_content reports ncurses' own idea of the palette, not the terminal's),
        # so the known hosts are detected up front (util.palette_writes_ignored) and
        # $OPENTAB_NO_INIT_COLOR overrides that either way. Both land here as
        # allow_init_color=False, dropping us onto the nearest-256 path -- the standard
        # palette every terminal renders.
        self._can_change = bool(
            self.app.allow_init_color
            and self.has256
            and getattr(curses, "can_change_color", lambda: False)()
        )
        roles = self.app.theme["roles"]
        r = self._color_index
        bg = self._bg_index = r(roles["bg"])
        # The window-background pair: if the terminal can't hold pair 32, skip the fill.
        if self._set_pair(self._BASE_PAIR, r(roles["ink"]), bg):
            self._themed_bg = True
        else:
            self._bg_index = bg = -1  # no themed fill -> role pairs fall back to terminal bg
        self._set_pair(1, r(roles["ink2"]), bg)  # secondary text
        self._set_pair(2, r(roles["accent"]), bg)  # warm accent / title / M-tokens
        self._set_pair(3, r(roles["good"]), bg)  # money
        self._set_pair(4, r(roles["mut"]), bg)  # structural: headers, keybar, '#'
        self._set_pair(5, r(roles["bad"]), bg)  # alerts
        self._set_pair(6, r(roles["accent_bright"]), bg)  # focus / active border
        self._set_pair(7, bg, r(roles["accent"]))  # active tab (inverse: bg on accent)
        # An inactive tab is a raised chip (secondary ink on the panel2 surface), so a tab
        # bar reads as tabs instead of grey text on the background. Pair-starved terminals
        # skip it and fall back to plain text -- the active tab's [brackets] still show which.
        tab_ok = self._set_pair(self._TAB_PAIR, r(roles["ink2"]), r(roles["panel2"]))
        # A button is lifted off that chip tone and casts a shadow, so it never reads as
        # a tab; the default one is filled in the accent.
        self._buttons_ok = tab_ok and self._init_button_colors()
        self._init_price_heat()
        self._init_tool_heat()
        self._init_token_series()
        self._init_diff_colors()
        self._init_state_colors()
        self._sync_heat_palette()

    def _init_button_colors(self) -> bool:
        roles = self.app.theme["roles"]
        r = self._color_index
        surfaces = button_surfaces(roles, bool(self.app.theme.get("dark", True)))
        if self.has256:
            face = self._heat_index(self._BUTTON_COLOR_BASE, surfaces["face"])
            shadow = self._heat_index(self._BUTTON_COLOR_BASE + 1, surfaces["shadow"])
        else:
            face, shadow = r(roles["panel2"]), nearest_8("#000000")
        bg = self._bg_index
        return all(
            (
                self._set_pair(self._BUTTON_KEY_PAIR, r(roles["accent_bright"]), face),
                self._set_pair(self._BUTTON_LABEL_PAIR, r(roles["ink"]), face),
                self._set_pair(
                    self._BUTTON_PRIMARY_PAIR, r(ink_on(roles["accent"])), r(roles["accent"])
                ),
                self._set_pair(self._BUTTON_SHADOW_PAIR, shadow, bg),
                self._set_pair(self._BUTTON_OFF_PAIR, r(roles["mut"]), r(roles["panel2"])),
            )
        )

    def _init_state_colors(self) -> None:
        dark = self.app.theme.get("dark", True)
        ok = True
        for i, name in enumerate(STATE_COLOR_HEX):
            fg = self._heat_index(self._STATE_COLOR_BASE + i, state_color_hex(name, dark))
            ok = self._set_pair(self._STATE_PAIR + i, fg, self._bg_index) and ok
        self._state_colors_ok = ok

    def _init_diff_colors(self) -> None:
        roles = self.app.theme["roles"]
        dark = self.app.theme.get("dark", True)
        foregrounds = {
            "ink": "ink",
            "keyword": "bad",
            "string": "accent",
            "number": "good",
            "comment": "ink2",
            "function": "accent_bright",
            "gutter": "ink2",
            "marker": "ink2",
        }
        for index, background in enumerate(DIFF_BACKGROUNDS):
            kind = background.split("-")[0]
            bg = self._bg_index
            if index and self.has256:
                # Tints follow the active dark/light theme; code keeps its syntax ink.
                color = roles["good" if kind == "add" else "bad"]
                weight = (
                    (0.44 if dark else 0.30)
                    if background.endswith("emphasis")
                    else (0.22 if dark else 0.16)
                )
                base = roles["bg"]
                tint = "#" + "".join(
                    f"{round(int(base[i:i+2], 16) * (1-weight) + int(color[i:i+2], 16) * weight):02x}"
                    for i in (1, 3, 5)
                )
                bg = self._heat_index(self._DIFF_COLOR_BASE + index - 1, tint)
            for offset, foreground in enumerate(DIFF_FOREGROUNDS):
                if background == "code" and foreground == "ink" and self._themed_bg:
                    # Reuse the window-background pair for neutral space. A duplicate
                    # pair can make ncurses' blank-run optimization erase to the
                    # terminal default, leaving dark holes in a light diff.
                    self._diff_pairs[background, foreground] = self._BASE_PAIR
                    continue
                role = foregrounds[foreground]
                if foreground == "marker" and kind in ("add", "delete"):
                    role = "good" if kind == "add" else "bad"
                pair = self._DIFF_PAIR + index * len(DIFF_FOREGROUNDS) + offset
                fg = self._color_index(roles[role])
                if foreground == "string" and self.has256:
                    gold = "#f2c66d" if dark else "#8f5e15"
                    fg = self._heat_index(self._DIFF_COLOR_BASE + 4, gold)
                if self._set_pair(pair, fg, bg):
                    self._diff_pairs[background, foreground] = pair

    def paint_change_line(self, stdscr, y: int, x: int, line: ChangeLine, width: int) -> None:
        self.write(stdscr, y, x, shorten(line, width), self.line_attr(line))
        pairs = getattr(self, "_diff_pairs", {})
        for span in line.spans:
            pair = pairs.get((span.background, span.foreground))
            if pair is not None:
                attr = curses.color_pair(pair)
            elif span.foreground == "marker" and span.background != "code":
                attr = curses.color_pair(3 if span.background.startswith("add") else 5)
            else:
                attr = curses.color_pair(
                    {
                        "keyword": 5,
                        "string": 2,
                        "number": 3,
                        "comment": 1,
                        "function": 6,
                        "gutter": 1,
                    }.get(span.foreground, 0)
                )
            if span.background.endswith("emphasis") or span.foreground in ("keyword", "function"):
                attr |= curses.A_BOLD
            if span.x < width:
                self.write(stdscr, y, x + span.x, clip(span.text, width - span.x), attr)

    @staticmethod
    def _set_pair(pair: int, fg: int, bg: int) -> bool:
        # Every init_pair goes through here: a terminal can be color-capable and still
        # pair-starved (minitel1: COLORS=8, COLOR_PAIRS=8 -- pairs 1..7 fit, the heat
        # ramps at 8+/20+ and the bg pair at 32 don't, and init_pair raises ValueError
        # for those, not curses.error). A pair that doesn't fit is skipped: reading it
        # via color_pair() is still legal and renders as the terminal default, so the
        # UI degrades to fewer colors instead of crashing at startup.
        if pair >= getattr(curses, "COLOR_PAIRS", 0):
            return False
        try:
            curses.init_pair(pair, fg, bg)
            return True
        except (curses.error, ValueError):
            return False

    def _reset_scrim(self) -> None:
        self._scrim_colors = {}
        self._scrim_pairs = {}
        self._scrim_next_color = 0
        self._scrim_next_pair = 0

    def backdrop_dims(self) -> bool:
        # Every popup sits on a dimmed view, except the theme picker: there the view
        # behind it IS the preview, so fading it would show the wrong colours.
        app, ws = self.app, self.app.work_workspace
        return bool(
            self.toast_history
            or (ws is None and (self.help or self.whats_new))
            or self.startup_warning is not None
            or self.price_prompt
            or self.star_prompt
            or app.usage_prompt
            or app.range_picker is not None
            or self.demo_menu
            or self.source_menu
            or self.machine_menu
            or self.harness_menu
            or ws is not None
            or self.tag_menu
            or self.whatif_menu
            or self.sort_menu
            or self.launch_menu is not None
            or app._trace_call_menu is not None
        )

    def _scrim_color(self, hexcolor: str) -> int:
        cache = self._scrim_colors
        if hexcolor in cache:
            return cache[hexcolor]
        if not self._can_change:
            idx = nearest_256(hexcolor)  # the stock palette is untouched on this path
            self._index_hex.setdefault(idx, hexcolor)
        elif self._scrim_next_color < self._SCRIM_COLOR_SLOTS:
            slot = self._SCRIM_COLOR_BASE + self._scrim_next_color
            self._scrim_next_color += 1
            idx = self._write_color(slot, hexcolor)
            if idx is None:
                idx = nearest_256(hexcolor)
        else:
            # Out of slots: borrow the closest dimmed colour already loaded.
            rgb = hex_rgb(hexcolor)
            near = min(cache, key=lambda h: sum((a - b) ** 2 for a, b in zip(hex_rgb(h), rgb)))
            idx = cache[near]
        cache[hexcolor] = idx
        return idx

    def _scrim_attr(self, attrs: int) -> int:
        # The dimmed twin of one cell attribute: same bold/underline/reverse, its pair
        # swapped for one whose colours sit halfway to the theme background. A pair whose
        # colours we can't name (terminal default, an unknown index) just gets A_DIM.
        fallback = attrs | curses.A_DIM
        pair = curses.pair_number(attrs & curses.A_COLOR) or self._BASE_PAIR  # bkgd's pair
        try:
            fg, bg = curses.pair_content(pair)
        except (curses.error, ValueError):
            return fallback
        fg_hex, bg_hex = self._index_hex.get(fg), self._index_hex.get(bg)
        if fg_hex is None or bg_hex is None:
            return fallback
        key = (fg_hex, bg_hex)
        dim = self._scrim_pairs.get(key)
        if dim is None:
            if self._scrim_next_pair >= self._SCRIM_PAIRS:
                return fallback
            base = self.app.theme["roles"]["bg"]
            weight = self._SCRIM_WEIGHT
            dim_fg = self._scrim_color(mix(fg_hex, base, weight))
            dim_bg = self._scrim_color(mix(bg_hex, base, weight))
            dim = self._SCRIM_PAIR_BASE + self._scrim_next_pair
            self._scrim_next_pair += 1
            if not self._set_pair(dim, dim_fg, dim_bg):
                return fallback
            self._scrim_pairs[key] = dim
        return (attrs & ~curses.A_COLOR) | curses.color_pair(dim)

    def _begin_scrim(self, on: bool) -> None:
        # Paint what follows dimmed (the view behind a popup) or as-is (the popup). The
        # dimming happens as cells are written: reading them back with inch() can't work,
        # since it ORs a non-ASCII glyph's codepoint into the attribute bits (U+2502 reads
        # as colour pair 0x25).
        if (
            on
            and self._scrim_colorful()
            and (
                self._scrim_next_color > self._SCRIM_COLOR_SLOTS * 3 // 4
                or self._scrim_next_pair > self._SCRIM_PAIRS * 3 // 4
            )
        ):
            self._reset_scrim()  # heat ramps drift; start the cache over between frames
        self._dimmed = on

    def _scrim_colorful(self) -> bool:
        return bool(self.colors_ok and self.has256 and getattr(self, "_themed_bg", False))

    def _ink(self, attr: int) -> int:
        # The attribute to paint with: dimmed while a popup's backdrop is being drawn.
        if not self._dimmed:
            return attr
        return self._scrim_attr(attr) if self._scrim_colorful() else attr | curses.A_DIM

    def apply_background(self, stdscr) -> None:
        # Point the window background at the theme's base pair (ink on bg) so erase()
        # fills every cell with the theme bg and A_NORMAL text reads as theme ink. Called
        # each frame before erase, so a live theme switch repaints the whole screen.
        if not getattr(self, "_themed_bg", False):
            return
        try:
            stdscr.bkgd(" ", curses.color_pair(self._BASE_PAIR))
        except curses.error:
            pass

    def _init_price_heat(self) -> None:
        # The P overlay's cheap→pricey ramp, fixed granularity (PRICE_HEAT_LEVELS).
        hexes = self.app.theme["price_heat"]
        if self._can_change or self.has256:
            for i, hx in enumerate(hexes):
                self._set_pair(
                    PRICE_HEAT_BASE_PAIR + i,
                    self._heat_index(self._PRICE_COLOR_BASE + i, hx),
                    self._bg_index,
                )
        else:
            for i, col in enumerate(heat_palette(PRICE_HEAT_LEVELS, False)):
                self._set_pair(PRICE_HEAT_BASE_PAIR + i, col, self._bg_index)

    def _init_tool_heat(self) -> None:
        # These pairs are filled rectangles: theme heat as background, with
        # black/white foreground selected independently for every shade.
        hexes = ramp(self.app.theme["heat"], TOOL_HEAT_LEVELS)
        ok = []
        for i, hx in enumerate(hexes):
            bg = (
                self._heat_index(self._TOOL_COLOR_BASE + i, hx)
                if self._can_change or self.has256
                else nearest_8(hx)
            )
            ok.append(
                self._set_pair(
                    TOOL_HEAT_BASE_PAIR + i,
                    self._color_index(ink_on(hx)),
                    bg,
                )
            )
        self._tool_heat_ok = all(ok)

    def _init_token_series(self) -> None:
        # The Token economics bar's five categorical fills. Unlike the two heat ramps
        # this one is not a scale, so it never re-derives from the theme's `heat` hexes:
        # it is its own validated pair, picked by whether the theme is dark or light.
        #
        # `_token_series_ok` records whether the pairs actually took. A pair-starved
        # terminal (_set_pair returns False for anything past COLOR_PAIRS) would render
        # every segment in the terminal default -- one indistinguishable blob across a
        # chart whose whole point is telling five things apart -- so the box switches to
        # per-segment glyphs there instead.
        hexes = token_series(bool(self.app.theme.get("dark", True)))
        if self._can_change or self.has256:
            ok = [
                self._set_pair(
                    TOKEN_SERIES_BASE_PAIR + i,
                    self._heat_index(self._TOKEN_COLOR_BASE + i, hx),
                    self._bg_index,
                )
                for i, hx in enumerate(hexes)
            ]
        else:
            ok = [
                self._set_pair(TOKEN_SERIES_BASE_PAIR + i, col, self._bg_index)
                for i, col in enumerate(token_series_ansi())
            ]
        self._token_series_ok = all(ok)

    def _heat_index(self, slot: int, hexcolor: str) -> int:
        # A reusable fixed-slot heat colour: re-init_color the slot on truecolor
        # terminals (so per-frame ramps don't leak indices), else nearest-256. `slot` is
        # a slot NUMBER, not a palette index -- it goes through _write_color so the heat
        # colours get their bold twin like the roles do (the heat cells are drawn
        # A_BOLD, so on a bold-is-bright terminal they are the first thing to shift).
        if self._can_change:
            written = self._write_color(slot, hexcolor)
            if written is not None:
                return written
        idx = nearest_256(hexcolor)
        self._index_hex[idx] = hexcolor
        return idx

    def _sync_heat_palette(self) -> None:
        # Re-init the calendar heat pairs (8..) for the current granularity so +/-
        # restyles live. Colours come from the active theme's ramp, resampled to
        # cal_levels; 8-colour terminals keep the generated ANSI ramp + glyphs.
        # Also reached at runtime (a +/- granularity change), so it carries its own
        # monochrome guard -- there is no pair to init without start_color.
        if not self.colors_ok:
            return
        if self.has256:
            for i, hx in enumerate(ramp(self.app.theme["heat"], self.cal_levels)):
                self._set_pair(
                    8 + i, self._heat_index(self._HEAT_COLOR_BASE + i, hx), self._bg_index
                )
        else:
            for i, col in enumerate(heat_palette(self.cal_levels, False)):
                self._set_pair(8 + i, col, self._bg_index)

    def _heat_cell(self, level: int, levels: int) -> tuple[str, int]:
        # (glyph, attr) for one heat level: a distinct color per level, plus a glyph that
        # keeps levels apart where the color ramp collapses (8-color / mono terminals).
        if level <= 0:
            return HEAT_EMPTY_GLYPH, curses.color_pair(1) | curses.A_DIM
        return heat_glyph(level, levels, self.has256), curses.color_pair(7 + level) | curses.A_BOLD

    def _ranked_row_budget(self, height: int, n: int, notes: int = 0) -> int:
        return trend_views.ranked_row_budget(height, n, notes)

    def _unpriced_note(self, all_rows: list) -> list[str]:
        return list(
            trend_views.unpriced_note(
                all_rows, self.show_api_prices, self._key("trends", "api_prices")
            )
        )

    def _trend_cursor_window(self, n: int, fit: int) -> tuple[int, int, int]:
        idx, start, shown = trend_views.cursor_window(n, self.app.trend_row_index, fit)
        self.app.trend_row_index = idx
        return idx, start, shown

    # The Models ranking's sortable columns, in the order their labels appear in the
    # header -- Share is deliberately absent: it is Cost expressed as a percentage, so
    # a second zone ordering by it would be the same ranking under another name.
    _TREND_MODEL_SORT_COLUMNS = (("name", "Model"), ("cost", "Cost"))

    def trend_models(self, width: int, height: int) -> list[str]:
        all_rows = self.trend_ranked_rows("Models")
        self.app.trend_row_index = max(0, min(self.app.trend_row_index, len(all_rows) - 1))
        return self._adopt_trend_layout(
            trend_views.model_ranking_layout(
                all_rows,
                width,
                height,
                self.app.trend_row_index,
                {
                    "name": self.trend_sort_heading("name", "Model", "Models"),
                    "cost": self.trend_sort_heading("cost", "Cost", "Models"),
                },
                self.box_glyphs(),
            )
        )

    def _mark_trend_sort_header(self, columns: tuple) -> None:
        # Make a Trends ranking's column header clickable. Registered against
        # BOX_HEADER_LINE like every other boxed table's zones; draw_trends turns it
        # into screen coordinates at the y the header actually lands on.
        self._line_sort_headers[self.BOX_HEADER_LINE] = (columns, "trend")

    def trend_providers(self, width: int, height: int) -> list[str]:
        all_rows = self.trend_ranked_rows("Providers")
        columns = (("name", "Provider"), ("cost", "Cost"), ("tokens", "Tokens"), ("count", "Msgs"))
        self.app.trend_row_index = max(0, min(self.app.trend_row_index, len(all_rows) - 1))
        return self._adopt_trend_layout(
            trend_views.provider_ranking_layout(
                all_rows,
                width,
                height,
                self.app.trend_row_index,
                {key: self.trend_sort_heading(key, label, "Providers") for key, label in columns},
                self.box_glyphs(),
                show_api_prices=self.show_api_prices,
                price_key=self._key("trends", "api_prices"),
            )
        )

    def trend_projects(self, width: int, height: int) -> list[str]:
        # The Trends overlay's project ranking: spend by directory over the whole range.
        # Names go through short_path rather than shorten, because a project row IS a
        # path: clipping the tail of ~/SoftwareProjects/opentab leaves every row reading
        # the same identical prefix with the only distinguishing part cut off. Same
        # $HOME fold and interior elision the Projects sidebar uses, so one project reads
        # the same in both places.
        return self._group_table(
            self.trend_ranked_rows("Projects"),
            width,
            "project",
            "Project",
            selectable=True,
            sort_tab="Projects",
            height=height,
            display=short_path,
        )

    def trend_sources(self, width: int, height: int) -> list[str]:
        # The Trends overlay's headline cut: spend by tool across the whole range.
        # Goes straight to _group_table with rows the App already ordered, rather than
        # through source_table: that one also serves the per-scope Harnesses tabs,
        # which have no cursor and no sort of their own -- a Trends sort must not
        # silently re-rank a month's breakdown.
        return self._group_table(
            self.trend_ranked_rows("Harnesses"),
            width,
            "harness",
            "Harness",
            selectable=True,
            sort_tab="Harnesses",
            height=height,
        )

    def source_table(
        self,
        workflows: list[Workflow],
        width: int,
        limit: int | None = None,
        selectable: bool = False,
    ) -> list[str]:
        # Spend grouped by the *tool* it came from (OpenCode / Claude Code / Codex).
        # Shared by the Trends "Harnesses" tab (whole range, selectable: the rows get
        # the trend cursor + Enter drill) and the per-month/day/project "Harnesses"
        # detail tabs (a scoped slice, plain). Subscription rows (Claude Code,
        # Codex) cost $0 until "$" reprices their tokens, so the bar reacts live.
        sortable = self.view != "session" and self.on_sources_tab and not self.trends
        rows = self.source_rows(workflows)
        if sortable:
            rows = self.sorted_spend_rows(rows, "source")
        return self._group_table(
            rows, width, "harness", "Harness", limit, selectable, source_sort=sortable
        )

    SOURCE_SORT_COLUMNS = (
        ("harness", "Harness"),
        ("cost", "Cost"),
        ("tokens", "Tokens"),
        ("sessions", "Sess"),
    )

    def _source_sort_headings(self, token_columns: tuple) -> dict[str, str]:
        return {
            {"harness": "name", "sessions": "count"}.get(key, key): self.spend_sort_heading(
                "source", key, label
            )
            for key, label in self.SOURCE_SORT_COLUMNS + token_columns
        }

    def machine_table(
        self,
        workflows: list[Workflow],
        width: int,
        limit: int | None = None,
        selectable: bool = False,
    ) -> list[str]:
        # The source_table twin for the fleet view: spend grouped by the *machine* it
        # ran on. Same rendering, different grouping -- the Trends "Machines" tab and
        # (later) the per-scope Machines detail tabs.
        return self._group_table(
            self.machine_rows(workflows), width, "machine", "Machine", limit, selectable
        )

    # What a _group_row spends on everything but the name and the bar: the marker, the
    # column gutters and the Cost/Share/Tokens/Sess cells. Both frames of this table --
    # the line-based preview (_group_table) and the zoom picker (_draw_dimension_picker)
    # -- size themselves with it, so a column can't shift on Enter.
    _GROUP_FIXED = 40

    # The name column reserves this much on top of its label, so the sort arrow the
    # Trends frame appends (" v") has somewhere to go. Reserved in BOTH frames, sorted
    # or not: the picker and the preview must measure the same pane, or a column shifts
    # on Enter.
    _SORT_ARROW_W = 2

    @staticmethod
    def _group_widths(rows: list, col: str, width: int, display=shorten) -> tuple[int, int]:
        return table_group_widths(rows, col, width, display)

    # The shared ranked table's sortable columns, in drawn order. Share is absent for
    # the same reason it is on the Models ranking: it is Cost as a percentage.
    _GROUP_SORT_COLUMNS = (("cost", "Cost"), ("tokens", "Tokens"), ("count", "Sess"))

    def _group_header(
        self,
        col: str,
        namew: int,
        barw: int,
        sort_tab: str | None = None,
        token_columns: tuple = (),
    ) -> str:
        headings = (
            {
                key: self.trend_sort_heading(key, label, sort_tab)
                for key, label in (("name", col), *self._GROUP_SORT_COLUMNS)
            }
            if sort_tab
            else None
        )
        return table_group_header(col, namew, barw, headings, token_columns)

    @staticmethod
    def _group_row(
        name: str,
        it,
        marker: str,
        namew: int,
        barw: int,
        peak: float,
        total: float,
        display=shorten,
        token_columns: tuple = (),
    ) -> str:
        return table_group_row(name, it, marker, namew, barw, peak, total, display, token_columns)

    def _group_table(
        self,
        all_rows: list,
        width: int,
        noun: str,
        col: str,
        limit: int | None = None,
        selectable: bool = False,
        sort_tab: str | None = None,
        height: int | None = None,
        display=shorten,
        source_sort: bool = False,
    ) -> list[str]:
        if selectable:
            self.app.trend_row_index = max(0, min(self.app.trend_row_index, len(all_rows) - 1))
        headings = (
            {
                key: self.trend_sort_heading(key, label, sort_tab)
                for key, label in (("name", col), *self._GROUP_SORT_COLUMNS)
            }
            if sort_tab
            else None
        )
        if sort_tab:
            return self._adopt_trend_layout(
                trend_views.group_ranking_layout(
                    all_rows,
                    width,
                    noun,
                    col,
                    self.box_glyphs(),
                    limit=limit,
                    cursor=self.app.trend_row_index,
                    selectable=selectable,
                    height=height,
                    headings=headings,
                    show_api_prices=self.show_api_prices,
                    price_key=self._key("trends", "api_prices"),
                    display=display,
                )
            )
        layout = table_group_table_layout(
            all_rows,
            width,
            noun,
            col,
            self.box_glyphs(),
            limit=limit,
            cursor=self.app.trend_row_index,
            selectable=selectable,
            height=height,
            headings=self._source_sort_headings(group_token_columns(all_rows))
            if source_sort
            else None,
            show_api_prices=self.show_api_prices,
            price_key=self._key("trends", "api_prices"),
            display=display,
        )
        self._box_headers.add(layout.lines[layout.header_line])
        if source_sort:
            self._line_sort_headers[layout.header_line] = (
                self.SOURCE_SORT_COLUMNS + group_token_columns(all_rows),
                "source",
            )
        if selectable:
            self.app.trend_row_index = layout.cursor
            self._trend_rows_at = (
                (layout.body_start or 0, layout.window_count, layout.window_start)
                if layout.body_start is not None
                else None
            )
        return list(layout.lines)

    def trend_machines(self, width: int, height: int) -> list[str]:
        # The Trends overlay's fleet cut: spend by machine across the whole range.
        # Pre-ordered by the App, like trend_sources (machine_table also serves the
        # per-scope Machines tabs, which carry no sort).
        return self._group_table(
            self.trend_ranked_rows("Machines"),
            width,
            "machine",
            "Machine",
            selectable=True,
            sort_tab="Machines",
            height=height,
        )

    def trend_drill_lines(self, width: int, height: int) -> list[str]:
        kind, key = self.trend_drill
        rows = self.trend_drill_sessions()
        self.app.trend_drill_index = max(0, min(self.app.trend_drill_index, len(rows) - 1))
        _index, start, shown = trend_views.cursor_window(
            len(rows),
            self.app.trend_drill_index,
            trend_views.ranked_row_budget(height, len(rows)),
        )
        projected = [
            trend_views.DrillSession(
                workflow.created_at[:10],
                cost,
                tok,
                self.src_col(workflow),
                self.session_marks(workflow) + self.titled(workflow),
            )
            for workflow, cost, tok in rows[start : start + shown]
        ]
        return self._adopt_trend_layout(
            trend_views.drill_layout(
                kind,
                key,
                projected,
                width,
                len(rows),
                sum(cost for _workflow, cost, _tokens in rows),
                sum(tokens for _workflow, _cost, tokens in rows),
                start,
                self.src_col(),
                self.box_glyphs(),
            )
        )

    # The frame every panel/overlay/modal is drawn with: heavy box-drawing glyphs.
    # They are Unicode, so they need the same UTF-8 screen the block-glyph charts do
    # (cli.enable_unicode_locale forces one). Where they don't, the locale-independent
    # ACS line set is drawn instead -- a light frame beats a frame of garbage bytes,
    # which is what curses silently paints there (see util.unicode_screen: it does not
    # raise, so this has to be *asked* rather than caught). Resolved once, on the first
    # frame: a screen does not change its encoding mid-run.
    _HEAVY_FRAME = ("┏", "┓", "┗", "┛", "━", "┃")
    _heavy_frame: bool | None = None

    def frame_app(self, stdscr: curses.window, height: int, width: int) -> None:
        # The border around the whole UI, drawn in screen coordinates before draw()
        # shifts the origin into it. Structural grey (pair 4, the keybar's colour), never
        # the focus accent: it is chrome, not a panel that can take focus -- the active
        # panel has to stay the brightest border on screen.
        self.draw_frame(stdscr, 0, 0, height, width, curses.color_pair(4))

    def box(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        h: int,
        w: int,
        title: str,
        active: bool = False,
    ) -> None:
        if h <= 1 or w <= 1:
            return
        border_attr = curses.color_pair(6) | curses.A_BOLD if active else curses.A_NORMAL
        title_attr = border_attr if active else curses.color_pair(1) | curses.A_BOLD
        self.draw_frame(stdscr, y, x, h, w, border_attr)
        self.write(stdscr, y, x + 2, f" {shorten(title, w - 6)} ", title_attr)

    def draw_frame(self, stdscr: curses.window, y: int, x: int, h: int, w: int, attr: int) -> None:
        if Renderer._heavy_frame is None:
            Renderer._heavy_frame = unicode_screen()
        if self._heavy_frame:
            try:
                self.frame(stdscr, y, x, h, w, attr, *self._HEAVY_FRAME)
                return
            except (UnicodeEncodeError, OverflowError):
                # Only a NARROW (non-ncursesw) curses build can get here: it encodes the
                # str itself, and complains either way -- UnicodeEncodeError when the
                # window's encoding has no such character, OverflowError when it has one
                # that doesn't fit a chtype's single byte (any multibyte glyph on a UTF-8
                # window). No build we ship on is narrow (windows-curses is PDC_WIDE +
                # HAVE_NCURSESW), and a wide one never raises here -- unicode_screen()
                # already ruled. Kept because the cost of being wrong is a crash on the
                # first frame, on a platform CI only smoke-tests the import of.
                Renderer._heavy_frame = False
        self.frame(
            stdscr,
            y,
            x,
            h,
            w,
            attr,
            curses.ACS_ULCORNER,
            curses.ACS_URCORNER,
            curses.ACS_LLCORNER,
            curses.ACS_LRCORNER,
            curses.ACS_HLINE,
            curses.ACS_VLINE,
        )

    def frame(
        self,
        stdscr: curses.window,
        y: int,
        x: int,
        h: int,
        w: int,
        attr: int,
        ul: int | str,
        ur: int | str,
        ll: int | str,
        lr: int | str,
        horiz: int | str,
        vert: int | str,
    ) -> None:
        y += self.oy
        x += self.ox
        attr = self._ink(attr)
        stdscr.addch(y, x, ul, attr)
        stdscr.addch(y, x + w - 1, ur, attr)
        stdscr.addch(y + h - 1, x, ll, attr)
        # The app frame's lower-right corner is the screen's very last cell: curses puts
        # the glyph there and then reports an error because it cannot advance the cursor
        # past it. The cell is drawn; only the cursor move failed, so swallow it. (insch,
        # the usual escape hatch, is no good here -- it takes a chtype, i.e. one byte.)
        try:
            stdscr.addch(y + h - 1, x + w - 1, lr, attr)
        except curses.error:
            pass
        if isinstance(horiz, str):
            # hline/vline take a chtype -- a single *byte* -- so a multibyte glyph
            # raises OverflowError there. Run them through addstr/addch instead, the
            # same wide-character path every other Unicode glyph on screen takes. The
            # horizontal run stops one cell short of the right border, so it never
            # writes the last column of the screen (which addstr can't).
            stdscr.addstr(y, x + 1, horiz * (w - 2), attr)
            stdscr.addstr(y + h - 1, x + 1, horiz * (w - 2), attr)
            for row in range(y + 1, y + h - 1):
                stdscr.addch(row, x, vert, attr)
                stdscr.addch(row, x + w - 1, vert, attr)
        else:
            stdscr.hline(y, x + 1, horiz, w - 2, attr)
            stdscr.hline(y + h - 1, x + 1, horiz, w - 2, attr)
            stdscr.vline(y + 1, x, vert, h - 2, attr)
            stdscr.vline(y + 1, x + w - 1, vert, h - 2, attr)

    def hline(self, stdscr: curses.window, y: int, x: int, w: int) -> None:
        # A light rule across w content cells (the header/footer separators). Inside the
        # app frame the last content column is an ordinary cell, so the rule runs the
        # full width and meets the border instead of stopping a column short of it.
        # ACS_* exist only after initscr(), and a narrow build may not carry them at
        # all -- fall back to ASCII rather than raising mid-paint (as _paint_scrollbar does).
        glyph = getattr(curses, "ACS_HLINE", "-")
        if self._dimmed:
            stdscr.hline(y + self.oy, x + self.ox, glyph, max(0, w), self._ink(0))
        else:
            stdscr.hline(y + self.oy, x + self.ox, glyph, max(0, w))

    def write(self, stdscr: curses.window, y: int, x: int, text: str, attr: int = 0) -> None:
        height, width = stdscr.getmaxyx()
        y += self.oy
        x += self.ox
        if y < 0 or y >= height or x < 0 or x >= width:
            return
        try:
            # Clip by display cells, not codepoints, so wide (CJK) text never
            # overflows the row and wraps. The clip is against the *screen* edge, so
            # inside the app frame it stops one cell short of the right border --
            # which is the cell the border itself occupies.
            stdscr.addstr(y, x, clip(text, max(0, width - x - 1)), self._ink(attr))
        except curses.error:
            pass

    def write_selected_bars(self, stdscr: curses.window, y: int, x: int, text: str) -> None:
        # Repaint the block-glyph bar runs of a row just written with A_REVERSE:
        # reverse video renders a block in the pair's background colour, so the
        # spend bar reads as a theme-bg hole in the highlight band. Overdrawing
        # the runs non-reversed in the focus accent keeps the bar legible (a full
        # block fills its cell, so the band shows no seam around it).
        for match in BAR_GLYPH_PATTERN.finditer(text):
            self.write(
                stdscr,
                y,
                x + display_width(text[: match.start()]),
                match.group(0),
                curses.color_pair(6) | curses.A_BOLD,
            )

    def write_rich(self, stdscr: curses.window, y: int, x: int, text: str, attr: int = 0) -> None:
        self.write(stdscr, y, x, text, attr)
        if attr & curses.A_BOLD and text.startswith("# "):
            return
        if text.lstrip().startswith("ID:"):
            return  # session ids can contain money/token-like runs; don't recolor them
        for match in MONEY_PATTERN.finditer(text):
            self.write(
                stdscr,
                y,
                x + display_width(text[: match.start()]),
                match.group(0),
                self.money_attr(match.group(0)),
            )
        for match in TOKEN_PATTERN.finditer(text):
            token_text = match.group(0)
            self.write(
                stdscr,
                y,
                x + display_width(text[: match.start()]),
                token_text,
                self.token_attr(token_text),
            )

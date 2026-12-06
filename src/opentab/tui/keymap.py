"""Shared key metadata for the footer and help overlay.

Availability predicates keep both renderings synchronized. Labels come from the live
binding map: bare action tokens show the primary key and ``action*`` shows every key;
literal overrides are reserved for non-bindings such as mouse and panel labels. Keep
summaries short; detailed behavior belongs in the key documentation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, NamedTuple, Union

from opentab.tui.bindings import BY_NAME, parse_key, pretty_key

if TYPE_CHECKING:  # Avoid a runtime App import cycle.
    from opentab.tui.app import App

Text = Union[str, Callable[["App"], str]]
Ctx = Union[str, Callable[["App"], str]]

WORK_ACTIONS = frozenset({"work", "work_from_session", "assign_work", "work_state"})
ORG_ACTIONS = WORK_ACTIONS | frozenset(
    {
        "edit_tags",
        "select_root",
        "clear_selection",
        "bulk_add_tags",
        "bulk_remove_tags",
        "export_annotated",
    }
)


def _clause(app: App, template: str, *actions: str, ctx: str = "home") -> str:
    """A help clause naming the keys bound to these actions; empty when none is."""
    keys = " / ".join(filter(None, (app.keymap.label(ctx, a) for a in actions)))
    return template.format(keys) if keys else ""


def org_browsing(app: App) -> bool:
    return not in_conversation_search(app) and not _on_trace(app)


def _effective_labels(app: App, ctx: str, action: str) -> list[str]:
    if ctx == "org" or not app.org_available:
        return app.keymap.labels(ctx, action)
    return [
        pretty_key(spec)
        for spec in app.keymap.specs(ctx, action)
        if ctx
        not in {
            "main",
            "work",
            "prices",
            "prices.sessions",
            "trends",
            "trends.chart",
            "trends.drill",
        }
        or not org_browsing(app)
        or all(app.org_action(code) is None for code in parse_key(spec))
    ]


def _effective_label(app: App, ctx: str, action: str) -> str:
    labels = _effective_labels(app, ctx, action)
    return labels[0] if labels else ""


def _keys_text(app: App, ctx: str, tokens: tuple[str, ...], between: str, within: str) -> str:
    # Unbound actions vanish rather than advertising unusable keys.
    parts = []
    for token in tokens:
        every = token.endswith("*")
        labels = _effective_labels(app, ctx, token.rstrip("*"))
        if not labels:
            continue
        parts.append(within.join(labels) if every else labels[0])
    return between.join(parts)


class Key(NamedTuple):
    id: str
    section: str = "global"
    ctx: Ctx = "main"
    actions: tuple[str, ...] = ()
    keys: Text | None = None
    summary: Text = ""
    when: Callable[[App], bool] | None = None
    chip: Text | None = None
    chip_actions: tuple[str, ...] | None = None
    active: Callable[[App], bool] | None = None
    segments: Callable[[App], list] | None = None

    def _org_layer(self, app: App) -> bool:
        # Work actions exist only in the Org layer; tag actions are main-keymap
        # commands that Org mode merely re-labels while it is on.
        if not self.actions or self.actions[0] not in ORG_ACTIONS:
            return False
        return self.actions[0] in WORK_ACTIONS or (app.org_active and org_browsing(app))

    def context(self, app: App) -> str:
        if self._org_layer(app):
            return "org"
        return self.ctx(app) if callable(self.ctx) else self.ctx

    def shown(self, app: App) -> bool:
        if self._org_layer(app) and (not app.org_active or not org_browsing(app)):
            return False
        return self.when is None or bool(self.when(app))

    def text(self, app: App) -> str:
        return self.summary(app) if callable(self.summary) else self.summary

    def label(self, app: App) -> str:
        if self.keys is not None:
            return self.keys(app) if callable(self.keys) else self.keys
        return _keys_text(app, self.context(app), self.actions, between="  ", within="  ")

    def chip_keys(self, app: App) -> str:
        return _keys_text(
            app, self.context(app), self.chip_actions or self.actions, between="/", within=","
        )

    def chip_segments(self, app: App) -> list[tuple[str, bool]]:
        if self.segments is not None:
            segs = self.segments(app)
            if segs:
                return segs
        if self.chip is None:
            return []
        word = self.chip(app) if callable(self.chip) else self.chip
        keys = self.chip_keys(app)
        if not keys and (self.chip_actions or self.actions):
            # Never offer a footer action the user explicitly unbound.
            return []
        label = f"{keys} {word}" if keys else str(word)
        return [(label, bool(self.active(app)) if self.active else False)]

    def footer_segments(self, app: App) -> list[tuple[str, str]]:
        """Style keys separately from labels, preserving composite active tokens."""
        segments = self.chip_segments(app)
        if not segments:
            return []
        text = "".join(text for text, _active in segments)
        if self.id == "mode":
            boundary = len(text) - len(" mode")
        elif self.id == "trends-chart-cursor":
            boundary = len(_chart_arrows(app))
        elif self.id == "home-panels":
            boundary = len(_home_panel_keys(app))
        else:
            boundary = len(self.chip_keys(app))
        out = []
        offset = 0
        for text, active in segments:
            cut = max(0, min(len(text), boundary - offset))
            if cut:
                out.append((text[:cut], "active" if active else "key"))
            if cut < len(text):
                label = text[cut:]
                # Only title-case the first label character, never names or shortcuts.
                if offset + cut <= boundary + 1:
                    pad = len(label) - len(label.lstrip())
                    label = label[:pad] + label[pad : pad + 1].upper() + label[pad + 1 :]
                style = "key" if self.id == "tab-focus" and len(segments) > 1 else "label"
                out.append((label, "active" if active else style))
            offset += len(text)
        if self.id == "home-widgets" and not getattr(app, "home_layout_seen", True):
            # Until the first e, the layout chip pulses: most people never open help.
            out = [(text, "pulse") for text, _style in out]
        return out


# Context follows handle_key precedence, not the raw open flags. Trends and Prices cover
# each other -- whichever was opened last owns the keyboard, and advertising the covered
# overlay's keys would be wrong -- so both read the top of App's overlay stack.
def in_prices(app: App) -> bool:
    return app.overlay_top == "prices"


def in_price_list(app: App) -> bool:
    return in_prices(app) and app.prices_model is None


def in_price_drill(app: App) -> bool:
    return in_prices(app) and app.prices_model is not None


def in_trends(app: App) -> bool:
    return app.overlay_top == "trends"


def in_home(app: App) -> bool:
    return app.overlay_top == "home"


def in_main(app: App) -> bool:
    return (
        not app.overlay_top
        and not in_conversation_search(app)
        and getattr(app, "work_workspace", None) is None
    )


def _tag_keys_reachable(app: App) -> bool:
    # Overlays do not dispatch main tag keys; only the Org layer targets their rows.
    return in_main(app) or (app.org_active and org_browsing(app))


def in_conversation_search(app: App) -> bool:
    workspace = getattr(app, "conversation_search", None)
    return bool(workspace is not None and workspace.active)


def search_commands(app: App) -> bool:
    return in_conversation_search(app) and not (
        app.conversation_search.editing
        or app.conversation_search.filter_field
        or app.conversation_search.filter_menu
    )


def in_zoom(app: App) -> bool:
    return in_main(app) and app.view == "zoom"


def in_session(app: App) -> bool:
    return in_main(app) and app.view == "session"


def binding_context(app: App) -> str:
    """Context described by Help, excluding the Help pager itself."""
    if in_conversation_search(app):
        workspace = app.conversation_search
        if workspace.filter_menu:
            return "menu.search-project" if workspace.filter_menu == "project" else "menu"
        return "search.edit" if workspace.editing or workspace.filter_field else "search"
    if app.work_workspace is not None:
        return "work"
    if in_prices(app):
        return "prices.sessions" if in_price_drill(app) else "prices"
    if in_home(app):
        return "home"
    if in_trends(app):
        if app.trend_drill is not None:
            return "trends.drill"
        if app.trend_focus and trend_tab(app) in ("Daily", "Weekly", "Monthly", "Calendar"):
            return "trends.chart"
        return "trends"
    return "main"


def _picker_context(app: App) -> str:
    return "help" if app.help else binding_context(app)


def _conversation_search_context(app: App) -> str:
    if app.help:
        return "help"
    if app.whats_new:
        return "whats-new"
    if app.toast_history:
        return "notices"
    return binding_context(app)


def _sort_ctx(app: App) -> str:
    return "prices" if in_prices(app) else "main"


def context_label(app: App) -> str:
    prefix = "ORG · " if app.org_active else ""
    return prefix + _context_label(app)


def _context_label(app: App) -> str:
    if app.work_workspace is not None:
        return "Work · item" if app.work_workspace.item_id else "Work"
    if in_conversation_search(app):
        workspace = app.conversation_search
        return "Conversation search · reader" if workspace.reader else "Conversation search"
    if in_price_drill(app):
        return "Prices · sessions"
    if in_prices(app):
        return "Prices"
    if in_home(app):
        return "Home"
    if in_trends(app):
        if app.trend_model_drill:
            return "Trends · Models · " + ("Economics" if app.trend_economics else "Sessions")
        return f"Trends · {trend_tab(app)}"
    tab = app.active_tab_name()
    if app.view == "session":
        if app.active_subagent_turns:
            return f"session · Subagents · {app.subagent_turns_title()} · Turns"
        return f"session · {tab}"
    if app.view == "zoom":
        return f"zoom · {tab}"
    if app.flat_browse_mode:
        # Flat modes have no focused sidebar panel; use the mode table's label.
        return f"browse · {app.browse_mode_spec.label}"
    return f"browse · {app.focus.capitalize()}"


def trend_tab(app: App) -> str:
    return app.trend_tabs[app.trend_tab % len(app.trend_tabs)]


def _summary_trend(app: App) -> bool:
    return app.trend_drill is None and trend_tab(app) == "Summary"


def _ranked_trend(app: App) -> bool:
    # Sortable-column vocabulary is the single source for which tabs are ranked rows.
    return bool(app.trend_sort_options())


def _home_panel_keys(app: App) -> str:
    last = min(9, max(7, len(app.home_shown_widgets())))  # past 9, Tab steps on
    labels = [app.keymap.label("home", f"panel_{i}") for i in range(1, last + 1)]
    if labels == [str(i) for i in range(1, last + 1)]:
        return f"1-{last}"
    return "/".join(label for label in labels if label)


def _trend_pager_alias(app: App) -> str:
    return _keys_text(app, binding_context(app), ("older", "newer"), between=" ", within=" ")


def _trend_jk(app: App) -> str:
    if app.trend_economics:
        return "scroll token economics"
    if _summary_trend(app):
        return "scroll the summary"
    if app.trend_drill is not None:
        return "move in the list"
    if _ranked_trend(app):
        return "move the row cursor"
    alias = _trend_pager_alias(app)
    suffix = f" ({alias} too)" if alias else ""
    return {
        "Daily": f"page the month{suffix}",
        "Weekly": f"page the week{suffix}",
        "Calendar": f"page the year{suffix}",
    }.get(trend_tab(app), "")


def _chart_arrows(app: App) -> str:
    return _keys_text(
        app,
        "trends.chart",
        ("cursor_left", "cursor_up", "cursor_down", "cursor_right"),
        between=" ",
        within=" ",
    )


def _trend_enter(app: App) -> str:
    if app.trend_economics:
        return "show the sessions that used this model"
    if app.trend_drill is not None:
        return "open the session"
    if _ranked_trend(app):
        return (
            "this model's economics and sessions"
            if trend_tab(app) == "Models"
            else "the sessions behind this row"
        )
    if app.trend_focus:
        return "drill into the picked bar / day"
    return f"focus the chart — then {_chart_arrows(app)} pick"


def _trend_close_summary(app: App) -> str:
    if app.trend_focus or app.trend_drill is not None:
        back = _effective_label(app, binding_context(app), "back")
        close = _keys_text(app, binding_context(app), ("close*",), between="", within=" / ")
        return f"leave the focused chart / the drill ({back}), or close ({close})"
    return "close"


def _on_turns(app: App) -> bool:
    return in_session(app) and app._on_turns_tab()


def _on_trace(app: App) -> bool:
    return in_main(app) and _on_turns(app) and app.active_trace_drill is not None


def _on_change_diff(app: App) -> bool:
    return in_session(app) and app.active_tab_name() == "Changes" and app._change_drill


def _hide_prompts_chip(app: App) -> list[tuple[str, bool]]:
    # Footer room only where prompts show, or anywhere while lit; Help always lists it.
    if not (app.hide_prompts or _on_turns(app) or app._on_subagents_tab()):
        return []
    keys = _keys_text(app, "main", ("hide_prompts",), between="/", within=",")
    if not keys:
        return []
    word = "prompts·hidden" if app.hide_prompts else "hide prompts"
    return [(f"{keys} {word}", app.hide_prompts)]


def _trace_available(app: App) -> bool:
    wf = app.current_session()
    return bool(wf is not None and app.session_supports_trace(wf.id))


def _enter_opens_something(app: App) -> bool:
    if not in_main(app):
        return False
    if app.view == "browse":
        return True
    if app.view == "zoom":
        # Every pickerized tab, not just the three that shipped first: Models and
        # Machines drill too, and a key the footer hides is a key nobody finds.
        return app.active_tab_name() in ("Sessions", "Projects", "Harnesses", "Models", "Machines")
    if _on_turns(app):
        if app.active_subagent_turns and (not app._subagent_turn_rows or app._subagent_turns_error):
            return False
        if app.active_trace_drill is not None:
            return not app.trace_expanded and app.renderer.trace_output_target() is not None
        wf = app.current_session()
        return app.active_turn_drill is None or wf is not None
    if app._on_subagents_tab():
        return app.active_subagent_drill is None or not app.subagent_turns_unavailable()
    if app.active_tab_name() == "Tools":
        wf = app.current_session()
        if wf is None:
            return False
        return app.active_tool_drill is None or bool(app.selected_tool_calls(wf.id))
    if app.active_tab_name() == "Changes":
        return not app._change_drill and app.selected_change_file() is not None
    return False


def _enter_summary(app: App) -> str:
    if app.view == "browse":
        what = (
            "harness"
            if app.browse_mode == "harnesses"
            else app.browse_mode.rstrip("s")
            if app.flat_browse_mode
            else app.focus.rstrip("s")
        )
        return f"drill into the selected {what}"
    tab = app.active_tab_name()
    if tab == "Sessions":
        return "open the selected session"
    if _on_turns(app):
        if app.active_trace_drill is not None:
            return "expand / collapse the output of the selected tool call"
        return (
            (
                "open the selected turn"
                if _trace_available(app)
                else "open the selected turn's numeric token breakdown; no output expansion is available"
            )
            if app.reading_turn_list
            else "open the selected prompt"
        )
    if tab == "Models":
        return "this model's economics and sessions, within this scope"
    if tab == "Subagents":
        return (
            "open this execution's turns"
            if app.active_subagent_drill is not None
            else "inspect the selected execution"
        )
    if tab == "Tools":
        return (
            "open the owning turn"
            if app.active_tool_drill is not None
            else "inspect the selected tool or namespace"
        )
    if tab == "Changes":
        return "inspect the selected file's recorded edits"
    return "its sessions, within this scope"


def _aliases_summary(app: App, ctx: str, actions: tuple[str, ...], base: str) -> str:
    extra = " ".join(lab for a in actions for lab in _effective_labels(app, ctx, a)[1:])
    return f"{base} ({extra} too)" if extra else base


def _panel_keys_label(app: App) -> str:
    digits = _keys_text(app, "main", ("panel_1",), between=" ", within=" ")
    if not app.flat_browse_mode:
        digits = _keys_text(app, "main", ("panel_1", "panel_2", "panel_3"), between=" ", within=" ")
    detail = _effective_label(app, "main", "panel_detail")
    return f"{digits}  {detail}" if detail else digits


def _panel_summary(app: App) -> str:
    p1 = _effective_label(app, "main", "panel_1")
    p0 = _effective_label(app, "main", "panel_detail")
    if app.flat_browse_mode:
        return f"{p1} the {app.browse_mode_spec.label} list · {p0} the detail pane"
    return "jump to a panel — its number is in its title"


def _mode_keys(app: App) -> str:
    tokens = tuple(mode.action for mode in app.BROWSE_MODES)
    return _keys_text(app, "main", tokens, between="  ", within="  ")


def _mode_segments(app: App) -> list:
    # Derive from BROWSE_MODES so newly registered modes reach the footer automatically.
    segs: list = []
    for mode in app.BROWSE_MODES:
        label = _effective_label(app, "main", mode.action)
        if not label:
            continue
        if segs:
            segs.append(("/", False))
        segs.append((label, app.browse_mode == mode.key))
    if segs:
        segs.append((" mode", False))
    return segs


def _tab_focus_segments(app: App) -> list:
    if app.view != "browse" or app.browse_mode != "time":
        return []
    tab = _effective_label(app, "main", "cycle_panel")
    return [
        (f"{tab} ", False),
        ("yr", app.focus == "years"),
        ("/", False),
        ("mo", app.focus == "months"),
        ("/", False),
        ("day", app.focus == "days"),
    ]


# Help and footer use different orderings over the same entries.

KEYS: tuple[Key, ...] = (
    Key(
        id="org-toggle",
        ctx="org",
        actions=("toggle",),
        section="here",
        summary=lambda app: "leave Org mode (not saved)"
        if app.org_active
        else "enter Org mode: tags and work items (experimental)",
        when=lambda app: app.org_available and org_browsing(app),
        chip=lambda app: "leave ORG" if app.org_active else "Org mode",
        active=lambda app: app.org_active,
    ),
    Key(
        id="work-state",
        ctx="org",
        actions=("work_state",),
        section="here",
        summary="choose this session's work-item state",
        chip="state",
        when=lambda app: app.work_items_active
        and app.work_workspace is None
        and app.bookmark_target() is not None,
    ),
    Key(
        id="search-edit",
        ctx=binding_context,
        actions=("edit",),
        summary="focus the query input",
        section="here",
        when=in_conversation_search,
        chip="query",
    ),
    Key(
        id="search-filters",
        ctx=binding_context,
        actions=("filters",),
        summary="choose project, harness and message-date filters",
        section="here",
        when=lambda app: in_conversation_search(app)
        and not app.conversation_search.filter_menu
        and not app.conversation_search.filter_field,
        chip="filters",
    ),
    Key(
        id="search-open",
        ctx=binding_context,
        actions=("open",),
        summary=lambda app: "apply the scope"
        if app.conversation_search.filter_field
        else "finish typing and focus results"
        if app.conversation_search.editing
        else "open the selected message",
        section="here",
        when=lambda app: in_conversation_search(app) and not app.conversation_search.reader,
        chip=lambda app: "apply"
        if app.conversation_search.filter_field
        else "results"
        if app.conversation_search.editing
        else "read",
    ),
    Key(
        id="search-tabs",
        ctx="search",
        actions=("prev_tab", "next_tab"),
        summary="switch Results / Conversation; keep each reading position",
        section="here",
        when=search_commands,
        chip="tabs",
    ),
    Key(
        id="search-focus",
        ctx=binding_context,
        actions=("focus_next", "focus_previous"),
        summary=lambda app: "finish query editing and focus results / preview"
        if app.conversation_search.editing
        else "move focus between results and preview",
        section="here",
        when=lambda app: in_conversation_search(app)
        and not app.conversation_search.filter_field
        and not app.conversation_search.reader,
        chip="focus",
    ),
    Key(
        id="search-preview-scroll",
        ctx="search",
        actions=("preview_down", "preview_up"),
        summary="scroll preview without moving the selected result",
        section="here",
        when=lambda app: search_commands(app) and not app.conversation_search.reader,
        chip="preview",
    ),
    Key(
        id="search-move",
        ctx=binding_context,
        actions=("down", "up", "page_down", "page_up"),
        summary="select results / scroll the focused pane",
        section="nav",
        when=lambda app: in_conversation_search(app) and not app.conversation_search.filter_field,
        chip_actions=("down", "up"),
        chip="scroll",
    ),
    Key(
        id="search-help",
        ctx="search",
        actions=("help",),
        summary="show search controls",
        section="here",
        when=search_commands,
        chip="help",
    ),
    Key(
        id="search-help-scroll",
        ctx="help",
        actions=("down", "up"),
        summary="scroll help (PgUp/PgDn also page)",
        section="nav",
        when=lambda app: in_conversation_search(app) and app.conversation_search.help,
        chip="scroll",
    ),
    Key(
        id="search-help-close",
        ctx="help",
        actions=("close",),
        summary="close help and return to search",
        section="nav",
        when=lambda app: in_conversation_search(app) and app.conversation_search.help,
        chip="close",
    ),
    Key(
        id="search-scope-menu",
        ctx="search",
        actions=("scope_menu",),
        summary="choose All sessions / This session",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-reset",
        ctx="search",
        actions=("reset_filters",),
        summary="clear project, harness and dates; keep session scope and query",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-filter-choose",
        ctx=binding_context,
        actions=("select",),
        summary="apply the highlighted filter",
        section="here",
        when=lambda app: in_conversation_search(app) and bool(app.conversation_search.filter_menu),
        chip=lambda app: "choose" if app.conversation_search.filter_menu == "filters" else "apply",
    ),
    Key(
        id="search-filter-cancel",
        ctx=binding_context,
        actions=("cancel",),
        summary="back from the filter picker",
        section="here",
        when=lambda app: in_conversation_search(app) and bool(app.conversation_search.filter_menu),
        chip="back",
    ),
    Key(
        id="search-session",
        ctx="search",
        actions=("scope_session",),
        summary="search only the selected result's session",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-all",
        ctx="search",
        actions=("scope_all",),
        summary="search all sessions; keep other filters",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-project",
        ctx="search",
        actions=("scope_project",),
        summary="search known projects and choose one (All projects clears)",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-harness",
        ctx="search",
        actions=("scope_harness",),
        summary="filter by a supported conversation harness, or all",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-date",
        ctx="search",
        actions=("scope_date",),
        summary="choose Today, Last 7/30 days or custom message dates (UTC)",
        section="here",
        when=search_commands,
    ),
    Key(
        id="search-launch",
        ctx="search",
        actions=("launch",),
        summary="launch or copy this session's resume command",
        section="here",
        when=lambda app: search_commands(app) and app.launch_session() is not None,
        chip="launch",
    ),
    Key(
        id="search-index",
        ctx="search",
        actions=("index",),
        summary="update the search index (saves sensitive messages as local plaintext)",
        section="here",
        when=search_commands,
        chip="index",
    ),
    Key(
        id="search-window",
        ctx="search",
        actions=("previous", "next"),
        summary="read earlier / later messages or remaining text",
        section="here",
        when=lambda app: in_conversation_search(app) and app.conversation_search.reader,
        chip="earlier/later",
    ),
    Key(
        id="search-edit-text",
        ctx="search.edit",
        actions=("erase", "clear"),
        summary="erase / clear typed text",
        section="here",
        when=lambda app: in_conversation_search(app)
        and (app.conversation_search.editing or bool(app.conversation_search.filter_field)),
        chip_actions=("clear",),
        chip="clear",
    ),
    Key(
        id="search-back",
        ctx=binding_context,
        actions=("back",),
        summary=lambda app: "finish query editing"
        if app.conversation_search.editing
        else "leave reader / close search",
        section="nav",
        when=in_conversation_search,
        chip="back",
    ),
    Key(
        id="trace-scroll",
        ctx="main",
        actions=("down", "up"),
        summary=lambda app: "scroll this turn without changing the selected tool call"
        if _trace_available(app)
        else "scroll this turn's numeric usage; no recorded output expansion is available",
        section="here",
        when=_on_trace,
        chip=lambda app: "scroll" if _trace_available(app) else "numeric-only",
    ),
    Key(
        id="trace-picker-move",
        ctx="menu",
        actions=("down", "up", "first", "last"),
        summary="move through the call picker",
        section="here",
        when=lambda app: app._trace_call_menu is not None,
        chip="select",
    ),
    Key(
        id="trace-picker-select",
        ctx="menu",
        actions=("select",),
        summary="select this call and jump to it",
        section="here",
        when=lambda app: app._trace_call_menu is not None,
        chip="jump to call",
    ),
    Key(
        id="trace-picker-cancel",
        ctx="menu",
        actions=("cancel",),
        summary="close the picker without changing the selected call",
        section="here",
        when=lambda app: app._trace_call_menu is not None,
        chip="cancel",
    ),
    Key(
        id="trace-calls",
        actions=("trace_call_prev", "trace_call_next"),
        summary="select and jump to the previous / next tool call",
        section="here",
        when=lambda app: _on_trace(app) and _trace_available(app),
        chip="call",
    ),
    Key(
        id="trace-call-picker",
        actions=("trace_calls",),
        summary="pick a tool call by number, tool name and command",
        section="here",
        when=lambda app: _on_trace(app) and _trace_available(app),
        chip="calls",
    ),
    Key(
        id="trace-siblings",
        ctx="main",
        actions=("trace_prev", "trace_next"),
        summary=lambda app: "previous / next recorded edit for this file"
        if _on_change_diff(app)
        else "previous / next turn in this execution"
        if app.active_subagent_turns
        else "previous / next turn in this prompt",
        section="here",
        when=lambda app: _on_trace(app) or _on_change_diff(app),
        chip=lambda app: "edit" if _on_change_diff(app) else "turn",
    ),
    Key(
        id="trace-expand",
        ctx="main",
        actions=("trace_expand",),
        summary=lambda app: "expand / collapse full prompts and execution details"
        if app.active_subagent_turns and not _on_trace(app)
        else "expand the full recorded content / return to preview",
        section="here",
        when=lambda app: (app.active_subagent_turns and not _on_trace(app))
        or (_on_trace(app) and _trace_available(app)),
        chip=lambda app: ("collapse" if app.subagent_expanded else "details")
        if app.active_subagent_turns and not _on_trace(app)
        else "collapse"
        if app.trace_expanded
        else "expand",
    ),
    Key(
        id="diff-pager",
        ctx="main",
        actions=("diff_pager",),
        summary="open this patch in $OPENTAB_DIFF_PAGER",
        section="here",
        when=_on_change_diff,
        chip="diff pager",
    ),
    Key(
        id="diff-layout",
        ctx="main",
        actions=("diff_layout",),
        summary="toggle unified / side-by-side diff",
        section="here",
        when=_on_change_diff,
        chip=lambda app: "unified" if app.change_side_by_side else "side-by-side",
    ),
    Key(
        id="enter",
        ctx="main",
        actions=("select",),
        summary=_enter_summary,
        section="here",
        when=_enter_opens_something,
        chip=lambda app: "output"
        if _on_trace(app)
        else "diff"
        if app.active_tab_name() == "Changes"
        else "tokens"
        if _on_turns(app) and app.reading_turn_list and not _trace_available(app)
        else "turns"
        if app._on_subagents_tab() and not _on_turns(app) and app.active_subagent_drill is not None
        else "open",
    ),
    Key(
        id="max",
        ctx="main",
        actions=("maximize",),
        summary=lambda app: "focus the detail pane"
        if app.view == "browse"
        else "change the zoom layout on return"
        if app.view == "session"
        else "maximize / restore the detail pane",
        section="here",
        when=in_main,
        chip="expand",
        active=lambda app: app.view == "zoom" and app.zoom_maximized,
    ),
    Key(
        id="ignore",
        ctx="main",
        actions=("ignore",),
        summary="ignore / unignore the selection",
        section="here",
        when=lambda app: in_main(app) and app.can_toggle_ignore(),
        chip="ignore",
    ),
    Key(
        id="ignored",
        ctx="main",
        actions=("show_ignored",),
        summary="show ignored rows (to unignore them)",
        section="here",
        when=lambda app: in_main(app) and bool(app.ignored_projects or app.ignored_sessions),
        chip="ignored",
        active=lambda app: app.show_ignored_projects,
    ),
    Key(
        id="bookmark",
        ctx="main",
        actions=("bookmark",),
        summary="bookmark ★ this session",
        section="here",
        when=lambda app: in_main(app) and app.bookmark_target() is not None,
        chip="mark",
        active=lambda app: (t := app.bookmark_target()) is not None and t.id in app.bookmarks,
    ),
    Key(
        id="bookmarks",
        ctx="main",
        actions=("show_bookmarks",),
        summary="show only bookmarked sessions",
        section="here",
        when=lambda app: in_main(app) and bool(app.bookmarks or app.show_bookmarks_only),
        chip="marked",
        active=lambda app: app.show_bookmarks_only,
    ),
    Key(
        id="note",
        ctx="main",
        actions=("note",),
        summary="note ✎ this session — why it cost that",
        section="here",
        when=lambda app: in_main(app) and app.allow_notes and app.bookmark_target() is not None,
        chip="note",
        active=lambda app: (t := app.bookmark_target()) is not None and bool(app.note_for(t.id)),
    ),
    Key(
        id="tags",
        ctx="main",
        actions=("edit_tags",),
        summary="tag this session",
        section="here",
        when=lambda app: app.tags_active
        and _tag_keys_reachable(app)
        and app.work_workspace is None
        and app.bookmark_target() is not None,
        chip="tags",
        active=lambda app: (t := app.bookmark_target()) is not None
        and bool(app.session_tag_ids(t)),
    ),
    Key(
        id="work",
        ctx="main",
        actions=("work",),
        summary="open work items across all dates (experimental)",
        section="here",
        when=lambda app: app.work_items_active and app.work_workspace is None,
        chip="work",
    ),
    Key(
        id="work-from-session",
        ctx="main",
        actions=("work_from_session",),
        summary="create a work item from this session",
        section="here",
        when=lambda app: app.work_workspace is None
        and app.work_items_active
        and app.bookmark_target() is not None,
        chip="create work",
    ),
    Key(
        id="work-assign",
        ctx="main",
        actions=("assign_work",),
        summary="attach / move this session to a work item",
        section="here",
        when=lambda app: app.work_workspace is None
        and app.work_items_active
        and app.bookmark_target() is not None,
        chip="attach",
    ),
    Key(
        id="tag-select",
        ctx="main",
        actions=("select_root",),
        summary="select / deselect this qualified root for bulk tags",
        section="here",
        when=lambda app: in_zoom(app) and app.tags_active and app.on_sessions_tab,
        chip="select",
        active=lambda app: bool(app.tag_selected),
    ),
    Key(
        id="tag-clear-selection",
        ctx="main",
        actions=("clear_selection",),
        summary="clear explicit root selection (retained across sorting/filtering)",
        section="here",
        when=lambda app: in_main(app) and app.tags_active and bool(app.tag_selected),
    ),
    Key(
        id="tag-bulk-add",
        ctx="main",
        actions=("bulk_add_tags",),
        summary="add chosen tags to selected roots; retain unrelated tags",
        section="here",
        when=lambda app: in_main(app) and app.tags_active and bool(app.tag_selected),
        chip="add tags",
    ),
    Key(
        id="tag-bulk-remove",
        ctx="main",
        actions=("bulk_remove_tags",),
        summary="remove chosen tags from selected roots",
        section="here",
        when=lambda app: in_main(app) and app.tags_active and bool(app.tag_selected),
        chip="remove tags",
    ),
    Key(
        id="export-annotated",
        ctx=binding_context,
        actions=("export_annotated",),
        summary="export exactly displayed sessions with authored tags (explicit choice)",
        section="here",
        when=lambda app: app.annotated_csv_available(),
    ),
    Key(
        id="sort",
        ctx=_sort_ctx,
        actions=("sort",),
        summary=lambda app: "sort the price table" if in_price_list(app) else "sort this list",
        section="here",
        when=lambda app: in_price_list(app) or (in_main(app) and app.can_sort_current_view()),
        chip="sort",
        active=lambda app: app.sort_menu,
    ),
    Key(
        id="sort-reverse",
        ctx=_sort_ctx,
        actions=("sort_reverse",),
        summary="reverse the sort order (ascending / descending)",
        section="here",
        when=lambda app: in_price_list(app) or (in_main(app) and app.can_sort_current_view()),
    ),
    Key(
        id="filter",
        ctx=_sort_ctx,
        actions=("filter*",),
        summary=lambda app: "filter the model list"
        if in_price_list(app) or (in_zoom(app) and app.active_tab_name() == "Models")
        else "filter — fuzzy over titles, projects, notes; #tag narrows to a tag"
        if app.tags_active
        else "filter — fuzzy over titles, projects, notes",
        section="here",
        when=lambda app: in_price_list(app) or (in_main(app) and app.can_filter_current_view()),
        chip="filter",
        active=lambda app: bool(app.query),
    ),
    Key(
        id="clear-filter",
        ctx="main",
        actions=("clear_filter",),
        summary="clear the filter",
        section="here",
        when=lambda app: in_main(app) and bool(app.query),
    ),
    Key(
        id="launch",
        ctx="main",
        actions=("launch",),
        summary="resume this session in its own tool",
        section="here",
        when=lambda app: in_main(app) and not app.store.demo and app.can_launch_current(),
        chip="launch",
        active=lambda app: app.launch_menu is not None,
    ),
    Key(
        id="trace-copy",
        actions=("copy_conversation",),
        summary="copy the selected tool call's full arguments and output as Markdown",
        section="here",
        when=lambda app: _on_trace(app) and not app.store.demo,
        chip="copy both",
    ),
    Key(
        id="trace-copy-args",
        actions=("trace_copy_args",),
        summary="copy the selected command / arguments; shell commands paste directly",
        section="here",
        when=lambda app: _on_trace(app) and not app.store.demo,
        chip="copy cmd",
    ),
    Key(
        id="trace-copy-output",
        actions=("trace_copy_output",),
        summary="copy the selected call's recorded output as plain text",
        section="here",
        when=lambda app: _on_trace(app) and not app.store.demo,
        chip="copy output",
    ),
    Key(
        id="copy-conversation",
        actions=("copy_conversation",),
        summary="copy the root session's user/assistant text as Markdown",
        section="here",
        when=lambda app: in_main(app)
        and not _on_trace(app)
        and not app.store.demo
        and app.bookmark_target() is not None,
        chip="copy chat",
    ),
    Key(
        id="open",
        ctx="main",
        actions=("open_dir",),
        summary="open its directory",
        section="here",
        when=lambda app: in_main(app) and not app.store.demo and bool(app._current_directory()),
    ),
    Key(
        id="export",
        ctx=_sort_ctx,
        actions=("export",),
        summary=lambda app: "export the price table to CSV"
        if in_prices(app)
        else "export this list to CSV",
        section="here",
        when=lambda app: not app.store.demo and (in_main(app) or in_price_list(app)),
    ),
    Key(
        id="home-enter",
        ctx="home",
        actions=("select",),
        summary=lambda app: "open the view behind this cell"
        + _clause(app, " — {} comes back here", "back", ctx="main"),
        section="here",
        when=in_home,
        chip="open",
    ),
    Key(
        id="home-move",
        ctx="home",
        actions=("down", "up", "left", "right"),
        summary=lambda app: "move between cells"
        + _clause(app, "; {} cross tile columns", "left", "right"),
        section="here",
        when=in_home,
        chip="move",
        chip_actions=("down", "up", "left", "right"),
    ),
    Key(
        id="home-panels",
        ctx="home",
        actions=(
            "panel_1",
            "panel_2",
            "panel_3",
            "panel_4",
            "panel_5",
            "panel_6",
            "panel_7",
            "panel_8",
            "panel_9",
            "next_panel",
            "prev_panel",
        ),
        summary=lambda app: "jump to a panel by its number"
        + _clause(app, "; {} step through them", "next_panel", "prev_panel"),
        section="here",
        when=in_home,
        segments=lambda app: [(f"{_home_panel_keys(app)} panels", False)]
        if _home_panel_keys(app)
        else [],
    ),
    Key(
        id="home-widgets",
        ctx="home",
        actions=("widgets",),
        summary="choose which panels Home shows, and their order",
        section="here",
        when=in_home,
        chip="layout",
    ),
    Key(
        id="home-max",
        ctx="home",
        actions=("maximize", "restore"),
        summary=lambda app: "back to every panel" + _clause(app, " ({} too)", "restore")
        if app.home_zoom is not None
        else "maximise the selected panel: every row, the whole screen",
        section="here",
        when=in_home,
        chip=lambda app: "restore" if app.home_zoom is not None else "expand",
        chip_actions=("maximize",),
        active=lambda app: app.home_zoom is not None,
    ),
    Key(
        id="home-launch",
        ctx="home",
        actions=("launch",),
        summary="resume the selected session in its own tool",
        section="here",
        when=lambda app: in_home(app) and not app.store.demo,
        chip="resume",
    ),
    Key(
        id="home-modes",
        ctx="home",
        actions=("mode_time", "mode_projects", "mode_harnesses", "mode_machines"),
        summary="the explorer, by time · project · harness · machine",
        section="here",
        when=in_home,
    ),
    Key(
        id="home-limits",
        ctx="home",
        actions=("plan_limits",),
        summary=lambda app: "stop reading live plan limits"
        if app.usage_any_on()  # the key's own test: any on turns all off
        else "show live plan limits (asks first)",
        section="here",
        when=in_home,
    ),
    Key(
        id="home-start",
        ctx="home",
        actions=("toggle_start",),
        summary=lambda app: "OpenTab starts here (Home)"
        if app.start_view == "home"
        else "start OpenTab on Home",
        section="here",
        when=in_home,
    ),
    Key(
        id="start-here",
        ctx="main",
        actions=("toggle_start",),
        summary=lambda app: f"OpenTab starts on this tab ({app.browse_mode})"
        if app.start_view == app.browse_mode
        else "start OpenTab on this tab (`start` in the config file)",
        section="here",
        when=lambda app: in_main(app) and app.view == "browse",
    ),
    Key(
        id="home-close",
        ctx="home",
        actions=("close*",),
        summary=lambda app: "the full explorer"
        + _clause(app, " ({} on today goes there too)", "select"),
        section="here",
        when=in_home,
        chip="explorer",
        chip_actions=("close",),
    ),
    Key(
        id="home-quit",
        ctx="home",
        actions=("quit",),
        summary="quit",
        section="global",
        when=in_home,
        chip="quit",
    ),
    Key(
        id="trends-tabs",
        ctx=binding_context,
        actions=("tab_prev", "tab_next"),
        summary=lambda app: "switch Economics / Sessions"
        if app.trend_model_drill
        else "switch Trends tab (leaves the drill)"
        if app.trend_drill
        else "switch tab",
        section="here",
        when=in_trends,
        chip="tabs",
    ),
    Key(
        id="trends-enter",
        ctx=binding_context,
        actions=("select",),
        summary=_trend_enter,
        section="here",
        when=lambda app: in_trends(app) and not _summary_trend(app),
        chip=lambda app: "sessions"
        if app.trend_economics
        else "drill"
        if (app.trend_focus or app.trend_drill is not None or _ranked_trend(app))
        else "focus",
    ),
    Key(
        id="trends-page",
        ctx=binding_context,
        actions=("down", "up"),
        summary=_trend_jk,
        section="here",
        # Monthly has no paging dimension.
        when=lambda app: in_trends(app) and bool(_trend_jk(app)),
        chip=lambda app: "scroll"
        if app.trend_economics or _summary_trend(app)
        else "rows"
        if _ranked_trend(app) or app.trend_drill
        else "page",
    ),
    Key(
        id="trends-sort",
        ctx=binding_context,
        actions=("sort",),
        summary="order the ranking — cost, name, tokens, count",
        section="here",
        when=lambda app: in_trends(app) and app.in_trend_sort_context(),
        chip="sort",
        active=lambda app: app.sort_menu,
    ),
    Key(
        id="trends-sort-reverse",
        ctx=binding_context,
        actions=("sort_reverse",),
        summary="reverse the ranking order",
        section="here",
        when=lambda app: in_trends(app) and app.in_trend_sort_context(),
    ),
    Key(
        id="trends-shades",
        ctx=binding_context,
        actions=("shades_more", "shades_less"),
        summary="more / fewer heat shades",
        section="here",
        when=lambda app: in_trends(app)
        and app.trend_drill is None
        and trend_tab(app) == "Calendar",
        chip="shades",
    ),
    Key(
        # The focused chart's own movement keys. Only the keybar advertises these now
        # that the tab row carries no hint, so they need a chip of their own -- the
        # arrows read as one unit, hence segments rather than a "/"-joined chip.
        id="trends-chart-cursor",
        ctx="trends.chart",
        actions=("cursor_left", "cursor_up", "cursor_down", "cursor_right"),
        summary="walk the bar / day cursor",
        section="here",
        when=lambda app: binding_context(app) == "trends.chart",
        segments=lambda app: (
            [(f"{_chart_arrows(app)} move", False)] if _chart_arrows(app) else []
        ),
    ),
    Key(
        id="trends-close",
        ctx=binding_context,
        actions=("back", "close*"),
        summary=_trend_close_summary,
        section="here",
        when=in_trends,
        chip=lambda app: "back" if (app.trend_focus or app.trend_drill is not None) else "close",
        chip_actions=("back",),
    ),
    Key(
        id="prices-view",
        ctx="prices",
        actions=("cycle_view", "tab_prev", "tab_next"),
        summary="view: flat · vendor · provider · models.dev",
        section="here",
        when=in_price_list,
        chip="view",
        # h/l and the clickable tabs switch views too; the removed tab-row hint used to
        # be where that was said, so the chip carries all three now.
        chip_actions=("cycle_view", "tab_prev", "tab_next"),
    ),
    Key(
        id="prices-pin",
        ctx="prices",
        actions=("pin",),
        summary="pin this model ★ (floats first, in every view)",
        section="here",
        when=in_price_list,
        chip="pin",
    ),
    Key(
        id="prices-enter",
        ctx="prices",
        actions=("select",),
        summary="the sessions that used this model",
        section="here",
        when=in_price_list,
        chip="sessions",
    ),
    Key(
        id="prices-refresh",
        ctx="prices",
        actions=("refresh",),
        summary="refresh the rates from models.dev",
        section="here",
        when=in_price_list,
        chip="refresh",
    ),
    Key(
        id="prices-close",
        ctx="prices",
        actions=("back", "close*"),
        summary="close",
        section="here",
        when=in_price_list,
        chip="close",
        chip_actions=("back",),
    ),
    Key(
        id="price-drill-back",
        ctx="prices.sessions",
        actions=("back",),
        summary="back to the model list",
        section="here",
        when=in_price_drill,
        chip="back",
    ),
    Key(
        id="price-drill-close",
        ctx="prices.sessions",
        actions=("close*",),
        summary="close",
        section="here",
        when=in_price_drill,
        chip="close",
        chip_actions=("close",),
    ),
    Key(
        id="tab-focus",
        ctx="main",
        actions=("cycle_panel",),
        summary=lambda app: "cycle the sidebar panels "
        f"({app.keymap.label('main', 'cycle_panel_back')} back)",
        section="nav",
        when=lambda app: in_main(app) and app.view != "session" and app.browse_mode == "time",
        segments=_tab_focus_segments,
        chip="focus",
    ),
    Key(
        id="panels",
        ctx="main",
        keys=_panel_keys_label,
        summary=_panel_summary,
        section="nav",
        when=in_main,
    ),
    Key(
        id="mode",
        ctx="main",
        keys=_mode_keys,
        summary="Time / Projects / Harnesses / Machines browse mode",
        section="nav",
        # Mode switching snapshots drilled session state and works from a session.
        when=in_main,
        segments=_mode_segments,
        chip="mode",
    ),
    Key(
        id="tabs",
        ctx="main",
        actions=("tab_prev", "tab_next"),
        summary="switch detail tabs",
        section="nav",
        when=in_main,
    ),
    Key(
        id="esc",
        ctx="main",
        actions=("back", "cycle_panel_back"),
        summary=lambda app: "up to Home"
        if app.view == "browse"
        else "back to this execution's turns"
        if _on_trace(app) and app.active_subagent_turns
        else "back to this prompt's turns"
        if _on_trace(app)
        else "back to the file list"
        if _on_change_diff(app)
        else "back to the prompts"
        if _on_turns(app) and app.active_turn_drill is not None
        else "back to the executions"
        if app.active_subagent_turns
        or (app._on_subagents_tab() and app.active_subagent_drill is not None)
        else "back to the Tools drill"
        if app._on_turns_tab() and app._tools_return is not None
        else "back to the Tools rankings"
        if app.active_tab_name() == "Tools" and app.active_tool_drill is not None
        else "back to the Trends session list"
        if in_session(app) and app._trend_return is not None and app._trend_return[0] == "drill"
        else "back to Home"
        if app._home_return
        and app._trend_return is None
        and (
            app.view == "session"
            or not (app.zoom_model or app.zoom_source or app.zoom_machine or app.zoom_project)
        )
        else "step back out — session → zoom → browse",
        section="nav",
        # In the explorer's top level Esc climbs to Home, unless startup skips Home.
        when=lambda app: in_main(app) and (app.view != "browse" or app.start_view == "home"),
        chip=lambda app: "Home"
        if app.view == "browse"
        else "executions"
        if app.active_subagent_turns and not _on_trace(app)
        else "back",
        chip_actions=("back",),
    ),
    Key(
        id="move",
        ctx=binding_context,
        actions=("down", "up"),
        summary=lambda app: _aliases_summary(
            app,
            binding_context(app),
            ("down", "up"),
            "scroll this turn"
            if _on_trace(app)
            else "scroll this recorded patch"
            if _on_change_diff(app)
            else "pick a changed file"
            if in_session(app) and app.active_tab_name() == "Changes"
            else "pick a turn"
            if _on_turns(app) and app.reading_turn_list
            else "pick a prompt"
            if _on_turns(app)
            else "pick an execution"
            if app._on_subagents_tab() and app.active_subagent_drill is None
            else "pick a call"
            if app.active_tab_name() == "Tools" and app.active_tool_drill is not None
            else "pick a tool or namespace"
            if app.active_tab_name() == "Tools"
            else "move / scroll",
        ),
        section="nav",
        when=lambda app: not in_trends(app),
    ),
    Key(
        id="page",
        ctx=binding_context,
        actions=("page_down", "page_up"),
        summary=lambda app: _aliases_summary(
            app, binding_context(app), ("page_down", "page_up"), "half a page"
        ),
        section="nav",
        when=lambda app: not in_trends(app) or app.trend_drill is not None,
    ),
    Key(
        id="ends",
        ctx=binding_context,
        actions=("top", "bottom"),
        summary=lambda app: "first / last prompt"
        if _on_turns(app) and not app.reading_turn_list
        else "first / last turn"
        if _on_turns(app) and app.active_trace_drill is None
        else "first / last execution"
        if app._on_subagents_tab() and app.active_subagent_drill is None
        else "first / last call"
        if app.active_tab_name() == "Tools" and app.active_tool_drill is not None
        else "first / last tool or namespace"
        if app.active_tab_name() == "Tools"
        else "first / last file"
        if in_session(app) and app.active_tab_name() == "Changes" and not app._change_drill
        else "top / bottom",
        section="nav",
        when=lambda app: not in_trends(app) or app.trend_drill is not None,
    ),
    Key(
        id="mouse",
        keys="mouse",
        summary="click selects · double-click drills · header sorts",
        section="nav",
    ),
    # Global modal pickers float above overlays; context-specific pickers remain in Here.
    Key(
        id="source",
        ctx=_picker_context,
        actions=("harness",),
        summary=lambda app: "filter harness (fleet)" if app.machines_present else "switch harness",
        section="pickers",
        # Keep an armed fleet filter reachable to clear, but hide true no-op menus.
        when=lambda app: app.can_switch_source() or app.can_harness_filter(),
        chip=lambda app: app.harness_filter_label if app.harness_filter else "harness",
        active=lambda app: app.source_menu or app.harness_menu or bool(app.harness_filter),
    ),
    Key(
        id="machine-filter",
        ctx=_picker_context,
        actions=("machine",),
        summary="filter every view to selected machines",
        section="pickers",
        when=lambda app: app.machines_present or bool(app.machine_filter),
        chip=lambda app: app.machine_filter_label if app.machine_filter else "machine",
        active=lambda app: bool(app.machine_filter) or app.machine_menu,
    ),
    Key(
        id="whatif",
        ctx="main",
        actions=("whatif",),
        summary="compare model — reprice one session at another model's list rates",
        section="pickers",
        # Session-scoped, but remain visible elsewhere while armed so it can be cleared.
        when=lambda app: in_session(app) or (in_main(app) and bool(app.whatif_model)),
        chip="compare",
        active=lambda app: bool(app.whatif_model),
    ),
    Key(
        id="theme",
        ctx=_picker_context,
        actions=("theme",),
        summary="colour theme",
        section="pickers",
        chip=None,
    ),
    Key(
        id="demo",
        ctx=_picker_context,
        actions=("demo",),
        summary=lambda app: (
            "back to real data"
            if getattr(app.store, "demo", False)
            else "anonymize for a screenshot — pick titles / turns / spend"
        ),
        section="pickers",
        when=lambda app: bool(app.source_key) and (in_main(app) or app.help),
        chip=lambda app: "demo·on" if app.store.demo else "demo",
        active=lambda app: app.demo_menu or bool(getattr(app.store, "demo", False)),
    ),
    Key(
        id="demo-toggle",
        ctx=binding_context,
        actions=("demo_toggle",),
        summary="back to real data / anonymize with the selected demo categories",
        section="pickers",
        when=lambda app: bool(app.source_key) and not in_main(app) and not app.help,
        chip=lambda app: "demo·on" if app.store.demo else "demo",
        active=lambda app: bool(app.store.demo),
    ),
    Key(
        id="hide-prompts",
        ctx="main",
        actions=("hide_prompts",),
        summary=lambda app: "show the real prompt text again"
        if app.hide_prompts
        else "scramble the prompts you typed in every session's Turns, without demo",
        section="global",
        when=in_main,
        segments=_hide_prompts_chip,
    ),
    Key(
        id="conversation-search",
        ctx=_conversation_search_context,
        actions=("conversation_search",),
        summary="search local conversation text; index writes require confirmation",
        section="global",
        when=lambda app: not getattr(app.store, "demo", False)
        and not bool(getattr(app, "conversation_search", None)),
        chip="search",
    ),
    Key(
        id="range",
        ctx="main",
        actions=("range",),
        summary="date range — presets · custom dates · quick expressions",
        section="global",
        when=in_main,
        chip="range",
        active=lambda app: app.range_label() != "all time",
    ),
    Key(
        id="all-time",
        ctx="main",
        actions=("all_time",),
        summary="all time",
        section="global",
        when=in_main,
    ),
    Key(
        id="trends",
        ctx=binding_context,
        actions=("trends",),
        summary="trends — charts, calendar heatmap, rankings",
        section="global",
        when=lambda app: not in_trends(app),
        chip="trends",
        active=lambda app: app.trends,
    ),
    Key(
        id="home",
        ctx="main",
        actions=("home",),
        summary="home — live cockpit and dashboard tiles",
        section="global",
        when=in_main,
        chip="home",
    ),
    Key(
        id="prices",
        ctx=binding_context,
        actions=("prices",),
        summary="model prices — cheapest for your token mix",
        section="global",
        when=lambda app: not in_prices(app),
        chip="prices",
        active=lambda app: app.show_prices,
    ),
    Key(
        id="dollar",
        ctx=binding_context,
        actions=("api_prices",),
        summary="price subscription usage at API list rates",
        section="global",
        when=lambda app: not app.store.demo,
        chip="estimates",
        active=lambda app: app.show_api_prices,
    ),
    Key(
        id="chart-metric",
        ctx=binding_context,
        actions=("chart_metric",),
        summary=lambda app: (
            "chart cost over time" if app.chart_tokens else "chart tokens over time"
        ),
        section="global",
        when=lambda app: in_main(app) or in_trends(app),
    ),
    Key(
        id="refresh-machines",
        ctx="main",
        actions=("refresh_machines",),
        summary="re-pull machine summaries over ssh",
        section="global",
        when=lambda app: in_main(app) and app.can_refresh_machines(),
        chip="refresh",
    ),
    Key(
        id="reload",
        ctx="main",
        actions=("reload",),
        summary="reload",
        section="global",
        when=in_main,
    ),
    Key(
        id="notices",
        ctx=binding_context,
        actions=("notices",),
        summary="notifications — reread the toasts that faded",
        section="global",
        when=lambda app: in_main(app) or in_home(app),
        active=lambda app: app.toast_history,
    ),
    Key(
        id="keymap",
        ctx=_picker_context,
        actions=("edit_keymap",),
        summary="remap any of these — keymap.conf in $EDITOR, live reload",
        section="global",
        when=lambda app: in_main(app) or bool(app.help),
    ),
    Key(
        id="whats-new",
        ctx=lambda app: "help" if app.help else "main",
        actions=("whats_new",),
        summary="what's new in this release",
        section="global",
        when=lambda app: in_main(app) or bool(app.help),
        chip="new",
    ),
    Key(
        id="help",
        ctx=binding_context,
        actions=("help",),
        summary="these keys",
        section="global",
        chip="help",
        active=lambda app: app.help,
    ),
    Key(
        id="quit",
        ctx="main",
        actions=("quit",),
        summary="quit",
        section="global",
        when=in_main,
        chip="quit",
    ),
)

BY_ID = {k.id: k for k in KEYS}

# Footer ordering is hand-tuned; help ordering follows sections.
FOOTER_ORDER = (
    "org-toggle",
    "work",
    "work-from-session",
    "work-assign",
    "work-state",
    "tags",
    "tab-focus",
    "trends-close",
    "prices-close",
    "price-drill-back",
    "price-drill-close",
    "trends-tabs",
    "trends-page",
    "trends-chart-cursor",
    "trends-enter",
    "trends-sort",
    "trends-shades",
    "prices-view",
    "prices-pin",
    "prices-enter",
    "trace-calls",
    "trace-call-picker",
    "trace-copy",
    "trace-copy-args",
    "trace-copy-output",
    "trace-siblings",
    "trace-scroll",
    "trace-expand",
    "diff-layout",
    "diff-pager",
    "enter",
    "esc",
    "max",
    "mode",
    "sort",
    "filter",
    "launch",
    "whatif",
    "machine-filter",
    "refresh-machines",
    "bookmark",
    "note",
    "bookmarks",
    "ignored",
    "conversation-search",
    "range",
    "source",
    "prices-refresh",
    "home",
    "trends",
    "prices",
    "ignore",
    "copy-conversation",
    "demo",
    "demo-toggle",
    "hide-prompts",
    "dollar",
    "whats-new",
    "help",
    "quit",
)

# Home is the calm screen: its footer names only these, in this order.
HOME_FOOTER = (
    "home-enter",
    "home-close",
    "home-move",
    "home-panels",
    "home-max",
    "home-widgets",
    "home-launch",
    "trends",
    "prices",
    "home-quit",
)

SECTIONS = ("here", "nav", "pickers", "global")


def sections(app: App) -> list[tuple[str, list[Key]]]:
    if app.work_workspace is not None:
        rows = [
            Key(id="work-" + action.name, ctx="work", actions=(action.name,), summary=action.doc)
            for action in BY_NAME["work"].actions
        ]
        toggle = BY_ID["org-toggle"]
        if toggle.shown(app) and toggle.label(app):
            rows.insert(0, toggle)
        return [("Here — " + context_label(app), [row for row in rows if row.label(app)])]
    titles = {
        "here": f"Here — {context_label(app)}",
        "nav": "Navigation",
        "pickers": "Pickers",
        "global": "Global",
    }
    out = []
    for name in SECTIONS:
        rows = [
            k
            for k in KEYS
            if k.section == name
            and (
                not in_conversation_search(app)
                or (
                    k.id.startswith("search-")
                    and k.id not in {"search-help-close", "search-help-scroll"}
                )
            )
            and k.shown(app)
            and k.label(app)
        ]
        if rows:
            out.append((titles[name], rows))
    return out


def footer_entries(app: App) -> list[Key]:
    if app._trace_call_menu is not None:
        return [
            BY_ID[key]
            for key in ("trace-picker-move", "trace-picker-select", "trace-picker-cancel")
        ]
    if in_conversation_search(app):
        ids = (
            ("search-filter-choose", "search-filter-cancel")
            if app.conversation_search.filter_menu
            else ("search-help-close", "search-help-scroll")
            if app.conversation_search.help
            else (
                "search-open",
                "search-filters",
                "search-tabs",
                "search-move" if app.conversation_search.reader else "search-preview-scroll",
                "search-launch",
                "search-help",
                "search-back",
                "search-edit",
                "search-focus",
                "search-edit-text",
                "search-window",
                "search-index",
            )
        )
        return [BY_ID[key] for key in ids if BY_ID[key].shown(app)]
    if in_home(app) and not app.help:
        return [BY_ID[key] for key in HOME_FOOTER + ("help",) if BY_ID[key].shown(app)]
    entries = []
    for key_id in FOOTER_ORDER:
        if _on_trace(app) and key_id not in (
            "trace-calls",
            "trace-call-picker",
            "trace-copy-args",
            "trace-copy-output",
            "trace-siblings",
            "trace-scroll",
            "trace-expand",
            "trace-copy",
            "enter",
            "esc",
            "help",
        ):
            continue
        entry = BY_ID[key_id]
        if entry.chip is None and entry.segments is None:
            continue
        if not entry.shown(app):
            continue
        entries.append(entry)
    return entries


def footer_parts(app: App) -> list:
    return [segments for entry in footer_entries(app) if (segments := entry.chip_segments(app))]


def footer_hints(app: App) -> tuple[list, list]:
    """Return contextual hints and the live Help binding for the right-hand anchor."""
    parts = []
    trailing = []
    for entry in footer_entries(app):
        segments = entry.footer_segments(app)
        if entry.id in ("help", "search-help"):
            trailing = segments
        elif segments:
            parts.append(segments)
    return parts, trailing

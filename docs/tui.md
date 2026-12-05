# TUI Contributor Guide

The terminal frontend separates navigation and data selection from painting, but
keeps them close enough to share table layouts and test interactions without a
real terminal. This guide explains those boundaries and the invariants behind
them, rather than listing every key or every screen.

See [Keys and navigation](keys.md) for user controls, [Architecture](architecture.md)
for the store contract, [Caching](caching.md) for loading and invalidation,
[Pricing](pricing.md) for cost semantics, and [Privacy](privacy.md) for content and
export boundaries. Public controls call data backends **harnesses** (`H`,
`--harness`); internal names such as `source_key`, `zoom_source`, `source_menu`,
and `sources.py` retain their existing spelling.

The global harness picker has Single and Multiple tabs with a pending checkbox
selection applied only on Enter. Local custom combinations use a comma-separated
`source_key`, persisted through the existing source preference and built from
independently cached leaves in `CombinedStore`. Fleet selection keeps its store
and uses an immutable harness-name set as the global filter. The machine picker
uses the same Single / Multiple interaction and an independent immutable
machine-name set. These sets compose globally, including Prices. Reload intersects
each set with available values; an armed machine filter stays clearable even when
only one machine remains. All three scope pickers share pending selection state,
keyboard/mouse handling and windowed rendering; search builds only
conversation-capable leaves from the selected local combination.

## App and Renderer

[`App`](../src/opentab/tui/app.py) owns view state, selection, keyboard and mouse
dispatch, and memoized data. [`Renderer`](../src/opentab/tui/renderer.py) owns
layout, painting, and the hit regions produced by the current frame.
`Renderer.__getattr__` delegates missing attributes to its `App`: a renderer can
read `self.current_sessions()` or `self.tab` through that shared interface.
Assignments do not delegate; state changes in rendering code use `self.app`.

Stateless layout and formatting live outside those coordinators:

- [`components/`](../src/opentab/tui/components/) contains boxes, tables/pickers,
  bars, token cards, charts, menus/modals, notifications and navigation chrome.
  Builders take explicit data and dimensions, returning text, style spans and
  local geometry. They do not receive App/Renderer or initialize curses. The
  renderer adopts their metadata and paints; App still owns input and loading.
- Pop-up controls use the button bar (`components/buttons.py`): one centered block on
  the bottom border, the dismissing action last, status text after it. Each button
  names its keymap context and action, so its label follows remaps and a click
  presses that key through `handle_key`; never wire a separate click action.
  Enabled buttons are raised: a face lifted off the tab-chip tone with a thin,
  theme-tinted shadow edge (`▎` right, `▔` on the row below the border); the default
  choice is `primary` (accent fill). A click first paints one frame with the button
  flat, then runs the key. Disabled buttons lie flat.
- [`views/`](../src/opentab/tui/views/) composes those components into Prices,
  Trends, Tools, Turns, Changes and Subagents layouts. Views receive prepared
  records and display options, not App or stores. Renderer adapters retain lazy
  reads, cache lifetimes and screen-coordinate translation; cached layouts restore
  text, styles and interaction maps together.

- [`trace.py`](../src/opentab/tui/trace.py) formats recorded events from explicit
  width, expansion and key-label inputs. Its `TraceLayout` returns text with
  semantic roles plus output hit/scroll positions; the line offset accounts for
  the renderer's header. The renderer still owns capability checks, lazy content
  reads, the token box, layout caching and curses painting. The formatter neither
  fetches nor retains content.
- [`exporting.py`](../src/opentab/tui/exporting.py) builds CSV headers and rows
  from selected, price-projected records and serializes formula-safe cells.
  `App` still selects the active scope, resolves notes, loads session details,
  applies contextual pricing, checks demo mode and chooses the export path.
  This module is for TUI CSVs, not web payloads or fleet exports.
  Its conversation-copy formatter separately consumes text-only `conversation_source`
  records. The explicit `y` action resolves the selected root's exact store owner,
  paints a loading notice, reads fresh retained text and passes Markdown to the
  platform clipboard helper. Raw text is not retained in an App cache; demo and
  ambiguous session identities are rejected before reading.
- [`search_layout.py`](../src/opentab/tui/search_layout.py) sanitizes, wraps and
  highlights bounded search excerpts and conversation records. It understands
  partial long-text parts and anchors but performs no source reads.

[`search_workspace.py`](../src/opentab/tui/search_workspace.py) owns search state.
[`search_worker.py`](../src/opentab/tui/search_worker.py) owns its store/service in
one serial thread; never share the App's SQLite connections. Superseded reads are
coalesced, but status and confirmed index jobs survive cancellation. Initial status
reads only index metadata, without service creation or source discovery.
The worker loads only the six local conversation-capable harnesses: OpenCode,
Claude Code, Codex, Hermes, Copilot, pi and omp. Demo and remote catalogs remain excluded.

These modules do not import `App` or `Renderer`. Put reusable layouts in components
and feature-specific builders alongside their feature, not in state-sharing mixins.

Session frames and in-session cursor movement resolve the selected workflow once
with `session_selection()`. Nested tab/drill checks reuse that snapshot instead
of repeatedly rebuilding and sorting the enclosing session scope. It expires at
the end of the frame or motion, including on exceptions; scope-changing actions
must never run inside it.

Most detail builders return `list[str]`, while scrolling pickers paint directly.
Ordinary lines acquire money/token colors through `write_rich` at paint time.
Structured side channels attach chart spans, header identities, and cursor
positions without requiring the data builders to initialize curses. `TraceLine`
adds semantic roles to transcript strings, which need a different paint path.

Both classes consume store methods and per-session capability checks, not SQL or
transcript formats. `CombinedStore` routes those checks to the owning backend.
`current_tabs()` supplies the actual tabs: it adds supported session extras,
Harnesses for a merged scope, and Machines where a fleet breakdown is useful.
Dispatch by tab name rather than assuming a class tuple's index is still valid.

## Home

Home is the cockpit at the bottom of the overlay stack (`overlay_top == "home"`), so
Trends or Prices opened from it float above and close back onto it. It wears the
explorer's chrome: `draw_header` (without the zoom chip, crumb, sort and filter, which
describe the explorer's position) and the mode strip from `strip_tab_list`, where Home
is tab 0 and is active whenever `app.home` is set.
`App.home_cockpit()` builds a `views.home.Cockpit` from rollups (`all_workflows`,
so range, harness, machine and ignore filters apply), memoized per minute.
Values needing the deferred model scan (models, cache hit) are `None` until it
has run, and context fill reads turn rows only for the at most three running
sessions. [`views/home.py`](../src/opentab/tui/views/home.py) lays out the strip
and tile grid with selectable `HomeItem` cells and colour spans, growing the chart
and lists into spare height; the renderer paints them and keeps the drawn size, so
key ordinals match the screen. The footer is limited to `keymap.HOME_FOOTER`. Plan meters read
`App.visible_plans_report()` when that Plans feature is present, through
`views.home.plan_gauges`, which takes the `opentab limits` report shape. Without it,
`stores.codex.latest_codex_rate_limits` supplies the newest ChatGPT meters from the
tails of the most recent Codex rollouts (numbers only, re-read every 30 seconds);
Claude meters come from `persistence.plan_readings`, which only reads the newest
line OpenTab stored under the state directory's `limits/`; ChatGPT shows whichever is
newer of the rollout tail and `limits/codex-api.jsonl`. The opt-in writers are
`api.claude_usage.refresh` and `api.codex_usage.refresh`, which
`App.refresh_plan_limits` runs on one daemon thread (on opening Home, from `_home_tick`
once each module's `due` allows, and on `r`); `_usage_job_poll` picks up the result on an
idle wake. The choices live in `state.json` (`claude_usage_api`, `codex_usage_api`,
`plan_limits_ask_after`) and only `state.update_usage` writes them, never the exit-time
save. Demo shows `views.home.demo_plans_report` instead. The web
report mirrors the cost-mode digest in JavaScript (`homeDigest`); a node test holds
the two to the same figures.
Panels are widgets (`views.home.WIDGETS`): each lists the sizes it allows (shares of a
row in sixths, `SIZES`, or "side" beside the row above), a minimum width and a builder
in `_BUILDERS`. `pack_rows` fills rows in order, giving a share narrower than its
widget's minimum a row of its own, and `_layout` numbers the panels as they show, so
items carry the number the screen shows. `state.json`'s `home_widgets` keeps each
widget's order, visibility and size (`Slot`); `widget_order` reads it (unknown entries are skipped but kept on save, new
widgets join at the end) and the `e` picker (`menu.home`) edits a draft of it.
`+` sets `App.home_zoom` (not saved): `home_layout(zoom=)` builds only that widget at
full width, keeping its grid number, with `_Ctx.zoomed` lifting the list caps
(`ZOOM_LIMIT`) and name widths, and the chart's rows taken from the screen height.
TODAY lanes come from turn rows (`views.home.lane_points`: request times, and the
first request of each top-level `prompt_id` as your message) and use the Worked
column's 30-minute burst rule. Reloads clear turn rows, so `App._home_lanes` keeps
the derived points per session, keyed by `ended_at`; `_home_fill_lanes` reads stale
ones on idle ticks within `HOME_LANES_BUDGET_S`, never before the model scan. The
web export reads them all and ships timing offsets only (`DATA.home.lanes`).
Opening a day or session arms `_home_return`; stepping back out to browse reopens
Home, and a fresh drill or browse-mode switch disarms it.

## Views and Scope

`App.view` has three levels:

| View | Layout and selection |
| --- | --- |
| `browse` | Sidebar active, detail pane previews its selection. |
| `zoom` | Detail active, normally beside an inactive but clickable sidebar. |
| `session` | One session's detail occupies the full body width. |

`zoom_maximized` controls whether **zoom** hides its sidebar. It is a global
preference saved and restored by `persistence/state.py`, not a transient flag reset on entry.
The footer consistently labels `+` as `Expand` and highlights it only in a visibly
maximized zoom, never from that saved preference while browsing or in a session.
The session layout is full-screen regardless of that flag; changing it there
affects the zoom layout on return. A browse preview's trailing `detail` click
region focuses it, but its more specific table and tab regions take precedence.

Footer metadata comes from `keymap.footer_entries`; `footer_hints` supplies semantic
key/label/active spans and a separate live Help binding. `keybar_layout` left-aligns
whole hints with quiet dividers and reserves Help at the right edge before fitting
actions. Contextual navigation, sort/filter and session actions precede secondary
shortcuts; Help contains the full set. The footer uses terminal-cell widths, including
for remapped keys, and never clips a partial hint.

`BROWSE_MODES` describes Time, Projects, Harnesses, and Machines, including their labels,
actions, and hierarchical/flat distinction. It feeds the mode strip, help/footer,
and restored-mode validation. Time has a Years/Months/Days hierarchy; Projects,
Harnesses and Machines have flat sidebars. Their different geometry stays in explicit
drawers rather than being forced into one generic panel implementation.

Harnesses groups the loaded, ranged workflows by source without switching stores.
`HarnessSummary.aggregate` identifies the synthetic total independently of its
display name. The sidebar selection has its own cursor and value anchor, separate
from the nested `zoom_source` drill and the global harness picker. Detail queries
never filter this sidebar; project, machine and model drills compose within it.

`mode_scope_workflows()` answers which sessions the sidebar selection covers.
`current_sessions()` applies in-scope drills and filtering to that base. A picker
must rank the same scope its selected row will open; otherwise its totals can
describe a different set of sessions from the resulting list.
The underlying `ranged_workflows` and `all_workflows` are cached; changes to range
or ignored state invalidate them through `_invalidate_workflow_cache()`.

### Composing Drills

Project, harness, and machine drills select partitions. A model drill selects
membership: one session may have used several models. Outside Machines mode,
these selections compose, with the model innermost. In Machines mode the
Harnesses, Projects, and Models drills are mutually exclusive, so each picker
ranks the selected machine scope rather than a drill the next pick will discard.

`_zoom_picker_scope()` applies the other armed dimensions while excluding the
dimension being picked. `compose_zoom_drills()` provides the corresponding
partition filtering for the Models table. Models deliberately filters model
names, not session titles; `zoom_model_rows()` and the renderer use matching
aggregation and filtering so a cursor ordinal refers to the row actually drawn.
Models and Harnesses detail tables use `sorted_spend_rows` for both display and
drill selection. Their independent model/source sort preferences leave sidebar
and Trends rankings separate. Sorting reanchors by name; unavailable harness
token categories stay last in either direction.

Each drill couples a value with a picker cursor. Clearing helpers reset the pair;
`project_index` needs special care because in Projects mode it is the **sidebar**
selection, not an in-zoom picker. Range changes capture the selection before
clearing drills, since clearing can widen the list containing the selected row.

`_drilled()` is the last safety net: if a nonempty scope has no match for an armed
drill, it disarms that drill instead of leaving a stuck empty list. An already
empty scope does not blame the drill. `Renderer.draw()` calls `settle_drills()`
before painting, so breadcrumbs cannot describe a selection the body just dropped.
Sidebar movement, reloads, and range changes also clear drills eagerly where
appropriate. Wheel handling respects the focused scope, not just the hovered pane.

### Keeping Selection Stable

Indices are useful within a displayed list but are not identities across a
rebuild. `SelectionAnchor` stores year, month, day, project, machine, session, and harness
values. `restore_selection()` resolves parents before children because each
parent changes the next list. Movement clamps an old cursor before stepping it.

Returning from a drill uses `_reanchor()` to find the selected value in the
**current** ranking. This matters after a price-mode toggle or reload reorders
rows: returning to ordinal 2 is not necessarily returning to the same model.
Model drills pop before partition drills; leaving a session returns to the
scope's Sessions tab. Trends keeps its own return context for journeys out of
the overlay and back.

## Model Contribution Scopes

Selecting a Models row arms `zoom_model` and opens **Economics**, followed by
**Sessions**. This is more than a session filter: every model-specific metric
answers what that model contributed within the enclosing year, month, day, project,
or machine scope. The model-name filter is cleared on entry so it does not become
an unrelated session-title query.

Economics combines `model_scope_usage()` with the shared token-economics card
narrowed to the model. Sessions uses `model_session_usage()` for **Model list**
and **Model tok**, rather than displaying each matching session's entire bill.
Sorting uses those attributed values, and export includes them alongside the
whole-session totals. `session_metric_labels` feeds both displayed headers and
click-to-sort keys, keeping a renamed column clickable.

The Trends Models drill reuses the same Economics card over its active-range
sessions, rather than the sidebar scope. `trend_drill_tab` selects Economics or
Sessions; `trend_drill_scroll` pages the card without moving the session cursor.
One back action from a session restores the Trends Sessions tab directly; the day
scope used internally to select the session is not a navigation step. Other ranked
drills likewise return directly to their session lists. Calendar/chart drills still
return through the date scope the user explicitly opened. The Trends session table
retains its current-price-mode costs.

The Trends Summary tab reads `trend_summary_averages()`, which feeds the active-range
sessions to `accounting/averages.py`; the web report's `rangeAverages` mirrors it and a
test holds the two to the same figures. Its token card is the same economics card over
every model. It scrolls with `trend_summary_scroll`, separate from the drill's scroll.

The attributed dollars are always **list-rate calculations** from per-model token
rows, including the one-hour cache-write subset. They are not a decomposition of
recorded spend. Unknown rates receive an estimate marker. Local models receive
no list-rate charge: Economics labels them explicitly, while Sessions shows $0.
`$` does not change these model-specific columns.

Elsewhere, `$` selects the recorded/API-equivalent cost snapshots. API-equivalent
pricing starts on outside demo, unless a saved preference overrides it. Header
labels use the store's `records_cost` capability; the recorded-mode `$0` hint uses
unpriced token counts in the loaded range, including mixed-cost stores. The session-only `w` comparison is
independent of both the model drill and that global price mode; the arithmetic
and caveats belong in [Pricing](pricing.md). The `w` target is deliberately not saved:
a persisted comparison would silently re-frame every later launch's Subagents tab.

## Input and Overlays

Overlays preserve the underlying view. Keyboard routing in `handle_key` gives
ownership to the highest active context, approximately in this order:

1. Mouse/resize events, then blocking startup warnings and the price prompt.
2. Conversation search, including its index confirmation, query, scope and reader states.
3. Theme, demo, source, machine, harness, and compare-model pickers.
   The nonblocking date-range picker also owns input, painting and hit regions;
   `range_picker.py` retains only pending values and a captured local today.
   Parsing/preview never changes App scope; validation precedes the normal range
   setter's drill clearing and reanchoring. Focus (Range field, presets, From, To)
   picks both the keymap context — `[menu.range]` for presets, `[input.range]` for
   fields — and the value `Enter` applies; all share the modal/button infrastructure.
4. Help and notice history.
5. Prices and Trends, including their sort, filter, and drill contexts.
6. Ordinary sort/filter/launch input, then the main view.

Painting and mouse handling follow the same ownership model. A modal must not
leak clicks to a table behind it merely because that table registered a region
first. Regions are rebuilt each frame. Generic hit testing is first-match, so a
catch-all region belongs after the specific controls it surrounds.

Trends and Prices close explicitly and swallow unrelated keys. Their common-key
handlers keep supported global actions available, allowing a theme picker to
preview an overlay without closing it. Charts have a separate focused context so
arrows can select chart elements without permanently trapping tab navigation.
Harness/demo changes re-anchor overlay selections through the reload path.

`bindings.py` resolves actions by context; `keymap.py` describes contextual help
and footer hints. This lets remapping change the action and its advertised key
together. `get_wch` reads characters rather than UTF-8 bytes; `_read_key` returns
ASCII and special keys as integers, other characters as strings. Both forms go
through action lookup, so non-ASCII keys can be bound as well as typed. Text
prompts budget input length separately from visible width and scroll long input.
A held key queues repeats faster than a frame paints; `_drain_repeats` handles
queued copies of the same key before the next paint (at least every 100 ms), so
motion stops on release. A different key or a click waits for that paint.

Search uses `[search.edit]`, `[search]` and shared `[menu]` bindings. Its tabs,
pickers, footer, help and mouse regions reuse existing renderers. Results splits
at 108 inner columns and stacks at 80x20. Conversation retains separate reader
state; initial pending reads are retagged across tab switches, and paging history
is saved only on success. Query, filter or selection changes invalidate that state.
The launch picker resolves a unique qualified root, never a native ID alone.
See [Search controls](conversation-search.md#search-in-the-tui) and [permissions](privacy.md).

Filters reuse the menu surface, with `[menu.search-project]` reserving printable
keys for project search. Project choices snapshot loaded local session metadata,
independent of the spend date range; no conversation read is needed. Date presets
become concrete inclusive UTC dates. Session scope is a filter, not a back stack;
clearing project/harness/date filters keeps the session scope and query. Filters
uses `Ctrl-G`: macOS can intercept `Ctrl-O` as the terminal's discard-output key
even in curses cbreak mode.

Text inputs never draw a cursor glyph. A painter whose field has focus sets
`Renderer.text_cursor` (content coordinates, just after the value); the end of each
frame shows the terminal's own cursor there, so blink and shape follow the user's
terminal, and hides it on frames without one. The blocking `prompt_text` line does
the same itself. Leave one blank cell after the value for the cursor to sit on.

### Notifications

Toasts stack in the top-right as framed cards. Severity colours the border and
title; message text keeps the normal background and stays readable until expiry.
Success messages last 6 seconds, information 8, warnings/errors 12, and installed
release announcements 10. Callers can override the duration explicitly.

Live cards wrap by terminal cells and cap the body at four lines. `N` opens the
in-memory notification history with full wrapped messages and hanging indents;
live cards are hidden while reading it. History retains up to 200 notifications
independently of live-card expiry, and scrolling operates on wrapped screen rows.

The GitHub star request waits until startup warnings and the price prompt are gone and
never appears in demo. `update_star_request()` records launches and choices in
`state.json` immediately, outside the exit-time save, so an older window cannot undo a
dismissal or shorten another window's snooze. Existing installs count from their first
launch with the feature.

## Shared Table Geometry

Tables use ruled boxes whether they are static summaries, line-based selectable
tabs, or scrolling pickers. `box_top`, `box_rule`, and `box_row` are the common
pieces. `_ruled_box` and `_sectioned_box` assemble line lists;
`draw_picker_frame` surrounds a scrolling window. A title in the top border
avoids adding an extra heading row when a preview becomes interactive.

`BOX_CHROME = 4` reserves horizontal space for borders and padding.
`PICKER_CHROME = 4` reserves vertical frame space from a picker's row budget.
These are different dimensions despite sharing a number. Boxed table content
also carries a two-cell marker gutter, keeping adjacent tables aligned.

Sessions preview and picker share `session_columns`, `session_header_text`, and
`session_row_text`; Projects shares its header and row builders too. Optional
session columns use the same pane budget in both views: Models, Project, then
Worked drop as width shrinks, protecting the title. Models uses `_model_table`
in both views: zoom adds a cursor, not a replacement table with fewer columns.
Model tables show total tokens plus Input (uncached), CacheR, CacheW and Output;
Reason appears when the scope has separately recorded reasoning. Narrow panes
use compact counts, while wide panes also attribute cost to each category using
per-model list-rate weights (including request tiers), scaled to the displayed cost.
Harness spend tables show the same token categories from already-loaded model
rollups, shortening the spend bar to fit. Missing model breakdowns display `-`,
and recorded session totals remain independent of the available categories.

`paint_cursor_row` reverses only the interior, preserving the box rules and the
selection marker. It uses `write`, not `write_rich`, so colored numeric spans
cannot overwrite the highlight. Headers paint bold accent text, not filled bands.
`_mark_box_header` records framed header text rather than a fragile line offset;
selectable row maps use the derived `_ruled_body_start` when locating table bodies.

Scrollable detail panes, picker tables, and pager overlays reuse their right border
as a proportional scrollbar. The muted track and accent thumb appear only when the
content overflows, so the indicator costs neither a content column nor permanent chrome.
Inactive preview panes keep a neutral thumb so the focus border remains unambiguous. Each
bar paints as at most three vertical runs; per-cell drawing can make key-repeat outrun a
terminal renderer and leave navigation draining queued input after the key is released.

Multi-row tables normally close with a rule and TOTAL row. A single row needs no
duplicate total, and a Top-N slice must not pretend to total the whole scope.
The compare-model Subagents footer is a session-level comparison, not a sum of its
ordinary Cost column. Overview sections place the widest Models table last.

The Tools treemap summarizes the same rows as its table. Area follows the current
cost mode, falling back to tokens when all costs are zero. Shade shows cost per
call, or tokens per call in token mode, on a log scale over the full ranking;
missing or uniform per-call rates fall back to area. Small entries fold into
`Other` until each tile can carry its label. The TUI uses theme heat-background
pairs while the browser measures its responsive container. Neither chart needs
another store query.

The Tools explorer adds selectable tool and namespace rankings beneath this chart.
Opening one shows contribution, averages, a token-composition band, token categories,
per-model attribution and individual calls recovered from the existing timeline.
`tools.tool_calls_from_turns` preserves original turn indices and repeated calls;
it does not read raw content. Aggregate and recovered-ledger coverage are compared
separately for calls, tokens and cost. A turn timestamp is not tool start time,
and attributed model output is not the returned result's size.

The App retains one numeric Tools projection and the renderer one layout, keyed by
source-row snapshots, pricing revision/mode and layout inputs. Cached layouts restore
their paint metadata, while cursors and viewport scrolling stay independent. A call
opens the owning prompt's Turns list with that turn selected; trace content still
requires a further explicit action. Back unwinds trace, owning Turns, Tools detail,
then rankings. Manual tab/scope changes discard the cross-tab return context; reload
clears the projection and drill rather than reusing call ordinals from an old snapshot.

## Coordinates and Encoding

The outer app frame is a viewport boundary. `draw()` paints it in screen
coordinates, then sets `oy = ox = 1` and passes the inner dimensions to drawers.
`write`, `hline`, and `frame` translate at the curses boundary. Mouse coordinates
subtract the origin exactly once in `handle_mouse`; regions and sort geometry
remain in content coordinates. Standalone drawer tests start with a zero origin.

Widths are terminal **cells**, not Python string lengths. `display_width`, `clip`,
and `wrap_cells` prevent wide characters from overflowing or disappearing at the
right edge. Prompt input handles the viewport inset separately because it paints
from `App`. Pager sizing shares the renderer's chrome budget.

Resize events preserve navigation but invalidate curses' physical-screen cache
with `clearok(True)`. Popup startup can resize a terminal after its first paint;
reflow may move old borders even where curses believes cells are unchanged. The
resize signals can coalesce, leaving the final dimensions equal to the original
ones, so a geometry comparison alone cannot detect this. The next frame must
repaint the terminal, not just erase the virtual window. Ordinary scrolling keeps
differential repainting.

App and panel frames use heavy Unicode box glyphs when `unicode_screen()` permits
them, otherwise curses ACS lines; string-built tables have an ASCII fallback.
Checking the locale first matters: wide curses can silently draw garbage instead
of raising an encoding error. Multibyte frame glyphs go through `addch`/`addstr`,
not the byte-sized `hline`/`vline` interface. The lower-right screen cell may draw
successfully and then raise when curses cannot advance its cursor; that specific
corner error is harmless.

## Themes and Palettes

`presentation/themes.py` supplies semantic roles and heat ramps to both frontends. The web
uses CSS variables; `init_theme_colors()` maps the same roles to fixed curses
pairs. On capable terminals an explicit background pair fills the screen before
erase, making light themes genuinely light. Theme changes reuse palette slots.

The exact-color path redefines palette entries with `init_color`; it is not
direct truecolor SGR output. `_slot` reserves indices with bit 3 clear and
`_write_color` writes both the primary and its `+8` twin. This accommodates
terminals that apply "bold is bright" beyond the base ANSI palette.

`can_change_color()` reports a terminfo claim, not proof that palette writes
reach the display. `palette_writes_ignored()` detects known hosts: Konsole, and
herdr servers before 0.8.2 (asked over `$HERDR_SOCKET_PATH`; an unknown version
keeps the fallback).
`OPENTAB_NO_INIT_COLOR=1` forces approximation; `=0` overrides detection in the
other direction. This terminal-specific environment choice is not persisted. It is an
environment variable rather than a flag because it describes the terminal, not the
run: herdr re-emits each pane's cells and forwards a palette index rather than the
colour, and nothing readable distinguishes a terminal that ignores `init_color`.

The 256-color fallback searches perceptual CIE L*a*b* distance. Distinct role
colors claim separate indices, with background allocated first; heat ramps may
share indices. Limited terminals use nearest ANSI colors or monochrome, and
`_set_pair` checks the available pair count. Fewer colors should reduce visual
detail, not prevent startup. Glyphs, bold, and selection reversal still carry meaning.

## Lazy Session Detail

Startup loads workflows first and defers the model breakdown until after the
first frame; startup warnings can take input before that scan. Per-model rows
then live in `_model_by_root` for slicing, not repeated store queries.

Nodes, Turns, Tools, and optional Context composition are session-level reads.
`draw_detail` paints a loading frame when `session_data_ready()` is false, even
avoiding tab capability checks that might parse data. The `run()` prefetch tick
does the blocking work and repaints. These numeric memos clear on reload and
harness changes; backend caching details live in [Caching](caching.md).

OpenCode/Copilot Changes stays outside session prefetch. A serial worker runs source-owned,
cancelable requests with its own SQLite connections or bounded event-file reads; the input loop polls results
without waiting. File lists and fetched patches are cached by store-qualified
session/occurrence for the App lifetime, including offscreen completions. Navigation
only resets the active drill; reload, source rebuild, demo, and exit invalidate the
cache and cancel the worker generation. The pure layout handles prepared metadata
and patch text, pairing replacement runs for the optional side-by-side view. Its
cell-positioned paint spans carry syntax ink and independent diff backgrounds;
bounded intraline matching emphasizes changed text. A small line-local lexer works
on incomplete snippets without runtime dependencies. Wrapped code preserves spaces
and wide characters; source-line anchors retain position when toggling the layout.
The one-layout memo includes width, mode and glyphs; theme-aware paint pairs remain
in Renderer and degrade to ordinary syntax colors on pair-starved terminals.
The requested diff layout is saved with the other TUI preferences; a narrow pane's
temporary Unified fallback never overwrites the selected side-by-side mode.
The optional external pager suspends curses and receives only the
loaded patch over stdin. User semantics and controls live in
[Keys](changes.md).

Turns groups chronological assistant steps under their owning prompts, with
subagent steps interleaved. Prompt drill-down exposes full prompt text and a
selectable list of its turns. Tools, Agents, effort, and Content columns depend
on available row data; content flags advertise only an openable trace and never
trigger a content fetch just to draw a marker. Tools attribution means usage in
steps that invoked a tool, not the size of the tool's output.

Prompt details sum the selected consecutive run's normalized token categories,
including its interleaved subagent steps, rather than measuring the typed prompt.
The selected turn shows the same colored breakdown for its own row. Both use
`_token_breakdown_box`, shared with Tools: uncached input, output, separate
reasoning, cache read and cache write are additive; one-hour cache writes remain
a subset. Exact recorded totals stay independent, with differences disclosed.
Nested execution readers use only their own `reader_turn_rows` scope. These
breakdowns add no source reads and do not depend on trace availability.

Above the prompt table, a three-row chart shows total cost per consecutive prompt
run, matching the table's costs and prompt numbers. Inside a prompt, cost uses
three chart rows and main-thread context uses five, scoped to that prompt's turns
and retaining the table's session-wide turn numbers. The paired charts share
turn-index buckets (max per bucket, not elapsed time) and scale to their own
labeled peaks. Nonzero values retain at least a one-eighth-cell tick; missing
context and subagent-only buckets stay blank. The Context tab retains the full
session curve.

Subagents reuses the prefetched node snapshot for its delegation overview,
execution table, agent/model summaries and selected execution's token breakdown.
Selection uses the node's index within that snapshot, not its label or sorted
position: remote nodes may lack IDs, and labels can repeat. Sorting and repricing
preserve identity. Reload reanchors an open execution by its exact, unique node ID
within the same unambiguous session, harness and machine; missing or ambiguous
identities fall back to the overview. Other snapshot replacements reset the drill.
An open execution turn list reloads lazily; trace drills reset rather
than reuse stale ordinals. Cached raw content is always discarded. Row maps and cursor
follow are rebuilt with table geometry and cleared in execution detail. No raw
content is needed for these metrics, and no node-to-turn join is inferred. Shares
use node sums; model groupings are explicitly representative, not per-model accounting.

The nested reader keeps **Subagents** as the actual active tab: execution list ->
execution turns -> trace. Opening a supported execution immediately queues its
timeline; the pure layout combines a compact node summary, bounded prompt previews
and turn tables grouped by consecutive prompt runs. Row maps address absolute
execution-turn indices across sections. `reading_turn_list` lets shared cursor,
trace and mouse routing handle this flat execution scope without a synthetic prompt
drill. `Esc` restores turn/list selection and scroll, with no hidden detail steps.
`j`/`k` and `g`/`G` select turns, then scroll inside a trace; `[`/`]` move through
execution turns including follow-ups. `z` expands full prompts and execution
accounting in the list, or full content inside a trace. Expanded state and prompt
content participate in the layout cache key. Hints resolve configured bindings.
Opening an execution preserves the root Turns prompt and trace selection separately
from the execution cursor. Tab navigation and browse-mode restoration reopen retained
readers in App before painting; leaving releases child content, so returning queues
a fresh lazy read rather than depending on a renderer-side transition.

Opening an execution queues optional `node_timeline(root_id, node_id)` on the
exact owning leaf after a loading frame. Only that execution's rows and prompts
are used, at `depth=0` with unchanged content keys; `None` is unavailable and `[]`
is valid empty. Local OpenCode, Claude Code, Codex, OMP, Copilot, Hermes and Grok support it;
Gemini, Antigravity and Remote do not. Exact IDs and verified ownership are required,
never sibling/name joins; ambiguous records fail closed and demo blocks reads.
The drill does not replace the root timeline: session Turns/Context and ordinary
exports retain their root scope. The web has separate execution-scoped traces
behind `--allow-raw-content`. An explicit nested CSV export instead uses
execution-scoped numeric turn rows, never raw prompt/trace content.

The separate Received prompt section uses the optional `node_prompt(root_id, node_id)`
reader of the exact owning store. It reads the first recorded child user message,
not the root timeline's prompt grouping or a node title. Opening an execution queues
the read after the loading frame; only that execution's text is retained, separately
from numeric snapshots. Closing, changing tabs/sessions, reload and demo/source changes
discard it. Unsupported/anonymous nodes and missing/ambiguous records have no title
fallback. Demo is checked before any content read.

Turns retains one prompt/turn table layout and the active scope's prompt-run indices.
Scrolling reuses the analysis, charts, formatted lines, and click map; only cursor
highlight and viewport change. Layout keys include the turn snapshot, pane width,
prompt drill, pricing mode, and capabilities. Reload and harness/demo changes
clear both memos; a price refresh also clears the layout. Painting checks headers
only in the visible slice, not across the entire cached table. Raw traces use a
separate one-turn layout cache, released with trace expansion state. Both caches
restore token-band paint metadata. Trace painting applies these colors explicitly
without treating numbers in raw content as usage or money.

Context's measured curve uses main-thread `input + cache_read + cache_write`.
Subagents have their own windows. Curve support is separate from optional
composition support; cumulative-delta backends such as Codex cannot provide
per-request context sizes. Compaction markers are heuristic drops using the
shared thresholds also used by Turns. The chart adds spend and elapsed-time
context; mixed-window sessions scale the chart to the last model while peak
percentage uses the peak turn's window. Composition is a chars/4 estimate, not
tokenizer output. Unlogged system prompts and tool schemas cannot be split out
of the measured first-turn baseline.

## The Turn Reader

A selected turn is the third level under Turns. It shows numeric token usage even
when recorded content is unavailable, including during content loading or errors.
Where supported, its trace also explains **what happened**. The trace's
`content_key` comes from the source record for local sessions, or from a frozen
summary identity for managed remote sessions. Separately loaded usage and content
must agree. Events contain narration, recorded reasoning, or tool arguments/results.
For local traces, missing reasoning text is explained using the harness's
`records_reasoning` flag.

Content is excluded from session prefetch. For local root timelines, `turn_content(id)`
returns capped session previews through `TraceContent`; supplying `content_key` requests full
content for that turn only. Both reads paint a loading frame first. The app keeps
at most four session previews and one full turn, separately from numeric memos
and the warm-start cache. Full content is temporary, released on navigation,
whole-turn collapse, reload, or harness changes.

Inside Subagents, `node_turn_content(root_id, node_id, content_key=None)` supplies
only that execution's previews, or the selected owned key's full content. These
lazy reads use a separate scoped cache, released on leaving the drill along with
its prompt/trace state; they do not populate root-session content caches. Execution
web traces use these readers through a separate `--allow-raw-content` gate
([Web](web.md#raw-turn-traces-opt-in)); fleet, CLI and MCP paths are unchanged.

Remote traces follow a separate one-turn lifetime. `trace_owner()` resolves the
selected workflow's exact backend; `remote_trace_request(id, key)` builds a
network-free request from frozen snapshot/configuration data. Opening a turn queues
it, paints the SSH loading state, then starts a `TraceJob` worker. Rendering,
session prefetch, capability checks and content-key listing never fetch remote
content; unkeyed `RemoteStore.turn_content(id)` returns `{}`.

The input loop polls completed jobs while remaining responsive. `Esc` closes the
trace and cancels its worker; leaving, stepping, reloading or changing harness also
cancels pending work and drops retained content. `poll_remote_trace()` adopts a
result only if the store, turn key and reader context still match. A failed read
shows a safe error; closing and reopening retries. One selected remote turn's full
events and derived preview remain in memory, reused by `z` and individual output
expansion even after collapse, until navigation or reload. No disk cache is written.
Returning by tab or browse mode to a retained root trace queues its keyed fetch again,
since leaving released the previous content; the next frame shows the loading state.

The transport resolves the snapshot turn against live identity/accounting fields,
not row ordinals, then fetches its unique live content key. Stale or ambiguous
matches require summary refresh. Both SSH commands share a 30-second deadline and
bounded response sizes. See [Machines](machines.md#read-a-remote-turn) for managed
directory eligibility, remote CLI compatibility and trace command configuration.

Individual tool outputs expand independently using that same one-turn read.
Only opened outputs substitute their full event content; neighboring outputs
and arguments retain preview limits. Enter targets the explicitly selected call;
an empty result never falls through to another call. Mouse regions identify an event directly. Expansion
anchors scrolling to the section. Whole-turn expansion is a separate action.

The App owns the selected call's event index, independently of viewport scrolling.
`{`/`}` select and jump between calls, and `c` opens a numbered picker using the shared
menu bindings. Selection initializes to the first call on loading, survives reflow
and expansion, and resets on navigation/reload. A pinned call header and highlighted
call gutter expose the same target used by expansion and all copy actions. The
renderer caches bounded labels and call-start positions alongside the one-turn
layout; selection and picker movement require no wrapping or source reads.

The contextual conversation-copy binding copies the selected call and output while
a trace is open; separate actions copy command/arguments or output as plain text.
Shell command-only copy omits ancillary parameters so it can be pasted directly;
other tools retain their additional parameters. Copy uses full keyed source events or the current
turn's loaded full content, never wrapped display lines. Local copy-only reads are
not cached; nested reads route through the execution-scoped reader, and remote
copy reuses the already fetched turn. Demo, loading, missing and changed calls
leave the clipboard untouched. The pure formatter in `exporting.py` preserves raw
command/output spacing and chooses Markdown fences longer than recorded backticks.

The renderer preserves argument/result spacing with cell-based hard wrapping
(tabs display as four spaces). Output previews collapse blank runs and budget
six **screen rows**, including wrapped lines, with omitted lines/characters
reported separately. Full output restores the recorded blank lines. Narration
and reasoning use a 100-cell reading measure and limited Markdown presentation:
headings and bold delimiters, with inline code protected and fenced code kept raw.
Commands and results never undergo Markdown or numeric highlighting.

Wrapped trace lines and output hit regions are reused until content, width,
pricing, bindings or expansion state changes. Scrolling slices only the viewport;
output availability uses section metadata, and selection markers and expansion
hints are applied only to painted lines. No wrapping or session-wide pricing
and grouping runs on a warm reader frame.

`TraceLine` roles survive wrapping and scrolling. Tool gutters separate arguments
from labeled output, recorded errors are explicit, and reader chrome quiets the
aggregate totals while retaining prompt/turn identity. The footer paints after
the body because its expansion action depends on the output sections just laid
out. Real trace content is unavailable in demo, absent from fleet summaries, and
enters web payloads only with `--allow-raw-content`. Explicit SSH reads in the TUI
and gated CLI/MCP keyed reads do not change those export boundaries; see
[Privacy](privacy.md).

## Launching a Session

`L` prepares a resume command; the chosen launcher decides where to run it. Command
construction and transport stay in `util.py`, not in the renderer. The displayed
and copied command should remain the same command passed to the launcher, including
one quoted remote-command argument for SSH. See [custom launchers](configuration.md#custom-launchers).

Herdr integration uses its CLI rather than a socket. A tab uses `herdr tab create`;
a split uses `herdr pane split --pane "$HERDR_PANE_ID"` to target the pane actually
hosting OpenTab, not whichever pane happens to be current elsewhere. The response
supplies `result.root_pane.pane_id` or `result.pane.pane_id`, then `herdr pane run`
starts the command. Missing pane identity disables splits, and Herdr has no popup
target. Demo disables session launch and copy before they reach any launcher.

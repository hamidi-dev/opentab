# Keys & navigation

OpenTab is keyboard-first, with mouse support throughout. Press `?` anywhere for the
keys that work where you are; the footer shows the most useful ones.

Every key below can be remapped; see [Remap any key](configuration.md#remap-any-key).

![OpenTab browsing a day across all harnesses](assets/harness-browse.png)

## How the views nest

OpenTab opens on **Home**, a cockpit over a dashboard of numbered panels. By default
Now, Plans, Last 30 days, Models, Projects, Worth a look, Month, Tokens and Averages
show, in that order; `e` on Home (its footer chip pulses until you first press it) picks which show, their order and their
size, previewing each change on Home behind it (`Space` shows or hides one, `K`/`J`
move it, `<`/`>` make it narrower or wider where it allows: a quarter (the compact panels),
a third, half, two thirds or the full row; `d` restores the defaults, `Enter` keeps it). Panels fill each row in
order; one too narrow for its share at your terminal width takes a row of its own. Now
always shows first. Panels are numbered as they appear, and `1`–`9` jump to them (`Tab` reaches the rest).
Home is the first tab of the explorer's strip, `Home · Time · Projects · Harnesses ·
Machines`, under the same header: `t`, `p`, `u` and `m` (or a click) switch to a mode,
`.` goes to the explorer where you left it and back, and `Esc` at the explorer's top
level returns to Home.
A panel shows only as many rows as its tile holds: `+` maximises the selected panel
so it alone fills Home, its chart as tall as the screen and its lists complete
(`j`/`k` scroll past the bottom). While maximised, `1`–`9` and `Tab` switch which
panel fills the screen, and `+` or `Esc` goes back to the grid on the same cell.
Panels that name their own window (Now, Last 30 days, Month, Calendar, Tokens,
Averages and the rest) ignore the explorer's date range; Models, Projects and
Harnesses follow it, and say so in their titles. Opening a day or session that lies
outside the range widens it to all time. A web report holds only the days it was
exported with (`--days`), so its Home covers those.

- **Now**: today's spend against a usual day, the burn per worked hour and
  today's cache hit rate. Home opens on this line, and `Enter` on it goes to the full
  explorer. Below it, sessions active in the last 20 minutes with project, model,
  turns, cost, context fill (a sparkline of recent turns, so growth and a compaction's
  drop show), roughly how many turns until the window is full, and whether the agent
  is still working or idle. When Home shows one harness, an empty Now names it.
- **Plans**: subscription meters, shown only when there is plan data. ChatGPT's
  5-hour and weekly percent come from the latest Codex session. Claude Code records
  none itself, so a Claude meter appears only when OpenTab already stored a Claude
  reading in its own state files (`limits/claude-api.jsonl` or `claude-tap.jsonl`).
  GitHub Copilot shows one monthly meter for its premium quota, with what it counts
  underneath (AI credits in dollars, or premium requests), from live limits only.
  If Copilot reports no monthly quota or an unlimited quota, its meter is hidden.
  Grok shows its SuperGrok weekly credit meter from the newest reading Grok logged
  itself (no network call), or from live limits when that is newer.
- **Today** (off by default, full width): one lane per session active today on a time axis. A heavy line is
  the agent working, a thin one a wait (for your reply, or a pause under two hours),
  `▲` each message you sent, `●` a session still running. `Enter` on a lane opens the
  session. Lanes fill in shortly after Home appears.
- **Last 30 days**: a bar chart with a dashed usual-day line and a day cursor,
  then the week, month and this month's pace against your usual. A scale on the right
  names the peak and the usual day, the cursor's bar carries its rounded value, and
  once every bar has room (a wide row, or maximised with `+`) each one does.
- **Models** and **Projects**: the spend split for the active range.
- **Worth a look**: a nearly full context, a plan about to run out, history a
  harness is about to delete, a cache hit drop, a month on pace well above the last,
  an unusually expensive session or day, or a model that took over this week.
- **Machines** (off by default, ⅓ width): this machine and your saved or cached
  remotes. Pull age comes from the local cache file, not the remote's export clock.
  `Enter` on a machine with open history applies the machine filter and opens the
  explorer; clear it with `M`. The panel never connects. To browse cached history
  that isn't open yet, start with `opentab machines open`.

Unlike Models and Projects, the panels below (except Harnesses) look at fixed windows
ending today, whatever the date range. Calendar, Harnesses and Rhythm are off by
default; turn them on with `e`:

- **Calendar** (off by default, full width): the last 53 weeks of daily spend as a heat grid, Monday at
  the top, with the total, active days and the busiest day. A narrow tile drops the
  oldest weeks first. The line under the grid names the picked day: `Enter` there steps
  into the grid, where `h`/`l` move a week, `j`/`k` a day, `+`/`-` add or remove shades
  (the same setting as Trends · Calendar), `Enter` opens the day in the explorer and
  `Esc` steps back out. Outside the grid, `+` maximises as on every panel. A click on a cell steps in at that day; a
  double-click opens it. The lines below open Trends · Calendar and the busiest day.
- **Month** (⅓ width): this month Monday first, each past day a heat square beside
  its date (and its rounded spend once the panel is half width or wider), then this
  month's pace against last month. `Enter` on its day line steps in: `h`/`l` move a
  day, `j`/`k` a week, `Enter` opens the day; a click on a date steps in there.
- **Harnesses** (off by default, ⅓ width): the spend split by harness for the active range. `Enter`
  opens that harness's sessions in Trends · Harnesses. With one harness in scope it
  says so instead.
- **Tokens** (⅓ width): today, 7 and 30 days. Cache hit, cache write and uncached
  are shares of all input tokens; then total input and output tokens (output includes
  reasoning). It fills in after the model scan.
- **Averages** (⅓ width): the last 30 days per active day and per calendar day, the
  median and mean session, sessions and worked time per active day.
- **Rhythm** (off by default, ½ width): spend over the last 12 weeks by weekday and the hour a
  session started. A session's whole cost counts at its start hour.

When nothing in scope has a recorded cost (subscription usage) and `$` is off, Home
shows API-equivalent estimates marked `~` instead of a screen of `$0.00`.

Home keeps itself current: while it is on screen it re-reads your sessions and plan
readings every 15 seconds (every minute if that takes long), and `r` does it at once.
A plan reading older than 30 minutes is dimmed and marked stale. Without live limits,
ChatGPT's meters change only when Codex runs a turn, Grok's when Grok fetches its billing,
and Claude's need a reading OpenTab stored. Live limits ask the vendors directly once you allow it: OpenTab asks once for
each Claude Code, Codex, GitHub Copilot or Grok login it finds (Turn on, Remind me later, No
thanks), then reads them when Home opens, every 5 minutes while Home is open, and on
`r`. `a` on Home turns them on or off ([what it sends](privacy.md#live-plan-limits)).

`j`/`k` move between cells, `1`-`9` or `Tab` / `Shift-Tab` jump between panels, and
`h`/`l` cross to the other tile column. The 30-day chart and the calendar are grids
you step into: `Enter` on the chart's day line lets `h`/`l` walk its days, `Enter`
again opens the day and `Esc` steps back out. The line under the
tiles says what `Enter` opens; `Esc` from there comes back to Home. `L` resumes a
session. Home is the top level: `Enter` on the today line opens the explorer's time
view on today, whatever Home was opened over, while `.` goes back to where you were.
`Esc` from the explorer's top level climbs back to Home. `!` on any tab makes OpenTab
start there (saved as `start` in `~/.config/opentab/config`, see
[Configuration](configuration.md#settings)); starting in the explorer also makes it the
top, so `Esc` there stays put and `.` or `Home` opens Home.

Below Home the explorer has three levels. `Enter` drills in, `Esc` steps back out.

```text
Home ──Enter──▶ browse ──Enter──▶ zoom ──Enter──▶ session
     ◀──Esc───        ◀──Esc───      ◀──Esc───
```

- **Browse**: a sidebar on the left (Years, Months, Days, or Projects, Harnesses,
  Machines) and a detail pane on the right.
- **Zoom**: the detail pane takes focus. The sidebar stays visible and clickable.
  `+` maximizes the detail pane; OpenTab remembers that.
- **Session**: one session, full screen, with its own tabs.

Switch what the sidebar groups by with `t` (Time), `p` (Projects), `u` (Harnesses)
or `m` (Machines).

### Detail tabs

| Selection | Tabs |
|-----------|------|
| A year, month or day | Overview, Models, Projects, Sessions; Harnesses in the merged `all` view |
| A model (`Enter` on Models) | Economics, Sessions ([Drill into a model](filters.md#drill-into-a-model)) |
| A session | Overview, Subagents, Turns, Tools, Changes, Context, when its harness supports them |

What each session tab shows: [Reading a session](sessions.md). Changes:
[Changes](changes.md).

## Move around

| Key | Action |
|-----|--------|
| `j` / `k`, `↑` / `↓` | Move in a list, or scroll the detail pane |
| `h` / `l`, `←` / `→` | Previous / next detail tab |
| `Enter` | Drill into the selection |
| `Esc`, `Backspace` | Step back out, up to Home |
| `Tab` / `Shift-Tab` | Cycle the sidebar panels (Years → Months → Days) |
| `1` `2` `3` / `0` | Jump to a sidebar panel / the detail pane, from anywhere |
| `+` | Focus the detail pane; maximize / restore it |
| `PgDn` / `PgUp` | Half a page; `Ctrl-D` / `Ctrl-U` and `Space` / `Shift-Space` too |
| `g` / `G` | Top / bottom |

Each panel shows its number in its title (`[1] Years`, `[0]` for the detail pane).

The mouse works too: the wheel scrolls, a click selects, a double-click drills in.
Click a tab to switch to it, or a column header to sort (click again, or press `~`, to reverse).

## Key reference

### Everywhere

| Key | Action |
|-----|--------|
| `?` | Keys for the current view |
| `q` | Quit (`Ctrl-C` always quits and cannot be remapped) |
| `r` | Reload the data |
| `R` | Date range ([Scope & filters](filters.md#pick-a-date-range)) |
| `a` | Back to all time |
| `t` / `p` / `u` / `m` | Browse by Time / Projects / Harnesses / Machines |
| `H` | Harness picker |
| `M` | Machine picker (with several machines) |
| `F` | Pull machine summaries again over SSH (with several machines) |
| `$` | Estimates: add list-price estimates to recorded spend ([Pricing](pricing.md)) |
| `#` | Chart tokens instead of cost over time ([Overlays](overlays.md#chart-tokens)) |
| `T` | Trends ([Overlays](overlays.md#trends)) |
| `P` | Model prices ([Pricing](pricing.md)) |
| `C` | Colour theme |
| `D` | Demo mode, for screenshots |
| `Ctrl-P` | Hide your prompts without demo mode |
| `W` | What's New |
| `N` | Notifications you missed |
| `K` | Edit the keymap in `$EDITOR` |
| `Ctrl-F` | [Search past conversations](conversation-search.md) |

### Lists

| Key | Action |
|-----|--------|
| `s`, `S` | Sort picker |
| `~` | Reverse the sort |
| `f`, `/` | Filter the list as you type; `#tag` for [tags](filters.md#filter-by-tag), `Tab` completes |
| `x` | Clear the filter |
| `e` | Export the list to CSV |
| `i` / `I` | Ignore the selection / show ignored rows |
| `b` / `B` | Bookmark a session / show only bookmarks |
| `n` | Note on a session |
| `Ctrl-T` | [Tag](sessions.md#tags) a session; in the editor `Ctrl-E` renames, `Ctrl-D` deletes a tag |
| `Insert` | Select a session for bulk tagging; `Ctrl-X` clears the selection |
| `Ctrl-B` / `Ctrl-R` | Add / remove tags on the selected sessions |
| `E` | Export the list to CSV with tags, agent time and cost |
| `o` | Open the session's or project's directory |
| `L` | Resume the session in its own tool |
| `y` | Copy the session's conversation as Markdown |
| `w` | Compare the session at another model's prices |

Details: [Working with sessions](sessions.md#working-with-sessions) and
[Scope & filters](filters.md).

### Inside a turn

| Key | Action |
|-----|--------|
| `[` / `]` | Previous / next turn of the same prompt |
| `{` / `}` | Previous / next tool call |
| `c` | Pick a tool call from a list |
| `z` | Show the full recorded content / back to the preview |
| `Enter` | Expand / collapse the selected tool's output |
| `y` | Copy the selected call: arguments, parameters and output |
| `Y` | Copy only the command / arguments |
| `O` | Copy only the output |

See [Turns](sessions.md#turns).

### Changes

| Key | Action |
|-----|--------|
| `v` | Side-by-side / Unified diff |
| `d` | Open the diff in `$OPENTAB_DIFF_PAGER` |
| `[` / `]` | Previous / next recorded edit of the file |

See [Changes](changes.md).

### Conversation search

| Key | Action |
|-----|--------|
| `Enter` | From the query to the results; open the selected match |
| `Ctrl-F`, `/` | Back to the query |
| `Ctrl-G` | Filters: project, harness, message date |
| `h` / `l` | Results / Conversation tab |
| `Tab` / `Shift-Tab` | Finish typing / switch focus |
| `J` / `K` | Scroll only the preview |
| `S` | Scope: all sessions / this session |
| `s` / `a` | This session / all sessions, keeping other filters |
| `H` | Harness |
| `p` | Project |
| `d` | Message dates: today, last 7 / 30 days, or `YYYY-MM-DD..YYYY-MM-DD` (UTC) |
| `R` | Clear project, harness and dates |
| `I` | Update the index |
| `[` / `]` | Earlier / later messages |
| `L` | Launch or copy the session |
| `Esc` | Back, then close |

See [Conversation search](conversation-search.md).

### Pickers and prompts

| Key | Action |
|-----|--------|
| `j` / `k`, `g` / `G` | Move the highlight |
| `Enter` | Apply |
| `Esc` | Cancel |
| `Space` | Toggle an item (multi-select pickers) |
| `a` | All / none (multi-select pickers) |
| `Tab` | Switch picker tabs, such as Single / Multiple |
| `Ctrl-U` / `Ctrl-W` | Clear the field / delete a word |

Buttons on a popup's bottom border are clickable and press their key.

## Space and Shift-Space

`Space` pages down and `Shift-Space` pages up in scrollable views. Where Space has its
own job, it keeps it: pinning in the price table, toggling items in multi-select
pickers, and typing a space in text fields.

Many terminals send the same code for `Shift-Space` and `Space`. OpenTab recognizes
`ESC [ 32 ; 2 u` and `ESC [ 27 ; 2 ; 32 ~`. If yours sends plain Space, map
`Shift-Space` to `\x1b[32;2u` in the terminal, or use `PgUp` / `Ctrl-U`.

## Reading the numbers

- `<$0.01` is a real cost under one cent. A red `$0.00` means **unpriced**: tokens
  with no known price. See [Pricing](pricing.md).
- Git worktrees count under their main repository. `--no-worktrees` keeps them apart.

## Supporting OpenTab

After your third launch, OpenTab asks once whether you'd like to star it on GitHub.

| Key | Action |
|-----|--------|
| `o` | Open the repository; OpenTab stops asking |
| `r`, `Esc` | Remind me in at least 30 days |
| `d` | Don't ask again |

To hear about releases, use **Watch → Custom → Releases** on GitHub. The prompt never
appears in demo mode, with `--no-state`, in web reports or in scripted commands.

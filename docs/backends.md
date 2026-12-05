# Backend accounting

OpenTab is a ledger of recorded AI work, not a reconstruction of the conversation
currently visible in a harness. A discarded answer still used tokens; a replayed
answer did not use them again. Most backend complexity comes from telling those
two cases apart, then assigning the usage to the right session and model.

For data locations, setup and supported features, see [Data harnesses](sources.md).
This contributor guide focuses on accounting; [Pricing](pricing.md) explains rates
and estimation, and [Caching](caching.md) covers warm starts and incremental parsing.

## The mental model

A backend translates one harness's records into a shared accounting model:

- **Workflows** are root sessions. Their totals include tracked descendants, while
  root-only figures describe the work the main session did itself.
- **Model rows** split a root's usage by model, retaining both subtree and root-only
  shares. They are the basis for model attribution, not a node's dominant-model label.
- **Nodes** describe individual sessions in the subagent tree. Adding already-folded
  workflow totals to child nodes would count delegated work twice. A node's optional
  `context_last` is its newest billed call's prompt size (input + cache reads + cache
  writes). It is absent when that call's size is unknown; it never falls back to an
  older call.
- **Turns** describe the finest usage boundary the harness records. That is usually
  one model call, but can be a multi-call turn, or a log entry without a saved answer.

The core methods are `workflows`, `summary`, `model_breakdown` and `workflow_nodes`.
Optional methods supply session extras, with per-session `supports_*` checks.
The frontends need not know the record format; see [Architecture](architecture.md).

The optional execution readers support the TUI's nested Subagents drill:

- `node_timeline(root_id, node_id)` returns only that execution's own usage rows
  and prompts, normalized to `depth=0` with original content keys unchanged.
  `None` means unavailable; `[]` means a valid execution with no turn rows.
- `node_turn_content(root_id, node_id, content_key=None)` returns owned previews
  without a key, or full content for the selected owned key. It must not expose
  another execution's content, even when a key or agent name is reused.

Both resolve exact root/node IDs through the root's owning leaf store and verify
membership there. Never join by sibling or agent name; missing or ambiguous
ownership fails closed. Local OpenCode, Claude Code, Codex, OMP, Copilot, Hermes and Grok support
these methods; Gemini, Antigravity and Remote do not. Demo blocks the drill before
reads. Prompt/trace content stays lazy and its scoped cache is released on leaving.
Existing root timelines and accounting are unchanged. Session Turns/Context and
ordinary exports remain root scoped; explicitly requested nested CSV exports use
the execution's numeric turn rows. The web uses these execution readers only with
`--allow-raw-content`; fleet, CLI and MCP paths are unchanged.

Recorded dollars and list-price estimates remain separate. Token-only harnesses
return zero cost and keep their tokens in `unpriced_*` fields. Mixed harnesses make
that decision at the smallest reliable billing boundary, before aggregation: one
paid call must not hide the unpriced calls beside it. The `$` view adds an estimate
for unpriced usage to recorded spend; it does not replace recorded spend wholesale.
`records_cost` alone is not evidence that any loaded session actually paid money.

## Token conventions

OpenTab's normalized token categories are additive:

```text
total = input + output + reasoning + cache_read + cache_write
```

- **Input means uncached input.** OpenAI-style records often include cache reads in
  their input count; subtract those before assigning the remainder to `input`.
  Codex can also include cache writes in that same input budget.
- **Anthropic-style input is already uncached.** Claude Code, pi, omp, OpenClaw and
  zaly use separate cache counts. Hermes' database uses this convention too, even
  though its log does not. Subtracting the cache again loses real input tokens.
- **Reasoning is additive here, not universally upstream.** Claude, Codex, Hermes,
  Copilot, pi/omp and zaly already include it in output, so their normalized
  `reasoning` is zero. Gemini and Antigravity record extra thinking tokens, which
  belong in that column and are priced at the output rate.
- **The one-hour cache-write count is a subset**, not a sixth category. Claude's
  `cache_write_1h` retains the long-TTL portion of `cache_write` for pricing without
  increasing the token total. Most harnesses do not preserve that TTL distinction.

A Tools row means "usage in model calls that invoked this tool", not the tool's
output size. A call's usage is split evenly among its tool calls, including repeated
names. Context curves need a per-request prompt size; cumulative turn deltas cannot
honestly substitute for one. Content-based composition is an estimate, not a token
ledger, and cannot recover system prompts or tool schemas absent from the records.

JSONL duration records carry an additional `estimated_cost` (and per-model
`root_estimated_cost`) outside token arithmetic. Frontends, the service and fleet
estimates add it only in API-equivalent mode. `usage_seconds`/`usage_status` on a
workflow describe provider usage, never inferred working time. JSONL event rows can
have no tokens or dollars; cumulative snapshots replace previous snapshots before
rollup. Local `response`/`details` content is discarded during accounting parsing
and reread only through a source-row-hash-bound trace key.

Timeline metadata remains separate from token arithmetic. Optional `tools` lists
preserve call order and repeated names; `depth` and `agent` identify delegated
steps. `effort` records reasoning configuration, not reasoning token counts:
OpenCode uses `variant`, Claude assistant records carry the setting, Codex gets it
from `turn_context`, and omp/zaly update a running value from settings events.
An absent value stays unknown rather than inheriting an invented default.

Programmatic Node and Tool rows can be incomplete. An aggregated row from an older
backend may mix metered and unpriced calls without their token split; its
`api_equivalent_cost_usd` is then null and `api_equivalent_cost_complete` false. Node
labels can name only the dominant model, so a non-root node returns an incomplete
result unless its usage belongs to one known model; roots use exact per-model splits.
Model, Turn and Tool `estimate` metadata names the basis, price snapshot and
`approximation_reasons` (`cache_write_inferred`, `copilot_rate_fallback`).
`token_breakdown_complete` stays true when legacy uncached input is inferred from the
remaining count; model groups may reconcile even when session totals do not.

Lazy content reads still need record ownership checks. A tool-call id may be reused;
even a call outside the selected turn must invalidate an older binding with that
id. Otherwise a later result can appear under the wrong call. `TraceContent` applies
selection and preview limits without bypassing this bookkeeping.

## OpenCode

Reader: [`stores/opencode.py`](../src/opentab/stores/opencode.py), with
[`opencode_v2.py`](../src/opentab/stores/opencode_v2.py) for schema normalization
and [`opencode_usage.py`](../src/opentab/stores/opencode_usage.py) for revision-keyed
scalar accounting. See [caching](caching.md#opencode-reuse-unchanged-message-accounting)
for the post-activity read bounds and revision assumptions.

OpenCode supplies recorded cost and normalized token categories. Subscription calls
can still record zero dollars. Sessions link through `parent_id`; recursive queries
fold descendants into root workflows and expose their own usage as nodes.

- Schema versions differ. The reader probes session columns and uses `_cost_expr`
  and `_token_exprs`, falling back to assistant-message JSON aggregates when session
  summary columns are missing. A query that directly assumes `session.cost` exists
  bypasses that adaptation.
- V1 uses `session`, `message`, and `part`; v2 uses `session_v2` and `session_message`.
  Connection-local temporary views normalize v2 without writing or copying source
  records. V2 owns overlapping session IDs; see the [upgrade policy](sources.md#opencode).
  V2 prompts use `data.text`, assistant content is inline, and sparse `seq` values
  define execution-local order.
- Per-model usage comes from assistant messages and billed v2 compactions. Positive
  gaps between v2 session aggregates and message usage remain `unknown (session aggregate)`;
  they do not create fabricated turns or model attribution. V1 tool names and trace
  content live separately in `part`; grouped scans join them by message id. A per-row
  correlated lookup is particularly costly on the corpus-wide timeline export.
- Native cost reconciliation ignores positive differences within eight floating-point
  ULPs of the larger absolute native/message-sum cost, before admitting residual rows
  or deciding whether their tokens are unpriced. SQLite versions can sum the same
  recorded costs slightly differently; this prevents rounding noise from creating
  phantom models or pricing real token-only gaps. The threshold has no dollar floor,
  and standalone tiny/subnormal costs survive. Larger differences, source costs and
  integer token residuals remain unchanged. This is a narrow roundoff boundary, not
  a guarantee for every long or cancellation-heavy sum. Earlier rollups are rebuilt
  once so previously misclassified buckets cannot survive an unchanged-source hit.
- The database is read-only; message/part table availability gates session extras.
- Changes reads completed tool metadata (`apply_patch.files`, `edit.filediff`,
  `write.filepath`) and user-message `summary.diffs` for the exact root execution
  tree. Native v2 `patch`/`edit` use `metadata.files`; migrated tools retain their
  v1 metadata. V2 has no `summary.diffs`; writes without retained patches remain
  listed as unavailable. Both v1 sources remain readable when execution/prompt/path match: snapshots
  can include shell edits beyond the tool patch. Matching records (including move
  source paths) make file-level line totals unknown rather than double-counted;
  each record's counts remain intact. Paths resolve lexically against each
  execution and display relative to the root, keeping child worktrees distinct.
  Tool/parent/session joins must agree. Current
  schemas bind keys to the selected part/message revisions; older schemas use a
  database/WAL fingerprint. Writes without retained text expose no invented diff.
  Queries anchor message/part reads to the execution tree using existing session
  indexes. Patch keys carry an untrusted row locator, revalidated against ownership
  and revisions, so opening a patch does not rebuild the entire change list.
  Native `patch` wins; legacy `before`/`after` snapshots are diffed locally. List reads project metadata
  only (2,000 occurrences / 1 MiB); selected patches have a 1 MiB output cap, with
  legacy inputs limited to 256 KiB / 2,000 lines per side before diff generation.
  OpenCode's [summary implementation](https://github.com/anomalyco/opencode/blob/ae93d4afb3e414a541f520e062be924573b126e1/packages/opencode/src/session/summary.ts)
  defines the per-prompt snapshot boundary. See
  [Changes controls and semantics](changes.md).
- OpenCode can persist OpenAI cache writes, but some ChatGPT OAuth responses omit the
  `cache_write_tokens` detail. Those tokens then remain in OpenCode's uncached-input
  bucket and `tokens.cache.write` is zero. OpenTab cannot reconstruct the exact split from
  the database. ChatGPT OAuth residuals remain ordinary input. The separate
  `github-copilot` GPT-5.6+ decoder loss has an explicit estimate-only policy:
  zero-write requests treat uncached input as inferred writes, while original
  counters remain unchanged. Full root splits and per-request inference amounts
  survive rollup caches; the raw scalar sidecar retains only original source values.
  See [Copilot estimates](pricing.md#copilot-list-price-estimates).

## Claude Code

Reader: [`stores/claude.py`](../src/opentab/stores/claude.py)

Claude records tokens, not per-message dollars. Sidechain messages become depth-one
Task nodes grouped by their parent prompt. Input and cache counts are separate;
`usage.cache_creation` additionally exposes the one-hour cache-write subset.

**Deduplication is about ownership as well as totals.** Usage is claimed once by
`(message.id, requestId)`, across files. Background sessions can replay a parent's
history under a different session id, so originals must be parsed before replays.
Otherwise the corpus total looks right while the wrong session owns the calls.

- Replay detection looks for the presence of a **top-level `sessionKind` key** in
  tail records, not its truthiness. A nested key is not a marker. A substring is only
  the fast gate; strictly decoded, parsed records can disprove that candidate.
- A marker-bearing line that straddles the read window or cannot be decoded or
  parsed is **unknown**, not proof of absence. The reader widens its tail read and,
  at the parse budget or end of file, conservatively treats that unreadable marker
  as a replay. The separate search for a complete oversized tail record stays uncapped.
- Ordinary detail reads parse only the session's transcripts and sidecars. Replay
  detail requires corpus ordering. The `opentab cost` fast path deliberately avoids
  that full scan and can over-report a replay session read in isolation.

Streamed content blocks repeat a message's full usage. Tokens count once, but later
blocks still contribute tool names and content. Context composition walks records
deduplicated by record UUID, rather than discarding every repeated message id.
The parser also recovers bounded cases of literal control characters and split JSON
strings; this is not a general repair mechanism for corrupt transcripts.

Claude Code normally deletes transcripts after 30 days. OpenTab warns but does not
preserve vanished cache rows as history or change the harness's retention settings.
Readable thinking is also unavailable in the observed transcript format: empty
thinking blocks and signatures are not reasoning prose.

## Codex CLI

Reader: [`stores/codex.py`](../src/opentab/stores/codex.py)

Codex records cumulative usage, often echoed after the next `turn_context`. The
reader follows the total monotonically within each segment: growth contributes a
delta, equality contributes nothing, and shrinkage starts a fresh compaction segment.
Each accepted delta belongs to the model then in force. Totals add across resets,
so the last raw counter alone is not necessarily the whole session's usage.

- Invalid cumulative components are skipped **without changing the baseline**.
  Coercing a corrupt counter to zero would manufacture a reset and bill the next
  valid record's entire running total again. Skips and echoes consume no pending tools.
- Input includes cache reads and, when supplied, `cache_write_input_tokens`.
  Both are split out of the delta and capped to its input budget. Reasoning stays
  inside output. A write key missing during ordinary growth retains its prior
  baseline; a real total reset does not.
- Mixing older keyless records into a file with write counters can hide writes.
  If the returning write delta exceeds that turn's input, the excess cannot be
  reassigned retroactively and remains accounted as uncached input, understating
  write pricing rather than inventing negative input.
- Spawned threads link through `session_meta.source.subagent.thread_spawn` and its
  `parent_thread_id`. Orphaned threads remain roots; a subagent marker without a
  parent id is not enough to infer a relationship.

Discovery includes the sibling `archived_sessions` directory, even when the live
tree is empty. Archive/live copies deduplicate by **rollout filename**, live first;
a resumed rollout with a different filename stays. Only JSONL is read: compressed
`.jsonl.zst` rollouts are not supported. Archiving itself is a move, not expiry.

Tools and readable trace items accumulate until an accepted usage delta. Such a
delta can span multiple requests, so Codex deliberately offers no Context curve.
Encrypted reasoning remains opaque; only recorded readable summaries can be shown.

Session titles use the first nonblank user prompt. Both legacy `user_message`
events and newer `item_completed` events containing a `UserMessage` supply titles
and Turns prompt groups. User-role `response_item` records are not used for this:
they also contain injected instructions and duplicate the actual prompt events.

## Hermes Agent

Reader: [`stores/hermes.py`](../src/opentab/stores/hermes.py)

Hermes has two accounting surfaces: session totals in SQLite and individual calls
in rotating logs. The database normalizes providers to uncached input plus separate
cache reads/writes; reasoning is already in output. Positive `actual_cost_usd` wins,
then positive `estimated_cost_usd`, else zero. The current reader selects by these
values, not by `billing_mode`. Archived sessions are excluded; parent links are
resolved with cycle-safe walks shared by the browser and cost lookup.

**Auxiliary calls require reconciliation.** `session_model_usage` separates the
main loop (`task=''`) from titling, approval, vision, compression and other tasks.
The reader uses these per-model buckets only when the main buckets match all four
session token counts exactly, and match cost within tolerance when session cost
columns exist. Then it adds the auxiliary buckets. Otherwise it keeps the summary:
missing auxiliary usage is preferable to counting the main loop twice.

**Turns use a causal join, not row positions.** The log's `in` includes cache reads,
unlike the database field. Call numbers reset on resume, so a repeated ordinal is
not a duplicate. Logs can record a call before Hermes rejects its answer, leaving
no corresponding assistant message in SQLite.

- Millisecond timestamps merge the call and message streams. A newer call replaces
  an unmatched pending call; an intervening non-assistant event cancels the match.
  Unmatched calls keep their usage but get no borrowed tools or trace content.
- Tool-call lists are validated as a whole. Dropping only a malformed member would
  give the surviving tools too large a share of the call's tokens.
- Logs contain neither per-call dollars nor cache writes. Turns therefore retain
  zero recorded cost even in a metered session, and cannot reproduce every database
  breakdown. Resumed log totals can exceed Hermes' own accumulated session totals.
- Log rotation removes Turns/Tools availability for old sessions while database
  rollups survive. A retained summary is not evidence that its detailed calls survive.
- Hermes registers MCP tools as `mcp_server_tool`, not `mcp__server__tool`, so
  `util.tool_namespace()` files them all under the generic `mcp` namespace.
- Conversation text comes from the `messages` table in its own fresh read-only
  transaction, independent of the logs: user/assistant content only, ordered by
  timestamp then message ID, Unix seconds converted to ms, with SQLite rowids as
  disclosed anchors on schemas without message IDs. The execution tree includes
  zero-usage descendants and excludes archived sessions and anything behind them.

## GitHub Copilot CLI

Reader: [`stores/copilot.py`](../src/opentab/stores/copilot.py), with
[`copilot_events.py`](../src/opentab/stores/copilot_events.py) for saved-event enrichment.

The opt-in OpenTelemetry export is the per-call usage ledger; the CLI's session database
only enriches titles and projects, with `session-state/<id>/workspace.yaml` (`name`,
`cwd`) as the fallback and the source of the `client_name` label. The database and its
`-wal` both join the cache fingerprint: new rows reach the WAL long before a checkpoint.
A session is a background call only when that database is readable and neither it nor
`session-state` retained the session; an unreadable database labels nothing. Chat spans carry GitHub's AI-credit charge as
`github.copilot.nano_aiu` (10^9 per credit, $0.01 per credit), the same list-price
figure GitHub bills against, so it is recorded spend. Non-numeric, non-finite or
non-positive values record nothing; uncharged calls keep their tokens unpriced for `$`.
A fallback agent-summary record's charge covers the calls it summarizes.
Input includes both cache reads and cache writes: subtract both to obtain uncached
input, keeping their sum within the recorded input budget. Copilot's shutdown
`tokenDetails` uses this same disjoint split. Output already includes reasoning: the
AI-credit charge reproduces from output alone, so adding reasoning counts it twice.
Total-only records need back-filling rather than being discarded.

A session with no exported call falls back to its own `events.jsonl`. The last
`session.shutdown` carries `agentMetrics`: `main` plus each subagent's `agentId`, each
with per-model `usage` (`inputTokens` inclusive of cache reads and writes, output
inclusive of reasoning), `requests.count` and `totalNanoAiu`. Each agent and model
becomes one accounting row with that request count; a subagent row attaches to its
node only when the log's `subagent.started` names that agent, otherwise to the root.
Both shutdown and `session.usage_checkpoint` totals are cumulative: a resumed
session's next shutdown repeats the earlier totals rather than restarting at zero, so
only the last of each counts. When the last checkpoint's `totalNanoAiu` exceeds the
shutdown's (a session still running, or resumed and not yet shut down), the
difference is charged to the checkpoint's `lastActiveModel` without tokens: a
checkpoint records only the latest request's prompt, never output. On the developer's
corpus the fallback reproduces the export's charge, tokens and subagent count exactly,
except where the JetBrains export dropped a call (there the fallback is higher).
These rows are totals, not calls, so such sessions report no Turns. A session the
export saw at all is read from the export alone, never merged with its totals: the
two would overlap, and a partial export (enabled mid-session) undercounts rather
than double-counts.

The desktop app's `create_session` tool starts child sessions. Its own `data.db`
records the parent: `workspace_parent_links` nests a child's workspace under the
parent's (`workspaces.session_id` names each side), and `chat_parent_links` covers chat
sessions. Children fold into their root like OpenCode's, as `session` nodes carrying
their own subagents one level deeper. A linked session without usage is spliced to its
nearest parsed ancestor, and a link cycle leaves its members as roots. The root's own
share stays its own calls. Turns, trace content and node prompts read each call's owning
session's events. Conversation and Changes walk the links alone, so they work without
the usage ledger. `data.db` and its `-wal` join the cache fingerprint, and its
`sessions.title` replaces the session store's summary, which for an app session is
often just the first prompt.

The JetBrains plugin cross-wires `gen_ai.request.model` and `gen_ai.response.model`
while subagents run in parallel: the call that starts them carries the subagent's
response model, later main-agent calls its request model. When the two disagree, the
one whose `github-copilot` list rates reproduce the recorded charge wins; uncharged
calls fall back to the vendor named by an Anthropic `msg_` response id, then to the
response model.

The same plugin also reports every usage value twice over: tokens and charge alike,
so the charge still matches list rates, while the runtime's `session.usage_checkpoint`
and GitHub's quota move by half. A session is halved only when its `workspace.yaml`
names the JetBrains client, all its token counts are even, and its last checkpoint is
45–75% of the exported charge; the upper slack covers calls the export drops outright,
whose spend stays missing. A running CLI session's earlier checkpoint can fall in that
window too, hence the client gate. A swapped model pair is matched again on the halved
counts, since the doubled context can cross a long-context price tier. It also exports
each subagent as one chat span summing all of its calls, and saved events carry no
per-call usage, so a subagent shows a single turn. When a subagent finishes, the main
agent resumes from an internal notification rather than a `user.message`; its calls
join their prompt through the shared `interactionId`.

One call can appear across several files as a chat span, inference log, agent-turn
log and agent-summary span, in that fidelity order. Deduplication spans the entire
export, and response ids take precedence over trace ids: several distinct calls
can share a trace. A higher-fidelity record with **no response id** still covers its
trace conservatively, which can undercount named calls that cannot be disambiguated.

The parser also shares model/session context across a trace, preferring an actual
conversation id over a per-response fallback. A sibling
`session-state/<session-id>/events.jsonl` enriches sessions whose `session.start`
header matches their exact native ID. Accounting retains only response/execution
identities from these events; prompts and traces stay lazy. Event files join the
rollup fingerprint so execution ownership updates invalidate cached root shares.

- `gen_ai.response.id` joins `assistant.message.data.apiCallId`, with model and
  execution checks. Multiple recorded chunks contribute to that call's content,
  not additional usage. Unmatched or ambiguous events supply no borrowed content.
  Internal `model.*` events, including title-generation calls, are not conversation
  answers and do not become additional billed turns.
- Turns group by recorded originating user-message IDs, falling back to the latest
  execution-local user event when the ID is absent. Child calls group under their
  parent's originating prompt in the session timeline; the nested execution reader
  instead shows the child's own instructions. Reasoning effort comes from OTEL or
  recorded model changes.
- Tools uses ordered `toolRequests`, including repeated names and MCP namespaces.
  Traces show assistant text, readable reasoning and exact arguments/results.
  Execution-scoped tool IDs join results causally; reused IDs invalidate older
  pending calls even outside the selected trace. Previews are capped, expansion
  rereads one exact call, and encrypted reasoning is never displayed.
- Explicit `agentId` and subagent parent IDs form the recursive execution tree.
  Older `parentToolCallId` records resolve only through an unambiguous recorded
  spawn. Nodes count their own matched OTEL calls; workflows include the subtree,
  while root-only model shares exclude identified child calls. Missing/cyclic
  ownership remains unassigned to children rather than guessed from agent names.
- Context combines the measured per-request curve with the latest shutdown's
  system, tool-definition and conversation sizes, when recorded. That composition
  is a context snapshot, not a replacement token ledger or inferred invoice.

Without matching saved events, OTEL-only sessions retain headerless Turns and the
measured Context curve. Sessions with no exported call take their usage from the
`events.jsonl` fallback described above. Raw traces enter web details only with
`--allow-raw-content`, never rollup caches or fleet summaries. Demo blocks real event
content and execution-detail reads; web traces use synthetic fixtures.

The fresh conversation reader is independent of the OTEL join: it retains all saved
`user.message` and `assistant.message` occurrences, including zero-usage replies and
multiple response chunks. Each read validates the exact session header and resolves
the selected root/child against the same file snapshot. Internal model events,
streaming deltas, transformed prompts, reasoning, tools and attachments are excluded.
Unknown/cyclic execution ownership is not assigned to the root. A cheap file manifest
covers text and topology for explicit index refreshes; reads/search still verify the
fresh source. This enables `Ctrl-F`, `y` conversation copy and gated CLI/MCP reads.
Usage-less roots remain outside the public catalog.

`cost` and `--goto` resolve roots and exact child identities through the OTEL-backed
catalog. Recency uses the latest retained usage timestamp. Since one export can
contain many sessions, these lookups scan the shared ledger; they do not read raw
conversation details. Cost pricing uses every model bucket, not a node's dominant
model label, so model switches and delegated usage are priced once.

The local Changes reader joins execution-scoped requests/start/completion events for
successful built-in `edit`, `create`, `str_replace_editor` and `apply_patch` calls.
Recorded paths come from the executed arguments, and native unified patches must
match those paths, including moves and additions/deletions. Read-only `view` results
can also look like diffs; they are never change evidence. Shell, formatter, MCP and
failed/partial calls are not inferred as successful edits. Missing patches retain
path-only occurrences with unknown counts. The worker owns bounded fresh file reads;
keys bind the exact session, file snapshot, execution and occurrence. Appending or
rewriting events invalidates old keys. File lists are limited to 2,000 occurrences /
1 MiB metadata; selected patches have a 1 MiB output cap. Current working-tree files
are never read. This adds no raw web/fleet/export content.

## Copilot Chat in VS Code

Reader: [`stores/vscode.py`](../src/opentab/stores/vscode.py)

The reader replays the current JSONL journal's snapshot/set/append operations and
also reads legacy JSON sessions. Journal copies take precedence; `(sessionId,
requestId)` deduplicates requests across the two representations.

Output uses the larger of accumulated `completionTokens` and metadata output;
input similarly takes the larger prompt count. Output can cover several tool
rounds, but recorded input covers only the final round, so agentic input remains
undercounted. No cache split is recorded. `resolvedModel` wins over the requested
model, which matters for auto-routing. The store records no AI-credit charge.

Workspace URIs supply projects; empty-window sessions have no workspace. Tokenless
files are ignored for both availability and accounting. The reader has no subagent
tree, Tools view or content trace.

## pi-agent

Reader: [`stores/pi.py`](../src/opentab/stores/pi.py)

pi's assistant `usage` uses uncached input and separate cache reads/writes. Repeated
assistant ids deduplicate resumed files; a `totalTokens` remainder is assigned to
output. There is no subagent tree in this reader.

`usage.cost.total` is list-priced even on plan routes. OpenTab counts positive cost
only on metered routes; OAuth providers from `auth.json` and known subscription
markers leave their tokens unpriced. This uses current authentication metadata,
not a historical billing snapshot, so changing login type can reclassify old usage.
Missing auth metadata leaves only the marker heuristic.

Tools come from `toolCall` blocks; later `toolResult` records join by `toolCallId`.

## omp (Oh My Pi)

Reader: [`stores/omp.py`](../src/opentab/stores/omp.py), extending pi's parser

omp shares pi's token and mixed-cost rules, but reads authentication type from
SQLite. It selects only provider and credential type, never the credential payload.
Provider and model are recorded separately and joined as `provider/model`, which
Trends' Providers tab groups by.

The tree comes from **paths**, not UUID-shaped directory names: the parent of
`.../Parent/Child.jsonl` is `.../Parent.jsonl`, at every depth. Agent-named child
files get their id from the session record. All paths of a resumed session are
retained, since keeping only the latest would orphan children of earlier rollouts.

Missing parents leave roots. Usage-less intermediate sessions are spliced out,
with descendants attached to the nearest surviving ancestor; cost lookup protects
its requested root even if that root only delegated. Tree folding preserves both
the metered/unpriced split and the root's own share. `reasoningTokens` is already
part of output and must not be added again.

Conversation reads (pi and omp) establish identity from fresh JSONL headers (metadata
within 64 KiB) before any message. A UUID-named file must agree with its header ID;
omp's nickname-named children use the native header ID and directory parentage, never
usage-based splicing. Missing, ambiguous, conflicting or cyclic identity fails closed.
Resumed and replayed occurrences stay distinct, ordered by file path then line.

## OpenClaw

Reader: [`stores/openclaw.py`](../src/opentab/stores/openclaw.py)

Only canonical assistant `type:"message"` records with usage contribute tokens.
The separate trace format is not a second ledger. Input/cache accounting and the
list-price-versus-metered split resemble pi; OAuth profiles come from
`openclaw.json`, with marker fallbacks for plan and internal routes.

Live files and `.jsonl.reset.*` / `.jsonl.deleted.*` archives merge by session id,
with first-claimer record-id deduplication; lock files do not count as transcripts.
Models may come from preceding model-change/snapshot records. Projects represent
agents, not a user's working directory, and this reader does not build a subagent tree.

Trace results belong to the newest still-open matching `toolCallId`, which can be
reused later. Auth classification has the same historical limits as pi's.

## zaly

Reader: [`stores/zaly.py`](../src/opentab/stores/zaly.py)

A session is an append-only conversation DAG. Resume/fork stays in that file;
assistant message ids deduplicate usage, while abandoned regenerated branches count
because their calls happened. Usage lives in `message.meta.usage`, with a qualified
model in metadata. Input is already uncached and reasoning is included in output.

Cost is a **sum of component values**, not a `.total` field. The metered/plan split
uses current auth types and markers, as in pi. Auth lives in an independent **state**
directory; a session-directory override does not relocate it.

Settings supply workspace and canonical session id, which can differ from the
directory id. Lazy trace reads therefore use the retained path. Subagent transcripts
live in temporary storage and their usage is not folded into the parent: the reader
cannot report that delegated spend. Context composition is a chars/4 estimate.

## Gemini CLI

Reader: [`stores/gemini.py`](../src/opentab/stores/gemini.py)

Both legacy JSON chats and append-only JSONL recordings feed one parser. Prompt
tokens are **cache-inclusive by default, even without a total**. Only a recorded
total that closes with cache added separately selects the exclusive interpretation.
Thinking is additive reasoning; tool-use prompt tokens are additive input. No
cache-write count or dollar cost is recorded.

**Message ids are update keys.** Re-appending replaces the prior turn, backing its
usage out of the prior model before adding the replacement. A replacement with no
usage removes the old usage too. Repeated user ids update prompts. `$set.messages`
checkpoints merge by id rather than clearing history, and `$rewindTo` is ignored:
neither operation refunds the calls missing from Gemini's resumed conversation.

Children live under `chats/<parent id>/`, recursively, and use their filename as
their own id. The reader keeps usage-less ancestors that delegated spending work,
promotes children of missing parents and breaks malformed cycles. Browser and cost
lookup both walk to a surviving root instead of pricing a deleted parent's id.
Subagent summaries can hold results rather than titles, so children use their task
prompt. Injected context wrappers are not user prompts.

Projects resolve from `.project_root`, then the project registry, then a recorded
hash matched against registry paths. `.unreadable-*` backup files are excluded to
avoid counting a replaced recording twice.

### Retention is policy evaluation

Gemini normally deletes 30-day-old recordings and their subagent directories on
launch. `gemini_retention()` mirrors the settings pipeline rather than reading one
boolean. Precedence is **defaults < system-defaults < user < workspace < system**.
Workspace checks cover registered projects when the machine-wide result would
otherwise be safe; system overrides are reapplied above each workspace.

- JSONC comments are accepted. Environment-dependent values that cannot be evaluated
  confidently warn; unreadable machine-wide settings are unverifiable, not defaults.
- Coercion belongs to each settings layer. A validation failure can retain raw
  values, so JavaScript number/truthiness rules matter: the string `"false"` is
  truthy if boolean coercion was lost. Non-object policy layers replace, not merge.
- Definite configurations that Gemini rejects disable cleanup and need no warning.
  Ambiguous live policies warn instead of claiming safety; a finite active count
  cap is not a long-history guarantee. See [retention setup](sources.md#gemini-cli).
- This is not Gemini's whole settings validator: unrelated invalid settings can
  affect coercion invisibly. Folder trust is not evaluated, unreadable workspace
  files are skipped, and unregistered projects are outside the workspace check.

Claude and Gemini warnings are queued in both frontends so neither hides the other.
Web reports show them per page; TUI dismissals can persist; `doctor` keeps reporting
unsafe retention. These checks neither repair settings nor back up deleted usage.

## Antigravity

Reader: [`stores/antigravity.py`](../src/opentab/stores/antigravity.py)

Each conversation is a read-only SQLite database containing protobuf blobs. Field
numbers are reverse-engineered, so a candidate usage message must prove itself:
response id at field 11, **field 3 = field 9 + field 10**, and at least one of fields
9/10 actually present. An accidental `0 = 0 + 0` is not validation. The wire reader
bounds-checks values and stops at unreadable data rather than taking down the harness.

- A bounded blob-tree search covers both generation and step metadata, including
  auxiliary calls absent from the generation table. Repeated response ids keep the
  richer token record and whichever copy supplies a timestamp.
- Input is fixed system-prompt tokens plus newly processed tokens; cache reads are
  separate and thinking is additive. No dollars or cache writes are recorded.
- Model attribution is per response. An unnamed auxiliary call inherits a model
  only when the conversation has exactly one; otherwise it stays unknown.
- Tool steps (type 132) belong to the last **generation** that asked for them, not
  an intervening auxiliary call. Subagent steps (type 101) name child databases.
  Those fields are meaningful only on their own step types. Parent claims use the
  same first-claimer, cycle-refusing resolver for full parsing and cost lookup.

Missing generation timestamps remain unknown, not the session's start time.
Activity considers the database WAL too. Older desktop `.pb` conversations are
unsupported; unreadable blobs and unfamiliar schemas can leave usage unreported.

## Grok Build

Reader: [`stores/grok.py`](../src/opentab/stores/grok.py)

Every session is a directory under `sessions/<url-encoded cwd>/`. `updates.jsonl` is
the authoritative ACP log: `turn_completed` closes each turn with its usage split by
model. `inputTokens` includes `cachedReadTokens` and output includes reasoning
(`totalTokens = input + output`), so uncached input is the difference and `reasoning`
stays zero. No cache write is ever reported; xAI does not bill one.

- **Spend is never recorded.** Each model bucket carries `costUsdTicks` (10^10 per USD),
  but that is the API list price whether or not a subscription covered the call, so
  every token is unpriced and `$` estimates it. Pricing maps the wire ids onto their
  cards (`grok-4.7-build` → `grok-4.7`, `-build-fast` → 2x, never onto the separate
  `grok-build-*` models), which reproduces Grok's figure to the tick.
- `usage.json` holds the same turns without prompt ids. Each of its turns that no log
  record matches (same five counters, within 60 s) is added: a session an older build
  started keeps its early turns only there. Replayed log records dedupe on `eventId`
  plus timestamp; the id's counter restarts on resume.

- `turn_completed` sums every request of the turn. The shared `logs/unified.jsonl`
  records each request (`shell.turn.inference_done`: prompt tokens including the cache
  read, completion including reasoning; no model, no price). A turn is split into those
  requests only when the calls in (previous turn end, this turn end] match `modelCalls`
  and the prompt, cache-read and completion sums exactly, and the turn has one model.
  Otherwise (rotated log, a call the log missed, a multi-model turn) it stays one row
  with unknown context. The log is never the ledger: totals are the same either way.
- A turn still running has no `turn_completed` yet, and a headless `--prompt-file` run
  is one long turn. Until it completes, the requests the log recorded since its prompt
  stand in for it (`_open_turn`), one row each at the session's model, so the session
  shows and spends while it runs. They can read low (rotation, a missed call), never
  high, and the turn's own usage replaces them once it arrives.
- Split rows carry their prompt size, so they price long-context tiers and feed the
  Context curve; `supports_context_curve` is true only when every root turn was split,
  since an aggregate row would invent a point and a compaction marker.
- Subagents are ordinary sessions. Only the parent's `subagents/<child>/meta.json`
  names the link; a meta naming another parent than its own directory is ignored, and
  cycles break once, in sorted order, in the index every lookup shares.
- Lookups (`recent_roots`, `root_of`) skip sessions the parse would drop: no turns and
  no logged request after a prompt (launched and quit), or a fork holding only
  inherited turns. Otherwise `--goto` and
  `cost` would name a session the browser does not list.
- A fork's `summary.json` names `parent_session_id`, and its log replays the parent's
  turns under the same `prompt_id`. Turns whose prompt id an ancestor in the fork chain
  already owns are dropped (by `forked_at` for `usage.json` turns). A fork whose
  source was deleted keeps the copies as the only record.
- Tool names come from `tool_call` titles, keyed to their turn by `_meta.promptId`;
  repeated call ids count once.
- `signals.json` `contextWindowTokens` is the window the session ran with; rows carry it
  as `context_window`, which `row_context_window()` prefers over the catalog's largest.
  Effort comes from `chat_history.jsonl` assistant records only when the whole session
  used one value; they carry no prompt id to join a mixed session per turn.
- Retention: `storage.cleanup_ttl_days` in `config.toml`, `managed_config.toml` or
  `requirements.toml` deletes idle session folders. `grok_retention()` reads them by
  line (no tomllib on 3.9); the shortest positive value warns, an unreadable one warns.
- Conversation reads (search, `y`, MCP) are a fresh read of the selected execution's
  `updates.jsonl`: one record per prompt (`promptIndex`) and per request stream of
  answer text; tool calls and thinking are omitted. Every record's `sessionId` must be
  the execution's own; a fork drops its replay of the parent (at or before
  `forked_at`). Anchors are the first chunk's line in an append-only log.
- `context_breakdown` estimates the root's current input from `chat_history.jsonl`
  (system prompt, prompts split from the context Grok wraps them in, assistant text,
  tool-call arguments and results by tool, reasoning summaries) plus
  `tool_definitions.json`; only token estimates leave the read.
- Warm starts splice per root tree. Provenance is the tree's session files plus every
  fork ancestor's; the shared request log is not a cache input (it changes on every
  request; each logged request is followed by a write to its own `updates.jsonl`). A
  changed session that some fork outside the slice descends from forces a full parse.
- Traces read the same log lazily. Every chunk and tool call carries its request's
  `streamStartMs`; a stream belongs to the first split request that ended after it
  started, else to the turn's aggregate row. A tool call's arguments arrive on the
  following `tool_call_update` (the opening `rawInput` is empty) and its result on the
  completed one. Only booleans (`has_text`, `has_reasoning`) enter the parse. A fork's
  replayed records are traced only for turns the fork owns.

## CSV and JSONL request logs

Readers: [`stores/csv_source.py`](../src/opentab/stores/csv_source.py) and
[`stores/jsonl_source.py`](../src/opentab/stores/jsonl_source.py)

JSONL subclasses the CSV accounting pipeline. Input includes cache reads and writes,
which are split into their disjoint categories; output already includes reasoning. A
**positive** cost is recorded spend (`credits` convert
at $0.01 each). Missing, zero or negative cost leaves usage unpriced, even when a
cost column exists. Positive cost-only requests survive without token counts.

Stable request ids deduplicate within a session; repeated ids are not update keys.
Without a session id, requests form synthetic date/project buckets. The reader
tracks that fact explicitly rather than guessing from an id prefix, and disables
Context curves for those buckets of potentially unrelated conversations. Neither
format expresses a subagent tree. See the [request schema](sources.md#schema) before
changing aliases or producer expectations.

## Pricing and the rate catalog

[`accounting/pricing.py`](../src/opentab/accounting/pricing.py) owns rate resolution
and arithmetic. App groups per-model rows once and keeps recorded and API-equivalent
workflow snapshots; `_apply_price_mode()` selects one instead of recomputing on every
`$`. The estimate applies only to the `unpriced_*` portion of mixed-billing rows. Keep
the root-only split beside the subtree split so delegated usage never leaks into the
root's own cost, and keep the one-hour write subset through every aggregation (root
rows, model scopes, nodes, caches, exports); adding it to totals would double-count.

The TUI's `whatif_session_totals()` and `token_economics()` have browser twins,
`whatifTotals()` and `tokenEconomics()` in `web/page.py`. Arithmetic changes need
**both implementations** updated and checked.

Lookup has two catalog layers with one schema: the bundled snapshot and the user's
cache, newest fetch first. `model_price()` prefers catalog matches and unpinned model
cards, then family rules, then the generic fallback; local providers price at zero but
keep context windows. `has_known_price()` checks provenance, not whether the tuple
equals the fallback; `has_catalog_row()` asks for an exact catalog entry. **eff $/M**
rankings and cache-penalty analysis substitute the input rate for a missing cache-read
rate so absent metadata cannot make a model look free; API-equivalent totals and token
economics keep the catalog's zero rate and flag it.

Snapshot rows keep card facts beside the rates (`CARD_INFO_KEYS`): a `reasoning` rate
only where it differs from output (tiers carry their own), release date, knowledge
cutoff, maximum output, open weights, and `type` only for non-chat models.
`reasoning_price()` follows the same card selection as `model_price()`, so per-request
costs, token economics and `w` (both frontends) bill reasoning at it; a tier without its
own reasoning rate uses the tier's output. `model_card_info()` and `catalog_card()`
expose the facts for `P` and the programmatic model listings.

Explicit context-tier tables win over legacy `context_over_200k`, which alone implies a
200,000-token boundary. Numeric request-context buckets, not dollars, survive rollups,
warm caches and machine exports, so a rate refresh reprices without rereading
transcripts. Codex accepts a request size only when its final-request usage reconciles
with the whole cumulative delta; multi-request deltas stay unknown. VS Code chat's tier
context stays unknown because it combines final-round input with all rounds' output.
Copilot's cache-write split for GPT-5.6+ is an inferred allocation that ignores the
small genuine input remainder; inference amounts are kept before aggregation so
zero-write and positive-write requests sharing a bucket still price correctly, and tools
take proportional shares. A cache miss's expired entry belongs to the previous turn's
lifetime; the new turn may buy another tier. Adding the Claude fast-mode card through a
refresh reprices warm-cached usage without rereading; older rollup caches rebuild once
to recover the mode distinction.

`src/opentab/data/models.json` is generated: run `python3 scripts/update_prices.py`
(it shares `prune_models_dev()` with the runtime refresh) and review the diff with the
pricing tests. The runtime refresh uses stdlib `urllib`, shares one pending fetch, and
writes its cache through unique temporary files and atomic replacement; the offer's
answer lives in `state.json`.

## Merging and checking a change

[`CombinedStore`](../src/opentab/stores/combined.py) concatenates backend rollups and
routes detail to the workflow's owner. It assumes session ids are globally unique;
it is not cross-harness request deduplication. A request imported as CSV and also
read from its native harness can therefore count twice. Portable machine summaries
use a [separate reader](../src/opentab/stores/remote.py); see [Machines](machines.md).

Compare token categories, model ownership and subtree totals, not just one grand
total. Exercise repeats, model changes, resumes, missing parents and mixed billing.
Check the browser against `opentab cost`, then cached against uncached reads.
Tests live in `tests/test_stores_<backend>.py`, shared builders in `tests/_support.py`.

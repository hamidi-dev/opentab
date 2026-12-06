import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import opentab as ot
from opentab.cli import main as cli
from opentab.web import page, report

from tests._support import (
    CopilotEstimateStore,
    FakeStore,
    _whatif_app,
    _whatif_baseline,
    _whatif_db,
    _whatif_msg,
    _write_csv,
    app_with,
    copilot_prices,
    fleet_app,
    set_tags_pref,
    workflow,
)


def test_csv_prompt_boundaries_match_tui_and_shipped_browser_groups():
    from opentab.tui.views.turns import turn_group_rows

    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser grouping parity"
    source = _js_source()
    shipped = source[
        source.index("function turnGroupRows(") : source.index("function turnCostContextStrip(")
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "requests.csv")
        prefix = "shared instructions " * 20
        for prompts, ids in (
            ([prefix + "first", "", prefix + "second"], ["", "", ""]),
            (["first", "continuation text", "second"], ["p1", "", "p2"]),
        ):
            _write_csv(
                path,
                ["timestamp", "model", "input_tokens", "session_id", "prompt", "prompt_id"],
                [
                    [f"2026-10-18T10:00:0{i}Z", "gpt-4o", 100, "s1", prompt, pid]
                    for i, (prompt, pid) in enumerate(zip(prompts, ids))
                ],
            )
            args = cli.parse_args(["--csv", path, "--no-state"])
            store = ot.CsvStore(path, args)
            app = ot.App(store, args)
            rows = store.message_timeline("s1")
            tui_groups = turn_group_rows(rows, [0] * len(rows))
            assert [group["indices"] for group in tui_groups] == [[0, 1], [2]]
            extras = report.session_extras(app, "s1")
            script = (
                "const toolNames=t=>t||[], mCost=t=>t.real||0, cached=t=>0, agentLabel=t=>'';\n"
                + shipped
                + "\nconsole.log(JSON.stringify(turnGroupRows("
                + json.dumps(extras["turns"])
                + ").map(g=>g.indices)));"
            )
            result = subprocess.run(
                [node, "-e", script], capture_output=True, text=True, timeout=10
            )
            assert result.returncode == 0, result.stderr
            assert json.loads(result.stdout) == [[0, 1], [2]]


def test_demo_html_does_not_retain_prompt_text_in_group_ids():
    class TextIdStore(FakeStore):
        demo = True
        demo_scale = 1.0
        demo_cats = frozenset({"titles", "turns"})

        def supports_turns(self, workflow_id):
            return True

        def message_timeline(self, workflow_id):
            return [
                {
                    "time": "2026-10-18 10:00:00",
                    "model_name": "gpt-4o",
                    "prompt_id": "company-secret-internal-prompt",
                    "prompt_title": "company-secret-internal-prompt",
                    "prompt_full": "company-secret-internal-prompt",
                    "input": 100,
                    "tokens_total": 100,
                }
            ]

    args = cli.parse_args(["web", "--html", "--include-details", "--demo", "--no-state"])
    app = ot.App(TextIdStore([workflow("s1", "2026-10-18")]), args)
    payload = ot.build_payload(app)
    payload["sessionExtras"] = {"s1": report.session_extras(app, "s1")}
    assert payload["sessionExtras"]["s1"]["turns"][0]["promptId"].startswith("demo:")
    assert "company-secret-internal-prompt" not in ot.render_html(payload)


def test_web_copilot_estimates_and_shipped_comparison_match_tui():
    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser accounting parity"
    with copilot_prices() as name:
        store = CopilotEstimateStore()
        app = ot.App(store, type("Args", (), {"since": None, "until": None, "days": None})())
        payload = ot.build_payload(app)
        wf = payload["workflows"][0]
        assert abs(wf["api"] - 7.17066) < 1e-9 and wf["real"] == 25
        assert abs(sum(n["api"] for n in payload["nodes"]["root"]) - wf["api"]) < 1e-9
        extras = report.session_extras(app, "root")
        for key in ("turns", "tools", "toolCalls"):
            assert abs(sum(r["api"] for r in extras[key]) - wf["api"]) < 1e-9
        copilot = next(r for r in payload["models"]["root"] if r["model"] == name)
        assert copilot["tok"][0] == 10140 and copilot["tok"][4] == 60
        assert "cache_write_inferred" in copilot["estimateReasons"]
        assert payload["meta"]["priceSource"]["fetched_at"] == "2099-01-01T00:00:00Z"
        source = _js_source()
        shipped = source[
            source.index("function whatifCost(") : source.index("function tokenBreakdown(")
        ]
        shipped += source[
            source.index("function tokenEconomics(") : source.index("const moneyCell")
        ]
        script = (
            "const DATA="
            + json.dumps(payload)
            + ";const WHATIF={model:"
            + json.dumps(name)
            + "};\n"
            + r"""
const sum=(rows,f)=>rows.reduce((a,r)=>a+f(r),0), ALL_W=DATA.workflows;
const WI_PRICE=new Map(Object.entries(DATA.whatif.rates));
const WI_LOCAL=new Set(DATA.whatif.local), WI_UNPRICED=new Set(DATA.whatif.unpriced);
"""
            + shipped
            + "\nconsole.log(JSON.stringify({economics:tokenEconomics(ALL_W),comparison:whatifTotals('root')}));"
        )
        result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        actual = json.loads(result.stdout)
        econ = app.token_economics(app.loaded)
        assert actual["economics"]["tokens"] == list(econ.tokens)
        assert actual["economics"]["cost"] == list(econ.cost)
        app.whatif_model = name
        baseline, target = app.whatif_session_totals(app.loaded[0])
        # Python 3.12's compensated sum can differ from 3.9/JavaScript by an ulp.
        assert abs(actual["comparison"]["actual"] - baseline) < 1e-12
        assert abs(actual["comparison"]["whatif"] - target) < 1e-12


# --- The web browser (--html / --serve) -------------------------------------


def test_web_payload_respects_multiple_selected_machines():
    app = fleet_app(
        {
            machine: [workflow(machine, "2026-05-01 10:00:00")]
            for machine in ("laptop", "server", "archive")
        }
    )
    app.select_machine_filter(frozenset({"laptop", "server"}))
    payload = ot.build_payload(app)
    assert {row["machine"] for row in payload["workflows"]} == {"laptop", "server"}
    app.select_machine_filter(None)
    assert {row["machine"] for row in ot.build_payload(app)["workflows"]} == {
        "laptop",
        "server",
        "archive",
    }


class NodesFakeStore(FakeStore):
    # FakeStore + a two-node subagent tree, to exercise the payload's nodes embed.
    def workflow_nodes(self, workflow_id):
        return [
            {
                "id": workflow_id,
                "depth": 0,
                "agent": "-",
                "title": "root",
                "created_at": "2026-05-01 10:00:00",
                "cost": 2.0,
                "tokens_input": 1000,
                "tokens_output": 500,
                "tokens_reasoning": 0,
                "tokens_cache_read": 0,
                "tokens_cache_write": 0,
                "tokens_total": 1500,
                "model_name": "anthropic/claude-fable-5",
            },
            {
                "id": "ses_sub",
                "depth": 1,
                "agent": "explore",
                "title": "scout the codebase",
                "created_at": "2026-05-01 10:01:00",
                "cost": 0.0,  # a subscription node: $0 recorded, tokens present
                "tokens_input": 1_000_000,
                "tokens_output": 100_000,
                "tokens_reasoning": 0,
                "tokens_cache_read": 0,
                "tokens_cache_write": 0,
                "tokens_total": 1_100_000,
                "model_name": "anthropic/claude-fable-5",
            },
        ]


class TurnsFakeStore(FakeStore):
    # FakeStore + a message timeline, to exercise the --serve session extras.
    def supports_turns(self, workflow_id):
        return True

    def message_timeline(self, workflow_id):
        base = {
            "depth": 0,
            "agent": "-",
            "model_name": "anthropic/claude-fable-5",
            "reasoning": 0,
            "cache_read": 0,
            "cache_write": 0,
            "prompt_id": "p1",
            "prompt_title": "do the thing",
            "prompt_full": "do the thing\nand do it properly, with tests",
        }
        return [
            dict(
                base,
                time="2026-05-01 10:00:05",
                cost=0.0,
                input=1000,
                output=200,
                tokens_total=1200,
            ),
            dict(
                base, time="2026-05-01 10:00:31", cost=0.5, input=400, output=100, tokens_total=500
            ),
        ]


class ToolsExplorerFakeStore(TurnsFakeStore):
    def supports_tools(self, workflow_id):
        return True

    def message_timeline(self, workflow_id):
        rows = super().message_timeline(workflow_id)
        rows[0].update(
            tools=["Bash", "Bash", "mcp__github__search</script>"],
            cost=0.9,
            tokens_total=99,
            input=42,
            output=21,
            reasoning=9,
            cache_read=15,
            cache_write=12,
            cache_write_1h=3,
            content_key="never-ship-this-key",
            arguments={"secret": "never-ship-this-argument"},
            result="never-ship-this-result",
        )
        rows[1].update(tools=["Read"], cost=0.0)
        return rows

    def tool_breakdown(self, workflow_id):
        from opentab.accounting.tools import tool_calls_from_turns

        return [
            {
                "tool": call["tool"],
                "calls": 1,
                "model_name": call["model_name"],
                **{
                    key: call[key]
                    for key in (
                        "cost",
                        "tokens_total",
                        "input",
                        "output",
                        "reasoning",
                        "cache_read",
                        "cache_write",
                        "cache_write_1h",
                    )
                },
            }
            for call in tool_calls_from_turns(self.message_timeline(workflow_id))
        ]


def test_web_payload_carries_both_cost_snapshots():
    app = app_with(
        [
            workflow("w1", "2026-05-01 10:00:00", cost=3.0, tokens=1000, directory="/tmp/alpha"),
            workflow("w2", "2026-05-02 11:00:00", cost=1.0, tokens=500, directory="/tmp/beta"),
        ]
    )
    payload = ot.build_payload(app)
    meta = payload["meta"]
    assert meta["version"] == ot.__version__
    assert meta["recordsCost"] is True
    assert meta["range"] == "all time"
    assert meta["startApi"] is True  # the estimate view is the default
    assert meta["serve"] is False
    by_id = {w["id"]: w for w in payload["workflows"]}
    assert set(by_id) == {"w1", "w2"}
    w1 = by_id["w1"]
    # Fully priced usage: the real and the API-equivalent snapshot agree, and both
    # travel in the payload so the page's $ toggle is a client-side field swap.
    assert w1["real"] == 3.0 and w1["api"] == 3.0
    assert w1["project"] == "/tmp/alpha"
    assert w1["date"].startswith("2026-05-01")
    assert payload["nodes"] == {}  # no subagents -> no per-session tree queries
    assert payload["whatsNew"]["version"] == ot.__version__
    assert payload["whatsNew"]["releases"][0]["version"] == ot.__version__
    assert len(payload["whatsNew"]["releases"]) >= 5


def test_web_whats_new_is_manual_theme_aware_and_never_persists_a_marker():
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-05-01 10:00:00")])))
    assert 'id="whats-new"' in page and 'aria-labelledby="wn-title"' in page
    assert "function openWhatsNew(invoker)" in page
    assert "WHATS_NEW_RETURN.focus()" in page
    assert "function stepWhatsNew(step, focusAction)" in page
    assert "button:not([disabled])" in page
    assert page.count("whatsNewNav()") >= 2  # navigation stays visible above and below the notes
    assert "release ? release.release_url" in page
    assert "item.availability.toUpperCase()" in page
    assert "h('span', null, item.text)" in page  # structured text, never innerHTML
    assert "h('h3', null, section.title)" in page
    assert "h('div', { class: 'wn-hint' }, item.hint.text)" in page
    assert ".wn-panel{" in page and "@media (max-width:600px)" in page
    assert "if (e.key === 'W') { openWhatsNew(document.activeElement)" in page
    assert "input, textarea, select, [contenteditable]" in page
    assert "opentab-whats" not in page and "last_announced_version" not in page


def test_web_payload_and_page_carry_the_blocking_startup_warning():
    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    warning = {
        "id": "claude-retention-v1",
        "title": "WARNING · Claude Code history expires",
        "headline": "Claude Code will delete local transcripts after 30 days.",
        "lines": ["OpenTab cannot recover them.", "", '"cleanupPeriodDays": 3650'],
    }
    second = dict(warning, id="gemini-retention-v1", headline="Gemini CLI deletes after 30 days.")
    app.offer_startup_warning(warning, can_persist=False)
    app.offer_startup_warning(second, can_persist=False)

    payload = ot.build_payload(app)
    # Both travel, in order: the page shows them one at a time, like the TUI queue.
    assert payload["warnings"] == [warning, second]
    page = ot.render_html(payload)
    assert 'id="startup-warning"' in page
    assert "Data loss risk" in page
    assert "function renderStartupWarning()" in page
    assert "if (STARTUP_WARNINGS.length)" in page
    assert "Claude Code will delete local transcripts after 30 days." in page
    assert "Gemini CLI deletes after 30 days." in page


def test_web_payload_embeds_nodes_and_reprices_unpriced_ones():
    w = workflow("w1", "2026-05-01 10:00:00", cost=2.0, directory="/tmp/alpha")
    w.subagents = 1
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(NodesFakeStore([w]), args)
    payload = ot.build_payload(app)
    nodes = payload["nodes"]["w1"]
    assert [n["depth"] for n in nodes] == [0, 1]
    root, sub = nodes
    assert root["real"] == 2.0 and root["api"] == 2.0  # priced node: api == real
    assert sub["real"] == 0.0 and sub["api"] > 0  # $0 node repriced at list rates
    assert sub["agent"] == "explore" and sub["tokens"] == 1_100_000
    assert all(
        set(n)
        == {
            "title",
            "agent",
            "depth",
            "model",
            "date",
            "real",
            "api",
            "tokens",
            "context",
            "tok",
            "pricing",
        }
        for n in nodes
    )
    assert all(len(n["tok"]) == 6 for n in nodes)


def test_web_session_extras_reports_turns_with_both_costs():
    w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(TurnsFakeStore([w]), args)
    extras = ot.session_extras(app, "w1")
    assert extras["tools"] == []  # no supports_tools -> hidden, never shown empty
    first, second = extras["turns"]
    assert first["real"] == 0.0 and first["api"] > 0  # $0 turn gets a list-price figure
    assert second["real"] == 0.5 and second["api"] == 0.5  # priced turn stays as recorded
    assert first["tok"] == [1000, 200, 0, 0, 0, 0]
    assert all(len(turn["tok"]) == 6 for turn in extras["turns"])
    assert set(first) == {
        "time",
        "agent",
        "depth",
        "model",
        "effort",
        "durationSeconds",
        "usageStatus",
        "real",
        "api",
        "tokens",
        "tok",
        "ctx",
        "cached",
        "tools",
        "promptId",
        "promptTitle",
        "promptFull",
    }
    assert first["promptTitle"] == "do the thing"
    # The whole prompt travels too, so the page's ▸ header can unfold/hover it.
    assert first["promptFull"] == "do the thing\nand do it properly, with tests"
    # The Context tab's data rides along: measured per-turn prompt sizes (input +
    # cache) + the live model's window; no composition opt-in -> comp stays empty.
    ctx = extras["context"]
    assert [p["v"] for p in ctx["points"]] == [1000, 400]
    assert ctx["window"] == ot.model_context_window("anthropic/claude-fable-5")
    assert ctx["mixedWindows"] is False and ctx["comp"] == []


def test_web_tools_explorer_payload_is_allowlisted_fractional_and_reprices_whole_turns():
    w = workflow("w1", "2026-05-01 10:00:00", cost=0.9)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    extras = ot.session_extras(ot.App(ToolsExplorerFakeStore([w]), args), "w1")

    assert set(extras) == {"turns", "tools", "toolCalls", "context", "expiries", "client"}
    assert all(
        set(row) == {"tool", "ns", "calls", "model", "real", "api", "tokens", "tok"}
        for row in extras["tools"]
    )
    allowed = {
        "index",
        "turnIndex",
        "callIndex",
        "tool",
        "ns",
        "time",
        "agent",
        "depth",
        "model",
        "effort",
        "promptId",
        "promptTitle",
        "real",
        "api",
        "tokens",
        "tok",
    }
    assert all(set(call) == allowed for call in extras["toolCalls"])
    bash1, bash2, github, read = extras["toolCalls"]
    assert [call["index"] for call in extras["toolCalls"]] == [0, 1, 2, 3]
    assert [call["callIndex"] for call in extras["toolCalls"]] == [0, 1, 2, 0]
    assert [bash1["tool"], bash2["tool"], github["ns"], read["turnIndex"]] == [
        "Bash",
        "Bash",
        "github",
        1,
    ]
    assert bash1["tokens"] == bash2["tokens"] == github["tokens"] == 33.0
    assert bash1["tok"] == [14.0, 7.0, 3.0, 5.0, 4.0, 1.0]
    assert bash1["real"] == bash1["api"] == 0.3
    assert read["real"] == 0 and read["api"] > 0
    assert round(sum(call["api"] for call in extras["toolCalls"][:3]), 6) == 0.9
    text = json.dumps(extras)
    assert "never-ship-this" not in text
    assert all(word not in text for word in ("content_key", "arguments", "result"))
    assert "\\u003c/script>" in ot.render_html({"meta": {}, "toolCalls": extras["toolCalls"]})

    # Static reports retain the lazy boundary: building one must neither query nor embed
    # per-session tool calls, prompts, or the deliberately hostile fixture data above.
    static_app = ot.App(ToolsExplorerFakeStore([w]), args)
    static = json.dumps(ot.build_payload(static_app))
    assert "toolCalls" not in static and "never-ship-this" not in static


def test_web_never_fetches_or_serializes_remote_trace_content():
    from unittest.mock import patch

    from opentab import remote_content
    from opentab.stores.remote import build_export

    from tests._support import _parse
    from tests.test_remote_content import _managed, _replies

    with _managed() as (store, *_):
        app = ot.App(store, _parse([]), "remote")
        key = app.session_turn_rows("s1")[0]["content_key"]
        with patch.object(remote_content, "_ssh_json", side_effect=_replies()):
            events = store.turn_content("s1", key)[key]
        app._remote_trace_content = ("s1", key, events, events)
        with patch.object(remote_content, "_ssh_json") as transport:
            payload = json.dumps(ot.build_payload(app))
            extras = json.dumps(ot.session_extras(app, "s1"))
            exported = json.dumps(build_export(store, "another-export"))
            for text in (payload, extras, exported):
                assert "private narration" not in text
                assert "content_key" not in text and key not in text
            transport.assert_not_called()


def test_web_turns_ship_the_tools_each_step_called():
    class Working(TurnsFakeStore):
        def message_timeline(self, workflow_id):
            rows = super().message_timeline(workflow_id)
            rows[0]["tools"] = ["Read", "Bash", "Bash"]  # repeats kept: two calls, two
            return rows

    w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(Working([w]), args)
    first, second = ot.session_extras(app, "w1")["turns"]
    assert first["tools"] == ["Read", "Bash", "Bash"]
    # A backend that records none ships [], so both frontends drop the column rather
    # than draw it empty -- never a missing key the page would have to guard.
    assert second["tools"] == []


def test_web_turn_tools_are_sanitized_at_the_boundary_not_by_the_page():
    def shipped(value):
        class S(TurnsFakeStore):
            def message_timeline(self, workflow_id):
                rows = super().message_timeline(workflow_id)
                rows[0]["tools"] = value
                return rows

        w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
        args = type("Args", (), {"since": None, "until": None, "days": None})()
        return ot.session_extras(ot.App(S([w]), args), "w1")["turns"][0]["tools"]

    assert shipped("Bash") == []  # NOT ["B", "a", "s", "h"]
    assert shipped({"Bash": 1}) == []  # NOT ["Bash"] off the keys
    assert shipped(3) == []  # NOT a TypeError out of the endpoint
    assert shipped([["x"], 3, None, "", "Bash"]) == ["Bash"]
    assert shipped(("Read", "Bash")) == ["Read", "Bash"]


def test_web_context_preserves_reported_snapshot_basis_without_trace_content():
    class Snapshot(TurnsFakeStore):
        def supports_context(self, wid):
            return True

        def context_breakdown(self, wid):
            return [
                {
                    "category": "System",
                    "kind": "instructions",
                    "count": 1,
                    "est_tokens": 8351,
                    "basis": "reported_snapshot",
                }
            ]

    w = workflow("w1", "2026-05-01 10:00:00")
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(Snapshot([w]), args)
    comp = ot.session_extras(app, "w1")["context"]["comp"]
    assert comp == [
        {"cat": "System", "kind": "instructions", "count": 1, "est": 8351, "snapshot": True}
    ]
    # Exercise the shipped table builder so numeric snapshots cannot inherit the
    # chars/4 label used for estimated transcript composition.
    if shutil.which("node") is None:
        print("  (skipped JS snapshot rendering — node not on PATH)")
        return
    js = _js_source()
    fn = js[js.index("function contextCompTable(") :].split("\nfunction ", 1)[0]
    script = (
        """
const assert = require('assert');
const hTok = n => String(n);
function h(tag, props, ...children) {
  return {tag, children, appendChild(child) { this.children.push(child); }};
}
function text(node) {
  return node && typeof node === 'object' ? (Array.isArray(node) ? node : node.children).map(text).join(' ') : String(node);
}
"""
        + fn
        + "\nconst comp = "
        + json.dumps(comp)
        + ";"
        + """
const snapshot = text(contextCompTable(comp));
assert.ok(snapshot.includes('8351'));
assert.ok(snapshot.includes('Snapshot sizes reported by the harness at shutdown'));
assert.ok(!snapshot.includes('~8351') && !snapshot.includes('chars/4'));
const estimated = text(contextCompTable(comp.map(({snapshot, ...r}) => r)));
assert.ok(estimated.includes('~8351') && estimated.includes('chars/4'));
"""
    )
    subprocess.run([shutil.which("node"), "-e", script], check=True, capture_output=True, text=True)


def test_web_turns_carry_the_context_size_and_mark_compactions():
    class Compacting(TurnsFakeStore):
        def message_timeline(self, workflow_id):
            rows = super().message_timeline(workflow_id)
            rows[0]["input"] = 900_000
            rows[0]["tokens_total"] = 900_200
            # a subagent turn between them: its own window, so ctx must ship as 0 and it
            # must not break the main thread's chain.
            rows.insert(1, dict(rows[0], depth=1, agent="explore", input=5_000, cost=0.0))
            return rows

    w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    turns = ot.session_extras(ot.App(Compacting([w]), args), "w1")["turns"]
    assert [t["ctx"] for t in turns] == [900_000, 0, 400]

    # ...but only where a turn's input+cache IS that request's prompt: a cumulative-delta
    # backend (Codex) opts out of the context curve, and ships zeros rather than numbers
    # the page would mark a compaction on while its own Context tab shows nothing.
    class Delta(Compacting):
        def supports_context_curve(self, workflow_id):
            return False

    flat = ot.session_extras(ot.App(Delta([w]), args), "w1")
    assert [t["ctx"] for t in flat["turns"]] == [0, 0, 0] and flat["context"] is None

    js = _js_source()
    # One rule, both views -- the JS twin of util.CONTEXT_COMPACT_*: the Context curve's
    # ▼ and the Turns markers call the same predicate, so they cannot disagree.
    assert js.count("const isCompaction = (before, after) => before > 50000") == 1
    assert "if (isCompaction(vs[i - 1], vs[i])) comps.push(i)" in js
    table = js.split("function turnsTable(", 1)[1].split("\nfunction ", 1)[0]
    assert "turnCompactions(turns)" in table
    assert "turnCostContextStrip(groups, { prompts: true })" in table
    # NOT pushed into `body` (the per-group fold list): this table is folded to prompts by
    # default, so a marker inside a collapsed group would be a marker nobody sees.
    marker = next(ln for ln in table.splitlines() if "compact-row" in ln)
    assert "out.push(" in marker and "body.push" not in marker
    assert "rows.push(...markers(opening, false))" in table
    assert "during.forEach(i => rows.push(...markers(i, true)))" in table

    strip = js.split("function turnCostContextStrip(", 1)[1].split("\nfunction ", 1)[0]
    assert "const costs = turns.map(t => prompts ? t.cost : mCost(t));" in strip
    assert "const contexts = turns.map(t => prompts ? 0 : (t.ctx || 0));" in strip
    assert "const costPeak" in strip and "const ctxPeak" in strip
    assert strip.index("const costPeak") < strip.index("const ctxPeak")
    assert "points[i].appendChild(s('rect'" in strip
    assert "t.depth ? 'subagent context' : 'no context recorded'" in strip
    assert "svg.appendChild(s('title'" in strip and "svg.appendChild(s('desc'" in strip
    assert "turns.map(pointLabel).join('; ')" in strip
    assert "tabindex" not in strip
    assert table.index("turnCostContextStrip(groups,") < table.index("class: 'hint'")


def test_web_session_extras_context_gated_by_curve_support():
    class DeltaTurns(TurnsFakeStore):
        def supports_context_curve(self, workflow_id):
            return False

    w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(DeltaTurns([w]), args)
    assert ot.session_extras(app, "w1")["context"] is None


def test_web_render_html_defuses_embedded_script_tags():
    w = workflow("w1", "2026-05-01 10:00:00")
    w.title = "HTML debugging <!--<script and evil</script><script>alert(1)</script>"
    page = ot.render_html(ot.build_payload(app_with([w])))
    # Exactly the shell's two script blocks survive; the title's closing tags are
    # escaped inside the JSON blob so they can't break out of the data block.
    assert page.count("</script>") == 2
    assert "\\u003c/script>" in page
    assert 'id="opentab-data"' in page
    blob = re.search(
        r'<script type="application/json" id="opentab-data">(.*?)</script>', page, re.S
    ).group(1)
    assert "<" not in blob
    assert json.loads(blob)["workflows"][0]["title"] == w.title


def test_web_html_command_writes_the_report_file():
    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "report.html")
        args = type("Args", (), {"html": path})()
        assert ot.html_command(app, args) == 0
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    assert 'id="opentab-data"' in text
    assert "OpenTab — AI spend browser" in text
    # The page mirrors the TUI: sidebar host + keymap-driven detail pane + the
    # Trends overlay. Lock in the load-bearing hooks so a refactor can't silently
    # drop the TUI feel.
    assert 'id="side"' in text and 'id="tabbar"' in text
    assert 'id="trends"' in text  # the T Trends overlay host
    assert "TREND_TABS" in text and "Providers" in text  # the 7-tab Trends
    # The ranked tabs drill: a row opens its in-overlay sessions list, whose rows
    # deep-link into the session (mirrors the TUI's Trends drill).
    assert "trendDrillRows" in text and "Sessions · " in text
    # Every scope Overview carries the TUI's Top sessions section, and the day
    # Overview the full model mix.
    assert "topSessionsTable" in text and "'Top sessions'" in text and "'Model mix'" in text
    # Turns ▸ headers unfold/hover the whole prompt (serve-only data, baked JS).
    assert "promptFull" in text and "prompt-full" in text
    assert 'id="prices"' in text and 'id="rangepick"' in text  # P prices + R range overlays
    assert 'id="themepick"' in text and "const THEMES" in text  # the theme picker + palettes
    assert "catppuccin-mocha" in text and "tokyo-night" in text  # bundled themes
    assert "keydown" in text  # the j/k/Tab/h/l/Esc/$/T/P/R handler


def test_web_detailed_html_embeds_live_projection_only_on_request():
    from unittest.mock import patch

    args = cli.parse_args(["web", "--html", "--include-details", "--no-state"])
    app = ot.App(ToolsExplorerFakeStore([workflow("w1", "2026-05-01 10:00:00")]), args)
    expected = report.session_extras(app, "w1")
    with tempfile.TemporaryDirectory() as tmp:
        args.html = os.path.join(tmp, "report.html")
        args.include_details = False
        with patch.object(report, "session_extras", side_effect=AssertionError("eager extras")):
            report.html_command(app, args)
        with open(args.html, encoding="utf-8") as fh:
            plain = fh.read()
        assert '"sessionExtras"' not in plain

        args.include_details = True
        report.html_command(app, args)
        with open(args.html, encoding="utf-8") as fh:
            text = fh.read()
    payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
    assert payload["sessionExtras"] == {"w1": expected}
    assert payload["meta"]["serve"] is False
    assert expected["turns"][0]["promptFull"] == "do the thing\nand do it properly, with tests"
    assert expected["tools"] and expected["toolCalls"] and expected["context"]
    assert text.count("</script>") == 2  # hostile tool labels stay JSON-escaped
    assert "never-ship-this" not in text  # no arguments, results or raw content keys


def test_web_detailed_html_is_owner_only_even_when_replacing_a_shared_report():
    if os.name == "nt":
        return  # POSIX permission bits only
    args = cli.parse_args(["web", "--html", "--no-state"])
    app = ot.App(ToolsExplorerFakeStore([workflow("w1", "2026-05-01 10:00:00")]), args)
    with tempfile.TemporaryDirectory() as tmp:
        args.html = os.path.join(tmp, "report.html")
        args.include_details = False
        report.html_command(app, args)
        os.chmod(args.html, 0o644)
        args.include_details = True
        report.html_command(app, args)
        assert os.stat(args.html).st_mode & 0o777 == 0o600
        with open(args.html, encoding="utf-8") as fh:
            assert '"sessionExtras"' in fh.read()


def test_web_details_dir_writes_one_owner_only_file_per_session_beside_the_report():
    args = cli.parse_args(["web", "--html", "--no-state"])
    app = ot.App(
        ToolsExplorerFakeStore(
            [workflow("w1", "2026-05-01 10:00:00"), workflow("w2", "2026-05-02 10:00:00")]
        ),
        args,
    )
    with tempfile.TemporaryDirectory() as tmp:
        args.html = os.path.join(tmp, "site", "report.html")
        os.makedirs(os.path.dirname(args.html))
        args.details_dir = os.path.join(tmp, "site", "session details")
        os.makedirs(args.details_dir)
        stale = os.path.join(args.details_dir, report.DETAIL_FILE_PREFIX + "7.json")
        unrelated = os.path.join(args.details_dir, "notes.json")
        for name in (stale, unrelated):
            with open(name, "w", encoding="utf-8") as fh:
                fh.write("{}")
        report.html_command(app, args)
        with open(args.html, encoding="utf-8") as fh:
            text = fh.read()
        payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
        files = payload["detailFiles"]
        assert set(files) == {"w1", "w2"} and "sessionExtras" not in payload
        assert payload["meta"]["detailsDir"] == "session%20details/"
        for session, name in files.items():
            path = os.path.join(args.details_dir, name)
            with open(path, encoding="utf-8") as fh:
                assert json.load(fh) == report.session_extras(app, session)
            if os.name != "nt":
                assert os.stat(path).st_mode & 0o777 == 0o600  # recorded prompts inside
        assert not os.path.exists(stale)  # only the reserved prefix is ever removed
        assert os.path.exists(unrelated)
        assert "never-ship-this" not in text


def test_web_details_dir_report_fetches_a_session_file_on_drill_in():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript details-dir check: Node.js is not installed (required in CI)")
        return
    args = cli.parse_args(["web", "--html", "--no-state"])
    app = ot.App(
        ToolsExplorerFakeStore(
            [workflow("w1", "2026-05-01 10:00:00"), workflow("w2", "2026-05-02 10:00:00")]
        ),
        args,
    )
    payload = ot.build_payload(app)
    payload["detailFiles"] = {"w1": "opentab-session-0.json", "w2": "opentab-session-1.json"}
    payload["meta"]["detailsDir"] = "details/"
    extras = report.session_extras(app, "w1")
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + "\ndocument.getElementById('opentab-data').textContent = "
        + json.dumps(json.dumps(payload))
        + ";\n"
        + "global.requestAnimationFrame = () => 1; global.cancelAnimationFrame = () => {};\n"
        + "const EXTRAS_W1 = "
        + json.dumps(extras)
        + ";\n"
        + shipped
        + r"""
function render() {
  const sc = curScope(); ensureExtras(sc);
  const tabs = tabsFor(sc); if (!tabs.includes(TAB)) TAB = tabs[0];
  renderTabs(sc, tabs); renderDetail(sc, scopeWorkflows(sc));
}
const view = document.getElementById('view');
const tick = () => new Promise(r => setTimeout(r, 0));
(async () => {
  location.hash = '#/s/w1'; render();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, 'details/opentab-session-0.json');
  assert.ok(!view.textContent.includes('--include-details'));
  requests[0].resolve({ok: true, json: async () => EXTRAS_W1}); await tick(); await tick();
  assert.deepEqual(tabsFor(curScope()), ['Overview','Subagents','Turns','Tools','Context']);
  TAB = 'Turns'; render();
  assert.ok(view.textContent.includes('do the thing'));
  assert.equal(requests.length, 1);  // re-rendering the same session never refetches
  location.hash = '#/s/w2'; resetScopeState(); render();
  assert.equal(requests[1].url, 'details/opentab-session-1.json');
  requests[1].resolve({ok: false, status: 404, statusText: 'Not Found'}); await tick(); await tick();
  assert.deepEqual(tabsFor(curScope()), ['Overview','Subagents']);
  assert.ok(view.textContent.includes('could not be loaded from details/'));
  assert.ok(view.textContent.includes('python3 -m http.server'));
})().catch(e => { console.error(e); process.exit(1); });
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_daily_trend_charts_only_active_days():
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-07-01 10:00:00")])))
    # The Daily tab charts only up to the last day with spend, not the full calendar
    # month, so an in-progress month keeps bars as wide as Weekly/Monthly (each with its
    # own on-top label) instead of squeezing 31 slots and colliding the labels.
    assert "> 0) last = d" in page
    assert "for (let d = 1; d <= last; d++)" in page


def test_web_trend_rankings_are_sortable_by_column():
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-07-01 10:00:00")])))
    # The TUI's ranked-tab sort, mirrored: one shared column pair for all four tables
    # (so a sort survives a tab flip), header clicks choose and flip it.
    assert "sort: 'cost', desc: true" in page
    assert "TREND_SORT_VAL" in page and "TREND_SORT_ASC" in page
    # The count column is Msgs on the model-derived tabs and Sess on the others -- one
    # key, read off whichever field the row carries (App._trend_sort_value's rule).
    assert "count: r => (r.runs != null ? r.runs : r.sessions)" in page
    assert "{ key: 'count', label: 'Msgs'" in page and "{ key: 'count', label: 'Sess'" in page
    # Rows arrive cost-ranked, so the stable sort keeps spend as the tiebreak.
    assert "function trendSorted(rows)" in page and "rows.slice().sort" in page
    # Only the ranking's own columns are clickable: the bar and Share are not (Share is
    # Cost as a percentage), so they must not offer a pointer or a sort.
    assert ".rank th.st{cursor:pointer}" in page and ".rank th.sorted" in page
    assert "h('th', { class: 'l' }, '')" in page and "h('th', null, 'Share')" in page


def test_web_trends_model_drill_has_economics_and_sessions_tabs():
    js = _js_source()
    drill = js.split("function trendDrill()", 1)[1].split("\nfunction openTrendSession", 1)[0]
    assert "TRENDS.drillTab || 'Economics'" in drill
    assert "['Economics', 'Sessions']" in drill
    assert "renderModelEconomics(body, W, key)" in drill
    assert "openTrendSession(r.id)" in drill
    assert "if (model) openTrendSession(r.id); else { closeTrends(); go('s', r.id); }" in drill
    assert "TRENDS.drillTab = 'Economics'" in js
    assert "TRENDS.drillTab === 'Sessions' ? 'Economics' : 'Sessions'" in js
    assert "TRENDS.drillTab = null" in js  # Esc/back leaves the drill, not the overlay.
    assert "#trends{position:fixed" in page._CSS
    assert "padding:26px 20px;overflow-y:auto" in page._CSS


def test_web_trends_model_economics_executes_shipped_js_for_active_scope():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    source = _js_source()

    def between(start, end):
        return source[source.index(start) : source.index(end, source.index(start))]

    shipped = "\n".join(
        [
            between("function whatifCost(", "function modelSessionUsage("),
            between("function modelSessionUsage(", "function modelScopeUsage("),
            between("function modelScopeUsage(", "const TOK_TYPES"),
            between("function tokenEconomics(", "// Both sides use per-model rows"),
        ]
    )
    harness = (
        r"""
const sum = (rows, f) => rows.reduce((a, r) => a + f(r), 0);
const DATA = {models: {
  active: [
    {model:'target', runs:2, tokens:15000000, tok:[1000000,2000000,3000000,4000000,5000000,1000000]},
    {model:'other', runs:9, tokens:9000000, tok:[9000000,0,0,0,0,0]}],
  outside: [{model:'target', runs:20, tokens:20000000, tok:[20000000,0,0,0,0,0]}]
}};
const WI_PRICE = new Map([['target',[2,3,.5,.25,.75]],['other',[10,10,10,10,10]]]);
const WI_LOCAL = new Set(), WI_UNPRICED = new Set();
"""
        + shipped
        + r"""
const W = [{id:'active'}];
const usage = modelScopeUsage(W, 'target');
const economics = tokenEconomics(W, 'target');
console.log(JSON.stringify({usage, tokens:economics.tokens, totalCost:economics.totalCost}));
"""
    )
    result = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    actual = json.loads(result.stdout)
    assert actual["usage"] == {
        "runs": 2,
        "tokens": 15_000_000,
        "listCost": 20.75,
        "est": False,
    }
    assert actual["tokens"] == [1_000_000, 2_000_000, 3_000_000, 4_000_000, 5_000_000]
    assert actual["totalCost"] == 20.75


def test_web_shipped_economics_and_comparison_preserve_individual_context_tiers():
    from opentab.accounting.tiers import attach_pricing
    from opentab.web.report import _model_row, _whatif_payload

    from tests._support import tier_prices

    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    with tier_prices() as name:
        app = app_with([workflow("root", "2026-06-01 12:00:00", cost=0)])
        row = {
            "model_name": name,
            "input": 500000,
            "output": 2000,
            "cost": 0,
            "tokens_total": 502000,
            "runs": 2,
            "unpriced_input": 500000,
            "unpriced_output": 2000,
            "root_unpriced_input": 500000,
            "root_unpriced_output": 2000,
        }
        attach_pricing(
            [row],
            [{"model_name": name, "input": n, "output": 1000, "cost": 0} for n in (200000, 300000)],
        )
        app._model_by_root = {"root": [row]}
        data = {"models": {"root": [_model_row(row)]}, "whatif": _whatif_payload(app)}
        source = _js_source()
        shipped = source[
            source.index("function whatifCost(") : source.index("function tokenBreakdown(")
        ]
        shipped += source[
            source.index("function tokenEconomics(") : source.index("const moneyCell")
        ]
        script = (
            "const DATA="
            + json.dumps(data)
            + ";\n"
            + "const WHATIF={model:"
            + json.dumps(name)
            + "};\n"
            + r"""
const sum=(rows,f)=>rows.reduce((a,r)=>a+f(r),0);
const ALL_W=[{id:'root'}];
const WI_PRICE=new Map(Object.entries(DATA.whatif.rates));
const WI_LOCAL=new Set(DATA.whatif.local), WI_UNPRICED=new Set(DATA.whatif.unpriced);
"""
            + shipped
            + r"""
const e=tokenEconomics([{id:'root'}]); const w=whatifTotals('root');
DATA.models.root[0].pricing=null;
const missing=tokenEconomics([{id:'root'}]);
console.log(JSON.stringify({parts:e.cost,total:e.totalCost,comparison:w,missing:missing.tierContextMissing}));
"""
        )
        result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        actual = json.loads(result.stdout)
        econ = app.token_economics(app.loaded)
        assert actual["parts"] == list(econ.cost)
        assert actual["total"] == 3.25
        assert actual["comparison"]["actual"] == actual["comparison"]["whatif"] == 3.25
        assert actual["comparison"]["delta"] == 0
        assert actual["missing"]


def test_web_mirrors_the_projects_ranking_and_its_drill():
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-07-01 10:00:00")])))
    # The tab sits with the other session-derived rankings, after the model-derived ones.
    assert "'Providers', 'Projects', 'Harnesses'" in page
    assert "function trendProjects()" in page and "Projects: trendProjects" in page
    # It ranks the same field the payload folded to a git root, and its rows drill like
    # every other ranking -- one equality test on the session's own project.
    assert "TRENDS.drill = { kind: 'project', key: r.name }" in page
    assert "kind === 'project' ? (w.project || 'unknown')" in page
    # The ranking GROUPS on the normalized key -- the same one the drill matches, and
    # App.project_rows' own rule. Grouped raw, a session with no project ranked under ""
    # and drilled as "unknown": the row showed a session count and opened an empty list.
    # Normalizing after grouping would only move the seam, since a project literally
    # named "unknown" would then rank as a second "unknown" row whose drill opened both.
    assert "groupBy(W, w => w.project || 'unknown')" in page
    # A project cell is a path: basename first, the $HOME-folded path beside it, so a
    # column of siblings under one tree stays readable (the TUI's short_path rule).
    assert (
        "nameFmt: r => [projName(r.name), ' ', h('span', { class: 'mut' }, shortPath(r.name))]"
        in page
    )
    # ...and the drill's own header labels that path rather than printing it raw.
    assert "const label = kind === 'project' ? shortPath(key) : key;" in page


def test_web_meta_carries_the_baked_theme():
    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    app.args.theme = "gruvbox"  # --theme sets the browser's initial theme
    meta = ot.build_payload(app)["meta"]
    assert meta["theme"] == "gruvbox"
    # Absent (older args) falls back to the default, never crashes.
    del app.args.theme
    assert ot.build_payload(app)["meta"]["theme"] == ot.DEFAULT_THEME


def test_web_payload_reshapes_roles_to_css_vars():
    wp = ot.web_payload()
    assert set(wp) == set(ot.THEMES)  # one entry per theme
    entry = wp["catppuccin-mocha"]
    assert set(entry) == {"name", "dark", "css", "heat", "priceHeat"}
    # underscores become CSS-var hyphens, values preserved
    assert entry["css"]["bg-glow"] == ot.THEMES["catppuccin-mocha"]["roles"]["bg_glow"]
    assert "accent-bright" in entry["css"] and "accent_bright" not in entry["css"]


def test_web_payload_embeds_the_price_reference():
    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    prices = ot.build_payload(app)["prices"]
    assert set(prices) >= {"byModel", "byRoute", "catalog"}
    assert isinstance(prices["byModel"], list) and isinstance(prices["byRoute"], list)
    # The models.dev catalog rides in every payload, so it travels slim: m/r/p per
    # row (u/s only when meaningful); eff and the ~ flag are recomputed client-side.
    assert len(prices["catalog"]) > 1000
    row = prices["catalog"][0]
    assert set(row) >= {"m", "r", "p"} and len(row["p"]) == 4
    assert "eff" not in row and "approx" not in row
    # The P table's ctx column reads the listed window on catalog rows too.
    grok = next(r for r in prices["catalog"] if r["m"] == "grok-4.7")
    assert grok["c"] == ot.pricing.listed_context_window("grok-4.7")
    assert "if (c.c) card.context = c.c;" in _js_source()  # and the page reads it back


def _js_source():
    # Read the actual browser script back from a rendered page.
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-05-01 10:00:00")])))
    return page.rsplit("<script>", 1)[1].split("</script>", 1)[0]


def test_web_shipped_javascript_parses():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript syntax check: Node.js is not installed (required in CI)")
        return
    result = subprocess.run(
        [node, "--check"],
        input=_js_source(),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


_WEB_DOM_JS = r"""
const assert = require('node:assert/strict');
class Node {
  constructor(tag, text = '') { this.tag = tag; this.children = []; this.attrs = {}; this.events = {}; this.text = text; this.style = {}; }
  appendChild(n) { this.children.push(n); n.parent = this; return n; }
  append(...nodes) { nodes.forEach(n => this.appendChild(n)); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(k, fn) { this.events[k] = fn; }
  set textContent(t) { this.children = []; this.text = t; }
  get textContent() { return this.text + this.children.map(n => n.textContent).join(''); }
  querySelectorAll() { return []; }
  querySelector(selector) {
    for (const node of this.children) {
      if (selector === '.token-details[open]' && node.className === 'token-details' && node.attrs.open != null) return node;
      const found = node.querySelector(selector); if (found) return found;
    }
    return null;
  }
  focus() { document.activeElement = this; }
  scrollIntoView(options) { this.scrolled = options; }
  get nextElementSibling() { return this.parent.children[this.parent.children.indexOf(this) + 1]; }
  get previousElementSibling() { return this.parent.children[this.parent.children.indexOf(this) - 1]; }
}
const elements = new Map(), listeners = {};
const document = {
  activeElement: null,
  createElement: tag => new Node(tag), createElementNS: (_, tag) => new Node(tag),
  createTextNode: text => new Node('#text', text),
  getElementById(id) { if (!elements.has(id)) elements.set(id, new Node('div')); return elements.get(id); },
  querySelectorAll(selector) {
    const out = [], visit = node => {
      if (selector === 'tr[aria-label]' && node.tag === 'tr' && node.attrs['aria-label']) out.push(node);
      if (selector === '[data-tool-focus]' && node.attrs['data-tool-focus']) out.push(node);
      node.children.forEach(visit);
    };
    elements.forEach(visit); return out;
  },
  addEventListener(k, fn) { listeners[k] = fn; }
};
const window = {addEventListener(k, fn) { listeners[k] = fn; }};
const requests = [];
function fetch(url, options) {
  return new Promise((resolve, reject) => requests.push({url, options, resolve, reject}));
}
const location = {hash: '#/s/w1'};
const history = {
  state: null, entries: [],
  replaceState(state) { this.state = state; },
  pushState(state, _, hash) { this.entries.push(this.state); this.state = state; assert.equal(hash, location.hash); },
  back() { this.state = this.entries.pop(); listeners.popstate({state:this.state}); }
};
"""


def test_web_embedded_details_navigate_offline_without_stale_session_data():
    node = shutil.which("node")
    assert node is not None, "Node.js is required for offline browser navigation"
    args = cli.parse_args(["web", "--html", "--include-details", "--no-state"])
    app = ot.App(
        ToolsExplorerFakeStore(
            [workflow("w1", "2026-05-01 10:00:00"), workflow("w2", "2026-05-02 10:00:00")]
        ),
        args,
    )
    payload = ot.build_payload(app)
    payload["sessionExtras"] = {"w1": report.session_extras(app, "w1"), "w2": {}}
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + "\ndocument.getElementById('opentab-data').textContent = "
        + json.dumps(json.dumps(payload))
        + ";\n"
        + "global.requestAnimationFrame = () => 1; global.cancelAnimationFrame = () => {};\n"
        + shipped
        + r"""
function render() {
  const sc = curScope(); ensureExtras(sc);
  const tabs = tabsFor(sc); if (!tabs.includes(TAB)) TAB = tabs[0];
  renderTabs(sc, tabs); renderDetail(sc, scopeWorkflows(sc));
}
const view = document.getElementById('view');
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
render();
assert.deepEqual(tabsFor(curScope()), ['Overview','Subagents','Turns','Tools','Context']);
assert.ok(!view.textContent.includes('--include-details'));
TAB = 'Turns'; render();
assert.ok(view.textContent.includes('do the thing'));
TAB = 'Tools'; openToolDrill('tool', 'Bash');
const row = all(view, 'tr').find(r => String(r.attrs['aria-label'] || '').startsWith('Open owning turn'));
assert.ok(row); row.events.click();
assert.equal(TAB, 'Turns'); assert.equal(TURN_DRILL, 0);
assert.ok(view.textContent.includes('selected call 1 owns highlighted turn 1'));
assert.ok(all(view, 'details').some(r => r.attrs.open != null));
setCostMode(MODE === 'api' ? 'real' : 'api');
assert.equal(TAB, 'Turns'); assert.equal(TOOL_TURN.turnIndex, 0);
TAB = 'Context'; abandonToolNavigation(); render();
assert.ok(view.textContent.includes('Context · window usage'));
assert.ok(EXTRAS.context.points.length);
location.hash = '#/s/w2'; resetScopeState(); render();
assert.equal(EXTRAS.id, 'w2'); assert.deepEqual(EXTRAS.turns, []);
assert.equal(EXTRAS.context, null); assert.equal(TOOL_DRILL, null);
assert.deepEqual(tabsFor(curScope()), ['Overview','Subagents']);
location.hash = '#/s/w1'; resetScopeState(); render();
assert.equal(EXTRAS.turns.length, 2);
delete DATA.sessionExtras; location.hash = '#/s/w2'; resetScopeState(); render();
assert.ok(view.textContent.includes('--include-details'));
assert.deepEqual(tabsFor(curScope()), ['Overview','Subagents']);
assert.equal(requests.length, 0);
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_execution_details_execute_shipped_javascript():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript execution detail check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    # Run the real renderers and event handlers, without page startup or live requests.
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    shipped += re.search(r"window.addEventListener\('popstate', e => \{.*?\n\}\);", source, re.S)[0]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + r"""
const make = (depth, real, api, tokens) => ({title:'same <img src=x onerror=alert(1)>', agent:'__proto__',
  model:'test/model', date:'2026-09-08T12:34:56Z', depth, real, api, tokens, tok:[1234,2345,3456,4000,4766,1000]});
const fixtures = [make(0, 10, 10, 1000), make(1, 2, 20, 2000), make(2, 8, 30, 7000),
  {...make(1, 0, 0, 0), title:'', agent:'', model:'', date:'', tok:[0,0,0,0,0,0]}];
const payload = {meta:{source:'test'}, workflows:[{id:'w1', date:'2026-09-08', tokens:999999, real:999, api:999}],
  nodes:{w1:fixtures}, models:{w1:[{model:'test/model', tokens:1000, tok:[1000,0,0,0,0,0]}]},
  whatif:{rates:{'test/model':[1,2,.1,.5,1], target:[2,3,.2,1,2]}}};
document.getElementById('opentab-data').textContent = JSON.stringify(payload);
"""
        + shipped
        + r"""
function render() { renderDetail(curScope(), []); }
const view = document.getElementById('view');
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
function text() { return view.textContent; }
function key(key, target) {
  const e = {key, target, preventDefault(){this.prevented=true}, stopPropagation(){this.stopped=true}};
  (target ? target.events.keydown : listeners.keydown)(e); return e;
}
function fields() {
  const dl = all(view, 'dl')[0], pairs = new Map();
  for (let i = 0; i < dl.children.length; i += 2) pairs.set(dl.children[i].textContent, dl.children[i+1].textContent);
  return pairs;
}
TAB = 'Subagents'; render();
assert.ok(text().includes('delegated executions34 executions including root'));
assert.ok(text().includes('direct / nested2 / 1'));
assert.ok(text().includes('max depth2'));
assert.ok(text().includes('50% of node cost'));
assert.ok(text().includes('90% of node tokens')); // Never the workflow's 999999 tokens.
let tables = all(view, 'table');
assert.equal(all(tables[0], 'tbody')[0].children.length, 2); // '__proto__' is a safe Map key.
let grid = tables[1];
all(grid, 'th').find(n => n.textContent === 'Cost').events.click();
grid = all(view, 'table')[1];
let rows = all(grid, 'tbody')[0].children;
assert.deepEqual(rows.map(r => r.children[0].textContent), ['1','3','2','4']);
assert.equal(rows[1].attrs.tabindex, '0');
PRICES.open = true;
assert.equal(key('Enter', rows[1]).prevented, undefined); assert.equal(NODE_DRILL, null);
PRICES.open = false;
key('ArrowDown', rows[0]); assert.equal(document.activeElement, rows[1]);
assert.equal(key('Tab', rows[1]).stopped, true);
assert.equal(key('Enter', rows[1]).prevented, true);
assert.equal(NODE_DRILL, 2); assert.equal(location.hash, '#/s/w1');
assert.ok(text().includes('Execution 3 of 4'));
assert.ok(text().includes('Title'));
assert.ok(text().includes('Received prompt not available in static reports.'));
assert.equal(requests.length, 0);
assert.equal(all(view, 'img').length, 0); // User title is a text node, never HTML.
let f = fields();
assert.equal(f.get('Uncached input'), '1,234'); assert.equal(f.get('Output'), '2,345');
assert.equal(f.get('Reasoning'), '3,456'); assert.equal(f.get('Cache read'), '4,000');
assert.equal(f.get('Cache write'), '4,766'); assert.equal(f.get('recorded total tokens'), '7,000');
assert.equal(f.get('1h cache write'), '1,000 (subset of cache write)');
assert.equal(f.get('cache hit'), '40% (read / (input + read + write))');
assert.equal(f.get('started'), '2026-09-08T12:34:56Z');
assert.equal(f.get('recorded cost'), '$8.00'); assert.equal(f.get('cost share'), '40% of all nodes');
assert.ok(text().includes('representative: an execution may use multiple models'));
SORT['t-s-nodes'] = {key:'tokens', desc:false};
key('$'); assert.equal(NODE_DRILL, 2);
f = fields(); assert.equal(f.get('API-equivalent cost'), '$30.00');
assert.equal(f.get('cost share'), '50% of all nodes');
WHATIF.model = 'target'; render();
assert.equal(NODE_DRILL, 2);
assert.equal(fields().get('compared at target'), money(whatifCost(fixtures[2].tok, WI_PRICE.get('target'))));
assert.equal(fields().get('API-equivalent cost'), '$30.00');
assert.equal(key('Escape').prevented, true); assert.equal(NODE_DRILL, null);
assert.equal(location.hash, '#/s/w1'); assert.ok(text().includes('TOTAL (list rates)'));
assert.ok(text().includes('node totals disagree with its message totals'));
rows = all(all(view, 'table')[1], 'tbody')[0].children;
assert.deepEqual(rows.map(r => r.children[0].textContent), ['4','1','2','3']);
rows[0].events.click(); assert.equal(NODE_DRILL, 3); // Empty title still has an identity.
assert.ok(text().includes('(untitled)'));
assert.equal(fields().get('cache hit'), '- (read / (input + read + write))');
all(view, 'button')[0].events.click(); assert.equal(NODE_DRILL, null);
openExecution(1); history.back(); assert.equal(NODE_DRILL, null);
openExecution(0); resetScopeState(); assert.equal(NODE_DRILL, null);
openExecution(1); history.back(); assert.equal(NODE_DRILL, null); // A reset/reload cannot resurrect an old drill.
MODE = 'real'; WHATIF.model = null;
DATA.nodes.w1 = fixtures.map(n => ({...n, real:0, api:0, tokens:0, tok:[0,0,0,0,0,0]}));
render(); assert.ok(text().includes('- of node cost')); assert.ok(text().includes('- of node tokens'));
assert.ok(!/NaN|Infinity/.test(text()));
DATA.nodes.w1 = []; render(); assert.ok(text().includes('no subagents in this session'));
delete DATA.nodes.w1; render(); assert.ok(text().includes('no subagents in this session'));
(async () => {
  const tick = () => new Promise(resolve => setImmediate(resolve));
  DATA.nodes.w1 = fixtures;
  META.serve = true; META.nodeSnapshot = 'snapshot & one'; META.demo = true;
  openExecution(1);
  assert.equal(requests.length, 0);
  assert.ok(text().includes('Received prompt not available in demo mode.'));
  META.demo = false; closeExecution(); render();
  assert.equal(requests.length, 0); // Live list rendering does not prefetch prompts.
  openExecution(1);
  assert.equal(requests.length, 1);
  assert.ok(text().includes('Loading received prompt...'));
  const first = requests[0], url = new URL(first.url, 'http://localhost');
  assert.equal(url.pathname, '/api/node-prompt');
  assert.deepEqual([...url.searchParams], [['session','w1'], ['node','1'], ['snapshot','snapshot & one']]);
  assert.equal(first.options.cache, 'no-store');
  const raw = '  First line\n\n\t<img src=x onerror=alert(1)>\n' + 'long-unbroken-text'.repeat(1000);
  first.resolve({ok:true, json:async () => ({text:raw})}); await tick();
  assert.equal(NODE_PROMPT.text, raw);
  assert.ok(all(view, 'div').some(n => n.className === 'prompt-full' && n.textContent === raw));
  assert.equal(all(view, 'img').length, 0);
  assert.ok(text().includes('not the complete system/context payload.'));
  key('$'); WHATIF.model = 'target'; render();
  assert.equal(requests.length, 1); // Pricing and re-rendering never reread the prompt.
  openExecution(2);
  assert.equal(first.options.signal.aborted, true);
  assert.equal(NODE_PROMPT.text, null); assert.ok(!text().includes(raw));
  const old = requests[1];
  openExecution(1); const newer = requests[2];
  old.resolve({ok:true, json:async () => ({text:'WRONG EXECUTION'})}); await tick();
  assert.equal(NODE_PROMPT.loading, true); assert.ok(!text().includes('WRONG EXECUTION'));
  closeExecution(); assert.equal(NODE_PROMPT, null); assert.equal(newer.options.signal.aborted, true);
  openExecution(1); const reopened = requests[3];
  newer.resolve({ok:true, json:async () => ({text:'OLD SAME SELECTION'})}); await tick();
  assert.equal(NODE_PROMPT.loading, true); // Same session/index/snapshot, but a different request.
  reopened.resolve({ok:true, json:async () => ({text:null})}); await tick();
  assert.ok(text().includes('Received prompt not available for this execution.'));
  assert.equal(NODE_PROMPT.text, null); // Never substitute the title.
  openExecution(2); const changedSnapshot = requests[4];
  META.nodeSnapshot = 'new snapshot';
  changedSnapshot.resolve({ok:true, json:async () => ({text:'OLD SNAPSHOT'})}); await tick();
  assert.equal(NODE_PROMPT.text, null); render(); assert.equal(NODE_PROMPT, null);
  openExecution(1); const changedSession = requests[5];
  location.hash = '#/s/other';
  changedSession.resolve({ok:true, json:async () => ({text:'OTHER SESSION'})}); await tick();
  assert.equal(NODE_PROMPT.text, null); resetScopeState(); assert.equal(NODE_PROMPT, null);
  location.hash = '#/s/w1'; TAB = 'Subagents';
  openExecution(1); const changedDemo = requests[6];
  META.demo = true;
  changedDemo.resolve({ok:true, json:async () => ({text:'SECRET IN DEMO'})}); await tick();
  assert.equal(NODE_PROMPT.text, null); render(); assert.equal(NODE_PROMPT, null);
  assert.ok(!text().includes('SECRET IN DEMO')); META.demo = false;
  openExecution(1); requests[7].reject(new Error('private backend path')); await tick();
  assert.ok(text().includes('Received prompt not available for this execution.'));
  assert.ok(!text().includes('private backend path'));
  openExecution(1); requests[8].resolve({ok:true, json:async () => ({text:null, error:'Page snapshot expired. Refresh the page.'})}); await tick();
  assert.ok(text().includes('Page snapshot expired. Refresh the page.'));
  openExecution(1); const changedTab = requests[9]; TAB = 'Turns'; render();
  assert.equal(NODE_PROMPT, null); assert.equal(NODE_DRILL, null);
  assert.equal(changedTab.options.signal.aborted, true);
  changedTab.resolve({ok:true, json:async () => ({text:'OLD TAB'})}); await tick();
  assert.equal(NODE_PROMPT, null);
})().catch(error => { console.error(error); process.exitCode = 1; });
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr

    assert ".prompt-full{white-space:pre-wrap;overflow-wrap:anywhere" in page._CSS


def test_web_prompt_charts_execute_shipped_javascript():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript chart check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + r"""
document.getElementById('opentab-data').textContent = JSON.stringify({
  meta:{source:'test'}, workflows:[], nodes:{}, models:{}});
"""
        + shipped
        + r"""
const make = (promptId, real, ctx, extra = {}) => ({promptId, real, api:real, ctx,
  time:'2026-09-09T12:00:00', model:'test/model', agent:'main', tokens:100, depth:0,
  tok:[40,20,10,20,10,4], promptTitle:promptId, promptFull:promptId, ...extra});
let turns = [make('a', 6, 90000), make('b', 4, 10000),
  make('b', 4, 20000, {tok:[0,100,0,0,0,0]}),
  make('b', 0, 0, {depth:1, agent:'explore', api:5, tok:[10,10,10,10,10,2]}),
  make('a', 2, 2000)];
const expiries = [{i:4, cause:'ttl', cost:2, idle:600, repaid:2000, ttl:300},
  {i:2, cause:'reasoning', cost:1, detail:'low to high', repaid:1000}];
let view;
function render() { view = turnsTable(turns, expiries); }
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
function chart() { return all(view, 'svg')[0]; }
function labels() { return all(chart(), 'text').map(n => n.textContent); }
function points() { return all(chart(), 'g').filter(n => n.attrs.class === 'turn-point'); }
function bars(point) { return all(point, 'rect').filter(n => n.attrs.class !== 'hit'); }
function promptRows() { return all(view, 'tr').filter(n => n.className === 'prompt-row rowlink'); }
function tips() { return points().map(p => all(p, 'title')[0].textContent); }
function togglePrice() {
  listeners.keydown({key:'$', target:{matches(){return false}}, preventDefault(){}});
}
MODE = 'real'; TURN_DRILL = null; render();
// Consecutive runs, not unique IDs: the repeated a remains prompt 3.
assert.equal(promptRows().length, 3);
assert.equal(points().length, 3);
assert.equal(all(chart(), 'title')[0].textContent, 'Cost by prompt');
assert.equal(chart().attrs.role, 'img');
assert.deepEqual(tips(), ['prompt 1\n$6.00', 'prompt 2\n$8.00', 'prompt 3\n$2.00']);
assert.deepEqual(promptRows().map(r => r.children.at(-2).textContent), ['$6.00', '$8.00', '$2.00']);
assert.ok(all(chart(), 'desc')[0].textContent.includes('peak prompt cost $8.00'));
assert.ok(labels().includes('peak prompt $8.00')); // Aggregate exceeds every individual call.
assert.ok(labels().includes('prompt 1') && labels().includes('prompt 3'));
assert.ok(!chart().textContent.includes('context'));
assert.deepEqual(points().map(p => bars(p)[0].attrs.height), [26.25, 35, 8.75]);
assert.ok(view.textContent.includes('context compacted before turn 2'));
assert.ok(view.textContent.includes('cache expired'));
assert.ok(view.textContent.includes('reasoning effort low to high'));
// Turn 3 runs inside prompt 2, so its effort switch nests under that prompt's row;
// the compaction on turn 2 opened prompt 2 and stays above it.
const order = all(view, 'tr').map(r => r.className === 'prompt-row rowlink' ? 'P' : r.textContent.includes('compacted before turn 2') ? 'C' : r.textContent.includes('reasoning effort') ? 'E' : '').filter(Boolean).join('');
assert.equal(order, 'PCPEP');
assert.ok(all(view, 'tr').find(r => r.textContent.includes('reasoning effort')).className.includes('nested'));
// Both SVG titles/descriptions and the actual pointer tooltip retain the values.
points()[1].events.mouseenter();
assert.equal(document.getElementById('tip').textContent, 'prompt 2\n$8.00');
points()[1].events.mouseleave();
assert.equal(document.getElementById('tip').hidden, true);
togglePrice();
assert.equal(MODE, 'api');
assert.equal(tips()[1], 'prompt 2\n$13.00');
assert.equal(promptRows()[1].children.at(-2).textContent, '$13.00');

// Open the second prompt through its real click handler, with global indices 2-4.
promptRows()[1].events.click();
assert.equal(TURN_DRILL, 1);
assert.ok(view.textContent.includes('Answering-turn usage for this prompt run, not the typed prompt size.'));
assert.ok(view.textContent.includes('Uncached input50'));
assert.ok(view.textContent.includes('Model output130'));
assert.ok(view.textContent.includes('Reasoning20'));
assert.ok(view.textContent.includes('Cache read30'));
assert.ok(view.textContent.includes('Cache write20'));
assert.ok(view.textContent.includes('1h cache write6 (subset of cache write)'));
assert.ok(view.textContent.includes('Categories sum to 250; recorded total is 300.'));
assert.ok(view.textContent.includes('Category sum250Recorded total300'));
let tokenDetails = all(view, 'details'); assert.equal(tokenDetails.length, 3);
assert.equal(tokenDetails[0].attrs.open, undefined);
let disclosureClick = {stopPropagation(){this.stopped=true}};
tokenDetails[0].events.click(disclosureClick); assert.equal(disclosureClick.stopped, true);
assert.equal(points().length, 3);
assert.equal(all(chart(), 'title')[0].textContent, 'Cost and context by turn');
assert.deepEqual(tips(), ['turn 2\n$4.00 · 10.0k context', 'turn 3\n$4.00 · 20.0k context',
  'turn 4\n$5.00 · subagent context']);
assert.ok(labels().includes('turn 2') && labels().includes('turn 4'));
assert.ok(!labels().includes('turn 1') && !labels().includes('turn 5'));
assert.ok(labels().includes('peak turn $5.00'));
assert.ok(labels().includes('peak context 20.0k')); // Not the outside prompt's 90k.
assert.deepEqual(all(all(view, 'table')[1], 'tbody')[0].children.map(r => r.children[0].textContent), ['2','3','4']);
assert.deepEqual(points().map(p => bars(p).map(b => b.attrs.height)), [[28,17.5],[28,35],[35]]);
const ctxHeights = points().slice(0, 2).map(p => bars(p)[1].attrs.height);
togglePrice();
assert.equal(TURN_DRILL, 1); // Reprice in place, never leave or select another prompt.
assert.ok(labels().includes('peak turn $4.00'));
assert.deepEqual(points().slice(0, 2).map(p => bars(p)[1].attrs.height), ctxHeights);
assert.deepEqual(points().map(p => bars(p).map(b => b.attrs.height)), [[35,17.5],[35,35],[]]);
tokenDetails = all(view, 'details');
tokenDetails[0].attrs.open = ''; tokenDetails[0].events.toggle();
togglePrice(); assert.notEqual(all(view, 'details')[0].attrs.open, undefined);
togglePrice();
assert.equal(tips()[2], 'turn 4\n$0.00 · subagent context');
assert.equal(all(chart(), 'desc')[0].textContent.includes('turn 1\n'), false);

// The later recurring id drills only its own run and keeps its global turn label.
all(view, 'button').find(b => b.textContent.includes('back to the prompts')).events.click();
assert.equal(TURN_DRILL, null);
promptRows()[2].events.click();
assert.equal(points().length, 1);
assert.equal(tips()[0], 'turn 5\n$2.00 · 2.0k context');
assert.ok(view.textContent.includes('Uncached input40')); // Repeated id uses only this run.
assert.ok(labels().includes('turn 5') && !labels().includes('turn 1'));

// A missing main-thread measurement is explicit when other calls have context.
turns[1].ctx = 0; TURN_DRILL = 1; render();
assert.equal(tips()[0], 'turn 2\n$4.00 · no context recorded');
// An all-subagent/no-context prompt keeps its cost chart, including zero-cost points.
turns = turns.map(t => ({...t, ctx:0, depth:1})); render();
assert.equal(all(chart(), 'title')[0].textContent, 'Cost by turn');
assert.ok(!labels().includes('context'));
assert.equal(points().length, 3);
assert.deepEqual(points().map(p => bars(p).length), [1,1,0]);
togglePrice();
assert.deepEqual(tips(), ['turn 2\n$4.00','turn 3\n$4.00','turn 4\n$5.00']);
assert.deepEqual(points().map(p => bars(p).length), [1,1,1]);
// Unsupported context on ordinary main-thread calls behaves the same way.
turns = turns.map(t => ({...t, depth:0, real:0, api:0})); render();
assert.equal(points().length, 3);
assert.ok(!chart().textContent.includes('context'));
assert.ok(labels().includes('peak turn $0.00'));
assert.ok(points().every(p => bars(p).length === 0));
assert.ok(!chart().textContent.includes('NaN'));
assert.equal(turnCostContextStrip([]), null);
turns = [make('zero', 0, 0, {tokens:0, tok:[0,0,0,0,0,0]})]; TURN_DRILL = 0; render();
assert.ok(view.textContent.includes('Uncached input0Model output0Reasoning0Cache read0Cache write0'));
assert.ok(!view.textContent.includes('Categories sum to'));
// Split tool shares are fractional and drift from the recorded total by far under a token.
const shares = [7684.833333333333, 2000.1, 0, 3308360.666666667, 0, 0];
turns = [make('split', 0, 0, {tokens:shares.reduce((a, b) => a + b) + 1e-8, tok:shares})]; render();
assert.ok(view.textContent.includes('Uncached input7,685Model output2,000Reasoning0Cache read3,308,361'));
assert.ok(view.textContent.includes('Category sum3,318,046Recorded total3,318,046'));
assert.ok(!view.textContent.includes('Categories sum to'));
turns = [make('old', 0, 0, {tok:undefined})]; render();
assert.ok(view.textContent.includes('Token categories unavailable.'));
TURN_DRILL = null; turns = []; render();
assert.equal(all(view, 'svg').length, 0);
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_model_and_harness_token_columns_execute_shipped_javascript():
    from opentab.web.report import _model_row

    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser accounting parity"
    row = _model_row(
        {
            "model_name": "test/model",
            "runs": 1,
            "cost": 1,
            "tokens_total": 9999,
            "input": 123,
            "output": 789,
            "reasoning": 456,
            "cache_read": 234,
            "cache_write": 345,
        }
    )
    assert row["input"] == 123 and row["reasoning"] == 456
    payload = {
        "meta": {"source": "test"},
        "workflows": [
            {"id": "a", "source": "OpenCode", "real": 1, "api": 2, "tokens": 9999},
            {"id": "b", "source": "Gemini", "real": 1, "api": 2, "tokens": 9999},
        ],
        "models": {"a": [row], "b": [row]},
        "nodes": {},
    }
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + "document.getElementById('opentab-data').textContent = "
        + json.dumps(json.dumps(payload))
        + ";\n"
        + shipped
        + r"""
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
const scope = DATA.workflows, models = modelAgg(scope);
scope[0].date = '2026-05-02 10:00:00';
scope[1].date = '2026-05-03 10:00:00';
const dayScope = {kind: 'd', day: '2026-05-03'};
assert.deepEqual(tabsFor(dayScope), ['Overview', 'Models', 'Projects', 'Sessions']);
assert.deepEqual(scopeWorkflows(dayScope).map(w => w.id), ['b']);
assert.equal(modelAgg(scopeWorkflows(dayScope))[0].input, 123);
assert.equal(models[0].input, 246);
assert.equal(models[0].reasoning, 912);
for (const view of [modelsTable('models', scope.flatMap(w => DATA.models[w.id])), sourcesTable('sources', scope)]) {
  const head = all(view, 'thead')[0].textContent;
  assert.ok(head.includes('Input') && head.includes('Reason'));
  assert.ok(!view.textContent.includes('NaN'));
  const total = all(view, 'tfoot')[0].textContent;
  assert.ok(total.includes('246') && total.includes('912'));
}
const session = modelsTable('session', DATA.models.a);
assert.ok(all(session, 'tbody')[0].textContent.includes('123'));
assert.ok(all(session, 'tbody')[0].textContent.includes('456'));
MODE = 'api';
assert.equal(modelAgg(scope)[0].input, 246);
assert.equal(sourceRows(scope)[0].input, 123);
DATA.models.b = [];
assert.equal(sourceRows(scope)[1].input, null);
assert.equal(tokenTotals(sourceRows(scope)).input, '-');
DATA.models.a[0].reasoning = 0;
assert.ok(!tokenColumns(modelAgg(scope)).some(c => c.key === 'reasoning'));
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_harness_browse_executes_shipped_javascript():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    source = page._JS

    def between(start, end):
        return source[source.index(start) : source.index(end, source.index(start))]

    shipped = "\n".join(
        [
            between("function groupBy(", "function scopeStats("),
            between("function sourceRows(", "function machineRows("),
            between("function modelAgg(", "// Shared with pricing.model_matches"),
            between("function msubFilter(", "const MMETA"),
            between("function go(", "function isoToday("),
            between("function filterRange(", "function applyRange("),
            between("function setBrowse(", "function scopeWorkflows("),
            between("function scopeWorkflows(", "// Keep per-scope tab order"),
            between("function tabsFor(", "function sideRow("),
            between("function sidebarList(", "document.addEventListener('keydown'"),
            between("function openSession(", "// Navigation and range changes"),
        ]
    )
    harness = (
        r"""
const META={source:'fallback',machines:true,combined:true};
const tagsOn=()=>false;
const DATA={models:{}};
const ALL_W=[
  {id:'a',source:'Claude & /',machine:'desk',project:'/p/one',date:'2026-08-02',real:2,api:20,tokens:20},
  {id:'b',source:'Claude & /',machine:'laptop',project:'/p/two',date:'2026-08-03',real:3,api:30,tokens:30},
  {id:'c',source:'Codex',machine:'desk',project:'/p/one',date:'2026-08-04',real:5,api:50,tokens:50},
  {id:'old',source:'Codex',machine:'desk',project:'/p/old',date:'2025-01-01',real:99,api:990,tokens:990}
];
let MODE='real', RANGE={kind:'since',since:'2026-08-01',until:'2026-08-31'};
const cost=w=>MODE==='api'?w.api:w.real;
const sum=(rows,f)=>rows.reduce((a,r)=>a+f(r),0);
let location={hash:'#/h/Claude%20%26%20%2F'};
let W, BROWSE='time', FOCUS='months', TAB='Overview', MSUB=null, RETURN=null;
let FILTER='', EXTRAS={id:null,loading:false,turns:[],tools:[],context:null};
function render(){}
function machineRows(){return []} function projectRows(){return []}
function distinctYears(){return []} function scopeYear(){return null}
function monthRows(){return []} function dayRows(){return []}
const MMETA={};
"""
        + shipped
        + r"""
W=filterRange(ALL_W);
const escaped=curScope();
const scoped=scopeWorkflows(escaped);
MSUB={dim:'machine',value:'desk'};
const machineScoped=msubFilter(scoped);
MSUB=null;
const aggregates=sourceRows(W).sort((a,b)=>a.source.localeCompare(b.source));
const tabs=tabsFor(escaped);
BROWSE='harnesses'; FOCUS='harnesses';
const list=sidebarList(escaped);
list.rows[0].go(); const allRoute=location.hash; const allScope=curScope();
list.rows[1].go(); const firstRoute=location.hash;
location.hash='#/p/%2Fp%2Fone'; setBrowse('harnesses'); const modeRoute=location.hash;
location.hash='#/h/Claude%20%26%20%2F'; openSession('a');
console.log(JSON.stringify({escaped, scoped:scoped.map(w=>w.id), machineScoped:machineScoped.map(w=>w.id),
  aggregates:aggregates.map(r=>[r.source,r.cost,r.sessions]), tabs, listSize:list.rows.length,
  allRoute, allKind:allScope.kind, firstRoute, modeRoute, sessionRoute:location.hash,
  sessionReturn:RETURN && RETURN.from}));
"""
    )
    result = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    actual = json.loads(result.stdout)
    assert actual == {
        "escaped": {"kind": "h", "source": "Claude & /"},
        "scoped": ["a", "b"],
        "machineScoped": ["a"],
        "aggregates": [["Claude & /", 5, 2], ["Codex", 5, 1]],
        "tabs": ["Overview", "Machines", "Models", "Projects", "Sessions"],
        "listSize": 3,
        "allRoute": "#/h/",
        "allKind": "H",
        "firstRoute": "#/h/Claude%20%26%20%2F",
        "modeRoute": "#/h/",
        "sessionRoute": "#/s/a",
        "sessionReturn": "#/h/Claude%20%26%20%2F",
    }


def test_whats_new_keyboard_ownership_and_focus_execute_in_shipped_javascript():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    start = source.index("document.addEventListener('keydown', e => {")
    end = source.index("\n});\n\nfunction render", start) + len("\n});")
    handler = source[start:end]
    harness = (
        r"""
let handler;
const close = {name:'close', focus(){document.activeElement=this}, matches(){return false}};
const link = {name:'link', focus(){document.activeElement=this}, matches(){return false}};
const body = {clientHeight:100, scrollHeight:500, scrollBy(){}, scrollTo(){}};
const document = {
  activeElement: close,
  addEventListener(type, fn){if(type === 'keydown') handler=fn},
  querySelector(sel){return sel.includes('.wn-scroll') ? body : null},
  querySelectorAll(){return [close, link]},
  getElementById(){return null},
};
let STARTUP_WARNINGS=[], WHATS_NEW_OPEN=false, THEMEPICK=false;
let WHATIF={open:false,i:0}, PRICES={open:false}, TRENDS={open:false}, RANGE={pick:false}, TAGPICK=null;
let HOME={open:false, retHash:null}; function openHome(){}
let META={demo:false}, BROWSE='time', FOCUS='', TAB='', MODE='real', MSUB=null, TURN_DRILL=null, RETURN=null, W=[];
let TRACE=null;
let opened=0, closed=0;
function openWhatsNew(){opened++;WHATS_NEW_OPEN=true}
function closeWhatsNew(){closed++;WHATS_NEW_OPEN=false}
let historySteps=[];
function stepWhatsNew(step, focusAction){historySteps.push([step,focusAction])}
function closeTheme(){} function closeWhatif(){} function closePrices(){} function closeTrends(){}
function closeRange(){} function closeStartupWarning(){} function whatifShown(){return []}
function stepWhatif(){} function whatifFlip(){} function armWhatif(){} function openTheme(){}
function renderPrices(){} function renderTrends(){} function stepTrend(){} function openPrices(){}
function curScope(){return {}} function tabsFor(){return []} function openTrends(){} function openRange(){}
function applyRange(){} function sidebarList(){return null}
function focusOrder(){return BROWSE === 'harnesses' ? ['harnesses'] : []}
function render(){} function clearMsub(){} function go(){} function distinctYears(){return []}
function toggleWhatif(){} function setBrowse(){}
"""
        + handler
        + r"""
function event(key,target=close,shiftKey=false){
  const e={key,target,shiftKey,metaKey:false,ctrlKey:false,altKey:false,prevented:false,
    preventDefault(){this.prevented=true}};
  handler(e); return e;
}
const result={};
WHATS_NEW_OPEN=true; document.activeElement=close; result.tab=event('Tab');
result.tabFocus=document.activeElement.name;
result.shiftTab=event('Tab',link,true); result.shiftTabFocus=document.activeElement.name;
result.nativeEnter=event('Enter',link);
result.nativeSpace=event(' ',link);
result.swallowed=event('x',close);
event('l',close); event('ArrowRight',close);
event('h',close); event('ArrowLeft',close);
WHATS_NEW_OPEN=false; THEMEPICK=true; result.themeW=event('W'); THEMEPICK=false;
RANGE.pick=true; result.rangeW=event('W'); RANGE.pick=false;
WHATIF.open=true; result.whatifW=event('W'); WHATIF.open=false;
const editable={matches(sel){return sel.includes('[contenteditable]')}};
result.editableW=event('W',editable);
BROWSE='harnesses'; FOCUS='months'; result.digit=event('1'); result.digitFocus=FOCUS;
console.log(JSON.stringify({opened, tab:result.tab.prevented, tabFocus:result.tabFocus,
  shiftTab:result.shiftTab.prevented, shiftTabFocus:result.shiftTabFocus,
  nativeEnter:result.nativeEnter.prevented, nativeSpace:result.nativeSpace.prevented,
  swallowed:result.swallowed.prevented, historySteps,
  themeW:result.themeW.prevented, rangeW:result.rangeW.prevented,
  whatifW:result.whatifW.prevented, editableW:result.editableW.prevented,
  digit:result.digit.prevented, digitFocus:result.digitFocus}));
"""
    )
    result = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    behavior = json.loads(result.stdout)
    assert behavior == {
        "opened": 0,
        "tab": True,
        "tabFocus": "link",
        "shiftTab": True,
        "shiftTabFocus": "close",
        "nativeEnter": False,
        "nativeSpace": False,
        "swallowed": True,
        "historySteps": [[1, "older"], [1, "older"], [-1, "newer"], [-1, "newer"]],
        "themeW": True,
        "rangeW": True,
        "whatifW": True,
        "editableW": False,
        "digit": True,
        "digitFocus": "harnesses",
    }


def test_whats_new_javascript_history_stops_at_bounds_and_requests_focus():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    start = source.index("function stepWhatsNew(step, focusAction) {")
    end = source.index("\nfunction whatsNewNav()", start)
    function = source[start:end]
    harness = (
        "const WHATS_NEW={releases:[{version:'3'},{version:'2'},{version:'1'}]};"
        "let WHATS_NEW_INDEX=0,calls=[];function renderWhatsNew(f){calls.push(f);}\n"
        + function
        + "\nstepWhatsNew(-1,'newer');stepWhatsNew(1,'older');stepWhatsNew(9,'older');"
        "stepWhatsNew(1,'older');stepWhatsNew(-1,'newer');"
        "console.log(JSON.stringify({index:WHATS_NEW_INDEX,calls}));"
    )
    result = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"index": 1, "calls": ["older", "older", "newer"]}


def _js_whatif_cost(tok, rates):
    # The page's whatifCost(), transcribed: the client mirrors pricing.api_equivalent_cost
    # over a [input, output, reasoning, cacheRead, cacheWrite, cacheWrite1h] split, priced
    # with (input, output, cacheRead, cacheWrite, cacheWrite1h, reasoning). Written out here so the
    # serialized numbers can be repriced exactly the way the page reprices them -- and so a
    # drift between the two formulas fails a test.
    #
    # The trailing token is the 1h-TTL SUBSET of cacheWrite, billed by REPLACEMENT (those
    # tokens leave the 5m bucket), never by addition -- adding would double-bill them.
    inp, out, reason, cr, cw = tok[:5]
    cw1h = tok[5] if len(tok) > 5 else 0
    ir, orr, crr, cwr = rates[:4]
    cwr1h = rates[4] if len(rates) > 4 else cwr
    rr = rates[5] if len(rates) > 5 else orr
    long = min(max(cw1h, 0), cw)
    write = (cw - long) * cwr + long * cwr1h
    return (inp * ir + out * orr + reason * rr + cr * crr + write) / 1e6


def _js_whatif_totals(payload, session_id, target):
    # The page's whatifTotals(), transcribed: both sides off the session's PER-MODEL rows,
    # both at list rates -- your models (each at its own) vs all of it at the target.
    rows = payload["models"].get(session_id) or []
    if not rows:
        return None
    rates = payload["whatif"]["rates"]
    # six slots: zip() would otherwise truncate the 1h subset off every row
    actual, tot = 0.0, [0, 0, 0, 0, 0, 0]
    for r in rows:
        actual += _js_whatif_cost(r["tok"], rates[r["model"]])
        tot = [a + b for a, b in zip(tot, r["tok"])]
    return actual, _js_whatif_cost(tot, rates[target])


def test_web_payload_ships_the_whatif_ingredients():
    with tempfile.TemporaryDirectory() as tmp:
        payload = ot.build_payload(_whatif_db(tmp))
    root, kid = payload["nodes"]["root"]
    assert root["tok"] == [1_000_000, 0, 0, 0, 0, 0]  # [in,out,reasoning,cacheR,cacheW,cacheW1h]
    assert kid["tok"] == [2_000_000, 0, 0, 0, 0, 0]
    # The session's model rows carry the FULL split too -- without input/reasoning the
    # page could not compute the exact per-model baseline at all.
    by_model = {m["model"]: m["tok"] for m in payload["models"]["root"]}
    assert by_model["anthropic/claude-opus-4.5"] == [1_000_000, 0, 0, 0, 0, 0]
    assert by_model["anthropic/claude-haiku-4.5"] == [2_000_000, 0, 0, 0, 0, 0]
    models = payload["whatif"]["models"]
    # The picker's rows: models actually used, most-used first (the haiku subagent burned
    # 2M tokens, the opus root 1M), each with its four list rates in $/M.
    assert [m["model"] for m in models] == [
        "anthropic/claude-haiku-4.5",
        "anthropic/claude-opus-4.5",
    ]
    assert [m["tokens"] for m in models] == [2_000_000, 1_000_000]
    for m in models:
        # Six rates, not four: the catalog's (input, output, cacheRead, cacheWrite), the
        # DERIVED 1h-TTL write rate, which models.dev does not carry, and the reasoning
        # rate (output unless the card publishes its own). whatifCost needs both to bill
        # the `tok` split's long-write and reasoning subsets.
        assert m["price"] == [round(float(v), 6) for v in ot.model_price(m["model"])] + [
            round(ot.cache_write_1h_price(m["model"]), 6),
            round(ot.reasoning_price(m["model"]), 6),
        ]
        assert len(m["price"]) == 6 and m["price"][0] > 0
        assert m["price"][5] == m["price"][1]  # Claude publishes no separate reasoning rate
        assert m["price"][4] == round(2.0 * m["price"][0], 6)  # 1h write == 2.00x input
    # ...and a rate card for every model used, armable or not: the baseline prices each
    # model's tokens at its own rates, so a model you cannot arm still has to be counted.
    assert set(payload["whatif"]["rates"]) == set(by_model)


def test_web_payload_ships_the_whatif_catalog_tier():
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp)
        payload = ot.build_payload(app)
        catalog = payload["whatif"]["catalog"]
        expected = app.whatif_catalog_candidates()
    assert [c["m"] for c in catalog] == [name for name, _eff, _approx in expected]
    assert len(catalog) > 100  # the whole catalog, not just the two used models
    for c in catalog[:50]:
        assert c["p"] == [round(float(v), 6) for v in ot.model_price(c["m"])] + [
            round(ot.cache_write_1h_price(c["m"]), 6),
            round(ot.reasoning_price(c["m"]), 6),
        ]  # the derived 1h-TTL write and reasoning rates ride last, so arming a catalog row prices
        # long writes exactly the way arming a used model does
        assert set(c) == {"m", "p"}  # slim on purpose: ~1.5k rows ride in every payload
    # A catalog target the data never used still reprices client-side: whatifTotals
    # reads one rate map, into which the catalog rates pre-merge on load (mirrored
    # here), so _js_whatif_totals works with an unused target armed.
    rates = dict(payload["whatif"]["rates"])
    for c in catalog:
        rates.setdefault(c["m"], c["p"])
    unused = next(c["m"] for c in catalog if c["m"] not in payload["whatif"]["rates"])
    merged = dict(payload, whatif=dict(payload["whatif"], rates=rates))
    js_actual, js_whatif = _js_whatif_totals(merged, "root", unused)
    assert js_actual > 0 and js_whatif >= 0


def test_web_whatif_reprices_the_serialized_tokens_to_the_tui_figure():
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp)
        payload = ot.build_payload(app)
        target = "anthropic/claude-opus-4.5"
        js_actual, js_whatif = _js_whatif_totals(payload, "root", target)

        app.select_whatif_model(target)
        wf = next(w for w in app.loaded if w.id == "root")
        tui_actual, tui_whatif = app.whatif_session_totals(wf)
        assert abs(js_actual - tui_actual) < 1e-9
        assert abs(js_whatif - tui_whatif) < 1e-9
        # The per-node What-if column is the node's own tokens at the target's rates, and
        # those sum to the session's counterfactual.
        rates = payload["whatif"]["rates"][target]
        nodes = [_js_whatif_cost(n["tok"], rates) for n in payload["nodes"]["root"]]
        assert abs(nodes[0] - ot.api_equivalent_cost(target, 1_000_000, 0, 0, 0, 0)) < 1e-9
        assert abs(nodes[1] - ot.api_equivalent_cost(target, 2_000_000, 0, 0, 0, 0)) < 1e-9
        assert abs(sum(nodes) - tui_whatif) < 1e-9


def test_web_whatif_baseline_is_the_exact_per_model_list_price():
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp, costs=(1.5, 0.44))
        payload = ot.build_payload(app)
        target = "anthropic/claude-opus-4.5"
        js_actual, _js_whatif = _js_whatif_totals(payload, "root", target)
        nodes = payload["nodes"]["root"]
        assert sum(n["real"] for n in nodes) == 1.94  # what was recorded...
        assert abs(js_actual - 1.94) > 1  # ...and NOT what the comparison uses
        app.select_whatif_model(target)
        assert abs(js_actual - _whatif_baseline(app, "root")) < 1e-9
    js = _js_source()
    assert "const rows = DATA.models[id];" in js  # per-model rows, not DATA.nodes
    assert "wiBase" not in js  # the node-cost baseline is gone
    # The drift guard on the JS formula. Cache write is now split by TTL -- the 1h subset
    # by REPLACEMENT, so those tokens leave the 5m bucket instead of being billed twice.
    assert "const write = (cw - long) * cwr + long * (cwr1h || cwr);" in js
    assert "return (inp * ir + out * orr + reason * (rr ?? orr) + cr * crr + write) / 1e6;" in js
    assert "const long = Math.min(Math.max(cw1h || 0, 0), cw || 0);" in js
    # One shared reducer behind both panes (tree TOTAL + Overview summary), so they cannot
    # drift, and no per-node Δ column any more (a node's baseline isn't computable).
    assert js.count("function whatifTotals(") == 1
    assert "label: 'Δ'" not in js


def test_web_whatif_answers_for_a_solo_session_with_no_nodes():
    with tempfile.TemporaryDirectory() as tmp:
        # A solo (subscription) session on Opus, plus an unrelated Haiku one -- so Haiku
        # is an armable target even though this session never used it.
        sessions = [
            ("root", None, "Solo", "/tmp/p", 1760000000000, 0, 1_000_000),
            ("other", None, "Other", "/tmp/p", 1760000001000, 0, 1_000_000),
        ]
        messages = [
            _whatif_msg("root", "anthropic", "claude-opus-4.5", 0, 1_000_000),
            _whatif_msg("other", "anthropic", "claude-haiku-4.5", 0, 1_000_000),
        ]
        payload = ot.build_payload(_whatif_app(tmp, sessions, messages))
    assert payload["nodes"] == {}  # no tree, no nodes shipped -- for either session
    assert payload["models"]["root"][0]["tok"] == [1_000_000, 0, 0, 0, 0, 0]
    assert [m["model"] for m in payload["whatif"]["models"]] == [  # ...and both targets
        "anthropic/claude-haiku-4.5",
        "anthropic/claude-opus-4.5",
    ]
    actual, whatif = _js_whatif_totals(payload, "root", "anthropic/claude-haiku-4.5")
    assert actual > 0 and whatif > 0  # $0 recorded, but both sides priced at list rates
    assert whatif < actual  # haiku is cheaper than the opus that ran it


def test_web_page_matches_models_through_one_shared_rule():
    js = _js_source()
    assert js.count("function modelMatches(") == 1  # exactly one matcher, not two
    assert "rows = rows.filter(r => modelMatches(PRICES.q, r.model, r.routes, r.familyLabel))" in js
    assert "return modelMatches(WHATIF.q, bare, route ? [route] : [], '');" in js
    assert "fz(q, rt)" not in js  # the route-subsequence false-positive machine is gone
    assert "const subseq" not in js  # ...and so is the id one
    assert "anchoredFuzzy(qq, dashDots(model || ''))" in js  # ids: word-anchored fuzzy
    assert "fields.some(f => f.includes(qq))" in js  # routes/labels: substring


def test_web_whatif_target_is_transient_and_app_wide_costs_never_move():
    js = _js_source()
    keys = set(re.findall(r"localStorage\.setItem\('([^']+)'", js))
    assert keys == {
        "opentab-theme",
        "opentab-pins",
        "opentab-home-layout-seen",
    }  # nothing what-if shaped
    assert "let WHATIF = { model: null, open: false, q: '', i: 0, cat: false };" in js
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp)
        before = sum(w.total_cost for w in app.loaded)
        app.select_whatif_model("anthropic/claude-opus-4.5")
        payload = ot.build_payload(app)
        assert sum(w.total_cost for w in app.loaded) == before
        # ...and the serialized rollups are the same numbers with a target armed.
        assert [w["real"] for w in payload["workflows"]] == [1.94]


def test_web_report_server_serves_page_extras_and_404():
    import threading
    import urllib.error
    import urllib.request

    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    server = report.ReportServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode("utf-8")
        assert 'id="opentab-data"' in page
        assert '"serve":true' in page  # the served page knows the extras exist
        extras = json.loads(urllib.request.urlopen(base + "/api/session/w1").read().decode("utf-8"))
        # FakeStore: no turns/tools support, and no turns means no context curve
        assert extras == {
            "turns": [],
            "tools": [],
            "toolCalls": [],
            "context": None,
            "expiries": [],
            "client": "",
        }
        try:
            urllib.request.urlopen(base + "/nope")
            raise AssertionError("expected a 404")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    finally:
        server.shutdown()
        server.server_close()
    thread.join(timeout=5)


def test_web_node_prompt_endpoint_is_lazy_private_and_snapshot_bound():
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request
    from unittest.mock import Mock, PropertyMock, patch

    w = workflow("w / & 1", "2026-05-01 10:00:00")
    w.subagents = 1
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    store = NodesFakeStore([w])
    app = ot.App(store, args)
    prompt = "  Private child task\n\n\t</script><img src=x>\n" + "full text " * 1000
    # The App/store implementation is owned separately; exercise the web contract.
    reader = Mock(return_value=prompt)
    app.read_node_prompt = reader
    server = report.ReportServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(query):
        response = urllib.request.urlopen(base + "/api/node-prompt?" + query)
        assert response.headers["Cache-Control"] == "no-store"
        return json.loads(response.read())

    def query(snapshot, node="1", session=w.id):
        return urllib.parse.urlencode({"session": session, "node": node, "snapshot": snapshot})

    try:
        assert get(query("not-yet-generated"))["text"] is None
        assert server._node_snapshot is None
        static = ot.build_payload(app)
        assert "nodeSnapshot" not in static["meta"]
        extras = ot.session_extras(app, w.id)
        app.prefetch_session_data(w.id)
        page = urllib.request.urlopen(base + "/").read().decode()
        snapshot = server._node_snapshot
        assert snapshot and f'"nodeSnapshot":"{snapshot}"' in page
        assert server.page() == page and server._node_snapshot == snapshot
        for blob in (json.dumps(static), json.dumps(extras), page):
            assert "Private child task" not in blob and "ses_sub" not in blob
        reader.assert_not_called()
        # Payload and endpoint must share one memoized sequence, even if the store changes.
        with patch.object(store, "workflow_nodes", side_effect=AssertionError("must use snapshot")):
            assert get(query(snapshot)) == {"text": prompt}
        reader.assert_called_once_with(w.id, app.session_node_rows(w.id)[1])
        assert reader.call_args.args[1]["id"] == "ses_sub"
        reader.reset_mock()
        for invalid in (
            "",
            query("stale"),
            query(snapshot, "-1"),
            query(snapshot, "1.0"),
            query(snapshot, ""),
            query(snapshot, "99999999999999999999999"),
            query(snapshot, "ses_sub"),
            query(snapshot, session="missing"),
            query(snapshot, session=""),
            query(snapshot) + "&node=0",
        ):
            assert get(invalid)["text"] is None
        with patch.object(
            type(app), "all_workflows", new_callable=PropertyMock, return_value=[w, w]
        ):
            assert get(query(snapshot))["text"] is None
        with patch.object(app, "session_node_rows", side_effect=AssertionError("no demo reads")):
            store.demo = True
            assert get(query(snapshot))["text"] is None
            store.demo = False
        reader.assert_not_called()
        req = urllib.request.Request(
            base + "/api/node-prompt?" + query(snapshot), headers={"Host": "evil.example.com"}
        )
        try:
            urllib.request.urlopen(req)
            raise AssertionError("expected Host rejection")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        reader.assert_not_called()
        reader.return_value = None
        assert get(query(snapshot)) == {"text": None}
        reader.side_effect = RuntimeError("private backend path /raw/node-id")
        assert get(query(snapshot)) == {"text": None, "error": "Received prompt not available."}
        reader.reset_mock(side_effect=True)
        # Invalidation rejects the old ordinal before resolving any node or reading content.
        urllib.request.urlopen(
            urllib.request.Request(
                base + "/api/reload",
                data=b"",
                method="POST",
                headers={"Content-Type": "application/json"},
            )
        ).read()
        assert server._page is None and server._node_snapshot is None
        with patch.object(app, "session_node_rows", side_effect=AssertionError("stale index")):
            assert get(query(snapshot))["text"] is None
        reader.assert_not_called()
        urllib.request.urlopen(base + "/").read()
        assert server._node_snapshot and server._node_snapshot != snapshot
        assert get(query(snapshot))["text"] is None
        # Returned prompt data never becomes part of the cached page or static export.
        assert "Private child task" not in server.page()
        assert "Private child task" not in json.dumps(ot.build_payload(app))
        with patch.object(app, "refresh_machines_now", return_value=[]):
            server.refresh_machine("example")
        assert server._page is None and server._node_snapshot is None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_web_server_is_hardened_against_csrf_and_dns_rebinding():
    import threading
    import urllib.error
    import urllib.request

    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    server = report.ReportServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # Every response carries the lockdown headers (self-contained page: inline
        # JS/CSS, data: favicon, fetch back to this server only).
        # Drain the page: the single-threaded server blocks in sendall once an unread
        # body (~880 kB) outgrows the loopback buffers, and every later request hangs.
        with urllib.request.urlopen(base + "/") as resp:
            resp.read()
        csp = resp.headers["Content-Security-Policy"]
        assert csp.startswith("default-src 'none'")
        assert "connect-src 'self'" in csp and "img-src data:" in csp
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        # Reload mutates state, so it is POST-only: a GET (fireable cross-origin
        # by any webpage) gets a 405 and does not touch the stores.
        try:
            urllib.request.urlopen(base + "/api/reload")
            raise AssertionError("expected a 405")
        except urllib.error.HTTPError as exc:
            assert exc.code == 405
        req = urllib.request.Request(
            base + "/api/reload",
            data=b"",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": base},
        )
        assert json.loads(urllib.request.urlopen(req).read().decode("utf-8")) == {"ok": True}
        from unittest.mock import patch

        with patch.object(server, "reload") as reload, patch.object(
            server, "refresh_machine"
        ) as refresh:
            for endpoint in ("reload", "refresh"):
                for headers, status in (
                    ({"Content-Type": "text/plain"}, 415),
                    ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
                    ({"Content-Type": "application/json", "Origin": "https://evil.example"}, 403),
                    ({"Content-Type": "application/json", "Origin": "null"}, 403),
                    ({"Content-Type": "application/json", "Origin": base + "0"}, 403),
                    ({"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}, 403),
                ):
                    req = urllib.request.Request(
                        base + "/api/" + endpoint, data=b'{"machine":"server"}', headers=headers
                    )
                    try:
                        urllib.request.urlopen(req)
                        raise AssertionError("cross-origin or simple POST accepted")
                    except urllib.error.HTTPError as exc:
                        assert exc.code == status
            reload.assert_not_called()
            refresh.assert_not_called()
        # DNS rebinding: a foreign Host header is rejected on a loopback bind...
        req = urllib.request.Request(base + "/", headers={"Host": "evil.example.com"})
        try:
            urllib.request.urlopen(req)
            raise AssertionError("expected a 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        # ...while every local spelling passes, with or without the port.
        for host in ("localhost", f"localhost:{port}", "127.0.0.1", f"[::1]:{port}"):
            req = urllib.request.Request(base + "/", headers={"Host": host})
            with urllib.request.urlopen(req) as response:
                assert response.status == 200
                response.read()
    finally:
        server.shutdown()
        server.server_close()
    thread.join(timeout=5)


def test_serve_command_runs_serve_forever_off_the_main_thread():
    import threading
    import types

    class FakeServer:
        def __init__(self, address, app, *, allow_raw_content=False):
            self.allow_raw_content = allow_raw_content
            self.server_address = (address[0], 8765)
            self.events = []
            self.serve_on_main = None

        def page(self):
            self.events.append("page")

        def serve_forever(self):
            self.serve_on_main = threading.current_thread() is threading.main_thread()
            self.events.append("serve")  # returns at once -> the join loop then exits

        def shutdown(self):
            self.events.append("shutdown")

        def server_close(self):
            self.events.append("close")

    made = {}
    real = report.ReportServer
    report.ReportServer = lambda address, app, **kwargs: made.setdefault(
        "s", FakeServer(address, app, **kwargs)
    )
    try:
        args = types.SimpleNamespace(bind="127.0.0.1", port=0, web=False)
        rc = report.serve_command(app_with([workflow("w1", "2026-05-01 10:00:00")]), args)
    finally:
        report.ReportServer = real
    server = made["s"]
    assert rc == 0
    assert server.serve_on_main is False  # never the foreground / main thread
    assert "serve" in server.events
    assert server.events[-2:] == ["shutdown", "close"]  # always torn down


def test_web_open_report_opens_a_browser_and_survives_a_headless_box():
    import webbrowser

    calls = []
    real_open = webbrowser.open

    def fake_open(url, new=0, autoraise=True):
        calls.append((url, new))
        return True

    def boom(*a, **k):
        raise webbrowser.Error("no browser found")

    webbrowser.open = fake_open
    try:
        assert report.open_report("http://localhost:8321/") is True
        assert calls == [("http://localhost:8321/", 2)]  # new=2 -> a new tab
        webbrowser.open = boom
        assert report.open_report("http://localhost:8321/") is False
    finally:
        webbrowser.open = real_open


def test_web_payload_carries_machine_and_the_fleet_flag():
    w1 = workflow("a", "2026-05-01 10:00:00", cost=1.0)
    w1.machine = "laptop"
    w2 = workflow("b", "2026-05-02 10:00:00", cost=2.0)
    w2.machine = "server"
    payload = ot.build_payload(app_with([w1, w2]))
    assert payload["meta"]["machines"] is True
    assert {row["machine"] for row in payload["workflows"]} == {"laptop", "server"}
    # A non-fleet view sets the flag off, so the page grows no Machine column/tab.
    plain = ot.build_payload(app_with([workflow("a", "2026-05-01 10:00:00")]))
    assert plain["meta"]["machines"] is False


def test_web_payload_carries_machine_meta_for_the_machines_mode():
    from tests._support import fleet_app

    app = fleet_app(
        {
            "laptop": [workflow("a", "2026-05-01 10:00:00")],
            "server": [workflow("b", "2026-05-02 10:00:00")],
        }
    )
    app._refresh_backend = lambda keys: []
    mm = ot.build_payload(app)["machineMeta"]
    assert mm["laptop"]["live"] is True and mm["laptop"]["refreshable"] is False
    assert mm["server"]["live"] is False
    assert mm["server"]["refreshable"] is True  # a pulled box with a remotes key
    assert mm["server"]["exportedAt"].startswith("2026") and mm["server"]["version"] == "1.6.0"
    # Off the fleet view the Machines mode still renders this one box, so it needs its
    # entry -- without one the page would draw the box you're on as a pulled summary.
    solo = app_with([workflow("a", "2026-05-01 10:00:00")])
    payload = ot.build_payload(solo)
    assert payload["meta"]["machines"] is False  # ...but no fleet: no Machine column/tab
    assert payload["machineMeta"] == {
        solo.local_machine_name: {
            "live": True,
            "exportedAt": "",
            "version": "",
            "refreshable": False,
        }
    }
    # Every workflow row carries a real machine label, so the page groups them into it.
    assert {w["machine"] for w in payload["workflows"]} == {solo.local_machine_name}
    # Regression (Codex): "not a fleet" is not "no machine metadata". A remote source
    # with ONE pulled box also has machines_present False, but it does carry that box's
    # pull timestamp/version -- which must not be replaced by a local-live entry (the
    # page would then lose the ↻ re-pull button and the "pulled 2h ago" line).
    one_pulled = fleet_app({"server": [workflow("b", "2026-05-02 10:00:00")]}, meta=None)
    one_pulled.store.machine_meta = {
        "server": {
            "live": False,
            "exported_at": "2026-07-18T09:00:00+00:00",
            "opentab_version": "1.6.0",
            "key": "server",
        }
    }
    one_pulled._refresh_backend = lambda keys: []
    mm = ot.build_payload(one_pulled)["machineMeta"]
    assert one_pulled.machines_present is False
    assert list(mm) == ["server"] and mm["server"]["refreshable"] is True
    assert mm["server"]["version"] == "1.6.0"


def test_web_copied_summary_has_no_repull_control():
    from tests._support import fleet_app

    app = fleet_app({"server": [workflow("s1", "2026-09-01 12:00:00")]})
    app.store.machine_meta = {"server": {"live": False, "key": "copied-box"}}
    with tempfile.TemporaryDirectory() as tmp:
        summary = os.path.join(tmp, "box.json")
        with open(summary, "w", encoding="utf-8") as fh:
            json.dump({"workflows": []}, fh)
        args = ot.parse_args(["web", "--harness", "remote", "--remotes", summary])
        app._refresh_backend = cli._make_refresh_fn(args)
        assert app._refresh_backend is None
        assert ot.build_payload(app)["machineMeta"]["server"]["refreshable"] is False
        assert app.refresh_machines_now("server") == []


def test_web_page_has_the_per_scope_machines_tab_machinery():
    from tests._support import fleet_app

    app = fleet_app(
        {
            "laptop": [workflow("a", "2026-05-01 10:00:00")],
            "server": [workflow("b", "2026-05-02 10:00:00")],
        }
    )
    html = page.render_html(ot.build_payload(app))
    # the read-only per-scope Machines breakdown table + its tab dispatch, gated off the
    # 'M' machine scope (which is already one box)
    assert "function machinesTable(" in html
    assert "TAB === 'Machines'" in html
    assert "sc.kind !== 'M'" in html
    # a non-fleet page grows no per-scope Machines tab (machines flag off)
    plain = page.render_html(ot.build_payload(app_with([workflow("a", "2026-05-01 10:00:00")])))
    assert '"machines":false' in plain


def test_web_refresh_endpoint_repulls_the_named_machine():
    import threading
    import urllib.request

    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    captured = {}

    def fake_refresh(name=None):
        captured["name"] = name
        return [(name or "all", 4, "")]

    app.refresh_machines_now = fake_refresh
    server = report.ReportServer(("127.0.0.1", 0), app)
    server.page()  # prime the page cache so we can prove the refresh invalidates it
    snapshot = server._node_snapshot
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        req = urllib.request.Request(
            base + "/api/refresh",
            data=json.dumps({"machine": "server"}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        body = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
        assert body["ok"] is True and body["results"] == [["server", 4, ""]]
        assert captured["name"] == "server"
        assert server._page is None  # the next GET rebuilds off the freshly pulled data
        assert snapshot and server._node_snapshot is None
        server.page()
        assert server._node_snapshot != snapshot
    finally:
        server.shutdown()
        server.server_close()
    thread.join(timeout=5)


def test_web_refresh_endpoint_ignores_malformed_and_unnamed_requests():
    import threading
    import urllib.request

    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    calls = []
    app.refresh_machines_now = lambda name=None: calls.append(name) or [(name or "ALL", 1, "")]
    server = report.ReportServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(raw):
        req = urllib.request.Request(
            base + "/api/refresh",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        return json.loads(urllib.request.urlopen(req).read().decode("utf-8"))

    try:
        assert post(b"{}")["results"] == []  # no machine named -> no-op, not refresh-all
        assert post(b"{ not json")["results"] == []  # malformed body -> no-op
        assert post(json.dumps({"machine": {"x": 1}}).encode())["results"] == []  # dict -> no crash
        assert post(json.dumps({"machine": ""}).encode())["results"] == []  # blank name
        assert calls == []  # none of those reached the backend
    finally:
        server.shutdown()
        server.server_close()
    thread.join(timeout=5)


def test_web_context_points_carry_their_own_window():
    # Each point needs the context window of the model used for that turn.
    base = {
        "depth": 0,
        "agent": "-",
        "reasoning": 0,
        "cache_read": 0,
        "cache_write": 0,
        "cost": 0.0,
        "output": 0,
        "prompt_id": "p1",
        "prompt_title": "t",
        "prompt_full": "t",
    }

    class MixedWindowTurns(TurnsFakeStore):
        def message_timeline(self, workflow_id):
            return [
                # peaks on a 400k-window model, then ends on a 200k one
                dict(base, time="2026-05-01 10:00:00", model_name="openai/gpt-5.2", input=239_957),
                dict(
                    base,
                    time="2026-05-01 10:05:00",
                    model_name="anthropic/claude-opus-4-5",
                    input=50_000,
                ),
            ]

    w = workflow("w1", "2026-05-01 10:00:00", cost=0.5)
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(MixedWindowTurns([w]), args)
    ctx = ot.session_extras(app, "w1")["context"]
    windows = [p["w"] for p in ctx["points"]]
    assert len(windows) == 2 and windows[0] != windows[1]  # each turn's own window
    assert ctx["mixedWindows"]
    # The peak turn's window is the bigger one, so the peak reads under 100% -- the
    # figure the TUI shows -- not the 120% the live model's window would have given.
    peak_i = max(range(len(ctx["points"])), key=lambda i: ctx["points"][i]["v"])
    assert 100 * ctx["points"][peak_i]["v"] / windows[peak_i] < 100


def _js_token_economics(payload, session_ids, model=None):
    # The page's tokenEconomics(), transcribed: the same per-model rows and the same
    # per-type arithmetic the TUI's App.token_economics runs, so a drift between the two
    # implementations fails a test instead of quietly showing two different bills.
    rates = payload["whatif"]["rates"]
    local = set(payload["whatif"].get("local") or [])
    tokens, cost, local_tokens = [0.0] * 5, [0.0] * 5, 0
    for sid in session_ids:
        for r in payload["models"].get(sid) or []:
            if model is not None and r["model"] != model:
                continue
            if r["model"] in local:
                local_tokens += sum(r["tok"][:5])
                continue
            ir, orr, crr, cwr = rates[r["model"]][:4]
            rate_row = rates[r["model"]]
            for i, v in enumerate(r["tok"][:5]):
                tokens[i] += v
            cost[0] += r["tok"][0] * ir / 1e6
            cost[1] += r["tok"][1] * orr / 1e6
            cost[2] += r["tok"][2] * (rate_row[5] if len(rate_row) > 5 else orr) / 1e6
            cost[3] += r["tok"][3] * crr / 1e6
            long1h = min(max(r["tok"][5] if len(r["tok"]) > 5 else 0, 0), r["tok"][4])
            cwr1h = rate_row[4] if len(rate_row) > 4 else cwr
            cost[4] += ((r["tok"][4] - long1h) * cwr + long1h * cwr1h) / 1e6
    return tokens, cost, local_tokens


def test_web_token_economics_matches_the_tui_split_exactly():
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp)
        payload = ot.build_payload(app)
        tokens, cost, local_tokens = _js_token_economics(payload, [w.id for w in app.loaded])
        econ = app.token_economics(app.loaded)
        assert [round(v, 6) for v in tokens] == [round(v, 6) for v in econ.tokens]
        assert [round(v, 9) for v in cost] == [round(v, 9) for v in econ.cost]
        assert local_tokens == econ.local_tokens
        model = "anthropic/claude-opus-4.5"
        tokens, cost, _local = _js_token_economics(payload, ["root"], model)
        model_econ = app.token_economics(app.loaded, model)
        assert tokens == list(model_econ.tokens)
        assert [round(v, 9) for v in cost] == [round(v, 9) for v in model_econ.cost]
    js = _js_source()
    # The pieces must stay pieces: summing them here would make the pane's TOTAL a second
    # implementation of the cost rather than a decomposition of the one on screen.
    assert "function tokenEconomics(" in js
    # Reasoning bills at the request's output rate unless the card publishes its own.
    assert "cost[2] += bt[2] * (rr ?? orr) / 1e6" in js
    # A missing cache rate is flagged, never read as free reads (the TUI's rule).
    assert "if (crr <= 0 && bt[3] > 0 && ir > 0) missingCache = true;" in js
    assert "WI_LOCAL.has(r.model)" in js  # local models leave both rows


def test_web_token_economics_pane_is_two_stacked_bars_over_a_fixed_order_table():
    js = _js_source()
    # Two 100% bars over the SAME five types, one above the other -- the reading is the
    # gap between them, which needs a shared scale and one colour per type.
    assert "share of tokens used" in js and "share of dollars billed" in js
    # The detail table must NOT go through the sortable table(): its headers install
    # click handlers unconditionally, so a click would re-rank the five rows away from
    # cost order and keep that ranking for every later scope (one shared table id).
    pane = js.split("function tokenEconomicsPane(", 1)[1].split("\nfunction ", 1)[0]
    assert "table('t-" not in pane and "SORT[" not in pane
    assert "b.cost - a.cost" in pane  # the fixed order is by cost
    # Five slots per mode, and the ORDER is the colour-vision-deficiency safety
    # mechanism (adjacent pairs were validated in that order) -- not decoration.
    for ramp in ("TOK_SERIES_DARK", "TOK_SERIES_LIGHT"):
        row = next(ln for ln in js.splitlines() if ln.startswith("const " + ramp))
        assert row.count("#") == 5, row
    # A label sitting ON a fill picks its ink from that fill, not from the theme: one
    # theme-wide choice is unreadable on the ramp's own lighter slots.
    assert "function inkOn(" in js
    assert "1.05 / (L + 0.05)" in js  # WCAG contrast against white, not 21/(L+0.05)


def test_web_models_tab_drills_in_place_in_every_scope():
    js = _js_source()
    body = js.split("function renderDetail(", 1)[1].split("\nfunction ", 1)[0]
    models = body.index("modelsTable('t-tab-models'")
    assert "box ?" not in body[models : body.index("TAB === 'Projects'")]
    assert "setMsub('model', r.model)" in body
    # the two that keep the gate, and the sessions list that reflects any armed drill
    assert "box ? (r => setMsub('project', r.project))" in body
    assert "box ? (r => setMsub('source', r.source))" in body
    assert "'t-model-sessions' : 't-tab-sessions'" in body
    assert "if (MSUB) {" in js and "sc.kind === 'M' && MSUB" not in js
    # A model opens a real two-tab contribution scope, not a list of sessions whose
    # visible numbers still describe every model they used.
    assert "TAB = dim === 'model' ? 'Economics' : 'Sessions'" in js
    assert "return ['Economics', 'Sessions']" in js
    assert "renderModelEconomics(root, ws)" in body
    assert "label: 'Model list'" in js and "label: 'Model tok'" in js
    assert "defaultSort: { key: model ? 'modelCost' : 'cost'" in js
    assert "sessionsTable(MSUB && MSUB.dim === 'model' ? 't-model-sessions'" in body
    assert "if (MSUB) { clearMsub();" in js  # Esc returns to the Models table
    # `rates` carries a fallback card for EVERY used model so a mixed-model baseline
    # drops no tokens -- so the attributed cost must exclude local models by name, the
    # way App.model_session_usage does, rather than pricing them from that card.
    assert "listCost: local ? 0 :" in js and "const local = WI_LOCAL.has(model);" in js


def test_web_a_session_opened_from_a_drill_steps_back_into_it():
    # The drill lives in a variable, not the hash, and Esc from a session routes to that
    # session's DAY -- so without the one remembered hop, opening a session out of a model
    # scope and coming back lands somewhere else with the drill silently gone (the TUI
    # keeps it: test_month_models_tab_drills_into_sessions_using_a_model).
    js = _js_source()
    assert "onRow: r => { openSession(r.id); }" in js
    assert "RETURN = (MSUB || kind === 'h' || kind === 'H'" in js
    # Restored inside resetScopeState, so the browser's Back button returns through the
    # same check as Esc; the offer is dropped as soon as we are anywhere else.
    assert "const back = !!RETURN && location.hash === RETURN.from;" in js
    assert "MSUB = back ? RETURN.msub : null;" in js
    assert "if (back || !RETURN || location.hash !== RETURN.to) RETURN = null;" in js
    assert (
        "if (sc.kind === 's' && RETURN && location.hash === RETURN.to) location.hash = RETURN.from;"
        in js
    )
    # Trends uses the same one-hop contract, restoring its model drill on Sessions.
    assert "trends: { ...TRENDS, open: true, drillTab: 'Sessions' }" in js
    assert "from: location.hash, to, msub: MSUB, tab: TAB" in js
    assert "if (back && RETURN.trends) TRENDS = RETURN.trends;" in js
    # Top sessions preserves box scopes just like the full Sessions table.
    top = js.split("function topSessionsTable(", 1)[1].split("\nfunction ", 1)[0]
    assert "openSession(r.id)" in top


def test_web_overview_closes_with_the_models_table():
    js = _js_source()
    body = js.split("function renderOverview(", 1)[1].split("\nfunction ", 1)[0]
    econ = body.index("tokenEconomicsPane(")
    projects = body.index("'Top projects'")
    sessions = body.index("'Top sessions'")
    models = body.index("'Top models'")
    assert econ < projects < sessions < models
    # And it is the LAST thing appended -- a new pane goes above it, never below.
    assert "modelsTable('t-ov-models'" in body[body.rindex("root.appendChild(") :]


def test_web_tools_treemap_is_clickable_themed_and_precedes_the_rankings():
    js = _js_source()
    tools = js.split("function toolsTable(", 1)[1].split("\nfunction binaryTreemap", 1)[0]
    tree = js.split("function toolTreemap(", 1)[1].split("\n}", 1)[0]
    assert tools.index("toolTreemap(rows)") < tools.index("class: 'tool-ranks'")
    assert "openToolDrill('tool', r.tool)" in tools
    assert "openToolDrill('ns', r.ns)" in tools
    assert "openToolDrill('tool', r.tool)" in tree
    assert "TH.heat[level(r)]" in tree and "inkOn(fill)" in tree
    assert "dollars ? mCost(r) : r.tokens" in tree  # $0 subscription fallback
    assert "Math.min(8, all.length)" in tree and "tool: 'Other'" in tree
    assert "out.sort(sortItems)" in tree  # Other can become the new largest tile
    assert "getBoundingClientRect()" in tree  # partition the real wide/mobile canvas
    assert "r.w >= 66 && r.h >= 30" in tree  # labels are pixel-gated, not percentage-gated
    # Shade is the PER-CALL rate, not the area's own measure -- area already says what a
    # tool cost in total, so colouring by the same number spends the second channel
    # saying it twice. It needs a count on every drawn tile to be a scale at all, and
    # falls back to the area's measure when the payload has none.
    assert "new Set(all.map(r => r.value / r.calls)).size > 1" in tree
    assert (
        "if (!byRate) return Math.max(0, Math.min(n, Math.round(Math.sqrt(r.value / peak) * n)));"
        in tree
    )
    # Log position over the rate range, like Renderer._heat_position: per-call rates span
    # orders of magnitude and a linear ramp flattens every tool but the priciest.
    assert "Math.log(v) - Math.log(rLo)" in tree
    # money() floors at the cent; a per-call rate usually lives below one, so telling
    # $0.0004 from $0.006 needs the extra decimals "<$0.01" would erase for both.
    assert "'<$0.0001/call'" in tree and ".toFixed(4).replace(/0+$/, '')" in tree
    # The folded tail carries its calls too, or "Other" would have no rate at all.
    assert "calls: sum(rest, r => r.calls)" in tree
    # The tail keeps folding until every drawn tile can hold its own name -- measured
    # against the REAL container, since a percentage cannot know whether a tile is 40px
    # or 240px wide. A row of anonymous stripes is what made this chart read as empty.
    assert "const TILE_MIN = 70;" in tree
    assert "all[keep].value / total * box.width >= TILE_MIN) keep++;" in tree
    assert "const items = fold(Math.max(1, keep));" in tree
    # The scale is a property of the DATA, not of how many tiles fit: `all`, not the
    # folded set, so a tool keeps its colour when a resize folds a neighbour away.
    assert "const byRate = all.every(r => r.calls > 0)" in tree
    # The finding as a sentence, read off the FULL ranking so it can still name the tool
    # the fold swallowed -- which is exactly the pricey-per-call one, small by total and
    # therefore first to fold. (The flamegraph's headline, same reason.)
    assert "const top = all[0], ofWhat = dollars ? 'the spend' : 'the tokens';" in tree
    assert "'priciest per call is ' + hot.tool + ' at ' + rateText(hot)" in tree
    assert "class: 'flame-head' }, line.join(' · ')" in tree
    # The exact table below has to be able to state the figure the shade encodes.
    assert "{ key: 'calls', label: 'Calls', align: 'r' }," in tools
    assert "calls: sum(rows, r => r.calls)" in tools
    assert "aria-label': 'Tool-attributed spend treemap'" in tree
    assert "new ResizeObserver(" in tree  # reflow only the chart, never global page state
    assert "render(false)" not in tree
    assert "function binaryTreemap(" in js
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-05-01 10:00:00")])))
    assert ".tool-map{position:relative" in page
    assert ".tool-tile{position:absolute" in page
    # Shorter than it was: eight tiles restating one column did not earn 360px.
    assert "height:clamp(150px,18vw,220px)" in page
    assert ".tool-tile .tr{" in page  # the rate rides its own line, gated on its own


def test_web_tools_drill_executes_navigation_back_price_and_turn_jump():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Tools explorer check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    shipped += re.search(r"window.addEventListener\('popstate', e => \{.*?\n\}\);", source, re.S)[0]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + r"""
const payload = {meta:{source:'test', serve:true, startApi:false, demo:false, recordsCost:true},
  warnings:[], workflows:[{id:'w1', title:'session', date:'2026-09-12T10:00:00Z', tokens:100,
    real:1, api:5, realRoot:1, apiRoot:5, project:'/tmp/x', source:'test', subagents:0}],
  models:{}, nodes:{}, whatif:{rates:{}, models:[], catalog:[]}, prices:{}, machineMeta:{}};
global.requestAnimationFrame = () => 1; global.cancelAnimationFrame = () => {};
document.getElementById('opentab-data').textContent = JSON.stringify(payload);
"""
        + shipped
        + r"""
function render() { renderDetail(curScope(), []); }
const view = document.getElementById('view');
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
function key(key) { const e = {key, preventDefault(){this.prevented=true}, stopPropagation(){}}; listeners.keydown(e); return e; }
EXTRAS = {id:'w1', loading:false, context:null, expiries:[],
  turns:[{time:'2026-09-12T10:00:00Z', agent:'builder', depth:0, model:'vendor/model', effort:'high',
    real:1, api:5, tokens:100, tok:[40,20,10,20,10,4], ctx:0, cached:null, tools:['Bash'], promptId:'p1',
    promptTitle:'safe <img src=x onerror=alert(1)>', promptFull:'full prompt'}],
  tools:[{tool:'Bash',ns:'(built-in)',calls:1,model:'vendor/model',real:1,api:5,tokens:100,tok:[40,20,10,20,10,4]}],
  toolCalls:[{index:0,turnIndex:0,callIndex:0,tool:'Bash',ns:'(built-in)',time:'2026-09-12T10:00:00Z',
    agent:'builder',depth:0,model:'vendor/model',effort:'high',promptId:'p1',
    promptTitle:'safe <img src=x onerror=alert(1)>',real:1,api:5,tokens:100,tok:[40,20,10,20,10,4]}]};
TAB = 'Tools';
openToolDrill('tool', 'Bash');
assert.deepEqual(TOOL_DRILL, {kind:'tool', value:'Bash'});
assert.deepEqual(history.state.toolDrill, {kind:'tool', value:'Bash'});
assert.equal(document.activeElement.attrs['data-tool-focus'], 'back');
assert.ok(view.textContent.includes('Model output20'));
assert.ok(view.textContent.includes('1h cache write4subset of cache write'));
assert.ok(view.textContent.includes('Owning-turn time'));
assert.ok(view.textContent.includes('Selected call ledger matches aggregate attribution'));
assert.equal(all(view, 'img').length, 0);
assert.ok(view.textContent.includes('$1.00'));
key('$'); assert.deepEqual(TOOL_DRILL, {kind:'tool', value:'Bash'});
assert.ok(view.textContent.includes('$5.00'));
assert.equal(key('Escape').prevented, true); assert.equal(TOOL_DRILL, null);
assert.equal(location.hash, '#/s/w1');
assert.equal(document.activeElement.attrs['aria-label'], 'Open tool Bash');
openToolDrill('ns', '(built-in)'); history.back(); assert.equal(TOOL_DRILL, null);
openToolDrill('tool', 'Bash');
const callRow = all(view, 'tr').find(r => String(r.attrs['aria-label'] || '').startsWith('Open owning turn'));
assert.ok(callRow); callRow.events.click();
assert.deepEqual(TOOL_DRILL, {kind:'tool', value:'Bash'}); assert.equal(TAB, 'Turns'); assert.equal(TURN_DRILL, 0);
assert.deepEqual(TOOL_TURN, {callIndex:0, turnIndex:0, group:0});
assert.equal(document.activeElement.attrs['data-tool-focus'], 'owner-turn');
assert.ok(document.activeElement.className.includes('tool-owner'));
assert.notEqual(key('Tab').prevented, true); // Native focus can reach per-turn token disclosures.
assert.notEqual(all(document.activeElement, 'details')[0].attrs.open, undefined);
assert.deepEqual(all(document.activeElement, 'details')[0].scrolled, {block:'nearest', inline:'nearest'});
assert.ok(document.activeElement.textContent.includes('1h cache write4 (subset of cache write)'));
assert.deepEqual(document.activeElement.scrolled, {block:'center', inline:'nearest'});
assert.ok(view.textContent.includes('selected call 1 owns highlighted turn 1'));
key('$'); assert.equal(document.activeElement.attrs['data-tool-focus'], 'owner-turn');
all(document.activeElement, 'summary')[0].focus(); key('$');
assert.equal(document.activeElement.attrs['data-tool-focus'], 'turn-tokens:0');
key('$');
assert.equal(document.activeElement.attrs['data-tool-focus'], 'turn-tokens:0');
const turnBack = all(view, 'button').find(r => r.attrs['data-tool-focus'] === 'turn-back');
assert.ok(turnBack); turnBack.events.click();
assert.equal(TAB, 'Tools'); assert.equal(TOOL_TURN, null);
assert.deepEqual(TOOL_DRILL, {kind:'tool', value:'Bash'});
assert.equal(document.activeElement.attrs['data-tool-focus'], 'call:0');
key('$'); assert.equal(document.activeElement.attrs['data-tool-focus'], 'call:0');
all(view, 'tr').find(r => r.attrs['data-tool-focus'] === 'call:0').events.click();
assert.equal(key('Escape').prevented, true); assert.equal(TAB, 'Tools');
assert.equal(document.activeElement.attrs['data-tool-focus'], 'call:0');
assert.equal(key('Escape').prevented, true); assert.equal(TOOL_DRILL, null);
assert.equal(document.activeElement.attrs['data-tool-focus'], 'rank:tool:Bash');
openToolDrill('tool', 'Bash');
all(view, 'tr').find(r => r.attrs['data-tool-focus'] === 'call:0').events.click();
history.back(); assert.equal(TAB, 'Tools'); assert.deepEqual(TOOL_DRILL, {kind:'tool', value:'Bash'});
history.back(); assert.equal(TOOL_DRILL, null);
openToolDrill('tool', 'Bash'); const staleEpoch = TOOL_NAV;
abandonToolNavigation(); TAB = 'Overview'; render(false); history.back();
assert.notEqual(TOOL_NAV, staleEpoch); assert.equal(TOOL_DRILL, null); assert.equal(TOOL_TURN, null);
TAB = 'Tools'; TOOL_DRILL = {kind:'tool', value:'Bash'};
EXTRAS.toolCalls = [{...EXTRAS.toolCalls[0], index:1, tool:'Read', real:.5, api:.5, tokens:50}];
render(false);
assert.ok(view.textContent.includes('session ledger contains 1 calls for other tools'));
assert.ok(!view.textContent.includes('This source retained aggregate attribution only for this selection'));
EXTRAS.toolCalls = [{...EXTRAS.toolCalls[0], index:0, tool:'Bash', real:.5, api:.5, tokens:50}];
render(false);
assert.ok(view.textContent.includes('Selected aggregate / retained ledger differ'));
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_session_extras_discards_a_stale_tool_ledger_response():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript extras race check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + r"""
const payload = {meta:{source:'test', serve:true, startApi:false, demo:false}, warnings:[],
  workflows:[{id:'w1',title:'one',date:'2026-09-12',project:''},{id:'w2',title:'two',date:'2026-09-12',project:''}],
  models:{},nodes:{},whatif:{rates:{},models:[],catalog:[]},prices:{},machineMeta:{}};
document.getElementById('opentab-data').textContent = JSON.stringify(payload);
"""
        + shipped
        + r"""
function render() {}
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  ensureExtras(curScope());
  assert.equal(requests.length, 1); assert.ok(requests[0].url.endsWith('/w1'));
  location.hash = '#/s/w2'; resetScopeState(); ensureExtras(curScope());
  assert.equal(requests.length, 2); assert.equal(EXTRAS.id, 'w2');
  requests[0].resolve({json:async () => ({turns:[{model:'stale'}],tools:[],toolCalls:[{tool:'stale'}]})});
  await tick(); assert.equal(EXTRAS.id, 'w2'); assert.equal(EXTRAS.loading, true);
  assert.deepEqual(EXTRAS.toolCalls, []);
  requests[1].resolve({json:async () => ({turns:[],tools:[{tool:'Read'}],toolCalls:[{tool:'fresh'}]})});
  await tick(); assert.equal(EXTRAS.id, 'w2'); assert.equal(EXTRAS.loading, false);
  assert.deepEqual(EXTRAS.toolCalls, [{tool:'fresh'}]);
})().catch(e => { console.error(e); process.exitCode = 1; });
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_session_extras_survive_navigation_events_and_restart_after_abandonment():
    node = shutil.which("node")
    if node is None:
        print(
            "SKIP JavaScript extras navigation race check: Node.js is not installed (required in CI)"
        )
        return
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    shipped += (
        next(line for line in source.splitlines() if "window.addEventListener('hashchange'" in line)
        + "\n"
    )
    shipped += re.search(r"window.addEventListener\('popstate', e => \{.*?\n\}\);", source, re.S)[0]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + r"""
const payload = {meta:{source:'test', serve:true, startApi:false, demo:false, recordsCost:true}, warnings:[],
  workflows:[{id:'w1',title:'one',date:'2026-09-12',project:'',tokens:10,real:1,api:1,
    realRoot:1,apiRoot:1,source:'test',subagents:0}],
  models:{},nodes:{},whatif:{rates:{},models:[],catalog:[]},prices:{},machineMeta:{}};
global.requestAnimationFrame = () => 1; global.cancelAnimationFrame = () => {};
document.getElementById('opentab-data').textContent = JSON.stringify(payload);
"""
        + shipped
        + r"""
function render() {
  const sc = curScope();
  ensureExtras(sc);
  const tabs = tabsFor(sc);
  if (!tabs.includes(TAB)) TAB = tabs[0];
  renderTabs(sc, tabs);
  renderDetail(sc, scopeWorkflows(sc));
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const tabText = () => document.getElementById('tabbar').textContent;
const viewText = () => document.getElementById('view').textContent;
const complete = {turns:[{time:'2026-09-12',agent:'main',depth:0,model:'test',real:1,api:1,
  tokens:10,ctx:5,cached:0,tools:['Read'],promptId:'p1',promptTitle:'one',promptFull:'one'}],
  tools:[{tool:'Read',ns:'local',calls:1,model:'test',real:1,api:1,tokens:10,tok:[5,1,0,4,0,0]}],
  toolCalls:[{index:0,turnIndex:0,callIndex:0,tool:'Read',ns:'local',time:'2026-09-12',
    agent:'main',depth:0,model:'test',effort:'',promptId:'p1',promptTitle:'one',real:1,api:1,
    tokens:10,tok:[5,1,0,4,0,0]}],
  context:{model:'test',window:100,points:[{t:'09-12',v:5,w:100}],comp:[]},expiries:[]};
(async () => {
  // Normal hash navigation dispatches popstate before hashchange in the live browser.
  // The second event must not invalidate the same session's pending request.
  location.hash = '#/'; TAB = 'Turns'; openSession('w1');
  listeners.popstate({state:null});
  assert.equal(requests.length, 1); assert.ok(requests[0].url.endsWith('/w1'));
  listeners.hashchange({});
  assert.equal(requests.length, 1); assert.ok(tabText().includes('Turns ⋯'));
  requests[0].resolve({json:async () => complete}); await tick();
  assert.equal(EXTRAS.loading, false);
  assert.ok(!tabText().includes('⋯'));
  for (const tab of ['Turns', 'Tools', 'Context']) {
    TAB = tab; render(false); assert.ok(!viewText().includes('loading ' + tab.toLowerCase()));
  }

  // A completed cache survives another same-session event pair without refetching.
  listeners.popstate({state:null}); listeners.hashchange({});
  assert.equal(requests.length, 1); assert.equal(EXTRAS.loading, false);

  // Leaving while a request is pending clears its identity. Returning to A starts a
  // fresh request, and an old success arriving before it cannot populate the page.
  EXTRAS = {id:null,loading:false,turns:[],tools:[],toolCalls:[],context:null,expiries:[]};
  TAB = 'Turns'; render(false); const oldSuccess = requests[1];
  location.hash = '#/d/2026-09-12'; listeners.hashchange({});
  location.hash = '#/s/w1'; listeners.hashchange({}); const freshAfterSuccess = requests[2];
  assert.equal(requests.length, 3); assert.equal(EXTRAS.id, 'w1'); assert.equal(EXTRAS.loading, true);
  oldSuccess.resolve({json:async () => ({...complete, turns:[{model:'STALE'}]})}); await tick();
  assert.equal(EXTRAS.loading, true); assert.deepEqual(EXTRAS.turns, []);
  freshAfterSuccess.resolve({json:async () => complete}); await tick();
  assert.equal(EXTRAS.loading, false); assert.equal(EXTRAS.turns[0].model, 'test');

  // The inverse ordering is safe too: an old failure after the fresh success must not
  // clear the completed extras or put all three tabs back into loading/empty state.
  EXTRAS = {id:null,loading:false,turns:[],tools:[],toolCalls:[],context:null,expiries:[]};
  render(false); const oldFailure = requests[3];
  location.hash = '#/d/2026-09-12'; listeners.hashchange({});
  location.hash = '#/s/w1'; listeners.hashchange({}); const freshBeforeFailure = requests[4];
  freshBeforeFailure.resolve({json:async () => complete}); await tick();
  oldFailure.reject(new Error('stale failure')); await tick();
  assert.equal(EXTRAS.loading, false); assert.equal(EXTRAS.turns[0].model, 'test');
  assert.equal(EXTRAS.tools[0].tool, 'Read'); assert.equal(EXTRAS.context.model, 'test');
})().catch(e => { console.error(e); process.exitCode = 1; });
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_flamegraph_divides_the_same_node_costs_as_the_tui():
    with tempfile.TemporaryDirectory() as tmp:
        app = _whatif_db(tmp)  # a subscription session: root + one Docs subagent, $0
        app.show_api_prices = True
        payload = ot.build_payload(app)
        nodes = payload["nodes"]["root"]
        # Every field sessionFlame() reads travels.
        for n in nodes:
            assert {"depth", "agent", "title", "date", "real", "api", "tokens"} <= set(n)
        total = sum(n["api"] for n in nodes)
        own = sum(n["api"] for n in nodes if not n["depth"])
        flame = app.session_flame(app.loaded[0])
        assert flame.unit == "cost"
        assert round(flame.total, 6) == round(total, 6)
        assert round(flame.self_share, 6) == round(own / total, 6)
        assert [round(s.value, 6) for s in flame.segments] == [
            round(own, 6),
            *(round(n["api"], 6) for n in nodes if n["depth"]),
        ]
    # With "$" off a subscription session has no dollars at all, and both sides fall back
    # to tokens rather than drawing a hierarchy of zeros.
    with tempfile.TemporaryDirectory() as tmp:
        sub = _whatif_db(tmp, costs=(0, 0))
        sub.toggle_api_prices()  # to the real view; the estimate is the default
        assert sum(n["real"] for n in ot.build_payload(sub)["nodes"]["root"]) == 0
        assert sub.session_flame(sub.loaded[0]).unit == "tokens"

    js = _js_source()
    # The client mirror, and the two rules that keep it honest: widths are the node's
    # $-gated Cost (mCost, i.e. _priced_nodes), and the fallback is tokens.
    assert "function sessionFlame(" in js and "function flamePane(" in js
    assert "const val = n => unit === 'cost' ? mCost(n) : n.tokens;" in js
    # The root's slot is reserved -- a child cycling onto it would erase the one
    # distinction the chart makes.
    assert "const FLAME_SELF_SLOT = 0, FLAME_CHILD_SLOTS = [1, 2, 3, 4];" in js
    assert "FLAME_CHILD_SLOTS[i % FLAME_CHILD_SLOTS.length]" in js
    # Two places the mirror can silently drift, both caught once already: the tie-break
    # must run DESCENDING and by CODE POINT, like the Python's reverse=True tuple sort.
    # localeCompare is not that -- it disagrees with Python on case and accents ("Z" vs
    # "a"), and a tie ordered differently gives the same two segments different colours
    # in the two frontends...
    sort = next(ln for ln in js.splitlines() if ".sort((a, b) => val(b) - val(a)" in ln)
    assert sort.endswith("|| byTitle(a, b));") and "localeCompare" not in sort
    # ...and code POINTS, not code units: a bare `<` compares UTF-16 units, which ranks
    # an astral character below a high BMP one where Python's code-point sort does not.
    assert "y[i].codePointAt(0) - x[i].codePointAt(0)" in js
    # The repeat counter is a Map, not a plain object: a subagent titled exactly
    # "constructor"/"toString"/"__proto__" would read Object.prototype instead of a
    # count, so `> 1` is false and two identically-named executions never get
    # disambiguated -- a hole Python's list.count() does not have, i.e. a divergence
    # only one of the two frontends can fall into.
    assert "const base = rows.map(flameLabel), n = new Map();" in js
    assert "const many = l => n.get(l) > 1;" in js
    # ...and "~" is gated on the UNIT (token widths were never priced) and on the node
    # actually being DRAWN (an aborted $0/0-token child must not mark a chart whose every
    # width was recorded), exactly like App.session_flame.
    assert "est: unit === 'cost' && MODE === 'api' && nodes.some(n => !n.real && val(n) > 0)" in js


def test_web_flamegraph_sits_above_the_tree_and_ignores_an_armed_target():
    js = _js_source()
    pane = js.split("else if (TAB === 'Subagents') {", 1)[1].split("} else if (TAB ===", 1)[0]
    # It is appended BEFORE either tree variant, and outside the what-if branch: the
    # chart is recorded/estimated spend, the tree's what-if is a counterfactual, and
    # restating one as the other is the mistake this ordering prevents.
    assert pane.index("flamePane(nodes)") < pane.index("whatifTree(nodes, wi)")
    assert "wi ? flamePane" not in pane and "flamePane(nodes, wi" not in pane
    # A solo session has no tree, so no chart either -- the pane already says so, and a
    # one-segment icicle would imply a hierarchy that isn't there.
    assert "if (tree) { const fl = flamePane(nodes); if (fl) root.appendChild(fl); }" in pane
    # The names sit UNDER the band, in rows that share the band's own flex ratios, so a
    # name is under its slice by construction rather than by arithmetic -- and only the
    # share still rides inside the fill.
    assert "const labelRow = textOf => h('div', { class: 'names' }" in js
    assert "s.share > NAMED ? fPct(s.share) : null" in js
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-05-01 10:00:00")])))
    assert ".flame .names{display:flex;gap:1px" in page
    assert ".flame .names > div{min-width:0;overflow:hidden" in page
    # A second positioned row for the models, and only when the segments disagree about
    # them -- a single-model tree says it once in the caption instead.
    assert "f.oneModel ? null : labelRow(s => s.model)" in js
    assert "(f.oneModel ? ' · all on ' + f.oneModel : '')" in js
    # The agent is mined out of OpenCode's "(@name)" title when its own column is empty,
    # and the title is never used as a label -- it is a sentence, and it is one column
    # away in the table below.
    assert "const FLAME_AGENT_TAG = /\\(@([\\w.-]+)/;" in js
    label = js.split("function flameLabel(", 1)[1].split("\nfunction ", 1)[0]
    assert "n.title" in label and "tag ? tag[1] : 'subagent'" in label
    # A label on a fill picks its ink from that fill (chart 1's rule), not from the theme.
    flame = js.split("function flamePane(", 1)[1].split("\nfunction ", 1)[0]
    assert "inkOn(SER[s.slot])" in flame
    # fPct guards BOTH ends like Renderer._flame_pct: an icicle prints the parts beside
    # the whole, so a near-total must not read a flat "100%" above the segments standing
    # next to it, and a sub-half-percent segment that is visibly there must not read 0%.
    pct = js.split("function fPct(", 1)[1].split("\nfunction ", 1)[0]
    assert "if (share >= 99.5) return '>99%';" in pct
    assert "if (share < 0.5) return '<1%';" in pct
    # The label ladder ends on a guaranteed-unique pass, not merely on the cost rank --
    # a node genuinely titled "foo #1" collides with the rank handed to a repeated "foo".
    assert "while (seen.has(name)) name += ' ·';" in js


def test_web_payload_names_the_local_models_so_the_page_can_exclude_them():
    app = app_with([workflow("w1", "2026-05-01 10:00:00", cost=0.0)])
    app._model_by_root = {
        "w1": [
            {
                "model_name": "ollama/llama3.1",
                "runs": 1,
                "cost": 0.0,
                "tokens_total": 1_000,
                "input": 1_000,
                "output": 0,
                "cache_read": 0,
                "cache_write": 0,
            },
            {
                "model_name": "anthropic/claude-opus-4.5",
                "runs": 1,
                "cost": 1.0,
                "tokens_total": 1_000,
                "input": 1_000,
                "output": 0,
                "cache_read": 0,
                "cache_write": 0,
            },
        ]
    }
    app._models_loaded = True  # the rows above ARE the breakdown; don't rescan the store
    app._compute_api_costs()
    payload = ot.build_payload(app)
    assert "ollama/llama3.1" in payload["whatif"]["local"]
    assert "anthropic/claude-opus-4.5" not in payload["whatif"]["local"]
    # It is a subset of `rates` (which covers every used model), so the page can look a
    # model up in both without a missing-key branch.
    assert set(payload["whatif"]["local"]) <= set(payload["whatif"]["rates"])


def test_web_names_stay_reachable_from_a_cold_package_import():
    # Exercise deferred web exports from a subprocess with no prior web import.
    import subprocess
    import sys

    probe = (
        "import importlib, opentab, sys;"
        "assert 'opentab.web' not in sys.modules, 'web imported eagerly';"
        "page = importlib.import_module('opentab.web.page');"
        "assert 'http.server' not in sys.modules, 'page imported the report server';"
        "assert opentab.web.page is page;"
        "assert opentab.webpage is page and opentab.render_html is page.render_html;"
        "assert 'opentab.web.report' not in sys.modules;"
        "report = importlib.import_module('opentab.web.report');"
        "assert opentab.build_payload is report.build_payload;"
        "assert opentab.html_command is report.html_command;"
        "assert opentab.serve_command is report.serve_command;"
        "assert opentab.session_extras is report.session_extras;"
        "assert opentab.web.ReportServer is report.ReportServer;"
        "assert opentab.web.open_report is report.open_report;"
        "assert opentab.web.render_html is page.render_html;"
        "assert 'build_payload' in dir(opentab) and 'web' in dir(opentab);"
        # star-import must still see the deferred names, which it cannot do off the
        # module dict alone -- hence the explicit __all__
        "assert {'build_payload', 'render_html', 'web', 'webpage'} <= set(opentab.__all__);"
        "assert {'DEFAULT_BIND', 'DEFAULT_PORT', 'DEFAULT_REPORT', 'ReportServer', "
        "'build_payload', 'html_command', 'open_report', 'render_html', "
        "'serve_command', 'session_extras'} <= set(opentab.web.__all__);"
        "print('ok')"
    )
    alias_first_probe = (
        "import opentab, sys;"
        "page = opentab.webpage;"
        "assert page is sys.modules['opentab.web.page'];"
        "assert opentab.web.page is page and 'http.server' not in sys.modules;"
        "build_payload = opentab.build_payload;"
        "report = sys.modules['opentab.web.report'];"
        "assert build_payload is report.build_payload;"
        "assert opentab.web.ReportServer is report.ReportServer;"
        "assert opentab.webpage is page;"
        "print('ok')"
    )
    # src/ on the path the way tests/__init__.py puts it there, so this runs with no
    # install like the rest of the suite; the rest of the env is inherited so the
    # child sees the same temp XDG roots.
    src = os.path.dirname(os.path.dirname(os.path.abspath(ot.__file__)))
    for source in (probe, alias_first_probe):
        out = subprocess.run(
            [sys.executable, "-c", source],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": src},
        )
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == "ok"


class ExpiryFakeStore(FakeStore):
    # Two turns holding 300k of cached context, the second arriving two hours later --
    # by which time the 1h-TTL entry it would have read back was gone.
    def supports_turns(self, wid):
        return True

    def message_timeline(self, wid):
        base = {
            "depth": 0,
            "agent": "-",
            "model_name": "anthropic/claude-opus-4-8",
            "cost": 0.0,
            "input": 10,
            "output": 100,
            "reasoning": 0,
            "tokens_total": 300110,
        }
        return [
            dict(
                base,
                time="2026-06-10 10:00:00",
                cache_read=200000,
                cache_write=100000,
                cache_write_1h=100000,
                prompt_id="a",
                prompt_title="first",
                prompt_full="first",
            ),
            dict(
                base,
                time="2026-06-10 12:00:00",
                cache_read=0,
                cache_write=300000,
                cache_write_1h=300000,
                prompt_id="b",
                prompt_title="the late one",
                prompt_full="the late one",
            ),
        ]


def test_web_ships_cache_expiries_precomputed_rather_than_mirroring_the_rule():
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(ExpiryFakeStore([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    (exp,) = ot.session_extras(app, "w1")["expiries"]
    assert exp["i"] == 1 and exp["idle"] == 7200 and exp["ttl"] == ot.CACHE_TTL_LONG
    assert exp["repaid"] == 300000
    # The same figure the TUI's ❄ line quotes, from the same helper.
    (miss,) = (m for m in ot.cache_misses(app.session_turn_rows("w1")) if m.cause == "waited")
    assert exp["cost"] == round(miss.cost, 6) > 0

    js = _js_source()
    # Drawn above its ▸ prompt header and OUTSIDE the collapsible group, like the ▼
    # compaction row: this table folds to prompts by default.
    assert "cls('expiry-row')" in js and "'❄ cache expired — '" in js
    # The seam between the two halves above, which nothing else covers: EXTRAS is rebuilt
    # field by field on every drill-in, so a field the fetch handler forgets is served by
    # the API and silently never drawn. Caught exactly once, in a browser, with the API
    # returning three expiries and the page rendering none.
    assert "expiries: x.expiries || []" in js
    # Waste reads red, where the ▼ compaction row is amber (the TUI makes the same split).
    assert "tr.expiry-row td{color:var(--bad)" in page._CSS


def test_web_expiries_stay_empty_when_the_backend_cannot_support_the_reading():
    args = type("Args", (), {"since": None, "until": None, "days": None})()

    class NoCurve(ExpiryFakeStore):
        def supports_context_curve(self, wid):
            return False

    app = ot.App(NoCurve([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    assert ot.session_extras(app, "w1")["expiries"] == []


def test_web_expiries_follow_a_store_that_supports_misses_without_a_curve():
    args = type("Args", (), {"since": None, "until": None, "days": None})()

    class SingleRequests(ExpiryFakeStore):
        def supports_context_curve(self, wid):
            return False

        def supports_cache_misses(self, wid):
            return True

        def message_timeline(self, wid):
            rows = super().message_timeline(wid)
            for row in rows:
                row.update(model_name="openai/gpt-6-astra", cache_write_1h=0)
            return rows

    app = ot.App(SingleRequests([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    (exp,) = ot.session_extras(app, "w1")["expiries"]
    assert exp["ttl"] == ot.CACHE_TTL_OPENAI_MIN and exp["ttlMin"] is True
    assert "x.ttlMin ? ' (guaranteed ' : ' (it lived '" in _js_source()


def test_web_turn_costs_bill_long_ttl_writes_so_an_expiry_fits_inside_its_turn():
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(ExpiryFakeStore([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    extras = ot.session_extras(app, "w1")
    (exp,) = extras["expiries"]
    turn = extras["turns"][exp["i"]]
    assert exp["cost"] <= turn["api"]  # the miss is a slice of the turn, never more

    # It is the long-TTL rate specifically: the same tokens at the 5m rate would price
    # the turn BELOW its own expiry, which is the bug this guards.
    row = app.session_turn_rows("w1")[exp["i"]]
    short = ot.api_equivalent_cost(
        row["model_name"],
        row["input"],
        row["output"],
        row["reasoning"],
        row["cache_read"],
        row["cache_write"],
    )
    assert short < exp["cost"] <= turn["api"]


def test_web_turns_carry_the_cached_share_and_keep_the_table_rectangular():
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(ExpiryFakeStore([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    warm, cold = ot.session_extras(app, "w1")["turns"]
    # 200k read against a 300k context -- it read most of its context back while still
    # writing the 100k it had just added.
    assert 0.6 < warm["cached"] < 0.7
    assert cold["cached"] == 0.0  # read none of it: bought the lot again

    # Adding a column to a table whose marker rows span it: every full-width row has to
    # widen with it, or the ▸/▼/❄ rows tear the layout in exactly the states (folded,
    # compacted, expired) that are hardest to notice.
    js = _js_source()
    assert "h('th', { class: 'r' }, 'Cached')" in js
    assert "colspan: 6" not in js  # the turn table's full-width rows all widened
    # compaction and both expiry rows span the derived width, never a literal
    assert js.count("colspan: span") >= 3


def test_web_cached_share_is_gated_like_every_other_per_request_reading():
    args = type("Args", (), {"since": None, "until": None, "days": None})()

    class NoCurve(ExpiryFakeStore):
        def supports_context_curve(self, wid):
            return False

    app = ot.App(NoCurve([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    assert all(t["cached"] is None for t in ot.session_extras(app, "w1")["turns"])


def test_web_turns_subtotal_each_run_not_each_prompt_id():
    # Repeated prompt text creates separate non-consecutive runs with the same id.
    js = _js_source()
    # turnGroupRows is the page's mirror of Renderer.turn_group_rows: a LIST of runs
    # addressed by ordinal, never a map keyed by the id.
    assert "function turnGroupRows(turns)" in js
    assert "if (!groups.length || key !== last)" in js  # a new entry per RUN
    assert "groups.get(key)" not in js  # never keyed by a repeatable id
    # Each drawn row reads its OWN group, so a repeated id cannot make two rows quote one
    # merged subtotal.
    assert "groups.forEach((g, n) =>" in js
    assert "moneyCell(g.cost)" in js


def test_web_ships_the_reasoning_level_and_names_the_switch_that_dropped_the_cache():
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    app = ot.App(ExpiryFakeStore([workflow("w1", "2026-06-10 10:00:00", cost=0.0)]), args)
    rows = app.session_turn_rows("w1")
    assert all("effort" in t for t in ot.session_extras(app, "w1")["turns"])
    rows[0]["effort"], rows[1]["effort"] = "high", "low"
    rows[1]["time"] = "2026-06-10 10:00:30"  # inside the TTL: the switch is the cause
    app._turns_by_session["w1"] = rows
    x = ot.session_extras(app, "w1")
    assert [t["effort"] for t in x["turns"]][:2] == ["high", "low"]
    (miss,) = x["expiries"]
    assert miss["cause"] == "reasoning" and miss["detail"] == "high → low"

    js = _js_source()
    drill = js.split("function turnDrillPane(", 1)[1].split("\nfunction ", 1)[0]
    assert "const hasEffort = g.indices.some(i => turns[i].effort);" in drill
    assert "h('th', null, 'Eff')" in drill
    table = js.split("function turnsTable(", 1)[1].split("\nfunction ", 1)[0]
    assert "e.cause === 'reasoning'" in table  # split out of the ❄ set
    assert "'⚙ reasoning effort '" in table


def test_web_prompt_rows_name_the_subagents_that_ran_them():
    js = _js_source()
    assert js.count("const DULL_AGENTS = new Set(") == 1  # shared with flameLabel
    assert "FLAME_DULL" not in js
    label = js.split("function agentLabel(", 1)[1].split("\nfunction ", 1)[0]
    assert "if (!t.depth) return;" in label  # main-thread turns are not delegation
    assert "'subagent ×' + unnamed" in label
    table = js.split("function turnsTable(", 1)[1].split("\nfunction ", 1)[0]
    assert "const hasAgents = groups.some(g => g.subturns);" in table
    assert "h('th', null, 'Agents')" in table
    assert "'↳ ' + g.agents" in table
    # The marker rows span the table, so their colspan follows the optional columns --
    # a fixed one leaves the ▼/❄ lines short of the right edge exactly when a column
    # appears.
    assert "const span = 8 + (hasCalls ? 1 : 0) + (hasAgents ? 1 : 0);" in table


def test_web_a_range_change_forgets_the_scope_state_itself():
    js = _js_source()
    reset = js.split("function resetScopeState() {", 1)[1].split("\n}", 1)[0]
    assert "FILTER = '';" in reset and "EXPANDED.clear();" in reset
    # A drill is per-scope too -- it survives exactly one hop, the way back into the
    # scope it was armed in, and a range change is never that hop.
    assert "MSUB = back ? RETURN.msub : null;" in reset
    body = js.split("function applyRange(", 1)[1].split("\nfunction ", 1)[0]
    assert "resetScopeState();" in body
    # ...and it happens BEFORE the render that paints the new range.
    assert body.index("resetScopeState();") < body.index("render(false)")
    # One rule, not two: navigation forgets exactly the same things.
    listener = next(ln for ln in js.splitlines() if "'hashchange'" in ln)
    assert "resetScopeState(); render();" in listener
    assert "MSUB = null" not in listener  # never a second, drifting copy


def test_web_range_change_cannot_restore_a_sessions_model_return_hop():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript navigation execution: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
        for name in ("openSession", "resetScopeState", "applyRange", "go")
    )
    result = subprocess.run(
        [
            node,
            "-e",
            """
const assert = require('node:assert/strict');
let location = {hash: '#/'}, MSUB, TAB, RETURN, FILTER, NODE_DRILL;
function clearNodePrompt() {}
function clearTrace() {}
let TRACE = null;
let RANGE, W = [], ALL_W = [], EXPANDED = new Set();
function render() {}
function closeRange() {}
function filterRange(rows) { return rows; }
function curScope() { return {kind: location.hash.split('/')[1] || 'all'}; }
"""
            + functions
            + """
for (const origin of ['#/', '#/m/2026-09']) {
  const model = {dim: 'model', value: 'openai/gpt-5'};
  location.hash = origin;
  MSUB = model; TAB = 'Sessions'; RETURN = null;
  openSession('s1');
  resetScopeState(); // hashchange after opening the session
  assert.equal(MSUB, null);
  location.hash = origin;
  resetScopeState(); // an ordinary Back/Esc must still restore the drill
  assert.deepEqual(MSUB, model);
  assert.equal(TAB, 'Sessions');
  assert.equal(RETURN, null);

  openSession('s1');
  resetScopeState();
  FILTER = 'old query'; EXPANDED.add('old table');
  applyRange({kind: 'days', n: 7});
  resetScopeState(); // hashchange queued by go('', '')
  assert.equal(location.hash, '#/');
  assert.equal(MSUB, null);
  assert.equal(RETURN, null);
  assert.equal(FILTER, '');
  assert.equal(EXPANDED.size, 0);
}
""",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_trends_model_navigation_executes_shipped_javascript():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript navigation execution: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
        for name in ("resetScopeState", "openTrendSession")
    )
    functions += "\n" + re.search(r"function closeTrends\(\) \{[^\n]+\}", js)[0]
    start = js.index("document.addEventListener('keydown', e => {")
    end = js.index("\n});\n\nfunction render", start) + len("\n});")
    handler = js[start:end]
    result = subprocess.run(
        [
            node,
            "-e",
            """
const assert = require('node:assert/strict');
let keyHandler;
const document = {
  activeElement: null,
  addEventListener(type, fn) { if (type === 'keydown') keyHandler = fn; },
  querySelector() { return null; }, querySelectorAll() { return []; }, getElementById() { return null; }
};
let location = {hash: '#/m/2026-09'};
let STARTUP_WARNINGS = [], WHATS_NEW_OPEN = false, THEMEPICK = false;
let WHATIF = {open:false}, PRICES = {open:false}, RANGE = {pick:false}, TAGPICK = null;
let HOME = {open:false, retHash:null}; function openHome() {}
let TRENDS = {open:true, tab:'Models', drill:{kind:'model', key:'target'}, drillTab:'Economics'};
let META = {demo:false}, BROWSE = 'time', FOCUS = '', TAB = 'Models', MODE = 'real';
let MSUB = null, TURN_DRILL = null, NODE_DRILL = null, RETURN = null, W = [], FILTER = '';
function clearNodePrompt() {}
function clearTrace() {}
let TRACE = null;
const EXPANDED = new Set(), TREND_TABS = ['Models'];
let trendRenders = 0;
function renderTrends() { trendRenders++; }
function render() {} function curScope() { return location.hash.startsWith('#/s/') ? {kind:'s'} : {kind:'m'}; }
function tabsFor() { return ['Overview']; } function distinctYears() { return []; }
function closeStartupWarning() {} function closeWhatsNew() {} function closeTheme() {}
function closeWhatif() {} function closePrices() {} function closeRange() {}
function whatifShown() { return []; } function stepWhatif() {} function whatifFlip() {}
function armWhatif() {} function openTheme() {} function renderPrices() {} function stepTrend() {}
function openPrices() {} function openTrends() {} function openRange() {} function applyRange() {}
function sidebarList() { return null; } function focusOrder() { return []; } function clearMsub() {}
function go(kind, arg) { location.hash = kind ? '#/' + kind + '/' + encodeURIComponent(arg) : '#/'; }
function toggleWhatif() {} function setBrowse() {} function openWhatsNew() {}
"""
            + functions
            + handler
            + """
function event(key) {
  const e = {key, target:{matches(){return false}}, metaKey:false, ctrlKey:false, altKey:false,
    prevented:false, preventDefault(){this.prevented=true}};
  keyHandler(e); return e;
}

assert.equal(event('l').prevented, true);
assert.equal(TRENDS.drillTab, 'Sessions');
assert.equal(event('h').prevented, true);
assert.equal(TRENDS.drillTab, 'Economics');

TRENDS.drillTab = 'Sessions';
const origin = location.hash;
openTrendSession('s1');
assert.equal(location.hash, '#/s/s1');
assert.equal(TRENDS.open, false);
resetScopeState(); // hashchange entering the session
assert.ok(RETURN);
assert.equal(event('Escape').prevented, false);
assert.equal(location.hash, origin);
resetScopeState(); // hashchange returning to Trends
assert.equal(TRENDS.open, true);
assert.equal(TRENDS.drill.kind, 'model');
assert.equal(TRENDS.drillTab, 'Sessions');
assert.equal(RETURN, null);

location.hash = '#/s/s1';
TRENDS = {open:true, tab:'Models', drill:{kind:'model', key:'target'}, drillTab:'Sessions'};
const existingReturn = {from:'#/m/2026-09', to:'#/s/s1', marker:true};
RETURN = existingReturn;
const before = trendRenders;
openTrendSession('s1');
assert.equal(location.hash, '#/s/s1');
assert.equal(RETURN, existingReturn);
assert.equal(TRENDS.open, false);
assert.equal(TRENDS.drill, null);
assert.equal(trendRenders, before + 1);
""",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_chart_metric_starts_from_the_tui_and_formats_tokens_in_shipped_js():
    app = app_with([workflow("a", "2026-06-01 12:00:00")])
    assert ot.build_payload(app)["meta"]["startTokens"] is False
    app.chart_tokens = True
    assert ot.build_payload(app)["meta"]["startTokens"] is True
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript behavior check: Node.js is not installed (required in CI)")
        return
    source = _js_source()
    start = source.index("const money = v =>")
    helpers = source[start : source.index("const pct = ", start)]
    start = source.index("const cost = w =>")
    shipped = source[start : source.index("function setChartMetric(", start)]
    start = source.index("const periodTip = ")
    shipped += source[start : source.index("\n", start) + 1]
    harness = (
        "let MODE = 'real', METRIC = 'cost';\n"
        + helpers
        + shipped
        + r"""
const row = {cost: 2.5, tokens: 1234567}, w = {real: 3, api: 4, tokens: 1500};
const out = {cost: [chartVal(row), wChartVal(w), chartLabel(2.5), chartExact(2.5), chartNoun()]};
METRIC = 'tokens';
out.tokens = [chartVal(row), wChartVal(w), chartLabel(1234567), chartExact(1500), chartNoun(),
  chartLabel(0)];
out.labels = [41.4e6, 265.7e6, 999.4e6, 999.6e6, 9.96e6, 999, 3e9].map(chartLabel);
out.tip = [periodTip('2026-06-01', row), periodTip('2026-06-02', undefined)];
console.log(JSON.stringify(out));
"""
    )
    result = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    actual = json.loads(result.stdout)
    # Trends tooltips keep both figures whichever metric the bars plot.
    assert actual["tip"] == ["2026-06-01\n$2.50 · 1.2M tokens", "2026-06-02\nno usage"]
    assert actual["cost"] == [2.5, 3, "$2.50", "$2.50", "spend"]
    assert actual["tokens"] == [1234567, 1500, "1.2M", "1.5k", "tokens", ""]
    from opentab.presentation.formatting import token_label

    values = [41.4e6, 265.7e6, 999.4e6, 999.6e6, 9.96e6, 999, 3e9]
    assert actual["labels"] == [token_label(v) for v in values]


_RAW_XSS = "</script><img src=x onerror=alert(1)> __PAYLOAD__ ${template} {{value}}"


class RawTraceStore(ToolsExplorerFakeStore, NodesFakeStore):
    records_reasoning = False

    def __init__(self, workflows):
        super().__init__(workflows)
        self.raw_reads = []

    def supports_turn_content(self, workflow_id):
        return True

    def message_timeline(self, workflow_id):
        rows = super().message_timeline(workflow_id)
        for i, row in enumerate(rows):
            row["content_key"] = "turn:" + str(i)
        rows[1]["depth"] = 1
        return rows

    def turn_content(self, workflow_id, content_key=None):
        assert content_key is not None, "web must request one full turn, never previews"
        self.raw_reads.append((workflow_id, None, content_key))
        return {
            content_key: [
                {"kind": "text", "text": "Narration " + _RAW_XSS},
                {"kind": "reasoning", "text": "Reasoning " + _RAW_XSS},
                {
                    "kind": "tool",
                    "name": "Bash " + _RAW_XSS,
                    "args": "command " + _RAW_XSS,
                    "params": [("cwd", _RAW_XSS)],
                    "status": "completed",
                    "output": _RAW_XSS + "\n" + "\n".join("line " + str(i) for i in range(12)),
                },
            ]
        }

    def node_timeline(self, root_id, node_id):
        rows = self.message_timeline(root_id)
        return [dict(rows[1 if node_id == "ses_sub" else 0], depth=0)]

    def node_turn_content(self, root_id, node_id, content_key=None):
        content = self.turn_content(root_id, content_key)
        self.raw_reads[-1] = (root_id, node_id, content_key)
        return content


def _raw_trace_app(*options):
    args = cli.parse_args(["web", "--no-state", *options])
    w = workflow("w1", "2026-05-01")
    w.subagents = 1
    store = RawTraceStore([w])
    return ot.App(store, args), args


def _web_memory_server(app, *, traces=False):
    # Exercise the shipped handler and page cache without a socket/thread dependency.
    server = report.ReportServer.__new__(report.ReportServer)
    server.app = app
    server.allow_raw_content = traces
    server._page = server._node_snapshot = None
    server.server_address = ("127.0.0.1", 8321)
    return server


def _web_memory_get(server, path):
    import io
    from email.message import Message

    handler = report._Handler.__new__(report._Handler)
    handler.server = server
    handler.path = path
    handler.command = "GET"
    handler.request_version = "HTTP/1.1"
    handler.requestline = "GET " + path + " HTTP/1.1"
    handler.headers = Message()
    handler.headers["Host"] = "localhost:8321"
    handler.wfile = io.BytesIO()
    handler.do_GET()
    head, body = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
    return int(head.split()[1]), head, body


def test_web_raw_trace_cli_requires_static_details_and_accepts_both_modes():
    import contextlib
    import io

    errors = io.StringIO()
    with contextlib.redirect_stderr(errors):
        try:
            cli.parse_args(["web", "--html", "--allow-raw-content"])
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("raw static report without details must fail")
    assert "--include-details or --details-dir" in errors.getvalue()
    for options in ([], ["--html", "--include-details"], ["--html", "--details-dir", "details"]):
        assert cli.parse_args(["web", "--allow-raw-content", *options]).allow_raw_content


def test_web_raw_trace_gate_validation_and_full_execution_reads():
    from unittest.mock import patch
    from urllib.parse import urlencode

    app, _ = _raw_trace_app("--allow-raw-content")
    store = app.store
    server = _web_memory_server(app)
    with patch.object(
        app, "trace_owner", side_effect=AssertionError("gate before store resolution")
    ), patch.object(
        app, "session_turn_rows", side_effect=AssertionError("gate before timeline read")
    ):
        status, head, body = _web_memory_get(server, "/api/trace?session=w1&key=turn:0")
    assert status == 403 and not store.raw_reads
    assert b"Cache-Control: no-store" in head
    server.allow_raw_content = True
    extras = json.loads(_web_memory_get(server, "/api/session/w1")[2])
    assert extras["traces"] is True and extras["records_reasoning"] is False
    assert extras["turns"][1]["contentKey"] == "turn:1"
    assert extras["executions"]["1"]["id"] == "ses_sub"
    assert not store.raw_reads  # even flagged extras do not read event bodies
    for query in (
        {"session": "w1", "key": "turn:0"},
        {"session": "w1", "key": "turn:1"},  # descendant in the root timeline
        {"session": "w1", "key": "turn:1", "node": "ses_sub"},
    ):
        status, head, body = _web_memory_get(server, "/api/trace?" + urlencode(query))
        assert status == 200 and b"Cache-Control: no-store" in head
        assert json.loads(body)["events"][-1]["output"].startswith(_RAW_XSS)
    assert store.raw_reads == [
        ("w1", None, "turn:0"),
        ("w1", None, "turn:1"),
        ("w1", "ses_sub", "turn:1"),
    ]
    reads = list(store.raw_reads)
    for query in (
        "session=w1&key=",
        "session=w1&key=missing",
        "session=missing&key=turn:0",
        "session=w1&key=turn:0&node=ses_sub",
        "session=w1&key=turn:1&node=other-root",
        "session=w1&key=turn:0&key=turn:1",
        "session=w1&key=turn:0&extra=x",
        "session=w1",
        "session=w1&key=turn:0&node=",
    ):
        assert _web_memory_get(server, "/api/trace?" + query)[0] == 400
    assert store.raw_reads == reads
    app.all_workflows.append(app.all_workflows[0])
    assert _web_memory_get(server, "/api/trace?session=w1&key=turn:0")[0] == 400
    assert store.raw_reads == reads


def test_web_raw_trace_execution_listing_errors_preserve_other_details():
    import sqlite3
    from unittest.mock import patch

    for failure in ("nodes", "timeline", "duplicate"):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.html")
            app, args = _raw_trace_app("--html", path, "--include-details", "--allow-raw-content")
            if failure == "nodes":
                fault = patch.object(
                    app.store,
                    "workflow_nodes",
                    side_effect=sqlite3.OperationalError("private nodes"),
                )
            elif failure == "timeline":
                read = app.store.node_timeline

                def timeline(root_id, node_id, *, read=read):
                    if node_id == "ses_sub":
                        raise sqlite3.OperationalError("private timeline")
                    return read(root_id, node_id)

                fault = patch.object(app.store, "node_timeline", side_effect=timeline)
            else:
                nodes = app.session_node_rows("w1")
                fault = patch.object(app, "session_node_rows", return_value=[*nodes, nodes[1]])
            with fault:
                server = _web_memory_server(app, traces=True)
                status, _, body = _web_memory_get(server, "/api/session/w1")
                assert status == 200
                extras = json.loads(body)
                assert len(extras["turns"]) == 2 and extras["tools"] and extras["context"]
                assert not extras["traceUnavailable"]
                assert "private" not in json.dumps(extras)
                assert "1" not in extras["executions"]
                assert bool(extras["executions"]) == (failure != "nodes")
                assert report.html_command(app, args) == 0
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
                payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
                assert payload["sessionTraces"]["w1"]["turn:0"]
                assert payload["sessionTraces"]["w1"]["turn:1"]


def test_web_raw_trace_session_executions_identify_the_current_page_snapshot():
    from unittest.mock import patch

    app, _ = _raw_trace_app("--allow-raw-content")
    server = _web_memory_server(app, traces=True)
    server.page()
    old_snapshot = server._node_snapshot
    extras = json.loads(_web_memory_get(server, "/api/session/w1")[2])
    assert extras["nodeSnapshot"] == old_snapshot
    with patch.object(app, "reload"):
        server.reload()
    assert json.loads(_web_memory_get(server, "/api/session/w1")[2])["nodeSnapshot"] is None
    nodes = app.session_node_rows("w1")
    app._nodes_by_session["w1"] = list(reversed(nodes))
    server.page()
    extras = json.loads(_web_memory_get(server, "/api/session/w1")[2])
    assert extras["nodeSnapshot"] == server._node_snapshot != old_snapshot
    assert extras["executions"]["0"]["id"] == "ses_sub"
    server.allow_raw_content = False
    assert "nodeSnapshot" not in json.loads(_web_memory_get(server, "/api/session/w1")[2])


def test_web_raw_trace_default_payload_is_byte_identical_and_content_never_cached():
    from unittest.mock import patch

    from opentab.stores.cached import CachedStore
    from opentab.stores.remote import build_export

    app, args = _raw_trace_app()
    # Compare with the pre-feature projection, including field insertion order.
    baseline = json.dumps(report.session_extras(app, "w1"), separators=(",", ":"))
    payload = json.dumps(report.build_payload(app), separators=(",", ":"))
    args.allow_raw_content = True
    assert json.dumps(report.session_extras(app, "w1"), separators=(",", ":")) == baseline
    assert (
        json.dumps(report.session_extras(app, "w1", traces=False), separators=(",", ":"))
        == baseline
    )
    # generated timestamp is stable for this short call; no flag-related fields are added.
    flagged = report.build_payload(app)
    unflagged = json.loads(payload)
    flagged["meta"]["generated"] = unflagged["meta"]["generated"]
    assert json.dumps(flagged, separators=(",", ":")) == payload
    assert "contentKey" not in baseline and "traces" not in baseline
    server = _web_memory_server(app, traces=True)
    before = server.page()
    app.store = CachedStore(app.store, "test|raw-trace", args, persistent=False)
    assert report.session_trace_events(app, "w1", "turn:1")
    assert server.page() == before and _RAW_XSS not in before
    assert not app._trace_by_session and app._trace_full is None
    assert app.store._disk is None and app.store._fresh_wf is None
    with patch.object(
        app.store._store, "turn_content", side_effect=AssertionError("fleet raw read")
    ):
        fleet = json.dumps(build_export(app.store, "local"))
    assert _RAW_XSS not in fleet and "content_key" not in fleet


def test_web_raw_trace_demo_uses_only_fixtures_and_unsupported_is_empty():
    from unittest.mock import patch

    app, _ = _raw_trace_app("--allow-raw-content", "--demo")
    app.store.demo = True
    app.store.demo_scale = 1.0
    app.store.demo_cats = frozenset({"turns"})
    with patch.object(
        app.store, "turn_content", side_effect=AssertionError("real trace")
    ), patch.object(
        app.store, "node_turn_content", side_effect=AssertionError("real child trace")
    ), patch.object(app.store, "node_timeline", side_effect=AssertionError("real child turns")):
        extras = report._export_extras(app, "w1", True)
        assert extras["sessionTraces"]
        assert "refresh_cache" in json.dumps(extras)
        assert _RAW_XSS not in json.dumps(extras)
        child = extras["executions"]["1"]
        assert child["sessionTraces"]
    assert not app.store.raw_reads
    app, _ = _raw_trace_app()
    app.store.supports_turn_content = lambda wid: False
    assert report.session_trace_events(app, "w1", "turn:0") == []
    assert report.session_extras(app, "w1", traces=True)["traceUnavailable"]
    app.store.remote_trace_request = lambda *args: (_ for _ in ()).throw(AssertionError("SSH"))
    assert report.session_trace_events(app, "w1", "turn:0") == []
    assert "remote sessions" in report.session_extras(app, "w1", traces=True)["traceUnavailable"]
    assert not app.store.raw_reads


def test_web_raw_trace_static_exports_full_events_modes_and_xss():
    import stat

    with tempfile.TemporaryDirectory() as tmp:
        for separate in (False, True):
            path = os.path.join(tmp, "report.html")
            folder = os.path.join(tmp, "details")
            os.makedirs(folder, exist_ok=True)
            os.chmod(folder, 0o755)
            options = ["--html", path, "--allow-raw-content"]
            options += ["--details-dir", folder] if separate else ["--include-details"]
            app, args = _raw_trace_app(*options)
            assert report.html_command(app, args) == 0
            text = open(path, encoding="utf-8").read()
            payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
            assert text.count("</script>") == 2
            assert "<img src=x onerror=alert(1)>" not in text
            if separate:
                detail_path = os.path.join(folder, payload["detailFiles"]["w1"])
                extras = json.load(open(detail_path, encoding="utf-8"))
                if os.name != "nt":
                    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
                    assert stat.S_IMODE(os.stat(detail_path).st_mode) == 0o600
                assert "sessionTraces" not in json.dumps(payload)
            else:
                extras = payload["sessionExtras"]["w1"]
                assert "sessionTraces" not in extras
                extras["sessionTraces"] = payload["sessionTraces"]["w1"]
                if os.name != "nt":
                    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
            assert extras["sessionTraces"]["turn:1"][-1]["output"].startswith(_RAW_XSS)
            assert extras["sessionTraces"]["turn:1"][-1]["output"].endswith("line 11")
            # A descendant already in the root map is not embedded twice.
            assert extras["executions"]["1"]["sessionTraces"] == {}
            assert not app._trace_by_session


def test_web_raw_trace_static_exports_survive_individual_root_and_execution_read_errors():
    from unittest.mock import patch

    for separate in (False, True):
        for failed_scope in (None, "ses_sub"):
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "report.html")
                folder = os.path.join(tmp, "details")
                options = ["--html", path, "--allow-raw-content"]
                options += ["--details-dir", folder] if separate else ["--include-details"]
                app, args = _raw_trace_app(*options)
                read_root = app.store.turn_content

                def root_content(
                    workflow_id, content_key=None, *, failed_scope=failed_scope, read_root=read_root
                ):
                    if failed_scope is None and content_key == "turn:1":
                        raise OSError("/private/unreadable/root")
                    return read_root(workflow_id, content_key)

                def node_content(
                    root_id,
                    node_id,
                    content_key=None,
                    *,
                    failed_scope=failed_scope,
                    read_root=read_root,
                    store=app.store,
                ):
                    if node_id == failed_scope:
                        raise OSError("/private/unreadable/child")
                    content = read_root(root_id, content_key)
                    store.raw_reads[-1] = (root_id, node_id, content_key)
                    return content

                with patch.object(
                    app.store, "turn_content", side_effect=root_content
                ), patch.object(app.store, "node_turn_content", side_effect=node_content):
                    assert report.html_command(app, args) == 0
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
                payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
                if separate:
                    with open(
                        os.path.join(folder, payload["detailFiles"]["w1"]), encoding="utf-8"
                    ) as fh:
                        extras = json.load(fh)
                else:
                    extras = payload["sessionExtras"]["w1"]
                    extras["sessionTraces"] = payload["sessionTraces"]["w1"]
                assert "/private/unreadable" not in json.dumps(extras)
                assert len(extras["turns"]) == 2
                assert extras["sessionTraces"]["turn:0"]
                child = extras["executions"]["1"]
                assert child["turns"][0]["contentKey"] == "turn:1"
                if failed_scope is None:
                    assert not extras["sessionTraces"].get("turn:1")
                    assert child["sessionTraces"]["turn:1"]
                else:
                    assert extras["sessionTraces"]["turn:1"]
                    # An explicit empty entry blocks fallback to a same-key root trace.
                    assert child["sessionTraces"]["turn:1"] == []


def test_web_raw_trace_export_keeps_ambiguous_keys_fail_closed():
    from unittest.mock import patch

    app, _ = _raw_trace_app("--allow-raw-content")
    rows = app.session_turn_rows("w1")
    with patch.object(app, "session_turn_rows", return_value=[*rows, rows[0]]):
        extras = report._export_extras(app, "w1", True)
    assert not extras["sessionTraces"].get("turn:0")
    assert ("w1", None, "turn:0") not in app.store.raw_reads
    assert extras["sessionTraces"]["turn:1"]


def test_web_raw_trace_browser_caps_navigation_xss_and_stale_fetches():
    node = shutil.which("node")
    assert node is not None, "Node.js is required for trace browser verification"
    from opentab.tui.trace import (
        TRACE_OUTPUT_LINES,
        TRACE_PARAM_LINES,
        TRACE_PROSE_LINES,
        TRACE_VALUE_LINES,
    )

    app, _ = _raw_trace_app("--allow-raw-content")
    payload = report.build_payload(app)
    extras = report._export_extras(app, "w1", True)
    events = extras["sessionTraces"]["turn:0"]
    events[0]["text"] += "\n" + "\n".join("prose " + str(i) for i in range(45))
    events[-1]["args"] += "\n" + "\n".join("arg " + str(i) for i in range(12))
    events[-1]["params"] = [("param " + str(i), _RAW_XSS) for i in range(8)]
    events[-1]["params"][0] = ("command", "\n".join("command line " + str(i) for i in range(13)))
    events.append({"kind": "tool", "name": "Second call", "status": "error", "output": "failure"})
    payload["sessionExtras"] = {"w1": {k: v for k, v in extras.items() if k != "sessionTraces"}}
    payload["sessionTraces"] = {"w1": extras["sessionTraces"]}
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    shipped += re.search(r"window.addEventListener\('popstate', e => \{.*?\n\}\);", source, re.S)[0]
    result = subprocess.run(
        [node, "-"],
        input=_WEB_DOM_JS
        + "\n"
        + "document.getElementById('opentab-data').textContent = "
        + json.dumps(json.dumps(payload))
        + ";\n"
        + "global.requestAnimationFrame = () => 1; global.cancelAnimationFrame = () => {};\n"
        + shipped
        + "\nassert.deepEqual(TRACE_LIMITS, "
        + json.dumps(
            {
                "output": TRACE_OUTPUT_LINES,
                "params": TRACE_PARAM_LINES,
                "value": TRACE_VALUE_LINES,
                "prose": TRACE_PROSE_LINES,
            }
        )
        + ");\n"
        + r"""
let renderCount = 0;
function render() { renderCount++; ensureExtras(curScope()); renderDetail(curScope(), []); }
const view = document.getElementById('view');
function all(el, tag) { return [...(el.tag === tag ? [el] : []), ...el.children.flatMap(n => all(n, tag))]; }
Node.prototype.getBoundingClientRect = function() { return {top: 120}; };
Node.prototype.closest = function(selector) {
  for (let n = this; n; n = n.parent) if (selector === '.trace-body' && n.className === 'trace-body') return n;
  return null;
};
Node.prototype.replaceWith = function(node) {
  const index = this.parent.children.indexOf(this);
  this.parent.children[index] = node; node.parent = this.parent;
};
function key(key) { listeners.keydown({key, preventDefault(){}, stopPropagation(){}}); }
function button(text) { return all(view, 'button').find(n => n.textContent.includes(text) || (n.attrs['aria-label'] || '').includes(text)); }
function click(text) { const b = button(text); assert.ok(b, text); b.events.click({currentTarget:b, stopPropagation(){}}); }
assert.ok(traceBlock('x'.repeat(5000) + '\nsecond', 10).textContent.includes('second'));
assert.ok(!traceBlock('x'.repeat(5000) + '\nsecond', 6, true).textContent.includes('second'));
const scrolls = []; window.scrollBy = (x, y) => scrolls.push(y);
document.querySelector = selector => all(view, 'section').find(n => selector === '[data-trace-call="' + n.attrs['data-trace-call'] + '"]')
  || all(view, 'button').find(n => selector === '[data-trace-focus="' + n.attrs['data-trace-focus'] + '"]')
  || (selector === '.trace-controls' ? all(view, 'div').find(n => n.className === 'trace-controls') : null);
TAB = 'Turns'; render(); TURN_DRILL = 0; render();
all(view, 'tr').find(n => n.attrs['aria-label'] === 'Open trace for turn 1').events.click();
assert.equal(TRACE.key, 'turn:0');
const turnNav = all(view, 'nav').find(n => n.attrs['aria-label'] === 'Turn navigation');
assert.ok(turnNav); assert.equal(turnNav.children[1].className, 'trace-stepper');
assert.deepEqual(turnNav.children[1].children.map(n => n.textContent), ['← Previous', 'Turn 1 of 2', 'Next →']);
const callNav = all(view, 'div').find(n => n.attrs['aria-label'] === 'Tool call navigation');
assert.ok(callNav); assert.equal(callNav.parent.className, 'trace-actions');
assert.equal(callNav.parent.children[1].textContent, 'Expand all');
key('j'); key('k'); assert.deepEqual(scrolls, [56,-56]);
assert.ok(view.textContent.includes("doesn't record reasoning text"));
assert.ok(view.textContent.includes('Narration'));
assert.ok(view.textContent.includes('Reasoning'));
assert.ok(view.textContent.includes('</script><img src=x onerror=alert(1)> __PAYLOAD__ ${template} {{value}}'));
assert.equal(all(view, 'img').length, 0); assert.equal(all(view, 'script').length, 0);
assert.ok(!view.textContent.includes('line 11'));
assert.ok(!view.textContent.includes('prose 44'));
assert.ok(!view.textContent.includes('param 7'));
assert.ok(!view.textContent.includes('arg 11'));
const beforeExpand = renderCount, originalPane = view.children[0];
click('Arguments · preview');
assert.equal(renderCount, beforeExpand); assert.equal(view.children[0], originalPane);
assert.equal(document.activeElement.attrs['data-trace-focus'], 'input-2');
assert.equal(scrolls.at(-1), 0);
assert.ok(view.textContent.includes('arg 11')); assert.ok(view.textContent.includes('param 7'));
assert.ok(view.textContent.includes('command line 12'));
assert.ok(!all(view, 'pre').some(n => n.textContent.includes('\nline 11'))); // Output stays collapsed.
assert.equal(TRACE.outputs.size, 0); assert.ok(!view.textContent.includes('prose 44'));
key('$'); assert.ok(view.textContent.includes('arg 11')); // Cost changes preserve input expansion.
click('Arguments · full'); assert.ok(!view.textContent.includes('arg 11'));
assert.ok(!view.textContent.includes('command line 12')); assert.ok(!view.textContent.includes('param 7'));
const beforeOutputExpand = renderCount;
click('Output · preview'); assert.ok(view.textContent.includes('line 11'));
assert.equal(renderCount, beforeOutputExpand);
assert.equal(document.activeElement.attrs['data-trace-focus'], 'output-2');
assert.equal(scrolls.at(-1), 0); // The toggle keeps its viewport anchor.
assert.ok(!view.textContent.includes('prose 44')); // One output expands independently.
assert.ok(!view.textContent.includes('arg 11')); assert.ok(!view.textContent.includes('param 7'));
const selected = TRACE;
key('$'); assert.equal(TRACE, selected); assert.ok(view.textContent.includes('line 11'));
click('Output · full'); assert.ok(!view.textContent.includes('line 11'));
click('Output · preview');
click('Arguments · preview');
click('Expand all');
assert.ok(view.textContent.includes('line 11')); assert.ok(view.textContent.includes('prose 44'));
assert.ok(view.textContent.includes('param 7')); assert.ok(view.textContent.includes('arg 11'));
click('Collapse all'); assert.equal(TRACE.outputs.size, 0); assert.equal(TRACE.inputs.size, 0);
assert.ok(!view.textContent.includes('arg 11')); assert.ok(!view.textContent.includes('param 7'));
assert.ok(!view.textContent.includes('line 11')); TRACE.selected = null;
key(']'); assert.equal(TRACE.selected, 2);
assert.deepEqual(document.activeElement.scrolled, {block:'nearest'});
key(']'); assert.equal(TRACE.selected, 3);
key(']'); assert.equal(TRACE.selected, 3);
key('['); assert.equal(TRACE.selected, 2);
const traceHistoryDepth = history.entries.length;
assert.equal(button('Previous turn').attrs.disabled, '');
click('Next turn'); assert.equal(TRACE.key, 'turn:1');
assert.ok(view.textContent.includes('Turn 2 of ' + EXTRAS.turns.length));
assert.equal(history.entries.length, traceHistoryDepth); // Stepping doesn't bury the list in history.
assert.equal(TRACE.outputs.size, 0); assert.equal(TRACE.inputs.size, 0); assert.equal(TRACE.expanded, false);
click('Previous turn'); assert.equal(TRACE.key, 'turn:0');
const originalPrompt = EXTRAS.turns[1].promptId;
EXTRAS.turns[1].promptId = 'different-prompt';
click('Next turn'); assert.equal(TURN_DRILL, 1); assert.equal(history.state.traceGroup, 1);
assert.equal(button('Next turn').attrs.disabled, '');
stepTraceTurn(1); assert.equal(TRACE.key, 'turn:1');
history.back(); assert.equal(TRACE, null); assert.equal(TURN_DRILL, 0);
assert.equal(TAB, 'Turns'); // Back returns to the original list, not the stepped-to prompt.
EXTRAS.turns[1].promptId = originalPrompt;
openTrace(EXTRAS.turns[0]);
key('Escape'); assert.equal(TRACE, null); assert.equal(TURN_DRILL, 0); assert.equal(TAB, 'Turns');
assert.ok(view.textContent.includes('Select a turn'));
TAB = 'Subagents'; openExecution(1);
assert.ok(view.textContent.includes('Execution turns'));
all(view, 'tr').find(n => n.attrs['aria-label'] === 'Open execution turn 1').events.click();
assert.equal(TRACE.node, 'ses_sub'); assert.equal(TRACE.key, 'turn:1');
assert.equal(button('Previous turn').attrs.disabled, '');
assert.equal(button('Next turn').attrs.disabled, '');
stepTraceTurn(1); assert.equal(TRACE.key, 'turn:1'); // Never step out of this execution.
const childTurns = EXTRAS.executions['1'].turns;
childTurns.push({...childTurns[0], contentKey:null}, {...childTurns[0], contentKey:'child-only'});
EXTRAS.executions['1'].sessionTraces['child-only'] = [{kind:'text', text:'SECOND CHILD TURN'}];
render(); click('Next turn'); assert.equal(TRACE.key, 'child-only'); assert.equal(TRACE.node, 'ses_sub');
assert.ok(view.textContent.includes('SECOND CHILD TURN')); assert.ok(view.textContent.includes('Turn 3 of 3'));
click('Previous turn'); assert.equal(TRACE.key, 'turn:1');
childTurns.splice(1);
assert.ok(view.textContent.includes('</script><img src=x onerror=alert(1)>'));
EXTRAS.executions['1'].sessionTraces['turn:1'] = [];
openTrace(EXTRAS.executions['1'].turns[0], 'ses_sub', true);
assert.deepEqual(TRACE.events, []); // Failed child reads never fall back to root events.
assert.ok(!view.textContent.includes('Narration'));
delete EXTRAS.executions['1'].sessionTraces['turn:1'];
click('Back to turns'); assert.equal(TRACE, null); assert.equal(NODE_DRILL, 1);
history.back(); assert.equal(NODE_DRILL, null);
assert.equal(requests.length, 0); // Static root and child events work without any fetch.
(async () => {
  const tick = () => new Promise(resolve => setImmediate(resolve));
  META.serve = true; META.nodeSnapshot = EXTRAS.nodeSnapshot = 'page-one';
  TAB = 'Turns'; TURN_DRILL = 0; render();
  openTrace(EXTRAS.turns[0]);
  const request = requests.at(-1), pending = TRACE;
  assert.ok(request.url.startsWith('/api/trace?'));
  assert.equal(request.options.cache, 'no-store');
  assert.equal(TRACE.loading, true);
  resetScopeState();
  assert.equal(TRACE, null); assert.equal(pending.controller.signal.aborted, true);
  request.resolve({ok:true, json:() => Promise.resolve({events:[{kind:'text',text:'STALE SECRET'}]})});
  await tick(); assert.equal(TRACE, null); assert.ok(!view.textContent.includes('STALE SECRET'));
  EXTRAS.id = 'w1'; TAB = 'Subagents'; NODE_DRILL = 1;
  // Another tab refreshed the server and reordered its execution list. Never
  // display the fetched ordinal under this tab's old execution header.
  EXTRAS.nodeSnapshot = 'page-two';
  EXTRAS.executions['1'].turns[0].model = 'WRONG EXECUTION MODEL';
  render(); assert.ok(view.textContent.includes('Page snapshot expired'));
  assert.ok(!view.textContent.includes('WRONG EXECUTION MODEL'));
  EXTRAS.nodeSnapshot = null;
  render(); assert.ok(view.textContent.includes('Page snapshot expired'));
  EXTRAS.nodeSnapshot = 'page-one';
  render(); assert.ok(view.textContent.includes('WRONG EXECUTION MODEL'));
  openTrace(EXTRAS.executions['1'].turns[0], 'ses_sub');
  const child = requests.at(-1);
  assert.equal(new URL('http://local' + child.url).searchParams.get('node'), 'ses_sub');
  child.resolve({ok:true, json:() => Promise.resolve({events:[{kind:'text',text:'CHILD LIVE CONTENT'},
    {kind:'tool',name:'shell',params:[['command',Array.from({length:13}, (_,i) => 'child command ' + i).join('\n')]]}]})});
  await tick(); assert.ok(view.textContent.includes('CHILD LIVE CONTENT'));
  assert.ok(!view.textContent.includes('child command 12'));
  click('Arguments · preview'); assert.ok(view.textContent.includes('child command 12'));
  assert.equal(TRACE.node, 'ses_sub');
  TAB = 'Overview'; render(); assert.equal(TRACE, null);
  TAB = 'Turns'; openTrace(EXTRAS.turns[0]);
  requests.at(-1).reject(new Error('/private/backend/path'));
  await tick(); assert.ok(view.textContent.includes('Trace unavailable'));
  assert.ok(!view.textContent.includes('/private/backend/path'));
  clearTrace();
  // Per-session files retain the same trace scopes through ensureExtras.
  META.serve = false; DATA.detailFiles = {w1:'one.json'}; META.detailsDir = 'details/';
  delete DATA.sessionExtras; delete DATA.sessionTraces; EXTRAS.id = null;
  ensureExtras(curScope());
  assert.equal(requests.at(-1).url, 'details/one.json');
  requests.at(-1).resolve({ok:true, json:() => Promise.resolve("""
        + json.dumps(extras)
        + r""")});
  await tick(); assert.equal(EXTRAS.traces, true);
  TAB = 'Subagents'; NODE_DRILL = 1;
  openTrace(EXTRAS.executions['1'].turns[0], 'ses_sub');
  assert.ok(view.textContent.includes('</script><img src=x onerror=alert(1)>'));
})().catch(e => { console.error(e); process.exitCode = 1; });
""",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_web_raw_trace_startup_announces_mode_and_warns_beyond_loopback():
    import contextlib
    import io
    from unittest.mock import patch

    class Server:
        def __init__(self, address, app, *, allow_raw_content=False):
            self.server_address = address
            self.allow_raw_content = allow_raw_content

        def page(self):
            pass

        def serve_forever(self):
            pass

        def shutdown(self):
            pass

        def server_close(self):
            pass

    for bind in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        for traces in (False, True):
            app, args = _raw_trace_app(*(["--allow-raw-content"] if traces else []))
            args.bind, args.port, args.web = bind, 8321, False
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(report, "ReportServer", Server), contextlib.redirect_stdout(
                stdout
            ), contextlib.redirect_stderr(stderr):
                assert report.serve_command(app, args) == 0
            assert ("raw traces enabled" in stdout.getvalue()) == traces
            assert ("anyone reaching this port can read tool output" in stderr.getvalue()) == (
                traces and bind == "0.0.0.0"
            )


def _opencode_child_trace_app(folder):
    import sqlite3

    db = os.path.join(folder, "opencode.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        create table session (id text primary key, parent_id text, title text,
                              directory text, agent text, time_created integer);
        create table message (id text primary key, session_id text, data text);
        create table part (id text primary key, message_id text, session_id text, data text);
        insert into session values ('root', null, 'Parent delegates everything', '/work/demo', null, 1760000000000);
        insert into session values ('child', 'root', 'Implementation', '/work/demo', 'builder', 1760000001000);
    """
    )
    for mid, sid, role, created in (
        ("root-user", "root", "user", 1760000000000),
        ("child-user", "child", "user", 1760000001000),
        ("child-turn", "child", "assistant", 1760000002000),
    ):
        data = {
            "role": role,
            "time": {"created": created},
            "providerID": "anthropic",
            "modelID": "claude-sonnet-4",
            "tokens": {"input": 100, "output": 20},
            "cost": 0.1,
        }
        conn.execute("insert into message values (?,?,?)", (mid, sid, json.dumps(data)))
    parts = [
        (
            "root-prompt",
            "root-user",
            "root",
            {"type": "text", "text": "Delegate the implementation"},
        ),
        ("child-prompt", "child-user", "child", {"type": "text", "text": "Implement the feature"}),
        (
            "narration",
            "child-turn",
            "child",
            {"type": "text", "text": "Implementation happened here"},
        ),
        ("reasoning", "child-turn", "child", {"type": "reasoning", "text": "Child reasoning"}),
        (
            "call",
            "child-turn",
            "child",
            {
                "type": "tool",
                "tool": "bash",
                "state": {
                    "status": "completed",
                    "input": {"command": "python3 run_tests.py", "description": "run tests"},
                    "output": _RAW_XSS + "\nAll child tests passed",
                },
            },
        ),
    ]
    conn.executemany(
        "insert into part values (?,?,?,?)", [(p, m, s, json.dumps(d)) for p, m, s, d in parts]
    )
    conn.commit()
    conn.close()
    args = cli.parse_args(
        [
            "web",
            "--db",
            db,
            "--harness",
            "opencode",
            "--allow-raw-content",
            "--no-state",
            "--no-cache",
        ]
    )
    return ot.App(ot.Store(db, args), args)


def test_web_raw_trace_opencode_all_work_in_subagent_is_read_and_exported():
    from urllib.parse import urlencode

    with tempfile.TemporaryDirectory() as tmp:
        app = _opencode_child_trace_app(tmp)
        try:
            import argparse

            path = os.path.join(tmp, "rollups.json")
            app.store = ot.CachedStore(
                app.store,
                "opencode|" + app.store.db,
                argparse.Namespace(no_cache=False, demo=False),
                path=path,
            )
            app.store.workflows()
            app.store.model_breakdown()
            with open(path, "rb") as fh:
                cached_before = fh.read()
            assert _RAW_XSS.encode() not in cached_before
            extras = report.session_extras(app, "root", traces=True)
            assert [t["contentKey"] for t in extras["turns"]] == ["child-turn"]
            assert extras["turns"][0]["depth"] == 1
            child = next(e for e in extras["executions"].values() if e["id"] == "child")
            assert child["turns"][0]["contentKey"] == "child-turn"
            assert child["turns"][0]["depth"] == 0
            server = _web_memory_server(app, traces=True)
            for query in (
                {"session": "root", "key": "child-turn"},
                {"session": "root", "node": "child", "key": "child-turn"},
            ):
                status, _, body = _web_memory_get(server, "/api/trace?" + urlencode(query))
                assert status == 200
                events = json.loads(body)["events"]
                assert [e["kind"] for e in events] == ["text", "reasoning", "tool"]
                assert events[-1]["output"].endswith("All child tests passed")
                assert events[-1]["args"] == "python3 run_tests.py"
            embedded = report._export_extras(app, "root", True)
            assert json.loads(json.dumps(embedded["sessionTraces"]["child-turn"])) == events
            assert (
                next(e for e in embedded["executions"].values() if e["id"] == "child")[
                    "sessionTraces"
                ]
                == {}
            )
            assert not app._trace_by_session
            with open(path, "rb") as fh:
                assert fh.read() == cached_before
        finally:
            app.store.conn.close()


def test_web_raw_trace_backend_errors_and_reused_execution_keys_fail_safely():
    from unittest.mock import patch

    app, _ = _raw_trace_app("--allow-raw-content")
    server = _web_memory_server(app, traces=True)
    with patch.object(app.store, "turn_content", side_effect=OSError("/private/secret/path")):
        status, _, body = _web_memory_get(server, "/api/trace?session=w1&key=turn:0")
        assert status == 500 and b"/private/secret/path" not in body
    # A harness may reuse the same key for different execution-scoped events.
    with patch.object(
        app.store,
        "node_turn_content",
        return_value={"turn:1": [{"kind": "text", "text": "distinct child"}]},
    ):
        extras = report._export_extras(app, "w1", True)
    assert extras["sessionTraces"]["turn:1"][0]["text"] != "distinct child"
    assert extras["executions"]["1"]["sessionTraces"]["turn:1"] == [
        {"kind": "text", "text": "distinct child"}
    ]
    # A stale URL is checked against the current turn rows before another content read.
    reads = list(app.store.raw_reads)
    with patch.object(app, "session_turn_rows", return_value=[]):
        assert _web_memory_get(server, "/api/trace?session=w1&key=turn:0")[0] == 400
    assert app.store.raw_reads == reads


def test_web_raw_trace_demo_cli_exports_only_fake_root_and_execution_events():
    import sys

    with tempfile.TemporaryDirectory() as tmp:
        app = _opencode_child_trace_app(tmp)
        db = app.store.db
        app.store.conn.close()
        path = os.path.join(tmp, "demo.html")
        env = dict(os.environ, PYTHONPATH=os.path.abspath("src"))
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "opentab",
                "web",
                "--harness",
                "opencode",
                "--db",
                db,
                "--html",
                path,
                "--include-details",
                "--allow-raw-content",
                "--demo",
                "--no-state",
                "--no-cache",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert "raw traces enabled" in result.stdout
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        payload = json.loads(re.search(r'id="opentab-data">(.*?)</script>', text, re.S)[1])
        assert payload["meta"]["demo"] is True
        assert payload["sessionTraces"]["root"]
        assert "Implementation happened here" not in text and _RAW_XSS not in text
        assert "refresh_cache" in json.dumps(payload["sessionTraces"])
        assert payload["sessionExtras"]["root"]["executions"]
        assert all(
            e["sessionTraces"] for e in payload["sessionExtras"]["root"]["executions"].values()
        )


# --- Experimental session tags (live server only) ------------------------------------


def _tag_env(tmp, enabled=True):
    from unittest.mock import patch

    set_tags_pref(enabled, os.path.join(tmp, "s"))
    return patch.dict(
        os.environ,
        {
            "XDG_CONFIG_HOME": os.path.join(tmp, "c"),
            "XDG_DATA_HOME": os.path.join(tmp, "d"),
            "XDG_STATE_HOME": os.path.join(tmp, "s"),
        },
    )


def _serve(app):
    import threading

    server = report.ReportServer(("127.0.0.1", 0), app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _post_tags(base, body, origin=None, path="/api/tags"):
    import urllib.error
    import urllib.request

    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(base + path, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        return exc.code, json.loads(text) if text.startswith("{") else text


def _page_data(html):
    return json.loads(html.split('id="opentab-data">', 1)[1].split("</script>", 1)[0])


def test_web_tags_never_reach_static_reports_or_disabled_servers():
    import urllib.request

    with tempfile.TemporaryDirectory() as tmp, _tag_env(tmp):
        app = app_with([workflow("w1", "2026-05-01 10:00:00")])
        app.refresh_tags()
        key = app.session_tag_key(app.loaded[0])
        app.tags.set_tags(key, [], 0, create=["private-label"])
        static = ot.build_payload(app)
        assert "tags" not in static and "key" not in static["workflows"][0]
        assert "private-label" not in ot.render_html(static)
        # A live page carries them only while the switch is on.
        server, base = _serve(app)
        try:
            data = _page_data(urllib.request.urlopen(base + "/").read().decode())
            assert data["workflows"][0]["key"] == key
            assert [d["label"] for d in data["tags"]["defs"]] == ["private-label"]
            set_tags_pref(False)
            # A stale page that still shows controls cannot keep writing.
            status, body = _post_tags(base, {"key": key, "expected": 1, "tagIds": []})
            assert status == 403 and body["code"] == "disabled"
            server.reload()
            data = _page_data(urllib.request.urlopen(base + "/").read().decode())
            assert "tags" not in data and "key" not in data["workflows"][0]
            assert "private-label" not in urllib.request.urlopen(base + "/").read().decode()
        finally:
            server.shutdown()
            server.server_close()
        with open(os.path.join(tmp, "d", "opentab", "session-tags.json")) as fh:
            assert json.load(fh)["assignments"][key]["revision"] == 1  # nothing written


def test_web_live_tag_edits_are_exact_revisioned_and_bounded():
    import urllib.request

    with tempfile.TemporaryDirectory() as tmp, _tag_env(tmp):
        rows = [workflow("w1", "2026-05-01 10:00:00"), workflow("w2", "2026-05-01 11:00:00")]
        app = app_with(rows)
        app.refresh_tags()
        server, base = _serve(app)
        try:
            first = _page_data(urllib.request.urlopen(base + "/").read().decode())
            snapshot = first["meta"]["nodeSnapshot"]
            key = first["workflows"][0]["key"]
            status, body = _post_tags(base, {"key": key, "expected": 0, "create": ["perf"]})
            assert status == 200 and body["ok"] and body["assignment"]["rev"] == 1
            perf = body["assignment"]["ids"][0]
            assert body["defs"] == [{"id": perf, "label": "perf", "rev": 1, "affected": 1}]
            # The re-rendered page shows the edit without expiring node-prompt links.
            again = _page_data(urllib.request.urlopen(base + "/").read().decode())
            assert again["tags"]["assign"][key] == {"ids": [perf], "rev": 1}
            assert again["meta"]["nodeSnapshot"] == snapshot
            # A stale writer gets the current truth instead of overwriting it.
            status, body = _post_tags(base, {"key": key, "expected": 0, "tagIds": []})
            assert status == 409 and body["current"] == {"ids": [perf], "rev": 1}
            for bad in (
                {"key": key, "expected": "1", "tagIds": []},
                {"key": key, "expected": 1, "tagIds": [7]},
                {"key": key, "expected": 1, "tagIds": [], "extra": True},
                {"key": key, "expected": 1, "create": ["x"] * 17},
                [key],
            ):
                assert _post_tags(base, bad)[0] == 400, bad
            assert _post_tags(base, b"x" * (report.TAG_REQUEST_BYTES + 1))[0] == 400
            unknown = ot.SessionRef("elsewhere", "opencode", "w9").encode()
            assert _post_tags(base, {"key": unknown, "expected": 0, "create": ["x"]})[0] == 404
            status, _ = _post_tags(
                base, {"key": key, "expected": 1, "tagIds": []}, origin="http://evil.example"
            )
            assert status == 403
            fresh = json.loads(urllib.request.urlopen(base + "/api/tags").read().decode())
            assert fresh["tags"]["assign"][key]["ids"] == [perf]
        finally:
            server.shutdown()
            server.server_close()


def test_web_shipped_tag_filters_and_late_saves_stay_scoped():
    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser tag behavior"
    js = _js_source()
    block = js[js.index("let TAGS = DATA.tags") : js.index("function topSessionsTable(")]
    from opentab.annotations import parse_tag_query

    labels = {"tb": "bug", "ta": "Alpha", "tc": "client x", "ts": "Straße", "tu": "untagged"}
    parity = {}
    for query in (
        "",
        "fix  #bug login",
        "#AL",
        "#bug|client_x #a",
        "#client-X",
        "#nope x",
        "#untagged",
        "a #",
        "#bug ",
        "#bug|cl",
        "##bug",
        "#STRASSE",
        "#STRAẞE",
        "#bug\u0085#alpha",
        "#bug\u00a0x",
        "#bug\u001c",
        "#bug\ufeffx",
    ):
        parsed = parse_tag_query(query, labels)
        groups = [sorted(g) for g in parsed.filter.groups] if parsed.filter else []
        parity[query] = {
            "text": parsed.text,
            "groups": groups,
            "unknown": list(parsed.unknown),
            "partial": parsed.partial,
        }
    script = (
        "const PY_PARSE = "
        + json.dumps(parity)
        + ";\n"
        + r"""
const assert = require('assert');
const DATA = { tags: { editable: true, defs: [{id: 'tb', label: 'bug', rev: 1}, {id: 'ta', label: 'Alpha', rev: 1}, {id: 'tc', label: 'client x', rev: 1}, {id: 'ts', label: 'Straße', rev: 1}, {id: 'tu', label: 'untagged', rev: 1}],
  assign: { k1: { ids: ['tb', 'ta'], rev: 2 }, k2: { ids: ['ta', 'gone'], rev: 1 } } } };
const META = { serve: true, demo: false };
let FILTER = '';
const document = { activeElement: null, getElementById: () => ({ hidden: true, textContent: '' }) };
let renders = 0; const render = () => { renders += 1; };
const h = () => ({});
let pending = [];
const fetch = (url, opts) => new Promise(resolve => pending.push({ url, opts, resolve }));
"""
        + block
        + r"""
renderTagPick = () => {};
const w1 = { key: 'k1', title: 'one' }, w2 = { key: 'k2', title: 'two' }, w3 = { key: 'k3', title: 'three' };
assert.deepStrictEqual(tagLabels(w1), ['Alpha', 'bug']);
assert.deepStrictEqual(tagLabels(w2), ['Alpha', '?gone']);
FILTER = '#alpha #bug';
assert.deepStrictEqual([w1, w2, w3].filter(tagMatches), [w1]);
FILTER = '#bug|alpha';
assert.deepStrictEqual([w1, w2, w3].filter(tagMatches), [w1, w2]);
FILTER = '#untagged';
assert.deepStrictEqual([w1, w2, w3].filter(tagMatches), [w3]);
FILTER = '#nope';
assert.deepStrictEqual([w1, w2, w3].filter(tagMatches), []);
// The browser parses `/` exactly like the TUI (annotations.parse_tag_query).
for (const [q, want] of Object.entries(PY_PARSE)) {
  FILTER = q;
  const got = tagQuery();
  assert.deepStrictEqual({ text: got.text, groups: got.groups.map(g => [...g].sort()), unknown: got.unknown, partial: got.partial }, want, q);
}
// The editor treats a name that types like an existing tag as that tag, not a draft.
openTagEditor(w3); tagPickCommit('Client_X');
assert.ok(TAGPICK.checked.has('tc') && !TAGPICK.drafts.length); closeTagPick();
// With legacy colliding names, an exact spelling picks its own tag (like session_tags._owner).
TAGS.defs = TAGS.defs.concat([{ id: 'tl', label: 'client-x', rev: 1 }]);
openTagEditor(w3); tagPickCommit('client-x');
assert.ok(TAGPICK.checked.has('tl') && !TAGPICK.checked.has('tc')); closeTagPick();
TAGS.defs = TAGS.defs.filter(d => d.id !== 'tl');
// Length counts characters like the server; a refused name is not silently dropped.
openTagEditor(w3); tagPickCommit('😀'.repeat(21));
assert.equal(TAGPICK.drafts.length, 1); assert.equal(TAGPICK.error, ''); closeTagPick();
openTagEditor(w3); TAGPICK.q = 'x'.repeat(41); saveTags();
assert.equal(pending.length, 0); assert.ok(TAGPICK.error.includes('40')); closeTagPick();
// Renaming a tag keeps an active filter on it.
FILTER = '#bug|alpha fix'; renameFilterToken('bug', 'defect');
assert.equal(FILTER, '#defect|alpha fix');
assert.equal(completedFilter('fix\u00a0#bu', 'bug'), 'fix\u00a0#bug ');
assert.equal(completedFilter('#bug|cl', 'client x'), '#bug|client-x ');
FILTER = 'fix\u00a0#bug|x  #b'; renameFilterToken('bug', 'defect');
assert.equal(FILTER, 'fix\u00a0#defect|x  #b');
// A save replaces the definitions: the parsed filter must see a newly created tag.
FILTER = '#cl';
assert.deepStrictEqual([...tagQuery().groups[0]], ['tc']);
TAGS.defs = TAGS.defs.concat([{ id: 'tn', label: 'client-new', rev: 1 }]);
assert.deepStrictEqual([...tagQuery().groups[0]].sort(), ['tc', 'tn']);
TAGS.defs = TAGS.defs.filter(d => d.id !== 'tn');
FILTER = '';
// A save for w1 that resolves after the user moved on to w2's editor.
openTagEditor(w1);
TAGPICK.checked.delete('tb');
saveTags();
const body = JSON.parse(pending[0].opts.body);
assert.deepStrictEqual(body, { key: 'k1', expected: 2, tagIds: ['ta'], create: [] });
closeTagPick();
openTagEditor(w2);
pending[0].resolve({ json: () => Promise.resolve({ ok: true, assignment: { ids: ['ta'], rev: 3 }, defs: DATA.tags.defs }) });
setTimeout(() => {
  assert.deepStrictEqual(TAGS.assign.k1, { ids: ['tb', 'ta'], rev: 2 });  // expired response ignored
  assert.strictEqual(TAGPICK.key, 'k2');                          // the other dialog untouched
  assert.strictEqual(TAGPICK.error, '');
  // A conflict keeps the dialog, shows what is there now and arms an informed replace.
  saveTags();
  pending[1].resolve({ json: () => Promise.resolve({ ok: false, code: 'stale', message: 'x', current: { ids: ['tb'], rev: 5 } }) });
  setTimeout(() => {
    assert.strictEqual(TAGPICK.rev, 5);
    assert.ok(TAGPICK.error.includes('#bug'));
    assert.deepStrictEqual(TAGS.assign.k2, { ids: ['ta', 'gone'], rev: 1 });  // not committed
    console.log('ok');
  }, 0);
}, 0);
"""
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr


def test_web_annotation_export_is_catalog_only_allowlisted_and_separate_from_details():
    with tempfile.TemporaryDirectory() as tmp, _tag_env(tmp):
        app = app_with([workflow("w1", "2026-05-01 10:00:00")])
        app.refresh_tags()
        key = app.session_tag_key(app.loaded[0])
        app.tags.set_tags(key, [], 0, create=["included,label"])
        missing = ot.SessionRef("missing", "opencode", "gone").encode()
        app.tags.set_tags(missing, [], 0, create=["outside-catalog"])
        app.tags.create("unused-definition")
        ordinary = report.build_payload(app)
        annotated = report.build_payload(app, include_annotations=True)
        assert "tags" not in ordinary and "key" not in ordinary["workflows"][0]
        assert "sessionExtras" not in annotated
        assert annotated["tags"]["editable"] is False
        assert set(annotated["tags"]["assign"]) == {key}
        assert [d["label"] for d in annotated["tags"]["defs"]] == ["included,label"]
        assert all(set(d) == {"id", "label"} for d in annotated["tags"]["defs"])
        assert set(annotated["tags"]["assign"][key]) == {"ids"}
        app.args.html = os.path.join(tmp, "annotations.html")
        app.args.include_annotations = True
        app.args.include_details = False
        assert report.html_command(app, app.args) == 0
        with open(app.args.html) as fh:
            actual = _page_data(fh.read())
        assert actual["tags"] == annotated["tags"]
        assert "outside-catalog" not in json.dumps(actual)
        assert "notes" not in actual and "sessionExtras" not in actual
        # Explicit requests fail before serializing or creating an output file.
        app.tags.disable()
        app.args.html = os.path.join(tmp, "refused.html")
        assert report.html_command(app, app.args) == 2
        assert not os.path.exists(app.args.html)


def test_web_annotation_export_rejects_no_state_demo_and_unreadable_records():
    with tempfile.TemporaryDirectory() as tmp, _tag_env(tmp):
        app = app_with([workflow("w1", "2026-05-01 10:00:00")])
        app.refresh_tags()
        for attr, value in (("notes_enabled", False),):
            old = getattr(app, attr)
            setattr(app, attr, value)
            try:
                report.build_payload(app, include_annotations=True)
                raise AssertionError("no-state must refuse annotations")
            except ValueError:
                pass
            finally:
                setattr(app, attr, old)
        app.store.demo = True
        try:
            report.build_payload(app, include_annotations=True)
            raise AssertionError("demo must refuse real annotations")
        except ValueError:
            pass
        app.store.demo = False
        app.tags.readable = False
        try:
            report.build_payload(app, include_annotations=True)
            raise AssertionError("broken is not an empty export")
        except ValueError:
            pass


def test_web_bulk_tags_are_atomic_exact_and_definition_deletion_counts_missing_roots():
    with tempfile.TemporaryDirectory() as tmp, _tag_env(tmp):
        app = app_with([workflow("a", "2026-05-01"), workflow("b", "2026-05-02")])
        app.refresh_tags()
        a, b = (app.session_tag_key(w) for w in app.loaded)
        app.tags.set_tags(a, [], 0, create=["X", "Y"])
        x, y = (next(t for t, label in app.tags.definitions() if label == v) for v in ("X", "Y"))
        app.tags.set_tags(b, [y], 0)
        missing = ot.SessionRef("retained", "opencode", "missing").encode()
        app.tags.set_tags(missing, [x], 0)
        server, base = _serve(app)
        try:
            status, out = _post_tags(base, {"op": "bulk", "targets": {a: 1, b: 0}, "add": [x]})
            assert status == 409 and not out["ok"]
            assert set(out["current"]["conflicts"]) == {b}
            assert app.tags.snapshot.tags_of(b) == (y,)
            status, out = _post_tags(base, {"op": "bulk", "targets": {a: 1, b: 1}, "add": [x]})
            assert status == 200 and out["ok"]
            assert set(out["tags"]["assign"][a]["ids"]) == {x, y}
            assert set(out["tags"]["assign"][b]["ids"]) == {x, y}
            targets = {k: out["tags"]["assign"][k]["rev"] for k in (a, b)}
            status, out = _post_tags(base, {"op": "bulk", "targets": targets, "remove": [y]})
            assert status == 200
            assert out["tags"]["assign"][a]["ids"] == [x]
            assert out["tags"]["assign"][b]["ids"] == [x]
            status, out = _post_tags(
                base, {"op": "rename", "id": x, "expected": 1, "label": "Renamed"}
            )
            assert status == 200
            definition = next(d for d in out["tags"]["defs"] if d["id"] == x)
            assert definition["label"] == "Renamed" and definition["affected"] == 3
            delete = {
                "op": "delete",
                "id": x,
                "expected": definition["rev"],
                "expectedDocument": out["tags"]["revision"],
                "confirm": True,
            }
            assert _post_tags(base, {**delete, "confirm": False})[0] == 400
            assert _post_tags(base, {**delete, "expectedDocument": 0})[0] == 409
            assert _post_tags(base, delete)[0] == 200
            assert app.tags.snapshot.tags_of(missing) == ()
            assert app.tags.snapshot.revision_of(missing) > 1
            assert _post_tags(base, {"op": "bulk", "targets": {missing: 2}, "add": [y]})[0] == 404
            assert _post_tags(base, {"op": "bulk", "targets": {a: True}, "add": [y]})[0] == 400
            oversized = {f"key{i}": 0 for i in range(501)}
            assert _post_tags(base, {"op": "bulk", "targets": oversized, "add": [y]})[0] == 400
            assert (
                _post_tags(
                    base,
                    {"op": "bulk", "targets": {a: 3}, "add": [y]},
                    origin="http://evil.example",
                )[0]
                == 403
            )
            set_tags_pref(False)
            assert (
                _post_tags(base, {"op": "rename", "id": y, "expected": 1, "label": "off"})[0] == 403
            )
        finally:
            server.shutdown()
            server.server_close()


def test_web_tags_shipped_totals_static_controls_and_bulk_response_races():
    from opentab.annotations import aggregate_tags
    from opentab.persistence.session_tags import TagSnapshot

    node = shutil.which("node")
    assert node is not None, "Node.js is required for M3 browser parity"
    source = _js_source()
    shipped = source[: source.index("document.getElementById('trends').addEventListener")]
    payload = {
        "meta": {"serve": False, "demo": False, "range": "all time", "source": "test"},
        "workflows": [
            {
                "id": "a",
                "key": "ka",
                "title": "A",
                "date": "2026-05-01",
                "project": "/p",
                "real": 5,
                "api": 50,
                "dur": 60,
                "tokens": 0,
                "subagents": 3,
            },
            {
                "id": "b",
                "key": "kb",
                "title": "B",
                "date": "2026-05-02",
                "project": "/p",
                "real": 3,
                "api": 30,
                "dur": None,
                "tokens": 0,
                "subagents": 0,
            },
        ],
        "models": {},
        "nodes": {"a": [{"real": 999, "api": 999}]},
        "tags": {
            "editable": False,
            "revision": 3,
            "defs": [
                {"id": "x", "label": "X", "rev": 1, "affected": 7},
                {"id": "y", "label": "Y", "rev": 1, "affected": 2},
            ],
            "assign": {"ka": {"ids": ["x", "y"], "rev": 2}, "kb": {"ids": ["y"], "rev": 1}},
        },
    }
    snapshot = TagSnapshot(
        labels={d["id"]: d["label"] for d in payload["tags"]["defs"]},
        assignments={k: (tuple(v["ids"]), v["rev"]) for k, v in payload["tags"]["assign"].items()},
    )
    python_rows = aggregate_tags(
        [(w["key"], w["real"], w["dur"]) for w in payload["workflows"]] + [("ka", 999, 999)],
        snapshot,
    )
    expected = {
        r.tag_id or "untagged": [
            r.sessions,
            r.cost,
            r.cost_measured,
            r.agent_seconds,
            r.time_measured,
        ]
        for r in python_rows
    }
    script = (
        _WEB_DOM_JS
        + "\ndocument.getElementById('opentab-data').textContent = "
        + json.dumps(json.dumps(payload))
        + ";\nconst PYTHON_TAGS = "
        + json.dumps(expected)
        + ";\n"
        + shipped
        + r"""
function render() {}
function all(n, tag) { return (n.tag === tag ? [n] : []).concat(n.children.flatMap(c => all(c, tag))); }
const roots = [...ALL_W, ALL_W[0]];
const row = id => tagAggregateRows(roots).find(r => r.id === id);
assert.deepEqual(Object.fromEntries(tagAggregateRows(roots).map(r => [r.id || 'untagged', [r.sessions,r.cost,r.costMeasured,r.seconds,r.timeMeasured]])), PYTHON_TAGS);
assert.equal(row('x').cost, 5); assert.equal(row('y').cost, 8);
assert.equal(row('y').sessions, 2); assert.equal(row('y').seconds, 60);
assert.equal(row('y').timeMeasured, 1); assert.ok(tagTime(row('y')).endsWith('(1/2)'));
assert.ok(!tagTime(row('x')).includes('('));
FILTER = '#x|y'; assert.equal(tagAccounting(roots.filter(tagMatches)).cost, 8);
FILTER = '#x #y'; assert.equal(tagAccounting(roots.filter(tagMatches)).cost, 5);
MODE = 'api'; assert.equal(row('y').cost, 80);
WHATIF.model = 'unrelated/comparison'; assert.equal(row('y').cost, 80);
MODE = 'real'; FILTER = ''; location.hash = '#/'; BROWSE = 'tags';
openSession('a'); assert.equal(RETURN.from, '#/'); assert.equal(RETURN.to, '#/s/a');
location.hash = '#/'; RETURN = null;
renderTagsBrowse({kind:'all'}, roots);
let view = document.getElementById('view');
assert.ok(view.textContent.includes('do not add up'));
assert.ok(view.textContent.includes('Recorded cost'));
assert.ok(!view.textContent.includes('bulk add')); assert.ok(!view.textContent.includes('delete'));
assert.ok(!view.textContent.includes('measured'));
assert.equal(requests.length, 0);
openTagEditor(ALL_W[0]); assert.equal(TAGPICK, null);
openBulkTags('add'); assert.equal(TAGPICK, null);
// Click a tag aggregate: the exact matching roots and matching subtotal agree.
all(view, 'tbody')[0].children.find(r => r.textContent.startsWith('X')).events.click();
assert.equal(FILTER, '#X '); assert.deepEqual(ALL_W.filter(tagMatches).map(w => w.id), ['a']);
META.serve = true; TAGS.editable = true;
TAG_SELECTED.set('ka', 2); TAG_SELECTED.set('kb', 1);
openBulkTags('add'); TAGPICK.checked.add('x');
TAG_SELECTED.clear(); FILTER = 'changed after capture'; SORT['tag-sessions'] = {key:'title', desc:true};
saveTagOperation();
assert.deepEqual(JSON.parse(requests[0].options.body), {op:'bulk', targets:{ka:2,kb:1}, add:['x']});
closeTagPick(); openTagMaintenance('x', 'delete');
assert.equal(TAGPICK.affected, 7); assert.equal(TAGPICK.expectedDocument, 3);
requests[0].resolve({json:()=>Promise.resolve({ok:true, tags:{editable:true, defs:[], assign:{}, revision:99}})});
setTimeout(() => {
  assert.equal(TAGS.revision, 3); assert.equal(TAGPICK.op, 'delete');
  saveTagOperation();
  assert.deepEqual(JSON.parse(requests[1].options.body), {op:'delete', id:'x', expected:1, expectedDocument:3, confirm:true});
  requests[1].resolve({json:()=>Promise.resolve({ok:false,code:'stale',message:'changed elsewhere'})});
  setTimeout(() => {
    assert.equal(TAGPICK.op, 'delete'); assert.ok(TAGPICK.error.includes('refresh and review'));
    closeTagPick(); META.serve = false; TAGS.editable = false;
    FILTER = '';
    TAGS.assign.kb.ids = []; assert.equal(tagAggregateRows(ALL_W).find(r=>r.id===null).sessions,1);
    ALL_W[1].dur = 120; assert.equal(tagAccounting(roots).seconds,180);
    ALL_W[0].real = null; assert.equal(tagAccounting(roots).costMeasured,1);
    ALL_W[1].real = 0; ALL_W[1].unpriced = 100;
    assert.equal(tagAccounting(roots).costMeasured,0);
    // Keyboard selection past the eighth suggestion stays visible and highlighted.
    TAGS.defs = Array.from({length: 10}, (_, i) => ({id: 'd' + i, label: 'd' + i, rev: 1}));
    TAG_BASE = ALL_W; FILTER = '#d'; TAG_SUGGEST = 9;
    const box = tagSuggestBox(), opts = box.children.filter(c => c.tag === 'button');
    assert.equal(opts.length, 8); assert.ok(box.textContent.includes('+2 more'));
    const on = opts.filter(o => o.className === 'on');
    TAG_SUGGEST_OPEN = true; const ranked = tagSuggestions(); TAG_SUGGEST_OPEN = false;
    assert.equal(ranked.length, 10);
    assert.equal(on.length, 1); assert.equal(on[0].children[0].textContent, '#' + ranked[9].label);
    // Renaming through the live server keeps an active filter on the renamed tag.
    META.serve = true; TAGS.editable = true; TAGS.defs = [{id: 'y', label: 'Y', rev: 1, affected: 1}];
    FILTER = '#y fix'; openTagMaintenance('y', 'rename'); TAGPICK.label = 'why'; saveTagOperation();
    requests[requests.length - 1].resolve({json: () => Promise.resolve({ok: true,
      tags: {editable: true, defs: [{id: 'y', label: 'why', rev: 2}], assign: {}, revision: 5}})});
    setTimeout(() => { assert.equal(FILTER, '#why fix'); console.log('ok'); }, 0);
  }, 0);
}, 0);
"""
    )
    result = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr


def _work_env(tmp):
    from unittest.mock import patch

    os.makedirs(os.path.join(tmp, "c", "opentab"), exist_ok=True)
    with open(os.path.join(tmp, "c", "opentab", "workflow.json"), "w") as fh:
        json.dump({"version": 1, "work_items": {"enabled": True}}, fh)
    return patch.dict(
        os.environ,
        {"XDG_CONFIG_HOME": os.path.join(tmp, "c"), "XDG_DATA_HOME": os.path.join(tmp, "d")},
    )


def test_web_work_items_live_edits_and_static_snapshot_privacy():
    import urllib.request

    with tempfile.TemporaryDirectory() as tmp, _work_env(tmp):
        rows = [
            workflow("w1", "2026-05-01 10:00:00", cost=2),
            workflow("w2", "2026-05-01 11:00:00"),
        ]
        rows[0].source = "Claude Code"
        app = app_with(rows)
        app.refresh_work_items()
        assert "work" not in ot.build_payload(app)  # ordinary static HTML omits work items
        server, base = _serve(app)
        post = lambda body: _post_tags(base, body, path="/api/work")  # noqa: E731
        try:
            data = _page_data(urllib.request.urlopen(base + "/").read().decode())
            key = data["workflows"][0]["key"]
            assert data["work"]["editable"] and data["work"]["items"] == []
            next_state = next(s for s in data["work"]["states"] if s["id"] == "next")
            assert next_state["colors"] == ["#7dcfff", "#087a94"]  # cyan, dark/light shade
            status, body = post(
                {"op": "create", "title": "Fix cache", "nextStep": "check windows", "key": key}
            )
            assert status == 200 and body["ok"]
            ident = body["id"]
            item = body["work"]["items"][0]
            assert (
                item["nextStep"] == "check windows"
                and body["work"]["memberships"][key]["itemId"] == ident
            )
            root = next(r for r in body["work"]["roots"] if r["key"] == key)
            assert "w1" in root["resume"] and not root["resumeReason"]
            # Stale revisions, unknown roots, unconfirmed moves and junk are refused.
            assert post({"op": "edit", "id": ident, "expected": 0, "title": "x"})[0] == 409
            # A root attached elsewhere is a conflict the page can reload, not junk input.
            status, body = post({"op": "create", "title": "Dup", "key": key, "expected": 1})
            assert status == 409 and body["code"] == "move_required"
            other = data["workflows"][1]["key"]
            assert post({"op": "attach", "key": "nope", "id": ident, "expected": 0})[0] == 404
            assert post({"op": "move", "key": other, "id": ident, "expected": 0})[0] == 400
            assert post({"op": "edit", "id": ident, "expected": 1, "bogus": 1})[0] == 400
            status, body = post({"op": "edit", "id": ident, "expected": 1, "stateId": "done"})
            assert status == 200 and body["work"]["items"][0]["stateId"] == "done"

            # The explicit annotated export keeps titles/states but never next steps.
            static = report.build_payload(app, include_annotations=True)
            assert static["work"]["incomplete"] and not static["work"]["editable"]
            assert static["work"]["items"][0]["title"] == "Fix cache"
            assert "check windows" not in json.dumps(static)
            assert all("resume" not in r for r in static["work"]["roots"])

            with open(os.path.join(tmp, "c", "opentab", "workflow.json"), "w") as fh:
                json.dump({"version": 1}, fh)
            status, body = post({"op": "edit", "id": ident, "expected": 2, "title": "late"})
            assert status == 403 and body["code"] == "disabled"
        finally:
            server.shutdown()
            server.server_close()


def test_web_summary_averages_match_the_tui_arithmetic():
    from opentab.accounting.averages import SessionPoint, range_averages

    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript summary execution: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
        for name in ("spreadOf", "rangeBounds", "rangeAverages")
    )
    rows = [
        ("2026-06-01 12:00:00", 0.5, 400, 30.0),
        ("2026-06-01 13:00:00", 1.0, 600, None),
        ("2026-06-03 12:00:00", 1.5, 800, 90.0),
        ("2026-06-10 12:00:00", 40.0, 90_000, 3600.0),
    ]
    expected = range_averages(
        [SessionPoint(d[:10], c, t, w) for d, c, t, w in rows],
        "2026-06-01",
        "2026-06-10",
        "2026-05-20",
        "2026-11-07",
    )
    workflows = [{"date": d, "api": c, "tokens": t, "dur": w} for d, c, t, w in rows]
    history = [*workflows, {"date": "2026-05-20 09:00:00", "api": 0, "tokens": 0, "dur": None}]
    result = subprocess.run(
        [
            node,
            "-e",
            f"""
const MODE = 'api', ALL_W = {json.dumps(history)};
const RANGE = {{kind: 'since', since: '2026-06-01', until: '2026-06-10'}};
const cost = w => w.api, sum = (rows, f) => rows.reduce((a, r) => a + f(r), 0);
const isoToday = () => '2026-11-07';
{functions}
process.stdout.write(JSON.stringify(rangeAverages({json.dumps(workflows)})));
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    got = json.loads(result.stdout)
    assert (got["start"], got["end"]) == (expected.start, expected.end)
    assert (got["calendarDays"], got["activeDays"]) == (
        expected.calendar_days,
        expected.active_days,
    )
    assert (got["sessions"], got["cost"], got["tokens"]) == (
        expected.sessions,
        expected.cost,
        expected.tokens,
    )
    for key, spread in (
        ("costSpread", expected.cost_spread),
        ("tokenSpread", expected.token_spread),
        ("workedSpread", expected.worked_spread),
    ):
        assert [got[key][k] for k in ("median", "mean", "p90", "max", "count")] == [
            spread.median,
            spread.mean,
            spread.p90,
            spread.max,
            spread.count,
        ], key


def test_web_static_report_anchors_today_to_the_export_day():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript date anchoring: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = (
        "\n".join(
            re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
            for name in ("nowDate",)
        )
        + "\n"
        + "\n".join(
            re.search(r"function " + name + r"\(.*", js)[0]
            for name in ("isoToday", "isoDaysAgo", "isoMonthsAgo")
        )
    )
    script = f"""
{functions}
const out = {{}};
var META = {{serve: false, generated: '2026-10-07 23:30:00'}};
out.static = [isoToday(), isoDaysAgo(30), isoMonthsAgo(1)];
META = {{serve: false, generated: ''}};
out.fallback = isoToday();
META = {{serve: true, generated: '2026-10-07 23:30:00'}};
out.live = isoToday();
const d = new Date();
out.now = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
process.stdout.write(JSON.stringify(out));
"""
    got = json.loads(
        subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
    )
    # A file exported on 7 Oct reads as 7 Oct forever: ranges and per-day averages don't drift.
    assert got["static"] == ["2026-10-07", "2026-09-07", "2026-09-01"]
    # Live pages and files without a parseable export date keep the viewer's clock.
    assert got["live"] == got["now"] and got["fallback"] == got["now"]


def test_web_home_digest_matches_the_tui_arithmetic():
    from datetime import date, timedelta

    from opentab.tui.views import home as home_views

    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home execution: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    names = (
        "homeMedian",
        "homeRatio",
        "homeDaily",
        "homeWindows",
        "homePace",
        "homeOutliers",
        "addDays",
        "daysInMonth",
    )
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0] for name in names
    )
    consts = "\n".join(
        re.search(r"const " + name + r" = .*?;\n", js, re.S)[0]
        for name in ("H_WEEKDAYS", "H_LIMITS", "homeWeekday")
    )
    today = date(2026, 6, 20)
    rows = []
    for i in range(1, 40):  # a steady history, then a pricey session and a spike day
        day = (today - timedelta(days=i)).isoformat()
        rows.append({"id": f"h{i}", "title": f"h{i}", "date": f"{day} 12:00:00", "api": 2.0})
    rows.append({"id": "big", "title": "big", "date": f"{today.isoformat()} 09:00:00", "api": 30.0})
    sessions = [
        home_views.HomeSession(r["id"], r["date"], r["date"], r["api"], "", r["title"])
        for r in rows
    ]
    daily = home_views.daily_spend(sessions)
    spend = home_views.spend_windows(daily, today)
    pace, last_month = home_views.month_pace(daily, today)
    outliers = home_views.find_outliers(sessions, daily, today)
    result = subprocess.run(
        [
            node,
            "-e",
            f"""
const money = v => '$' + v.toFixed(2);
{consts}
{functions}
const ws = {json.dumps(rows)}, costOf = w => w.api, today = '{today.isoformat()}';
const daily = homeDaily(ws, costOf);
process.stdout.write(JSON.stringify({{
  win: homeWindows(daily, today), pace: homePace(daily, today),
  outliers: homeOutliers(ws, costOf, daily, today, [], []),
}}));
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    got = json.loads(result.stdout)
    win = got["win"]
    assert (win["today"], win["usualDay"], win["week"], win["usualWeek"]) == (
        spend["today"],
        spend["usual_day"],
        spend["week"],
        spend["usual_week"],
    )
    assert (win["month"], win["usualMonth"]) == (spend["month"], spend["usual_month"])
    assert win["spark"] == list(spend["spark"])
    assert got["pace"]["pace"] == pace and got["pace"]["lastMonth"] == last_month
    assert len(outliers) >= 2  # the pricey session and the spike day both fire
    assert [(o["kind"], o["key"], o["text"]) for o in got["outliers"]] == [
        (o.kind, o.key, o.text) for o in outliers
    ]


def test_web_home_opt_in_panels_match_the_tui_arithmetic():
    from datetime import date, timedelta

    from opentab.tui.views import home as home_views

    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home opt-in panels: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    names = ("homeMedian", "homeTokens", "homeAverages", "homeRhythm", "homeShare", "addDays")
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0] for name in names
    )
    consts = "\n".join(
        re.search(r"const " + name + r" = .*?;\n", js, re.S)[0]
        for name in ("H_WEEKDAYS", "H_FIXED")
    )
    today = date(2026, 6, 20)
    rows, models, per_day = [], {}, {}
    for i in range(0, 100, 3):
        day = (today - timedelta(days=i)).isoformat()
        rows.append(
            {
                "id": f"s{i}",
                "date": f"{day} {i % 24:02d}:15:00",
                "api": 1.0 + i,
                "dur": 60.0 * i or None,
            }
        )
        models[f"s{i}"] = [
            {"input": i, "cacheRead": 10 * i, "cacheWrite": 2, "output": 3, "reasoning": 1}
        ]
        if i < 30:
            per_day[day] = (i, 10 * i, 2, 4)
    sessions = [
        home_views.HomeSession(r["id"], r["date"], r["date"], r["api"], "", r["id"], r["dur"])
        for r in rows
    ]
    result = subprocess.run(
        [
            node,
            "-e",
            f"""
{consts}
{functions}
const DATA = {{models: {json.dumps(models)}}};
const ws = {json.dumps(rows)}, costOf = w => w.api, today = '{today.isoformat()}';
process.stdout.write(JSON.stringify({{
  tokens: homeTokens(ws, today), avg: homeAverages(ws, costOf, today), rhythm: homeRhythm(ws, costOf, today),
  shares: [homeShare(0, 0), homeShare(1, 1000), homeShare(1, 4)],
}}));
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    got = json.loads(result.stdout)
    want = home_views.token_windows(per_day, today)
    assert [(t["label"], t["total"], t["cacheRead"], t["output"]) for t in got["tokens"]] == [
        (t.label, t.total_input, t.cache_read, t.output) for t in want
    ]
    avg = home_views.range_averages(sessions, today)
    assert (got["avg"]["active"], got["avg"]["sessions"], got["avg"]["spend"]) == (
        avg.active_days,
        avg.sessions,
        avg.spend,
    )
    assert (got["avg"]["median"], got["avg"]["worked"]) == (avg.median_session, avg.worked_seconds)
    assert got["rhythm"] == [list(row) for row in home_views.week_rhythm(sessions, today)]
    assert got["shares"] == ["—", "<1%", "25%"]


def test_web_home_layout_saves_only_home_widgets_from_the_served_picker():
    app = app_with([workflow("w1", "2026-05-01 10:00:00")])
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"XDG_STATE_HOME": root}):
        path = os.path.join(root, "opentab", "state.json")
        os.makedirs(os.path.dirname(path))
        future = {"widget": "from-the-future", "show": True}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"theme": "nord", "home_widgets": [future]}, fh)
        server = report.ReportServer(("127.0.0.1", 0), app)
        try:
            assert '"pinned":"now"' in server.page()  # the picker's data rides along
            status, body = server.save_home_layout(
                {"order": [["calendar", True, "full"], ["look", False, "2/3"]]}
            )
            assert status == 200 and body["ok"]
            assert body["order"][:3] == [
                ["now", True, "2/3"],
                ["calendar", True, "full"],
                ["look", False, "2/3"],
            ]
            assert ["calendar", "full"] in body["widgets"] and ["look", "2/3"] not in body[
                "widgets"
            ]
            with open(path, encoding="utf-8") as fh:
                state = json.load(fh)
            assert state["theme"] == "nord"  # nothing but home_widgets is rewritten
            assert future in state["home_widgets"] and state["home_widgets"] == app.home_widgets
            for bad in (
                {"order": [["nope", True, "full"]]},
                {"order": [["days", True, "1/4"]]},  # not a size the chart takes
                {"order": [["look", 1, "2/3"]]},
                {"order": [["look", True, "2/3"], ["look", True, "2/3"]]},
                {"order": [["look", True, "2/3"]], "extra": 1},
                {"order": []},
                None,
            ):
                assert server.save_home_layout(bad)[0] == 400, bad
            with patch.object(app.args, "no_state", True, create=True):
                assert server.save_home_layout({"order": [["look", True, "2/3"]]})[0] == 403
                server._page = None
                assert '"pinned":"now"' not in server.page()
        finally:
            server.server_close()


def test_web_home_picker_keeps_now_pinned_and_sizes_in_bounds():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home picker: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
        for name in ("homePickDefaults", "homePickEdit")
    )
    result = subprocess.run(
        [
            node,
            "-e",
            f"""
const assert = require('node:assert/strict');
function renderHome() {{}}
function renderHomePick() {{}}
const HOME_DATA = {{layout: {{pinned: 'now', catalog: {{
  now: {{sizes: ['full'], size: 'full', show: true}},
  look: {{sizes: ['full', '2/3', '1/2'], size: '2/3', show: true}},
  rhythm: {{sizes: ['full', '2/3', '1/2'], size: '1/2', show: false}},
}}}}}};
const HOME = {{pick: {{draft: [['now', true, 'full'], ['look', true, '2/3'], ['rhythm', false, '1/2']], i: 0, error: ''}}}};
{functions}
homePickEdit('toggle'); homePickEdit('down');
assert.deepEqual(HOME.pick.draft[0], ['now', true, 'full']);  // Now: always shown, always first
HOME.pick.i = 1; homePickEdit('up');
assert.equal(HOME.pick.draft[1][0], 'look');  // nothing moves above Now
homePickEdit('narrower'); homePickEdit('narrower');
assert.equal(HOME.pick.draft[1][2], '1/2');  // stops at its narrowest
homePickEdit('wider'); homePickEdit('wider'); homePickEdit('wider');
assert.equal(HOME.pick.draft[1][2], 'full');
homePickEdit('down'); homePickEdit('toggle');
assert.deepEqual(HOME.pick.draft.map(r => r[0]), ['now', 'rhythm', 'look']);
assert.equal(HOME.pick.draft[2][1], false);
homePickEdit('defaults');
assert.deepEqual(HOME.pick.draft, [['now', true, 'full'], ['look', true, '2/3'], ['rhythm', false, '1/2']]);
""",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_web_home_lanes_and_sparkline_match_the_tui():
    from opentab.tui.views import home as home_views

    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home lanes: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    functions = "\n".join(
        re.search(r"function " + name + r"\([^)]*\) \{.*?\n\}", js, re.S)[0]
        for name in ("homeSpark", "homeLaneSegs")
    )
    limits = re.search(r"const H_LIMITS = .*?;\n", js, re.S)[0]
    # Ten-minute cells: a burst, a wait for the next message, a burst, an hour's pause.
    t = [0, 120, 240, 600, 2400, 2460, 2520, 6600]
    p = [0, 2400, 6600]
    history = [0.25, 0.55, 0.9, 0.1, 0.35, 0.17, 0.17]
    result = subprocess.run(
        [
            node,
            "-e",
            f"""
{limits}
{functions}
process.stdout.write(JSON.stringify({{
  segs: homeLaneSegs({t}, {p}, true, 7200 + 600),
  spark: homeSpark({history}, 5), flat: homeSpark([0.17, 0.17, 0.18], 3),
}}));
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    got = json.loads(result.stdout)
    assert got["spark"] == home_views.fill_spark(history, 5).strip()
    assert got["flat"] == home_views.fill_spark((0.17, 0.17, 0.18), 3)
    # Draw the JS segments into the same cells and compare with lane_cells.
    start, end, n = 0.0, 7800.0, 13
    session = home_views.HomeSession("s", "", "", 0.0, "", "")
    want = home_views.lane_cells(home_views.Lane(session, tuple(t), tuple(p), True), start, end, n)
    step = (end - start) / n
    drawn = [""] * n

    def mark(a, b, state):
        for i in range(max(0, int(a // step)), min(n - 1, int(b // step)) + 1):
            if not drawn[i] or (state == "work" and drawn[i] == "idle"):
                drawn[i] = state

    for a, b in got["segs"]["work"]:
        mark(a, b, "work")
    for a, b in got["segs"]["idle"]:
        mark(a, b, "idle")
    for x in got["segs"]["prompts"]:
        drawn[int(x // step)] = "prompt"
    drawn[-1] = "live"
    assert drawn == want


def test_home_payload_carries_todays_lanes_as_timing_only():
    from datetime import date

    today = date.today().isoformat()

    class _Turns:
        def supports_turns(self, _sid):
            return True

        def message_timeline(self, _sid):
            return [
                {"time": f"{today} 00:00:10", "prompt_id": "p1", "prompt_full": "secret"},
                {"time": f"{today} 00:00:50", "prompt_id": "p1"},
            ]

    app = app_with([workflow("t", f"{today} 00:00:00", ended_at=f"{today} 00:00:50")])
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    for name in ("supports_turns", "message_timeline"):
        setattr(app.store, name, getattr(_Turns(), name))
    app._models_loaded = True
    payload = report._home_payload(app)
    assert payload["lanes"] == [{"id": "t", "base": f"{today} 00:00:10", "t": [0, 40], "p": [0]}]
    assert "secret" not in json.dumps(payload)


def test_web_payload_skips_home_lanes_without_timestamps():
    from datetime import date
    from unittest.mock import patch

    today = date.today().isoformat()
    app = app_with([workflow("empty", f"{today} 00:00:00")])
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    app._models_loaded = True
    with patch.object(app, "session_supports_turns", return_value=True), patch.object(
        app, "session_turn_rows", return_value=[]
    ):
        payload = report.build_payload(app)
    assert [w["id"] for w in payload["workflows"]] == ["empty"]
    assert payload["home"]["lanes"] == []


def test_web_home_range_picker_gets_its_keyboard_shortcuts():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home keyboard execution: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    handler = re.search(
        r"^document\.addEventListener\('keydown', e => \{.*?^\}\);", js, re.M | re.S
    )[0]
    home_key = re.search(r"^function homeKey\(e\) \{.*?^\}", js, re.M | re.S)[0]
    subprocess.run(
        [
            node,
            "-e",
            f"""
const assert = require('node:assert/strict');
let onKey;
const document = {{ addEventListener: (_, fn) => {{ onKey = fn; }} }};
const TAGPICK = false, THEMEPICK = false, WHATS_NEW_OPEN = false, STARTUP_WARNINGS = [];
const PRICES = {{}}, TRENDS = {{}}, WHATIF = {{}}, RANGE = {{ pick: false }};
const HOME = {{ open: true, zoom: 'today', index: 1, cells: [] }};
function renderRange() {{}}
{home_key}
{re.search(r'^function openRange.*$', js, re.M)[0]}
{re.search(r'^function closeRange.*$', js, re.M)[0]}
{handler}
function press(key, target) {{
  let prevented = false;
  onKey({{ key, target, preventDefault: () => {{ prevented = true; }} }});
  assert.equal(prevented, true);
}}
press('R');
assert.equal(RANGE.pick, true);
press('j');
assert.equal(HOME.index, 1);
press('Escape');
assert.equal(RANGE.pick, false);
assert.equal(HOME.zoom, 'today');
openRange(); // The range chip was clicked and a custom date input has focus.
press('Escape', {{ matches: () => true }});
assert.equal(RANGE.pick, false);
assert.equal(HOME.open, true);
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )


def test_web_home_machines_payload_only_reads_extra_roster_when_enabled_and_live():
    app = fleet_app(
        {"local": [workflow("l", "2026-06-01")], "remote": [workflow("r", "2000-01-01")]}
    )
    app.store.machine_meta["remote"].update(key="remote", pulled_at=1_500_000_000)
    with tempfile.TemporaryDirectory() as tmp, patch(
        "opentab.tui.app.paths.config_dir", return_value=tmp
    ), patch("opentab.sources.default_remotes_dir", return_value=str(Path(tmp) / "cache")), patch(
        "opentab.tui.app.util.local_machine_name", return_value="local"
    ):
        (Path(tmp) / "remotes.json").write_text(
            json.dumps({"machines": {"not-in-report": {"url": "https://private-target.example"}}}),
            encoding="utf-8",
        )
        with patch.object(app, "_home_machine_inventory", side_effect=AssertionError):
            assert "machines" not in report.build_payload(app, live_tags=True)["home"]
        app.home_widgets = [{"widget": "machines", "show": True}]
        live = report.build_payload(app, live_tags=True)["home"]
        assert ["machines", "1/3"] in live["widgets"]
        assert {row["name"] for row in live["machines"]} == {"local", "remote", "not-in-report"}
        assert "private-target.example" not in json.dumps(live)
        with patch.object(app, "_home_machine_inventory", side_effect=AssertionError):
            saved = report.build_payload(app)["home"]
            assert {row["name"] for row in saved["machines"]} == {"local", "remote"}
            assert all(row["pulled_at"] is None for row in saved["machines"])
            assert next(r for r in saved["machines"] if r["name"] == "remote")["status"].startswith(
                "pulled "
            )
            assert [
                row["name"] for row in report._home_payload(app, [{"machine": "local"}])["machines"]
            ] == ["local"]
            app.store.demo = True  # existing demo-transformed dataset at the projection boundary
            demo = report.build_payload(app, live_tags=True)["home"]
            assert {row["name"] for row in demo["machines"]} == {"local", "remote"}
            assert all(row["pulled_at"] is None for row in demo["machines"])
            assert next(r for r in demo["machines"] if r["name"] == "remote")["status"] == "cached"


def test_web_home_machines_render_zoom_and_open_machine_scope():
    node = shutil.which("node")
    if node is None:
        print("SKIP JavaScript Home machines: Node.js is not installed (required in CI)")
        return
    js = _js_source()
    home = js[
        js.index("function homeMeter(") : js.index(
            "\nfunction ", js.index("  return true;\n}", js.index("function homeKey("))
        )
    ]
    routing = js[js.index("function go(") : js.index("function nowDate(")]
    scope = re.search(r"^function scopeWorkflows\(sc\) \{.*?^\}", js, re.M | re.S)[0]
    result = subprocess.run(
        [
            node,
            "-e",
            """
const assert = require('node:assert/strict');
const Node = {DOCUMENT_POSITION_FOLLOWING: 4};
const classList = {toggle() {}, add() {}};
let order = 0;
function h(tag, props, ...children) {
  return {props, children, classList, style: {}, addEventListener() {}, scrollIntoView() {}, closest() {},
    set textContent(value) { this.children = [value]; },
    get textContent() { return this.children.flat(Infinity).map(c => typeof c === 'object' && c ? c.textContent : c ?? '').join(''); },
    appendChild(c) { this.children.push(c); },
    get isConnected() { return this.order != null; },
    compareDocumentPosition(other) { return this.order < other.order ? 4 : 0; }
  };
}
const host = h('div'), hint = h('div');
host.appendChild = function append(child) {
  this.children.push(child);
  const connect = n => { if (typeof n === 'object' && n && n.children) { n.order = order++; n.children.flat(Infinity).forEach(connect); } };
  connect(child);
};
const document = {body: {classList}, getElementById: id => id === 'home' ? host : hint, querySelectorAll: () => []};
const name = 'remote / a% <b>', now = new Date('2026-06-10T12:00:00Z');
const HOME_DATA = {widgets: [['now', 'full'], ['machines', '1/3']], live: {}, lanes: [], plans: [], machines: [
  {name: 'local', loaded: true, status: 'local'}, {name, loaded: true, pulled_at: now.getTime() / 1000 - 481},
  ...Array.from({length: 4}, (_, i) => ({name: 'saved-' + i, status: 'never pulled'})),
]};
const HOME = {open: false, zoom: null, index: 0, day: 29};
const H_DEFAULT = [['now', 'full']], H_EXTRA = ['machines'], H_SIZES = {full: 6, '1/3': 2}, H_LIMITS = {laneLimit: 6};
const W = [{id: 'l', machine: 'local'}, {id: 'r', machine: name}], ALL_W = W, BROWSE_TABS = [];
const location = {hash: '#/work'};
let BROWSE = 'work', FOCUS = 'work', resets = 0;
function resetScopeState() { resets++; }
function render() {}
function homeNow() { return now; }
function cost() { return 0; }
function homeDigest() { return {today_: '2026-06-10', live: [], spark: [], outliers: [], cash: String}; }
function addDays(s) { return s; }
function homeWeekday() { return 'Wed'; }
function homeVersus() { return ''; }
function rangeLabel() { return 'all time'; }
"""
            + routing
            + scope
            + re.search(r"^function relAge\(.*?^\}", js, re.M | re.S)[0]
            + home
            + """
openHome();
assert.deepEqual(HOME.shown, ['now', 'machines']);
assert.equal(HOME.cells.filter(c => c.panel === 2).length, 4);
assert.match(host.textContent, /pulled 8m ago/);
assert.match(host.textContent, /never pulled/);
homeKey({key: '2'});
homeKey({key: '+'});
assert.equal(HOME.zoom, 'machines');
assert.equal(HOME.cells.length, 6);
const saved = HOME.cells.find(c => c.key === 'saved-3');
saved.el.props.onclick({stopPropagation() {}});
assert.equal(HOME.open, true);
assert.equal(location.hash, '#/work');
HOME.index = HOME.cells.findIndex(c => c.key === name);
homeKey({key: 'Enter'});
assert.equal(HOME.open, false);
assert.equal(location.hash, '#/M/' + encodeURIComponent(name));
assert.equal(HOME.retHash, location.hash);
assert.equal(BROWSE, 'machines');
assert.deepEqual(scopeWorkflows(curScope()).map(w => w.id), ['r']);
openHome();
assert.equal(HOME.cells[HOME.index].key, name);
homeKey({key: 'Enter'});
assert.equal(resets, 1);  // even when opening the same scope again
""",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_web_home_pointer_uses_screen_order_and_w_reaches_whats_new():
    js = _js_source()
    home_key = re.search(r"^function homeKey\(e\) \{.*?^\}", js, re.M | re.S)[0]
    assert "else if (e.key === 'W') return false;" in home_key  # not swallowed on Home
    # Hover and click index HOME.cells (sorted to screen order), never the build list.
    assert "HOME.index = cells.indexOf(entry)" not in js
    assert js.count("(HOME.cells || []).indexOf(entry)") == 2


def test_web_only_the_chart_row_walks_days_with_h_and_l():
    js = _js_source()
    home_key = re.search(r"^function homeKey\(e\) \{.*?^\}", js, re.M | re.S)[0]
    assert "cur.kind === 'chartday'" in home_key and "cur.kind === 'day'" not in home_key
    assert "cell(P.days, 'chartday', dayIso" in js  # outliers keep kind 'day'


def test_web_enter_on_the_chart_row_opens_its_day_and_zoom_keeps_the_panel():
    js = _js_source()
    go = re.search(r"^function homeGo\(cell\) \{.*?^\}", js, re.M | re.S)
    body = go[0] if go else js
    assert "cell.kind === 'day' || cell.kind === 'chartday'" in body
    zoom = re.search(r"^function homeZoom\(widget\) \{.*?^\}", js, re.M | re.S)[0]
    assert "c.panel === cur.panel" in zoom  # the same session's cell in its own panel


def test_web_home_hop_steps_to_the_nearest_tile_on_a_shared_line():
    # TUI parity (_home_hop): four tiles in a row share their top; h/l step one tile.
    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser navigation parity"
    source = _js_source()
    shipped = source[source.index("function homeHop(") : source.index("function homeZoom(")]
    script = (
        "const box = l => ({ getBoundingClientRect: () => ({ top: 10, left: l, right: l + 80 }) });\n"
        "const HOME = { cells: [0, 100, 200, 300].map(l => ({ el: box(l) })), index: 3 };\n"
        "const paintHomeCursor = () => {}, seen = [];\n"
        + shipped
        + "\nfor (const right of [false, false, false, true]) { homeHop(right); seen.push(HOME.index); }"
        + "\nconsole.log(JSON.stringify(seen));"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [2, 1, 0, 1]


def test_web_home_fixed_windows_ignore_the_range_and_hover_leaves_the_chart():
    # TUI parity (home_workflows): only MODELS, PROJECTS and HARNESSES follow the range.
    js = _js_source()
    render = re.search(r"^function renderHome\(\) \{.*?^\}", js, re.M | re.S)[0]
    assert "homeDigest(ALL_W, now, W)" in render
    for fixed in ("homeTokens(ALL_W", "homeAverages(ALL_W", "homeRhythm(ALL_W"):
        assert fixed in render, fixed
    assert "groupBy(W, w => w.source" in render  # HARNESSES · <range>
    digest = re.search(r"^function homeDigest\(.*?^\}", js, re.M | re.S)[0]
    assert "models: homeModelSplit(ranged, est)" in digest
    assert "groupBy(ranged, w => w.project)" in digest
    # Hovering another tile steps out of the chart, as the TUI's wheel does.
    assert "HOME.focus === 'chart' && entry.kind !== 'chartday'" in render


def test_web_home_day_outside_the_range_widens_it_first():
    # TUI parity (_home_reach): Home shows days the ranged explorer would open empty.
    node = shutil.which("node")
    assert node is not None, "Node.js is required for browser navigation parity"
    source = _js_source()
    shipped = source[
        source.index("function homeReach(") : source.index("// Flow the shown widgets")
    ]
    script = (
        "const ALL_W = [{date: '2026-05-01 10:00:00'}, {date: '2026-05-20 10:00:00'}];\n"
        "let W = ALL_W.slice(1), RANGE = { kind: 'days', n: 7 }, RETURN = 1, resets = 0;\n"
        "const HOME = {}, location = { hash: '#/d/2026-05-01' }, calls = [];\n"
        "const resetScopeState = () => { resets++; }, closeHome = () => {};\n"
        "const go = (k, a) => calls.push('go ' + a), render = () => calls.push('render');\n"
        + shipped
        + "\nhomeGo({ kind: 'chartday', key: '2026-05-20' });"
        + "\nconst kept = RANGE.kind;"
        + "\nhomeGo({ kind: 'chartday', key: '2026-05-01' });"
        + "\nconsole.log(JSON.stringify([kept, RANGE.kind, W.length, RETURN, resets, calls, HOME.retHash]));"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    # In range: plain navigation. Outside, on the day already open: widened and redrawn.
    assert json.loads(result.stdout) == [
        "days",
        "all",
        2,
        None,
        1,
        ["go 2026-05-20", "render"],
        "#/d/2026-05-01",
    ]


def test_web_now_shows_as_many_running_sessions_as_the_tui():
    from opentab.tui.views import home as home_views

    limits = re.search(r"const H_LIMITS = (.*?);\n", _js_source(), re.S)[1]
    assert f"liveLimit: {home_views.LIVE_LIMIT}," in limits
    assert f"liveMinutes: {home_views.LIVE_MINUTES}," in limits
    assert "newest.slice(0, H_LIMITS.liveLimit)" in _js_source()


def test_web_now_rows_share_columns_and_drop_optional_ones_when_narrow():
    # TUI parity: NOW's running rows align in fixed columns; a narrow tile keeps status.
    js = _js_source()
    page = ot.render_html(ot.build_payload(app_with([workflow("w1", "2026-05-01 10:00:00")])))
    render = re.search(r"^function renderHome\(\) \{.*?^\}", js, re.M | re.S)[0]
    assert "h('div', { class: 'hm-live-list' })" in render
    assert "liveList.appendChild(cell(P.now, 'session'" in render
    assert render.count("hm-live-opt") == 2  # the model and the turns-until-full estimate
    assert ".hm-live-list>.hm-cell{display:grid;grid-template-columns:subgrid" in page
    assert "@container (max-width:640px){.hm-live-opt{display:none}}" in page

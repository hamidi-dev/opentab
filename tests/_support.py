import functools
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import opentab as ot


def sqlite_caps_cte_cursors(connect=sqlite3.connect) -> bool:
    """Whether this SQLite rejects a CTE reference past 1000 cursors (3.54.1)."""
    # A balanced AND tree keeps the expression shallow, so a lowered expression-depth
    # limit cannot fail the probe for another reason while the cursor cap still applies.
    terms = ["1 in (select x from t)"] * 600
    while len(terms) > 1:
        terms = [f"({' and '.join(terms[i : i + 2])})" for i in range(0, len(terms), 2)]
    sql = "with recursive t(x) as (select 1 union select x from t where 0) select 1 where "
    sql += terms[0]
    conn = connect(":memory:")
    try:
        conn.execute(sql).fetchall()
    except sqlite3.OperationalError as exc:
        return str(exc) == "VIEWs and/or subqueries nested too deep"
    finally:
        conn.close()
    return False


SQLITE_CAPS_CTE_CURSORS = sqlite_caps_cte_cursors()


def needs_uncapped_sqlite(fn):
    """Skip a scoped Changes test where SQLite cannot execute its queries.

    The capped build's own outcome is asserted by a dedicated test instead.
    """

    @functools.wraps(fn)
    def wrapper():
        if SQLITE_CAPS_CTE_CURSORS:
            raise unittest.SkipTest(f"SQLite {sqlite3.sqlite_version} caps CTE cursors")
        fn()

    return wrapper


@contextmanager
def isolated_annotations(config=None, tags=None):
    """Disposable config, state and authored-data roots for annotation tests.

    ``config`` is workflow.json (work items); ``tags`` sets the state.json preference.
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            "XDG_CONFIG_HOME": os.path.join(tmp, "config"),
            "XDG_DATA_HOME": os.path.join(tmp, "data"),
            "XDG_STATE_HOME": os.path.join(tmp, "state"),
        }
        with patch.dict(os.environ, env):
            if config is not None:
                os.makedirs(os.path.join(tmp, "config", "opentab"))
                with open(os.path.join(tmp, "config", "opentab", "workflow.json"), "w") as fh:
                    fh.write(config if isinstance(config, str) else json.dumps(config))
            if tags is not None:
                set_tags_pref(tags)
            yield tmp


def set_tags_pref(enabled, state_home=None):
    """Write state.json's tags_enabled under the (already isolated) state root."""
    from opentab.persistence import paths

    root = os.path.join(state_home, "opentab") if state_home else paths.state_dir()
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "state.json"), "w") as fh:
        fh.write(enabled if isinstance(enabled, str) else json.dumps({"tags_enabled": enabled}))


@contextmanager
def _tags_on(enabled=True):
    from opentab.persistence import session_tags

    with isolated_annotations(tags=enabled):
        yield session_tags


def _tag_app(session_id="a"):
    rows = [
        workflow("a", "2026-06-01 12:00:00", title="Alpha", cost=5),
        workflow("b", "2026-06-01 13:00:00", title="Beta", cost=3),
        workflow("c", "2026-06-01 14:00:00", title="Gamma", cost=1),
    ]
    rows[1].source, rows[2].source = "Codex", "Claude Code"
    app = _app_on_session(rows, session_id)
    app.refresh_tags()
    return app


def _type(app, text):
    for ch in text:
        app.handle_key(None, ord(ch))


def _ids(app):
    return [w.id for w in app.current_sessions()]


@contextmanager
def copilot_prices():
    """Distinct route/vendor cards expose accidental provider stripping."""
    from opentab.accounting import pricing

    layer = pricing._parse_catalog(
        {
            "fetched_at": "2099-01-01T00:00:00Z",
            "source": "https://models.dev/api.json",
            "providers": {
                "github-copilot": {
                    "models": {
                        "gpt-5.6-terra": {
                            "cost": [2, 12, 0.2, 2.5],
                            "tiers": [
                                {
                                    "tier": {"type": "context", "size": 272000},
                                    "cost": [4, 18, 0.4, 5],
                                }
                            ],
                        },
                        "gpt-5.4": {"cost": [2, 12, 0.2, 0]},
                    }
                },
                "openai": {"models": {"gpt-5.6-terra": {"cost": [20, 120, 2, 25]}}},
            },
        }
    )
    pricing.model_tiers.cache_clear()
    try:
        with patch.object(pricing, "_layers", return_value=[layer]):
            yield "github-copilot/gpt-5.6-terra"
    finally:
        pricing.model_tiers.cache_clear()


@contextmanager
def tier_prices():
    """Stable multi-threshold cards shared by pricing, store and frontend regressions."""
    from opentab.accounting import pricing

    raw = {
        "openai": {
            "models": {
                "gpt-5.6-sol": {
                    "cost": {
                        "input": 4,
                        "output": 20,
                        "cache_read": 0.4,
                        "cache_write": 5,
                        "tiers": [
                            {
                                "tier": {"type": "context", "size": 272000},
                                "input": 8,
                                "output": 30,
                                "cache_read": 0.8,
                                "cache_write": 10,
                            },
                            {
                                "tier": {"type": "context", "size": 500000},
                                "input": 12,
                                "output": 40,
                                "cache_read": 1.2,
                                "cache_write": 15,
                            },
                        ],
                        "context_over_200k": {"input": 99, "output": 99},
                    }
                }
            }
        }
    }
    layer = pricing._parse_catalog(
        {"providers": pricing.prune_models_dev(raw), "fetched_at": "2099"}
    )
    pricing.model_tiers.cache_clear()
    try:
        with patch.object(pricing, "_layers", return_value=[layer]):
            yield "openai/gpt-5.6-sol"
    finally:
        pricing.model_tiers.cache_clear()


# models.dev-shaped cards for rate-card facts: a published reasoning rate (base and
# tier), release/knowledge/output facts, a cheaper resale route, a free route, a Copilot
# route and an embedding model. Shared by pricing, TUI, web and service regressions.
CARD_CATALOG = {
    "alibaba": {
        "name": "Alibaba",
        "models": {
            "qwen-plus": {
                "release_date": "2024-01-25",
                "knowledge": "2024-04",
                "open_weights": True,
                "limit": {"context": 1_000_000, "output": 32768},
                "cost": {
                    "input": 0.4,
                    "output": 1.2,
                    "reasoning": 4,
                    "cache_read": 0.08,
                    "cache_write": 0.5,
                    "tiers": [
                        {
                            "tier": {"type": "context", "size": 256000},
                            "input": 1.2,
                            "output": 3.6,
                            "reasoning": 12,
                            "cache_read": 0.24,
                            "cache_write": 1.5,
                        }
                    ],
                },
            },
            # Equal reasoning and output rates carry nothing worth keeping.
            "qwen-flat": {"cost": {"input": 1, "output": 2, "reasoning": 2}},
        },
    },
    "deepinfra": {
        "models": {
            "qwen-plus": {"cost": {"input": 0.2, "output": 0.6, "cache_read": 0.04}},
            # A closed model far below its vendor's price: resale, never a recommendation.
            "gpt-9": {"cost": {"input": 0.5, "output": 3, "cache_read": 0.05}},
        }
    },
    # Cheapest output, dearest reasoning: wins an output mix, loses a reasoning one.
    "thinkdear": {
        "models": {"qwen-plus": {"cost": {"input": 0.3, "output": 0.05, "reasoning": 50}}}
    },
    "freeroute": {"models": {"qwen-plus": {"cost": {"input": 0, "output": 0}}}},
    "github-copilot": {
        "models": {"qwen-plus": {"cost": {"input": 0.01, "output": 0.01, "cache_read": 0.001}}}
    },
    "openai": {
        "models": {
            "text-embedding-9": {
                "type": "embedding",
                "limit": {"context": 8191, "output": 1536},
                "cost": {"input": 0.02, "output": 0},
            },
            "gpt-9": {
                "type": "chat",
                "release_date": "2026-01",
                "cost": {"input": 5, "output": 30, "cache_read": 0.5},
            },
        }
    },
}


@contextmanager
def card_prices():
    """Install CARD_CATALOG as the only price layer, through the real prune/parse path."""
    from opentab.accounting import pricing

    layer = pricing._parse_catalog(
        {"providers": pricing.prune_models_dev(CARD_CATALOG), "fetched_at": "2099"}
    )
    pricing.model_tiers.cache_clear()
    try:
        with patch.object(pricing, "_layers", return_value=[layer]):
            yield layer
    finally:
        pricing.model_tiers.cache_clear()


def workflow(
    id, created_at, title=None, cost=1.0, tokens=100, directory="/tmp/project", ended_at=""
):
    return ot.Workflow(
        id=id,
        title=title or id,
        directory=directory,
        created_at=created_at,
        root_cost=cost,
        total_cost=cost,
        subagents=0,
        model_count=1,
        total_tokens=tokens,
        unpriced_tokens=0,
        ended_at=ended_at,
    )


class FakeStore:
    demo = False
    records_cost = True
    source_name = "OpenCode"

    def __init__(self, workflows):
        self._workflows = workflows

    def workflows(self):
        return list(self._workflows)

    def model_breakdown(self):
        return []

    def summary(self, workflows):
        return {
            "workflows": len(workflows),
            "cost": sum(w.total_cost for w in workflows),
            "tokens": sum(w.total_tokens for w in workflows),
            "subagents": sum(w.subagents for w in workflows),
            "unpriced_tokens": sum(w.unpriced_tokens for w in workflows),
        }


class CopilotEstimateStore(FakeStore):
    """Paid root, mixed-model child and same-context zero/positive-write requests."""

    def __init__(self):
        from opentab.accounting.tiers import FIELDS, attach_node_pricing, attach_pricing

        self.turns = []
        for name, inp, reads, writes, output, cost, depth in (
            ("github-copilot/gpt-5.6-terra", 100, 0, 0, 0, 9, 0),
            ("github-copilot/gpt-5.6-terra", 40, 0, 60, 0, 8, 0),
            ("github-copilot/gpt-5.6-terra", 10000, 300000, 0, 10, 1, 1),
            ("openai/gpt-5.6-terra", 50, 0, 0, 0, 7, 1),
        ):
            self.turns.append(
                {
                    "model_name": name,
                    "input": inp,
                    "output": output,
                    "reasoning": 0,
                    "cache_read": reads,
                    "cache_write": writes,
                    "cache_write_1h": 0,
                    "cost": cost,
                    "depth": depth,
                    "context_tokens": inp + reads + writes,
                    "tokens_total": inp + reads + writes + output,
                    "tools": ["Bash", "Read"],
                    "agent": "build",
                    "time": f"2026-10-02 12:00:0{len(self.turns)}",
                    "prompt_id": "p",
                    "prompt_title": "fixture",
                    "prompt_full": "fixture",
                }
            )
        self.models = []
        for name in dict.fromkeys(t["model_name"] for t in self.turns):
            turns = [t for t in self.turns if t["model_name"] == name]
            row = {
                "root_id": "root",
                "model_name": name,
                "runs": len(turns),
                "cost": sum(t["cost"] for t in turns),
                "tokens_total": sum(t["tokens_total"] for t in turns),
            }
            for field in FIELDS:
                row[field] = sum(t[field] for t in turns)
                row["unpriced_" + field] = row["root_unpriced_" + field] = 0
            self.models.append(row)
        attach_pricing(self.models, self.turns)
        self.nodes = []
        for depth, sid in enumerate(("root", "child")):
            turns = [t for t in self.turns if t["depth"] == depth]
            node = {
                "id": sid,
                "depth": depth,
                "agent": "build",
                "title": sid,
                "created_at": "2026-10-02 12:00:00",
                "model_name": turns[0]["model_name"],
                "cost": sum(t["cost"] for t in turns),
                "tokens_total": sum(t["tokens_total"] for t in turns),
                **{"tokens_" + f: sum(t[f] for t in turns) for f in FIELDS},
            }
            attach_node_pricing(node, turns)
            self.nodes.append(node)
        wf = workflow(
            "root",
            "2026-10-02 12:00:00",
            cost=25,
            tokens=sum(t["tokens_total"] for t in self.turns),
        )
        wf.root_cost, wf.subagents, wf.model_count = 17, 1, 2
        super().__init__([wf])

    def workflows(self):
        import copy

        return copy.deepcopy(self._workflows)

    def model_breakdown(self):
        import copy

        return copy.deepcopy(self.models)

    def workflow_nodes(self, _sid):
        import copy

        return copy.deepcopy(self.nodes)

    def message_timeline(self, _sid):
        import copy

        return copy.deepcopy(self.turns)

    def tool_breakdown(self, _sid):
        from opentab.util import tool_rows_from_turns

        return tool_rows_from_turns(self.turns)

    def supports_turns(self, _sid):
        return True

    def supports_tools(self, _sid):
        return True


def app_with(workflows, since=None, until=None, days=None):
    args = type("Args", (), {"since": since, "until": until, "days": days})()
    return ot.App(FakeStore(workflows), args)


class FleetStore(FakeStore):
    # A merged fleet view (--source remote): combined, machine-tagged workflows, and the
    # per-machine niceties the Machines mode reads. `meta` maps machine name -> the
    # {live, exported_at, opentab_version, key} dict RemoteStore/CombinedStore expose.
    combined = True
    source_name = "all"

    def __init__(self, workflows, meta):
        super().__init__(workflows)
        self.machine_meta = dict(meta)

    def workflow_nodes(self, wid):
        return []

    def supports_turns(self, wid):
        return False

    def supports_tools(self, wid):
        return False


def fleet_app(rows_by_machine, meta=None):
    # rows_by_machine: {machine name: [Workflow, ...]} (each row gets w.machine stamped).
    # meta defaults to one live box (the first named) + pulled for the rest.
    wfs = []
    for machine, rows in rows_by_machine.items():
        for w in rows:
            w.machine = machine
            w.source = w.source or "OpenCode"
            wfs.append(w)
    if meta is None:
        names = list(rows_by_machine)
        meta = {
            name: {
                "live": i == 0,
                "exported_at": "" if i == 0 else "2026-07-18T09:00:00+00:00",
                "opentab_version": "" if i == 0 else "1.6.0",
                "key": "" if i == 0 else name,
            }
            for i, name in enumerate(names)
        }
    args = type("Args", (), {"since": None, "until": None, "days": None})()
    return ot.App(FleetStore(wfs, meta), args)


# Every boxed table opens its rows with this marker gutter, so a stack of boxes in one
# pane has one left inset (Renderer._model_table explains why). Tests that read a cell
# off the start of a row strip it.
TABLE_LEAD = "  "


def box_cells(lines, lead=False):
    # The content rows of a ruled box (header, data rows, TOTAL row) with the "| ... |"
    # frame gutters stripped -- so a test can read the columns regardless of the box's
    # Unicode/ASCII glyphs or where the rules land. `lead=True` also strips the shared
    # marker gutter, for the tests that assert on a row's first column.
    rows = [ln[2:-2] for ln in lines if ln[:1] in ("│", "|")]
    return [r[len(TABLE_LEAD) :] if lead else r for r in rows]


def box_title(lines):
    # The title a ruled box carries on its top border, e.g. "Sessions · 12".
    top = next(ln for ln in lines if ln[:1] in ("┌", "+"))
    return top.strip("┌┐+-─ ").strip()


class FakeScreen:
    # Just enough curses surface for the self-painting draw_* methods (which only
    # addstr onto a sized grid) plus the addch/hline/vline the box frame is drawn
    # with. Records every glyph by (y, x) so a test can read back what was painted;
    # ignores attributes (color is irrelevant to text checks).
    def __init__(self, height=24, width=80):
        self.height, self.width = height, width
        self.cells = {}

    def getmaxyx(self):
        return (self.height, self.width)

    def addstr(self, y, x, text, attr=0):
        for i, ch in enumerate(text):
            self.cells[(y, x + i)] = ch

    def addch(self, y, x, ch, attr=0):
        self.cells[(y, x)] = ch

    def hline(self, y, x, ch, n, attr=0):
        self._line(y, x, ch, n, 0)

    def vline(self, y, x, ch, n, attr=0):
        self._line(y, x, ch, n, 1)

    def _line(self, y, x, ch, n, down):
        # Real hline/vline take a chtype -- a single *byte* -- and raise OverflowError
        # on a multibyte glyph (addch/addstr take the wide-character path instead). Keep
        # that limit here, so a Unicode frame drawn through the wrong call fails in the
        # suite the way it does on a real screen.
        if isinstance(ch, str) and len(ch.encode()) > 1:
            raise OverflowError("byte doesn't fit in chtype")
        for i in range(n):
            self.cells[(y + i * down, x + i * (1 - down))] = ch


class AttrScreen(FakeScreen):
    # FakeScreen that also remembers the attribute each glyph was painted with, so a
    # test can assert on color/bold/dim rather than just the text.
    def __init__(self, height=24, width=80):
        super().__init__(height, width)
        self.attrs = {}

    def addstr(self, y, x, text, attr=0):
        super().addstr(y, x, text, attr)
        for i in range(len(text)):
            self.attrs[(y, x + i)] = attr


def text_before_cursor(app, screen, count):
    # The renderer's terminal cursor is in content coordinates; cells are absolute.
    cy, cx = app.renderer.text_cursor
    y, x = cy + app.renderer.oy, cx + app.renderer.ox
    return "".join(screen.cells.get((y, col), " ") for col in range(x - count, x))


def screen_text(screen):
    # Flatten the painted cells back into newline-joined rows (gaps become spaces).
    rows = {}
    for (y, x), ch in screen.cells.items():
        rows.setdefault(y, {})[x] = ch
    lines = []
    for y in sorted(rows):
        cols = rows[y]
        lines.append("".join(cols.get(x, " ") for x in range(min(cols), max(cols) + 1)))
    return "\n".join(lines)


def _model_row(model_name, cost, tokens, runs=1):
    return {
        "model_name": model_name,
        "runs": runs,
        "cost": cost,
        "tokens_total": tokens,
        "cache_read": 0,
        "cache_write": 0,
        "output": 0,
    }


def _price_sort_app():
    # Spend order (gpt-5-mini > haiku > opus) is deliberately the reverse of the
    # list-price order (opus > haiku > gpt-5-mini) so a column sort visibly reorders.
    app = app_with([workflow("a", "2026-06-01 12:00:00", directory="/x")])
    app._model_by_root = {
        "a": [
            _model_row("anthropic/claude-opus-4-8", 1.0, 10),  # priciest, least spend
            _model_row("openai/gpt-5-mini", 9.0, 10),  # cheapest, most spend
            _model_row("anthropic/claude-haiku-4-5", 5.0, 10),
        ]
    }
    return app


def _select_session(app, session_id):
    # Park the app on one selected session — the context `b`, `n` and `L` all need.
    app.focus = "months"
    app.view = "zoom"
    app.tab = app.month_tabs.index("Sessions")
    app.workflow_index = next(i for i, w in enumerate(app.current_sessions()) if w.id == session_id)
    return app


def _app_on_session(sessions, session_id):
    return _select_session(app_with(sessions), session_id)


def _empty_opencode_db(db):
    # An OpenCode database with the schema and no rows -- what a test means when it only
    # needs "the opencode source is PRESENT" (a source cycle, a saved-source restore).
    # A zero-byte file used to serve: detection was os.path.exists. It no longer does,
    # and deliberately -- sources._opencode_problem asks whether the file really is an
    # OpenCode db, so that pointing --db at the wrong .db says so instead of dying on a
    # sqlite traceback, and so `all` can't be taken down by one unreadable file. A 0-byte
    # file is a valid *empty* sqlite db with no `session` table, i.e. exactly the case
    # that check exists to reject -- and Store.workflows() would raise "no such table"
    # on it anyway, so the old fixture stood for a state that never works.
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        create table session (
          id text primary key, parent_id text, title text, directory text,
          time_created integer, cost real default 0 not null,
          tokens_input integer default 0 not null, tokens_output integer default 0 not null,
          tokens_reasoning integer default 0 not null,
          tokens_cache_read integer default 0 not null,
          tokens_cache_write integer default 0 not null
        );
        create table message (id text primary key, session_id text, data text);
        """
    )
    conn.commit()
    conn.close()


def _write_opencode_db_with_tools(db):
    # Minimal OpenCode-shaped DB exercising the `part` table the Tools tab reads.
    # One subscription ($0) step calls TWO tools in parallel; one priced ($6) step
    # calls one tool. Token totals are chosen so even-split attribution is visible.
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        create table session (
          id text primary key, parent_id text, title text, directory text,
          time_created integer, cost real default 0 not null,
          tokens_input integer default 0 not null, tokens_output integer default 0 not null,
          tokens_reasoning integer default 0 not null, tokens_cache_read integer default 0 not null,
          tokens_cache_write integer default 0 not null
        );
        create table message (id text primary key, session_id text, data text);
        create table part (id text primary key, message_id text, session_id text, data text);
        """
    )
    conn.execute(
        "insert into session values (?,?,?,?,?,?,?,?,?,?,?)",
        ("s1", None, "Root", "/work/repo", 1760000000000, 6.0, 0, 0, 0, 0, 0),
    )
    conn.executemany(
        "insert into message values (?,?,?)",
        [
            (
                "m1",
                "s1",
                '{"role":"assistant","providerID":"anthropic","modelID":"claude-haiku-4.5",'
                '"cost":0,"tokens":{"input":2000000,"output":0}}',
            ),
            (
                "m2",
                "s1",
                '{"role":"assistant","providerID":"anthropic","modelID":"claude-haiku-4.5",'
                '"cost":6.0,"tokens":{"input":6000000,"output":0}}',
            ),
        ],
    )
    conn.executemany(
        "insert into part values (?,?,?,?)",
        [
            ("p1", "m1", "s1", '{"type":"step-start"}'),  # non-tool parts are ignored
            ("p2", "m1", "s1", '{"type":"tool","tool":"bash"}'),
            ("p3", "m1", "s1", '{"type":"tool","tool":"serena_read_file"}'),
            ("p4", "m2", "s1", '{"type":"tool","tool":"bash"}'),
        ],
    )
    conn.commit()
    conn.close()


def _write_opencode_db_with_turns(db):
    # OpenCode-shaped DB for the Turns tab: a root session s1 with two assistant
    # messages and a subagent child s2 with one. Messages are inserted out of time
    # order (and carry $.time.created) so the timeline must sort them chronologically;
    # one priced ($3) step plus two $0 (subscription) steps exercise the "$" reprice.
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        create table session (
          id text primary key, parent_id text, title text, directory text, agent text,
          time_created integer
        );
        create table message (id text primary key, session_id text, data text);
        create table part (id text primary key, message_id text, session_id text, data text);
        """
    )
    conn.executemany(
        "insert into session values (?,?,?,?,?,?)",
        [
            ("s1", None, "Root", "/work/repo", None, 1760000000000),
            ("s2", "s1", "Explore", "/work/repo", "explore", 1760000000000),
        ],
    )

    def msg(model, cost, created, inp, variant=None):
        # `variant` is OpenCode's name for the reasoning level -- written per assistant
        # message, and absent on the providers that expose none (every Anthropic row in
        # a real corpus), which is exactly what drops the Eff column.
        extra = f'"variant":"{variant}",' if variant else ""
        return (
            f'{{"role":"assistant","providerID":"anthropic","modelID":"{model}",{extra}'
            f'"cost":{cost},"time":{{"created":{created}}},"tokens":{{"input":{inp},"output":0}}}}'
        )

    def user(created, title):
        return f'{{"role":"user","time":{{"created":{created}}},"summary":{{"title":"{title}"}}}}'

    conn.executemany(
        "insert into message values (?,?,?)",
        [
            # inserted last-first to prove the query orders by time, not rowid
            ("m2", "s1", msg("claude-sonnet-4-5", 3.0, 2000, 500000, "medium")),  # priced, t=2000
            ("m1", "s1", msg("claude-haiku-4.5", 0, 1000, 1000000, "high")),  # $0, t=1000
            ("m3", "s2", msg("claude-haiku-4.5", 0, 1500, 2000000)),  # subagent $0, t=1500
            # two user prompts: u1 owns m1+m3 (t<=1500), u2 owns m2 (t=2000)
            ("u1", "s1", user(500, "Add feature X")),
            ("u2", "s1", user(1800, "Fix the bug")),
        ],
    )
    conn.commit()
    conn.close()


def _whatif_msg(session, provider, model, cost, tokens_in):
    return (
        session,
        '{"role":"assistant","providerID":"%s","modelID":"%s","cost":%s,"tokens":{"input":%d,"output":0}}'
        % (provider, model, cost, tokens_in),
    )


def _whatif_app(tmp, sessions, messages, demo=False):
    # A minimal OpenCode DB + headless App, for the `w` what-if tests. `sessions` rows are
    # (id, parent_id, title, dir, time, cost, tokens_input); the messages carry the
    # per-model usage the breakdown reads.
    db = os.path.join(tmp, "opencode.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        create table session (
          id text primary key,
          parent_id text,
          title text,
          directory text,
          time_created integer,
          cost real default 0 not null,
          tokens_input integer default 0 not null,
          tokens_output integer default 0 not null,
          tokens_reasoning integer default 0 not null,
          tokens_cache_read integer default 0 not null,
          tokens_cache_write integer default 0 not null
        );
        create table message (session_id text, data text);
        """
    )
    conn.executemany(
        "insert into session values (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0)",
        sessions,
    )
    conn.executemany("insert into message values (?, ?)", messages)
    conn.commit()
    conn.close()
    store = ot.Store(db, type("Args", (), {"demo": demo})())
    app = ot.App(store, type("Args", (), {"since": None, "until": None, "days": None})())
    app._ensure_models()
    return app


def _whatif_db(tmp, demo=False, costs=(1.5, 0.44), solo=False):
    # An OpenCode DB shaped like the question `w` answers: an expensive main agent
    # (1M Opus input, $1.50) that delegated the grunt work to a cheap subagent (2M
    # Haiku input, $0.44). Session-table cost/token columns AND the messages carry the
    # same usage, so workflows()/workflow_nodes() and model_breakdown() agree.
    # costs=(0, 0) makes it a *subscription* session -- same tokens, nothing recorded.
    sessions = [
        ("root", None, "Root", "/tmp/project", 1760000000000, costs[0], 1_000_000),
        ("kid", "root", "Docs", "/tmp/project", 1760000001000, costs[1], 2_000_000),
    ]
    messages = [
        _whatif_msg("root", "anthropic", "claude-opus-4.5", costs[0], 1_000_000),
        _whatif_msg("kid", "anthropic", "claude-haiku-4.5", costs[1], 2_000_000),
    ]
    if solo:  # a session that delegated nothing: root only, no tree to table
        sessions, messages = sessions[:1], messages[:1]
    return _whatif_app(tmp, sessions, messages, demo=demo)


def _whatif_baseline(app, workflow_id):
    # The exact baseline, spelled out independently of App.whatif_session_totals: every
    # model row of the session, its own tokens at its own list rates.
    return sum(
        ot.api_equivalent_cost(
            m["model_name"],
            m["input"],
            m["output"],
            m["reasoning"],
            m["cache_read"],
            m["cache_write"],
        )
        for m in app._model_by_root[workflow_id]
    )


def _claude_msg(
    session,
    model,
    usage,
    *,
    uuid,
    cwd,
    parent=None,
    side=False,
    mid=None,
    req=None,
    ts=None,
    tools=None,
    effort=None,
):
    message = {
        "id": mid or (uuid + "-id"),
        "model": model,
        "role": "assistant",
        "usage": usage,
    }
    if tools:  # the step's tool_use blocks, for the Tools tab
        message["content"] = [
            {"type": "tool_use", "id": f"{uuid}-t{i}", "name": t} for i, t in enumerate(tools)
        ]
    record = {
        "type": "assistant",
        "sessionId": session,
        "cwd": cwd,
        "timestamp": ts or "2026-06-10T18:46:00.000Z",
        "uuid": uuid,
        "parentUuid": parent,
        "isSidechain": side,
        "requestId": req or (uuid + "-req"),
        "message": message,
    }
    if effort is not None:  # the reasoning level, recorded per assistant record
        record["effort"] = effort
    return record


def _usage(inp=0, out=0, cr=0, cw=0, cw1h=None):
    # Anthropic-shaped usage. `cw1h` opts into the TTL breakdown Claude Code records
    # alongside the flat total: cache_creation splits the SAME cw into
    # {ephemeral_5m, ephemeral_1h}, which sum back to it. Left None the block is absent,
    # which is what a transcript predating the field looks like.
    u = {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_input_tokens": cr,
        "cache_creation_input_tokens": cw,
    }
    if cw1h is not None:
        u["cache_creation"] = {
            "ephemeral_5m_input_tokens": cw - cw1h,
            "ephemeral_1h_input_tokens": cw1h,
        }
    return u


def _write_jsonl(path, rows):
    with open(path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _codex_meta(sid, cwd, ts="2025-10-03T14:51:03.966Z", source=None):
    payload = {"id": sid, "timestamp": ts, "cwd": cwd, "git": {"branch": "main"}}
    if source is not None:  # e.g. the spawned-thread {"subagent": {"thread_spawn": ...}}
        payload["source"] = source
    return {"timestamp": ts, "type": "session_meta", "payload": payload}


def _codex_turn(model, cwd, ts="2025-10-03T14:51:10.000Z", effort=None):
    payload = {"cwd": cwd, "model": model}
    if effort is not None:  # the reasoning level in force from this turn on
        payload["effort"] = effort
    return {"timestamp": ts, "type": "turn_context", "payload": payload}


def _codex_tokens(inp, out, cached, total, ts="2025-10-03T14:51:20.000Z", cache_write=None):
    # A token_count event carrying the *cumulative* running total (Codex's shape).
    usage: dict[str, object] = {
        "input_tokens": inp,
        "output_tokens": out,
        "cached_input_tokens": cached,
        "reasoning_output_tokens": 0,
        "total_tokens": total,
    }
    # Codex <0.145 omitted this key; newer versions serialize it even when zero.
    if cache_write is not None:
        usage["cache_write_input_tokens"] = cache_write
    return {
        "timestamp": ts,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"total_token_usage": usage},
        },
    }


def _hermes_db_full(path, rows):
    """Hermes state.db superset that also carries the billing/cost columns
    (billing_provider, billing_mode, estimated_cost_usd, actual_cost_usd) so
    metered routes can be exercised. Mirrors the real ~/.hermes/state.db."""
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            title TEXT,
            model TEXT,
            cwd TEXT,
            parent_session_id TEXT,
            started_at REAL NOT NULL,
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cache_read_tokens INTEGER DEFAULT 0,
            cache_write_tokens INTEGER DEFAULT 0,
            reasoning_tokens INTEGER DEFAULT 0,
            billing_provider TEXT,
            billing_mode TEXT,
            estimated_cost_usd REAL,
            actual_cost_usd REAL,
            archived INTEGER NOT NULL DEFAULT 0
        )"""
    )
    cols = (
        "id",
        "title",
        "model",
        "cwd",
        "parent_session_id",
        "started_at",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_tokens",
        "billing_provider",
        "billing_mode",
        "estimated_cost_usd",
        "actual_cost_usd",
        "archived",
    )
    conn.executemany(
        f"INSERT INTO sessions ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
        [
            (
                r["id"],
                r.get("title", r["id"]),
                r.get("model", "gpt-5"),
                r.get("cwd", ""),
                r.get("parent_id"),
                r.get("started_at", 1750000000.0),
                r.get("inp", 0),
                r.get("out", 0),
                r.get("cr", 0),
                r.get("cw", 0),
                r.get("reasoning", 0),
                r.get("provider"),
                r.get("billing_mode"),
                r.get("estimated_cost_usd"),
                r.get("actual_cost_usd"),
                r.get("archived", 0),
            )
            for r in rows
        ],
    )
    conn.commit()
    conn.close()


# --- CSV adapter (a CSV of logged API requests, e.g. GitHub Copilot) ---------


def _write_csv(path, header, rows):
    import csv as _csv

    with open(path, "w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def _jsonl_args():
    return type("Args", (), {"demo": False})()


def _parse(argv):
    import sys as _sys

    old = _sys.argv
    _sys.argv = ["opentab"] + list(argv)
    try:
        return ot.parse_args()
    finally:
        _sys.argv = old


PI_SID = "019e2a8c-dfcc-77f3-a956-c3ee1862aca3"


def _pi_args():
    return type("Args", (), {"demo": False})()


def _pi_session(sid, cwd, ts="2026-05-15T07:32:15.949Z"):
    return {"type": "session", "version": 3, "id": sid, "timestamp": ts, "cwd": cwd}


def _copilot_args(copilot_dir):
    return type("Args", (), {"demo": False, "copilot_dir": copilot_dir})()


def _otel_chat(
    session,
    model,
    inp,
    out,
    cache_read=0,
    cache_create=0,
    reasoning=0,
    trace="t1",
    span="sp1",
    resp=None,
    end=(1775934264, 0),
):
    # A GenAI `chat` span -- the highest-fidelity per-call OTEL record.
    attrs = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": model,
        "gen_ai.response.model": model,
        "gen_ai.conversation.id": session,
        "gen_ai.usage.input_tokens": inp,  # includes cache reads and writes
        "gen_ai.usage.output_tokens": out,
    }
    if cache_read:
        attrs["gen_ai.usage.cache_read.input_tokens"] = cache_read
    if cache_create:
        attrs["gen_ai.usage.cache_creation.input_tokens"] = cache_create
    if reasoning:
        attrs["gen_ai.usage.reasoning.output_tokens"] = reasoning
    if resp:
        attrs["gen_ai.response.id"] = resp
    return {
        "type": "span",
        "traceId": trace,
        "spanId": span,
        "name": f"chat {model}",
        "endTime": list(end),
        "attributes": attrs,
    }


def _write_otel(dirpath, rows, name="otel.jsonl"):
    os.makedirs(dirpath, exist_ok=True)
    _write_jsonl(os.path.join(dirpath, name), rows)


def _event(kind, data, eid, agent=""):
    event = {"type": kind, "data": data, "id": eid, "timestamp": "2026-10-02T06:43:22Z"}
    if agent:
        event["agentId"] = agent
    return event


def _write_events(otel, session, events):
    root = os.path.join(os.path.dirname(otel), "session-state", session)
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "events.jsonl")
    _write_jsonl(path, [_event("session.start", {"sessionId": session}, "start")] + events)
    return path


def _conversation_fixture(directory, harness):
    """One catalog root plus text-only evidence for the additional conversation readers."""
    sid = PI_SID
    child = "019fa4fd-aaaa-7000-a6e9-c9e0c7ce25fc"
    if harness == "copilot":
        from opentab.stores.copilot_events import node_id

        path = os.path.join(directory, "otel")
        _write_otel(path, [_otel_chat(sid, "gpt-4.1", 100, 10, resp="reply")])
        _write_events(
            path,
            sid,
            [
                _event("session.context_changed", {"cwd": directory}, "context"),
                _event("user.message", {"content": "copilotneedle Grüße"}, "user"),
                _event(
                    "assistant.message",
                    {"content": "recorded answer", "apiCallId": "reply"},
                    "answer",
                ),
                _event("assistant.message", {"content": "answerwithoutusage exact reply"}, "extra"),
                _event(
                    "tool.execution_complete", {"result": {"content": "excludedtoolsecret"}}, "tool"
                ),
                _event("subagent.started", {"toolCallId": "spawn"}, "child-start", child),
                _event(
                    "user.message",
                    {"content": "childneedle delegated instruction"},
                    "child-user",
                    child,
                ),
            ],
        )
        return ["--harness", harness, "--copilot-dir", path], sid, node_id(sid, child)
    if harness == "hermes":
        path = os.path.join(directory, "hermes.db")
        _hermes_db_full(
            path,
            [
                {"id": sid, "inp": 100, "out": 10, "cwd": directory},
                {"id": child, "parent_id": sid, "cwd": directory},
            ],
        )
        db = sqlite3.connect(path)
        try:
            db.execute(
                "create table messages (id integer primary key, session_id text, role text, content text, timestamp real)"
            )
            db.executemany(
                "insert into messages values (?, ?, ?, ?, ?)",
                [
                    (1, sid, "user", "hermesneedle Grüße", 1750000000),
                    (2, sid, "assistant", "answerwithoutusage exact reply", 1750000001),
                    (3, sid, "tool", "excludedtoolsecret", 1750000002),
                    (4, child, "user", "childneedle delegated instruction", 1750000003),
                ],
            )
            db.commit()
        finally:
            db.close()
        return ["--harness", harness, "--hermes-db", path], sid, child
    path = os.path.join(directory, harness)
    answer = _pi_assistant("openai/gpt-5", 100, 10)
    answer["message"]["content"] = [{"type": "text", "text": "recorded answer"}]
    extra = {
        "type": "message",
        "id": "no-usage",
        "timestamp": "2026-05-15T08:00:00Z",
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "answerwithoutusage exact reply"}],
        },
    }
    rows = [
        _pi_session(sid, directory),
        _pi_user(harness + "needle Grüße"),
        answer,
        extra,
        {"type": "message", "message": {"role": "toolResult", "content": "excludedtoolsecret"}},
    ]
    if harness == "pi":
        _pi_write(path, "project", sid, rows)
        child = None
    else:
        _omp_write(path, "project", sid, rows)
        _omp_write_subagent(
            path,
            "project",
            "2026-07-27T19-11-52-093Z",
            sid,
            "Scout",
            [_omp_session(child, directory), _omp_user("childneedle delegated instruction")],
        )
    return ["--harness", harness, f"--{harness}-dir", path], sid, child


def _pi_user(text, mid="u1", ts="2026-05-15T07:32:34.188Z"):
    return {
        "type": "message",
        "id": mid,
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _pi_assistant(
    model,
    inp,
    out,
    cache_read=0,
    cache_write=0,
    total=None,
    cost=None,
    provider=None,
    api=None,
    mid="a1",
    ts="2026-05-15T07:32:36.257Z",
    tools=None,
):
    usage = {"input": inp, "output": out, "cacheRead": cache_read, "cacheWrite": cache_write}
    usage["totalTokens"] = total if total is not None else inp + out + cache_read + cache_write
    if cost is not None:
        usage["cost"] = {"total": cost}
    message = {"role": "assistant", "model": model, "usage": usage}
    if provider is not None:
        message["provider"] = provider
    if api is not None:
        message["api"] = api
    if tools:  # the step's toolCall blocks, for the Tools tab
        message["content"] = [
            {"type": "toolCall", "id": f"{mid}-t{i}", "name": t, "arguments": {}}
            for i, t in enumerate(tools)
        ]
    return {"type": "message", "id": mid, "timestamp": ts, "message": message}


def _pi_write(root, project, sid, rows, ts_prefix="2026-05-15T07-32-15-949Z"):
    d = os.path.join(root, project)
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, f"{ts_prefix}_{sid}.jsonl"), rows)


# --- omp (Oh My Pi): a pi-agent fork with SQLite auth + a real subagent tree -------

OMP_SID = "019fa4fd-9d1d-7000-a6e9-c9e0c7ce25fc"


def _omp_args():
    return type("Args", (), {"demo": False})()


def _omp_session(sid, cwd, ts="2026-07-27T19:11:52.093Z", title=None):
    rec = {"type": "session", "version": 3, "id": sid, "timestamp": ts, "cwd": cwd}
    if title is not None:  # session.title, one of the three title-precedence rungs
        rec["title"] = title
        rec["titleSource"] = "auto"
    return rec


def _omp_title_record(title, ts="2026-07-27T19:11:53.000Z", changed=False):
    # omp's dedicated title records (pi has neither): {"type":"title",...} and, after
    # an auto-retitle, {"type":"title_change",...} -- same shape, different type.
    return {
        "type": "title_change" if changed else "title",
        "title": title,
        "source": "auto",
        "timestamp": ts,
    }


def _omp_thinking_level(level, ts="2026-07-27T19:11:54.000Z", mid="tl1"):
    # omp records the reasoning level as its own record rather than on each message, so
    # it applies to every assistant message after it.
    return {"type": "thinking_level_change", "id": mid, "timestamp": ts, "thinkingLevel": level}


def _omp_user(text, mid="u1", ts="2026-07-27T19:11:55.000Z"):
    return {
        "type": "message",
        "id": mid,
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _omp_assistant(
    model,
    inp,
    out,
    cache_read=0,
    cache_write=0,
    total=None,
    cost=None,
    provider=None,
    api=None,
    mid="a1",
    ts="2026-07-27T19:12:27.452Z",
    tools=None,
    reasoning_tokens=None,
):
    usage = {"input": inp, "output": out, "cacheRead": cache_read, "cacheWrite": cache_write}
    usage["totalTokens"] = total if total is not None else inp + out + cache_read + cache_write
    if reasoning_tokens is not None:  # OpenAI's reasoning_tokens detail -- a SUBSET of
        usage["reasoningTokens"] = reasoning_tokens  # output, never added to it
    if cost is not None:
        usage["cost"] = {"total": cost}
    # omp records the model BARE and the route as a separate "provider" field (unlike
    # pi, which already qualifies "model"), so callers pass both to exercise
    # OmpStore._model_label's join.
    message = {"role": "assistant", "model": model, "usage": usage}
    if provider is not None:
        message["provider"] = provider
    if api is not None:
        message["api"] = api
    if tools:  # the step's toolCall blocks, for the Tools tab
        message["content"] = [
            {"type": "toolCall", "id": f"{mid}-t{i}", "name": t, "arguments": {}}
            for i, t in enumerate(tools)
        ]
    return {"type": "message", "id": mid, "timestamp": ts, "message": message}


def _omp_write(root, project, sid, rows, ts_prefix="2026-07-27T19-11-52-093Z"):
    d = os.path.join(root, project)
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, f"{ts_prefix}_{sid}.jsonl"), rows)


def _omp_write_subagent(root, project, ts_prefix, parent_sid, agent, rows, chain=()):
    # A subagent transcript lives in a DIRECTORY named exactly like the transcript
    # that spawned it, minus ".jsonl"; the file's own basename (sans extension) is
    # the agent label, never an id -- its own `session` record inside `rows` carries
    # the real uuid. `chain` names the agents between the root and this one, since
    # omp applies the same rule recursively: chain=("Impl",) writes
    # <ts>_<sid>/Impl/<agent>.jsonl, i.e. a grandchild of the root.
    d = os.path.join(root, project, f"{ts_prefix}_{parent_sid}", *chain)
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, f"{agent}.jsonl"), rows)


def _omp_agent_db(path, rows, wal=False):
    # omp's real auth_credentials schema carries more columns (disabled_cause,
    # identity_key, ...) but OmpStore._load_oauth_providers selects only
    # (provider, credential_type) -- the `data` column below stands in for the
    # LIVE oauth tokens the real file holds, to make it obvious a test that
    # accidentally read it would be reading something that looks like a secret.
    conn = sqlite3.connect(path)
    if wal:
        # The real agent.db is journal_mode=wal, which is what puts a login change in
        # the -wal sidecar (and churns -shm on every read). Only the cache-fingerprint
        # test needs that, so it stays opt-in.
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE auth_credentials ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, "
        "credential_type TEXT NOT NULL, data TEXT NOT NULL, "
        "disabled_cause TEXT, identity_key TEXT)"
    )
    for provider, credential_type in rows:
        conn.execute(
            "INSERT INTO auth_credentials (provider, credential_type, data) VALUES (?, ?, ?)",
            (provider, credential_type, "FAKE-DO-NOT-READ"),
        )
    conn.commit()
    conn.close()


OCL_SID = "01998b2c-7d41-7a90-bf03-2b6e1c9f04aa"


def _ocl_args():
    return type("Args", (), {"demo": False})()


def _ocl_user(text, mid="u1", ts="2026-04-27T16:00:00.000Z"):
    return {
        "type": "message",
        "id": mid,
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _ocl_msg(
    model,
    inp,
    out,
    cache_read=0,
    cache_write=0,
    total=None,
    cost=None,
    provider=None,
    api=None,
    mid="a1",
    ts="2026-04-27T16:00:16.401Z",
    tools=None,
):
    usage = {"input": inp, "output": out, "cacheRead": cache_read, "cacheWrite": cache_write}
    usage["totalTokens"] = total if total is not None else inp + out + cache_read + cache_write
    if cost is not None:
        usage["cost"] = {"total": cost}  # OpenClaw records cost as an object; only .total read
    message = {"role": "assistant", "usage": usage}
    if tools is not None:
        # The step's toolCall content blocks. Real OpenClaw writes three key shapes
        # ({arguments,id,name,partialJson} / {arguments,id,input,name} / {arguments,id,name});
        # `name` is the only field present in all three and the only one read.
        message["content"] = [
            {"type": "toolCall", "id": f"call_{i}", "name": t, "arguments": "{}"}
            for i, t in enumerate(tools)
        ]
    if model is not None:
        message["model"] = model
    if provider is not None:
        message["provider"] = provider
    if api is not None:
        message["api"] = api
    return {"type": "message", "id": mid, "timestamp": ts, "message": message}


def _ocl_write(root, agent, sid, rows, suffix=".jsonl"):
    d = os.path.join(root, "agents", agent, "sessions")
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, f"{sid}{suffix}"), rows)


def _zaly_args():
    return type("Args", (), {"demo": False})()


def _zaly_store(root, state_dir=None):
    # Pin $ZALY_STATE while constructing (auth.json is read in __init__) so the test
    # never picks up the developer's real ~/.local/state/zaly/auth.json.
    old = os.environ.get("ZALY_STATE")
    os.environ["ZALY_STATE"] = state_dir or os.path.join(root, "state-none")
    try:
        return ot.ZalyStore(root, _zaly_args())
    finally:
        if old is None:
            os.environ.pop("ZALY_STATE", None)
        else:
            os.environ["ZALY_STATE"] = old


def _zaly_settings(
    sid, workspace, model="anthropic/claude-opus-4-6", ts=1783696388553, reasoning=None, uuid=None
):
    settings = {
        "version": 2,
        "sessionId": sid,
        "cwd": workspace,
        "workspace": workspace,
        "modelId": model,
    }
    if reasoning is not None:  # the reasoning level in force from this node on
        settings["reasoning"] = reasoning
    return {
        "type": "session-settings",
        "uuid": uuid or "n-settings",
        "ts": ts,
        "settings": settings,
    }


def _zaly_user(text, mid="u1", ts=1783696388555):
    return {
        "type": "message",
        "uuid": f"n-{mid}",
        "ts": ts,
        "message": {"role": "user", "content": text, "id": mid, "ts": ts},
    }


def _zaly_assistant(
    model,
    inp,
    out,
    cache_read=0,
    cache_write=0,
    reasoning=0,
    cost=None,
    mid="a1",
    ts=1783696394242,
    tools=None,
):
    # Usage lives on message.meta (unlike pi/OpenClaw); `cost` is a per-component USD
    # object mirroring the token fields -- there is no .total.
    usage = {
        "input": inp,
        "output": out,
        "cacheRead": cache_read,
        "cacheWrite": cache_write,
        "reasoning": reasoning,
    }
    if cost is not None:
        usage["cost"] = cost
    content = [{"type": "text", "text": "ok"}]
    if tools:
        content += [
            {"type": "tool-call", "id": f"{mid}-t{i}", "name": t, "params": {}}
            for i, t in enumerate(tools)
        ]
    meta = {"finishReason": "stop", "usage": usage}
    if model is not None:
        meta["modelId"] = model
    return {
        "type": "message",
        "uuid": f"n-{mid}",
        "ts": ts,
        "message": {"role": "assistant", "content": content, "meta": meta, "id": mid, "ts": ts},
    }


def _zaly_write(root, slug, dir_id, rows):
    d = os.path.join(root, "sessions", slug, dir_id)
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, "session.jsonl"), rows)


# --- Gemini CLI: chat recordings under tmp/<slug>/chats, subagents nested one deeper ---

GEMINI_SID = "3f9a1c22-9e77-4b0a-9c5e-6a1d2f8b4c30"


def _gemini_args():
    return type("Args", (), {"demo": False})()


def _gemini_meta(sid, project, start="2026-08-20T09:15:00.000Z", kind=None, summary=None):
    # The metadata record is the transcript's first line. projectHash is sha256 of the
    # project root -- one-way, but invertible against the registry's own paths.
    meta = {
        "sessionId": sid,
        "projectHash": hashlib.sha256(project.encode("utf-8")).hexdigest(),
        "startTime": start,
        "lastUpdated": start,
    }
    if kind is not None:
        meta["kind"] = kind
    if summary is not None:
        meta["summary"] = summary
    return meta


def _gemini_user(text, mid="u1", ts="2026-08-20T09:15:01.000Z"):
    return {"id": mid, "timestamp": ts, "type": "user", "content": [{"text": text}]}


def _gemini_turn(
    model,
    prompt,
    output,
    cached=0,
    thoughts=0,
    tool=0,
    total=None,
    mid="m1",
    ts="2026-08-20T09:15:09.000Z",
    tools=None,
):
    # usageMetadata as Gemini records it: promptTokenCount INCLUDES the cache read, while
    # thoughts and toolUse are additive, so the default total sums all four.
    rec = {
        "id": mid,
        "timestamp": ts,
        "type": "gemini",
        "model": model,
        "content": [{"text": "ok"}],
        "tokens": {
            "input": prompt,
            "output": output,
            "cached": cached,
            "thoughts": thoughts,
            "tool": tool,
            "total": prompt + output + thoughts + tool if total is None else total,
        },
    }
    if tools:
        rec["toolCalls"] = [
            {"id": f"{mid}-t{i}", "name": t, "args": {}, "status": "success", "timestamp": ts}
            for i, t in enumerate(tools)
        ]
    return rec


def _gemini_write(root, slug, rows, name="session-2026-08-20T09-15-3f9a1c22.jsonl", project=None):
    """Write a main-session transcript, plus the .project_root marker when asked."""
    d = os.path.join(root, "tmp", slug, "chats")
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, name), rows)
    if project is not None:
        with open(os.path.join(root, "tmp", slug, ".project_root"), "w", encoding="utf-8") as fh:
            fh.write(project)


def _gemini_write_subagent(root, slug, parent_sid, child_sid, rows):
    # Parentage is the directory name: chats/<parent session id>/<child>.jsonl.
    d = os.path.join(root, "tmp", slug, "chats", parent_sid)
    os.makedirs(d, exist_ok=True)
    _write_jsonl(os.path.join(d, f"{child_sid}.jsonl"), rows)


def _gemini_registry(root, projects):
    # ~/.gemini/projects.json maps {project path -> slug}.
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "projects.json"), "w", encoding="utf-8") as fh:
        json.dump({"projects": projects}, fh)


# --- Antigravity: per-conversation SQLite whose payload columns are protobuf ----------

ANTIGRAVITY_SID = "15264218-772f-434a-be2d-997ac0b4b199"


def _antigravity_args():
    return type("Args", (), {"demo": False})()


def _pb_varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _pb_int(field, value):
    return _pb_varint(field << 3) + _pb_varint(value)


def _pb_bytes(field, payload):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return _pb_varint((field << 3) | 2) + _pb_varint(len(payload)) + payload


def _pb_msg(field, *parts):
    return _pb_bytes(field, b"".join(parts))


def _ag_usage(
    response_id,
    system=0,
    fresh=0,
    cache_read=0,
    output=0,
    thinking=0,
    out_total=None,
):
    """One `usage` message. `out_total` defaults to the invariant output + thinking."""
    parts = []
    if system:
        parts.append(_pb_int(1, system))
    if fresh:
        parts.append(_pb_int(2, fresh))
    parts.append(_pb_int(3, output + thinking if out_total is None else out_total))
    if cache_read:
        parts.append(_pb_int(5, cache_read))
    if output:
        parts.append(_pb_int(9, output))
    if thinking:
        parts.append(_pb_int(10, thinking))
    parts.append(_pb_bytes(11, response_id))
    return b"".join(parts)


def _ag_timestamp(field, seconds, nanos=0):
    return _pb_msg(field, _pb_int(1, seconds), _pb_int(2, nanos))


def _ag_gen_metadata(usage, model="gemini-3.7-flash"):
    """A `gen_metadata.data` blob: the usage sits at #1.#4, the model at #1.#19."""
    inner = [_pb_bytes(4, usage)]
    if model:
        inner.append(_pb_bytes(19, model))
    return _pb_msg(1, *inner)


def _ag_step_meta(seconds, usage=None, at_field=9):
    """A `steps.metadata` blob: a timestamp at #1, and optionally a usage message."""
    parts = [_ag_timestamp(1, seconds)]
    if usage is not None:
        parts.append(_pb_bytes(at_field, usage))
    return b"".join(parts)


def _ag_step_payload(prompt):
    """A `steps.step_payload` blob carrying a typed user message at #19.#2."""
    return _pb_msg(19, _pb_bytes(2, prompt))


def _ag_trajectory_meta(workspace, seconds):
    return b"".join(
        [
            _pb_msg(1, _pb_bytes(1, f"file://{workspace}")),
            _ag_timestamp(2, seconds),
        ]
    )


def _antigravity_db(root, sid, *, workspace, created, steps=(), gens=(), variant="antigravity"):
    """Write one conversation database. `steps` are (step_type, metadata, payload)."""
    directory = os.path.join(root, variant, "conversations")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{sid}.db")
    if os.path.exists(path):  # a fixture rewriting the same conversation
        os.remove(path)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE trajectory_metadata_blob (id text, data blob, PRIMARY KEY (id))")
    con.execute(
        "CREATE TABLE steps (idx integer, step_type integer NOT NULL DEFAULT 0, "
        "metadata blob, step_payload blob, PRIMARY KEY (idx))"
    )
    con.execute("CREATE TABLE gen_metadata (idx integer, data blob, PRIMARY KEY (idx))")
    con.execute(
        "INSERT INTO trajectory_metadata_blob VALUES (?, ?)",
        ("main", _ag_trajectory_meta(workspace, created)),
    )
    for idx, (step_type, metadata, payload) in enumerate(steps):
        con.execute("INSERT INTO steps VALUES (?, ?, ?, ?)", (idx, step_type, metadata, payload))
    for idx, blob in enumerate(gens):
        con.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, blob))
    con.commit()
    con.close()
    return path


def _ag_tool_step(seconds, tool, call_id="call_1"):
    """A tool-call step: the name lives on the metadata, and it carries no usage."""
    return (
        132,
        _ag_step_meta(seconds) + _pb_msg(4, _pb_bytes(1, call_id), _pb_bytes(2, tool)),
        None,
    )


def _ag_subagent_step(seconds, child_sid, parent_sid, agent="Joke Writer"):
    """The step carrying a subagent's reply back, which is where the child id lives."""
    payload = _pb_msg(
        114,
        _pb_msg(2, _pb_bytes(1, f"Message from {agent} (self)")),
        _pb_bytes(3, "agent_message"),
        _pb_msg(4, _pb_bytes(2, parent_sid), _pb_bytes(3, child_sid)),
    )
    return (101, _ag_step_meta(seconds), payload)


@contextmanager
def fake_herdr(version: str):
    """Run a herdr socket that answers ping with ``version``, exported like a pane does."""
    root = tempfile.mkdtemp(prefix="herdr")
    path = os.path.join(root, "h.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)

    def answer():
        conn, _ = server.accept()
        with conn:
            request = json.loads(conn.makefile().readline())
            reply = {
                "id": request["id"],
                "result": {"type": "pong", "version": version, "protocol": 22},
            }
            conn.sendall((json.dumps(reply) + "\n").encode())

    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    saved = {k: os.environ.get(k) for k in ("HERDR_ENV", "HERDR_SOCKET_PATH")}
    os.environ.update(HERDR_ENV="1", HERDR_SOCKET_PATH=path)
    ot.util._HERDR_VERSION = False
    try:
        yield
    finally:
        ot.util._HERDR_VERSION = False
        for key, value in saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value
        server.close()
        shutil.rmtree(root, ignore_errors=True)


@contextmanager
def newest_catalog_layer(tree):
    """A synthetic catalog layer newer than the bundled one: the snapshot changes every
    release and need not keep the cards a rule was first noticed on."""
    from opentab.accounting import pricing

    layer = pricing._parse_catalog({"providers": tree, "fetched_at": "9999-12-31T00:00:00Z"})
    real_layers = pricing._layers
    pricing.model_tiers.cache_clear()
    try:
        with patch.object(pricing, "_layers", lambda: [layer, *real_layers()]):
            yield
    finally:
        pricing.model_tiers.cache_clear()

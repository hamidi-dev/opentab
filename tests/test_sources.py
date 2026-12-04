import contextlib
import io
import json
import os
import sqlite3
import tempfile
from dataclasses import asdict
from unittest.mock import patch

import opentab as ot
from opentab.stores.opencode import REQUIRED_SCHEMA, REQUIRED_SCHEMA_V2

from tests._support import FakeStore, _empty_opencode_db, _parse, _write_csv, workflow


def test_remote_source_factory_merges_live_and_imported_rows_with_live_duplicates_winning():
    for local, imported in ((True, True), (True, False), (False, True), (False, False)):
        with tempfile.TemporaryDirectory() as tmp:
            args = _parse(["--source", "remote", "--remotes", tmp, "--no-cache"])
            if imported:
                rows = [
                    workflow("shared", "2026-09-01", title="stale shared"),
                    workflow("remote", "2026-09-02"),
                ]
                with open(os.path.join(tmp, "server.json"), "w") as handle:
                    json.dump(
                        {
                            "opentab_export": 1,
                            "label": "server",
                            "records_cost": True,
                            "workflows": [asdict(row) for row in rows],
                            "model_breakdown": [],
                        },
                        handle,
                    )
            live = FakeStore([workflow("shared", "2026-09-03", title="live shared")])
            with patch.object(
                ot.sources, "available_sources", return_value=["opencode"] if local else []
            ), patch.object(ot.sources, "make_store", return_value=(live, "")), patch.object(
                ot.util, "local_machine_name", return_value="laptop"
            ):
                if not local and not imported:
                    try:
                        ot.sources._build_store(args, "remote")
                    except SystemExit as exc:
                        assert "No machine summaries" in str(exc)
                    else:
                        raise AssertionError("empty fleet accepted")
                    continue
                store, message = ot.sources._build_store(args, "remote")
            rows = store.workflows()
            assert len(rows) == (2 if imported else 1)
            shared = next(row for row in rows if row.id == "shared")
            assert shared.title == ("live shared" if local else "stale shared")
            assert shared.machine == ("laptop" if local else "server")
            assert "fleet" in message
            if local and not imported:
                assert store.fleet_warning


def test_explicit_backend_selection_reports_missing_data_instead_of_opening_other_sources():
    with tempfile.TemporaryDirectory() as tmp:
        args = _parse([])
        for name in (
            "db",
            "claude_dir",
            "codex_dir",
            "hermes_db",
            "csv",
            "jsonl",
            "pi_dir",
            "omp_dir",
            "openclaw_dir",
            "zaly_dir",
            "gemini_dir",
            "antigravity_dir",
            "grok_dir",
        ):
            setattr(args, name, os.path.join(tmp, "missing", name))
        args.copilot_dirs, args.vscode_dirs = [], []
        for key in (
            "claude",
            "codex",
            "hermes",
            "csv",
            "jsonl",
            "pi",
            "omp",
            "openclaw",
            "zaly",
            "gemini",
            "antigravity",
            "grok",
        ):
            try:
                ot.sources._build_store(args, key)
            except SystemExit as exc:
                assert "not found" in str(exc) or "No " in str(exc), (key, str(exc))
            else:
                raise AssertionError(f"missing {key} silently opened")
        for conversation in (False, True):
            args.conversation_sources_only = conversation
            with patch.object(ot.sources, "available_sources", return_value=[]):
                try:
                    ot.sources._build_store(args, "all")
                except SystemExit as exc:
                    assert (
                        "no supported conversation sources" in str(exc)
                        if conversation
                        else "no data sources" in str(exc)
                    )
                else:
                    raise AssertionError("empty source catalog accepted")


def test_cache_wrapper_bypasses_combined_and_unsupported_backends_without_constructing_cache():
    args = _parse([])
    plain = FakeStore([])
    combined = ot.CombinedStore([plain])
    with patch.object(ot.sources, "CachedStore", side_effect=AssertionError("must not cache")):
        assert ot.sources._wrap_cache(plain, "opencode", args) is plain
        assert ot.sources._wrap_cache(combined, "all", args) is combined


def test_conversation_all_builds_only_present_supported_readers():
    args = ot.parse_args(["conversations", "index", "--allow-raw-content"])
    built = []

    def make_store(_args, key):
        built.append(key)
        return FakeStore([workflow(key, "2026-09-01 12:00:00")]), ""

    with (
        patch.object(
            ot.sources,
            "available_sources",
            return_value=[
                "opencode",
                "hermes",
                "claude",
                "csv",
                "codex",
                "copilot",
                "pi",
                "omp",
                "grok",
            ],
        ),
        patch.object(ot.sources, "make_store", side_effect=make_store),
    ):
        store, _ = ot.sources._build_store(args, "all")

    assert built == ["opencode", "hermes", "claude", "codex", "copilot", "pi", "omp", "grok"]
    assert {row.id for row in store.workflows()} == ot.sources.CONVERSATION_SOURCES


def test_ordinary_all_keeps_the_full_accounting_source_catalog():
    args = _parse(["--source", "all"])
    built = []

    def make_store(_args, key):
        built.append(key)
        return FakeStore([workflow(key, "2026-09-01 12:00:00")]), ""

    with (
        patch.object(ot.sources, "available_sources", return_value=["opencode", "hermes"]),
        patch.object(ot.sources, "make_store", side_effect=make_store),
    ):
        ot.sources._build_store(args, "all")

    assert built == ["opencode", "hermes"]


def test_custom_source_combination_builds_only_selected_leaves_and_filters_search():
    args = _parse([])
    built = []

    def make_store(_args, key):
        built.append(key)
        return FakeStore([workflow(key, "2026-09-01 12:00:00")]), ""

    with (
        patch.object(
            ot.sources, "available_sources", return_value=["opencode", "claude", "csv", "codex"]
        ),
        patch.object(ot.sources, "make_store", side_effect=make_store),
    ):
        store, _ = ot.sources._build_store(args, "csv,opencode,csv")
        assert built == ["opencode", "csv"]
        assert {row.id for row in store.workflows()} == {"opencode", "csv"}
        assert "OpenCode" in store.source_name and store.source_name != "all"
        built.clear()
        args.conversation_sources_only = True
        store, _ = ot.sources._build_store(args, "opencode,csv")
        assert built == ["opencode"]
        assert [row.id for row in store.workflows()] == ["opencode"]
        try:
            ot.sources._build_store(args, "opencode,missing")
        except SystemExit as exc:
            assert "no longer available" in str(exc)
        else:
            raise AssertionError("missing custom source was accepted")


def test_saved_custom_sources_restore_available_members_and_explicit_source_wins():
    args = _parse([])
    saved = {"source": "opencode,claude"}
    with patch.object(
        ot.sources, "available_sources", return_value=["opencode", "claude", "codex"]
    ):
        assert ot.sources.resolve_source(args, saved) == "opencode,claude"
        args.source = "codex"
        assert ot.sources.resolve_source(args, saved) == "codex"
        args.source = "auto"
    with patch.object(ot.sources, "available_sources", return_value=["opencode", "codex"]):
        assert ot.sources.resolve_source(args, saved) == "opencode"
    with patch.object(ot.sources, "available_sources", return_value=["codex"]):
        assert ot.sources.resolve_source(args, saved) == "codex"


def test_conversation_specific_defaults_build_an_explicit_read_only_opencode_store():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "opencode.db")
        _empty_opencode_db(db)
        args = ot.parse_args(
            [
                "conversations",
                "index",
                "--allow-raw-content",
                "--harness",
                "opencode",
                "--db",
                db,
            ]
        )
        with open(db, "rb") as fh:
            before = fh.read()
        store = ot.sources.make_store(args, args.source)[0]
        assert store.workflows() == []
        with open(db, "rb") as fh:
            assert fh.read() == before


def test_next_source_name_names_the_destination():
    with tempfile.TemporaryDirectory() as tmp:
        # both sources present -> the cycle is opencode / claude / all
        db = os.path.join(tmp, "opencode.db")
        _empty_opencode_db(db)
        cdir = os.path.join(tmp, "projects", "slug")
        os.makedirs(cdir)
        with open(os.path.join(cdir, "s.jsonl"), "w") as fh:
            fh.write("{}\n")
        args = type(
            "Args",
            (),
            {
                "since": None,
                "until": None,
                "days": None,
                "source": "auto",
                "db": db,
                "claude_dir": os.path.join(tmp, "projects"),
                "demo": False,
            },
        )()
        app = ot.App(FakeStore([workflow("a", "2026-06-01 12:00:00")]), args)
        app.source_key = "opencode"
        assert app.next_source_name() == "Claude Code"
        app.source_key = "claude"
        assert app.next_source_name() == "all"
        app.source_key = "all"
        assert app.next_source_name() == "OpenCode"


def test_path_and_csv_flag_both_select_the_csv_source():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = os.path.join(tmp, "requests.csv")
        _write_csv(
            csv_path,
            ["timestamp", "model", "input_tokens", "output_tokens"],
            [["2026-06-18T10:00:00Z", "gpt-4o", 100, 10]],
        )
        # All three forms point at the same CSV and open it on its own -- no saying
        # "csv" twice. (The bare positional, the --csv flag, and --source csv + path.)
        for argv in ([csv_path], ["--csv", csv_path], ["--source", "csv", csv_path]):
            a = _parse(argv)
            assert a.source == "csv", argv
            assert a.csv == csv_path, argv
        # Bare `opentab` is unchanged: auto-merge, CSV auto-discovered at the default path.
        bare = _parse([])
        assert bare.source == "auto"
        assert bare.csv == ot.DEFAULT_CSV_PATH


def test_path_arg_infers_source_routes_under_all_and_rejects_bad_paths():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "opencode.db")
        _empty_opencode_db(db)
        # A .db positional selects opencode and fills --db.
        a = _parse([db])
        assert a.source == "opencode" and a.db == db

        csv_path = os.path.join(tmp, "requests.csv")
        _write_csv(
            csv_path,
            ["timestamp", "model", "input_tokens", "output_tokens"],
            [["2026-06-18T10:00:00Z", "gpt-4o", 100, 10]],
        )
        # --source all keeps the merged view but still routes the path into the csv slot.
        a = _parse(["--source", "all", csv_path])
        assert a.source == "all" and a.csv == csv_path

        # A missing file and an ambiguous directory both exit with an error.
        for bad in ([os.path.join(tmp, "nope.csv")], [tmp]):
            try:
                _parse(bad)
                raise AssertionError(f"expected an error for {bad}")
            except SystemExit:
                pass


def test_a_db_that_is_not_opencodes_exits_cleanly_instead_of_a_sqlite_traceback():
    # `--db` (and the documented `opentab path/to/opencode.db` shortcut) names an
    # arbitrary file, so picking the wrong .db is an ordinary mistake. Existence alone
    # used to be the whole check, and the reply was a raw sqlite traceback out of the
    # first query ("no such table: session", or "file is not a database") rather than
    # the clean SystemExit every neighbouring backend produces -- HermesStore, the other
    # DB backend, probes its schema and degrades.
    with tempfile.TemporaryDirectory() as tmp:
        other = os.path.join(tmp, "other.db")
        conn = sqlite3.connect(other)
        conn.execute("create table unrelated (id integer)")
        conn.commit()
        conn.close()
        # Names are not the signal, twice over: `session` is what any web app's session
        # store calls its own (that one died on "no such table: message" one frame later,
        # at the deferred model_breakdown scan), and a foreign PAIR of session+message
        # tables passes a name check and then dies on "no such column: child.id". The
        # check is against opencode.REQUIRED_SCHEMA -- the columns every query path uses
        # unconditionally, declared beside the SQL so the two cannot drift.
        webapp = os.path.join(tmp, "webapp.db")
        conn = sqlite3.connect(webapp)
        conn.executescript(
            "create table session (sid text primary key, data blob);"
            "create table message (mid text primary key, data blob);"
        )
        conn.commit()
        conn.close()
        assert ot.sources.opencode_db_verdict(webapp)[0] == "foreign"
        assert "session.id" in ot.sources.opencode_db_verdict(webapp)[1]
        assert "opencode" not in ot.sources.available_sources(_parse(["--db", webapp]))
        # The requirement is exactly the columns every query path uses unconditionally
        # -- and NOTHING else, or a real old database that works today would be
        # rejected: cost/tokens_*/time_updated/title/directory are all probed with
        # fallbacks. A db with only the required set must both pass and run.
        old_schema = os.path.join(tmp, "old.db")
        conn = sqlite3.connect(old_schema)
        conn.executescript(
            "".join(
                f"create table {table} ({', '.join(cols)});"
                for table, cols in REQUIRED_SCHEMA.items()
            )
        )
        conn.commit()
        conn.close()
        assert ot.sources.opencode_db_verdict(old_schema) == ("", "")
        store = ot.sources.make_store(
            _parse(["--db", old_schema, "--source", "opencode"]), "opencode"
        )[0]
        assert store.workflows() == [] and store.model_breakdown() == []
        prose = os.path.join(tmp, "notes.db")
        with open(prose, "w") as fh:
            fh.write("this is not a database at all\n")

        for path in (other, prose, webapp):
            args = _parse(["--db", path, "--source", "opencode"])
            try:
                ot.sources.make_store(args, "opencode")
            except SystemExit as exc:
                assert "OpenCode database" in str(exc) and path in str(exc)
            else:
                raise AssertionError("expected a SystemExit for " + path)

        # ...and it must not be merged into `all` either, where one unusable file would
        # otherwise take down every other backend in the run.
        assert "opencode" not in ot.sources.available_sources(_parse(["--db", other]))
        # ...and the KIND separates "wrong file" from "can't read this one", which are
        # opposite next steps. A locked db is not evidence about its schema.
        assert ot.sources.opencode_db_verdict(other)[0] == "foreign"
        assert ot.sources.opencode_db_verdict(prose)[0] == "foreign"
        locked = os.path.join(tmp, "locked.db")
        w = sqlite3.connect(locked)
        w.execute("PRAGMA journal_mode=DELETE")  # rollback journal: a writer blocks readers
        w.executescript(
            "create table session (id text primary key, parent_id text, time_created integer);"
            "create table message (id text primary key, session_id text, data text);"
        )
        w.commit()
        w.execute("begin exclusive")
        w.execute("insert into session values ('s1', null, 1780000000000)")
        real_connect = sqlite3.connect
        try:
            # Without SQLite's default 5s busy wait: the verdict is what is under test.
            with patch.object(
                ot.sources.sqlite3, "connect", lambda *a, **k: real_connect(*a, timeout=0, **k)
            ):
                kind, msg = ot.sources.opencode_db_verdict(locked)
            assert kind == "unreadable" and "could not be read" in msg
        finally:
            w.rollback()
            w.close()
        assert ot.sources.opencode_db_verdict(locked)[0] == ""  # readable again
        # A missing file keeps its own (different) message.
        missing = os.path.join(tmp, "nope.db")
        try:
            ot.sources.make_store(_parse(["--db", missing, "--source", "opencode"]), "opencode")
        except SystemExit as exc:
            assert "not found" in str(exc)


def test_opencode_v2_schema_is_detected_without_legacy_tables():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "opencode.db")
        with contextlib.closing(sqlite3.connect(db)) as conn:
            for table, columns in REQUIRED_SCHEMA_V2.items():
                conn.execute(f"create table {table} ({', '.join(columns)})")
            conn.commit()
        args = _parse(["--db", db, "--source", "opencode"])
        assert ot.sources.opencode_db_verdict(db) == ("", "")
        assert "opencode" in ot.sources.available_sources(args)
        store, _ = ot.sources.make_store(args, "opencode")
        try:
            assert store.workflows() == []
            assert store.model_breakdown() == []
        finally:
            store.conn.close()


def test_opencode_v2_incomplete_schema_is_not_accepted_as_a_database():
    with tempfile.TemporaryDirectory() as tmp:
        for table, columns in REQUIRED_SCHEMA_V2.items():
            for missing in columns:
                db = os.path.join(tmp, f"{table}-{missing}.db")
                with contextlib.closing(sqlite3.connect(db)) as conn:
                    for name, names in REQUIRED_SCHEMA_V2.items():
                        included = [c for c in names if (name, c) != (table, missing)]
                        conn.execute(f"create table {name} ({', '.join(included)})")
                    conn.commit()
                kind, detail = ot.sources.opencode_db_verdict(db)
                assert kind == "foreign" and f"{table}.{missing}" in detail


def test_a_real_opencode_db_is_still_detected_and_opened():
    # The guard above must not cost the ordinary case: a real OpenCode schema (even with
    # no sessions yet) stays present in the cycle and builds a Store.
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "opencode.db")
        _empty_opencode_db(db)
        assert "opencode" in ot.sources.available_sources(_parse(["--db", db]))
        store = ot.sources.make_store(_parse(["--db", db, "--source", "opencode"]), "opencode")[0]
        assert store.workflows() == []


class _FakeRemote:
    # Only the two fields _fleet_warning reads; building a real fleet would scan the
    # developer's own harnesses (make_store's remote branch calls available_sources).
    def __init__(self, machines=(), unreadable=()):
        self.machines = list(machines)
        self.unreadable = list(unreadable)


def test_a_fleet_that_dropped_what_you_named_says_so():
    warn = ot.sources._fleet_warning
    # Nothing wrong: silence. A warning here would fire on every ordinary launch.
    assert warn(_FakeRemote(["box"]), "/remotes", "laptop") == ""
    # An unreadable summary is the most actionable of the three, so it wins.
    both = _FakeRemote([], ["/tmp/box.json"])
    assert "box.json" in warn(both, "/remotes", "laptop")
    assert "unreadable" in warn(both, "/remotes", "laptop")
    # Nothing loaded at all names the path it looked in.
    assert "no machine summaries" in warn(_FakeRemote(), "/remotes", "laptop")
    # A pulled label equal to this host's name is folded into the live machine by
    # CombinedStore.machine_meta -- the quiet case, since its sessions still show.
    collision = warn(_FakeRemote(["laptop"]), "/remotes", "laptop")
    assert "laptop" in collision and "--label" in collision


def test_the_unreadable_warning_stays_one_line_for_many_files():
    bad = [f"/tmp/box{n}.json" for n in range(9)]
    line = ot.sources._fleet_warning(_FakeRemote(["box"], bad), "/remotes", "laptop")
    assert "+6" in line and "box8.json" not in line and "\n" not in line


def test_a_summary_passed_as_a_bare_path_is_named_rather_than_called_ambiguous():
    # `opentab box.json` is what you type after `opentab export - > box.json`. It cannot
    # route (a summary is every harness on ANOTHER box, not a harness), but "can't tell
    # which source" sends you to --source, which has no slot for it.
    with tempfile.TemporaryDirectory() as d:
        summary = os.path.join(d, "box.json")
        with open(summary, "w", encoding="utf-8") as fh:
            json.dump({"opentab_export": 2, "label": "box", "workflows": []}, fh)
        plain = os.path.join(d, "plain.json")
        with open(plain, "w", encoding="utf-8") as fh:
            json.dump({"something": "else"}, fh)
        assert ot.sources._is_machine_summary(summary)
        assert not ot.sources._is_machine_summary(plain)
        assert not ot.sources._is_machine_summary(os.path.join(d, "gone.json"))

        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                _parse([summary])
        except SystemExit:
            pass
        assert "opentab machines open" in err.getvalue()


def test_the_empty_fleet_line_stands_down_right_after_a_pull():
    # `opentab pull box` that fails has ALREADY printed the ssh reason per machine.
    # Repeating "run `opentab pull HOST`" under it is advice to redo what just failed,
    # and it would displace that reason. The other two states still apply: a pull can
    # land a truncated summary, and it can fetch a box named like this one.
    warn = ot.sources._fleet_warning
    assert warn(_FakeRemote(), "/remotes", "laptop", pulled=True) == ""
    assert "no machine summaries" in warn(_FakeRemote(), "/remotes", "laptop", pulled=False)
    assert "unreadable" in warn(_FakeRemote([], ["/r/b.json"]), "/r", "laptop", pulled=True)
    assert "--label" in warn(_FakeRemote(["laptop"]), "/r", "laptop", pulled=True)


def test_the_collision_line_needs_a_live_machine_to_merge_into():
    # With no local harness RemoteStore is the only store, its metadata stays non-live,
    # and CombinedStore.machine_meta has nothing to fold the same-named summary into --
    # so the line would describe a merge that did not happen.
    warn = ot.sources._fleet_warning
    assert warn(_FakeRemote(["laptop"]), "/r", "laptop", live=True) != ""
    assert warn(_FakeRemote(["laptop"]), "/r", "laptop", live=False) == ""


def _no_history_args(tmp, extra=()):
    args = _parse([*extra])
    for slot in (
        "db",
        "claude_dir",
        "codex_dir",
        "hermes_db",
        "csv",
        "jsonl",
        "pi_dir",
        "omp_dir",
        "openclaw_dir",
        "zaly_dir",
        "gemini_dir",
        "antigravity_dir",
        "grok_dir",
        "copilot_dir",
        "vscode_dir",
    ):
        if hasattr(args, slot):
            setattr(args, slot, os.path.join(tmp, "absent", slot))
    return args


def test_empty_machine_gets_a_friendly_no_history_message():
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False):
        os.environ.pop("COPILOT_OTEL_FILE_EXPORTER_PATH", None)
        args = _no_history_args(tmp)
        key = ot.sources.resolve_source(args, {})
        assert key == "opencode"
        try:
            ot.sources.require_history(args, key)
        except SystemExit as exc:
            text = str(exc)
        else:
            raise AssertionError("expected SystemExit")
    assert "No supported AI usage history was found" in text
    assert "Claude Code" in text and "Codex" in text
    assert "opentab doctor" in text and "--harness" in text
    assert "database not found" not in text


def test_explicit_harness_keeps_its_own_error_and_present_history_passes():
    with tempfile.TemporaryDirectory() as tmp:
        args = _no_history_args(tmp, ["--harness", "opencode"])
        ot.sources.require_history(args, "opencode")  # explicit choice: no override
        auto = _no_history_args(tmp)
        auto.csv = os.path.join(tmp, "r.csv")
        _write_csv(auto.csv, ["a"], [])
        key = ot.sources.resolve_source(auto, {})
        ot.sources.require_history(auto, key)
        assert key == "csv"

import argparse
import json
import os
import shutil
import tempfile
import urllib.parse

import opentab as ot
from opentab.accounting.tiers import node_api_cost, row_api_cost

ROOT_SID = "01a218e7-94d8-7e03-a8ce-62bc3d749039"
KID_SID = "01a218e7-c59e-7201-93e2-775f6f452708"
FORK_SID = "01a218e8-544a-7ef1-81c6-1e1117a8be51"
T0 = 1795713300000  # ms; 2026-11-26T17:15:00Z


def _args(**kw):
    return argparse.Namespace(demo=False, **kw)


def _store(home):
    return ot.GrokStore(home, _args())


def _estimate(store, sid, *, root=False):
    # What "$" shows: Grok's price is list price, so it is never recorded spend.
    return sum(row_api_cost(r, root=root) for r in store.model_breakdown() if r["root_id"] == sid)


def _usage(inp, cached, out, ticks, model="grok-4.7-build", calls=1, reasoning=0):
    bucket = {
        "inputTokens": inp,
        "outputTokens": out,
        "totalTokens": inp + out,
        "cachedReadTokens": cached,
        "cacheCreationTokens": 0,
        "reasoningTokens": reasoning,
        "modelCalls": calls,
        "costUsdTicks": ticks,
    }
    return {**bucket, "modelUsage": {model: dict(bucket)}}


def _rec(sid, update, ms, **meta):
    return {
        "timestamp": ms // 1000,
        "timestamp_us": ms * 1000,
        "method": "session/update",
        "params": {"sessionId": sid, "update": update, "_meta": {"agentTimestampMs": ms, **meta}},
    }


def _prompt(sid, text, ms, index):
    update = {
        "sessionUpdate": "user_message_chunk",
        "content": {"type": "text", "text": text},
        "_meta": {"modelId": "grok-4.7", "promptIndex": index},
    }
    return _rec(sid, update, ms)


def _tool(sid, name, call_id, prompt_id, ms):
    update = {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": name, "rawInput": {}}
    return _rec(sid, update, ms, promptId=prompt_id)


def _done(sid, prompt_id, usage, ms):
    update = {
        "sessionUpdate": "turn_completed",
        "prompt_id": prompt_id,
        "stop_reason": "end_turn",
        "usage": usage,
    }
    return _rec(sid, update, ms)


def _session(
    home, sid, cwd, records=(), *, title="", parent=None, forked_at=None, kind=None, usage_json=None
):
    group = urllib.parse.quote(cwd, safe="")
    d = os.path.join(home, "sessions", group, sid)
    os.makedirs(d, exist_ok=True)
    summary = {
        "info": {"id": sid, "cwd": cwd},
        "created_at": "2026-11-26T17:14:49.670763Z",
        "updated_at": "2026-11-26T17:25:26.193024Z",
        "current_model_id": "grok-4.7",
        "generated_title": title,
    }
    if parent:
        summary["parent_session_id"] = parent
        summary["forked_at"] = forked_at
    if kind:
        summary["session_kind"] = kind
    with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh)
    with open(os.path.join(d, "updates.jsonl"), "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    if usage_json is not None:
        with open(os.path.join(d, "usage.json"), "w", encoding="utf-8") as fh:
            json.dump(usage_json, fh)
    return d


def _link(parent_dir, parent_sid, child_sid, kind="general-purpose", description="Reply with PONG"):
    meta_dir = os.path.join(parent_dir, "subagents", child_sid)
    os.makedirs(meta_dir, exist_ok=True)
    meta = {
        "subagent_id": child_sid,
        "parent_session_id": parent_sid,
        "child_session_id": child_sid,
        "subagent_type": kind,
        "description": description,
        "status": "completed",
    }
    with open(os.path.join(meta_dir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh)


def _tree(tmp):
    """Root with one subagent and two turns; recorded numbers from a real run."""
    home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
    os.makedirs(cwd)
    root = _session(
        home,
        ROOT_SID,
        cwd,
        [
            _prompt(ROOT_SID, "Spawn one subagent", T0, 0),
            _tool(ROOT_SID, "spawn_subagent", "call-1", "p1", T0 + 1000),
            _tool(ROOT_SID, "spawn_subagent", "call-1", "p1", T0 + 1001),  # replay
            _done(
                ROOT_SID,
                "p1",
                _usage(83467, 45312, 215, 1002560000, calls=3, reasoning=167),
                T0 + 20000,
            ),
            _prompt(ROOT_SID, "Reply with just ", T0 + 60000, 1),
            _prompt(ROOT_SID, "OK2.", T0 + 60001, 1),
            _done(ROOT_SID, "p2", _usage(34414, 34304, 16, 174680000), T0 + 70000),
        ],
        title="Spawn explore subagent",
    )
    _session(
        home,
        KID_SID,
        cwd,
        [
            _prompt(KID_SID, "Reply with just the word PONG.", T0 + 2000, 0),
            _done(KID_SID, "k1", _usage(14998, 1152, 25, 284180000), T0 + 5000),
        ],
        kind="subagent",
    )
    _link(root, ROOT_SID, KID_SID)
    return home, cwd, root


def test_input_includes_cache_reads_and_the_estimate_reproduces_grok_own_price():
    # The recorded numbers are a real run; Grok priced them at 1002560000 + 174680000
    # ticks (root) and 284180000 (subagent), 10^10 ticks per USD. The "$" estimate of
    # the grok-4.7-build wire id must land on exactly that.
    with tempfile.TemporaryDirectory() as tmp:
        home, _cwd, _root = _tree(tmp)
        store = _store(home)
        rows = {r["root_id"]: r for r in store.model_breakdown()}
        row = rows[ROOT_SID]
        # Root own: 83467-45312 + 34414-34304 uncached; the child folds into the subtree.
        assert row["input"] == 38155 + 110 + (14998 - 1152)
        assert row["cache_read"] == 45312 + 34304 + 1152
        assert row["output"] == 215 + 16 + 25  # reasoning is inside output
        assert row["reasoning"] == 0
        assert row["tokens_total"] == 83682 + 34430 + 15023
        assert row["cost"] == row["root_cost"] == 0  # list price, not spend
        assert not store.records_cost
        assert row["unpriced_input"] == row["input"] and row["unpriced_output"] == row["output"]
        assert abs(_estimate(store, ROOT_SID) - 0.146142) < 1e-9
        assert abs(_estimate(store, ROOT_SID, root=True) - 0.117724) < 1e-9
        assert row["runs"] == 3 + 1 + 1


def test_subagent_links_from_parent_meta_and_folds_into_one_workflow():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        store = _store(home)
        flows = store.workflows()
        assert [w.id for w in flows] == [ROOT_SID]
        w = flows[0]
        assert w.subagents == 1 and w.source == "Grok"
        assert w.title == "Spawn explore subagent"
        nodes = store.workflow_nodes(ROOT_SID)
        assert [(n["id"], n["depth"], n["agent"]) for n in nodes] == [
            (ROOT_SID, 0, "-"),
            (KID_SID, 1, "general-purpose"),
        ]
        assert nodes[1]["title"] == "Reply with PONG"
        assert nodes[1]["cost"] == 0
        assert abs(node_api_cost(nodes[1]) - 0.028418) < 1e-9


def test_turns_join_prompts_tools_and_chunked_prompt_text():
    with tempfile.TemporaryDirectory() as tmp:
        home, _cwd, _root = _tree(tmp)
        store = _store(home)
        store.workflows()
        turns = store.message_timeline(ROOT_SID)
        assert [t["depth"] for t in turns] == [1, 0, 0]
        assert turns[1]["tools"] == ["spawn_subagent"]  # one call, its replay ignored
        assert turns[2]["prompt_full"] == "Reply with just OK2."
        assert turns[1]["prompt_id"] != turns[2]["prompt_id"]
        assert not store.supports_context_curve(ROOT_SID)
        tools = store.tool_breakdown(ROOT_SID)
        assert [t["tool"] for t in tools] == ["spawn_subagent"]


def test_fork_drops_turns_it_inherited_from_its_parent():
    # A fork copies the parent's turns (same prompt ids) into its own log; counting them
    # again would bill the parent's spend twice.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        _session(
            home,
            FORK_SID,
            cwd,
            [
                _prompt(FORK_SID, "Spawn one subagent", T0, 0),
                _done(FORK_SID, "p1", _usage(83467, 45312, 215, 1002560000, calls=3), T0 + 20000),
                _prompt(FORK_SID, "Reply with just OK.", T0 + 90000, 1),
                _done(FORK_SID, "f2", _usage(34616, 10112, 15, 541540000), T0 + 95000),
            ],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        store = _store(home)
        flows = {w.id: w for w in store.workflows()}
        assert set(flows) == {ROOT_SID, FORK_SID}
        assert abs(_estimate(store, FORK_SID) - 0.054154) < 1e-9
        assert flows[FORK_SID].total_tokens == 34631
        assert [t["prompt_full"] for t in store.message_timeline(FORK_SID)] == [
            "Reply with just OK."
        ]
        # The status path reads one subtree and must reach the same answer.
        cold = _store(home)
        assert abs(sum(node_api_cost(n) for n in cold.status_nodes(FORK_SID)) - 0.054154) < 1e-9


def test_fork_of_a_deleted_session_keeps_the_copy_as_the_only_record():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        # A usage.json-only turn from before forked_at: the time rule would drop it if
        # the deleted parent were still treated as owning it.
        turn = {
            "turnNumber": 1,
            "endedAt": "2026-11-26T17:10:00+00:00",
            **_usage(1000, 0, 10, 2000000000),
        }
        _session(
            home,
            FORK_SID,
            cwd,
            [],
            parent=ROOT_SID,
            forked_at="2026-11-26T18:00:00Z",
            usage_json={"turns": [turn]},
        )
        assert _store(home).workflows()[0].total_tokens == 1010


def test_usage_json_is_the_fallback_without_turn_completed_records():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        turn = {"turnNumber": 1, "endedAt": "2026-11-26T17:16:32+00:00", **_usage(500, 100, 20, 0)}
        _session(
            home, ROOT_SID, cwd, [_prompt(ROOT_SID, "hi", T0, 0)], usage_json={"turns": [turn]}
        )
        store = _store(home)
        w = store.workflows()[0]
        assert w.total_tokens == 520 and w.total_cost == 0
        row = store.model_breakdown()[0]
        # A zero-cost turn stays unpriced so "$" can estimate it.
        assert (row["unpriced_input"], row["unpriced_cache_read"], row["unpriced_output"]) == (
            400,
            100,
            20,
        )
        assert w.unpriced_tokens == 520


def test_usage_less_session_and_torn_line_are_ignored():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        _session(home, "01a218ff-0000-7000-8000-000000000000", cwd, [])
        with open(os.path.join(root, "updates.jsonl"), "a", encoding="utf-8") as fh:
            fh.write('{"params": {"update": {"sessionUpdate": "turn_comp')
        assert [w.id for w in _store(home).workflows()] == [ROOT_SID]


def test_root_of_and_recent_roots_resolve_subagents_without_parsing():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        store = _store(home)
        assert store.root_of(KID_SID) == ROOT_SID
        assert store.root_of(ROOT_SID) == ROOT_SID
        assert store.root_of("nope") is None
        assert store.root_of("../x") is None
        roots = store.recent_roots()
        assert [r["id"] for r in roots] == [ROOT_SID]
        assert roots[0]["directory"] == cwd
        assert store._sessions is None  # nothing was parsed
        cost = sum(node_api_cost(n) for n in _store(home).status_nodes(ROOT_SID))
        assert abs(cost - 0.146142) < 1e-9


def test_meta_naming_another_parent_and_cycles_cannot_capture_a_session():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        kid_dir = os.path.join(os.path.dirname(root), KID_SID)
        _link(kid_dir, KID_SID, ROOT_SID)  # a cycle: the child claims the root
        meta = os.path.join(root, "subagents", "stray", "meta.json")
        os.makedirs(os.path.dirname(meta))
        with open(meta, "w", encoding="utf-8") as fh:
            json.dump({"parent_session_id": "someone-else", "child_session_id": KID_SID}, fh)
        # A stray meta naming another parent must not adopt an unrelated session.
        other = "01a218ee-0000-7000-8000-000000000000"
        _session(home, other, cwd, [_done(other, "o1", _usage(10, 0, 1, 0), T0)])
        stray = os.path.join(root, "subagents", other, "meta.json")
        os.makedirs(os.path.dirname(stray))
        with open(stray, "w", encoding="utf-8") as fh:
            json.dump({"parent_session_id": "someone-else", "child_session_id": other}, fh)
        assert _store(home).root_of(other) == other
        shutil.rmtree(os.path.join(os.path.dirname(root), other))
        store = _store(home)
        flows = store.workflows()
        assert len(flows) == 1
        assert flows[0].total_tokens == 83682 + 34430 + 15023
        # Lookups must name the root the browser lists, from either end of the cycle.
        listed = flows[0].id
        assert _store(home).root_of(ROOT_SID) == listed
        assert _store(home).root_of(KID_SID) == listed
        assert [r["id"] for r in _store(home).recent_roots()] == [listed]


def test_source_is_detected_only_with_a_session_directory():
    with tempfile.TemporaryDirectory() as tmp:
        home = os.path.join(tmp, ".grok")
        os.makedirs(os.path.join(home, "sessions"))
        args = _args(grok_dir=home)
        assert not ot.sources._grok_available(home)
        _tree(tmp)
        assert ot.sources._grok_available(home)
        store, _msg = ot.sources._build_store(args, "grok")
        assert isinstance(store, ot.GrokStore)
        assert ot.sources.RESUME_COMMANDS["Grok"] == "grok --resume"


def test_default_dir_honors_grok_home():
    old = os.environ.get("GROK_HOME")
    try:
        os.environ["GROK_HOME"] = "/tmp/elsewhere"
        assert ot.default_grok_dir() == "/tmp/elsewhere"
        del os.environ["GROK_HOME"]
        assert ot.default_grok_dir() == os.path.expanduser("~/.grok")
    finally:
        if old is not None:
            os.environ["GROK_HOME"] = old


def test_usage_json_turns_missing_from_the_log_are_added_and_logged_ones_are_not():
    # A session an older Grok started keeps its early turns only in usage.json once a
    # newer build resumes it and logs turn_completed for the new turns.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        old = {
            "turnNumber": 1,
            "endedAt": "2026-11-26T17:10:00+00:00",
            **_usage(1000, 0, 10, 1000000000),
        }
        new_usage = _usage(2000, 500, 20, 2000000000)
        new = {"turnNumber": 2, "endedAt": "2026-11-26T17:16:00+00:00", **new_usage}
        _session(
            home,
            ROOT_SID,
            cwd,
            [_done(ROOT_SID, "p2", new_usage, T0 + 60000)],
            usage_json={"turns": [old, new]},
        )
        w = _store(home).workflows()[0]
        assert w.total_tokens == 1010 + 2020


def test_a_replayed_completion_counts_once_but_a_resumed_event_counter_does_not_merge():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        done = _done(ROOT_SID, "p1", _usage(1000, 0, 10, 1000000000), T0)
        done["params"]["_meta"]["eventId"] = f"{ROOT_SID}-14"
        resumed = _done(ROOT_SID, "p2", _usage(1000, 0, 10, 1000000000), T0 + 60000)
        resumed["params"]["_meta"]["eventId"] = f"{ROOT_SID}-14"  # counter restarted
        _session(home, ROOT_SID, cwd, [done, done, resumed])
        assert _store(home).workflows()[0].total_tokens == 2 * 1010


def test_an_empty_newer_session_is_not_offered_to_lookups():
    # Launching grok and quitting writes a session with no turns; --goto and `cost`
    # must not pick it over the listed one (it is newer).
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        empty = "01a218ff-0000-7000-8000-000000000000"
        d = _session(home, empty, cwd, [_prompt(empty, "hi", T0 + 900000, 0)])
        later = os.stat(os.path.join(d, "updates.jsonl")).st_mtime + 60
        os.utime(os.path.join(d, "updates.jsonl"), (later, later))
        store = _store(home)
        assert [r["id"] for r in store.recent_roots()] == [ROOT_SID]
        assert store.root_of(empty) is None
        assert [w.id for w in store.workflows()] == [ROOT_SID]


def test_malformed_prompt_index_and_tool_call_id_are_skipped_not_fatal():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        bad_prompt = _prompt(ROOT_SID, "hello", T0, 0)
        bad_prompt["params"]["update"]["_meta"]["promptIndex"] = []
        bad_tool = _tool(ROOT_SID, "grep", [], "p1", T0 + 1)
        _session(
            home,
            ROOT_SID,
            cwd,
            [bad_prompt, bad_tool, _done(ROOT_SID, "p1", _usage(100, 0, 1, 1000000), T0 + 2)],
        )
        store = _store(home)
        assert len(store.workflows()) == 1
        assert store.message_timeline(ROOT_SID)[0]["tools"] == ["grep"]


def test_a_fork_turn_with_the_same_counters_as_an_inherited_one_counts_once():
    # Parent's old turn A lives only in usage.json; the fork inherits A and then logs a
    # new turn B with identical counters. Matching on counters alone would swallow A
    # against B and add B a second time.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        same = _usage(1000, 0, 10, 1000000000)
        a = {"turnNumber": 1, "endedAt": "2026-11-26T17:00:00+00:00", **same}
        b = {"turnNumber": 2, "endedAt": "2026-11-26T18:30:00+00:00", **same}
        _session(home, ROOT_SID, cwd, [], usage_json={"turns": [a]})
        b_ms = 1795717800000  # 2026-11-26T18:30:00Z
        _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "b", same, b_ms)],
            parent=ROOT_SID,
            forked_at="2026-11-26T18:00:00Z",
            usage_json={"turns": [a, b]},
        )
        flows = {w.id: w for w in _store(home).workflows()}
        assert flows[FORK_SID].total_tokens == 1010


def test_a_fork_with_only_inherited_turns_is_not_offered_to_lookups():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        d = _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "p1", _usage(83467, 45312, 215, 1002560000, calls=3), T0 + 20000)],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        later = os.stat(os.path.join(d, "updates.jsonl")).st_mtime + 60
        os.utime(os.path.join(d, "updates.jsonl"), (later, later))
        store = _store(home)
        assert store.root_of(FORK_SID) is None
        assert [r["id"] for r in store.recent_roots()] == [ROOT_SID]
        assert FORK_SID not in {w.id for w in store.workflows()}


def test_an_identical_inherited_turn_just_before_the_fork_does_not_claim_the_new_one():
    # A (inherited, 18:30:12) and B (new, 18:30:14) have identical counters and sit 2 s
    # apart, inside the match window; B's log record must pair with B (closest), not
    # with A, which comes first in the file.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        same = _usage(1000, 0, 10, 1000000000)
        a = {"turnNumber": 1, "endedAt": "2026-11-26T18:30:12+00:00", **same}
        b = {"turnNumber": 2, "endedAt": "2026-11-26T18:30:14+00:00", **same}
        _session(home, ROOT_SID, cwd, [], usage_json={"turns": [a]})
        _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "b", same, 1795717814000)],  # 18:30:14Z
            parent=ROOT_SID,
            forked_at="2026-11-26T18:30:13Z",
            usage_json={"turns": [a, b]},
        )
        flows = {w.id: w for w in _store(home).workflows()}
        assert flows[FORK_SID].total_tokens == 1010


def _log(home, sid, calls):
    # Grok's shared per-request log: prompt tokens include the cache read, completion
    # tokens include reasoning; no model, no price.
    import datetime

    os.makedirs(os.path.join(home, "logs"), exist_ok=True)
    with open(os.path.join(home, "logs", "unified.jsonl"), "a", encoding="utf-8") as fh:
        for ms, prompt, cached, completion in calls:
            ts = datetime.datetime.fromtimestamp(ms / 1000, tz=datetime.timezone.utc)
            fh.write(
                json.dumps(
                    {
                        "ts": ts.isoformat().replace("+00:00", "Z"),
                        "msg": "shell.turn.start",
                        "sid": sid,
                    }
                )
                + "\n"
            )
            ctx = {
                "prompt_tokens": prompt,
                "cached_prompt_tokens": cached,
                "completion_tokens": completion,
            }
            rec = {
                "ts": ts.isoformat()[:23] + "Z",
                "msg": "shell.turn.inference_done",
                "sid": sid,
                "ctx": ctx,
            }
            fh.write(json.dumps(rec) + "\n")


def _two_call_session(tmp):
    home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
    os.makedirs(cwd)
    usage = _usage(30000 + 32000, 0 + 29000, 100 + 50, 0, calls=2)
    _session(
        home,
        ROOT_SID,
        cwd,
        [
            _prompt(ROOT_SID, "look around", T0, 0),
            _tool(ROOT_SID, "grep", "c1", "p1", T0 + 2100),
            _tool(ROOT_SID, "read_file", "c2", "p1", T0 + 2101),
            _tool(ROOT_SID, "list_dir", "c3", "p1", T0 + 4950),  # after request two
            _done(ROOT_SID, "p1", usage, T0 + 5000),
        ],
    )
    return home


def test_the_shared_log_splits_a_turn_into_its_requests_with_real_prompt_sizes():
    with tempfile.TemporaryDirectory() as tmp:
        home = _two_call_session(tmp)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        _log(home, "someone-else", [(T0 + 3000, 999, 0, 9)])
        store = _store(home)
        w = store.workflows()[0]
        assert w.total_tokens == 62150  # the split never changes the ledger
        rows = store.message_timeline(ROOT_SID)
        assert [r["context_tokens"] for r in rows] == [30000, 32000]
        assert [(r["input"], r["cache_read"], r["output"]) for r in rows] == [
            (30000, 0, 100),
            (3000, 29000, 50),
        ]
        assert [r["tools"] for r in rows] == [["grep", "read_file"], ["list_dir"]]
        assert store.supports_context_curve(ROOT_SID)
        assert store.model_breakdown()[0]["runs"] == 2


def test_calls_that_do_not_add_up_to_the_turn_keep_the_one_aggregate_row():
    # The log rotated, or a headless run logged fewer calls than it made: never let a
    # partial log stand in for the turn, and never draw a curve from an aggregate.
    with tempfile.TemporaryDirectory() as tmp:
        home = _two_call_session(tmp)
        _log(home, ROOT_SID, [(T0 + 4900, 32000, 29000, 50)])
        store = _store(home)
        rows = store.message_timeline(ROOT_SID)
        assert len(rows) == 1 and rows[0]["context_tokens"] is None
        assert rows[0]["tools"] == ["grep", "read_file", "list_dir"]
        assert not store.supports_context_curve(ROOT_SID)
        assert store.workflows()[0].total_tokens == 62150


def test_both_the_call_count_and_the_token_sums_must_match_before_splitting():
    cases = {
        # Right count, wrong sums (another run's calls in the window).
        "sums": [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 28000, 50)],
        # Right sums, wrong count (one call logged as two halves would be invented).
        "count": [
            (T0 + 2000, 30000, 0, 100),
            (T0 + 4000, 16000, 14500, 25),
            (T0 + 4900, 16000, 14500, 25),
        ],
    }
    for name, calls in cases.items():
        with tempfile.TemporaryDirectory() as tmp:
            home = _two_call_session(tmp)
            _log(home, ROOT_SID, calls)
            store = _store(home)
            assert len(store.message_timeline(ROOT_SID)) == 1, name
            assert not store.supports_context_curve(ROOT_SID), name


def test_split_requests_price_their_own_long_context_tier():
    # grok-4.7 bills a request over 200k at the long-context rates. Only a split row
    # knows its request was that big; an aggregate of 251k over two calls does not.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        usage = _usage(251000, 0, 20, 0, calls=2)
        _session(
            home,
            ROOT_SID,
            cwd,
            [_prompt(ROOT_SID, "big", T0, 0), _done(ROOT_SID, "p1", usage, T0 + 9000)],
        )
        long, short = ot.model_price("grok-4.7", 250000), ot.model_price("grok-4.7")
        assert long != short
        expected = (
            250000 * long[0] / 1e6
            + 10 * long[1] / 1e6
            + 1000 * short[0] / 1e6
            + 10 * short[1] / 1e6
        )
        _log(home, ROOT_SID, [(T0 + 3000, 250000, 0, 10), (T0 + 8000, 1000, 0, 10)])
        assert abs(_estimate(_store(home), ROOT_SID) - expected) < 1e-9
        cold = sum(node_api_cost(n) for n in _store(home).status_nodes(ROOT_SID))
        assert abs(cold - expected) < 1e-9  # `opentab cost` agrees with the browser


def test_a_call_after_the_turn_ended_belongs_to_the_next_turn():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        _session(
            home,
            ROOT_SID,
            cwd,
            [
                _done(ROOT_SID, "a", _usage(1000, 0, 10, 0), T0 + 5000),
                _done(ROOT_SID, "b", _usage(2000, 0, 20, 0), T0 + 9000),
            ],
        )
        _log(home, ROOT_SID, [(T0 + 4000, 1000, 0, 10), (T0 + 5500, 2000, 0, 20)])
        store = _store(home)
        assert [r["context_tokens"] for r in store.message_timeline(ROOT_SID)] == [1000, 2000]


def test_identical_requests_in_one_log_both_count_but_a_rotated_copy_does_not():
    with tempfile.TemporaryDirectory() as tmp:
        home = _two_call_session(tmp)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        # The rotated predecessor repeats both lines; still two requests, not four.
        shutil.copy(
            os.path.join(home, "logs", "unified.jsonl"),
            os.path.join(home, "logs", "unified.1.jsonl"),
        )
        assert len(_store(home).message_timeline(ROOT_SID)) == 2
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        usage = _usage(2000, 0, 20, 0, calls=2)
        _session(home, ROOT_SID, cwd, [_done(ROOT_SID, "p1", usage, T0 + 5000)])
        _log(home, ROOT_SID, [(T0 + 3000, 1000, 0, 10), (T0 + 3000, 1000, 0, 10)])
        assert len(_store(home).message_timeline(ROOT_SID)) == 2


def _chunk(sid, kind, text, ms, stream, prompt_id):
    update = {"sessionUpdate": kind, "content": {"type": "text", "text": text}}
    return _rec(sid, update, ms, promptId=prompt_id, streamStartMs=stream)


def test_traces_follow_each_request_stream_with_arguments_and_results():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        s1, s2 = T0 + 500, T0 + 3000  # the two requests' stream starts
        opening = _tool(ROOT_SID, "grep", "c1", "p1", T0 + 2100)
        opening["params"]["_meta"]["streamStartMs"] = s1
        update = {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "c1",
            "rawInput": {"pattern": "bind", "path": "."},
        }
        result = {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "c1",
            "status": "completed",
            "content": [{"type": "content", "content": {"type": "text", "text": "12 matches"}}],
        }
        usage = _usage(30000 + 32000, 29000, 150, 0, calls=2)
        _session(
            home,
            ROOT_SID,
            cwd,
            [
                _prompt(ROOT_SID, "look", T0, 0),
                _chunk(ROOT_SID, "agent_thought_chunk", "Need the ", T0 + 600, s1, "p1"),
                _chunk(ROOT_SID, "agent_thought_chunk", "binds.", T0 + 700, s1, "p1"),
                _chunk(ROOT_SID, "agent_message_chunk", "Searching.", T0 + 800, s1, "p1"),
                opening,
                _rec(ROOT_SID, update, T0 + 2101, promptId="p1", streamStartMs=s1),
                _rec(ROOT_SID, result, T0 + 2500, promptId="p1", streamStartMs=s1),
                _chunk(ROOT_SID, "agent_message_chunk", "Found 12.", T0 + 3500, s2, "p1"),
                _done(ROOT_SID, "p1", usage, T0 + 5000),
            ],
        )
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        store = _store(home)
        rows = store.message_timeline(ROOT_SID)
        assert [(r["has_text"], r["has_reasoning"]) for r in rows] == [(True, True), (True, False)]
        trace = store.turn_content(ROOT_SID)
        first, second = (trace[r["content_key"]] for r in rows)
        assert [e["kind"] for e in first] == ["reasoning", "text", "tool"]
        assert first[0]["text"] == "Need the binds."
        tool = first[2]
        assert (tool["name"], tool["args"], tool["params"]) == ("grep", "bind", [("path", ".")])
        assert tool["output"] == "12 matches" and tool["status"] == "completed"
        assert [e["text"] for e in second] == ["Found 12."]
        one = store.turn_content(ROOT_SID, rows[1]["content_key"])
        assert list(one) == [rows[1]["content_key"]]
        assert store.supports_turn_content(ROOT_SID)


def test_a_fork_shows_traces_only_for_turns_it_owns():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        inherited = _chunk(
            FORK_SID, "agent_message_chunk", "old answer", T0 + 19000, T0 + 18000, "p1"
        )
        mine = _chunk(FORK_SID, "agent_message_chunk", "OK.", T0 + 94000, T0 + 93000, "f2")
        _session(
            home,
            FORK_SID,
            cwd,
            [
                inherited,
                _done(FORK_SID, "p1", _usage(83467, 45312, 215, 1002560000, calls=3), T0 + 20000),
                mine,
                _done(FORK_SID, "f2", _usage(34616, 10112, 15, 541540000), T0 + 95000),
            ],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        trace = _store(home).turn_content(FORK_SID)
        assert [e["text"] for events in trace.values() for e in events] == ["OK."]


def _result(sid, call_id, text, ms, prompt_id, stream):
    update = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": text}}],
    }
    return _rec(sid, update, ms, promptId=prompt_id, streamStartMs=stream)


def test_a_tool_call_id_reused_after_a_resume_is_a_new_call_with_its_own_result():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        a_open = _tool(ROOT_SID, "grep", "call-0", "a", T0 + 1000)
        a_open["params"]["_meta"]["streamStartMs"] = T0 + 500
        b_open = _tool(ROOT_SID, "grep", "call-0", "b", T0 + 61000)  # counter restarted
        b_open["params"]["_meta"]["streamStartMs"] = T0 + 60500
        _session(
            home,
            ROOT_SID,
            cwd,
            [
                a_open,
                _result(ROOT_SID, "call-0", "A result", T0 + 1100, "a", T0 + 500),
                _done(ROOT_SID, "a", _usage(1000, 0, 10, 0), T0 + 2000),
                b_open,
                _result(ROOT_SID, "call-0", "B result", T0 + 61100, "b", T0 + 60500),
                _done(ROOT_SID, "b", _usage(1000, 0, 10, 0), T0 + 62000),
            ],
        )
        store = _store(home)
        rows = store.message_timeline(ROOT_SID)
        assert [r["tools"] for r in rows] == [["grep"], ["grep"]]
        trace = store.turn_content(ROOT_SID)
        assert [trace[r["content_key"]][0]["output"] for r in rows] == ["A result", "B result"]
        # A full read of A must not pick up B's later result for the reused id.
        only_a = store.turn_content(ROOT_SID, rows[0]["content_key"])
        assert only_a[rows[0]["content_key"]][0]["output"] == "A result"


def test_a_split_turn_record_without_a_stream_start_is_not_guessed_onto_a_row():
    with tempfile.TemporaryDirectory() as tmp:
        home = _two_call_session(tmp)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        d = os.path.join(home, "sessions", os.listdir(os.path.join(home, "sessions"))[0], ROOT_SID)
        stray = _rec(
            ROOT_SID,
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "?"}},
            T0 + 2100,
            promptId="p1",
        )
        late = _chunk(ROOT_SID, "agent_message_chunk", "after", T0 + 5500, T0 + 5400, "p1")
        # Both rows hold real content, so a guess would have somewhere to land.
        real = [
            _chunk(ROOT_SID, "agent_message_chunk", "one", T0 + 900, T0 + 500, "p1"),
            _chunk(ROOT_SID, "agent_message_chunk", "two", T0 + 3500, T0 + 3000, "p1"),
        ]
        with open(os.path.join(d, "updates.jsonl"), "a", encoding="utf-8") as fh:
            for rec in (*real, stray, late):
                fh.write(json.dumps(rec) + "\n")
        trace = _store(home).turn_content(ROOT_SID)
        texts = [e.get("text") for events in trace.values() for e in events if e["kind"] == "text"]
        assert sorted(texts) == ["one", "two"]


def test_a_malformed_shared_log_record_is_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        home = _two_call_session(tmp)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        with open(os.path.join(home, "logs", "unified.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "ts": "2026-11-26T17:15:01Z",
                        "msg": "shell.turn.inference_done",
                        "sid": [],
                        "ctx": {},
                    }
                )
                + "\n"
            )
        assert len(_store(home).message_timeline(ROOT_SID)) == 2


def test_retention_warns_only_when_a_config_layer_turns_cleanup_on():
    with tempfile.TemporaryDirectory() as tmp:
        home = os.path.join(tmp, ".grok")
        os.makedirs(home)
        assert not ot.grok_retention(home).needs_warning  # default: kept forever

        def write(name, text):
            with open(os.path.join(home, name), "w", encoding="utf-8") as fh:
                fh.write(text)

        write("config.toml", "[storage]\ncleanup_ttl_days = 0  # off\n[ui]\ncleanup_ttl_days = 3\n")
        assert not ot.grok_retention(home).needs_warning  # 0 is off; [ui] is not storage
        write("config.toml", "[storage]\ncleanup_ttl_days = 30\n")
        write("managed_config.toml", "storage.cleanup_ttl_days = 7\n")
        r = ot.grok_retention(home)
        assert (r.days, os.path.basename(r.path), r.needs_warning) == (
            7,
            "managed_config.toml",
            True,
        )
        write("requirements.toml", '[storage]\ncleanup_ttl_days = "soon"\n')
        assert ot.grok_retention(home).unknown  # unreadable fails open: warn


def test_turns_carry_the_session_effort_and_its_real_context_window():
    with tempfile.TemporaryDirectory() as tmp:
        home, _cwd, root = _tree(tmp)
        with open(os.path.join(root, "signals.json"), "w", encoding="utf-8") as fh:
            json.dump({"contextWindowTokens": 256000}, fh)
        with open(os.path.join(root, "chat_history.jsonl"), "w", encoding="utf-8") as fh:
            for effort in ("high", "high"):
                fh.write(json.dumps({"type": "assistant", "reasoning_effort": effort}) + "\n")
        store = _store(home)
        store.workflows()
        own = [r for r in store.message_timeline(ROOT_SID) if not r["depth"]]
        assert {(r["effort"], r["context_window"]) for r in own} == {("high", 256000)}
        assert ot.row_context_window(own[0]) == 256000
        # A session that changed effort stays unknown rather than guessing per turn.
        with open(os.path.join(root, "chat_history.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "reasoning_effort": "low"}) + "\n")
        fresh = _store(home)
        fresh.workflows()
        assert {r["effort"] for r in fresh.message_timeline(ROOT_SID) if not r["depth"]} == {""}


def test_conversation_reads_prompts_and_answers_per_request_and_verifies_ownership():
    from opentab.conversations.reader import ConversationError

    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        with open(os.path.join(root, "updates.jsonl"), "a", encoding="utf-8") as fh:
            for rec in (
                _chunk(ROOT_SID, "agent_message_chunk", "Spawn", T0 + 15000, T0 + 14000, "p1"),
                _chunk(ROOT_SID, "agent_message_chunk", "ed it.", T0 + 15100, T0 + 14000, "p1"),
                _chunk(
                    ROOT_SID, "agent_thought_chunk", "secret plan", T0 + 15200, T0 + 14000, "p1"
                ),
            ):
                fh.write(json.dumps(rec) + "\n")
        store = _store(home)
        source = store.conversation_source(ROOT_SID)
        texts = [(r["role"], r["parts"][0]["text"]) for r in source["records"]]
        assert texts == [
            ("user", "Spawn one subagent"),
            ("user", "Reply with just OK2."),
            ("assistant", "Spawned it."),
        ]
        assert [e["id"] for e in source["executions"]] == [ROOT_SID, KID_SID]
        kid = store.conversation_source(ROOT_SID, KID_SID)
        assert [r["role"] for r in kid["records"]] == ["user"]
        assert store.conversation_manifest(ROOT_SID)
        for bad_root, execution in ((KID_SID, None), ("nope", None), (ROOT_SID, "nope")):
            try:
                store.conversation_source(bad_root, execution)
            except ConversationError:
                continue
            raise AssertionError((bad_root, execution))
        # A record claiming another session inside this log fails closed.
        foreign = _prompt("someone-else", "x", T0 + 99000, 9)
        with open(os.path.join(root, "updates.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(foreign) + "\n")
        try:
            store.conversation_source(ROOT_SID)
        except ConversationError as exc:
            assert exc.code == "ambiguous_execution"
        else:
            raise AssertionError("foreign record accepted")
        demo = ot.GrokStore(home, argparse.Namespace(demo=True))
        assert not demo.supports_conversation(ROOT_SID)
        try:
            demo.conversation_source(ROOT_SID)
        except ConversationError:
            pass
        else:
            raise AssertionError("demo read conversation content")


def test_a_fork_conversation_omits_its_copy_of_the_parent_history():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        _session(
            home,
            FORK_SID,
            cwd,
            [
                _prompt(FORK_SID, "Spawn one subagent", T0, 0),
                _prompt(FORK_SID, "Reply with just OK.", T0 + 90000, 1),
            ],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        records = _store(home).conversation_source(FORK_SID)["records"]
        assert [r["parts"][0]["text"] for r in records] == ["Reply with just OK."]


def _cached(home):
    args = type("A", (), {"demo": False, "no_cache": False})()
    return ot.CachedStore(_store(home), "grok|" + home, args)


def _append(path, *records):
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))


def test_a_warm_start_rereads_only_the_tree_that_changed():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        other = "01a218ee-0000-7000-8000-000000000000"
        _session(home, other, cwd, [_done(other, "o1", _usage(500, 0, 5, 0), T0)])
        cold = _cached(home)
        cold.workflows()
        cold.model_breakdown()  # writes the cache, as App's deferred scan does

        hit = _cached(home)
        hit.workflows()
        assert hit.served_from_cache
        _append(
            os.path.join(root, "updates.jsonl"),
            _done(ROOT_SID, "p3", _usage(1000, 0, 10, 0), T0 + 99000),
        )
        warm = _cached(home)
        rows = {w.id: w.total_tokens for w in warm.workflows()}
        assert warm.served_incrementally is True
        full = {w.id: w.total_tokens for w in _store(home).workflows()}
        assert rows == full and rows[ROOT_SID] == 83682 + 34430 + 15023 + 1010
        assert sorted(r["tokens_total"] for r in warm.model_breakdown()) == sorted(
            r["tokens_total"] for r in _store(home).model_breakdown()
        )


def test_a_change_to_a_fork_parent_reprices_the_fork_too():
    # The fork's rows depend on what its parent owns; a splice of the parent alone
    # would leave the fork counting a turn the parent now claims.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "late", _usage(1000, 0, 10, 0), T0 + 200000)],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        cold = _cached(home)
        cold.workflows()
        cold.model_breakdown()
        _append(
            os.path.join(root, "updates.jsonl"),
            _done(ROOT_SID, "late", _usage(1000, 0, 10, 0), T0 + 199000),
        )
        warm = {w.id: w.total_tokens for w in _cached(home).workflows()}
        assert warm == {w.id: w.total_tokens for w in _store(home).workflows()}
        assert FORK_SID not in warm  # its only turn is now the parent's


def test_the_subagent_drill_reads_only_that_execution_under_its_own_root():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        kid_dir = os.path.join(os.path.dirname(root), KID_SID)
        _append(
            os.path.join(kid_dir, "updates.jsonl"),
            _chunk(KID_SID, "agent_message_chunk", "PONG", T0 + 4500, T0 + 3000, "k1"),
        )
        store = _store(home)
        store.workflows()
        assert store.node_prompt(ROOT_SID, KID_SID) == "Reply with just the word PONG."
        assert store.node_prompt(ROOT_SID, ROOT_SID) is None
        rows = store.node_timeline(ROOT_SID, KID_SID)
        assert [(r["depth"], r["tokens_total"]) for r in rows] == [(0, 15023)]
        key = rows[0]["content_key"]
        assert store.node_turn_content(ROOT_SID, KID_SID) == {
            key: [{"kind": "text", "text": "PONG", "dropped": 0}]
        }
        assert store.node_turn_content(ROOT_SID, KID_SID, key)[key][0]["text"] == "PONG"
        # Another execution's key, a swapped pair, or an unknown id: nothing.
        assert store.node_turn_content(ROOT_SID, KID_SID, f"{ROOT_SID}:p1") == {}
        assert store.node_timeline(KID_SID, ROOT_SID) is None
        assert store.node_timeline(ROOT_SID, "nope") is None
        assert (
            ot.GrokStore(home, argparse.Namespace(demo=True)).node_timeline(ROOT_SID, KID_SID)
            is None
        )


def test_context_composition_counts_what_grok_sends_including_system_and_tools():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        history = [
            {"type": "system", "content": "s" * 400},
            {
                "type": "user",
                "content": [
                    {"type": "text", "text": "<env>" + "e" * 395 + "</env> Spawn one subagent"}
                ],
            },
            {
                "type": "assistant",
                "content": "a" * 40,
                "tool_calls": [{"id": "t1", "name": "grep", "arguments": '{"pattern": "x"}'}],
            },
            {"type": "tool_result", "tool_call_id": "t1", "content": "r" * 800},
            {
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "think" * 8}],
                "encrypted_content": "zzz",
            },
        ]
        with open(os.path.join(root, "chat_history.jsonl"), "w", encoding="utf-8") as fh:
            for rec in history:
                fh.write(json.dumps(rec) + "\n")
        with open(os.path.join(root, "tool_definitions.json"), "w", encoding="utf-8") as fh:
            json.dump([{"type": "function", "function": {"name": "grep", "parameters": {}}}], fh)
        store = _store(home)
        store.workflows()
        assert store.supports_context(ROOT_SID)
        got = {
            (r["category"], r["kind"]): r["est_tokens"] for r in store.context_breakdown(ROOT_SID)
        }
        assert got[("system prompt", "")] == 100
        assert got[("user prompts", "")] == ot.util.est_tokens("Spawn one subagent")
        assert ("injected context", "") in got
        assert got[("tool results", "grep")] == 200  # named through the call id
        assert ("tool call params", "grep") in got and ("tool definitions", "grep") in got
        assert got[("reasoning", "")] == 10  # the readable summary, not the encrypted blob


def test_a_cached_root_that_becomes_a_subagent_is_not_counted_twice():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        parent = _session(home, ROOT_SID, cwd, [_done(ROOT_SID, "p1", _usage(1000, 0, 10, 0), T0)])
        _session(home, KID_SID, cwd, [_done(KID_SID, "k1", _usage(2000, 0, 20, 0), T0 + 1000)])
        cold = _cached(home)
        cold.workflows()
        cold.model_breakdown()
        _link(parent, ROOT_SID, KID_SID)  # the child's own files do not change
        _append(
            os.path.join(parent, "updates.jsonl"),
            _done(ROOT_SID, "p2", _usage(500, 0, 5, 0), T0 + 5000),
        )
        warm = {w.id: w.total_tokens for w in _cached(home).workflows()}
        assert warm == {w.id: w.total_tokens for w in _store(home).workflows()}
        assert warm == {ROOT_SID: 1010 + 505 + 2020}


def test_a_fork_conversation_manifest_changes_when_its_parent_disappears():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "f2", _usage(100, 0, 1, 0), T0 + 95000)],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        before = _store(home).conversation_manifest(FORK_SID)
        shutil.rmtree(root)
        assert _store(home).conversation_manifest(FORK_SID) != before


def test_context_and_effort_tolerate_malformed_or_missing_fields():
    with tempfile.TemporaryDirectory() as tmp:
        home, _cwd, root = _tree(tmp)
        with open(os.path.join(root, "chat_history.jsonl"), "w", encoding="utf-8") as fh:
            for rec in (
                {"type": "tool_result", "tool_call_id": [], "content": "result"},
                {"type": "assistant", "content": "a", "reasoning_effort": "high"},
                {"type": "assistant", "content": "b"},  # no effort: not agreement
            ):
                fh.write(json.dumps(rec) + "\n")
        store = _store(home)
        store.workflows()
        assert any(r["category"] == "tool results" for r in store.context_breakdown(ROOT_SID))
        assert {r["effort"] for r in store.message_timeline(ROOT_SID) if not r["depth"]} == {""}


def test_ordinary_changes_still_splice_instead_of_reparsing_everything():
    # The absorbed-root guard must not refuse the everyday cases, or warm starts would
    # silently stop being incremental.
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, root = _tree(tmp)
        other = "01a218ee-0000-7000-8000-000000000000"
        _session(home, other, cwd, [_done(other, "o1", _usage(500, 0, 5, 0), T0)])

        def warm_after(change):
            cold = _cached(home)
            cold.workflows()
            cold.model_breakdown()
            change()
            warm = _cached(home)
            rows = {w.id: w.total_tokens for w in warm.workflows()}
            assert rows == {w.id: w.total_tokens for w in _store(home).workflows()}
            return warm.served_incrementally

        kid_log = os.path.join(os.path.dirname(root), KID_SID, "updates.jsonl")
        assert warm_after(
            lambda: _append(kid_log, _done(KID_SID, "k2", _usage(10, 0, 1, 0), T0 + 9000))
        )
        other_log = os.path.join(os.path.dirname(root), other, "updates.jsonl")
        assert warm_after(
            lambda: _append(other_log, _done(other, "o2", _usage(10, 0, 1, 0), T0 + 9000))
        )
        newcomer = "01a218ef-0000-7000-8000-000000000000"
        assert warm_after(
            lambda: _session(home, newcomer, cwd, [_done(newcomer, "n1", _usage(10, 0, 1, 0), T0)])
        )


def _running(tmp, records):
    home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
    os.makedirs(cwd, exist_ok=True)
    _session(home, ROOT_SID, cwd, records, title="long review")
    return home


def test_a_running_turn_shows_its_logged_requests_until_it_completes():
    # Grok writes a turn's usage only when it ends; a headless --prompt-file run is one
    # turn, so without this a 20-minute review stays invisible while it spends.
    with tempfile.TemporaryDirectory() as tmp:
        records = [
            _prompt(ROOT_SID, "review this", T0, 0),
            _tool(ROOT_SID, "read_file", "c1", "p1", T0 + 2100),
        ]
        home = _running(tmp, records)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 4900, 32000, 29000, 50)])
        _log(home, ROOT_SID, [(T0 - 60000, 999, 0, 9)])  # before the prompt: not this turn
        store = _store(home)
        (w,) = store.workflows()
        assert w.total_tokens == 62150
        rows = store.message_timeline(ROOT_SID)
        assert [(r["input"], r["cache_read"], r["output"]) for r in rows] == [
            (30000, 0, 100),
            (3000, 29000, 50),
        ]
        assert rows[0]["tools"] == ["read_file"] and rows[0]["model_name"] == "grok-4.7"
        # --goto and `cost` find it too: the lookups gate on the same rule as the parse.
        assert store.root_of(ROOT_SID) == ROOT_SID
        assert [r["id"] for r in store.recent_roots()] == [ROOT_SID]
        # The turn completes: its own usage replaces the logged requests, never adds.
        usage = _usage(30000 + 32000 + 4000, 29000, 100 + 50 + 10, 0, calls=3)
        _append(
            os.path.join(
                home,
                "sessions",
                os.listdir(os.path.join(home, "sessions"))[0],
                ROOT_SID,
                "updates.jsonl",
            ),
            _done(ROOT_SID, "p1", usage, T0 + 9000),
        )
        assert _store(home).workflows()[0].total_tokens == 66160


def test_a_running_turn_after_completed_ones_counts_only_its_own_requests():
    with tempfile.TemporaryDirectory() as tmp:
        first = _usage(30000, 0, 100, 0, calls=1)
        records = [
            _prompt(ROOT_SID, "one", T0, 0),
            _done(ROOT_SID, "p1", first, T0 + 3000),
            _prompt(ROOT_SID, "two", T0 + 10000, 1),
        ]
        home = _running(tmp, records)
        _log(home, ROOT_SID, [(T0 + 2000, 30000, 0, 100), (T0 + 12000, 40000, 30000, 70)])
        (w,) = _store(home).workflows()
        assert w.total_tokens == 30100 + 40070  # the first turn once, the open one once


def test_a_fork_whose_first_own_turn_is_running_is_offered_to_lookups():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd, _root = _tree(tmp)
        d = _session(
            home,
            FORK_SID,
            cwd,
            [
                _done(FORK_SID, "p1", _usage(83467, 45312, 215, 1002560000, calls=3), T0 + 20000),
                _prompt(FORK_SID, "go on", T0 + 90000, 1),
            ],
            parent=ROOT_SID,
            forked_at="2026-11-26T17:16:20Z",
        )
        later = os.stat(os.path.join(d, "updates.jsonl")).st_mtime + 60
        os.utime(os.path.join(d, "updates.jsonl"), (later, later))
        _log(home, FORK_SID, [(T0 + 92000, 40000, 30000, 70)])
        store = _store(home)
        assert FORK_SID in {w.id for w in store.workflows()}
        assert store.root_of(FORK_SID) == FORK_SID
        assert FORK_SID in [r["id"] for r in store.recent_roots()]


def test_a_prompt_without_any_request_yet_is_still_a_usage_less_session():
    with tempfile.TemporaryDirectory() as tmp:
        home = _running(tmp, [_prompt(ROOT_SID, "hello", T0, 0)])
        store = _store(home)
        assert store.workflows() == []  # launched and asked, nothing spent yet
        assert store.root_of(ROOT_SID) is None and store.recent_roots() == []

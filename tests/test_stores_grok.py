import argparse
import json
import os
import tempfile
import urllib.parse

import opentab as ot

ROOT_SID = "01a218e7-94d8-7e03-a8ce-62bc3d749039"
KID_SID = "01a218e7-c59e-7201-93e2-775f6f452708"
FORK_SID = "01a218e8-544a-7ef1-81c6-1e1117a8be51"
T0 = 1795713300000  # ms; 2026-11-26T17:15:00Z


def _args(**kw):
    return argparse.Namespace(demo=False, **kw)


def _store(home):
    return ot.GrokStore(home, _args())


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


def test_input_includes_cache_reads_and_ticks_are_ten_billion_per_dollar():
    with tempfile.TemporaryDirectory() as tmp:
        home, _cwd, _root = _tree(tmp)
        rows = {r["root_id"]: r for r in _store(home).model_breakdown()}
        row = rows[ROOT_SID]
        # Root own: 83467-45312 + 34414-34304 uncached; the child folds into the subtree.
        assert row["input"] == 38155 + 110 + (14998 - 1152)
        assert row["cache_read"] == 45312 + 34304 + 1152
        assert row["output"] == 215 + 16 + 25  # reasoning is inside output
        assert row["reasoning"] == 0
        assert row["tokens_total"] == 83682 + 34430 + 15023
        assert abs(row["cost"] - 0.146142) < 1e-9
        assert abs(row["root_cost"] - 0.117724) < 1e-9
        assert row["unpriced_input"] == row["unpriced_output"] == 0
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
        assert abs(nodes[1]["cost"] - 0.028418) < 1e-9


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
        assert abs(flows[FORK_SID].total_cost - 0.054154) < 1e-9
        assert [t["prompt_full"] for t in store.message_timeline(FORK_SID)] == [
            "Reply with just OK."
        ]
        # The status path reads one subtree and must reach the same answer.
        cold = _store(home)
        assert abs(sum(n["cost"] for n in cold.status_nodes(FORK_SID)) - 0.054154) < 1e-9


def test_fork_of_a_deleted_session_keeps_the_copy_as_the_only_record():
    with tempfile.TemporaryDirectory() as tmp:
        home, cwd = os.path.join(tmp, ".grok"), os.path.join(tmp, "repo")
        os.makedirs(cwd)
        _session(
            home,
            FORK_SID,
            cwd,
            [_done(FORK_SID, "p1", _usage(1000, 0, 10, 2000000000), T0)],
            parent=ROOT_SID,
            forked_at="2026-11-26T18:00:00Z",
        )
        assert abs(_store(home).workflows()[0].total_cost - 0.2) < 1e-9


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
        cost = sum(n["cost"] for n in _store(home).status_nodes(ROOT_SID))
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
        store = _store(home)
        flows = store.workflows()
        assert len(flows) == 1
        assert abs(flows[0].total_cost - 0.146142) < 1e-9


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

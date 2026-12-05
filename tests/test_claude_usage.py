import json
import os
import tempfile
import urllib.error

from opentab.api import claude_usage
from opentab.persistence import plan_readings, state
from opentab.persistence.plan_readings import latest_claude_reading

PAYLOAD = {
    "five_hour": {"utilization": 22.0, "resets_at": "2026-06-20T18:00:00Z"},
    "seven_day": {"utilization": 43.5, "resets_at": 1782000000},
    "extra": {"utilization": 99},
}


def test_readings_keep_only_the_two_windows():
    values = claude_usage.readings(PAYLOAD)
    assert set(values) == {"5h", "7d"}
    assert values["5h"][0] == 22.0 and values["5h"][1] > 1.7e9
    assert values["7d"] == [43.5, 1782000000.0]
    assert claude_usage.readings({"five_hour": {"utilization": True}}) == {}


def test_refresh_stores_numbers_never_the_token_and_home_reads_them():
    with tempfile.TemporaryDirectory() as root:
        error = claude_usage.refresh(
            1000.0, token_reader=lambda: "sk-secret", fetcher=lambda _t: PAYLOAD, root=root
        )
        assert error is None
        for name in os.listdir(root):
            with open(os.path.join(root, name)) as fh:
                assert "sk-secret" not in fh.read()
        reading = latest_claude_reading(root)
        assert reading["observed_at"] == 1000.0
        assert {x["limit"]: x["used_pct"] for x in reading["limits"]} == {"5h": 22.0, "7d": 43.5}
        assert plan_readings.last_attempt(root) == (1000.0, None)


def test_a_failure_is_a_short_message_and_keeps_the_last_reading():
    def denied(_token):
        raise claude_usage.UsageError(
            "usage endpoint answered HTTP 401 (sign in to Claude Code again)"
        )

    with tempfile.TemporaryDirectory() as root:
        claude_usage.refresh(
            1000.0, token_reader=lambda: "t", fetcher=lambda _t: PAYLOAD, root=root
        )
        error = claude_usage.refresh(2000.0, token_reader=lambda: "t", fetcher=denied, root=root)
        assert "401" in error
        assert plan_readings.last_attempt(root) == (2000.0, error)
        assert latest_claude_reading(root)["observed_at"] == 1000.0
        crash = claude_usage.refresh(
            3000.0, token_reader=lambda: "t", fetcher=lambda _t: 1 / 0, root=root
        )
        assert crash == "usage read failed: ZeroDivisionError"


def test_http_errors_never_echo_the_response():
    def opener(_request, timeout):
        raise urllib.error.HTTPError("u", 429, "secret body", {}, None)

    try:
        claude_usage.fetch("t", opener=opener)
    except claude_usage.UsageError as exc:
        assert str(exc) == "usage endpoint answered HTTP 429" and "secret" not in str(exc)
    else:
        raise AssertionError("expected UsageError")


def test_due_waits_five_minutes_on_its_own_and_one_when_asked():
    with tempfile.TemporaryDirectory() as root:
        assert claude_usage.due(0, root=root)
        plan_readings.mark_attempt(1000.0, None, root)
        assert not claude_usage.due(1100.0, root=root)
        assert claude_usage.due(1100.0, manual=True, root=root)
        assert not claude_usage.due(1030.0, manual=True, root=root)
        assert claude_usage.due(1000.0 + claude_usage.MIN_INTERVAL, root=root)


def test_tier_comes_from_the_account_type_and_api_logins_have_none():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, ".claude.json")
        for account, tier in (
            ({"organizationType": "claude_pro"}, "claude_pro"),
            (
                {
                    "organizationType": "claude_max",
                    "organizationRateLimitTier": "default_claude_max_5x",
                },
                "claude_max_5x",
            ),
            ({"organizationType": "api"}, None),
            (None, None),
        ):
            with open(path, "w") as fh:
                json.dump({"oauthAccount": account}, fh)
            assert claude_usage.claude_tier(path) == tier


def test_choices_are_per_provider_and_later_snoozes_a_week():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "state.json")
        assert state.read_usage_choices(path) == {"claude": None, "codex": None, "copilot": None}
        assert state.usage_ask_due(path, now=0)
        assert state.update_usage("later", ("claude", "codex"), path, now=1000.0) == ""
        assert not state.usage_ask_due(path, now=1000.0 + 86400)
        assert state.usage_ask_due(path, now=1000.0 + state.USAGE_SNOOZE)
        assert state.update_usage("on", ("codex",), path) == ""
        assert state.read_usage_choices(path)["codex"] is True
        assert state.read_usage_choices(path)["claude"] is None
        assert state.update_usage("off", ("claude", "codex"), path) == ""
        assert state.read_usage_choices(path)["claude"] is False
        assert state.read_usage_choices(path)["codex"] is False
        assert state.update_usage("maybe", ("claude",), path) == "invalid operation"
        assert state.update_usage("on", ("gemini",), path) == "invalid operation"

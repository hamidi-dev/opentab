import json
import os
import tempfile
import urllib.error
from datetime import datetime, timezone

from opentab.api import grok_usage
from opentab.persistence import plan_readings
from opentab.tui.views import home as home_views

END = "2026-12-03T14:48:29.641+00:00"
END_EPOCH = datetime(2026, 12, 3, 14, 48, 29, 641000, tzinfo=timezone.utc).timestamp()
# The shape Grok logs (and the endpoint answers in snake_case) for a SuperGrok plan.
CONFIG = {
    "creditUsagePercent": 2.0,
    "currentPeriod": {
        "type": "USAGE_PERIOD_TYPE_WEEKLY",
        "start": "2026-11-26T14:48:29Z",
        "end": END,
    },
    "prepaidBalance": {"val": 0},
    "isUnifiedBillingUser": True,
    "billingPeriodEnd": END,
}


def _log_line(ts, config, tier="SuperGrok Lite", msg="billing: fetched credits config"):
    ctx = {"config": config, "onDemandEnabled": None, "subscriptionTier": tier}
    return json.dumps({"ts": ts, "src": "shell", "lvl": "info", "msg": msg, "ctx": ctx})


def _grok_home(root, lines=(), auth=None):
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    with open(os.path.join(root, "logs", "unified.jsonl"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    if auth is not None:
        with open(os.path.join(root, "auth.json"), "w") as fh:
            json.dump(auth, fh)
    return root


def test_billing_limits_map_the_period_and_read_a_missing_percent_as_zero():
    assert grok_usage.billing_limits(CONFIG) == {"7d": [2.0, END_EPOCH]}
    zero = {k: v for k, v in CONFIG.items() if k != "creditUsagePercent"}
    assert grok_usage.billing_limits(zero) == {"7d": [0.0, END_EPOCH]}  # protobuf omits 0
    monthly = dict(CONFIG, currentPeriod={"type": "USAGE_PERIOD_TYPE_MONTHLY", "end": END})
    assert list(grok_usage.billing_limits(monthly)) == ["month"]
    assert grok_usage.billing_limits(dict(CONFIG, currentPeriod={"type": "OTHER"})) == {}
    assert grok_usage.billing_limits(dict(CONFIG, creditUsagePercent="2")) == {}
    assert grok_usage.billing_limits(None) == {}
    assert grok_usage.tier_key("SuperGrok Lite") == "supergrok_lite"
    assert grok_usage.tier_key(None) == ""


def test_the_newest_logged_meter_wins_and_a_changed_log_is_reread():
    with tempfile.TemporaryDirectory() as root:
        home = _grok_home(
            root,
            [
                _log_line("2026-11-26T17:28:54.769Z", dict(CONFIG, creditUsagePercent=9.0)),
                _log_line("2026-11-26T17:14:46.264Z", CONFIG),
                "not json",
                _log_line("2026-11-26T18:00:00Z", CONFIG, msg="slash.advertise"),
            ],
        )
        entry = grok_usage.latest_logged_reading(home)
        assert entry["vendor"] == "Grok" and entry["tier"] == "supergrok_lite"
        assert entry["limits"] == [{"limit": "7d", "used_pct": 9.0, "resets_at": END_EPOCH}]
        later = _log_line("2026-11-27T09:00:00Z", dict(CONFIG, creditUsagePercent=30.0))
        with open(os.path.join(home, "logs", "unified.jsonl"), "a") as fh:
            fh.write(later + "\n")
        assert grok_usage.latest_logged_reading(home)["limits"][0]["used_pct"] == 30.0
        assert grok_usage.latest_logged_reading(os.path.join(root, "missing")) is None


def test_plans_name_the_supergrok_tier_and_its_weekly_meter():
    entry = {
        "vendor": "Grok",
        "tier": "supergrok_lite",
        "limits": [{"limit": "7d", "used_pct": 2.0, "resets_at": END_EPOCH}],
        "observed_at": END_EPOCH - 86400,
    }
    (gauge,) = home_views.plan_gauges({"plans": [entry]}, END_EPOCH - 3600)
    assert gauge.name == "SuperGrok Lite" and gauge.week == 2.0 and gauge.vendor == "Grok"
    assert "billing endpoint" in home_views.plan_source_note("plan:Grok")


def test_only_an_unexpired_xai_sign_in_is_read_and_never_refreshed():
    issuer = grok_usage.ISSUER + "::client"
    with tempfile.TemporaryDirectory() as root:
        assert grok_usage.grok_login(root) is None
        _grok_home(
            root, auth={"api-key": {"key": "xai-k"}, issuer: {"key": "tok", "expires_at": END}}
        )
        assert grok_usage.grok_login(root) == "grok"
        assert grok_usage.read_token(END_EPOCH - 60, root) == "tok"
        try:
            grok_usage.read_token(END_EPOCH + 60, root)
        except grok_usage.UsageError as exc:
            assert "use Grok once" in str(exc) and "tok" not in str(exc)
        else:
            raise AssertionError("an expired token must be reported")


def test_refresh_keeps_the_percent_and_tier_and_reads_back_as_grok():
    payload = {"config": CONFIG, "on_demand_enabled": None, "subscription_tier": "SuperGrok Lite"}
    with tempfile.TemporaryDirectory() as root:
        error = grok_usage.refresh(
            5.0, token_reader=lambda: "tok", fetcher=lambda t: payload, root=root
        )
        assert error is None
        entry = plan_readings.latest_grok_reading(root)
        assert entry["vendor"] == "Grok" and entry["tier"] == "supergrok_lite"
        assert entry["limits"] == [{"limit": "7d", "used_pct": 2.0, "resets_at": END_EPOCH}]
        with open(plan_readings.api_path(root, "grok")) as fh:
            assert "tok" not in fh.read()  # numbers and a tier slug only
        assert not grok_usage.due(6.0, root=root)


def test_fetch_sends_the_bearer_token_only_to_grok_and_hides_bodies():
    seen = {}

    def opener(request, timeout):
        seen["url"], seen["auth"] = request.full_url, request.get_header("Authorization")
        raise urllib.error.HTTPError(request.full_url, 401, "secret body", {}, None)

    try:
        grok_usage.fetch("tok", opener=opener)
    except grok_usage.UsageError as exc:
        assert "401" in str(exc) and "secret" not in str(exc) and "tok" not in str(exc)
    assert seen == {"url": grok_usage.USAGE_URL, "auth": "Bearer tok"}
    assert seen["url"].startswith("https://cli-chat-proxy.grok.com/")


def test_log_reads_check_msg_and_reject_infinite_numbers():
    with tempfile.TemporaryDirectory() as root:
        fake = json.dumps(
            {
                "ts": "2026-11-27T00:00:00Z",
                "msg": "debug",
                "tag": "billing: fetched credits config",  # the marker, unescaped, elsewhere
                "ctx": {"config": dict(CONFIG, creditUsagePercent=99.0)},
            }
        )
        home = _grok_home(root, [_log_line("2026-11-26T17:14:46.123456789Z", CONFIG), fake])
        entry = grok_usage.latest_logged_reading(home)
        assert entry["limits"][0]["used_pct"] == 2.0  # the debug line is not a reading
        assert entry["observed_at"] > 0  # a nanosecond fraction still parses
    huge = dict(CONFIG, currentPeriod={"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": 1e309})
    assert grok_usage.billing_limits(huge) == {"7d": [2.0, None]}
    assert grok_usage.billing_limits(dict(CONFIG, creditUsagePercent=float("inf"))) == {}


def test_an_unreadable_log_is_retried_and_rotated_files_leave_the_cache():
    with tempfile.TemporaryDirectory() as root:
        home = _grok_home(root, [_log_line("2026-11-26T17:14:46Z", CONFIG)])
        path = os.path.join(home, "logs", "unified.jsonl")
        real_open = open

        def refuse(p, *a, **k):
            if p == path:
                raise PermissionError(p)
            return real_open(p, *a, **k)

        from unittest.mock import patch

        with patch("builtins.open", refuse):
            assert grok_usage.latest_logged_reading(home) is None
        assert grok_usage.latest_logged_reading(home) is not None  # not cached as empty
        os.rename(path, path + ".1")
        grok_usage.latest_logged_reading(home)
        assert path not in grok_usage._log_cache


def test_an_answer_without_a_config_is_an_error_and_the_token_follows_grok_dir():
    with tempfile.TemporaryDirectory() as root:
        error = grok_usage.refresh(5.0, token_reader=lambda: "t", fetcher=lambda t: {}, root=root)
        assert error and "unexpected shape" in error
        assert plan_readings.latest_grok_reading(root) is None
        issuer = grok_usage.ISSUER + "::client"
        profile = _grok_home(
            os.path.join(root, "b"),
            auth={issuer: {"key": "b-tok", "expires_at": "2999-01-01T00:00:00Z"}},
        )
        sent = []
        payload = {"config": CONFIG, "subscription_tier": "SuperGrok"}
        grok_usage.refresh(
            6.0, fetcher=lambda t: sent.append(t) or payload, root=root, grok_dir=profile
        )
        assert sent == ["b-tok"]


def test_a_live_reading_without_a_tier_borrows_it_from_grok_s_log():
    # The real endpoint answers {"config": {...}} with no tier (checked 2026-12-05).
    with tempfile.TemporaryDirectory() as root:
        home = _grok_home(os.path.join(root, "g"), [_log_line("2026-11-26T17:14:46Z", CONFIG)])
        payload = {"config": dict(CONFIG, creditUsagePercent=72.0)}
        error = grok_usage.refresh(
            7.0, token_reader=lambda: "t", fetcher=lambda t: payload, root=root, grok_dir=home
        )
        entry = plan_readings.latest_grok_reading(root)
        assert error is None and entry["tier"] == "supergrok_lite"
        assert entry["limits"][0]["used_pct"] == 72.0

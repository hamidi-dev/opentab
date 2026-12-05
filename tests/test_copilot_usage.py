import json
import os
import tempfile
import urllib.error
from datetime import datetime, timezone

from opentab.api import copilot_usage
from opentab.persistence import plan_readings
from opentab.tui.views import home as home_views

# The shape GitHub's copilot_internal/user returns for a plan on AI credits.
PAYLOAD = {
    "login": "someone",
    "copilot_plan": "individual",
    "access_type_sku": "monthly_subscriber_quota",
    "quota_reset_date": "2026-12-01",
    "quota_reset_date_utc": "2026-12-01T00:00:00.000Z",
    "quota_snapshots": {
        "chat": {"unlimited": True, "entitlement": 0, "remaining": 0},
        "premium_interactions": {
            "entitlement": 1500,
            "remaining": 1272,
            "quota_remaining": 1272.5,
            "percent_remaining": 84.8,
            "token_based_billing": True,
            "unlimited": False,
            "overage_permitted": True,
        },
    },
}
RESET = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()


def _login_dir(root, name="apps.json", key="github.com:Iv1.abc", token="gho_secret"):
    folder = os.path.join(root, "github-copilot")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "w") as fh:
        json.dump({key: {"user": "someone", "oauth_token": token}}, fh)
    return [folder]


def test_readings_turn_the_premium_quota_into_a_monthly_meter_with_its_credits():
    values, counts = copilot_usage.readings(PAYLOAD)
    assert values == {"month": [15.17, RESET]}
    assert counts == {"unit": "credits", "used": 227.5, "entitlement": 1500.0}
    requests = json.loads(json.dumps(PAYLOAD))
    requests["quota_snapshots"]["premium_interactions"]["token_based_billing"] = False
    assert copilot_usage.readings(requests)[1]["unit"] == "requests"
    unlimited = {"quota_snapshots": {"premium_interactions": {"unlimited": True}}}
    assert copilot_usage.readings(unlimited) == ({}, None)
    assert copilot_usage.readings({}) == ({}, None)
    pct_only = {"quota_snapshots": {"premium_interactions": {"percent_remaining": 40}}}
    assert copilot_usage.readings(pct_only) == ({"month": [60.0, None]}, None)


def test_logins_come_from_the_copilot_config_and_pick_the_host():
    with tempfile.TemporaryDirectory() as root:
        assert copilot_usage.copilot_login([os.path.join(root, "none")]) is None
        dirs = _login_dir(root)
        assert copilot_usage.copilot_login(dirs) == "copilot"
        assert copilot_usage.read_login(dirs) == ("github.com", "gho_secret")
    with tempfile.TemporaryDirectory() as root:
        dirs = _login_dir(root, "hosts.json", key="ghe.example.com", token="ghe_tok")
        host, _token = copilot_usage.read_login(dirs)
        assert copilot_usage.api_url(host) == (
            "https://ghe.example.com/api/v3/copilot_internal/user"
        )
    try:
        copilot_usage.read_login([])
    except copilot_usage.UsageError as exc:
        assert "no GitHub Copilot login" in str(exc)
    else:
        raise AssertionError("no login must raise")


def test_refresh_keeps_numbers_only_and_plans_show_credits_in_dollars():
    with tempfile.TemporaryDirectory() as root:
        error = copilot_usage.refresh(
            1000.0,
            login_reader=lambda: ("github.com", "gho_secret"),
            fetcher=lambda _l: PAYLOAD,
            root=root,
        )
        assert error is None
        for name in os.listdir(root):
            with open(os.path.join(root, name)) as fh:
                text = fh.read()
            assert "gho_secret" not in text and "someone" not in text
        entry = plan_readings.latest_copilot_reading(root)
        assert entry["vendor"] == "Copilot" and entry["tier"] == "individual"
        (month,) = entry["limits"]
        assert month["limit"] == "month" and month["used_pct"] == 15.17
        (gauge,) = home_views.plan_gauges({"plans": [entry]}, RESET - 12 * 86400)
        assert gauge.label == "Copilot Individual" and gauge.month == 15.17
        assert gauge.month_reset == "12d" and gauge.month_detail == "$2.27 of $15.00 AI credits"
        assert gauge.week is None and gauge.short is None


def test_unlimited_or_missing_quota_clears_an_old_meter_without_an_error():
    unlimited = {"quota_snapshots": {"premium_interactions": {"unlimited": True}}}
    for payload in (unlimited, {}):
        with tempfile.TemporaryDirectory() as root:
            plan_readings.append_reading({"month": [10, None]}, "individual", 1.0, root, "copilot")
            assert plan_readings.latest_copilot_reading(root) is not None
            error = copilot_usage.refresh(
                5.0,
                login_reader=lambda: ("github.com", "t"),
                fetcher=lambda _l, payload=payload: payload,
                root=root,
            )
            assert error is None
            assert plan_readings.last_attempt(root, "copilot") == (5.0, None)
            assert not copilot_usage.due(6.0, root=root)
            assert plan_readings.latest_copilot_reading(root) is None


def test_failed_fetch_never_echoes_response_body():
    seen = {}

    def opener(request, timeout):
        seen.update(request.header_items())
        seen["url"] = request.full_url
        raise urllib.error.HTTPError("u", 403, "body with secrets", {}, None)

    try:
        copilot_usage.fetch(("github.com", "tok"), opener=opener)
    except copilot_usage.UsageError as exc:
        assert str(exc) == "usage endpoint answered HTTP 403 (sign in to Copilot again)"
    assert seen["Authorization"] == "token tok" and seen["url"] == copilot_usage.USAGE_URL


def test_plans_draw_a_monthly_meter_and_warn_near_the_cap():
    now = RESET - 3 * 86400
    report = {
        "plans": [
            {
                "vendor": "Copilot",
                "tier": "individual",
                "observed_at": now - 60,
                "limits": [
                    {
                        "limit": "month",
                        "used_pct": 86.0,
                        "resets_at": RESET,
                        "counts": {"unit": "requests", "used": 258, "entitlement": 300},
                    }
                ],
            }
        ]
    }
    gauges = home_views.plan_gauges(report, now)
    from tests.test_tui_home import _cockpit

    layout = home_views.home_layout(_cockpit(plans=gauges), 140)
    text = "\n".join(layout.lines)
    assert "Copilot Individual · read 1m ago" in text
    assert "month" in text and "86%" in text and "258 of 300 premium requests" in text
    assert "5h" not in text.split("Copilot Individual")[1].split("┗")[0]  # no empty windows
    alerts = home_views.cockpit_alerts((), gauges, today=datetime.now().date())
    assert any("Copilot Individual month at 86%" in a.text for a in alerts)


def test_revoking_mid_read_sends_nothing_and_keeps_nothing():
    # Each window where consent can drop: during the login read, as that read fails,
    # and while the request is out. None may send or leave a file behind.
    for flip_at in ("login", "login-error", "login-crash", "fetch"):
        state = {"on": True}
        sent = []

        def login(flip_at=flip_at, state=state):
            if flip_at.startswith("login"):
                state["on"] = False
            if flip_at == "login-crash":
                raise KeyError("the login file changed shape")
            if flip_at == "login-error":
                raise copilot_usage.UsageError("login unreadable")
            return ("github.com", "tok")

        def fetcher(arg, flip_at=flip_at, state=state, sent=sent):
            sent.append(arg)
            if flip_at == "fetch":
                state["on"] = False
            return PAYLOAD

        with tempfile.TemporaryDirectory() as root:
            error = copilot_usage.refresh(
                1000.0,
                login_reader=login,
                fetcher=fetcher,
                root=root,
                allowed=lambda state=state: state["on"],
            )
            assert error is None, (flip_at, error)
            assert os.listdir(root) == [], (flip_at, os.listdir(root))
        assert sent == ([] if flip_at.startswith("login") else [("github.com", "tok")]), flip_at

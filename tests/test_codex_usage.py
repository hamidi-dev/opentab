import base64
import json
import os
import tempfile

from opentab.api import codex_usage
from opentab.persistence import plan_readings


def _jwt(claims):
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{part}.s"


PAYLOAD = {
    "plan_type": "plus",
    "rate_limit": {
        "primary_window": {
            "used_percent": 12,
            "limit_window_seconds": 18000,
            "reset_at": 1782000000,
        },
        "secondary_window": {
            "used_percent": 61,
            "limit_window_seconds": 604800,
            "reset_at": 1782500000,
        },
    },
    "credits": {"balance": "secret"},
}


def _auth(root, tokens, **extra):
    path = os.path.join(root, "auth.json")
    with open(path, "w") as fh:
        json.dump({"tokens": tokens, **extra}, fh)
    return path


def test_readings_keep_the_two_windows_by_length():
    assert codex_usage.readings(PAYLOAD) == {"5h": [12.0, 1782000000.0], "7d": [61.0, 1782500000.0]}
    swapped = {"rate_limit": {"primary_window": dict(PAYLOAD["rate_limit"]["secondary_window"])}}
    assert set(codex_usage.readings(swapped)) == {"7d"}
    assert codex_usage.readings({"rate_limit": None}) == {}


def test_plan_comes_from_the_id_token_and_api_keys_have_none():
    with tempfile.TemporaryDirectory() as root:
        id_token = _jwt({"https://api.openai.com/auth": {"chatgpt_plan_type": "Pro"}})
        path = _auth(root, {"access_token": "a", "id_token": id_token})
        assert codex_usage.chatgpt_plan(path) == "pro"
        path = _auth(root, {"access_token": "a"})
        assert codex_usage.chatgpt_plan(path) == "chatgpt"
        path = _auth(root, {"access_token": "a"}, auth_mode="apikey")
        assert codex_usage.chatgpt_plan(path) is None
        path = _auth(root, None, OPENAI_API_KEY="sk")
        assert codex_usage.chatgpt_plan(path) is None


def test_an_expired_login_is_reported_never_refreshed():
    with tempfile.TemporaryDirectory() as root:
        path = _auth(root, {"access_token": _jwt({"exp": 100}), "account_id": "acc"})
        try:
            codex_usage.read_login(now=200, path=path)
        except codex_usage.UsageError as exc:
            assert "expired" in str(exc)
        else:
            raise AssertionError("expected UsageError")
        token, account = codex_usage.read_login(now=50, path=path)
        assert account == "acc" and token.startswith("h.")


def test_refresh_keeps_numbers_and_home_reads_the_reading():
    with tempfile.TemporaryDirectory() as root:
        error = codex_usage.refresh(
            1000.0,
            login_reader=lambda: ("tok-secret", "acc"),
            fetcher=lambda _l: PAYLOAD,
            root=root,
        )
        assert error is None
        for name in os.listdir(root):
            with open(os.path.join(root, name)) as fh:
                text = fh.read()
                assert "tok-secret" not in text and "acc" not in text and "secret" not in text
        entry = plan_readings.latest_codex_reading(root)
        assert entry["vendor"] == "ChatGPT" and entry["tier"] == "plus"
        assert {x["limit"]: x["used_pct"] for x in entry["limits"]} == {"5h": 12.0, "7d": 61.0}
        assert plan_readings.last_attempt(root, "codex") == (1000.0, None)
        assert plan_readings.last_attempt(root, "claude") == (None, None)


def test_the_request_names_the_account_and_never_echoes_errors():
    seen = {}

    def opener(request, timeout):
        seen.update(request.header_items())
        import urllib.error

        raise urllib.error.HTTPError("u", 401, "body", {}, None)

    try:
        codex_usage.fetch(("t", "acc"), opener=opener)
    except codex_usage.UsageError as exc:
        assert str(exc) == "usage endpoint answered HTTP 401 (sign in to Codex again)"
    assert seen["Chatgpt-account-id"] == "acc" and seen["Authorization"] == "Bearer t"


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
                raise codex_usage.UsageError("login unreadable")
            return ("tok", None)

        def fetcher(arg, flip_at=flip_at, state=state, sent=sent):
            sent.append(arg)
            if flip_at == "fetch":
                state["on"] = False
            return PAYLOAD

        with tempfile.TemporaryDirectory() as root:
            error = codex_usage.refresh(
                1000.0,
                login_reader=login,
                fetcher=fetcher,
                root=root,
                allowed=lambda state=state: state["on"],
            )
            assert error is None, (flip_at, error)
            assert os.listdir(root) == [], (flip_at, os.listdir(root))
        assert sent == ([] if flip_at.startswith("login") else [("tok", None)]), flip_at


def test_the_auth_file_plan_is_read_only_while_still_allowed():
    from unittest.mock import patch

    payload = {k: v for k, v in PAYLOAD.items() if k != "plan_type"}  # tier from auth file
    fetched = []

    def fetcher(_login):
        fetched.append(True)  # off lands while the request is out
        return payload

    with tempfile.TemporaryDirectory() as root, patch.object(
        codex_usage, "chatgpt_plan", side_effect=AssertionError("auth file read after off")
    ):
        error = codex_usage.refresh(
            1000.0,
            login_reader=lambda: ("tok", None),
            fetcher=fetcher,
            root=root,
            allowed=lambda: not fetched,
        )
        assert error is None and os.listdir(root) == []


def test_a_window_of_another_length_is_skipped_not_called_five_hours():
    monthly = {"used_percent": 6, "limit_window_seconds": 2628000, "reset_at": 1790000000}
    five = {"used_percent": 30, "limit_window_seconds": 18000, "reset_at": 1780000000}
    only = codex_usage.readings({"rate_limit": {"primary_window": monthly}})
    assert only == {}
    both = codex_usage.readings(
        {"rate_limit": {"primary_window": monthly, "secondary_window": five}}
    )
    assert both == {"5h": [30.0, 1780000000.0]}  # the real 5h window is not crowded out
    bare = codex_usage.readings({"rate_limit": {"primary_window": {"used_percent": 1}}})
    assert bare == {"5h": [1.0, None]}  # no length given: the slot still names it

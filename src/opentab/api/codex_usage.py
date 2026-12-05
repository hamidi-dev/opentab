"""Opt-in ChatGPT limit readings from the endpoint Codex's own /status reads.

Codex logs its 5-hour and weekly meters into a rollout only when it runs a turn, so a
quiet day leaves them hours old. With the user's yes, OpenTab asks the endpoint
directly with Codex's ChatGPT login, the same way Claude's limits work
(api/claude_usage.py): the token is read from ``$CODEX_HOME/auth.json`` at call time,
sent to ``chatgpt.com`` and nowhere else, and never stored, logged, exported or
refreshed. Only the percentages, reset times and plan type are kept.

Codex can keep its login in the system keyring instead (``cli_auth_credentials_store``);
OpenTab does not read keyrings for Codex, so such a login reports "no login found".
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable

from opentab.api import _http
from opentab.persistence import plan_readings

USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
MIN_INTERVAL = 300
MANUAL_INTERVAL = 60
TIMEOUT = 10
PROVIDER = "codex"
# Codex labels its windows by length; anything else keeps its slot's position.
_BY_SECONDS = {5 * 3600: "5h", 7 * 86400: "7d"}


class UsageError(Exception):
    """A failure whose message is safe to show: never a token or a response body."""


def auth_path() -> str:
    home = os.environ.get("CODEX_HOME")
    base = home if home and os.path.isabs(home) else os.path.expanduser("~/.codex")
    return os.path.join(base, "auth.json")


def _read_auth(path: str | None = None) -> dict | None:
    try:
        with open(path or auth_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _claims(jwt: object) -> dict:
    # Read a JWT's payload for its type fields and expiry; nothing is verified or kept.
    if not isinstance(jwt, str) or jwt.count(".") != 2:
        return {}
    part = jwt.split(".")[1]
    try:
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def chatgpt_plan(path: str | None = None) -> str | None:
    """The ChatGPT plan type of Codex's login ("plus", "pro", …), or None.

    None also means an API-key login or no login, when OpenTab never offers the
    endpoint. A ChatGPT login whose plan type is unreadable reads "chatgpt".
    """
    data = _read_auth(path)
    tokens = data.get("tokens") if data else None
    if not isinstance(tokens, dict) or not tokens.get("access_token"):
        return None
    if str(data.get("auth_mode") or "").lower() in ("apikey", "api_key"):
        return None
    auth = _claims(tokens.get("id_token")).get("https://api.openai.com/auth")
    plan = auth.get("chatgpt_plan_type") if isinstance(auth, dict) else None
    return str(plan).lower() if isinstance(plan, str) and plan else "chatgpt"


def read_login(now: float | None = None, path: str | None = None) -> tuple[str, str | None]:
    """Codex's ChatGPT access token and account id, read-only."""
    data = _read_auth(path)
    if data is None:
        raise UsageError("no Codex login found; sign in with Codex first")
    tokens = data.get("tokens")
    token = tokens.get("access_token") if isinstance(tokens, dict) else None
    if not isinstance(token, str) or not token:
        raise UsageError("Codex's login has no ChatGPT token")
    expires = _claims(token).get("exp")
    now = time.time() if now is None else now
    if isinstance(expires, (int, float)) and expires <= now:
        raise UsageError("Codex's login has expired; use Codex once to renew it")
    account = tokens.get("account_id")
    return token, account if isinstance(account, str) and account else None


def fetch(login: tuple[str, str | None], opener: Callable = _http.urlopen) -> dict:
    token, account = login
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "opentab",
    }
    if account:
        headers["ChatGPT-Account-Id"] = account
    request = urllib.request.Request(USAGE_URL, headers=headers)
    try:
        with opener(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        hint = " (sign in to Codex again)" if exc.code in (401, 403) else ""
        raise UsageError(f"usage endpoint answered HTTP {exc.code}{hint}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UsageError(f"usage endpoint unreachable: {type(reason).__name__}") from None
    except ValueError:
        raise UsageError("usage endpoint returned something other than JSON") from None
    if not isinstance(payload, dict):
        raise UsageError("usage endpoint returned an unexpected shape")
    return payload


def readings(payload: dict) -> dict[str, list]:
    """``{"5h": [used_pct, resets_at], "7d": [...]}`` from ``rate_limit``'s two windows."""
    limit = payload.get("rate_limit")
    if not isinstance(limit, dict):
        return {}
    out = {}
    for slot, fallback in (("primary_window", "5h"), ("secondary_window", "7d")):
        window = limit.get(slot)
        if not isinstance(window, dict):
            continue
        pct = window.get("used_percent")
        if not isinstance(pct, (int, float)) or isinstance(pct, bool):
            continue
        seconds = window.get("limit_window_seconds")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            # A window of another length (a monthly team quota) is not a 5h or 7d
            # meter: skip it, as the rollout parser does, rather than mislabel it.
            name = _BY_SECONDS.get(seconds)
            if name is None:
                continue
        else:
            name = fallback  # no length given: the slot says which window it is
        reset = window.get("reset_at")
        reset = (
            float(reset)
            if isinstance(reset, (int, float)) and not isinstance(reset, bool)
            else None
        )
        out.setdefault(name, [float(pct), reset])
    return out


def due(now: float | None = None, *, manual: bool = False, root: str | None = None) -> bool:
    last, _error = plan_readings.last_attempt(root, PROVIDER)
    now = time.time() if now is None else now
    return last is None or now - last >= (MANUAL_INTERVAL if manual else MIN_INTERVAL)


def refresh(
    now: float | None = None,
    *,
    login_reader: Callable[[], tuple[str, str | None]] = read_login,
    fetcher: Callable[[tuple[str, str | None]], dict] = fetch,
    root: str | None = None,
    allowed: Callable[[], bool] = lambda: True,
) -> str | None:
    """Fetch and keep one reading; returns an error message, or None."""
    now = time.time() if now is None else now
    try:
        login = login_reader()
        if not allowed():
            # A Keychain or CLI read can block; demo or "off" meanwhile stops the call.
            return None
        payload = fetcher(login)
        values = readings(payload)
        if not values:
            raise UsageError("usage endpoint returned no 5-hour or weekly window")
    except UsageError as exc:
        if not allowed():  # demo or off since: an error is not ours to keep either
            return None
        plan_readings.mark_attempt(now, str(exc), root, PROVIDER)
        return str(exc)
    except Exception as exc:  # a thread must not die silently with the reason
        if not allowed():
            return None
        message = f"usage read failed: {type(exc).__name__}"
        plan_readings.mark_attempt(now, message, root, PROVIDER)
        return message
    if not allowed():  # turned off while the request was out: keep nothing
        return None
    plan = payload.get("plan_type")
    # chatgpt_plan() reads Codex's auth file, so it waits for the check above.
    tier = str(plan).lower() if isinstance(plan, str) and plan else chatgpt_plan()
    if not allowed():
        return None
    plan_readings.mark_attempt(now, None, root, PROVIDER)
    plan_readings.append_reading(values, tier, now, root, PROVIDER)
    return None

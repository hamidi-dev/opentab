"""Opt-in Claude limit readings from Anthropic's usage endpoint.

The one place OpenTab uses a credential. It stays off until the user says yes to the
plan-limits prompt on Home (or presses ``a`` there). Then OpenTab reads Claude Code's own login
token at call time, at most every five minutes on its own and on ``r``. It sends the token to
``api.anthropic.com`` and nowhere else, and keeps only the two percentages, their reset
times and the plan tier. The token is never stored, logged, cached, exported or put in
an error message, and an expired token is reported, never refreshed.

The endpoint is the one Claude Code's ``/usage`` screen reads. It is undocumented and
may change; every failure becomes a short message and leaves other data alone.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Callable

from opentab.api import _http
from opentab.persistence import plan_readings

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
BETA_HEADER = "oauth-2025-04-20"
KEYCHAIN_SERVICE = "Claude Code-credentials"
# Claude Code itself re-reads the endpoint at most every five minutes.
MIN_INTERVAL = 300
# A manual refresh may go sooner, but not on every key press.
MANUAL_INTERVAL = 60
TIMEOUT = 10
PROVIDER = "claude"
_LIMITS = {"five_hour": "5h", "seven_day": "7d"}


class UsageError(Exception):
    """A failure whose message is safe to show: never a token or a response body."""


def _claude_dir() -> str:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return config if config and os.path.isabs(config) else os.path.expanduser("~/.claude")


def credentials_path() -> str:
    return os.path.join(_claude_dir(), ".credentials.json")


def account_path() -> str:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config and os.path.isabs(config):
        return os.path.join(config, ".claude.json")
    return os.path.expanduser("~/.claude.json")


def claude_tier(path: str | None = None) -> str | None:
    """The subscription tier from ``~/.claude.json`` type fields, or None.

    None also means "not signed in with a Claude subscription", which is when Home
    never offers the endpoint at all.
    """
    try:
        with open(path or account_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    account = data.get("oauthAccount") if isinstance(data, dict) else None
    if not isinstance(account, dict):
        return None
    kind = str(account.get("organizationType") or "").strip().lower()
    if not kind.startswith("claude_"):
        return None
    if kind == "claude_max":
        detail = str(account.get("organizationRateLimitTier") or "").lower()
        for multiple in ("20x", "5x"):
            if multiple in detail:
                return f"claude_max_{multiple}"
    return kind


def _keychain() -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        done = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def read_token(now: float | None = None) -> str:
    """Claude Code's OAuth access token, from its credentials file or the macOS Keychain."""
    raw = None
    try:
        with open(credentials_path(), encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        raw = _keychain()
    if not raw:
        raise UsageError("no Claude Code login found; sign in with Claude Code first")
    try:
        oauth = json.loads(raw).get("claudeAiOauth")
    except (ValueError, AttributeError):
        oauth = None
    token = oauth.get("accessToken") if isinstance(oauth, dict) else None
    if not isinstance(token, str) or not token:
        raise UsageError("Claude Code's login has no subscription token")
    expires = oauth.get("expiresAt")
    now = time.time() if now is None else now
    if isinstance(expires, (int, float)) and expires / 1000 <= now:
        raise UsageError("Claude Code's login has expired; use Claude Code once to renew it")
    return token


def fetch(token: str, opener: Callable = _http.urlopen) -> dict:
    request = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": BETA_HEADER,
            "Accept": "application/json",
            "User-Agent": "opentab",
        },
    )
    try:
        with opener(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        hint = " (sign in to Claude Code again)" if exc.code in (401, 403) else ""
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
    """``{"5h": [used_pct, resets_at_epoch], "7d": [...]}`` from the endpoint's windows."""
    out = {}
    for key, limit in _LIMITS.items():
        window = payload.get(key)
        if not isinstance(window, dict):
            continue
        pct = window.get("utilization")
        if not isinstance(pct, (int, float)) or isinstance(pct, bool):
            continue
        out[limit] = [float(pct), _epoch(window.get("resets_at"))]
    return out


def _epoch(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def due(now: float | None = None, *, manual: bool = False, root: str | None = None) -> bool:
    """Whether a fetch may go now: five minutes after the last try, one when asked."""
    last, _error = plan_readings.last_attempt(root, PROVIDER)
    now = time.time() if now is None else now
    return last is None or now - last >= (MANUAL_INTERVAL if manual else MIN_INTERVAL)


def refresh(
    now: float | None = None,
    *,
    token_reader: Callable[[], str] = read_token,
    fetcher: Callable[[str], dict] = fetch,
    root: str | None = None,
    allowed: Callable[[], bool] = lambda: True,
) -> str | None:
    """Fetch and keep one reading; returns an error message, or None.

    The caller checks the opt-in and ``due``. Safe to run off the UI thread: it only
    touches OpenTab's own limits files.
    """
    now = time.time() if now is None else now
    try:
        token = token_reader()
        if not allowed():
            # A Keychain or CLI read can block; demo or "off" meanwhile stops the call.
            return None
        values = readings(fetcher(token))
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
    tier = claude_tier()  # reads Claude Code's login too, so only after the check
    if not allowed():
        return None
    plan_readings.mark_attempt(now, None, root, PROVIDER)
    plan_readings.append_reading(values, tier, now, root, PROVIDER)
    return None

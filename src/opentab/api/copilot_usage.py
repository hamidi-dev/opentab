"""Opt-in GitHub Copilot quota readings from the endpoint Copilot's own editors read.

Copilot records no usage locally. With the user's yes, OpenTab asks GitHub directly
with the OAuth token Copilot's editor plugins and CLI already keep in
``github-copilot/apps.json`` (or the older ``hosts.json``), the same way Claude's and
ChatGPT's limits work (api/claude_usage.py, api/codex_usage.py): the token is read at
call time, sent to that login's GitHub host and nowhere else, and never stored, logged,
exported or refreshed. Only the monthly percentage, its reset date, the plan name and
the credit (or premium-request) counts are kept.

Copilot meters its premium models monthly: plans on usage-based billing count AI
credits (100 credits = $1), older ones count premium requests. Chat and completions
are unlimited on paid plans and are not shown.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Callable

from opentab.api import _http
from opentab.persistence import plan_readings

USAGE_URL = "https://api.github.com/copilot_internal/user"
MIN_INTERVAL = 300
MANUAL_INTERVAL = 60
TIMEOUT = 10
PROVIDER = "copilot"
LOGIN_FILES = ("apps.json", "hosts.json")
DOTCOM = "github.com"
# copilot_plan -> the name PLANS shows; a free sku wins over the plan field.
PLAN_NAMES = {"individual": "Individual", "business": "Business", "enterprise": "Enterprise"}


class UsageError(Exception):
    """A failure whose message is safe to show: never a token or a response body."""


def config_dirs() -> list[str]:
    """Where Copilot's editors and CLI keep their GitHub login, most specific first."""
    dirs = []
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and os.path.isabs(xdg):
        dirs.append(os.path.join(xdg, "github-copilot"))
    dirs.append(os.path.expanduser("~/.config/github-copilot"))
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local:
        dirs.append(os.path.join(local, "github-copilot"))
    return list(dict.fromkeys(dirs))


def _logins(dirs: list[str] | None = None) -> list[tuple[str, str]]:
    """(host, token) pairs from the login files, read-only, in config_dirs order."""
    out = []
    for folder in dirs if dirs is not None else config_dirs():
        for name in LOGIN_FILES:
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            # Keys read "github.com" or "github.com:<app id>"; a GHE login names its host.
            for key, entry in data.items():
                token = entry.get("oauth_token") if isinstance(entry, dict) else None
                if isinstance(key, str) and isinstance(token, str) and token:
                    out.append((key.split(":", 1)[0].strip().lower() or DOTCOM, token))
    return out


def api_url(host: str) -> str:
    """The user endpoint for a login's host: api.github.com, or a GHE server's /api/v3."""
    if host == DOTCOM:
        return USAGE_URL
    return f"https://{host}/api/v3/copilot_internal/user"


def copilot_login(dirs: list[str] | None = None) -> str | None:
    """ "copilot" when a Copilot login exists, else None (OpenTab then never offers it).

    The plan name needs the endpoint, which only runs after the user's yes.
    """
    return "copilot" if _logins(dirs) else None


def read_login(dirs: list[str] | None = None) -> tuple[str, str]:
    """The first Copilot login's host and token, read-only."""
    logins = _logins(dirs)
    if not logins:
        raise UsageError("no GitHub Copilot login found; sign in from an editor or the CLI")
    dotcom = [login for login in logins if login[0] == DOTCOM]
    return (dotcom or logins)[0]


def fetch(login: tuple[str, str], opener: Callable = _http.urlopen) -> dict:
    host, token = login
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/json",
        "User-Agent": "opentab",
    }
    request = urllib.request.Request(api_url(host), headers=headers)
    try:
        with opener(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        hint = " (sign in to Copilot again)" if exc.code in (401, 403) else ""
        raise UsageError(f"usage endpoint answered HTTP {exc.code}{hint}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UsageError(f"usage endpoint unreachable: {type(reason).__name__}") from None
    except ValueError:
        raise UsageError("usage endpoint returned something other than JSON") from None
    if not isinstance(payload, dict):
        raise UsageError("usage endpoint returned an unexpected shape")
    return payload


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _reset_epoch(payload: dict) -> float | None:
    for key in ("quota_reset_date_utc", "quota_reset_date"):
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            continue
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.timestamp()
    return None


def readings(payload: dict) -> tuple[dict[str, list], dict | None]:
    """(``{"month": [used_pct, resets_at]}``, the counts behind it) from the premium quota.

    Empty when the quota is unlimited or missing: there is no meter to show.
    """
    snapshots = payload.get("quota_snapshots")
    premium = snapshots.get("premium_interactions") if isinstance(snapshots, dict) else None
    if not isinstance(premium, dict) or premium.get("unlimited") is True:
        return {}, None
    entitlement = _number(premium.get("entitlement"))
    # quota_remaining keeps the fraction `remaining` rounds away (1272.5 vs 1272).
    remaining = _number(premium.get("quota_remaining"))
    if remaining is None:
        remaining = _number(premium.get("remaining"))
    left = _number(premium.get("percent_remaining"))
    if entitlement and entitlement > 0 and remaining is not None:
        pct = max(0.0, (entitlement - remaining) / entitlement * 100)
    elif left is not None:
        pct = max(0.0, 100.0 - left)
    else:
        return {}, None
    counts = None
    if entitlement and entitlement > 0 and remaining is not None:
        counts = {
            "unit": "credits" if premium.get("token_based_billing") is True else "requests",
            "used": round(entitlement - remaining, 2),
            "entitlement": entitlement,
        }
    return {"month": [round(pct, 2), _reset_epoch(payload)]}, counts


def plan_name(payload: dict) -> str:
    sku = str(payload.get("access_type_sku") or "").lower()
    if "free" in sku:
        return "free"
    plan = payload.get("copilot_plan")
    return str(plan).lower() if isinstance(plan, str) and plan else "copilot"


def due(now: float | None = None, *, manual: bool = False, root: str | None = None) -> bool:
    last, _error = plan_readings.last_attempt(root, PROVIDER)
    now = time.time() if now is None else now
    return last is None or now - last >= (MANUAL_INTERVAL if manual else MIN_INTERVAL)


def refresh(
    now: float | None = None,
    *,
    login_reader: Callable[[], tuple[str, str]] = read_login,
    fetcher: Callable[[tuple[str, str]], dict] = fetch,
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
        values, counts = readings(payload)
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
    plan_readings.mark_attempt(now, None, root, PROVIDER)
    # Keep an empty reading too: a plan without a quota supersedes any old meter.
    plan_readings.append_reading(values, plan_name(payload), now, root, PROVIDER, counts)
    return None

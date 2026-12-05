"""Grok's subscription meter: from Grok's own log, and opt-in from its billing endpoint.

SuperGrok plans meter Grok Build in credits over a weekly period. Grok fetches that
config itself and logs it (``billing: fetched credits config`` in
``$GROK_HOME/logs/unified.jsonl``): the tier, the used percent and the period. Home reads
the newest such line with no network call, the way it reads ChatGPT's meters from
Codex's rollouts. Grok fetches it only now and then, so with the user's yes OpenTab also
asks the same endpoint directly, the way Claude's, ChatGPT's and Copilot's limits work
(api/claude_usage.py, api/codex_usage.py, api/copilot_usage.py): the OIDC access token
Grok keeps in ``auth.json`` is read at call time, sent to Grok's API host and nowhere
else, and never stored, logged, exported or refreshed. It lives six hours, so an expired
one is reported ("use Grok once to renew it"). Only the percent, the period's end and
the tier are kept.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable

from opentab.api import _http
from opentab.persistence import plan_readings
from opentab.presentation.formatting import iso_to_epoch

USAGE_URL = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"
MIN_INTERVAL = 300
MANUAL_INTERVAL = 60
TIMEOUT = 10
PROVIDER = "grok"
VENDOR = "Grok"
AUTH_FILE = "auth.json"
ISSUER = "https://auth.x.ai"  # auth.json keys read "<issuer>::<client id>"
LOG_MSG = "billing: fetched credits config"
LOG_MARK = f'"{LOG_MSG}"'  # a cheap substring test before parsing; msg is still checked
# currentPeriod.type -> the PLANS window; a period it does not name has no meter.
PERIODS = {"USAGE_PERIOD_TYPE_WEEKLY": "7d", "USAGE_PERIOD_TYPE_MONTHLY": "month"}

# path -> ((size, mtime_ns), newest reading in it); only files read successfully.
_log_cache: dict[str, tuple[tuple, dict | None]] = {}


class UsageError(Exception):
    """A failure whose message is safe to show: never a token or a response body."""


def grok_home(grok_dir: str | None = None) -> str:
    if grok_dir:
        return os.path.abspath(os.path.expanduser(grok_dir))
    from opentab.stores.grok import default_grok_dir  # the one $GROK_HOME resolver

    return default_grok_dir()


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _epoch(value: object) -> float | None:
    # The repo's one ISO parser: it takes any fraction length on every Python we support.
    if isinstance(value, str):
        return _finite(iso_to_epoch(value))
    return _finite(value)


def tier_key(name: object) -> str:
    """ "SuperGrok Lite" -> "supergrok_lite": a slug PLANS can name, nothing else kept."""
    if not isinstance(name, str):
        return ""
    return "_".join(re.findall(r"[a-z0-9]+", name.lower()))[:40]


def billing_limits(config: object) -> dict[str, list]:
    """``{"7d": [used_pct, resets_at]}`` from a credits config, or {} when it has none.

    The config is protobuf JSON: a zero percent is left out, so a config with a known
    period and no ``creditUsagePercent`` is 0% used.
    """
    if not isinstance(config, dict):
        return {}
    period = config.get("currentPeriod")
    if not isinstance(period, dict):
        return {}
    window = PERIODS.get(str(period.get("type") or ""))
    if window is None:
        return {}
    pct = _finite(config.get("creditUsagePercent", 0.0))
    if pct is None:
        return {}
    end = _epoch(period.get("end") or config.get("billingPeriodEnd"))
    return {window: [round(max(0.0, float(pct)), 2), end]}


def _response_parts(payload: dict) -> tuple[object, object]:
    # The endpoint answers {"config": {...}} (checked 2026-12-05: no tier in it); Grok's
    # log line adds the tier, as {"config": {...}, "subscriptionTier": ...}.
    tier = payload.get("subscription_tier", payload.get("subscriptionTier"))
    return payload.get("config"), tier


def _log_files(home: str) -> list[str]:
    folder = os.path.join(home, "logs")
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(
        os.path.join(folder, n)
        for n in names
        if n.startswith("unified") and ".jsonl" in n and not n.endswith((".gz", ".zst", ".lock"))
    )


class _Unreadable(Exception):
    """The file could not be read now: try it again next time, never cache it."""


def _newest_in(path: str) -> dict | None:
    newest: dict | None = None
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        raise _Unreadable from None
    with fh:
        for line in fh:
            if LOG_MARK not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict) or record.get("msg") != LOG_MSG:
                continue  # the marker inside another record's text is not a reading
            ctx = record.get("ctx")
            seen = _epoch(record.get("ts")) if isinstance(ctx, dict) else None
            if seen is None:
                continue
            config, tier = _response_parts(ctx)
            limits = billing_limits(config)
            if limits and (newest is None or seen > newest["observed_at"]):
                newest = {
                    "vendor": VENDOR,
                    "tier": tier_key(tier),
                    "limits": [
                        {"limit": name, "used_pct": value[0], "resets_at": value[1]}
                        for name, value in limits.items()
                    ],
                    "observed_at": seen,
                }
    return newest


def latest_logged_reading(grok_dir: str | None = None) -> dict | None:
    """The newest credits meter Grok logged, plans-shaped, or None. No network.

    Each log file is re-read only when its size or mtime changed.
    """
    best: dict | None = None
    home = grok_home(grok_dir)
    files = _log_files(home)
    # Rotated-away files leave the cache; another home's entries stay for its own reads.
    for gone in [p for p in _log_cache if os.path.dirname(os.path.dirname(p)) == home]:
        if gone not in files:
            del _log_cache[gone]
    for path in files:
        try:
            st = os.stat(path)
        except OSError:
            continue
        stamp = (st.st_size, st.st_mtime_ns)
        cached = _log_cache.get(path)
        if cached is None or cached[0] != stamp:
            try:
                cached = (stamp, _newest_in(path))
            except _Unreadable:
                continue
            _log_cache[path] = cached
        found = cached[1]
        if found is not None and (best is None or found["observed_at"] > best["observed_at"]):
            best = found
    return dict(best) if best else None


def _logins(grok_dir: str | None = None) -> list[tuple[float, str]]:
    """(expires_at, access token) for each xAI sign-in in auth.json, read-only."""
    try:
        with open(os.path.join(grok_home(grok_dir), AUTH_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    out = []
    for key, entry in data.items():
        if not isinstance(key, str) or not key.startswith(ISSUER + "::"):
            continue  # an API-key login has no subscription to meter
        if not isinstance(entry, dict):
            continue
        token = entry.get("key")
        if isinstance(token, str) and token:
            out.append((_epoch(entry.get("expires_at")) or 0.0, token))
    return out


def grok_login(grok_dir: str | None = None) -> str | None:
    """ "grok" when Grok has an xAI sign-in, else None (OpenTab then never offers it)."""
    return "grok" if _logins(grok_dir) else None


def read_token(now: float | None = None, grok_dir: str | None = None) -> str:
    """The freshest sign-in's access token; an expired one is reported, never refreshed."""
    logins = _logins(grok_dir)
    if not logins:
        raise UsageError("no Grok sign-in found; run grok login")
    expires, token = max(logins, key=lambda login: login[0])
    if expires and expires <= (time.time() if now is None else now):
        raise UsageError("Grok's login has expired; use Grok once to renew it")
    return token


def fetch(token: str, opener: Callable = _http.urlopen) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "opentab",
    }
    request = urllib.request.Request(USAGE_URL, headers=headers)
    try:
        with opener(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        hint = " (use Grok once to renew its login)" if exc.code in (401, 403) else ""
        raise UsageError(f"usage endpoint answered HTTP {exc.code}{hint}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UsageError(f"usage endpoint unreachable: {type(reason).__name__}") from None
    except ValueError:
        raise UsageError("usage endpoint returned something other than JSON") from None
    if not isinstance(payload, dict):
        raise UsageError("usage endpoint returned an unexpected shape")
    return payload


def readings(payload: dict) -> tuple[dict[str, list], str]:
    """(``{"7d": [used_pct, resets_at]}``, tier slug) from the endpoint's answer.

    An answer without a credits config is not a reading: the endpoint is undocumented,
    and a changed shape must fail loudly rather than store an empty "no meter".
    """
    config, tier = _response_parts(payload)
    if not isinstance(config, dict):
        raise UsageError("usage endpoint returned an unexpected shape")
    return billing_limits(config), tier_key(tier)


def due(now: float | None = None, *, manual: bool = False, root: str | None = None) -> bool:
    last, _error = plan_readings.last_attempt(root, PROVIDER)
    now = time.time() if now is None else now
    return last is None or now - last >= (MANUAL_INTERVAL if manual else MIN_INTERVAL)


def refresh(
    now: float | None = None,
    *,
    token_reader: Callable[[], str] | None = None,
    fetcher: Callable[[str], dict] = fetch,
    root: str | None = None,
    allowed: Callable[[], bool] = lambda: True,
    grok_dir: str | None = None,
) -> str | None:
    """Fetch and keep one reading; returns an error message, or None.

    ``grok_dir`` is the Grok home whose sign-in was offered and accepted (--grok-dir);
    the token comes from there and from nowhere else.
    """
    now = time.time() if now is None else now
    try:
        token = token_reader() if token_reader else read_token(now, grok_dir)
        if not allowed():
            return None
        values, tier = readings(fetcher(token))
        if not tier:  # the endpoint does not name the plan; Grok's own log does
            tier = (latest_logged_reading(grok_dir) or {}).get("tier", "")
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
    # Keep an empty reading too: a plan without a meter supersedes any old one.
    plan_readings.append_reading(values, tier, now, root, PROVIDER)
    return None

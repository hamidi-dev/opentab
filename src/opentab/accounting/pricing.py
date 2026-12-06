"""API list prices (the bundled models.dev catalog + the refreshed cache) and $ costing."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from opentab import __version__
from opentab.persistence import paths
from opentab.util import anchored_fuzzy_match

# Local providers have no per-token API bill; list-price mode must not invent one.
LOCAL_PROVIDERS = frozenset(
    {"ollama", "lmstudio", "lm-studio", "llamacpp", "llama.cpp", "llama-cpp", "mlx", "local"}
)

# Per-million-token list prices for API-equivalent estimates. The newest explicit
# models.dev refresh or bundled release snapshot wins, followed by family and generic
# fallbacks. Normal pricing remains offline and approximate.

# Specific substring families must precede generic ones.
MODEL_PRICE_FALLBACKS = (
    ("claude-3-opus", 15.0, 75.0, 1.5, 18.75),
    ("claude-3-5-haiku", 0.8, 4.0, 0.08, 1.0),
    ("fable", 10.0, 50.0, 1.0, 12.5),
    ("haiku", 1.0, 5.0, 0.1, 1.25),
    ("sonnet", 3.0, 15.0, 0.3, 3.75),
    ("opus", 5.0, 25.0, 0.5, 6.25),
    ("gpt-6-astra", 10.0, 50.0, 1.0, 12.5),
    ("gpt-6", 10.0, 50.0, 1.0, 12.5),
    ("gpt-5.6-luna", 0.2, 1.2, 0.02, 0.25),
    ("gpt-5.6-terra", 2.0, 12.0, 0.2, 2.5),
    ("gpt-5.6", 4.0, 20.0, 0.4, 5.0),
    ("gpt-5.5", 5.0, 30.0, 0.5, 0.0),
    ("gpt-5.4", 2.5, 15.0, 0.25, 0.0),
    ("gpt-5.3", 1.75, 14.0, 0.175, 0.0),
    ("gpt-5.2", 1.75, 14.0, 0.175, 0.0),
    ("gpt-5.1", 1.25, 10.0, 0.125, 0.0),
    ("gpt-5-nano", 0.05, 0.4, 0.005, 0.0),
    ("gpt-5-mini", 0.25, 2.0, 0.025, 0.0),
    ("gpt-5", 1.25, 10.0, 0.125, 0.0),
    ("o1-preview", 15.0, 60.0, 7.5, 0.0),
    ("o1-mini", 1.1, 4.4, 0.55, 0.0),
    ("gpt-4o-mini", 0.15, 0.6, 0.075, 0.0),
    ("gpt-4o", 2.5, 10.0, 1.25, 0.0),
    ("gpt-4.1-mini", 0.4, 1.6, 0.1, 0.0),
    ("gpt-4.1", 2.0, 8.0, 0.5, 0.0),
    ("gemini-3-pro", 2.0, 12.0, 0.2, 0.0),
    ("gemini-3-flash", 0.5, 3.0, 0.05, 0.0),
    ("gemini-2.5-flash-lite", 0.1, 0.4, 0.01, 0.0),
    ("gemini-2.5-flash", 0.3, 2.5, 0.03, 0.0),
    ("gemini", 1.25, 10.0, 0.125, 0.0),
)
FALLBACK_PRICE = (2.0, 8.0, 0.2, 0.0)

# Context limits fall back by specific-first family when the catalog lacks an id.
# Approximation affects only the Context percentage, never cost.
MODEL_CONTEXT_FALLBACKS = (
    ("gpt-4o-mini", 128_000),
    ("gpt-4o", 128_000),
    ("gpt-4.1", 1_047_576),
    ("gpt-5", 400_000),
    ("o1-", 200_000),
    ("o3-", 200_000),
    ("o4-", 200_000),
    ("gemini", 1_048_576),
    ("grok", 256_000),
    ("deepseek", 131_072),
    ("kimi", 262_144),
    ("qwen", 131_072),
    ("glm", 131_072),
    ("llama", 131_072),
    ("claude", 200_000),
)
DEFAULT_CONTEXT_WINDOW = 200_000


def is_local_provider(name: str) -> bool:
    return str(name).split("/", 1)[0].lower() in LOCAL_PROVIDERS


def is_copilot_model(name: str) -> bool:
    return str(name).split("/", 1)[0].lower() == "github-copilot"


def copilot_cache_write_model(name: str) -> bool:
    return is_copilot_model(name) and _openai_paid_cache_writes(name)


# Infer vendor from the bare model name, never a gateway route carrying many vendors.
_MODEL_FAMILIES = (
    ("anthropic", "Anthropic", ("claude",)),
    ("openai", "OpenAI", ("gpt", "chatgpt", "o1", "o3", "o4", "codex", "davinci", "dall-e")),
    ("google", "Google", ("gemini", "gemma", "palm")),
    ("meta", "Meta", ("llama",)),
    ("mistral", "Mistral", ("mistral", "mixtral", "codestral", "ministral", "magistral", "devstral", "pixtral")),
    ("deepseek", "DeepSeek", ("deepseek",)),
    ("qwen", "Qwen", ("qwen", "qwq")),
    ("moonshot", "Moonshot", ("kimi", "moonshot")),
    ("xai", "xAI", ("grok",)),
    ("zhipu", "Zhipu", ("glm",)),
    ("cohere", "Cohere", ("command",)),
    ("microsoft", "Microsoft", ("phi",)),
)  # fmt: skip
_FAMILY_LABELS = {fam: label for fam, label, _p in _MODEL_FAMILIES}

# Only unambiguous vendor-route aliases belong here. Subscription, regional, and access
# routes are not interchangeable; ambiguous families use the normal completeness rule.
_VENDOR_PROVIDER_IDS = {
    "qwen": ("alibaba",),
    "moonshot": ("moonshotai",),
}


def model_family(name: str) -> str:
    bare = str(name).rsplit("/", 1)[-1].lower()
    for fam, _label, prefixes in _MODEL_FAMILIES:
        if bare.startswith(prefixes):
            return fam
    return ""


def _openai_paid_cache_writes(name: str) -> bool:
    """Whether OpenAI charges cache creation separately for this model generation."""
    if model_family(name) != "openai":
        return False
    bare = str(name).rsplit("/", 1)[-1].lower()
    match = re.match(r"^gpt-(\d+)(?:[.-](\d{1,2})(?=[.-]|$))?", bare)
    if not match:
        return False
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    return major > 5 or (major == 5 and minor >= 6)


def _with_openai_cache_write(
    name: str, row: tuple[float, ...]
) -> tuple[float, float, float, float]:
    # GPT-5.6+ cache writes cost 1.25x input. Older catalogs and some resale cards
    # omit the fourth rate; never turn recorded writes into free tokens because of it.
    if row[0] > 0 and row[3] <= 0 and _openai_paid_cache_writes(name):
        return (row[0], row[1], row[2], row[0] * 1.25)
    return (row[0], row[1], row[2], row[3])


def is_vendor_route(provider_id: str, name: str) -> bool:
    """Identify an unambiguous vendor-owned route over gateway resale cards."""
    fam = model_family(name)
    if not fam:
        return False
    pid = str(provider_id).lower()
    return pid == fam or pid in _VENDOR_PROVIDER_IDS.get(fam, ())


def family_label(family: str) -> str:
    return _FAMILY_LABELS.get(family, "Other")


# Fold separator, date-pin, and reasoning-effort aliases of the same billed model.
_MODEL_DATE_SUFFIX = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$")
_MODEL_EFFORT_SUFFIX = re.compile(r"-(?:minimal|low|medium|high|xhigh)$")


def display_model(bare: str) -> str:
    return _MODEL_EFFORT_SUFFIX.sub("", _MODEL_DATE_SUFFIX.sub("", str(bare)))


def dots_to_dashes(text: str) -> str:
    return re.sub(r"(?<=\d)\.(?=\d)", "-", text)


def _gpt_version_to_dots(text: str) -> str:
    return re.sub(r"^(gpt-\d+)-(\d{1,2})(?=-|$)", r"\1.\2", text)


def canonical_model(name: str) -> str:
    return dots_to_dashes(display_model(str(name).rsplit("/", 1)[-1].lower()))


def model_matches(query: str, bare: str, routes: Iterable[str] = (), family: str = "") -> bool:
    """Match model ids with anchored fuzzy search and route/vendor fields by substring.

    Fields stay separate to prevent route characters from satisfying a model query.
    Callers preserve their ranking rather than sorting by match quality.
    """
    if not query:
        return True
    q = dots_to_dashes(query.lower())
    if anchored_fuzzy_match(q, dots_to_dashes(str(bare).lower())):
        return True
    fields = [str(r).lower() for r in routes]
    if family:
        fields.append(str(family).lower())
    return any(q in f for f in fields)


def effective_price(
    price: tuple[float, float, float, float], mix: tuple[float, float, float, float]
) -> tuple[float, bool]:
    # Missing cache-read rates fall back to input rather than pretending reads are free.
    ir, orr, crr, cwr = price
    approx = crr <= 0 < ir
    cr = ir if approx else crr
    return mix[0] * ir + mix[1] * orr + mix[2] * cr + mix[3] * cwr, approx


# Both layers share one on-disk schema, {"source", "fetched_at", "providers":
# {pid: {"name", "models": {mid: {"cost": [in, out, cr, cw], "status"?, "limit"?,
# "tiers"?, **CARD_INFO_KEYS?}}}}}. Only explicit refreshes write the cache; normal
# runs stay offline.
MODELS_DEV_URL = "https://models.dev/api.json"
_MODEL_STATUSES = ("alpha", "beta", "deprecated")
# Card facts kept beside the rates. "reasoning" is a rate, present only where it differs
# from output; "type" only for non-chat models; "open" only when the weights are open.
CARD_INFO_KEYS = ("reasoning", "released", "knowledge", "max_output", "open", "type")
# Parsed layer: prices, context limits, provider tree, metadata, vendor-route flags.
_BUNDLED: tuple[dict, dict, dict, dict | None] | None = None
_PRICE_CACHE: tuple[dict, dict, dict, dict | None] | None = None


def price_cache_path() -> str:
    return os.path.join(paths.cache_dir(), "prices.json")


def _catalog_entry(cost: dict, m: dict) -> dict | None:
    # One models.dev cost card -> one snapshot row. Status and context window come off the
    # model, which a mode shares with its base. No input/output rate means no row at all.
    inp, out = cost.get("input"), cost.get("output")
    if not isinstance(inp, (int, float)) or not isinstance(out, (int, float)):
        return None
    cr, cw = cost.get("cache_read"), cost.get("cache_write")
    entry: dict = {
        "cost": [
            float(inp),
            float(out),
            float(cr) if isinstance(cr, (int, float)) else 0.0,
            float(cw) if isinstance(cw, (int, float)) else 0.0,
        ]
    }
    tiers = _context_tiers(cost)
    if tiers:
        entry["tiers"] = tiers
    if m.get("status") in _MODEL_STATUSES:
        entry["status"] = m["status"]
    limit = m.get("limit")
    ctx = limit.get("context") if isinstance(limit, dict) else None
    if isinstance(ctx, (int, float)) and ctx > 0:
        entry["limit"] = int(ctx)
    out_limit = limit.get("output") if isinstance(limit, dict) else None
    entry.update(
        _card_info(
            {
                "reasoning": _reasoning_rate(cost),
                "released": m.get("release_date"),
                "knowledge": m.get("knowledge"),
                "max_output": out_limit,
                "open": m.get("open_weights"),
                "type": m.get("type"),
            }
        )
    )
    return entry


def _rate(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _reasoning_rate(cost: dict) -> float | None:
    """A published reasoning rate, kept only where it actually differs from output."""
    rate, out = _rate(cost.get("reasoning")), _rate(cost.get("output"))
    return rate if rate is not None and rate != out else None


_ISO_DATE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")


def _card_info(raw: dict) -> dict:
    """Validate card facts from either a models.dev model or a snapshot row."""
    info: dict = {}
    rate = _rate(raw.get("reasoning"))
    if rate is not None:
        info["reasoning"] = rate
    for key in ("released", "knowledge"):
        value = raw.get(key)
        if isinstance(value, str) and _ISO_DATE.match(value):
            info[key] = value
    out = raw.get("max_output")
    if (
        isinstance(out, (int, float))
        and not isinstance(out, bool)
        and math.isfinite(out)
        and out > 0
    ):
        info["max_output"] = int(out)
    if raw.get("open") is True:
        info["open"] = True
    kind = raw.get("type")
    if isinstance(kind, str) and kind and kind != "chat":
        info["type"] = kind
    return info


def _context_tiers(cost: dict) -> list[dict]:
    """Normalize context thresholds, preferring explicit tiers over the legacy field."""
    tiers = {}
    raw = cost.get("tiers")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            tier = item.get("tier")
            if not isinstance(tier, dict) or tier.get("type") != "context":
                continue
            size = tier.get("size")
            if (
                isinstance(size, bool)
                or not isinstance(size, (int, float))
                or not math.isfinite(size)
                or size <= 0
                or int(size) != size
            ):
                continue
            values = item.get("cost")
            if values is None:
                values = [
                    item.get(k, cost.get(k, 0))
                    for k in ("input", "output", "cache_read", "cache_write")
                ]
            if not isinstance(values, (list, tuple)) or len(values) != 4:
                continue
            if any(
                isinstance(v, bool)
                or not isinstance(v, (int, float))
                or not math.isfinite(v)
                or v < 0
                for v in values
            ):
                continue
            # A tier without its own reasoning rate bills reasoning at the tier's output.
            reasoning = _rate(item.get("reasoning"))
            row = {"cost": [float(v) for v in values]}
            if reasoning is not None and reasoning != row["cost"][1]:
                row["reasoning"] = reasoning
            tiers.setdefault(int(size), row)
    # Legacy metadata has a literal 200k boundary. Never insert that boundary when
    # an explicit table supplies a different one (e.g. OpenAI's 272k threshold).
    legacy = cost.get("context_over_200k")
    if not tiers and isinstance(legacy, dict):
        tiers = {
            t["tier"]["size"]: {k: v for k, v in t.items() if k != "tier"}
            for t in _context_tiers(
                {
                    **cost,
                    "tiers": [{**legacy, "tier": {"type": "context", "size": 200_000}}],
                    "context_over_200k": None,
                }
            )
        }
    return [
        {"tier": {"type": "context", "size": size}, **row} for size, row in sorted(tiers.items())
    ]


def _mode_rows(mid: str, m: dict, models: dict):
    """Priority processing is a MODE on the base model in models.dev, a model of its own in
    every harness that logs it. OpenAI files "GPT-5.6 Sol Fast" as
    experimental.modes.fast -- a `service_tier: priority` request flag plus its own, 2x
    rate card -- while OpenCode writes modelID "gpt-5.6-sol-fast". With no row of that
    name the id fell through to whichever gateway happened to list the spelling (vercel,
    at OpenAI's *base* rate), so every fast turn priced at half. Emit the priced modes as
    real ids on the provider that owns them, so the vendor route wins the bare-id rank.
    """
    modes = (m.get("experimental") or {}).get("modes") if isinstance(m, dict) else None
    if not isinstance(modes, dict):
        return
    for name in sorted(modes, key=str):
        mode = modes[name]
        cost = mode.get("cost") if isinstance(mode, dict) else None
        # A mode that only flips a request flag (openai's "pro") bills at the base rate and
        # needs no row; a spelling the provider already sells keeps its own card.
        if not isinstance(cost, dict) or f"{mid}-{name}" in models:
            continue
        entry = _catalog_entry(cost, m)
        if entry is not None:
            yield f"{mid}-{name}", entry


def prune_models_dev(data: dict) -> dict:
    # Keep numerically priced models, lifecycle status, and context limits. Sorted keys
    # keep generated release snapshots stable.
    providers: dict[str, dict] = {}
    if not isinstance(data, dict):
        return providers
    for pid in sorted(data, key=str):
        p = data[pid]
        models = p.get("models") if isinstance(p, dict) else None
        if not isinstance(models, dict):
            continue
        kept: dict[str, dict] = {}
        for mid in sorted(models, key=str):
            m = models[mid]
            if not isinstance(m, dict):
                continue
            # Modes are emitted even when the base card is unpriced: a gateway can quote a
            # fast rate for a model it lists no base rate for.
            for smid, sentry in _mode_rows(str(mid), m, models):
                kept[smid] = sentry
            cost = m.get("cost")
            if not isinstance(cost, dict):
                continue
            entry = _catalog_entry(cost, m)
            if entry is None:
                continue
            kept[str(mid)] = entry
        if kept:
            name = p.get("name")
            providers[str(pid)] = {
                "name": name if isinstance(name, str) and name else str(pid),
                "models": kept,
            }
    return providers


class _Prices(dict):
    """Resolved rate cards, their tiers and card facts, indexed together once per layer."""

    def __init__(self):
        super().__init__()
        self.tiers = {}
        self.info = {}


def _parse_catalog(data) -> tuple[dict, dict, dict, dict | None, dict]:
    # Accept provider-keyed and legacy flat layers. Bare-id collisions prefer a priced
    # vendor-owned route, then the most complete resale card; retain which route won.
    prices = _Prices()
    limits: dict[str, int] = {}
    rank: dict[str, tuple] = {}
    # bare -> {(score, row): [routes, first entry, its info]}: how many routes sell it.
    seen: dict[str, dict[tuple, list]] = {}
    providers: dict = {}
    if not isinstance(data, dict):
        return {}, {}, {}, None, {}
    tree = data.get("providers")
    if isinstance(tree, dict):
        for pid, p in tree.items():
            models = p.get("models") if isinstance(p, dict) else None
            if not isinstance(models, dict):
                continue
            kept: dict[str, dict] = {}
            for mid, m in models.items():
                cost = m.get("cost") if isinstance(m, dict) else None
                if not (isinstance(cost, (list, tuple)) and len(cost) == 4):
                    continue
                try:
                    row = tuple(float(x) for x in cost)
                except (TypeError, ValueError):
                    continue
                entry: dict = {"cost": row}
                tiers = _context_tiers(m)
                if tiers:
                    entry["tiers"] = tiers
                if m.get("status") in _MODEL_STATUSES:
                    entry["status"] = m["status"]
                limit = m.get("limit")
                if isinstance(limit, (int, float)) and limit > 0:
                    entry["limit"] = int(limit)
                info = _card_info(m)
                entry.update(info)
                kept[str(mid)] = entry
                bare = str(mid).rsplit("/", 1)[-1].lower()
                # Subscription-only zero cards must not shadow published metered rates.
                priced = sum(1 for v in row if v > 0)
                score = (is_vendor_route(pid, bare) and priced > 0, priced)
                tally = seen.setdefault(bare, {}).setdefault((score, row), [0, entry, info])
                tally[0] += 1
                if bare not in rank or score > rank[bare]:
                    prices[bare], rank[bare] = row, score
                    prices.tiers[bare] = entry.get("tiers", [])
                    prices.info[bare] = info
                    if "limit" in entry:
                        limits[bare] = entry["limit"]
                    else:
                        limits.pop(bare, None)
            if kept:
                name = p.get("name") if isinstance(p, dict) else None
                providers[str(pid)] = {
                    "name": name if isinstance(name, str) and name else str(pid),
                    "models": kept,
                }
        # Without the vendor's own card, resale routes tie on completeness and file
        # order picked the first one, often a marked-up gateway (Sonnet 4.5 once came
        # out 10% dear from one of nine resellers). The rate most routes sell wins.
        for bare, cards in seen.items():
            best = rank[bare]
            if best[0]:
                continue
            _routes, entry, info = max(
                (tally for (score, _row), tally in cards.items() if score == best),
                key=lambda tally: tally[0],
            )
            if entry["cost"] != prices[bare]:
                prices[bare] = entry["cost"]
                prices.tiers[bare] = entry.get("tiers", [])
                prices.info[bare] = info
                if "limit" in entry:
                    limits[bare] = entry["limit"]
                else:
                    limits.pop(bare, None)
    else:
        models = data.get("models")
        if isinstance(models, dict):
            for mid, row in models.items():
                if isinstance(row, (list, tuple)) and len(row) == 4:
                    try:
                        prices[str(mid).lower()] = tuple(float(x) for x in row)
                    except (TypeError, ValueError):
                        continue
    meta = (
        {"fetched_at": data.get("fetched_at"), "source": data.get("source"), "count": len(prices)}
        if prices
        else None
    )
    return prices, limits, providers, meta, {bare: r[0] for bare, r in rank.items()}


_PARSER_DIGEST: str | None = None
_PARSE_CACHE_WRITES = True


def _parser_digest() -> str:
    """SHA-1 of this module's source, part of every parsed catalog's identity, or "".

    Read through the module's loader so zipped installs identify their parser too;
    "" (unidentifiable) disables the parsed-catalog cache rather than sharing one.
    """
    global _PARSER_DIGEST
    if _PARSER_DIGEST is None:
        try:
            source = __loader__.get_data(__file__)  # noqa: F821 -- set by the import system
        except Exception:  # noqa: BLE001 -- any loader without get_data: no identity, no cache
            source = None
        _PARSER_DIGEST = hashlib.sha1(source).hexdigest() if source else ""
    return _PARSER_DIGEST


def _layer_shaped(layer) -> bool:
    # A decodable payload can still be the wrong structure; never adopt one.
    return (
        isinstance(layer, tuple)
        and len(layer) == 7
        and all(isinstance(layer[i], dict) for i in (0, 1, 2, 3, 4, 6))
        and (layer[5] is None or isinstance(layer[5], dict))
    )


def _decode_catalog(raw: bytes):
    # Strict UTF-8 text, as the old text-mode reads were: json.loads(bytes) would also
    # accept a BOM or UTF-16, turning a catalog that used to be rejected into rates.
    return json.loads(raw.decode("utf-8"))


@contextmanager
def read_only_catalogs() -> Iterator[None]:
    """Serve parsed catalogs from the marshal cache without adding to it."""
    global _PARSE_CACHE_WRITES
    saved, _PARSE_CACHE_WRITES = _PARSE_CACHE_WRITES, False
    try:
        yield
    finally:
        _PARSE_CACHE_WRITES = saved


def _parse_catalog_bytes(raw: bytes, kind: str) -> tuple:
    """_parse_catalog(json.loads(raw)) through a marshal cache.

    Parsing costs ~20 ms per catalog on every status poll. The parsed copy is keyed on
    the SHA-1 of the source bytes, the parser's source, the release and the Python
    version (marshal's format is version-specific), and carries a digest of its own
    payload, so neither an edit that keeps size and mtime nor a corrupted file is ever
    served. marshal holds only plain values; it executes nothing.
    """
    import marshal

    if not _parser_digest():
        return _parse_catalog(_decode_catalog(raw))
    key = json.dumps(
        [
            kind,
            __version__,
            list(sys.version_info[:2]),
            _parser_digest(),
            hashlib.sha1(raw).hexdigest(),
        ]
    )
    name = f"{kind}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]}.marshal"
    folder = os.path.join(paths.cache_dir(), "catalog")
    cached = os.path.join(folder, name)
    try:
        with open(cached, "rb") as fh:
            blob = fh.read()
        # loads(read()): marshal.load on a file object was ~10x slower here.
        layer = marshal.loads(blob[20:]) if hashlib.sha1(blob[20:]).digest() == blob[:20] else None
        if _layer_shaped(layer):
            out = _Prices()
            out.update(layer[0])
            out.tiers, out.info = layer[1], layer[2]
            return (out, *layer[3:])
    except (OSError, EOFError, ValueError, TypeError):
        pass
    parsed = _parse_catalog(_decode_catalog(raw))
    if not _PARSE_CACHE_WRITES:
        return parsed
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        payload = marshal.dumps(
            (
                dict(parsed[0]),
                getattr(parsed[0], "tiers", {}),
                getattr(parsed[0], "info", {}),
                *parsed[1:],
            )
        )
        fd, tmp = tempfile.mkstemp(prefix="catalog.", dir=folder)
        with os.fdopen(fd, "wb") as fh:
            fh.write(hashlib.sha1(payload).digest() + payload)
        os.replace(tmp, cached)
        tmp = None
        for other in os.listdir(folder):
            # Superseded parses (an old source or release) are dead weight.
            if other.startswith(kind + "-") and other != name:
                os.unlink(os.path.join(folder, other))
    except (OSError, ValueError):
        pass
    finally:
        # A failed write or replace must not strand a partial catalog copy.
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return parsed


def _load_bundled() -> tuple[dict, dict, dict, dict | None, dict]:
    # importlib.resources supports zipped installs; bad data degrades to fallbacks.
    global _BUNDLED
    if _BUNDLED is None:
        try:
            from importlib.resources import files

            raw = files("opentab").joinpath("data").joinpath("models.json").read_bytes()
            _BUNDLED = _parse_catalog_bytes(raw, "bundled")
        except Exception:  # noqa: BLE001 -- packaging-dependent (zip/dir/missing), all non-fatal
            _BUNDLED = ({}, {}, {}, None, {})
    return _BUNDLED


def _load_price_cache() -> tuple[dict, dict, dict, dict | None, dict]:
    global _PRICE_CACHE
    if _PRICE_CACHE is None:
        try:
            with open(price_cache_path(), "rb") as fh:
                _PRICE_CACHE = _parse_catalog_bytes(fh.read(), "fetched")
        except (OSError, ValueError):
            _PRICE_CACHE = ({}, {}, {}, None, {})
    return _PRICE_CACHE


def _layers() -> list[tuple[dict, dict, dict, dict | None, dict]]:
    # Newest fetch wins; ISO-8601 UTC timestamps compare lexically and ties keep cache first.
    layers = [layer for layer in (_load_price_cache(), _load_bundled()) if layer[3]]
    layers.sort(key=lambda layer: str(layer[3].get("fetched_at") or ""), reverse=True)
    return layers


def price_cache_meta() -> dict | None:
    return _load_price_cache()[3]


def price_source_meta() -> dict | None:
    layers = _layers()
    if not layers:
        return None
    kind = "cache" if layers[0] is _load_price_cache() else "bundled"
    return dict(layers[0][3] or {}, kind=kind)


def catalog_models() -> list[tuple[str, str, tuple[float, float, float, float], str]]:
    # A legacy flat cache can win lookups but cannot replace the provider-tree view.
    for _prices, _limits, tree, _meta, _vendor in _layers():
        if tree:
            return [
                (pid, mid, _with_openai_cache_write(mid, tuple(m["cost"])), m.get("status", ""))
                for pid, p in tree.items()
                for mid, m in p["models"].items()
            ]
    return []


# (provider tree, {(pid, mid): public card}): keyed on the tree object itself, so a
# refreshed or swapped layer can never serve another catalog's cards.
_CARD_INDEX: tuple | None = None


def catalog_card(provider: str, model: str) -> dict:
    """Tiers and card facts of one provider route, from the layer catalog_models() lists.

    The returned dict is shared between callers; treat it as read-only.
    """
    global _CARD_INDEX
    for _prices, _limits, tree, _meta, _vendor in _layers():
        if tree:
            if _CARD_INDEX is None or _CARD_INDEX[0] is not tree:
                _CARD_INDEX = (tree, {})
            index = _CARD_INDEX[1]
            key = (provider, model)
            if key not in index:
                card = tree.get(provider, {}).get("models", {}).get(model)
                index[key] = _public_card(model, card) if card else {}
            return index[key]
    return {}


def _public_card(mid: str, card: dict) -> dict:
    out = {k: card[k] for k in CARD_INFO_KEYS if k in card}
    tiers = [
        (t["tier"]["size"], _with_openai_cache_write(mid, tuple(t["cost"])), t.get("reasoning"))
        for t in card.get("tiers", [])
    ]
    if tiers:
        out["tiers"] = tiers
    if card.get("limit"):
        out["context"] = card["limit"]
    return out


def invalidate_price_cache() -> None:
    global _PRICE_CACHE, _BUNDLED, _CARD_INDEX
    _PRICE_CACHE = _BUNDLED = _CARD_INDEX = None
    model_tiers.cache_clear()


def refresh_model_prices(
    url: str = MODELS_DEV_URL, dest: str | None = None, *, invalidate: bool = True
) -> tuple[int, str]:
    # The only runtime network path, reached only through an explicit refresh.
    from urllib.request import Request, urlopen

    req = Request(url, headers={"User-Agent": f"opentab/{__version__}"})
    with urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    if not isinstance(data, dict):
        raise ValueError("unexpected models.dev response")
    providers = prune_models_dev(data)
    count = sum(len(p["models"]) for p in providers.values())
    if not count:
        raise ValueError("no priced models found in the models.dev response")
    path = dest or price_cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "source": url,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "providers": providers,
    }
    fd, tmp = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    # A background fetch publishes to disk only; its UI owner adopts rates on the
    # main thread, keeping in-memory pricing caches out of the worker's lifecycle.
    if invalidate:
        invalidate_price_cache()
    return count, path


# Grok Build logs the wire id of the model it routes to: "grok-4.7-build" bills exactly
# like the "grok-4.7" card (reproduced from Grok's own per-turn price), and its picker
# calls "grok-4.7-build-fast" "2x the price". Never fold onto "grok-build-*": that is a
# different, cheaper model.
_GROK_BUILD_SUFFIX = re.compile(r"-build(-fast)?$")
GROK_FAST_MULTIPLIER = 2.0


def _grok_build_alias(name: str) -> tuple[str, float]:
    """(name to price, rate multiplier) for a Grok Build wire id; (name, 1.0) otherwise."""
    if model_family(name) != "xai" or has_catalog_row(name):
        return name, 1.0
    match = _GROK_BUILD_SUFFIX.search(str(name))
    if not match:
        return name, 1.0
    base = str(name)[: match.start()]
    if not match.group(1):
        return (base, 1.0) if has_catalog_row(base) else (name, 1.0)
    if has_catalog_row(base + "-fast"):
        return base + "-fast", 1.0
    return (base, GROK_FAST_MULTIPLIER) if has_catalog_row(base) else (name, 1.0)


def _scaled(row: tuple, factor: float) -> tuple:
    return row if factor == 1.0 else tuple(v * factor for v in row)


def _mode_price_name(name: str) -> str:
    """Retain mode identity in usage even while its rate card is unavailable."""
    name = _grok_build_alias(name)[0]
    if (
        not str(name).endswith("-fast")
        or model_family(name) != "anthropic"
        or has_catalog_row(name)
    ):
        return name
    # A date pin precedes the mode suffix; its unpinned fast card beats base rates.
    unpinned = _MODEL_DATE_SUFFIX.sub("", str(name)[:-5]) + "-fast"
    if unpinned != name and has_catalog_row(unpinned):
        return unpinned
    return name[:-5]


def model_price(
    name: str, context_tokens: float | None = None
) -> tuple[float, float, float, float]:
    factor = _grok_build_alias(name)[1]
    tiers = model_tiers(name)
    name = _mode_price_name(name)
    if context_tokens is not None:
        for size, price in reversed(tiers):
            if context_tokens > size:
                return price
    return _scaled(_base_model_price(name), factor)


def _copilot_card(name: str):
    """Resolve the actual route, including aliases, without a vendor-card substitution."""
    if not is_copilot_model(name):
        return None
    mid = str(name).split("/", 1)[-1].lower()
    for _prices, _limits, tree, meta, _vendor in _layers():
        models = tree.get("github-copilot", {}).get("models", {})
        row = models.get(mid)
        if row is None:
            canonical = canonical_model(mid)
            row = next((v for k, v in models.items() if canonical_model(k) == canonical), None)
        if row is not None and all(math.isfinite(v) and v >= 0 for v in row["cost"]):
            return row, meta
    return None


def copilot_price_estimated(name: str) -> bool:
    if not is_copilot_model(name):
        return False
    card = _copilot_card(name)
    return (
        card is None
        or not any(card[0]["cost"][:2])
        or (
            copilot_cache_write_model(name)
            and any(
                rates[3] <= 0
                for rates in [card[0]["cost"], *(t["cost"] for t in card[0].get("tiers", []))]
            )
        )
    )


def model_price_source(name: str) -> dict | None:
    card = _copilot_card(name)
    return dict(card[1] or {}) if card is not None else price_source_meta()


def _vendor_spelling(mid: str, vendor: dict) -> str:
    """Copilot spells Claude versions with dots (claude-sonnet-5.5); Anthropic's own card
    uses dashes. Without this the dotted id resolves to a reseller's card instead."""
    if model_family(mid) == "openai":
        return mid  # OpenAI's own ids are dotted; _gpt_version_to_dots already applied
    dashed = dots_to_dashes(mid)
    return dashed if dashed != mid and vendor.get(dashed) and not vendor.get(mid) else mid


def _selected_card(name: str) -> tuple:
    """(spelling, raw tiers, card facts) of the card model_price() resolves.

    Mirrors _base_model_price's alias and route rules; () tiers and {} facts mean the
    model fell through to a family or generic guess.
    """
    if is_local_provider(name):
        return name, (), {}
    card = _copilot_card(name)
    if card is not None:
        row = card[0]
        return name, tuple(row.get("tiers", [])), {k: row[k] for k in CARD_INFO_KEYS if k in row}
    spelled = _gpt_version_to_dots(str(name).rsplit("/", 1)[-1].lower())
    for prices, _limits, _tree, _meta, vendor in _layers():
        mid = _vendor_spelling(spelled, vendor)
        plain = display_model(mid)
        selected = mid
        row = prices.get(mid)
        if row is None:
            selected, row = plain, prices.get(plain)
        elif plain != mid and not vendor.get(mid) and model_family(mid):
            alt = prices.get(plain)
            if alt is not None and (
                vendor.get(plain) or sum(v > 0 for v in alt) > sum(v > 0 for v in row)
            ):
                selected, row = plain, alt
        if row is None:
            continue
        return (
            mid,
            tuple(getattr(prices, "tiers", {}).get(selected, [])),
            dict(getattr(prices, "info", {}).get(selected, {})),
        )
    return spelled, (), {}


@lru_cache(maxsize=8192)
def model_tiers(name: str) -> tuple:
    """Return the selected rate card's context tiers, with the same alias/route rules."""
    factor = _grok_build_alias(name)[1]
    mid, tiers, _info = _selected_card(_mode_price_name(name))
    return tuple(
        (t["tier"]["size"], _scaled(_with_openai_cache_write(mid, tuple(t["cost"])), factor))
        for t in tiers
    )


def reasoning_price(name: str, context_tokens: float | None = None) -> float:
    """Reasoning tokens bill at output unless the selected card publishes its own rate.

    A context tier without its own reasoning rate bills reasoning at the tier's output.
    """
    out = model_price(name, context_tokens)[1]
    factor = _grok_build_alias(name)[1]
    _mid, tiers, info = _selected_card(_mode_price_name(name))
    if context_tokens is not None:
        for t in reversed(tiers):
            if context_tokens > t["tier"]["size"]:
                return float(t["reasoning"]) * factor if "reasoning" in t else out
    return float(info["reasoning"]) * factor if "reasoning" in info else out


def model_card_info(name: str) -> dict:
    """Card facts (CARD_INFO_KEYS) and context tiers of the card model_price() resolves.

    Tiers are (threshold, rates, reasoning rate or None); empty for guessed prices.
    """
    mid, tiers, info = _selected_card(_mode_price_name(name))
    card = _public_card(mid, {**info, "tiers": list(tiers)})
    window = listed_context_window(name)  # the catalog's own figure, never a guess
    if window and "context" not in card:
        card["context"] = window
    factor = _grok_build_alias(name)[1]
    if factor != 1.0:
        # The card must show the rates model_price() charges, tiers included.
        if "reasoning" in card:
            card["reasoning"] = float(card["reasoning"]) * factor
        if "tiers" in card:
            card["tiers"] = [
                (size, _scaled(rates, factor), None if r is None else float(r) * factor)
                for size, rates, r in card["tiers"]
            ]
    return card


def _base_model_price(name: str) -> tuple[float, float, float, float]:
    if is_local_provider(name):
        return (0.0, 0.0, 0.0, 0.0)
    card = _copilot_card(name)
    if card is not None:
        return _with_openai_cache_write(name, card[0]["cost"])
    mid = spelled = _gpt_version_to_dots(str(name).rsplit("/", 1)[-1].lower())
    for prices, _limits, _tree, _meta, vendor in _layers():
        mid = _vendor_spelling(spelled, vendor)
        plain = display_model(mid)
        row = prices.get(mid)
        if row is None:
            # Prefer a real unpinned catalog card before family guesses.
            row = prices.get(plain)
            if row is not None:
                return _with_openai_cache_write(mid, row)
            continue
        if plain == mid or vendor.get(mid) or not model_family(mid):
            # Preserve authoritative dated vendor cards; unknown vendors cannot be folded safely.
            return _with_openai_cache_write(mid, row)
        alt = prices.get(plain)
        if alt is None:
            return _with_openai_cache_write(mid, row)
        # Prefer vendor-owned or more complete plain cards over incomplete resale aliases.
        if vendor.get(plain) or sum(1 for v in alt if v > 0) > sum(1 for v in row if v > 0):
            return _with_openai_cache_write(mid, alt)
        return _with_openai_cache_write(mid, row)
    row = next(
        (tuple(p) for needle, *p in MODEL_PRICE_FALLBACKS if needle in mid),
        FALLBACK_PRICE,
    )
    return _with_openai_cache_write(mid, row)


def has_known_price(name: str) -> bool:
    """Return whether a catalog or family rule, rather than the generic guess, priced it.

    Compare provenance, not tuple equality: a real rate card may equal FALLBACK_PRICE.
    Local models have no API rate and cannot be what-if targets.
    """
    if is_local_provider(name):
        return False
    name = _mode_price_name(name)
    mid = _gpt_version_to_dots(str(name).rsplit("/", 1)[-1].lower())
    plain = display_model(mid)
    if any(mid in prices or plain in prices for prices, _limits, _tree, _meta, _v in _layers()):
        return True
    return any(needle in mid for needle, *_p in MODEL_PRICE_FALLBACKS)


def has_catalog_row(name: str) -> bool:
    """Whether the catalog carries this EXACT id, not a family rule that merely reaches it.

    has_known_price() answers "can this be priced at all", and its family fallbacks match
    any spelling containing the needle -- "claude-haiku-4-5-fast" included. A caller
    resolving a retained mode's rate must distinguish its card from that fallback.
    """
    mid = _gpt_version_to_dots(str(name).rsplit("/", 1)[-1].lower())
    return any(mid in prices for prices, _limits, _tree, _meta, _vendor in _layers())


def listed_context_window(name: str) -> int | None:
    """The context window the price catalog lists for a model, or None when it lists none."""
    # Local models still have context windows, so unlike price resolution they do not short-circuit.
    mid = _gpt_version_to_dots(str(_mode_price_name(name)).rsplit("/", 1)[-1].lower())
    for _prices, limits, _tree, _meta, _vendor in _layers():
        if mid in limits:
            return limits[mid]
    return None


def model_context_window(name: str) -> int:
    listed = listed_context_window(name)
    if listed is not None:
        return listed
    mid = _gpt_version_to_dots(str(_mode_price_name(name)).rsplit("/", 1)[-1].lower())
    return next(
        (w for needle, w in MODEL_CONTEXT_FALLBACKS if needle in mid), DEFAULT_CONTEXT_WINDOW
    )


def row_context_window(row: dict) -> int:
    """The window a turn actually ran with: the harness's own record, else the model's.

    A model can offer several windows (grok-4.7: 256k or 500k) and the catalog knows
    only the largest; a harness that records the session's choice must win.
    """
    value = row.get("context_window")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return model_context_window(str(row.get("model_name") or ""))


# Argument-order labels. Input is the uncached residual, disjoint from cache reads/writes;
# reasoning bills at output rates (or a card's own reasoning rate) as its own category.
TOKEN_TYPES = ("Uncached input", "Output", "Reasoning", "Cache read", "Cache write")


# models.dev carries Anthropic's 5-minute write rate; derive the 2x-input one-hour tier.
CACHE_WRITE_1H_MULTIPLIER = 2.0


def cache_write_1h_price(name: str, context_tokens: float | None = None) -> float:
    """Derive Anthropic's one-hour write rate from input, never below the short tier.

    Family gating prevents a supplied TTL count from inflating another vendor's writes.
    Extend catalog pruning before replacing this with a published one-hour field.
    """
    inp, _out, _cr, cw = model_price(name, context_tokens)
    if model_family(name) != "anthropic" or not inp:
        return cw
    return max(inp * CACHE_WRITE_1H_MULTIPLIER, cw)


def api_equivalent_cost(
    name: str,
    inp: float,
    out: float,
    reasoning: float,
    cache_read: float,
    cache_write: float,
    cache_write_1h: float = 0.0,
    *,
    context_tokens: float | None = None,
) -> float:
    # ``cache_write_1h`` replaces the rate for a subset of total writes; it is not an
    # additive sixth token type. Reasoning bills at output unless the card says otherwise.
    ir, orr, crr, cwr = model_price(name, context_tokens)
    cost = inp * ir + out * orr + cache_read * crr
    if reasoning:
        cost += reasoning * reasoning_price(name, context_tokens)
    long = min(max(cache_write_1h, 0.0), cache_write)
    if long:
        cost += (cache_write - long) * cwr + long * cache_write_1h_price(name, context_tokens)
    else:
        cost += cache_write * cwr
    return cost / 1e6


# Cache lifetime is measured between consecutive requests because hits refresh the entry.
CACHE_TTL_SHORT = 300
CACHE_TTL_LONG = 3600
# GPT-5.6+ guarantees at least this lifetime after the latest write or reuse.
CACHE_TTL_OPENAI_MIN = 1800
# Ignore prefixes below documented cacheability thresholds.
CACHE_MISS_MIN_PREFIX = 5000
CACHE_MISS_COLD_RATIO = 0.5
CACHE_MISS_KEPT_RATIO = 0.6


def cache_ttl_seconds(name: str, cache_write_1h: float = 0.0, cache_write: float = 0.0):
    """Return a documented cache lifetime, or None for opportunistic providers.

    Anthropic's lifetime is exact; GPT-5.6+ only guarantees a minimum (see
    ``cache_ttl_is_minimum``). Gate by model family rather than access route so
    gateway-sold models keep their TTL.
    """
    if model_family(name) == "anthropic":
        # Use the majority recorded tier; normalized-away splits imply the default short tier.
        return CACHE_TTL_LONG if cache_write_1h > cache_write * 0.5 else CACHE_TTL_SHORT
    if _openai_paid_cache_writes(name):
        return CACHE_TTL_OPENAI_MIN
    return None


def cache_ttl_is_minimum(name: str) -> bool:
    """Whether the documented lifetime is a floor, so an entry may outlive it."""
    return _openai_paid_cache_writes(name)


@dataclass
class CacheMiss:
    """One turn that paid again for a context the previous turn had already cached."""

    index: int
    cause: str
    idle: float
    ttl: int
    repaid: int
    cost: float
    detail: str = ""
    # The provider guarantees at least ``ttl`` but may keep the entry longer.
    ttl_minimum: bool = False


# Order causes by user actionability; do not blame long-running agents for human delay.
CACHE_MISS_CAUSES = ("waited", "reasoning", "agent", "invalidated", "compacted", "switched")


def cache_misses(rows) -> list[CacheMiss]:
    """Find main-thread turns that re-bought context using the shared turn-row shape.

    Subagent windows are not compared, but their timestamps distinguish agent work from
    human idle time.
    """
    main = [(i, r) for i, r in enumerate(rows) if not r.get("depth")]
    busy = sorted(t for t in (_row_epoch(r) for r in rows if r.get("depth")) if t is not None)
    held_long = _anthropic_hit_outlived_short_ttl(main)
    out: list[CacheMiss] = []
    for (_pi, prev), (ci, cur) in zip(main, main[1:]):
        prefix = _int(prev.get("cache_read")) + _int(prev.get("cache_write"))
        if prefix < CACHE_MISS_MIN_PREFIX:
            continue
        if _int(cur.get("cache_read")) >= prefix * CACHE_MISS_COLD_RATIO:
            continue
        write, inp = _int(cur.get("cache_write")), _int(cur.get("input"))
        repaid = min(prefix, write + inp)
        if repaid <= 0:
            continue
        model = cur.get("model_name") or ""
        # The previous turn owns the expired entry's TTL; the current turn may buy another tier.
        owner = prev.get("model_name") or model
        ttl = cache_ttl_seconds(
            owner, _int(prev.get("cache_write_1h")), _int(prev.get("cache_write"))
        )
        if held_long and ttl == CACHE_TTL_SHORT:
            ttl = CACHE_TTL_LONG
        a, b = _row_epoch(prev), _row_epoch(cur)
        idle = (b - a) if (a is not None and b is not None) else 0.0
        cause = _miss_cause(prev, cur, prefix, repaid, idle, ttl, busy, a, b)
        out.append(
            CacheMiss(
                index=ci,
                cause=cause,
                idle=idle,
                ttl=ttl or 0,
                repaid=repaid,
                # An inferred long tier means this session's unsplit writes were 1h too.
                cost=_repay_cost(
                    model,
                    repaid,
                    write,
                    write if held_long else _int(cur.get("cache_write_1h")),
                    cur.get("context_tokens"),
                ),
                detail=(f"{_effort(prev)} → {_effort(cur)}" if cause == "reasoning" else ""),
                ttl_minimum=cache_ttl_is_minimum(owner),
            )
        )
    return out


def _anthropic_hit_outlived_short_ttl(main) -> bool:
    """Whether a session that records no 1h writes still proves it bought the 1h tier.

    OpenCode (and so its Copilot route) stores one cache-write total and drops
    Anthropic's 5m/1h split. A warm read after more than five idle minutes is only
    possible on the 1h tier, so it settles the lifetime that the log cannot.
    """
    if any(_int(row.get("cache_write_1h")) for _i, row in main):
        return False  # the store records the split, which beats inference
    for (_pi, prev), (_ci, cur) in zip(main, main[1:]):
        if model_family(prev.get("model_name") or "") != "anthropic":
            continue
        if (cur.get("model_name") or "") != (prev.get("model_name") or ""):
            continue
        prefix = _int(prev.get("cache_read")) + _int(prev.get("cache_write"))
        if (
            prefix < CACHE_MISS_MIN_PREFIX
            or _int(cur.get("cache_read")) < prefix * CACHE_MISS_COLD_RATIO
        ):
            continue
        a, b = _row_epoch(prev), _row_epoch(cur)
        if a is not None and b is not None and b - a > CACHE_TTL_SHORT:
            return True
    return False


def _effort(row) -> str:
    return str(row.get("effort") or "").strip()


def _miss_cause(prev, cur, prefix, repaid, idle, ttl, busy, a, b) -> str:
    if (cur.get("model_name") or "") != (prev.get("model_name") or ""):
        return "switched"
    if _int(cur.get("cache_read")) + repaid < prefix * CACHE_MISS_KEPT_RATIO:
        return "compacted"
    if ttl is None or idle <= ttl:
        # A recorded effort change identifies one prefix invalidation cause. Require both
        # sides so a backend omitting the field is not misclassified as a user switch.
        if _effort(cur) and _effort(prev) and _effort(cur) != _effort(prev):
            return "reasoning"
        return "invalidated"
    if a is not None and b is not None and any(a < t < b for t in busy):
        return "agent"
    if cur.get("prompt_id") == prev.get("prompt_id"):
        return "agent"
    return "waited"


def _repay_cost(
    model: str, repaid: int, write: int, write_1h: int, context_tokens: float | None = None
) -> float:
    # Bill re-bought writes and uncached input at their own rates, then subtract a hit.
    ir, _out, crr, cwr = model_price(model, context_tokens)
    w = min(write, repaid)
    w1h = min(write_1h, w)
    paid = (w - w1h) * cwr + w1h * cache_write_1h_price(model, context_tokens) + (repaid - w) * ir
    # A missing cache-read rate falls back to input rather than inventing free hits.
    return max(0.0, paid - repaid * (crr if crr > 0 else ir)) / 1e6


def _int(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _row_epoch(row):
    # Shared turn rows retain only canonical local time; DST may shift the rare spanning gap.
    try:
        return datetime.strptime(str(row.get("time") or ""), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None

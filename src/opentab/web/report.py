"""Serialize the headless App for a self-contained export or local web server.

Each cost travels as recorded and API-equivalent values, so `$` remains a
client-side field swap. Static exports omit session extras unless explicitly
requested: --include-details embeds them, --details-dir writes one file per session
for the page to fetch on drill-in, as live reports fetch them from the server. Data
sources stay read-only; only an explicitly requested HTML report is written.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, quote, unquote

from opentab import __version__
from opentab import diagnostics as debug
from opentab.accounting.pricing import (
    cache_misses,
    cache_write_1h_price,
    family_label,
    has_known_price,
    is_local_provider,
    model_context_window,
    model_price,
    model_tiers,
    price_source_meta,
    reasoning_price,
    row_context_window,
)
from opentab.accounting.tiers import (
    detail_api_cost,
    node_api_cost,
    pricing_samples,
    row_estimate_reasons,
)
from opentab.accounting.tools import tool_calls_from_turns
from opentab.persistence.session_tags import TagError
from opentab.persistence.state import update_home_widgets
from opentab.persistence.work_items import WorkItemError
from opentab.presentation.themes import DEFAULT_THEME, state_color_hex
from opentab.presentation.whats_new import public_payload
from opentab.tui.views import home as home_views
from opentab.util import (
    cached_share,
    context_size,
    model_row_1h_write,
    model_row_split,
    tool_names,
    tool_namespace,
)
from opentab.web.page import render_html

if TYPE_CHECKING:
    import argparse

    from opentab.tui.app import App

DEFAULT_REPORT = "opentab-report.html"
DEFAULT_PORT = 8321
DEFAULT_BIND = "127.0.0.1"


def _money6(value) -> float:
    # Keep sub-cent spend after payload rounding; the UI distinguishes it from zero.
    return round(float(value or 0), 6)


def _node_api_cost(d: dict) -> float:
    # Match App._priced_nodes: a zero-cost node is wholly repriced at list rates.
    return node_api_cost(d) + float(d.get("estimated_cost") or 0)


def _model_row(r: dict) -> dict:
    # Demo rows lack snapshots because their synthetic cost needs no repricing.
    real = r.get("real_cost", r.get("cost", 0))
    inp, out, reasoning, cr, cw = model_row_split(r)
    return {
        "model": r.get("model_name") or "unknown",
        "runs": int(r.get("runs") or 0),
        "real": _money6(real),
        "api": _money6(r.get("api_cost", real)),
        "tokens": int(r.get("tokens_total") or 0),
        "cacheRead": int(r.get("cache_read") or 0),
        "cacheWrite": int(r.get("cache_write") or 0),
        "output": int(r.get("output") or 0),
        "input": int(inp),
        "reasoning": int(reasoning),
        # Full pricing split; the sixth value is a subset of cacheWrite, not extra tokens.
        # Per-model rows are the only exact baseline for sessions that switched models.
        "tok": [int(inp), int(out), int(reasoning), int(cr), int(cw), int(model_row_1h_write(r))],
        "pricing": [{"context": context, "tok": tok} for context, tok in pricing_samples(r)],
        "estimateReasons": row_estimate_reasons(r),
    }


def _node_row(row) -> dict:
    d = dict(row)
    return {
        "title": d.get("title") or "(untitled)",
        "agent": d.get("agent") or "-",
        "depth": int(d.get("depth") or 0),
        "model": d.get("model_name") or "",
        "date": d.get("created_at") or "",
        "real": _money6(d.get("cost")),
        # This mirrors App._priced_nodes, not the per-model what-if baseline.
        "api": _money6(_node_api_cost(d)),
        "tokens": int(d.get("tokens_total") or 0),
        # The newest call's prompt size; absent when the harness cannot prove it.
        "context": int(d["context_last"]) if d.get("context_last") else None,
        "pricing": [
            {"context": context, "tok": tok}
            for row in d.get("model_pricing", [])
            for context, tok in pricing_samples(row)
        ]
        if "model_pricing" in d
        else None,
        # The client chooses the target later, so nodes carry the full pricing split.
        "tok": [
            int(d.get("tokens_input") or 0),
            int(d.get("tokens_output") or 0),
            int(d.get("tokens_reasoning") or 0),
            int(d.get("tokens_cache_read") or 0),
            int(d.get("tokens_cache_write") or 0),
            int(d.get("tokens_cache_write_1h") or 0),
        ],
    }


def _whatif_payload(app: App) -> dict:
    # Targets are chosen client-side. Armable models exclude guessed/local rates, while
    # `rates` must cover every used model so a mixed-model baseline drops no tokens.
    rates = {}
    for rows in app._model_by_root.values():
        for m in rows:
            name = str(m.get("model_name") or "")
            if name and name not in rates:
                rates[name] = _rate_card(name)
    # `unpriced` marks fallback-priced baselines as approximate. `catalog` reuses the
    # TUI's canonical ordering; `local` is excluded from both token-economics measures.
    return {
        "models": [
            {"model": name, "tokens": int(tokens), "price": rates[name]}
            for name, tokens in app.whatif_candidates()
        ],
        "local": sorted(name for name in rates if is_local_provider(name)),
        "catalog": [
            {"m": name, "p": _rate_card(name)}
            for name, _eff, _approx in app.whatif_catalog_candidates()
        ],
        "rates": rates,
        "tiers": {
            name: [
                {"context": size, "price": _rate_card(name, size + 1, price)}
                for size, price in model_tiers(name)
            ]
            for name in set(rates) | {n for n, _eff, _approx in app.whatif_catalog_candidates()}
            if model_tiers(name)
        },
        "unpriced": sorted(
            name for name in rates if not has_known_price(name) and not is_local_provider(name)
        ),
    }


def _rate_card(name: str, context: float | None = None, price=None) -> list[float]:
    # [in, out, cacheR, cacheW, 1h cacheW, reasoning]: the fifth rate prices the token
    # split's 1h cache-write subset, the sixth its reasoning tokens.
    price = model_price(name, context) if price is None else price
    return [round(float(v), 6) for v in price] + [
        round(cache_write_1h_price(name, context), 6),
        round(reasoning_price(name, context), 6),
    ]


def _card_payload(card: dict | None) -> dict:
    # Rates are rounded like every other payload price; absent facts stay absent.
    card = card or {}
    out = {
        key: card[key]
        for key in ("released", "knowledge", "open", "type", "context")
        if key in card
    }
    if "max_output" in card:
        out["maxOutput"] = card["max_output"]
    if "reasoning" in card:
        out["reasoning"] = round(float(card["reasoning"]), 6)
    if card.get("tiers"):
        out["tiers"] = [
            [size, [round(float(v), 6) for v in rates], None if rr is None else round(float(rr), 6)]
            for size, rates, rr in card["tiers"]
        ]
    return out


def _price_entry(e, app: App | None = None, route: str | None = None) -> dict:
    # A zero cache-read rate means missing data, never a discount. Exposure and the
    # cheapest route are the App's own projections, so both frontends say the same.
    extra: dict = {}
    if app is not None:
        if (e.card or {}).get("tiers"):
            exposure = app.price_tier_exposure(e.canon, route)
            if exposure is not None:
                extra["tierShare"] = [_money6(v) for v in exposure]
        cheapest = app.price_cheapest_route(e)
        if cheapest is not None:
            route, eff, approx, own = cheapest
            extra["cheapest"] = [route, round(eff, 6), bool(approx), round(own, 6)]
        if not (e.card or {}).get("context"):
            extra["context"] = model_context_window(e.bare)
    return {
        "model": e.bare,
        "canon": e.canon,
        "family": e.family,
        "familyLabel": family_label(e.family),
        "routes": list(e.routes),
        "spend": _money6(e.spend),
        "share": e.share,
        "price": [round(float(v), 6) for v in e.price],
        "eff": round(float(e.eff), 6),
        "approx": bool(e.approx),
        "status": getattr(e, "status", ""),
        "card": _card_payload(e.card),
        **extra,
    }


def _catalog_entry(e) -> dict:
    # Thousands of rows travel, so derived/default fields stay client-side.
    out = {
        "m": e.bare,
        "r": e.routes[0] if e.routes else "",
        "p": [round(float(v), 6) for v in e.price],
    }
    if e.share > 0:
        out["u"] = round(e.share, 6)
    if e.status:
        out["s"] = e.status
    # Thousands of rows: only the rate-shaping facts and the ctx column travel.
    card = _card_payload(e.card)
    for key, short in (("tiers", "t"), ("reasoning", "rr"), ("type", "y"), ("context", "c")):
        if key in card:
            out[short] = card[key]
    return out


def _prices_payload(app: App) -> dict:
    # Reuse App rows and app-wide mix so web pricing remains range-independent and
    # numerically identical to the TUI.
    app._ensure_models()
    prev_view, prev_query = app.prices_view, app.query
    app.query = ""
    try:
        app.prices_view = "flat"
        by_model = [_price_entry(e, app) for e in app.priced_model_entries()]
        app.prices_view = "provider"
        by_route = [_price_entry(e, app, e.group) for e in app.priced_model_entries()]
        app.prices_view = "all"
        catalog = [_catalog_entry(e) for e in app.priced_model_entries()]
    finally:
        app.prices_view, app.query = prev_view, prev_query
    out = {"byModel": by_model, "byRoute": by_route, "catalog": catalog}
    # Browser pins start from TUI state but persist only in localStorage.
    if app.pinned_models:
        out["pinned"] = sorted(app.pinned_models)
    mix = app.price_token_mix()
    if mix:
        (inp, output, cr, cw), total = mix
        out["mix"] = [inp, output, cr, cw]
        out["mixTokens"] = int(total)
    return out


def tags_payload(app: App, *, static: bool = False) -> dict | None:
    """Allowlisted snapshot; static exports retain only catalog-referenced labels."""
    if not app.tags_active:
        return None
    keys = {app.session_tag_key(w) for w in app.all_workflows}
    tags = app.tags
    referenced = {tag_id for key in keys for tag_id in tags.snapshot.tags_of(key)}
    if static:
        return {
            "editable": False,
            "defs": [
                {"id": tag_id, "label": label}
                for tag_id, label in tags.definitions()
                if tag_id in referenced
            ],
            "assign": {
                key: {"ids": list(ids)}
                for key, (ids, _) in tags.snapshot.assignments.items()
                if key in keys and ids
            },
        }
    affected: dict[str, int] = {}
    for ids, _ in tags.snapshot.assignments.values():
        for tag_id in ids:
            affected[tag_id] = affected.get(tag_id, 0) + 1
    return {
        "revision": tags.snapshot.revision,
        "editable": tags.editable,
        "refusal": tags.edit_refusal(),
        "error": tags.error,
        "defs": [
            {
                "id": tag_id,
                "label": label,
                "rev": tags.snapshot.tag_revisions.get(tag_id, 0),
                "affected": affected.get(tag_id, 0),
            }
            for tag_id, label in tags.definitions()
        ],
        "assign": {
            key: {"ids": list(ids), "rev": rev}
            for key, (ids, rev) in tags.snapshot.assignments.items()
            if key in keys
        },
    }


def work_payload(app: App, *, static: bool = False) -> dict | None:
    """Work is an independent all-date live catalog, never ordinary accounting scope."""
    if not getattr(app, "work_items_active", False) or app.store.demo or not app.notes_enabled:
        return None
    work = app.work_items
    catalog = app.all_workflows if static else app.work_catalog()
    counts: dict[str, int] = {}
    for w in catalog:
        key = app.session_tag_key(w)
        counts[key] = counts.get(key, 0) + 1
    roots = []
    machine_meta = app.machine_meta()
    for w in catalog:
        key = app.session_tag_key(w)
        if counts[key] != 1:
            continue
        row = {
            "key": key,
            "id": w.id,
            "title": w.title,
            "date": w.created_at,
            "project": app.project_root(w.directory),
            "source": w.source,
            "machine": app.machine_of(w),
            "dur": w.worked_seconds,
            "real": None
            if w.real_total_cost == 0 and w.unpriced_tokens
            else _money6(w.real_total_cost),
            "api": None
            if w.api_total_cost == 0 and w.unpriced_tokens
            else _money6(w.api_total_cost),
        }
        if not static:
            row["tagIds"] = list(app.tags.tag_ids(key)) if app.tags_active else []
            machine = w.machine or ""
            remote = bool(
                machine
                and (
                    not (machine_meta[machine] or {}).get("live")
                    if machine in machine_meta
                    else machine != app.local_machine_name
                )
            )
            command = None if remote and not app.machine_ssh_target(w) else app.resume_command(w)
            row["resume"] = command
            row["resumeReason"] = (
                ""
                if command
                else (
                    "Remote snapshot has no SSH handoff"
                    if remote
                    else "This source/session cannot be resumed"
                )
            )
        roots.append(row)
    keys = {r["key"] for r in roots}
    referenced = {
        m.item_id for key, m in work.snapshot.memberships.items() if key in keys and m.item_id
    }
    items = []
    for ident, item in work.snapshot.items.items():
        if static and ident not in referenced:
            continue
        row = {
            "id": ident,
            "title": item.title,
            "stateId": item.state_id,
            "archived": item.archived,
            "linked": len(work.snapshot.keys_of(ident)),
        }
        if not static:
            row.update(nextStep=item.next_step, rev=item.revision)
        items.append(row)
    state_ids = {r["stateId"] for r in items}
    out = {
        "editable": False if static else work.editable,
        "incomplete": static,
        "states": [
            {
                "id": s.id,
                "label": s.label,
                "done": s.done,
                "colors": [state_color_hex(s.color, True), state_color_hex(s.color, False)],
            }
            for s in work.states
            if not static or s.id in state_ids
        ],
        "items": items,
        "roots": roots,
        "memberships": {
            key: ({"itemId": m.item_id} if static else {"itemId": m.item_id, "rev": m.revision})
            for key, m in work.snapshot.memberships.items()
            if (not static or key in keys and m.item_id in referenced)
        },
    }
    if not static:
        out.update(error=work.error, refusal=work.edit_refusal(), revision=work.snapshot.revision)
    return out


def build_payload(app: App, *, live_tags: bool = False, include_annotations: bool = False) -> dict:
    """Serialize the visible App dataset, including both cost modes.

    ``live_tags`` adds authored tags and session keys for the live server only.
    """
    work_active = getattr(app, "work_items_active", False)
    if include_annotations and (
        not (app.tags_active or work_active) or app.store.demo or not app.notes_enabled
    ):
        raise ValueError(
            "annotation export requires enabled tags or work items and state (outside demo)"
        )
    if include_annotations and app.tags_active and not app.tags.readable:
        raise ValueError("annotation export refused: tag records are unreadable")
    if include_annotations and work_active and not app.work_items.readable:
        raise ValueError("annotation export refused: work records are unreadable")
    tags = tags_payload(app, static=not live_tags) if live_tags or include_annotations else None
    app._ensure_models()
    store = app.store
    rows = app.all_workflows
    workflows = []
    models: dict[str, list[dict]] = {}
    nodes: dict[str, list[dict]] = {}
    for w in rows:
        workflows.append(
            {
                "id": w.id,
                "title": w.title,
                "project": app.project_root(w.directory),
                "date": w.created_at,
                "last": w.ended_at or w.created_at,
                # Active work only; null means the backend cannot separate idle time.
                "dur": w.worked_seconds,
                "usageSeconds": w.usage_seconds,
                "usageStatus": w.usage_status,
                "real": _money6(w.real_total_cost),
                "api": _money6(w.api_total_cost),
                "realRoot": _money6(w.real_root_cost),
                "apiRoot": _money6(w.api_root_cost),
                "subagents": w.subagents,
                "tokens": w.total_tokens,
                "unpriced": w.unpriced_tokens,
                "source": w.source,
                # app.machine_of also assigns untagged local sessions to the live box.
                "machine": app.machine_of(w),
            }
        )
        if tags is not None or (live_tags or include_annotations) and work_active:
            workflows[-1]["key"] = app.session_tag_key(w)
        # What-if totals require per-model rows even when no subagent nodes exist.
        mix = app.model_mix(w.id)
        if mix:
            models[w.id] = [_model_row(r) for r in mix]
        if w.subagents:
            # workflow_nodes applies store-specific demo transforms; isolate failures.
            try:
                # Share the memoized order with the live snapshot-index prompt endpoint.
                nodes[w.id] = [_node_row(r) for r in app.session_node_rows(w.id)]
            except Exception:  # noqa: BLE001 -- backend-specific errors, all non-fatal
                continue
    meta = {
        "version": __version__,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": getattr(store, "source_name", "") or app.source_key or "data",
        "priceSource": price_source_meta(),
        "combined": bool(getattr(store, "combined", False)),
        # Breakdown tabs need a fleet; Machines browse mode does not.
        "machines": bool(app.machines_present),
        "recordsCost": bool(getattr(store, "records_cost", True)),
        "demo": bool(store.demo),
        "range": app.range_label(),
        "theme": getattr(app.args, "theme", DEFAULT_THEME) or DEFAULT_THEME,
        "startApi": bool(app.show_api_prices and not store.demo),
        "startTokens": bool(app.chart_tokens),
        "home": os.path.expanduser("~"),
        "serve": False,
    }
    out = {
        "meta": meta,
        "warnings": app.startup_warnings(),
        "workflows": workflows,
        "models": models,
        "nodes": nodes,
        "prices": _prices_payload(app),
        "whatif": _whatif_payload(app),
        "whatsNew": public_payload(__version__),
        "machineMeta": _machine_meta_payload(app),
        "home": _home_payload(app, workflows, live=live_tags),
    }
    if tags is not None:
        out["tags"] = tags
    if live_tags or include_annotations:
        work = work_payload(app, static=not live_tags)
        if work is not None:
            out["work"] = work
    return out


def _home_payload(app: App, workflows: list[dict] = (), *, live: bool = False) -> dict:
    """Home facts that need turn rows or plans; cost-mode figures are computed in JS."""
    from dataclasses import asdict

    try:
        app._home_fill_lanes(budget=None)
        cockpit = app.home_cockpit()
    except Exception:  # noqa: BLE001 -- Home is a summary; it must never break the report
        return {"live": {}, "plans": [], "retention": [], "lanes": []}
    sessions = {
        item.session.id: {
            "context": item.context,
            "trend": item.trend,
            "turnsLeft": item.turns_left,
            "model": item.model,
            "turns": item.turns,
            "history": [round(v, 3) for v in item.history],
        }
        for item in cockpit.live
    }
    # TODAY lanes: when the agent ran and when you wrote, as seconds after the first
    # request (naive local, like every payload date). Timing only, never content.
    lanes = []
    for lane in cockpit.lanes or ():
        if not lane.times:
            continue
        base = lane.times[0]
        lanes.append(
            {
                "id": lane.session.id,
                "base": datetime.fromtimestamp(base).strftime("%Y-%m-%d %H:%M:%S"),
                "t": [round(t - base) for t in lane.times],
                "p": [round(t - base) for t in lane.prompts],
            }
        )
    retention = [
        [harness, days, expiring]
        for harness, days, expiring in app._home_retention(
            [
                home_views.HomeSession(
                    w.id, w.created_at, w.ended_at or w.created_at, 0.0, "", "", source=w.source
                )
                for w in app.all_workflows
            ],
            cockpit.now,
        )
    ]
    widgets = [[slot.key, slot.size] for slot in app.home_widget_order() if slot.show]
    out = {
        "live": sessions,
        "plans": [asdict(plan) for plan in cockpit.plans],
        "retention": retention,
        "lanes": lanes,
        "widgets": widgets,
    }
    if any(key == "machines" for key, _ in widgets):
        names = {row["machine"] for row in workflows}
        machines = []
        for row in app.home_machines(names, include_inventory=live):
            data = asdict(row)
            if not live:
                # A saved report freezes the age in the exporting machine's timezone.
                data.update(status=row.freshness(cockpit.now), pulled_at=None)
            machines.append(data)
        out["machines"] = machines
    return out


def home_layout_payload(app: App) -> dict:
    """What the browser's e picker edits: every panel in order, and what each allows."""
    order = app.home_widget_order()
    return {
        "order": [[slot.key, slot.show, slot.size] for slot in order],
        "widgets": [[slot.key, slot.size] for slot in order if slot.show],
        "seen": bool(getattr(app, "home_layout_seen", False)),  # else e pulses
        "catalog": {
            w.key: {
                "label": w.label,
                "sizes": list(w.sizes),
                "size": w.size,
                "show": w.default_show,
            }
            for w in home_views.WIDGETS
        },
        "pinned": home_views.PINNED_WIDGET,
    }


def _machine_meta_payload(app: App) -> dict:
    meta_by_name = app.machine_meta()
    if not meta_by_name:
        # Absence of metadata means one live box; a single pulled box still has metadata.
        return {
            app.local_machine_name: {
                "live": True,
                "exportedAt": "",
                "version": "",
                "refreshable": False,
            }
        }
    out = {}
    for name, meta in meta_by_name.items():
        out[name] = {
            "live": bool((meta or {}).get("live")),
            "exportedAt": str((meta or {}).get("exported_at") or ""),
            "version": str((meta or {}).get("opentab_version") or ""),
            "refreshable": app._refresh_backend is not None and bool((meta or {}).get("key")),
        }
    return out


def _turn_row(r: dict, curve: bool) -> dict:
    real = float(r.get("cost") or 0)
    api = detail_api_cost(r)
    return {
        "time": r.get("time") or "",
        "agent": r.get("agent") or "-",
        "depth": int(r.get("depth") or 0),
        "model": r.get("model_name") or "",
        "effort": str(r.get("effort") or ""),
        "durationSeconds": r.get("duration_seconds"),
        "usageStatus": str(r.get("usage_status") or ""),
        "real": _money6(real),
        "api": _money6(api),
        "tokens": int(r.get("tokens_total") or 0),
        # Five additive categories plus the long-TTL cache-write subset.
        "tok": [
            int(r.get("input") or 0),
            int(r.get("output") or 0),
            int(r.get("reasoning") or 0),
            int(r.get("cache_read") or 0),
            int(r.get("cache_write") or 0),
            int(r.get("cache_write_1h") or 0),
        ],
        # Subagent contexts are separate and must not break the main chain.
        "ctx": 0 if (int(r.get("depth") or 0) or not curve) else context_size(r),
        "cached": None if not curve else cached_share(r),
        # Preserve call order/repeats, but reject malformed shapes at the boundary.
        "tools": tool_names(r.get("tools")),
        "promptId": r.get("prompt_id") or "",
        "promptTitle": r.get("prompt_title") or "",
        "promptFull": r.get("prompt_full") or "",
    }


@debug.timed("web.session_extras")
def session_extras(app: App, workflow_id: str, *, traces: bool = False) -> dict:
    """Return lazy drill-in data; empty capabilities remain hidden in the page."""
    debug.event("web.session_request", session=debug.identity(workflow_id))
    turns = []
    turn_rows = []
    curve = False
    if app.session_supports_turns(workflow_id):
        # Cumulative-delta backends cannot expose per-request context safely.
        curve = app.session_supports_context_curve(workflow_id)
        turn_rows = app.session_turn_rows(workflow_id)
        for r in turn_rows:
            turns.append(_turn_row(r, curve))
    # Cache-expiry pricing stays server-side with the canonical TTL rules. Expose only
    # the causes the TUI renders; the client merely labels them.
    expiries = []
    if turns and app.session_supports_cache_misses(workflow_id):
        for m in cache_misses(turn_rows):
            if m.cause in ("waited", "reasoning"):
                expiries.append(
                    {
                        "i": m.index,
                        "cause": m.cause,
                        "detail": m.detail,
                        "idle": int(m.idle),
                        "ttl": int(m.ttl),
                        "ttlMin": m.ttl_minimum,
                        "repaid": int(m.repaid),
                        "cost": _money6(m.cost),
                    }
                )
    tools = []
    supports_tools = app.session_supports_tools(workflow_id)
    if supports_tools:
        for r in app.session_tool_rows(workflow_id):
            real = float(r.get("cost") or 0)
            api = detail_api_cost(r)
            tools.append(
                {
                    "tool": r.get("tool") or "?",
                    "ns": tool_namespace(r.get("tool") or "?"),
                    "calls": int(r.get("calls") or 0),
                    "model": r.get("model_name") or "",
                    "real": _money6(real),
                    "api": _money6(api),
                    "tokens": float(r.get("tokens_total") or 0),
                    "tok": [
                        float(r.get("input") or 0),
                        float(r.get("output") or 0),
                        float(r.get("reasoning") or 0),
                        float(r.get("cache_read") or 0),
                        float(r.get("cache_write") or 0),
                        float(r.get("cache_write_1h") or 0),
                    ],
                }
            )
    tool_calls = []
    calls = tool_calls_from_turns(turn_rows) if supports_tools else []
    calls_per_turn: dict[int, int] = {}
    for call in calls:
        turn_index = int(call.get("turn_index") or 0)
        calls_per_turn[turn_index] = calls_per_turn.get(turn_index, 0) + 1
    for call in calls:
        turn_index = int(call.get("turn_index") or 0)
        source = turn_rows[turn_index]
        count = calls_per_turn[turn_index]
        turn_api = detail_api_cost(source)
        tool_calls.append(
            {
                "index": int(call.get("index") or 0),
                "turnIndex": turn_index,
                "callIndex": int(call.get("call_index") or 0),
                "tool": str(call.get("tool") or "?"),
                "ns": str(call.get("namespace") or "local"),
                "time": str(call.get("time") or ""),
                "agent": str(call.get("agent") or "-"),
                "depth": int(call.get("depth") or 0),
                "model": str(call.get("model_name") or ""),
                "effort": str(call.get("effort") or ""),
                "promptId": str(call.get("prompt_id") or ""),
                "promptTitle": str(call.get("prompt_title") or ""),
                "real": _money6(call.get("cost")),
                "api": _money6(turn_api / count),
                "tokens": float(call.get("tokens_total") or 0),
                "tok": [
                    float(call.get("input") or 0),
                    float(call.get("output") or 0),
                    float(call.get("reasoning") or 0),
                    float(call.get("cache_read") or 0),
                    float(call.get("cache_write") or 0),
                    float(call.get("cache_write_1h") or 0),
                ],
            }
        )
    # Ship measurements; derive presentation-only context stats client-side.
    context = None
    if app.session_supports_context_curve(workflow_id):
        points = []
        windows = set()
        model = ""
        last_window = 0
        for r in turn_rows:
            if r.get("depth"):
                continue
            size = context_size(r)
            if size <= 0:
                continue
            model = r.get("model_name") or model
            # Model switches require each point's own window for an honest peak percentage.
            last_window = row_context_window({**r, "model_name": model})
            points.append({"t": (r.get("time") or "")[5:16], "v": int(size), "w": last_window})
            windows.add(last_window)
        if points:
            comp = []
            if app.session_supports_context(workflow_id):
                comp = [
                    {
                        "cat": r["category"],
                        "kind": r["kind"],
                        "count": r["count"],
                        "est": r["est_tokens"],
                        **({"snapshot": True} if r.get("basis") == "reported_snapshot" else {}),
                    }
                    for r in app.session_context_rows(workflow_id)
                ]
            context = {
                "model": model,
                "window": last_window or model_context_window(model),
                "mixedWindows": len(windows) > 1,
                "points": points,
                "comp": comp,
            }
    debug.event(
        "web.session_ready",
        turns=len(turns),
        tools=len(tools),
        tool_calls=len(tool_calls),
        context=context is not None,
    )
    extras = {
        "turns": turns,
        "tools": tools,
        "toolCalls": tool_calls,
        "context": context,
        "expiries": expiries,
        "client": app.session_client(workflow_id),
    }

    if traces:
        for turn, row in zip(turns, turn_rows):
            turn["contentKey"] = row.get("content_key") or ""
        extras.update(
            traces=True,
            records_reasoning=app.session_records_reasoning(workflow_id),
            traceUnavailable=_trace_unavailable(app, workflow_id),
            executions={},
        )
        if not extras["traceUnavailable"]:
            try:
                nodes = app.session_node_rows(workflow_id)
            except Exception:  # noqa: BLE001 -- optional executions must not hide root details
                nodes = []
            for index, node in enumerate(nodes):
                try:
                    node_id = node.get("id")
                    rows = _execution_turn_rows(app, workflow_id, node_id)
                    if rows is not None:
                        extras["executions"][str(index)] = {
                            "id": node_id,
                            "turns": [
                                dict(_turn_row(r, False), contentKey=r.get("content_key") or "")
                                for r in rows
                            ],
                        }
                except Exception:  # noqa: BLE001 -- omit only the failed or ambiguous execution
                    continue
    return extras


def _trace_unavailable(app: App, workflow_id: str) -> str:
    owner = app.trace_owner(workflow_id)
    if callable(getattr(owner, "remote_trace_request", None)):
        return "Trace not available for remote sessions."
    if sum(w.id == workflow_id for w in app.all_workflows) != 1 or not app.session_supports_trace(
        workflow_id
    ):
        return "Trace not available for this harness or session."
    return ""


def _execution_turn_rows(app: App, workflow_id: str, node_id: str) -> list | None:
    # Validate ownership before handing an execution ID to any reader.
    nodes = [n for n in app.session_node_rows(workflow_id) if n.get("id") == node_id]
    if len(nodes) != 1:
        raise ValueError("Invalid execution")
    if app.store.demo:
        # Nested TUI drills are disabled in demo; the web uses a synthetic row instead.
        return [
            {
                "content_key": "demo-execution:" + str(node_id),
                "agent": "demo agent",
                "prompt_id": "demo",
                "prompt_title": "Demo task",
                "prompt_full": "Demo task",
            }
        ]
    reader = getattr(app.trace_owner(workflow_id), "node_timeline", None)
    return reader(workflow_id, node_id) if callable(reader) else None


def session_trace_events(
    app: App, workflow_id: str, key: str, node_id: str | None = None
) -> list[dict]:
    """Read one validated turn in full, without using App's or a page's trace memo."""
    if not workflow_id or sum(w.id == workflow_id for w in app.all_workflows) != 1:
        raise ValueError("Invalid session")
    if _trace_unavailable(app, workflow_id):
        return []
    rows = (
        _execution_turn_rows(app, workflow_id, node_id)
        if node_id is not None
        else app.session_turn_rows(workflow_id)
    ) or []
    if not key or sum(r.get("content_key") == key for r in rows) != 1:
        raise ValueError("Invalid turn key")
    if app.store.demo:
        from opentab.demo import demo_turn_content

        content = demo_turn_content(
            key, records_reasoning=app.session_records_reasoning(workflow_id), full=True
        )
    else:
        owner = app.trace_owner(workflow_id)
        if node_id is None:
            content = owner.turn_content(workflow_id, content_key=key)
        else:
            reader = getattr(owner, "node_turn_content", None)
            content = reader(workflow_id, node_id, content_key=key) if callable(reader) else {}
    return list(content.get(key) or [])


def _export_trace_events(
    app: App, workflow_id: str, key: str, node_id: str | None = None
) -> list[dict]:
    """Keep a failed turn empty without aborting the rest of the export."""
    try:
        return session_trace_events(app, workflow_id, key, node_id)
    except Exception:  # noqa: BLE001 -- omit unreadable content and backend error details
        # Preserve an explicit empty entry so execution views cannot fall back to
        # different root events that happen to share the failed execution's key.
        return []


def _export_extras(app: App, workflow_id: str, traces: bool) -> dict:
    extras = session_extras(app, workflow_id, traces=traces)
    if traces:
        extras["sessionTraces"] = {
            t["contentKey"]: _export_trace_events(app, workflow_id, t["contentKey"])
            for t in extras["turns"]
            if t["contentKey"]
        }
        for execution in extras["executions"].values():
            execution["sessionTraces"] = {}
            for turn in execution["turns"]:
                key = turn["contentKey"]
                if key:
                    events = _export_trace_events(app, workflow_id, key, execution["id"])
                    # Root timelines often contain descendants already. Store one copy,
                    # but preserve scoped content when a harness reuses a native key.
                    if key not in extras["sessionTraces"] or extras["sessionTraces"][key] != events:
                        execution["sessionTraces"][key] = events
    return extras


def _write_owner_only(path: str, text: str) -> None:
    """Embedded prompts stay owner-only, including when replacing a shared report."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)  # an existing file keeps its mode through O_CREAT
        fh.write(text)


DETAIL_FILE_PREFIX = "opentab-session-"


def _write_detail_files(
    app: App, payload: dict, html_path: str, details_dir: str, *, traces: bool = False
) -> int:
    """Write each exported session's extras beside the report and name them in the payload.

    Files carry recorded prompts, so they are owner-only like an embedded report. Stale
    files from an earlier, larger export are removed by their reserved prefix only, never
    anything else the directory holds.
    """
    folder = os.path.expanduser(details_dir)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    if traces:
        os.chmod(folder, 0o700)
    files = {}
    for index, w in enumerate(payload["workflows"]):
        name = f"{DETAIL_FILE_PREFIX}{index}.json"
        extras = _export_extras(app, w["id"], traces)
        _write_owner_only(os.path.join(folder, name), json.dumps(extras, separators=(",", ":")))
        files[w["id"]] = name
    written = set(files.values())
    for name in os.listdir(folder):
        if name.startswith(DETAIL_FILE_PREFIX) and name.endswith(".json") and name not in written:
            os.remove(os.path.join(folder, name))
    rel = os.path.relpath(os.path.abspath(folder), os.path.dirname(os.path.abspath(html_path)))
    payload["detailFiles"] = files
    payload["meta"]["detailsDir"] = "/".join(quote(part) for part in rel.split(os.sep)) + "/"
    return len(files)


def html_command(app: App, args: argparse.Namespace) -> int:
    try:
        payload = build_payload(
            app, include_annotations=getattr(args, "include_annotations", False)
        )
    except ValueError as exc:
        print(f"OpenTab: {exc}", file=sys.stderr)
        return 2
    path = os.path.expanduser(args.html or DEFAULT_REPORT)
    detail_files = None
    traces = getattr(args, "allow_raw_content", False)
    if getattr(args, "details_dir", None):
        detail_files = _write_detail_files(app, payload, path, args.details_dir, traces=traces)
    if getattr(args, "include_details", False):
        # Reuse the live projection; raw events require the explicit gate.
        # Iterate exactly the exported catalog, honoring hidden-session policy.
        payload["sessionExtras"] = {
            w["id"]: _export_extras(app, w["id"], traces) for w in payload["workflows"]
        }
        if traces:
            payload["sessionTraces"] = {
                wid: extras.pop("sessionTraces") for wid, extras in payload["sessionExtras"].items()
            }
    text = render_html(payload)
    if "sessionExtras" in payload:
        _write_owner_only(path, text)
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    meta = payload["meta"]
    print(
        f"OpenTab browser: {path} ({len(text) // 1024} kB, "
        f"{len(payload['workflows'])} sessions, {meta['range']}, {meta['source']}"
        + (", raw traces enabled" if traces else "")
        + ")"
    )
    if detail_files is not None:
        print(
            f"Session details: {detail_files} files in {args.details_dir}; "
            "open the report over HTTP so it can load them"
        )
    return 0


class _Handler(BaseHTTPRequestHandler):
    server_version = f"opentab/{__version__}"

    def log_message(self, format, *args):  # noqa: A002 -- BaseHTTPRequestHandler's name
        pass

    def _send(self, status: int, ctype: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # The self-contained page needs only inline assets, its data favicon, and this API.
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'self'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, data: dict) -> None:
        self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))

    def _read_json(self, limit: int):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (ValueError, TypeError):
            return None
        if not 0 < length <= limit:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, OSError):
            return None

    def _check_host(self) -> bool:
        # Reject DNS rebinding on loopback; an explicit non-loopback bind opts out.
        if self.server.server_address[0] not in ("127.0.0.1", "::1"):
            return True
        raw = (self.headers.get("Host") or "").strip().lower()
        host = raw[1:].partition("]")[0] if raw.startswith("[") else raw.partition(":")[0]
        if host in ("localhost", "127.0.0.1", "::1") or raw == "::1":
            return True
        self._send(403, "text/plain; charset=utf-8", b"forbidden host")
        return False

    def do_GET(self):
        if not self._check_host():
            return
        path = self.path.split("?", 1)[0]
        server: ReportServer = self.server  # type: ignore[assignment]
        if path == "/":
            self._send(200, "text/html; charset=utf-8", server.page().encode("utf-8"))
        elif path == "/api/reload":
            # GET must remain side-effect free and cross-origin safe.
            self._send(405, "text/plain; charset=utf-8", b"reload is POST-only")
        elif path.startswith("/api/session/"):
            workflow_id = unquote(path[len("/api/session/") :])
            extras = session_extras(server.app, workflow_id, traces=server.allow_raw_content)
            if server.allow_raw_content:
                # Ordinals are meaningful only for the page that supplied their labels.
                extras["nodeSnapshot"] = server._node_snapshot
            self._send_json(extras)
        elif path == "/api/trace":
            if not server.allow_raw_content:
                self._send(
                    403, "text/plain; charset=utf-8", b"raw traces require --allow-raw-content"
                )
                return
            try:
                params = parse_qs(
                    self.path.partition("?")[2], keep_blank_values=True, max_num_fields=3
                )
                if set(params) not in ({"session", "key"}, {"session", "key", "node"}) or any(
                    len(v) != 1 for v in params.values()
                ):
                    raise ValueError("Invalid trace request")
                events = session_trace_events(
                    server.app,
                    params["session"][0],
                    params["key"][0],
                    params["node"][0] if "node" in params else None,
                )
                self._send_json({"events": events})
            except ValueError:
                self._send(400, "text/plain; charset=utf-8", b"invalid trace request")
            except Exception:  # noqa: BLE001 -- do not expose backend paths or raw IDs
                self._send(500, "text/plain; charset=utf-8", b"trace unavailable")
        elif path == "/api/node-prompt":
            self._send_json(server.node_prompt(self.path.partition("?")[2]))
        elif path == "/api/tags":
            # A read-only conflict reload; never creates files.
            self._send_json({"ok": True, "tags": server.read_tags()})
        elif path == "/api/work":
            server.app.refresh_work_items()
            self._send_json({"ok": True, "work": work_payload(server.app)})
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def do_POST(self):
        if not self._check_host():
            return
        # Host validation blocks rebinding, not a browser POST directly to loopback.
        # JSON is not a CORS-safelisted content type; this server grants no preflight.
        origin = self.headers.get("Origin")
        expected_origin = "http://" + (self.headers.get("Host") or "").lower()
        if (origin is not None and origin.lower() != expected_origin) or self.headers.get(
            "Sec-Fetch-Site"
        ) == "cross-site":
            self._send(403, "text/plain; charset=utf-8", b"forbidden origin")
            return
        if self.headers.get_content_type() != "application/json":
            self._send(415, "text/plain; charset=utf-8", b"application/json required")
            return
        path = self.path.split("?", 1)[0]
        server: ReportServer = self.server  # type: ignore[assignment]
        if path == "/api/reload":
            server.reload()
            self._send_json({"ok": True})
        elif path == "/api/tags":
            status, body = server.save_tags(self._read_json(TAG_REQUEST_BYTES))
            self._send(status, "application/json; charset=utf-8", json.dumps(body).encode("utf-8"))
        elif path == "/api/home-layout":
            status, body = server.save_home_layout(self._read_json(8 * 1024))
            self._send(status, "application/json; charset=utf-8", json.dumps(body).encode("utf-8"))
        elif path == "/api/work":
            status, body = server.save_work(self._read_json(16 * 1024))
            self._send(status, "application/json; charset=utf-8", json.dumps(body).encode("utf-8"))
        elif path == "/api/refresh":
            # Refresh is POST-only and requires one string name; malformed input must
            # never fall through to the "refresh every machine" API.
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (ValueError, TypeError):
                length = 0
            parsed = None
            if length > 0:
                try:
                    parsed = json.loads(self.rfile.read(length).decode("utf-8"))
                except (ValueError, OSError):
                    parsed = None
            name = parsed.get("machine") if isinstance(parsed, dict) else None
            if not isinstance(name, str) or not name:
                self._send_json({"ok": True, "results": []})
                return
            results = server.refresh_machine(name)
            self._send_json({"ok": True, "results": [[n, c, e] for n, c, e in results]})
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")


TAG_REQUEST_BYTES = 64 * 1024
_TAG_STATUS = {
    "disabled": 403,
    "unavailable": 403,
    "unsupported": 403,
    "stale": 409,
    "unwritable": 500,
}


class ReportServer(HTTPServer):
    """Serve a cached page and lazy session extras.

    Requests remain single-threaded because store connections forbid concurrent
    access. The serve loop uses one background thread only so the main thread can
    receive Ctrl-C on Windows.
    """

    def __init__(self, address: tuple[str, int], app: App, *, allow_raw_content: bool = False):
        super().__init__(address, _Handler)
        self.app = app
        self.allow_raw_content = allow_raw_content
        self._page: str | None = None
        self._node_snapshot: str | None = None

    def page(self) -> str:
        if self._page is None:
            # Each page load sees authored tags as they are now, not as of startup.
            self.app.refresh_tags()
            self.app.refresh_work_items()
            payload = build_payload(self.app, live_tags=True)
            payload["meta"]["serve"] = True
            # A tag edit re-renders the page without expiring open node-prompt links.
            if self._node_snapshot is None:
                self._node_snapshot = secrets.token_urlsafe()
            payload["meta"]["nodeSnapshot"] = self._node_snapshot
            if self.layout_editable():
                payload["home"]["layout"] = home_layout_payload(self.app)
            self._page = render_html(payload)
        return self._page

    def layout_editable(self) -> bool:
        # The same gate as every other saved preference: never in demo or --no-state.
        app = self.app
        return not app.store.demo and not getattr(app.args, "no_state", False)

    def save_home_layout(self, body) -> tuple[int, dict]:
        """Validate a full panel order from the browser's e picker and save only it."""
        invalid = (400, {"ok": False, "code": "invalid", "message": "invalid layout"})
        if not self.layout_editable():
            return 403, {"ok": False, "code": "disabled", "message": "preferences are off"}
        order = body.get("order") if isinstance(body, dict) and set(body) == {"order"} else None
        if not isinstance(order, list) or not 0 < len(order) <= len(home_views.WIDGETS):
            return invalid
        entries, seen = [], set()
        for entry in order:
            if not (isinstance(entry, list) and len(entry) == 3):
                return invalid
            key, show, size = entry
            widget = home_views.WIDGET_BY_KEY.get(key) if isinstance(key, str) else None
            if widget is None or key in seen or not isinstance(show, bool):
                return invalid
            if size not in widget.sizes:
                return invalid
            seen.add(key)
            entries.append({"widget": key, "show": show, "size": size})
        # Normalised as the terminal reads it: Now pinned first, missing widgets join.
        slots = home_views.widget_order(entries)
        saved = update_home_widgets(lambda found: home_views.save_widget_order(slots, found))
        if saved is None:
            return 500, {"ok": False, "code": "unwritable", "message": "state.json is unreadable"}
        self.app.home_widgets = saved
        self._page = None
        return 200, {"ok": True, **home_layout_payload(self.app)}

    def read_tags(self) -> dict | None:
        self.app.refresh_tags()
        return tags_payload(self.app)

    def save_work(self, body) -> tuple[int, dict]:
        """Exact CAS mutations; no harness detail/content reads or launch execution."""
        invalid = (400, {"ok": False, "code": "invalid", "message": "invalid work request"})
        app = self.app
        if app.store.demo or not app.notes_enabled:
            return 403, {"ok": False, "code": "disabled", "message": "work items are off"}
        if not isinstance(body, dict):
            return invalid
        op = body.get("op")
        allowed = {
            "create": {"op", "title", "stateId", "nextStep", "key", "expected"},
            "edit": {"op", "id", "expected", "title", "stateId", "nextStep", "archived"},
            "attach": {"op", "key", "id", "expected"},
            "detach": {"op", "key", "expected"},
            "move": {"op", "key", "id", "expected", "confirm"},
        }
        if not isinstance(op, str) or op not in allowed or set(body) - allowed[op]:
            return invalid
        expected = body.get("expected", 0 if op == "create" else None)
        if not isinstance(expected, int) or isinstance(expected, bool) or expected < 0:
            return invalid
        if op in ("edit", "attach", "move") and not isinstance(body.get("id"), str):
            return invalid
        for field, limit in (("title", 200), ("nextStep", 2000), ("stateId", 100)):
            if field in body and (not isinstance(body[field], str) or len(body[field]) > limit):
                return invalid
        if "archived" in body and not isinstance(body["archived"], bool):
            return invalid
        key = body.get("key")
        if op in ("attach", "detach", "move") or "key" in body:
            if not isinstance(key, str) or not key:
                return invalid
            if op != "detach":
                if sum(app.session_tag_key(w) == key for w in app.work_catalog()) != 1:
                    return 404, {
                        "ok": False,
                        "code": "unknown_session",
                        "message": "root is not uniquely available here",
                    }
        if op == "move" and body.get("confirm") is not True:
            return invalid
        try:
            ident = body.get("id")
            if op == "create":
                if "title" not in body:
                    return invalid
                ident = app.work_items.create(
                    body["title"],
                    body.get("stateId"),
                    body.get("nextStep", ""),
                    key=key,
                    expected=expected,
                )
            elif op == "edit":
                fields = {
                    dest: body[src]
                    for src, dest in (
                        ("title", "title"),
                        ("stateId", "state_id"),
                        ("nextStep", "next_step"),
                        ("archived", "archived"),
                    )
                    if src in body
                }
                if not fields:
                    return invalid
                app.work_items.edit(ident, expected, **fields)
            elif op == "detach":
                # Removing a retained membership is safe even when its root is missing.
                app.work_items.detach(key, expected)
            elif op == "attach":
                app.work_items.attach(key, ident, expected)
            else:
                app.work_items.move(key, ident, expected)
        except WorkItemError as exc:
            out = {"ok": False, "code": exc.code, "message": exc.message}
            if exc.current is not None:
                out["current"] = exc.current
            return {
                "disabled": 403,
                "unavailable": 403,
                "stale": 409,
                "move_required": 409,
                "unwritable": 500,
            }.get(exc.code, 400), out
        self._page = None
        return 200, {"ok": True, "id": ident, "work": work_payload(app)}

    def save_tags(self, body) -> tuple[int, dict]:
        """Validate one exact, revisioned replacement of a loaded session's tags."""
        invalid = (400, {"ok": False, "code": "invalid", "message": "invalid tag request"})
        if isinstance(body, dict) and "op" in body:
            return self.mutate_tags(body)
        if not isinstance(body, dict) or set(body) - {"key", "expected", "tagIds", "create"}:
            return invalid
        key, expected = body.get("key"), body.get("expected")
        tag_ids, create = body.get("tagIds", []), body.get("create", [])
        if (
            not isinstance(key, str)
            or not isinstance(expected, int)
            or isinstance(expected, bool)
            or not isinstance(tag_ids, list)
            or not isinstance(create, list)
            or len(tag_ids) > 64
            or len(create) > 16
            or not all(isinstance(v, str) and v for v in tag_ids + create)
        ):
            return invalid
        app = self.app
        if app.store.demo or not app.notes_enabled:
            return 403, {"ok": False, "code": "disabled", "message": "tags are off"}
        if sum(app.session_tag_key(w) == key for w in app.loaded) != 1:
            return 404, {
                "ok": False,
                "code": "unknown_session",
                "message": "that session is not uniquely loaded here",
            }
        try:
            snapshot = app.tags.set_tags(key, tag_ids, expected, create=create)
        except TagError as exc:
            out = {"ok": False, "code": exc.code, "message": exc.message}
            if exc.code == "stale" and exc.current is not None:
                out["current"] = {"ids": exc.current["tag_ids"], "rev": exc.current["revision"]}
            tags = tags_payload(app)
            if tags is not None:
                out["defs"] = tags["defs"]
            return _TAG_STATUS.get(exc.code, 400), out
        self._page = None
        tags = tags_payload(app) or {"defs": []}
        return 200, {
            "ok": True,
            "assignment": {"ids": list(snapshot.tags_of(key)), "rev": snapshot.revision_of(key)},
            "defs": tags["defs"],
            "revision": snapshot.revision,
        }

    def mutate_tags(self, body: dict) -> tuple[int, dict]:
        """Bounded bulk and definition operations on this server's owning thread."""
        from opentab.persistence.session_tags import MAX_BULK_SESSIONS

        invalid = (400, {"ok": False, "code": "invalid", "message": "invalid tag request"})
        app = self.app
        if app.store.demo or not app.notes_enabled:
            return 403, {"ok": False, "code": "disabled", "message": "tags are off"}

        def revision(value):
            return isinstance(value, int) and not isinstance(value, bool) and value >= 0

        op = body.get("op")
        try:
            if op == "bulk":
                if set(body) - {"op", "targets", "add", "remove"}:
                    return invalid
                targets = body.get("targets")
                add, remove = body.get("add", []), body.get("remove", [])
                if (
                    not isinstance(targets, dict)
                    or not 0 < len(targets) <= MAX_BULK_SESSIONS
                    or not all(isinstance(k, str) and revision(v) for k, v in targets.items())
                    or not isinstance(add, list)
                    or not isinstance(remove, list)
                    or len(add) > 32
                    or len(remove) > 32
                    or not all(isinstance(v, str) and v for v in add + remove)
                ):
                    return invalid
                counts: dict[str, int] = {}
                for w in app.loaded:
                    key = app.session_tag_key(w)
                    counts[key] = counts.get(key, 0) + 1
                if any(counts.get(key) != 1 for key in targets):
                    return 404, {
                        "ok": False,
                        "code": "unknown_session",
                        "message": "a target is not uniquely loaded here",
                    }
                app.tags.bulk_update(targets, add=add, remove=remove)
            elif op in ("rename", "delete"):
                allowed = (
                    {"op", "id", "expected", "label"}
                    if op == "rename"
                    else {"op", "id", "expected", "expectedDocument", "confirm"}
                )
                if (
                    set(body) - allowed
                    or not isinstance(body.get("id"), str)
                    or not revision(body.get("expected"))
                ):
                    return invalid
                if op == "rename":
                    if not isinstance(body.get("label"), str):
                        return invalid
                    app.tags.rename(body["id"], body["label"], expected=body["expected"])
                else:
                    if body.get("confirm") is not True or not revision(
                        body.get("expectedDocument")
                    ):
                        return invalid
                    app.tags.delete(body["id"], body["expected"], body["expectedDocument"])
            else:
                return invalid
        except TagError as exc:
            out = {
                "ok": False,
                "code": exc.code,
                "message": exc.message,
            }
            if exc.current is not None:
                out["current"] = exc.current
            return _TAG_STATUS.get(exc.code, 400), out
        self._page = None
        return 200, {"ok": True, "tags": tags_payload(app)}

    def node_prompt(self, query: str) -> dict:
        """Resolve only an explicitly selected execution from the current page."""
        unavailable = {"text": None, "error": "Received prompt not available."}
        try:
            params = parse_qs(query, keep_blank_values=True, max_num_fields=3)
            if set(params) != {"session", "node", "snapshot"} or any(
                len(values) != 1 for values in params.values()
            ):
                return unavailable
            workflow_id, index, snapshot = (
                params[key][0] for key in ("session", "node", "snapshot")
            )
            if not self._node_snapshot or snapshot != self._node_snapshot:
                return {"text": None, "error": "Page snapshot expired. Refresh the page."}
            if self.app.store.demo or not index.isascii() or not index.isdecimal():
                return unavailable
            if not workflow_id or sum(w.id == workflow_id for w in self.app.all_workflows) != 1:
                return unavailable
            nodes = self.app.session_node_rows(workflow_id)
            selected = int(index)
            if selected >= len(nodes):
                return unavailable
            text = self.app.read_node_prompt(workflow_id, nodes[selected])
            return {"text": text if isinstance(text, str) else None}
        except Exception:  # noqa: BLE001 -- backend failures must not expose paths or raw IDs
            return unavailable

    def reload(self) -> None:
        self._page = None
        self._node_snapshot = None
        self.app.reload()

    def refresh_machine(self, name: str | None) -> list:
        self._page = None
        self._node_snapshot = None
        results = self.app.refresh_machines_now(name)
        return results


def open_report(url: str) -> bool:
    """Best-effort launch in the default browser; headless hosts return False."""
    import webbrowser

    try:
        return webbrowser.open(url, new=2)
    except Exception:  # noqa: BLE001 -- any browser-launch failure is non-fatal
        return False


def serve_command(app: App, args: argparse.Namespace) -> int:
    bind = getattr(args, "bind", DEFAULT_BIND) or DEFAULT_BIND
    port = getattr(args, "port", DEFAULT_PORT) or DEFAULT_PORT
    if bind not in ("127.0.0.1", "localhost", "::1"):
        sys.stderr.write(
            "warning: serving beyond localhost exposes full recorded user prompts, project paths, "
            "and spend to anyone who can reach the port; prefer a VPN/Tailscale "
            "address and never a public interface\n"
        )
    if getattr(args, "allow_raw_content", False) and bind not in ("127.0.0.1", "localhost", "::1"):
        sys.stderr.write(
            "WARNING: raw traces enabled: anyone reaching this port can read tool output, arguments, narration and reasoning.\n"
        )
    try:
        server = ReportServer(
            (bind, port), app, allow_raw_content=getattr(args, "allow_raw_content", False)
        )
    except OSError as exc:
        raise SystemExit(f"cannot bind {bind}:{port}: {exc}") from exc
    server.page()
    host = "localhost" if bind in ("127.0.0.1", "::1") else bind
    url = f"http://{host}:{server.server_address[1]}/"
    mode = " · raw traces enabled" if server.allow_raw_content else ""
    print(f"OpenTab browser at {url}  (Ctrl-C to stop{mode})")
    import threading

    if getattr(args, "web", False):
        # Browser launch may block, but this thread never touches a store connection.
        threading.Thread(target=open_report, args=(url,), daemon=True).start()
    # On Windows, Ctrl-C does not wake serve_forever's select(); joining its sole daemon
    # thread keeps the main thread interruptible without making requests concurrent.
    server_thread = threading.Thread(target=server.serve_forever, name="opentab-serve", daemon=True)
    server_thread.start()
    try:
        while server_thread.is_alive():
            server_thread.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()  # Must run off the serve thread to avoid HTTPServer deadlock.
        server.server_close()
        server_thread.join(timeout=2)
    return 0

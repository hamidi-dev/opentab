import dataclasses
import functools
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import opentab as ot
from opentab.presentation.formatting import display_width, money
from opentab.tui.views import home as home_views

from tests._support import FakeScreen, _model_row, app_with, fleet_app, screen_text, workflow

NOW = datetime(2026, 6, 20, 15, 0, 0)
TODAY = NOW.date()
OPT_IN = ("calendar", "harnesses", "rhythm")  # off by default, after Today and Machines


def _session(sid, when, cost=1.0, title=None, worked=None):
    return home_views.HomeSession(sid, when, when, cost, "", title or sid, worked)


def _history(days, cost, start=1):
    return [
        _session(f"h{i}", f"{(TODAY - timedelta(days=i)).isoformat()} 12:00:00", cost)
        for i in range(start, start + days)
    ]


def _cockpit(**over):
    base = dict(
        now=NOW,
        live=(),
        last=None,
        today=6.0,
        usual_day=2.0,
        burn=None,
        cache_hit=None,
        spark=tuple(float(i % 5) for i in range(30)),
        week=14.0,
        usual_week=14.0,
        month=60.0,
        usual_month=40.0,
        models=(("anthropic/opus", 30.0), ("openai/gpt", 10.0)),
        projects=(("/tmp/web", 25.0), ("/tmp/api", 15.0)),
        outliers=(),
    )
    base.update(over)
    return home_views.Cockpit(**base)


def test_spend_windows_compare_each_window_to_the_periods_before_it():
    daily = home_views.daily_spend(
        _history(40, 2.0) + [_session("t", f"{TODAY.isoformat()} 09:00:00", 6.0)]
    )
    spend = home_views.spend_windows(daily, TODAY)
    assert spend["today"] == 6.0 and spend["usual_day"] == 2.0
    assert spend["week"] == 6.0 + 6 * 2.0 and spend["usual_week"] == 14.0
    assert len(spend["spark"]) == 30 and spend["spark"][-1] == 6.0


def test_no_history_has_no_usual_rather_than_zero():
    spend = home_views.spend_windows({TODAY.isoformat(): 3.0}, TODAY)
    assert spend["usual_day"] is None and spend["usual_week"] is None


def test_burn_is_todays_spend_per_worked_hour():
    today = f"{TODAY.isoformat()} 09:00:00"
    sessions = [_session("a", today, 6.0, worked=1800), _session("b", today, 3.0, worked=1800)]
    assert home_views.burn_rate(sessions, TODAY) == 9.0
    assert home_views.burn_rate([_session("c", today, 6.0)], TODAY) is None


def test_live_means_active_in_the_last_twenty_minutes():
    assert home_views.is_live(_session("a", "2026-06-20 14:45:00"), NOW)
    assert not home_views.is_live(_session("b", "2026-06-20 14:30:00"), NOW)


def test_an_ordinary_week_has_no_outliers():
    sessions = _history(40, 2.0, start=0)
    assert home_views.find_outliers(sessions, home_views.daily_spend(sessions), TODAY) == []


def test_outliers_name_a_pricey_session_a_spike_day_and_a_model_shift():
    sessions = _history(40, 2.0, start=7) + [
        _session("big", f"{TODAY.isoformat()} 10:00:00", 30.0, "refactor")
    ]
    found = home_views.find_outliers(
        sessions,
        home_views.daily_spend(sessions),
        TODAY,
        recent_models=[("x/opus", 30.0), ("x/haiku", 1.0)],
        earlier_models=[("x/opus", 1.0), ("x/haiku", 9.0)],
    )
    assert [o.kind for o in found] == ["session", "day", "model"]
    assert found[0].key == "big" and "15×" in found[0].text
    assert found[1].text.startswith("Sat 06-20:")
    assert found[2].key == "x/opus" and "97%" in found[2].text


def test_column_chart_and_meter_scale_to_their_cells():
    assert home_views.column_chart([0.0, 1.0, 2.0], 2) == ["  █", " ██"]
    assert home_views.column_chart([0.0, 0.0], 2) == ["  ", "▁▁"]
    assert home_views.meter(0.5, 4) == "██  "
    assert home_views.meter(2.0, 4) == "████"


def test_layout_has_the_strip_and_four_tiles_side_by_side():
    live = home_views.LiveSession(_session("run", "2026-06-20 14:55:00", 4.0, "fix login"), 0.71)
    layout = home_views.home_layout(_cockpit(live=(live,)), 120, home_views.HEAVY_GLYPHS)
    text = "\n".join(layout.lines)
    for title in ("NOW", "LAST 30 DAYS", "MODELS", "WORTH A LOOK", "MONTH", "AVERAGES"):
        assert title in text
    assert "ctx" in text and "71%" in text and "300% of a usual day" in text
    kinds = [item.kind for item in layout.items]
    assert kinds[0] == "explorer" and kinds[1] == "session"  # today leads NOW
    assert {"trends", "model"} <= set(kinds)
    models = [item for item in layout.items if item.kind == "model"]
    assert models[0].column > 60  # the Models tile sits in the right-hand column
    assert all(len(line) == 120 for line in layout.lines)


def test_layout_stacks_on_a_narrow_screen_and_grows_into_spare_height():
    narrow = home_views.home_layout(_cockpit(), 80)
    assert all(item.column < 10 for item in narrow.items)
    short = home_views.home_layout(_cockpit(), 120)
    tall = home_views.home_layout(_cockpit(), 120, height=len(short.lines) + 10)
    assert len(short.lines) < len(tall.lines) <= len(short.lines) + 10


def test_models_wait_for_the_scan_and_nothing_running_points_at_the_last_session():
    last = _session("last", "2026-06-20 10:00:00", 2.0, "old task")
    layout = home_views.home_layout(_cockpit(models=None, last=last), 120)
    text = "\n".join(layout.lines)
    assert "loading…" in text and "Nothing running · last: old task" in text
    assert layout.items[0].kind == "explorer"  # Home opens on today: Enter = the explorer
    assert layout.items[1].kind == "session" and layout.items[1].key == "last"
    scoped = home_views.home_layout(_cockpit(last=last, scope="Grok"), 120)
    assert "Nothing running in Grok · last: old task" in "\n".join(scoped.lines)


def _at(hh, mm):
    return NOW.replace(hour=hh, minute=mm, second=0).timestamp()


def test_lane_points_take_request_times_and_each_message_once():
    rows = [
        {"time": "2026-06-20 09:00:05", "prompt_id": "p1"},
        {"time": "2026-06-20 09:00:40", "prompt_id": "p1"},
        {"time": "2026-06-20 09:01:00", "prompt_id": "p1", "depth": 1},  # a subagent works
        {"time": "2026-06-20 09:20:00", "prompt_id": "p2"},
        {"time": "garbage"},
    ]
    times, prompts = home_views.lane_points(rows)
    assert len(times) == 4 and times == tuple(sorted(times))
    assert prompts == (times[0], times[3])


def test_lane_cells_mark_work_waits_messages_and_a_running_end():
    s = _session("a", "2026-06-20 09:00:00")
    busy = tuple(_at(9, m) for m in range(0, 30, 2))
    lane = home_views.Lane(s, busy + (_at(10, 0), _at(10, 10)), (_at(9, 0), _at(10, 0)))
    cells = home_views.lane_cells(lane, _at(9, 0), _at(11, 0), 12)  # ten minutes a cell
    assert cells[:3] == ["prompt", "work", "work"]
    assert cells[3:6] == ["idle"] * 3  # waiting for the next message is not work
    assert cells[6] == "prompt" and cells[7] == "work" and cells[8:] == [""] * 4
    live = home_views.lane_cells(home_views.Lane(s, busy, live=True), _at(9, 0), _at(11, 0), 12)
    assert live[-1] == "live" and live[5] == "idle"  # still open: idle up to now
    long_gap = home_views.Lane(s, (_at(9, 0), _at(10, 0)))  # an hour of silence is idle
    assert "idle" in home_views.lane_cells(long_gap, _at(9, 0), _at(11, 0), 12)


def test_today_panel_draws_lanes_on_an_hour_axis_and_opens_sessions():
    a = home_views.Lane(
        _session("a", "2026-06-20 09:00:00", 4.0, "fix login"),
        tuple(_at(9, m) for m in range(0, 40, 2)),
        (_at(9, 0),),
    )
    b = home_views.Lane(
        _session("b", "2026-06-20 13:00:00", 1.0, "parser"),
        (_at(13, 0), _at(14, 55)),
        (_at(13, 0), _at(14, 55)),
        live=True,
    )
    widgets = [("now", "2/3"), ("plans", "1/3"), ("today", "full")]  # Today is opt-in
    layout = home_views.home_layout(
        _cockpit(lanes=(b, a)), 120, keys={"select": "Enter"}, widgets=widgets
    )
    text = "\n".join(layout.lines)
    assert "[2] TODAY" in text  # numbered as shown: no PLANS here
    axis = next(line for line in layout.lines if " 09 " in line)
    assert axis.rstrip(" ┃").endswith("now")
    lane_a = next(line for line in layout.lines if "fix login" in line)
    lane_b = next(line for line in layout.lines if "parser" in line)
    assert layout.lines.index(lane_a) < layout.lines.index(lane_b)  # earliest start first
    assert "▲━" in lane_a and "●" in lane_b and "▲" in lane_b
    opens = [i for i in layout.items if i.panel == 2]
    assert [i.key for i in opens] == ["a", "b"] and all(i.length < 30 for i in opens)
    reading = home_views.home_layout(_cockpit(lanes=None), 120, widgets=widgets)
    assert "reading today's sessions…" in "\n".join(reading.lines)
    many = tuple(
        home_views.Lane(_session(f"s{i}", "2026-06-20 09:00:00"), (_at(9, i),)) for i in range(9)
    )
    crowded = "\n".join(home_views.home_layout(_cockpit(lanes=many), 120, widgets=widgets).lines)
    assert "+3 more today" in crowded


def test_running_rows_draw_context_as_a_sawtooth_of_recent_turns():
    s = _session("run", "2026-06-20 14:55:00", 4.0, "fix login")
    live = home_views.LiveSession(s, 0.3, history=(0.25, 0.55, 0.9, 0.1, 0.35))
    text = "\n".join(home_views.home_layout(_cockpit(live=(live,)), 120).lines)
    assert "▂▅█▁▃" in text and "30%" in text  # grew, compacted, growing again
    assert home_views.fill_spark((1.0, 0.0), 4) == "  █▁"
    assert home_views.fill_spark((0.17, 0.17, 0.18), 3) == "▁▁▂"  # flat stays flat


def test_today_lanes_fill_on_idle_ticks_after_the_model_scan_and_survive_reloads():
    today = date.today().isoformat()
    reads = []

    class _Turns:
        def supports_turns(self, _sid):
            return True

        def message_timeline(self, sid):
            reads.append(sid)
            return [
                {"time": f"{today} 00:00:10", "prompt_id": "p1"},
                {"time": f"{today} 00:00:50", "prompt_id": "p1"},
            ]

    rows = [workflow("t", f"{today} 00:00:00", ended_at=f"{today} 00:00:50")]
    app = app_with(rows)
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    for name in ("supports_turns", "message_timeline"):
        setattr(app.store, name, getattr(_Turns(), name))
    app.open_home()
    app._models_loaded = False
    app._home_tick()
    assert reads == [] and app.home_cockpit().lanes is None  # nothing before the scan
    app._models_loaded = True
    app._home_tick()
    (lane,) = app.home_cockpit().lanes
    assert lane.session.id == "t" and len(lane.times) == 2 and len(lane.prompts) == 1
    app._turns_by_session.clear()  # what a reload does
    app._home_tick()
    assert reads == ["t"]  # unchanged since: not read again


def test_widget_order_keeps_saved_order_pins_now_and_adds_new_widgets():
    saved = [
        {"widget": "look", "show": True, "size": "1/2"},
        {"widget": "now", "show": False},  # Now cannot be hidden
        {"widget": "models", "show": False, "size": "huge"},  # not a size it takes
        {"widget": "from-the-future", "show": True},
        "garbage",
    ]
    order = home_views.widget_order(saved)
    assert order[:3] == (("now", True, "2/3"), ("look", True, "1/2"), ("models", False, "1/3"))
    assert {slot.key for slot in order} == set(home_views.WIDGET_BY_KEY)  # the rest join
    assert order[-1] == ("rhythm", False, "1/2")  # the opt-in panels join hidden, at the end
    hidden = {"today", "machines", *OPT_IN}
    assert all(slot.show for slot in home_views.widget_order([]) if slot.key not in hidden)
    kept = home_views.save_widget_order(order, saved)
    assert {"widget": "from-the-future", "show": True} in kept and "garbage" in kept
    assert home_views.widget_order(kept) == order


def test_home_machines_narrow_layout_keeps_age_and_zoom_exposes_all_rows():
    c = _cockpit(
        machines=(
            home_views.HomeMachine("修復" * 80, "cached", True, NOW.timestamp() - 481),
            *(home_views.HomeMachine(f"configured-{i}", "never pulled", False) for i in range(6)),
        )
    )
    chosen = [("look", "2/3"), ("machines", "1/3")]
    assert "machines" not in home_views.shown_widgets(c)
    wide = home_views.home_layout(c, 150, widgets=chosen)
    assert wide.boxes[-1].right - wide.boxes[-1].left + 1 == 50
    narrow = home_views.home_layout(c, 60, widgets=chosen)
    text = "\n".join(narrow.lines)
    assert "pulled 8m ago" in text and "never pulled" in text
    assert all(display_width(line) <= 60 for line in narrow.lines)
    assert len([it for it in narrow.items if it.kind.startswith("machine")]) == 4
    zoom = home_views.home_layout(c, 60, widgets=chosen, zoom="machines")
    assert len(zoom.items) == 7 and [box.widget for box in zoom.boxes] == ["machines"]


def test_home_machines_roster_joins_cache_keys_and_filters_loaded_machine():
    today = date.today().isoformat() + " 01:00:00"
    remote = "remote label"
    app = fleet_app({"local": [workflow("l", today)], remote: [workflow("r", today)]})
    stamp = NOW.timestamp() - 481
    app.store.machine_meta[remote].update(
        key="alias/key", pulled_at=stamp, exported_at="1999-01-01"
    )
    app.home_widgets = [{"widget": "machines", "show": True}]
    app.start_view = "time"
    with tempfile.TemporaryDirectory() as tmp, patch(
        "opentab.tui.app.paths.config_dir", return_value=tmp
    ), patch("opentab.tui.app.util.local_machine_name", return_value="local"), patch(
        "opentab.cli.main._fetch_summary", side_effect=AssertionError("unexpected pull")
    ):
        p = Path(tmp)
        (p / "remotes.json").write_text(
            json.dumps(
                {
                    "machines": {
                        "alias/key": {"ssh": "private"},
                        "later": {"url": "https://example.test"},
                    }
                }
            ),
            encoding="utf-8",
        )
        cache = p / "cache"
        cache.mkdir()
        app.args.remotes = [str(cache)]
        for name in ("alias%2Fkey.json", "offline.json"):
            f = cache / name
            f.write_text('{"workflows": []}', encoding="utf-8")
            os.utime(f, (stamp, stamp))
        rows = {row.name: row for row in app.home_machines()}
        assert list(rows) == ["local", remote, "later", "offline"]
        assert rows[remote].freshness(NOW) == rows["offline"].freshness(NOW) == "pulled 8m ago"
        assert rows["later"].freshness(NOW) == "never pulled"
        assert not rows["later"].loaded and not rows["offline"].loaded
        app.home = True
        app.set_home_zoom("machines")
        app.home_index = next(i for i, it in enumerate(app.home_items()) if it.key == "later")
        app.handle_key(None, 10)
        assert app.home and app.machine_filter is None
        app.home_index = next(i for i, it in enumerate(app.home_items()) if it.key == remote)
        app.handle_key(None, 10)
        assert not app.home and app.view == "browse" and app.machine_filter == {remote}
        assert [w.id for w in app.all_workflows] == ["r"]
        app.handle_key(None, 27)
        assert app.home and app.home_zoom == "machines" and app.home_selected().key == remote
        app.handle_key(None, 27)
        assert app.home and app.home_zoom is None


def test_layout_flows_the_chosen_widgets_and_numbers_what_shows():
    c = _cockpit(plans=_demo_plans())
    chosen = [("now", "full"), ("models", "1/3"), ("look", "2/3"), ("projects", "1/2")]
    layout = home_views.home_layout(c, 150, widgets=chosen)
    text = "\n".join(layout.lines)
    assert "PLANS" not in text and "LAST 30 DAYS" not in text and "TODAY" not in text
    assert "[2] MODELS" in text and "[3] WORTH A LOOK" in text and "[4] PROJECTS" in text
    boxes = {b.panel: b for b in layout.boxes}
    assert boxes[2].top == boxes[3].top and boxes[2].right + 1 == boxes[3].left  # ⅓ + ⅔
    assert (boxes[2].right + 1, boxes[3].right + 1) == (50, 150)
    assert boxes[4].left == 0 and boxes[4].right == 149  # a lone half takes the row
    narrow = home_views.home_layout(c, 80, widgets=[("now", "2/3"), ("plans", "1/3")])
    assert all(b.left == 0 for b in narrow.boxes)  # nothing side by side on 80 columns
    bare = home_views.home_layout(
        _cockpit(), 140, widgets=[("now", "2/3"), ("plans", "1/3"), ("look", "1/2")]
    )
    assert "PLANS" not in "\n".join(bare.lines)  # no plan data, no panel, no number gap
    assert "[2] WORTH A LOOK" in "\n".join(bare.lines)


def test_e_picker_hides_moves_and_saves_home_panels():
    app = _home_app()
    _draw(app)
    app.handle_key(None, ord("e"))
    assert app.home_widget_menu and "Home, top to bottom" in _draw(app)
    app.handle_key(None, ord(" "))  # Now is pinned: refused
    assert app.home_widget_draft[0] == ("now", True, "2/3")
    app.handle_key(None, ord("j"))
    app.handle_key(None, ord("K"))  # nothing moves above Now
    assert app.home_widget_draft[1].key == "plans"
    app.handle_key(None, ord("j"))  # the 30-day chart
    assert any(b.widget == "days" for b in app.home_layout(130, 40).boxes)
    app.handle_key(None, ord(" "))
    preview = _draw(app)  # Home behind the picker already shows the draft
    assert "] LAST 30 DAYS" not in preview and "Home, top to bottom" in preview
    app.handle_key(None, ord("J"))  # the chart below Models
    app.handle_key(None, 27)  # Esc: dropped, and Home is back as it was
    assert app.home_widgets == [] and not app.home_widget_menu
    assert "] LAST 30 DAYS" in _draw(app)
    app.handle_key(None, ord("e"))
    for key in ("j", "j", " ", "J", "\n"):
        app.handle_key(None, ord(key))
    order = [slot.key for slot in app.home_widget_order()]
    assert order[2:4] == ["models", "days"] and ("days", False, "2/3") in app.home_widget_order()
    assert "LAST 30 DAYS" not in _draw(app)


def test_home_widgets_round_trip_through_state_with_unknown_entries():
    from opentab.persistence import state

    app = _home_app()
    app.home_widgets = [{"widget": "look", "show": False}, {"widget": "x-new", "show": True}]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "state.json")
        with patch.object(state, "state_path", lambda migrate=True: path):
            state.save_state(app)
        fresh = _home_app()
        state.apply_state(fresh, fresh.args, state.load_state(path))
    assert fresh.home_widgets == app.home_widgets
    assert ("look", False, "2/3") in fresh.home_widget_order()


def test_an_unchanged_layout_never_undoes_one_the_browser_saved():
    from opentab.persistence import state

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "state.json")
        with patch.object(state, "state_path", lambda migrate=True: path):
            first = _home_app()
            first.home_widgets = [{"widget": "look", "show": False}]
            state.save_state(first)
            tui = _home_app()
            state.apply_state(tui, tui.args, state.load_state(path))
            browser = [{"widget": "calendar", "show": True, "size": "full"}]
            state.update_home_widgets(lambda _found: browser, path)
            state.save_state(tui)  # quitting the TUI without touching Home
            assert state.load_state(path)["home_widgets"] == browser
            tui.home_widgets = [{"widget": "rhythm", "show": True, "size": "1/2"}]
            state.save_state(tui)  # a layout this window changed is still written
            assert state.load_state(path)["home_widgets"] == tui.home_widgets


def test_wrapping_counts_wide_characters_as_two_columns():
    wrapped = home_views._wrap_cells("漢" * 23 + " END", 26)
    assert all(display_width(line) <= 26 for line in wrapped)
    assert "".join(wrapped).replace(" ", "") == "漢" * 23 + "END"


def test_month_keeps_all_seven_days_and_a_click_lands_on_the_digit():
    assert home_views.WIDGET_BY_KEY["month"].min_width >= 4 * 7 + 4
    layout = home_views.home_layout(
        _opt_in_cockpit(), 120, widgets=[("now", "1/2"), ("month", "1/4"), ("look", "1/4")]
    )
    box = next(b for b in layout.boxes if b.widget == "month")
    assert box.right - box.left + 1 >= home_views.WIDGET_BY_KEY["month"].min_width
    head = next(line for line in layout.lines if "Mo" in line and "Su" in line)
    assert head  # Sunday is not cut off
    picks = [p for p in layout.picks if p.kind == "monthday"]
    assert picks and all(p.width == 3 for p in picks)  # square and both digits


def test_a_narrow_worth_a_look_wraps_alerts_and_keeps_one_cell_each():
    long = "Claude Code deletes history after 30 days: 12 sessions go this week"
    words = " ".join(f"word{i}" for i in range(40))
    alerts = (
        home_views.Outlier("note", "retention:Claude Code", long),
        home_views.Outlier("session", "s1", words),
    )
    c = dataclasses.replace(_cockpit(), outliers=alerts)
    layout = home_views.home_layout(c, 170, widgets=[("now", "1/2"), ("look", "1/4")])
    text = "\n".join(layout.lines)
    assert "12" in text and "sessions go this week" in text  # wrapped, not cut off
    cells = [item for item in layout.items if item.panel == 2]
    assert [item.kind for item in cells] == ["note", "session"]  # one cell per alert
    box = next(b for b in layout.boxes if b.panel == 2)
    inside = [line[box.left : box.right + 1] for line in layout.lines[box.top : box.bottom + 1]]
    assert sum("word" in line for line in inside) == home_views.LOOK_WRAP  # capped, then cut


def test_pack_rows_fills_rows_by_share_and_respects_minimum_widths():
    pack = home_views.pack_rows
    thirds = [("models", "1/3"), ("projects", "1/3"), ("days", "1/3")]
    assert pack(thirds, 150) == [[("models", 50), ("projects", 50), ("days", 50)]]
    assert pack([("models", "1/3"), ("look", "1/2")], 150) == [[("models", 60), ("look", 90)]]
    # 100 columns: a third (33) is under Models' minimum, so it gets a row of its own.
    assert pack([("days", "2/3"), ("models", "1/3")], 100) == [[("days", 100)], [("models", 100)]]
    # NOW and PLANS are ordinary shares: ⅔ and ⅓ of the row, and NOW alone fills it.
    assert pack([("now", "2/3"), ("plans", "1/3")], 150) == [[("now", 100), ("plans", 50)]]
    assert pack([("now", "2/3")], 150) == [[("now", 150)]]
    # Quarters: four compact panels share a wide row; a quarter under a panel's minimum
    # (Models needs 38) starts a row of its own instead.
    quarters = [("month", "1/4"), ("averages", "1/4"), ("machines", "1/4"), ("plans", "1/4")]
    assert pack(quarters, 160) == [
        [("month", 40), ("averages", 40), ("machines", 40), ("plans", 40)]
    ]
    assert pack([("now", "1/2"), ("month", "1/4"), ("plans", "1/4")], 160) == [
        [("now", 80), ("month", 40), ("plans", 40)]
    ]
    assert len(pack([("models", "1/4"), ("projects", "1/4")], 140)) == 2
    assert "1/4" not in home_views.WIDGET_BY_KEY["days"].sizes  # the chart needs the room
    assert pack([("now", "2/3"), ("plans", "1/3")], 100) == [[("now", 100)], [("plans", 100)]]


def test_picker_resizes_within_each_widgets_sizes_and_previews_it():
    app = _home_app()
    _draw(app)
    app.handle_key(None, ord("e"))
    app.handle_key(None, ord(">"))  # Now is ⅔ by default; wider is full
    assert app.home_widget_draft[0].size == "full"
    app.handle_key(None, ord("G"))
    assert app.home_widget_draft[-1].key == OPT_IN[-1]
    look = [slot.key for slot in app.home_widget_draft].index("look")
    for _ in range(len(app.home_widget_draft) - 1 - look):
        app.handle_key(None, ord("k"))
    assert app.home_widget_draft[look].key == "look"
    for size in ("1/2", "1/3", "1/4", "1/4"):  # Worth a look stops at a quarter
        app.handle_key(None, ord("<"))
        assert app.home_widget_draft[look].size == size
    for _ in range(4):
        app.handle_key(None, ord(">"))
    assert app.home_widget_draft[look].size == "full"
    look = next(b for b in app.home_layout(150, 60).boxes if b.widget == "look")
    assert (look.left, look.right) == (0, 149)  # the preview already lays it out full
    assert "‹ full ›" in _draw(app, 60, 150)
    app.handle_key(None, ord("\n"))
    assert {"widget": "look", "show": True, "size": "full"} in app.home_widgets


def test_plan_meters_draw_a_line_over_a_dim_track_and_show_any_use():
    g = home_views.HEAVY_GLYPHS
    assert home_views.track_meter(0.5, 4, g) == ("━━──", 2)
    assert home_views.track_meter(0.02, 4, g) == ("╸───", 1)  # 2% still shows a tick
    assert home_views.track_meter(0.0, 4, g) == ("────", 0)
    assert home_views.track_meter(2.0, 4, home_views.ASCII_GLYPHS) == ("====", 4)
    layout = home_views.home_layout(_cockpit(plans=_demo_plans()), 140)
    line = next(i for i, text in enumerate(layout.lines) if "PLANS" not in text and "─" in text)
    roles = {sp.role for sp in layout.spans if sp.line == line and sp.column > 100}
    assert {"bar", "dim"} <= roles or {"warn", "dim"} <= roles


class _FrameScreen(FakeScreen):
    def erase(self):
        self.cells.clear()

    def refresh(self):
        pass


def _home_app():
    today = date.today()
    rows = [
        workflow(f"s{i}", f"{(today - timedelta(days=i)).isoformat()} 10:00:00", cost=1.0 + i)
        for i in range(3)
    ]
    app = app_with(rows)
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""  # never this machine's Codex rollouts
    app.args.grok_dir = ""
    app._model_by_root = {w.id: [_model_row("anthropic/opus", w.total_cost, 100)] for w in rows}
    app._models_loaded = True  # run() loads models right after the first frame
    app.open_home()
    return app


def _draw(app, height=40, width=130):
    screen = _FrameScreen(height, width)
    with patch("curses.color_pair", return_value=0), patch("curses.curs_set"), patch(
        "opentab.sources.source_cycle", return_value=["claude"]
    ):
        app.renderer.draw(screen)
    return screen_text(screen)


class _CellScreen(_FrameScreen):
    # Like a terminal: a wide glyph covers two cells, so later writes land after it.
    def addstr(self, y, x, text, attr=0):
        for ch in text:
            self.cells[(y, x)] = ch
            if display_width(ch) == 2:
                self.cells[(y, x + 1)] = ""
            x += display_width(ch)


class _AttrScreen(_FrameScreen):
    def addstr(self, y, x, text, attr=0):
        super().addstr(y, x, text, attr)
        for i in range(len(text)):
            self.attrs[(y, x + i)] = attr


def test_a_selected_bar_row_keeps_its_bar_out_of_reverse_video():
    import curses

    app = _home_app()
    layout = app.home_layout(130, 40)
    app.home_index = next(i for i, it in enumerate(layout.items) if it.kind == "model")
    screen = _AttrScreen(40, 130)
    screen.attrs = {}
    with patch("curses.color_pair", return_value=0), patch("curses.curs_set"), patch(
        "opentab.sources.source_cycle", return_value=["claude"]
    ):
        app.renderer.draw(screen)
    lines = screen_text(screen).splitlines()
    row = next(y for y, line in enumerate(lines) if "opus" in line and "█" in line)
    bar = [x for x, ch in enumerate(lines[row]) if ch == "█"]
    assert all(not screen.attrs[(row, x)] & curses.A_REVERSE for x in bar)
    label = lines[row].index("opus")
    assert screen.attrs[(row, label)] & curses.A_REVERSE  # the label still wears it


def test_wide_titles_paint_in_cells_without_breaking_the_frame():
    rows = [workflow("w", f"{date.today().isoformat()} 08:00:00", "修复登录页面的问题", cost=2.0)]
    app = app_with(rows)
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""  # never this machine's Codex rollouts
    app.args.grok_dir = ""
    app._model_by_root = {"w": [_model_row("anthropic/opus", 2.0, 10)]}
    app._models_loaded = True
    app.open_home()
    for index in range(len(app.home_layout(128, 36).items)):  # every panel wears the border
        app.home_index = index
        screen = _CellScreen(40, 130)
        with patch("curses.color_pair", return_value=0), patch("curses.curs_set"), patch(
            "opentab.sources.source_cycle", return_value=["claude"]
        ):
            app.renderer.draw(screen)
        row = next(
            line for line in screen_text(screen).splitlines() if "修复" in line and "last:" in line
        )
        assert "修复登录页面的问题 $2.00, " in row and row.endswith("┃"), row
        assert display_width(row) <= 130


def test_home_paints_the_cockpit_with_a_short_footer():
    app = _home_app()
    text = _draw(app)
    assert "NOW" in text and "LAST 30 DAYS" in text and "WORTH A LOOK" in text
    assert "[Home]" in text and "Projects" in text  # the explorer's strip, Home first
    footer = [entry.id for entry in ot.keymap.footer_entries(app)]
    assert footer == [
        "home-enter",
        "home-close",
        "home-move",
        "home-panels",
        "home-max",
        "home-widgets",
        "home-launch",
        "trends",
        "prices",
        "home-quit",
        "help",
    ]


def test_a_day_opened_from_home_returns_with_the_cursor_kept():
    app = _home_app()
    _draw(app)
    index = next(i for i, it in enumerate(app.home_items()) if it.kind == "chartday")
    app.home_index = index
    app.handle_key(None, 10)  # steps into the chart
    assert app.home and app.home_focus == "chart"
    app.handle_key(None, 10)  # opens the picked day
    assert app.view == "zoom" and not app.home
    app.handle_key(None, 27)
    assert app.home and app.home_index == index


def test_the_last_session_opens_and_esc_comes_back_to_home():
    app = _home_app()
    _draw(app)
    assert app.home_items()[1].kind == "session"
    app.home_index = 1
    app.handle_key(None, 10)
    assert app.view == "session" and not app.home
    assert ot.keymap.BY_ID["esc"].text(app) == "back to Home"
    app.handle_key(None, 27)
    assert app.home and app.view == "browse"


def test_left_right_cross_tile_columns():
    app = _home_app()
    _draw(app)
    items = app.home_items()
    app.home_index = next(i for i, it in enumerate(items) if it.kind == "trends")
    start = items[app.home_index].column
    app.handle_key(None, ord("l"))
    right = items[app.home_index].column
    assert right > start + 30
    app.handle_key(None, ord("h"))
    assert items[app.home_index].column < right
    # Four tiles side by side share their lines: Left steps one tile at a time.
    app.home_widgets = [
        {"widget": key, "show": True, "size": "1/4"}
        for key in ("month", "tokens", "averages", "plans")
    ] + [{"widget": "now", "show": True, "size": "full"}]
    _draw(app, 40, 170)
    items = app.home_items()
    columns = sorted({it.column for it in items if it.panel in (2, 3, 4)})
    app.home_index = next(i for i, it in enumerate(items) if it.column == columns[-1])
    for want in reversed(columns[:-1]):
        app.handle_key(None, ord("h"))
        assert items[app.home_index].column == want  # never skips a tile


def test_left_and_right_step_to_the_nearest_tile_on_a_shared_line():
    app = _home_app()
    items = [
        home_views.HomeItem(5, col, 10, "trends", f"k{col}", n)
        for n, col in enumerate((2, 44, 86, 128), 1)
    ]
    app.home_index = 3
    for want in (86, 44, 2):
        app._home_hop(items, right=False)
        assert items[app.home_index].column == want  # never the leftmost in one jump
    app._home_hop(items, right=True)
    assert items[app.home_index].column == 44


def test_week_cell_opens_trends_above_home_and_closing_lands_back():
    app = _home_app()
    _draw(app)
    app.home_index = next(
        i for i, it in enumerate(app.home_items()) if it.kind == "trends" and it.key == "Weekly"
    )
    app.handle_key(None, 10)
    assert app.overlay_top == "trends" and app.trend_tabs[app.trend_tab] == "Weekly"
    app.handle_key(None, ord("q"))
    assert app.overlay_top == "home"


def test_mode_keys_leave_home_and_dot_comes_back():
    app = _home_app()
    app.handle_key(None, ord("p"))
    assert not app.home and app.browse_mode == "projects"
    app.handle_key(None, ord("."))
    assert app.home


def test_home_opens_notification_history_and_returns_to_same_selection():
    app = _home_app()
    _draw(app)
    app.handle_key(None, ord("j"))
    selection = app.home_index
    app.notify("A notification from Home")
    app.toasts.clear()  # only the history should show the message

    app.handle_key(None, ord("N"))
    assert app.toast_history
    assert "A notification from Home" in _draw(app)
    app.handle_key(None, ord("N"))
    assert not app.toast_history
    assert app.overlay_top == "home" and app.home_index == selection


def test_bang_makes_the_current_tab_the_start_tab_in_the_config_file():
    from opentab.persistence import config

    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"XDG_CONFIG_HOME": root}):
        _bang_in(config)


def _bang_in(config):
    app = _home_app()
    app.config_writable = True
    path = config.config_path()
    os.makedirs(os.path.dirname(path))
    with open(path, "w") as fh:
        fh.write("# mine\ntheme = x\n")
    app.handle_key(None, ord("!"))  # on Home, which is already the start tab
    assert "already starts on Home" in app.notice
    app.handle_key(None, ord("p"))  # the explorer, by project
    app.handle_key(None, ord("!"))
    assert app.start_view == "projects" and config.read_config()["start"] == "projects"
    app.handle_key(None, ord("."))  # back to Home, and make it the start again
    app.handle_key(None, ord("!"))
    with open(path) as fh:
        assert fh.read() == "# mine\ntheme = x\nstart = home\n"  # one line, edited
    app.config_writable = False  # demo and --no-state: this session only
    app.handle_key(None, ord("t"))
    app.handle_key(None, ord("!"))
    assert app.start_view == "time" and config.read_config()["start"] == "home"


def test_start_comes_from_the_flag_then_the_config_then_the_old_state_flag():
    from opentab.cli.main import _apply_start
    from opentab.persistence import config

    def started(flag=None, conf=None, old=True):
        with tempfile.TemporaryDirectory() as root, patch.dict(
            os.environ, {"XDG_CONFIG_HOME": root}
        ):
            if conf is not None:
                config.set_value("start", conf)
            app = app_with([])
            app.home_on_start = old
            args = ot.parse_args(["--no-state"] + (["--start", flag] if flag else []))
            warning = _apply_start(app, args, True)
            return app.start_view, app.home, app.browse_mode, warning

    assert started()[:2] == ("home", True)
    assert started(old=False)[:2] == ("last", False)
    assert started(conf="projects")[:3] == ("projects", False, "projects")
    assert started(flag="machines", conf="projects")[:3] == ("machines", False, "machines")
    view, home, _mode, warning = started(conf="nowhere")
    assert (view, home) == ("home", True) and "start = nowhere" in warning


def test_bang_saves_the_start_tab_even_when_a_launch_override_matches_it():
    from opentab.cli.main import _apply_start
    from opentab.persistence import config

    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"XDG_CONFIG_HOME": root}):
        config.set_value("start", "time")
        app = _home_app()
        _apply_start(app, ot.parse_args(["--start", "home"]), True)
        assert app.home and app.start_view == "home"
        app.handle_key(None, ord("!"))
        assert config.read_config()["start"] == "home"


def test_bang_in_demo_after_startup_does_not_write_the_config():
    from opentab.cli.main import _apply_start
    from opentab.persistence import config

    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"XDG_CONFIG_HOME": root}):
        config.set_value("start", "time")
        app = _home_app()
        _apply_start(app, ot.parse_args([]), True)
        app.store.demo = True  # switched to demo after CLI startup
        app.open_home()
        app.handle_key(None, ord("!"))
        assert app.start_view == "home" and config.read_config()["start"] == "time"
        app.store.demo = False
        app.handle_key(None, ord("!"))
        assert config.read_config()["start"] == "home"


def test_context_outlook_reads_fill_trend_and_turns_left():
    fill, trend, left = home_views.context_outlook([10_000, 20_000, 30_000, 40_000], 100_000)
    assert fill == 0.4 and trend == "↑" and left == 6
    assert home_views.context_outlook([50_000, 50_000, 50_000], 100_000)[1:] == ("→", None)
    assert home_views.context_outlook([], 100_000) == (None, "", None)


def test_month_pace_projects_the_calendar_month():
    daily = {"2026-06-01": 10.0, "2026-06-10": 20.0, "2026-05-15": 40.0}
    pace, last = home_views.month_pace(daily, date(2026, 6, 15))
    assert pace == 30.0 / 15 * 30 and last == 40.0
    assert home_views.month_pace(daily, date(2026, 6, 2))[0] is None  # too early to tell


def test_plan_gauges_read_the_limits_report_as_of_now():
    now = NOW.replace(tzinfo=None).timestamp()
    report = {
        "plans": [
            {
                "tier": "plus",
                "limits": [
                    {
                        "limit": "7d",
                        "used_pct": 50,
                        "used_pct_estimate": 62.4,
                        "resets_at": now + 3 * 86400,
                        "pace": {"hits_limit_at": now + 86400},
                    },
                    {"limit": "5h", "used_pct": 85, "resets_at": now + 1800},
                ],
            },
            {
                "tier": "claude_max_5x",
                "limits": [{"limit": "7d", "used_pct": 90, "resets_at": now - 1}],
            },
        ]
    }
    plus, max_plan = home_views.plan_gauges(report, now)
    assert (plus.name, plus.week, plus.week_approx, plus.week_reset) == ("Plus", 62.4, True, "3d")
    assert plus.short == 85 and plus.short_reset == "30m" and plus.runs_out
    assert max_plan.name == "Max" and max_plan.week is None and max_plan.week_reset == "reset"
    assert home_views.plan_gauges(None, now) == ()


def test_a_narrow_now_keeps_context_and_activity_over_the_model_name():
    run = _session("run", "2026-06-20 14:59:30", 12.0, "refactor the parser")
    live = home_views.LiveSession(run, 0.91, model="anthropic/opus", turns=42, turns_left=3)
    for width in (*range(80, 141), 220):  # every width the two-column layout takes
        layout = home_views.home_layout(_cockpit(live=(live,), plans=_demo_plans()), width)
        row = next(line for line in layout.lines if "●" in line)
        assert "91%" in row and "~3t" in row and "working" in row, (width, row)
        assert ("opus" in row) == (width >= 220), (width, row)  # the first thing to go


def test_cockpit_alerts_cover_context_plans_cache_pace_and_retention():
    live = home_views.LiveSession(
        _session("run", "2026-06-20 14:55:00", 4.0, "fix"), 0.9, turns_left=3
    )
    plan = home_views.PlanGauge("Plus", 70.0, False, "3d", 85.0, "30m", "")
    alerts = home_views.cockpit_alerts(
        [live],
        [plan],
        today=TODAY,
        cache_hit=0.6,
        cache_usual=0.9,
        cache_prompt=1_000_000,
        pace=200.0,
        last_month=100.0,
        retention=[("Claude Code", 30, 4)],
    )
    texts = [a.text for a in alerts]
    assert texts[0] == "context 90%, full in ~3 turns · fix"
    assert texts[1] == "Plus 5h window at 85%, resets in 30m"
    assert texts[2] == "Claude Code deletes history after 30 days: 4 sessions go this week"
    assert texts[3] == "cache hit 60% today, usually 90%"
    assert texts[4].startswith("on pace for $200.00 this month, 2.0×")
    quiet = home_views.cockpit_alerts([], [], today=TODAY, cache_hit=0.9, cache_usual=0.92)
    assert quiet == []


def test_typical_session_ignores_crumbs_and_caps_the_ratio():
    crumbs = [
        _session(f"c{i}", f"{(TODAY - timedelta(days=10)).isoformat()} 10:00:00", 0.01)
        for i in range(9)
    ]
    real = [
        _session(f"r{i}", f"{(TODAY - timedelta(days=12)).isoformat()} 10:00:00", 1.0)
        for i in range(5)
    ]
    big = _session("big", f"{TODAY.isoformat()} 09:00:00", 50.0, "huge")
    found = home_views.find_outliers(crumbs + real + [big], {}, TODAY)
    assert found[0].text.startswith("$50.00 session, >20× typical")


def test_tab_steps_through_panels_and_wraps():
    app = _home_app()
    _draw(app)
    panels = sorted({it.panel for it in app.home_items()})  # empty panels are skipped
    app.handle_key(None, ord("1"))
    seen = [app.home_selected().panel]
    for _ in range(len(panels) - 1):
        app.handle_key(None, 9)  # Tab
        seen.append(app.home_selected().panel)
    assert seen == panels
    app.handle_key(None, 9)
    assert app.home_selected().panel == panels[0]  # wraps
    app.handle_key(None, ot.curses.KEY_BTAB)
    assert app.home_selected().panel == panels[-1]


def _demo_plans():
    return home_views.plan_gauges(home_views.demo_plans_report(NOW.timestamp()), NOW.timestamp())


def test_reset_countdowns_read_to_the_minute():
    now = NOW.timestamp()
    cases = {
        None: "",
        now - 1: "reset",
        now + 59: "0m",
        now + 42 * 60 + 30: "42m",
        now + 2 * 3600 + 14 * 60: "2h14m",
        now + 3600 + 5 * 60: "1h05m",
        now + 3 * 86400 + 5 * 3600 + 59: "3d5h",
        now + 3 * 86400: "3d",
    }
    for epoch, want in cases.items():
        assert home_views._countdown(epoch, now) == want, (epoch, want)
    report = {
        "plans": [
            {"tier": "plus", "limits": [{"limit": "5h", "used_pct": 9, "resets_at": now + 8040}]}
        ]
    }
    assert home_views.plan_gauges(report, now)[0].short_reset == "2h14m"  # what the meter shows


def test_plan_labels_name_the_vendor_and_the_tier():
    now = NOW.timestamp()
    report = {
        "plans": [
            {"vendor": "ChatGPT", "tier": "plus", "limits": [{"limit": "5h", "used_pct": 8}]},
            {
                "vendor": "Claude",
                "tier": "claude_pro",
                "observed_at": now - 600,
                "limits": [{"limit": "7d", "used_pct": 43, "resets_at": now + 3 * 86400}],
            },
        ]
    }
    chatgpt, claude = home_views.plan_gauges(report, now)
    assert (chatgpt.label, claude.label) == ("ChatGPT Plus", "Claude Pro")
    assert claude.observed == "10m ago" and claude.week == 43 and claude.week_reset == "3d"


def test_plans_get_their_own_panel_beside_now():
    layout = home_views.home_layout(_cockpit(plans=_demo_plans()), 140)
    text = "\n".join(layout.lines)
    assert "[1] NOW" in text and "[2] PLANS" in text
    top = layout.lines[0]
    assert top.index("[2] PLANS") > top.index("[1] NOW")  # side by side, not stacked
    assert "ChatGPT Plus" in text and "~ 74%" in text and " 38%" in text and "runs out" in text
    assert any(item.panel == 2 for item in layout.items)
    assert all(len(line) == 140 for line in layout.lines)
    plain = home_views.home_layout(_cockpit(), 140)
    assert "PLANS" not in "\n".join(plain.lines)  # no plan data, no empty panel


def test_estimated_cockpit_marks_every_dollar_with_a_tilde():
    layout = home_views.home_layout(_cockpit(estimated=True), 140)
    text = "\n".join(layout.lines)
    assert "API-equivalent estimates" in text
    assert "~$6.00" in text and "~$14.00" in text and "~$30.00" in text
    assert " $6.00" not in text.replace("~$6.00", "")


def test_layout_numbers_the_panels_and_hints_every_cell():
    layout = home_views.home_layout(
        _cockpit(plans=_demo_plans()), 140, keys={"select": "Enter", "days": "h/l"}
    )
    text = "\n".join(layout.lines)
    for n, widget in enumerate((w for w in home_views.WIDGETS if w.default_show), 1):
        assert f"[{n}] {widget.name}" in text
    assert {item.panel for item in layout.items} >= {1, 2, 3, 4, 5}
    assert all(item.hint.startswith("Enter") for item in layout.items)
    day = next(item for item in layout.items if item.kind == "chartday")
    assert day.panel == 3 and day.key == TODAY.isoformat() and "steps into the chart" in day.hint
    inside = home_views.home_layout(
        _cockpit(plans=_demo_plans(), focus="chart"), 140, keys={"select": "Enter", "days": "h/l"}
    )
    day = next(item for item in inside.items if item.kind == "chartday")
    assert "h/l walk the days" in day.hint and "leaves the chart" in day.hint


def test_panel_keys_jump_and_h_l_walk_the_chart_days():
    app = _home_app()
    _draw(app)
    app.handle_key(None, ord("2"))  # no plan data: the chart is 2
    assert app.home_selected().panel == 2 and app.home_selected().kind == "chartday"
    app.handle_key(None, ord("h"))  # not stepped in: h hops, the chart keeps today
    assert app.home_chart_day == home_views.CHART_DAYS - 1
    app.handle_key(None, ord("2"))
    app.handle_key(None, 10)  # step into the chart
    app.handle_key(None, ord("h"))
    app.handle_key(None, ord("h"))
    assert app.home_selected().key == (date.today() - timedelta(days=2)).isoformat()
    app.handle_key(None, ord("1"))
    assert app.home_selected().panel == 1
    assert "› Enter opens" in _draw(app)


def test_home_switches_to_estimates_only_when_nothing_is_recorded():
    app = _home_app()
    app.show_api_prices = False  # recorded mode: what a subscription user sees by default
    for w in app.loaded:
        w.real_total_cost, w.api_total_cost = 0.0, 5.0
    assert app._home_estimated(app.all_workflows)
    app._home_cache = None
    assert app.home_cockpit().estimated and app.home_cockpit().today == 5.0
    for w in app.loaded:
        w.real_total_cost = 4.0
    assert not app._home_estimated(app.all_workflows)
    app.show_api_prices = True  # `$` is the user's own choice; Home never doubles it
    for w in app.loaded:
        w.real_total_cost = 0.0
    assert not app._home_estimated(app.all_workflows)
    demo = _home_app()
    demo.store.demo = True
    try:
        report = demo.home_plans_report()
        assert report is demo.home_plans_report()  # cached: the cockpit memo stays warm
    finally:
        demo.store.demo = False


def test_layout_reports_each_panel_box_for_the_active_border():
    layout = home_views.home_layout(_cockpit(plans=_demo_plans()), 140)
    boxes = {box.panel: box for box in layout.boxes}
    assert set(boxes) == set(range(1, 10))
    now, plans = boxes[1], boxes[2]
    assert now.top == plans.top and now.right + 1 == plans.left  # side by side
    for box in boxes.values():
        assert layout.lines[box.top][box.left] == "┏" and layout.lines[box.bottom][box.right] == "┛"


def test_plan_notes_name_their_own_source_and_fresh_reads_say_just_now():
    now = NOW.timestamp()
    report = {
        "plans": [
            {
                "vendor": "Claude",
                "tier": "claude_pro",
                "observed_at": now - 5,
                "limits": [{"limit": "5h", "used_pct": 35}],
            },
        ]
    }
    (claude,) = home_views.plan_gauges(report, now)
    assert claude.observed == "just now"
    layout = home_views.home_layout(_cockpit(plans=(claude,)), 140)
    cell = next(item for item in layout.items if item.panel == 2)
    assert cell.key == "plan:Claude"
    assert "Codex" not in home_views.plan_source_note(cell.key)
    assert "Codex" in home_views.plan_source_note("plan:ChatGPT")
    assert "Claude Pro · read just now" in "\n".join(layout.lines)


def test_today_line_fits_a_narrow_now_tile():
    layout = home_views.home_layout(_cockpit(plans=_demo_plans(), burn=24.02, cache_hit=0.99), 110)
    line = next(line for line in layout.lines if "today" in line and "usual" in line)
    now_box = next(box for box in layout.boxes if box.panel == 1)
    inside = line[now_box.left : now_box.right + 1]
    assert "cache" in inside or "/h" in inside  # shortened, not cut mid-word
    assert inside.rstrip().endswith("┃")


def test_activity_says_working_then_idle():
    s = _session("a", "2026-06-20 14:59:10")
    assert home_views.activity(s, NOW) == "working"
    s = _session("b", "2026-06-20 14:52:00")
    assert home_views.activity(s, NOW) == "idle 8m"


def test_old_plan_readings_are_marked_stale_and_dimmed():
    now = NOW.timestamp()
    report = {
        "plans": [
            {
                "vendor": "Claude",
                "tier": "claude_pro",
                "observed_at": now - 3 * 3600,
                "limits": [{"limit": "7d", "used_pct": 43, "resets_at": now + 86400}],
            }
        ]
    }
    (plan,) = home_views.plan_gauges(report, now)
    assert plan.stale and plan.observed == "3h ago"
    layout = home_views.home_layout(_cockpit(plans=(plan,)), 140)
    assert "Claude Pro · read 3h ago · stale" in "\n".join(layout.lines)
    week_line = next(i for i, line in enumerate(layout.lines) if "week" in line and "43%" in line)
    assert all(sp.role != "bar" for sp in layout.spans if sp.line == week_line and sp.column > 100)


def test_home_reloads_quietly_on_idle_ticks_and_backs_off_when_slow():
    app = _home_app()
    calls = []
    app.reload = lambda quiet=False: calls.append(quiet)
    app._home_tick()  # first tick only marks the snapshot time
    assert calls == []
    app._home_refreshed -= app.HOME_REFRESH_S + 1
    app._home_tick()
    assert calls == [True] and app._home_refresh_every == app.HOME_REFRESH_S
    app.help = True  # a pager on top: no refresh under it
    app._home_refreshed -= app.HOME_REFRESH_S + 1
    app._home_tick()
    assert calls == [True]
    app.help = False
    import time as _time

    app.reload = lambda quiet=False: _time.sleep(app.HOME_REFRESH_BUDGET_S + 0.05)
    app._home_tick()
    assert app._home_refresh_every == app.HOME_REFRESH_SLOW_S
    assert app._input_timeout_ms() == app.HOME_TICK_MS


def _limits_app(logins=None, **choices):
    from opentab.persistence import state

    app = _home_app()
    app.args.no_state = False
    app.allow_usage_prompt = True
    app._usage_logins = {"claude": "claude_pro"} if logins is None else logins
    # The worker's state file outlives a test: start every provider unanswered.
    data, _readable = state.read_state()
    for key in (*state.USAGE_KEYS.values(), state.USAGE_ASK_KEY):
        data.pop(key, None)
    state._write_state(data, state.state_path())
    for provider, choice in choices.items():
        state.update_usage(choice, (provider,))
    app._usage_choices = None
    return app


def test_home_asks_each_unanswered_login_once_and_later_snoozes():
    from opentab.persistence import state

    state.update_usage("later", (), now=0)  # an expired snooze: due again
    app = _limits_app({"claude": "claude_pro", "codex": "plus"}, claude="on")
    app.maybe_prompt_plan_limits()
    assert app.usage_prompt == ("codex",)  # Claude was already answered
    text = _draw(app)
    assert "Show your plan limits?" in text and "Remind me later" in text
    assert "ChatGPT · Codex's login" in text and "Claude Code's login" not in text
    app.handle_key(None, ord("x"))  # a stray key never answers a credential opt-in
    assert app.usage_prompt
    app.handle_key(None, 27)  # Esc = remind me later
    assert not app.usage_prompt and state.read_usage_choices()["codex"] is None
    assert not state.usage_ask_due()
    app.maybe_prompt_plan_limits()
    assert not app.usage_prompt  # once per run, and snoozed anyway


def test_the_limits_prompt_shows_every_disclosure_on_an_80x20_terminal():
    app = _limits_app(
        {"claude": "claude_pro", "codex": "plus", "copilot": "copilot", "grok": "grok"}
    )
    app.usage_prompt = ("claude", "codex", "copilot", "grok")
    text = _draw(app, height=20, width=80)
    for needle in (
        "api.anthropic.com/api/oauth/usage",
        "chatgpt.com/backend-api/wham/usage",
        "api.github.com/copilot_internal/user",
        "cli-chat-proxy.grok.com/v1/billing",
        "never stored",
        "credit counts are kept",
        "Off anytime with a on Home",
        "every 5 min",
        "Turn on",
        "No thanks",
    ):
        assert needle in text, needle


def test_turning_limits_on_reads_in_the_background_and_a_turns_them_off():
    from opentab.persistence import state

    app = _limits_app({"claude": "claude_pro", "codex": "plus"}, claude="off", codex="off")
    assert "a shows its limits" in _draw(app)
    app.handle_key(None, ord("a"))
    assert app.usage_prompt == ("claude", "codex")
    calls = []
    with patch("opentab.api.claude_usage.refresh", lambda **_k: calls.append("claude")), patch(
        "opentab.api.codex_usage.refresh", lambda **_k: calls.append("codex")
    ), patch("opentab.api.claude_usage.due", lambda **_k: True), patch(
        "opentab.api.codex_usage.due", lambda **_k: True
    ):
        app.handle_key(None, ord("y"))
        app._usage_job.join(2)
        app._usage_job_poll()
    assert calls == ["claude", "codex"] and app._usage_job is None
    assert state.read_usage_choices() == {
        "claude": True,
        "codex": True,
        "copilot": None,
        "grok": None,
    }
    app.handle_key(None, ord("a"))
    assert state.read_usage_choices() == {
        "claude": False,
        "codex": False,
        "copilot": None,
        "grok": None,
    }
    assert not app.usage_prompt


def test_a_queued_read_stops_once_demo_or_off_lands_mid_job():
    from opentab.persistence import state

    for flip in ("off", "demo"):
        app = _limits_app({"claude": "claude_pro", "codex": "plus"}, claude="on", codex="on")
        calls = []

        def claude(app=app, flip=flip, calls=calls, **_k):
            calls.append("claude")
            if flip == "off":
                state.update_usage("off", ("codex",))  # say, from another OpenTab
            else:
                app.store.demo = True

        with patch("opentab.api.claude_usage.refresh", claude), patch(
            "opentab.api.codex_usage.refresh", lambda calls=calls, **_k: calls.append("codex")
        ), patch("opentab.api.claude_usage.due", lambda **_k: True), patch(
            "opentab.api.codex_usage.due", lambda **_k: True
        ):
            app.refresh_plan_limits(manual=True)
            app._usage_job.join(2)
        assert calls == ["claude"], (flip, calls)


def test_off_from_another_instance_stops_this_ones_reads():
    from opentab.persistence import state

    app = _limits_app(claude="on")
    assert app.usage_on("claude")  # cached
    state.update_usage("off", ("claude",))
    with patch("opentab.api.claude_usage.refresh", side_effect=AssertionError), patch(
        "opentab.api.claude_usage.due", lambda **_k: True
    ):
        app.refresh_plan_limits()
    assert app._usage_job is None and not app.usage_on("claude")


def test_demo_never_reads_the_login_files():
    app = _home_app()
    app.args.no_state = False
    app.store.demo = True
    read = []
    with patch("opentab.api.claude_usage.claude_tier", lambda: read.append(1)), patch(
        "opentab.api.codex_usage.chatgpt_plan", lambda: read.append(1)
    ):
        assert app.usage_logins() == {}
        ot.keymap.BY_ID["home-limits"].text(app)  # the help line asks too
    assert read == []


def test_limits_never_fetch_when_off_and_show_a_line_to_turn_them_on():
    app = _limits_app(claude="off")
    with patch("opentab.api.claude_usage.refresh", side_effect=AssertionError):
        app.refresh_plan_limits(manual=True)
        app._home_tick()
    assert app._usage_job is None and "Claude  a shows its limits" in _draw(app)


def test_home_hides_copilot_without_a_meter_before_and_after_background_refresh():
    from opentab.api import copilot_usage
    from opentab.persistence import plan_readings

    app = _limits_app({"copilot": "copilot"}, copilot="on")
    refresh = copilot_usage.refresh
    fake = functools.partial(
        refresh, login_reader=lambda: ("github.com", "t"), fetcher=lambda _l: {}
    )
    with patch.object(plan_readings, "latest_copilot_reading", return_value=None), patch.object(
        copilot_usage, "due", return_value=True
    ), patch.object(copilot_usage, "refresh", fake), patch.object(app, "notify") as notify:
        assert "Copilot" not in _draw(app)
        app.refresh_plan_limits()
        app._usage_job.join(2)
        assert "Copilot" not in _draw(app)
        app._usage_job_poll()
        notify.assert_not_called()
        assert "Copilot" not in _draw(app)


def test_the_newer_chatgpt_reading_wins_between_rollout_and_endpoint():
    app = _limits_app({})
    app.args.codex_dir = "/nowhere"
    rollout = {
        "vendor": "ChatGPT",
        "tier": "plus",
        "limits": [],
        "observed_at": "2026-06-20T10:00:00Z",
    }
    endpoint = {"vendor": "ChatGPT", "tier": "plus", "limits": [], "observed_at": 1781953200.0}
    with patch(
        "opentab.stores.codex.latest_codex_rate_limits", lambda _d: {"plans": [rollout]}
    ), patch("opentab.persistence.plan_readings.latest_codex_reading", lambda: endpoint), patch(
        "opentab.persistence.plan_readings.latest_claude_reading", lambda: None
    ):
        app._home_plans_cache = None
        assert app.home_plans_report()["plans"] == [endpoint]  # 11:00Z beats 10:00Z


def test_a_stale_meter_with_live_limits_off_says_how_to_read_it_live():
    app = _limits_app({"codex": "plus"}, codex="off")
    app.args.codex_dir = "/nowhere"
    old = {
        "vendor": "ChatGPT",
        "tier": "plus",
        "limits": [{"limit": "5h", "used_pct": 8.0, "resets_at": None}],
        "observed_at": 1.0,
    }
    with patch("opentab.stores.codex.latest_codex_rate_limits", lambda _d: {"plans": [old]}):
        app._home_plans_cache = None
        assert "a reads it live" in _draw(app)
        app.reload = lambda quiet=False: None
        app.handle_key(None, ord("r"))
    assert any("ChatGPT only moves when Codex runs" in t.text for t in app.toasts)


def test_home_opens_on_today_and_enter_lands_in_the_explorer():
    app = _home_app()
    _draw(app)
    assert app.home_index == 0 and app.home_selected().kind == "explorer"
    app.handle_key(None, 10)
    assert not app.home and app.view == "browse"  # the old main view, not a drill


def test_today_lands_on_the_time_explorer_whatever_home_was_opened_over():
    app = _home_app()
    _draw(app)
    app.home_index = next(
        i for i, it in enumerate(app.home_layout(128, 36).items) if it.kind == "session"
    )
    app.handle_key(None, 10)
    assert app.view == "session" and not app.home
    app.handle_key(None, ord("."))  # Home over the open session
    assert app.home
    app.home_index = 0
    app.handle_key(None, 10)
    assert (app.home, app.view, app.browse_mode) == (False, "browse", "time")
    app.set_browse_mode("projects")
    app.open_home()
    app.home_index = 0
    app.handle_key(None, 10)
    assert (app.home, app.view, app.browse_mode) == (False, "browse", "time")
    assert app.panel_days[app.day_index].day == date.today().isoformat()


def test_esc_climbs_from_the_explorer_to_home_and_stops_there():
    app = _home_app()
    _draw(app)
    app.handle_key(None, 27)  # Esc on Home: the top, nothing above it
    assert app.home
    app.handle_key(None, 10)  # Enter on today: down to the explorer
    assert not app.home and app.view == "browse"
    assert ot.keymap.BY_ID["esc"].text(app) == "up to Home"
    app.handle_key(None, 27)
    assert app.home
    app.home = False
    app.start_view = "time"  # starting in the explorer makes it the top
    app.handle_key(None, 27)
    assert not app.home and app.view == "browse"


def test_a_maximised_panel_fills_home_with_every_row_and_keeps_its_number():
    projects = tuple((f"/tmp/work/a-long-project-name-{i:02d}", 30.0 - i) for i in range(20))
    c = _cockpit(projects=projects)
    keys = {"maximize": "+"}
    grid = home_views.home_layout(c, 150, keys=keys, height=40)
    assert sum(it.kind == "project" for it in grid.items) < 20  # the tile caps its list
    zoomed = home_views.home_layout(c, 150, keys=keys, height=40, zoom="projects")
    text = "\n".join(zoomed.lines)
    (box,) = zoomed.boxes
    assert (box.left, box.right, box.widget) == (0, 149, "projects")
    number = home_views.shown_widgets(c).index("projects") + 1
    assert f"[{number}] PROJECTS" in text and "maximised · + restores" in text
    assert "NOW" not in text and "MODELS" not in text
    assert sum(it.kind == "project" for it in zoomed.items) == 20  # uncapped
    assert "a-long-project-name-19" in text  # names get the full width's room
    chart = home_views.home_layout(c, 150, keys=keys, height=40, zoom="days")
    assert len(chart.lines) == 40  # the chart grows to the screen's height
    assert home_views.home_layout(c, 150, height=40, zoom="plans").lines == (
        home_views.home_layout(c, 150, height=40).lines
    )  # a widget that isn't showing leaves the grid


def test_plus_maximises_the_selected_panel_and_esc_or_plus_restores_it():
    app = _home_app()
    _draw(app)
    shown = app.home_shown_widgets()
    models = shown.index("models") + 1
    app.handle_key(None, ord(str(models)))
    selected = app.home_selected()
    app.handle_key(None, ord("+"))
    assert app.home_zoom == "models"
    text = _draw(app)
    assert f"[{models}] MODELS · " in text and "maximised" in text and "[1] NOW" not in text
    assert app.home_selected().key == selected.key  # the same cell stays selected
    app.handle_key(None, ord("1"))  # a panel key swaps which panel is maximised
    assert app.home_zoom == "now"
    app.handle_key(None, 9)  # Tab steps on to the next panel, still maximised
    assert app.home_zoom == shown[1]
    app.handle_key(None, ord(str(models)))
    app.handle_key(None, 27)  # Esc
    assert app.home_zoom is None and app.home
    assert "[1] NOW" in _draw(app)
    assert app.home_selected().panel == models  # back on the panel that was maximised
    app.handle_key(None, ord("+"))
    app.handle_key(None, ord("+"))
    assert app.home_zoom is None
    app.handle_key(None, ord("+"))
    app.handle_key(None, ord("e"))  # the picker edits, and previews, the grid
    assert app.home_zoom is None and app.home_widget_menu


def test_the_chart_reads_against_a_scale_and_labels_bars_that_fit():
    cm = home_views.compact_money
    assert [cm(v) for v in (0, 0.4, 7.2, 705.4, 1234, 12345)] == [
        "0",
        ".4",
        "7",
        "705",
        "1.2k",
        "12k",
    ]
    assert cm(1234, 3) == "1k"  # a narrow bar takes the shorter form
    spark = tuple(float(v) for v in [12, 40, 3, 88, 0] * 5 + [25, 31, 140, 705, 60])
    c = _cockpit(spark=spark, usual_day=120.0, chart_day=27)

    def chart(width):
        lines = home_views.home_layout(c, width, widgets=[("days", "full")]).lines
        top = next(i for i, line in enumerate(lines) if "LAST 30 DAYS" in line)
        return lines[top + 1 : top + 1 + home_views.CHART_ROWS]

    small = chart(80)
    assert small[0].rstrip(" ┃").endswith("$705")  # the peak tops the scale
    assert any(line.rstrip(" ┃").endswith("$120") for line in small)  # the usual line
    assert "140" in "".join(small) and "88" not in "".join(small)  # only the cursor's bar
    wide = "".join(chart(200))
    assert all(f" {v} " in wide for v in ("12", "40", "88", "140", "705"))  # every bar


def test_home_is_the_first_tab_of_the_explorers_strip():
    app = _home_app()
    lines = _draw(app, 30, 130).splitlines()
    assert "sessions cost" in lines[1]  # the explorer's own header
    assert "[Home]  Time   Projects" in lines[3]
    footer = [entry.id for entry in ot.keymap.footer_entries(app)]
    assert footer[:2] == ["home-enter", "home-close"]  # survives a narrow terminal
    # A real click on "Time" in the strip, through the mouse path Home owns.
    _kind, y, x0, _x1, _index = next(
        r for r in app.renderer.regions if r[:1] == ("modetab",) and r[4] == 1
    )
    click = (0, x0 + app.renderer.ox, y + app.renderer.oy, 0, ot.curses.BUTTON1_CLICKED)
    with patch.object(ot.curses, "getmouse", return_value=click):
        assert app.handle_mouse()
    assert not app.home and app.browse_mode == "time"
    app.open_home()
    _draw(app, 30, 130)
    app._apply_click(("modetab", 2), False)  # Projects
    assert not app.home and app.browse_mode == "projects"
    lines = _draw(app, 30, 130).splitlines()
    assert " Home   Time  [Projects]" in lines[3]  # Home stays one click away
    app._apply_click(("modetab", 0), False)
    assert app.home


def test_a_click_while_the_e_picker_is_open_cancels_it_instead_of_reaching_home():
    app = _home_app()
    _draw(app, 30, 130)
    app.handle_key(None, ord("e"))
    app.handle_key(None, ord("j"))
    app.handle_key(None, ord(" "))  # an unsaved toggle in the draft
    _kind, y, x0, _x1, _index = next(
        r for r in app.renderer.regions if r[:1] == ("modetab",) and r[4] == 1
    )
    click = (0, x0 + app.renderer.ox, y + app.renderer.oy, 0, ot.curses.BUTTON1_CLICKED)
    with patch.object(ot.curses, "getmouse", return_value=click):
        assert app.handle_mouse()
    # The Time tab under the picker was not clicked through; the draft was dropped.
    assert app.home and not app.home_widget_menu and app.home_widgets == []


def test_a_click_cancelling_the_picker_restores_the_clamped_cursor_too():
    app = _home_app()
    _draw(app, 30, 130)
    app.home_index = before = len(app.home_items()) - 1
    app.handle_key(None, ord("e"))
    for _ in range(3):
        app.handle_key(None, ord("j"))
        app.handle_key(None, ord(" "))
    _draw(app, 30, 130)
    with patch.object(ot.curses, "getmouse", return_value=(0, 0, 0, 0, ot.curses.BUTTON1_CLICKED)):
        app.handle_mouse()
    assert not app.home_widget_menu and app.home_index == before


def test_a_long_range_label_stays_inside_its_panel_header():
    cockpit = _cockpit(range_label="since 2026-01-01 until 2026-12-03")
    for width in (80, 120, 140):
        layout = home_views.home_layout(cockpit, width)
        assert all(display_width(line) <= width for line in layout.lines), width


def test_home_help_names_the_remapped_keys_not_the_defaults():
    app = _home_app()
    app.keymap = ot.tui.bindings.Keymap(
        {
            ("home", "left"): ["a"],
            ("home", "right"): ["d"],
            ("home", "next_panel"): ["n"],
            ("home", "prev_panel"): [],
            ("home", "restore"): ["x"],
        }
    )
    app.home_zoom = "now"
    text = {k.id: k.text(app) for k in ot.tui.keymap.KEYS if k.id.startswith("home-")}
    assert text["home-move"].endswith("; a / d cross tile columns")
    assert text["home-panels"].endswith("; n step through them")
    assert text["home-max"] == "back to every panel (x too)"
    app.keymap = ot.tui.bindings.Keymap({("home", "restore"): []})
    home_max = next(k for k in ot.tui.keymap.KEYS if k.id == "home-max")
    assert home_max.text(app) == "back to every panel"


def test_a_turns_every_login_off_when_only_some_are_on():
    from opentab.persistence import state

    app = _limits_app({"claude": "claude_pro", "codex": "plus"}, claude="on", codex="off")
    app.handle_key(None, ord("a"))  # Claude is on: the off switch, not a Codex prompt
    assert not app.usage_prompt
    assert state.read_usage_choices()["claude"] is False
    app.handle_key(None, ord("a"))  # all off now: offer both
    assert app.usage_prompt == ("claude", "codex")


def test_off_or_demo_while_the_login_is_read_sends_and_keeps_nothing():
    from opentab.api import claude_usage
    from opentab.persistence import plan_readings, state

    for flip in ("off", "demo"):
        app = _limits_app({"claude": "claude_pro"}, claude="on")
        sent = []

        def token(app=app, flip=flip):  # the Keychain answers after the user moved on
            if flip == "off":
                state.update_usage("off", ("claude",))
            else:
                app.store.demo = True
            return "sk-test"

        before = plan_readings.last_attempt(None, "claude")
        real = claude_usage.refresh  # its readers are bound defaults: hand ours in
        fake = functools.partial(
            real, token_reader=token, fetcher=lambda t, sent=sent: sent.append(t) or {}
        )
        with patch.object(claude_usage, "refresh", fake), patch.object(
            claude_usage, "due", lambda **_k: True
        ):
            app.refresh_plan_limits(manual=True)
            app._usage_job.join(2)
        assert sent == [], flip
        assert plan_readings.last_attempt(None, "claude") == before, flip  # nothing kept


def test_a_turns_off_a_provider_that_is_on_without_a_detected_login():
    from opentab.persistence import state

    # Codex was turned on earlier; its login was missing when detection ran.
    app = _limits_app({"claude": "claude_pro"}, claude="on", codex="on")
    app.handle_key(None, ord("a"))
    assert state.read_usage_choices()["codex"] is False and not app.usage_any_on()


def test_malformed_saved_panels_are_skipped_not_a_crash():
    saved = [{"widget": [], "show": True}, {"widget": {"x": 1}, "show": True}, "junk"]
    order = home_views.widget_order(saved)
    assert sorted(slot.key for slot in order) == sorted(w.key for w in home_views.WIDGETS)
    kept = home_views.save_widget_order(order, saved)
    assert kept[-3:] == saved  # unknown entries survive untouched


def test_home_help_for_enter_explorer_and_limits_follows_keys_and_state():
    app = _limits_app({"claude": "claude_pro", "codex": "plus"}, claude="on", codex="off")
    app.keymap = ot.tui.bindings.Keymap({("main", "back"): ["z"], ("home", "select"): ["o"]})
    text = {k.id: k.text(app) for k in ot.tui.keymap.KEYS if k.id.startswith("home-")}
    assert text["home-enter"].endswith("— z comes back here")
    assert text["home-close"] == "the full explorer (o on today goes there too)"
    assert text["home-limits"] == "stop reading live plan limits"  # a turns Claude off


def test_a_turns_limits_off_even_when_no_login_was_detected():
    from opentab.persistence import state

    app = _limits_app({}, claude="on")  # on from before; no login found this start
    app.handle_key(None, ord("a"))
    assert state.read_usage_choices()["claude"] is False and not app.usage_prompt


def test_saving_the_picker_keeps_fields_a_newer_version_wrote():
    saved = [{"widget": "days", "show": True, "size": "2/3", "min_rows": 8}]
    order = home_views.widget_order(saved)
    kept = home_views.save_widget_order(order, saved)
    days = next(e for e in kept if e["widget"] == "days")
    assert days["min_rows"] == 8 and days["size"] == "2/3"


def test_esc_on_the_picker_puts_back_a_cursor_the_preview_clamped():
    app = _home_app()
    _draw(app, 40, 130)
    app.home_index = len(app.home_items()) - 1  # the last cell of the full grid
    before = app.home_index
    app.handle_key(None, ord("e"))
    for _ in range(3):  # hide panels so the preview has fewer cells
        app.handle_key(None, ord("j"))
        app.handle_key(None, ord(" "))
    _draw(app, 40, 130)
    app.handle_key(None, 27)
    assert app.home_index == before


def test_today_at_exact_midnight_lays_out():
    now = datetime(2026, 12, 3, 0, 0, 0)
    lane = home_views.Lane(_session("m", now), (now.timestamp(),))
    home_views.home_layout(_cockpit(now=now, lanes=(lane,)), 120)  # no ZeroDivisionError


def test_the_chart_cursor_on_the_oldest_days_never_splices_the_date():
    for day in (0, 1, 2):
        layout = home_views.home_layout(_cockpit(chart_day=day), 80)
        axis = next(line for line in layout.lines if "▲" in line)
        mark = axis.index("▲")
        first = (NOW.date() - timedelta(days=29)).strftime("%m-%d")
        # Left of ▲ stands the whole start date or none of it; ▲ never splits it.
        assert re.sub(r"[^0-9-]", "", axis[:mark]) in ("", first), (day, axis)
        assert (first in axis) == (day >= 2), (day, axis)  # day 2: "mm-dd▲" fits


def test_a_shortened_title_colours_only_its_own_tile():
    cockpit = _cockpit(range_label="since 2024-01-01 until 2026-12-03")
    layout = home_views.home_layout(cockpit, 120)
    boxes = {b.panel: b for b in layout.boxes}
    for span in (s for s in layout.spans if s.role == "title"):
        box = next(b for b in boxes.values() if b.top == span.line and b.left + 3 == span.column)
        assert span.column + span.length <= box.right, span


def test_a_five_hour_only_plan_stays_in_plans_after_its_reset():
    now = NOW.timestamp()
    report = {
        "plans": [
            {"tier": "plus", "limits": [{"limit": "5h", "used_pct": 40, "resets_at": now - 60}]}
        ]
    }
    (gauge,) = home_views.plan_gauges(report, now)
    layout = home_views.home_layout(_cockpit(plans=(gauge,)), 140)
    assert any("PLANS" in line for line in layout.lines)


def test_one_session_in_three_panels_keeps_the_cell_the_cursor_was_on():
    app = _home_app()
    lane_item = home_views.HomeItem(5, 2, 10, "session", "s1", panel=3)
    now_item = home_views.HomeItem(2, 2, 10, "session", "s1", panel=1)
    items = (now_item, lane_item)
    with patch.object(app, "home_items", return_value=items):
        app.home_index = 1  # the TODAY lane, not the NOW row
        app.set_home_zoom(None)
    assert app.home_index == 1


def test_a_bad_start_line_ranks_below_every_other_startup_notice():
    from opentab.cli.main import _start_notice

    for notes_ok, other, queued, shown in (
        (True, False, "", True),
        (False, False, "", False),  # notes loss wins
        (True, True, "", False),  # a fleet or --goto hint wins
        (True, False, "keymap: bad line", False),  # something else already queued
    ):
        app = _home_app()
        app.notice = ""
        if queued:
            app.notify(queued, "error")
        _start_notice(app, "config: start = nowhere", notes_ok=notes_ok, other_hint=other)
        assert ("start = nowhere" in app.notice) == shown, (notes_ok, other, queued)


# --- opt-in panels: calendar, harnesses, tokens, averages, rhythm --------------------


def test_opt_in_panels_join_hidden_and_keep_a_saved_choice():
    order = home_views.widget_order([])
    assert [s.key for s in order if not s.show] == ["today", "machines", *OPT_IN]
    saved = [{"widget": "rhythm", "show": True, "size": "1/2"}]
    assert home_views.widget_order(saved)[1] == home_views.Slot("rhythm", True, "1/2")


def test_calendar_days_run_from_a_monday_a_year_back_to_today():
    daily = {TODAY.isoformat(): 3.0, (TODAY - timedelta(days=400)).isoformat(): 9.0}
    days = home_views.calendar_days(daily, TODAY)
    start = TODAY - timedelta(days=len(days) - 1)
    assert start.weekday() == 0 and (TODAY - start).days // 7 == home_views.CALENDAR_WEEKS - 1
    assert days[-1] == 3.0 and sum(days) == 3.0  # older than the window stays out


def test_harness_tokens_averages_and_rhythm_helpers():
    s = [
        home_views.HomeSession("a", f"{TODAY} 09:10:00", "", 3.0, "", "a", 600.0, "Codex"),
        home_views.HomeSession("b", f"{TODAY} 09:50:00", "", 1.0, "", "b", None, "Claude Code"),
        home_views.HomeSession("c", f"{TODAY - timedelta(days=40)} 22:00:00", "", 5.0, "", "c"),
    ]
    assert home_views.harness_spend(s) == (("unknown", 5.0), ("Codex", 3.0), ("Claude Code", 1.0))
    avg = home_views.range_averages(s, TODAY)
    assert (avg.active_days, avg.sessions, avg.spend, avg.median_session) == (1, 2, 4.0, 2.0)
    assert avg.worked_seconds == 600.0  # sessions without working time stay out of it
    grid = home_views.week_rhythm(s, TODAY)
    assert grid[TODAY.weekday()][9] == 4.0  # both start in the 9 o'clock hour
    assert sum(map(sum, home_views.week_rhythm(s, TODAY, days=30))) == 4.0  # c is too old
    per_day = {
        TODAY.isoformat(): (10, 80, 10, 5),
        (TODAY - timedelta(days=3)).isoformat(): (0, 100, 0, 1),
    }
    today, week, month = home_views.token_windows(per_day, TODAY)
    assert (today.total_input, today.cache_read, week.total_input, week.output, month.output) == (
        100,
        80,
        200,
        6,
        6,
    )


def _opt_in_cockpit(**over):
    sessions = [
        home_views.HomeSession(
            f"s{i}",
            f"{TODAY - timedelta(days=i)} 1{i % 10}:00:00",
            "",
            2.0 + i,
            "",
            f"s{i}",
            900.0,
            ("Codex", "Claude Code")[i % 2],
        )
        for i in range(20)
    ]
    daily = home_views.daily_spend(sessions)
    per_day = {TODAY.isoformat(): (5, 900, 95, 40)}
    base = dict(
        calendar=home_views.calendar_days(daily, TODAY),
        harnesses=home_views.harness_spend(sessions),
        tokens=home_views.token_windows(per_day, TODAY),
        averages=home_views.range_averages(sessions, TODAY),
        rhythm=home_views.week_rhythm(sessions, TODAY),
    )
    base.update(over)
    return _cockpit(**base)


def test_opt_in_panels_draw_their_heat_grids_tables_and_destinations():
    widgets = [
        ("now", "full"),
        ("calendar", "2/3"),
        ("averages", "1/3"),
        ("harnesses", "1/3"),
        ("tokens", "1/3"),
        ("rhythm", "1/3"),
    ]
    layout = home_views.home_layout(
        _opt_in_cockpit(), 130, widgets=widgets, keys={"select": "Enter"}
    )
    text = "\n".join(layout.lines)
    for title in (
        "CALENDAR · 39 weeks",
        "AVERAGES · 30 days",
        "HARNESSES",
        "TOKENS",
        "RHYTHM · 12 weeks",
    ):
        assert title in text, title
    assert "cache hit         90%" in text and "typical session" in text
    assert any(sp.role.startswith("heat") for sp in layout.spans)
    targets = {(it.kind, it.key) for it in layout.items}
    assert {
        ("trends", "Calendar"),
        ("trends", "Summary"),
        ("harness", "Codex"),
        ("info", "rhythm"),
    } <= targets
    busiest = next(it for it in layout.items if it.kind == "day")
    assert busiest.key == (TODAY - timedelta(days=19)).isoformat()  # the priciest session's day
    assert all(display_width(line) == 130 for line in layout.lines)


def test_a_narrow_calendar_drops_old_weeks_and_keeps_today():
    layout = home_views.home_layout(_opt_in_cockpit(), 60, widgets=[("calendar", "full")])
    rows = [line for line in layout.lines if line[2:5] in home_views.WEEKDAYS]
    assert len(rows) == 7 and all(display_width(line) == 60 for line in layout.lines)
    today_row = rows[TODAY.weekday()]
    assert today_row.rstrip(" ┃").endswith("[■]")  # today has spend and the cursor, bracketed


def test_single_harness_tokens_loading_and_empty_windows_say_so():
    c = _opt_in_cockpit(scope="Codex", tokens=None, averages=None, rhythm=(), calendar=())
    widgets = [
        ("harnesses", "1/3"),
        ("tokens", "1/3"),
        ("averages", "1/3"),
        ("rhythm", "full"),
        ("calendar", "full"),
    ]
    text = "\n".join(home_views.home_layout(c, 130, widgets=widgets).lines)
    for msg in (
        "Only Codex in scope.",
        "loading…",
        "No sessions in the last 30 days.",
        "No spend in these weeks.",
        "No spend in this window.",
    ):
        assert msg in text, msg


def test_opt_in_panels_draw_from_the_app_and_open_their_views():
    app = _home_app()
    app.home_widgets = [
        {"widget": k, "show": True, "size": home_views.WIDGET_BY_KEY[k].size} for k in OPT_IN
    ]
    screen = _draw(app, height=60, width=140)
    for title in ("CALENDAR", "HARNESSES", "TOKENS", "AVERAGES", "RHYTHM"):
        assert title in screen, title
    cockpit = app.home_cockpit()
    assert cockpit.tokens is not None and cockpit.tokens[-1].total_input == 300  # 3 sessions × 100
    app.home_index = next(i for i, it in enumerate(app.home_items()) if it.kind == "info")
    app.handle_key(None, 10)
    assert app.home and "hour it started" in app.notice
    app.home_index = next(
        i for i, it in enumerate(app.home_items()) if (it.kind, it.key) == ("trends", "Calendar")
    )
    app.handle_key(None, 10)
    assert app.overlay_top == "trends" and app.trend_tabs[app.trend_tab] == "Calendar"


def test_the_e_picker_windows_its_list_on_a_short_terminal():
    app = _home_app()
    _draw(app, 24, 80)
    app.handle_key(None, ord("e"))
    top = _draw(app, 24, 80)
    assert "Now: today's spend" in top and " more" in top and "Rhythm:" not in top
    app.handle_key(None, ord("G"))
    bottom = _draw(app, 24, 80)
    assert "Rhythm:" in bottom and "Now: today's spend" not in bottom


def test_calendar_squares_never_fill_the_line_gap():
    # A full block or shade fills the whole cell, so stacked busy days merge into bars.
    layout = home_views.home_layout(_opt_in_cockpit(), 130, widgets=[("calendar", "full")])
    grid = "".join(line for line in layout.lines if line[2:5] in home_views.WEEKDAYS)
    assert "■" in grid and not set("░▒▓█") & set(grid)


def test_calendar_grid_takes_the_arrows_only_after_enter_and_follows_a_click():
    app = _home_app()
    app.home_widgets = [{"widget": "calendar", "show": True, "size": "full"}]
    _draw(app, 50, 130)
    app.home_index = next(i for i, it in enumerate(app.home_items()) if it.kind == "calday")
    on_line = app.home_index
    app.handle_key(None, ord("l"))  # outside the grid, h/l hop panels as everywhere
    assert app.home_cal_back == 0 and not app.home_focus
    app.home_index = on_line
    app.handle_key(None, 10)  # Enter steps into the grid
    assert app.home_focus == "calendar" and app.home
    for key in "hhk":  # two weeks back, then a day back
        app.handle_key(None, ord(key))
    assert app.home_cal_back == 15 and app.home_index == on_line
    assert app.home_selected().key == (date.today() - timedelta(days=15)).isoformat()
    assert "leaves the grid" in app.home_selected().hint
    app.handle_key(None, 27)  # Esc steps out and stays on Home
    assert not app.home_focus and app.home and app.home_cal_back == 15
    app.handle_key(None, ord("l"))
    assert app.home_cal_back == 15  # the grid kept its pick; l hopped instead
    layout = app.home_layout(130, 50)
    yesterday = next(p for p in layout.picks if p.value == 1)
    assert layout.lines[yesterday.line][yesterday.column] in "■·"
    _draw(app, 50, 130)
    region = next(r for r in app.renderer.regions if r[0] == "homepick")
    offset = region[1] - app.renderer.home_picks[region[4]].line  # screen row of layout row
    app._mouse_home(yesterday.line + offset, yesterday.column, False, False, True, False)
    assert (
        app.home_cal_back == 1
        and app.home_focus == "calendar"
        and app.home_selected().kind == "calday"
    )
    app.handle_key(None, 10)  # Enter inside the grid opens the day
    assert not app.home and not app.home_focus and app._home_return


def test_calendar_weeks_sit_two_columns_apart():
    layout = home_views.home_layout(_opt_in_cockpit(), 130, widgets=[("calendar", "full")])
    columns = sorted({p.column for p in layout.picks})
    assert len(columns) == home_views.CALENDAR_WEEKS
    assert {b - a for a, b in zip(columns, columns[1:])} == {2}


def test_calendar_cursor_is_bracketed_and_brighter_once_stepped_in():
    def cursor_spans(focus):
        layout = home_views.home_layout(
            _opt_in_cockpit(calendar_back=3, focus=focus), 130, widgets=[("calendar", "full")]
        )
        row = next(
            line for line in layout.lines if "[" in line and line[2:5] in home_views.WEEKDAYS
        )
        at = row.index("[")
        assert row[at : at + 3] in ("[■]", "[·]")
        return {
            sp.role
            for sp in layout.spans
            if sp.line == layout.lines.index(row) and at <= sp.column <= at + 2
        }

    outside = cursor_spans("")
    assert "dim" in outside and not {"sel", "pick"} & outside  # dim brackets, the cell its heat
    assert cursor_spans("calendar") == {"pick"}  # inside: the bold pick colour


def test_plus_minus_shade_the_calendar_inside_its_grid_and_plus_maximises_outside():
    from opentab.presentation.heatmap import HEAT_MAX_LEVELS, HEAT_MIN_LEVELS

    app = _home_app()
    app.home_widgets = [{"widget": "calendar", "show": True, "size": "full"}]
    _draw(app, 50, 130)
    app.home_index = next(i for i, it in enumerate(app.home_items()) if it.kind == "calday")
    app.handle_key(None, 10)  # into the grid
    start = app.cal_levels
    app.handle_key(None, ord("+"))
    assert app.cal_levels == min(HEAT_MAX_LEVELS, start + 1) and app.home_zoom is None
    assert f"shades ({app.cal_levels})" in app.home_selected().hint
    for _ in range(20):
        app.handle_key(None, ord("-"))
    assert app.cal_levels == HEAT_MIN_LEVELS
    layout = app.home_layout(130, 50)
    levels = {int(sp.role[3:]) for sp in layout.spans if sp.role.startswith("cal")}
    assert levels and max(levels) <= HEAT_MIN_LEVELS  # cells drawn on the new shade count
    app.handle_key(None, 27)  # out of the grid
    app.handle_key(None, ord("+"))
    assert app.home_zoom == "calendar" and app.cal_levels == HEAT_MIN_LEVELS


def test_resizing_past_a_panels_limit_says_so_plainly():
    app = _home_app()
    _draw(app)
    app.handle_key(None, ord("e"))
    app.home_widget_menu_index = [s.key for s in app.home_widget_draft].index("rhythm")
    app.handle_key(None, ord("<"))  # Rhythm is already at its narrowest, a half
    assert "Rhythm can't get any narrower" in app.notice


def test_averages_card_leads_with_spend_per_active_day_over_its_days():
    c = _opt_in_cockpit()
    a = c.averages
    thirds = [
        ("averages", "1/3"),
        ("harnesses", "1/3"),
        ("tokens", "1/3"),
    ]  # alone, it fills the row
    narrow = home_views.home_layout(c, 130, widgets=thirds).lines
    wide = home_views.home_layout(c, 130, widgets=[("averages", "full")]).lines
    text = "\n".join(narrow)
    assert f"{money(a.spend / a.active_days)} per active day" in text
    assert f"{a.active_days}/{a.days} days" in text and any(ch in text for ch in home_views.SPARK)
    # Two columns of figures in a third, all four on one row at full width.
    assert any(
        "sessions/day" in line and "worked/day" in line and "typical" not in line for line in narrow
    )
    assert any("sessions/day" in line and "mean session" in line for line in wide)


def test_averages_fits_a_third_and_shortens_its_labels_when_tight():
    thirds = [("averages", "1/3"), ("harnesses", "1/3"), ("models", "1/3")]
    rows = home_views.pack_rows(thirds, 114)  # a third is 38 columns here
    assert [k for k, _w in rows[0]] == ["averages", "harnesses", "models"]
    ctx = home_views._Ctx({}, "Enter", "", money, home_views.HEAVY_GLYPHS, 4, 4)
    tile = home_views._averages_tile(_opt_in_cockpit(), 30, ctx)
    text = "\n".join(tile.rows)
    assert "typical" in text and "typical session" not in text and "per active day" in text
    assert all(display_width(row) <= tile.inner for row in tile.rows)


def test_month_grid_shows_this_month_monday_first_with_past_days_pickable():
    c = _opt_in_cockpit(pace=40.0, last_month=55.0)
    ctx = home_views._Ctx({}, "Enter", "", money, home_views.HEAVY_GLYPHS, 4, 4)
    tile = home_views._month_tile(c, 38, ctx)
    assert tile.heading.startswith("MONTH · Jun 2026")
    assert tile.rows[0].split() == ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    # June 2026 starts on a Monday; today is the 20th, so the 21st on have no square.
    assert tile.rows[1].startswith("■ 1") and "■21" not in "\n".join(tile.rows)
    assert sorted(value for _r, _c, kind, value, *_w in tile.picks if kind == "monthday") == list(
        range(1, 21)
    )
    cursor = next(item for item in tile.items if item[3] == "monthday")
    assert cursor[4] == TODAY.isoformat() and "steps into the month" in cursor[5]
    assert any("pace $40.00 · May $55.00" in row for row in tile.rows)
    wide = home_views._month_tile(c, 100, ctx)
    assert "$" in wide.rows[1]  # a wide tile adds each day's spend after its date
    assert all(display_width(row) <= wide.inner for row in wide.rows)


def test_month_grid_steps_in_walks_days_and_weeks_and_opens_a_day():
    app = _home_app()
    app.home_widgets = [{"widget": "month", "show": True, "size": "1/2"}]
    _draw(app, 50, 130)
    app.home_index = next(i for i, it in enumerate(app.home_items()) if it.kind == "monthday")
    app.handle_key(None, 10)
    assert app.home_focus == "month"
    today = date.today()
    app.handle_key(None, ord("l"))  # no day after today to go to
    assert app.home_selected().key == today.isoformat()
    app.handle_key(None, ord("k"))  # a week back, or the 1st
    want = today.replace(day=max(1, today.day - 7))
    assert app.home_selected().key == want.isoformat()
    app.handle_key(None, 10)
    assert not app.home_focus


def test_fixed_window_panels_ignore_the_explorer_range_but_ranged_panels_follow_it():
    today = date.today()
    rows = [
        workflow("now", f"{today.isoformat()} 10:00:00", cost=5.0),
        workflow("old", f"{(today - timedelta(days=20)).isoformat()} 10:00:00", cost=10.0),
    ]
    app = app_with(rows)
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    app._model_by_root = {
        "now": [_model_row("anthropic/opus", 5.0, 100)],
        "old": [_model_row("openai/gpt", 10.0, 100)],
    }
    app._models_loaded = True
    app.range_days = 7
    # MODELS above the chart: widening the range adds a row before the selected day.
    app.home_widgets = [
        {"widget": "models", "show": True, "size": "full"},
        {"widget": "days", "show": True, "size": "full"},
    ]
    app.open_home()
    cockpit = app.home_cockpit()
    assert sum(cockpit.spark) == 15.0  # LAST 30 DAYS names its own window
    assert [name for name, _cost in cockpit.models] == ["anthropic/opus"]  # MODELS · last 7d
    # Opening a day only the fixed windows show widens the explorer to all time.
    old_day = (today - timedelta(days=20)).isoformat()
    app.home_index = next(i for i, it in enumerate(app.home_items()) if it.kind == "chartday")
    app.handle_key(None, 10)  # step into the chart
    for _ in range(20):
        app.handle_key(None, ord("h"))
    assert app.home_selected().key == old_day
    app.handle_key(None, 10)
    assert app.range_days is None and not app.home
    assert "no sessions" not in (app.notice or "")
    app.handle_key(None, 27)  # back to Home: MODELS gained a row, the cursor did not move
    assert app.home and (app.home_selected().kind, app.home_selected().key) == ("chartday", old_day)


def test_a_live_session_started_before_the_range_opens_from_home():
    now = datetime.now()
    start = (now - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S")
    old = workflow("old", start, cost=10.0, ended_at=now.strftime("%Y-%m-%d %H:%M:%S"))
    app = app_with([old, workflow("new", now.strftime("%Y-%m-%d %H:%M:%S"))])
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    app.range_days = 7
    app.open_home()
    app.home_index = next(
        i for i, it in enumerate(app.home_items()) if (it.kind, it.key) == ("session", "old")
    )
    app.handle_key(None, 10)
    assert app.range_days is None and not app.home
    assert "not in the current scope" not in (app.notice or "")


def test_harnesses_keep_only_the_ranged_session_when_native_ids_repeat():
    today = date.today()
    new = workflow("same", f"{today.isoformat()} 10:00:00", cost=5.0)
    old = workflow("same", f"{(today - timedelta(days=20)).isoformat()} 10:00:00", cost=10.0)
    new.source, old.source = "opencode", "claude"
    app = app_with([new, old])
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    app.range_days = 7
    app.open_home()
    assert dict(app.home_cockpit().harnesses) == {"opencode": 5.0}


def test_the_layout_chip_pulses_until_the_first_e():
    app = _home_app()
    pulsing = lambda: any(  # noqa: E731
        style == "pulse" for part in ot.keymap.footer_hints(app)[0] for _text, style in part
    )
    assert not app.home_layout_seen and pulsing()
    app.handle_key(None, ord("e"))
    app.handle_key(None, 27)
    assert app.home_layout_seen and not pulsing()


def test_now_lists_up_to_five_running_sessions():
    now = datetime.now()
    rows = [
        workflow(
            f"r{i}",
            (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
            ended_at=(now - timedelta(minutes=i + 1)).strftime("%Y-%m-%d %H:%M:%S"),
        )
        for i in range(6)
    ]
    app = app_with(rows)
    app.args = ot.parse_args(["--no-state"])
    app.args.codex_dir = ""
    app.args.grok_dir = ""
    app.open_home()
    assert [x.session.id for x in app.home_cockpit().live] == ["r0", "r1", "r2", "r3", "r4"]

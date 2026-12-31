import json
from datetime import date

import pandas as pd
import pytest

import learn
import memory

MON = date(2026, 11, 2)  # a Monday


@pytest.fixture
def db(tmp_path):
    return memory.connect(tmp_path / "m.db")  # creates the learning tables too


def closes(values, start="2026-11-02"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def est(e, lo, hi, chance=60.0):
    return {"expected_move_pct": e, "low_pct": lo, "high_pct": hi, "chance_pct": chance, "reasoning": "r"}


def test_due_dates_skip_weekends():
    assert learn.due_date(MON, 3) == "2026-11-05"
    assert learn.due_date(date(2026, 11, 6), 1) == "2026-11-09"  # Friday + 1 trading day = Monday
    assert learn.due_date(MON, 21) == "2026-12-01"


def test_outcome_from_the_close_on_the_day():
    c = closes([100, 101, 102, 110, 99])
    assert learn.outcome(c, "2026-11-02", 3) == 10.0
    assert learn.outcome(c, "2026-11-03", 3) == pytest.approx(-1.98, abs=0.01)
    assert learn.outcome(c, "2026-11-04", 3) is None  # not enough closes yet


def test_scoring_marks_direction_range_and_beats_baseline(db):
    learn.record(db, ticker="T", source="practice", horizon=3, start_price=100, est=est(4, -1, 8), made=MON,
                 baseline={"median_pct": 0.2, "up_share": 0.52})
    learn.record(db, ticker="T", source="practice", horizon=3, start_price=100, est=est(-2, -5, 1), made=MON)
    log = learn.score_due(db, lambda s: closes([100, 101, 102, 110, 99]), today=date(2026, 11, 6))
    rows = db.execute("SELECT actual, dir_right, inside, abs_err, baseline_err FROM predictions ORDER BY id").fetchall()
    assert tuple(rows[0]) == (10.0, 1, 0, 6.0, 9.8)
    assert tuple(rows[1])[:3] == (10.0, 0, 0)
    assert "OUTSIDE the range, direction right" in log[0]
    assert learn.score_due(db, lambda s: closes([100]), today=date(2026, 11, 6)) == []  # scored once only


def fill(db, n, *, expected, low, high, actual, chance=70.0, horizon=5, lessons=()):
    for _ in range(n):
        i = learn.record(db, ticker="T", source="practice", horizon=horizon, start_price=100,
                         est=est(expected, low, high, chance), made=MON, lessons=lessons,
                         baseline={"median_pct": 0.0, "up_share": 0.5})
        db.execute("UPDATE predictions SET scored=?, actual=?, dir_right=?, inside=?, abs_err=?, baseline_err=? "
                   "WHERE id=?", (__import__("time").time(), actual,
                                  None if abs(actual) < 0.5 else int((expected > 0) == (actual > 0)),
                                  int(low <= actual <= high), abs(actual - expected), abs(actual), i))
    db.commit()


def test_no_corrections_until_enough_forecasts_are_scored(db):
    fill(db, 5, expected=2, low=-1, high=5, actual=9)
    c = learn.corrections(db)
    assert c["short"] == {"active": False, "scored": 5, "needed": learn.MIN_SCORED}
    assert learn.apply(est(2, -1, 5), 5, c) == est(2, -1, 5)


def test_too_narrow_and_overconfident_forecasts_are_corrected(db):
    # said +2% (-1..+5) at 70% chance; reality was -4% half the time and +8% the other half
    fill(db, 15, expected=2, low=-1, high=5, actual=8)
    fill(db, 15, expected=2, low=-1, high=5, actual=-4)
    c = learn.corrections(db)["short"]
    assert c["active"] and c["range_scale"] == 1.5  # far too narrow; trusted halfway at 30 forecasts
    assert c["chance_slope"] == 0.5  # 70% stated, 50% achieved; trusted halfway
    new = learn.apply(est(2, -1, 5, 70), 3, learn.corrections(db))
    assert new["high_pct"] - new["low_pct"] == 9 and new["chance_pct"] < 61 and new["corrected"]
    assert learn.apply(est(2, -1, 5, 70), 21, learn.corrections(db))["low_pct"] == -1  # monthly: untouched


def test_a_steady_lean_is_taken_out(db):
    fill(db, 40, expected=3, low=-2, high=8, actual=-1, chance=60)  # always too hopeful by 4 points
    new = learn.apply(est(3, -2, 8), 5, learn.corrections(db))
    assert new["expected_move_pct"] < 1


def test_lessons_scoped_capped_and_retired_when_worse(db):
    learn.add_lessons(db, [{"scope": "all", "horizon": "short", "text": "Widen ranges before results."},
                           {"scope": "NVDA", "horizon": "all", "text": "Chip export news moves it for days."}], [1])
    assert [x["text"][:5] for x in learn.active_lessons(db, "UNH")] == ["Widen"]
    assert len(learn.active_lessons(db, "NVDA")) == 2
    bad = learn.active_lessons(db, "UNH")[0]["id"]
    fill(db, 20, expected=2, low=-1, high=5, actual=-6, lessons=[bad])  # forecasts using it went wrong
    fill(db, 20, expected=2, low=-1, high=5, actual=3)                  # the others went right
    log = learn.review_lessons(db)
    assert log and log[0].startswith(f"lesson {bad} retired")
    assert [x["scope"] for x in learn.active_lessons(db, "NVDA")] == ["NVDA"]
    learn.add_lessons(db, [{"scope": "all", "horizon": "all", "text": f"Lesson number {i}"} for i in range(15)], [])
    assert len(db.execute("SELECT id FROM lessons WHERE status='active'").fetchall()) == learn.MAX_LESSONS


def test_parse_practice_keeps_good_forecasts_only():
    text = json.dumps({"forecasts": [
        {"horizon": 3, "expected_move_pct": 1, "low_pct": 2, "high_pct": 4, "chance_pct": 90, "lessons_used": [7, 99]},
        {"horizon": 5, "expected_move_pct": "x"}, {"horizon": 2, "expected_move_pct": 1},
        {"horizon": 21, "expected_move_pct": -3, "low_pct": -12, "high_pct": 5, "chance_pct": 58}]})
    got = learn.parse_practice("<think>...</think>" + text, {7})
    assert set(got) == {3, 21}
    assert got[3]["low_pct"] == 1 and got[3]["chance_pct"] == 75.0 and got[3]["lessons_used"] == [7]


def test_parse_reflect():
    d, les = learn.parse_reflect(json.dumps({"diagnosis": "Ranges ignored results.", "lessons": [
        {"scope": "UNH", "horizon": "month", "lesson": "Results within the month: use the options range."},
        {"scope": "all", "horizon": "weird", "lesson": "short"}]}))
    assert d == "Ranges ignored results." and les == [
        {"scope": "UNH", "horizon": "month", "text": "Results within the month: use the options range."}]


PACK = {"price": {"last": 100.0, "moves": {"1d_pct": 4.5}}, "technical": {"rsi14": 71},
        "chart_signals_now": [{"passes_tests": True, "direction": "down"}],
        "horizon_stats": {"trend_now": "above", "horizons": {
            "3 days": {"same_trend": {"median_pct": 0.3, "up_share": 0.55}},
            "1 week": {"all": {"median_pct": 0.5, "up_share": 0.53}}}},
        "memory": {"recent_events": [{"category": "earnings"}]}, "how_to_answer": "x"}


def test_practice_records_corrected_forecasts_once_a_day(db):
    learn.add_lessons(db, [{"scope": "all", "horizon": "short", "text": "After a 4% jump, expect a pause."}], [])
    seen = []

    def asker(tag, prompt):
        seen.append(prompt)
        return json.dumps({"forecasts": [
            {"horizon": 3, "expected_move_pct": -1, "low_pct": -5, "high_pct": 3, "chance_pct": 56, "lessons_used": [1]},
            {"horizon": 5, "expected_move_pct": -0.5, "low_pct": -6, "high_pct": 5, "chance_pct": 52}]})

    cfg = {"stocks": [{"ticker": "NVDA", "name": "Nvidia"}]}
    log = []
    learn.practice(db, cfg, asker, lambda tk: PACK, log, today=MON)
    learn.practice(db, cfg, asker, lambda tk: PACK, log, today=MON)  # same day: not again
    assert len(seen) == 1 and "After a 4% jump" in seen[0] and "how_to_answer" not in seen[0]
    rows = db.execute("SELECT horizon, due, baseline, lessons, features FROM predictions ORDER BY horizon").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [(3, "2026-11-05", 0.3), (5, "2026-11-09", 0.5)]
    assert json.loads(rows[0][3]) == [1] and json.loads(rows[0][4])["signals_down"] == 1
    assert log == ["NVDA: practice 3 days -1.0%, 1 week -0.5%"]


def test_practice_skips_a_stock_without_a_price_and_carries_on(db):
    asked = []

    def asker(tag, prompt):
        asked.append(tag)
        return json.dumps({"forecasts": [{"horizon": 3, "expected_move_pct": 1, "low_pct": -3, "high_pct": 4,
                                          "chance_pct": 55}]})

    no_price = {**PACK, "price": {**PACK["price"], "last": None}}
    cfg = {"stocks": [{"ticker": "BNP.PA", "name": "BNP"}, {"ticker": "NVDA", "name": "Nvidia"}]}
    log = []
    learn.practice(db, cfg, asker, lambda tk: no_price if tk == "BNP.PA" else PACK, log, today=MON)
    assert asked == ["NVDA"] and log[0] == "BNP.PA: no latest price, skipped"
    assert db.execute("SELECT ticker FROM predictions").fetchall()[0][0] == "NVDA"


def test_reflect_needs_real_misses_and_stores_lessons(db):
    log = []
    learn.reflect(db, lambda t, p: "{}", log)
    assert "nothing to learn yet" in log[0]
    fill(db, 4, expected=2, low=-1, high=5, actual=-9)
    memory.add(db, ticker="T", sector=None, event_date=MON.isoformat(), category="guidance",
               summary="Forecast cut", impact=-1, material=True, origin="live", sources=[])
    prompts = []

    def asker(tag, prompt):
        prompts.append(prompt)
        return json.dumps({"diagnosis": "Missed the forecast cut.",
                           "lessons": [{"scope": "all", "horizon": "short", "lesson": "A guidance cut outweighs chart signals."}]})

    log = []
    learn.reflect(db, asker, log)
    assert "Forecast cut" in prompts[0] and "real -9.0%" in prompts[0]
    assert log[-1] == "new lesson [all, short]: A guidance cut outweighs chart signals."


def test_alert_estimates_are_corrected_and_recorded(db):
    from test_run import CFG, NOW, prices
    fill(db, 30, expected=2, low=0, high=4, actual=-6)  # alerts have been far too hopeful and narrow
    cfg = {**CFG, "stocks": [{"ticker": "UNH", "name": "UnitedHealth"}]}
    snap = {"events": [{"key": "insider|CEO|2026-12-10|2500000", "date": "2026-12-10", "impact": 1,
                        "summary": "CEO bought $2.5m of shares", "url": "https://sec.gov/x"}]}
    got = {}

    def assessor(stock, items, tech, extra):
        got["extra"] = extra
        return {items[0]["id"]: {"expected_move_pct": 2.0, "low_pct": 0.0, "high_pct": 4.0, "chance_pct": 70}}

    import run
    entries, _ = run.run_once(cfg, {}, prices_for=prices(), news_for=lambda s: [], reviewer=None, now=NOW, db=db,
                              assessor=assessor, drivers_for=lambda s, a: snap)
    e = entries[0]["news"][0]["estimate"]
    assert e["corrected"] and e["expected_move_pct"] < 0 and "30 scored" in got["extra"]["record"]
    row = db.execute("SELECT source, horizon, expected, raw FROM predictions WHERE source='alert'").fetchone()
    assert row[0] == "alert" and row[1] == 5 and row[2] == e["expected_move_pct"]
    assert json.loads(row[3])["expected_move_pct"] == 2.0


def test_report(db):
    fill(db, 3, expected=1, low=-2, high=4, actual=2)
    r = learn.report(db)
    assert "short: 3 scored" in r and "Active lessons:" in r and "none yet" in r


def test_kronos_is_recorded_apart_shown_with_its_record_and_flagged_when_extreme(db):
    seen = []

    def asker(tag, prompt):
        seen.append(prompt)
        return json.dumps({"forecasts": [{"horizon": 5, "expected_move_pct": 1, "low_pct": -4, "high_pct": 5,
                                          "chance_pct": 55}]})

    pack = {**PACK, "horizon_stats": {"horizons": {"1 week": {"all": {"median_pct": 0.5, "low_pct": -6.0,
                                                                        "high_pct": 7.0, "up_share": 0.53}}}}}
    fc = {5: {"expected_move_pct": 2.0, "low_pct": -3.0, "high_pct": 6.0, "chance_pct": 66.0},
          21: {"expected_move_pct": 40.0, "low_pct": 30.0, "high_pct": 50.0, "chance_pct": 100.0}}
    log = []
    learn.practice(db, {"stocks": [{"ticker": "NVDA", "name": "Nvidia"}]}, asker, lambda tk: pack, log, today=MON,
                   kronos_for=lambda tk: fc)
    rows = db.execute("SELECT source, horizon, expected FROM predictions ORDER BY source, horizon").fetchall()
    assert [tuple(r) for r in rows] == [("kronos", 5, 2.0), ("kronos", 21, 40.0), ("practice", 5, 1.0)]
    shown = json.loads(seen[0].split("Evidence:\n", 1)[1].split("\n\nReply with", 1)[0])["kronos_forecast"]
    assert shown["forecasts"]["1 week"]["outside_usual_range"] is False
    assert shown["forecasts"]["1 month"]["outside_usual_range"] is False  # no usual band known for 1 month here
    assert shown["record"] == {"short": "nothing scored yet", "month": "nothing scored yet"}
    v = learn.kronos_view({5: {**fc[5], "expected_move_pct": 12.0}}, pack, {})
    assert v["forecasts"]["1 week"]["outside_usual_range"] is True


def test_kronos_scores_never_move_the_agents_corrections(db):
    fill(db, 40, expected=2, low=-1, high=5, actual=3)  # the agent: well calibrated
    for _ in range(40):  # kronos: badly wrong
        i = learn.record(db, ticker="T", source="kronos", horizon=5, start_price=100,
                         est=est(20, 15, 25, 90), made=MON, baseline={"median_pct": 0.0, "up_share": 0.5})
        db.execute("UPDATE predictions SET scored=?, actual=-5, dir_right=0, inside=0, abs_err=25, baseline_err=5 "
                   "WHERE id=?", (__import__("time").time(), i))
    db.commit()
    c = learn.corrections(db)["short"]
    assert c["scored"] == 40 and c["lean_shift_pct"] >= 0  # only the agent's 40
    assert "kronos short: 40 scored" in learn.report(db)


def test_kronos_failure_does_not_stop_practice(db):
    def boom(tk):
        raise RuntimeError("no model")
    log = []
    learn.practice(db, {"stocks": [{"ticker": "NVDA", "name": "Nvidia"}]},
                   lambda t, p: json.dumps({"forecasts": [{"horizon": 5, "expected_move_pct": 1, "low_pct": -4,
                                                           "high_pct": 5, "chance_pct": 55}]}),
                   lambda tk: PACK, log, today=MON, kronos_for=boom)
    assert log[0] == "NVDA: kronos failed (RuntimeError)" and "practice" in log[1]


def test_practice_leaves_the_rest_for_the_next_run_when_out_of_time(db):
    log, asked = [], []
    learn.practice(db, {"stocks": [{"ticker": "NVDA", "name": "Nvidia"}]}, lambda t, p: asked.append(t), lambda tk: PACK,
                   log, today=MON, out_of_time=lambda: True)
    assert not asked and "out of time" in log[0]

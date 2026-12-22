from datetime import date

import pandas as pd

import drivers
import memory
import review
import run

TODAY = date(2026, 12, 16)


def test_insider_buys_and_sales_only_big_recent_and_new():
    df = pd.DataFrame([
        {"Text": "Purchase at price 300.00 per share.", "Value": 2_500_000, "Insider": "HEMSLEY STEPHEN J",
         "Position": "CEO", "Start Date": "2026-12-10", "URL": ""},
        {"Text": "Sale at price 310.00 per share.", "Value": 6_000_000, "Insider": "DOE JANE", "Position": "CFO",
         "Start Date": "2026-12-12", "URL": ""},
        {"Text": "Stock Gift at price 0.00 per share.", "Value": 0, "Insider": "X", "Position": "Director",
         "Start Date": "2026-12-12", "URL": ""},
        {"Text": "Sale at price 310.00 per share.", "Value": 3_000_000, "Insider": "Y", "Position": "Director",
         "Start Date": "2026-12-12", "URL": ""},
        {"Text": "Sale at price 200.00 per share.", "Value": 9_000_000, "Insider": "Z", "Position": "Director",
         "Start Date": "2026-10-01", "URL": ""},
    ])
    ev = drivers.insider_events(df, set(), today=TODAY)
    assert [(e["impact"], e["summary"]) for e in ev] == [
        (1, "Hemsley Stephen J (CEO) bought $2.5m of shares"), (-1, "Doe Jane (CFO) sold $6.0m of shares")]
    assert drivers.insider_events(df, {ev[0]["key"]}, today=TODAY)[0]["summary"].startswith("Doe")


def test_analyst_upgrades_and_downgrades_only():
    df = pd.DataFrame([
        {"Firm": "TD Cowen", "ToGrade": "Buy", "FromGrade": "Hold", "Action": "up", "currentPriceTarget": 455.0},
        {"Firm": "Mizuho", "ToGrade": "Outperform", "FromGrade": "Outperform", "Action": "main",
         "currentPriceTarget": 500.0},
        {"Firm": "Old", "ToGrade": "Sell", "FromGrade": "Hold", "Action": "down", "currentPriceTarget": 0},
    ], index=pd.to_datetime(["2026-12-15 14:00", "2026-12-15 15:00", "2026-11-01 09:00"]))
    ev = drivers.analyst_events(df, set(), today=TODAY)
    assert [e["summary"] for e in ev] == ["TD Cowen upgraded the stock to Buy from Hold, target 455"]


def test_holder_changes_big_and_recent():
    df = pd.DataFrame([
        {"Holder": "Vanguard", "pctChange": 0.02, "pctHeld": 0.09, "Date Reported": "2026-09-30"},
        {"Holder": "Berkshire", "pctChange": 0.45, "pctHeld": 0.01, "Date Reported": "2026-09-30"},
        {"Holder": "Old Fund", "pctChange": -0.5, "pctHeld": 0.01, "Date Reported": "2025-01-01"},
    ])
    assert drivers.holder_changes(df, today=TODAY) == [
        "Berkshire raised its stake by 45% (holds 1.0%, reported 2026-09-30)"]


class Options:
    options = ("2026-12-17", "2026-12-24")

    def option_chain(self, expiry):
        assert expiry == "2026-12-24"  # the nearest expiry at least 4 days out
        side = pd.DataFrame({"strike": [90.0, 100.0, 110.0], "impliedVolatility": [0.5, 0.4, 0.5]})
        return type("C", (), {"calls": side, "puts": side})()


def test_expected_move_from_options_then_swings():
    m = drivers.expected_move(Options(), 101.0, today=TODAY)
    assert m["pct"] == round(1.2816 * 0.45 * (5 / 252) ** 0.5 * 100, 1) and "options" in m["basis"]
    import numpy as np
    closes = pd.Series(100 * np.cumprod(1 + np.random.default_rng(1).normal(0, 0.02, 100)))
    m2 = drivers.expected_move(type("N", (), {"options": ()})(), 100.0, closes, today=TODAY)
    assert 3 < m2["pct"] < 9 and "60 days" in m2["basis"]


def test_widen_keeps_the_range_at_least_the_market_move():
    est = {"expected_move_pct": -3.0, "low_pct": -4.0, "high_pct": -2.0}
    assert drivers.widen(est, {"pct": 5.0}) == {"expected_move_pct": -3.0, "low_pct": -8.0, "high_pct": 2.0}
    assert drivers.widen(None, {"pct": 5.0}) is None


def test_chance_is_capped_and_actor_checked():
    text = '{"items": [{"id": "a", "expected_move_pct": 4, "low_pct": -2, "high_pct": 9, "chance_pct": 95, ' \
           '"actor": "government", "drivers": ["export rule eased"], "run": "bull"}]}'
    a = review.parse_assess(text, {"a"})["a"]
    assert a["chance_pct"] == 75.0 and a["actor"] == "government" and a["drivers"] == ["export rule eased"]


def test_prompt_carries_the_scenarios_and_context():
    p = review.assess_prompt({"name": "Nvidia", "ticker": "NVDA"}, [], "t", {
        "expected_move": {"pct": 6.1, "basis": "options market (implied volatility 48%)"},
        "context": ["holder: Berkshire raised its stake"], "earnings_in_days": 4,
        "scorecard": {"n": 12, "direction_n": 10, "direction_right": 0.6, "inside_range": 0.83}})
    for part in ("Who acted", "government policy", "+/-6.1%", "Berkshire", "within 10 days",
                 "direction right 60% of 10", "80% range"):
        assert part in p


def test_scorecard(tmp_path):
    db = memory.connect(tmp_path / "m.db")
    for est, real in ((-3, -5), (2, -4), (1, 0.5)):
        eid = memory.add(db, ticker="T", sector=None, event_date="2026-01-01", category="legal", summary="s",
                         impact=0, material=True, origin="t", sources=[])
        memory.set_estimate(db, eid, {"expected_move_pct": est, "low_pct": est - 3, "high_pct": est + 3})
        memory.set_reaction(db, eid, {"move_2d": real, "move_5d": real, "abn_2d": real, "abn_5d": real})
    assert memory.scorecard(db) == {"n": 3, "direction_n": 2, "direction_right": 0.5, "inside_range": 0.67}


def test_run_turns_insider_and_analyst_data_into_confirmed_items(tmp_path):
    from test_run import CFG, NOW, prices
    db = memory.connect(tmp_path / "m.db")
    cfg = {**CFG, "stocks": [{"ticker": "UNH", "name": "UnitedHealth", "sector": "health_insurance"}]}
    snap = {"events": [{"key": "insider|CEO|2026-12-10|2500000", "date": "2026-12-10", "impact": 1,
                        "summary": "CEO bought $2.5m of shares", "url": "https://sec.gov/x"}],
            "context": ["short interest 1.6% of the float"], "expected_move": {"pct": 4.0, "basis": "options"}}
    got = {}

    def assessor(stock, items, tech, extra):
        got["extra"] = extra
        return {items[0]["id"]: {"expected_move_pct": 2.0, "low_pct": 1.0, "high_pct": 3.0, "run": None}}

    state = {}
    entries, _ = run.run_once(cfg, state, prices_for=prices(), news_for=lambda s: [], reviewer=None, now=NOW,
                              db=db, assessor=assessor, drivers_for=lambda s, a: snap)
    [e] = entries
    n = e["news"][0]
    assert n["category"] == "insider" and n["estimate"]["low_pct"] == -2.0 and n["estimate"]["high_pct"] == 6.0
    assert e["context"]["notes"] == ["short interest 1.6% of the float"]
    assert got["extra"]["expected_move"]["pct"] == 4.0
    assert db.execute("SELECT est_low FROM events").fetchone()[0] == -2.0
    entries, _ = run.run_once(cfg, state, prices_for=prices(), news_for=lambda s: [], reviewer=None, now=NOW,
                              db=db, assessor=assessor,
                              drivers_for=lambda s, a: {**snap, "events": [ev for ev in snap["events"]
                                                  if ev["key"] not in state["data_seen"]]})
    assert entries == []

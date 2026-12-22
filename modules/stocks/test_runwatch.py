import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import learn
import memory
import runwatch

NOW = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)


def series(daily_growth: float, n: int = 400, start: float = 100.0, wiggle: float = 0.0, seed: int = 0):
    rng = np.random.default_rng(seed)
    r = daily_growth + wiggle * rng.standard_normal(n)
    c = start * np.cumprod(1 + r)
    idx = pd.bdate_range("2025-06-02", periods=n)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6}, index=idx)


@pytest.fixture
def market():
    panel = {f"S{i}": series(0.0002 * i - 0.0006, seed=i) for i in range(10)}  # S9 strongest, S0 weakest
    bench = series(0.0004)["Close"]
    return panel, {"SPY": bench}


def test_hysteresis_needs_five_days_in_and_ten_out():
    raw = pd.Series([True] * 4 + [False] + [True] * 5 + [False] * 9 + [True] + [False] * 10)
    s = runwatch.hysteresis(raw)
    assert not s.iloc[3] and not s.iloc[8] and s.iloc[9]       # 5 in a row starts it
    assert s.iloc[18] and s.iloc[28] and not s.iloc[29]        # 9 out, a blip in, then 10 out stops it


def test_assess_picks_the_strongest_stocks_in_a_rising_market(market):
    panel, benches = market
    got = runwatch.assess(panel, benches, {})
    assert got["S9"]["leader"] and got["S8"]["leader"] and got["S7"]["leader"]
    assert not got["S0"]["leader"] and not got["S5"]["leader"]
    assert got["S9"]["rank"] == 1.0


def test_no_leaders_when_the_market_is_falling(market):
    panel, _ = market
    got = runwatch.assess(panel, {"SPY": series(-0.001)["Close"]}, {})
    assert not any(r["leader"] for r in got.values())


def test_first_run_only_records_then_reports_changes():
    today = {"NVDA": {"leader": True}, "X": {"leader": True}}
    ev, st = runwatch.changes(today, {}, {"NVDA"}, 1000.0)
    assert ev == [] and st["status"] == {"NVDA": True, "X": True}
    today2 = {"NVDA": {"leader": False}, "X": {"leader": False}, "Y": {"leader": True}, "Z": {"leader": False}}
    st["status"]["Y"] = False
    ev, st = runwatch.changes(today2, st, {"NVDA"}, 1e9)
    assert sorted(ev) == [("candidate", "Y"), ("lost_leader", "NVDA")]


def test_a_candidate_is_not_repeated_within_eight_weeks():
    st = {"status": {"Y": False}, "scan_sent": {"Y": 1000.0}}
    ev, _ = runwatch.changes({"Y": {"leader": True}}, st, set(), 1000.0 + 30 * 86400)
    assert ev == []
    ev, _ = runwatch.changes({"Y": {"leader": True}}, st, set(), 1000.0 + 60 * 86400)
    assert ev == [("candidate", "Y")]


def test_backtest_measures_leader_signals_and_buy_levels():
    rng = np.random.default_rng(1)
    panel = {}
    for i in range(12):  # stocks whose trend flips every ~half year, so leader signals start and stop
        n = 1500
        drift = np.where((np.arange(n) // (120 + 10 * i)) % 2 == 0, 0.002, -0.0015)
        c = 100 * np.cumprod(1 + drift + 0.01 * rng.standard_normal(n))
        idx = pd.bdate_range("2019-01-01", periods=n)
        panel[f"T{i}"] = pd.DataFrame({"Close": c, "High": c * 1.01, "Low": c * 0.99}, index=idx).iloc[i * 20:]
        # listed on different days: histories of different lengths
    bench = pd.Series(100 * np.cumprod(np.full(1500, 1.0003)), index=pd.bdate_range("2019-01-01", periods=1500))
    out = runwatch.backtest(panel, {"SPY": bench}, ["T0"])
    p = out["pooled"]
    assert p["n"] > 10 and set(p["levels"]) == {"sma50", "atr1", "atr15", "atr2", "pct5"}
    assert all(0 <= v["fill"] <= 1 for v in p["levels"].values())
    assert p["levels"]["atr1"]["fill"] >= p["levels"]["atr2"]["fill"]  # a shallower dip comes more often
    assert "T0" in out["by_ticker"] and out["pooled"]["any_day_ex252_mean"] is not None


def test_entry_plan_picks_the_best_tested_level_and_says_when_buying_now_was_better():
    d = series(0.002, wiggle=0.01, seed=3)
    stats = {"pooled": {"ex252_mean": 7.0, "levels": {
        "sma50": {"fill": 0.4, "wait_ex252_mean": 6.0}, "atr15": {"fill": 0.55, "wait_ex252_mean": 8.2},
        "atr1": {"fill": 0.7, "wait_ex252_mean": 7.5}, "atr2": {"fill": 0.4, "wait_ex252_mean": 7.9},
        "pct5": {"fill": 0.5, "wait_ex252_mean": 7.1}}},
             "by_ticker": {"X": {"levels": {"atr15": {"fill": 0.6}}}}}
    plan = runwatch.entry_plan(d, stats, "X")
    assert plan["best_price_rule"] == "1.5 ATR below" and plan["best_price"] < plan["price"]
    assert plan["dip_odds"] == 0.55 and plan["dip_odds_this_stock"] == 0.6
    assert plan["buy_zone"] == [plan["best_price"], plan["price"]] and plan["trend_fails_below"] < plan["price"]
    lines = runwatch.plan_lines(plan)
    assert lines[0].startswith("Best buy price:") and "55% of the time" in lines[1]
    for k, v in stats["pooled"]["levels"].items():
        v["wait_ex252_mean"] = 2.0 if k == "atr15" else 1.0  # all worse than buying now (7.0); atr15 the least bad
    now = runwatch.entry_plan(d, stats, "X")
    assert now["best_price_rule"] == "buy now" and now["best_price"] == now["price"]
    assert now["if_you_wait"]["rule"] == "1.5 ATR below" and now["if_you_wait"]["dip_odds_this_stock"] == 0.6
    assert now["buy_zone"][0] == now["if_you_wait"]["price"]
    lines = runwatch.plan_lines(now)
    assert "now: in tests, buying when the signal fired beat waiting" in lines[0]
    assert lines[1].startswith("If you prefer to wait:") and "55% (60% on this stock)" in lines[1]


def test_nightly_alerts_watchlist_changes_and_only_sends_convincing_candidates(market, tmp_path):
    panel, benches = market
    cfg = {"stocks": [{"ticker": "S9", "name": "Nine"}, {"ticker": "S0", "name": "Zero"}]}
    state = {"status": {"S9": False, "S0": False, "S8": False, "S7": False}, "scan_sent": {}}
    asked = []

    def ask(tag, prompt):
        asked.append(tag)
        verdict = "not convincing" if "S7" in tag else "worth considering"
        return json.dumps({"verdict": verdict, "direction": "up", "confidence": "moderate", "reasons": ["strong"],
                           "risks": ["valuation"], "views": [{"horizon": 126, "expected_move_pct": 8, "low_pct": -10,
                                                               "high_pct": 25, "chance_pct": 90}],
                           "buy_note": "wait for the dip"})

    db = memory.connect(tmp_path / "m.db")
    learn.setup(db)
    log = []
    entries, st = runwatch.run_nightly(cfg, ask, lambda t: {"memory": {"recent_events": []}}, panel, benches, state,
                                       None, db=db, waves=lambda t: {"net": -4, "downgrades": 3, "cuts": 2, "firms": []}
                                       if t == "S0" else None, now=NOW, log=log)
    kinds = sorted((e["ticker"], e["kind"]) for e in entries)
    assert kinds == [("S0", "runwatch_analyst_wave"), ("S8", "runwatch_candidate"), ("S9", "runwatch_became_leader")]
    s9 = next(e for e in entries if e["ticker"] == "S9")
    assert any(n.startswith("Best buy price:") for n in s9["context"]["notes"])
    assert st["scan_sent"].keys() == {"S8", "S7"}  # S7 reviewed but not sent
    row = db.execute("SELECT source, horizon, chance FROM predictions WHERE ticker='S9'").fetchone()
    assert tuple(row) == ("longview", 126, 75.0)  # the chance is capped
    assert "S7: candidate not sent (not convincing)" in log


def test_parse_review_rejects_bad_replies_and_bad_views():
    assert runwatch.parse_review("no json here") is None
    got = runwatch.parse_review(json.dumps({"verdict": "watch only", "views": [
        {"horizon": 252, "expected_move_pct": 30, "low_pct": -5, "high_pct": 20},  # expected outside its range
        {"horizon": 10, "expected_move_pct": 1, "low_pct": -1, "high_pct": 2}]}))
    assert got["verdict"] == "watch only" and got["views"] == [] and got["confidence"] == "low"


def test_entry_plan_gives_levels_to_watch_in_a_downtrend():
    idx = pd.bdate_range("2024-01-01", periods=300)
    c = pd.Series(np.linspace(70, 13, 300), index=idx)
    d = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6})
    plan = runwatch.entry_plan(d, None, "IREN")
    assert plan["downtrend"] and plan["best_price"] is None
    w = plan["levels_to_watch"]
    assert w["recent_low_3m"] < plan["price"] < w["first_sign_of_recovery_50d"] < w["uptrend_back_200d"]
    assert runwatch.plan_lines(plan, "$")[0].startswith("No tested buy price now")


def test_nightly_warns_when_health_turns_weak_and_sets_buy_levels_for_healthy_leaders(market, tmp_path):
    panel, benches = market
    cfg = {"stocks": [{"ticker": "S9", "name": "Nine"}, {"ticker": "S0", "name": "Zero"}]}
    state = {"status": {"S9": True, "S0": False}, "scan_sent": {}, "health": {"S9": "fair", "S0": "fair"}}
    stats = {"pooled": {"ex252_mean": 5.7, "levels": {"pct5": {"fill": 0.5, "wait_ex252_mean": 5.2}}}}

    def ask(tag, prompt):
        return json.dumps({"verdict": "watch only", "direction": "down", "confidence": "low", "reasons": ["x"],
                           "risks": ["y"], "views": [], "buy_note": ""})
    grades = {"S9": "fair", "S0": "distressed"}
    entries, new = runwatch.run_nightly(cfg, ask, lambda t: {}, panel, benches, state, stats,
                                        health_for=lambda t: grades[t], now=datetime(2026, 1, 5, tzinfo=timezone.utc))
    titles = {e["ticker"]: e["title"] for e in entries}
    assert titles.get("S0") == "Down risk: company health turned weak"
    assert new["health"] == grades
    if new["status"].get("S9"):
        lv = new["buy_levels"]["S9"]
        assert lv["price"] < float(panel["S9"]["Close"].iloc[-1]) and lv["health"] == "fair"
    assert "S0" not in new["buy_levels"]

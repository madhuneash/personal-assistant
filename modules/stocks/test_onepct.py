import json
import sqlite3
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

import onepct


def prices(n=900, seed=1, vol=0.02):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2021-01-04", periods=n)
    c = 100 * np.cumprod(1 + 0.0004 + rng.normal(0, vol, n))
    o = c * (1 + rng.normal(0, 0.004, n))
    return pd.DataFrame({"Open": o, "High": np.maximum(o, c) * (1 + abs(rng.normal(0, 0.01, n))),
                         "Low": np.minimum(o, c) * (1 - abs(rng.normal(0, 0.01, n))), "Close": c,
                         "Volume": rng.integers(1e6, 2e6, n).astype(float)}, index=idx)


def test_label_uses_the_next_open_and_the_following_highs():
    idx = pd.bdate_range("2026-01-05", periods=8)
    d = pd.DataFrame({"Open": [100, 100, 100, 100, 100, 100, 100, 100.0], "High": [100, 100.5, 100.5, 101.2, 100, 100, 100, 100],
                      "Low": 99.0, "Close": 100.0}, index=idx)
    y = onepct.label(d, days=3)
    assert y.iloc[0] == 1.0 and y.iloc[3] == 0.0 and np.isnan(y.iloc[-1])


def test_waits_counts_days_to_plus_one_and_the_dip():
    idx = pd.bdate_range("2026-01-05", periods=6)
    d = pd.DataFrame({"Open": [100, 100, 98, 99, 100, 100.0], "High": [100, 100.2, 99, 101.5, 100, 100],
                      "Low": [99, 97, 96, 98, 99, 99.0], "Close": 100.0}, index=idx)
    w = onepct.waits(d, pd.DatetimeIndex([idx[0]]))
    assert w.iloc[0]["days"] == 3 and round(w.iloc[0]["dip"], 2) == -0.04
    assert onepct.waits(d, pd.DatetimeIndex([idx[-1]])).empty


def test_features_have_no_look_ahead():
    d = prices()
    mkt = onepct.market(prices(seed=9)["Close"])
    full = onepct.features(d, mkt)
    cut = onepct.features(d.iloc[:600], mkt)
    pd.testing.assert_series_equal(full.iloc[599], cut.iloc[599], check_names=False)


def test_train_view_nightly_and_scoring(tmp_path):
    panel = {f"S{i}": prices(seed=i) for i in range(6)}
    spy = prices(seed=99, vol=0.01)["Close"]
    today = panel["S0"].index[-1].date()
    bundle = onepct.train(panel, spy, today, min_prob=0.5)
    assert bundle["meta"]["fit_until"] < str(today) and bundle["meta"]["tested_any_day"]["signals"] > 30
    v = onepct.view(bundle, "S0", panel["S0"], spy)
    assert 0 <= v["prob_plus_1pct_within_5_days"] <= 1 and v["net_after_costs_pct"] == 0.7
    assert onepct.view(None, "S0", panel["S0"], spy).startswith("not available")
    db = sqlite3.connect(tmp_path / "m.db")
    cfg = {"stocks": [{"ticker": t, "name": t} for t in panel], "onepct_min_prob": 0.0}
    early = {t: d.iloc[:-20] for t, d in panel.items()}
    sent = onepct.nightly(cfg, db, bundle, early, spy, now=datetime(2026, 1, 5, tzinfo=timezone.utc))
    assert len(sent) == 6 and sent[0]["kind"] == "one_percent" and "sell order 1% above" in sent[0]["context"]["notes"][1]
    assert onepct.nightly(cfg, db, bundle, early, spy, now=datetime(2026, 1, 5, tzinfo=timezone.utc)) == []  # once a week
    log = onepct.score_due(db, lambda t: panel[t], today)
    assert len(log) >= 1 and "ticker" in onepct.report(db)


def test_isa_costs():
    assert onepct.costs("NVDA") == 0.003 and onepct.costs("BME.L") == 0.005 and onepct.costs("BNP.PA") == 0.004
    assert onepct.costs("NVDA", {"isa_costs": {"us": 0.0015}}) == 0.0015


def test_band_stats_flags_signals_bunched_on_few_dates():
    one_day = pd.DataFrame({"date": [pd.Timestamp("2025-04-08")] * 40, "entry": 100.0, "days": 1, "dip": -0.02})
    assert onepct.band_stats(one_day)["bunched"] and onepct.band_stats(one_day)["separate_dates"] == 1
    spread = one_day.assign(date=pd.bdate_range("2025-01-01", periods=40))
    assert not onepct.band_stats(spread)["bunched"]
    meta = {"min_prob": 0.9, "tested_from": "2024-12-19", "tested_strong": onepct.band_stats(one_day)}
    a = onepct.alert({"ticker": "IREN"}, 0.93, pd.Timestamp("2026-12-18"), 14.0, meta, None, None,
                     datetime(2026, 12, 19, tzinfo=timezone.utc), health="distressed")
    notes = " ".join(a["context"]["notes"])
    assert "not reliable" in notes and "health is distressed" in notes


def _preds(db, rows):
    onepct.setup(db)
    for i, (tk, p, cond, hit) in enumerate(rows):
        db.execute("INSERT INTO onepct_predictions (ticker, signal_date, prob, conditions, hit_5d) VALUES (?,?,?,?,?)",
                   (tk, (date(2026, 12, 1) - pd.Timedelta(days=i)).isoformat(), p, json.dumps(cond), hit))
    db.commit()


def test_tune_raises_the_level_when_live_results_miss_the_target(tmp_path):
    db = sqlite3.connect(tmp_path / "m.db")
    # odds of 0.935 hit only 75%; 0.96 hits 95%: the target needs a level of 0.94
    rows = [("A", 0.935, [], int(i % 4 != 0)) for i in range(60)] + [("A", 0.96, [], int(i % 20 != 0)) for i in range(60)]
    _preds(db, rows)
    t = onepct.tune(db, 0.90, 0.90, date(2026, 12, 10))
    assert t["level"] == 0.92 and "0.90 -> 0.92" in t["notes"][0]           # at most 0.02 a night
    assert onepct.tune(db, 0.90, 0.90, date(2026, 12, 11))["level"] == 0.94  # then settles where the target is met
    assert onepct.tune(db, 0.90, 0.90, date(2026, 12, 12))["level"] == 0.94
    assert onepct.latest_tuning(db)["level"] == 0.94


def test_tune_holds_back_a_bad_situation_and_releases_it_when_it_recovers(tmp_path):
    db = sqlite3.connect(tmp_path / "m.db")
    bad = "market below its 200-day average"
    _preds(db, [("A", 0.92, [bad], int(i % 2 == 0)) for i in range(20)] + [("B", 0.92, [], 1) for i in range(50)])
    t = onepct.tune(db, 0.90, 0.90, date(2026, 12, 10))
    assert bad in t["held_back"] and "B" not in t["held_back"]
    db.execute("UPDATE onepct_predictions SET hit_5d=1"); db.commit()
    t = onepct.tune(db, 0.90, 0.90, date(2026, 12, 11))
    assert bad not in t["held_back"] and any("releasing" in n for n in t["notes"])


def test_nightly_records_every_prediction_scores_at_5_days_and_respects_held_back(tmp_path):
    panel = {f"S{i}": prices(seed=i) for i in range(4)}
    spy = prices(seed=99, vol=0.01)["Close"]
    today = panel["S0"].index[-1].date()
    bundle = onepct.train(panel, spy, today, min_prob=0.5, watchlist={"W1": prices(seed=7)})
    assert bundle["meta"]["fit_until"] < str(today) and "tested_strong_watchlist" in bundle["meta"]
    db = sqlite3.connect(tmp_path / "m.db")
    cfg = {"stocks": [{"ticker": t, "name": t} for t in panel], "onepct_min_prob": 0.0}
    early = {t: d.iloc[:-20] for t, d in panel.items()}
    db.executescript(onepct.SCHEMA)
    db.execute("INSERT INTO onepct_tuning (made, level, held_back, live) VALUES ('2026-01-01', 0.0, ?, 'x')",
               (json.dumps(["S1"]),)); db.commit()
    sent = onepct.nightly(cfg, db, bundle, early, spy, now=datetime(2026, 1, 5, tzinfo=timezone.utc))
    assert db.execute("SELECT COUNT(*) FROM onepct_predictions").fetchone()[0] == 4
    assert "S1" not in {e["ticker"] for e in sent}                           # held back by too few new results
    onepct.score_due(db, lambda t: panel[t], today)
    assert db.execute("SELECT COUNT(*) FROM onepct_predictions WHERE hit_5d IS NOT NULL").fetchone()[0] == 4
    v = onepct.view(bundle, "S0", panel["S0"], spy, db=db)
    assert "signal_level" in v and "live_record" in v
    assert "live odds" in onepct.report(db)


def test_misses_text_for_the_sunday_reflection(tmp_path):
    db = sqlite3.connect(tmp_path / "m.db")
    onepct.setup(db)
    db.execute("INSERT INTO onepct_predictions (ticker, signal_date, prob, conditions, hit_5d, days_to_hit, dip_pct, alerted) "
               "VALUES ('IREN', date('now','-3 days'), 0.93, ?, 0, 12, -6.5, 1)", (json.dumps(["weak company health"]),))
    db.commit()
    t = onepct.misses_text(db)
    assert t.startswith("[1%] IREN") and "came after 12 days" in t and "weak company health" in t and "alert was sent" in t


def test_conditions():
    c = onepct.conditions({"m200": -0.01, "s200": 0.1, "rsi": 75, "atrp": 0.08}, "distressed")
    assert c == ["market below its 200-day average", "very stretched (RSI over 70)",
                 "very volatile (daily range over 6%)", "weak company health"]


def test_monday_ranks_every_stock_on_finished_days_only(tmp_path):
    panel = {f"S{i}": prices(seed=i) for i in range(4)}
    spy = prices(seed=99, vol=0.01)["Close"]
    today = panel["S0"].index[-1].date()
    bundle = onepct.train(panel, spy, today, min_prob=0.5)
    db = sqlite3.connect(tmp_path / "m.db")
    cfg = {"stocks": [{"ticker": t, "name": t} for t in [*panel, "GONE"]], "onepct_min_prob": 0.0}
    now = datetime(today.year, today.month, today.day, 7, tzinfo=timezone.utc)
    e = onepct.monday(cfg, db, bundle, panel, spy, now=now)
    notes = e["context"]["notes"]
    prev = panel["S0"].index[-2].date()
    assert e["kind"] == "monday_prices" and "4 signals" in e["title"] and notes[-1] == f"From the close of {prev}."
    assert f"{panel['S0']['Close'].iloc[-2]:.2f}" in next(n for n in notes if " S0:" in n)
    assert any("GONE" in n for n in notes)
    odds = [int(n.split(": ")[1].split("%")[0]) for n in notes[:4]]
    assert odds == sorted(odds, reverse=True)
    assert "no signal, closest" in onepct.monday({**cfg, "onepct_min_prob": 1.1}, db, bundle, panel, spy, now=now)["title"]
    assert db.execute("SELECT COUNT(*) FROM onepct_predictions").fetchone()[0] == 0

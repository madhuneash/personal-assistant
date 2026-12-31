import numpy as np
import pandas as pd

import research


def panel(n_days=3000, n=40, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2007-01-01", periods=n_days)
    drift = np.linspace(-0.0005, 0.001, n)  # stock i has a steady drift: momentum should persist
    close = pd.DataFrame(100 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, (n_days, n)), axis=0)),
                         index=idx, columns=[f"S{i}" for i in range(n)])
    spy = pd.Series(100 * np.exp(np.cumsum(0.0003 + rng.normal(0, 0.008, n_days))), index=idx)
    return close, spy


def test_momentum_leaders_beat_in_a_market_where_momentum_persists():
    close, spy = panel()
    x = research.build(close, spy, {c: ("A" if i % 2 else "B") for i, c in enumerate(close.columns)})
    leaders = research.evaluate((x["rank"] >= 0.7) & x["trend"], x, "leaders")
    laggards = research.evaluate((x["rank"] <= 0.3), x, "laggards")
    assert leaders["all"]["excess_12m_mean_pct"] > laggards["all"]["excess_12m_mean_pct"]
    assert set(leaders) >= {"all", "2010_2017", "2018_on"}
    assert x["resid"].notna().any().any() and x["sector_rank"].notna().any().any()


def test_beats_needs_both_halves_and_both_measures():
    base = {h: {"stock_months": 500, "excess_12m_mean_pct": 2.0, "excess_12m_median_pct": 0.5} for h in ("2010_2017", "2018_on")}
    good = {h: {"stock_months": 500, "excess_12m_mean_pct": 3.0, "excess_12m_median_pct": 1.0} for h in ("2010_2017", "2018_on")}
    mixed = dict(good, **{"2018_on": {"stock_months": 500, "excess_12m_mean_pct": 3.0, "excess_12m_median_pct": 0.1}})
    assert research.beats(good, base) and not research.beats(mixed, base)


def test_clusters_need_three_different_buyers_within_a_month():
    d = pd.to_datetime(["2020-01-02", "2020-01-10", "2020-01-20", "2020-01-25", "2020-06-01", "2020-06-02"])
    buys = pd.DataFrame({"cik": [1, 1, 1, 1, 1, 1], "RPTOWNERCIK": ["a", "a", "b", "c", "a", "b"],
                         "value": [50e3] * 6, "filed": d})
    ev = research.clusters(buys, {"XYZ": 1})
    assert ev == [("XYZ", pd.Timestamp("2020-01-25"))]

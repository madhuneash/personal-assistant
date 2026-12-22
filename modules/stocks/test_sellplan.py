import numpy as np
import pandas as pd

import sellplan


def wave(n=600, seed=1):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    c = 100 + 15 * np.sin(t / 25) + t * 0.02 + rng.normal(0, 0.5, n)
    idx = pd.bdate_range("2023-01-02", periods=n)
    c = pd.Series(c, index=idx)
    return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6})


def test_resistance_above_and_support_below_with_counted_odds_and_your_gain():
    d = wave()
    p = sellplan.plan(d, entry=90.0, targets={"analysts' average target": 140})
    last = p["price"]
    assert p["resistance_above"] and all(r["price"] > last for r in p["resistance_above"])
    assert all(s["price"] < last for s in p["support_below"])
    prices = [r["price"] for r in p["resistance_above"]]
    assert prices == sorted(prices)
    near = p["resistance_above"][0]
    assert 0 <= near["within_3_months"] <= 1 and near["within_1_month"] <= near["within_3_months"]
    assert near["your_gain_pct"] == round((near["price"] / 90 - 1) * 100, 1)
    assert p["your_gain_now_pct"] == round((last / 90 - 1) * 100, 1)
    assert any(r["kind"] == "analysts' average target" for r in p["resistance_above"]) or len(prices) == 5


def test_reach_odds_counts_how_often_the_future_high_got_there():
    idx = pd.bdate_range("2024-01-01", periods=200)
    c = pd.Series(100.0, index=idx)
    h = c.copy()
    h.iloc[::20] = 111  # every 20 days the high pokes 11% up
    assert sellplan.reach_odds(c, h, c, 1.10, 21) == 1.0
    assert sellplan.reach_odds(c, h, c, 1.20, 21) == 0.0

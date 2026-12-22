import numpy as np
import pandas as pd

import timeframes


def bars(n, freq, drift, seed=0):
    rng = np.random.default_rng(seed)
    c = pd.Series(100 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, n))), index=pd.date_range("2005-01-01", periods=n, freq=freq))
    return pd.DataFrame({"Open": c.shift().fillna(c), "High": c * 1.02, "Low": c * 0.98, "Close": c, "Volume": 1e6})


def fake_download(syms, period, interval):
    n, f = (520, "W-FRI") if interval == "1wk" else (240, "MS")
    parts = {"STK": bars(n, f, 0.01, 1), "SPY": bars(n, f, 0.003, 2), "XLK": bars(n, f, 0.004, 3)}
    return pd.concat({s: parts[s] for s in syms}, axis=1)


def test_view_reads_each_time_frame_against_market_and_sector():
    v = timeframes.view("STK", "XLK", download=fake_download)
    assert v["market"] == "SPY" and v["sector_benchmark"] == "XLK"
    for name in ("weekly", "monthly", "yearly"):
        f = v[name]
        assert f["trend"]["state"] in ("uptrend", "downtrend", "mixed")
        assert f["odds"]["times_in_this_state"] > 0 and 0 <= f["odds"]["up_share_in_this_state"] <= 1
        first = next(iter(f["against_market_and_sector"].values()))
        assert first["vs_market_pct"] is not None and first["vs_sector_pct"] is not None
    assert v["yearly"]["against_market_and_sector"]["36_months"]["vs_market_pct"] > 0  # a stronger drift than SPY
    assert v["summary"]["agreement"] in ("aligned up", "aligned down", "mixed")


def test_still_forming_week_and_month():
    today = pd.Timestamp("2026-12-18")
    assert timeframes.still_forming(pd.Timestamp("2026-12-14"), "1wk", today)
    assert not timeframes.still_forming(pd.Timestamp("2026-12-07"), "1wk", today)
    assert timeframes.still_forming(pd.Timestamp("2026-12-01"), "1mo", today)
    assert not timeframes.still_forming(pd.Timestamp("2026-11-01"), "1mo", today)


def test_summary_needs_enough_history_and_a_clear_edge():
    s = timeframes.summary({
        "weekly": {"odds": {"up_share_in_this_state": 0.70, "up_share_any_time": 0.55, "times_in_this_state": 40, "ahead": "next 4 weeks"}},
        "monthly": {"odds": {"up_share_in_this_state": 0.68, "up_share_any_time": 0.58, "times_in_this_state": 30, "ahead": "next 3 months"}},
        "yearly": {"odds": {"up_share_in_this_state": 0.9, "up_share_any_time": 0.6, "times_in_this_state": 3, "ahead": "next 12 months"}}})
    assert s["agreement"] == "aligned up" and s["lean_by_time_frame"]["yearly"].startswith("unclear")

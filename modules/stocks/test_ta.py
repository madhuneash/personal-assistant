import numpy as np
import pandas as pd

import ta


def bars(rows):
    """rows of (open, high, low, close)"""
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="D")
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)
    df["Volume"] = 1000.0
    return df


def falling(n, start=120.0):
    rows, p = [], start
    for _ in range(n):
        rows.append((p, p + 0.5, p - 2.5, p - 2))
        p -= 2
    return rows, p


def rising(n, start=80.0):
    rows, p = [], start
    for _ in range(n):
        rows.append((p, p + 2.5, p - 0.5, p + 2))
        p += 2
    return rows, p


def test_bullish_engulfing_after_a_fall():
    rows, p = falling(10)
    rows.append((p + 3, p + 3.2, p - 0.2, p))          # red
    rows.append((p - 0.5, p + 4.5, p - 0.7, p + 4))    # green, engulfs it
    found = ta.find_patterns(bars(rows))
    assert found["bullish engulfing"].iloc[-1]
    assert not found["bearish engulfing"].iloc[-1]


def test_hammer_only_counts_after_a_fall():
    rows, p = falling(10)
    rows.append((p, p + 0.1, p - 4, p + 0.6))  # long lower shadow, small body at the top
    assert ta.find_patterns(bars(rows))["hammer"].iloc[-1]
    rows, p = rising(10)
    rows.append((p, p + 0.1, p - 4, p + 0.6))
    found = ta.find_patterns(bars(rows))
    assert not found["hammer"].iloc[-1] and found["hanging man"].iloc[-1]


def test_shooting_star_after_a_rise():
    rows, p = rising(10)
    rows.append((p, p + 4, p - 0.1, p - 0.6))
    assert ta.find_patterns(bars(rows))["shooting star"].iloc[-1]


def test_morning_star():
    rows, p = falling(10)
    rows.append((p + 5, p + 5.2, p - 0.2, p))       # long red
    rows.append((p - 1, p - 0.5, p - 1.6, p - 1.2))  # small body
    rows.append((p - 1, p + 4.5, p - 1.1, p + 4))    # green past the middle of the first
    assert ta.find_patterns(bars(rows))["morning star"].iloc[-1]


def test_three_white_soldiers():
    rows, p = falling(10)
    for _ in range(3):
        rows.append((p, p + 4.1, p - 0.1, p + 4))
        p += 3  # next opens inside this body
    assert ta.find_patterns(bars(rows))["three white soldiers"].iloc[-1]


def test_indicators_on_a_steady_rise():
    rows, _ = rising(250)
    t = ta.indicators(bars(rows))
    assert t["close"] > t["sma50"] > t["sma200"]
    assert t["rsi14"] > 70
    assert t["macd"] > 0
    assert t["support20"] < t["close"] <= t["resistance20"]


def test_pattern_stats_compare_with_chance():
    rng = np.random.default_rng(1)
    close = 100 + np.cumsum(rng.normal(0, 1, 600))
    open_ = close + rng.normal(0, 0.8, 600)
    df = bars(list(zip(open_, np.maximum(open_, close) + 0.5, np.minimum(open_, close) - 0.5, close)))
    found, directions, kinds = ta.detect(df)
    stats = ta.pattern_stats(df, horizon=5, found=found, directions=directions)
    assert set(stats) == set(directions)
    assert set(ta.CHART_PATTERNS) <= set(stats)
    for s in stats.values():
        assert 0 <= s["base_rate"] <= 1
        if s["n"]:
            assert abs(s["edge"] - (s["hit_rate"] - s["base_rate"])) < 2e-3
            assert 0 <= s["p"] <= 1


def test_useful_needs_samples_edge_and_not_luck():
    assert ta.useful({"n": 30, "edge": 0.15, "p": 0.04})
    assert not ta.useful({"n": 3, "edge": 0.3, "p": 0.01})
    assert not ta.useful({"n": 50, "edge": 0.01, "p": 0.05})
    assert not ta.useful({"n": 10, "edge": 0.1, "p": 0.3})  # 6 of 10 against 50% is easily luck
    assert not ta.useful({"n": 0, "edge": None, "p": None})


def test_luck_test():
    assert ta._tail(10, 10, 0.5) == 0.5 ** 10
    assert abs(ta._tail(10, 0, 0.5) - 1) < 1e-12
    assert ta._tail(40, 28, 0.5) < 0.01 < ta._tail(10, 6, 0.5)


def test_talib_patterns_when_installed():
    import pytest
    pytest.importorskip("talib")
    rows, p = falling(10)
    rows.append((p + 3, p + 3.2, p - 0.2, p))
    rows.append((p - 0.5, p + 4.5, p - 0.7, p + 4))
    found, directions, kinds = ta.detect(bars(rows * 3))
    assert "engulfing pattern (bullish)" in kinds  # TA-Lib names: only patterns that occur get a column
    assert all(directions[k] in (1, -1) for k in directions)
    assert any(name.endswith("(bullish)") for name in found.columns if found[name].any())


def with_volume(rows, volumes):
    df = bars(rows)
    df["Volume"] = volumes
    return df


def test_breakout_needs_volume():
    rows = [(100, 101, 99, 100)] * 30 + [(100, 106, 100, 105)]
    quiet = ta.chart_patterns(with_volume(rows, [1000.0] * 31))
    loud = ta.chart_patterns(with_volume(rows, [1000.0] * 30 + [3000.0]))
    assert not quiet["breakout above 20-day high on volume"].iloc[-1]
    assert loud["breakout above 20-day high on volume"].iloc[-1]


def test_golden_cross():
    close = [100 - i * 0.2 for i in range(200)] + [60 + i * 1.5 for i in range(80)]
    rows = [(c, c + 1, c - 1, c) for c in close]
    found = ta.chart_patterns(bars(rows))["golden cross (50-day over 200-day)"]
    assert found.sum() == 1


def test_double_bottom_breakout():
    path = [100 - i for i in range(12)]          # fall to 88
    path += [88 + i for i in range(1, 9)]        # rally to 96 (the neckline)
    path += [96 - i for i in range(1, 9)]        # back to 88
    path += [88 + i for i in range(1, 12)]       # up through 96
    rows = [(c, c + 0.5, c - 0.5, c) for c in path]
    found = ta.chart_patterns(bars(rows))["double bottom breakout"]
    assert found.sum() == 1
    assert path[int(np.argmax(found.to_numpy()))] > 96.5


def test_outlook_never_claims_high_confidence():
    daily = {"close": 120, "sma50": 110, "sma200": 100, "macd_hist": 1, "rsi14": 55, "atr14": 3}
    sig = [{"pattern": "hammer", "direction": 1, "n": 20, "edge": 0.2, "hit_rate": 0.7, "base_rate": 0.5,
            "horizon_bars": 5}]
    o = ta.outlook(daily, sig, [1, 1])
    assert o["direction"] == "up" and o["confidence"] == "moderate"
    assert o["typical_day_range"] == [117, 123]
    down = ta.outlook({"close": 90, "sma50": 100, "sma200": 110, "macd_hist": -1}, [], [-1])
    assert down["direction"] == "down"
    assert ta.outlook({}, [], [])["direction"] == "sideways"


def test_talib_indecision_candles_have_no_direction_and_gravestone_is_bearish():
    import pytest
    pytest.importorskip("talib")
    rows, p = rising(15)
    rows.append((p, p + 5, p - 0.01, p + 0.01))  # gravestone doji: tiny body at the low, long upper shadow
    found, directions, kinds = ta.detect(bars(rows))
    assert directions.get("gravestone doji (bearish)") == -1
    assert "gravestone doji (bullish)" not in directions
    assert not any(n.startswith(("doji (", "spinning top", "high-wave", "rickshaw")) for n in directions)

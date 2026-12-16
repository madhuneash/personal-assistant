"""Technical analysis on price bars: indicators, candlestick patterns and how often each pattern has worked.

Everything is computed from the numbers (open, high, low, close, volume). No chart pictures, no model.
Bars are a pandas DataFrame with columns Open, High, Low, Close, Volume, oldest first.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# name -> direction the pattern is said to point: +1 up, -1 down
PATTERNS = {
    "hammer": 1,
    "inverted hammer": 1,
    "bullish engulfing": 1,
    "piercing line": 1,
    "morning star": 1,
    "three white soldiers": 1,
    "bullish harami": 1,
    "hanging man": -1,
    "shooting star": -1,
    "bearish engulfing": -1,
    "dark cloud cover": -1,
    "evening star": -1,
    "three black crows": -1,
    "bearish harami": -1,
}


def _parts(df: pd.DataFrame):
    o, h, l, c = (df[k].astype(float) for k in ("Open", "High", "Low", "Close"))
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    return o, h, l, c, body, rng, upper, lower


def find_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """One boolean column per pattern, True on the bar that completes it."""
    o, h, l, c, body, rng, upper, lower = _parts(df)
    green, red = c > o, c < o
    avg_body = body.rolling(10, min_periods=5).mean().shift(1)
    long_body = body > avg_body
    small = body <= 0.3 * avg_body
    # trend before the bar: the close a bar ago against the close six bars ago
    down = c.shift(1) < c.shift(6)
    up = c.shift(1) > c.shift(6)
    po, pc, pbody = o.shift(1), c.shift(1), body.shift(1)
    pgreen, pred = pc > po, pc < po

    hammer_shape = (lower >= 2 * body) & (upper <= 0.5 * body.clip(lower=1e-9) + 0.1 * rng) & (body > 0)
    inverted_shape = (upper >= 2 * body) & (lower <= 0.5 * body.clip(lower=1e-9) + 0.1 * rng) & (body > 0)

    out = pd.DataFrame(index=df.index)
    out["hammer"] = down & hammer_shape
    out["hanging man"] = up & hammer_shape
    out["inverted hammer"] = down & inverted_shape
    out["shooting star"] = up & inverted_shape
    out["bullish engulfing"] = down & pred & green & (o <= pc) & (c >= po) & (body > pbody)
    out["bearish engulfing"] = up & pgreen & red & (o >= pc) & (c <= po) & (body > pbody)
    out["piercing line"] = down & pred & long_body.shift(1, fill_value=False) & green & (o < pc) \
        & (c > (po + pc) / 2) & (c < po)
    out["dark cloud cover"] = up & pgreen & long_body.shift(1, fill_value=False) & red & (o > pc) \
        & (c < (po + pc) / 2) & (c > po)
    out["bullish harami"] = down & pred & long_body.shift(1, fill_value=False) & green \
        & (np.maximum(o, c) <= po) & (np.minimum(o, c) >= pc) & (body < pbody)
    out["bearish harami"] = up & pgreen & long_body.shift(1, fill_value=False) & red \
        & (np.maximum(o, c) <= pc) & (np.minimum(o, c) >= po) & (body < pbody)

    o2, c2 = o.shift(2), c.shift(2)
    first_long = long_body.shift(2, fill_value=False)
    middle_small = small.shift(1, fill_value=False)
    trend2_down = c.shift(2) < c.shift(7)
    trend2_up = c.shift(2) > c.shift(7)
    out["morning star"] = trend2_down & (c2 < o2) & first_long & middle_small & green & (c > (o2 + c2) / 2)
    out["evening star"] = trend2_up & (c2 > o2) & first_long & middle_small & red & (c < (o2 + c2) / 2)

    def soldiers(sign):
        ok = pd.Series(True, index=df.index)
        for k in range(3):
            ok &= (sign * (c.shift(k) - o.shift(k)) > 0) & long_body.shift(k, fill_value=False)
            if k < 2:
                ok &= sign * (c.shift(k) - c.shift(k + 1)) > 0
                # each opens inside the previous body
                lo = np.minimum(o.shift(k + 1), c.shift(k + 1))
                hi = np.maximum(o.shift(k + 1), c.shift(k + 1))
                ok &= (o.shift(k) >= lo) & (o.shift(k) <= hi)
        return ok

    out["three white soldiers"] = soldiers(1) & (upper <= 0.3 * body)
    out["three black crows"] = soldiers(-1) & (lower <= 0.3 * body)
    return out.fillna(False).astype(bool)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0)


def indicators(df: pd.DataFrame) -> dict:
    """Latest values of the usual indicators, rounded for reading."""
    c = df["Close"].astype(float)
    h, l, v = df["High"].astype(float), df["Low"].astype(float), df["Volume"].astype(float)
    ema12, ema26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14, min_periods=5).mean()
    sma = {n: c.rolling(n, min_periods=n).mean() for n in (20, 50, 200)}
    sd20 = c.rolling(20, min_periods=20).std()
    vol_avg = v.rolling(20, min_periods=5).mean().shift(1)

    def last(s):
        x = s.iloc[-1] if len(s) else np.nan
        return None if pd.isna(x) else round(float(x), 4)

    close = last(c)
    out = {
        "close": close,
        "change_pct": last((c / c.shift(1) - 1) * 100),
        "sma20": last(sma[20]), "sma50": last(sma[50]), "sma200": last(sma[200]),
        "rsi14": last(rsi(c)),
        "macd": last(macd), "macd_signal": last(signal), "macd_hist": last(macd - signal),
        "atr14": last(atr),
        "bb_upper": last(sma[20] + 2 * sd20), "bb_lower": last(sma[20] - 2 * sd20),
        "volume_ratio": last(v / vol_avg),
        "support20": last(l.rolling(20, min_periods=5).min()),
        "resistance20": last(h.rolling(20, min_periods=5).max()),
        "support60": last(l.rolling(60, min_periods=20).min()),
        "resistance60": last(h.rolling(60, min_periods=20).max()),
    }
    return out


# TA-Lib candles that only show indecision: their +/- is the candle's colour or just "found", not a direction
TALIB_NO_DIRECTION = {"CDLDOJI", "CDLLONGLEGGEDDOJI", "CDLRICKSHAWMAN", "CDLSPINNINGTOP", "CDLHIGHWAVE",
                      "CDLSHORTLINE"}
# TA-Lib marks these +100 when found; the usual reading points one way
TALIB_FIXED = {"CDLGRAVESTONEDOJI": -1, "CDLDRAGONFLYDOJI": 1, "CDLTAKURI": 1}


def talib_patterns(df: pd.DataFrame) -> tuple[pd.DataFrame, dict] | None:
    """All 61 TA-Lib candlestick patterns, or None when TA-Lib is not installed.

    TA-Lib marks a bullish reading +100 (+200 confirmed) and a bearish one -100/-200. Patterns that can point
    either way become two columns, "<name> (bullish)" and "<name> (bearish)".
    """
    try:
        import talib
        from talib import abstract
    except ImportError:
        return None
    o, h, l, c = (df[k].astype(float).to_numpy() for k in ("Open", "High", "Low", "Close"))
    cols, directions = {}, {}
    for fn in talib.get_function_groups()["Pattern Recognition"]:
        if fn in TALIB_NO_DIRECTION:
            continue
        name = abstract.Function(fn).info["display_name"].lower()
        out = getattr(talib, fn)(o, h, l, c)
        if fn in TALIB_FIXED:  # TA-Lib only says "found" (+100); use the usual reading
            sign = TALIB_FIXED[fn]
            key = f"{name} ({'bullish' if sign > 0 else 'bearish'})"
            if (out != 0).any():
                cols[key], directions[key] = out != 0, sign
            continue
        for sign, word in ((1, "bullish"), (-1, "bearish")):
            hit = (out * sign) > 0
            if hit.any():
                key = f"{name} ({word})"
                cols[key], directions[key] = hit, sign
    return pd.DataFrame(cols, index=df.index, dtype=bool), directions


CHART_PATTERNS = {
    "breakout above 20-day high on volume": 1,
    "breakdown below 20-day low on volume": -1,
    "golden cross (50-day over 200-day)": 1,
    "death cross (50-day under 200-day)": -1,
    "double bottom breakout": 1,
    "double top breakdown": -1,
}


def chart_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """Price shapes wider than one or three candles, each True on the bar that confirms it."""
    h, l, c = (df[k].astype(float) for k in ("High", "Low", "Close"))
    v = df["Volume"].astype(float)
    loud = v >= 1.5 * v.rolling(20, min_periods=10).mean().shift(1)
    hi20, lo20 = h.rolling(20, min_periods=20).max().shift(1), l.rolling(20, min_periods=20).min().shift(1)
    s50, s200 = c.rolling(50, min_periods=50).mean(), c.rolling(200, min_periods=200).mean()
    out = pd.DataFrame(index=df.index)
    out["breakout above 20-day high on volume"] = (c > hi20) & (c.shift(1) <= hi20.shift(1)) & loud
    out["breakdown below 20-day low on volume"] = (c < lo20) & (c.shift(1) >= lo20.shift(1)) & loud
    out["golden cross (50-day over 200-day)"] = (s50 > s200) & (s50.shift(1) <= s200.shift(1))
    out["death cross (50-day under 200-day)"] = (s50 < s200) & (s50.shift(1) >= s200.shift(1))
    out["double bottom breakout"] = _double(h.to_numpy(), l.to_numpy(), c.to_numpy(), bottom=True)
    out["double top breakdown"] = _double(h.to_numpy(), l.to_numpy(), c.to_numpy(), bottom=False)
    return out.fillna(False).astype(bool)


def _double(h, l, c, bottom: bool, near=0.03, depth=0.05, span=(10, 60), side=3):
    """Two swing lows (highs) within 3% of each other 10-60 bars apart, a peak (trough) at least 5% away
    between them, and a close that crosses that peak (the neckline) for the first time."""
    sign = 1 if bottom else -1
    lows = l if bottom else -h
    peaks = h if bottom else -l
    closes = c * sign
    n = len(c)
    swing = [i for i in range(side, n - side)
             if lows[i] == min(lows[i - side:i + side + 1])]
    out = np.zeros(n, dtype=bool)
    for j_idx, j in enumerate(swing):
        for i in swing[:j_idx]:
            if not span[0] <= j - i <= span[1]:
                continue
            a, b = abs(lows[i]), abs(lows[j])
            if abs(a - b) > near * max(a, b):
                continue
            neck = max(peaks[i:j + 1]) if bottom else -max(peaks[i:j + 1])
            if abs(neck - lows[i] * sign) < depth * a:
                continue
            level = neck * sign
            for k in range(j + side, min(n, j + span[1])):  # the second swing is only known `side` bars later
                if closes[k] > level:
                    if closes[k - 1] <= level:
                        out[k] = True
                    break
    return out


def detect(df: pd.DataFrame) -> tuple[pd.DataFrame, dict, dict]:
    """Every pattern on every bar: (found, direction by name, kind by name: candle or chart).

    Candles come from TA-Lib when it is installed (61 patterns), else from find_patterns (14).
    """
    lib = talib_patterns(df)
    candles, cdirs = lib if lib is not None else (find_patterns(df), dict(PATTERNS))
    charts = chart_patterns(df)
    found = pd.concat([candles, charts], axis=1)
    kinds = {**{k: "candle" for k in cdirs}, **{k: "chart" for k in CHART_PATTERNS}}
    return found, {**cdirs, **CHART_PATTERNS}, kinds


def _tail(n: int, k: int, p: float) -> float:
    """Chance of k or more hits in n tries at hit chance p (one-sided binomial test)."""
    from math import comb
    return float(sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))


def pattern_stats(df: pd.DataFrame, horizon: int = 5, found: pd.DataFrame | None = None,
                  directions: dict | None = None) -> dict:
    """How each pattern has done on this stock's own history.

    For every past bar that completed a pattern, did the close `horizon` bars later move the way the pattern
    points? `base_rate` is how often the price moved that way after ANY bar, so a pattern is only worth
    anything when its hit rate beats the base rate (`edge` > 0). `p` is the chance of doing at least that well
    by luck alone; with dozens of patterns tested, some will look good by luck, so `useful` asks for a small p.
    """
    if found is None:
        found, directions, _ = detect(df)
    directions = directions or PATTERNS
    c = df["Close"].astype(float).to_numpy()
    if len(c) <= horizon + 10:
        return {}
    fwd = np.full(len(c), np.nan)
    fwd[:-horizon] = c[horizon:] / c[:-horizon] - 1
    valid = ~np.isnan(fwd)
    base_up = float((fwd[valid] > 0).mean())
    stats = {}
    for name, direction in directions.items():
        mask = found[name].to_numpy() & valid
        n = int(mask.sum())
        base = base_up if direction > 0 else 1 - base_up
        if n == 0:
            stats[name] = {"n": 0, "hit_rate": None, "base_rate": round(base, 3), "edge": None,
                           "avg_move_pct": None, "p": None}
            continue
        hits = int(((fwd[mask] * direction) > 0).sum())
        rate = hits / n
        stats[name] = {"n": n, "hit_rate": round(rate, 3), "base_rate": round(base, 3),
                       "edge": round(rate - base, 3), "avg_move_pct": round(float(fwd[mask].mean() * 100), 2),
                       "p": round(_tail(n, hits, base), 4)}
    return stats


def latest_signals(df: pd.DataFrame, horizon: int, lookback: int = 1) -> list[dict]:
    """Patterns completed on the last `lookback` bars, each with its track record on this stock."""
    found, directions, kinds = detect(df)
    stats = pattern_stats(df, horizon, found, directions)
    out = []
    for i in range(1, lookback + 1):
        if len(found) < i:
            break
        row = found.iloc[-i]
        for name in directions:
            if row[name]:
                out.append({"pattern": name, "kind": kinds[name], "direction": directions[name],
                            "bar": str(found.index[-i]), "horizon_bars": horizon, **stats.get(name, {})})
    return out


def useful(signal: dict, min_n: int = 8, min_edge: float = 0.05, max_p: float = 0.1) -> bool:
    """A pattern counts only when it has happened often enough here, beat the base rate clearly, and that is
    unlikely to be luck."""
    p = signal.get("p")
    return ((signal.get("n") or 0) >= min_n and (signal.get("edge") or 0) >= min_edge
            and p is not None and p <= max_p)


def outlook(daily: dict, signals: list[dict], news_impacts: list[int], live: float | None = None) -> dict:
    """Combine trend, momentum, proven patterns and confirmed news into a direction with a reason list.

    Confidence is never "high": chart patterns and headlines explain a little of short-term price moves at best.
    `live` is the latest price (the indicators use finished daily bars); the typical range is centred on it.
    """
    score, reasons = 0.0, []
    close, s50, s200 = daily.get("close"), daily.get("sma50"), daily.get("sma200")
    if close and s50:
        score += 1 if close > s50 else -1
        reasons.append(f"price {'above' if close > s50 else 'below'} its 50-day average")
    if s50 and s200:
        score += 1 if s50 > s200 else -1
        reasons.append(f"50-day average {'above' if s50 > s200 else 'below'} the 200-day (longer trend "
                       f"{'up' if s50 > s200 else 'down'})")
    hist = daily.get("macd_hist")
    if hist is not None:
        score += 0.5 if hist > 0 else -0.5
        reasons.append(f"MACD momentum {'positive' if hist > 0 else 'negative'}")
    r = daily.get("rsi14")
    if r is not None and r >= 70:
        score -= 0.5
        reasons.append(f"RSI {r:.0f}: overbought, pullbacks are common")
    elif r is not None and r <= 30:
        score += 0.5
        reasons.append(f"RSI {r:.0f}: oversold, rebounds are common")
    for s in signals:  # already filtered by `useful` with the watchlist's thresholds
        score += s["direction"] * min(s["edge"] * 10, 1.0)
        reasons.append(f"{s['pattern']} ({s['horizon_bars']} bars): worked {s['hit_rate']:.0%} of {s['n']} "
                       f"times here vs {s['base_rate']:.0%} by chance")
    for impact in news_impacts:
        score += 1.5 * impact
    if news_impacts:
        ups, downs = news_impacts.count(1), news_impacts.count(-1)
        reasons.append(f"confirmed news: {ups} positive, {downs} negative")
    direction = "up" if score >= 1 else "down" if score <= -1 else "sideways"
    confidence = "moderate" if abs(score) >= 2.5 else "low"
    atr = daily.get("atr14")
    rng = None
    centre = live or close
    if centre and atr:
        rng = [round(centre - atr, 2), round(centre + atr, 2)]
    return {"direction": direction, "confidence": confidence, "score": round(score, 2), "reasons": reasons,
            "typical_day_range": rng}

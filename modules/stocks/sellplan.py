"""Sell plan for a holder: the next resistance levels above the price and support below, how often this stock's own
history reached each one within 1 and 3 months, the holder's gain at each, and stop levels.

Resistance and support come from swing highs and lows (a high or low of the 10 trading days either side), grouped
when they are within one ATR, plus the 52-week high, the 50- and 200-day averages and the analysts' targets. The odds
are counted, not modelled: of all past days, the share where the high of the next 21 or 63 days reached that far.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SWING = 10


def _atr(h, lo, c, n: int = 20) -> pd.Series:
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def swings(series: pd.Series, high: bool, window: int = SWING) -> list[float]:
    roll = series.rolling(2 * window + 1, center=True)
    pick = series == (roll.max() if high else roll.min())
    return [float(x) for x in series[pick].dropna()]


def cluster(levels: list[float], width: float) -> list[dict]:
    out: list[dict] = []
    for x in sorted(levels):
        if out and x - out[-1]["top"] <= width:
            g = out[-1]
            g["prices"].append(x)
            g["top"] = x
        else:
            out.append({"prices": [x], "top": x})
    return [{"price": float(np.mean(g["prices"])), "touches": len(g["prices"])} for g in out]


def reach_odds(c: pd.Series, h: pd.Series, lo: pd.Series, ratio: float, days: int) -> float | None:
    """Share of past days where the next `days` days' high (ratio above 1) or low (below 1) got that far."""
    if len(c) < days + 60:
        return None
    if ratio >= 1:
        fut = h[::-1].rolling(days).max()[::-1].shift(-1)
        hit = fut / c >= ratio
    else:
        fut = lo[::-1].rolling(days).min()[::-1].shift(-1)
        hit = fut / c <= ratio
    hit = hit[:-days]
    return round(float(hit.mean()), 3) if len(hit) else None


def plan(daily: pd.DataFrame, entry: float | None = None, targets: dict | None = None) -> dict:
    d = daily.rename(columns=str.lower).dropna(subset=["close"])
    c, h, lo = d["close"], d["high"], d["low"]
    last = float(c.iloc[-1])
    a = float(_atr(h, lo, c).iloc[-1])
    recent = d.iloc[-504:]  # two years of swings
    up = [x for x in swings(recent["high"], True) if x > last * 1.005]
    down = [x for x in swings(recent["low"], False) if x < last * 0.995]
    sma50, sma200 = float(c.rolling(50).mean().iloc[-1]), float(c.rolling(200).mean().iloc[-1])
    hi52 = float(h.iloc[-252:].max())

    def odds(level: float) -> dict:
        r = level / last
        return {"within_1_month": reach_odds(c, h, lo, r, 21), "within_3_months": reach_odds(c, h, lo, r, 63)}

    res = [dict(g, kind="swing high") for g in cluster(up, a)][:4]
    extra = [("52-week high", hi52), ("50-day average", sma50), ("200-day average", sma200)]
    for name, val in (targets or {}).items():
        if val:
            extra.append((name, float(val)))
    for name, val in extra:
        if val > last * 1.005 and not any(abs(val - r["price"]) <= a * 0.5 for r in res):
            res.append({"price": val, "touches": None, "kind": name})
    res = sorted(res, key=lambda r: r["price"])[:5]
    sup = [dict(g, kind="swing low") for g in cluster(down, a)][-3:]
    for name, val in (("50-day average", sma50), ("200-day average", sma200)):
        if val < last * 0.995 and not any(abs(val - s["price"]) <= a * 0.5 for s in sup):
            sup.append({"price": val, "touches": None, "kind": name})
    sup = sorted(sup, key=lambda s: -s["price"])[:4]
    for r in res:
        r.update(odds(r["price"]), price=round(r["price"], 2), pct_from_now=round((r["price"] / last - 1) * 100, 1))
        if entry:
            r["your_gain_pct"] = round((r["price"] / entry - 1) * 100, 1)
    for s in sup:
        s.update(odds(s["price"]), price=round(s["price"], 2), pct_from_now=round((s["price"] / last - 1) * 100, 1))
        if entry:
            s["your_gain_pct"] = round((s["price"] / entry - 1) * 100, 1)
    hi60 = float(h.iloc[-60:].max())
    out = {
        "price": round(last, 2), "atr20": round(a, 2),
        "resistance_above": res, "support_below": sup,
        "stops": {"trailing_3_atr_below_recent_high": round(hi60 - 3 * a, 2) if hi60 - 3 * a < last else None,
                  "below_nearest_support": round(sup[0]["price"] - 0.5 * a, 2) if sup else None,
                  "long_term_trend_200d": round(sma200, 2)},
        "in_uptrend": last > sma200,
        "how_measured": "resistance from swing highs over 2 years, the 52-week high, moving averages and analyst "
                        "targets; odds are how often this stock's own past prices got that far within 1 and 3 months",
        "long_term_note": "for a long-term holder, tests here found selling on chart weakness alone often missed the "
                          "rebound; the stronger reasons to sell are the company's health turning weak, news that "
                          "breaks the reason you bought, or a price far above the analysts' targets and its peers",
    }
    if entry:
        out["your_entry"] = round(float(entry), 2)
        out["your_gain_now_pct"] = round((last / entry - 1) * 100, 1)
    return out

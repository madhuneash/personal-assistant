"""The chart read on weekly, monthly and yearly time frames, each against the market and the sector.

For each time frame: the trend (price against its moving averages and their slope), RSI, candlestick and chart
patterns completed on the last two finished bars and on the bar still forming, each with its track record on that
time frame for this stock, and the stock's return against the market and its sector. The odds are counted from
this stock's own history: of all past bars in the same trend state, how often was it up, and how often did it beat
the market, over the next month (weekly), quarter (monthly) and year (yearly).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import ta

FRAMES = {  # name: (bar, moving average for the trend, bars ahead for the odds, what that ahead means)
    "weekly": ("1wk", 40, 4, "next 4 weeks"),
    "monthly": ("1mo", 10, 3, "next 3 months"),
    "yearly": ("1mo", 12, 12, "next 12 months"),
}


def market_symbol(ticker: str) -> str:
    return "^FTSE" if ticker.endswith(".L") else "^FCHI" if ticker.endswith(".PA") else "SPY"


def _bars(df: pd.DataFrame) -> pd.DataFrame:
    cols = [k for k in ("Open", "High", "Low", "Close", "Volume") if k in df]
    d = df[cols].astype(float).dropna(subset=["Open", "High", "Low", "Close"])
    if "Volume" not in d:
        d["Volume"] = 0.0
    return d[(d["High"] >= d["Low"]) & (d["Close"] > 0)]


def trend_state(c: pd.Series, n: int) -> pd.Series:
    """+1 above a rising average, -1 below a falling one, 0 otherwise."""
    ma = c.rolling(n).mean()
    rising = ma > ma.shift(4 if n >= 10 else 2)
    return pd.Series(np.where((c > ma) & rising, 1, np.where((c < ma) & ~rising, -1, 0)), index=c.index).where(ma.notna())


def odds_in_state(c: pd.Series, mkt: pd.Series | None, state: pd.Series, ahead: int) -> dict:
    fwd = c.shift(-ahead) / c - 1
    now = state.iloc[-1]
    same = (state == now) & fwd.notna()
    out = {"state_now": {1: "uptrend", -1: "downtrend", 0: "mixed"}.get(now, "unknown"),
           "times_in_this_state": int(same.sum()),
           "up_share_in_this_state": round(float((fwd[same] > 0).mean()), 3) if same.sum() else None,
           "up_share_any_time": round(float((fwd.dropna() > 0).mean()), 3) if fwd.notna().any() else None,
           "median_move_in_this_state_pct": round(float(fwd[same].median() * 100), 1) if same.sum() else None}
    if mkt is not None:
        m = mkt.reindex(c.index).ffill()
        ex = fwd - (m.shift(-ahead) / m - 1)
        ok = same & ex.notna()
        out["beat_market_share_in_this_state"] = round(float((ex[ok] > 0).mean()), 3) if ok.sum() else None
        out["beat_market_share_any_time"] = round(float((ex.dropna() > 0).mean()), 3) if ex.notna().any() else None
    return out


def versus(c: pd.Series, other: pd.Series | None, bars: int) -> float | None:
    if other is None or len(c) <= bars:
        return None
    o = other.reindex(c.index).ffill()
    if pd.isna(o.iloc[-1 - bars]) or pd.isna(o.iloc[-1]):
        return None
    return round(((c.iloc[-1] / c.iloc[-1 - bars]) - (o.iloc[-1] / o.iloc[-1 - bars])) * 100, 1)


def read_frame(name: str, df: pd.DataFrame, mkt: pd.Series | None, sector: pd.Series | None,
               forming: bool) -> dict:
    _, n, ahead, label = FRAMES[name]
    d = _bars(df)
    done = d.iloc[:-1] if forming and len(d) > 1 else d
    c = done["Close"]
    if len(c) < n + ahead + 10:
        return {"note": f"not enough {name} history ({len(c)} bars)"}
    st = trend_state(c, n)
    ma = c.rolling(n).mean()
    look = {"weekly": (1, 4, 13), "monthly": (1, 3, 6), "yearly": (12, 24, 36)}[name]
    rel = {}
    for b in look:
        key = f"{b}_{'weeks' if name == 'weekly' else 'months'}"
        rel[key] = {"vs_market_pct": versus(c, mkt, b), "vs_sector_pct": versus(c, sector, b)}
    ratio = c / mkt.reindex(c.index).ffill() if mkt is not None else None
    candles = name != "yearly"  # the yearly read uses monthly bars: its candles are the monthly ones
    signals = ([dict(s, passes_tests=ta.useful(s)) for s in ta.latest_signals(done, horizon=ahead, lookback=2)]
               if candles else [])
    now_forming = []
    if candles and forming and len(d) > len(done):
        now_forming = [{"pattern": s["pattern"], "direction": "up" if s["direction"] > 0 else "down",
                        "note": "on the bar still forming; it can change before the bar closes"}
                       for s in ta.latest_signals(d, horizon=ahead, lookback=1)]
    rsi = ta.rsi(c).iloc[-1]
    return {
        "bars": len(c), "last_close": round(float(c.iloc[-1]), 2),
        "trend": {"state": {1: "uptrend", -1: "downtrend", 0: "mixed"}.get(st.iloc[-1], "unknown"),
                  "average": f"{n}-bar", "average_now": round(float(ma.iloc[-1]), 2),
                  "pct_from_average": round(float((c.iloc[-1] / ma.iloc[-1] - 1) * 100), 1)},
        "rsi14": round(float(rsi), 1) if pd.notna(rsi) else None,
        "against_market_and_sector": rel,
        "relative_strength_rising": (bool(ratio.iloc[-1] > ratio.rolling(10).mean().iloc[-1])
                                     if ratio is not None and ratio.notna().sum() > 12 else None),
        "patterns_completed": [{"pattern": s["pattern"], "direction": "up" if s["direction"] > 0 else "down",
                                "bar": s["bar"][:10], "worked_pct": round(s["hit_rate"] * 100) if s.get("hit_rate") is not None else None,
                                "chance_pct": round(s["base_rate"] * 100) if s.get("base_rate") is not None else None,
                                "times": s.get("n"), "passes_tests": s["passes_tests"]} for s in signals],
        "patterns_forming": now_forming,
        "odds": dict(odds_in_state(c, mkt, st, ahead), ahead=label),
    }


def summary(frames: dict) -> dict:
    """Which way each time frame leans, from its counted odds against its own base rate."""
    lean = {}
    for name, f in frames.items():
        o = f.get("odds") or {}
        u, base = o.get("up_share_in_this_state"), o.get("up_share_any_time")
        if u is None or base is None or (o.get("times_in_this_state") or 0) < 8:
            lean[name] = "unclear (too little history in this state)"
        elif u - base >= 0.05:
            lean[name] = f"up: {u:.0%} up in this state against {base:.0%} usually ({o['ahead']})"
        elif base - u >= 0.05:
            lean[name] = f"down: {u:.0%} up in this state against {base:.0%} usually ({o['ahead']})"
        else:
            lean[name] = f"no edge: {u:.0%} up in this state, about the usual {base:.0%} ({o['ahead']})"
    ups = sum(v.startswith("up") for v in lean.values())
    downs = sum(v.startswith("down") for v in lean.values())
    return {"lean_by_time_frame": lean,
            "agreement": "aligned up" if ups >= 2 and not downs else "aligned down" if downs >= 2 and not ups
            else "mixed"}


def still_forming(last_bar, interval: str, today: pd.Timestamp | None = None) -> bool:
    """Whether the last bar's week or month is still running (its candle is not finished)."""
    today = (today or pd.Timestamp.now()).normalize()
    t = pd.Timestamp(last_bar).tz_localize(None).normalize()
    if interval == "1wk":
        return today - t < pd.Timedelta(days=7)
    return (t.year, t.month) == (today.year, today.month)


def view(ticker: str, sector_symbol: str | None = None, download=None) -> dict:
    """Weekly, monthly and yearly reads for one stock (about 2 seconds: two downloads)."""
    if download is None:
        import yfinance as yf

        def download(syms, period, interval):
            return yf.download(syms, period=period, interval=interval, auto_adjust=True, group_by="ticker",
                               progress=False, threads=True)
    mkt = market_symbol(ticker)
    syms = [ticker, mkt] + ([sector_symbol] if sector_symbol and sector_symbol not in (ticker, mkt) else [])
    data = {"1wk": download(syms, "10y", "1wk"), "1mo": download(syms, "max", "1mo")}

    def get(interval, sym):
        try:
            df = data[interval][sym].dropna(subset=["Close"])
            return df if len(df) else None
        except (KeyError, TypeError):
            return None
    frames = {}
    for name, (interval, *_rest) in FRAMES.items():
        df = get(interval, ticker)
        if df is None:
            frames[name] = {"note": "no prices"}
            continue
        m, s = get(interval, mkt), get(interval, sector_symbol) if sector_symbol else None
        frames[name] = read_frame(name, df, None if m is None else m["Close"], None if s is None else s["Close"],
                                  forming=still_forming(df.index[-1], interval))
    return {"market": mkt, "sector_benchmark": sector_symbol if sector_symbol != mkt else None,
            **frames, "summary": summary(frames),
            "how_measured": "odds are counted from this stock's own history on each time frame; a pattern counts "
                            "only if it passes its track-record test on that time frame"}

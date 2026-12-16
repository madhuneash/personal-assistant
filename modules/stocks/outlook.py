"""Evidence pack for "what will this stock do?": everything measured, nothing guessed.

    .venv/bin/python outlook.py UNH            # JSON for the Hermes tool stock_outlook
    .venv/bin/python outlook.py "united health" 3

The agent writes the forecast from this pack. Every number in it is measured on the stock's own past or comes
from filings, exchanges, options and broker data, so each reason it gives can point at something real.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

import drivers
import memory
import ta

HOME = Path.home() / ".assistant" / "stocks"
HORIZONS = {"2 days": 2, "3 days": 3, "1 week": 5, "1 month": 21, "2 months": 42, "3 months": 63,
            "6 months": 126, "1 year": 252}

GUIDE = (
    "Write the forecast from this evidence only, for the horizons the owner asked about (default: next few days, "
    "1 month, 3 months, 6-12 months). For each: direction, a likely range, and a chance of that direction. Base "
    "rates first: horizon_stats (this stock's own history, and in its current trend), after_similar_moves for the "
    "next days after a big move; then adjust with chart signals that passed their track-record test, the "
    "options-implied move, recent events and their measured history, drivers (insiders, holders, analysts, "
    "results date), and for months ahead valuation and analyst targets. Give the 3-5 reasons that matter most, "
    "each naming its number from the evidence, and say what would prove the call wrong. Search the web for the "
    "last few days' news if events look thin. Horizon stats overlap: with few separate_periods (under about 10) treat them as weak. Be honest: short-term calls are close to a coin toss unless the "
    "evidence lines up, so never claim more than about 70% for any direction, and say when the evidence is mixed. "
    "Use your_forecast_record and lessons_from_past_misses: apply lessons that fit, and where corrections are active widen or narrow your ranges by range_scale, shift by lean_shift_pct and scale your confidence by chance_slope; say briefly how your past record shaped this answer. End with: analysis, not financial advice.")


def resolve(query: str, cfg: dict | None) -> dict:
    def norm(x: str) -> str:
        return "".join(ch for ch in x.lower() if ch.isalnum())

    q = norm(query)
    for s in (cfg or {}).get("stocks", []):
        names = {norm(s["ticker"]), norm(s["name"])}
        if q in names or any(q in n or n in q for n in names if len(q) >= 3):
            return s
    return {"ticker": query.strip().upper(), "name": query.strip()}


def _stats(rets) -> dict | None:
    rets = np.asarray([r for r in rets if np.isfinite(r)])
    if len(rets) < 8:
        return None
    return {"n": int(len(rets)), "median_pct": round(float(np.median(rets)) * 100, 1),
            "low_pct": round(float(np.percentile(rets, 10)) * 100, 1),
            "high_pct": round(float(np.percentile(rets, 90)) * 100, 1),
            "up_share": round(float((rets > 0).mean()), 2)}


def horizon_stats(close) -> dict:
    """The stock's own returns over each horizon, from every day in its history (80% of them inside low..high),
    and the same only from days in the same trend state as today (above or below its 200-day average)."""
    c = close.to_numpy(dtype=float)
    sma = close.rolling(200).mean().to_numpy()
    above_now = c[-1] > sma[-1] if np.isfinite(sma[-1]) else None
    out = {}
    for label, h in HORIZONS.items():
        if len(c) <= h + 200:
            continue
        idx = np.arange(200, len(c) - h)
        rets = c[idx + h] / c[idx] - 1
        same = idx[(c[idx] > sma[idx]) == above_now] if above_now is not None else idx
        # windows overlap, so the real amount of evidence is the number of separate periods, not of days
        out[label] = {"all": _stats(rets), "same_trend": _stats(c[same + h] / c[same] - 1),
                      "separate_periods": int(len(idx) // h), "separate_periods_same_trend": int(len(same) // h)}
    return {"trend_now": None if above_now is None else ("above" if above_now else "below") + " its 200-day average",
            "horizons": out}


def after_similar_moves(close, days: int = 1) -> dict | None:
    """After past moves as big as the latest `days`-day move (same direction, at least 70% of its size), what
    happened next: the stock's own record of momentum or pull-back."""
    c = close.to_numpy(dtype=float)
    if len(c) < 300:
        return None
    last = c[-1] / c[-1 - days] - 1
    if abs(last) < 0.015:
        return None
    moves = c[days:] / c[:-days] - 1
    hits = [i + days for i in range(len(moves) - 3)
            if np.sign(moves[i]) == np.sign(last) and abs(moves[i]) >= 0.7 * abs(last)]
    picked, lastpick = [], -10
    for i in hits:  # one per episode
        if i - lastpick >= 5 and i < len(c) - 3:
            picked.append(i)
            lastpick = i
    if len(picked) < 6:
        return {"latest_move_pct": round(last * 100, 1), "cases": len(picked), "note": "too few past cases"}
    nxt = {f"next_{k}_days": _stats([c[i + k] / c[i] - 1 for i in picked]) for k in (1, 2, 3)}
    cont = nxt["next_3_days"]["up_share"] if last > 0 else 1 - nxt["next_3_days"]["up_share"]
    k1 = sum(c[i + 1] > c[i] for i in picked)
    k1 = max(k1, len(picked) - k1)  # the more common outcome
    return {"latest_move_pct": round(last * 100, 1), "over_days": days, "cases": len(picked), **nxt,
            "kept_going_share_3d": round(cont, 2),
            # chance that a split this lopsided on the next day comes from a coin toss (two-sided)
            "next_day_luck_p": round(min(1.0, 2 * ta._tail(len(picked), int(k1), 0.5)), 3)}


def fundamentals(ticker: str) -> dict:
    import yfinance as yf
    try:
        i = yf.Ticker(ticker).info or {}
    except Exception:
        return {}
    keys = {"currentPrice": "price", "targetMeanPrice": "analyst_target_mean", "targetLowPrice": "analyst_target_low",
            "targetHighPrice": "analyst_target_high", "numberOfAnalystOpinions": "analysts",
            "recommendationKey": "analyst_consensus", "trailingPE": "pe", "forwardPE": "forward_pe",
            "revenueGrowth": "revenue_growth", "earningsGrowth": "earnings_growth", "profitMargins": "profit_margin",
            "debtToEquity": "debt_to_equity", "fiftyTwoWeekHigh": "high_52w", "fiftyTwoWeekLow": "low_52w",
            "beta": "beta", "sector": "sector", "industry": "industry"}
    out = {v: i.get(k) for k, v in keys.items() if i.get(k) is not None}
    for k in ("revenue_growth", "earnings_growth", "profit_margin"):
        if isinstance(out.get(k), float):
            out[k] = f"{out[k]:.1%}"
    return out


def _r(v, n=2):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), n)


def build(query: str, cfg: dict | None = None, today: date | None = None) -> dict:
    from datetime import datetime, timezone

    from run import analyse, benchmark, fetch_prices

    stock = resolve(query, cfg)
    tk = stock["ticker"]
    try:
        prices = fetch_prices(tk, datetime.now(timezone.utc))
    except Exception:
        return {"error": f"no prices for {tk}; give the exact ticker (e.g. UNH, BNP.PA, BME.L)"}
    a = analyse(prices)
    close = prices["daily_all"]["Close"]
    t = a["tech"]
    tech = {k: _r(v) for k, v in t.items()} if isinstance(t, dict) else {}
    moves = {f"{k}_pct": _r((close.iloc[-1] / close.iloc[-1 - n] - 1) * 100, 1)
             for k, n in (("1d", 1), ("3d", 3), ("1w", 5), ("1m", 21), ("3m", 63), ("1y", 252)) if len(close) > n}
    signals = [{"pattern": s["pattern"], "timeframe": s["timeframe"],
                "direction": "up" if s["direction"] > 0 else "down", "worked_pct": round(s["hit_rate"] * 100),
                "chance_pct": round(s["base_rate"] * 100), "times": s["n"], "luck_p": s.get("p"),
                "bars_ahead": s["horizon_bars"], "passes_tests": ta.useful(s)}
               for s in a["signals"]]
    snap = drivers.snapshot(tk, float(close.iloc[-1]), close, set(), today=today)
    pack = {
        "stock": {"ticker": tk, "name": stock.get("name"), "sector": stock.get("sector"),
                  "benchmark": benchmark(stock)},
        "price": {"last": _r(close.iloc[-1]), "date": str(close.index[-1].date()), "moves": moves},
        "technical": tech,
        "chart_signals_now": signals,
        "after_similar_moves": {"1_day": after_similar_moves(close, 1), "3_days": after_similar_moves(close, 3)},
        "horizon_stats": horizon_stats(close),
        "expected_move_5d": snap.get("expected_move"),
        "drivers": snap.get("context", []) + [e["summary"] for e in snap.get("events", [])],
        "fundamentals": fundamentals(tk),
    }
    dbp = HOME / "memory.db"
    if dbp.exists():
        db = memory.connect(dbp)
        recent = memory.recent(db, tk, days=120)
        pack["memory"] = {
            "recent_events": [{k: r[k] for k in ("event_date", "category", "summary")} for r in recent][:12],
            "measured_past_events": [
                dict(r) for r in db.execute(
                    "SELECT event_date, category, substr(summary,1,200) AS summary, abn_5d FROM events WHERE ticker=? "
                    "AND material=1 AND measured IS NOT NULL ORDER BY event_date DESC LIMIT 12", (tk,))],
            "history_by_type": {c: memory.best_estimate(memory.history(db, tk, stock.get("sector"), c))
                                for c in {r["category"] for r in recent}},
            "estimate_scorecard": memory.scorecard(db),
        }
        import learn
        corr = learn.corrections(db)
        pack["your_forecast_record"] = {"summary": learn.record_text(corr),
                                        "corrections": {b: {k: v for k, v in c.items() if k != "stats"}
                                                        for b, c in corr.items()}}
        pack["lessons_from_past_misses"] = learn.active_lessons(db, tk, stock.get("sector"))
    pack["how_to_answer"] = GUIDE
    return pack


def main(argv: list[str]) -> int:
    import warnings

    import yaml
    warnings.filterwarnings("ignore")
    if not argv:
        print(json.dumps({"error": "usage: outlook.py TICKER-or-NAME"}))
        return 2
    try:
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        cfg = None
    print(json.dumps(build(" ".join(argv), cfg), ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

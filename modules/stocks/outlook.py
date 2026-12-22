"""Evidence pack for "what will this stock do?": everything measured, nothing guessed.

    .venv/bin/python outlook.py UNH            # JSON for the Hermes tool stock_outlook (full evidence)
    .venv/bin/python outlook.py --quick UNH    # last night's forecasts + the live price (falls back to full)

The agent writes the forecast from this pack. Every number in it is measured on the stock's own past or comes
from filings, exchanges, options and broker data, so each reason it gives can point at something real.
"""
from __future__ import annotations

import json
import os
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

import drivers
import memory
import ta

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
HORIZONS = {"2 days": 2, "3 days": 3, "1 week": 5, "1 month": 21, "2 months": 42, "3 months": 63,
            "6 months": 126, "1 year": 252}

GUIDE = (
    "Write the forecast from this evidence only, for the horizons the owner asked about (default: next few days, "
    "1 month, 3 months, 6-12 months). For each: direction, a likely range, and a chance of that direction. Base "
    "rates first: horizon_stats (this stock's own history, and in its current trend), after_similar_moves for the "
    "next days after a big move; then adjust with chart signals that passed their track-record test, the "
    "options-implied move, recent events and their measured history, drivers (insiders, holders, analysts, "
    "results date), and for months ahead valuation and analyst targets. For the owner's long-term questions use "
    "run_watch (momentum leader status, its tested edge, and the buy plan); when they ask what price to buy at, "
    "give run_watch.buy_plan's best price, buy zone, dip odds and where the trend fails, and say waiting can miss "
    "a run that never dips. The buy plan's numbers were tested on momentum leaders: when momentum_leader is false "
    "or unknown, say the stock is not a tested buy signal now, and give the plan's levels as levels to watch, not "
    "as a tested best price. When buy_plan.downtrend is true there is no tested buy price: say so, and give "
    "levels_to_watch and what_the_tests_say. Never refuse a buy-price question: answer it from this evidence. Give the 3-5 reasons that matter most, "
    "each naming its number from the evidence, and say what would prove the call wrong. Search the web for the "
    "last few days' news if events look thin. Horizon stats overlap: with few separate_periods (under about 10) treat them as weak. Be honest: short-term calls are close to a coin toss unless the "
    "evidence lines up, so never claim more than about 70% for any direction, and say when the evidence is mixed. "
    "Use your_forecast_record and lessons_from_past_misses: apply lessons that fit, and where corrections are active widen or narrow your ranges by range_scale, shift by lean_shift_pct and scale your confidence by chance_slope; say briefly how your past record shaped this answer. "
    "memory.unconfirmed_past_events are likely causes of past moves that only a single or untrusted source reported: "
    "use one only where it clearly bears on the question (the same kind of event, or the same issue developing) and "
    "helps explain a bull or bear run, label it unconfirmed, and never base a call or a higher chance on them alone. "
    "End with: analysis, not financial advice.")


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


QUICK_GUIDE = (
    "Quick answer. last_night_forecasts were made by you after the close from the full evidence, and are scored "
    "like all your forecasts. Answer the owner's question from them: for the horizon asked, give the direction, "
    "range and chance, and the reasons in reasoning. Then check what changed since: price_now against start_price "
    "(moved_since_pct), and news_since. If the price has already moved a large part of the range, or news_since "
    "holds something material, adjust the call and say why; otherwise keep it and say nothing material has "
    "changed. Do not search the web unless news_since is material and unexplained. Only if the owner asks about a "
    "horizon beyond 1 month, or explicitly asks for a detailed analysis, call stock_outlook again with mode full. "
    "When the owner asks what price to buy at, or the best price in the near future, answer from run_watch.buy_plan "
    "(best price, buy zone, how often a dip to the wait-for price came within 2 months, the price not to chase "
    "above, and where the uptrend fails) together with the low end of last_night_forecasts' 1-week and 1-month "
    "price_range as the likely near-term dips. The plan's tested best price applies to momentum leaders: when "
    "run_watch.momentum_leader is false or unknown, say so and give the levels as levels to watch; when "
    "buy_plan.downtrend is true there is no tested buy price: say so, and give levels_to_watch, "
    "what_the_tests_say and the near-term dips. Never refuse a "
    "buy-price question: answer it from this evidence. Never claim more "
    "than about 70% for any direction. End with: analysis, not financial advice.")
BUY_SELL = (
    " TIME FRAMES: for direction over weeks, months or a year, read multi_time_frame: each time frame's trend, "
    "RSI, patterns completed (count one only if passes_tests on that time frame), patterns still forming (say they "
    "can change before the bar closes), its return against the market and its sector, and its counted odds (how "
    "often this stock was up, and beat the market, in the same trend state). Say whether the time frames agree "
    "(summary.agreement); when they conflict, the longer time frame matters more for a long-term holder. Combine "
    "this with the news and the company check, and keep chances honest."
    " BUY QUESTIONS (what to buy, at what price, is it worth buying): answer as a fund manager. First the company: "
    "fund_check.screen (health strong, fair, weak or distressed, with its red and amber flags and strengths) and "
    "fund_check.figures (debt, cash, net debt to EBITDA, interest cover, free cash flow, cash runway, share dilution, "
    "Altman Z'', Piotroski F) and fund_check.official_accounts (the official yearly filings: say whether debt, "
    "free cash flow and the share count are getting better or worse over the years), fund_check.gross_profitability "
    "(the one quality measure that beat the market in tests: say whether the stock is in the top 30%), then valuation against fund_check.vs_sector_peers. Then give a verdict: buy, wait, or "
    "look elsewhere. Start from fund_check.suggested_verdict and explain it; you may differ only with a stated "
    "reason from the evidence. For buy, give run_watch.buy_plan's price levels; for wait, the levels to watch and "
    "what would change the verdict; for look elsewhere, name fund_check.alternatives_same_sector with one line each "
    "on why they look healthier. Use fund_check.tested: how companies with this health grade, Z'' zone and F band "
    "did against the market over the next 12 months, and how often they fell 40% or more, in the S&P 500 since 2010, "
    "and its lesson: the grade is a risk filter (more crashes), not a return forecast; say that plainly. If it says "
    "not backtested, say so. "
    "SELL QUESTIONS (I hold it, when to sell, what is the next resistance, what price to sell at; pass entry_price "
    "when the owner says what they paid): use sell_plan. Give the next resistance levels with how often this "
    "stock's own prices reached each within 1 and 3 months and the owner's gain there, and suggest a sell price: "
    "for taking profit, the nearest resistance it reached often enough (about half the time or more within 3 "
    "months); for a higher target, the next one with its lower odds. Give the stop levels (support below, the "
    "trailing stop, the 200-day average for long-term holders) and sell_plan.long_term_note. Check fund_check "
    "too: weak or distressed health, or news that breaks the reason to own it, is a stronger reason to sell than "
    "a chart level. "
    "1% QUESTIONS (will it rise 1% this week, best price to buy for a 1% sell order, which stock is likeliest to "
    "gain 1%): use one_percent: the model's odds of trading 1% above the next open within 5 trading days, whether "
    "that reaches tonight's self-tuned signal level (or is held back by its live record), live_record (how its live predictions really did), the buy (next open) and the sell order (1% above the fill), the gain after "
    "costs, and tested_at_signal_level_or_above (how often +1% came within 5 days, 1 month and 3 months in the unseen test "
    "period, and the typical and worst dips while waiting; it describes signals at the signal level, so below it say "
    "the stock is not a signal now and give tested_any_day as the plain base rate). Give odds, never certainty. "
    "Never refuse a buy or sell question: answer it from this evidence.")
MAX_AGE_DAYS = 4  # a forecast older than this is not used for a quick answer


def one_percent(tk: str, daily, cfg: dict | None = None):
    try:
        import onepct
        import pandas as pd
        import yfinance as yf
        spy = yf.download("SPY", period="2y", interval="1d", auto_adjust=True, progress=False)
        if isinstance(spy.columns, pd.MultiIndex):
            spy.columns = spy.columns.get_level_values(0)
        import memory
        import runwatch
        db = memory.connect(HOME / "memory.db")
        onepct.setup(db)
        health = (runwatch.load_json(HOME / "runwatch_state.json", {}).get("health") or {}).get(tk)
        return onepct.view(onepct.load(), tk, daily, spy["Close"], cfg, db=db, health=health)
    except Exception as e:
        return f"unavailable ({type(e).__name__})"


def live_price(tk: str, live: dict | None = None) -> dict | None:
    import live as live_mod
    entry = (live if live is not None else live_mod.read_live()).get("prices", {}).get(tk)
    if not live_mod.fresh(entry):
        return None
    return {k: entry.get(k) for k in ("price", "change_pct", "session", "time")}


def quick(query: str, cfg: dict | None, db, today: date | None = None, live: dict | None = None) -> dict | None:
    """Last night's practice forecasts with the live price and the news since. None when there is nothing recent."""
    import learn
    today = today or date.today()
    stock = resolve(query, cfg)
    tk = stock["ticker"]
    newest = db.execute("SELECT MAX(made) FROM predictions WHERE ticker=? AND source='practice'", (tk,)).fetchone()[0]
    if not newest or (today - date.fromisoformat(newest)).days > MAX_AGE_DAYS:
        return None
    rows = db.execute("SELECT * FROM predictions WHERE ticker=? AND source='practice' AND made=? ORDER BY horizon",
                      (tk, newest)).fetchall()
    now = live_price(tk, live)
    start = rows[0]["start_price"]
    names = {3: "3 days", 5: "1 week", 21: "1 month"}
    forecasts = [{"horizon": names.get(r["horizon"], f"{r['horizon']} trading days"), "due": r["due"],
                  "expected_move_pct": r["expected"], "range_pct": [r["low"], r["high"]], "chance_pct": r["chance"],
                  "price_range": [_r(start * (1 + r["low"] / 100)), _r(start * (1 + r["high"] / 100))],
                  "reasoning": r["reasoning"]} for r in rows]
    news = [dict(r) for r in db.execute(
        "SELECT event_date, category, substr(summary,1,240) AS summary, impact, material FROM events "
        "WHERE ticker=? AND (event_date>=? OR created>=?) ORDER BY event_date DESC LIMIT 8",
        (tk, newest, rows[0]["created"]))]
    return {
        "mode": "quick",
        "stock": {"ticker": tk, "name": stock.get("name"), "sector": stock.get("sector")},
        "last_night_forecasts": {"made": newest, "start_price": _r(start), "forecasts": forecasts},
        "price_now": now or "no live price (market closed or feed down); last_night start_price is the latest close",
        "moved_since_pct": _r((now["price"] / start - 1) * 100) if now and start else None,
        "news_since": news,
        "your_forecast_record": learn.record_text(learn.corrections(db)),
        "lessons_from_past_misses": [x["text"] for x in learn.active_lessons(db, tk, stock.get("sector"))],
        "how_to_answer": QUICK_GUIDE + BUY_SELL,
    }


def build(query: str, cfg: dict | None = None, today: date | None = None, entry: float | None = None) -> dict:
    from datetime import datetime, timezone

    from run import analyse, benchmark, fetch_prices

    stock = resolve(query, cfg)
    tk = stock["ticker"]
    try:
        prices = fetch_prices(tk, datetime.now(timezone.utc))
    except Exception:
        return {"error": f"no prices for {tk}; give the exact ticker (e.g. UNH, BNP.PA, BME.L)"}
    a = analyse(prices)
    close = prices["daily_all"]["Close"].dropna()  # Yahoo sometimes sends today's row with no price yet
    t = a["tech"]
    tech = {k: _r(v) for k, v in t.items()} if isinstance(t, dict) else {}
    moves = {f"{k}_pct": _r((close.iloc[-1] / close.iloc[-1 - n] - 1) * 100, 1)
             for k, n in (("1d", 1), ("3d", 3), ("1w", 5), ("1m", 21), ("3m", 63), ("1y", 252)) if len(close) > n}
    signals = [{"pattern": s["pattern"], "timeframe": s["timeframe"],
                "direction": "up" if s["direction"] > 0 else "down",
                # a pattern this stock has never completed before has no track record yet
                "worked_pct": None if s["hit_rate"] is None else round(s["hit_rate"] * 100),
                "chance_pct": round(s["base_rate"] * 100), "times": s["n"], "luck_p": s.get("p"),
                "bars_ahead": s["horizon_bars"], "passes_tests": ta.useful(s)}
               for s in a["signals"]]
    snap = drivers.snapshot(tk, float(close.iloc[-1]), close, set(), today=today)
    pack = {
        "stock": {"ticker": tk, "name": stock.get("name"), "sector": stock.get("sector"),
                  "benchmark": benchmark(stock)},
        "price": {"last": _r(close.iloc[-1]), "date": str(close.index[-1].date()), "moves": moves,
                  "live": live_price(tk)},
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
                    "AND material=1 AND verified=1 AND measured IS NOT NULL ORDER BY event_date DESC LIMIT 12",
                    (tk,))],
            "unconfirmed_past_events": memory.unconfirmed(db, tk),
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
    add_plans(pack, tk, prices["daily_all"], entry, sector_symbol=benchmark(stock), cfg=cfg, stock=stock)
    pack["how_to_answer"] = GUIDE + BUY_SELL
    return pack


def run_watch(tk: str, daily) -> dict | None:
    """The nightly run watch's reading (momentum leader or not) and today's buy plan, for long-term questions."""
    import runwatch
    state = runwatch.load_json(runwatch.HOME / "runwatch_state.json", {})
    leader = state.get("status", {}).get(tk)  # None until the nightly run watch has measured this stock
    stats = runwatch.load_json(runwatch.HOME / "runwatch_stats.json", None)
    try:
        plan = runwatch.entry_plan(daily, stats, tk)
    except Exception:
        plan = None
    p = (stats or {}).get("pooled") or {}
    if plan is None:
        return None
    return {"momentum_leader": leader if leader is not None else "unknown (not measured by the nightly scan yet)",
            "what_that_means": "top 30% of the S&P 500 and FTSE 100 by 12-month strength, above its 200-day average, "
                               "market in an uptrend; the one signal that beat the market over months in tests",
            "tested": {"after_becoming_a_leader_12m_excess_pct": p.get("ex252_mean"),
                       "any_stock_12m_excess_pct": p.get("any_day_ex252_mean")},
            "buy_plan": plan}


def add_plans(pack: dict, tk: str, daily, entry: float | None = None, checker=None, sector_symbol: str | None = None,
              frames=None, cfg: dict | None = None, stock: dict | None = None) -> dict:
    """The buy plan (run watch), the fund-manager check, the sell plan and the weekly, monthly and yearly chart
    read, added to an answer pack."""
    import fundcheck
    import sellplan
    import timeframes
    try:
        pack["multi_time_frame"] = (frames or timeframes.view)(tk, sector_symbol)
    except Exception as e:
        pack["multi_time_frame"] = {"error": f"weekly and monthly prices unavailable ({type(e).__name__})"}
    if daily is None or len(daily) < 200:
        return pack
    if checker is None:  # the real tool (tests pass a checker)
        pack["one_percent"] = one_percent(tk, daily, cfg)
    try:
        pack["run_watch"] = run_watch(tk, daily)
    except Exception:
        pack["run_watch"] = None
    rw = pack.get("run_watch") or {}
    plan = rw.get("buy_plan") or {}
    leader = rw.get("momentum_leader") if isinstance(rw.get("momentum_leader"), bool) else None
    try:
        pack["fund_check"] = (checker or fundcheck.check)(tk, leader=leader, downtrend=bool(plan.get("downtrend")),
                                                          extended=bool(plan.get("extended")), cfg=cfg, stock=stock)
    except Exception as e:
        pack["fund_check"] = {"error": f"company accounts unavailable ({type(e).__name__})"}
    f = pack.get("fundamentals") or {}
    targets = {"analysts' average target": f.get("analyst_target_mean"), "analysts' highest target": f.get("analyst_target_high")}
    try:
        pack["sell_plan"] = sellplan.plan(daily, entry, targets)
    except Exception:
        pack["sell_plan"] = None
    return pack


def daily_for(tk: str):
    """Five years of daily prices for a quick answer's plans (about half a second)."""
    try:
        import yfinance as yf
        return yf.Ticker(tk).history(period="5y", auto_adjust=True)
    except Exception:
        return None


def main(argv: list[str]) -> int:
    import warnings

    import yaml
    warnings.filterwarnings("ignore")
    fast = bool(argv) and argv[0] == "--quick"
    argv = argv[1:] if fast else argv
    entry = None
    if len(argv) >= 2 and argv[0] == "--entry":
        try:
            entry = float(argv[1]) if float(argv[1]) > 0 else None
        except ValueError:
            entry = None
        argv = argv[2:]
    if not argv:
        print(json.dumps({"error": "usage: outlook.py [--quick] [--entry PRICE] TICKER-or-NAME"}))
        return 2
    try:
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        cfg = None
    pack = None
    if fast and (HOME / "memory.db").exists():
        pack = quick(" ".join(argv), cfg, memory.connect(HOME / "memory.db"))
    if pack is None:
        pack = build(" ".join(argv), cfg, entry=entry)
        if fast and "error" not in pack:
            pack["mode"] = "full (no forecast from the last few nights for this stock)"
    elif "error" not in pack:
        tk = pack["stock"]["ticker"]
        try:
            pack["fundamentals"] = fundamentals(tk)
        except Exception:
            pass
        from run import benchmark
        stock = resolve(tk, cfg)
        add_plans(pack, tk, daily_for(tk), entry, sector_symbol=benchmark(stock), cfg=cfg, stock=stock)
    print(json.dumps(pack, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Run watch: catch multi-month bull runs early enough, for a long-term investor (decision 78).

Tested on 222 stocks over up to 16 years (18 Dec 2026), only one signal gave a consistent edge over months: the
momentum leader, a stock in the top 30% of the S&P 500 and FTSE 100 by 12-month strength (skipping the last
month), above its 200-day average, while its market is above its own. It beat the market by +7.1% over the next
12 months on average against +3.9% for any stock, and was on during 86% of the big runs (beating the market by 50%+
within a year), typically 5 months after the low with about half of the gain still ahead. Calling a run before it
starts tested no better than chance, and chart-based bear signals were followed by rebounds as often as by falls,
so selling on them would have cost money.

Each weekday after the US close (`runwatch.py nightly`):
  - watchlist: alert when a stock becomes a momentum leader, a note when it stops being one (information, not a
    sell signal) and an alert on a wave of analyst downgrades (the one bear signal that held up, modestly);
  - scan: stocks outside the watchlist that newly became leaders; the agent reviews the best few and only those it
    finds worth considering are sent, at most once in 8 weeks each;
  - every alert carries a buy plan (entry_plan): a buy zone, the price to wait for, the odds the stock dipped that
    far in the past, what waiting cost when it did not, and where the trend fails.
The agent's 3-, 6- and 12-month views are recorded and scored (source "longview").
`runwatch.py backtest` measures all the numbers the alerts quote (runwatch_stats.json, refreshed monthly).
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
DISCLAIMER = "Run watch: analysis, not financial advice."
RANK_MIN, ENTER_DAYS, EXIT_DAYS = 0.70, 5, 10   # leader: top 30%; 5 days in a row to start, 10 out to stop
FILL_DAYS = 40                                   # how long the buy plan waits for a dip (about 2 months)
SCAN_REVIEWS, SCAN_QUIET_DAYS, EXTENDED = 3, 56, 0.15
STATS_MAX_AGE_DAYS = 35
LEVELS = {"10-week (50-day) average": "sma50", "1 ATR below": "atr1", "1.5 ATR below": "atr15",
          "2 ATR below": "atr2", "5% below": "pct5"}


# ---------- signals ----------

def bench_symbol(ticker: str, stock: dict | None = None) -> str:
    if stock and stock.get("market_benchmark"):
        return stock["market_benchmark"]
    return "^FTSE" if ticker.endswith(".L") else "^FCHI" if ticker.endswith(".PA") else "SPY"


def momentum(close: pd.Series) -> pd.Series:
    """12-month return skipping the last month (the classic momentum measure; the last month tends to reverse)."""
    return close.shift(21) / close.shift(252) - 1


def leader_raw(close: pd.Series, bench: pd.Series, rank: pd.Series) -> pd.Series:
    b = bench.reindex(close.index).ffill()
    return (rank >= RANK_MIN) & (close > close.rolling(200).mean()) & (b > b.rolling(200).mean())


def hysteresis(raw: pd.Series, enter: int = ENTER_DAYS, leave: int = EXIT_DAYS) -> pd.Series:
    """Leader once the raw condition holds `enter` days running; stops after `leave` days running without it."""
    out, on, streak_in, streak_out = [], False, 0, 0
    for v in raw.fillna(False).to_numpy():
        streak_in, streak_out = (streak_in + 1, 0) if v else (0, streak_out + 1)
        if not on and streak_in >= enter:
            on = True
        elif on and streak_out >= leave:
            on = False
        out.append(on)
    return pd.Series(out, index=raw.index)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 20) -> pd.Series:
    prev = close.shift(1)
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def levels_at(close: float, sma50: float, a: float) -> dict[str, float]:
    return {"sma50": min(sma50, close), "atr1": close - a, "atr15": close - 1.5 * a, "atr2": close - 2 * a,
            "pct5": close * 0.95}


# ---------- backtest ----------

def backtest(panel: dict[str, pd.DataFrame], benches: dict[str, pd.Series], mine: list[str]) -> dict:
    """panel: ticker -> daily OHLC (Close, High, Low). Measures, for every time a stock became a leader: its excess
    return over its market 6 and 12 months later, against any day; and for each buy level, how often the price
    dipped there within FILL_DAYS and the 12-month excess return of waiting (buying at the level, or at the end of
    the wait when it never came) against buying at once."""
    close = pd.DataFrame({t: d["Close"] for t, d in panel.items()})
    close.index = pd.to_datetime(close.index).tz_localize(None) if close.index.tz is not None else close.index
    rank = momentum(close).rank(axis=1, pct=True)
    pooled, any_day, by_tk = [], [], {}
    for t, d in panel.items():
        c = close[t].dropna()
        if len(c) < 600:
            continue
        b = benches[bench_symbol(t)].reindex(c.index).ffill()
        h = d["High"].reindex(c.index)
        lo = d["Low"].reindex(c.index)
        status = hysteresis(leader_raw(c, b, rank[t].reindex(c.index)))
        sma50, a = c.rolling(50).mean(), atr(h, lo, c)
        cv, bv, lv = c.to_numpy(float), b.to_numpy(float), lo.to_numpy(float)
        ex = lambda i, j, px=None: (cv[j] / (px or cv[i]) - 1) - (bv[j] / bv[i] - 1)  # noqa: E731
        for i in range(260, len(c) - 252, 5):
            any_day.append(ex(i, i + 252))
        st = status.to_numpy()
        rows = []
        for i in range(260, len(c) - 252):
            if not (st[i] and not st[i - 1]):
                continue
            r = {"ex126": ex(i, i + 126), "ex252": ex(i, i + 252), "date": str(c.index[i].date())}
            dip = lv[i + 1:i + 1 + FILL_DAYS]
            for name, px in levels_at(cv[i], float(sma50.iloc[i]), float(a.iloc[i])).items():
                k = np.argmax(dip <= px) if (dip <= px).any() else None
                r[f"fill_{name}"] = k is not None
                # waiting: bought at the level when it came, else at the close when the wait ended
                r[f"wait_{name}"] = (cv[i + 252] / px - 1) - (bv[i + 252] / bv[i] - 1) if k is not None else \
                    ex(i + FILL_DAYS, i + 252)
            rows.append(r)
        pooled += rows
        if t in mine:
            by_tk[t] = summary(rows)
    out = summary(pooled)
    out["any_day_ex252_mean"] = round(float(np.mean(any_day)) * 100, 1) if any_day else None
    out["any_day_beat10"] = round(float(np.mean(np.array(any_day) > 0.10)), 3) if any_day else None
    return {"made": date.today().isoformat(), "stocks": len(panel), "pooled": out, "by_ticker": by_tk}


def summary(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    e = np.array([r["ex252"] for r in rows])
    s = {"n": len(rows), "ex252_mean": round(float(e.mean()) * 100, 1), "ex252_median": round(float(np.median(e)) * 100, 1),
         "beat10": round(float((e > 0.10).mean()), 3), "trail10": round(float((e < -0.10).mean()), 3),
         "ex126_mean": round(float(np.mean([r["ex126"] for r in rows])) * 100, 1), "levels": {}}
    for name in levels_at(1, 1, 0):
        s["levels"][name] = {"fill": round(float(np.mean([r[f"fill_{name}"] for r in rows])), 3),
                             "wait_ex252_mean": round(float(np.mean([r[f"wait_{name}"] for r in rows])) * 100, 1)}
    return s


# ---------- the buy plan ----------

def best_level(stats: dict | None) -> str:
    """The level whose waiting strategy did best in the backtest, if it beat buying at once; else buy now."""
    p = (stats or {}).get("pooled") or {}
    lv = p.get("levels") or {}
    if not lv or p.get("ex252_mean") is None:
        return "sma50"
    name, v = max(lv.items(), key=lambda kv: kv[1]["wait_ex252_mean"])
    return name if v["wait_ex252_mean"] > p["ex252_mean"] else "now"


def entry_plan(daily: pd.DataFrame, stats: dict | None = None, ticker: str | None = None) -> dict:
    d = daily.rename(columns=str.lower).dropna(subset=["close"])
    c, h, lo = d["close"], d["high"], d["low"]
    last, sma50, sma200 = float(c.iloc[-1]), float(c.rolling(50).mean().iloc[-1]), float(c.rolling(200).mean().iloc[-1])
    a = float(atr(h, lo, c).iloc[-1])
    if last < sma200:  # the tested buy signal needs an uptrend: no best price in a downtrend, only levels to watch
        return {
            "price": round(last, 2), "best_price": None, "downtrend": True,
            "best_price_rule": "no buy signal: below its 200-day average (downtrend)",
            "pct_below_200d": round((last / sma200 - 1) * 100, 1),
            "pct_above_50d": round((last / sma50 - 1) * 100, 1),
            "levels_to_watch": {"recent_low_3m": round(float(lo.iloc[-63:].min()), 2),
                                "first_sign_of_recovery_50d": round(sma50, 2),
                                "uptrend_back_200d": round(sma200, 2)},
            "low_52w": round(float(lo.iloc[-252:].min()), 2), "atr20": round(a, 2),
            "what_the_tests_say": "the tested buy signal is a stock becoming a momentum leader, which needs it back "
                                  "above its 200-day average; buying a falling stock early was not tested to beat "
                                  "waiting for that",
        }
    lv = levels_at(last, sma50, a)
    pick = best_level(stats)
    best = last if pick == "now" else lv[pick]
    levels = (((stats or {}).get("pooled") or {}).get("levels") or {})
    alt = max(levels, key=lambda k: levels[k]["wait_ex252_mean"]) if pick == "now" and levels else None
    p = ((stats or {}).get("pooled") or {})
    mine = ((stats or {}).get("by_ticker") or {}).get(ticker or "", {})
    lvs = p.get("levels", {}).get(pick, {}) if pick != "now" else {}
    plan = {
        "price": round(last, 2),
        "best_price": round(best, 2),
        "best_price_rule": "buy now" if pick == "now" else next(k for k, v in LEVELS.items() if v == pick),
        "buy_zone": [round(min(best, lv[alt] if alt else best, last), 2), round(last, 2)],
        "avoid_chasing_above": round(last + 0.5 * a, 2),
        "trend_fails_below": round(sma200, 2),
        "extended": bool(last / sma50 - 1 > EXTENDED),
        "pct_above_50d": round((last / sma50 - 1) * 100, 1),
        "atr20": round(a, 2),
    }
    if lvs:
        plan["dip_odds"] = lvs.get("fill")
        plan["wait_vs_now"] = {"waiting_12m_excess_pct": lvs.get("wait_ex252_mean"),
                               "buy_now_12m_excess_pct": p.get("ex252_mean")}
        if mine.get("levels", {}).get(pick):
            plan["dip_odds_this_stock"] = mine["levels"][pick]["fill"]
    if alt:  # buying at once tested best; the dip price for an owner who prefers to wait
        plan["if_you_wait"] = {"price": round(lv[alt], 2), "rule": next(k for k, v in LEVELS.items() if v == alt),
                               "dip_odds": levels[alt]["fill"],
                               "dip_odds_this_stock": (mine.get("levels", {}).get(alt) or {}).get("fill"),
                               "waiting_12m_excess_pct": levels[alt]["wait_ex252_mean"],
                               "buy_now_12m_excess_pct": p.get("ex252_mean")}
    return plan


def plan_lines(plan: dict, currency: str = "") -> list[str]:
    cur = currency
    if plan.get("downtrend"):
        w = plan["levels_to_watch"]
        return [f"No tested buy price now: {cur}{plan['price']} is {plan['pct_below_200d']:+.0f}% from its 200-day "
                f"average, a downtrend",
                f"Levels to watch: recent low {cur}{w['recent_low_3m']} (3 months), the 50-day average "
                f"{cur}{w['first_sign_of_recovery_50d']} (first sign of recovery), the 200-day average "
                f"{cur}{w['uptrend_back_200d']} (uptrend back)",
                "The tested buy signal comes when it becomes a momentum leader again, which needs it back above "
                "its 200-day average"]
    out = [f"Best buy price: {cur}{plan['best_price']} ({plan['best_price_rule']}); buy zone {cur}{plan['buy_zone'][0]} "
           f"to {cur}{plan['buy_zone'][1]}"]
    if plan.get("dip_odds") is not None:
        line = f"In past leader signals the price dipped that far within 2 months {plan['dip_odds']:.0%} of the time"
        if plan.get("dip_odds_this_stock") is not None:
            line += f" ({plan['dip_odds_this_stock']:.0%} on this stock)"
        w = plan["wait_vs_now"]
        out.append(line + f"; waiting for it beat the market by {w['waiting_12m_excess_pct']:+.1f}% over 12 months on "
                          f"average, buying at once {w['buy_now_12m_excess_pct']:+.1f}%")
    w = plan.get("if_you_wait")
    if w:
        out[0] = (f"Best buy price: {cur}{plan['best_price']} now: in tests, buying when the signal fired beat waiting for a "
                  f"dip ({w['buy_now_12m_excess_pct']:+.1f}% against {w['waiting_12m_excess_pct']:+.1f}% over 12 months), "
                  f"because the best runs often never dipped")
        odds = f"{w['dip_odds']:.0%}" + (f" ({w['dip_odds_this_stock']:.0%} on this stock)" if w.get("dip_odds_this_stock") is not None else "")
        out.append(f"If you prefer to wait: {cur}{w['price']} ({w['rule']}) came within 2 months {odds} of the time")
    out.append(f"Don't chase above {cur}{plan['avoid_chasing_above']}; the uptrend fails below {cur}{plan['trend_fails_below']} "
               f"(the 200-day average)")
    if plan["extended"]:
        out.append(f"Stretched: {plan['pct_above_50d']:+.0f}% above its 50-day average, so a pullback is more likely")
    return out


# ---------- nightly ----------

def download(tickers: list[str], period: str = "2y", chunk: int = 50, pause: float = 2.0) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        try:
            data = yf.download(part, period=period, interval="1d", auto_adjust=True, group_by="ticker",
                               progress=False, threads=True)
        except Exception:
            continue
        for t in part:
            try:
                d = data[t].dropna(subset=["Close"]) if len(part) > 1 else data.dropna(subset=["Close"])
            except KeyError:
                continue
            if len(d) > 260:
                d.index = pd.to_datetime(d.index).tz_localize(None) if d.index.tz is not None else d.index
                out[t] = d
        time.sleep(pause)
    return out


def assess(panel: dict[str, pd.DataFrame], benches: dict[str, pd.Series], stocks: dict[str, dict]) -> dict[str, dict]:
    """Today's reading for every ticker: rank, raw leader condition and the leader status with hysteresis."""
    close = pd.DataFrame({t: d["Close"] for t, d in panel.items()})
    rank = momentum(close).rank(axis=1, pct=True)
    out = {}
    for t, d in panel.items():
        c = d["Close"].dropna()
        b = benches.get(bench_symbol(t, stocks.get(t)))
        if b is None or len(c) < 260:
            continue
        raw = leader_raw(c, b, rank[t].reindex(c.index))
        status = hysteresis(raw.iloc[-60:])  # the last 3 months decide today's status
        out[t] = {"rank": round(float(rank[t].iloc[-1]), 3) if np.isfinite(rank[t].iloc[-1]) else None,
                  "raw": bool(raw.iloc[-1]), "leader": bool(status.iloc[-1]),
                  "mom12_1_pct": round(float(momentum(c).iloc[-1]) * 100, 1),
                  "above_200d": bool(c.iloc[-1] > c.rolling(200).mean().iloc[-1]),
                  "market_up": bool(b.iloc[-1] > b.rolling(200).mean().iloc[-1])}
    return out


def analyst_wave(ticker: str, days: int = 30) -> dict | None:
    """Net analyst score over the last `days` (+1 upgrade, -1 downgrade, +-0.5 target raised or cut)."""
    import yfinance as yf
    try:
        ud = yf.Ticker(ticker).upgrades_downgrades
    except Exception:
        return None
    if ud is None or not len(ud):
        return None
    ud = ud[pd.to_datetime(ud.index) >= pd.Timestamp.now() - pd.Timedelta(days=days)]
    score = (ud["Action"].map({"up": 1, "down": -1}).fillna(0)
             + ud.get("priceTargetAction", pd.Series(dtype=object)).map({"Raises": 0.5, "Lowers": -0.5}).fillna(0))
    return {"net": float(score.sum()), "downgrades": int((ud["Action"] == "down").sum()),
            "cuts": int((ud.get("priceTargetAction") == "Lowers").sum()), "firms": sorted(set(ud["Firm"]))[:6]}


def changes(today: dict[str, dict], state: dict, watch: set[str], now: float) -> tuple[list[tuple], dict]:
    """Status changes since the last run: (kind, ticker) with kind became_leader, lost_leader (watchlist only) or
    candidate (outside the watchlist). The first run only records today's statuses."""
    first = "status" not in state
    status = dict(state.get("status", {}))
    sent = dict(state.get("scan_sent", {}))
    events = []
    for t, r in today.items():
        was = status.get(t)
        status[t] = r["leader"]
        if first or was is None or was == r["leader"]:
            continue
        if t in watch:
            events.append(("became_leader" if r["leader"] else "lost_leader", t))
        elif r["leader"] and now - sent.get(t, 0) > SCAN_QUIET_DAYS * 86400:
            events.append(("candidate", t))
    rank = {t: r.get("rank") for t, r in today.items()}  # for same-sector alternatives in the fund-manager check
    return events, {**state, "status": status, "scan_sent": sent, "rank": rank}


REVIEW = """Run watch review for {name} ({ticker}), for a LONG-TERM investor (holds for months or years). {guard}

{why}

Measured facts (do not change these numbers): {facts}

Evidence pack (prices, chart, history, options, analysts, valuation, memory):
{pack}

You may search the web at most 3 times for important recent news about the company. Then judge whether this \
is a run worth acting on for a long-term holder, and give your 3-, 6- and 12-month view. Start from the measured \
base rates; move away from them only for evidence you can name. Be honest about risks.

Reply with ONLY this JSON:
{{"verdict": "worth considering" | "watch only" | "not convincing", "direction": "up" | "down" | "sideways", \
"confidence": "low" | "moderate", "reasons": ["3 to 5 short reasons naming evidence"], "risks": ["1 to 3"], \
"views": [{{"horizon": 63, "expected_move_pct": 4, "low_pct": -12, "high_pct": 20, "chance_pct": 58}}, \
{{"horizon": 126, ...}}, {{"horizon": 252, ...}}], "buy_note": "one sentence on the buy plan given"}}
low_pct and high_pct are an 80% range; chance_pct (50-75) is the chance the move has the sign of expected_move_pct."""

WHY = {
    "became_leader": "It has just become a momentum leader: top 30% of the S&P 500 and FTSE 100 by 12-month "
                     "strength, above its 200-day average, with its market in an uptrend.",
    "candidate": "It is NOT on the owner's watchlist. It has just become a momentum leader (top 30% of the S&P 500 "
                 "and FTSE 100 by 12-month strength, above its 200-day average, market in an uptrend). The owner "
                 "wants to hear about stocks that may be starting a bull run and are worth considering.",
    "lost_leader": "It has just stopped being a momentum leader. In tests that alone did not reliably predict further "
                   "falls, so say whether anything else (news, results, analysts) points to a real downturn.",
    "health_down": "Its company health grade has just turned weak or distressed (debt, cash burn, dilution or "
                   "distress score). In tests such companies fell 40% or more within a year 2 to 4 times as often as "
                   "others, though the grade did not predict average returns. Say what changed and how serious it is.",
    "analyst_wave": "Analysts have turned sharply negative in the last 30 days (a wave of downgrades and target "
                    "cuts). In tests that modestly raised the chance of trailing the market over 6 months.",
}
TITLE = {"became_leader": "Buy signal: now a momentum leader",
         "lost_leader": "Down risk: no longer a momentum leader",
         "analyst_wave": "Down risk: wave of analyst downgrades",
         "health_down": "Down risk: company health turned weak",
         "candidate": "Buy idea: new momentum leader (not on your list)"}
WEAK = ("weak", "distressed")


def facts(kind: str, reading: dict, stats: dict | None, ticker: str, wave: dict | None = None) -> dict:
    p = (stats or {}).get("pooled") or {}
    f = {"reading": reading,
         "after_becoming_a_leader_tested": {k: p.get(k) for k in ("n", "ex252_mean", "ex252_median", "beat10", "trail10")},
         "any_day_tested": {"ex252_mean": p.get("any_day_ex252_mean"), "beat10": p.get("any_day_beat10")},
         "this_stock_tested": {k: v for k, v in ((stats or {}).get("by_ticker") or {}).get(ticker, {}).items()
                               if k != "levels"}}
    if wave:
        f["analysts_30d"] = wave
    return f


def parse_review(text: str) -> dict | None:
    import review
    j = review._json(text)
    if not isinstance(j, dict) or j.get("verdict") not in ("worth considering", "watch only", "not convincing"):
        return None
    views = []
    for v in j.get("views") or []:
        try:
            h = int(v["horizon"])
        except (KeyError, TypeError, ValueError):
            continue
        if h not in (63, 126, 252):
            continue
        e, lo, hi = review._num(v.get("expected_move_pct")), review._num(v.get("low_pct")), review._num(v.get("high_pct"))
        ch = review._num(v.get("chance_pct"), 0, 100)
        if None in (e, lo, hi) or not lo <= e <= hi:
            continue
        views.append({"horizon": h, "expected_move_pct": e, "low_pct": lo, "high_pct": hi,
                      "chance_pct": min(75.0, max(50.0, ch or 50.0))})
    return {"verdict": j["verdict"], "direction": j.get("direction") if j.get("direction") in ("up", "down", "sideways") else "sideways",
            "confidence": "moderate" if j.get("confidence") == "moderate" else "low",
            "reasons": [str(x)[:240] for x in (j.get("reasons") or [])][:5],
            "risks": [str(x)[:200] for x in (j.get("risks") or [])][:3],
            "views": views, "buy_note": str(j.get("buy_note") or "")[:240]}


def alert(kind: str, stock: dict, daily: pd.DataFrame, plan: dict | None, verdict: dict | None, reading: dict,
          stats: dict | None, news: list[dict], now: datetime) -> dict:
    import uuid
    c = daily["Close"].dropna()
    p = (stats or {}).get("pooled") or {}
    notes = []
    if kind in ("became_leader", "candidate") and p.get("n"):
        notes.append(f"Tested: {p['n']} times a stock became a leader it beat its market by {p['ex252_mean']:+.1f}% over "
                     f"12 months on average (any stock: {p.get('any_day_ex252_mean'):+.1f}%); beat it by 10%+ "
                     f"{p['beat10']:.0%} of the time, trailed by 10%+ {p['trail10']:.0%}")
        mine = ((stats or {}).get("by_ticker") or {}).get(stock["ticker"])
        if mine and mine.get("n"):
            notes.append(f"On {stock['ticker']} itself: {mine['n']} times, then {mine['ex252_mean']:+.1f}% against its market over 12 months")
    if kind == "lost_leader":
        notes.append("In tests, losing leader status alone did not reliably predict further falls: not a sell signal on its own")
    notes.append(f"Momentum rank {reading.get('rank', 0):.0%} across the S&P 500 and FTSE 100; 12-month strength {reading.get('mom12_1_pct'):+.0f}%")
    if plan:
        notes += plan_lines(plan)
    if verdict:
        for v in verdict["views"]:
            notes.append(f"Agent's {v['horizon'] // 21}-month view: {v['expected_move_pct']:+.0f}% "
                         f"(80% range {v['low_pct']:+.0f}% to {v['high_pct']:+.0f}%)")
        notes += [f"Risk: {r}" for r in verdict["risks"]]
        if verdict["buy_note"]:
            notes.append(verdict["buy_note"])
    return {
        "id": f"{int(now.timestamp())}-{uuid.uuid4().hex[:6]}", "time": now.isoformat(timespec="seconds"),
        "kind": f"runwatch_{kind}", "ticker": stock["ticker"], "name": stock.get("name") or stock["ticker"],
        "title": (TITLE[kind] + (f": {verdict['verdict']}" if verdict and kind == "candidate" else "")
                  + (" (but company health is weak: higher crash risk)" if kind == "became_leader"
                     and reading.get("health_grade") in WEAK else "")),
        "price": {"last": round(float(c.iloc[-1]), 2), "change_pct": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2),
                  "date": str(c.index[-1].date())},
        "news": news, "signals": [],
        "outlook": verdict and {"direction": verdict["direction"], "confidence": verdict["confidence"],
                                "reasons": verdict["reasons"]},
        "context": {"notes": notes}, "note": DISCLAIMER,
    }


def run_nightly(cfg: dict, ask, pack_for, panel: dict, benches: dict, state: dict, stats: dict | None,
                db=None, waves=None, now: datetime | None = None, log: list | None = None,
                health_for=None) -> tuple[list, dict]:
    """Everything after the download; network and agent injected for tests. Returns (inbox entries, new state)."""
    import learn
    now = now or datetime.now(timezone.utc)
    log = log if log is not None else []
    stocks = {s["ticker"]: s for s in cfg["stocks"]}
    today = assess(panel, benches, stocks)
    events, state = changes(today, state, set(stocks), now.timestamp())
    leaders = sorted(t for t in stocks if today.get(t, {}).get("leader"))
    log.append(f"run watch: {len(today)} stocks read; your leaders now: {', '.join(leaders) or 'none'}")
    # analyst waves on the watchlist, at most once a month each
    waved = dict(state.get("waves", {}))
    for t in stocks:
        w = waves(t) if waves else None
        if w and w["net"] <= -3 and now.timestamp() - waved.get(t, 0) > 30 * 86400:
            events.append(("analyst_wave", t))
            waved[t] = now.timestamp()
            today.setdefault(t, {})["analysts_30d"] = w
    state["waves"] = waved
    # company health on the watchlist: a turn to weak or distressed is a down risk (crash risk 2-4x in tests)
    health = dict(state.get("health", {}))
    grades = {}
    for t in stocks:
        try:
            grades[t] = health_for(t) if health_for else None
        except Exception:
            grades[t] = None
        g = grades[t]
        if g is None:
            continue
        if t in health and health[t] not in WEAK and g in WEAK:
            events.append(("health_down", t))
            today.setdefault(t, {})["health"] = {"was": health[t], "now": g}
        health[t] = g
    state["health"] = health
    # buy prices for the live feed: each healthy watchlist leader's tested dip level
    levels = {}
    for t in leaders:
        if grades.get(t) in WEAK or t not in panel:
            continue
        try:
            plan = entry_plan(panel[t], stats, t)
        except Exception:
            continue
        if plan.get("downtrend"):
            continue
        w = plan.get("if_you_wait") or {}
        price = w.get("price") or (plan["best_price"] if plan.get("best_price_rule") != "buy now" else None)
        if price:
            levels[t] = {"price": price, "rule": w.get("rule") or plan.get("best_price_rule"),
                         "dip_odds": w.get("dip_odds", plan.get("dip_odds")),
                         "trend_fails_below": plan.get("trend_fails_below"), "health": grades.get(t),
                         "set": now.date().isoformat()}
    state["buy_levels"] = levels
    cands = sorted([e for e in events if e[0] == "candidate"], key=lambda e: (
        panel[e[1]]["Close"].iloc[-1] / panel[e[1]]["Close"].rolling(50).mean().iloc[-1] - 1 > EXTENDED,
        -(today[e[1]]["rank"] or 0)))
    if cands:
        log.append(f"scan: {len(cands)} new leaders outside your list; reviewing the best {min(len(cands), SCAN_REVIEWS)}: "
                   + ", ".join(t for _, t in cands[:10]))
    todo = [e for e in events if e[0] != "candidate"] + cands[:SCAN_REVIEWS]
    names = {x["ticker"]: x for x in state.get("universe_names", [])}
    entries = []
    for kind, t in todo:
        stock = stocks.get(t) or {"ticker": t, "name": names.get(t, {}).get("name", t)}
        daily = panel[t]
        plan = entry_plan(daily, stats, t) if kind in ("became_leader", "candidate") else None
        reading = today.get(t, {})
        if grades.get(t):
            reading["health_grade"] = grades[t]
        try:
            pack = pack_for(t)
        except Exception as e:
            pack = {"error": type(e).__name__}
        prompt = REVIEW.format(name=stock.get("name", t), ticker=t, guard=GUARD(), why=WHY[kind],
                               facts=json.dumps({**facts(kind, reading, stats, t, reading.get("analysts_30d")),
                                                 "buy_plan": plan}, default=str),
                               pack=json.dumps({k: v for k, v in (pack or {}).items() if k != "how_to_answer"},
                                               default=str)[:14000])
        try:
            verdict = parse_review(ask(f"runwatch-{t}", prompt))
        except Exception as e:
            log.append(f"{t}: review failed ({type(e).__name__}), {'sent without it' if kind != 'candidate' else 'skipped'}")
            verdict = None
        if kind == "candidate":
            state["scan_sent"][t] = now.timestamp()  # reviewed: not again for 8 weeks, whatever the verdict
            if not verdict or verdict["verdict"] == "not convincing":
                log.append(f"{t}: candidate not sent ({verdict['verdict'] if verdict else 'no review'})")
                continue
        news = [{"summary": n.get("summary"), "impact": n.get("impact"), "sources": []}
                for n in ((pack or {}).get("memory") or {}).get("recent_events", [])[:3] if isinstance(n, dict)]
        entries.append(alert(kind, stock, daily, plan, verdict, reading, stats, news, now))
        log.append(f"{t}: alert '{entries[-1]['title']}'")
        if db is not None and verdict:
            start = float(daily["Close"].iloc[-1])
            for v in verdict["views"]:
                learn.record(db, ticker=t, source="longview", horizon=v["horizon"], start_price=start,
                             est={**v, "reasoning": "; ".join(verdict["reasons"])[:600]}, made=now.date(),
                             raw={"kind": kind, **v})
    return entries, state


def health_grade(t: str, cfg: dict) -> str | None:
    """The fund check's health grade for a watchlist stock (cached 12 hours)."""
    import fundcheck
    stock = next((s for s in cfg["stocks"] if s["ticker"] == t), {"ticker": t})
    return fundcheck.check(t, cfg=cfg, stock=stock)["screen"]["health"]


def GUARD() -> str:
    import review
    return review.GUARD


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def main(argv: list[str]) -> int:  # pragma: no cover - network and agent
    import fcntl
    import warnings

    import httpx
    import yaml

    import learn
    import memory
    import outlook
    import review
    import universe
    from run import append_inbox, save_json
    warnings.filterwarnings("ignore")
    cmd = argv[0] if argv else "nightly"
    with open(HOME / "runwatch.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("run watch: previous run still going, skipped")
            return 0
        started = time.time()
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
        lists = universe.load(HOME / "universe.json")
        mine = [s["ticker"] for s in cfg["stocks"]]
        uni = sorted({x["ticker"] for v in lists.values() for x in v} | set(mine))
        bench_syms = sorted({bench_symbol(t, next((s for s in cfg["stocks"] if s["ticker"] == t), None)) for t in uni})
        stats_path = HOME / "runwatch_stats.json"
        stats = load_json(stats_path, None)
        if cmd == "backtest" or not stats or (date.today() - date.fromisoformat(stats["made"])).days > STATS_MAX_AGE_DAYS:
            panel10 = download(uni, period="16y")
            b10 = {b: d["Close"] for b, d in download(bench_syms, period="16y", chunk=10).items()}
            stats = backtest(panel10, b10, mine)
            save_json(stats_path, stats)
            print(f"run watch backtest: {stats['stocks']} stocks, {stats['pooled']['n']} leader signals")
            del panel10
            if cmd == "backtest":
                print(json.dumps(stats["pooled"], indent=1))
                return 0
        panel = download(uni, period="2y")
        benches = {b: d["Close"] for b, d in download(bench_syms, period="2y", chunk=10).items()}
        state = load_json(HOME / "runwatch_state.json", {})
        state["universe_names"] = [x for v in lists.values() for x in v]
        db = memory.connect(HOME / "memory.db")
        learn.setup(db)
        log: list[str] = []
        with httpx.Client() as client:
            entries, state = run_nightly(
                cfg, lambda tag, p: review.ask(client, f"assistant-stocks-{tag.lower()}", p, timeout_s=900),
                lambda t: outlook.build(t, cfg), panel, benches, state, stats, db=db,
                waves=analyst_wave, log=log, health_for=lambda t: health_grade(t, cfg))
        state.pop("universe_names", None)
        save_json(HOME / "runwatch_state.json", state)
        if entries:
            append_inbox(entries)
        print("\n".join(log))
        print(f"run watch: {len(entries)} alerts, done in {time.time() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

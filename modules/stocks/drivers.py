"""Things outside the news that move a stock, read as data (Yahoo Finance, which takes them from SEC filings,
exchanges and broker notes):

  insiders        directors and officers buying or selling (Form 4); gifts, grants and awards are ignored
  analysts        upgrades and downgrades
  holders         large institutions changing their stake
  earnings date   results within days make big moves more likely
  short interest  share of the float sold short
  expected move   the options market's 80% range for the next 5 trading days, or, without options, the
                  stock's own swings over the last 60 days

The expected move is the yardstick for every estimate: an estimate's range is never narrower than it.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

Z80 = 1.2816  # an 80% range is +/- 1.28 standard deviations
HORIZON = 5   # trading days


def _day(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)[:10]).date()
    except ValueError:
        return None


def expected_move(ticker_obj, price: float, closes=None, today: date | None = None) -> dict | None:
    """80% range of the 5-day move, in percent: options first, else recent swings."""
    today = today or date.today()
    try:
        expiries = [e for e in ticker_obj.options if (_day(e) - today).days >= 4]
    except Exception:
        expiries = []
    if expiries and price:
        try:
            chain = ticker_obj.option_chain(expiries[0])
            ivs = []
            for side in (chain.calls, chain.puts):
                near = side.iloc[(side["strike"] - price).abs().argsort()[:2]]
                ivs += [float(v) for v in near["impliedVolatility"] if 0.05 < float(v) < 5]
            if ivs:
                iv = sum(ivs) / len(ivs)
                move = Z80 * iv * math.sqrt(HORIZON / 252) * 100
                return {"pct": round(move, 1), "basis": f"options market (implied volatility {iv:.0%})"}
        except Exception:
            pass
    if closes is not None and len(closes) > 60:
        rets = closes.pct_change().dropna().iloc[-60:]
        move = Z80 * float(rets.std()) * math.sqrt(HORIZON) * 100
        return {"pct": round(move, 1), "basis": "the stock's swings over the last 60 days"}
    return None


def insider_events(df, seen: set, min_buy: float = 250_000, min_sale: float = 5_000_000, days: int = 14,
                   today: date | None = None) -> list[dict]:
    """Insider buys (rare, telling) from min_buy and sales (often routine, planned) from min_sale, filed in the
    last `days` days, not seen before."""
    today = today or date.today()
    out = []
    if df is None or len(df) == 0:
        return out
    for _, r in df.iterrows():
        text = str(r.get("Text") or "")
        kind = "bought" if "Purchase" in text else "sold" if "Sale" in text else None
        value = float(r.get("Value") or 0)
        when = _day(r.get("Start Date"))
        if not kind or value < (min_buy if kind == "bought" else min_sale) or not when or (today - when).days > days:
            continue
        key = f"insider|{r.get('Insider')}|{when}|{int(value)}"
        if key in seen:
            continue
        out.append({"key": key, "date": when.isoformat(), "impact": 1 if kind == "bought" else -1,
                    "summary": f"{str(r.get('Insider')).title()} ({r.get('Position')}) {kind} "
                               f"${value / 1e6:,.1f}m of shares", "url": str(r.get("URL") or "")})
    return out


def analyst_events(df, seen: set, days: int = 3, today: date | None = None) -> list[dict]:
    """Upgrades and downgrades in the last `days` days, not seen before (target tweaks are ignored)."""
    today = today or date.today()
    out = []
    if df is None or len(df) == 0:
        return out
    for when, r in df.iterrows():
        action = str(r.get("Action") or "")
        d = _day(when)
        if action not in ("up", "down") or not d or (today - d).days > days:
            continue
        key = f"analyst|{r.get('Firm')}|{d}|{action}"
        if key in seen:
            continue
        target = r.get("currentPriceTarget")
        tgt = f", target {float(target):,.0f}" if target and float(target) > 0 else ""
        out.append({"key": key, "date": d.isoformat(), "impact": 1 if action == "up" else -1,
                    "summary": f"{r.get('Firm')} {'upgraded' if action == 'up' else 'downgraded'} the stock to "
                               f"{r.get('ToGrade')} from {r.get('FromGrade')}{tgt}", "url": ""})
    return out


def holder_changes(df, min_change: float = 0.1, days: int = 120, today: date | None = None) -> list[str]:
    """Large institutions that changed their stake by 10% or more in their latest report."""
    today = today or date.today()
    out = []
    if df is None or len(df) == 0 or "pctChange" not in df:
        return out
    for _, r in df.iterrows():
        d, ch = _day(r.get("Date Reported")), r.get("pctChange")
        if d and (today - d).days <= days and ch is not None and abs(float(ch)) >= min_change \
                and float(r.get("pctHeld") or 0) >= 0.005:
            out.append(f"{r.get('Holder')} {'raised' if float(ch) > 0 else 'cut'} its stake by "
                       f"{abs(float(ch)):.0%} (holds {float(r.get('pctHeld') or 0):.1%}, reported {d})")
    return out


def snapshot(ticker: str, price: float, closes, seen: set, today: date | None = None) -> dict:
    """Everything above for one stock. Each part fails on its own without stopping the rest."""
    import yfinance as yf

    today = today or date.today()
    t = yf.Ticker(ticker)
    out = {"events": [], "context": []}

    def safe(fn):
        try:
            return fn()
        except Exception:
            return None

    out["expected_move"] = safe(lambda: expected_move(t, price, closes, today))
    out["events"] += safe(lambda: insider_events(t.insider_transactions, seen, today=today)) or []
    out["events"] += safe(lambda: analyst_events(t.upgrades_downgrades, seen, today=today)) or []
    holders = safe(lambda: holder_changes(t.institutional_holders, today=today)) or []
    out["context"] += [f"holder: {h}" for h in holders[:4]]
    cal = safe(lambda: t.calendar) or {}
    dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
    nxt = _day(dates[0]) if dates else None
    if nxt and nxt >= today:
        out["earnings_in_days"] = (nxt - today).days
        out["context"].append(f"next results {nxt} (in {(nxt - today).days} days)")
    info = safe(lambda: t.info) or {}
    short = info.get("shortPercentOfFloat")
    if short:
        out["context"].append(f"short interest {float(short):.1%} of the float")
    return out


def widen(est: dict, move: dict | None) -> dict:
    """An estimate's 80% range is never narrower than the market's own expected move."""
    if not move or not est:
        return est
    m = move["pct"]
    centre = est["expected_move_pct"]
    low, high = min(est["low_pct"], centre - m), max(est["high_pct"], centre + m)
    return {**est, "low_pct": round(low, 1), "high_pct": round(high, 1)}

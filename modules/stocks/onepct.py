"""The 1% signal: which watchlist stocks are most likely to trade 1% above tomorrow's open within a week.

For an ISA investor who buys, puts a sell order 1% higher and holds until it fills. A chart model (gradient
boosted trees on price, trend, momentum, range, candle shape and market features) is trained on S&P 500 and
watchlist history up to a year ago; its odds are then measured on the last year, which it never saw: how often signals
this strong reached +1% within 5 days, 1 month and 3 months, how long the wait was, and how far the price fell
while waiting. Every evening after the US close the watchlist is scored and a stock alerts when its odds reach
`onepct_min_prob` (default 0.90), at most once a week per stock.

It teaches itself from its own results. Every night's odds for every watchlist stock are saved and marked a success
(+1% within 5 trading days) or a failure as soon as that is known. From the last year of those live results it then
tunes itself each night: it moves the alert level (at most 0.02 a night, between 0.85 and 0.97) so that live
signals reach +1% within 5 days at least `onepct_target` (default 90%) of the time, and it holds back alerts for
stocks or situations (falling market, stock below its 200-day average, very stretched, oversold, very volatile, weak
company health) whose live record is clearly worse, until the record recovers. Each tuning step is logged. The
monthly retrain moves its window forward a month, so it keeps learning from recent prices while every number it
shows is measured on the year it has not seen. Failures also go to the Sunday reflection.

    python onepct.py train      # retrain (monthly by itself; S&P 500 prices since 2008)
    python onepct.py nightly    # score the watchlist, alert, score past signals
    python onepct.py monday     # Monday summary: all stocks ranked with buy and sell prices (--dry: print only)
    python onepct.py report     # how the signals have done, the live record and the tuning
"""
from __future__ import annotations

import json
import os
import pickle
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
MODEL = HOME / "models" / "onepct.pkl"
TARGET, HORIZON = 0.01, 5
FEATURES = ["r1", "r5", "r20", "r60", "s20", "s50", "s200", "rsi", "atrp", "pos20", "vr", "body", "lsh", "ush",
            "dd52", "m200", "m5"]
RETRAIN_DAYS = 30
QUIET_DAYS = 7
DISCLAIMER = "Automated analysis, not financial advice."
SCHEMA = """
CREATE TABLE IF NOT EXISTS onepct_signals (
  id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, made TEXT NOT NULL, signal_date TEXT NOT NULL, prob REAL,
  close REAL, entry REAL, entry_date TEXT, days_to_hit INTEGER, dip_pct REAL, scored TEXT,
  UNIQUE(ticker, signal_date)
);
CREATE TABLE IF NOT EXISTS onepct_predictions (
  id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, signal_date TEXT NOT NULL, prob REAL, close REAL, health TEXT,
  conditions TEXT, alerted INTEGER DEFAULT 0, entry REAL, days_to_hit INTEGER, dip_pct REAL, hit_5d INTEGER,
  scored TEXT, UNIQUE(ticker, signal_date)
);
CREATE TABLE IF NOT EXISTS onepct_tuning (
  id INTEGER PRIMARY KEY, made TEXT NOT NULL, level REAL, held_back TEXT, live TEXT, note TEXT
);
"""
LEVEL_MIN, LEVEL_MAX, LEVEL_STEP = 0.85, 0.97, 0.02
MIN_LIVE, MIN_GROUP = 40, 15
WEAK = ("weak", "distressed")


def _clean(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d.index = pd.to_datetime(d.index)
    if d.index.tz is not None:
        d.index = d.index.tz_localize(None)
    return d.rename(columns=str.title).dropna(subset=["Close"])


def market(spy: pd.Series) -> pd.DataFrame:
    spy = _clean(spy.to_frame("Close"))["Close"]
    return pd.DataFrame({"m200": spy / spy.rolling(200).mean() - 1, "m5": spy.pct_change(5)})


def features(d: pd.DataFrame, mkt: pd.DataFrame) -> pd.DataFrame:
    """One row per day from that day's close and earlier only."""
    d = _clean(d)
    o, h, l, c = d["Open"], d["High"], d["Low"], d["Close"]
    v = (d["Volume"] if "Volume" in d else pd.Series(np.nan, index=d.index)).replace(0, np.nan)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    up, dn = c.diff().clip(lower=0).rolling(14).mean(), (-c.diff().clip(upper=0)).rolling(14).mean()
    lo20, hi20 = l.rolling(20).min(), h.rolling(20).max()
    f = pd.DataFrame({
        "r1": c.pct_change(), "r5": c.pct_change(5), "r20": c.pct_change(20), "r60": c.pct_change(60),
        "s20": c / c.rolling(20).mean() - 1, "s50": c / c.rolling(50).mean() - 1, "s200": c / c.rolling(200).mean() - 1,
        "rsi": 100 - 100 / (1 + up / dn), "atrp": atr / c, "pos20": (c - lo20) / (hi20 - lo20),
        "vr": v / v.rolling(20).mean(), "body": (c - o) / atr, "lsh": (np.minimum(o, c) - l) / atr,
        "ush": (h - np.maximum(o, c)) / atr, "dd52": c / h.rolling(252).max() - 1}, index=d.index)
    f = f.join(mkt.reindex(f.index, method="ffill"))
    return f.replace([np.inf, -np.inf], np.nan)


def label(d: pd.DataFrame, days: int = HORIZON, target: float = TARGET) -> pd.Series:
    """1 if the high of the next `days` days reached `target` above the next day's open."""
    d = _clean(d)
    nxt = d["Open"].shift(-1)
    fut = d["High"][::-1].rolling(days).max()[::-1].shift(-1)
    y = (fut >= nxt * (1 + target)).astype(float)
    return y.where(fut.notna() & nxt.notna())


def waits(d: pd.DataFrame, when: pd.DatetimeIndex, target: float = TARGET, limit: int = 252) -> pd.DataFrame:
    """Buy at the next open after each date, hold until +target: trading days it took and the deepest dip on the way."""
    d = _clean(d)
    o, h, lo = d["Open"].to_numpy(float), d["High"].to_numpy(float), d["Low"].to_numpy(float)
    pos = {t: i for i, t in enumerate(d.index)}
    rows = []
    for t in when:
        i = pos.get(t)
        if i is None or i + 1 >= len(o):
            continue
        e = o[i + 1]
        hi, lw = h[i + 1:i + 1 + limit], lo[i + 1:i + 1 + limit]
        k = np.nonzero(hi >= e * (1 + target))[0]
        if len(k):
            rows.append({"date": t, "entry": e, "days": int(k[0]) + 1, "dip": float(lw[:k[0] + 1].min() / e - 1)})
        elif len(hi) == limit:
            rows.append({"date": t, "entry": e, "days": 10 ** 6, "dip": float(lw.min() / e - 1)})
        else:
            rows.append({"date": t, "entry": e, "days": None, "dip": float(lw.min() / e - 1) if len(lw) else None})
        rows[-1]["elapsed"] = int(len(hi))
    return pd.DataFrame(rows)


def conditions(row: dict, health: str | None = None) -> list[str]:
    """The situations the self-tuning watches: each can be held back if its live record is clearly worse."""
    c = []
    if (row.get("m200") or 0) < 0:
        c.append("market below its 200-day average")
    if (row.get("s200") or 0) < 0:
        c.append("stock below its 200-day average")
    if (row.get("rsi") or 50) > 70:
        c.append("very stretched (RSI over 70)")
    if (row.get("rsi") or 50) < 30:
        c.append("oversold (RSI under 30)")
    if (row.get("atrp") or 0) > 0.06:
        c.append("very volatile (daily range over 6%)")
    if health in WEAK:
        c.append("weak company health")
    return c


def band_stats(w: pd.DataFrame) -> dict | None:
    w = w.dropna(subset=["days"])
    if len(w) < 30:
        return None
    d = w["days"]
    dates = int(w["date"].nunique()) if "date" in w else None
    return {"signals": int(len(w)), "separate_dates": dates,
            "bunched": dates is not None and dates < 30,
            "within_5_days": round(float((d <= 5).mean()), 3),
            "within_1_month": round(float((d <= 21).mean()), 3), "within_3_months": round(float((d <= 63).mean()), 3),
            "longer_than_3_months": round(float((d > 63).mean()), 3),
            "median_wait_days": float(d[d < 10 ** 6].median()),
            "typical_dip_pct": round(float(w["dip"].median()) * 100, 1),
            "worst_tenth_dip_pct": round(float(w["dip"].quantile(0.1)) * 100, 1)}


def train(panel: dict[str, pd.DataFrame], spy: pd.Series, today: date, min_prob: float = 0.90, step: int = 3,
          watchlist: dict[str, pd.DataFrame] | None = None, holdout_years: int = 1) -> dict:
    """Fit on everything up to a year ago (S&P 500 plus the watchlist, the watchlist weighted double) and measure
    the signal on the year after, which the model never saw. That tested model is the one used live, so every number
    it shows was measured on it; the monthly retrain moves the window forward, so it keeps learning from recent
    prices, including how its own signals turned out."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    mkt = market(spy)
    cut = pd.Timestamp(today) - pd.DateOffset(years=holdout_years)
    fit, test = [], []
    mine = watchlist or {}
    for t, d in list(panel.items()) + list(mine.items()):
        if len(d) < 400:
            continue
        f = features(d, mkt)
        f["y"] = label(d)
        f["w"] = 2.0 if t in mine else 1.0
        f = f.dropna(subset=FEATURES[:15])
        fit.append(f[f.index < cut - pd.Timedelta(days=10)].dropna(subset=["y"]).iloc[::step])
        test.append((t, d, f[f.index >= cut]))
    fit = pd.concat(fit)
    model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=200,
                                           random_state=0).fit(fit[FEATURES], fit["y"], sample_weight=fit["w"])
    strong, all_w, mine_strong = [], [], []
    for t, d, f in test:
        if f.empty:
            continue
        p = model.predict_proba(f[FEATURES])[:, 1]
        picked = f.index[p >= min_prob]
        if len(picked):
            w = waits(d, picked)
            strong.append(w)
            if t in mine:
                mine_strong.append(w)
        all_w.append(waits(d, f.index[::10]))
    meta = {"trained": today.isoformat(), "fit_until": str(cut.date()), "tested_from": str(cut.date()),
            "fit_rows": int(len(fit)), "min_prob": min_prob,
            "tested_strong": band_stats(pd.concat(strong)) if strong else None,
            "tested_strong_watchlist": band_stats(pd.concat(mine_strong)) if mine_strong else None,
            "tested_any_day": band_stats(pd.concat(all_w)) if all_w else None}
    return {"model": model, "meta": meta}


def load(path: Path = MODEL) -> dict | None:
    try:
        return pickle.loads(path.read_bytes())
    except (FileNotFoundError, EOFError, pickle.UnpicklingError, AttributeError, ModuleNotFoundError):
        return None


def prob_now(bundle: dict, d: pd.DataFrame, spy: pd.Series) -> tuple[float, pd.Timestamp, float, dict] | None:
    f = features(d, market(spy)).dropna(subset=FEATURES[:15])
    if f.empty:
        return None
    last = f.iloc[[-1]]
    p = float(bundle["model"].predict_proba(last[FEATURES])[0, 1])
    return p, last.index[-1], float(_clean(d)["Close"].iloc[-1]), last.iloc[0].to_dict()


def costs(ticker: str, cfg: dict | None = None) -> float:
    """Round-trip cost in an ISA as a fraction: foreign exchange on US shares, stamp duty or the French tax."""
    c = (cfg or {}).get("isa_costs") or {}
    if ticker.endswith(".L"):
        return float(c.get("uk", 0.005))
    if ticker.endswith(".PA"):
        return float(c.get("france", 0.004))
    return float(c.get("us", 0.003))


def view(bundle: dict | None, ticker: str, d: pd.DataFrame, spy: pd.Series, cfg: dict | None = None,
         db=None, health: str | None = None) -> dict | str:
    """For the stock tool: today's odds of +1% within 5 days from tomorrow's open, and what such odds did in tests."""
    if not bundle:
        return "not available yet (the 1% model trains on the first nightly run)"
    r = prob_now(bundle, d, spy)
    if not r:
        return "not enough history"
    p, when, close, row = r
    m = bundle["meta"]
    cost = costs(ticker, cfg)
    tune = latest_tuning(db) if db is not None else None
    level = tune["level"] if tune else m["min_prob"]
    held = [c for c in conditions(row, health) if c in (tune or {}).get("held_back", [])]
    if tune and ticker in tune.get("held_back", []):
        held.append(ticker)
    return {"prob_plus_1pct_within_5_days": round(p, 3), "as_of_close": str(when.date()), "close": round(close, 2),
            "signal": p >= level and not held, "signal_level": level,
            "held_back_by_live_record": held or None,
            "live_record": (tune or {}).get("live") or "no live results scored yet",
            "buy": f"at the next open (around {close:.2f})",
            "sell_order": f"1% above your fill (about {close * 1.01:.2f})",
            "net_after_costs_pct": round((TARGET - cost) * 100, 2),
            "tested_at_signal_level_or_above": m.get("tested_strong"),
            "tested_on_watchlist_stocks": m.get("tested_strong_watchlist"), "tested_any_day": m.get("tested_any_day"),
            "how_measured": f"model fitted on S&P 500 and watchlist stocks until {m['fit_until']}, odds measured on the unseen "
                            f"period from {m['tested_from']}: buy at the next open, sell order 1% higher, hold until it fills"}


# ---------- memory, scoring, alerts ----------

def setup(db) -> None:
    db.executescript(SCHEMA)


def score_due(db, daily_for, today: date) -> list[str]:
    log = []
    cache: dict = {}

    def daily(tk):
        if tk not in cache:
            try:
                cache[tk] = daily_for(tk)
            except Exception:
                cache[tk] = None
        return cache[tk]
    # every night's prediction: success or failure at 5 days as soon as it is known
    for rid, tk, sd in db.execute("SELECT id, ticker, signal_date FROM onepct_predictions WHERE scored IS NULL").fetchall():
        d = daily(tk)
        if d is None:
            continue
        w = waits(d, pd.DatetimeIndex([pd.Timestamp(sd)]))
        if w.empty:
            continue
        r = w.iloc[0]
        hit = r["days"] is not None and not pd.isna(r["days"]) and r["days"] <= HORIZON
        if not hit and r["elapsed"] < HORIZON:
            continue
        db.execute("UPDATE onepct_predictions SET entry=?, hit_5d=?, days_to_hit=?, dip_pct=?, scored=? WHERE id=?",
                   (float(r["entry"]), int(hit), None if r["days"] is None or pd.isna(r["days"]) else int(r["days"]),
                    None if r["dip"] is None else round(float(r["dip"]) * 100, 2), today.isoformat(), rid))
    for rid, tk, sd in db.execute("SELECT id, ticker, signal_date FROM onepct_signals WHERE scored IS NULL").fetchall():
        d = daily(tk)
        if d is None:
            continue
        w = waits(d, pd.DatetimeIndex([pd.Timestamp(sd)]))
        if w.empty:
            continue
        r = w.iloc[0]
        if r["days"] is None or pd.isna(r["days"]):
            db.execute("UPDATE onepct_signals SET entry=? WHERE id=?", (float(r["entry"]), rid))
            continue
        days = int(r["days"])
        db.execute("UPDATE onepct_signals SET entry=?, days_to_hit=?, dip_pct=?, scored=? WHERE id=?",
                   (float(r["entry"]), days, round(float(r["dip"]) * 100, 2), today.isoformat(), rid))
        log.append(f"{tk} signal of {sd}: " + (f"+1% after {days} trading days" if days < 10 ** 6 else "not in a year"))
    db.commit()
    return log


def scorecard(db) -> dict | None:
    rows = db.execute("SELECT days_to_hit, dip_pct FROM onepct_signals WHERE scored IS NOT NULL").fetchall()
    open_ = db.execute("SELECT COUNT(*) FROM onepct_signals WHERE scored IS NULL").fetchone()[0]
    if not rows and not open_:
        return None
    d = [r[0] for r in rows]
    return {"scored": len(rows), "waiting": open_, "within_5_days": sum(x <= 5 for x in d),
            "within_1_month": sum(x <= 21 for x in d)}


def _rate(rows) -> tuple[int, float | None]:
    return len(rows), (sum(r["hit"] for r in rows) / len(rows) if rows else None)


def tune(db, base_level: float, target: float, today: date) -> dict:
    """Set tonight's alert level and what to hold back from the last year of live results; logged in onepct_tuning."""
    rows = [{"ticker": t, "p": p, "cond": json.loads(c or "[]"), "hit": h} for t, p, c, h in db.execute(
        "SELECT ticker, prob, conditions, hit_5d FROM onepct_predictions WHERE hit_5d IS NOT NULL AND signal_date >= ?",
        ((today - timedelta(days=365)).isoformat(),)).fetchall()]
    prev = latest_tuning(db)
    old = prev["level"] if prev else base_level
    level, notes = old, []
    levels = [round(LEVEL_MIN + i / 100, 2) for i in range(int(round((LEVEL_MAX - LEVEL_MIN) * 100)) + 1)]
    measured = [(lv, *_rate([r for r in rows if r["p"] >= lv])) for lv in levels]
    measured = [m for m in measured if m[1] >= MIN_LIVE]
    if measured:
        good = [lv for lv, n, rate in measured if rate >= target]
        want = min(good) if good else LEVEL_MAX
        level = round(min(max(want, old - LEVEL_STEP), old + LEVEL_STEP), 2)
        level = min(max(level, LEVEL_MIN), LEVEL_MAX)
        if level != old:
            n, rate = _rate([r for r in rows if r["p"] >= old])
            notes.append(f"alert level {old:.2f} -> {level:.2f} (live: {rate:.0%} of {n} predictions at {old:.2f} or "
                         f"more reached +1% within 5 days; target {target:.0%})")
    strong = [r for r in rows if r["p"] >= LEVEL_MIN]
    held_before = set(prev["held_back"]) if prev else set()
    held = set()
    groups = {c for r in strong for c in r["cond"]} | {r["ticker"] for r in strong} | held_before
    for g in sorted(groups):
        n, rate = _rate([r for r in strong if g in r["cond"] or r["ticker"] == g])
        if n < MIN_GROUP:
            if g in held_before:
                held.add(g)  # not enough new evidence to release it
            continue
        if rate < target - 0.15 or (g in held_before and rate < target - 0.05):
            held.add(g)
            if g not in held_before:
                notes.append(f"holding back '{g}': live {rate:.0%} of {n} reached +1% within 5 days")
        elif g in held_before:
            notes.append(f"releasing '{g}': live record recovered to {rate:.0%} of {n}")
    n, rate = _rate([r for r in rows if r["p"] >= level])
    live = (f"{rate:.0%} of {n} live predictions at {level:.2f} or more reached +1% within 5 days (last year)"
            if n else f"{len(rows)} live predictions scored, none yet at {level:.2f} or more")
    db.execute("INSERT INTO onepct_tuning (made, level, held_back, live, note) VALUES (?,?,?,?,?)",
               (today.isoformat(), level, json.dumps(sorted(held)), live, "; ".join(notes) or None))
    db.commit()
    return {"level": level, "held_back": sorted(held), "live": live, "notes": notes}


def latest_tuning(db) -> dict | None:
    try:
        r = db.execute("SELECT level, held_back, live, note, made FROM onepct_tuning ORDER BY id DESC LIMIT 1").fetchone()
    except Exception:
        return None
    return {"level": r[0], "held_back": json.loads(r[1] or "[]"), "live": r[2], "note": r[3], "made": r[4]} if r else None


def misses_text(db, days: int = 30, limit: int = 6) -> str:
    """Recent strong predictions that failed, for the Sunday reflection."""
    try:
        rows = db.execute("SELECT ticker, signal_date, prob, conditions, days_to_hit, dip_pct, alerted FROM onepct_predictions "
                          "WHERE hit_5d = 0 AND prob >= ? AND signal_date >= date('now', ?) ORDER BY prob DESC LIMIT ?",
                          (LEVEL_MIN, f"-{days} days", limit)).fetchall()
    except Exception:
        return ""
    return "\n".join(f"[1%] {t} {sd}: model odds {p:.0%} of +1% within 5 days, it did not come"
                     + (f" (came after {dd} days)" if dd and dd < 10 ** 6 else "") + f"; deepest dip {dip:+.1f}%; "
                     f"situation: {', '.join(json.loads(c or '[]')) or 'none flagged'}{'; alert was sent' if a else ''}"
                     for t, sd, p, c, dd, dip, a in rows)


def alert(stock: dict, p: float, when: pd.Timestamp, close: float, meta: dict, card: dict | None, cfg: dict | None,
          now: datetime, health: str | None = None, tuning: dict | None = None) -> dict:
    tk, name = stock["ticker"], stock.get("name", stock["ticker"])
    cost = costs(tk, cfg)
    s = meta.get("tested_strong") or {}
    notes = [f"Model odds of trading 1% above tomorrow's open within 5 trading days: {p:.0%} (signal level {meta['min_prob']:.0%}).",
             f"Buy at the open, around {close:.2f} (the close on {when.date()}); then put a sell order 1% above your fill "
             f"(about {close * 1.01:.2f}). After estimated costs that is about {(TARGET - cost) * 100:+.1f}%."]
    if s and s.get("bunched"):
        notes.append(f"Caution: in the unseen test, signals this strong fell on only {s['separate_dates']} separate dates "
                     f"(one market event), so the tested odds below are not reliable.")
    if s:
        notes.append(f"Tested on {s['signals']} signals this strong in the unseen period from {meta['tested_from']}: +1% came "
                     f"within 5 days {s['within_5_days']:.0%} of the time, within 1 month {s['within_1_month']:.0%}, within "
                     f"3 months {s['within_3_months']:.0%}; {s['longer_than_3_months']:.1%} waited longer.")
        notes.append(f"While waiting the price typically dipped {s['typical_dip_pct']:+.1f}% below the buy, and in the worst "
                     f"tenth of cases {s['worst_tenth_dip_pct']:+.1f}%, so be ready to hold through that.")
    if tuning and tuning.get("live"):
        notes.append(f"Self-check: {tuning['live']}; tonight's alert level {tuning['level']:.2f}.")
    if card and card["scored"]:
        notes.append(f"Live record so far: {card['within_5_days']} of {card['scored']} signals reached +1% within 5 days "
                     f"({card['waiting']} still open).")
    sw = meta.get("tested_strong_watchlist") or {}
    if sw:
        notes.append(f"On your watchlist stocks alone: {sw['within_5_days']:.0%} of {sw['signals']} such signals reached +1% "
                     f"within 5 days and {sw['within_1_month']:.0%} within 1 month; worst tenth dip {sw['worst_tenth_dip_pct']:+.1f}%.")
    if health in ("weak", "distressed"):
        notes.append(f"Company health is {health}: if the 1% does not come quickly, a fall can last longer than usual.")
    if cost >= 0.004:
        notes.append("UK stamp duty or the French tax takes a large share of a 1% gain on this stock.")
    return {"id": f"{int(now.timestamp())}-{uuid.uuid4().hex[:6]}", "time": now.isoformat(timespec="seconds"),
            "kind": "one_percent", "ticker": tk, "name": name,
            "title": f"1% signal: {p:.0%} odds of +1% within a week (buy near {close:.2f}, sell 1% above)",
            "price": {"last": round(close, 2), "change_pct": None, "date": str(when.date())},
            "news": [], "signals": [], "outlook": None, "context": {"notes": notes}, "note": DISCLAIMER}


def nightly(cfg: dict, db, bundle: dict, panel: dict, spy: pd.Series, now: datetime | None = None,
            log: list | None = None, health: dict | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    log = log if log is not None else []
    setup(db)
    log += score_due(db, lambda t: panel.get(t), now.date())
    meta = bundle["meta"]
    base = float(cfg.get("onepct_min_prob", meta["min_prob"]))
    tuning = tune(db, base, float(cfg.get("onepct_target", 0.90)), now.date())
    log += [f"self-tuning: {n}" for n in tuning["notes"]]
    level, held = tuning["level"], set(tuning["held_back"])
    entries, ranked = [], []
    for stock in cfg["stocks"]:
        tk = stock["ticker"]
        d = panel.get(tk)
        if d is None or len(d) < 260:
            log.append(f"{tk}: no prices")
            continue
        r = prob_now(bundle, d, spy)
        if not r:
            continue
        p, when, close, row = r
        ranked.append((p, tk))
        h = (health or {}).get(tk)
        cond = conditions(row, h)
        db.execute("INSERT OR IGNORE INTO onepct_predictions (ticker, signal_date, prob, close, health, conditions) "
                   "VALUES (?,?,?,?,?,?)", (tk, str(when.date()), round(p, 4), round(close, 4), h, json.dumps(cond)))
        db.commit()
        if p < level:
            continue
        blocked = [c for c in cond if c in held] + ([tk] if tk in held else [])
        if blocked:
            log.append(f"{tk}: {p:.0%}, held back by its live record ({', '.join(blocked)})")
            continue
        last = db.execute("SELECT MAX(signal_date) FROM onepct_signals WHERE ticker=?", (tk,)).fetchone()[0]
        if last and (when - pd.Timestamp(last)).days < QUIET_DAYS:
            log.append(f"{tk}: {p:.0%}, signalled on {last} already")
            continue
        db.execute("INSERT OR IGNORE INTO onepct_signals (ticker, made, signal_date, prob, close) VALUES (?,?,?,?,?)",
                   (tk, now.date().isoformat(), str(when.date()), round(p, 4), round(close, 4)))
        db.execute("UPDATE onepct_predictions SET alerted=1 WHERE ticker=? AND signal_date=?", (tk, str(when.date())))
        db.commit()
        entries.append(alert(stock, p, when, close, meta, scorecard(db), cfg, now, h, tuning))
    ranked.sort(reverse=True)
    log.append(f"odds of +1% within 5 days (alert level {level:.2f}): " + ", ".join(f"{t} {p:.0%}" for p, t in ranked))
    return entries


def monday(cfg: dict, db, bundle: dict, panel: dict, spy: pd.Series, now: datetime | None = None,
           health: dict | None = None) -> dict | None:
    """One Monday-morning summary: every watchlist stock ranked by its odds of +1% within a week, with the price to
    buy near and the sell order. Uses finished days only, and says which stocks reach the tested signal level."""
    now = now or datetime.now(timezone.utc)
    setup(db)
    today = pd.Timestamp(now.date())
    tuning = latest_tuning(db)
    level = tuning["level"] if tuning else float(cfg.get("onepct_min_prob", bundle["meta"]["min_prob"]))
    held = set((tuning or {}).get("held_back", []))
    spy = spy[spy.index < today]
    rows, missing, last = [], [], None
    for stock in cfg["stocks"]:
        tk = stock["ticker"]
        d = panel.get(tk)
        d = None if d is None else d[d.index < today]
        r = prob_now(bundle, d, spy) if d is not None and len(d) >= 260 else None
        if not r:
            missing.append(tk)
            continue
        p, when, close, row = r
        h = (health or {}).get(tk)
        blocked = tk in held or any(c in held for c in conditions(row, h))
        rows.append((p, tk, close, p >= level and not blocked, h))
        last = max(last, when) if last is not None else when
    if not rows:
        return None
    rows.sort(key=lambda r: -r[0])
    picks = [r[1] for r in rows if r[3]]
    notes = []
    for i, (p, tk, close, ok, h) in enumerate(rows, 1):
        notes.append(f"{i}. {tk}: {p:.0%} odds. Buy near {close:.2f}, sell order {close * (1 + TARGET):.2f}, about "
                     f"{(TARGET - costs(tk, cfg)) * 100:+.1f}% after costs" + (" - SIGNAL" if ok else "")
                     + (f" ({h} company health)" if h in WEAK else ""))
    notes.append(f"Buy at the open; the sell order goes 1% above your actual fill. Only SIGNAL stocks reach the tested "
                 f"level ({level:.0%}); any stock on any day reaches +1% within a week about "
                 f"{(bundle['meta'].get('tested_any_day') or {}).get('within_5_days', 0):.0%} of the time.")
    s = bundle["meta"].get("tested_strong_watchlist") or bundle["meta"].get("tested_strong")
    if s:
        notes.append(f"In the worst tenth of tested signals the price first fell {s['worst_tenth_dip_pct']:+.1f}% or more.")
    for tk, sd, entry in db.execute("SELECT ticker, signal_date, entry FROM onepct_signals WHERE scored IS NULL "
                                    "AND entry IS NOT NULL ORDER BY signal_date").fetchall():
        c = next((r[2] for r in rows if r[1] == tk), None)
        if c:
            notes.append(f"Still open: {tk} signal of {sd}, bought at {entry:.2f}, now {(c / entry - 1) * 100:+.1f}%.")
    if missing:
        notes.append("No prices for: " + ", ".join(missing))
    title = (f"This week's buy prices: {len(picks)} signal{'s' if len(picks) != 1 else ''} ({', '.join(picks)})" if picks
             else f"This week's buy prices: no signal, closest {rows[0][1]} {rows[0][0]:.0%}")
    return {"id": f"{int(now.timestamp())}-{uuid.uuid4().hex[:6]}", "time": now.isoformat(timespec="seconds"),
            "kind": "monday_prices", "ticker": "WATCHLIST", "name": "Your watchlist", "title": title,
            "price": None, "news": [], "signals": [], "outlook": None,
            "context": {"notes": notes + [f"From the close of {last.date()}."]}, "note": DISCLAIMER}


def report(db) -> str:
    setup(db)
    rows = db.execute("SELECT ticker, signal_date, prob, entry, days_to_hit, dip_pct FROM onepct_signals "
                      "ORDER BY signal_date DESC LIMIT 40").fetchall()
    tune_ = latest_tuning(db)
    head = []
    if tune_:
        head.append(f"Alert level {tune_['level']:.2f} (set {tune_['made']}); held back: "
                    f"{', '.join(tune_['held_back']) or 'nothing'}; {tune_['live']}")
    bands = db.execute("SELECT CASE WHEN prob >= 0.95 THEN '95%+' WHEN prob >= 0.9 THEN '90-95%' WHEN prob >= 0.85 "
                       "THEN '85-90%' ELSE 'under 85%' END AS b, COUNT(*), AVG(hit_5d) FROM onepct_predictions "
                       "WHERE hit_5d IS NOT NULL GROUP BY b ORDER BY b DESC").fetchall()
    for b, n, rate in bands:
        head.append(f"  live odds {b}: {rate:.0%} of {n} reached +1% within 5 days")
    if not rows:
        return "\n".join(head + ["No 1% signals yet."])
    out = head + ["date        ticker   odds  entry    days to +1%   deepest dip"]
    for tk, sd, p, e, dd, dip in rows:
        days = "open" if dd is None else ("over a year" if dd >= 10 ** 6 else str(dd))
        out.append(f"{sd}  {tk:7} {p:5.0%}  {'' if e is None else f'{e:.2f}':8} {days:13} "
                   f"{'' if dip is None else f'{dip:+.1f}%'}")
    return "\n".join(out)


def sp500_panel(today: date) -> dict[str, pd.DataFrame]:  # pragma: no cover - network
    """S&P 500 daily prices since 2008: the filings backtest's copy when recent, else downloaded."""
    import runwatch
    import universe
    cache = HOME / "filings" / "backtest_prices.pkl"
    if cache.exists() and datetime.now().timestamp() - cache.stat().st_mtime < 40 * 86400:
        return pickle.loads(cache.read_bytes())
    tickers = [x["ticker"] for x in universe.load(HOME / "universe.json")["sp500"]] + ["SPY"]
    return runwatch.download(tickers, period="20y")


def main(argv: list[str]) -> int:  # pragma: no cover - network
    import warnings

    import yaml

    import memory
    import runwatch
    from run import append_inbox
    warnings.filterwarnings("ignore")
    today = date.today()
    db = memory.connect(HOME / "memory.db")
    cmd = argv[0] if argv else ""
    if cmd == "report":
        print(report(db))
        return 0
    cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
    bundle = load()
    if cmd == "monday" and not bundle:
        print("no 1% model yet; the nightly run trains it")
        return 1
    stale = not bundle or (today - date.fromisoformat(bundle["meta"]["trained"])).days >= RETRAIN_DAYS
    if cmd == "train" or (cmd == "nightly" and stale):
        panel = sp500_panel(today)
        spy = panel.pop("SPY")["Close"]
        mine = runwatch.download([s["ticker"] for s in cfg["stocks"]], period="20y", chunk=20)
        bundle = train(panel, spy, today, float(cfg.get("onepct_min_prob", 0.90)), watchlist=mine)
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        MODEL.write_bytes(pickle.dumps(bundle))
        print("1% model trained:", json.dumps(bundle["meta"]))
        if cmd == "train":
            return 0
    if cmd not in ("nightly", "monday"):
        print(__doc__)
        return 2
    tickers = [s["ticker"] for s in cfg["stocks"]]
    panel = runwatch.download(tickers + ["SPY"], period="2y", chunk=20)
    spy = panel.pop("SPY")["Close"]
    log: list[str] = []
    health = runwatch.load_json(HOME / "runwatch_state.json", {}).get("health") or {}
    if cmd == "monday":
        entry = monday(cfg, db, bundle, panel, spy, health=health)
        if not entry:
            print("Monday prices: no stock had prices, nothing sent")
            return 1
        print("\n".join([entry["title"], *entry["context"]["notes"]]))
        if "--dry" not in argv:
            append_inbox([entry])
        return 0
    entries = nightly(cfg, db, bundle, panel, spy, log=log, health=health)
    if entries:
        append_inbox(entries)
    print("\n".join(log))
    print(f"1% signals: {len(entries)} sent")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

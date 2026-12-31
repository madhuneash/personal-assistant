"""Self-teaching: every forecast is recorded, checked when it falls due, and the results change later forecasts.

    .venv/bin/python learn.py daily      score what fell due, refresh the corrections, retire weak lessons,
                                         then practise: forecast every monitored stock for 3, 5 and 21 days
    .venv/bin/python learn.py reflect    the agent studies its worst recent misses and writes lessons
    .venv/bin/python learn.py report     how the forecasts are doing (for the owner)

The model's weights are never changed. What it learns lives in two places:

  corrections (numbers)  measured from scored forecasts, applied to every new one automatically:
                         ranges widened or narrowed so 80% of moves land inside, the stated chance pulled to
                         what was actually achieved, and a steady lean (always too hopeful) taken out
  lessons (words)        written by the agent from its biggest misses, shown in its prompts; each lesson's
                         forecasts are scored, and a lesson that does worse than average is retired

Every forecast is also compared with a plain baseline (the stock's usual move over that horizon), so it is
clear whether the agent adds anything at all.
"""
from __future__ import annotations

import json
import os
import random
import statistics
import sys
import time
from datetime import date, timedelta
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
HORIZONS = {3: "3 days", 5: "1 week", 21: "1 month"}
MIN_SCORED = 15      # corrections start once this many forecasts of a horizon are scored
WINDOW_DAYS = 180    # corrections use forecasts scored in the last six months
MAX_LESSONS = 12
CHANCE_CAP = 75.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS predictions (
  id INTEGER PRIMARY KEY,
  ticker TEXT NOT NULL, source TEXT NOT NULL, made TEXT NOT NULL, created REAL NOT NULL,
  horizon INTEGER NOT NULL, due TEXT NOT NULL, start_price REAL NOT NULL,
  expected REAL NOT NULL, low REAL NOT NULL, high REAL NOT NULL, chance REAL,
  raw TEXT, features TEXT, baseline REAL, baseline_up REAL, lessons TEXT, reasoning TEXT,
  scored REAL, actual REAL, dir_right INTEGER, inside INTEGER, abs_err REAL, baseline_err REAL
);
CREATE INDEX IF NOT EXISTS predictions_due ON predictions(scored, due);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY, created REAL NOT NULL, scope TEXT NOT NULL, horizon TEXT NOT NULL,
  text TEXT NOT NULL, from_misses TEXT, status TEXT NOT NULL DEFAULT 'active', retired_reason TEXT
);
"""


def setup(db) -> None:
    db.executescript(SCHEMA)


def bucket(h: int) -> str:
    return "short" if h <= 5 else "month" if h <= 42 else "long"


def due_date(made: date, h: int) -> str:
    """About h trading days later (weekends skipped; holidays are absorbed when scoring)."""
    d, n = made, 0
    while n < h:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return d.isoformat()


# ---------- recording ----------

def record(db, *, ticker, source, horizon, start_price, est: dict, made: date | None = None, features=None,
           baseline=None, lessons=(), raw=None) -> int:
    made = made or date.today()
    cur = db.execute(
        "INSERT INTO predictions (ticker, source, made, created, horizon, due, start_price, expected, low, high, "
        "chance, raw, features, baseline, baseline_up, lessons, reasoning) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ticker, source, made.isoformat(), time.time(), horizon, due_date(made, horizon), start_price,
         est["expected_move_pct"], est["low_pct"], est["high_pct"], est.get("chance_pct"),
         json.dumps(raw) if raw else None, json.dumps(features or {}),
         (baseline or {}).get("median_pct"), (baseline or {}).get("up_share"), json.dumps(list(lessons)),
         str(est.get("reasoning") or "")[:600]))
    db.commit()
    return cur.lastrowid


# ---------- scoring ----------

def outcome(closes, made: str, horizon: int) -> float | None:
    """Percent move from the last close on or before the day the forecast was made to `horizon` closes later."""
    days = [d.date().isoformat() for d in closes.index]
    i = max((k for k, d in enumerate(days) if d <= made), default=None)
    if i is None or i + horizon >= len(days):
        return None
    c = closes.to_numpy(dtype=float)
    return round((c[i + horizon] / c[i] - 1) * 100, 2)


def score_due(db, closes_for, today: date | None = None) -> list[str]:
    today = (today or date.today()).isoformat()
    log = []
    rows = db.execute("SELECT * FROM predictions WHERE scored IS NULL AND due <= ?", (today,)).fetchall()
    for r in rows:
        try:
            actual = outcome(closes_for(r["ticker"]), r["made"], r["horizon"])
        except Exception as e:
            log.append(f"{r['ticker']}: not scored ({type(e).__name__})")
            continue
        if actual is None:
            continue  # a holiday pushed the last close out: next day
        exp = r["expected"]
        right = None if exp == 0 or abs(actual) < 0.5 else int((exp > 0) == (actual > 0))
        base_err = abs(actual - r["baseline"]) if r["baseline"] is not None else None
        db.execute("UPDATE predictions SET scored=?, actual=?, dir_right=?, inside=?, abs_err=?, baseline_err=? "
                   "WHERE id=?", (time.time(), actual, right, int(r["low"] <= actual <= r["high"]),
                                  round(abs(actual - exp), 2), None if base_err is None else round(base_err, 2),
                                  r["id"]))
        log.append(f"{r['ticker']} {HORIZONS.get(r['horizon'], r['horizon'])} from {r['made']}: said "
                   f"{exp:+.1f}% ({r['low']:+.1f} to {r['high']:+.1f}), was {actual:+.1f}% "
                   f"{'inside' if r['low'] <= actual <= r['high'] else 'OUTSIDE'} the range"
                   + ("" if right is None else f", direction {'right' if right else 'wrong'}"))
    db.commit()
    return log


# ---------- corrections ----------

def _scored(db, horizon_bucket: str | None = None, since_days: int = WINDOW_DAYS, ticker: str | None = None,
            source: str | None = None):
    """Scored forecasts. source None: the agent's own (alerts and practice); "kronos": Kronos's, kept apart so its
    record never moves the agent's corrections."""
    cutoff = time.time() - since_days * 86400
    where = " AND source = 'kronos'" if source == "kronos" else " AND source != 'kronos'"
    rows = db.execute("SELECT * FROM predictions WHERE scored IS NOT NULL AND scored >= ?" + where +
                      (" AND ticker=?" if ticker else ""), (cutoff, ticker) if ticker else (cutoff,)).fetchall()
    return [r for r in rows if horizon_bucket is None or bucket(r["horizon"]) == horizon_bucket]


def stats(rows) -> dict | None:
    if not rows:
        return None
    called = [r for r in rows if r["dir_right"] is not None]
    with_base = [r for r in rows if r["baseline_err"] is not None]
    return {
        "n": len(rows),
        "direction_right": round(sum(r["dir_right"] for r in called) / len(called), 2) if called else None,
        "inside_range": round(sum(r["inside"] for r in rows) / len(rows), 2),
        "mean_error_pct": round(statistics.mean(r["abs_err"] for r in rows), 2),
        "lean_pct": round(statistics.median(r["actual"] - r["expected"] for r in rows), 2),
        "beat_baseline": round(sum(r["abs_err"] < r["baseline_err"] for r in with_base) / len(with_base), 2)
        if with_base else None,
    }


def corrections(db) -> dict:
    """Per horizon group, from forecasts as they were sent (already corrected), so the corrections are
    adjustments on top of the current ones: they settle once ranges hold 80% and the chance matches."""
    out = {}
    for b in ("short", "month", "long"):
        rows = _scored(db, b)
        s = stats(rows)
        if not s or s["n"] < MIN_SCORED:
            out[b] = {"active": False, "scored": s["n"] if s else 0, "needed": MIN_SCORED}
            continue
        n = len(rows)
        weight = n / (n + 30)  # trust grows with evidence
        ratios = sorted(abs(r["actual"] - (r["low"] + r["high"]) / 2) / max((r["high"] - r["low"]) / 2, 0.1)
                        for r in rows)
        q80 = ratios[min(len(ratios) - 1, int(0.8 * len(ratios)))]
        scale = 1 + (min(max(q80, 0.7), 2.5) - 1) * weight
        called = [r for r in rows if r["dir_right"] is not None and r["chance"]]
        slope = 1.0
        if len(called) >= MIN_SCORED:
            stated = statistics.mean(r["chance"] for r in called) / 100
            hit = sum(r["dir_right"] for r in called) / len(called)
            if stated > 0.5:
                slope = min(max((hit - 0.5) / (stated - 0.5), 0.0), 1.2)
            slope = 1 + (slope - 1) * weight
        out[b] = {"active": True, "scored": n, "range_scale": round(scale, 2), "chance_slope": round(slope, 2),
                  "lean_shift_pct": round(s["lean_pct"] * weight, 2), "stats": s}
    return out


def apply(est: dict | None, horizon: int, corr: dict) -> dict | None:
    """Correct a raw forecast with what the scored history says. Returns a new dict; `raw` keeps the original."""
    if not est:
        return est
    c = corr.get(bucket(horizon), {})
    if not c.get("active"):
        return dict(est)
    shift = c["lean_shift_pct"]
    mid, half = (est["low_pct"] + est["high_pct"]) / 2 + shift, (est["high_pct"] - est["low_pct"]) / 2
    exp = est["expected_move_pct"] + shift
    out = {**est, "expected_move_pct": round(exp, 1),
           "low_pct": round(min(mid - half * c["range_scale"], exp), 1),
           "high_pct": round(max(mid + half * c["range_scale"], exp), 1), "corrected": True}
    if est.get("chance_pct") is not None:
        out["chance_pct"] = round(max(50.0, min(50 + (est["chance_pct"] - 50) * c["chance_slope"], CHANCE_CAP)), 1)
    return out


# ---------- lessons ----------

def active_lessons(db, ticker: str | None = None, sector: str | None = None) -> list[dict]:
    rows = db.execute("SELECT id, scope, horizon, text FROM lessons WHERE status='active' ORDER BY created DESC")
    return [dict(r) for r in rows if r["scope"] in ("all", ticker, sector)][:MAX_LESSONS]


def lesson_text(lessons: list[dict]) -> str:
    if not lessons:
        return "none yet"
    return "\n".join(f"- [{x['scope']}, {x['horizon']}] {x['text']}" for x in lessons)


def review_lessons(db, min_uses: int = 20) -> list[str]:
    """Retire a lesson whose forecasts do clearly worse than the other forecasts of the same period."""
    log = []
    rows = _scored(db, None, since_days=365)
    for les in db.execute("SELECT * FROM lessons WHERE status='active'").fetchall():
        used = [r for r in rows if les["id"] in json.loads(r["lessons"] or "[]")]
        others = [r for r in rows if les["id"] not in json.loads(r["lessons"] or "[]") and r["created"] >= les["created"]]
        u, o = stats(used), stats(others)
        if not u or u["n"] < min_uses or not o or o["n"] < min_uses:
            continue
        worse_dir = (u["direction_right"] or 0) < (o["direction_right"] or 0) - 0.05
        worse_err = u["mean_error_pct"] > o["mean_error_pct"] * 1.1
        if worse_dir and worse_err:
            reason = (f"direction right {u['direction_right']:.0%} vs {o['direction_right']:.0%}, error "
                      f"{u['mean_error_pct']:.1f} vs {o['mean_error_pct']:.1f} points over {u['n']} forecasts")
            db.execute("UPDATE lessons SET status='retired', retired_reason=? WHERE id=?", (reason, les["id"]))
            log.append(f"lesson {les['id']} retired: {reason}")
    db.commit()
    return log


def add_lessons(db, lessons: list[dict], misses: list[int]) -> list[str]:
    log = []
    for les in lessons:
        db.execute("INSERT INTO lessons (created, scope, horizon, text, from_misses) VALUES (?,?,?,?,?)",
                   (time.time(), les["scope"], les["horizon"], les["text"], json.dumps(misses)))
        log.append(f"new lesson [{les['scope']}, {les['horizon']}]: {les['text']}")
    over = db.execute("SELECT id FROM lessons WHERE status='active' ORDER BY created DESC").fetchall()[MAX_LESSONS:]
    for r in over:  # the newest are kept; the oldest give way
        db.execute("UPDATE lessons SET status='retired', retired_reason='replaced by newer lessons' WHERE id=?",
                   (r["id"],))
    db.commit()
    return log


def worst_misses(db, days: int = 14, limit: int = 8) -> list[dict]:
    """The forecasts that went most wrong lately: outside the range, scored by how far outside."""
    rows = _scored(db, None, since_days=days)
    def badness(r):
        half = max((r["high"] - r["low"]) / 2, 0.1)
        return abs(r["actual"] - (r["low"] + r["high"]) / 2) / half + (0.5 if r["dir_right"] == 0 else 0)
    return [dict(r) for r in sorted(rows, key=badness, reverse=True)[:limit] if badness(r) > 1]


# ---------- the agent's parts ----------

PRACTICE = """Practice forecast for {name} ({ticker}). This is how you learn: it will be scored against the real \
price when each horizon ends, and your corrections and lessons come from those scores. {guard}

Do not search the web; use only the evidence below. Forecast the move from the last close over the next 3 \
trading days, 1 week (5) and 1 month (21). Start from the base rates in horizon_stats (and after_similar_moves \
for the short ones); move away from them only for evidence that is in the pack, and say which.
kronos_forecast, when present, is a candlestick model's forecast with its own scored record: give it weight only \
as far as that record beats the plain baseline, treat it as weak while it has few scored forecasts, and ignore \
any horizon marked outside_usual_range.

Lessons from your past misses (apply where they fit):
{lessons}

Your record so far: {record}

Evidence:
{pack}

Reply with ONLY this JSON, no other text:
{{"forecasts": [{{"horizon": 3, "expected_move_pct": 0.5, "low_pct": -4.0, "high_pct": 5.0, "chance_pct": 55, \
"lessons_used": [1], "reasoning": "one or two short sentences naming the evidence"}}, {{"horizon": 5, ...}}, \
{{"horizon": 21, ...}}]}}
low_pct and high_pct are your 80% range; chance_pct (50-75) is the chance the move has the sign of \
expected_move_pct."""

REFLECT = """You are reviewing your own stock forecasts that went most wrong, to learn from them. {guard}

For each miss you get what you forecast, why, the evidence you had, what really happened, and the news \
recorded since. Work out what you got wrong: a signal you over-trusted, news you under-weighted, a range too \
narrow for that stock, ignoring the market or sector, results or events you did not account for.

Then write at most 3 lessons that would have made these forecasts better AND are likely to hold in future. \
Each lesson is one short, specific rule you can apply from evidence you will have at forecast time (not \
hindsight). Scope is "all", a ticker, or a sector name; horizon is "short" (3-5 days), "month" or "all". Do not \
repeat a current lesson. If the misses look like plain bad luck, say so and give fewer lessons.

Current lessons:
{lessons}

Your record so far: {record}

Misses:
{misses}

Reply with ONLY this JSON, no other text:
{{"diagnosis": "two or three sentences", "lessons": [{{"scope": "all", "horizon": "short", "lesson": "..."}}]}}"""


def record_text(corr: dict) -> str:
    parts = []
    for b, c in corr.items():
        s = c.get("stats")
        if s:
            parts.append(f"{b}: {s['n']} scored, direction right {s['direction_right'] if s['direction_right'] is not None else '?'}, "
                         f"inside 80% range {s['inside_range']:.0%}, typical error {s['mean_error_pct']:.1f} points, "
                         f"lean {s['lean_pct']:+.1f} (real minus forecast), beat the plain baseline "
                         f"{s['beat_baseline'] if s['beat_baseline'] is not None else '?'}")
        else:
            parts.append(f"{b}: {c.get('scored', 0)} scored so far")
    return "; ".join(parts)


def parse_practice(text: str, lesson_ids: set[int]) -> dict[int, dict]:
    from review import _json, _num
    data = _json(text)
    out = {}
    for f in data.get("forecasts", []) if isinstance(data, dict) else []:
        if not isinstance(f, dict):
            continue
        try:
            h = int(f.get("horizon"))
        except (TypeError, ValueError):
            continue
        est, lo, hi = _num(f.get("expected_move_pct")), _num(f.get("low_pct")), _num(f.get("high_pct"))
        if h not in HORIZONS or est is None:
            continue
        lo = est if lo is None or lo > est else lo
        hi = est if hi is None or hi < est else hi
        ch = _num(f.get("chance_pct"), 0, 100)
        used = [int(x) for x in f.get("lessons_used", []) if isinstance(x, (int, float)) and int(x) in lesson_ids] \
            if isinstance(f.get("lessons_used"), list) else []
        out[h] = {"expected_move_pct": est, "low_pct": lo, "high_pct": hi,
                  "chance_pct": None if ch is None else max(50.0, min(ch, CHANCE_CAP)),
                  "lessons_used": used, "reasoning": str(f.get("reasoning") or "")[:400]}
    return out


def parse_reflect(text: str) -> tuple[str, list[dict]]:
    from review import _json
    data = _json(text)
    if not isinstance(data, dict):
        return "", []
    lessons = []
    for x in data.get("lessons", [])[:3] if isinstance(data.get("lessons"), list) else []:
        if isinstance(x, dict) and isinstance(x.get("lesson"), str) and 10 <= len(x["lesson"]) <= 300:
            h = x.get("horizon") if x.get("horizon") in ("short", "month", "all") else "all"
            lessons.append({"scope": str(x.get("scope") or "all")[:30], "horizon": h, "text": x["lesson"].strip()})
    return str(data.get("diagnosis") or "")[:600], lessons


def features(pack: dict) -> dict:
    t = pack.get("technical", {})
    sig = pack.get("chart_signals_now", [])
    return {"trend": pack.get("horizon_stats", {}).get("trend_now"), "rsi14": t.get("rsi14"),
            "macd_hist": t.get("macd_hist"), "moves": pack.get("price", {}).get("moves"),
            "signals_up": sum(1 for s in sig if s["passes_tests"] and s["direction"] == "up"),
            "signals_down": sum(1 for s in sig if s["passes_tests"] and s["direction"] == "down"),
            "expected_move_5d": (pack.get("expected_move_5d") or {}).get("pct"),
            "recent_events": [e["category"] for e in (pack.get("memory") or {}).get("recent_events", [])][:6]}


def baseline_for(pack: dict, horizon: int) -> dict | None:
    label = HORIZONS[horizon]
    h = pack.get("horizon_stats", {}).get("horizons", {}).get(label, {})
    return h.get("same_trend") or h.get("all")


def kronos_view(fc: dict, pack: dict, rec: dict) -> dict:
    """What the agent sees of a Kronos forecast: per horizon the median, range and chance, flagged when the median
    is outside the stock's own usual 80% band for that horizon, plus Kronos's scored record."""
    hs = pack.get("horizon_stats", {}).get("horizons", {})
    out = {}
    for h, g in fc.items():
        usual = (hs.get(HORIZONS.get(h, ""), {}) or {}).get("all") or {}
        lo, hi = usual.get("low_pct"), usual.get("high_pct")
        out[HORIZONS.get(h, f"{h} days")] = {
            **{k: g[k] for k in ("expected_move_pct", "low_pct", "high_pct", "chance_pct")},
            "outside_usual_range": bool(lo is not None and hi is not None and not lo <= g["expected_move_pct"] <= hi)}
    return {"forecasts": out, "record": rec}


def kronos_record(db) -> dict:
    return {b: stats(_scored(db, b, source="kronos")) or "nothing scored yet" for b in ("short", "month")}


START_LIMIT_S = 2500  # start no new stock after this: one answer may take 900 s and Hermes stops the job at 3600 s


def practice(db, cfg: dict, asker, pack_for, log: list, stocks: list[dict] | None = None,
             today: date | None = None, kronos_for=None, out_of_time=None) -> None:
    from review import GUARD
    today = today or date.today()
    corr = corrections(db)
    for stock in stocks or cfg["stocks"]:
        tk = stock["ticker"]
        if db.execute("SELECT 1 FROM predictions WHERE ticker=? AND source='practice' AND made=?",
                      (tk, today.isoformat())).fetchone():
            continue
        if out_of_time and out_of_time():  # Hermes stops a job after an hour; the second run does the rest
            log.append(f"{tk}: out of time, left for the next run")
            continue
        try:
            pack = pack_for(tk)
        except Exception as e:
            log.append(f"{tk}: no evidence ({type(e).__name__})")
            continue
        if pack.get("error"):
            log.append(f"{tk}: {pack['error']}")
            continue
        if pack.get("price", {}).get("last") is None:  # one stock without a price must not stop the rest
            log.append(f"{tk}: no latest price, skipped")
            continue
        if kronos_for is not None:
            try:
                fc = kronos_for(tk)
            except Exception as e:
                fc = None
                log.append(f"{tk}: kronos failed ({type(e).__name__})")
            if fc:
                for h, g in fc.items():  # recorded and scored as its own forecaster
                    record(db, ticker=tk, source="kronos", horizon=h, start_price=pack["price"]["last"], est=g,
                           made=today, baseline=baseline_for(pack, h), raw=g)
                pack = {**pack, "kronos_forecast": kronos_view(fc, pack, kronos_record(db))}
        lessons = active_lessons(db, tk, stock.get("sector"))
        slim = {k: v for k, v in pack.items() if k != "how_to_answer"}
        prompt = PRACTICE.format(name=stock.get("name", tk), ticker=tk, guard=GUARD, lessons=lesson_text(lessons),
                                 record=record_text(corr), pack=json.dumps(slim, default=str))
        try:
            got = parse_practice(asker(tk, prompt), {x["id"] for x in lessons})
        except Exception as e:  # the model is paused or busy: try the rest tomorrow
            log.append(f"{tk}: agent unavailable ({type(e).__name__}), stopping")
            return
        feats = features(pack)
        for h, raw in got.items():
            est = apply(raw, h, corr)
            record(db, ticker=tk, source="practice", horizon=h, start_price=pack["price"]["last"], est=est,
                   made=today, features=feats, baseline=baseline_for(pack, h), lessons=raw["lessons_used"], raw=raw)
        log.append(f"{tk}: practice " + ", ".join(
            f"{HORIZONS[h]} {g['expected_move_pct']:+.1f}%" for h, g in sorted(got.items())) if got
            else f"{tk}: no usable forecast")


def reflect(db, asker, log: list) -> None:
    from review import GUARD
    misses = worst_misses(db)
    try:
        import onepct
        one = onepct.misses_text(db)
    except Exception:
        one = ""
    if len(misses) < 3 and one.count("[1%]") < 3:
        log.append(f"reflect: only {len(misses)} clear misses in the last 2 weeks; nothing to learn yet")
        return
    import memory
    blocks = []
    for m in misses:
        news = [r for r in memory.recent(db, m["ticker"], days=60) if m["made"] <= r["event_date"] <= m["due"]]
        blocks.append(
            f"[{m['id']}] {m['ticker']}, {HORIZONS.get(m['horizon'], m['horizon'])} from {m['made']}: forecast "
            f"{m['expected']:+.1f}% (80% range {m['low']:+.1f} to {m['high']:+.1f}, chance {m['chance']}), real "
            f"{m['actual']:+.1f}%. Plain baseline was {m['baseline'] if m['baseline'] is not None else '?'}%.\n"
            f"  why: {m['reasoning']}\n  evidence then: {m['features']}\n"
            + "".join(f"  news since: {r['event_date']} ({r['category']}) {r['summary'][:160]}\n" for r in news[:5]))
    if one:
        blocks.append("1% signals that failed (the chart model's odds of +1% within 5 trading days; it tunes its own "
                      "level and held-back situations from these, so a lesson here is for how you explain and weigh "
                      "1% odds in answers):\n" + one)
    prompt = REFLECT.format(guard=GUARD, lessons=lesson_text(active_lessons(db)),
                            record=record_text(corrections(db)), misses="\n".join(blocks))
    diagnosis, lessons = parse_reflect(asker("reflect", prompt))
    log.append(f"reflect: {len(misses)} misses studied. {diagnosis}")
    log += add_lessons(db, lessons, [m["id"] for m in misses])


def report(db) -> str:
    corr = corrections(db)
    lines = ["Forecast record (last 6 months):"]
    for b, c in corr.items():
        s = stats(_scored(db, b))
        if not s:
            lines.append(f"  {b}: nothing scored yet")
            continue
        lines.append(f"  {b}: {s['n']} scored; direction right {s['direction_right']}; inside the 80% range "
                     f"{s['inside_range']:.0%}; typical error {s['mean_error_pct']:.1f} points; beat the plain "
                     f"baseline {s['beat_baseline']}; corrections {'on' if c.get('active') else 'not yet'}")
    for b in ("short", "month"):
        k = stats(_scored(db, b, source="kronos"))
        if k:
            lines.append(f"  kronos {b}: {k['n']} scored; direction right {k['direction_right']}; inside its range "
                         f"{k['inside_range']:.0%}; typical error {k['mean_error_pct']:.1f} points; beat the plain "
                         f"baseline {k['beat_baseline']}")
    pending = db.execute("SELECT COUNT(*) FROM predictions WHERE scored IS NULL").fetchone()[0]
    lines.append(f"  waiting to be scored: {pending}")
    lines.append("Active lessons:")
    lines += [f"  {x['id']}. [{x['scope']}, {x['horizon']}] {x['text']}" for x in active_lessons(db)] or ["  none yet"]
    return "\n".join(lines)


class PrintedLog(list):
    """Prints each line as it comes, so a run that is stopped halfway still shows what it did."""

    def append(self, line):
        print(line, flush=True)
        super().append(line)

    def __iadd__(self, lines):
        for line in lines:
            self.append(line)
        return self


def main(argv: list[str]) -> int:
    import fcntl
    import warnings

    import httpx
    import yaml

    import memory
    import outlook
    import review
    from run import daily_closes
    warnings.filterwarnings("ignore")

    cmd = argv[0] if argv else "report"
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "learn.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("assistant-stocks learn: previous run still going, skipped")
            return 0
        started = time.time()
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
        db = memory.connect(HOME / "memory.db")
        setup(db)
        log = PrintedLog()
        if cmd == "report":
            print(report(db))
            return 0
        cache: dict = {}
        with httpx.Client() as client:
            def asker(tag, prompt):
                return review.ask(client, f"assistant-stocks-learn-{tag.lower()}", prompt, timeout_s=900)

            if cmd == "daily":
                log += score_due(db, lambda s: daily_closes(s, cache))
                log += review_lessons(db)
                stocks = cfg["stocks"]
                if len(argv) > 1 and argv[1].isdigit():  # a random sample instead of all
                    stocks = random.sample(stocks, min(int(argv[1]), len(stocks)))
                kronos_for = None
                if cfg.get("kronos", True):
                    import yfinance as yf

                    import kronos_fc
                    fc = kronos_fc.Forecaster()
                    kronos_for = lambda tk: fc.forecast(yf.Ticker(tk).history(period="2y", auto_adjust=True))  # noqa: E731
                practice(db, cfg, asker, lambda tk: outlook.build(tk, cfg), log, stocks, kronos_for=kronos_for,
                         out_of_time=lambda: time.time() - started > START_LIMIT_S)
            elif cmd == "reflect":
                reflect(db, asker, log)
            else:
                print(f"unknown command {cmd}")
                return 2
        print(f"assistant-stocks learn {cmd}: done in {time.time() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

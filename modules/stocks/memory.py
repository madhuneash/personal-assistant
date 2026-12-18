"""Per-company event memory: every story the agent reads, its event type, and how the stock really moved after it.

One SQLite file (~/.assistant/stocks/memory.db) with full-text search (FTS5). No vector database: "similar event"
means the same event type (at this company, then at sector peers, then anywhere), and full-text search finds
related coverage. The reaction is measured from prices, not guessed:

  move_2d / move_5d   close-to-close from the last close before the event to 2 and 5 trading days later
  abn_2d / abn_5d     the same minus the benchmark's move (market or sector fund): the part due to the news

Two tiers. Confirmed events (verified=1) passed the source rules and are the only ones counted in the measured
history. Unconfirmed events (verified=0) are a likely cause of a past move that only a single or untrusted source
reported: kept apart, never counted in the statistics, and shown to the agent labelled as unconfirmed, to use
only where one clearly bears on the question (decision 75).
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import time
from datetime import date, datetime, timedelta
from pathlib import Path

CATEGORIES = {
    "earnings": "results, revenue, profit",
    "guidance": "forecast raised or cut",
    "deal": "merger, acquisition, sale of a unit",
    "contract": "big customer, partner or government contract won or lost",
    "product": "launch, delay, recall, safety problem",
    "regulation": "a regulator or government acting on this company: approval, ban, fine, licence",
    "government_policy": "policy that hits the company or its sector: tariffs, export rules, subsidies, taxes, "
                         "drug or price controls, defence or AI spending, interest-rate decisions",
    "geopolitics": "war, sanctions, trade disputes, elections, unrest affecting its markets or supply",
    "major_holder": "a big shareholder, founder, activist or fund building, selling or pledging a stake",
    "insider": "directors or officers buying or selling shares",
    "partner_competitor": "news from a big customer, supplier or rival that changes demand or prices",
    "legal": "lawsuit, court ruling, fine, investigation, fraud case",
    "leadership_change": "CEO, CFO or board change",
    "leadership_scandal": "misconduct or scandal involving leaders",
    "accounting": "restatement, auditor resigns, late filings, short-seller report",
    "cyber_attack": "hack, data breach, ransomware, major outage",
    "theft_security": "theft, smuggling, physical security",
    "supply": "supply chain, shortages, factory problems",
    "capital": "buyback, dividend, share offering, debt, index inclusion",
    "analyst": "rating or price-target change",
    "sector_macro": "news about the whole sector or economy",
    "other": "anything else",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ticker TEXT NOT NULL, sector TEXT, event_date TEXT NOT NULL, category TEXT NOT NULL,
  summary TEXT NOT NULL, impact INTEGER, material INTEGER NOT NULL, origin TEXT NOT NULL,
  sources TEXT NOT NULL, created REAL NOT NULL,
  move_2d REAL, move_5d REAL, abn_2d REAL, abn_5d REAL, measured REAL,
  est_move REAL, est_low REAL, est_high REAL, verified INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS events_ticker ON events(ticker, event_date);
CREATE VIRTUAL TABLE IF NOT EXISTS events_text USING fts5(summary, ticker UNINDEXED, tokenize='porter');
"""


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=60)  # the hourly run and a backfill may write at the same time
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    cols = {r[1] for r in db.execute("PRAGMA table_info(events)")}
    for c in ("est_move", "est_low", "est_high"):  # databases made before estimates were kept
        if c not in cols:
            db.execute(f"ALTER TABLE events ADD COLUMN {c} REAL")
    if "verified" not in cols:  # databases made before unconfirmed events were kept
        db.execute("ALTER TABLE events ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")
    import learn  # forecasts and lessons live in the same file
    learn.setup(db)
    return db


def add(db, *, ticker, sector, event_date, category, summary, impact, material, origin, sources,
        verified: bool = True) -> int:
    category = category if category in CATEGORIES else "other"
    cur = db.execute(
        "INSERT INTO events (ticker, sector, event_date, category, summary, impact, material, origin, sources, created,"
        " verified) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (ticker, sector, event_date, category, summary, impact, int(bool(material)), origin, json.dumps(sources),
         time.time(), int(bool(verified))))
    db.execute("INSERT INTO events_text (rowid, summary, ticker) VALUES (?,?,?)", (cur.lastrowid, summary, ticker))
    db.commit()
    return cur.lastrowid


def exists(db, ticker: str, event_date: str, window_days: int = 3) -> bool:
    d = date.fromisoformat(event_date)
    lo, hi = (d - timedelta(days=window_days)).isoformat(), (d + timedelta(days=window_days)).isoformat()
    return db.execute("SELECT 1 FROM events WHERE ticker=? AND event_date BETWEEN ? AND ? LIMIT 1",
                      (ticker, lo, hi)).fetchone() is not None


# ---------- reactions ----------

def reaction(closes, bench, event_date: str) -> dict | None:
    """closes / bench: pandas Series of daily closes indexed by date. None until 5 trading days have passed."""
    days = [d.date() if hasattr(d, "date") else d for d in closes.index]
    ev = date.fromisoformat(event_date)
    before = [i for i, d in enumerate(days) if d < ev]
    if not before or before[-1] + 5 >= len(days):
        return None
    b = before[-1]
    out = {}
    for n in (2, 5):
        move = float(closes.iloc[b + n] / closes.iloc[b] - 1)
        out[f"move_{n}d"] = round(move * 100, 2)
        out[f"abn_{n}d"] = None
        if bench is not None and len(bench):
            bd = {(d.date() if hasattr(d, "date") else d): float(v) for d, v in bench.items()}
            a, z = bd.get(days[b]), bd.get(days[b + n])
            if a and z:
                out[f"abn_{n}d"] = round((move - (z / a - 1)) * 100, 2)
    return out


def unmeasured(db, older_than_days: int = 8) -> list[sqlite3.Row]:
    cutoff = (date.today() - timedelta(days=older_than_days)).isoformat()
    return db.execute("SELECT * FROM events WHERE measured IS NULL AND event_date <= ?", (cutoff,)).fetchall()


def set_reaction(db, event_id: int, r: dict) -> None:
    db.execute("UPDATE events SET move_2d=?, move_5d=?, abn_2d=?, abn_5d=?, measured=? WHERE id=?",
               (r["move_2d"], r["move_5d"], r["abn_2d"], r["abn_5d"], time.time(), event_id))
    db.commit()


# ---------- recall ----------

def _fts_query(text: str) -> str:
    import re
    words = [w for w in re.findall(r"[A-Za-z]{4,}", text)][:12]
    return " OR ".join(f'"{w}"' for w in words)


def related(db, ticker: str, text: str, limit: int = 6, since_days: int = 365) -> list[dict]:
    """This company's earlier stories that share words with `text`, newest first (material or not)."""
    q = _fts_query(text)
    if not q:
        return []
    since = (date.today() - timedelta(days=since_days)).isoformat()
    rows = db.execute(
        "SELECT e.* FROM events_text t JOIN events e ON e.id = t.rowid WHERE events_text MATCH ? AND e.ticker = ? "
        "AND e.event_date >= ? AND e.verified = 1 ORDER BY e.event_date DESC LIMIT ?",
        (q, ticker, since, limit)).fetchall()
    return [_row(r) for r in rows]


def recent(db, ticker: str, days: int = 30) -> list[dict]:
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = db.execute("SELECT * FROM events WHERE ticker=? AND event_date >= ? AND material=1 AND verified=1 "
                      "ORDER BY event_date DESC LIMIT 10", (ticker, since)).fetchall()
    return [_row(r) for r in rows]


def unconfirmed(db, ticker: str, limit: int = 12) -> list[dict]:
    """This company's unconfirmed past events with how the stock really moved, newest first."""
    rows = db.execute("SELECT * FROM events WHERE ticker=? AND verified=0 ORDER BY event_date DESC LIMIT ?",
                      (ticker, limit)).fetchall()
    return [{"event_date": r["event_date"], "category": r["category"], "summary": r["summary"][:200],
             "moved_5d_vs_market_pct": r["abn_5d"] if r["abn_5d"] is not None else r["move_5d"],
             "sources": json.loads(r["sources"])[:2], "status": "UNCONFIRMED: single or untrusted source"}
            for r in rows]


def _row(r) -> dict:
    d = dict(r)
    d["sources"] = json.loads(d["sources"])
    return d


def history(db, ticker: str, sector: str | None, category: str) -> dict:
    """How the stock moved after past material events of this type: here, in the sector, anywhere.

    Uses the abnormal (news-only) 5-day move when the benchmark was available, else the raw move.
    """
    rows = [dict(r) for r in db.execute(
        "SELECT ticker, sector, event_date, summary, impact, abn_5d, move_5d, abn_2d, move_2d FROM events "
        "WHERE category=? AND material=1 AND verified=1 AND measured IS NOT NULL", (category,)).fetchall()]

    def pick(rs):
        moves = [(r["abn_5d"] if r["abn_5d"] is not None else r["move_5d"]) for r in rs]
        moves = [m for m in moves if m is not None]
        if not moves:
            return None
        return {"n": len(moves), "median_pct": round(statistics.median(moves), 2),
                "low_pct": round(min(moves), 2), "high_pct": round(max(moves), 2),
                "down_share": round(sum(m < 0 for m in moves) / len(moves), 2),
                "examples": [f"{r['ticker']} {r['event_date']}: {r['summary'][:110]} -> "
                             f"{(r['abn_5d'] if r['abn_5d'] is not None else r['move_5d']):+.1f}%"
                             for r in sorted(rs, key=lambda r: r["event_date"], reverse=True)[:4]]}

    here = [r for r in rows if r["ticker"] == ticker]
    peers = [r for r in rows if r["ticker"] != ticker and sector and r["sector"] == sector]
    return {"category": category, "company": pick(here), "sector": pick(peers), "nearby": pick(here + peers),
            "all": pick(rows)}


def best_estimate(h: dict) -> dict | None:
    """The history to quote: this company with 3+ cases, else company and sector together with 3+, else all."""
    if h["company"] and h["company"]["n"] >= 3:
        return {**h["company"], "basis": "this company"}
    if h["nearby"] and h["nearby"]["n"] >= 3:
        return {**h["nearby"], "basis": "this company and sector peers"}
    if h["all"]:
        return {**h["all"], "basis": "all companies"}
    return None


def set_estimate(db, event_id: int, est: dict) -> None:
    db.execute("UPDATE events SET est_move=?, est_low=?, est_high=? WHERE id=?",
               (est["expected_move_pct"], est["low_pct"], est["high_pct"], event_id))
    db.commit()


def scorecard(db, ticker: str | None = None) -> dict | None:
    """How past estimates turned out against the measured 5-day move (against the market when known):
    how often the direction was right, and how often the move landed inside the 80% range."""
    q = ("SELECT est_move, est_low, est_high, COALESCE(abn_5d, move_5d) AS real FROM events "
         "WHERE est_move IS NOT NULL AND measured IS NOT NULL")
    rows = db.execute(q + (" AND ticker=?" if ticker else ""), (ticker,) if ticker else ()).fetchall()
    if not rows:
        return None
    called = [r for r in rows if r["est_move"] != 0 and abs(r["real"]) >= 1]
    right = sum((r["est_move"] > 0) == (r["real"] > 0) for r in called)
    inside = sum(r["est_low"] <= r["real"] <= r["est_high"] for r in rows)
    return {"n": len(rows), "direction_n": len(called),
            "direction_right": round(right / len(called), 2) if called else None,
            "inside_range": round(inside / len(rows), 2)}


def today() -> str:
    return datetime.now().date().isoformat()

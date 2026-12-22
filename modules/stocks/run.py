"""assistant-stocks hourly run: prices, candlestick signals, verified news, agent review, the assistant inbox.

  python run.py            one run (what the Hermes cron job calls every hour)
  python run.py --dry      one run, print what would be sent, write nothing

Files (WSL, never committed):
  ~/.assistant/stocks/watchlist.yaml   the stocks and rules (copied from watchlist.example.yaml on install)
  ~/.assistant/stocks/state.json       what was already handled, so nothing is sent twice
  ~/.assistant/stocks/inbox.jsonl      alerts; the phone gateway reads it and the phone app shows it
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import yaml

import drivers
import learn
import live as live_feed
import tone as tone_mod
import memory
import news as news_mod
import review
import ta

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
SEARX = os.environ.get("ASSISTANT_SEARX", "http://127.0.0.1:8888")
INBOX_KEEP = 300
HANDLED_DAYS = 14
DISCLAIMER = "Technical and news reading only, not financial advice."


# ---------- prices ----------

def _complete(df, interval: str, now: datetime):
    """Drop the bar that is still forming, so patterns are read on finished candles only."""
    if df is None or df.empty:
        return df
    last = df.index[-1]
    if interval == "1h":
        if last.to_pydatetime() + timedelta(hours=1) > now:
            return df.iloc[:-1]
        return df
    local_now = now.astimezone(last.tz) if last.tz else now
    if last.date() == local_now.date() and local_now.hour < 17:  # today's daily bar is unfinished until the close
        return df.iloc[:-1]
    return df


def fetch_prices(ticker: str, now: datetime) -> dict:
    import yfinance as yf

    t = yf.Ticker(ticker)
    daily_all = t.history(period="5y", interval="1d", auto_adjust=True)
    hourly_all = t.history(period="1y", interval="1h", auto_adjust=True)
    if daily_all.empty:
        raise RuntimeError("no daily prices")
    return {"daily_all": daily_all, "daily": _complete(daily_all, "1d", now),
            "hourly": _complete(hourly_all, "1h", now) if not hourly_all.empty else hourly_all}


def analyse(prices: dict) -> dict:
    daily, hourly, live = prices["daily"], prices["hourly"], prices["daily_all"]
    tech = ta.indicators(daily)
    signals = ta.latest_signals(daily, horizon=5)
    for s in signals:
        s["timeframe"] = "daily"
    if hourly is not None and len(hourly) > 100:
        hs = ta.latest_signals(hourly, horizon=7)  # about one trading day ahead
        for s in hs:
            s["timeframe"] = "hourly"
        signals += hs
    price = float(live["Close"].iloc[-1])
    prev = float(live["Close"].iloc[-2]) if len(live) > 1 else price
    return {"tech": tech, "signals": signals, "price": round(price, 2),
            "change_pct": round((price / prev - 1) * 100, 2), "price_date": str(live.index[-1].date())}


def tech_line(a: dict) -> str:
    """The chart reading in one line, for the agent's context."""
    t = a["tech"]
    bits = [f"last {a['price']} ({a['change_pct']:+.2f}%)"]
    for k in ("sma50", "sma200", "rsi14", "macd_hist", "atr14", "support20", "resistance20"):
        if t.get(k) is not None:
            bits.append(f"{k} {t[k]}")
    for s in a["signals"]:
        record = (f"worked {s['hit_rate']:.0%} of {s['n']} times here vs {s['base_rate']:.0%} by chance"
                  if s.get("n") else "no history here")
        bits.append(f"{s['pattern']} on the {s['timeframe']} chart ({record})")
    return ", ".join(bits)


# ---------- news ----------

def fetch_news(client, stock: dict, cfg: dict, gdelt=None) -> list[news_mod.Item]:
    items = (news_mod.from_feeds(client, stock, cfg) + news_mod.from_searx(client, SEARX, stock, cfg)
             + news_mod.from_sec(client, stock, cfg))
    if gdelt is not None:
        items += news_mod.from_gdelt(client, stock, cfg, gdelt)
    return items


def sort_news(stock, cfg, state, fresh, now_ts, tone=None, log=None):
    """Split stories into candidates (verified, not handled before); park the rest as pending.

    With `tone` (FinBERT headline scores), clearly plain headlines are set aside without an agent review and the
    rest go strongest first, so the per-run cap keeps the stories most likely to move the price."""
    handled = state.setdefault("handled", {})
    pending = state.setdefault("pending", {})
    keep_s = float(cfg.get("pending_hours", 48)) * 3600
    old = [news_mod.Item.from_dict(d) for d in pending.get(stock["ticker"], [])]
    old = [i for i in old if now_ts - (i.seen_at or now_ts) < keep_s]
    by_url = {i.url: i for i in old}
    for i in fresh:
        if i.url in by_url:
            i.seen_at = by_url[i.url].seen_at  # first time seen counts for expiry
        by_url[i.url] = i
    candidates, waiting = [], []
    for group in news_mod.cluster(list(by_url.values()), stock):
        if any(i.url in handled for i in group):  # the same story again: remember its new links too
            for i in group:
                handled.setdefault(i.url, now_ts)
            continue
        (candidates if news_mod.verified(group) else waiting).append(group)
    candidates.sort(key=lambda g: max(i.published or i.seen_at for i in g), reverse=True)
    if tone is not None and candidates:
        scores = tone.score([g[0].title for g in candidates])
        if scores:
            kept = []
            for g, s in zip(candidates, scores):
                if tone_mod.plain(g[0].title, s):
                    for i in g:
                        handled[i.url] = now_ts
                    if log is not None:
                        log.append(f"{stock['ticker']}:   set aside (plain headline): {g[0].title[:90]}")
                else:
                    kept.append((tone_mod.strength(s), g))
            kept.sort(key=lambda x: x[0], reverse=True)  # stable: equal strength keeps newest first
            candidates = [g for _, g in kept]
    extra = candidates[int(cfg.get("max_items_per_stock", 3)):]
    candidates = candidates[: int(cfg.get("max_items_per_stock", 3))]
    pending[stock["ticker"]] = [i.to_dict() for g in waiting + extra for i in g]
    return candidates


# ---------- one run ----------

def remember_and_assess(db, stock, confirmed, reviewed, assessor, tech, log, extra=None) -> None:
    """Store every reviewed story (confirmed or not) in the company's memory; then give each confirmed story its
    measured history, the company's earlier stories and the outside drivers, and ask the agent for an estimate.
    The estimate's range is never narrower than the market's own expected move, and is stored to be scored."""
    tk = stock["ticker"]
    extra = extra or {}
    if db is None:
        return
    ids = {}
    for sid, group, v in reviewed:
        ids[sid] = memory.add(db, ticker=tk, sector=stock.get("sector"), event_date=v["event_date"],
                              category=v["category"], summary=v["summary"] or group[0].title, impact=v["impact"],
                              material=v["material"], origin="live", sources=[i.url for i in group])
    for c in confirmed:  # insider and analyst actions arrive already confirmed
        if c["id"] not in ids:
            ids[c["id"]] = memory.add(db, ticker=tk, sector=stock.get("sector"), event_date=c["event_date"],
                                      category=c["category"], summary=c["summary"], impact=c["impact"],
                                      material=True, origin="data", sources=[s["url"] for s in c["sources"]])
    if not confirmed:
        return
    corr = learn.corrections(db)
    lessons = learn.active_lessons(db, tk, stock.get("sector"))
    extra = {**extra, "lessons": learn.lesson_text(lessons), "record": learn.record_text(corr)}
    asks = []
    for c in confirmed:
        hist = memory.history(db, tk, stock.get("sector"), c["category"])
        earlier = {r["id"]: r for r in memory.related(db, tk, c["summary"]) + memory.recent(db, tk)
                   if r["id"] != ids.get(c["id"])}
        asks.append({"id": c["id"], "event_date": c["event_date"], "category": c["category"],
                     "summary": c["summary"], "history": hist,
                     "earlier": sorted(earlier.values(), key=lambda r: r["event_date"], reverse=True)[:8],
                     "unconfirmed": memory.unconfirmed(db, tk, limit=6)})
        c["history"] = memory.best_estimate(hist)
    estimates = {}
    if assessor is not None:
        try:
            estimates = assessor(stock, asks, tech, {**extra, "scorecard": memory.scorecard(db)})
        except Exception as e:  # the history still goes out
            log.append(f"{tk}: estimate skipped ({type(e).__name__})")
    for c in confirmed:
        raw = drivers.widen(estimates.get(c["id"]), extra.get("expected_move"))
        est = learn.apply(raw, 5, corr)  # what the scored past says about ranges, chance and lean
        c["estimate"] = est
        if est:
            memory.set_estimate(db, ids[c["id"]], est)
            if extra.get("price"):
                learn.record(db, ticker=tk, source="alert", horizon=5, start_price=extra["price"], est=est,
                             features={"category": c["category"], "summary": c["summary"][:200]},
                             lessons=[x["id"] for x in lessons], raw=raw)


def run_once(cfg: dict, state: dict, *, prices_for, news_for, reviewer, now: datetime | None = None,
             db=None, assessor=None, drivers_for=None, live_alerted: dict | None = None,
             tone=None) -> tuple[list, list]:
    """Returns (inbox entries, log lines). Everything that touches the network is injected, for tests."""
    now = now or datetime.now(timezone.utc)
    now_ts = now.timestamp()
    entries, log = [], []
    rules = (int(cfg.get("min_pattern_samples", 8)), float(cfg.get("min_pattern_edge", 0.05)),
             float(cfg.get("max_pattern_p", 0.1)))
    sent_signals = state.setdefault("signals", {})
    investor = cfg.get("alert_mode", "investor") == "investor"
    leaders = leaders_now() if investor else set()
    big = state.setdefault("big_move", {})
    seen_data = state.setdefault("data_seen", {})

    for stock in cfg["stocks"]:
        tk = stock["ticker"]
        analysis, new_signals, move = None, [], None
        try:
            analysis = analyse(prices_for(tk, now))
            for s in analysis["signals"]:
                k = f"{tk}|{s['timeframe']}|{s['pattern']}|{s['bar']}"
                if ta.useful(s, *rules) and k not in sent_signals:
                    new_signals.append(s)
                    sent_signals[k] = now_ts
            if abs(analysis["change_pct"]) >= float(cfg.get("big_move_pct", 5)) \
                    and big.get(tk) != analysis["price_date"] \
                    and (live_alerted or {}).get(tk) != analysis["price_date"]:  # the live feed already told you
                move = analysis["change_pct"]
                big[tk] = analysis["price_date"]
        except Exception as e:
            log.append(f"{tk}: prices failed ({type(e).__name__}: {e})")

        fresh = news_for(stock) if stock.get("news", True) else []  # ETFs: chart only
        candidates = sort_news(stock, cfg, state, fresh, now_ts, tone=tone, log=log)
        confirmed, reviewed = [], []
        extra = {}
        if drivers_for is not None and stock.get("news", True):
            try:
                extra = drivers_for(stock, analysis) or {}
                if analysis:
                    extra = {**extra, "price": analysis["price"]}
            except Exception as e:
                log.append(f"{tk}: drivers failed ({type(e).__name__})")
        for ev in extra.get("events", []):  # insider deals and analyst calls: official data, no review needed
            seen_data[ev["key"]] = now_ts
            confirmed.append({"id": ev["key"], "summary": ev["summary"], "impact": ev["impact"],
                              "category": "insider" if ev["key"].startswith("insider") else "analyst",
                              "event_date": ev["date"],
                              "sources": [{"name": "SEC Form 4" if ev["key"].startswith("insider") else "broker note",
                                           "url": ev["url"], "title": ev["summary"], "original": True}]})
            log.append(f"{tk}:   data: {ev['summary']}")
        if candidates:
            stories = [{"id": news_mod.key(g), "items": [i.to_dict() for i in g]} for g in candidates]
            try:
                verdicts = reviewer(stock, stories, tech_line(analysis) if analysis else "prices unavailable")
            except Exception as e:  # Busy or anything else: try again next hour
                log.append(f"{tk}: review skipped ({type(e).__name__}); {len(stories)} stories kept for next run")
                pend = state["pending"].setdefault(tk, [])
                pend.extend(i.to_dict() for g in candidates for i in g)
                verdicts = None
            if verdicts is not None:
                for story, group in zip(stories, candidates):
                    v = verdicts.get(story["id"])
                    for i in group:
                        state["handled"][i.url] = now_ts
                    if v:
                        reviewed.append((story["id"], group, v))
                    if v and v["ok"]:
                        confirmed.append({"id": story["id"], "summary": v["summary"] or group[0].title,
                                          "impact": v["impact"], "category": v.get("category", "other"),
                                          "event_date": v.get("event_date", now.date().isoformat()),
                                          "sources": [{"name": i.source, "url": i.url, "title": i.title,
                                                       "original": i.tier == "primary"} for i in group]})
                    verdict = "confirmed" if v and v["ok"] else "rejected" if v else "no verdict"
                    log.append(f"{tk}:   {verdict}: {group[0].title[:90]} "
                               f"({', '.join(sorted({i.source for i in group}))})")
                log.append(f"{tk}: {len(stories)} verified stories reviewed, {len(confirmed)} confirmed")
        remember_and_assess(db, stock, confirmed, reviewed, assessor,
                            tech_line(analysis) if analysis else "prices unavailable", log, extra)

        if not (confirmed or new_signals or move is not None):
            log.append(f"{tk}: nothing new")
            continue
        current = [s for s in (analysis["signals"] if analysis else []) if ta.useful(s, *rules)]
        impacts = []
        for c in confirmed:  # the estimate's sign, when there is one, else the review's
            est = (c.get("estimate") or {}).get("expected_move_pct")
            impacts.append((1 if est > 0 else -1 if est < 0 else 0) if est is not None else c["impact"])
        look = ta.outlook(analysis["tech"], current, impacts, live=analysis["price"]) if analysis else None
        if confirmed:
            title = confirmed[0]["summary"]
            runs = [(c.get("estimate") or {}).get("run") for c in confirmed]
            if "bear" in runs:
                title = f"Bear run risk: {title}"
            elif "bull" in runs:
                title = f"Bull run building: {title}"
        elif move is not None:
            title = f"{'Up' if move > 0 else 'Down'} {abs(move):.1f}% on the day"
        else:
            s = new_signals[0]
            title = f"{s['pattern'].capitalize()} on the {s['timeframe']} chart"
        if investor:  # a long-term investor hears only of down risks and buy openings, not moves or patterns
            title = investor_title(confirmed, impacts, tk in leaders)
            if title is None:
                log.append(f"{tk}: no alert (investor mode: neither a down risk nor a buy opening)")
                continue
        entries.append({
            "id": f"{int(now_ts)}-{uuid.uuid4().hex[:6]}",
            "time": now.isoformat(timespec="seconds"),
            "ticker": tk, "name": stock["name"], "title": title,
            "price": analysis and {"last": analysis["price"], "change_pct": analysis["change_pct"],
                                   "date": analysis["price_date"]},
            "news": confirmed,
            "signals": [{"pattern": s["pattern"], "kind": s.get("kind", "candle"), "timeframe": s["timeframe"],
                         "direction": "up" if s["direction"] > 0 else "down", "hit_rate": s["hit_rate"],
                         "base_rate": s["base_rate"], "samples": s["n"], "p": s.get("p"),
                         "horizon_bars": s["horizon_bars"]}
                        for s in new_signals],
            "outlook": look,
            "context": {"expected_move": extra.get("expected_move"), "notes": extra.get("context", [])},
            "note": DISCLAIMER,
        })
        log.append(f"{tk}: alert '{title}'")

    cutoff = now_ts - HANDLED_DAYS * 86400
    state["handled"] = {u: t for u, t in state.get("handled", {}).items() if t >= cutoff}
    state["signals"] = {k: t for k, t in sent_signals.items() if t >= cutoff}
    state["data_seen"] = {k: t for k, t in seen_data.items() if t >= cutoff}
    return entries, log


# ---------- files ----------

def load_cfg() -> dict:
    return yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))


def load_state() -> dict:
    try:
        return json.loads((HOME / "state.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def leaders_now() -> set[str]:
    """The watchlist stocks the nightly run watch rates as momentum leaders (the tested buy signal)."""
    try:
        status = json.loads((HOME / "runwatch_state.json").read_text(encoding="utf-8")).get("status", {})
    except (FileNotFoundError, ValueError):
        return set()
    return {t for t, v in status.items() if v}


def investor_title(confirmed: list[dict], impacts: list[int], leader: bool) -> str | None:
    """Investor mode: confirmed news that points down is a down risk; good news counts only when the stock is
    already a momentum leader (a buy opening). Moves and chart patterns alone send nothing."""
    if not confirmed:
        return None
    summary = confirmed[0]["summary"]
    runs = [(c.get("estimate") or {}).get("run") for c in confirmed]
    if "bear" in runs or sum(impacts) < 0:
        return f"Down risk: {summary}"
    if leader and ("bull" in runs or sum(impacts) > 0):
        return f"Buy opening: good news on a momentum leader: {summary}"
    return None


def append_inbox(entries: list[dict], path: Path | None = None) -> None:
    path = path or HOME / "inbox.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    lines += [json.dumps(e, ensure_ascii=False) for e in entries]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines[-INBOX_KEEP:]) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---------- memory: reactions and backfill ----------

def benchmark(stock: dict) -> str:
    """What the stock is measured against: its own `benchmark`, else the home market."""
    if stock.get("benchmark"):
        return stock["benchmark"]
    t = stock["ticker"]
    return "^FTSE" if t.endswith(".L") else "^FCHI" if t.endswith(".PA") else "SPY"


def daily_closes(symbol: str, cache: dict):
    if symbol not in cache:
        import yfinance as yf
        h = yf.Ticker(symbol).history(period="5y", interval="1d", auto_adjust=True)
        cache[symbol] = h["Close"] if not h.empty else None
    return cache[symbol]


def measure(db, cfg: dict, closes_for, log: list) -> None:
    """Fill in how the stock really moved after events that are now 5+ trading days old."""
    stocks = {s["ticker"]: s for s in cfg["stocks"]}
    for row in memory.unmeasured(db):
        stock = stocks.get(row["ticker"], {"ticker": row["ticker"]})
        try:
            r = memory.reaction(closes_for(row["ticker"]), closes_for(benchmark(stock)), row["event_date"])
        except Exception as e:
            log.append(f"{row['ticker']}: reaction not measured ({type(e).__name__})")
            continue
        if r:
            memory.set_reaction(db, row["id"], r)
            log.append(f"{row['ticker']}: measured {row['event_date']} {row['category']}: "
                       f"{r['move_5d']:+.1f}% in 5 days ({r['abn_5d'] if r['abn_5d'] is not None else '?'}% vs market)")


def big_moves(closes, bench, top: int, floor_pct: float = 5.0) -> list[dict]:
    """The largest 2-day moves against the benchmark over the history, at least 7 days apart."""
    import pandas as pd
    df = pd.DataFrame({"c": closes, "b": bench}).dropna() if bench is not None else pd.DataFrame({"c": closes})
    c = df["c"].to_numpy()
    b = df["b"].to_numpy() if "b" in df else None
    days = [d.date() for d in df.index]
    rows = []
    for i in range(len(c) - 2):
        move = c[i + 2] / c[i] - 1
        abn = move - (b[i + 2] / b[i] - 1) if b is not None else move
        rows.append((abs(abn), i, move, abn))
    spread = float(pd.Series([r[3] for r in rows]).std() or 0)
    floor = max(floor_pct / 100, 3 * spread)
    picked = []
    for size, i, move, abn in sorted(rows, reverse=True):
        if size < floor or len(picked) >= top:
            break
        if any(abs(i - j) < 5 for j in (p["i"] for p in picked)):
            continue
        picked.append({"i": i, "start": days[i + 1].isoformat(), "end": days[i + 2].isoformat(),
                       "move": round(move * 100, 1), "abn": round(abn * 100, 1)})
    return picked


def _safe_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return (url.startswith("https://") and "." in host and not host.replace(".", "").isdigit()
            and not host.endswith((".local", ".internal", ".ts.net", "localhost")))


def check_sources(client, urls: list[str], stock: dict, cfg: dict) -> list[news_mod.Item]:
    """Open each link the agent gave: it must exist, mention the company and come from a trusted source."""
    kept = []
    for url in urls:
        if not _safe_url(url):
            continue
        try:
            r = client.get(url, timeout=20)
        except Exception:
            continue
        if r.status_code != 200:
            continue
        text = r.text[:400_000]
        if not news_mod.mentions(text, stock):
            continue
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        title = re.sub(r"\s+", " ", title.group(1)).strip()[:200] if title else url
        tier = news_mod.classify(str(r.url), title, stock, cfg)
        if tier:
            kept.append(news_mod.Item(title, str(r.url), news_mod.registrable(news_mod.domain(str(r.url))), "",
                                      None, tier))
    return kept


class Echo(list):
    """A log that also prints each line as it is added, so a long run's progress shows in its log file."""
    def append(self, line):
        super().append(line)
        print(line, flush=True)


def search_works(client, base: str = SEARX) -> bool:
    """True when general web search (what the agent uses) still returns results."""
    try:
        r = client.get(f"{base}/search", params={"q": "stock market news", "format": "json"}, timeout=60)
        return r.status_code == 200 and len(r.json().get("results", [])) >= 5
    except Exception:
        return False


def backfill(db, cfg: dict, tickers: list[str], top: int, client, explainer, closes_for, log: list,
             search_ok=None, sleep=time.sleep) -> None:
    """Teach the memory each stock's past: its biggest moves, why they happened (with checked sources), and
    the measured reaction. Moves whose cause cannot be confirmed are skipped.

    Search engines block heavy use, so it pauses `backfill_pause_s` between moves, and before each move checks
    that web search still answers (`search_ok`). When it does not, it waits `backfill_blocked_wait_s` and checks
    again, and stops after `backfill_blocked_tries` failed checks rather than marking moves "not found"."""
    pause = float(cfg.get("backfill_pause_s", 90))
    wait, tries = float(cfg.get("backfill_blocked_wait_s", 900)), int(cfg.get("backfill_blocked_tries", 4))
    first = True
    for stock in cfg["stocks"]:
        if tickers and stock["ticker"] not in tickers:
            continue
        if not stock.get("news", True):
            continue
        tk = stock["ticker"]
        closes, bench = closes_for(tk), closes_for(benchmark(stock))
        if closes is None:
            log.append(f"{tk}: no prices")
            continue
        for mv in big_moves(closes, bench, top):
            if memory.exists(db, tk, mv["start"]):
                continue
            if not first:
                sleep(pause)
            first = False
            if search_ok is not None:
                for n in range(tries + 1):
                    if search_ok():
                        break
                    if n == tries:
                        log.append(f"{tk} {mv['start']}: web search still blocked, stopping")
                        return
                    log.append(f"web search blocked, waiting {wait:.0f} s")
                    sleep(wait)
            try:
                found = explainer(stock, mv)
            except review.TookTooLong:
                log.append(f"{tk} {mv['start']} {mv['abn']:+.1f}%: took too long, skipped")
                continue
            except Exception as e:
                log.append(f"{tk} {mv['start']}: agent unavailable ({type(e).__name__}), stopping")
                return
            if not found:
                log.append(f"{tk} {mv['start']} {mv['abn']:+.1f}%: cause not found")
                continue
            items = check_sources(client, found["sources"], stock, cfg)
            verified = bool(items)  # one opened trusted page is enough here: the price move is the second witness
            eid = memory.add(db, ticker=tk, sector=stock.get("sector"), event_date=found["event_date"],
                             category=found["category"], summary=found["summary"], impact=found["impact"],
                             material=True, origin="backfill", verified=verified,
                             sources=[i.url for i in items] if verified else list(found["sources"])[:4])
            r = memory.reaction(closes, bench, found["event_date"])
            if r:
                memory.set_reaction(db, eid, r)
            if verified:
                log.append(f"{tk} {found['event_date']} {found['category']}: {found['summary'][:80]} "
                           f"({mv['abn']:+.1f}% vs market)")
            else:  # kept apart, never counted in the history (decision 75)
                log.append(f"{tk} {mv['start']} {mv['abn']:+.1f}%: sources not confirmed, saved as unconfirmed "
                           f"({found['summary'][:70]})")


def main(argv: list[str]) -> int:
    import fcntl
    import sqlite3

    import httpx

    import review

    dry = "--dry" in argv
    HOME.mkdir(parents=True, exist_ok=True)
    # the backfill has its own lock, so hourly alerts keep running while it works
    with open(HOME / ("backfill.lock" if "--backfill" in argv else "run.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("assistant-stocks: previous run still going, skipped")
            return 0
        started = time.time()
        cfg, state = load_cfg(), load_state()
        db = memory.connect(HOME / "memory.db")
        if dry:  # work on a copy: nothing is saved
            copy = sqlite3.connect(":memory:")
            db.backup(copy)
            db.close()
            copy.row_factory = sqlite3.Row
            db = copy
        cache, log = {}, []
        closes_for = lambda symbol: daily_closes(symbol, cache)  # noqa: E731
        with httpx.Client(headers={"User-Agent": "Mozilla/5.0 (assistant-stocks)"}, follow_redirects=True) as client:
            if "--backfill" in argv:
                rest = [a for a in argv if not a.startswith("--")]
                top = int(rest.pop(0)) if rest and rest[0].isdigit() else 12
                log = Echo()
                backfill(db, cfg, rest, top, client, lambda s, mv: review.explain(client, s, mv), closes_for, log,
                         search_ok=lambda: search_works(client))
                print(f"assistant-stocks backfill: done in {time.time() - started:.0f} s")
                return 0
            gdelt = news_mod.GdeltGate(HOME / "gdelt.json")
            entries, log = run_once(
                cfg, state,
                prices_for=fetch_prices,
                news_for=lambda stock: fetch_news(client, stock, cfg, gdelt),
                tone=tone_mod.Tone() if cfg.get("headline_tone", True) else None,
                reviewer=lambda stock, stories, tech: review.review(client, stock, stories, tech),
                db=db, assessor=lambda stock, items, tech, extra: review.assess(client, stock, items, tech, extra),
                live_alerted=live_feed.read_live().get("alerted", {}),
                drivers_for=lambda stock, a: drivers.snapshot(
                    stock["ticker"], a["price"] if a else 0, closes_for(stock["ticker"]), set(state.get("data_seen", {}))))
        measure(db, cfg, closes_for, log)
        if dry:
            print(json.dumps(entries, indent=1, ensure_ascii=False))
        else:
            if entries:
                append_inbox(entries)
            save_json(HOME / "state.json", state)
        print("\n".join(log))
        print(f"assistant-stocks: {len(entries)} alert(s) in {time.time() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

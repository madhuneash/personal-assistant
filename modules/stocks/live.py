"""Live prices for the watchlist from Yahoo's free stream, kept in ~/.assistant/stocks/live.json.

Runs all the time as the systemd user service assistant-stocks-live. It does two things:

  1. keeps the latest price, day change and session (regular, before or after hours) of every watchlist stock
     in live.json, so the stock_outlook tool answers with the price of the moment and no fetch
  2. alerts at once when a stock moves `live_move_pct` (default 4%) in the regular session, instead of waiting
     for the hourly check; the hourly check then skips its own big-move alert for that stock and day

US prices are real-time or close to it; London and Paris are usually about 15 minutes late.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
LIVE_FILE = HOME / "live.json"
SESSIONS = {0: "pre-market", 1: "regular", 2: "after hours", 3: "closed"}
FRESH_S = 600        # a price older than this is not called live
FLUSH_S = 2.0
RECONNECT_S = 1800   # reconnect every half hour (and re-read the watchlist)


def read_live(path: Path = LIVE_FILE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {"prices": {}, "alerted": {}}


def fresh(entry: dict | None, now: float | None = None) -> bool:
    return bool(entry) and (now or time.time()) - entry.get("received", 0) <= FRESH_S


def on_message(live: dict, msg: dict, cfg: dict, now: float | None = None) -> dict | None:
    """Fold one stream message into `live`; return an inbox alert when a regular-session move crosses the line."""
    tk = msg.get("id")
    stocks = {s["ticker"]: s for s in cfg.get("stocks", [])}
    if tk not in stocks or msg.get("price") is None:
        return None
    now = now or time.time()
    try:
        ts = int(msg.get("time") or 0) / 1000 or now
    except (TypeError, ValueError):
        ts = now
    day = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
    session = SESSIONS.get(msg.get("market_hours"), "unknown")
    change = msg.get("change_percent")
    live["prices"][tk] = {"price": round(float(msg["price"]), 4),
                          "change_pct": None if change is None else round(float(change), 2),
                          "session": session, "time": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
                          "day": day, "received": now}
    line = float(cfg.get("live_move_pct", 4))
    if session != "regular" or change is None or abs(float(change)) < line or live["alerted"].get(tk) == day:
        return None
    live["alerted"][tk] = day
    s = stocks[tk]
    return {"id": f"{int(now)}-{uuid.uuid4().hex[:6]}", "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ticker": tk, "name": s.get("name", tk),
            "title": f"{'Up' if change > 0 else 'Down'} {abs(change):.1f}% today (live)",
            "price": {"last": round(float(msg["price"]), 2), "change_pct": round(float(change), 2), "date": day},
            "news": [], "signals": [], "outlook": None,
            "context": {"notes": ["Live price move. The hourly check looks for the news behind it; ask the assistant "
                                  f"\"where will {s.get('name', tk)} go next?\" for a forecast."]},
            "note": "Automated analysis, not financial advice."}


def merge_hourly(live: dict, state: dict) -> None:
    """Count the hourly check's big-move alerts as sent, so the same move is not reported twice."""
    for tk, day in (state.get("big_move") or {}).items():
        if isinstance(day, str) and day > live["alerted"].get(tk, ""):
            live["alerted"][tk] = day


def save(live: dict, path: Path = LIVE_FILE) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(live), encoding="utf-8")
    os.replace(tmp, path)


def run_forever() -> None:  # pragma: no cover - network loop
    import warnings

    import yaml
    import yfinance as yf

    from run import append_inbox
    warnings.filterwarnings("ignore")
    live = read_live()
    live.setdefault("prices", {})
    live.setdefault("alerted", {})
    backoff = 5
    while True:
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
        tickers = [s["ticker"] for s in cfg["stocks"]]
        try:
            merge_hourly(live, json.loads((HOME / "state.json").read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError):
            pass
        started, last_flush = time.time(), 0.0

        class Reconnect(Exception):
            pass

        def handler(msg):
            nonlocal last_flush
            alert = on_message(live, msg, cfg)
            if alert:
                append_inbox([alert])
                print(f"live alert: {alert['ticker']} {alert['title']}", flush=True)
            if time.time() - last_flush >= FLUSH_S or alert:
                save(live)
                last_flush = time.time()
            if time.time() - started > RECONNECT_S:
                raise Reconnect

        try:
            ws = yf.WebSocket(verbose=False)
            ws.subscribe(tickers)
            print(f"live: streaming {len(tickers)} tickers", flush=True)
            backoff = 5
            ws.listen(handler)
        except Reconnect:
            pass
        except Exception as e:
            print(f"live: stream dropped ({type(e).__name__}: {e}); retry in {backoff} s", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)
        finally:
            try:
                ws.close()
            except Exception:
                pass
            save(live)


if __name__ == "__main__":
    run_forever()
    sys.exit(0)

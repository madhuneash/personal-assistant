"""The wider scan's universe: S&P 500 and FTSE 100 members, from Wikipedia's lists, cached for 30 days."""
from __future__ import annotations

import io
import json
import time
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (personal stock research script)"}
SOURCES = {
    "sp500": ("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "Symbol", "Security", "GICS Sector", ""),
    "ftse100": ("https://en.wikipedia.org/wiki/FTSE_100_Index", "Ticker", "Company", "FTSE industry classification benchmark sector[25]", ".L"),
}
BENCH = {"sp500": "SPY", "ftse100": "^FTSE"}
MAX_AGE_S = 30 * 86400


def yahoo_symbol(sym: str, suffix: str) -> str:
    sym = str(sym).strip().upper().replace(".", "-")  # BRK.B -> BRK-B, BT.A -> BT-A.L
    return sym if not suffix or sym.endswith(suffix) else sym + suffix


def parse(html: str, sym_col: str, name_col: str, sector_col: str, suffix: str) -> list[dict]:
    import pandas as pd
    for t in pd.read_html(io.StringIO(html)):
        cols = [str(c) for c in t.columns]
        if sym_col in cols and name_col in cols:
            sector = next((c for c in cols if c == sector_col or "sector" in c.lower()), None)
            return [{"ticker": yahoo_symbol(r[sym_col], suffix), "name": str(r[name_col]),
                     "sector": str(r[sector]) if sector else None} for _, r in t.iterrows() if str(r[sym_col]) != "nan"]
    return []


def load(path: Path, client=None, now: float | None = None) -> dict[str, list[dict]]:
    """{"sp500": [...], "ftse100": [...]}; refreshed from Wikipedia when the cache is over 30 days old."""
    now = now or time.time()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if now - cached.get("fetched", 0) < MAX_AGE_S:
            return cached["lists"]
    except (FileNotFoundError, ValueError, KeyError):
        cached = None
    import httpx
    lists = {}
    with (client or httpx.Client(headers=UA, timeout=30, follow_redirects=True)) as c:
        for key, (url, sym, name, sector, suffix) in SOURCES.items():
            try:
                rows = parse(c.get(url).text, sym, name, sector, suffix)
            except Exception:
                rows = []
            if len(rows) < 80 and cached:  # a page layout change: keep the old list
                rows = cached["lists"].get(key, [])
            lists[key] = rows
    path.write_text(json.dumps({"fetched": now, "lists": lists}), encoding="utf-8")
    return lists

"""Hermes tool stock_outlook: the evidence pack from ~/.assistant/stocks/app/outlook.py, for the model to reason on.

The stock module has its own Python environment (yfinance, TA-Lib), so the tool runs it as a separate process.
"""
from __future__ import annotations

import json
import os
import subprocess

APP = os.path.expanduser("~/.assistant/stocks/app")
PYTHON = os.path.join(APP, ".venv", "bin", "python")

SCHEMA = {
    "name": "stock_outlook",
    "description": (
        "Measured evidence for forecasting a stock: price and recent moves, indicators, candlestick and chart "
        "patterns with their track record on this stock, what this stock did after past moves of the same size "
        "(next 1-3 days), its own returns over 2 days to 1 year (overall and in its current trend), the "
        "options-implied 5-day move, insider deals, big holders, analyst changes and targets, results date, "
        "valuation, and its event memory (recent news, how similar past events moved it, how past estimates "
        "scored), a tested buy plan (best buy price, buy zone, dip odds, where the trend fails), a fund-manager "
        "check of the company (debt, cash, cash runway, dilution, Altman Z'', Piotroski F, years of official filings, valuation against sector "
        "peers, a buy / wait / look elsewhere verdict and healthier alternatives) and a sell plan (next resistance "
        "levels, how often they were reached, stops), and weekly, monthly and yearly chart reads against the market "
        "and sector (trend, patterns completed and forming with their track records, counted odds), and the 1% signal "
        "(odds of trading 1% above the next open within a week, with tested results). Call it whenever the owner asks where a stock is heading, "
        "whether to buy or sell, what price to buy or sell at, when to sell a stock they hold (pass entry_price "
        "when they say what they paid), its next resistance "
        "or support, or what "
        "happens after a move. Then follow how_to_answer in the result. Works for any ticker; watchlist names "
        "like 'united health' are resolved. Use mode quick for any question up to 1 month ahead, buy or sell "
        "questions included: it answers fast from your own forecasts of last night plus the live price, and "
        "falls back to full by itself when there is none. Use mode full only for horizons beyond 1 month or when "
        "the owner explicitly asks for a detailed or full analysis."),
    "parameters": {
        "type": "object", "required": ["stock"],
        "properties": {
            "stock": {"type": "string", "description": "Ticker (UNH, BNP.PA, BME.L) or watchlist name."},
            "entry_price": {"type": "number", "description": "Always set this when the owner says what they paid "
                                                             "or bought at (\"I bought NVIDIA at 140\" -> 140): the sell "
                                                             "plan then shows their gain at each level and their stops."},
            "mode": {"type": "string", "enum": ["quick", "full"],
                     "description": "quick (default): up to 1 month ahead, buy/sell questions included. "
                                    "full: only beyond 1 month, or when a detailed analysis is asked for."}},
    },
}


def available() -> bool:
    return os.path.exists(PYTHON)


def handle(args: dict, run=subprocess.run, **_kw) -> str:
    stock = str(args.get("stock") or "").strip()[:40]
    if not stock:
        return json.dumps({"error": "say which stock"})
    flags = [] if str(args.get("mode") or "quick").lower() == "full" else ["--quick"]
    try:
        entry = float(args.get("entry_price") or 0)
    except (TypeError, ValueError):
        entry = 0
    if entry > 0:
        flags += ["--entry", f"{entry:g}"]
    try:
        p = run([PYTHON, "outlook.py", *flags, stock], cwd=APP, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return json.dumps({"error": "price data took too long; try again in a minute"})
    out = (p.stdout or "").strip().splitlines()
    if p.returncode != 0 or not out:
        return json.dumps({"error": "the stock module failed", "detail": (p.stderr or "")[-400:]})
    return out[-1]


def register(ctx) -> None:
    ctx.register_tool(name="stock_outlook", toolset="stocks", schema=SCHEMA, handler=handle, check_fn=available,
                      requires_env=[], is_async=False, emoji="chart",
                      description="Measured evidence for stock forecasts")

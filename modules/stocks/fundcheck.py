"""Fund-manager check for a buy question: balance sheet and survival, quality, valuation against sector peers, a
rule-based health grade, a suggested verdict (buy / wait / look elsewhere) and alternatives from the nightly scan.

Yahoo keeps about 4 years of accounts, so these scores could not be backtested like momentum: they are standard
measures (Altman Z-score, Piotroski F-score, cash runway, dilution) used as a health screen, and say so.
"""
from __future__ import annotations

import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
CACHE_HOURS = 12
FIN_INDUSTRIES = ("bank", "insurance", "credit services", "asset management", "mortgage")  # Z-score and debt ratios mean little

YAHOO_TO_GICS = {"Technology": "Information Technology", "Consumer Cyclical": "Consumer Discretionary",
                 "Consumer Defensive": "Consumer Staples", "Financial Services": "Financials",
                 "Healthcare": "Health Care", "Basic Materials": "Materials", "Communication Services":
                 "Communication Services", "Industrials": "Industrials", "Energy": "Energy", "Utilities": "Utilities",
                 "Real Estate": "Real Estate"}
ICB_TO_GICS = [("bank", "Financials"), ("insurance", "Financials"), ("investment", "Financials"),
               ("financial", "Financials"), ("closed end", "Financials"), ("real estate", "Real Estate"),
               ("mining", "Materials"), ("metal", "Materials"), ("chemical", "Materials"), ("oil", "Energy"),
               ("pharma", "Health Care"), ("health", "Health Care"), ("medical", "Health Care"),
               ("software", "Information Technology"), ("technology", "Information Technology"),
               ("telecom", "Communication Services"), ("media", "Communication Services"),
               ("food", "Consumer Staples"), ("beverage", "Consumer Staples"), ("tobacco", "Consumer Staples"),
               ("personal care", "Consumer Staples"), ("retail", "Consumer Discretionary"),
               ("travel", "Consumer Discretionary"), ("leisure", "Consumer Discretionary"),
               ("household", "Consumer Discretionary"), ("homebuild", "Consumer Discretionary"),
               ("automobile", "Consumer Discretionary"), ("utilit", "Utilities"), ("electric", "Utilities"),
               ("gas, water", "Utilities"), ("aerospace", "Industrials"), ("industrial", "Industrials"),
               ("construction", "Industrials")]


def gics_of_icb(sector: str | None) -> str | None:
    s = (sector or "").lower()
    return next((g for k, g in ICB_TO_GICS if k in s), None)


def _f(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def row(df, *names, col: int = 0) -> float | None:
    if df is None or getattr(df, "empty", True) or df.shape[1] <= col:
        return None
    for n in names:
        if n in df.index:
            return _f(df.loc[n].iloc[col])
    return None


def ttm(qdf, *names) -> float | None:
    """Sum of the last four quarters, or None without four."""
    if qdf is None or getattr(qdf, "empty", True) or qdf.shape[1] < 4:
        return None
    vals = [row(qdf, *names, col=i) for i in range(4)]
    return None if any(v is None for v in vals) else sum(vals)


def _ratio(a, b) -> float | None:
    return a / b if a is not None and b not in (None, 0) else None


def piotroski(inc, bal, cf) -> dict:
    """The 9-point Piotroski F-score from the last two annual reports; checks without data are left out."""
    def two(df, *n):
        return row(df, *n, col=0), row(df, *n, col=1)
    ni, ni0 = two(inc, "Net Income")
    ta, ta0 = two(bal, "Total Assets")
    ocf, _ = two(cf, "Operating Cash Flow")
    ltd, ltd0 = two(bal, "Long Term Debt", "Long Term Debt And Capital Lease Obligation")
    ca, ca0 = two(bal, "Current Assets")
    cl, cl0 = two(bal, "Current Liabilities")
    sh, sh0 = two(bal, "Ordinary Shares Number", "Share Issued")
    gp, gp0 = two(inc, "Gross Profit")
    rev, rev0 = two(inc, "Total Revenue", "Operating Revenue")
    roa, roa0 = _ratio(ni, ta), _ratio(ni0, ta0)
    tests = {
        "profitable": None if roa is None else roa > 0,
        "cash_from_operations_positive": None if ocf is None else ocf > 0,
        "return_on_assets_up": None if roa is None or roa0 is None else roa > roa0,
        "cash_flow_above_profit": None if ocf is None or ni is None else ocf > ni,
        "less_long_term_debt": (None if _ratio(ltd, ta) is None or _ratio(ltd0, ta0) is None
                                else _ratio(ltd, ta) <= _ratio(ltd0, ta0)),
        "current_ratio_up": (None if _ratio(ca, cl) is None or _ratio(ca0, cl0) is None
                             else _ratio(ca, cl) > _ratio(ca0, cl0)),
        "no_new_shares": None if sh is None or sh0 is None else sh <= sh0 * 1.005,
        "gross_margin_up": (None if _ratio(gp, rev) is None or _ratio(gp0, rev0) is None
                            else _ratio(gp, rev) > _ratio(gp0, rev0)),
        "asset_turnover_up": (None if _ratio(rev, ta) is None or _ratio(rev0, ta0) is None
                              else _ratio(rev, ta) > _ratio(rev0, ta0)),
    }
    done = {k: v for k, v in tests.items() if v is not None}
    return {"score": sum(done.values()), "out_of": len(done), "failed": [k for k, v in done.items() if not v]}


def altman_z(bal, inc) -> float | None:
    """Altman Z'' (for non-manufacturers; needs no share price): under 1.1 distress, above 2.6 safe."""
    ta = row(bal, "Total Assets")
    tl = row(bal, "Total Liabilities Net Minority Interest")
    wc = row(bal, "Working Capital")
    re = row(bal, "Retained Earnings")
    eq = row(bal, "Stockholders Equity", "Common Stock Equity")
    ebit = row(inc, "EBIT", "Operating Income")
    if None in (ta, tl, wc, re, ebit, eq) or not ta or not tl:
        return None
    return round(6.56 * wc / ta + 3.26 * re / ta + 6.72 * ebit / ta + 1.05 * eq / tl, 2)


def metrics(t) -> dict:
    """Balance sheet, survival, quality and valuation figures from Yahoo's statements for one yfinance Ticker."""
    info = t.info or {}
    bal, qbal = t.balance_sheet, t.quarterly_balance_sheet
    inc, qinc = t.income_stmt, t.quarterly_income_stmt
    cf, qcf = t.cashflow, t.quarterly_cashflow
    industry = (info.get("industry") or "").lower()
    financial = any(k in industry for k in FIN_INDUSTRIES)
    cash = row(qbal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    debt = row(qbal, "Total Debt")
    equity = row(qbal, "Stockholders Equity", "Common Stock Equity")
    ebit, interest = ttm(qinc, "EBIT", "Operating Income"), ttm(qinc, "Interest Expense")
    ebitda = ttm(qinc, "EBITDA", "Normalized EBITDA")
    fcf, ocf, ni = ttm(qcf, "Free Cash Flow"), ttm(qcf, "Operating Cash Flow"), ttm(qinc, "Net Income")
    sh_now = row(qbal, "Ordinary Shares Number", "Share Issued", col=0)
    sh_then = row(qbal, "Ordinary Shares Number", "Share Issued", col=4) or row(bal, "Ordinary Shares Number", col=1)
    rev, rev0 = row(inc, "Total Revenue", "Operating Revenue"), row(inc, "Total Revenue", "Operating Revenue", col=1)
    net_debt = None if debt is None or cash is None else debt - cash
    m = {
        "name": info.get("shortName") or info.get("longName"), "sector": info.get("sector"),
        "industry": info.get("industry"), "currency": info.get("currency"), "financial_company": financial,
        "market_cap": _f(info.get("marketCap")),
        "cash": cash, "total_debt": debt, "net_debt": net_debt, "net_cash": None if net_debt is None else net_debt < 0,
        "debt_to_equity": None if financial else _ratio(debt, equity),
        "net_debt_to_ebitda": None if financial or not ebitda or ebitda <= 0 or net_debt is None
        else round(net_debt / ebitda, 2),
        "interest_cover": None if financial or not interest or interest <= 0 or ebit is None else round(ebit / interest, 1),
        "free_cash_flow_ttm": fcf, "operating_cash_flow_ttm": ocf, "net_income_ttm": ni,
        "cash_runway_months": round(cash / (-fcf / 12), 1) if fcf is not None and fcf < 0 and cash else None,
        "cash_conversion": round(ocf / ni, 2) if ocf is not None and ni and ni > 0 else None,
        "share_count_change_1y_pct": round((sh_now / sh_then - 1) * 100, 1) if sh_now and sh_then else None,
        "revenue_growth_last_year_pct": round((rev / rev0 - 1) * 100, 1) if rev and rev0 else None,
        "profit_margin_pct": round(_f(info.get("profitMargins")) * 100, 1) if _f(info.get("profitMargins")) is not None else None,
        "return_on_equity_pct": round(_f(info.get("returnOnEquity")) * 100, 1) if _f(info.get("returnOnEquity")) is not None else None,
        "altman_z2": None if financial else altman_z(bal, inc),
        "piotroski": piotroski(inc, bal, cf),
        "valuation": {"trailing_pe": _f(info.get("trailingPE")), "forward_pe": _f(info.get("forwardPE")),
                      "price_to_sales": _f(info.get("priceToSalesTrailing12Months")),
                      "ev_to_ebitda": _f(info.get("enterpriseToEbitda")), "price_to_book": _f(info.get("priceToBook")),
                      "dividend_yield_pct": _f(info.get("dividendYield")), "payout_ratio": _f(info.get("payoutRatio"))},
    }
    for k in ("cash", "total_debt", "net_debt", "free_cash_flow_ttm", "operating_cash_flow_ttm", "net_income_ttm", "market_cap"):
        if m[k] is not None:
            m[k] = round(m[k] / 1e6, 1)  # millions
    if m["debt_to_equity"] is not None:
        m["debt_to_equity"] = round(m["debt_to_equity"], 2)
    return m


def grade(m: dict) -> dict:
    """Red and amber flags from standard thresholds, and a health grade: strong, fair, weak or distressed."""
    red, amber, green = [], [], []
    z, p = m.get("altman_z2"), m.get("piotroski") or {}
    if z is not None:
        (red if z < 1.1 else amber if z <= 2.6 else green).append(
            f"Altman Z'' {z} ({'distress zone, under 1.1' if z < 1.1 else 'grey zone, 1.1 to 2.6' if z <= 2.6 else 'safe zone, above 2.6'})")
    run = m.get("cash_runway_months")
    if run is not None:
        (red if run < 12 else amber if run < 24 else green).append(
            f"burning cash: about {run:.0f} months of cash left at the last year's rate")
    ic = m.get("interest_cover")
    if ic is not None:
        if ic < 0:
            red.append(f"operating loss: no profit to pay the interest (cover {ic}x)")
        elif ic < 1.5:
            red.append(f"interest cover {ic}x: profits barely pay the interest")
        elif ic < 4:
            amber.append(f"interest cover {ic}x")
        else:
            green.append(f"interest cover {ic}x")
    nde = m.get("net_debt_to_ebitda")
    if nde is not None:
        if nde > 4:
            red.append(f"net debt {nde}x yearly EBITDA")
        elif nde > 2.5:
            amber.append(f"net debt {nde}x yearly EBITDA")
    if m.get("net_cash"):
        green.append("more cash than debt")
    dil = m.get("share_count_change_1y_pct")
    if dil is not None:
        if dil > 10:
            red.append(f"share count up {dil}% in a year: heavy dilution")
        elif dil > 3:
            amber.append(f"share count up {dil}% in a year")
        elif dil < -1:
            green.append(f"buying back shares ({dil}% in a year)")
    fcf, ni = m.get("free_cash_flow_ttm"), m.get("net_income_ttm")
    if fcf is not None and ni is not None:
        if fcf < 0 and ni < 0:
            red.append("losing money and burning cash")
        elif fcf > 0 and ni > 0:
            green.append("profitable with positive free cash flow")
    cc = m.get("cash_conversion")
    if cc is not None and cc < 0.8:
        amber.append(f"profits not fully backed by cash (cash conversion {cc})")
    g = m.get("revenue_growth_last_year_pct")
    if g is not None and g < 0:
        amber.append(f"revenue fell {g}% last year")
    if p.get("out_of", 0) >= 6:
        s, n = p["score"], p["out_of"]
        if s >= 7:
            green.append(f"Piotroski F-score {s}/{n}")
        elif s <= 3:
            amber.append(f"Piotroski F-score {s}/{n}")
    if len(red) >= 2:
        level = "distressed"
    elif red or len(amber) >= 3:
        level = "weak"
    elif not amber and (p.get("score") or 0) >= 7:
        level = "strong"
    else:
        level = "fair"
    return {"health": level, "red_flags": red, "amber_flags": amber, "strengths": green}


def verdict(health: str, leader, downtrend: bool, extended: bool, vs_peers: dict) -> dict:
    """The screen's suggestion before the agent's own judgement: buy, wait or look elsewhere, with why."""
    pricey = (vs_peers.get("ev_to_ebitda_vs_median") or 1) > 1.8 and (vs_peers.get("forward_pe_vs_median") or 1) > 1.8
    if health in ("weak", "distressed"):
        return {"suggestion": "look elsewhere", "why": f"company health is {health}"}
    if downtrend or leader is False:
        return {"suggestion": "wait", "why": "healthy enough, but not in a tested uptrend (not a momentum leader)"}
    if leader is True and (extended or pricey):
        return {"suggestion": "wait", "why": "a leader, but " + ("stretched above its 50-day average" if extended
                                                                   else "valued far above its sector peers")}
    if leader is True:
        return {"suggestion": "buy", "why": f"health {health} and a momentum leader, the tested buy signal"}
    return {"suggestion": "wait", "why": "trend not measured by the nightly scan yet"}


def _peer_row(tk: str) -> dict | None:
    import yfinance as yf
    try:
        i = yf.Ticker(tk).info or {}
    except Exception:
        return None
    return {"ticker": tk, "name": i.get("shortName"), "forward_pe": _f(i.get("forwardPE")),
            "ev_to_ebitda": _f(i.get("enterpriseToEbitda")), "price_to_sales": _f(i.get("priceToSalesTrailing12Months")),
            "debt_to_equity": (_f(i.get("debtToEquity")) or 0) / 100 if _f(i.get("debtToEquity")) is not None else None,
            "free_cash_flow": _f(i.get("freeCashflow")), "profit_margin": _f(i.get("profitMargins")),
            "revenue_growth": _f(i.get("revenueGrowth"))}


def peers_for(tk: str, yahoo_sector: str | None, universe: dict, state: dict, n: int = 8) -> tuple[list[str], list[str]]:
    """Same-sector stocks from the S&P 500 and FTSE 100 (leaders first) and the leaders among them."""
    gics = YAHOO_TO_GICS.get(yahoo_sector or "")
    same = []
    for lst, conv in (("sp500", lambda s: s), ("ftse100", gics_of_icb)):
        for x in universe.get("lists", {}).get(lst, []):
            if x["ticker"] != tk and gics and conv(x.get("sector")) == gics:
                same.append(x["ticker"])
    status, rank = state.get("status", {}), state.get("rank", {})
    leaders = sorted([t for t in same if status.get(t)], key=lambda t: -(rank.get(t) or 0))
    rest = [t for t in same if t not in leaders]
    return (leaders + rest)[:n], leaders


def _median(xs):
    xs = sorted(x for x in xs if x is not None and x > 0)
    return xs[len(xs) // 2] if xs else None


def compare(m: dict, peers: list[dict]) -> dict:
    v = m["valuation"]
    out = {"peers": [p["ticker"] for p in peers],
           "peer_basis": f"same sector as Yahoo files it ({m.get('sector')}); check the peers fit the business"}
    for k in ("forward_pe", "ev_to_ebitda", "price_to_sales"):
        med = _median([p.get(k) for p in peers])
        out[f"{k}_sector_median"] = round(med, 2) if med else None
        out[f"{k}_vs_median"] = round(v[k] / med, 2) if med and v.get(k) and v[k] > 0 else None
    med = _median([p.get("debt_to_equity") for p in peers])
    out["debt_to_equity_sector_median"] = round(med, 2) if med else None
    return out


def healthy(p: dict) -> bool:
    return ((p.get("free_cash_flow") or 0) > 0 and (p.get("profit_margin") or 0) > 0
            and (p.get("debt_to_equity") is None or p["debt_to_equity"] < 2.0))


def check(tk: str, leader=None, downtrend: bool = False, extended: bool = False, home: Path | None = None,
          ticker_factory=None, peer_fetch=None, cfg: dict | None = None, stock: dict | None = None,
          official_fn=None) -> dict:
    """The whole fund-manager check for one stock, cached for 12 hours."""
    home = home or HOME
    cache = home / "fundcheck" / f"{tk.replace('/', '_')}.json"
    base = None
    if cache.exists() and time.time() - cache.stat().st_mtime < CACHE_HOURS * 3600:
        try:
            base = json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            base = None
    if base is None:
        if ticker_factory is None:
            import yfinance as yf
            ticker_factory = yf.Ticker
        try:
            m = metrics(ticker_factory(tk))
        except Exception:  # Yahoo has no fundamentals for some European listings
            m = {"name": (stock or {}).get("name"), "sector": None, "piotroski": {"score": 0, "out_of": 0, "failed": []},
                 "valuation": {}, "yahoo": "no company figures from Yahoo"}
        if official_fn is None:
            import filings
            official_fn = filings.history
        official = official_fn(tk, cfg, stock)
        latest = (official or {}).get("latest") if isinstance(official, dict) else None
        sector = f"{(stock or {}).get('sector') or ''} {m.get('industry') or ''}".lower()
        if any(k in sector for k in FIN_INDUSTRIES) or (
                latest and latest.get("current_assets") is None and latest.get("revenue") is None):
            m["financial_company"] = True  # a bank's cash flow and Z-score do not measure its health
            m["note"] = "bank or insurer: debt, cash flow, runway and Z-score are left out; judge it on profits"
        else:
            fill_from_official(m, official)
        universe = _load(home / "universe.json", {})
        state = _load(home / "runwatch_state.json", {})
        names, leaders = peers_for(tk, m.get("sector"), universe, state)
        fetch = peer_fetch or _peer_row
        with ThreadPoolExecutor(max_workers=6) as ex:
            rows = [r for r in ex.map(fetch, names) if r]
        alts = [dict(r, momentum_leader=True) for r in rows if r["ticker"] in leaders and healthy(r)][:3]
        base = {"figures": m, "official_accounts": official or "none found", "screen": grade(m), "vs_sector_peers": compare(m, rows),
                "alternatives_same_sector": alts or ("none yet: the nightly scan has not run" if not state.get("status")
                                                     else "no healthy momentum leaders in this sector right now")}
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(base, default=str), encoding="utf-8")
    base["suggested_verdict"] = verdict(base["screen"]["health"], leader, downtrend, extended, base["vs_sector_peers"])
    base["tested"] = tested(base["screen"]["health"], base["figures"], home)
    base["gross_profitability"] = profitability(base.get("official_accounts"), home)
    base["how_measured"] = ("standard health screens (Altman Z'', Piotroski F, cash runway, dilution, interest cover) "
                            "from Yahoo's figures, filled from the official filings (SEC, or ESEF annual reports) "
                            "where Yahoo has none; `tested` is how each screen did on S&P 500 companies since 2010")
    return base


def profitability(official, home: Path, cross: list[float] | None = None) -> dict | str:
    """Gross profit / assets, where it ranks among S&P 500 companies, and what the research backtest found: the
    one quality signal that beat the market in both halves of 2010-2025."""
    y = (official or {}).get("latest") if isinstance(official, dict) else None
    if not y or not y.get("gross_profit") or not y.get("assets"):
        return "not available (the company does not report gross profit)"
    import bisect
    ratio = y["gross_profit"] / y["assets"]
    if cross is None:
        import filings
        cross = filings.gp_cross_section(home)
    pct = round(bisect.bisect_left(cross, ratio) / len(cross), 2) if cross else None
    r = (_load(home / "research_stats.json", {}) or {}).get("results", {})
    top, anyone = (r.get("gross profitability alone") or {}).get("all", {}), (r.get("any stock") or {}).get("all", {})
    return {"gross_profit_to_assets": round(ratio, 3), "percentile_among_sp500": pct,
            "top_30pct": None if pct is None else pct >= 0.7,
            "tested": (f"S&P 500 stocks in the top 30% by this measure beat the market by {top['excess_12m_mean_pct']:+.1f}% "
                       f"over 12 months on average against {anyone['excess_12m_mean_pct']:+.1f}% for any stock "
                       f"(2010-2025, better in both halves, weaker since 2018); combining it with momentum did not "
                       f"improve on momentum alone") if top and anyone else "not backtested yet (run: research.py)"}


def fill_from_official(m: dict, official: dict | None) -> None:
    """Fill what Yahoo lacks from the latest official year: scores, dilution, growth, cash flow, cash and debt."""
    y = (official or {}).get("latest") if isinstance(official, dict) else None
    if not y:
        return
    if m.get("altman_z2") is None and not m.get("financial_company") and y.get("altman_z2") is not None:
        m["altman_z2"] = y["altman_z2"]
    if (m.get("piotroski") or {}).get("out_of", 0) < 6 and (y.get("piotroski") or {}).get("out_of", 0) >= 6:
        m["piotroski"] = y["piotroski"]
    pairs = (("share_count_change_1y_pct", "share_change_pct"), ("revenue_growth_last_year_pct", "revenue_growth_pct"))
    for mine, theirs in pairs:
        if m.get(mine) is None and y.get(theirs) is not None:
            m[mine] = y[theirs]
    for mine, theirs in (("free_cash_flow_ttm", "free_cash_flow"), ("net_income_ttm", "net_income"), ("cash", "cash")):
        if m.get(mine) is None and y.get(theirs) is not None:
            m[mine] = round(y[theirs] / 1e6, 1)
    if m.get("cash_runway_months") is None and (m.get("free_cash_flow_ttm") or 0) < 0 and m.get("cash"):
        m["cash_runway_months"] = round(m["cash"] / (-m["free_cash_flow_ttm"] / 12), 1)


def tested(health: str, m: dict, home: Path) -> dict | str:
    """How this stock's grade, Z'' zone and F band did in the S&P 500 backtest (health_stats.json)."""
    s = _load(home / "health_stats.json", None)
    if not s:
        return "not backtested yet (run: filings.py backtest)"
    z = m.get("altman_z2")
    zone = None if z is None else "distress (under 1.1)" if z < 1.1 else "grey (1.1-2.6)" if z <= 2.6 else "safe (above 2.6)"
    f = m.get("piotroski") or {}
    band = None if f.get("out_of", 0) < 6 else "0-3" if f["score"] <= 3 else "4-6" if f["score"] <= 6 else "7-9"
    g, a = s.get("health", {}).get(health) or {}, s.get("all") or {}
    reading = None
    if g.get("n") and a.get("n"):
        reading = (f"companies graded {health} fell 40% or more within a year {g['fell_40pct_or_more_share']:.1%} of the "
                   f"time against {a['fell_40pct_or_more_share']:.1%} for all, and beat the market "
                   f"{g['beat_market_share']:.0%} of the time against {a['beat_market_share']:.0%}")
    return {"what_it_shows": reading,
            "lesson": "in this test the health screens did not predict returns (weak and distressed companies even "
                      "did a little better on average, helped by survivorship: only companies still in the S&P 500 "
                      "today were tested, so the ones that went bust are missing); what they did show is crash risk, "
                      "about 2 to 4 times as many falls of 40% or more. Use the grade as a risk filter, not a forecast",
            "all_company_years": a, "this_health_grade": g or None,
            "this_altman_z2_zone": s.get("altman_z2", {}).get(zone) if zone else None,
            "this_piotroski_band": s.get("piotroski", {}).get(band) if band else None,
            "period": s.get("years"), "how": s.get("how")}


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default

"""Official company accounts: SEC company facts for US filers (about 15 years, 10-K/20-F) and the European and UK
annual reports in filings.xbrl.org (ESEF, from 2021), with the company's LEI found in the free GLEIF register.

Both give the same yearly figures, from which come the Altman Z''-score (the version for non-manufacturers, which
needs no share price), the Piotroski F-score, free cash flow and share dilution, year by year. `backtest` runs these
health screens over the S&P 500 since 2010 on SEC data as it was known about 100 days after each year end.

    .venv/bin/python filings.py MCD          # the official yearly figures for one stock
    .venv/bin/python filings.py backtest     # test the health screens; writes health_stats.json
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
CACHE = HOME / "filings"
SEC_PAUSE = 0.15  # the SEC asks for at most 10 requests a second
ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A", "10-KT"}

US_GAAP = {
    "assets": ["Assets"], "liabilities": ["Liabilities"], "liab_and_equity": ["LiabilitiesAndStockholdersEquity"],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"], "equity": ["StockholdersEquity"],
    "retained_earnings": ["RetainedEarningsAccumulatedDeficit"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt"],
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "gross_profit": ["GrossProfit"], "net_income": ["NetIncomeLoss"], "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities"], "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "shares": ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"],
}
IFRS = {
    "assets": ["Assets"], "liabilities": ["Liabilities"], "liab_and_equity": ["EquityAndLiabilities"],
    "current_assets": ["CurrentAssets"],
    "current_liabilities": ["CurrentLiabilities"], "equity": ["EquityAttributableToOwnersOfParent", "Equity"],
    "retained_earnings": ["RetainedEarnings"], "cash": ["CashAndCashEquivalents"],
    "long_term_debt": ["NoncurrentPortionOfNoncurrentBorrowings", "LongtermBorrowings", "NoncurrentBorrowings"],
    "revenue": ["Revenue", "RevenueFromContractsWithCustomers"], "gross_profit": ["GrossProfit"],
    "net_income": ["ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
    "operating_income": ["ProfitLossFromOperatingActivities"],
    "interest_expense": ["FinanceCosts", "InterestExpense"],
    "ocf": ["CashFlowsFromUsedInOperatingActivities"],
    "capex": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "PurchaseOfPropertyPlantAndEquipment"],
    "shares": ["WeightedAverageNumberOfSharesOutstandingBasicAndDiluted", "WeightedAverageShares",
               "AdjustedWeightedAverageShares", "NumberOfSharesOutstanding"],
}
INSTANT = {"assets", "liabilities", "liab_and_equity", "current_assets", "current_liabilities", "equity", "retained_earnings", "cash",
           "long_term_debt"}


def user_agent(cfg: dict | None) -> str | None:
    contact = (cfg or {}).get("sec_contact")
    return f"personal-stock-research {contact}" if contact else None


def _get(client, url: str, ua: str | None = None, timeout: float = 60):
    r = client.get(url, headers={"User-Agent": ua or "personal-stock-research"}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _cached(path: Path, max_age_s: float, fetch):
    if path.exists() and time.time() - path.stat().st_mtime < max_age_s:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


# ---------- SEC ----------

def sec_cik(ticker: str, client, ua: str, home: Path | None = None) -> int | None:
    m = _cached((home or HOME) / "filings" / "sec_tickers.json", 30 * 86400,
                lambda: {v["ticker"]: v["cik_str"] for v in _get(client, "https://www.sec.gov/files/company_tickers.json", ua).values()})
    return m.get(ticker.upper())


def sec_years(facts: dict) -> list[dict]:
    """Yearly figures from SEC company facts: the latest value for each fiscal year end, with when it was first
    filed. US GAAP filers and IFRS (20-F) filers both work."""
    tax = facts.get("facts", {})
    concepts, names = (tax.get("us-gaap"), US_GAAP) if "us-gaap" in tax else (tax.get("ifrs-full"), IFRS)
    years: dict[str, dict] = {}
    for key, options in names.items():
        for con in options:
            units = (concepts or {}).get(con, {}).get("units", {})
            unit = "shares" if key == "shares" else next((u for u in units if u not in ("shares", "pure")), None)
            rows = units.get(unit, []) if unit else []
            got = False
            for e in rows:
                if e.get("form") not in ANNUAL_FORMS or e.get("fp") not in ("FY", None):
                    continue
                if key not in INSTANT and not (e.get("start") and 330 <= _days(e["start"], e["end"]) <= 380):
                    continue
                y = years.setdefault(e["end"], {"end": e["end"], "filed": e["filed"]})
                y["filed"] = min(y["filed"], e["filed"])
                prev, val = y.get(f"_{key}_filed"), float(e["val"])
                # the latest filing wins; within one filing the larger figure (some tag a count in millions)
                if key not in y or prev is None or e["filed"] > prev or (e["filed"] == prev and abs(val) > abs(y[key])):
                    y[key], y[f"_{key}_filed"] = val, e["filed"]
                got = True
            if got:
                break
    out = []
    for y in years.values():
        y = derive({k: v for k, v in y.items() if not k.startswith("_")})
        if y.get("assets"):
            out.append(y)
    return sorted(out, key=lambda y: y["end"], reverse=True)


def derive(y: dict) -> dict:
    """Total liabilities from liabilities-plus-equity when a company does not report the total (McDonald's)."""
    le = y.pop("liab_and_equity", None)
    if y.get("liabilities") is None and le is not None and y.get("equity") is not None:
        y["liabilities"] = le - y["equity"]
    return y


def sec_history(ticker: str, client, ua: str, home: Path | None = None) -> dict | None:
    cik = sec_cik(ticker, client, ua, home)
    if cik is None:
        return None
    facts = _cached((home or HOME) / "filings" / f"sec_{cik}.json", 86400,
                    lambda: _get(client, f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", ua, 90))
    return {"source": "SEC filings (company facts)", "years": sec_years(facts)}


# ---------- ESEF (filings.xbrl.org) ----------

def lei_for(name: str, client, home: Path | None = None) -> str | None:
    """The company's LEI from the GLEIF register, by its legal name."""
    if not name:
        return None
    key = "".join(ch for ch in name.lower() if ch.isalnum())[:60]

    def fetch():
        d = client.get("https://api.gleif.org/api/v1/fuzzycompletions",
                       params={"field": "entity.legalName", "q": name}, timeout=30).json()
        hits = [(x["attributes"]["value"], ((x.get("relationships") or {}).get("lei-records", {}).get("data") or {}).get("id"))
                for x in d.get("data", [])]
        hits = [(n, i) for n, i in hits if i]
        want = "".join(ch for ch in name.lower() if ch.isalnum())

        def norm(n):
            return "".join(ch for ch in n.lower() if ch.isalnum())
        exact = [h for h in hits if norm(h[0]) in (want, want + "sa", want + "plc", want + "inc", want + "ag", want + "se")]
        pick = (exact or hits or [(None, None)])[0]
        return {"lei": pick[1], "name": pick[0]}
    return _cached((home or HOME) / "filings" / f"lei_{key}.json", 90 * 86400, fetch).get("lei")


def esef_facts(report: dict, period_end: str) -> dict:
    """Figures for one year from an ESEF xBRL-JSON report: facts with no extra dimensions whose period ends on the
    report's year end (xBRL writes an end as midnight of the next day)."""
    end = (date.fromisoformat(period_end) + timedelta(days=1)).isoformat()
    by_concept: dict[str, float] = {}
    for f in report.get("facts", {}).values():
        dims = f.get("dimensions", {})
        if set(dims) - {"concept", "entity", "period", "unit", "language"}:
            continue
        per, con = dims.get("period", ""), dims.get("concept", "")
        if not con.startswith("ifrs-full:") or f.get("value") in (None, ""):
            continue
        if "/" in per:
            s, e = per.split("/")
            if e[:10] != end or not 330 <= _days(s, e) <= 380:
                continue
        elif per[:10] != end:
            continue
        try:
            by_concept.setdefault(con.split(":", 1)[1], float(f["value"]))
        except ValueError:
            continue
    y = {}
    for key, options in IFRS.items():
        v = next((by_concept[c] for c in options if c in by_concept), None)
        if v is not None:
            y[key] = v
    return y


def esef_history(lei: str, client, home: Path | None = None, years: int = 5) -> dict | None:
    base = "https://filings.xbrl.org"
    lst = _cached((home or HOME) / "filings" / f"esef_{lei}.json", 7 * 86400, lambda: _get(
        client, f"{base}/api/filings?filter%5Bentity.identifier%5D={lei}&sort=-period_end&page%5Bsize%5D=20"))
    seen, out = set(), []
    for f in lst.get("data", []):
        a = f["attributes"]
        pe = a.get("period_end")
        if not pe or pe in seen or not a.get("json_url") or (a.get("error_count") or 0) > 50:
            continue
        seen.add(pe)
        try:
            rep = _cached((home or HOME) / "filings" / f"esef_{lei}_{pe}.json", 365 * 86400,
                          lambda u=a["json_url"]: _get(client, base + u, timeout=120))
        except Exception:
            continue  # one report that will not download does not stop the others
        y = derive(esef_facts(rep, pe))
        if y.get("assets"):
            out.append({"end": pe, "filed": (a.get("date_added") or "")[:10], **y})
        if len(out) >= years:
            break
    return {"source": "annual reports in filings.xbrl.org (ESEF)", "years": out} if out else None


# ---------- ratios ----------

def _r(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def z_double(y: dict) -> float | None:
    """Altman Z'' (non-manufacturers and non-US): under 1.1 distress, 1.1 to 2.6 grey, above 2.6 safe."""
    ta, tl = y.get("assets"), y.get("liabilities")
    ca, cl, re, eq, ebit = (y.get(k) for k in ("current_assets", "current_liabilities", "retained_earnings", "equity",
                                               "operating_income"))
    if not ta or not tl or None in (ca, cl, re, eq, ebit):
        return None
    return round(6.56 * (ca - cl) / ta + 3.26 * re / ta + 6.72 * ebit / ta + 1.05 * eq / tl, 2)


def f_score(y: dict, p: dict | None) -> dict:
    if not p:
        return {"score": None, "out_of": 0, "failed": []}
    roa, roa0 = _r(y.get("net_income"), y.get("assets")), _r(p.get("net_income"), p.get("assets"))
    gm, gm0 = _r(y.get("gross_profit"), y.get("revenue")), _r(p.get("gross_profit"), p.get("revenue"))
    at, at0 = _r(y.get("revenue"), y.get("assets")), _r(p.get("revenue"), p.get("assets"))
    lev, lev0 = _r(y.get("long_term_debt") or 0, y.get("assets")), _r(p.get("long_term_debt") or 0, p.get("assets"))
    cr, cr0 = _r(y.get("current_assets"), y.get("current_liabilities")), _r(p.get("current_assets"), p.get("current_liabilities"))
    ocf, ni = y.get("ocf"), y.get("net_income")
    sh, sh0 = y.get("shares"), p.get("shares")
    tests = {
        "profitable": None if roa is None else roa > 0,
        "cash_from_operations_positive": None if ocf is None else ocf > 0,
        "return_on_assets_up": None if roa is None or roa0 is None else roa > roa0,
        "cash_flow_above_profit": None if ocf is None or ni is None else ocf > ni,
        "less_long_term_debt": None if lev is None or lev0 is None else lev <= lev0,
        "current_ratio_up": None if cr is None or cr0 is None else cr > cr0,
        "no_new_shares": None if not sh or not sh0 else sh <= sh0 * 1.005,
        "gross_margin_up": None if gm is None or gm0 is None else gm > gm0,
        "asset_turnover_up": None if at is None or at0 is None else at > at0,
    }
    done = {k: v for k, v in tests.items() if v is not None}
    return {"score": sum(done.values()), "out_of": len(done), "failed": [k for k, v in done.items() if not v]}


def _share_change(y: dict, p: dict | None) -> float | None:
    if not p or not y.get("shares") or not p.get("shares"):
        return None
    r = y["shares"] / p["shares"]
    return round((r - 1) * 100, 1) if 0.2 < r < 5 else None  # beyond that it is a unit slip, not dilution


def with_ratios(years: list[dict]) -> list[dict]:
    """Each year with free cash flow, Z'', F-score and share change against the year before (years newest first)."""
    out = []
    for i, y in enumerate(years):
        p = years[i + 1] if i + 1 < len(years) and 300 <= _days(years[i + 1]["end"], y["end"]) <= 430 else None
        fcf = y["ocf"] - abs(y.get("capex") or 0) if y.get("ocf") is not None else None
        out.append({**y, "free_cash_flow": fcf, "altman_z2": z_double(y), "piotroski": f_score(y, p),
                    "share_change_pct": _share_change(y, p),
                    "revenue_growth_pct": round((y["revenue"] / p["revenue"] - 1) * 100, 1)
                    if p and y.get("revenue") and p.get("revenue") else None})
    return out


def gp_cross_section(home: Path | None = None) -> list[float]:
    """Gross profit / assets for S&P 500 members in the latest year of cached SEC frames, sorted."""
    home = home or HOME
    frames = home / "filings" / "frames"
    tick = home / "filings" / "sec_tickers.json"
    uni = home / "universe.json"
    if not frames.exists() or not tick.exists() or not uni.exists():
        return []
    m = json.loads(tick.read_text(encoding="utf-8"))
    sp = {m[x["ticker"]] for x in json.loads(uni.read_text(encoding="utf-8"))["lists"]["sp500"] if x["ticker"] in m}
    for yr in range(date.today().year, 2008, -1):
        g, a = frames / f"GrossProfit_CY{yr}.json", frames / f"Assets_CY{yr}Q4I.json"
        if g.exists() and a.exists():
            gp = {r["cik"]: float(r["val"]) for r in json.loads(g.read_text()).get("data", []) if r["cik"] in sp}
            ta = {r["cik"]: float(r["val"]) for r in json.loads(a.read_text()).get("data", []) if r["cik"] in sp}
            vals = sorted(gp[c] / ta[c] for c in gp if ta.get(c))
            if len(vals) > 50:
                return vals
    return []


def history(ticker: str, cfg: dict | None, stock: dict | None = None, client=None, home: Path | None = None) -> dict | None:
    """Official yearly accounts with ratios: SEC for US filers, else ESEF by LEI (from the watchlist or GLEIF)."""
    import httpx
    own = client is None
    client = client or httpx.Client(follow_redirects=True)
    try:
        h = None
        ua = user_agent(cfg)
        if ua and not ticker.endswith((".L", ".PA")):
            h = sec_history(ticker, client, ua, home)
        if not h or not h["years"]:
            lei = (stock or {}).get("lei") or lei_for((stock or {}).get("legal_name") or (stock or {}).get("name") or "",
                                                      client, home)
            h = esef_history(lei, client, home) if lei else None
        if not h or not h["years"]:
            return None
        rows = with_ratios(h["years"])[:8]
        keep = ("end", "filed", "revenue", "net_income", "free_cash_flow", "cash", "long_term_debt", "equity",
                "shares", "altman_z2", "piotroski", "share_change_pct", "revenue_growth_pct")
        return {"source": h["source"], "years": [{k: r.get(k) for k in keep} for r in rows],
                "latest": rows[0], "note": "figures in the company's reporting currency; Altman Z'' under 1.1 is "
                                           "the distress zone, above 2.6 safe"}
    except Exception as e:
        return {"error": f"official accounts unavailable ({type(e).__name__})"}
    finally:
        if own:
            client.close()


# ---------- backtest ----------

FRAME_CONCEPTS = {  # key: (concept, unit, instant)
    "assets": ("Assets", "USD", True), "liabilities": ("Liabilities", "USD", True),
    "current_assets": ("AssetsCurrent", "USD", True), "current_liabilities": ("LiabilitiesCurrent", "USD", True),
    "equity": ("StockholdersEquity", "USD", True), "retained_earnings": ("RetainedEarningsAccumulatedDeficit", "USD", True),
    "cash": ("CashAndCashEquivalentsAtCarryingValue", "USD", True), "long_term_debt": ("LongTermDebtNoncurrent", "USD", True),
    "revenue": ("Revenues", "USD", False), "revenue2": ("RevenueFromContractWithCustomerExcludingAssessedTax", "USD", False),
    "gross_profit": ("GrossProfit", "USD", False), "net_income": ("NetIncomeLoss", "USD", False),
    "operating_income": ("OperatingIncomeLoss", "USD", False), "interest_expense": ("InterestExpense", "USD", False),
    "ocf": ("NetCashProvidedByUsedInOperatingActivities", "USD", False),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "USD", False),
    "shares": ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", False),
}
KNOWN_AFTER_DAYS = 100  # a year's 10-K is filed within about 60-90 days of the year end


def frames_panel(client, ua: str, years: range, home: Path | None = None) -> dict[int, dict[int, dict]]:
    """{calendar year: {cik: figures}} from the SEC frames API (one concept, all companies, per request)."""
    out: dict[int, dict[int, dict]] = {}
    for yr in years:
        for key, (con, unit, inst) in FRAME_CONCEPTS.items():
            per = f"CY{yr}Q4I" if inst else f"CY{yr}"
            path = (home or HOME) / "filings" / "frames" / f"{con}_{per}.json"

            def fetch(con=con, unit=unit, per=per):
                time.sleep(SEC_PAUSE)
                try:
                    return _get(client, f"https://data.sec.gov/api/xbrl/frames/us-gaap/{con}/{unit}/{per}.json", ua, 90)
                except Exception:
                    return {"data": []}
            for row in _cached(path, 365 * 86400, fetch).get("data", []):
                out.setdefault(yr, {}).setdefault(row["cik"], {})[key] = float(row["val"])
    for yr in out.values():
        for f in yr.values():
            if "revenue" not in f and "revenue2" in f:
                f["revenue"] = f.pop("revenue2")
    return out


def screens(f: dict, p: dict | None) -> dict:
    """The fund check's grade from official yearly figures (the same thresholds as fundcheck.grade)."""
    import fundcheck
    fcf = f["ocf"] - abs(f.get("capex") or 0) if f.get("ocf") is not None else None
    ebit, ie = f.get("operating_income"), f.get("interest_expense")
    m = {"altman_z2": z_double(f), "piotroski": f_score(f, p),
         "share_count_change_1y_pct": _share_change(f, p),
         "free_cash_flow_ttm": fcf, "net_income_ttm": f.get("net_income"),
         "interest_cover": round(ebit / ie, 1) if ebit is not None and ie and ie > 0 else None,
         "cash_conversion": round(f["ocf"] / f["net_income"], 2) if f.get("ocf") is not None and (f.get("net_income") or 0) > 0 else None,
         "revenue_growth_last_year_pct": round((f["revenue"] / p["revenue"] - 1) * 100, 1)
         if p and f.get("revenue") and p.get("revenue") else None,
         "cash_runway_months": round(f["cash"] / (-fcf / 12), 1) if fcf is not None and fcf < 0 and f.get("cash") else None}
    return {**m, "health": fundcheck.grade(m)["health"]}


def _bucket_stats(rows: list[dict]) -> dict:
    import numpy as np
    ex = np.array([r["ex12"] for r in rows])
    ab = np.array([r["ret12"] for r in rows])
    if not len(ex):
        return {"n": 0}
    return {"n": int(len(ex)), "excess_12m_mean_pct": round(float(ex.mean() * 100), 1),
            "excess_12m_median_pct": round(float(np.median(ex) * 100), 1),
            "beat_market_share": round(float((ex > 0).mean()), 3),
            "fell_40pct_or_more_share": round(float((ab <= -0.4).mean()), 3)}


def backtest(cfg: dict, start: int = 2010, end: int | None = None, home: Path | None = None) -> dict:
    import httpx
    import pandas as pd

    import runwatch
    import universe
    home = home or HOME
    end = end or date.today().year - 2  # the last year with a full 12 months of prices after it is known
    ua = user_agent(cfg)
    if not ua:
        raise SystemExit("set sec_contact in watchlist.yaml first")
    with httpx.Client(follow_redirects=True) as client:
        uni = universe.load(home / "universe.json", client)
        sp = [x["ticker"] for x in uni["sp500"]]
        ciks = {t: sec_cik(t, client, ua, home) for t in sp}
        panel = frames_panel(client, ua, range(start - 1, end + 1), home)
    import pickle
    pp = home / "filings" / "backtest_prices.pkl"  # a rerun the same day does not download again
    if pp.exists() and time.time() - pp.stat().st_mtime < 86400:
        prices = pickle.loads(pp.read_bytes())
    else:
        prices = runwatch.download([t for t in sp if ciks.get(t)] + ["SPY"], period="max")
        pp.write_bytes(pickle.dumps(prices))
    spy = prices["SPY"]["Close"]
    rows = []
    for t in sp:
        cik = ciks.get(t)
        if not cik or t not in prices:
            continue
        c = prices[t]["Close"]
        for yr in range(start, end + 1):
            f, p = panel.get(yr, {}).get(cik), panel.get(yr - 1, {}).get(cik)
            if not f or not f.get("assets"):
                continue
            known = pd.Timestamp(yr, 12, 31) + pd.Timedelta(days=KNOWN_AFTER_DAYS)
            later = known + pd.Timedelta(days=365)
            try:
                c0, c1 = c[c.index.tz_localize(None) >= known].iloc[0], c[c.index.tz_localize(None) >= later].iloc[0]
                s0, s1 = spy[spy.index.tz_localize(None) >= known].iloc[0], spy[spy.index.tz_localize(None) >= later].iloc[0]
            except IndexError:
                continue
            s = screens(f, p)
            rows.append({**s, "ret12": c1 / c0 - 1, "ex12": (c1 / c0) - (s1 / s0)})

    def z_zone(z):
        return None if z is None else "distress (under 1.1)" if z < 1.1 else "grey (1.1-2.6)" if z <= 2.6 else "safe (above 2.6)"

    def f_band(p):
        s = p.get("score")
        if s is None or p.get("out_of", 0) < 6:
            return None
        return "0-3" if s <= 3 else "4-6" if s <= 6 else "7-9"

    def dil(x):
        return None if x is None else "over 10%" if x > 10 else "3-10%" if x > 3 else "buyback (under -1%)" if x < -1 else "about flat"
    groups = {"all": [rows], "health": {}, "altman_z2": {}, "piotroski": {}, "share_change": {},
              "losing_and_burning_cash": {}}
    for r in rows:
        for name, key in (("health", r["health"]), ("altman_z2", z_zone(r["altman_z2"])),
                          ("piotroski", f_band(r["piotroski"])), ("share_change", dil(r["share_count_change_1y_pct"])),
                          ("losing_and_burning_cash", None if r["free_cash_flow_ttm"] is None or r["net_income_ttm"] is None
                           else str(r["free_cash_flow_ttm"] < 0 and r["net_income_ttm"] < 0))):
            if key is not None:
                groups[name].setdefault(key, []).append(r)
    return {"made": date.today().isoformat(), "years": f"{start}-{end}", "company_years": len(rows),
            "all": _bucket_stats(rows),
            **{name: {k: _bucket_stats(v) for k, v in g.items()} for name, g in groups.items() if name != "all"},
            "how": f"current S&P 500 members (so survivorship flatters everyone a little), SEC frames figures for each "
                   f"calendar year, known {KNOWN_AFTER_DAYS} days after the year end, then 12 months of returns "
                   f"against SPY"}


def main(argv: list[str]) -> int:
    import yaml
    try:
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        cfg = {}
    if argv and argv[0] == "backtest":
        t0 = time.time()
        stats = backtest(cfg)
        (HOME / "health_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
        print(json.dumps(stats, indent=1))
        print(f"done in {time.time() - t0:.0f} s")
        return 0
    if not argv:
        print("usage: filings.py TICKER | backtest")
        return 2
    import outlook
    stock = outlook.resolve(argv[0], cfg)
    print(json.dumps(history(stock["ticker"], cfg, stock), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

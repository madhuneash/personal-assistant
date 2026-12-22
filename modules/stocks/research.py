"""Backtests of candidate signals against the run watch's momentum-leader rule, on current S&P 500 members.

Every month end from 2010, each rule picks stocks; what counts is how much those picks beat SPY over the next 12
months (and 6), averaged month by month so busy months do not dominate. A rule is kept only if it beats the current
rule on both the mean and the median, in both halves of the period (2010-2017 and 2018 on).

    .venv/bin/python research.py            # writes research_stats.json

Candidates: momentum net of the market (residual momentum), nearness to the 52-week high, sector momentum, market
breadth instead of the S&P 500's own trend, gross profitability (SEC figures), and clusters of insider buying (SEC
Form 4 data sets).
"""
from __future__ import annotations

import io
import json
import os
import pickle
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
START, SPLIT = "2010-01-01", "2018-01-01"


# ---------- data ----------

def load_prices(home: Path) -> tuple[pd.DataFrame, pd.Series]:
    p = pickle.loads((home / "filings" / "backtest_prices.pkl").read_bytes())
    close = pd.DataFrame({t: d["Close"] for t, d in p.items() if t != "SPY"})
    close.index = pd.to_datetime(close.index).tz_localize(None)
    close = close[close.index >= "2006-01-01"]
    spy = p["SPY"]["Close"]
    spy.index = pd.to_datetime(spy.index).tz_localize(None)
    return close, spy.reindex(close.index).ffill()


def gross_profitability(home: Path, ciks: dict[str, int], months: pd.DatetimeIndex) -> pd.DataFrame:
    """Gross profit / assets from SEC frames, each year known 100 days after it ends."""
    import filings
    cache = home / "filings" / "frames"
    rows = {}
    for yr in range(2007, date.today().year):
        gp, ta = {}, {}
        for con, out in (("GrossProfit", gp), ("Assets", ta)):
            per = f"CY{yr}" if con == "GrossProfit" else f"CY{yr}Q4I"
            f = cache / f"{con}_{per}.json"
            if f.exists():
                for r in json.loads(f.read_text()).get("data", []):
                    out[r["cik"]] = float(r["val"])
        known = pd.Timestamp(yr, 12, 31) + pd.Timedelta(days=filings.KNOWN_AFTER_DAYS)
        rows[known] = {t: gp[c] / ta[c] for t, c in ciks.items() if c in gp and ta.get(c)}
    df = pd.DataFrame(rows).T.sort_index()
    return df.reindex(df.index.union(months)).ffill().reindex(months)


def insider_buys(home: Path, ua: str, quarters: list[str], client) -> pd.DataFrame:
    """Open-market purchases (Form 4, code P) from the SEC's quarterly data sets: issuer CIK, buyer, dates, value."""
    out_dir = home / "filings" / "insiders"
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = []
    for q in quarters:
        f = out_dir / f"{q}.csv"
        if not f.exists():
            time.sleep(1.0)
            r = client.get(f"https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{q}_form345.zip",
                           headers={"User-Agent": ua}, timeout=300)
            if r.status_code != 200:
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))

            def tsv(name, cols):
                with z.open(next(n for n in z.namelist() if n.upper().endswith(name))) as fh:
                    return pd.read_csv(fh, sep="\t", usecols=cols, dtype=str, on_bad_lines="skip")
            sub = tsv("SUBMISSION.TSV", ["ACCESSION_NUMBER", "FILING_DATE", "ISSUERCIK", "DOCUMENT_TYPE"])
            tr = tsv("NONDERIV_TRANS.TSV", ["ACCESSION_NUMBER", "TRANS_CODE", "TRANS_DATE", "TRANS_SHARES",
                                            "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD"])
            own = tsv("REPORTINGOWNER.TSV", ["ACCESSION_NUMBER", "RPTOWNERCIK"])
            tr = tr[(tr["TRANS_CODE"] == "P") & (tr["TRANS_ACQUIRED_DISP_CD"] == "A")]
            tr = tr.assign(value=pd.to_numeric(tr["TRANS_SHARES"], errors="coerce")
                           * pd.to_numeric(tr["TRANS_PRICEPERSHARE"], errors="coerce"))
            m = tr.merge(sub[sub["DOCUMENT_TYPE"].isin(["4", "4/A"])], on="ACCESSION_NUMBER").merge(
                own.drop_duplicates("ACCESSION_NUMBER"), on="ACCESSION_NUMBER")
            m = m.groupby(["ACCESSION_NUMBER", "ISSUERCIK", "RPTOWNERCIK", "FILING_DATE"], as_index=False)["value"].sum()
            m.to_csv(f, index=False)
        parts.append(pd.read_csv(f, dtype={"ISSUERCIK": str, "RPTOWNERCIK": str}))
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if len(df):
        df["filed"] = pd.to_datetime(df["FILING_DATE"], format="mixed", errors="coerce")
        df["cik"] = pd.to_numeric(df["ISSUERCIK"], errors="coerce")
    return df.dropna(subset=["filed", "cik"])


def clusters(buys: pd.DataFrame, ciks: dict[str, int], window_days: int = 30, min_buyers: int = 3,
             min_value: float = 25_000) -> list[tuple[str, pd.Timestamp]]:
    """(ticker, date) when at least `min_buyers` different insiders bought at least `min_value` each within the
    window; one cluster per ticker per 90 days."""
    by_cik = {c: t for t, c in ciks.items()}
    b = buys[(buys["value"] >= min_value) & buys["cik"].isin(by_cik)].sort_values("filed")
    out = []
    for cik, g in b.groupby("cik"):
        last = None
        dates, owners = g["filed"].to_numpy(), g["RPTOWNERCIK"].to_numpy()
        for i in range(len(g)):
            lo = dates[i] - np.timedelta64(window_days, "D")
            j = np.searchsorted(dates, lo)
            if len(set(owners[j:i + 1])) >= min_buyers and (last is None or dates[i] - last > np.timedelta64(90, "D")):
                out.append((by_cik[cik], pd.Timestamp(dates[i])))
                last = dates[i]
    return out


# ---------- signals at month ends ----------

def month_ends(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(idx, index=idx)
    return pd.DatetimeIndex(s.groupby([idx.year, idx.month]).last().to_numpy())


def residual_momentum(monthly: pd.DataFrame, mkt: pd.Series, window: int = 36) -> pd.DataFrame:
    """Momentum net of the market: 12-1 month residual returns (after the market's share, by 36-month beta),
    scaled by their volatility."""
    r, m = monthly.pct_change(), mkt.pct_change()
    rm = r.mul(m, axis=0).rolling(window).mean() - r.rolling(window).mean().mul(m.rolling(window).mean(), axis=0)
    beta = rm.div(m.rolling(window).var(ddof=0), axis=0)
    res = r - beta.mul(m, axis=0)
    return res.shift(1).rolling(11).sum() / res.rolling(window).std()


def build(close: pd.DataFrame, spy: pd.Series, sectors: dict[str, str]) -> dict[str, pd.DataFrame]:
    me = month_ends(close.index)
    monthly, mkt = close.reindex(me), spy.reindex(me)
    sma200 = close.rolling(200, min_periods=150).mean().reindex(me)
    hi252 = close.rolling(252, min_periods=200).max().reindex(me)
    mom = close.shift(21) / close.shift(252) - 1
    mom_m = mom.reindex(me)
    rank = mom_m.rank(axis=1, pct=True)
    above = (close > close.rolling(200, min_periods=150).mean()).reindex(me)
    breadth = above.where(close.reindex(me).notna()).mean(axis=1)
    spy_up = (spy > spy.rolling(200).mean()).reindex(me)
    sec = pd.Series(sectors)
    sec_mom = mom_m.T.groupby(sec.reindex(mom_m.columns)).mean().T  # month x sector
    sec_rank = sec_mom.rank(axis=1, pct=True)
    stock_sec_rank = pd.DataFrame({t: sec_rank[sectors[t]] if sectors.get(t) in sec_rank else np.nan
                                   for t in monthly.columns})
    fwd12 = monthly.shift(-12) / monthly - 1
    fwd6 = monthly.shift(-6) / monthly - 1
    ex12 = fwd12.sub(mkt.shift(-12) / mkt - 1, axis=0)
    ex6 = fwd6.sub(mkt.shift(-6) / mkt - 1, axis=0)
    return {"me": me, "monthly": monthly, "rank": rank, "trend": monthly > sma200, "near_high": monthly / hi252,
            "resid": residual_momentum(monthly, mkt).rank(axis=1, pct=True), "spy_up": spy_up, "breadth": breadth,
            "sector_rank": stock_sec_rank, "fwd12": fwd12, "ex12": ex12, "ex6": ex6}


def evaluate(pick: pd.DataFrame, x: dict, label: str) -> dict:
    """Month-averaged results of a stock-month selection, overall and in each half."""
    def stats(mask):
        ex, ex6, f12 = x["ex12"].where(mask), x["ex6"].where(mask), x["fwd12"].where(mask)
        per_month = ex.mean(axis=1).dropna()
        flat = ex.stack().dropna()
        if not len(flat):
            return {"stock_months": 0}
        return {"stock_months": int(len(flat)), "months": int(len(per_month)),
                "excess_12m_mean_pct": round(float(per_month.mean() * 100), 2),
                "excess_12m_median_pct": round(float(flat.median() * 100), 2),
                "excess_6m_mean_pct": round(float(ex6.mean(axis=1).dropna().mean() * 100), 2),
                "beat_market_share": round(float((flat > 0).mean()), 3),
                "fell_40pct_share": round(float((f12.stack().dropna() <= -0.4).mean()), 3)}
    valid = pick & x["ex12"].notna()
    idx = valid.index
    early = pd.DataFrame(np.repeat(np.asarray(idx < SPLIT)[:, None], valid.shape[1], axis=1), index=idx,
                         columns=valid.columns)
    first, second = valid & early, valid & ~early
    return {"rule": label, "all": stats(valid), "2010_2017": stats(first), "2018_on": stats(second)}


def beats(c: dict, base: dict) -> bool:
    ok = True
    for half in ("2010_2017", "2018_on"):
        a, b = c[half], base[half]
        if not a.get("stock_months") or a["stock_months"] < 200:
            return False
        ok &= a["excess_12m_mean_pct"] > b["excess_12m_mean_pct"] and a["excess_12m_median_pct"] > b["excess_12m_median_pct"]
    return bool(ok)


def run(home: Path | None = None, cfg: dict | None = None) -> dict:
    import httpx

    import filings
    import universe
    home = home or HOME
    t0 = time.time()
    close, spy = load_prices(home)
    close = close[close.index >= "2008-01-01"]
    spy = spy.reindex(close.index)
    lists = universe.load(home / "universe.json")
    sectors = {x["ticker"]: x["sector"] for x in lists["sp500"]}
    x = build(close, spy, sectors)
    me = x["me"]
    keep = me >= START
    for k in ("rank", "trend", "near_high", "resid", "sector_rank", "ex12", "ex6", "fwd12", "monthly"):
        x[k] = x[k].loc[keep]
    x["spy_up"], x["breadth"] = x["spy_up"].loc[keep], x["breadth"].loc[keep]
    cols = x["rank"].columns

    def row(s):  # a per-month flag broadcast over stocks
        return pd.DataFrame(np.repeat(s.to_numpy()[:, None], len(cols), axis=1), index=s.index, columns=cols).astype(bool)
    market = row(x["spy_up"].fillna(False))
    breadth_up = row(x["breadth"] > 0.5)
    base = (x["rank"] >= 0.7) & x["trend"] & market
    ua = filings.user_agent(cfg or {})
    with httpx.Client(follow_redirects=True) as client:
        ciks = {t: filings.sec_cik(t, client, ua, home) for t in cols} if ua else {}
        ciks = {t: c for t, c in ciks.items() if c}
        gpa = gross_profitability(home, ciks, x["rank"].index).reindex(columns=cols)
        quarters = [f"{y}q{q}" for y in range(2009, date.today().year + 1) for q in range(1, 5)]
        quarters = [q for q in quarters if pd.Period(q.upper(), "Q") < pd.Period(date.today(), "Q")]
        buys = insider_buys(home, ua, quarters, client) if ua else pd.DataFrame()
    gp_top = gpa.rank(axis=1, pct=True) >= 0.7
    results = {"current rule": evaluate(base, x, "top 30% momentum, above 200-day, S&P 500 above its 200-day"),
               "any stock": evaluate(x["ex12"].notna(), x, "every stock-month")}
    cands = {
        "residual momentum": ((x["resid"] >= 0.7) & x["trend"] & market,
                              "top 30% by momentum net of the market, above 200-day, market up"),
        "near 52-week high": (base & (x["near_high"] >= 0.9), "current rule and within 10% of the 52-week high"),
        "strong sector": (base & (x["sector_rank"] >= 0.5), "current rule and its sector in the stronger half"),
        "breadth filter": ((x["rank"] >= 0.7) & x["trend"] & breadth_up,
                           "current rule, but the market filter is over half of stocks above their 200-day"),
        "gross profitability": (base & gp_top, "current rule and gross profit / assets in the top 30%"),
        "gross profitability alone": (gp_top & x["ex12"].notna(), "gross profit / assets in the top 30%, any trend"),
    }
    for name, (mask, label) in cands.items():
        results[name] = evaluate(mask, x, label)
        results[name]["kept"] = beats(results[name], results["current rule"]) if "alone" not in name else (
            beats(results[name], results["any stock"]))
    # insider clusters: an event study, against every stock-month
    if len(buys):
        ev = clusters(buys, ciks)
        mask = pd.DataFrame(False, index=x["rank"].index, columns=cols)
        for t, d in ev:
            i = mask.index.searchsorted(d)  # the first month end on or after the cluster is known
            if i < len(mask.index) and t in mask.columns:
                mask.iloc[i, mask.columns.get_loc(t)] = True
        results["insider buying cluster"] = evaluate(mask, x, "3 or more insiders each bought $25k+ within 30 days")
        results["insider buying cluster"]["kept"] = beats(results["insider buying cluster"], results["any stock"])
        results["insider buying cluster"]["events"] = len(ev)
    kept = [k for k, v in results.items() if v.get("kept")]
    combo_mask = None
    for k in kept:
        if k in cands and "alone" not in k:
            m = cands[k][0]
            combo_mask = m if combo_mask is None else combo_mask & m
    if combo_mask is not None and len([k for k in kept if k in cands and "alone" not in k]) > 1:
        results["kept together"] = evaluate(combo_mask, x, " + ".join(k for k in kept if k in cands and "alone" not in k))
    return {"made": date.today().isoformat(), "kept": kept, "results": results,
            "how": "current S&P 500 members since 2010 (survivorship flatters every rule equally); picks at each "
                   "month end, 12-month return against SPY averaged per month; kept only if better on both mean "
                   "and median in 2010-2017 and in 2018 on",
            "seconds": round(time.time() - t0)}


def main(argv: list[str]) -> int:
    import yaml
    try:
        cfg = yaml.safe_load((HOME / "watchlist.yaml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        cfg = {}
    out = run(cfg=cfg)
    (HOME / "research_stats.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

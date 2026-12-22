import json

import pandas as pd

import fundcheck


def frame(rows: dict, n: int) -> pd.DataFrame:
    cols = pd.date_range("2026-09-30", periods=n, freq="-3MS")
    return pd.DataFrame({k: (v if isinstance(v, list) else [v] * n) for k, v in rows.items()}, index=cols).T


class FakeTicker:
    """A cash-burning, diluting company: what a distressed one looks like in Yahoo's statements."""
    def __init__(self, burning: bool = True):
        s = -1 if burning else 1
        self.info = {"shortName": "Burner", "sector": "Technology", "industry": "Software", "currency": "USD",
                     "marketCap": 2e9, "profitMargins": -0.5 if burning else 0.2, "forwardPE": 40, "enterpriseToEbitda": 30}
        q = 7
        self.quarterly_balance_sheet = frame({
            "Cash Cash Equivalents And Short Term Investments": 300e6, "Total Debt": 900e6 if burning else 100e6,
            "Stockholders Equity": 400e6, "Ordinary Shares Number": [130e6, 125e6, 115e6, 110e6, 100e6, 98e6, 97e6]
            if burning else [100e6, 100e6, 100e6, 101e6, 102e6, 102e6, 102e6]}, q)
        self.quarterly_income_stmt = frame({"EBIT": s * 50e6, "Interest Expense": 20e6, "EBITDA": s * 30e6,
                                            "Net Income": s * 60e6}, q)
        self.quarterly_cashflow = frame({"Free Cash Flow": s * 100e6, "Operating Cash Flow": s * 80e6}, q)
        a = 4
        self.balance_sheet = frame({"Total Assets": [2e9, 1.8e9, 1.6e9, 1.5e9],
                                    "Total Liabilities Net Minority Interest": 1.5e9 if burning else 0.5e9,
                                    "Working Capital": s * 1e8, "Retained Earnings": s * 5e8,
                                    "Long Term Debt": [9e8, 7e8, 6e8, 6e8] if burning else [1e8, 2e8, 2e8, 2e8],
                                    "Current Assets": 6e8, "Current Liabilities": [5e8, 4e8, 4e8, 4e8],
                                    "Ordinary Shares Number": [130e6, 110e6, 100e6, 95e6] if burning else [100e6, 102e6, 104e6, 105e6]}, a)
        self.income_stmt = frame({"Net Income": [s * 2.4e8, -1e8, 1e7, 2e7] if burning else [3e8, 2e8, 1e8, 1e8],
                                  "Total Revenue": [8e8, 9e8, 9e8, 8e8] if burning else [1.2e9, 1e9, 9e8, 8e8],
                                  "Gross Profit": [2e8, 3e8, 3e8, 3e8] if burning else [7e8, 5.5e8, 5e8, 4e8],
                                  "EBIT": s * 2e8}, a)
        self.cashflow = frame({"Operating Cash Flow": s * 3e8}, a)


def test_a_cash_burning_diluting_company_is_distressed_and_points_elsewhere():
    m = fundcheck.metrics(FakeTicker())
    assert m["cash_runway_months"] == 9.0 and m["share_count_change_1y_pct"] == 30.0
    g = fundcheck.grade(m)
    assert g["health"] == "distressed"
    assert any("dilution" in f for f in g["red_flags"]) and any("months of cash" in f for f in g["red_flags"])
    assert fundcheck.verdict(g["health"], True, False, False, {})["suggestion"] == "look elsewhere"


def test_a_healthy_company_scores_well_and_a_leader_is_a_buy():
    m = fundcheck.metrics(FakeTicker(burning=False))
    assert m["net_cash"] is True and m["cash_runway_months"] is None
    assert m["piotroski"]["score"] >= 7
    g = fundcheck.grade(m)
    assert g["health"] in ("strong", "fair") and not g["red_flags"]
    assert fundcheck.verdict(g["health"], True, False, False, {})["suggestion"] == "buy"
    assert fundcheck.verdict(g["health"], None, True, False, {})["suggestion"] == "wait"
    pricey = {"ev_to_ebitda_vs_median": 2.5, "forward_pe_vs_median": 2.2}
    assert fundcheck.verdict(g["health"], True, False, False, pricey)["suggestion"] == "wait"


def test_check_finds_healthy_leaders_in_the_same_sector_and_caches(tmp_path):
    (tmp_path / "universe.json").write_text(json.dumps({"lists": {
        "sp500": [{"ticker": "AAA", "sector": "Information Technology"}, {"ticker": "BBB", "sector": "Information Technology"},
                  {"ticker": "CCC", "sector": "Energy"}],
        "ftse100": [{"ticker": "DDD.L", "sector": "Software and Computer Services"}]}}))
    (tmp_path / "runwatch_state.json").write_text(json.dumps(
        {"status": {"AAA": True, "BBB": False, "CCC": True, "DDD.L": True}, "rank": {"AAA": 0.8, "DDD.L": 0.95}}))
    good = {"free_cash_flow": 1e9, "profit_margin": 0.2, "debt_to_equity": 0.5, "forward_pe": 20,
            "ev_to_ebitda": 15, "price_to_sales": 5}
    seen = []

    def fetch(t):
        seen.append(t)
        return dict(good, ticker=t, name=t)
    out = fundcheck.check("XYZ", leader=False, home=tmp_path, ticker_factory=lambda t: FakeTicker(), peer_fetch=fetch,
                          official_fn=lambda *a: None)
    assert [a["ticker"] for a in out["alternatives_same_sector"]] == ["DDD.L", "AAA"]
    assert "CCC" not in seen and out["vs_sector_peers"]["forward_pe_vs_median"] == 2.0
    assert out["suggested_verdict"]["suggestion"] == "look elsewhere"
    again = fundcheck.check("XYZ", leader=True, home=tmp_path, ticker_factory=lambda t: 1 / 0, peer_fetch=fetch)
    assert again["screen"] == out["screen"]  # served from the cache


def test_a_bank_is_not_judged_on_cash_flow_or_z_score(tmp_path):
    bank = {"source": "annual reports", "years": [], "latest": {"net_income": 1.2e10, "free_cash_flow": -9e10,
                                                                "cash": 1e11, "altman_z2": 0.1, "assets": 2.7e12}}
    out = fundcheck.check("BNP.PA", home=tmp_path, ticker_factory=lambda t: 1 / 0, peer_fetch=lambda t: None,
                          stock={"name": "BNP Paribas", "sector": "banks"}, official_fn=lambda *a: bank)
    f = out["figures"]
    assert f["financial_company"] and f.get("cash_runway_months") is None and f.get("altman_z2") is None
    assert not out["screen"]["red_flags"] and out["official_accounts"] is bank or out["official_accounts"] == bank


def test_official_filings_fill_what_yahoo_lacks(tmp_path):
    off = {"latest": {"altman_z2": 0.5, "free_cash_flow": -6e8, "net_income": -7e8, "cash": 3e8, "share_change_pct": 40.0,
                      "piotroski": {"score": 2, "out_of": 8, "failed": []}, "current_assets": 1, "revenue": 1}}
    out = fundcheck.check("XX", home=tmp_path, ticker_factory=lambda t: 1 / 0, peer_fetch=lambda t: None,
                          stock={"name": "X"}, official_fn=lambda *a: off)
    f = out["figures"]
    assert f["altman_z2"] == 0.5 and f["cash_runway_months"] == 6.0 and f["share_count_change_1y_pct"] == 40.0
    assert out["screen"]["health"] == "distressed" and out["tested"].startswith("not backtested")


def test_tested_reads_the_crash_risk_for_this_grade(tmp_path):
    (tmp_path / "health_stats.json").write_text(json.dumps({
        "years": "2010-2024", "all": {"n": 100, "fell_40pct_or_more_share": 0.02, "beat_market_share": 0.5},
        "health": {"distressed": {"n": 10, "fell_40pct_or_more_share": 0.043, "beat_market_share": 0.56}}}))
    t = fundcheck.tested("distressed", {"altman_z2": 0.5}, tmp_path)
    assert "4.3%" in t["what_it_shows"] and "2.0%" in t["what_it_shows"] and "risk filter" in t["lesson"]


def test_profitability_ranks_against_the_sp500_and_reads_the_research(tmp_path):
    (tmp_path / "research_stats.json").write_text(json.dumps({"results": {
        "gross profitability alone": {"all": {"excess_12m_mean_pct": 6.2}}, "any stock": {"all": {"excess_12m_mean_pct": 4.5}}}}))
    p = fundcheck.profitability({"latest": {"gross_profit": 40, "assets": 100}}, tmp_path, cross=[0.1, 0.2, 0.3, 0.5])
    assert p["gross_profit_to_assets"] == 0.4 and p["percentile_among_sp500"] == 0.75 and p["top_30pct"]
    assert "+6.2%" in p["tested"] and "+4.5%" in p["tested"]
    assert fundcheck.profitability({"latest": {"assets": 100}}, tmp_path).startswith("not available")

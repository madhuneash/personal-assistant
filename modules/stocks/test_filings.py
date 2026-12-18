import json

import filings


def sec_facts():
    def fy(end, val, filed, start=None, form="10-K"):
        e = {"end": end, "val": val, "filed": filed, "form": form, "fp": "FY"}
        if start:
            e["start"] = start
        return e
    usd = lambda rows: {"units": {"USD": rows}}  # noqa: E731
    return {"facts": {"us-gaap": {
        "Assets": usd([fy("2024-12-31", 1000, "2025-02-20"), fy("2023-12-31", 900, "2024-02-20"),
                       fy("2023-12-31", 905, "2025-02-20")]),
        "Liabilities": usd([fy("2024-12-31", 600, "2025-02-20"), fy("2023-12-31", 500, "2024-02-20")]),
        "AssetsCurrent": usd([fy("2024-12-31", 300, "2025-02-20"), fy("2023-12-31", 250, "2024-02-20")]),
        "LiabilitiesCurrent": usd([fy("2024-12-31", 200, "2025-02-20"), fy("2023-12-31", 200, "2024-02-20")]),
        "StockholdersEquity": usd([fy("2024-12-31", 400, "2025-02-20"), fy("2023-12-31", 400, "2024-02-20")]),
        "RetainedEarningsAccumulatedDeficit": usd([fy("2024-12-31", 100, "2025-02-20"), fy("2023-12-31", 80, "2024-02-20")]),
        "OperatingIncomeLoss": usd([fy("2024-12-31", 90, "2025-02-20", "2024-01-01"),
                                    fy("2024-09-30", 20, "2024-10-30", "2024-07-01", form="10-Q")]),
        "NetIncomeLoss": usd([fy("2024-12-31", 60, "2025-02-20", "2024-01-01"), fy("2023-12-31", 40, "2024-02-20", "2023-01-01")]),
        "Revenues": usd([fy("2024-12-31", 800, "2025-02-20", "2024-01-01"), fy("2023-12-31", 700, "2024-02-20", "2023-01-01")]),
        "NetCashProvidedByUsedInOperatingActivities": usd([fy("2024-12-31", 100, "2025-02-20", "2024-01-01")]),
        "PaymentsToAcquirePropertyPlantAndEquipment": usd([fy("2024-12-31", 30, "2025-02-20", "2024-01-01")]),
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
            fy("2024-12-31", 110, "2025-02-20", "2024-01-01"), fy("2023-12-31", 100, "2024-02-20", "2023-01-01")]}},
    }}}


def test_sec_years_keeps_annual_figures_with_restatements_and_first_filing_date():
    ys = filings.sec_years(sec_facts())
    assert [y["end"] for y in ys] == ["2024-12-31", "2023-12-31"]
    assert ys[1]["assets"] == 905 and ys[1]["filed"] == "2024-02-20"  # restated value, first filed date
    assert ys[0]["operating_income"] == 90  # the 10-Q quarter is ignored
    r = filings.with_ratios(ys)[0]
    assert r["free_cash_flow"] == 70 and r["share_change_pct"] == 10.0 and r["revenue_growth_pct"] == 14.3
    z = 6.56 * 100 / 1000 + 3.26 * 100 / 1000 + 6.72 * 90 / 1000 + 1.05 * 400 / 600
    assert r["altman_z2"] == round(z, 2)
    assert r["piotroski"]["out_of"] >= 6 and "no_new_shares" in r["piotroski"]["failed"]


def test_esef_facts_reads_the_year_without_dimensional_facts():
    rep = {"facts": {
        "a": {"value": "5000", "dimensions": {"concept": "ifrs-full:Assets", "entity": "x", "period": "2026-03-29T00:00:00", "unit": "GBP"}},
        "b": {"value": "999", "dimensions": {"concept": "ifrs-full:Assets", "entity": "x", "period": "2026-03-29T00:00:00",
                                             "unit": "GBP", "ifrs-full:SegmentsAxis": "UK"}},
        "c": {"value": "700", "dimensions": {"concept": "ifrs-full:Revenue", "entity": "x",
                                             "period": "2025-03-30T00:00:00/2026-03-29T00:00:00", "unit": "GBP"}},
        "d": {"value": "650", "dimensions": {"concept": "ifrs-full:Revenue", "entity": "x",
                                             "period": "2024-03-31T00:00:00/2025-03-30T00:00:00", "unit": "GBP"}},
        "e": {"value": "-20", "dimensions": {"concept": "ifrs-full:FinanceCosts", "entity": "x",
                                             "period": "2025-03-30T00:00:00/2026-03-29T00:00:00", "unit": "GBP"}}}}
    y = filings.esef_facts(rep, "2026-03-28")
    assert y == {"assets": 5000.0, "revenue": 700.0, "interest_expense": -20.0}


def test_history_uses_esef_for_a_european_stock_via_the_watchlist_lei(tmp_path):
    class Resp:
        def __init__(self, d):
            self.d = d

        def raise_for_status(self):
            pass

        def json(self):
            return self.d

    class Client:
        def get(self, url, **kw):
            if "/api/filings" in url:
                return Resp({"data": [{"attributes": {"period_end": "2026-03-28", "json_url": "/r.json", "date_added": "2026-06-01 00:00"}}]})
            return Resp({"facts": {"a": {"value": "5000", "dimensions": {"concept": "ifrs-full:Assets", "entity": "x",
                                                                          "period": "2026-03-29T00:00:00", "unit": "GBP"}}}})
    h = filings.history("BME.L", {"sec_contact": "a b"}, {"lei": "LEI1"}, client=Client(), home=tmp_path)
    assert h["source"].startswith("annual reports") and h["latest"]["assets"] == 5000.0
    assert json.loads((tmp_path / "filings" / "esef_LEI1.json").read_text())["data"]


def test_screens_grade_matches_the_fund_check():
    f = {"assets": 1000, "liabilities": 900, "current_assets": 100, "current_liabilities": 300, "equity": 100,
         "retained_earnings": -500, "operating_income": -100, "net_income": -150, "ocf": -80, "capex": 40,
         "cash": 60, "shares": 150}
    s = filings.screens(f, {"shares": 100, "assets": 900, "net_income": -50})
    assert s["altman_z2"] < 1.1 and s["share_count_change_1y_pct"] == 50.0 and s["health"] == "distressed"


def test_screens_works_for_a_first_year_with_nothing_to_compare():
    f = {"assets": 1000, "liabilities": 400, "current_assets": 300, "current_liabilities": 100, "equity": 600,
         "retained_earnings": 300, "operating_income": 150, "net_income": 100, "ocf": 130, "capex": 30}
    assert filings.screens(f, None)["health"] in ("strong", "fair")

import importlib.util
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

import outlook

CFG = {"stocks": [{"ticker": "UNH", "name": "UnitedHealth"}, {"ticker": "BNP.PA", "name": "BNP Paribas"}]}


def test_resolve_names_and_tickers():
    assert outlook.resolve("united health", CFG)["ticker"] == "UNH"
    assert outlook.resolve("bnp", CFG)["ticker"] == "BNP.PA"
    assert outlook.resolve("unh", CFG)["ticker"] == "UNH"
    assert outlook.resolve("aapl", CFG) == {"ticker": "AAPL", "name": "aapl"}


def series(values):
    return pd.Series(values, index=pd.bdate_range("2020-01-01", periods=len(values)))


def test_horizon_stats_on_a_steady_rise():
    s = outlook.horizon_stats(series(list(100 * 1.001 ** np.arange(800))))
    h = s["horizons"]["1 month"]
    assert s["trend_now"] == "above its 200-day average"
    assert h["all"]["up_share"] == 1.0 and h["all"]["median_pct"] == round((1.001 ** 21 - 1) * 100, 1)
    assert h["separate_periods"] == (800 - 200 - 21) // 21
    assert "1 year" in s["horizons"]


def test_after_similar_moves_finds_a_pullback_habit():
    c = [100.0] * 80
    for _ in range(20):  # every jump of 10% gives back 4% the next day
        c += [c[-1] * 1.10, c[-1] * 1.10 * 0.96] + [c[-1] * 1.10 * 0.96] * 10
    c += [c[-1] * 1.10]  # today: another jump
    a = outlook.after_similar_moves(series(c), 1)
    assert a["latest_move_pct"] == 10.0 and a["cases"] == 20
    assert a["next_1_days"]["up_share"] == 0.0 and a["next_1_days"]["median_pct"] == -4.0
    assert a["next_day_luck_p"] < 0.001
    flat = series([100.0] * 400)
    assert outlook.after_similar_moves(flat, 1) is None  # no big move today


def plugin():
    path = Path(__file__).parent / "hermes-plugin" / "__init__.py"
    if not path.exists():  # installed copy: the plugin lives under ~/.hermes/plugins
        path = Path.home() / ".hermes" / "plugins" / "assistant-stocks" / "__init__.py"
    spec = importlib.util.spec_from_file_location("assistant_stocks_plugin", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_plugin_runs_the_module_and_passes_errors_on():
    p = plugin()
    calls = []

    def ok(cmd, **kw):
        calls.append((cmd, kw["cwd"]))
        return subprocess.CompletedProcess(cmd, 0, stdout='noise\n{"stock": {"ticker": "UNH"}}\n', stderr="")

    assert json.loads(p.handle({"stock": "united health"}, run=ok)) == {"stock": {"ticker": "UNH"}}
    assert calls[0][0][1:] == ["outlook.py", "--quick", "united health"]
    p.handle({"stock": "UNH", "mode": "full"}, run=ok)
    assert calls[1][0][1:] == ["outlook.py", "UNH"]

    def bad(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Traceback ... KeyError")

    assert "failed" in json.loads(p.handle({"stock": "UNH"}, run=bad))["error"]
    assert json.loads(p.handle({}, run=ok))["error"] == "say which stock"


def test_quick_answer_uses_last_nights_forecasts_and_the_live_price(tmp_path):
    import time
    from datetime import date

    import learn
    import memory
    db = memory.connect(tmp_path / "m.db")
    cfg = {"stocks": [{"ticker": "UNH", "name": "UnitedHealth", "sector": "health"}]}
    assert outlook.quick("UNH", cfg, db, today=date(2026, 12, 16)) is None  # nothing practised yet
    for h, e in ((3, 0.5), (5, 1.0), (21, 2.0)):
        learn.record(db, ticker="UNH", source="practice", horizon=h, start_price=400.0, made=date(2026, 12, 15),
                     est={"expected_move_pct": e, "low_pct": -4, "high_pct": 6, "chance_pct": 56,
                          "reasoning": f"why {h}"})
    memory.add(db, ticker="UNH", sector="health", event_date="2026-12-16", category="legal",
               summary="Judge dismissed the fraud case", impact=1, material=True, origin="live", sources=[])
    live = {"prices": {"UNH": {"price": 412.0, "change_pct": 3.0, "session": "regular",
                               "time": "2026-12-16T15:00:00+00:00", "received": time.time()}}}
    q = outlook.quick("united health", cfg, db, today=date(2026, 12, 16), live=live)
    f = q["last_night_forecasts"]
    assert q["mode"] == "quick" and f["made"] == "2026-12-15" and f["start_price"] == 400.0
    assert [x["horizon"] for x in f["forecasts"]] == ["3 days", "1 week", "1 month"]
    assert f["forecasts"][1]["price_range"] == [384.0, 424.0] and f["forecasts"][1]["reasoning"] == "why 5"
    assert q["price_now"]["price"] == 412.0 and q["moved_since_pct"] == 3.0
    assert q["news_since"][0]["summary"] == "Judge dismissed the fraud case"
    assert outlook.quick("UNH", cfg, db, today=date(2026, 12, 21)) is None  # too old: full answer instead
    stale = {"prices": {"UNH": {**live["prices"]["UNH"], "received": time.time() - 3600}}}
    assert isinstance(outlook.quick("UNH", cfg, db, today=date(2026, 12, 16), live=stale)["price_now"], str)


def test_buy_plan_is_given_before_the_nightly_scan_has_measured_the_stock(tmp_path, monkeypatch):
    import runwatch
    monkeypatch.setattr(runwatch, "HOME", tmp_path)  # no runwatch_state.json yet
    idx = pd.bdate_range("2024-01-01", periods=300)
    c = pd.Series(np.linspace(50, 80, 300), index=idx)
    daily = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6})
    rw = outlook.run_watch("IREN", daily)
    assert rw["momentum_leader"].startswith("unknown")
    plan = rw["buy_plan"]
    assert plan["best_price"] > 0 and plan["trend_fails_below"] < plan["price"]
    assert "Never refuse a buy-price question" in outlook.QUICK_GUIDE and "Never refuse" in outlook.GUIDE


def test_add_plans_adds_the_company_check_sell_plan_and_time_frames(tmp_path, monkeypatch):
    import runwatch
    monkeypatch.setattr(runwatch, "HOME", tmp_path)
    idx = pd.bdate_range("2022-01-03", periods=600)
    c = pd.Series(100 + 10 * np.sin(np.arange(600) / 30) + np.arange(600) * 0.05, index=idx)
    daily = pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e6})
    seen = {}

    def checker(tk, **kw):
        seen.update(kw)
        return {"screen": {"health": "fair"}}
    pack = outlook.add_plans({"fundamentals": {"analyst_target_mean": 200}}, "MCD", daily, entry=90.0,
                             checker=checker, sector_symbol="XLY", frames=lambda tk, sec: {"sector_benchmark": sec})
    assert pack["fund_check"]["screen"]["health"] == "fair" and seen["leader"] is None
    assert pack["sell_plan"]["your_entry"] == 90.0 and pack["multi_time_frame"]["sector_benchmark"] == "XLY"
    assert any(r["kind"] == "analysts' average target" for r in pack["sell_plan"]["resistance_above"])


def test_plugin_passes_the_entry_price():
    plug = plugin()
    calls = []

    class P:
        returncode, stdout, stderr = 0, '{"ok": 1}', ""

    def run(cmd, **kw):
        calls.append(cmd)
        return P()
    plug.handle({"stock": "MCD", "entry_price": 250.5}, run=run)
    assert calls[0][-3:] == ["--entry", "250.5", "MCD"]


def test_one_percent_helper_runs_without_a_model(monkeypatch, tmp_path):
    import onepct
    import pandas as pd
    import yfinance as yf
    monkeypatch.setattr(outlook, "HOME", tmp_path)  # never the real memory
    monkeypatch.setattr(onepct, "load", lambda path=None: None)
    monkeypatch.setattr(yf, "download", lambda *a, **k: pd.DataFrame({"Close": [1.0, 2.0]}))
    assert outlook.one_percent("NVDA", pd.DataFrame()).startswith("not available")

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
    assert calls[0][0][1:] == ["outlook.py", "united health"]

    def bad(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Traceback ... KeyError")

    assert "failed" in json.loads(p.handle({"stock": "UNH"}, run=bad))["error"]
    assert json.loads(p.handle({}, run=ok))["error"] == "say which stock"

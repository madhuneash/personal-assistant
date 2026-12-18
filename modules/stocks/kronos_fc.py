"""Kronos candlestick forecasts as one more scored forecaster (decision 77).

Kronos is an open model trained on candlesticks from 45 exchanges (github.com/shiyu-coder/Kronos, MIT). Only its
model code is used (kronos_model/), with the small model (24.7M parameters) on the processor, in the nightly
practice job only.

For each stock: the last `lookback` daily candles go in as a batch of `paths` copies; each copy samples its own
future, so the spread of their closes gives a median move, an 80% range and a chance of a rise for 3, 5 and 21
trading days. Those are recorded as source "kronos" and scored against the real move and the plain baseline like
every forecast, apart from the agent's own record, so its weight is earned: the agent sees Kronos's record next
to its forecast, and the corrections for the agent's forecasts never mix in Kronos's.
"""
from __future__ import annotations

import os
from pathlib import Path

HOME = Path(os.environ.get("ASSISTANT_STOCKS_HOME", Path.home() / ".assistant" / "stocks"))
MODEL, TOKENIZER = "NeoQuasar/Kronos-small", "NeoQuasar/Kronos-Tokenizer-base"
HORIZONS = (3, 5, 21)


def summarise(start: float, closes_by_path: list[list[float]], horizons=HORIZONS) -> dict[int, dict]:
    """From sampled future closes (one list per path) to {horizon: median, 80% range, chance}."""
    import numpy as np
    out = {}
    for h in horizons:
        moves = np.array([(p[h - 1] / start - 1) * 100 for p in closes_by_path if len(p) >= h])
        if not len(moves):
            continue
        med = float(np.median(moves))
        up = float((moves > 0).mean())
        out[h] = {"expected_move_pct": round(med, 1), "low_pct": round(float(np.percentile(moves, 10)), 1),
                  "high_pct": round(float(np.percentile(moves, 90)), 1),
                  "chance_pct": round(100 * (up if med >= 0 else 1 - up), 1), "up_share": round(up, 2),
                  "paths": int(len(moves))}
    return out


class Forecaster:
    def __init__(self, lookback: int = 128, paths: int = 12, threads: int = 4):
        # 128 days: Kronos scales each window to its own average, so after a big trend a long window pulls the
        # forecast back toward an old price level (tested 18 Dec 2026: NVDA +23% a week from 256 days, -5% from
        # 128). 12 paths: about 12 s a stock and 650 MB at most, in the nightly job only.
        self.lookback, self.paths, self.threads = lookback, paths, threads
        self._pred = None

    def _load(self):
        if self._pred is None:
            os.environ.setdefault("HF_HOME", str(HOME / "models" / "hf"))
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            import torch
            torch.set_num_threads(self.threads)
            from kronos_model import Kronos, KronosPredictor, KronosTokenizer
            tok = KronosTokenizer.from_pretrained(TOKENIZER)
            model = Kronos.from_pretrained(MODEL)
            self._pred = KronosPredictor(model, tok, device="cpu", max_context=512)
        return self._pred

    def forecast(self, daily) -> dict[int, dict] | None:
        """daily: DataFrame with Open, High, Low, Close (and Volume), indexed by date."""
        import pandas as pd
        df = daily.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
        if len(df) > 21 and df["volume"].iloc[-1] < 0.2 * df["volume"].iloc[-21:-1].median():
            df = df.iloc[:-1]  # today's candle is still forming
        df = df.tail(self.lookback)
        if len(df) < min(self.lookback, 100):
            return None
        start = float(df["close"].iloc[-1])
        x_ts = pd.Series(pd.to_datetime(df.index).tz_localize(None))
        y_ts = pd.Series(pd.bdate_range(x_ts.iloc[-1] + pd.Timedelta(days=1), periods=max(HORIZONS)))
        x = df.reset_index(drop=True)
        preds = self._load().predict_batch([x] * self.paths, [x_ts] * self.paths, [y_ts] * self.paths,
                                           pred_len=max(HORIZONS), T=1.0, top_p=0.9, sample_count=1, verbose=False)
        return summarise(start, [list(p["close"].astype(float)) for p in preds])

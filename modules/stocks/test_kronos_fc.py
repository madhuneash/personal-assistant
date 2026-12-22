import kronos_fc


class Spy(kronos_fc.Forecaster):
    def _load(self):
        return self

    def predict_batch(self, xs, xts, yts, **kw):
        import pandas as pd
        self.seen = xs[0]
        return [pd.DataFrame({"close": [float(xs[0]["close"].iloc[-1])] * 21}) for _ in xs]


def test_forecast_drops_a_still_forming_last_candle_and_uses_the_last_128_days():
    import pandas as pd
    idx = pd.bdate_range("2026-01-01", periods=200)
    daily = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": range(1, 201), "Volume": 1_000_000.0},
                         index=idx)
    daily.iloc[-1, daily.columns.get_loc("Volume")] = 50_000.0  # today, a few minutes in
    f = Spy()
    got = f.forecast(daily)
    assert len(f.seen) == 128 and f.seen["close"].iloc[-1] == 199 and got[5]["expected_move_pct"] == 0.0


def test_summarise_turns_sampled_paths_into_a_median_range_and_chance():
    start = 100.0
    paths = [[100 + k] * 21 for k in range(-4, 16)]  # 20 paths: 4 below the start, 1 flat, 15 above
    got = kronos_fc.summarise(start, paths)
    assert set(got) == {3, 5, 21}
    g = got[5]
    assert g["paths"] == 20 and g["expected_move_pct"] == 5.5 and g["up_share"] == 0.75
    assert g["low_pct"] < 0 < g["high_pct"] and g["chance_pct"] == 75.0


def test_summarise_states_the_chance_of_the_called_direction_when_it_calls_a_fall():
    got = kronos_fc.summarise(100.0, [[100 - k] * 21 for k in range(1, 9)] + [[103] * 21] * 2)
    assert got[3]["expected_move_pct"] < 0 and got[3]["chance_pct"] == 80.0

import time

import live

CFG = {"live_move_pct": 4, "stocks": [{"ticker": "CRWV", "name": "CoreWeave"}, {"ticker": "UNH", "name": "UnitedHealth"}]}
T = 1797459113  # 2026-12-16 21:31 UTC


def msg(tk, price, change, hours=1, t=T):
    return {"id": tk, "price": price, "change_percent": change, "market_hours": hours, "time": str(t * 1000)}


def test_prices_are_kept_and_unknown_tickers_ignored():
    s = {"prices": {}, "alerted": {}}
    assert live.on_message(s, msg("CRWV", 100.0, 1.2, hours=2), CFG, now=T) is None
    assert live.on_message(s, msg("AAPL", 1.0, 9.0), CFG, now=T) is None
    assert s["prices"]["CRWV"]["session"] == "after hours" and s["prices"]["CRWV"]["price"] == 100.0
    assert "AAPL" not in s["prices"]
    assert live.fresh(s["prices"]["CRWV"], now=T + 60) and not live.fresh(s["prices"]["CRWV"], now=T + 3600)


def test_a_big_regular_session_move_alerts_once_a_day():
    s = {"prices": {}, "alerted": {}}
    assert live.on_message(s, msg("UNH", 400, 3.9), CFG, now=T) is None
    a = live.on_message(s, msg("UNH", 384, -4.2), CFG, now=T)
    assert a["ticker"] == "UNH" and a["title"] == "Down 4.2% today (live)" and a["price"]["last"] == 384
    assert live.on_message(s, msg("UNH", 380, -5.1), CFG, now=T) is None       # same day: not again
    assert live.on_message(s, msg("CRWV", 90, -9.0, hours=2), CFG, now=T) is None  # after hours: no alert
    assert s["alerted"] == {"UNH": "2026-12-16"}


def test_save_and_read(tmp_path):
    p = tmp_path / "live.json"
    assert live.read_live(p) == {"prices": {}, "alerted": {}}
    live.save({"prices": {"UNH": {"price": 1}}, "alerted": {}}, p)
    assert live.read_live(p)["prices"]["UNH"]["price"] == 1


def test_moves_the_hourly_check_already_reported_are_not_repeated():
    s = {"prices": {}, "alerted": {"CRWV": "2026-12-15"}}
    live.merge_hourly(s, {"big_move": {"UNH": "2026-12-16", "CRWV": "2026-12-14"}})
    assert s["alerted"] == {"UNH": "2026-12-16", "CRWV": "2026-12-15"}
    assert live.on_message(s, msg("UNH", 384, -6.0), CFG, now=T) is None

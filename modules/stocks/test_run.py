from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import review
import run
from news import Item

CFG = {"alert_mode": "trader", "stocks": [{"ticker": "NVDA", "name": "NVIDIA", "aliases": ["Nvidia"]}],
       "min_pattern_samples": 8, "min_pattern_edge": 0.05, "big_move_pct": 5, "pending_hours": 48,
       "max_items_per_stock": 3}
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)


def prices(last_change=0.0):
    rng = np.random.default_rng(3)
    close = 100 + np.cumsum(rng.normal(0, 1, 300))
    close[-1] = close[-2] * (1 + last_change / 100)
    idx = pd.date_range("2025-10-01", periods=300, freq="D", tz="America/New_York")
    df = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1e6}, index=idx)
    return lambda tk, now: {"daily_all": df, "daily": df, "hourly": df.iloc[:0]}


def story(title, source, tier="trusted", t=NOW.timestamp() - 600):
    return Item(title, f"https://{source}/{abs(hash(title))}", source, "", t, tier)


def test_quiet_when_nothing_happens():
    entries, log = run.run_once(CFG, {}, prices_for=prices(), news_for=lambda s: [],
                                reviewer=lambda *a: pytest.fail("no review without stories"), now=NOW)
    assert entries == [] and log == ["NVDA: nothing new"]


def test_verified_story_confirmed_by_agent_is_sent_once():
    fresh = [story("Nvidia to buy Enfabrica for $900 million", "reuters.com"),
             story("Nvidia agrees $900 million Enfabrica deal", "cnbc.com")]
    seen = []

    def reviewer(stock, stories, tech):
        seen.append(stories)
        return {stories[0]["id"]: {"ok": True, "impact": 1, "summary": "NVIDIA is buying Enfabrica for $900m."}}

    state = {}
    entries, _ = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: fresh, reviewer=reviewer, now=NOW)
    assert len(entries) == 1
    e = entries[0]
    assert e["title"] == "NVIDIA is buying Enfabrica for $900m."
    assert {s["name"] for s in e["news"][0]["sources"]} == {"reuters.com", "cnbc.com"}
    assert e["outlook"]["direction"] in ("up", "down", "sideways") and "not financial advice" in e["note"]
    # next hour, the same links (plus a third outlet on the same story) are not sent or reviewed again
    more = fresh + [story("Enfabrica deal: Nvidia pays $900 million", "bloomberg.com")]
    entries, _ = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: more, reviewer=reviewer, now=NOW)
    assert entries == [] and len(seen) == 1


def test_single_source_story_waits_and_is_never_reviewed():
    state = {}
    fresh = [story("Nvidia may be weighing a bid for something", "bloomberg.com")]
    entries, log = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: fresh,
                                reviewer=lambda *a: pytest.fail("unverified stories never reach the agent"), now=NOW)
    assert entries == [] and len(state["pending"]["NVDA"]) == 1


def test_story_rejected_by_agent_is_dropped_for_good():
    fresh = [story("Nvidia shares rumoured to split", "reuters.com"),
             story("Nvidia rumoured to split shares", "cnbc.com")]
    state = {}
    calls = []

    def reviewer(stock, stories, tech):
        calls.append(1)
        return {stories[0]["id"]: {"ok": False, "impact": 0, "summary": ""}}

    for _ in range(2):
        entries, _ = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: fresh, reviewer=reviewer, now=NOW)
        assert entries == []
    assert len(calls) == 1


def test_busy_model_keeps_stories_for_next_hour():
    fresh = [story("NVIDIA reports record revenue", "nvidia.com", tier="primary")]
    state = {}

    def busy(*a):
        raise review.Busy("ConnectError")

    entries, log = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: fresh, reviewer=busy, now=NOW)
    assert entries == [] and any("review skipped" in line for line in log)
    ok = lambda stock, stories, tech: {stories[0]["id"]: {"ok": True, "impact": 1, "summary": "Record revenue."}}
    entries, _ = run.run_once(CFG, state, prices_for=prices(), news_for=lambda s: [], reviewer=ok, now=NOW)
    assert len(entries) == 1 and entries[0]["title"] == "Record revenue."


def test_big_move_alerts_once_a_day():
    state = {}
    entries, _ = run.run_once(CFG, state, prices_for=prices(-7), news_for=lambda s: [], reviewer=None, now=NOW)
    assert len(entries) == 1 and entries[0]["title"].startswith("Down 7.0%")
    entries, _ = run.run_once(CFG, state, prices_for=prices(-7), news_for=lambda s: [], reviewer=None, now=NOW)
    assert entries == []


def test_no_hourly_big_move_alert_when_the_live_feed_already_sent_one():
    day = run.analyse(prices(-7)("NVDA", NOW))["price_date"]
    entries, _ = run.run_once(CFG, {}, prices_for=prices(-7), news_for=lambda s: [], reviewer=None, now=NOW,
                              live_alerted={t["ticker"]: day for t in CFG["stocks"]})
    assert entries == []


def test_price_failure_does_not_stop_news():
    def broken(tk, now):
        raise RuntimeError("no data")

    fresh = [story("NVIDIA reports record revenue", "nvidia.com", tier="primary")]
    ok = lambda stock, stories, tech: {stories[0]["id"]: {"ok": True, "impact": 1, "summary": "Record revenue."}}
    entries, log = run.run_once(CFG, {}, prices_for=broken, news_for=lambda s: fresh, reviewer=ok, now=NOW)
    assert len(entries) == 1 and entries[0]["outlook"] is None and "prices failed" in log[0]


def test_unfinished_bars_are_dropped():
    idx = pd.date_range("2026-12-16 09:30", periods=3, freq="h", tz="America/New_York")
    df = pd.DataFrame({"Close": [1, 2, 3]}, index=idx)
    now = datetime(2026, 12, 16, 16, 45, tzinfo=timezone.utc)  # 11:45 New York: the 11:30 bar is still forming
    assert len(run._complete(df, "1h", now)) == 2
    daily = pd.DataFrame({"Close": [1, 2]}, index=pd.DatetimeIndex(
        ["2026-12-15", "2026-12-16"]).tz_localize("America/New_York"))
    assert len(run._complete(daily, "1d", now)) == 1
    assert len(run._complete(daily, "1d", datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc))) == 2


def test_inbox_keeps_the_newest(tmp_path):
    path = tmp_path / "inbox.jsonl"
    for i in range(run.INBOX_KEEP + 5):
        run.append_inbox([{"id": str(i)}], path)
    lines = path.read_text().splitlines()
    assert len(lines) == run.INBOX_KEEP and '"id": "304"' in lines[-1]


def test_review_parse_accepts_only_known_ids_and_full_yes():
    text = '<think>hmm</think> Here: {"items": [{"id": "a", "about_company": true, "accurate": true, ' \
           '"material": true, "impact": "Down", "summary": "Probe opened."}, {"id": "b", "about_company": true, ' \
           '"accurate": false, "material": true, "impact": "up"}, {"id": "zzz", "about_company": true}]}'
    out = review.parse(text, {"a", "b"})
    assert {k: out["a"][k] for k in ("ok", "impact", "summary")} == {"ok": True, "impact": -1, "summary": "Probe opened."}
    assert out["b"]["ok"] is False and "zzz" not in out
    assert review.parse("no json here", {"a"}) == {}


def test_review_drops_old_news_re_reported():
    text = '{"items": [{"id": "a", "about_company": true, "accurate": true, "material": true, "recent": false, ' \
           '"impact": "up", "summary": "Old deal."}]}'
    assert review.parse(text, {"a"})["a"]["ok"] is False
    assert "today is 20" in review.prompt({"name": "NVIDIA", "ticker": "NVDA"}, [], "x")


def test_every_hermes_request_is_a_new_conversation():
    import review
    a, b = review.session_id("assistant-stocks-backfill-nvda"), review.session_id("assistant-stocks-backfill-nvda")
    assert a != b and a.startswith("assistant-stocks-backfill-nvda-") and len(a) < 64


def test_investor_mode_sends_down_risks_and_buy_openings_only():
    down = [{"summary": "Guidance cut", "estimate": {"run": "bear"}}]
    good = [{"summary": "Big contract", "estimate": {"run": "bull"}}]
    assert run.investor_title([], [], True) is None                               # a move or pattern alone
    assert run.investor_title(down, [-1], False).startswith("Down risk: Guidance cut")
    assert run.investor_title(good, [1], False) is None                           # good news, no buy signal
    assert run.investor_title(good, [1], True).startswith("Buy opening")          # good news on a leader
    assert run.investor_title([{"summary": "Mixed"}], [0], True) is None

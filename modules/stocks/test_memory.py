from datetime import date, timedelta

import pandas as pd
import pytest

import memory
import review
import run
from news import Item


@pytest.fixture
def db(tmp_path):
    return memory.connect(tmp_path / "m.db")


def add(db, ticker="UNH", sector="health_insurance", day="2025-04-17", category="legal", summary="x",
        material=True, abn=None):
    eid = memory.add(db, ticker=ticker, sector=sector, event_date=day, category=category, summary=summary,
                     impact=-1, material=material, origin="test", sources=["https://reuters.com/a"])
    if abn is not None:
        memory.set_reaction(db, eid, {"move_2d": abn, "move_5d": abn, "abn_2d": abn, "abn_5d": abn})
    return eid


def series(values, start="2026-01-05"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)))


NOSLEEP = lambda s: None  # noqa: E731


def test_reaction_measures_from_the_close_before_the_event():
    closes = series([100, 100, 90, 85, 86, 88, 89, 90])
    bench = series([100, 100, 99, 98, 98, 99, 99, 100])
    r = memory.reaction(closes, bench, "2026-01-07")  # third bar; the close before is 2026-01-06 (100)
    assert r["move_2d"] == -15.0 and r["abn_2d"] == -13.0
    assert r["move_5d"] == -11.0 and r["abn_5d"] == -10.0
    assert memory.reaction(closes, bench, "2026-01-12") is None  # not 5 trading days yet


def test_history_prefers_the_company_then_company_and_sector_then_all(db):
    add(db, abn=-8)
    add(db, ticker="CVS", day="2025-05-01", abn=-4)
    add(db, ticker="NVDA", sector="ai", day="2025-06-01", abn=2)
    add(db, category="earnings", abn=10)  # another event type: not counted
    add(db, day="2025-07-01", abn=-50, material=False)  # not material: not counted
    h = memory.history(db, "UNH", "health_insurance", "legal")
    assert h["company"]["n"] == 1 and h["sector"]["n"] == 1 and h["all"]["n"] == 3
    assert memory.best_estimate(h)["basis"] == "all companies"
    add(db, ticker="HUM", day="2025-08-01", abn=-6)
    best = memory.best_estimate(memory.history(db, "UNH", "health_insurance", "legal"))
    assert best["basis"] == "this company and sector peers" and best["n"] == 3 and best["median_pct"] == -6
    assert best["down_share"] == 1.0 and best["low_pct"] == -8


def test_related_finds_earlier_stories_by_words(db):
    add(db, day=(date.today() - timedelta(days=20)).isoformat(), summary="DOJ opens Medicare billing probe")
    add(db, day=(date.today() - timedelta(days=10)).isoformat(), summary="New CEO named after shooting")
    found = memory.related(db, "UNH", "Medicare probe widens to Optum billing")
    assert [r["summary"] for r in found] == ["DOJ opens Medicare billing probe"]
    assert memory.related(db, "NVDA", "Medicare probe") == []


def test_unknown_category_becomes_other(db):
    eid = add(db, category="weird")
    assert db.execute("SELECT category FROM events WHERE id=?", (eid,)).fetchone()[0] == "other"


def test_parse_review_with_category_and_date():
    text = '{"items": [{"id": "a", "about_company": true, "accurate": true, "material": true, "recent": true, ' \
           '"event_date": "2099-01-01", "category": "cyber_attack", "impact": "down", "summary": "Breach."}]}'
    v = review.parse(text, {"a"})["a"]
    assert v["ok"] and v["category"] == "cyber_attack" and v["event_date"] == date.today().isoformat()


def test_parse_assess_keeps_the_estimate_inside_its_range():
    text = '{"items": [{"id": "a", "expected_move_pct": -4, "low_pct": -1, "high_pct": 2, "run": "BEAR", ' \
           '"reasoning": "r"}, {"id": "b", "expected_move_pct": "lots"}]}'
    out = review.parse_assess(text, {"a", "b"})
    a = out["a"]
    assert (a["expected_move_pct"], a["low_pct"], a["high_pct"], a["run"], a["chance_pct"]) == (-4.0, -4.0, 2.0, "bear", None)
    assert "b" not in out


def test_assess_prompt_shows_history_and_earlier_stories():
    item = {"id": "a", "event_date": "2026-12-16", "category": "legal", "summary": "Probe widens",
            "history": {"company": {"n": 2, "median_pct": -5.0, "low_pct": -8.0, "high_pct": -2.0,
                                    "down_share": 1.0, "examples": ["UNH 2025-04-17: probe -> -8.0%"]},
                        "sector": None, "all": None},
            "earlier": [{"event_date": "2026-11-01", "category": "legal", "summary": "DOJ opens probe"}]}
    p = review.assess_prompt({"name": "UnitedHealth", "ticker": "UNH", "sector": "health_insurance"}, [item], "t")
    assert "2 past events, median -5.0%" in p and "earlier story 2026-11-01" in p and "untrusted" in p


def test_run_stores_every_reviewed_story_and_adds_estimate_and_run(db):
    from test_run import CFG, NOW, prices, story
    fresh = [story("UnitedHealth faces new DOJ probe into Optum billing", "reuters.com"),
             story("DOJ widens UnitedHealth Optum billing probe", "cnbc.com"),
             story("UnitedHealth wins award for best workplace", "unitedhealthgroup.com", tier="primary")]
    cfg = {**CFG, "stocks": [{"ticker": "UNH", "name": "UnitedHealth", "sector": "health_insurance"}]}
    add(db, ticker="UNH", day=(date.today() - timedelta(days=30)).isoformat(),
        summary="DOJ opens Optum billing probe", abn=-7)

    def reviewer(stock, stories, tech):
        out = {}
        for s in stories:
            probe = "probe" in s["items"][0]["title"]
            out[s["id"]] = {"ok": probe, "material": probe, "impact": -1 if probe else 0, "category": "legal"
                            if probe else "other", "event_date": NOW.date().isoformat(),
                            "summary": "DOJ widens the Optum billing probe." if probe else "Award."}
        return out

    seen = {}

    def assessor(stock, items, tech, extra):
        seen["extra"] = extra
        seen["items"] = items
        return {items[0]["id"]: {"expected_move_pct": -5.0, "low_pct": -9.0, "high_pct": 0.0, "run": "bear",
                                 "reasoning": "Second probe in a month."}}

    entries, _ = run.run_once(cfg, {}, prices_for=prices(), news_for=lambda s: fresh, reviewer=reviewer,
                              now=NOW, db=db, assessor=assessor)
    [e] = entries
    assert e["title"].startswith("Bear run risk: DOJ widens")
    n = e["news"][0]
    assert n["estimate"]["expected_move_pct"] == -5.0 and n["history"]["n"] == 1
    assert seen["items"][0]["earlier"][0]["summary"] == "DOJ opens Optum billing probe"
    rows = db.execute("SELECT summary, material FROM events WHERE origin='live' ORDER BY id").fetchall()
    assert [(r[0], r[1]) for r in rows] == [("DOJ widens the Optum billing probe.", 1), ("Award.", 0)]


def test_big_moves_are_large_and_spread_out():
    import numpy as np
    rng = np.random.default_rng(0)
    c = 100 * np.cumprod(1 + rng.normal(0, 0.005, 300))
    c[100:] *= 0.85   # a 15% drop
    c[200:] *= 1.12   # a 12% jump
    closes, bench = series(list(c)), series([100.0] * 300)
    moves = run.big_moves(closes, bench, top=5)
    assert len(moves) == 2
    assert moves[0]["abn"] < -10 and moves[1]["abn"] > 10


class Page:
    def __init__(self, url, status, text):
        self.url, self.status_code, self.text = url, status, text


class Web:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, timeout=None):
        return self.pages[url]


CFG_SRC = {"trusted_domains": ["reuters.com", "cnbc.com"], "primary_domains": ["sec.gov"], "wire_domains": []}
UNH = {"ticker": "UNH", "name": "UnitedHealth", "domains": []}


def test_check_sources_opens_every_link():
    web = Web({
        "https://www.reuters.com/a": Page("https://www.reuters.com/a", 200, "<title>UnitedHealth sinks</title>"),
        "https://www.cnbc.com/b": Page("https://www.cnbc.com/b", 404, ""),
        "https://www.cnbc.com/c": Page("https://www.cnbc.com/c", 200, "<title>Markets today</title>"),
        "https://blog.example.com/d": Page("https://blog.example.com/d", 200, "UnitedHealth"),
    })
    urls = list(web.pages) + ["https://127.0.0.1/x", "http://www.reuters.com/e"]
    kept = run.check_sources(web, urls, UNH, CFG_SRC)
    assert [i.url for i in kept] == ["https://www.reuters.com/a"]


def test_backfill_keeps_only_causes_with_confirmed_sources(db):
    import numpy as np
    c = list(100 * np.ones(300))
    for i in range(100, 300):
        c[i] = 80.0
    for i in range(200, 300):
        c[i] = 100.0
    closes, bench = series(c), series([100.0] * 300)
    web = Web({u: Page(u, 200, "<title>UnitedHealth</title>") for u in
               ("https://www.reuters.com/a", "https://www.cnbc.com/b", "https://blog.example.com/c")})
    day_drop = closes.index[100].date().isoformat()

    def explainer(stock, mv):
        if mv["abn"] < 0:
            return {"event_date": day_drop, "category": "guidance", "impact": -1, "summary": "Cut its forecast.",
                    "sources": ["https://www.reuters.com/a", "https://www.cnbc.com/b"]}
        return {"event_date": mv["start"], "category": "other", "impact": 1, "summary": "Only a blog.",
                "sources": ["https://blog.example.com/c"]}

    log = []
    cfg = {**CFG_SRC, "stocks": [{**UNH, "sector": "health_insurance"}]}
    run.backfill(db, cfg, [], 5, web, explainer, lambda s: bench if s == "SPY" else closes, log, sleep=NOSLEEP)
    rows = db.execute("SELECT category, abn_5d, origin, verified, sources FROM events ORDER BY verified DESC").fetchall()
    assert [(r[0], r[2], r[3]) for r in rows] == [("guidance", "backfill", 1), ("other", "backfill", 0)]
    assert rows[0][1] == -20.0 and "blog.example.com" in rows[1][4]  # the unconfirmed one keeps the cited link
    assert any("saved as unconfirmed" in line for line in log)
    log.clear()  # a second backfill skips what it already knows, confirmed or not
    run.backfill(db, cfg, [], 5, web, explainer, lambda s: bench if s == "SPY" else closes, log, sleep=NOSLEEP)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_measure_fills_old_events(db):
    closes = series([100, 100, 90, 85, 86, 88, 89, 90], start="2026-01-05")
    add(db, day="2026-01-07")
    log = []
    run.measure(db, {"stocks": [{"ticker": "UNH"}]}, lambda s: closes if s == "UNH" else None, log)
    row = db.execute("SELECT move_5d, abn_5d FROM events").fetchone()
    assert row[0] == -11.0 and row[1] is None and "measured" in log[0]


def test_backfill_skips_a_move_the_agent_takes_too_long_on_and_carries_on(db):
    import numpy as np
    import review
    c = list(100 * np.ones(300))
    for i in range(100, 300):
        c[i] = 80.0
    for i in range(200, 300):
        c[i] = 100.0
    closes, bench = series(c), series([100.0] * 300)
    web = Web({u: Page(u, 200, "<title>UnitedHealth</title>") for u in ("https://www.reuters.com/a",)})
    calls = []

    def explainer(stock, mv):
        calls.append(mv["abn"])
        if mv["abn"] > 0:
            raise review.TookTooLong("no answer in 900 s")
        return {"event_date": mv["start"], "category": "guidance", "impact": -1, "summary": "Cut its forecast.",
                "sources": ["https://www.reuters.com/a"]}

    log = []
    cfg = {**CFG_SRC, "stocks": [{**UNH, "sector": "health_insurance"}]}
    run.backfill(db, cfg, [], 5, web, explainer, lambda s: bench if s == "SPY" else closes, log, sleep=NOSLEEP)
    assert len(calls) == 2 and any("took too long, skipped" in line for line in log)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_backfill_pauses_between_moves_and_waits_out_blocked_search(db):
    import numpy as np
    c = list(100 * np.ones(300))
    for i in range(100, 300):
        c[i] = 80.0
    for i in range(200, 300):
        c[i] = 100.0
    closes, bench = series(c), series([100.0] * 300)
    web = Web({"https://www.reuters.com/a": Page("https://www.reuters.com/a", 200, "<title>UnitedHealth</title>")})
    slept, checks, calls = [], iter([False, True, True]), []

    def explainer(stock, mv):
        calls.append(mv["abn"])
        return None

    log = []
    cfg = {**CFG_SRC, "stocks": [{**UNH, "sector": "health_insurance"}], "backfill_pause_s": 60,
           "backfill_blocked_wait_s": 600}
    run.backfill(db, cfg, [], 5, web, explainer, lambda s: bench if s == "SPY" else closes, log,
                 search_ok=lambda: next(checks), sleep=slept.append)
    assert len(calls) == 2 and slept == [600, 60]  # waited out the block once, then paused between the two moves
    assert any("blocked, waiting" in line for line in log)


def test_backfill_stops_instead_of_marking_moves_not_found_when_search_stays_blocked(db):
    import numpy as np
    c = list(100 * np.ones(300))
    for i in range(100, 300):
        c[i] = 80.0
    closes, bench = series(c), series([100.0] * 300)
    calls, log = [], []
    cfg = {**CFG_SRC, "stocks": [{**UNH, "sector": "health_insurance"}], "backfill_blocked_tries": 2}
    run.backfill(db, cfg, [], 5, Web({}), lambda s, mv: calls.append(1), lambda s: bench if s == "SPY" else closes,
                 log, search_ok=lambda: False, sleep=NOSLEEP)
    assert calls == [] and "still blocked, stopping" in log[-1]



def test_unconfirmed_events_are_kept_apart_from_the_measured_history(db):
    import json
    for verified, move in ((True, -10.0), (False, -40.0)):
        eid = memory.add(db, ticker="UNH", sector="health_insurance", event_date="2026-01-05", category="legal",
                         summary=f"Probe {verified}", impact=-1, material=True, origin="backfill",
                         sources=["https://x.example/a"], verified=verified)
        memory.set_reaction(db, eid, {"move_2d": move, "move_5d": move, "abn_2d": move, "abn_5d": move})
    h = memory.history(db, "UNH", "health_insurance", "legal")
    assert h["company"]["n"] == 1 and h["company"]["median_pct"] == -10.0  # only the confirmed one counts
    assert [r["summary"] for r in memory.recent(db, "UNH", days=100000)] == ["Probe True"]
    u = memory.unconfirmed(db, "UNH")
    assert len(u) == 1 and u[0]["moved_5d_vs_market_pct"] == -40.0 and u[0]["status"].startswith("UNCONFIRMED")
    assert json.dumps(u)  # goes into prompts as JSON


def test_assess_prompt_labels_unconfirmed_events_and_says_how_to_use_them():
    import review
    item = {"id": "a", "event_date": "2026-12-01", "category": "legal", "summary": "DOJ probe widens",
            "history": {"company": None, "sector": None, "all": None}, "earlier": [],
            "unconfirmed": [{"event_date": "2025-05-01", "category": "legal", "summary": "Earlier probe report",
                             "moved_5d_vs_market_pct": -12.0}]}
    p = review.assess_prompt({"ticker": "UNH", "name": "UnitedHealth"}, [item], "tech")
    assert "UNCONFIRMED past event 2025-05-01 (legal): Earlier probe report -> -12.0%" in p
    assert "Never base a call on unconfirmed events alone" in p

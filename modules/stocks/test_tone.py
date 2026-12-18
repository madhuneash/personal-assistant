import json

import news
import run
import tone
from news import Item

NVDA = {"ticker": "NVDA", "name": "NVIDIA", "aliases": ["Nvidia"], "domains": ["nvidia.com"]}
CFG = {"trusted_domains": ["reuters.com", "cnbc.com"], "max_items_per_stock": 2}


def test_plain_needs_a_neutral_headline_without_price_moving_words():
    flat = {"positive": 0.01, "negative": 0.01, "neutral": 0.98, "tone": 0.0}
    assert tone.plain("Nvidia hosts developer meetup in Austin", flat)
    assert not tone.plain("Nvidia names new CFO", flat)  # reads flat, but a leadership change can move a price
    assert not tone.plain("Nvidia faces DOJ probe", flat)
    assert not tone.plain("Nvidia hosts meetup", {**flat, "neutral": 0.75})  # not clearly neutral
    assert not tone.plain("Lutnick will testify to Senate amid Nvidia scandal", {**flat, "neutral": 0.85})


class FakeTone:
    def __init__(self, by_title):
        self.by_title = by_title

    def score(self, titles):
        return [self.by_title[t] for t in titles]


def group(title, t):
    return [Item(title, f"https://www.reuters.com/{t}", "reuters.com", "", t, "trusted"),
            Item(title, f"https://www.cnbc.com/{t}", "cnbc.com", "", t, "trusted")]


def test_sort_news_sets_plain_stories_aside_and_reviews_the_strongest_first():
    s = lambda pos, neg, neu: {"positive": pos, "negative": neg, "neutral": neu, "tone": pos - neg}  # noqa: E731
    fresh = (group("Nvidia hosts developer meetup", 1000) + group("Nvidia beats results, raises outlook", 900)
             + group("Nvidia shares slip on export rule", 800))
    scores = {"Nvidia hosts developer meetup": s(0.01, 0.01, 0.98),
              "Nvidia beats results, raises outlook": s(0.60, 0.05, 0.35),
              "Nvidia shares slip on export rule": s(0.02, 0.95, 0.03)}
    state, log = {}, []
    got = run.sort_news(NVDA, CFG, state, fresh, 2000, tone=FakeTone(scores), log=log)
    assert [g[0].title for g in got] == ["Nvidia shares slip on export rule", "Nvidia beats results, raises outlook"]
    assert any("set aside (plain headline)" in line for line in log)
    assert "https://www.reuters.com/1000" in state["handled"]  # not looked at again


def test_sort_news_keeps_the_usual_order_when_the_tone_model_is_unavailable():
    class Off:
        def score(self, titles):
            return None
    fresh = group("Nvidia hosts developer meetup", 1000) + group("Nvidia shares slip", 800)
    got = run.sort_news(NVDA, CFG, {}, fresh, 2000, tone=Off(), log=[])
    assert [g[0].title for g in got] == ["Nvidia hosts developer meetup", "Nvidia shares slip"]


class Resp:
    def __init__(self, text):
        self.text = text

    def json(self):
        return json.loads(self.text)


class Client:
    def __init__(self, text):
        self.text, self.calls = text, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        return Resp(self.text)


def test_gdelt_keeps_only_trusted_articles_about_the_company(tmp_path):
    body = json.dumps({"articles": [
        {"url": "https://www.reuters.com/a", "title": "Nvidia wins big order", "seendate": "20261217T101500Z"},
        {"url": "https://randomblog.io/b", "title": "Nvidia to the moon", "seendate": "20261217T101500Z"},
        {"url": "https://www.cnbc.com/c", "title": "Markets close higher", "seendate": "20261217T101500Z"}]})
    gate = news.GdeltGate(tmp_path / "g.json", sleep=lambda s: None)
    items = news.from_gdelt(Client(body), NVDA, CFG, gate)
    assert [i.url for i in items] == ["https://www.reuters.com/a"] and items[0].published == 1797502500.0


def test_gdelt_refusal_starts_a_cooldown_that_lasts_across_runs(tmp_path):
    clock = [1000.0]
    gate = news.GdeltGate(tmp_path / "g.json", sleep=lambda s: None, clock=lambda: clock[0])
    c = Client("Please limit requests to one every 5 seconds")
    assert news.from_gdelt(c, NVDA, CFG, gate) == [] and len(c.calls) == 1
    again = news.GdeltGate(tmp_path / "g.json", sleep=lambda s: None, clock=lambda: clock[0] + 60)
    assert news.from_gdelt(c, NVDA, CFG, again) == [] and len(c.calls) == 1  # cooling down: not asked
    later = news.GdeltGate(tmp_path / "g.json", sleep=lambda s: None, clock=lambda: clock[0] + 4 * 3600)
    assert later.open()


def test_gdelt_gate_keeps_a_gap_between_requests(tmp_path):
    now, slept = [100.0], []
    gate = news.GdeltGate(tmp_path / "g.json", gap_s=8, sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)),
                          clock=lambda: now[0])
    gate.wait()
    now[0] += 3
    gate.wait()
    assert slept == [5.0]

import news
from news import Item

NVDA = {"ticker": "NVDA", "name": "NVIDIA", "aliases": ["Nvidia", "Jensen Huang"], "domains": ["nvidia.com"]}
SMCI = {"ticker": "SMCI", "name": "Super Micro Computer", "aliases": ["Supermicro", "Super Micro"]}
CFG = {"primary_domains": ["sec.gov"], "wire_domains": ["businesswire.com"],
       "trusted_domains": ["reuters.com", "cnbc.com", "bloomberg.com", "bbc.co.uk"]}


def test_classify_tiers():
    assert news.classify("https://www.sec.gov/x", "", NVDA, CFG) == "primary"
    assert news.classify("https://blogs.nvidia.com/x", "", NVDA, CFG) == "primary"
    assert news.classify("https://www.reuters.com/tech/x", "", NVDA, CFG) == "trusted"
    assert news.classify("https://www.bbc.co.uk/news/x", "", NVDA, CFG) == "trusted"
    assert news.classify("https://www.msn.com/x", "", NVDA, CFG) == ""
    assert news.classify("https://reuters.com.evil.io/x", "", NVDA, CFG) == ""
    # a wire release counts only when it names the company
    assert news.classify("https://www.businesswire.com/x", "NVIDIA announces results", NVDA, CFG) == "primary"
    assert news.classify("https://www.businesswire.com/x", "Acme launches widget", NVDA, CFG) == ""


def test_mentions_needs_a_whole_word_and_upper_case_ticker():
    assert news.mentions("Supermicro shares jump", SMCI)
    assert news.mentions("Why SMCI fell today", SMCI)
    assert not news.mentions("smci", SMCI)
    assert not news.mentions("Supermicrocomputing", SMCI)


def test_registrable():
    assert news.registrable("www.bbc.co.uk".removeprefix("www.")) == "bbc.co.uk"
    assert news.registrable("markets.reuters.com") == "reuters.com"


def item(title, source, tier="trusted", t=1000.0):
    return Item(title, f"https://{source}/{abs(hash(title + source))}", source, "", t, tier)


def test_two_newsrooms_on_the_same_story_verify_it_one_does_not():
    a = item("Nvidia to buy chip startup Enfabrica for $900 million", "reuters.com")
    b = item("Nvidia agrees $900 million deal to buy Enfabrica", "cnbc.com", t=1100)
    c = item("Nvidia board faces scrutiny over CEO pay", "bloomberg.com", t=1200)
    groups = news.cluster([a, b, c], NVDA)
    assert len(groups) == 2
    deal = next(g for g in groups if a in g)
    assert b in deal and news.verified(deal)
    assert not news.verified(next(g for g in groups if c in g))


def test_same_outlet_twice_is_still_one_source():
    a = item("Nvidia to buy Enfabrica for $900 million", "reuters.com")
    b = item("Nvidia Enfabrica $900 million deal details", "reuters.com", t=1100)
    groups = news.cluster([a, b], NVDA)
    assert len(groups) == 1 and not news.verified(groups[0])


def test_original_source_alone_verifies():
    assert news.verified([item("NVIDIA filed an 8-K", "sec.gov", tier="primary")])


def test_parse_rss_and_atom():
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><item><title>NVIDIA Announces Results</title>
    <link>https://nvidianews.nvidia.com/news/q3</link><pubDate>Tue, 15 Dec 2026 18:56:08 GMT</pubDate>
    <description>&lt;p&gt;Revenue up&lt;/p&gt;</description></item></channel></rss>"""
    [e] = news.parse_feed(rss)
    assert e["title"] == "NVIDIA Announces Results" and e["snippet"] == "Revenue up" and e["published"] > 0
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>X</title>
    <link href="https://example.com/x"/><updated>2026-12-15T10:00:00Z</updated></entry></feed>"""
    [e] = news.parse_feed(atom)
    assert e["url"] == "https://example.com/x" and e["published"]


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, params=None, timeout=None, headers=None):
        payload = self.payload

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return payload
        return R()


def test_searx_keeps_only_trusted_https_results_about_the_company():
    client = FakeClient({"results": [
        {"url": "https://www.cnbc.com/a", "title": "Super Micro stock surges", "content": ""},
        {"url": "https://www.msn.com/b", "title": "Super Micro stock surges", "content": ""},
        {"url": "http://www.reuters.com/c", "title": "Super Micro stock surges", "content": ""},
        {"url": "https://www.reuters.com/d", "title": "Dell beats estimates", "content": ""},
    ]})
    items = news.from_searx(client, "http://x", SMCI, CFG)
    assert [i.url for i in items] == ["https://www.cnbc.com/a"]
    assert items[0].source == "cnbc.com" and items[0].tier == "trusted"


def test_sec_skipped_without_contact():
    assert news.from_sec(FakeClient({}), {**NVDA, "cik": 1045810}, {"sec_contact": ""}) == []

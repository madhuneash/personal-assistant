"""Collect news about a stock and keep only what comes from, or is confirmed by, trusted sources.

Sources:
  - the private SearXNG on this PC (news category): queries never go to a keyless third-party service
  - the company's own press-release feeds (original source)
  - SEC filings, when a contact is configured (original source)

A story is VERIFIED when an original source carries it, or when at least two different trusted newsrooms
report the same thing. Everything else waits (`pending_hours`) for a second source and is then dropped.
"""
from __future__ import annotations

import email.utils
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_FEED_BYTES = 2_000_000
STOP = set("""a an and are as at be by for from has have in into is it its of on or that the this to was were will with
after amid over new says said say stock stocks shares share inc corp co company report reports why what how""".split())


@dataclass
class Item:
    title: str
    url: str
    source: str  # registrable domain, e.g. reuters.com
    snippet: str = ""
    published: float | None = None  # unix time, when the source gives one
    tier: str = ""  # primary | trusted
    seen_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"title": self.title, "url": self.url, "source": self.source, "snippet": self.snippet,
                "published": self.published, "tier": self.tier, "seen_at": self.seen_at}

    @classmethod
    def from_dict(cls, d: dict) -> "Item":
        return cls(**{k: d.get(k) for k in ("title", "url", "source", "snippet", "published", "tier", "seen_at")})


def domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host


def registrable(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "ac", "gov") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _matches(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def base_ticker(stock: dict) -> str:
    """NVDA stays NVDA; BME.L (London) is written BME in the news."""
    return stock["ticker"].split(".")[0]


def mentions(text: str, stock: dict) -> bool:
    names = [stock["name"], base_ticker(stock), *stock.get("aliases", [])]
    for n in names:
        flags = 0 if len(n) <= 5 else re.IGNORECASE  # tickers and short names (Gap, Intel) must match case
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(n) + r"(?![A-Za-z0-9])", text, flags):
            return True
    return False


def classify(url: str, title: str, stock: dict, cfg: dict) -> str:
    """primary, trusted or '' (not trusted: dropped)."""
    host = domain(url)
    if _matches(host, stock.get("domains", [])) or _matches(host, cfg.get("primary_domains", [])):
        return "primary"
    if _matches(host, cfg.get("wire_domains", [])):
        return "primary" if mentions(title, stock) else ""
    if _matches(host, cfg.get("trusted_domains", [])):
        return "trusted"
    return ""


def _date(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return email.utils.parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_feed(xml_text: str) -> list[dict]:
    """RSS 2.0 or Atom -> [{title, url, published, snippet}]."""
    root = ET.fromstring(xml_text)
    out = []
    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        get = {c.tag.rsplit("}", 1)[-1]: c for c in it}
        title = (get["title"].text or "").strip() if "title" in get else ""
        link = ""
        if "link" in get:
            link = (get["link"].text or get["link"].get("href") or "").strip()
        pub = None
        for k in ("pubDate", "published", "updated"):
            if k in get:
                pub = _date(get[k].text)
                break
        desc = ""
        for k in ("description", "summary"):
            if k in get and get[k].text:
                desc = re.sub(r"<[^>]+>", " ", get[k].text)
                desc = re.sub(r"\s+", " ", desc).strip()[:400]
                break
        if title and link:
            out.append({"title": title, "url": link, "published": pub, "snippet": desc})
    return out


def from_feeds(client, stock: dict, cfg: dict, max_age_h: float = 72) -> list[Item]:
    items = []
    cutoff = time.time() - max_age_h * 3600
    for url in stock.get("feeds", []):
        try:
            r = client.get(url, timeout=20)
            r.raise_for_status()
            entries = parse_feed(r.content[:MAX_FEED_BYTES].decode("utf-8", "replace"))
        except Exception as e:  # one broken feed must not stop the run
            print(f"  feed failed {domain(url)}: {type(e).__name__}")
            continue
        for e in entries:
            if e["published"] and e["published"] < cutoff:
                continue
            # the company's own feed is an original source even when it links to its blog on another host
            items.append(Item(e["title"], e["url"], registrable(domain(e["url"])) or domain(url), e["snippet"],
                              e["published"], "primary"))
    return items


def from_searx(client, base: str, stock: dict, cfg: dict) -> list[Item]:
    items, seen = [], set()
    for q in stock.get("queries") or [f'"{stock["name"]}"']:  # one search per stock keeps SearXNG unblocked
        try:
            r = client.get(f"{base}/search", params={"q": q, "categories": "news", "format": "json",  # no time_range: it drops Brave and most of Bing
                                                     "language": "en"}, timeout=30)
            r.raise_for_status()
            results = r.json().get("results", [])
        except Exception as e:
            print(f"  search failed for {stock['ticker']}: {type(e).__name__}")
            continue
        for res in results:
            url, title = res.get("url", ""), (res.get("title") or "").strip()
            if not url.startswith("https://") or url in seen:
                continue
            snippet = (res.get("content") or "").strip()[:400]
            if not mentions(f"{title} {snippet}", stock):
                continue
            tier = classify(url, title, stock, cfg)
            if not tier:
                continue
            seen.add(url)
            items.append(Item(title, url, registrable(domain(url)), snippet, _date(res.get("publishedDate")), tier))
    return items


GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"


class GdeltGate:
    """GDELT asks for at most one request every 5 seconds and refuses an address that asks more. This keeps a
    gap between requests and, after a refusal, leaves GDELT alone for `cooldown_s` (remembered across runs)."""

    def __init__(self, path, gap_s: float = 8, cooldown_s: float = 3 * 3600, sleep=time.sleep, clock=time.time):
        self.path, self.gap_s, self.cooldown_s, self.sleep, self.clock = path, gap_s, cooldown_s, sleep, clock
        self.last = 0.0
        try:
            import json
            self.until = float(json.loads(open(path, encoding="utf-8").read()).get("until", 0))
        except Exception:
            self.until = 0.0

    def open(self) -> bool:
        return self.clock() >= self.until

    def wait(self) -> None:
        gap = self.last + self.gap_s - self.clock()
        if gap > 0:
            self.sleep(gap)
        self.last = self.clock()

    def refused(self) -> None:
        import json
        self.until = self.clock() + self.cooldown_s
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"until": self.until}))
        except OSError:
            pass


def from_gdelt(client, stock: dict, cfg: dict, gate: GdeltGate, hours: int = 72) -> list[Item]:
    """Recent articles about the company from GDELT's global news index, kept only from trusted or the company's
    own sites (the same rule as every other source). Nothing when GDELT is cooling down or refuses."""
    if not cfg.get("gdelt", True) or not gate.open():
        return []
    terms = [stock["name"]] + list(stock.get("aliases", []))[:1]
    query = "(" + " OR ".join(f'"{t}"' for t in terms) + ")" if len(terms) > 1 else f'"{terms[0]}"'
    gate.wait()
    try:
        r = client.get(GDELT, params={"query": query, "mode": "artlist", "format": "json", "maxrecords": 75,
                                      "timespan": f"{hours}h", "sort": "datedesc"}, timeout=40)
        data = r.json() if r.text.strip().startswith("{") else None
    except Exception:
        data = None
    if data is None:  # "Please limit requests..." or no answer
        gate.refused()
        return []
    items, seen = [], set()
    for a in data.get("articles", []):
        url, title = a.get("url", ""), (a.get("title") or "").strip()
        if not url.startswith("https://") or url in seen or not mentions(title, stock):
            continue
        tier = classify(url, title, stock, cfg)
        if not tier:
            continue
        seen.add(url)
        items.append(Item(title, url, registrable(domain(url)), "", _gdelt_date(a.get("seendate")), tier))
    return items


def _gdelt_date(s: str | None) -> float | None:
    from datetime import datetime, timezone
    try:
        return datetime.strptime(s or "", "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


SEC_FORMS = {"8-K": "current report (major event)", "10-Q": "quarterly report", "10-K": "annual report",
             "6-K": "foreign issuer report", "SC 13D": "major shareholder stake", "SC 13G": "major shareholder stake",
             "S-1": "share registration", "S-3": "share registration", "424B5": "share offering prospectus"}


def from_sec(client, stock: dict, cfg: dict, max_age_h: float = 72) -> list[Item]:
    contact = (cfg.get("sec_contact") or "").strip()
    if not contact or not stock.get("cik"):
        return []
    cik = f"{int(stock['cik']):010d}"
    try:
        r = client.get(f"https://data.sec.gov/submissions/CIK{cik}.json", timeout=20,
                       headers={"User-Agent": contact})
        r.raise_for_status()
        recent = r.json()["filings"]["recent"]
    except Exception as e:
        print(f"  SEC failed for {stock['ticker']}: {type(e).__name__}")
        return []
    items, cutoff = [], time.time() - max_age_h * 3600
    for form, acc, doc, when, desc in zip(recent["form"], recent["accessionNumber"], recent["primaryDocument"],
                                          recent["acceptanceDateTime"], recent.get("primaryDocDescription", [])):
        if form not in SEC_FORMS:
            continue
        ts = _date(when)
        if ts and ts < cutoff:
            break  # newest first
        url = f"https://www.sec.gov/Archives/edgar/data/{int(stock['cik'])}/{acc.replace('-', '')}/{doc}"
        title = f"{stock['name']} filed a {form} ({SEC_FORMS[form]})" + (f": {desc}" if desc else "")
        items.append(Item(title, url, "sec.gov", "", ts, "primary"))
    return items


def words(text: str, stock: dict) -> set[str]:
    drop = {w.lower() for n in [stock["name"], base_ticker(stock), *stock.get("aliases", [])] for w in n.split()}
    return {w for w in re.findall(r"[a-z0-9$%.]+", text.lower()) if len(w) > 2 and w not in STOP and w not in drop}


def similar(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def cluster(items: list[Item], stock: dict, threshold: float = 0.2) -> list[list[Item]]:
    """Group headlines that tell the same story (shared distinctive words), greedily, oldest first."""
    groups: list[tuple[set[str], list[Item]]] = []
    for it in sorted(items, key=lambda i: i.published or i.seen_at):
        w = words(f"{it.title} {it.snippet[:150]}", stock)
        best, best_s = None, threshold
        for g in groups:
            s = max(similar(w, words(f"{x.title} {x.snippet[:150]}", stock)) for x in g[1])
            if s >= best_s:
                best, best_s = g, s
        if best is None:
            groups.append((w, [it]))
        else:
            best[1].append(it)
            best[0].update(w)
    return [g[1] for g in groups]


def verified(group: list[Item]) -> bool:
    if any(i.tier == "primary" for i in group):
        return True
    return len({i.source for i in group if i.tier == "trusted"}) >= 2


def key(group: list[Item]) -> str:
    """Stable id for a story: the earliest URL in it."""
    first = min(group, key=lambda i: (i.published or i.seen_at, i.url))
    return hashlib.sha256(first.url.encode()).hexdigest()[:16]

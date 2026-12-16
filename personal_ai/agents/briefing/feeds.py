"""Fetch and parse RSS 2.0 / Atom feeds with the standard library (no extra dependencies)."""
from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

USER_AGENT = "personal-ai-digest/0.1 (rss reader)"
MAX_BYTES = 5_000_000
TIMEOUT_S = 20
ATOM = "{http://www.w3.org/2005/Atom}"
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


@dataclass
class Feed:
    name: str
    url: str


@dataclass
class Article:
    url: str
    title: str
    source: str
    published_at: datetime | None
    summary: str


@dataclass
class FeedResult:
    feed: Feed
    articles: list[Article]
    error: str | None = None


def google_news_feed(query: str, days: int = 1, label: str | None = None) -> Feed:
    q = urllib.parse.quote_plus(f"{query} when:{days}d")
    return Feed(name=f"Google News: {label or query}",
                url=f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en")


def clean_text(value: str | None, limit: int = 600) -> str:
    text = _WS.sub(" ", html.unescape(_TAGS.sub(" ", value or ""))).strip()
    return text[:limit]


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)          # RSS: RFC 822
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))  # Atom: RFC 3339
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_feed(xml_bytes: bytes, feed: Feed) -> list[Article]:
    root = ET.fromstring(xml_bytes)
    articles: list[Article] = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = next((l.get("href") for l in e.findall(f"{ATOM}link")
                         if l.get("rel", "alternate") == "alternate" and l.get("href")), None)
            title = clean_text(e.findtext(f"{ATOM}title"), 300)
            if link and title:
                articles.append(Article(
                    url=link.strip(), title=title, source=feed.name,
                    published_at=_date(e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")),
                    summary=clean_text(e.findtext(f"{ATOM}summary") or e.findtext(f"{ATOM}content"))))
        return articles
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        title = clean_text(item.findtext("title"), 300)
        if not (link.startswith("http") and title):
            continue
        source = (item.findtext("source") or "").strip() or feed.name   # Google News names the publisher
        articles.append(Article(url=link, title=title, source=source,
                                published_at=_date(item.findtext("pubDate")),
                                summary=clean_text(item.findtext("description"))))
    return articles


def fetch_feed(feed: Feed) -> FeedResult:
    try:
        req = urllib.request.Request(feed.url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = resp.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return FeedResult(feed, [], "feed larger than 5 MB - skipped")
        return FeedResult(feed, parse_feed(data, feed))
    except Exception as exc:  # one bad feed must not stop the digest
        return FeedResult(feed, [], f"{type(exc).__name__}: {exc}"[:300])


def fetch_all(feeds: list[Feed], workers: int = 8) -> list[FeedResult]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fetch_feed, feeds))

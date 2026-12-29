"""Looking something up on demand: one question, a few results with their addresses.

With SERPAPI_API_KEY set the results are Google's. Without it: Wikipedia, plus the news services the routines use.
Only titles and short descriptions are read, never whole pages. The words searched for go to those services.
Results are in the shape of news articles, so the gateway's cache, daily limits and fallback work for them too.
"""
from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from ..agents.briefing.feeds import clean_text
from .gateway import NoProviderAvailable, fetch
from .providers import Http, ProviderError, http_get_json

WAIT = 8      # seconds: somebody is waiting for the answer
MOST = 6


def _site(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


class GoogleSearch:
    """Google's results through SerpApi. Each search costs one of the plan's credits."""
    name, label, kind, daily_limit, ttl_minutes = "serpapi_web", "Google", "web", 50, 60

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def fetch(self, request: dict) -> dict:
        data = self._http("https://serpapi.com/search.json", {"engine": "google", "q": request["query"], "hl": "en", "num": 8,
                                                              "api_key": self.api_key}, timeout=WAIT)
        if data.get("error"):
            if "hasn't returned any results" in str(data["error"]):
                return {"articles": []}
            raise ProviderError(str(data["error"]).replace(self.api_key, "…")[:300])
        out, box = [], data.get("answer_box") or {}
        short = box.get("answer") or box.get("snippet") or box.get("result")
        if short and box.get("link"):
            out.append({"title": box.get("title") or request["query"], "url": box["link"], "summary": str(short)})
        out += [{"title": r["title"], "url": r["link"], "summary": r.get("snippet") or "", "published_at": r.get("date")}
                for r in data.get("organic_results") or [] if r.get("title") and r.get("link")]
        return {"articles": [{**a, "title": clean_text(a["title"], 200), "summary": clean_text(a["summary"], 500), "source": _site(a["url"])}
                             for a in out]}


class Wikipedia:
    """The start of the best matching articles. No key."""
    name, label, kind, daily_limit, ttl_minutes = "wikipedia", "Wikipedia", "web", 2000, 1440

    def __init__(self, http: Http = http_get_json):
        self._http = http

    def available(self) -> bool:
        return True

    def fetch(self, request: dict) -> dict:
        data = self._http("https://en.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "generator": "search", "gsrsearch": request["query"], "gsrlimit": 3,
            "prop": "extracts", "exintro": 1, "explaintext": 1, "exlimit": 3, "exchars": 700}, timeout=WAIT)
        pages = sorted(((data.get("query") or {}).get("pages") or {}).values(), key=lambda p: p.get("index", 99))
        return {"articles": [{"title": p["title"], "url": "https://en.wikipedia.org/wiki/" + quote(p["title"].replace(" ", "_")),
                              "source": "Wikipedia", "summary": clean_text(p.get("extract"), 700)} for p in pages if p.get("extract")]}


def look_up(conn, providers, query: str) -> list[dict]:
    """The best few results: [{"title", "url", "source", "published_at", "summary"}]. Empty when nothing was found."""
    query = " ".join(query.split())[:200]
    results, failed = [], []

    def add(chain, request, most):
        try:
            found = fetch(conn, chain, request)
            results.extend(found.data["articles"][:most])
            return found.provider
        except NoProviderAvailable as e:
            failed.append(e)

    if add(providers("web"), {"query": query}, MOST) != GoogleSearch.name:
        add(providers("news"), {"topics": [query], "language": "en", "country": "", "max_items": 4, "window": "14d"}, 4)
    if not results and len(failed) == 2:
        raise failed[0]
    seen: set = set()
    return [r for r in results if re.match(r"https?://", r.get("url") or "") and not (r["url"] in seen or seen.add(r["url"]))][:MOST + 1]

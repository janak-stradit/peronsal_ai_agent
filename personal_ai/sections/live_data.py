"""Looked up while somebody is talking: a video to play, a share price, cricket scores, films.

Each needs its own free key; without one it is left out of the chain. Results are remembered for a while, and the daily limits
stay just under what the free plans allow. The words looked for go to those services, and nothing else about the person.
"""
from __future__ import annotations

import re
import time

from ..agents.briefing.feeds import clean_text
from .providers import Http, ProviderError, http_get_json

WAIT = 8        # seconds: somebody is waiting for the answer
_VIDEO = re.compile(r"[\w-]{11}")


def _number(value) -> float | None:
    try:
        return float(str(value).rstrip("%"))
    except ValueError:
        return None


class YouTube:
    """Search with the YouTube Data API. A free key allows 100 searches a day."""
    name, label, kind, daily_limit, ttl_minutes = "youtube", "YouTube", "video", 95, 1440

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def fetch(self, request: dict) -> dict:
        try:
            data = self._http("https://www.googleapis.com/youtube/v3/search", {
                "part": "snippet", "type": "video", "videoEmbeddable": "true", "safeSearch": "moderate", "maxResults": 6,
                "q": request["query"], "key": self.api_key}, timeout=WAIT)
        except ProviderError as e:
            raise ProviderError(str(e).replace(self.api_key, "…")) from None
        out = []
        for item in data.get("items") or []:
            id_, about = str((item.get("id") or {}).get("videoId") or ""), item.get("snippet") or {}
            if _VIDEO.fullmatch(id_) and about.get("title") and about.get("liveBroadcastContent") != "upcoming":
                out.append({"id": id_, "title": clean_text(about["title"], 120), "by": clean_text(about.get("channelTitle"), 60)})
        return {"videos": out}


class AlphaVantage:
    """Share prices. The free key allows 25 requests a day and gives the price at the end of the last trading day."""
    name, label, kind, daily_limit, ttl_minutes = "alphavantage", "Alpha Vantage", "shares", 12, 60    # a look-up can take two requests

    def __init__(self, api_key: str, http: Http = http_get_json, sleep=time.sleep):
        self.api_key, self._http, self._sleep = api_key, http, sleep

    def available(self) -> bool:
        return bool(self.api_key)

    def _ask(self, **params) -> dict:
        try:
            data = self._http("https://www.alphavantage.co/query", {**params, "apikey": self.api_key}, timeout=WAIT)
        except ProviderError as e:
            raise ProviderError(str(e).replace(self.api_key, "…")) from None
        problem = data.get("Information") or data.get("Note") or data.get("Error Message")
        if problem and "Error Message" not in data:      # an unknown symbol is no reason to give up
            raise ProviderError(str(problem).replace(self.api_key, "…")[:300])
        return data

    def _quote(self, symbol: str) -> dict | None:
        q = self._ask(function="GLOBAL_QUOTE", symbol=symbol).get("Global Quote") or {}
        price = _number(q.get("05. price"))
        return None if price is None else {
            "symbol": str(q.get("01. symbol") or symbol)[:20], "price": price, "change": _number(q.get("09. change")),
            "percent": _number(q.get("10. change percent")), "day": str(q.get("07. latest trading day") or "")[:10]}

    def fetch(self, request: dict) -> dict:
        name, symbol = request["name"], request.get("symbol") or ""
        found = self._quote(symbol) if symbol else None
        currency = "INR" if symbol.upper().endswith((".BSE", ".NSE")) else ""
        if not found:
            if symbol:
                self._sleep(1.1)        # the free plan refuses requests that come right after each other
            best = next(iter(self._ask(function="SYMBOL_SEARCH", keywords=name).get("bestMatches") or []), None)
            if not best:
                return {"shares": []}
            self._sleep(1.1)
            found = self._quote(best["1. symbol"])
            name, currency = clean_text(best.get("2. name"), 60) or name, str(best.get("8. currency") or "")[:5]
        return {"shares": [{"name": name, "currency": currency, **found}] if found else []}


class CricketData:
    """Current matches from CricketData.org. The free key allows 100 requests a day."""
    name, label, kind, daily_limit, ttl_minutes = "cricketdata", "CricketData.org", "cricket", 48, 5    # a look-up takes two requests

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def _page(self, offset: int) -> dict:
        try:
            data = self._http("https://api.cricapi.com/v1/currentMatches", {"apikey": self.api_key, "offset": offset}, timeout=WAIT)
        except ProviderError as e:
            raise ProviderError(str(e).replace(self.api_key, "…")) from None
        if data.get("status") != "success":
            raise ProviderError(str(data.get("reason") or "no reason given").replace(self.api_key, "…")[:300])
        return data

    def fetch(self, request: dict) -> dict:
        first = self._page(0)
        rows, total = first.get("data") or [], (first.get("info") or {}).get("totalRows") or 0
        if rows and total > len(rows):
            try:
                rows = rows + (self._page(len(rows)).get("data") or [])
            except ProviderError:
                pass                    # the first ones are better than nothing
        out = []
        for m in rows:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            innings = [f"{_innings(s.get('inning'))}: {s.get('r')}/{s.get('w')} ({s.get('o')} overs)"
                       for s in m.get("score") or [] if isinstance(s, dict) and s.get("r") is not None]
            out.append({"title": clean_text(m["name"], 140), "teams": [clean_text(t, 60) for t in m.get("teams") or []][:2], "status": clean_text(m.get("status"), 140), "innings": innings[-4:],
                        "live": bool(m.get("matchStarted")) and not m.get("matchEnded")})
        return {"matches": out}


def _innings(name) -> str:
    """"Nepal,Oman Inning 1" is how the service sometimes names Nepal's innings."""
    name = clean_text(name, 120)
    if "," in name:
        name = name.split(",")[0] + (re.search(r" Inning \d+$", name) or [""])[0]
    return name[:1].upper() + name[1:]


def matches_of(matches: list[dict], team: str) -> list[dict]:
    """Those of one team, or all; the ones being played come first."""
    words = team.lower().split()
    return sorted((m for m in matches if all(w in " / ".join(m.get("teams") or [m["title"]]).lower().replace("/", " ").split() for w in words)), key=lambda m: not m["live"])


class Movies:
    """Films and series from The Movie Database (TMDB), with where to watch them from JustWatch. Free for personal use."""
    name, label, kind, daily_limit, ttl_minutes = "tmdb", "TMDB", "movies", 1000, 720
    MOST = 3

    def __init__(self, token: str, http: Http = http_get_json):
        self.token, self._http = token, http

    def available(self) -> bool:
        return bool(self.token)

    def _get(self, path: str, **params) -> dict:
        long = len(self.token) > 40             # the "read access token"; the short one is the "API key"
        try:
            return self._http("https://api.themoviedb.org/3" + path, {**params, **({} if long else {"api_key": self.token})},
                              headers={"Authorization": f"Bearer {self.token}"} if long else {}, timeout=WAIT)
        except ProviderError as e:
            raise ProviderError(str(e).replace(self.token, "…")) from None

    def fetch(self, request: dict) -> dict:
        name, region = request.get("name") or "", request["region"]
        found = self._get("/search/multi", query=name) if name else self._get("/movie/now_playing", region=region)
        out = []
        for r in found.get("results") or []:
            kind = r.get("media_type") or "movie"
            title = clean_text(r.get("title") or r.get("name"), 100)
            if kind not in ("movie", "tv") or not title or not isinstance(r.get("id"), int):
                continue
            out.append({"id": r["id"], "kind": kind, "title": title, "year": str(r.get("release_date") or r.get("first_air_date") or "")[:4],
                        "rating": round(r["vote_average"], 1) if r.get("vote_average") and (r.get("vote_count") or 0) >= 20 else None,
                        "about": clean_text(r.get("overview"), 300), "where": []})
            if len(out) == (self.MOST if name else 6):
                break
        if name and out:                        # only the best match, so that a question takes two requests
            try:
                shops = (self._get(f"/{out[0]['kind']}/{out[0]['id']}/watch/providers").get("results") or {}).get(region) or {}
                out[0]["where"] = [clean_text(p.get("provider_name"), 40) for p in shops.get("flatrate") or []][:5]
                out[0]["buy"] = [clean_text(p.get("provider_name"), 40) for p in (shops.get("rent") or []) + (shops.get("buy") or [])][:8]
                out[0]["buy"] = list(dict.fromkeys(out[0]["buy"]))[:4]
            except ProviderError:
                out[0]["where"] = None          # not known, which isn't the same as nowhere
        return {"movies": out}

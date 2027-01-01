"""Data providers for sections. Each one turns a normalised request into normalised data.

News request:    {"topics": [...], "language": "en", "country": "in" | "", "max_items": 8}
News data:       {"articles": [{"title", "url", "source", "published_at", "summary"}]}
Weather request: {"latitude", "longitude", "units": "metric" | "imperial"}
Weather data:    {"current": {...}, "daily": [{...}], "units": {...}}

Providers raise ProviderError; the gateway then tries the next provider in the chain.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ..agents.briefing.feeds import clean_text, fetch_feed, Feed

USER_AGENT = "personal-ai/0.1"
TIMEOUT_S = 40


class ProviderError(RuntimeError):
    pass


def http_get_json(url: str, params: dict | None = None, headers: dict | None = None,
                  timeout: float = TIMEOUT_S) -> Any:
    if params:
        url = f"{url}?{urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, '')})}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                               **(headers or {})})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            raise ProviderError(f"HTTP {e.code}: {body}") from None
        except TimeoutError as e:
            if attempt == 0:
                continue
            raise ProviderError(f"{type(e).__name__}: {e}"[:300]) from None
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            raise ProviderError(f"{type(e).__name__}: {e}"[:300]) from None


Http = Callable[..., Any]


# ============================================================================ news

def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _dedupe(articles: list[dict], limit: int) -> list[dict]:
    seen_url, seen_title, out = set(), set(), []
    for a in sorted(articles, key=lambda a: a.get("published_at") or "", reverse=True):
        title_key = a["title"].lower()[:80]
        if a["url"] in seen_url or title_key in seen_title:
            continue
        seen_url.add(a["url"])
        seen_title.add(title_key)
        out.append(a)
    return out[:limit]


class GoogleNewsRSS:
    """Google News RSS search: no key. Personal, non-commercial use."""
    name, label, kind, daily_limit, ttl_minutes = "google_news_rss", "Google News RSS", "news", 2000, 15

    def __init__(self, fetch: Callable[[Feed], Any] = fetch_feed):
        self._fetch = fetch

    def available(self) -> bool:
        return True

    def fetch(self, request: dict) -> dict:
        lang = request.get("language") or "en"
        country = (request.get("country") or "US").upper()
        window = request.get("window") or "2d"
        articles, errors = [], []
        per_topic = max(6, request.get("max_items", 3) * 3)
        for topic in request["topics"]:
            q = urllib.parse.quote_plus(f"{topic} when:{window}")
            feed = Feed(name=f"Google News: {topic}",
                        url=f"https://news.google.com/rss/search?q={q}&hl={lang}-{country}&gl={country}&ceid={country}:{lang}")
            result = self._fetch(feed)
            if result.error:
                errors.append(f"{topic}: {result.error}")
                continue
            found = []
            for a in result.articles:
                title = a.title
                if a.source and title.endswith(f" - {a.source}"):  # Google appends the publisher
                    title = title[: -len(a.source) - 3]
                found.append({"title": title, "url": a.url, "source": a.source, "topic": topic,
                              "published_at": _iso(a.published_at), "summary": ""})
            articles += _dedupe(found, per_topic)  # each topic keeps its own newest candidates
        if not articles and errors:
            raise ProviderError("; ".join(errors)[:300])
        return {"articles": _dedupe(articles, per_topic * len(request["topics"]))}


class GNews:
    name, label, kind, daily_limit, ttl_minutes = "gnews", "GNews", "news", 100, 15

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def fetch(self, request: dict) -> dict:
        query = " OR ".join(f'"{t}"' for t in request["topics"])
        data = self._http("https://gnews.io/api/v4/search", {
            "q": query, "lang": request.get("language") or "en", "country": request.get("country") or None,
            "max": min(100, request.get("max_items", 7) * 2 * len(request["topics"])), "sortby": "publishedAt", "apikey": self.api_key})
        return {"articles": _dedupe([
            {"title": clean_text(a.get("title"), 300), "url": a["url"], "source": (a.get("source") or {}).get("name", ""),
             "published_at": a.get("publishedAt"), "summary": clean_text(a.get("description"), 400)}
            for a in data.get("articles", []) if a.get("url") and a.get("title")], 100)}


class NewsAPI:
    name, label, kind, daily_limit, ttl_minutes = "newsapi", "NewsAPI.org", "news", 100, 15

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def fetch(self, request: dict) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S")
        data = self._http("https://newsapi.org/v2/everything", {
            "q": " OR ".join(f'"{t}"' for t in request["topics"]), "language": request.get("language") or "en",
            "from": since, "sortBy": "publishedAt", "pageSize": min(100, request.get("max_items", 7) * 3 * len(request["topics"]))},
            headers={"X-Api-Key": self.api_key})
        if data.get("status") == "error":
            raise ProviderError(f"{data.get('code')}: {data.get('message')}"[:300])
        return {"articles": _dedupe([
            {"title": clean_text(a.get("title"), 300), "url": a["url"], "source": (a.get("source") or {}).get("name", ""),
             "published_at": a.get("publishedAt"), "summary": clean_text(a.get("description"), 400)}
            for a in data.get("articles", []) if a.get("url") and a.get("title") and a.get("title") != "[Removed]"], 100)}


# ============================================================================ weather

WMO = {0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Freezing fog",
       51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
       71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Rain showers",
       81: "Rain showers", 82: "Violent rain showers", 85: "Snow showers", 86: "Heavy snow showers",
       95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail"}

UNITS = {"metric": {"temp": "°C", "wind": "km/h", "precip": "mm"},
         "imperial": {"temp": "°F", "wind": "mph", "precip": "in"}}


def _place_label(r: dict) -> str:
    """Format 'Area, District/City, State, Country' without duplicate parts."""
    parts: list[str] = []
    for key in ("name", "admin3", "admin2", "admin1", "country"):
        val = (r.get(key) or "").strip()
        if val and val.lower() not in {p.lower() for p in parts}:
            parts.append(val)
    return ", ".join(parts)


def _nominatim_label(item: dict) -> str:
    addr = item.get("address") or {}
    parts: list[str] = []
    head = (item.get("name") or (item.get("display_name") or "").split(",")[0]).strip()
    city = (addr.get("city") or addr.get("town") or addr.get("village") or addr.get("county") or "").strip()
    for val in (head, addr.get("suburb") or "", city, addr.get("state") or "", addr.get("country") or ""):
        v = val.strip()
        if v and v.lower() not in {p.lower() for p in parts}:
            parts.append(v)
    return ", ".join(parts)


def _nominatim_search(q: str, count: int, http: Http) -> list[dict]:
    try:
        items = http("https://nominatim.openstreetmap.org/search",
                     {"q": q, "format": "jsonv2", "addressdetails": 1, "limit": count})
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        label = _nominatim_label(it)
        if not label or "lat" not in it or "lon" not in it:
            continue
        addr = it.get("address") or {}
        out.append({"label": label, "name": label,
                    "latitude": round(float(it["lat"]), 4), "longitude": round(float(it["lon"]), 4),
                    "timezone": "UTC", "country_code": (addr.get("country_code") or "").lower(),
                    "admin1": addr.get("state") or "", "country": addr.get("country") or ""})
    return out


def geocode_search(name: str, count: int = 8, http: Http = http_get_json) -> list[dict]:
    """Return matching places (area, city/district, state, country) from Open-Meteo, with Nominatim fallback."""
    q = (name or "").strip()
    if len(q) < 2:
        return []
    data = http("https://geocoding-api.open-meteo.com/v1/search",
                {"name": q, "count": max(count, 10), "language": "en", "format": "json"})
    raw = sorted(data.get("results") or [], key=lambda r: r.get("population") or 0, reverse=True)
    out, seen = [], set()
    for r in raw:
        label = _place_label(r)
        if label and label.lower() not in seen:
            seen.add(label.lower())
            out.append({"label": label, "name": r.get("name") or "", "admin1": r.get("admin1") or "",
                        "country": r.get("country") or ""})
            if len(out) >= count:
                break
    if len(out) < 2:
        for it in _nominatim_search(q, count, http):
            if it["label"].lower() not in seen:
                seen.add(it["label"].lower())
                out.append({"label": it["label"], "name": it["name"], "admin1": it["admin1"], "country": it["country"]})
                if len(out) >= count:
                    break
    return out


def reverse_geocode(latitude: float, longitude: float, http: Http = http_get_json) -> str | None:
    """"City, State, Country" for a position (Nominatim), or None where there is no town, such as at sea."""
    data = http("https://nominatim.openstreetmap.org/reverse",
                {"lat": round(latitude, 2), "lon": round(longitude, 2), "format": "jsonv2", "zoom": 10,
                 "addressdetails": 1, "accept-language": "en"})
    addr = (data.get("address") or {}) if isinstance(data, dict) else {}
    city = next((addr[k] for k in ("city", "town", "village", "municipality", "county") if addr.get(k)), None)
    if not city:
        return None
    return ", ".join(dict.fromkeys(p for p in (city, addr.get("state"), addr.get("country")) if p))


def geocode(name: str, http: Http = http_get_json) -> dict | None:
    """Best match for a place name (Open-Meteo primary, Nominatim fallback)."""
    q = (name or "").strip()
    if len(q) < 2:
        return None
    data = http("https://geocoding-api.open-meteo.com/v1/search",
                {"name": q, "count": 1, "language": "en", "format": "json"})
    results = data.get("results") or []
    r = results[0] if results else None
    if r is None and "," in q:
        parts = [p.strip().lower() for p in q.split(",") if p.strip()]
        cand = http("https://geocoding-api.open-meteo.com/v1/search",
                    {"name": parts[0], "count": 10, "language": "en", "format": "json"}).get("results") or []
        for item in cand:
            lbl = _place_label(item).lower()
            if lbl == q.lower() or all(p in lbl for p in parts[1:]):
                r = item
                break
    if r is None:
        nom = _nominatim_search(q, 1, http)
        if nom:
            n = nom[0]
            return {"name": n["label"], "latitude": n["latitude"], "longitude": n["longitude"],
                    "timezone": "UTC", "country_code": n["country_code"]}
        return None
    label = _place_label(r)
    return {"name": label, "latitude": round(float(r["latitude"]), 4), "longitude": round(float(r["longitude"]), 4),
            "timezone": r.get("timezone") or "UTC", "country_code": (r.get("country_code") or "").lower()}


class OpenMeteo:
    """Open-Meteo forecast: no key, non-commercial use (commercial plans from about $29/month)."""
    name, label, kind, daily_limit, ttl_minutes = "open_meteo", "Open-Meteo", "weather", 10000, 30

    def __init__(self, http: Http = http_get_json):
        self._http = http

    def available(self) -> bool:
        return True

    def fetch(self, request: dict) -> dict:
        imperial = request.get("units") == "imperial"
        data = self._http("https://api.open-meteo.com/v1/forecast", {
            "latitude": request["latitude"], "longitude": request["longitude"], "timezone": "auto", "forecast_days": 7,
            "hourly": "temperature_2m,precipitation_probability,weather_code", "forecast_hours": 30,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                     "precipitation_sum,uv_index_max,wind_speed_10m_max,sunrise,sunset",
            "temperature_unit": "fahrenheit" if imperial else None, "wind_speed_unit": "mph" if imperial else None,
            "precipitation_unit": "inch" if imperial else None})
        cur, d = data.get("current") or {}, data.get("daily") or {}
        if not cur or not d.get("time"):
            raise ProviderError("Open-Meteo returned no forecast")
        daily = []
        for i, day in enumerate(d["time"]):
            pick = lambda k: (d.get(k) or [None] * len(d["time"]))[i]  # noqa: E731
            daily.append({"date": day, "condition": WMO.get(pick("weather_code"), "Unknown"),
                          "temp_max": pick("temperature_2m_max"), "temp_min": pick("temperature_2m_min"),
                          "precip_chance": pick("precipitation_probability_max"), "precip": pick("precipitation_sum"),
                          "uv_max": pick("uv_index_max"), "wind_max": pick("wind_speed_10m_max"),
                          "sunrise": (pick("sunrise") or "")[-5:], "sunset": (pick("sunset") or "")[-5:]})
        h = data.get("hourly") or {}
        now_hour = (cur.get("time") or "")[:13]
        hourly = [{"time": t, "temp": temp, "precip_chance": chance, "condition": WMO.get(code, "Unknown")}
                  for t, temp, chance, code in zip(h.get("time") or [], h.get("temperature_2m") or [],
                                                    h.get("precipitation_probability") or [], h.get("weather_code") or [])
                  if t[:13] >= now_hour][:24]
        return {"hourly": hourly, "current": {"time": cur.get("time"), "temp": cur.get("temperature_2m"),
                            "feels_like": cur.get("apparent_temperature"), "humidity": cur.get("relative_humidity_2m"),
                            "wind": cur.get("wind_speed_10m"), "precip": cur.get("precipitation"),
                            "condition": WMO.get(cur.get("weather_code"), "Unknown")},
                "daily": daily, "units": UNITS["imperial" if imperial else "metric"], "alerts": []}


class WeatherAPICom:
    name, label, kind, daily_limit, ttl_minutes = "weatherapi", "WeatherAPI.com", "weather", 3000, 30

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return bool(self.api_key)

    def fetch(self, request: dict) -> dict:
        imperial = request.get("units") == "imperial"
        data = self._http("https://api.weatherapi.com/v1/forecast.json", {
            "key": self.api_key, "q": f"{request['latitude']},{request['longitude']}", "days": 7, "alerts": "yes",
            "aqi": "no"})
        if "error" in data:
            raise ProviderError(str(data["error"].get("message"))[:300])
        cur = data["current"]
        t = "f" if imperial else "c"
        wind = "mph" if imperial else "kph"
        pr = "in" if imperial else "mm"
        daily = [{"date": f["date"], "condition": f["day"]["condition"]["text"],
                  "temp_max": f["day"][f"maxtemp_{t}"], "temp_min": f["day"][f"mintemp_{t}"],
                  "precip_chance": f["day"].get("daily_chance_of_rain"), "precip": f["day"].get(f"totalprecip_{pr}"),
                  "uv_max": f["day"].get("uv"), "wind_max": f["day"].get(f"maxwind_{wind}"),
                  "sunrise": f.get("astro", {}).get("sunrise"), "sunset": f.get("astro", {}).get("sunset")}
                 for f in data["forecast"]["forecastday"]]
        alerts = [a.get("headline") or a.get("event") for a in (data.get("alerts") or {}).get("alert", [])]
        now_hour = (cur.get("last_updated") or "")[:13]
        hourly = [{"time": hr["time"].replace(" ", "T"), "temp": hr.get(f"temp_{t}"),
                   "precip_chance": hr.get("chance_of_rain"), "condition": (hr.get("condition") or {}).get("text")}
                  for f in data["forecast"]["forecastday"] for hr in f.get("hour", [])
                  if hr.get("time", "")[:13] >= now_hour][:24]
        return {"hourly": hourly, "current": {"time": cur.get("last_updated"), "temp": cur.get(f"temp_{t}"),
                            "feels_like": cur.get(f"feelslike_{t}"), "humidity": cur.get("humidity"),
                            "wind": cur.get(f"wind_{wind}"), "precip": cur.get(f"precip_{pr}"),
                            "condition": cur.get("condition", {}).get("text")},
                "daily": daily, "units": UNITS["imperial" if imperial else "metric"],
                "alerts": [a for a in alerts if a][:5]}


# ============================================================================ events

class Ticketmaster:
    """Ticketmaster Discovery API: free key, 5,000 calls a day. Events within a radius of a point."""
    name, label, kind, daily_limit, ttl_minutes = "ticketmaster", "Ticketmaster", "events", 4500, 60

    def __init__(self, api_key: str, http: Http = http_get_json):
        self.api_key, self._http = api_key, http

    def available(self) -> bool:
        return True  # without a key, fetch says what to set instead of "no provider"

    @staticmethod
    def _image(images: list) -> str:
        wide = [i for i in images or [] if i.get("ratio") == "16_9" and i.get("url")]
        pool = sorted(wide or [i for i in images or [] if i.get("url")], key=lambda i: abs((i.get("width") or 0) - 640))
        return pool[0]["url"] if pool else ""

    def fetch(self, request: dict) -> dict:
        if not self.api_key:
            raise ProviderError("TICKETMASTER_API_KEY is not set in .env (free key: developer.ticketmaster.com); "
                                "for India add SERPAPI_API_KEY (serpapi.com)")
        start = datetime.now(timezone.utc).replace(microsecond=0)
        end = start + timedelta(days=int(request.get("days", 7)))
        data = self._http("https://app.ticketmaster.com/discovery/v2/events.json", {
            "apikey": self.api_key, "latlong": f"{request['latitude']},{request['longitude']}",
            "radius": request.get("radius", 10), "unit": "miles", "sort": "date,asc", "size": 100,
            "startDateTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "endDateTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "classificationName": ",".join(request.get("categories") or []) or None,
            "keyword": request.get("keyword") or None, "locale": "*"})
        if data.get("fault"):
            raise ProviderError(str(data["fault"].get("faultstring"))[:300])
        events, seen = [], set()
        for ev in (data.get("_embedded") or {}).get("events", []):
            start_info = (ev.get("dates") or {}).get("start") or {}
            venue = ((ev.get("_embedded") or {}).get("venues") or [{}])[0]
            cls = (ev.get("classifications") or [{}])[0]
            price = (ev.get("priceRanges") or [{}])[0]
            key = (ev.get("name", "").lower(), start_info.get("localDate"), venue.get("name"))
            if not ev.get("url") or key in seen:  # one row per show, not per ticket type
                continue
            seen.add(key)
            events.append({
                "id": ev.get("id"), "name": clean_text(ev.get("name"), 200), "url": ev["url"],
                "date": start_info.get("localDate"), "time": (start_info.get("localTime") or "")[:5],
                "status": ((ev.get("dates") or {}).get("status") or {}).get("code"),
                "category": (cls.get("segment") or {}).get("name") or "",
                "genre": (cls.get("genre") or {}).get("name") or "",
                "venue": venue.get("name") or "", "city": (venue.get("city") or {}).get("name") or "",
                "distance": venue.get("distance"), "price_min": price.get("min"), "price_max": price.get("max"),
                "currency": price.get("currency"), "image": self._image(ev.get("images"))})
        return {"events": events}


class GoogleEventsSerpApi:
    """Google Events through SerpApi: the events Google shows for "events in <city>". Good coverage in India.
    Searches by city, so there is no exact radius or distance. Each page of results costs one search credit."""
    name, label, kind, daily_limit, ttl_minutes = "serpapi_events", "Google Events", "events", 20, 360
    MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                          "dec"], 1)}

    def __init__(self, api_key: str, http: Http = http_get_json, today=None):
        self.api_key, self._http, self._today = api_key, http, today

    def available(self) -> bool:
        return bool(self.api_key)

    def _date(self, start_date: str | None):
        """'Dec 19' -> date in the coming year (Google leaves the year out)."""
        import re as _re
        from datetime import date as _date
        m = _re.match(r"([A-Za-z]{3})\w*\s+(\d{1,2})", start_date or "")
        if not m or m.group(1).lower() not in self.MONTHS:
            return None
        today = self._today or datetime.now().date()
        try:
            d = _date(today.year, self.MONTHS[m.group(1).lower()], int(m.group(2)))
        except ValueError:
            return None
        return d.replace(year=d.year + 1) if (today - d).days > 31 else d

    @staticmethod
    def _time(when: str | None) -> str:
        """First clock time in 'Sat, Dec 19, 7 – 10 PM' or 'Fri, Dec 18, 7:30 PM – 11 PM' as 24h 'HH:MM'."""
        import re as _re
        text = (when or "").split(",", 2)[-1]
        times = _re.findall(r"(\d{1,2})(?::(\d{2}))?\s*(AM|PM|am|pm)?", text)
        if not times:
            return ""
        h, mnt, ampm = times[0]
        ampm = ampm or next((t[2] for t in times[1:] if t[2]), "")
        if not ampm:
            return ""
        hour = int(h) % 12 + (12 if ampm.upper() == "PM" else 0)
        return f"{hour:02d}:{int(mnt or 0):02d}" if hour < 24 else ""

    # How each category reads in a Google search; "Miscellaneous" adds nothing.
    TOPICS = {"Music": "concerts", "Sports": "sports", "Arts & Theatre": "comedy and theatre", "Film": "film screenings",
              "Family": "family events"}

    @classmethod
    def queries(cls, city: str, request: dict) -> list[str]:
        """Search text, most specific first, then plain "events in <city>" as a fallback.
        Google finds nothing for long OR-lists, so three or more categories count as "all events"."""
        plain = f"events in {city}"
        keyword = (request.get("keyword") or "").strip()
        if keyword:
            return [f"{keyword} events in {city}", plain]
        cats = [cls.TOPICS[c] for c in request.get("categories") or [] if c in cls.TOPICS]
        if 1 <= len(request.get("categories") or []) <= 2 and cats:
            return [f"{' and '.join(cats)} in {city}", plain]
        return [plain]

    def fetch(self, request: dict) -> dict:
        place = request.get("place") or ""
        city = place.split(",")[0].strip()  # "Mumbai", not "Mumbai, Maharashtra, India"
        if not city:
            raise ProviderError("no place name to search for")
        days = int(request.get("days", 7))
        chip = "date:today" if days <= 1 else "date:week" if days <= 7 else "date:month"
        country = (request.get("country_code") or "").lower() or None
        today = self._today or datetime.now().date()
        events: list[dict] = []
        for q in self.queries(city, request):
            events = self._search(q, chip, country, today, days, request)
            if events:
                break
        events.sort(key=lambda e: (e["date"] or "9999", e["time"] or "99"))
        return {"events": events}

    def _search(self, q: str, chip: str, country, today, days: int, request: dict) -> list[dict]:
        events, seen = [], set()
        pages = 2 if int(request.get("max_items", 10)) > 10 else 1
        city = (request.get("place") or "").split(",")[0].strip()
        for page in range(pages):
            data = self._http("https://serpapi.com/search.json", {
                "engine": "google_events", "q": q, "hl": "en", "gl": country, "htichips": chip,
                "start": page * 10 or None, "api_key": self.api_key})
            if data.get("error"):
                if "hasn't returned any results" in str(data["error"]):
                    break
                raise ProviderError(str(data["error"])[:300])
            results = data.get("events_results") or []
            for ev in results:
                d = self._date((ev.get("date") or {}).get("start_date"))
                if d and not (0 <= (d - today).days <= days):
                    continue
                tickets = [t for t in ev.get("ticket_info") or [] if t.get("link")]
                url = next((t["link"] for t in tickets if t.get("link_type") == "tickets"), None) or ev.get("link") or \
                    (tickets[0]["link"] if tickets else None)
                address = ev.get("address") or []
                venue = (ev.get("venue") or {}).get("name") or (address[0] if address else "")
                key = ((ev.get("title") or "").lower(), str(d), venue.lower())
                if not url or not ev.get("title") or key in seen:
                    continue
                seen.add(key)
                events.append({"id": url, "name": clean_text(ev.get("title"), 200), "url": url,
                               "date": d.isoformat() if d else None,
                               "time": self._time((ev.get("date") or {}).get("when")),
                               "when": (ev.get("date") or {}).get("when") or "", "status": None,
                               "category": request.get("keyword") or "", "genre": "",
                               "venue": clean_text(venue, 120), "city": address[-1] if len(address) > 1 else city,
                               "distance": None, "price_min": None, "price_max": None, "currency": None,
                               "image": ev.get("image") or ev.get("thumbnail") or "",
                               "summary": clean_text(ev.get("description"), 300)})
            if len(results) < 10 or len(events) >= int(request.get("max_items", 10)):
                break
        return events


def provider_chain(kind: str, settings) -> list:
    """Providers for a use case, in order of preference; ones without a key are left out."""
    if kind == "news":
        chain = [GNews(settings.gnews_api_key), NewsAPI(settings.newsapi_key), GoogleNewsRSS()]
    elif kind == "weather":
        chain = [OpenMeteo(), WeatherAPICom(settings.weatherapi_key)]
    elif kind == "events":
        chain = [Ticketmaster(settings.ticketmaster_api_key), GoogleEventsSerpApi(settings.serpapi_api_key)]
    elif kind == "web":
        from .search import GoogleSearch, Wikipedia
        chain = [GoogleSearch(settings.serpapi_api_key), Wikipedia()]
    elif kind in ("video", "shares", "cricket", "movies"):
        from .live_data import AlphaVantage, CricketData, Movies, YouTube
        chain = {"video": [YouTube(settings.youtube_api_key)], "shares": [AlphaVantage(settings.alphavantage_api_key)],
                 "cricket": [CricketData(settings.cricketdata_api_key)], "movies": [Movies(settings.tmdb_token)]}[kind]
    else:
        chain = []
    return [p for p in chain if p.available()]

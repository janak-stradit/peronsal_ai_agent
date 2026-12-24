"""Use case definitions: the settings each one takes, how it fetches, and how its result is written.

Every use case writes a plain, data-only briefing first (no LLM needed). When the LLM is reachable it
adds a short written summary on top; news bullets may only link to articles that were fetched.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Callable

from ..agents.briefing.writer import LINK
from .text import URL_RE, SettingsError
from .text import md_escape as _md_escape
from .text import plain as _plain

LANGUAGES = {"en": "English", "hi": "Hindi", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
             "pt": "Portuguese", "nl": "Dutch", "ja": "Japanese", "zh": "Chinese", "ar": "Arabic", "ru": "Russian"}
COUNTRIES = {"": "Any country", "in": "India", "us": "United States", "gb": "United Kingdom", "ca": "Canada",
             "au": "Australia", "ae": "United Arab Emirates", "sg": "Singapore", "de": "Germany", "fr": "France",
             "jp": "Japan"}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _ago(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return ""
    hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    if hours < 1:
        return "under an hour ago"
    if hours < 24:
        return f"{int(hours)} h ago"
    return f"{int(hours // 24)} d ago"


# ============================================================================ news

MIN_PER_TOPIC, DEFAULT_PER_TOPIC, MAX_PER_TOPIC = 6, 7, 10

NEWS_SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "topic": {"type": "string"},
            "summary": {"type": "string"},
            "stories": {"type": "array", "items": {
                "type": "object",
                "properties": {"article": {"type": "integer"}, "headline": {"type": "string"},
                               "detail": {"type": "string"}},
                "required": ["article", "headline", "detail"], "additionalProperties": False}},
        },
        "required": ["topic", "summary", "stories"], "additionalProperties": False}}},
    "required": ["topics"], "additionalProperties": False,
}


def _words(text: str) -> list[str]:
    """Lower-case words, with a plural "s" dropped so "startups" matches "startup"."""
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in re.split(r"[^\w]+", (text or "").lower()) if len(w) >= 2]


def _topic_score(topic: str, text: str) -> float:
    """How well an article's text matches a topic: 2 for the whole phrase, else the share of its words found."""
    text = " " + " ".join(_words(text)) + " "
    words = _words(topic)
    if not words:
        return 0.0
    if f" {' '.join(words)} " in text:
        return 2.0
    found = sum(1 for w in words if f" {w} " in text)
    return found / len(words) if found * 2 >= len(words) else 0.0


class NewsUseCase:
    key, name, kind = "news", "News", "news"
    description = "Headlines for each topic you choose, with a short summary per topic and links to every source."
    output_schema = NEWS_SCHEMA
    max_tokens = 8000

    def defaults(self) -> dict:
        return {"topics": [], "language": "en", "country": "", "max_items": DEFAULT_PER_TOPIC}

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        raw = form.get("topics", "")
        topics = raw if isinstance(raw, list) else re.split(r"[,\n]", raw)
        topics = [t.strip()[:80] for t in topics if t and t.strip()]
        topics = list(dict.fromkeys(topics))  # drop duplicates, keep order
        if not topics:
            raise SettingsError("Add at least one topic, such as: artificial intelligence, startups.")
        if len(topics) > 10:
            raise SettingsError("Use at most 10 topics per section.")
        language = form.get("language") or "en"
        country = (form.get("country") or "").lower()
        if language not in LANGUAGES:
            raise SettingsError("Pick a language from the list.")
        if country not in COUNTRIES:
            raise SettingsError("Pick a country from the list.")
        try:
            max_items = int(form.get("max_items") or DEFAULT_PER_TOPIC)
        except (TypeError, ValueError):
            raise SettingsError("Stories per topic must be a whole number.") from None
        if not MIN_PER_TOPIC <= max_items <= MAX_PER_TOPIC:
            raise SettingsError(f"Stories per topic must be between {MIN_PER_TOPIC} and {MAX_PER_TOPIC}.")
        return {"topics": topics, "language": language, "country": country, "max_items": max_items}

    def default_title(self, settings: dict) -> str:
        return ", ".join(settings["topics"][:3])[:80] or "News"

    def describe(self, settings: dict) -> str:
        where = COUNTRIES.get(settings.get("country", ""), "")
        parts = [", ".join(settings.get("topics", [])), LANGUAGES.get(settings.get("language"), "")]
        if settings.get("country"):
            parts.append(where)
        return " · ".join(p for p in parts if p)

    def request(self, settings: dict) -> dict:
        return {"topics": settings["topics"], "language": settings["language"], "country": settings["country"],
                "max_items": self.per_topic(settings)}

    def per_topic(self, settings: dict) -> int:
        value = int(settings.get("max_items") or DEFAULT_PER_TOPIC)  # older sections stored 1-15
        return max(MIN_PER_TOPIC, min(value, MAX_PER_TOPIC))

    def items_count(self, data: dict) -> int:
        return len(data.get("articles", []))

    def group(self, settings: dict, data: dict, extra: int = 0) -> list[tuple[str, list[dict]]]:
        """Articles under each topic, in the section's topic order. Each article is used once.

        Google News tags articles with the topic they were searched for; other providers search all
        topics at once, so their articles go to the topic whose words they match best (or nowhere).
        """
        topics = settings["topics"]
        limit = self.per_topic(settings) + extra
        buckets: dict[str, list[dict]] = {t: [] for t in topics}
        for a in data.get("articles", []):
            topic = a.get("topic") if a.get("topic") in buckets else None
            if topic is None:
                text = f"{a.get('title', '')} {a.get('summary', '')}"
                scores = [(_topic_score(t, text), -i, t) for i, t in enumerate(topics)]
                best = max(scores)
                topic = best[2] if best[0] > 0 else None
            if topic and len(buckets[topic]) < limit:
                buckets[topic].append(a)
        return [(t, buckets[t]) for t in topics]

    @staticmethod
    def _story_line(a: dict) -> str:
        when = _ago(a.get("published_at"))
        return (f"- [{_md_escape(a['title'])}]({a['url']}) *{_md_escape(a.get('source', ''))}"
                f"{', ' + when if when else ''}*")

    def render(self, settings: dict, data: dict) -> str:
        """Plain briefing (no LLM): each topic with its headlines."""
        groups = self.group(settings, data)
        if not any(arts for _, arts in groups):
            return "No new stories were found for these topics in the last two days.\n"
        out = []
        for topic, arts in groups:
            out += [f"## {_md_escape(topic)}"]
            out += [self._story_line(a) for a in arts] or ["*No new stories in the last two days.*"]
            out.append("")
        return "\n".join(out).strip() + "\n"

    def _numbered(self, settings: dict, data: dict) -> tuple[list[tuple[str, list[tuple[int, dict]]]], dict[int, dict]]:
        groups = self.group(settings, data, extra=self.per_topic(settings))  # extra candidates to choose from
        numbered, by_number, n = [], {}, 0
        for topic, arts in groups:
            items = []
            for a in arts:
                n += 1
                items.append((n, a))
                by_number[n] = a
            numbered.append((topic, items))
        return numbered, by_number

    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        numbered, by_number = self._numbered(settings, data)
        if not by_number:
            return None
        blocks = []
        for topic, items in numbered:
            lines = [f'<topic name="{topic}">']
            lines += [f"[{n}] {a['title']} | {a.get('source', '')} | {a.get('published_at') or ''}"
                      + (f"\n    {a['summary'][:300]}" if a.get("summary") else "") for n, a in items] or ["(no articles)"]
            lines.append("</topic>")
            blocks.append("\n".join(lines))
        per = self.per_topic(settings)
        system = ("You write a short, factual news briefing for one reader, organised by topic. Use only the articles "
                  "provided; never add facts, names or numbers that are not in them. Write in the requested language.")
        user = (f"Reader: {reader['full_name']}. Language: {LANGUAGES[settings['language']]}.\n\n"
                f"For every topic below, in the same order, return:\n"
                f"- topic: the topic name exactly as given.\n"
                f"- summary: 2-3 sentences (max 60 words) on what is happening in this topic, based on its articles. "
                f"If the topic has no articles, say there was no notable news in the last two days.\n"
                f"- stories: {per} articles for this topic (all of them if fewer are listed), most important first. "
                f"article is the number in square brackets; headline is a short takeaway (max 10 words); detail is "
                f"one sentence of context (max 30 words). Prefer different events; when two articles cover the same event, "
                f"pick one number and use another article to reach {per}. "
                f"Use only numbers listed under that topic. No links or URLs anywhere.\n\n"
                + "\n\n".join(blocks))
        return system, user

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        """Turn the LLM's JSON into Markdown. Links come only from the fetched articles, by number."""
        import json
        text = llm_text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```\w*\s*|\s*```$", "", text)
        try:
            parsed = json.loads(text)
            answers = parsed["topics"]
        except (ValueError, KeyError, TypeError):
            raise ValueError("summary was not in the expected format") from None
        numbered, by_number = self._numbered(settings, data)
        allowed = {topic: {n for n, _ in items} for topic, items in numbered}
        by_topic = {str(t.get("topic", "")).strip().lower(): t for t in answers if isinstance(t, dict)}
        per, removed, out, used, linked = self.per_topic(settings), 0, [], set(), 0
        for topic, items in numbered:
            answer = by_topic.get(topic.lower())
            out.append(f"## {_md_escape(topic)}")
            if answer is None:  # the LLM skipped this topic: show its plain headlines
                out += [self._story_line(a) for _, a in items[:per]] or ["*No new stories in the last two days.*"]
                out.append("")
                continue
            summary = _plain(answer.get("summary", ""), 600)
            if summary:
                out += [summary, ""]
            stories = 0
            for st in answer.get("stories") or []:
                n = st.get("article") if isinstance(st, dict) else None
                if n not in allowed[topic] or n in used or stories >= per:
                    removed += 1
                    continue
                used.add(n)
                a = by_number[n]
                headline = _plain(st.get("headline", ""), 120) or _md_escape(a["title"])
                detail = _plain(st.get("detail", ""), 300)
                source = _md_escape(a.get("source") or "Source")
                out.append(f"- **{headline}**{': ' + detail if detail else ''} [{source}]({a['url']})")
                stories += 1
            for n, a in items:  # the LLM picked too few: fill up with the topic's other fetched articles
                if stories >= per:
                    break
                if n in used:
                    continue
                used.add(n)
                source = _md_escape(a.get("source") or "Source")
                out.append(f"- **{_md_escape(a['title'])}** [{source}]({a['url']})")
                stories += 1
            linked += stories
            out.append("")
        if not linked and by_number:
            raise ValueError("summary had no valid stories")
        return "\n".join(out).strip() + "\n", removed


# ============================================================================ weather

def _num(v, digits=0):
    if v is None:
        return "?"
    return f"{v:.{digits}f}" if isinstance(v, (int, float)) else str(v)


MAX_CITIES = 6


REGIONS = {r.lower() for r in (
    "India", "USA", "US", "United States", "UK", "United Kingdom", "England", "Scotland", "Wales", "Ireland", "UAE",
    "United Arab Emirates", "Canada", "Australia", "New Zealand", "Germany", "France", "Spain", "Italy", "Netherlands",
    "Switzerland", "Japan", "China", "Singapore", "Hong Kong", "Malaysia", "Thailand", "Indonesia", "Sri Lanka", "Nepal",
    "Bangladesh", "Pakistan", "Saudi Arabia", "Qatar", "Oman", "Kuwait", "Bahrain", "South Africa", "Brazil", "Mexico",
    "Maharashtra", "Gujarat", "Karnataka", "Tamil Nadu", "Kerala", "Telangana", "Andhra Pradesh", "Delhi", "Goa",
    "Rajasthan", "Punjab", "Haryana", "Uttar Pradesh", "Madhya Pradesh", "West Bengal", "Bihar", "Odisha", "Assam",
    "California", "New York", "Texas", "Florida", "Washington", "Ontario", "Dubai")}


def _split_cities(raw) -> list[str]:
    """One city per line or per ';'. On one line, commas also split cities, except before a country or state:
    "Mumbai, India, Pune, India" is two cities, "Pune, Maharashtra, India" is one."""
    items = raw if isinstance(raw, list) else re.split(r"[\n;]", raw or "")
    cities = []
    for item in items:
        if not item or not item.strip():
            continue
        parts = [p.strip() for p in item.split(",") if p.strip()]
        if isinstance(raw, list):
            parts = [", ".join(parts)]
        for i, part in enumerate(parts):
            if i and (part.lower() in REGIONS and cities and cities[-1].lower() not in REGIONS):
                cities[-1] = f"{cities[-1]}, {part}"
            else:
                cities.append(part)
    return list(dict.fromkeys(c[:120] for c in cities))


def _day_label(i: int, iso: str) -> str:
    try:
        return ["Today", "Tomorrow"][i] if i < 2 else datetime.fromisoformat(iso).strftime("%A")
    except ValueError:
        return iso


class WeatherUseCase:
    key, name, kind = "weather", "Weather", "weather"
    output_schema = None
    max_tokens = 1500
    description = "Current conditions, hourly temperatures and a 7-day forecast for one or more cities."

    def defaults(self) -> dict:
        return {"location_query": "", "units": "metric"}

    @staticmethod
    def cities(settings: dict) -> list[dict]:
        """[{"query", "location"}]; sections saved before multi-city support have one location."""
        if settings.get("cities"):
            return settings["cities"]
        return [{"query": settings.get("location_query", ""), "location": settings["location"]}] \
            if settings.get("location") else []

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        raw = form.get("cities") if form.get("cities") is not None else form.get("location_query")
        if isinstance(form.get("location"), dict) and not raw:  # API callers may pass a resolved location
            raw = form["location"].get("name", "")
        queries = _split_cities(raw if raw is not None else form.get("location") or "")
        if not queries:
            raise SettingsError("Enter a city or place, such as: Pune, India.")
        if len(queries) > MAX_CITIES:
            raise SettingsError(f"Use at most {MAX_CITIES} cities per weather section.")
        units = form.get("units") or "metric"
        if units not in ("metric", "imperial"):
            raise SettingsError("Units must be metric or imperial.")
        known = {c["query"].lower(): c["location"] for c in (self.cities(previous) if previous else [])}
        cities = []
        for q in queries:
            location = known.get(q.lower())
            if location is None:
                try:
                    location = geocode(q)
                except Exception as e:  # network or provider trouble
                    raise SettingsError(f"Could not look up \"{q}\" right now ({str(e)[:80]}). Try again.") from None
                if not location:
                    raise SettingsError(f"Could not find a place called \"{q}\". Try adding the country.")
            cities.append({"query": q, "location": location})
        return {"location_query": cities[0]["query"], "location": cities[0]["location"], "cities": cities,
                "units": units}

    @staticmethod
    def _short(location: dict) -> str:
        return location["name"].split(",")[0]

    def default_title(self, settings: dict) -> str:
        names = [self._short(c["location"]) for c in self.cities(settings)]
        return ("Weather in " + ", ".join(names))[:120]

    def describe(self, settings: dict) -> str:
        cities = self.cities(settings)
        where = cities[0]["location"]["name"] if len(cities) == 1 else ", ".join(self._short(c["location"]) for c in cities)
        return f"{where} · {'°C' if settings.get('units') == 'metric' else '°F'}"

    def request(self, settings: dict) -> dict:
        loc = settings["location"]
        return {"latitude": loc["latitude"], "longitude": loc["longitude"], "units": settings["units"]}

    def items_count(self, data: dict) -> int:
        return len(data["cities"]) if "cities" in data else len(data.get("daily", []))

    def collect(self, conn, section: dict, owner: dict, deps=None):
        """Each city through the provider chain (with its cache and fallback)."""
        from . import gateway
        settings, cities, warnings, providers = section["settings"], [], [], []
        for c in self.cities(settings):
            loc = c["location"]
            try:
                got = gateway.fetch(conn, deps.providers(self.kind), {"latitude": loc["latitude"],
                                                                      "longitude": loc["longitude"],
                                                                      "units": settings["units"]})
            except gateway.NoProviderAvailable as e:
                warnings.append(f"{self._short(loc)}: {e}"[:300])
                continue
            warnings += got.warnings
            providers.append(got.provider)
            cities.append({"name": loc["name"], "short": self._short(loc), **got.data})
        if not cities:
            raise gateway.NoProviderAvailable("No weather data for any city: " + "; ".join(warnings))
        first = {k: v for k, v in cities[0].items() if k not in ("name", "short")}
        data = {**first, "cities": cities}  # first city at the top level, as API clients read single-city results
        return gateway.FetchResult(providers[0], providers[0], data, False, list(dict.fromkeys(warnings)))

    @staticmethod
    def _city_md(name: str, data: dict, *, days: int = 3) -> list[str]:
        u, cur = data["units"], data["current"]
        lines = [f"**Now in {name}:** {cur.get('condition')}, {_num(cur.get('temp'))}{u['temp']} "
                 f"(feels like {_num(cur.get('feels_like'))}{u['temp']}), humidity {_num(cur.get('humidity'))}%, "
                 f"wind {_num(cur.get('wind'))} {u['wind']}.", ""]
        for a in data.get("alerts") or []:
            lines.append(f"**Alert:** {a}")
        if data.get("alerts"):
            lines.append("")
        for i, d in enumerate(data.get("daily", [])[:days]):
            rain = f", rain chance {_num(d.get('precip_chance'))}%" if d.get("precip_chance") is not None else ""
            uv = f", UV {_num(d.get('uv_max'))}" if d.get("uv_max") is not None else ""
            lines.append(f"- **{_day_label(i, d['date'])}:** {d['condition']}, high {_num(d.get('temp_max'))}{u['temp']}, "
                         f"low {_num(d.get('temp_min'))}{u['temp']}{rain}{uv}")
        return lines

    def render(self, settings: dict, data: dict) -> str:
        if "cities" not in data:  # results saved before multi-city support
            return "\n".join(self._city_md(settings["location"]["name"], data)) + "\n"
        if len(data["cities"]) == 1:
            c = data["cities"][0]
            return "\n".join(self._city_md(c["name"], c)) + "\n"
        out = []
        for c in data["cities"]:
            out += [f"## {_md_escape(c['short'])}"] + self._city_md(c["name"], c) + [""]
        return "\n".join(out).strip() + "\n"

    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        cities = data["cities"] if "cities" in data else [{"name": settings["location"]["name"], **data}]
        brief = [{"place": c["name"], "units": c["units"], "current": c["current"], "daily": c.get("daily", [])[:3],
                  "alerts": c.get("alerts", [])} for c in cities]
        if len(cities) == 1:
            system = ("You turn weather data into 2 or 3 short, practical sentences for one person: what today will "
                      "feel like and what to plan for (umbrella, sun protection, heat, cold, wind). Use only the data "
                      "given; do not repeat every number. Plain prose, no lists, no headings.")
        else:
            system = ("You turn weather data for several cities into 3 or 4 short, practical sentences for one "
                      "person: name each city once with what today will feel like there and what to plan for "
                      "(umbrella, sun protection, heat, cold, wind). Use only the data given; do not repeat every "
                      "number. Plain prose, no lists, no headings.")
        return system, f"Data: {brief}"

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        text = " ".join(llm_text.split())
        if not text or LINK.search(text) or len(text) > 900:
            raise ValueError("summary was empty, too long or contained links")
        return text + "\n\n" + self.render(settings, data), 0


# ============================================================================ events

EVENT_CATEGORIES = ["Music", "Sports", "Arts & Theatre", "Film", "Family", "Miscellaneous"]
CURRENCY = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "AUD": "A$", "CAD": "C$", "NZD": "NZ$"}


def event_price(e: dict) -> str:
    if e.get("price_min") is None:
        return ""
    sym = CURRENCY.get(e.get("currency") or "", (e.get("currency") or "") + " ")
    lo = f"{sym}{e['price_min']:.0f}"
    return f"from {lo}" if not e.get("price_max") or e["price_max"] == e["price_min"] else f"{lo}-{e['price_max']:.0f}"


def event_when(e: dict) -> tuple[str, str]:
    """(day heading, time) in the event's local time, e.g. ("Sat 20 Dec", "19:30")."""
    try:
        day = datetime.fromisoformat(e["date"]).strftime("%a %d %b")
    except (TypeError, ValueError, KeyError):
        day = "Date to be announced"
    return day, e.get("time") or ""


class EventsUseCase:
    key, name, kind = "events", "Events", "events"
    description = "Concerts, sports, theatre and more within a few miles of a place, for the days ahead."
    output_schema = None
    max_tokens = 1200

    def defaults(self) -> dict:
        return {"location_query": "", "radius": 10, "days": 7, "categories": [], "keyword": "", "max_items": 10}

    @staticmethod
    def places(settings: dict) -> list[dict]:
        """[{"query", "location"}]; sections saved before multi-place support have one location."""
        if settings.get("places"):
            return settings["places"]
        return [{"query": settings.get("location_query", ""), "location": settings["location"]}] \
            if settings.get("location") else []

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        raw = form.get("places") if form.get("places") is not None else form.get("location_query")
        if isinstance(form.get("location"), dict) and not raw:
            raw = form["location"].get("name", "")
        queries = _split_cities(raw if raw is not None else form.get("location") or "")
        if not queries:
            raise SettingsError("Enter a city or area, such as: Pune, India.")
        if len(queries) > MAX_CITIES:
            raise SettingsError(f"Use at most {MAX_CITIES} cities or areas per events section.")
        try:
            radius = int(form.get("radius") or 10)
            days = int(form.get("days_ahead") or form.get("days") or 7)
            max_items = int(form.get("max_items") or 10)
        except (TypeError, ValueError):
            raise SettingsError("Radius, days and number of events must be whole numbers.") from None
        if not 1 <= radius <= 100:
            raise SettingsError("The radius must be between 1 and 100 miles.")
        if not 1 <= days <= 30:
            raise SettingsError("Look ahead between 1 and 30 days.")
        if not 3 <= max_items <= 25:
            raise SettingsError("Show between 3 and 25 events.")
        raw_cats = form.get("categories") or []
        categories = [c for c in (raw_cats if isinstance(raw_cats, list) else re.split(r"[,\n]", raw_cats)) if c in EVENT_CATEGORIES]
        known = {p["query"].lower(): p["location"] for p in (self.places(previous) if previous else [])}
        places, seen_coords = [], set()
        for q in queries:
            location = known.get(q.lower())
            if location is None:
                try:
                    location = geocode(q)
                except Exception as e:
                    raise SettingsError(f"Could not look up '{q}' right now ({str(e)[:80]}). Try again.") from None
                if not location:
                    raise SettingsError(f"Could not find a place called \"{q}\". Try adding the country.")
            coord = (round(location["latitude"], 3), round(location["longitude"], 3))
            if coord not in seen_coords:
                seen_coords.add(coord)
                places.append({"query": q, "location": location})
        return {"places": places, "location_query": "\n".join(p["query"] for p in places),
                "location": places[0]["location"], "radius": radius, "days": days,
                "categories": categories, "keyword": (form.get("keyword") or "").strip()[:80], "max_items": max_items}

    def default_title(self, settings: dict) -> str:
        names = [p["location"]["name"].split(",")[0].strip() for p in self.places(settings)]
        return f"Events near {', '.join(names[:3])}"[:120]

    def describe(self, settings: dict) -> str:
        what = ", ".join(settings.get("categories") or []) or "All events"
        places = self.places(settings)
        if len(places) <= 1:
            where = settings["location"]["name"]
        else:
            shorts = [p["location"]["name"].split(",")[0].strip() for p in places]
            where = ", ".join(shorts[:3]) + (f" (+{len(shorts) - 3})" if len(shorts) > 3 else "")
        return f"{where} · {settings.get('radius', 10)} mi · next {settings.get('days', 7)} days · {what}"

    def request(self, settings: dict) -> dict:
        loc = settings["location"]
        return {"latitude": loc["latitude"], "longitude": loc["longitude"], "radius": settings.get("radius", 10),
                "days": settings.get("days", 7), "categories": settings.get("categories") or [],
                "keyword": settings.get("keyword") or ""}

    # Google Events (SerpApi) covers these well; Ticketmaster barely lists anything there.
    GOOGLE_FIRST = {"in", "lk", "np", "bd", "pk", "ae", "sa", "qa", "om", "kw", "bh", "id", "ph", "vn", "my", "th"}
    COUNTRY_NAMES = {"india": "in", "sri lanka": "lk", "nepal": "np", "bangladesh": "bd", "pakistan": "pk",
                     "united arab emirates": "ae", "saudi arabia": "sa", "qatar": "qa", "oman": "om", "kuwait": "kw",
                     "bahrain": "bh", "indonesia": "id", "philippines": "ph", "vietnam": "vn", "malaysia": "my",
                     "thailand": "th"}

    def country_code(self, location: dict) -> str:
        code = (location.get("country_code") or "").lower()
        if code:
            return code
        country = location.get("name", "").rsplit(",", 1)[-1].strip().lower()  # places saved before country codes
        return self.COUNTRY_NAMES.get(country, "")

    def collect(self, conn, section: dict, owner: dict, deps=None):
        """Ticketmaster first, or Google Events first in countries Ticketmaster barely covers."""
        from . import gateway
        from .gateway import FetchResult
        settings = section["settings"]
        places = self.places(settings)
        base_chain = deps.providers(self.kind)

        def fetch_one(loc: dict):
            code = self.country_code(loc)
            chain = sorted(base_chain, key=lambda p: p.name != "serpapi_events") if code in self.GOOGLE_FIRST else base_chain
            req = {"latitude": loc["latitude"], "longitude": loc["longitude"], "radius": settings.get("radius", 10),
                   "days": settings.get("days", 7), "categories": settings.get("categories") or [],
                   "keyword": settings.get("keyword") or "", "place": loc["name"], "country_code": code,
                   "max_items": settings.get("max_items", 10)}
            return gateway.fetch(conn, chain, req)

        if len(places) <= 1:
            return fetch_one(places[0]["location"] if places else settings["location"])

        merged, seen, warnings = [], set(), []
        provider, label, from_cache = None, None, True
        succeeded, last_err = 0, None
        for p in places:
            loc = p["location"]
            short = loc["name"].split(",")[0].strip()
            try:
                res = fetch_one(loc)
            except gateway.NoProviderAvailable as e:
                last_err = e
                warnings.append(f"{short}: {e}")
                continue
            succeeded += 1
            provider = provider or res.provider
            label = label or res.provider_label
            from_cache = from_cache and res.from_cache
            warnings += res.warnings
            for ev in res.data.get("events", []):
                key = ((ev.get("name") or "").lower(), ev.get("date"), (ev.get("venue") or "").lower())
                if key in seen:
                    continue
                seen.add(key)
                merged.append({**ev, "place_label": short})
        if not succeeded and last_err is not None:
            raise last_err
        merged.sort(key=lambda e: (e.get("date") or "9999", e.get("time") or "99"))
        return FetchResult(provider or "events", label or "Events", {"events": merged}, from_cache, warnings)

    def shown(self, settings: dict, data: dict) -> list[dict]:
        return [e for e in data.get("events", []) if e.get("status") not in ("cancelled", "offsale")][
            :int(settings.get("max_items") or 10)]

    def items_count(self, data: dict) -> int:
        return len(data.get("events", []))

    def render(self, settings: dict, data: dict) -> str:
        events = self.shown(settings, data)
        if not events:
            return (f"No events found within {settings.get('radius', 10)} miles of "
                    f"{_md_escape(settings['location']['name'])} in the next {settings.get('days', 7)} days.\n")
        out, day_now = [], None
        for e in events:
            day, time = event_when(e)
            if day != day_now:
                out += ([""] if out else []) + [f"## {day}"]
                day_now = day
            dist = f"{e['distance']:.1f} mi" if isinstance(e.get("distance"), (int, float)) else ""
            time = time or (e.get("when", "").split(",", 2)[-1].strip() if e.get("when") else "")
            bits = [b for b in (time, _md_escape(e.get("venue", "")), dist, _md_escape(e.get("genre") or e.get("category", "")),
                                event_price(e)) if b and b != "Undefined"]
            out.append(f"- [{_md_escape(e['name'])}]({e['url']}) *{' · '.join(bits)}*")
        return "\n".join(out).strip() + "\n"

    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        events = self.shown(settings, data)
        if not events:
            return None
        lines = [f"- {e['name']} | {e.get('date')} {e.get('time')} | {e.get('venue')} | "
                 f"{e.get('category')}/{e.get('genre')} | {event_price(e)}" for e in events]
        system = ("You write 2 or 3 short, friendly sentences introducing upcoming local events for one person: "
                  "point out two or three that stand out and when they are. Use only the events listed; no links, "
                  "no lists, no headings.")
        return system, f"Place: {settings['location']['name']} (within {settings.get('radius', 10)} miles)\n" + "\n".join(lines)

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        text = " ".join(llm_text.split())
        if not text or LINK.search(text) or URL_RE.search(text) or len(text) > 700:
            raise ValueError("summary was empty, too long or contained links")
        return text + "\n\n" + self.render(settings, data), 0


USE_CASES = {uc.key: uc for uc in (NewsUseCase(), WeatherUseCase(), EventsUseCase())}

from .team_report import TeamDigestUseCase, TeamReportUseCase  # noqa: E402

USE_CASES[TeamReportUseCase.key] = TeamReportUseCase()
USE_CASES[TeamDigestUseCase.key] = TeamDigestUseCase()


# ============================================================================ prospect_brief

PROSPECT_SCHEMA = {
    "type": "object",
    "properties": {
        "strategy_priorities": {"type": "array", "items": {"type": "string"}},
        "recent_news": {"type": "array", "items": {
            "type": "object",
            "properties": {"article": {"type": "integer"}, "headline": {"type": "string"}, "detail": {"type": "string"}},
            "required": ["article", "headline", "detail"], "additionalProperties": False}},
        "pain_points": {"type": "array", "items": {"type": "string"}},
        "suggested_offer": {"type": "string"},
        "first_line_hook": {"type": "string"},
    },
    "required": ["strategy_priorities", "recent_news", "pain_points", "suggested_offer", "first_line_hook"],
    "additionalProperties": False,
}


class ProspectBriefUseCase:
    """One-page prospect intel brief: priorities, news, pain points, advisory offer and hook."""
    key, name, kind = "prospect_brief", "Prospect intel brief", "news"
    description = ("One-page brief in under 90 seconds: strategy priorities, recent news, pain points, "
                   "suggested offer and first-line hook.")
    output_schema = PROSPECT_SCHEMA
    max_tokens = 2500

    def defaults(self) -> dict:
        return {"company_name": "", "domain": "", "target_persona": "", "advisory_focus": "", "max_items": 6}

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        company = " ".join(str(form.get("company_name") or "").split())[:100]
        if len(company) < 2:
            raise SettingsError("Enter a company name (at least 2 characters).")
        domain = " ".join(str(form.get("domain") or "").split())[:120]
        persona = " ".join(str(form.get("target_persona") or "").split())[:100]
        focus = " ".join(str(form.get("advisory_focus") or "").split())[:2000]
        return {"company_name": company, "domain": domain, "target_persona": persona,
                "advisory_focus": focus, "max_items": 6}

    def default_title(self, settings: dict) -> str:
        return f"{settings['company_name']} — Prospect Brief"[:120]

    def describe(self, settings: dict) -> str:
        parts = [settings.get("company_name", "")]
        if settings.get("domain"):
            parts.append(settings["domain"])
        if settings.get("advisory_focus"):
            parts.append(settings["advisory_focus"][:60])
        return " · ".join(p for p in parts if p)

    def request(self, settings: dict) -> dict:
        return {"topics": [settings["company_name"]], "language": "en", "country": "",
                "max_items": settings.get("max_items", 6), "window": "30d"}

    def items_count(self, data: dict) -> int:
        return len(data.get("articles", []))

    def render(self, settings: dict, data: dict) -> str:
        company = _md_escape(settings["company_name"])
        arts = data.get("articles", [])[:6]
        if not arts:
            return (f"## {_md_escape(settings['company_name'])}\n"
                    f"No recent public news was found for {company} in the last 30 days.\n")
        lines = [f"## Recent News — {company}"]
        for a in arts:
            when = _ago(a.get("published_at"))
            lines.append(f"- [{_md_escape(a['title'])}]({a['url']}) *{_md_escape(a.get('source', ''))}"
                         f"{', ' + when if when else ''}*")
        return "\n".join(lines) + "\n"

    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        arts = data.get("articles", [])[:10]
        if not arts:
            return None
        lines = [f"[{i + 1}] {a['title']} | {a.get('source', '')} | {a.get('published_at') or ''}"
                 + (f"\n    {a['summary'][:240]}" if a.get("summary") else "")
                 for i, a in enumerate(arts)]
        domain = f" ({settings['domain']})" if settings.get("domain") else ""
        persona = f" Target persona: {settings['target_persona']}." if settings.get("target_persona") else ""
        focus = (settings.get("advisory_focus") or reader.get("advisory_profile")
                 or "technology, data/AI operations, and WealthTech/FinTech advisory")
        system = ("You write a crisp, executive 1-page prospect intel brief. Less is better: keep the entire output "
                  "concise and scannable. Ground every factual claim in the numbered articles; tag any strategic "
                  "inference not directly stated in the articles as [unverified]. Never invent URLs.")
        user = (f"Reader: {reader['full_name']}. Advisory perspective: {focus}.{persona}\n"
                f"Target company: {settings['company_name']}{domain}.\n\n"
                f"Return JSON with:\n"
                f"- strategy_priorities: 2-3 short bullets (max 18 words each).\n"
                f"- recent_news: 2-4 most relevant articles using only numbers [1..{len(arts)}] "
                f"(article integer, short headline <=10 words, 1-sentence detail <=25 words, no URLs).\n"
                f"- pain_points: 2-3 likely pain points (max 18 words each; mark inferences [unverified]).\n"
                f"- suggested_offer: 1-2 sentences (max 45 words) proposing an advisory offer aligned to {focus}.\n"
                f"- first_line_hook: 1 sharp opening line (max 30 words) referencing a concrete recent signal.\n\n"
                + "\n".join(lines))
        return system, user

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        import json
        text = llm_text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```\w*\s*|\s*```$", "", text)
        try:
            parsed = json.loads(text)
            priorities = parsed["strategy_priorities"]
            news = parsed["recent_news"]
            pains = parsed["pain_points"]
            offer = str(parsed["suggested_offer"]).strip()
            hook = str(parsed["first_line_hook"]).strip()
        except (ValueError, KeyError, TypeError):
            raise ValueError("prospect brief was not in the expected format") from None

        arts = data.get("articles", [])[:10]
        by_num = {i + 1: a for i, a in enumerate(arts)}
        removed, used = 0, set()
        out = ["## Strategy Priorities"]
        out += [f"- {_plain(p, 200)}" for p in (priorities or [])[:3] if str(p).strip()] or ["- *[unverified]* No priorities extracted."]
        out += ["", "## Recent News"]
        news_lines = []
        for item in (news or [])[:4]:
            if not isinstance(item, dict):
                continue
            n = item.get("article")
            a = by_num.get(n) if isinstance(n, int) and n not in used else None
            if a is None:
                removed += 1
                continue
            used.add(n)
            hl = _md_escape(_plain(item.get("headline") or a["title"], 120))
            detail = _plain(item.get("detail") or "", 240)
            when = _ago(a.get("published_at"))
            meta = f"{_md_escape(a.get('source', ''))}{', ' + when if when else ''}"
            news_lines.append(f"- [{hl}]({a['url']}) — {detail} *{meta}*")
        out += news_lines or ["- No verified news items matched."]
        out += ["", "## Likely Pain Points"]
        out += [f"- {_plain(p, 200)}" for p in (pains or [])[:3] if str(p).strip()] or ["- *[unverified]* No pain points extracted."]
        out += ["", "## Suggested Advisory Offer", offer or "*[unverified]*", ""]
        out += ["## First-Line Hook", f"> {hook}" if hook else "> *[unverified]*", ""]
        return "\n".join(out).strip() + "\n", removed


USE_CASES[ProspectBriefUseCase.key] = ProspectBriefUseCase()


# ============================================================================ thirty_sec_pitch

PITCH_SCHEMA = {
    "type": "object",
    "properties": {
        "pitch_30s": {"type": "string"},
        "hook_15s": {"type": "string"},
        "problem": {"type": "string"},
        "value": {"type": "string"},
        "ask": {"type": "string"},
    },
    "required": ["pitch_30s", "hook_15s", "problem", "value", "ask"],
    "additionalProperties": False,
}


class ThirtySecPitchUseCase:
    """Turn any deck, email, or idea into an elevator pitch of 30 seconds or less."""
    key, name, kind = "thirty_sec_pitch", "Say it in 30 seconds", "pitch"
    description = "Turns any deck, email or idea into an elevator pitch of 30 seconds or less."
    output_schema = PITCH_SCHEMA
    max_tokens = 1200

    def defaults(self) -> dict:
        return {"source_type": "idea", "source_text": "", "audience": "Client CEO / Executive",
                "tone": "Executive & Crisp", "target_seconds": 30}

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        text = str(form.get("source_text") or "").strip()[:8000]
        if len(text) < 15:
            raise SettingsError("Paste at least a short paragraph (15+ characters) or upload a file.")
        src_type = form.get("source_type") or "idea"
        if src_type not in ("deck", "email", "idea"):
            src_type = "idea"
        audience = " ".join(str(form.get("audience") or "Client CEO / Executive").split())[:80]
        tone = " ".join(str(form.get("tone") or "Executive & Crisp").split())[:60]
        try:
            sec = int(form.get("target_seconds") or 30)
        except (TypeError, ValueError):
            sec = 30
        sec = 15 if sec <= 15 else 30
        return {"source_type": src_type, "source_text": text, "audience": audience, "tone": tone, "target_seconds": sec}

    def default_title(self, settings: dict) -> str:
        words = settings.get("source_text", "").split()[:6]
        snippet = " ".join(words)
        return (f"30s Pitch: {snippet}" if snippet else "Say it in 30 seconds")[:120]

    def describe(self, settings: dict) -> str:
        kind_lbl = {"deck": "Deck", "email": "Email", "idea": "Idea"}.get(settings.get("source_type", "idea"), "Idea")
        return f"{kind_lbl} · {settings.get('audience', 'Executive')} · {settings.get('target_seconds', 30)}s"

    def request(self, settings: dict) -> dict:
        return {"source_type": settings.get("source_type", "idea")}

    def collect(self, conn, section: dict, owner: dict, deps=None):
        from .gateway import FetchResult
        s = section["settings"]
        return FetchResult("local", "Source text", {"source_text": s.get("source_text", ""),
                                                    "source_type": s.get("source_type", "idea")}, False, [])

    def items_count(self, data: dict) -> int:
        return 1 if data.get("source_text") else 0

    def render(self, settings: dict, data: dict) -> str:
        words = (data.get("source_text") or settings.get("source_text") or "").split()[:70]
        return "## 30-Second Pitch\n" + " ".join(words) + ("\n" if words else "")

    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        text = (data.get("source_text") or settings.get("source_text") or "").strip()
        if not text:
            return None
        sec = settings.get("target_seconds", 30)
        max_w = 35 if sec <= 15 else 72
        system = ("You distill decks, emails, and ideas into crisp, spoken elevator pitches. Never exceed the word "
                  "limit. Sound natural when spoken aloud—no jargon or filler.")
        user = (f"Reader: {reader['full_name']}. Input type: {settings.get('source_type', 'idea')}.\n"
                f"Audience: {settings.get('audience', 'Client CEO')}. Tone: {settings.get('tone', 'Executive & Crisp')}.\n"
                f"Return JSON with:\n"
                f"- pitch_30s: spoken elevator pitch strictly <= {max_w} words (~{sec}s at 150 wpm).\n"
                f"- hook_15s: ultra-short hallway hook strictly <= 32 words.\n"
                f"- problem: core problem in <= 16 words.\n"
                f"- value: core value/differentiator in <= 18 words.\n"
                f"- ask: clear next step / ask in <= 14 words.\n\n"
                f"Source content:\n{text[:6000]}")
        return system, user

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        import json
        text = llm_text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```\w*\s*|\s*```$", "", text)
        try:
            parsed = json.loads(text)
            p30 = _plain(parsed["pitch_30s"], 600)
            p15 = _plain(parsed["hook_15s"], 300)
            prob = _plain(parsed["problem"], 200)
            val = _plain(parsed["value"], 200)
            ask = _plain(parsed["ask"], 200)
        except (ValueError, KeyError, TypeError):
            raise ValueError("pitch output was not in the expected format") from None
        out = [
            "## 30-Second Pitch", p30, "",
            "## 15-Second Hook", p15, "",
            "## Problem", prob, "",
            "## Value", val, "",
            "## Ask", ask, "",
        ]
        return "\n".join(out).strip() + "\n", 0


USE_CASES[ThirtySecPitchUseCase.key] = ThirtySecPitchUseCase()

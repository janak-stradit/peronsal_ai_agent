"""What the Today page says: the greeting, the headline, the day's timeline, and the "ask" box.

Plain rules on data the app already has: no LLM call, so the page is instant and free to open.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

READY = ("succeeded", "partial")
RAIN_LIKELY = 60  # percent


def clock(value: datetime | time) -> str:
    """7:05 am"""
    return f"{value.hour % 12 or 12}:{value.minute:02d} {'am' if value.hour < 12 else 'pm'}"


def zone(user: dict) -> ZoneInfo:
    try:
        return ZoneInfo(user.get("timezone") or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def when(value: datetime, now: datetime) -> str:
    """A moment relative to `now`, both in the user's time zone: 7:05 am / yesterday, 7:05 am / 24 Dec, 7:05 am"""
    days = (value.date() - now.date()).days
    day = {0: "", -1: "yesterday, ", 1: "tomorrow, "}.get(days)
    if day is None:
        day = f"{value:%A}, " if 1 < days < 7 else f"{value.day} {value:%b}, "
    return day + clock(value)


def greeting(now: datetime) -> str:
    return "Good morning" if 4 <= now.hour < 12 else "Good afternoon" if 12 <= now.hour < 17 else "Good evening"


def weather_alert(data: dict | None) -> tuple[str, str] | None:
    """(headline, reason) when today's weather needs action, else None."""
    data = data or {}
    for city in data.get("cities") or ([data] if data.get("current") else []):
        today = (city.get("daily") or [{}])[0]
        place = city.get("short") or city.get("name")
        where = f" in {place}" if place else ""
        text = f"{today.get('condition') or ''} {(city.get('current') or {}).get('condition') or ''}".lower()
        chance, high = today.get("precip_chance"), today.get("temp_max")
        if "snow" in text:
            return "Wrap up warm today.", f"Snow is expected{where}."
        if isinstance(chance, (int, float)) and chance >= RAIN_LIKELY:
            n = f"{chance:.0f}"
            article = "an" if n.startswith("8") or n in ("11", "18") else "a"
            return "Take an umbrella today.", f"There's {article} {n}% chance of rain{where}."
        limit = 100 if "F" in ((city.get("units") or {}).get("temp") or "") else 38
        if isinstance(high, (int, float)) and high >= limit:
            return "Stay cool today.", f"It will reach {high:.0f}°{where}."
    return None


def _count(n: int, more: bool = False) -> str:
    word = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five"}.get(n, str(n))
    return f"{word}{' more' if more else ''} thing{'s are' if n != 1 else ' is'} ready"


def _short(text: str, limit: int = 110) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def plain(markdown: str) -> str:
    """The first line of a result that says something, without its formatting."""
    for line in (markdown or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "|", "---", "![")):
            continue
        line = re.sub(r"^(?:[-*+>]|\d+[.)])\s+", "", line)
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"[*_`]{1,3}(\S(?:.*?\S)?)[*_`]{1,3}", r"\1", line).strip()
        if line:
            return line
    return ""


def gist(s: dict) -> str:
    """One line for a result that is still closed."""
    data, text = s.get("run_data") or {}, s.get("run_summary") or ""
    if s["use_case"] == "events" and data.get("events"):
        first, others = data["events"][0], len(data["events"]) - 1
        try:
            on = f" on {datetime.fromisoformat(first['date']):%A}"
        except (KeyError, TypeError, ValueError):
            on = ""
        return f"{_short(first.get('name') or 'An event', 70)}{on}{f', and {others} more' if others else ''}."
    if s["use_case"] in ("prospect_brief", "thirty_sec_pitch"):  # the line to say comes first
        text = next((line for line in text.splitlines() if line.startswith(">") and line.strip("> ")), text)
    return _short(plain(text))


def sky(sections: list[dict], now: datetime) -> dict:
    """The top of the page: today's weather when the person follows it, else just the time of day."""
    night = now.hour >= 19 or now.hour < 5
    look = {"kind": "night" if night else "plain", "temp": "", "line": "", "id": None}
    for s in sections:
        data = s.get("run_data") or {}
        city = next((c for c in data.get("cities") or ([data] if data.get("current") else []) if c.get("current")), None)
        if s["use_case"] != "weather" or not s["fresh"] or not city:
            continue
        current, first = city["current"], (city.get("daily") or [{}])[0]
        text, chance = f"{first.get('condition') or ''} {current.get('condition') or ''}".lower(), first.get("precip_chance")
        wet = isinstance(chance, (int, float)) and chance >= RAIN_LIKELY
        if isinstance(current.get("temp"), (int, float)):
            look["temp"] = f"{current['temp']:.0f}°"
        look["line"], look["id"] = current.get("condition") or "", s["id"]
        look["place"] = city.get("short") or city.get("name") or ""
        if "snow" in text:
            look["kind"], look["line"] = "snow", "Snow today"
        elif wet:
            look["kind"], look["line"] = "rain", "Rain likely today"
        elif not night:
            look["kind"] = "sun" if re.search("clear|sun", text) else "cloud"
        break
    return look


def build(user: dict, sections: list[dict], now: datetime | None = None) -> dict:
    tz = zone(user)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    ready, failed, running, waiting, day, upcoming = [], [], [], [], [], []
    for s in sections:
        ended = s["run_finished_at"].astimezone(tz) if s.get("run_finished_at") else None
        nxt = s["next_run_at"].astimezone(tz) if s["active"] and s.get("next_run_at") else None
        status, fresh = s.get("run_status"), bool(ended and ended.date() == now.date())
        item = {**s, "fresh": fresh, "when": when(ended, now) if ended else "",
                "next": when(nxt, now) if nxt else ""}
        {"succeeded": ready, "partial": ready, "failed": failed, "running": running}.get(status, waiting).append(item)

        if status == "running":
            day.append((now.time(), s, "Working on it", "now"))
        elif fresh:
            day.append((ended.time(), s, "Ready" if status in READY else "Didn't work", "ready" if status in READY else "bad"))
        if nxt:
            upcoming.append((nxt, s))
            if nxt.date() == now.date():
                day.append((nxt.time(), s, "Coming up", "next"))

    ready.sort(key=lambda s: s["run_finished_at"], reverse=True)
    fresh = [s for s in ready if s["fresh"]]
    for s in ready:
        s["gist"] = gist(s)
    alert = next((a for a in (weather_alert(s.get("run_data")) for s in fresh if s["use_case"] == "weather") if a), None)
    following = min(upcoming, key=lambda u: u[0], default=None)
    next_text = f"{following[1]['title']} comes next: {when(following[0], now)}." if following else ""

    if alert:
        headline, lead = alert
        if len(fresh) > 1:
            lead += f" {_count(len(fresh) - 1, more=True)} for you below."
    elif fresh:
        headline, lead = _count(len(fresh)) + " for you.", next_text
    elif running:
        headline, lead = "I'm working on it now.", "This page updates by itself when the results arrive."
    elif failed and not ready:
        headline, lead = "Something needs your help.", "I couldn't get everything. You can try again below."
    elif following:
        headline, lead = "Nothing new yet today.", next_text
    else:
        headline, lead = "Everything is paused.", "Switch a routine back on when you want me to start again."
    upcoming.sort(key=lambda u: u[0])
    today_only = [u for u in upcoming if u[0].date() == now.date()]
    later = [{"time": clock(t) if today_only else when(t, now), "title": s["title"], "id": s["id"], "use_case": s["use_case"]}
             for t, s in (today_only or upcoming[:3])]
    later += [{"time": "", "title": s["title"], "id": s["id"], "use_case": s["use_case"]}
              for s in waiting if s["use_case"] == "team_report" and not s["next"]]
    return {"greeting": f"{greeting(now)}, {(user.get('full_name') or 'there').split()[0]}.", "headline": headline,
            "lead": lead, "date": f"{now:%A} {now.day} {now:%B}", "saved_at": clock(now),
            "ready": ready, "failed": failed, "running": running, "waiting": waiting,
            "day": [{"time": clock(t), "title": s["title"], "id": s["id"], "state": state, "tone": tone}
                    for t, s, state, tone in sorted(day, key=lambda d: d[0])],
            "next": next_text, "later": later, "later_title": "Later today" if today_only else "Coming up",
            "sky": sky(ready, now)}


# ---------------------------------------------------------------------------- the ask box

_KINDS = (  # first match wins
    ("team", r"team (?:weekly )?reports?|weekly reports?"),
    ("weather", r"weather|forecast|rain|umbrella|temperature"),
    ("events", r"events?|concerts?|gigs?|festivals?|theatre|things to do"),
    ("thirty_sec_pitch", r"pitch|elevator|30[- ]?seconds?|shorten"),
    ("prospect_brief", r"research|prospects?|clients?|compan(?:y|ies)|brief on|brief about"),
    ("news", r"news|headlines?|stories|updates?|follow|latest"),
)
_STOP = re.compile(r"\b(?:every|each|daily|weekly|today|tonight|tomorrow|this|next|at \d|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)"
                   r"|[?!.;\n]", re.I)
_FILLER = {"a", "an", "the", "me", "my", "i", "want", "to", "please", "can", "could", "you", "send", "get", "give", "show",
           "tell", "follow", "find", "read", "need", "like", "would", "some", "any", "with", "for", "of", "in", "and",
           "news", "headline", "headlines", "stories", "updates", "update", "latest", "morning", "about", "on",
           "research", "company", "client", "prospect", "brief", "write", "prepare", "meeting", "up"}


def _trim(words: str) -> str:
    """Drop filler words from both ends."""
    parts = _STOP.split(words, maxsplit=1)[0].replace(",", " , ").split()
    while parts and parts[0].lower() in _FILLER | {","}:
        parts.pop(0)
    while parts and parts[-1].lower() in _FILLER | {","}:
        parts.pop()
    return " ".join(parts).replace(" ,", ",")[:100]


def understand(text: str) -> tuple[str, dict] | None:
    """(use case, form values to start with) for a request typed in the ask box, or None if unclear.

    It only fills in the form: the user checks it and saves it.
    """
    text = " ".join((text or "").split())[:300]
    kind = next((k for k, words in _KINDS if re.search(rf"\b(?:{words})\b", text, re.I)), None)
    if kind is None:
        return None
    if kind in ("weather", "events"):
        m = re.search(r"\b(?:in|near|around|for)\s+(.+)", text, re.I)
        return kind, {"place": _trim(m.group(1)) if m else ""}
    if kind in ("news", "prospect_brief"):
        m = re.search(r"\b(?:about|on)\s+(?!(?:mon|tues|wednes|thurs|fri|satur|sun)day)(.+)", text, re.I)
        found = _trim(m.group(1)) if m else ""
        return kind, {"topics" if kind == "news" else "company": found or _trim(text)}
    return kind, {}


# ---------------------------------------------------------------------------- first visit

# What a new user can tick: use case, what it does, an example of the result, and the one thing it needs to know.
STARTERS = (
    {"key": "weather", "name": "Check the weather", "example": "“Take an umbrella, there's an 80% chance of rain.”",
     "field": "location_query", "label": "Which city?", "placeholder": "Pune, India", "place": True},
    {"key": "news", "name": "Follow the news I care about", "example": "“Two stories on AI today, with links to each source.”",
     "field": "topics", "label": "Which topics? Separate them with commas.", "placeholder": "AI, wealth management"},
    {"key": "prospect_brief", "name": "Prepare me for a client",
     "example": "“Here's what's new at the company, and an opening line.”",
     "field": "company_name", "label": "Which company?", "placeholder": "Company name"},
    {"key": "thirty_sec_pitch", "name": "Shorten what I want to say", "example": "“Your long email as a 30-second pitch.”",
     "field": "source_text", "label": "Paste your email, notes or idea.", "placeholder": "", "long": True},
    {"key": "events", "name": "Find things to do nearby", "example": "“Three concerts within 10 miles this week.”",
     "field": "location_query", "label": "Near which place?", "placeholder": "London, UK", "place": True},
)

"""What is shown next to a spoken answer: weather, news, a comparison, steps, a story, and the look on the assistant's face.

Weather and news cards are made from what the service sent, so the model can't get a number wrong. The rest the model writes as notes
in square brackets inside its answer. They are taken out while the answer is still being written, before any of it is read out.
A screen only shows things: nothing here can change anything.
"""
from __future__ import annotations

import copy
import random
import re

MOODS = ("glad", "surprised", "sleepy", "thinking")
MOST_ROWS, MOST_STEPS, MOST_NEWS, MOST_DAYS, LONGEST_NOTE = 6, 12, 3, 4, 500
_NOTE = re.compile(rf"\s*(?:({'|'.join(MOODS)})|(story|compare|row|steps|step)\s*:\s*(.+?))\s*", re.I | re.S)
_BEGINS = re.compile(rf"\[\s*(?:{'|'.join(MOODS)}|story|compare|row|steps?)\b", re.I)

ABOUT_NOTES = """You can put notes in square brackets into your reply. The app takes them out before anything is read aloud. Write the names of the notes in \
English, whatever language you talk in, and use one only when it helps.
- [glad], [surprised], [sleepy] or [thinking] changes the look on your face. Put it right before the words it belongs to, at most two in a reply.
- When they want to choose between things: [compare: title | first | second], then two to six notes [row: what is compared | about the first | about the \
second], a few words each. Say out loud only which one you would take and why.
- When they want to do something in order, such as a recipe or a repair: [steps: title], then one [step: …] for each step, one or two sentences each. Say out \
loud only one short sentence to begin with. The app reads the steps one at a time, when they say next, so never say the steps yourself.
- When you tell a story: begin with [story: title] and use the looks as the story goes. Tell it in short spoken sentences, about a hundred and fifty words, and \
stop at a good moment to ask if you should go on. For a bedtime story, end calm and [sleepy]."""

# Said while something is being looked up, because silence sounds like a lost line.
WAIT = {"en": ("Let me have a look.", "Hang on, I'm checking.", "Good question, give me a second.", "One moment, I'm looking that up."),
        "hi": ("एक सेकंड, देखता हूँ।", "रुकिए, अभी पता करता हूँ।"), "gu": ("એક સેકન્ડ, જોઈ લઉં.", "ઊભા રહો, હમણાં શોધું છું."),
        "mr": ("एक सेकंद, बघतो.", "थांबा, आत्ता शोधतो."), "bn": ("এক সেকেন্ড, দেখছি।", "দাঁড়ান, এখনই খুঁজে দেখছি।"),
        "ta": ("ஒரு நொடி, பார்க்கிறேன்.",), "te": ("ఒక్క క్షణం, చూస్తాను.",), "es": ("Un segundo, lo miro.", "Déjame ver."),
        "fr": ("Une seconde, je regarde.", "Attends, je vérifie."), "de": ("Moment, ich schaue nach.", "Eine Sekunde, ich sehe mal.")}


def wait(lang: str) -> str:
    return random.choice(WAIT.get(lang, WAIT["en"]))


def _short(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


class Notes:
    """Takes the notes out of an answer, also when it comes a few letters at a time. show(line) gets {"mood": …} or {"screen": …}."""

    def __init__(self, show):
        self.show, self.held, self.screen = show, "", None

    def take(self, words: str, before=None) -> str:
        """The words without notes. before(text) is given what comes ahead of a note, so that it can be read out first."""
        self.held += words
        out = ""
        while (i := self.held.find("[")) >= 0:
            out, self.held = out + self.held[:i], self.held[i:]
            j = self.held.find("]")
            if j < 0:
                if len(self.held) <= LONGEST_NOTE:
                    return out               # the rest of the note is still coming
                out, self.held = out + "[", self.held[1:]
                continue
            note, self.held = self.held[1:j], self.held[j + 1:]
            m = _NOTE.fullmatch(note)
            if not m:
                out += f"[{note}]"
                continue
            if before:
                before(out)
                out = ""
            self._read(m)
        out, self.held = out + self.held, ""
        return out

    def rest(self) -> str:
        """What was held back at the end: a note that was never closed is not for them to hear."""
        held, self.held = self.held, ""
        return "" if _BEGINS.match(held) else held

    def _read(self, m: re.Match) -> None:
        if m.group(1):
            self.show({"mood": m.group(1).lower()})
            return
        kind, parts = m.group(2).lower(), [_short(p, 300) for p in m.group(3).split("|")]
        now = self.screen or {}
        if kind == "story":
            self.screen = {"kind": "story", "title": parts[0][:100]}
        elif kind == "compare" and 3 <= len(parts) <= 4 and all(parts):
            self.screen = {"kind": "compare", "title": parts[0][:100], "names": [p[:40] for p in parts[1:]], "rows": []}
            return                           # shown with its first row
        elif kind == "row" and now.get("kind") == "compare" and len(parts) == len(now["names"]) + 1 and len(now["rows"]) < MOST_ROWS:
            now["rows"].append([p[:90] for p in parts])
        elif kind == "steps":
            self.screen = {"kind": "steps", "title": parts[0][:100], "steps": []}
            return
        elif kind == "step":
            if now.get("kind") != "steps":
                self.screen = now = {"kind": "steps", "title": "", "steps": []}
            if len(now["steps"]) >= MOST_STEPS:
                return
            now["steps"].append(_short(m.group(3), 300))
        else:
            return
        self.show({"screen": copy.deepcopy(self.screen)})


def weather(place: str, data: dict, provider: str = "") -> dict | None:
    now, days = data.get("current") or {}, data.get("daily") or []
    if now.get("temp") is None:
        return None
    whole = lambda x: round(x) if isinstance(x, (int, float)) else None
    return {"kind": "weather", "title": _short(place, 80), "now": whole(now["temp"]), "feels": whole(now.get("feels_like")), "condition": _short(now.get("condition"), 60),
            "days": [{"date": str(d.get("date"))[:10], "condition": _short(d.get("condition"), 60), "min": whole(d.get("temp_min")), "max": whole(d.get("temp_max")),
                      "rain": whole(d.get("precip_chance"))} for d in days[:MOST_DAYS]],
            "by": {"open_meteo": "Open-Meteo", "weatherapi": "WeatherAPI.com"}.get(provider, "")}


def news(topic: str, articles: list[dict]) -> dict | None:
    items = [{"title": _short(a.get("title"), 160), "source": _short(a.get("source"), 60), "url": a["url"]}
             for a in articles if a.get("title") and str(a.get("url") or "").startswith(("https://", "http://"))][:MOST_NEWS]
    return {"kind": "news", "title": _short(topic, 80), "items": items} if items else None


def of_result(section: dict, data) -> dict | None:
    """The card for what a routine found."""
    if section["use_case"] == "weather" and isinstance(data, dict):
        city = (data.get("cities") or [data])[0]
        return weather(city.get("name") or city.get("short") or section["title"], city)
    if section["use_case"] == "news" and isinstance(data, dict):
        return news(section["title"], data.get("articles") or [])
    return None

"""What is shown next to a spoken answer: weather, news, prices, scores, a player, a comparison, steps, a quiz, phrases, a story, and the look on the assistant's face.

Cards with facts are made from what the service sent, so the model can't get a number wrong. The rest the model writes as notes
in square brackets inside its answer. They are taken out while the answer is still being written, before any of it is read out.
A screen only shows things: nothing here can change anything.
"""
from __future__ import annotations

import copy
import random
import re
from urllib.parse import quote_plus

from . import helpers

MOODS = ("glad", "surprised", "sleepy", "thinking")
MOST_ROWS, MOST_STEPS, MOST_NEWS, MOST_DAYS, LONGEST_NOTE = 6, 12, 3, 4, 500
MOST_ASKS, MOST_PHRASES, MOST_VIDEOS, MOST_MATCHES = 10, 10, 6, 3
_NOTE = re.compile(rf"\s*(?:({'|'.join(MOODS)})|(right|wrong)|(story|compare|row|steps|step|quiz|ask|practice|phrase|game|as)\s*:\s*(.+?))\s*", re.I | re.S)
_BEGINS = re.compile(rf"\[\s*(?:{'|'.join(MOODS)}|right|wrong|story|compare|row|steps?|quiz|ask|practice|phrase|game|as)\b", re.I)

ABOUT_NOTES = """You can put notes in square brackets into your reply. The app takes them out before anything is read aloud. Write the names of the notes in \
English, whatever language you talk in, and use one only when it helps.
- [glad], [surprised], [sleepy] or [thinking] changes the look on your face. Put it right before the words it belongs to, at most two in a reply.
- When they want to choose between things: [compare: title | first | second], then two to six notes [row: what is compared | about the first | about the \
second], a few words each. Say out loud only which one you would take and why.
- When they want to do something in order, such as a recipe or a repair: [steps: title], then one [step: …] for each step, one or two sentences each. Say out \
loud only one short sentence to begin with. The app reads the steps one at a time, when they say next, so never say the steps yourself.
- When you tell a story: begin with [story: title] and use the looks as the story goes. Tell it in short spoken sentences, about a hundred and fifty words, and \
stop at a good moment to ask if you should go on. For a bedtime story, end calm and [sleepy].
- For a quiz: [quiz: title], then five notes [ask: question | right answer | wrong answer | another wrong answer], the right one always first: the app mixes \
them, reads the questions out and counts. Answers of a few words, and be sure of your facts. Say out loud only one short sentence to begin with. If a quiz is on \
the screen and they answer its question in other words, begin with [right] or [wrong] and react in one sentence: the app goes on by itself.
- When they want to practise a language or learn phrases: [practice: title | code of that language, such as es, hi or en], then three to six notes \
[phrase: the words in that language | what they mean]. The app reads each one in that language, so say out loud only one short sentence in the language you talk in.
- When they want to play a game on the screen: [game: name | level], where name is xo (X and O, noughts and crosses, tic-tac-toe), four (four in a row, connect four), hands (stone paper scissors, \
rock paper scissors), number (guess my number), snakes (snakes and ladders) or memory (memory cards, matching pairs), and level is normal, or easy or hard if they say so. The app explains it, plays your moves and reads them out, so never explain it or name a move yourself: \
say one short playful sentence. These six are the only ones you have; if they only ask for a game, ask which of them they'd like, and use no note yet.

""" + helpers.ABOUT

# Said while something is being looked up, because silence sounds like a lost line.
WAIT = {"en": ("Let me have a look.", "Hang on, I'm checking.", "Give me a second.", "One moment, I'm looking that up."),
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
        if m.group(2):
            self.show({"mark": m.group(2).lower() == "right"})
            return
        kind, parts = m.group(3).lower(), [_short(p, 300) for p in m.group(4).split("|")]
        if kind == "as":
            if who := helpers.label(parts[0].lower()):
                self.show({"helper": who})
            return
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
            now["steps"].append(_short(m.group(4), 300))
        elif kind == "quiz":
            self.screen = {"kind": "quiz", "title": parts[0][:100], "asks": []}
            return
        elif kind == "ask" and now.get("kind") == "quiz" and 3 <= len(parts) <= 5 and all(parts) and len({p.lower() for p in parts[1:]}) == len(parts) - 1 \
                and len(now["asks"]) < MOST_ASKS:
            options = random.sample(parts[1:], len(parts) - 1)
            now["asks"].append({"ask": parts[0], "options": [o[:90] for o in options], "right": options.index(parts[1])})
        elif kind == "game":
            self.screen = game(*(p.lower() for p in parts[:2]))
        elif kind == "practice" and len(parts) == 2 and re.fullmatch(r"[a-zA-Z]{2}(-[a-zA-Z]{2})?", parts[1]):
            self.screen = {"kind": "practice", "title": parts[0][:100], "lang": parts[1][:2].lower(), "phrases": []}
            return
        elif kind == "phrase" and now.get("kind") == "practice" and len(parts) == 2 and all(parts) and len(now["phrases"]) < MOST_PHRASES:
            now["phrases"].append([p[:160] for p in parts])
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


def player(wanted: str, videos: list[dict]) -> dict:
    """What can be played here, and always a way to YouTube itself."""
    return {"kind": "player", "title": _short(wanted, 100), "items": videos[:MOST_VIDEOS],
            "more": "https://www.youtube.com/results?search_query=" + quote_plus(_short(wanted, 100))}


GAMES = {"xo": "X and O", "four": "Four in a row", "hands": "Stone, paper, scissors", "number": "Guess my number", "snakes": "Snakes and ladders", "memory": "Memory cards"}
_SPOKEN = {"xo": r"x (?:and|&|or) [o0]|tic.?tac.?toe|noughts and crosses", "four": r"(?:four|4) in a row|connect (?:four|4)",
           "hands": r"(?:stone|rock)s?,? papers?,?(?: and| or)? scissors?", "number": r"guess (?:my|the|your|a) number|number guessing",
           "snakes": r"snakes?(?: and| &| n)? ladders?", "memory": r"memory (?:cards?|game)|(?:matching|find the) (?:pairs|cards)"}


def game(*asked: str) -> dict:
    """A game, by its name and level in any order. The page plays it: see static/game.js and games.js."""
    name = next((a for a in asked if a in GAMES), "xo")
    return {"kind": "game", "game": name, "title": GAMES[name], "level": next((a for a in asked if a in ("easy", "hard")), "normal")}


def spoken_game(text: str) -> str:
    """The game these words ask for, or ""."""
    return next((k for k, words in _SPOKEN.items() if re.search(rf"\b(?:{words})\b", text, re.I)), "")


def shares(found: list[dict], by: str) -> dict | None:
    return {"kind": "shares", "title": found[0]["name"], **{k: found[0].get(k) for k in ("symbol", "price", "currency", "change", "percent", "day")}, "by": by} if found else None


def scores(matches: list[dict], team: str, by: str) -> dict | None:
    return {"kind": "scores", "title": _short(team, 60) or "Cricket", "items": matches[:MOST_MATCHES], "by": by} if matches else None


def trains(start: str, end: str, found: list[dict], day: str) -> dict:
    return {"kind": "trains", "title": f"{_short(start, 40)} to {_short(end, 40)}", "day": day, "count": len(found),
            "items": [{k: t[k] for k in ("number", "name", "from", "leaves", "to", "arrives", "takes", "days", "sure")} for t in found[:12]]}


def train(found: dict) -> dict:
    return {"kind": "train", "title": f"{found['number']} {found['name']}"[:120], "days": found["days"], "stops": found["stops"]}


def _swiggy(dish: str) -> str:
    return "https://www.swiggy.com/search?query=" + quote_plus(dish)


def swiggy(dish: str) -> dict:
    return {"kind": "swiggy", "title": dish[:1].upper() + dish[1:], "link": _swiggy(dish)}


def food(wanted: str, rows: list[dict], practice: bool) -> dict:
    return {"kind": "food", "title": wanted[:1].upper() + wanted[1:], "practice": practice, "link": _swiggy(wanted), "items": [{k: d[k] for k in ("number", "name", "place", "price", "veg", "rating")} for d in rows]}


def mails(rows: list[dict], when) -> dict:
    return {"kind": "mail", "title": "Your mail", "items": [{"who": m["from_name"] or m["from_email"] or "Unknown sender", "about": m["subject"] or "No subject",
                                                             "when": when(m), "unread": m["unread"]} for m in rows]}


def letter(m: dict, when: str, text: str) -> dict:
    return {"kind": "mail", "title": m["subject"] or "No subject", "who": m["from_name"] or "", "email": m["from_email"], "when": when, "text": text[:6000], "link": m["link"], "app": "Outlook" if m.get("kind") == "outlook" else "Gmail"}


def movies(wanted: str, found: list[dict], region: str) -> dict | None:
    return {"kind": "movies", "title": _short(wanted, 80) or "In cinemas now", "region": region, "items": [
        {k: m.get(k) for k in ("title", "year", "kind", "rating", "about", "where", "buy")} for m in found[:4]]} if found else None


def of_result(section: dict, data) -> dict | None:
    """The card for what a routine found."""
    if section["use_case"] == "weather" and isinstance(data, dict):
        city = (data.get("cities") or [data])[0]
        return weather(city.get("name") or city.get("short") or section["title"], city)
    if section["use_case"] == "news" and isinstance(data, dict):
        return news(section["title"], data.get("articles") or [])
    return None

"""Trains in India, from the official printed timetable of 2026. The file is part of the app: nothing is asked of anybody, so nobody learns
where the person travels. It knows planned times and days only: no delays, seats, fares, platforms or cancellations.
"""
from __future__ import annotations

import difflib
import gzip
import json
import re
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).parent.parent / "data" / "trains-2026.json.gz"
DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
# A city has several stations, and people still use the old names. Each is the start of a station's name.
CITIES = {"mumbai": "mumbai|dadar|bandra t|lokmanya|kurla", "delhi": "delhi|new delhi|nizamuddin|h nizamuddin|hazrat nizamuddin|anand vihar", "kolkata": "kolkata|howrah|sealdah|shalimar|santragachi",
          "bengaluru": "ksr bengaluru|bengaluru|yesvantpur|smvt|sir m v", "chennai": "mgr chennai|chennai|tambaram", "hyderabad": "hyderabad|secunderabad|kacheguda|lingampalli|charlapalli",
          "ahmedabad": "ahmedabad|sabarmati", "goa": "madgaon|thivim|karmali|vasco", "varanasi": "varanasi|banaras", "patna": "patna|rajendra nagar|danapur|patliputra"}
OLD = {"bombay": "mumbai", "calcutta": "kolkata", "bangalore": "bengaluru", "madras": "chennai", "baroda": "vadodara", "poona": "pune", "allahabad": "prayagraj",
       "benares": "varanasi", "banaras": "varanasi", "kashi": "varanasi", "mysore": "mysuru", "trivandrum": "thiruvananthapuram", "cochin": "ernakulam", "kochi": "ernakulam",
       "mangalore": "mangaluru", "vizag": "visakhapatnam", "ahmednagar": "ahaliyanagar", "ayodhya": "ayodhya", "hospet": "hosapete", "bellary": "balari"}


def _plain(name: str) -> str:
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]", " ", name.lower()).split() if w not in ("jn", "junction", "station", "railway"))


@lru_cache(maxsize=1)
def _all() -> tuple[list[dict], dict[str, set], Counter]:
    """(the trains, station code: the plain names it is printed with, how many trains stop at each plain name)"""
    with gzip.open(FILE) as f:
        data = json.load(f)
    count = Counter(p for t in data["trains"] for p in {_plain(s[1]) for s in t["stops"]})
    codes = {s[0]: {_plain(s[1])} for s in data["stations"]}
    for t in data["trains"]:
        for s in t["stops"]:
            if s[0]:
                codes.setdefault(s[0], set()).add(_plain(s[1]))
    return data["trains"], codes, count


def places(asked: str) -> set[str]:
    """The stations, by plain name, that a city or station name stands for."""
    _, codes, count = _all()
    asked = asked.split(",")[0].strip()
    if asked.isupper() and asked in codes:
        return set(codes[asked])
    name = _plain(asked)
    if not name:
        return set()
    name = OLD.get(name, name)
    starts = tuple(CITIES.get(name, name).split("|"))
    found = {p for p in count if any(p == s or p.startswith(s + " ") for s in starts)}
    found = found or {p for p in count if f" {name} " in f" {p} "}
    return found.union(*(same for same in codes.values() if same & found))   # one station is printed with several spellings


def like(asked: str) -> list[str]:
    return [n.title() for n in difflib.get_close_matches(_plain(asked), list(_all()[2]), 3, .7)]


def _in_season(train: dict, day: date) -> bool:
    """Some trains have other times in the monsoon, and are printed once for each."""
    window = train.get("valid")
    if not window:
        return True
    now, a, b = day.strftime("%m-%d"), window["from"], window["to"]
    return a <= now <= b if a <= b else now >= a or now <= b


def _runs(train: dict, stop: list, day: date) -> bool | None:
    """Does it stop there on that day? None when the timetable doesn't say."""
    if not _in_season(train, day):
        return False
    if train["days"] is not None and len(train["days"]) == 7:
        return True
    if train["days"] is None or stop[4] is None:
        return None
    return DAYS[(day - timedelta(days=stop[4] - 1)).weekday()] in train["days"]


def _days_at(train: dict, stop: list) -> str:
    if train["days"] is None:
        return ""
    if len(train["days"]) == 7:
        return "every day"
    if stop[4] is None:
        return ""
    return ", ".join(SHORT[i] for i in sorted((DAYS.index(d) + stop[4] - 1) % 7 for d in train["days"]))


def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:5])


def _takes(a: list, b: list, stops: list) -> int:
    """Minutes from leaving a to reaching b. The clock only goes forward, so each time it goes back a day has passed."""
    i, j = stops.index(a), stops.index(b)
    total, last = 0, _minutes(a[3])
    for s in stops[i + 1:j + 1]:
        for clock in ((s[2] or s[3],) if s is b else (s[2], s[3])):
            if clock:
                total += (_minutes(clock) - last) % 1440
                last = _minutes(clock)
    return total


def between(start: str, end: str, day: date | None = None, after: str = "") -> list[dict]:
    """Direct trains, in the order they leave. With a day: only those that run then, or may."""
    a, b = places(start), places(end)
    out, seen = [], set()
    if not a or not b or a & b:
        return []
    for t in _all()[0]:
        stops = t["stops"]
        on = next((s for s in stops if s[3] and _plain(s[1]) in a), None)
        off = next((s for s in stops[stops.index(on) + 1:] if (s[2] or s[3]) and _plain(s[1]) in b), None) if on else None
        if not off:
            continue
        runs = _runs(t, on, day) if day else _in_season(t, date.today())
        if runs is False or (after and on[3] < after) or (t["n"], on[3]) in seen:
            continue
        seen.add((t["n"], on[3]))
        takes = _takes(on, off, stops)
        out.append({"number": t["n"], "name": t["name"], "from": on[1], "leaves": on[3], "to": off[1], "arrives": off[2] or off[3], "takes": takes,
                    "days": _days_at(t, on), "sure": runs is True and bool(_days_at(t, on)), "classes": t["classes"] or []})
    return sorted(out, key=lambda x: (x["leaves"], x["takes"]))


def train(asked: str, day: date | None = None) -> dict | None:
    """One train by number or name, with its stops."""
    number = re.search(r"\b\d{5}\b", asked)
    if number:
        found = [t for t in _all()[0] if t["n"] == number.group()]
    else:
        words = [w for w in _plain(asked).split() if w not in ("train", "express", "exp", "the")]
        found = [t for t in _all()[0] if words and all(w in _plain(t["name"]).split() for w in words)]
    if day:
        found = [t for t in found if _runs(t, t["stops"][0], day) is not False] or found
    found = [t for t in found if _in_season(t, day or date.today())] or found
    if not found:
        return None
    t = found[0]
    return {"number": t["n"], "name": t["name"], "days": _days_at(t, t["stops"][0]), "classes": t["classes"] or [],
            "others": sorted({f"{x['n']} {x['name']}" for x in found if x["n"] != t["n"]})[:4],
            "stops": [{"name": s[1], "arrives": s[2], "leaves": s[3], "day": s[4]} for s in t["stops"] if s[2] or s[3]]}

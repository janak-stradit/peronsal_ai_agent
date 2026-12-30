"""What the giant wears. A festival the person chose comes first, on its days; then their everyday outfit; then just the scarf.
The app never guesses a religion or a job: nothing is worn unless the person picked it, except the party clothes at New Year.

An outfit is a folder static/giant/<name>/ with the same five pictures as the plain giant. One without pictures is not offered."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .services import ServiceError

PICTURES = Path(__file__).parent / "static" / "giant"
POSES = ("rest", "wave", "wave2", "work", "shy")
JOBS = {"doctor": "Doctor", "chef": "Chef", "builder": "Builder", "teacher": "Teacher", "business": "Business"}
FESTIVALS = {"new-year": "New Year", "holi": "Holi", "eid": "Eid", "independence-day": "Independence Day (India)",
             "navratri": "Navratri", "diwali": "Diwali", "christmas": "Christmas"}

WISHES = {"new-year": "Happy New Year!", "holi": "Happy Holi!", "eid": "Eid Mubarak!", "independence-day": "Happy Independence Day!",
          "navratri": "Happy Navratri!", "diwali": "Happy Diwali!", "christmas": "Merry Christmas!"}

# (first month, day, last month, day), the same every year
FIXED = {"new-year": ((12, 31, 12, 31), (1, 1, 1, 1)), "independence-day": ((8, 15, 8, 15),), "christmas": ((12, 24, 12, 25),)}
# These move every year, so each year is added by hand from published calendars. Eid depends on the moon: two days are given.
MOVING = {
    "holi": ((date(2027, 3, 22), date(2027, 3, 23)),),
    "eid": ((date(2027, 3, 10), date(2027, 3, 11)), (date(2027, 5, 17), date(2027, 5, 18))),
    "navratri": ((date(2027, 9, 30), date(2027, 10, 8)),),
    "diwali": ((date(2027, 10, 28), date(2027, 10, 30)),),
}


def made(name: str) -> bool:
    return all((PICTURES / name / f"{p}.webp").is_file() for p in POSES)


def days(festival: str, year: int) -> list[tuple[date, date]]:
    """Its first and last days in a year; empty when that year isn't known yet."""
    if festival in FIXED:
        return sorted((date(year, a, b), date(year, c, d)) for a, b, c, d in FIXED[festival])
    return [(a, b) for a, b in MOVING.get(festival, ()) if a.year == year]


def coming(festival: str, today: date) -> date | None:
    """The first day it is worn from today on."""
    return next((max(a, today) for y in (today.year, today.year + 1) for a, b in days(festival, y) if b >= today), None)


def today_for(user: dict) -> date:
    try:
        return datetime.now(ZoneInfo(user.get("timezone") or "UTC")).date()
    except Exception:
        return datetime.now(ZoneInfo("UTC")).date()


def wears(user: dict | None, today: date | None = None) -> str:
    """The outfit for today, or '' for just the scarf."""
    if not user:
        return ""
    today = today or today_for(user)
    chosen = user.get("festivals") or []
    for f in FESTIVALS:
        if f in chosen and any(a <= today <= b for a, b in days(f, today.year)) and made(f):
            return f
    job = user.get("outfit") or ""
    return job if job in JOBS and made(job) else ""


def folder(user: dict | None) -> str:
    """Goes between static/giant/ and the name of the pose."""
    name = wears(user)
    return f"{name}/" if name else ""


def wish(user: dict | None) -> str:
    """What it says when tapped on a festival it is dressed for."""
    return WISHES.get(wears(user), "")


def choices(user: dict) -> dict:
    """For the Account page: what can be picked, and when each festival is next."""
    today, picked = today_for(user), user.get("festivals") or []
    def when(f):
        day = coming(f, today)
        return "" if not day else "Today" if day == today else "Tomorrow" if day == today + timedelta(days=1) else f"{day.day} {day:%B}"
    return {"jobs": [{"id": j, "name": n} for j, n in JOBS.items() if made(j)],
            "festivals": [{"id": f, "name": n, "when": when(f), "on": f in picked}
                          for f, n in sorted(FESTIVALS.items(), key=lambda x: coming(x[0], today) or date.max) if made(f)]}


def clean(outfit: str | None, festivals: list[str], before: list[str]) -> tuple[str, list[str]]:
    """Only what exists. A festival that isn't offered right now keeps the person's earlier choice."""
    outfit = outfit or ""
    if (outfit and (outfit not in JOBS or not made(outfit))) or any(f not in FESTIVALS for f in festivals):
        raise ServiceError(400, "I don't have those clothes.")
    return outfit, [f for f in FESTIVALS if (f in festivals if made(f) else f in before)]

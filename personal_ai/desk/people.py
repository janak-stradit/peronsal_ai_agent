"""People: who they are, when you last spoke, and their birthdays. Added by hand or from a contacts file."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta

from ..db import execute, query, query_one
from ..web.services import ServiceError
from .store import Desk, _id, _one, _text

MAX_IMPORT = 2000
FIELDS = """c.id, c.space_id, c.full_name, c.email, c.company, c.title, c.notes, c.important, c.quiet_days, c.birthday,
            (SELECT max(on_day) FROM desk.touches t WHERE t.contact_id = c.id) AS last_on"""


def everyone(d: Desk, q: str = "", limit: int = 500) -> list[dict]:
    like = "%" + re.sub(r"([\\%_])", r"\\\1", q[:100]) + "%"
    return query(d.conn, f"""SELECT {FIELDS} FROM desk.contacts c WHERE (c.full_name || ' ' || c.company || ' ' || c.email) ILIKE %s
                             ORDER BY c.important DESC, lower(c.full_name) LIMIT %s""", (like, limit))


def get(d: Desk, contact_id) -> dict:
    return _one(query_one(d.conn, f"SELECT {FIELDS} FROM desk.contacts c WHERE c.id = %s", (_id(contact_id),)))


def _birthday(value: str) -> str:
    """MM-DD from 1980-05-04, --05-04, 19800504 or 05-04; "" when it isn't one."""
    m = re.fullmatch(r"(?:\d{4}-?|--)?(\d{2})-?(\d{2})(?:T.*)?", (value or "").strip())
    if not m:
        return ""
    try:
        date(2024, int(m[1]), int(m[2]))
    except ValueError:
        return ""
    return f"{m[1]}-{m[2]}"


def _clean(v: dict) -> tuple:
    email = _text(v.get("email"), 254)
    if email and not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", email):
        raise ServiceError(400, "That email address doesn't look right.")
    try:
        quiet = int(v.get("quiet_days") or 90)
    except ValueError:
        quiet = 0
    if not 7 <= quiet <= 730:
        raise ServiceError(400, "Choose between 7 and 730 days.")
    if v.get("birthday") and not _birthday(v["birthday"]):
        raise ServiceError(400, "I didn't understand that birthday.")
    return (_text(v.get("full_name"), 120, "What's their name?"), email, _text(v.get("company"), 120), _text(v.get("title"), 120),
            _text(v.get("notes"), 2000), v.get("important") == "on", quiet, _birthday(v.get("birthday", "")))


def add(d: Desk, space_id, v: dict) -> dict:
    row = query_one(d.conn, """INSERT INTO desk.contacts (space_id, full_name, email, company, title, notes, important, quiet_days, birthday)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id, space_id""", (d.space(space_id)["id"], *_clean(v)))
    if v.get("last_on"):
        touch(d, row["id"], v["last_on"])
    return row


def change(d: Desk, contact_id, v: dict) -> None:
    execute(d.conn, """UPDATE desk.contacts SET full_name = %s, email = %s, company = %s, title = %s, notes = %s, important = %s,
                       quiet_days = %s, birthday = %s WHERE id = %s""", (*_clean(v), get(d, contact_id)["id"]))


def delete(d: Desk, contact_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.contacts WHERE id = %s RETURNING id", (_id(contact_id),)))


def touch(d: Desk, contact_id, on_day: str | date, note: str = "") -> None:
    if isinstance(on_day, str):
        try:
            on_day = date.fromisoformat(on_day)
        except ValueError:
            raise ServiceError(400, "I didn't understand that date.") from None
    if on_day > date.today() + timedelta(days=1):
        raise ServiceError(400, "That date is in the future.")
    c = get(d, contact_id)
    if not query_one(d.conn, "SELECT 1 AS x FROM desk.touches WHERE contact_id = %s AND on_day = %s AND note = %s", (c["id"], on_day, note)):
        execute(d.conn, "INSERT INTO desk.touches (space_id, contact_id, on_day, note) VALUES (%s, %s, %s, %s)",
                (c["space_id"], c["id"], on_day, _text(note, 300)))


def touches(d: Desk, contact_id) -> list[dict]:
    return query(d.conn, "SELECT on_day, note FROM desk.touches WHERE contact_id = %s ORDER BY on_day DESC LIMIT 20", (_id(contact_id),))


# ---------------------------------------------------------------------------- a contacts file

def read_file(name: str, raw: bytes) -> list[dict]:
    text = raw.decode("utf-8-sig", errors="replace")
    found = _vcards(text) if "BEGIN:VCARD" in text[:2000].upper() else _table(text)
    if not found:
        raise ServiceError(400, "I found no names in that file. Export your contacts as CSV or vCard and try again.")
    if len(found) > MAX_IMPORT:
        raise ServiceError(400, f"That's more than {MAX_IMPORT} people. Export a smaller group, such as the ones that matter most.")
    return found


def _vcards(text: str) -> list[dict]:
    out, now = [], None
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():  # long lines are folded
        key, _, value = line.partition(":")
        key = key.split(";")[0].split(".")[-1].upper()
        value = re.sub(r"\\n", " ", value, flags=re.I).replace("\\,", ",").replace("\\;", ";").strip()
        if key == "BEGIN":
            now = {}
        elif key == "END" and now is not None:
            if now.get("full_name"):
                out.append(now)
            now = None
        elif now is not None and value:
            field = {"FN": "full_name", "EMAIL": "email", "TITLE": "title", "BDAY": "birthday", "ORG": "company"}.get(key)
            if field:
                now.setdefault(field, value.split(";")[0] if key == "ORG" else value)
    return out


def _table(text: str) -> list[dict]:
    rows = csv.DictReader(io.StringIO(text))
    out = []
    for r in rows:
        r = {re.sub(r"[^a-z0-9]+", " ", (k or "").lower()).strip(): (v or "").strip() for k, v in r.items() if isinstance(v, (str, type(None)))}
        pick = lambda *names: next((r[n] for n in names if r.get(n)), "")  # noqa: E731
        name = pick("name", "full name", "display name") or f"{pick('first name', 'given name')} {pick('last name', 'family name')}".strip()
        if name:
            out.append({"full_name": name, "email": pick("email", "e mail address", "email address", "e mail 1 value", "primary email"),
                        "company": pick("company", "organization", "organization name", "organization 1 name"),
                        "title": pick("title", "job title", "position", "organization title", "organization 1 title"), "birthday": pick("birthday")})
    return out


def add_all(d: Desk, space_id, found: list[dict]) -> int:
    """Adds the ones not there yet, by email or else by name. Bad emails and birthdays are left out, not the person."""
    have = {(c["email"] or c["full_name"]).lower() for c in query(d.conn, "SELECT email, full_name FROM desk.contacts WHERE space_id = %s", (d.space(space_id)["id"],))}
    n = 0
    for v in found:
        v = {k: str(x)[:120] for k, x in v.items()}
        v["birthday"] = _birthday(v.get("birthday", ""))
        if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", v.get("email", "")):
            v["email"] = ""
        key = (v["email"] or v["full_name"]).lower()
        if key not in have:
            have.add(key)
            add(d, space_id, v)
            n += 1
    return n


# ---------------------------------------------------------------------------- what to point out

def next_birthday(mm_dd: str, today: date) -> date | None:
    if not mm_dd:
        return None
    month, day = int(mm_dd[:2]), int(mm_dd[3:])
    for year in (today.year, today.year + 1):
        try:
            when = date(year, month, day)
        except ValueError:
            when = date(year, 2, 28)
        if when >= today:
            return when
    return None


def signals(d: Desk, today: date) -> list[dict]:
    out = []
    for c in query(d.conn, f"SELECT {FIELDS} FROM desk.contacts c WHERE c.important OR c.birthday <> ''"):
        if c["important"] and c["last_on"] and (today - c["last_on"]).days >= c["quiet_days"]:
            out.append({"kind": "quiet", "contact": c, "days": (today - c["last_on"]).days})
        when = next_birthday(c["birthday"], today)
        if when and (when - today).days <= 3:
            out.append({"kind": "birthday", "contact": c, "when": when})
    return out

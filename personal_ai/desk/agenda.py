"""The person's calendar, read-only: from the private link that Google, Outlook and iCloud offer, or through google.py.

It shows what is coming up, with what the desk already knows about the people in each meeting.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlsplit

import requests

from ..db import as_json, execute, query, query_one
from ..web.services import ServiceError
from ..web.today import zone
from . import people, store
from .store import Desk, _id, _one, _text

log = logging.getLogger(__name__)
HOSTS = re.compile(r"(calendar\.google\.com|outlook\.live\.com|outlook\.office365\.com|outlook\.office\.com|p\d+-caldav\.icloud\.com)")
MAX_BYTES, MAX_EVENTS = 5_000_000, 500
BACK, AHEAD = timedelta(days=2), timedelta(days=14)
EVERY = timedelta(minutes=30)


def clean_link(link: str) -> str:
    """Only the known calendar services, so the server can't be sent to any other address."""
    link = re.sub(r"^webcal://", "https://", _text(link, 1000, "Paste the calendar's private link."), flags=re.I)
    u = urlsplit(link)
    if u.scheme != "https" or not HOSTS.fullmatch(u.netloc.lower()):
        raise ServiceError(400, "I can read calendars from Google, Outlook and iCloud. Copy the link that ends in .ics from there.")
    return link


def download(link: str) -> bytes:
    """The calendar file. Errors never contain the link."""
    try:
        with requests.get(clean_link(link), timeout=(5, 20), stream=True, allow_redirects=False) as r:
            if r.status_code != 200:
                raise ServiceError(502, "The calendar service said no. The link may have been reset: copy it again."
                                   if r.status_code in (401, 403, 404, 410) else "The calendar service didn't answer properly.")
            raw = b""
            for piece in r.iter_content(65536):
                raw += piece
                if len(raw) > MAX_BYTES:
                    raise ServiceError(413, "That calendar is too big for me to read.")
    except requests.RequestException:
        raise ServiceError(503, "I couldn't reach the calendar service.") from None
    return raw


def read(raw: bytes, start: datetime, end: datetime, tz) -> list[dict]:
    """The events between two moments, with repeating ones written out."""
    import icalendar
    import recurring_ical_events
    try:
        cal = icalendar.Calendar.from_ical(raw)
        found = recurring_ical_events.of(cal, skip_bad_series=True).between(start, end)
    except Exception:
        raise ServiceError(422, "I couldn't understand that calendar.") from None

    def moment(x) -> datetime:
        if not isinstance(x, datetime):
            x = datetime.combine(x, time())
        return x if x.tzinfo else x.replace(tzinfo=tz)
    out = {}
    for e in found:
        if str(e.get("STATUS", "")).upper() == "CANCELLED" or not e.get("DTSTART"):
            continue
        first = e["DTSTART"].dt
        starts = moment(first)
        ends = moment(e["DTEND"].dt) if e.get("DTEND") else starts + (e["DURATION"].dt if e.get("DURATION") else timedelta())
        who = e.get("ATTENDEE") or []
        crowd = []
        for a in (who if isinstance(who, list) else [who])[:50]:
            email = re.sub(r"^mailto:", "", str(a), flags=re.I).strip()
            if "@" in email:
                name = str(getattr(a, "params", {}).get("CN", "")).strip()
                crowd.append({"name": "" if name.lower() == email.lower() else name[:120], "email": email[:254].lower()})
        uid = str(e.get("UID", ""))[:300]
        out[(uid, starts)] = {"uid": uid, "title": str(e.get("SUMMARY") or "Busy").strip()[:300], "starts_at": starts, "ends_at": max(starts, ends),
                              "all_day": not isinstance(first, datetime), "place": str(e.get("LOCATION") or "").strip()[:300], "people": crowd}
    return sorted(out.values(), key=lambda x: x["starts_at"])[:MAX_EVENTS]


def add(d: Desk, space_id, name: str, link: str) -> dict:
    row = query_one(d.conn, """INSERT INTO desk.calendars (space_id, name, link) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING id""",
                    (d.space(space_id)["id"], _text(name, 60, "Give the calendar a name."), clean_link(link)))
    if row is None:
        raise ServiceError(409, "I'm reading that calendar already.")
    return row


def calendars(d: Desk) -> list[dict]:
    """Without the links: they are never shown again."""
    return query(d.conn, "SELECT id, space_id, name, read_at, problem, google_id FROM desk.calendars ORDER BY created_at")


def delete(d: Desk, calendar_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.calendars WHERE id = %s AND google_id IS NULL RETURNING id", (_id(calendar_id),)))


def keep(d: Desk, calendar_id, events: list[dict] | None, problem: str = "") -> None:
    """Replace the copy. After a failure the last good copy stays, and the page says how old it is."""
    c = query_one(d.conn, "SELECT id, space_id FROM desk.calendars WHERE id = %s", (_id(calendar_id),))
    if c is None:
        return  # removed in the meantime
    if events is None:
        execute(d.conn, "UPDATE desk.calendars SET tried_at = now(), problem = %s WHERE id = %s", (problem[:300], c["id"]))
        return
    execute(d.conn, "DELETE FROM desk.events WHERE calendar_id = %s", (c["id"],))
    for e in events:
        execute(d.conn, """INSERT INTO desk.events (space_id, calendar_id, uid, title, starts_at, ends_at, all_day, place, people)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)""",
                (c["space_id"], c["id"], e["uid"], e["title"], e["starts_at"], e["ends_at"], e["all_day"], e["place"], as_json(e["people"])))
    execute(d.conn, "UPDATE desk.calendars SET read_at = now(), tried_at = now(), problem = '' WHERE id = %s", (c["id"],))


def refresh(db, user: dict, deps, only=None) -> None:
    """Read the person's calendars that are due. db() opens a short transaction; none is held while downloading."""
    from . import google
    with db() as conn:
        with store.scope(conn, user["id"], work_name=deps.settings.work_space_name) as d:
            due = query(d.conn, """SELECT c.id, c.link, g.secret AS google FROM desk.calendars c LEFT JOIN desk.google g ON g.id = c.google_id
                                   WHERE %s::uuid = c.id OR %s::uuid IS NULL AND (c.tried_at IS NULL OR c.tried_at < %s)""",
                        (only, only, datetime.now(timezone.utc) - EVERY))
    get = deps.extra.get("calendar", download)
    for c in due:
        now, events, problem = datetime.now(timezone.utc), None, ""
        try:
            if c["google"]:
                events = google.read_events(deps.settings, c["google"], now - BACK, now + AHEAD, zone(user))
            else:
                events = read(get(c["link"]), now - BACK, now + AHEAD, zone(user))
        except ServiceError as e:
            problem = e.message
        except Exception as e:  # never log the message: it could hold the link
            log.warning("calendar not read (%s)", type(e).__name__)
            problem = "Something went wrong while I read it."
        with db() as conn:
            with store.scope(conn, user["id"], work_name=deps.settings.work_space_name) as d:
                keep(d, c["id"], events, problem)
                if events is not None:
                    note_contact(d, zone(user))


def note_contact(d: Desk, tz) -> None:
    """A past meeting with someone counts as contact."""
    for e in query(d.conn, "SELECT space_id, title, starts_at, people FROM desk.events WHERE ends_at < now() AND NOT all_day"):
        for c in _known(d, e):
            people.touch(d, c["id"], e["starts_at"].astimezone(tz).date(), f"You met: {e['title']}"[:300])


def _known(d: Desk, event: dict) -> list[dict]:
    emails = [p["email"] for p in event["people"]]
    if not emails:
        return []
    return query(d.conn, f"""SELECT {people.FIELDS} FROM desk.contacts c WHERE c.space_id = %s
                             AND lower(c.email) IN ({', '.join(['%s'] * len(emails))})""", (event["space_id"], *emails))


def coming(d: Desk, tz, days: int = 7) -> list[dict]:
    """From now on, each with what I know about the people in it, from the same space only."""
    today = datetime.now(timezone.utc).astimezone(tz).date()
    until = datetime.combine(today + timedelta(days=days), time(), tz)
    rows = query(d.conn, """SELECT * FROM desk.events WHERE ends_at > now() AND starts_at < %s ORDER BY starts_at, all_day DESC LIMIT 100""", (until,))
    promises = store.promises(d) if rows else []
    for e in rows:
        e["day"] = e["starts_at"].astimezone(tz).date() if not e["all_day"] else max(today, e["starts_at"].astimezone(tz).date())
        e["time"] = "" if e["all_day"] else f"{e['starts_at'].astimezone(tz):%H:%M}"
        e["known"] = _known(d, e)
        names = {c["full_name"].lower() for c in e["known"]} | {p["name"].lower() for p in e["people"] if p["name"]}
        e["promises"] = [p for p in promises if p["space_id"] == e["space_id"] and (p["other"] or p["owed_by"]).lower() in names]
    return rows


def starting(d: Desk, within: timedelta) -> list[dict]:
    """Meetings with other people that start very soon."""
    return query(d.conn, """SELECT uid, starts_at FROM desk.events WHERE NOT all_day AND people <> '[]'::jsonb
                            AND starts_at > now() AND starts_at <= now() + %s * interval '1 minute' ORDER BY starts_at LIMIT 3""",
                 (int(within.total_seconds() // 60),))


def refresh_all(connect, deps) -> None:
    """From the scheduler: every active person's calendars and inboxes that are due."""
    from contextlib import contextmanager

    from . import mail

    @contextmanager
    def db():
        conn = connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    with db() as conn:
        users = query(conn, "SELECT id, timezone FROM core.users WHERE status = 'active'")
    for u in users:
        for what, work in (("calendars", refresh), ("mail", mail.refresh)):
            try:
                work(db, u, deps)
            except Exception as e:
                log.warning("%s of one person not read (%s)", what, type(e).__name__)



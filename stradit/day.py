"""The CEO's inbox and morning brief.

Mail is sorted by plain rules, and every mail shows why it is where it is. A reply is only ever prepared: it goes to the approval
screen like everything else. Nothing here uses an AI yet; `sort` and `READY` are the two places for it, once StradIT has its own account.
Where the mail and the meetings come from is a "source": practice data now, Microsoft 365 later.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from personal_ai.db import execute, query, query_one

from . import store
from .store import Refused

PILES = {"you": "Needs you", "team": "Someone can help", "read": "Just to read"}
TEAMS = (("Finance", r"invoices?|payments?|refunds?|budget|expenses?|tax|gst"), ("People team", r"hiring|candidates?|cv|resume|leave request|onboarding|payroll"),
         ("Sales", r"quotes?|quotation|pricing|demo|proposal|renewal"), ("Support", r"not working|broken|log ?in problem|support ticket|outage|bug"))
DECIDE = r"approv(?:e|al)|sign(?:ature|ed)?|decision|decide|board|legal|contract|confidential|resign\w*|escalat\w+|urgent"
ASKS = r"\?|could you|can you|would you|please (?:confirm|reply|let me know|send|review)|by (?:today|tomorrow|monday|tuesday|wednesday|thursday|friday)|deadline"
ROBOT = r"^(?:no-?reply|newsletter|news|notifications?|updates|marketing|mailer)[@+.-]"
SLOW = timedelta(days=2)

# A start for a reply, to change as they like. {name} is who wrote.
READY = {"yes": ("Say yes", "Hello {name},\n\nYes, that works for me. Please go ahead.\n\nThank you,\n{me}"),
         "no": ("Say no", "Hello {name},\n\nThank you for asking. I can't do this right now.\n\nBest regards,\n{me}"),
         "time": ("Ask for time", "Hello {name},\n\nThank you for this. I'd like to look at it properly, and will come back to you by the end of the week.\n\nBest regards,\n{me}"),
         "own": ("Write my own", "Hello {name},\n\n\n\nBest regards,\n{me}")}


def sort(m: dict, home: str) -> tuple[str, str]:
    """(pile, why). What needs a decision always wins: a mail put too high costs a glance, one put too low can cost a client."""
    text = f"{m['subject']}\n{m['body']}".lower()
    robot = re.search(ROBOT, m["from_email"].lower()) or "unsubscribe" in text
    if robot:
        return "read", "Sent by a machine or a newsletter"
    if found := re.search(rf"\b(?:{DECIDE})\b", text):
        return "you", f"Mentions “{found.group()}”"
    for team, words in TEAMS:
        if re.search(rf"\b(?:{words})\b", text):
            return "team", f"{team} can answer this"
    if re.search(ASKS, text):
        return "you", "Asks you something"
    return "read", "From a colleague, nothing asked" if m["from_email"].lower().endswith("@" + home) else "Nothing asked"


def zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def _seen(me: dict) -> None:
    if me["role"] == "leader":
        raise Refused(403, "Only the CEO and the Chief of Staff have this page.")


def owner(conn, me: dict) -> dict:
    """Whose day this is: the CEO's. The Chief of Staff sees it only when the CEO shares it."""
    _seen(me)
    if me["role"] == "ceo":
        return me
    if not store.rules(conn)["chief_inbox"]:
        raise Refused(403, "The CEO hasn't shared this with you. They can do that on the People page.")
    ceo = query_one(conn, """SELECT p.* FROM people p WHERE p.role = 'ceo' AND p.active ORDER BY EXISTS (SELECT 1 FROM mails m WHERE m.owner = p.id) DESC, p.created_at LIMIT 1""")
    if not ceo:
        raise Refused(404, "There is no CEO here yet.")
    return ceo


def inbox(conn, me: dict, whose: dict, now: datetime) -> dict:
    """{pile: mails}, those waiting longest first where an answer is due."""
    with store.scope(conn, me):
        rows = query(conn, """SELECT m.*, (SELECT a.status FROM actions a WHERE a.mail_id = m.id AND a.status <> 'rejected' ORDER BY a.created_at DESC LIMIT 1) AS reply
                              FROM mails m WHERE owner = %s AND done_at IS NULL ORDER BY received_at DESC LIMIT 300""", (whose["id"],))
    home, out = whose["email"].split("@")[1].lower(), {p: [] for p in PILES}
    for m in rows:
        pile, why = sort(m, home)
        m["why"] = "You moved it here" if m["pile"] and m["pile"] != pile else why
        m["pile"] = m["pile"] or pile
        m["days"] = (now - m["received_at"]).days
        m["slow"] = m["pile"] == "you" and not m["reply"] and now - m["received_at"] >= SLOW
        out[m["pile"]].append(m)
    out["you"].sort(key=lambda m: (bool(m["reply"]), m["received_at"]))
    return out


def mail(conn, me: dict, mail_id) -> dict:
    _seen(me)
    with store.scope(conn, me):
        m = query_one(conn, "SELECT * FROM mails WHERE id = %s", (store._id(mail_id),))
        if m:
            m["replies"] = query(conn, "SELECT id, status FROM actions WHERE mail_id = %s ORDER BY created_at DESC", (m["id"],))
    if not m:
        raise Refused(404, "I can't find that mail.")
    return m


def read(conn, me: dict, m: dict) -> None:
    if m["unread"] and str(m["owner"]) == str(me["id"]):
        with store.scope(conn, me):
            execute(conn, "UPDATE mails SET unread = false WHERE id = %s", (m["id"],))


def move(conn, me: dict, mail_id, pile: str) -> None:
    m = mail(conn, me, mail_id)
    if pile not in PILES:
        raise Refused(400, "Pick where it goes.")
    with store.scope(conn, me):
        execute(conn, "UPDATE mails SET pile = %s WHERE id = %s", (pile, m["id"]))


def finish(conn, me: dict, mail_id, done: bool) -> None:
    m = mail(conn, me, mail_id)
    with store.scope(conn, me):
        execute(conn, "UPDATE mails SET done_at = CASE WHEN %s THEN now() END WHERE id = %s", (done, m["id"]))


def set_private(conn, me: dict, mail_id, private: bool) -> None:
    m = mail(conn, me, mail_id)
    if str(m["owner"]) != str(me["id"]):
        raise Refused(403, "Only the CEO can do that.")
    with store.scope(conn, me):
        execute(conn, "UPDATE mails SET private = %s WHERE id = %s", (private, m["id"]))
        if private:     # what answers it says what it was about
            execute(conn, "UPDATE actions SET private = true WHERE mail_id = %s", (m["id"],))


def start_reply(me: dict, m: dict, whose: dict, kind: str) -> dict:
    text = READY.get(kind, READY["own"])[1]
    return {"to_whom": m["from_email"], "title": "Re: " + re.sub(r"(?i)^(?:re:\s*)+", "", m["subject"]),
            "body": text.replace("{name}", (m["from_name"] or "there").split()[0]).replace("{me}", whose["name"].split()[0])}


def reply(conn, me: dict, mail_id, *, title: str, body: str, private: bool = False) -> str:
    """Puts an answer on the approval screen. It always goes to whoever wrote, and never shows the Chief of Staff more than they may see."""
    m = mail(conn, me, mail_id)
    hidden = m["private"] or not store.rules(conn)["chief_inbox"]
    return store.prepare(conn, me, kind="email", to_whom=m["from_email"], title=title, body=body, private=private or hidden, mail_id=m["id"])


# ---------------------------------------------------------------- the morning brief

def _count(n: int, one: str, many: str = "") -> str:
    words = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    return f"{words[n] if n < len(words) else n} {one if n == 1 else many or one + 's'}"


def brief(conn, me: dict, now: datetime, tz: str) -> dict:
    whose, local = owner(conn, me), now.astimezone(zone(tz))
    start = datetime.combine(local.date(), time(), zone(tz))
    with store.scope(conn, me):
        meetings = query(conn, "SELECT * FROM meetings WHERE owner = %s AND starts_at >= %s AND starts_at < %s ORDER BY starts_at", (whose["id"], start, start + timedelta(days=1)))
        for g in meetings:
            who = [p["email"].lower() for p in g["people"]]
            g["people"] = [p.get("name") or p["email"] for p in g["people"]]
            g["about"] = query(conn, "SELECT id, from_name, subject FROM mails WHERE owner = %s AND lower(from_email) = ANY(%s) AND done_at IS NULL ORDER BY received_at DESC LIMIT 2", (whose["id"], who)) if who else []
            g["past"] = g["ends_at"] <= now
    for a, b in zip(meetings, meetings[1:]):
        b["clash"] = b["starts_at"] < a["ends_at"]
    piles, kinds = inbox(conn, me, whose, now), store.rules(conn)["chief_kinds"]
    need = [m for m in piles["you"] if not m["reply"]]
    waiting = [a for a in store.actions(conn, me) if a["status"] in ("waiting", "failed") and store.may_approve(me, a, kinds)]
    left = [g for g in meetings if not g["past"]]
    hello = "Good morning" if local.hour < 12 else "Good afternoon" if local.hour < 17 else "Good evening"
    parts = [_count(len(left), "meeting") + (" left today" if len(left) < len(meetings) else " today"), _count(len(need), "mail") + (" needs " if len(need) == 1 else " need ") + ("you" if me["role"] == "ceo" else "an answer"),
             _count(len(waiting), "thing") + (" waits" if len(waiting) == 1 else " wait") + " for your yes"]
    line = f"{parts[0][:1].upper()}{parts[0][1:]}, {parts[1]}, and {parts[2]}."
    return {"hello": f"{hello}, {me['name'].split()[0]}.", "line": line, "day": local.date(), "meetings": meetings, "need": need[:5], "more": max(0, len(need) - 5), "waiting": waiting[:5],
            "help": len(piles["team"]), "whose": whose, "aloud": _aloud(f"{hello}, {me['name'].split()[0]}. {line}", left, need[:5], waiting[:3], tz)}


def _aloud(first: str, meetings: list[dict], need: list[dict], waiting: list[dict], tz: str) -> list[str]:
    """The same in sentences for the ear."""
    out = [first]
    for g in meetings:
        people = ", ".join(g["people"][:3])
        out.append(f"At {g['starts_at'].astimezone(zone(tz)):%H:%M}: {g['title']}" + (f", with {people}" if people else "") + "." + (" It overlaps with the one before." if g.get("clash") else ""))
    for m in need:
        out.append(f"{m['from_name'] or m['from_email']} wrote about {m['subject'].rstrip('.')}" + (f", {_count(m['days'], 'day')} ago." if m["days"] else "."))
    out += [f"For your yes: {a['title'].rstrip('.')}, prepared by {a['by_name']}." for a in waiting]
    return out


# ---------------------------------------------------------------- practice data

HOME = "stradit.example"
MAILS = [  # days and hours ago, name, address, subject, text
    (3, 2, "Vikram Rao", "vikram@client.example", "Contract for phase two", "Hello Asha,\n\nOur legal team is happy with the contract. We only need your signature to start on the first of the month. Could you sign it this week?\n\nVikram"),
    (2, 5, "Neha Iyer", "neha@press.example", "Interview on women in technology", "Dear Asha,\n\nWe are writing a piece about women who lead technology firms. Would you have twenty minutes next week for a call?\n\nNeha Iyer"),
    (0, 3, "Meera Sample", f"sales@{HOME}", "Discount for Northwind: your decision", "Asha, Northwind asks for 12 percent off for a two-year deal. I can go to 8 alone. I need your decision before their call at four.\n\nMeera"),
    (1, 1, "Accounts, Bluepeak", "accounts@bluepeak.example", "Invoice 2041 is due", "Hello,\n\nInvoice 2041 is due on Friday. Please let us know when the payment goes out.\n\nBluepeak accounts"),
    (0, 6, "Karan Shah", "karan.shah@mail.example", "Application for lead engineer", "Hello,\n\nI am one of the candidates for the lead engineer role and wanted to ask how the next round works.\n\nKaran"),
    (0, 20, "Ravi Sample", f"chief@{HOME}", "Notes from the leadership meeting", "Hi Asha,\n\nThe notes are in the shared folder. All five points from last time are closed.\n\nRavi"),
    (0, 9, "Tech Weekly", "newsletter@techweekly.example", "Ten ideas for the new year", "This week: ten ideas for leaders. Unsubscribe at any time."),
    (1, 8, "Anita Desai", "anita@family.example", "Dinner on Sunday", "Will you make it on Sunday? Maa is asking.\n\nAnita")]
MEETINGS = [  # start, minutes, title, people, place
    ("09:30", 30, "Leadership stand-up", [("Ravi Sample", f"chief@{HOME}"), ("Meera Sample", f"sales@{HOME}")], "Teams"),
    ("11:00", 60, "Client review", [("Vikram Rao", "vikram@client.example")], "Teams"),
    ("16:00", 45, "Northwind call", [("Meera Sample", f"sales@{HOME}"), ("Oliver Grant", "oliver@northwind.example")], "Teams"),
    ("16:30", 30, "Budget check", [("Finance", f"finance@{HOME}")], "Room 2")]


class Practice:
    """Stands in for Microsoft 365: made-up mail and meetings, only for the made-up CEO, moved along so that there is always a today."""

    def fresh(self, conn, whose: dict, now: datetime, tz: str) -> None:
        if not whose["email"].endswith("@" + HOME):
            return
        today = now.astimezone(zone(tz)).date()
        if not query_one(conn, "SELECT 1 AS x FROM mails WHERE owner = %s LIMIT 1", (whose["id"],)):
            for days, hours, name, address, subject, body in MAILS:
                execute(conn, "INSERT INTO mails (owner, outside_id, from_name, from_email, subject, body, received_at, private) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                        (whose["id"], "practice-" + subject, name, address, subject, body, now - timedelta(days=days, hours=hours), address.endswith("@family.example")))
        last = query_one(conn, "SELECT max(starts_at) AS at FROM meetings WHERE owner = %s", (whose["id"],))["at"]
        if last is None:
            for start, minutes, title, people, place in MEETINGS:
                at = datetime.combine(today, time.fromisoformat(start), zone(tz))
                execute(conn, "INSERT INTO meetings (owner, title, starts_at, ends_at, people, place) VALUES (%s, %s, %s, %s, %s::jsonb, %s)",
                        (whose["id"], title, at, at + timedelta(minutes=minutes), json.dumps([{"name": n, "email": e} for n, e in people]), place))
        elif (gap := (today - last.astimezone(zone(tz)).date()).days) > 0:
            execute(conn, "UPDATE meetings SET starts_at = starts_at + make_interval(days => %s), ends_at = ends_at + make_interval(days => %s) WHERE owner = %s", (gap, gap, whose["id"]))
            execute(conn, "UPDATE mails SET received_at = received_at + make_interval(days => %s) WHERE owner = %s", (gap, whose["id"]))

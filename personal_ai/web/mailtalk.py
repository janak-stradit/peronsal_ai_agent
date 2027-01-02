"""Mail, by talking: hear what came in, have one read out, answer it or write a new one.

What people wrote never reaches the AI. The app itself reads it out (the answer is "private", so the page keeps it out of what
the model sees later), and the model only hears that something was read. For a mail to send, the model writes the words from what
the person said; who it goes to is looked up here. It goes out when their next words are a plain yes to that exact draft.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone

from cryptography.fernet import InvalidToken

from ..db import execute, query, query_one
from ..desk import letters, mail, outlook, store
from ..sections import ops
from . import accounts as acc
from . import screens, today
from .services import ServiceError

log = logging.getLogger("personal_ai.web")
FRESH = timedelta(seconds=20)         # they asked, so I look in the inbox again unless I just did
LISTED, KEPT = 5, 1800               # mails in one list; how long I know which mail we were at (seconds)
_at: dict[str, dict] = {}            # person: the mails last listed and the one being read. In memory only
ALOUD = 700

_MAIL = r"(?:e-?\s?mails?|mails?|inbox|gmail)"
_NOT = re.compile(r"\b(?:every|daily|weekly|email me|mail me|send|write|draft|reply|answer|compose|routine|forward|delete|e?mail (?:to|that|about))\b", re.I)
_LIST = re.compile(rf"^\W*(?:(?:please|can you|could you|hey|ok|okay|now|and)[\s,]+)*(?:read|check|show|open|see|fetch|get|refresh|tell me|have i (?:got|received)|did i receive|new|what(?:'s| is| are)(?= (?:in|new|my|the)\b)|whats|any|do i have|have i got|did i get|are there|is there|how many)\b.*\b{_MAIL}\b\W*(?:(?:please|today|now|again|for me|do i have|received|i received|arrived|came in|come in)\W*)*$", re.I)
_FROM = re.compile(rf"\b{_MAIL}\b.*?\b(?:from|by)\s+(?P<who>[^?.!]{{2,60}}?)\W*(?:please|for me)?\W*$", re.I)
_NTH = {"first": 0, "1st": 0, "one": 0, "1": 0, "latest": 0, "newest": 0, "second": 1, "2nd": 1, "two": 1, "2": 1, "third": 2, "3rd": 2, "three": 2, "3": 2, "fourth": 3, "four": 3, "4": 3, "fifth": 4, "five": 4, "5": 4, "last": -1, "next": "next", "again": "again"}
_PICK = re.compile(rf"^\W*(?:please )?(?:read|open)?\s*(?:me )?(?:the )?(?:{_MAIL} )?(?:number )?(?P<n>{'|'.join(_NTH)})(?: (?:one|{_MAIL}))?(?: please)?\W*$", re.I)
SEND_IT = re.compile(r"^\W*(?:(?:yes|yeah|ok|okay|sure|please|now)\W+)*(?:send|mail) (?:it|that|this)(?: now| please| off)*\W*$", re.I)


def asked(text: str, on_screen: bool) -> dict | None:
    """What they want to hear, when that is plain. Anything else is for the model."""
    text = text.replace("’", "'")
    n = _PICK.match(text)
    if n and (on_screen or re.search(rf"\b{_MAIL}\b", text, re.I)):
        return {"number": _NTH[n["n"].lower()]}
    if _NOT.search(text):
        return None
    who = _FROM.search(text)
    if who and re.search(r"\b(?:read|open|check|show|any|what|did i get|do i have|have i got)\b", text, re.I):
        return {"who": who["who"]}
    return {} if _LIST.match(text) else None


def clean(action: dict) -> dict | None:
    out = {"do": "mail", **{k: str(action.get(k) or "")[:size] for k, size in (("id", 36), ("key", 64), ("who", 120), ("about", 8000), ("reply", 500))}}
    return out if out["id"] and out["key"] else None


def for_model(pending: dict) -> str:
    """The draft that waits, without the address or anything from the mail it answers."""
    return f"An email {'reply' if pending.get('reply') else 'draft'} waits for their yes: “{pending.get('about', '')}” If they want it different, call write_mail again with the whole new text."


TOLD = ("Their mail is connected. You never see their mail: read_mail makes the app itself read it out to them. To answer one or to write a new one, call write_mail with words "
        "made only from what they told you. Never say you read, drafted or sent something without calling the tool, and never guess what a mail said. "
        "When they say send it and no draft waits, nothing is ready to go: ask what to write and to whom.")


def tools(tool) -> list[dict]:
    return [
        tool("read_mail", "The app reads their mail out to them: the newest ones, or one of them. You don't get to see it.",
             {"who": {"type": "string", "description": "The sender, if they named one. Otherwise empty."},
              "number": {"type": "integer", "description": "Which one of the list they just heard, from 1. 0 for the list itself."}}, ["who", "number"]),
        tool("write_mail", "Draft an email or a reply. The app reads the draft to them and sends it only after their yes.",
             {"to": {"type": "string", "description": "The name or the email address they said. Empty when they answer the mail that was just read."},
              "reply": {"type": "boolean", "description": "true when it answers a mail they got"},
              "subject": {"type": "string", "description": "A short subject. Empty for a reply."},
              "text": {"type": "string", "description": "The whole mail, ready to send, in the language they want it in: greeting, what they told you to say, and their first name at the end. Invent nothing."}},
             ["to", "reply", "subject", "text"])]


def _address(said: str) -> str:
    """"ravi at gmail dot com" or a written address, or ""."""
    t = re.sub(r"\s+(?:dot|point)\s+", ".", re.sub(r"\s+at\s+(?=\S+(?:\s+dot\s+|\.))", "@", f" {said.strip().lower()} ")).strip()
    t = re.sub(r"\s+", "", t) if "@" in t else t
    return t if re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", t) else ""


class Mail:
    """One turn's mail. db() opens a short transaction; none is held while Gmail answers."""

    def __init__(self, db, user: dict, deps, client=None, lang: str = "en"):
        self.db, self.user, self.deps, self.client, self.lang = db, user, deps, client, lang
        self.stale = ""                  # said first when the inbox could not be reached

    def _scope(self, conn):
        return store.scope(conn, self.user["id"], work_name=self.deps.settings.work_space_name)

    def connected(self) -> bool:
        if not mail.ready(self.deps.settings):
            return False
        with self.db() as conn, self._scope(conn) as d:
            return bool(mail.mailboxes(d))

    def _here(self) -> dict:
        at = _at.get(str(self.user["id"]))
        return at if at and time.monotonic() - at["since"] < KEPT else {"rows": [], "i": None}

    def _keep(self, rows: list[dict], i: int | None) -> None:
        _at[str(self.user["id"])] = {"rows": rows, "i": i, "since": time.monotonic()}

    def _password(self, d, message_id: str = "", space_id=None) -> dict:
        """The inbox a mail is in, or the one to send from, with its password opened."""
        box = query_one(d.conn, """SELECT b.id, b.space_id, b.email, b.secret, b.google_id, b.kind FROM desk.mailboxes b
                                   WHERE (%s::uuid IS NULL OR b.space_id = %s::uuid)
                                   ORDER BY EXISTS (SELECT 1 FROM desk.mail m WHERE m.mailbox_id = b.id AND m.message_id = %s AND %s <> '') DESC,
                                            b.google_id IS NOT NULL, b.created_at LIMIT 1""", (space_id, space_id, message_id, message_id))
        if not box:
            raise ServiceError(404, "Your mail isn't connected yet. You can do that on your Desk, under Connections.")
        if box["kind"] == "outlook":     # its key is fetched when it is needed, outside this transaction
            return box
        if box["google_id"]:
            raise ServiceError(403, "I can only see the senders and subjects of this inbox. Connect it with an app password on the Mail page, then I can read and send.")
        try:
            return {**box, "password": mail._lock(self.deps.settings).decrypt(box["secret"].encode()).decode()}
        except InvalidToken:
            raise ServiceError(409, "I can't open the saved password any more. Connect this inbox again on the Mail page.") from None

    # ---- reading

    def _newest(self) -> list[dict]:
        mail.refresh(self.db, self.user, self.deps, every=FRESH)
        with self.db() as conn, self._scope(conn) as d:
            boxes = mail.mailboxes(d)
            old = [b for b in boxes if b["problem"]]
            self.stale = f"{old[0]['problem']} So this may not be the newest. " if old else ""
            if not boxes:
                raise ServiceError(404, "Your mail isn't connected yet. You can do that on your Desk, under Connections.")
            return mail.newest(d)

    def _when(self, m: dict) -> str:
        zone = today.zone(self.user)
        return today.when(m["sent_at"].astimezone(zone), datetime.now(timezone.utc).astimezone(zone))

    def hear(self, show, who: str = "", number=None) -> dict:
        """The list, or one mail. The answer ends the turn: none of it goes to the model."""
        if number is not None and not who:
            at = self._here()
            rows = at["rows"] or self._newest()[:LISTED]
            i = (at["i"] or 0) if number == "again" else (-1 if at["i"] is None else at["i"]) + 1 if number == "next" else number
            if not rows or not -1 <= i < len(rows):
                return self._said("There are no more in this list. Say: check my mail.")
            return self._read(show, rows, i % len(rows))
        rows = self._newest()
        if who:
            with self.db() as conn, self._scope(conn) as d:
                known = {a for _, a in letters.people(d, who)} | {_address(who)}
            rows = [m for m in rows if m["from_email"].lower() in known]
            return self._read(show, rows[:LISTED], 0) if rows else self._said(f"{self.stale}There's nothing from {who} in the last two weeks.")
        new = [m for m in rows if m["unread"]]
        rows, count = (new or rows)[:LISTED], len(new)
        self._keep(rows, None)
        if not rows:
            return self._said(self.stale + "Your inbox is quiet: nothing in the last two weeks.")
        show({"screen": screens.mails(rows, self._when)})
        said = " ".join(f"{i}: {m['from_name'] or m['from_email'] or 'unknown sender'}, {(m['subject'] or 'no subject').rstrip('.')}." for i, m in enumerate(rows, 1))
        return self._said(self.stale + (f"You have {count} unread mail{'s' * (count != 1)}. " + (f"The newest {len(rows)}. " if count > len(rows) else "") if count else "Nothing unread. The latest ones. ") + f"{said} Which one shall I read?",
                          "I told you which mails came in.")

    def _said(self, say: str, kept: str = "", theirs: str = "") -> dict:
        """kept: what past talks remember instead. theirs: the words in it that somebody wrote, which pick the voice."""
        letters_ = [c for c in theirs if c.isalpha()]
        other = self.lang != "en" and sum(not c.isascii() for c in letters_) * 2 > len(letters_)
        return {"say": say, "private": True, **({"kept": kept} if kept else {}), **({"lang": self.lang} if other else {})}

    def _read(self, show, rows: list[dict], i: int) -> dict:
        m = rows[i]
        with self.db() as conn, self._scope(conn) as d:
            box = self._password(d, m["message_id"])
        if box["kind"] == "outlook":
            raw = outlook.fetch(outlook.access(self.db, self.user, self.deps.settings, box), m["message_id"])
        else:
            raw = self.deps.extra.get("letter", letters.fetch)(box["email"], box["password"], m["message_id"])
        text = letters.words(raw)
        self._keep(rows, i)
        show({"screen": screens.letter(m, self._when(m), text)})
        aloud = " ".join(re.sub(r"(\w)[ \t]*\n+", r"\1. ", re.sub(r"(?:https?://|www\.)\S+", "a link", text)).split())   # a line's end is a pause
        if len(aloud) > ALOUD:
            aloud = aloud[:ALOUD].rsplit(" ", 1)[0] + "… The rest is on your screen."
        who = m["from_name"] or m["from_email"] or "Someone"
        return self._said(f"{who} wrote, {(m['subject'] or 'without a subject').rstrip('.')}. " + (aloud or "There's no text I can read in it. Open it in your mail app.") +
                          (" … To answer, just tell me what to say." if aloud else ""), "I read a mail to you.", text)

    # ---- writing

    def _to(self, d, to: str, reply: bool) -> tuple[str, str, dict | None]:
        """(name, address, the mail it answers)"""
        at, to = self._here(), " ".join(to.split())[:120]
        read = at["rows"][at["i"]] if at["i"] is not None else None
        if reply and not to:
            if not read:
                raise ServiceError(400, "Which mail? Say: reply to, and the name.")
            return read["from_name"] or read["from_email"], read["from_email"], read
        if not to:
            raise ServiceError(400, "Who does it go to?")
        found = [(to, _address(to))] if _address(to) else letters.people(d, to)
        if reply and read and read["from_email"].lower() in {a for _, a in found}:
            return read["from_name"] or to, read["from_email"], read
        if not found:
            raise ServiceError(404, f"I don't have an address for {to}. Say it, or type it, like name at gmail dot com.")
        if len(found) > 1:
            raise ServiceError(409, f"I know more than one {to}: " + ", or ".join(f"{n} at {a}" for n, a in found[:3]) + ". Say the whole address.")
        name, address = found[0]
        answers = next((m for m in mail.newest(d) if m["from_email"].lower() == address), None) if reply else None
        return name, address, answers

    def write(self, *, to: str, reply: bool, subject: str, text: str, pending: dict | None) -> dict:
        """A draft on the Desk, and the question. The model isn't told who it goes to or what it answers."""
        text = str(text or "").strip()
        if not text:
            raise ServiceError(400, "What shall it say?")
        try:
            with self.db() as conn, self._scope(conn) as d:
                name, address, answers = self._to(d, to, reply)
                box = self._password(d, (answers or {}).get("message_id", ""))
                subject = (re.sub(r"(?i)^(?:re:\s*)*", "Re: ", answers["subject"]) if answers else subject.strip())[:200] or "Hello"
                row = self._draft(d, box["space_id"], address, subject, text, pending)
        except ServiceError as e:      # may name addresses, so it is told to them and not to the model
            return self._said(e.message)
        reply_to = answers["message_id"] if answers else ""
        return {**self._said(f"{'Your reply' if answers else 'Your mail'} to {name}, at {address}. " + ("" if answers else f"Subject: {subject}. ") + f"{text} … Shall I send it?", "I wrote a mail for you.", text),
                "pending": {"do": "mail", "id": str(row["id"]), "key": row["content_key"], "who": name, "about": text, "reply": reply_to},
                "card": {"title": f"To {name} ({address})", "detail": f"{subject}\n\n{text}", "yes": "Yes, send it"}}

    def _draft(self, d, space_id, address: str, subject: str, text: str, pending: dict | None) -> dict:
        key = store.content_key(address, subject, text)
        same = query_one(d.conn, "SELECT id, content_key, status FROM desk.messages WHERE space_id = %s AND content_key = %s AND status <> 'rejected'", (space_id, key))
        if same and same["status"] == "sent":
            raise ServiceError(409, "You already sent exactly this, so I won't send it twice.")
        if same:
            return same
        old = query_one(d.conn, "SELECT id FROM desk.messages WHERE id::text = %s AND space_id = %s AND status IN ('waiting', 'approved')", (pending["id"], space_id)) if pending and pending["do"] == "mail" else None
        if old:
            store.edit_message(d, old["id"], recipient=address, subject=subject, body=text)
        row = old or store.write_message(d, space_id, recipient=address, subject=subject, body=text, by="ai")
        return store.get_message(d, row["id"])

    def send(self, action: dict) -> dict:
        """They said yes. It is marked as sent before it goes, so that nothing can send it a second time."""
        with self.db() as conn:
            if ops.is_stopped(conn):
                raise ServiceError(423, ops.STOPPED)
            with self._scope(conn) as d:
                m = store.get_message(d, action["id"])
                if m["status"] == "approved":                # approved on the Desk in the meantime
                    execute(d.conn, "UPDATE desk.messages SET status = 'waiting', approved_key = NULL, approved_at = NULL, expires_at = NULL WHERE id = %s", (m["id"],))
                store.approve(d, m["id"], action["key"])
                box = self._password(d, action.get("reply", ""), m["space_id"])
                store.finish_message(d, m["id"], "sent", touch=False)
        try:
            what = {"to": m["recipient"], "subject": m["subject"], "body": m["body"], "reply_to": action.get("reply", "")}
            if box["kind"] == "outlook":
                outlook.send(outlook.access(self.db, self.user, self.deps.settings, box), box["email"], **what)
            else:
                self.deps.extra.get("send_letter", letters.send)(box["email"], box["password"], **what)
        except letters.Unsure as e:
            return self._said(e.message)
        except Exception as e:
            log.warning("a mail was not sent (%s)", type(e).__name__)
            with self.db() as conn, self._scope(conn) as d:
                execute(d.conn, "UPDATE desk.messages SET status = 'waiting', approved_key = NULL, approved_at = NULL, expires_at = NULL, sent_at = NULL WHERE id = %s", (m["id"],))
            return self._said((e.message if isinstance(e, (letters.NotSent, mail.Refused)) else "Something went wrong, so it isn't sent.") + " It's still on your Desk, under Messages.")
        with self.db() as conn:
            with self._scope(conn) as d:
                store.wrote_to(d, m["id"])
            acc.log_activity(conn, "mail_sent", user=self.user, client=self.client)
        name = action.get("who") or m["recipient"]
        return {**self._said(f"Sent to {name}.", "I sent your mail."), "done": {"title": f"Sent to {name}", "detail": m["subject"]}}

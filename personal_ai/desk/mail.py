"""The person's Gmail inbox, read only: who wrote, what about and when. Nothing else is stored; letters.py opens one when asked.

It connects with a Google app password, always to Gmail's own server, and opens the inbox read-only, so nothing is marked as
read, moved or sent. The password is kept encrypted; the key (MAIL_KEY) is in the settings, not in the database or its
backups. Nothing here is given to the AI.
"""
from __future__ import annotations

import email
import imaplib
import logging
import re
import ssl
from datetime import datetime, timedelta, timezone
from email import policy
from email.utils import parsedate_to_datetime
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from ..db import execute, query, query_one
from ..web.services import ServiceError
from . import store
from .store import Desk, _id, _one

log = logging.getLogger(__name__)
HOST = "imap.gmail.com"
EVERY, BACK, MOST = timedelta(minutes=15), timedelta(days=14), 50
FIELDS = "(FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])"   # PEEK: stays unread
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class Refused(ServiceError):
    """Google didn't accept the address and password."""


def new_key() -> str:
    return Fernet.generate_key().decode()


def ready(settings) -> bool:
    try:
        Fernet(settings.mail_key)
        return True
    except ValueError:
        return False


def _lock(settings) -> Fernet:
    if not ready(settings):
        raise ServiceError(503, "Mail isn't set up on this server yet. Whoever runs it needs to add MAIL_KEY.")
    return Fernet(settings.mail_key)


def clean(address: str, password: str) -> tuple[str, str]:
    address = (address or "").strip().lower()
    if len(address) > 254 or not re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", address):
        raise ServiceError(400, "Enter your full Gmail address.")
    password = re.sub(r"\s+", "", password or "").lower()
    if not re.fullmatch(r"[a-z]{16}", password):   # also keeps people from giving me their real password
        raise ServiceError(400, "That isn't an app password. It's 16 letters that Google makes for you. Never give me your normal password.")
    return address, password


# ---------------------------------------------------------------------------- reading

def download(address: str, password: str) -> list[tuple[bytes, bytes]]:
    """[(flags and date, headers)] of the newest mails in the inbox. Errors never hold the password."""
    box = None
    try:
        box = imaplib.IMAP4_SSL(HOST, 993, ssl_context=ssl.create_default_context(), timeout=20)
        try:
            box.login(address, password)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            raise Refused(422, "Google said no. Check the address, or make a new app password and try that.") from None
        if box.select("INBOX", readonly=True)[0] != "OK":
            raise ServiceError(502, "I couldn't open the inbox.")
        day = datetime.now(timezone.utc) - BACK
        ok, found = box.uid("SEARCH", None, "SINCE", f"{day.day}-{MONTHS[day.month - 1]}-{day.year}")
        ids = (found[0] or b"").split()[-MOST:] if ok == "OK" and found else []
        if not ids:
            return []
        ok, rows = box.uid("FETCH", b",".join(ids).decode(), FIELDS)
        if ok != "OK":
            raise ServiceError(502, "Gmail didn't answer properly.")
        # imaplib gives (start, headers) and then the rest of the line, which may hold the flags
        return [(r[0] + b" " + (rows[i + 1] if i + 1 < len(rows) and isinstance(rows[i + 1], bytes) else b""), r[1][:20_000])
                for i, r in enumerate(rows) if isinstance(r, tuple)]
    except (OSError, imaplib.IMAP4.error):
        raise ServiceError(503, "I couldn't reach Gmail.") from None
    finally:
        if box is not None:
            try:
                box.logout()
            except (OSError, imaplib.IMAP4.error):
                pass


def _line(text, most: int) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", " ", str(text or "")).split())[:most]


def read(raw: list[tuple[bytes, bytes]]) -> list[dict]:
    """What the page shows, newest first. A mail that can't be understood is left out."""
    out = []
    for about, headers in raw:
        try:
            m = email.message_from_bytes(headers, policy=policy.default)
            who = m["From"].addresses[0] if m["From"] and m["From"].addresses else None
            got = re.search(rb'INTERNALDATE "([^"]+)"', about)
            sent = parsedate_to_datetime(got.group(1).decode().strip().replace("-", " ", 2) if got else str(m["Date"]))
            flags = re.search(rb"FLAGS \(([^)]*)\)", about)
            out.append({"message_id": _line(m["Message-ID"], 500).strip("<>"), "from_name": _line(who.display_name if who else "", 120),
                        "from_email": _line(who.addr_spec if who else "", 254), "subject": _line(m["Subject"], 300),
                        "sent_at": sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc),
                        "unread": b"\\Seen" not in (flags.group(1) if flags else b"\\Seen")})
        except Exception as e:  # headers are written by strangers
            log.warning("one mail left out (%s)", type(e).__name__)
    return sorted(out, key=lambda x: x["sent_at"], reverse=True)


# ---------------------------------------------------------------------------- keeping

def connect(db, user: dict, deps, space_id, address: str, password: str) -> None:
    """Try it first: a password that Google refuses is never stored. db() opens a short transaction; none is held meanwhile."""
    lock, (address, password) = _lock(deps.settings), clean(address, password)
    rows = read(deps.extra.get("mail", download)(address, password))
    with db() as conn:
        with store.scope(conn, user["id"], work_name=deps.settings.work_space_name) as d:
            box = query_one(d.conn, """INSERT INTO desk.mailboxes (space_id, email, secret) VALUES (%s, %s, %s)
                                       ON CONFLICT (space_id, email) DO UPDATE SET secret = EXCLUDED.secret, google_id = NULL, kind = 'gmail', refused = false RETURNING id""",
                            (d.space(space_id)["id"], address, lock.encrypt(password.encode()).decode()))
            keep(d, box["id"], rows)


def keep(d: Desk, box_id, rows: list[dict] | None, problem: str = "", refused: bool = False) -> None:
    """Replace the list. After a failure the last good one stays, and the page says how old it is."""
    box = query_one(d.conn, "SELECT id, space_id FROM desk.mailboxes WHERE id = %s FOR UPDATE", (_id(box_id),))
    if box is None:
        return  # disconnected in the meantime
    if rows is None:
        execute(d.conn, "UPDATE desk.mailboxes SET tried_at = now(), problem = %s, refused = %s WHERE id = %s", (problem[:300], refused, box["id"]))
        return
    execute(d.conn, "DELETE FROM desk.mail WHERE mailbox_id = %s", (box["id"],))
    for m in rows:
        execute(d.conn, """INSERT INTO desk.mail (space_id, mailbox_id, message_id, from_name, from_email, subject, sent_at, unread)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (box["space_id"], box["id"], m["message_id"], m["from_name"], m["from_email"], m["subject"], m["sent_at"], m["unread"]))
    execute(d.conn, "UPDATE desk.mailboxes SET read_at = now(), tried_at = now(), problem = '', refused = false WHERE id = %s", (box["id"],))


def refresh(db, user: dict, deps, only=None, every: timedelta = EVERY) -> None:
    """Read the person's inboxes that are due, or the one they asked for."""
    from . import google, outlook
    if not ready(deps.settings):
        return
    with db() as conn:
        with store.scope(conn, user["id"], work_name=deps.settings.work_space_name) as d:
            due = query(d.conn, """SELECT b.id, b.email, b.kind, b.secret, g.secret AS google FROM desk.mailboxes b LEFT JOIN desk.google g ON g.id = b.google_id
                                   WHERE %s::uuid = b.id OR %s::uuid IS NULL AND NOT b.refused AND (b.tried_at IS NULL OR b.tried_at < %s)""",
                        (only, only, datetime.now(timezone.utc) - every))
    for box in due:
        rows, problem, refused = None, "", False
        try:
            rows = outlook.read_mail(outlook.access(db, user, deps.settings, box)) if box["kind"] == "outlook" else google.read_mail(deps.settings, box["google"]) if box["google"] else read(deps.extra.get("mail", download)(box["email"], _lock(deps.settings).decrypt(box["secret"].encode()).decode()))
        except InvalidToken:
            problem, refused = "I can't open the saved password any more. Connect this inbox again.", True
        except ServiceError as e:
            problem, refused = e.message, isinstance(e, Refused)
        except Exception as e:  # never log the message: it could hold something private
            log.warning("inbox not read (%s)", type(e).__name__)
            problem = "Something went wrong while I read it."
        with db() as conn:
            with store.scope(conn, user["id"], work_name=deps.settings.work_space_name) as d:
                keep(d, box["id"], rows, problem, refused)


def mailboxes(d: Desk) -> list[dict]:
    """Without the passwords: they are never shown again."""
    return query(d.conn, "SELECT id, space_id, email, read_at, problem, refused, google_id, kind FROM desk.mailboxes ORDER BY created_at")


def newest(d: Desk) -> list[dict]:
    from . import outlook
    rows = query(d.conn, """SELECT m.id, m.space_id, m.message_id, m.from_name, m.from_email, m.subject, m.sent_at, m.unread, b.email AS inbox, b.kind
                            FROM desk.mail m JOIN desk.mailboxes b ON b.id = m.mailbox_id ORDER BY m.sent_at DESC LIMIT 100""")
    for m in rows:
        if m["kind"] == "outlook":
            m["link"] = outlook.WEB
            continue
        m["link"] = f"https://mail.google.com/mail/?authuser={quote(m['inbox'], safe='')}" + (
            f"#search/{quote('rfc822msgid:' + m['message_id'], safe='')}" if m["message_id"] else "")
    return rows


def delete(d: Desk, box_id) -> None:
    """The password and the list go with it."""
    _one(query_one(d.conn, "DELETE FROM desk.mailboxes WHERE id = %s AND google_id IS NULL RETURNING id", (_id(box_id),)))

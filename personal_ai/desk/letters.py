"""The text of one mail, fetched when the person asks for it, and sending one after their yes. Only with an app password.

The text is read out and shown, never stored and never given to the AI. A mail is only sent as the exact draft they said yes
to (see store.approve), from their own Gmail address through Gmail's own server.
"""
from __future__ import annotations

import email
import html
import imaplib
import re
import smtplib
import ssl
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from ..db import query
from ..web.services import ServiceError
from . import mail
from .store import Desk

SMTP = "smtp.gmail.com"
MOST = 300_000                       # bytes of one mail: the text comes before the attachments
ID = re.compile(r"[^\s<>\"\\\x00-\x1f\x7f]{1,500}")   # written by strangers, and it goes into commands and headers


class NotSent(ServiceError):
    """Surely not sent: it can be tried again."""


class Unsure(ServiceError):
    """The line broke while sending: it may have gone out."""


def fetch(address: str, password: str, message_id: str) -> bytes:
    """One mail from the inbox, which stays unread. Errors never hold the password."""
    if not ID.fullmatch(message_id or ""):
        raise ServiceError(404, "I can't open that one from here. Open it in Gmail.")
    box = None
    try:
        box = imaplib.IMAP4_SSL(mail.HOST, 993, ssl_context=ssl.create_default_context(), timeout=20)
        try:
            box.login(address, password)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            raise mail.Refused(422, "Google said no. Connect your inbox again on the Mail page.") from None
        box.select("INBOX", readonly=True)
        ok, found = box.uid("SEARCH", None, "HEADER", "Message-ID", f'"<{message_id}>"')
        ids = (found[0] or b"").split() if ok == "OK" and found else []
        if not ids:
            raise ServiceError(404, "That mail isn't in your inbox any more.")
        ok, rows = box.uid("FETCH", ids[-1].decode(), f"(BODY.PEEK[]<0.{MOST}>)")
        raw = next((r[1] for r in rows or [] if isinstance(r, tuple)), None) if ok == "OK" else None
        if not raw:
            raise ServiceError(502, "Gmail didn't answer properly.")
        return raw
    except (OSError, imaplib.IMAP4.error):
        raise ServiceError(503, "I couldn't reach Gmail.") from None
    finally:
        if box is not None:
            try:
                box.logout()
            except (OSError, imaplib.IMAP4.error):
                pass


def words(raw: bytes) -> str:
    """What they wrote, without the earlier mails quoted under it."""
    try:
        part = email.message_from_bytes(raw, policy=policy.default).get_body(preferencelist=("plain", "html"))
        text = part.get_content() if part else ""
        if part and part.get_content_type() == "text/html":
            text = re.sub(r"(?is)<(style|script|head|title)\b.*?</\1\s*>|<!--.*?-->|<blockquote\b.*", " ", text)
            text = re.sub(r"(?i)<br\s*/?>|</(?:p|div|tr|li|h\d)\s*>", "\n", re.sub(r"\s+", " ", text))
            text = html.unescape(re.sub(r"<[^>]*>", "", text))
    except Exception:  # written by strangers
        return ""
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u00ad\u034f\ufeff]", "", text.replace("\r\n", "\n"))
    text = re.split(r"(?m)^\s*(?:On .{5,200}\n?.{0,200}wrote:|-{2,}\s*(?:Original|Forwarded) message\s*-{2,}|_{20,})\s*$", text, maxsplit=1)[0]
    lines = [" ".join(line.split()) for line in text.split("\n") if not line.lstrip().startswith(">")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def build(address: str, *, to: str, subject: str, body: str, reply_to: str = "") -> EmailMessage:
    m = EmailMessage(policy=policy.SMTP)
    m["From"], m["To"], m["Subject"], m["Date"], m["Message-ID"] = address, to, subject, formatdate(localtime=True), make_msgid(domain=address.rsplit("@", 1)[-1])
    if ID.fullmatch(reply_to or ""):
        m["In-Reply-To"] = m["References"] = f"<{reply_to}>"
    m.set_content(body)
    return m


def send(address: str, password: str, *, to: str, subject: str, body: str, reply_to: str = "") -> None:
    m, server = build(address, to=to, subject=subject, body=body, reply_to=reply_to), None
    try:
        try:
            server = smtplib.SMTP_SSL(SMTP, 465, context=ssl.create_default_context(), timeout=30)
            server.login(address, password)
        except smtplib.SMTPAuthenticationError:
            raise NotSent(422, "Google said no, so I didn't send it. Connect your inbox again on the Mail page.") from None
        except (OSError, smtplib.SMTPException):
            raise NotSent(503, "I couldn't reach Gmail, so it isn't sent.") from None
        try:
            server.send_message(m)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError):
            raise NotSent(422, "Gmail didn't take it, so it isn't sent. Check the address.") from None
        except (OSError, smtplib.SMTPException):
            raise Unsure(502, "The line broke while I was sending. Look in your Sent folder before you try again.") from None
    finally:
        if server is not None:
            try:
                server.close()
            except OSError:
                pass


def people(d: Desk, name: str) -> list[tuple[str, str]]:
    """[(name, address)] of everyone this can mean, from the person's contacts and their inbox."""
    want = re.findall(r"\w+", name.lower())
    rows = query(d.conn, """SELECT full_name AS name, email FROM desk.contacts WHERE email <> ''
                            UNION ALL SELECT from_name, from_email FROM desk.mail WHERE from_email <> ''""")
    found: dict[str, str] = {}
    for r in rows:
        has = re.findall(r"\w+", f"{r['name']} {r['email'].split('@')[0]}".lower())
        if want and all(w in has for w in want):
            found.setdefault(r["email"].lower(), r["name"] or r["email"])
    return [(n, a) for a, n in found.items()]

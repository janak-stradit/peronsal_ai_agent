"""Connect Google: the inbox and the calendar with one button, through Google's own Allow page.

It asks for view-only access: mail headers without the text (gmail.metadata) and calendar events. Google gives a refresh
token, which is kept encrypted like a mail password (see mail.py) and deleted, and withdrawn at Google, on disconnect.
What it reads lands in the same tables as mail.py and agenda.py, and none of it is given to the AI.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from email.utils import parseaddr
from urllib.parse import urlencode

import requests
from cryptography.fernet import InvalidToken

from ..db import execute, query, query_one
from ..web.services import ServiceError
from . import agenda, mail, store
from .store import Desk, _id, _one

log = logging.getLogger(__name__)
ALLOW, TOKEN, REVOKE = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", "https://oauth2.googleapis.com/revoke"
MAIL = "https://www.googleapis.com/auth/gmail.metadata"
CALENDAR = "https://www.googleapis.com/auth/calendar.events.readonly"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
EVENTS_API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
BACK_PATH, COOKIE, MINUTES = "/desk/google/back", "pai_google", 10


def ready(settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret) and mail.ready(settings)


def _client(settings) -> dict:
    if not ready(settings):
        raise ServiceError(503, "Connecting Google isn't set up on this server yet.")
    return {"client_id": settings.google_client_id, "client_secret": settings.google_client_secret}


# ---------------------------------------------------------------------------- the Allow page

def start(settings, user: dict, space_id: str) -> tuple[str, str]:
    """(Google's address, what to remember in this browser until the person comes back)."""
    who, state, verifier = _client(settings), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    keep = mail._lock(settings).encrypt(json.dumps({"state": state, "verifier": verifier, "user": str(user["id"]), "space": space_id}).encode())
    return ALLOW + "?" + urlencode({
        "client_id": who["client_id"], "redirect_uri": settings.app_base_url + BACK_PATH, "response_type": "code",
        "scope": f"openid email {MAIL} {CALENDAR}", "state": state, "access_type": "offline", "prompt": "consent select_account",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
        "code_challenge_method": "S256"}), keep.decode()


def finish(settings, user: dict, kept: str, state: str, code: str) -> dict:
    """Swap Google's one-time code for access. Only in the browser and for the person who pressed the button."""
    who = _client(settings)
    try:
        k = json.loads(mail._lock(settings).decrypt((kept or "").encode(), ttl=MINUTES * 60))
    except InvalidToken:
        raise ServiceError(400, "That took too long, or it started in another browser. Press Connect Google again.") from None
    if not secrets.compare_digest(k["state"].encode(), (state or "").encode()) or k["user"] != str(user["id"]) or not code:
        raise ServiceError(400, "That didn't come from your own button. Press Connect Google again.")
    got = _token({**who, "code": code, "code_verifier": k["verifier"], "grant_type": "authorization_code", "redirect_uri": settings.app_base_url + BACK_PATH})
    allowed = set(str(got.get("scope", "")).split())
    if not got.get("refresh_token") or not allowed & {MAIL, CALENDAR}:
        raise ServiceError(400, "Google didn't give me access to your mail or calendar. Connect again and tick the boxes there.")
    try:                      # straight from Google over a secure line, so its signature needs no checking
        part = got["id_token"].split(".")[1]
        address = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["email"].lower()
    except (KeyError, IndexError, ValueError, AttributeError):
        raise ServiceError(502, "Google didn't say which account this is.") from None
    return {"space": k["space"], "email": address[:254], "secret": got["refresh_token"], "mail": MAIL in allowed, "calendar": CALENDAR in allowed}


def _token(form: dict) -> dict:
    """Errors never hold what was sent."""
    try:
        r = requests.post(TOKEN, data=form, timeout=(5, 20), allow_redirects=False)
        got = r.json()
    except (requests.RequestException, ValueError):
        raise ServiceError(503, "I couldn't reach Google.") from None
    if r.status_code == 200:
        return got
    log.warning("google token: %s", re.sub(r"[^a-z_]", "", str(got.get("error", "")) if isinstance(got, dict) else "")[:40])
    if isinstance(got, dict) and got.get("error") == "invalid_grant":
        raise mail.Refused(422, "Google ended this connection. Press Connect Google again.")
    raise ServiceError(502, "Google didn't accept the request. Whoever runs this server should check the Google settings.")


def save(d: Desk, settings, got: dict) -> str:
    space = d.space(got["space"])["id"]
    g = query_one(d.conn, """INSERT INTO desk.google (space_id, email, secret) VALUES (%s, %s, %s)
                             ON CONFLICT (space_id, email) DO UPDATE SET secret = EXCLUDED.secret RETURNING id""",
                  (space, got["email"], mail._lock(settings).encrypt(got["secret"].encode()).decode()))["id"]
    execute(d.conn, "DELETE FROM desk.calendars WHERE google_id = %s AND NOT %s", (g, got["calendar"]))
    execute(d.conn, "DELETE FROM desk.mailboxes WHERE google_id = %s AND NOT %s", (g, got["mail"]))
    if got["mail"]:           # takes over from an app password for the same inbox, which is then deleted
        execute(d.conn, """INSERT INTO desk.mailboxes (space_id, email, secret, google_id) VALUES (%s, %s, '', %s)
                           ON CONFLICT (space_id, email) DO UPDATE SET secret = '', kind = 'gmail', google_id = EXCLUDED.google_id, refused = false, tried_at = NULL, problem = ''""",
                (space, got["email"], g))
    if got["calendar"]:
        execute(d.conn, """INSERT INTO desk.calendars (space_id, name, link, google_id) VALUES (%s, %s, %s, %s)
                           ON CONFLICT (space_id, link) DO UPDATE SET google_id = EXCLUDED.google_id, tried_at = NULL, problem = ''""",
                (space, got["email"], f"google:{g}", g))
    return str(g)


def accounts(d: Desk) -> list[dict]:
    """Without the tokens."""
    return query(d.conn, """SELECT g.id, g.space_id, g.email, g.created_at, EXISTS (SELECT 1 FROM desk.mailboxes WHERE google_id = g.id) AS mail,
                            EXISTS (SELECT 1 FROM desk.calendars WHERE google_id = g.id) AS calendar FROM desk.google g ORDER BY g.created_at""")


def disconnect(d: Desk, settings, google_id) -> str:
    """Delete it with everything read through it. Gives the token to withdraw at Google, or "" if another space still uses it."""
    g = _one(query_one(d.conn, "DELETE FROM desk.google WHERE id = %s RETURNING email, secret", (_id(google_id),)))
    if query_one(d.conn, "SELECT 1 AS x FROM desk.google WHERE email = %s", (g["email"],)):
        return ""
    try:
        return mail._lock(settings).decrypt(g["secret"].encode()).decode()
    except (InvalidToken, ServiceError):
        return ""


def withdraw(token: str) -> None:
    if token:
        try:
            requests.post(REVOKE, data={"token": token}, timeout=(5, 10), allow_redirects=False)
        except requests.RequestException:
            log.warning("could not tell Google about a disconnect")


# ---------------------------------------------------------------------------- reading

def _session(settings, secret: str) -> requests.Session:
    try:
        token = mail._lock(settings).decrypt(secret.encode()).decode()
    except InvalidToken:
        raise mail.Refused(422, "I can't open the saved connection any more. Press Connect Google again.") from None
    s = requests.Session()
    s.headers["Authorization"] = "Bearer " + _token({**_client(settings), "refresh_token": token, "grant_type": "refresh_token"})["access_token"]
    return s


def _get(s: requests.Session, url: str, what: str, **params) -> dict:
    try:
        r = s.get(url, params=params, timeout=(5, 20), allow_redirects=False)
        if r.status_code == 200:
            return r.json()
    except (requests.RequestException, ValueError):
        raise ServiceError(503, "I couldn't reach Google.") from None
    if r.status_code == 403:
        raise ServiceError(502, f"Google won't let me read the {what}. Its {what} service may be switched off for this app, or I asked too often.")
    raise ServiceError(502, "Google didn't answer properly.")


def read_mail(settings, secret: str) -> list[dict]:
    """The same rows as mail.read: newest first, never the text."""
    oldest, out = datetime.now(timezone.utc) - mail.BACK, []
    with _session(settings, secret) as s:
        for m in _get(s, GMAIL_API, "mail", labelIds="INBOX", maxResults=mail.MOST).get("messages", []):
            m = _get(s, f"{GMAIL_API}/{re.sub(r'[^A-Za-z0-9]', '', str(m['id']))}", "mail", format="metadata",
                     metadataHeaders=["From", "Subject", "Message-ID"], fields="internalDate,labelIds,payload/headers")
            sent = datetime.fromtimestamp(int(m["internalDate"]) / 1000, timezone.utc)
            if sent < oldest:
                break
            head = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
            name, address = parseaddr(head.get("from", ""))
            out.append({"message_id": mail._line(head.get("message-id"), 500).strip("<>"), "from_name": mail._line(name, 120),
                        "from_email": mail._line(address, 254), "subject": mail._line(head.get("subject"), 300), "sent_at": sent,
                        "unread": "UNREAD" in m.get("labelIds", [])})
    return sorted(out, key=lambda x: x["sent_at"], reverse=True)


def read_events(settings, secret: str, start: datetime, end: datetime, tz) -> list[dict]:
    """The same rows as agenda.read."""
    def moment(x: dict) -> datetime:
        if x.get("dateTime"):
            return datetime.fromisoformat(x["dateTime"].replace("Z", "+00:00"))
        return datetime.combine(datetime.fromisoformat(x["date"]).date(), time(), tz)
    with _session(settings, secret) as s:
        got = _get(s, EVENTS_API, "calendar", singleEvents="true", orderBy="startTime", timeMin=start.isoformat(), timeMax=end.isoformat(),
                   maxResults=agenda.MAX_EVENTS, fields="items(iCalUID,id,status,summary,location,start,end,attendees(email,displayName,self,resource))")
    out = {}
    for e in got.get("items", []):
        if e.get("status") == "cancelled" or not e.get("start"):
            continue
        starts = moment(e["start"])
        uid = str(e.get("iCalUID") or e.get("id") or "")[:300]
        out[(uid, starts)] = {
            "uid": uid, "title": str(e.get("summary") or "Busy").strip()[:300], "starts_at": starts,
            "ends_at": max(starts, moment(e["end"]) if e.get("end") else starts + timedelta()), "all_day": "dateTime" not in e["start"],
            "place": str(e.get("location") or "").strip()[:300],
            "people": [{"name": str(a.get("displayName") or "")[:120], "email": str(a["email"])[:254].lower()}
                       for a in e.get("attendees", [])[:50] if a.get("email") and not a.get("self") and not a.get("resource")]}
    return list(out.values())

"""Connect Outlook: an Outlook.com or Microsoft 365 inbox with one button, through Microsoft's own sign-in page.

It may read mail and send it, but not change or delete any, so nothing is marked as read. Who wrote, what about and when is kept like
in mail.py; the text of a mail is fetched when the person asks, and never kept or given to the AI. Microsoft gives a new key with
each use: the newest one is kept, encrypted with MAIL_KEY.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import requests
from cryptography.fernet import InvalidToken

from ..db import execute, query_one
from ..web.services import ServiceError
from . import letters, mail, store

log = logging.getLogger(__name__)
LOGIN, GRAPH = "https://login.microsoftonline.com/common/oauth2/v2.0", "https://graph.microsoft.com/v1.0/me"
SCOPES = "offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/Mail.Send"
BACK_PATH, COOKIE, MINUTES = "/desk/outlook/back", "pai_outlook", 10
WEB = "https://outlook.office.com/mail/"


def ready(settings) -> bool:
    return bool(settings.microsoft_client_id and settings.microsoft_client_secret) and mail.ready(settings)


def back_url(settings) -> str:
    """Microsoft takes http only for localhost, not for 127.0.0.1, when it is typed into its page."""
    return re.sub(r"^http://127\.0\.0\.1(?=[:/]|$)", "http://localhost", settings.app_base_url) + BACK_PATH


def _client(settings) -> dict:
    if not ready(settings):
        raise ServiceError(503, "Connecting Outlook isn't set up on this server yet.")
    return {"client_id": settings.microsoft_client_id, "client_secret": settings.microsoft_client_secret}


# ---------------------------------------------------------------------------- Microsoft's page

def start(settings, user: dict, host: str) -> tuple[str, str]:
    """(Microsoft's address, what to remember in this browser)"""
    who, back = _client(settings), back_url(settings)
    if host != urlsplit(back).hostname:      # the browser would come back without being signed in
        raise ServiceError(400, f"Open this app at {back.removesuffix(BACK_PATH)} first, then press Connect Outlook there.")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    keep = mail._lock(settings).encrypt(json.dumps({"for": "outlook", "state": state, "verifier": verifier, "user": str(user["id"])}).encode()).decode()
    return f"{LOGIN}/authorize?" + urlencode({
        "client_id": who["client_id"], "redirect_uri": back, "response_type": "code", "response_mode": "query", "scope": SCOPES, "state": state, "prompt": "select_account",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(), "code_challenge_method": "S256"}), keep


def finish(settings, user: dict, kept: str, state: str, code: str) -> dict:
    """Swap the one-time code for access. Only in the browser and for the person who pressed the button."""
    who = _client(settings)
    try:
        k = json.loads(mail._lock(settings).decrypt((kept or "").encode(), ttl=MINUTES * 60))
    except InvalidToken:
        raise ServiceError(400, "That took too long, or it started in another browser. Press Connect Outlook again.") from None
    if k.get("for") != "outlook" or k["user"] != str(user["id"]) or not code or not secrets.compare_digest(k["state"].encode(), (state or "").encode()):
        raise ServiceError(400, "That didn't come from your own button. Press Connect Outlook again.")
    got = _token({**who, "grant_type": "authorization_code", "code": code, "code_verifier": k["verifier"], "redirect_uri": back_url(settings)})
    if not got.get("refresh_token") or "mail.read" not in str(got.get("scope", "")).lower():
        raise ServiceError(400, "Microsoft didn't give me access to your mail. Connect again and accept what it asks there.")
    me = _json(got["access_token"], GRAPH, "account", **{"$select": "mail,userPrincipalName"})
    address = str(me.get("mail") or me.get("userPrincipalName") or "").strip().lower()[:254]
    if "@" not in address:
        raise ServiceError(502, "Microsoft didn't say which account this is.")
    return {"email": address, "secret": got["refresh_token"]}


def _token(form: dict) -> dict:
    """Errors never hold what was sent."""
    try:
        r = requests.post(f"{LOGIN}/token", data=form, timeout=(5, 20), allow_redirects=False)
        got = r.json()
    except (requests.RequestException, ValueError):
        raise ServiceError(503, "I couldn't reach Microsoft.") from None
    if r.status_code == 200 and isinstance(got, dict) and got.get("access_token"):
        return got
    why = re.sub(r"[^a-z_]", "", str(got.get("error", "")) if isinstance(got, dict) else "")[:40]
    log.warning("microsoft token: %s", why)
    if why in ("invalid_grant", "interaction_required", "consent_required"):
        raise mail.Refused(422, "Microsoft ended this connection. Press Connect Outlook again, under Connections.")
    raise ServiceError(502, "Microsoft didn't accept the request. Whoever runs this server should check the Microsoft settings.")


def save(d: store.Desk, settings, got: dict) -> str:
    return str(query_one(d.conn, """INSERT INTO desk.mailboxes (space_id, email, secret, kind) VALUES (%s, %s, %s, 'outlook')
                                    ON CONFLICT (space_id, email) DO UPDATE SET secret = EXCLUDED.secret, kind = 'outlook', google_id = NULL, refused = false, tried_at = NULL, problem = '' RETURNING id""",
                         (d.personal()["id"], got["email"], mail._lock(settings).encrypt(got["secret"].encode()).decode()))["id"])


def access(db, user: dict, settings, box: dict) -> str:
    """A key for the next minutes. The new lasting one is kept at once. db() opens a short transaction; none is held meanwhile."""
    try:
        old = mail._lock(settings).decrypt(box["secret"].encode()).decode()
    except InvalidToken:
        raise mail.Refused(422, "I can't open the saved connection any more. Connect Outlook again, under Connections.") from None
    got = _token({**_client(settings), "grant_type": "refresh_token", "refresh_token": old, "scope": SCOPES})
    if got.get("refresh_token"):
        with db() as conn, store.scope(conn, user["id"], work_name=settings.work_space_name) as d:     # unless it was connected again meanwhile
            execute(d.conn, "UPDATE desk.mailboxes SET secret = %s WHERE id = %s AND secret = %s", (mail._lock(settings).encrypt(got["refresh_token"].encode()).decode(), box["id"], box["secret"]))
    return got["access_token"]


# ---------------------------------------------------------------------------- mail

def _get(token: str, url: str, what: str, most: int = 2_000_000, **params) -> bytes:
    """At most `most` bytes: the text of a mail comes before its attachments."""
    got = b""
    try:
        with requests.get(url, params=params, headers={"Authorization": "Bearer " + token}, timeout=(5, 20), allow_redirects=False, stream=True) as r:
            status = r.status_code
            for part in r.iter_content(65536) if status == 200 else ():
                got += part
                if len(got) >= most:
                    break
    except requests.RequestException:
        raise ServiceError(503, "I couldn't reach Outlook.") from None
    if status != 200:
        log.warning("outlook %s: %s", what, status)
        raise ServiceError(502, "Outlook asked me to wait. Try again in a few minutes." if status == 429 else "Outlook didn't answer properly.")
    return got[:most]


def _json(token: str, url: str, what: str, **params) -> dict:
    try:
        got = json.loads(_get(token, url, what, **params))
    except ValueError:
        got = None
    if not isinstance(got, dict):
        raise ServiceError(502, "Outlook didn't answer properly.")
    return got


def read_mail(token: str) -> list[dict]:
    """The same rows as mail.read: newest first, never the text."""
    since, out = (datetime.now(timezone.utc) - mail.BACK).strftime("%Y-%m-%dT%H:%M:%SZ"), []
    got = _json(token, GRAPH + "/mailFolders/inbox/messages", "list", **{"$select": "internetMessageId,from,subject,receivedDateTime,isRead", "$top": mail.MOST,
                                                                        "$filter": f"receivedDateTime ge {since}", "$orderby": "receivedDateTime desc"})
    for m in (got.get("value") or [])[:mail.MOST]:
        try:
            who = (m.get("from") or {}).get("emailAddress") or {}
            out.append({"message_id": mail._line(m.get("internetMessageId"), 500).strip("<>"), "from_name": mail._line(who.get("name"), 120), "from_email": mail._line(who.get("address"), 254),
                        "subject": mail._line(m.get("subject"), 300), "sent_at": datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")), "unread": not m.get("isRead", True)})
        except Exception as e:           # written by strangers
            log.warning("one mail left out (%s)", type(e).__name__)
    return sorted(out, key=lambda x: x["sent_at"], reverse=True)


def fetch(token: str, message_id: str) -> bytes:
    """One mail, which stays unread."""
    if not letters.ID.fullmatch(message_id or ""):
        raise ServiceError(404, "I can't open that one from here. Open it in Outlook.")
    wanted = f"<{message_id}>".replace("'", "''")
    found = _json(token, GRAPH + "/messages", "search", **{"$filter": f"internetMessageId eq '{wanted}'", "$select": "id", "$top": 1}).get("value")
    id_ = str(found[0].get("id")) if found else ""
    if not re.fullmatch(r"[A-Za-z0-9_=-]{1,600}", id_):
        raise ServiceError(404, "That mail isn't in your inbox any more.")
    return _get(token, f"{GRAPH}/messages/{id_}/$value", "text", letters.MOST)


def send(token: str, address: str, *, to: str, subject: str, body: str, reply_to: str = "") -> None:
    raw = letters.build(address, to=to, subject=subject, body=body, reply_to=reply_to).as_bytes()
    try:
        r = requests.post(GRAPH + "/sendMail", data=base64.b64encode(raw), headers={"Authorization": "Bearer " + token, "Content-Type": "text/plain"}, timeout=(5, 30), allow_redirects=False)
    except requests.ConnectTimeout:
        raise letters.NotSent(503, "I couldn't reach Outlook, so it isn't sent.") from None
    except requests.RequestException:
        raise letters.Unsure(502, "The line broke while I was sending. Look in your Sent folder before you try again.") from None
    if r.status_code == 202:
        return
    log.warning("outlook send: %s", r.status_code)
    if 400 <= r.status_code < 500:
        raise letters.NotSent(422, "Outlook didn't take it, so it isn't sent.")
    raise letters.Unsure(502, "Outlook gave no clear answer. Look in your Sent folder before you try again.")

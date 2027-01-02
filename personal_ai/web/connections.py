"""The Connections page: other apps a person connects with one button, and takes away with another.

Connecting follows OAuth 2.1 with PKCE, as Swiggy asks: press Connect, say yes on the app's own page, come back with a code that is
good once, for two minutes, in that browser and for that person. In practice the app's page is one of ours and says so. It never asks
for a phone number, a code or a password.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from types import SimpleNamespace
from urllib.parse import urlencode

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from ..db import execute, query, query_one
from ..desk import google, mail, outlook, store
from . import accounts as acc
from . import shops, swiggy
from .runtime import client, tx
from .services import ServiceError

PAGE, BACK, ALLOW, COOKIE = "/desk/connections", "/desk/connections/back", "/desk/connections/practice", "pai_connect"
MINUTES, CODE_SECONDS = 10, 120
LIMITS = (200, 300, 500, 750, 1000)
# What people ask for, and how it stands. Checked on 2 January 2027
LATER = (("Instacart (US, Canada)", "Can make a shopping list from a talk. It needs a key from Instacart, and their approval of a short video."), ("Zomato", "Doesn't let other apps connect yet."),
         ("DoorDash (US)", "Only for partners it picks."), ("Amazon", "Blocks assistants, except for partners it picks."), ("Uber Eats", "No official way found."), ("Deliveroo, Just Eat, Talabat", "No official way found."))


def ready(settings) -> bool:
    return mail.ready(settings)


def _lock(settings) -> Fernet:
    if not ready(settings):
        raise ServiceError(503, "Connections aren't set up on this server yet. Whoever runs it needs to add MAIL_KEY.")
    return Fernet(settings.mail_key)


def _key(settings, use: str) -> bytes:
    """A key of its own for each use, made from MAIL_KEY."""
    _lock(settings)
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"personal-ai {use}".encode()).derive(base64.urlsafe_b64decode(settings.mail_key))


def seal(settings, user_id, details: dict) -> str:
    """An order's details, encrypted with AES-256. They only open for the same person."""
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_key(settings, "orders")).encrypt(nonce, json.dumps(details).encode(), str(user_id).encode())).decode()


def unseal(settings, user_id, kept: str) -> dict | None:
    """None when it can't be opened any more, for example after MAIL_KEY was changed."""
    try:
        raw = base64.b64decode(kept or "")
        return json.loads(AESGCM(_key(settings, "orders")).decrypt(raw[:12], raw[12:], str(user_id).encode()))
    except (InvalidTag, ValueError, ServiceError):
        return None


def mark_of(settings, *what) -> str:
    """Stands for exactly this, and can't be guessed from the outside."""
    return hmac.new(_key(settings, "order marks"), json.dumps(what).encode(), hashlib.sha256).hexdigest()


def _open(settings, kept: str, seconds: int) -> dict:
    try:
        return json.loads(_lock(settings).decrypt((kept or "").encode(), ttl=seconds))
    except InvalidToken:
        raise ServiceError(400, "That took too long, or it started in another browser. Press Connect again.") from None


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def start(settings, user: dict) -> tuple[str, str]:
    """(where to send them, what to remember in this browser)"""
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    keep = _lock(settings).encrypt(json.dumps({"for": "connect", "state": state, "verifier": verifier, "user": str(user["id"])}).encode()).decode()
    return ALLOW + "?" + urlencode({"state": state, "code_challenge": _challenge(verifier)}), keep


def practice_code(settings, user: dict, challenge: str) -> str:
    """What Swiggy's server would give after their yes."""
    return _lock(settings).encrypt(json.dumps({"for": "code", "challenge": challenge, "user": str(user["id"])}).encode()).decode()


def finish(settings, user: dict, kept: str, state: str, code: str) -> dict:
    k = _open(settings, kept, MINUTES * 60)
    if k.get("for") != "connect" or k["user"] != str(user["id"]) or not code or not secrets.compare_digest(k["state"].encode(), (state or "").encode()):
        raise ServiceError(400, "That didn't come from your own button. Press Connect again.")
    c = _open(settings, code, CODE_SECONDS)
    if c.get("for") != "code" or c["user"] != k["user"] or not secrets.compare_digest(c["challenge"], _challenge(k["verifier"])):
        raise ServiceError(400, "That didn't come from your own button. Press Connect again.")
    return {"access_token": "practice-" + secrets.token_urlsafe(16)}


def save(conn, settings, user: dict, got: dict) -> None:
    execute(conn, """INSERT INTO core.connections (user_id, app, practice, secret) VALUES (%s, 'swiggy', true, %s)
                     ON CONFLICT (user_id, app) DO UPDATE SET secret = EXCLUDED.secret, practice = true""", (user["id"], _lock(settings).encrypt(json.dumps(got).encode()).decode()))


def mine(conn, user_id, app: str = "swiggy") -> dict | None:
    """Without the key."""
    return query_one(conn, "SELECT id, app, practice, most, created_at FROM core.connections WHERE user_id = %s AND app = %s", (user_id, app))


def service(row: dict, user: dict, deps):
    """What to talk to for this connection."""
    if not row["practice"]:
        raise ServiceError(503, "Real orders aren't switched on yet.")
    return deps.extra.get("swiggy", swiggy.Practice)(str(user["id"]))


def register(app: FastAPI, h: SimpleNamespace) -> None:
    settings = app.state.settings

    def page(request: Request, code: int = 200, **more):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                google_has, boxes = google.accounts(d), mail.mailboxes(d)
            food = mine(conn, user["id"])
            orders = query(conn, "SELECT id, status, practice, details, created_at FROM core.orders WHERE user_id = %s AND status NOT IN ('waiting', 'dropped') ORDER BY created_at DESC LIMIT 10", (user["id"],))
        orders = [{**o, "what": unseal(settings, user["id"], o.pop("details"))} for o in orders]
        return h.render(request, "connections.html", code, user=user, food=food, orders=orders, boxes=boxes, google_has=google_has, ready=ready(settings), limits=LIMITS, later=LATER, shops=shops.SHOPS, outlook_ready=outlook.ready(settings), outlook_back=outlook.back_url(settings), **more)

    def done(request: Request, action: str, work, msg: str):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            work(conn, user)
            acc.log_activity(conn, action, user=user, client=client(request))
        return h.redirect(f"{PAGE}?msg={msg}")

    @app.get(PAGE, response_class=HTMLResponse, include_in_schema=False)
    def connections(request: Request):
        return page(request)

    @app.post(PAGE + "/swiggy", include_in_schema=False)
    async def connect(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        try:
            url, keep = start(settings, user)
        except ServiceError as e:
            return page(request, e.status, error=e.message)
        out = h.redirect(url)
        out.set_cookie(COOKIE, keep, max_age=MINUTES * 60, httponly=True, samesite="lax", secure=settings.cookie_secure, path=PAGE)
        return out

    @app.get(ALLOW, response_class=HTMLResponse, include_in_schema=False)
    def practice_page(request: Request, state: str = "", code_challenge: str = ""):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        return h.render(request, "connect_practice.html", user=user, state=state[:100], challenge=code_challenge[:100])

    @app.post(ALLOW, include_in_schema=False)
    async def practice_answer(request: Request):
        f = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        said = {"code": practice_code(settings, user, str(f.get("challenge") or ""))} if f.get("allow") == "yes" else {"error": "access_denied"}
        return h.redirect(BACK + "?" + urlencode({**said, "state": str(f.get("state") or "")}))

    @app.get(BACK, include_in_schema=False)
    def back(request: Request, state: str = "", code: str = "", error: str = ""):
        try:
            if error:
                raise ServiceError(400, "You didn't allow it, so nothing is connected.")
            out = done(request, "app_connected", lambda conn, user: save(conn, settings, user, finish(settings, user, request.cookies.get(COOKIE, ""), state, code)), "app_connected")
        except ServiceError as e:
            if e.status == 401:
                raise
            out = page(request, e.status, error=e.message)
        out.delete_cookie(COOKIE, path=PAGE)
        return out

    @app.post(PAGE + "/outlook", include_in_schema=False)
    async def outlook_start(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        try:
            url, keep = outlook.start(settings, user, request.url.hostname)
        except ServiceError as e:
            return page(request, e.status, error=e.message)
        out = h.redirect(url)
        out.set_cookie(outlook.COOKIE, keep, max_age=outlook.MINUTES * 60, httponly=True, samesite="lax", secure=settings.cookie_secure, path=outlook.BACK_PATH)
        return out

    @app.get(outlook.BACK_PATH, include_in_schema=False)
    def outlook_back(request: Request, state: str = "", code: str = "", error: str = ""):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        try:
            if error:
                raise ServiceError(400, "You didn't allow it at Microsoft, so nothing is connected." if error == "access_denied" else "Microsoft stopped the connection. Try again.")
            got = outlook.finish(settings, user, request.cookies.get(outlook.COOKIE, ""), state, code)
            with tx(request) as conn:
                with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                    box = outlook.save(d, settings, got)
                acc.log_activity(conn, "outlook_connected", user=user, client=client(request))
            mail.refresh(lambda: tx(request), user, app.state.deps, box)
            out = h.redirect(f"{PAGE}?msg=outlook_connected")
        except ServiceError as e:
            out = page(request, e.status, error=e.message)
        out.delete_cookie(outlook.COOKIE, path=outlook.BACK_PATH)
        return out

    @app.post(PAGE + "/swiggy/limit", include_in_schema=False)
    async def limit(request: Request):
        most = str((await h.read_form(request)).get("most") or "")
        if most not in map(str, LIMITS):
            return page(request, 400, error="Pick one of the amounts.")
        return done(request, "app_limit", lambda conn, user: execute(conn, "UPDATE core.connections SET most = %s WHERE user_id = %s AND app = 'swiggy'", (int(most), user["id"])), "saved")

    @app.post(PAGE + "/orders/delete", include_in_schema=False)
    async def forget_orders(request: Request):
        from . import foodtalk
        await h.read_form(request)

        def work(conn, user):          # one that is on its way this minute stays, so that it can't be lost halfway
            execute(conn, "DELETE FROM core.orders WHERE user_id = %s AND NOT (status = 'placing' AND created_at > now() - interval '20 minutes')", (user["id"],))
            foodtalk.forget(user["id"])
        return done(request, "orders_deleted", work, "orders_deleted")

    @app.post(PAGE + "/swiggy/delete", include_in_schema=False)
    async def disconnect(request: Request):
        await h.read_form(request)

        def work(conn, user):
            execute(conn, "DELETE FROM core.connections WHERE user_id = %s AND app = 'swiggy'", (user["id"],))
            execute(conn, "UPDATE core.orders SET status = 'dropped' WHERE user_id = %s AND app = 'swiggy' AND status = 'waiting'", (user["id"],))
        return done(request, "app_disconnected", work, "app_disconnected")

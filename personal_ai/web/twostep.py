"""Two-step sign-in: a 6-digit code from an authenticator app after the password (TOTP, RFC 6238). Standard library only."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from types import SimpleNamespace
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from ..db import execute, query_one
from . import accounts as acc
from .runtime import client, tx
from .services import ServiceError

STEP = 30
TICKET_MINUTES = 5


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def matching_step(secret: str, code: str, after: int = 0) -> int | None:
    """The time step this code belongs to: now, or one either side for clocks that are a little off. Each works once."""
    now = int(time.time()) // STEP
    for step in (now, now - 1, now + 1):
        if step > after and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def is_on(conn, user_id) -> bool:
    return query_one(conn, "SELECT 1 AS x FROM core.two_step WHERE user_id = %s AND enabled_at IS NOT NULL", (user_id,)) is not None


def check(conn, user_id, code: str) -> bool:
    """A code from the app, or one of the recovery codes. Either is used up."""
    row = query_one(conn, "SELECT * FROM core.two_step WHERE user_id = %s AND enabled_at IS NOT NULL FOR UPDATE", (user_id,))
    code = "".join(str(code or "").split()).replace("-", "").lower()
    if row is None or not code:
        return False
    if len(code) == 6 and code.isascii() and code.isdigit():
        step = matching_step(row["secret"], code, row["last_step"])
        if step is None:
            return False
        execute(conn, "UPDATE core.two_step SET last_step = %s WHERE user_id = %s", (step, user_id))
        return True
    return query_one(conn, """UPDATE core.two_step SET recovery = array_remove(recovery, %s) WHERE user_id = %s AND %s = ANY (recovery)
                              RETURNING user_id""", (_hash(code), user_id, _hash(code))) is not None


def begin(conn, user_id) -> str:
    """A secret to put in the app. Not in force until `finish` sees a right code."""
    if is_on(conn, user_id):
        raise ServiceError(409, "Two-step sign-in is already on.")
    row = query_one(conn, """INSERT INTO core.two_step (user_id, secret) VALUES (%s, %s)
                             ON CONFLICT (user_id) DO UPDATE SET user_id = EXCLUDED.user_id RETURNING secret""", (user_id, new_secret()))
    return row["secret"]


def finish(conn, user_id, code: str) -> list[str]:
    """Switch it on. Returns the recovery codes, which are shown this one time."""
    row = query_one(conn, "SELECT secret FROM core.two_step WHERE user_id = %s AND enabled_at IS NULL FOR UPDATE", (user_id,))
    step = matching_step(row["secret"], "".join(str(code or "").split())) if row else None
    if step is None:
        raise ServiceError(400, "That code isn't right. Wait for the next one in your app and try again.")
    codes = [secrets.token_hex(5) for _ in range(8)]
    execute(conn, "UPDATE core.two_step SET enabled_at = now(), last_step = %s, recovery = %s WHERE user_id = %s",
            (step, [_hash(c) for c in codes], user_id))
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def turn_off(conn, user_id) -> None:
    execute(conn, "DELETE FROM core.two_step WHERE user_id = %s", (user_id,))


# The password was right: a short-lived ticket stands for that while the person looks up the code.

def give_ticket(conn, user_id) -> str:
    raw = secrets.token_urlsafe(32)
    execute(conn, "DELETE FROM core.two_step_tickets WHERE expires_at < now()")
    execute(conn, f"""INSERT INTO core.two_step_tickets (token_hash, user_id, expires_at)
                      VALUES (%s, %s, now() + interval '{TICKET_MINUTES} minutes')""", (_hash(raw), user_id))
    return raw


def ticket_user(conn, raw: str):
    row = query_one(conn, "SELECT user_id FROM core.two_step_tickets WHERE token_hash = %s AND expires_at > now()", (_hash(raw or ""),))
    return row and acc.get_user(conn, row["user_id"])


def use_ticket(conn, raw: str) -> None:
    execute(conn, "DELETE FROM core.two_step_tickets WHERE token_hash = %s", (_hash(raw),))


def qr_svg(link: str) -> str:
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.renderSVG import drawToString
    from reportlab.graphics.shapes import Drawing
    widget = QrCodeWidget(link, barLevel="M")
    x0, y0, x1, y1 = widget.getBounds()
    svg = drawToString(Drawing(220, 220, widget, transform=[220 / (x1 - x0), 0, 0, 220 / (y1 - y0), 0, 0]))
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode() if isinstance(svg, str) else svg).decode()


def register(app: FastAPI, h: SimpleNamespace) -> None:
    def show(request, conn, user, status=200, **more):
        secret = None if is_on(conn, user["id"]) else begin(conn, user["id"])
        link = secret and f"otpauth://totp/{quote('Personal AI:' + user['email'])}?" + urlencode({"secret": secret, "issuer": "Personal AI"}, quote_via=quote)
        return h.render(request, "two_step.html", status, user=user, secret=secret and " ".join(secret[i:i + 4] for i in range(0, 32, 4)),
                        qr=secret and qr_svg(link), link=link, **more)

    @app.get("/account/two-step", response_class=HTMLResponse, include_in_schema=False)
    def page(request: Request):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            return show(request, conn, user)

    @app.post("/account/two-step/{what}", include_in_schema=False)
    async def change(request: Request, what: str):
        form = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            if what == "on":
                try:
                    codes = finish(conn, user["id"], form.get("code", ""))
                except ServiceError as e:
                    return show(request, conn, user, e.status, error=e.message)
                acc.log_activity(conn, "two_step_on", user=user, client=client(request))
                return h.render(request, "two_step.html", user=user, codes=codes)
            if what == "off":
                if acc.login_locked(conn, email=user["email"], ip=client(request).ip):
                    return show(request, conn, user, 429, error="Too many tries. Wait 15 minutes.")
                if not check(conn, user["id"], form.get("code", "")):
                    acc.log_activity(conn, "login_failed", user=user, result="failure", client=client(request), details={"reason": "bad_code"})
                    return show(request, conn, user, 400, error="That code isn't right.")
                turn_off(conn, user["id"])
                acc.log_activity(conn, "two_step_off", user=user, client=client(request))
                return h.redirect("/account?msg=two_step_off")
        raise ServiceError(404, "I don't know how to do that.")

"""Notifications: one short message to a person's own devices when their scheduled routines finish.

Uses the Web Push standard, so it works in browsers and in the installed app without an app store. Messages are encrypted
for the device; they carry only a headline, never the result itself. A device is tied to the sign-in that turned
notifications on: signing out, or being signed out, stops them.

Needs VAPID_PRIVATE_KEY (make one with: python -m personal_ai.cli push-key). Without it the feature is hidden.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from ..db import execute, query
from . import today
from .runtime import tx
from .services import ServiceError
from .talk import named

log = logging.getLogger("personal_ai.push")
MAX_DEVICES = 10
KEEP_SECONDS = 6 * 3600   # a device that is off gets it within six hours, or not at all
# The browser makers' push services. The server only ever sends to these, whatever address a browser reports.
SERVICES = re.compile(r"(?:fcm\.googleapis\.com|android\.googleapis\.com|(?:[\w-]+\.)*push\.services\.mozilla\.com"
                      r"|(?:[\w-]+\.)*push\.apple\.com|(?:[\w-]+\.)*notify\.windows\.com)")


class Gone(Exception):
    """The device no longer accepts messages: forget it."""


# ---------------------------------------------------------------------------- keys

def new_private_key() -> str:
    from cryptography.hazmat.primitives.asymmetric import ec
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return base64.urlsafe_b64encode(number.to_bytes(32, "big")).decode().rstrip("=")


@lru_cache(maxsize=4)
def public_key(private: str) -> str:
    """The key browsers need to subscribe, or "" when notifications are not set up."""
    if not private:
        return ""
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        raw = base64.urlsafe_b64decode(private + "=" * (-len(private) % 4))
        if len(raw) != 32:
            raise ValueError("wrong length")
        point = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1()).public_key()
        return base64.urlsafe_b64encode(point.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)).decode().rstrip("=")
    except Exception as e:
        log.error("VAPID_PRIVATE_KEY is not usable (%s); notifications are off", type(e).__name__)
        return ""


# ---------------------------------------------------------------------------- devices

def clean(raw: str) -> dict:
    try:
        sub = json.loads(raw or "")
        endpoint, keys = sub["endpoint"], sub["keys"]
        p256dh, auth = keys["p256dh"], keys["auth"]
        url = urlsplit(endpoint)
        host_ok = url.scheme == "https" and url.port in (None, 443) and not url.username and SERVICES.fullmatch(url.hostname or "")
        sizes = [len(base64.urlsafe_b64decode(k + "=" * (-len(k) % 4))) for k in (p256dh, auth)]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ServiceError(400, "Your browser sent something I can't use. Please try again.") from None
    if not host_ok or len(endpoint) > 2000 or sizes != [65, 16]:
        raise ServiceError(400, "This browser's notification service isn't supported.")
    return {"endpoint": endpoint, "p256dh": p256dh, "auth": auth}


def save_device(conn, user: dict, session: dict, device: dict) -> None:
    execute(conn, """INSERT INTO core.push_devices (user_id, session_id, endpoint, p256dh, auth) VALUES (%s, %s, %s, %s, %s)
                     ON CONFLICT (endpoint) DO UPDATE SET user_id = EXCLUDED.user_id, session_id = EXCLUDED.session_id,
                         p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth, created_at = now()""",
            (user["id"], session["id"], device["endpoint"], device["p256dh"], device["auth"]))
    execute(conn, """DELETE FROM core.push_devices WHERE user_id = %s AND id NOT IN
                     (SELECT id FROM core.push_devices WHERE user_id = %s ORDER BY created_at DESC LIMIT %s)""",
            (user["id"], user["id"], MAX_DEVICES))


def devices(conn, user_id) -> list[dict]:
    return query(conn, """SELECT d.id, d.endpoint, d.p256dh, d.auth FROM core.push_devices d
                          JOIN core.auth_tokens t ON t.id = d.session_id JOIN core.users u ON u.id = d.user_id
                          WHERE d.user_id = %s AND t.used_at IS NULL AND u.status = 'active'""", (user_id,))


# ---------------------------------------------------------------------------- sending

def post(settings, device: dict, payload: dict) -> None:
    """Encrypt and send one message to one device."""
    from pywebpush import WebPushException, webpush
    contact = settings.app_base_url if settings.app_base_url.startswith("https://") else "mailto:notifications@example.com"
    try:
        webpush({"endpoint": device["endpoint"], "keys": {"p256dh": device["p256dh"], "auth": device["auth"]}},
                json.dumps(payload), vapid_private_key=settings.vapid_private_key, vapid_claims={"sub": contact},
                ttl=KEEP_SECONDS, timeout=10)
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            raise Gone() from None
        raise RuntimeError(f"push service answered {status}") from None


def send(conn, deps, user_id, payload: dict) -> int:
    """Send to all of a person's devices. Never raises for a device that fails. Returns how many were reached."""
    if not public_key(deps.settings.vapid_private_key):
        return 0
    sender, reached = deps.extra.get("push") or post, 0
    found = devices(conn, user_id)
    conn.commit()  # no transaction is held open while the messages go out
    for d in found:
        try:
            sender(deps.settings, d, payload)
            reached += 1
        except Gone:
            execute(conn, "DELETE FROM core.push_devices WHERE id = %s", (d["id"],))
            conn.commit()
        except Exception as e:
            log.warning("notification not delivered (%s: %s)", type(e).__name__, str(e)[:120])
    return reached


def _list(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if len(names) < 4 else \
        f"{', '.join(names[:2])} and {len(names) - 2} more"


def message(results: list[dict]) -> dict:
    """One message for everything that finished together. Each result: id, use_case, title, status, data."""
    ready = [r for r in results if r["status"] in today.READY]
    failed = [r for r in results if r["status"] not in today.READY]
    name = lambda r: named(r["use_case"], r["title"])  # noqa: E731
    url = f"/sections/{results[0]['id']}" if len(results) == 1 else "/dashboard"
    trouble = f"I couldn't get {_list([name(r) for r in failed])}. Open me to try again." if failed else ""
    if not ready:
        return {"title": "Something didn't work", "body": trouble, "url": url}
    alert = next(((a, r) for r in ready if r["use_case"] == "weather" for a in [today.weather_alert(r["data"])] if a), None)
    if alert:
        (title, why), source = alert
        rest = [name(r) for r in ready if r is not source]
        body = why + (f" {_list(rest)} {'is' if len(rest) == 1 else 'are'} ready too." if rest else "")
        title = title.rstrip(".")
    elif len(ready) == 1:
        title, body = f"{name(ready[0])} is ready", "Tap to see it."
    else:
        title, body = f"{len(ready)} things are ready", _list([name(r) for r in ready]) + "."
    return {"title": title[:120], "body": f"{body} {trouble}".strip()[:300], "url": url}


def tell_finished(conn, deps, run_ids: list) -> None:
    """After a scheduler pass: one message per person, however many of their routines ran."""
    if not run_ids or not public_key(deps.settings.vapid_private_key):
        return
    marks = ", ".join(["%s::uuid"] * len(run_ids))
    rows = query(conn, f"""SELECT s.id, s.user_id, u.timezone, r.id AS run_id, s.use_case, s.title, r.status,
                                  CASE WHEN s.use_case = 'weather' THEN r.data END AS data
                           FROM core.section_runs r JOIN core.sections s ON s.id = r.section_id
                           JOIN core.users u ON u.id = s.user_id WHERE r.id IN ({marks}) AND r.status <> 'running' ORDER BY r.started_at""", [str(i) for i in run_ids])
    from . import quiet
    people: dict = {}
    for r in rows:
        people.setdefault(r["user_id"], []).append(r)
    for user_id, results in people.items():
        quiet.interrupt(conn, deps, {"id": user_id, "timezone": results[0]["timezone"]}, f"routine:{results[0]['run_id']}", message(results), routine=True)


# ---------------------------------------------------------------------------- pages

def register(app: FastAPI, templates, h: SimpleNamespace) -> None:
    from . import quiet

    templates.env.globals["push_key"] = lambda: public_key(app.state.deps.settings.vapid_private_key)

    def ready():
        if not public_key(app.state.deps.settings.vapid_private_key):
            raise HTTPException(404, "Notifications are not set up on this server.")

    @app.get("/notifications", response_class=HTMLResponse, include_in_schema=False)
    def notifications(request: Request):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            hours = quiet.hours(conn, user["id"])
        ready()
        return h.render(request, "notifications.html", user=user, quiet=hours)

    @app.post("/notifications/quiet", include_in_schema=False)
    async def quiet_hours(request: Request):
        form = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            quiet.set_hours(conn, user["id"], form.get("quiet_from", ""), form.get("quiet_to", ""))
        return h.redirect("/notifications?msg=desk_saved")

    @app.post("/api/push/on", include_in_schema=False)
    async def turn_on(request: Request):
        form = await h.read_form(request)
        with tx(request) as conn:
            session, user = h.require_user(request, conn)
            ready()
            save_device(conn, user, session, clean(form.get("device", "")))
        return {"on": True}

    @app.post("/api/push/off", include_in_schema=False)
    async def turn_off(request: Request):
        form = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            execute(conn, "DELETE FROM core.push_devices WHERE user_id = %s AND endpoint = %s", (user["id"], form.get("endpoint", "")))
        return {"on": False}

    @app.post("/api/push/try", include_in_schema=False)
    async def try_one(request: Request):
        """Send a sample to this device only, so the person knows it works."""
        form = await h.read_form(request)

        def work():
            with tx(request) as conn:
                _, user = h.require_user(request, conn)
                ready()
                mine = [d for d in devices(conn, user["id"]) if d["endpoint"] == form.get("endpoint")]
            if not mine:
                raise ServiceError(404, "Turn notifications on first.")
            try:
                (app.state.deps.extra.get("push") or post)(app.state.deps.settings, mine[0], {
                    "title": "This is how I'll tell you", "body": "You'll hear from me when a routine is ready.", "url": "/dashboard"})
            except Exception as e:
                log.warning("sample notification failed (%s: %s)", type(e).__name__, str(e)[:120])
                raise ServiceError(502, "I couldn't send it. Turn notifications off and on again, then try once more.") from None
            return {"sent": True}
        return await run_in_threadpool(work)

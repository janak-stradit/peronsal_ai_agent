"""The one gate for notifications: at most three a day, nothing twice, and none of my own alerts in the quiet hours.

Routines arrive at the hour the person chose, so quiet hours don't hold those back; but they may use only two of the
three, so one stays free for something urgent. Whatever is held back is still on the Today and Desk pages.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..db import execute, query, query_one
from . import push
from .services import ServiceError
from .today import zone

PER_DAY, FOR_ROUTINES = 3, 2
QUIET = {"quiet_from": 20, "quiet_to": 8}


def hours(conn, user_id) -> dict:
    return query_one(conn, "SELECT quiet_from, quiet_to FROM core.alert_settings WHERE user_id = %s", (user_id,)) or dict(QUIET)


def set_hours(conn, user_id, start: str, end: str) -> None:
    if not (str(start).isdigit() and str(end).isdigit() and int(start) < 24 and int(end) < 24):
        raise ServiceError(400, "Choose two times.")
    execute(conn, """INSERT INTO core.alert_settings (user_id, quiet_from, quiet_to) VALUES (%s, %s, %s)
                     ON CONFLICT (user_id) DO UPDATE SET quiet_from = EXCLUDED.quiet_from, quiet_to = EXCLUDED.quiet_to""",
            (user_id, int(start), int(end)))


def is_quiet(h: dict, hour: int) -> bool:
    a, b = h["quiet_from"], h["quiet_to"]
    return a <= hour < b if a <= b else hour >= a or hour < b


def interrupt(conn, deps, user: dict, key: str, payload: dict, *, routine: bool = False) -> bool:
    """Send it if the person may be interrupted now. True when it went out."""
    now = datetime.now(timezone.utc).astimezone(zone(user))
    if not push.public_key(deps.settings.vapid_private_key) or not push.devices(conn, user["id"]):
        return False
    if not routine and is_quiet(hours(conn, user["id"]), now.hour):
        return False
    query(conn, "SELECT id FROM core.users WHERE id = %s FOR UPDATE", (user["id"],))  # one at a time, so the count is right
    n = query_one(conn, "SELECT count(*) AS n FROM core.interruptions WHERE user_id = %s AND day = %s", (user["id"], now.date()))["n"]
    if n >= (FOR_ROUTINES if routine else PER_DAY) or not query_one(
            conn, "INSERT INTO core.interruptions (user_id, key, day) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING key",
            (user["id"], key[:200], now.date())):
        conn.commit()
        return False
    return bool(push.send(conn, deps, user["id"], payload))


def tidy(conn) -> None:
    execute(conn, "DELETE FROM core.interruptions WHERE day < %s", (datetime.now(timezone.utc).date() - timedelta(days=60),))

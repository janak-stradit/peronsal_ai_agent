"""Sections: create, edit, pause, delete, schedule. Shared by the API and the HTML pages.

Every query is scoped by the owner's user id. Nothing here commits; the caller owns the transaction.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ..db import as_json, execute, query, query_one
from ..web import accounts as acc
from ..web.services import ServiceError
from . import ops
from .usecases import USE_CASES, SettingsError

ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]
MAX_SECTIONS_PER_USER = 20
MAX_SENDS_PER_HOUR = 10
RUN_STALE_AFTER = timedelta(minutes=15)  # a "running" run older than this no longer blocks a new one

SECTION_COLS = """s.id, s.user_id, s.use_case, s.title, s.settings, s.schedule_time, s.schedule_days, s.channel,
                  s.active, s.next_run_at, s.last_run_at, s.created_at, s.updated_at"""
RUN_COLS = """r.id, r.section_id, r.user_id, r.trigger, r.status, r.provider, r.from_cache, r.items_count, r.summary_md,
              r.llm_model, r.tokens_in, r.tokens_out, r.cost_usd, r.warnings, r.error, r.delivered_via, r.retry_of,
              r.started_at, r.finished_at"""


@dataclass
class Deps:
    """What sections need from outside: swapped for fakes in tests."""
    settings: Any
    providers: Callable[[str], list]            # kind -> provider chain
    geocode: Callable[[str], dict | None]
    llm_factory: Callable[[], Any] | None       # returns an LLM; None or raising = no summaries
    send_mail: Callable[..., str]
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------- schedule

def parse_time(value: str) -> time:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (value or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ServiceError(400, "Enter the delivery time as HH:MM, for example 07:30.")
    return time(int(m.group(1)), int(m.group(2)))


def parse_days(values) -> list[int]:
    try:
        days = sorted({int(v) for v in values})
    except (TypeError, ValueError):
        raise ServiceError(400, "Days must be numbers 0 (Monday) to 6 (Sunday).") from None
    if not days or any(d < 0 or d > 6 for d in days):
        raise ServiceError(400, "Pick at least one day.")
    return days


def next_run(after: datetime, at: time, days: list[int], tz_name: str) -> datetime:
    """First moment after `after` that falls on one of `days` at `at`, in the user's time zone (returned in UTC)."""
    tz = ZoneInfo(tz_name or "UTC")
    local = after.astimezone(tz)
    for offset in range(0, 8):
        day = (local + timedelta(days=offset)).date()
        candidate = datetime.combine(day, at, tzinfo=tz)
        if day.weekday() in days and candidate > local:
            return candidate.astimezone(timezone.utc)
    raise ValueError("no matching day")


# ---------------------------------------------------------------------------- reads

def list_sections(conn, user_id) -> list[dict]:
    """The user's sections, each with its latest run."""
    rows = query(conn, f"""
        SELECT {SECTION_COLS}, lr.id AS run_id, lr.status AS run_status, lr.summary_md AS run_summary,
               lr.started_at AS run_started_at, lr.finished_at AS run_finished_at, lr.provider AS run_provider,
               lr.error AS run_error, lr.warnings AS run_warnings,
               CASE WHEN s.use_case IN ('weather', 'events') THEN lr.data END AS run_data
        FROM core.sections s
        LEFT JOIN LATERAL (SELECT * FROM core.section_runs r WHERE r.section_id = s.id
                           ORDER BY r.started_at DESC LIMIT 1) lr ON true
        WHERE s.user_id = %s ORDER BY s.created_at DESC""", (user_id,))
    for r in rows:
        r["use_case_name"] = USE_CASES[r["use_case"]].name if r["use_case"] in USE_CASES else r["use_case"]
        r["description"] = describe(r)
    return rows


def describe(section: dict) -> str:
    uc = USE_CASES.get(section["use_case"])
    try:
        return uc.describe(section["settings"]) if uc else ""
    except (KeyError, TypeError):
        return ""


def get_section(conn, user_id, section_id) -> dict:
    """The section if it belongs to the user (any user when user_id is None, for admins)."""
    try:
        sid = str(uuid.UUID(str(section_id)))
    except ValueError:
        raise ServiceError(404, "Section not found.") from None
    sql = f"SELECT {SECTION_COLS} FROM core.sections s WHERE s.id = %s"
    params: list = [sid]
    if user_id is not None:
        sql += " AND s.user_id = %s"
        params.append(user_id)
    row = query_one(conn, sql, params)
    if row is None:
        raise ServiceError(404, "Section not found.")
    row["description"] = describe(row)
    return row


def list_runs(conn, section_id, limit: int = 20) -> list[dict]:
    return query(conn, f"SELECT {RUN_COLS} FROM core.section_runs r WHERE r.section_id = %s "
                       f"ORDER BY r.started_at DESC LIMIT %s", (section_id, limit))


def get_run(conn, user_id, run_id) -> dict:
    try:
        rid = str(uuid.UUID(str(run_id)))
    except ValueError:
        raise ServiceError(404, "Run not found.") from None
    sql = f"SELECT {RUN_COLS}, r.data FROM core.section_runs r WHERE r.id = %s"
    params: list = [rid]
    if user_id is not None:
        sql += " AND r.user_id = %s"
        params.append(user_id)
    row = query_one(conn, sql, params)
    if row is None:
        raise ServiceError(404, "Run not found.")
    return row


def list_all_runs(conn, *, status: str | None = None, user_id: str | None = None, limit: int = 100,
                  offset: int = 0) -> list[dict]:
    where, params = ["true"], []
    if status:
        where.append("r.status = %s")
        params.append(status)
    if user_id:
        where.append("r.user_id = %s")
        params.append(user_id)
    return query(conn, f"""
        SELECT {RUN_COLS}, s.title AS section_title, s.use_case, u.email AS user_email, u.full_name AS user_name
        FROM core.section_runs r JOIN core.sections s ON s.id = r.section_id JOIN core.users u ON u.id = r.user_id
        WHERE {' AND '.join(where)} ORDER BY r.started_at DESC LIMIT %s OFFSET %s""", params + [limit, offset])


def provider_usage(conn, days: int = 7) -> list[dict]:
    return query(conn, """SELECT provider, day, calls, errors FROM core.provider_usage
                          WHERE day >= (now() AT TIME ZONE 'utc')::date - %s::int ORDER BY day DESC, provider""", (days,))


# ---------------------------------------------------------------------------- writes

def _schedule_fields(form: dict, current: dict | None) -> tuple[time, list[int], str, bool]:
    at = parse_time(form["schedule_time"]) if form.get("schedule_time") is not None else \
        (current["schedule_time"] if current else time(7, 0))
    days = parse_days(form["schedule_days"]) if form.get("schedule_days") is not None else \
        (list(current["schedule_days"]) if current else ALL_DAYS)
    channel = form.get("channel") or (current["channel"] if current else "app")
    if channel not in ("app", "email"):
        raise ServiceError(400, "Delivery must be app or email.")
    active = bool(form["active"]) if form.get("active") is not None else (current["active"] if current else True)
    return at, days, channel, active


def create_section(conn, deps: Deps, user: dict, form: dict, *, client=None) -> dict:
    uc = USE_CASES.get(form.get("use_case", ""))
    if uc is None:
        raise ServiceError(400, "Unknown use case.")
    if getattr(uc, "admin_only", False) and user.get("role") != "admin":
        raise ServiceError(403, f"Only an admin can add a {uc.name.lower()} section.")
    if getattr(uc, "users_only", False) and user.get("role") == "admin":
        raise ServiceError(403, f"Admins run the {uc.name.lower()} itself: add that routine instead.")
    if user.get("role") != "admin" and user.get("allowed_use_cases") is not None and uc.key not in user["allowed_use_cases"]:
        raise ServiceError(403, "You do not have access to this kind of routine.")
    if getattr(uc, "max_per_user", None):
        mine = query_one(conn, "SELECT count(*) AS n FROM core.sections WHERE user_id = %s AND use_case = %s",
                         (user["id"], uc.key))["n"]
        if mine >= uc.max_per_user:
            raise ServiceError(400, f"You already have a {uc.name.lower()} routine. Open it from the Routines page.")
    count = query_one(conn, "SELECT count(*) AS n FROM core.sections WHERE user_id = %s", (user["id"],))["n"]
    if count >= MAX_SECTIONS_PER_USER:
        raise ServiceError(400, f"You can have at most {MAX_SECTIONS_PER_USER} routines.")
    try:
        settings = uc.validate(form.get("settings") or {}, None, deps.geocode)
    except SettingsError as e:
        raise ServiceError(400, str(e)) from None
    at, days, channel, active = _schedule_fields(form, None)
    title = (form.get("title") or "").strip()[:120] or uc.default_title(settings)
    nxt = next_run(datetime.now(timezone.utc), at, days, user["timezone"]) if active else None
    row = query_one(conn, """
        INSERT INTO core.sections (user_id, use_case, title, settings, schedule_time, schedule_days, channel, active,
                                   next_run_at)
        VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s) RETURNING id""",
                    (user["id"], uc.key, title, as_json(settings), at, days, channel, active, nxt))
    section = get_section(conn, user["id"], row["id"])
    acc.log_activity(conn, "section_created", user=user, client=client, target_type="section", target_id=row["id"],
                     details={"use_case": uc.key, "title": title})
    return section


def update_section(conn, deps: Deps, user: dict, section_id, form: dict, *, client=None) -> dict:
    current = get_section(conn, user["id"], section_id)
    uc = USE_CASES[current["use_case"]]
    settings = current["settings"]
    if form.get("settings") is not None:
        try:
            settings = uc.validate(form["settings"], current["settings"], deps.geocode)
        except SettingsError as e:
            raise ServiceError(400, str(e)) from None
    at, days, channel, active = _schedule_fields(form, current)
    title = (form.get("title") or "").strip()[:120] if form.get("title") is not None else current["title"]
    title = title or uc.default_title(settings)
    nxt = next_run(datetime.now(timezone.utc), at, days, user["timezone"]) if active else None
    execute(conn, """
        UPDATE core.sections SET title = %s, settings = %s::jsonb, schedule_time = %s, schedule_days = %s,
               channel = %s, active = %s, next_run_at = %s, updated_at = now()
        WHERE id = %s AND user_id = %s""",
            (title, as_json(settings), at, days, channel, active, nxt, current["id"], user["id"]))
    changed = {k: v for k, v in {"title": title, "settings": settings, "channel": channel, "active": active,
                                 "schedule_time": at.strftime("%H:%M"), "schedule_days": days}.items()
               if (current.get(k).strftime("%H:%M") if k == "schedule_time" else
                   list(current.get(k)) if k == "schedule_days" else current.get(k)) != v}
    if changed:
        action = "section_paused" if changed.keys() == {"active"} and not active else \
            "section_resumed" if changed.keys() == {"active"} else "section_updated"
        acc.log_activity(conn, action, user=user, client=client, target_type="section", target_id=current["id"],
                         details={"changed": sorted(changed)})
    return get_section(conn, user["id"], current["id"])


def delete_section(conn, user: dict, section_id, *, client=None) -> None:
    current = get_section(conn, user["id"], section_id)
    execute(conn, "DELETE FROM core.sections WHERE id = %s AND user_id = %s", (current["id"], user["id"]))
    acc.log_activity(conn, "section_deleted", user=user, client=client, target_type="section", target_id=current["id"],
                     details={"use_case": current["use_case"], "title": current["title"]})


def reschedule_user(conn, user: dict) -> None:
    """After a time zone change: recompute next run times."""
    for s in query(conn, "SELECT id, schedule_time, schedule_days FROM core.sections WHERE user_id = %s AND active",
                   (user["id"],)):
        execute(conn, "UPDATE core.sections SET next_run_at = %s WHERE id = %s",
                (next_run(datetime.now(timezone.utc), s["schedule_time"], list(s["schedule_days"]), user["timezone"]),
                 s["id"]))


def send_latest(conn, deps: Deps, user: dict, section_id, *, client=None) -> str:
    """Email the section's latest result to the user now. Returns "email" or "outbox"; raises ServiceError."""
    from .runner import EmailNotConfirmed, email_briefing
    if ops.is_stopped(conn):
        raise ServiceError(423, ops.STOPPED)
    section = get_section(conn, user["id"], section_id)
    run = query_one(conn, """SELECT id, summary_md, finished_at FROM core.section_runs
                             WHERE section_id = %s AND status IN ('succeeded', 'partial') AND summary_md IS NOT NULL
                             ORDER BY started_at DESC LIMIT 1""", (section["id"],))
    if run is None:
        raise ServiceError(400, "There is no result to send yet. Press Run now first.")
    if not user.get("email_verified_at"):
        raise ServiceError(403, "Confirm your email address first: use the link we emailed you, or ask an admin.")
    sent = query_one(conn, """SELECT count(*) AS n FROM core.activity_log WHERE user_id = %s AND action = 'section_sent'
                              AND occurred_at > now() - interval '1 hour'""", (user["id"],))["n"]
    if sent >= MAX_SENDS_PER_HOUR:
        raise ServiceError(429, f"You can send at most {MAX_SENDS_PER_HOUR} emails an hour. Try again later.")
    details = {"run_id": str(run["id"]), "to": user["email"]}
    try:
        how = email_briefing(deps, section, user, run["summary_md"], run["finished_at"])
    except EmailNotConfirmed:
        raise ServiceError(403, "Confirm your email address first.") from None
    except Exception as e:
        acc.log_activity(conn, "section_send_failed", user=user, client=client, result="failure", target_type="section",
                         target_id=section["id"], details={**details, "error": f"{type(e).__name__}: {str(e)[:200]}"})
        conn.commit()
        raise ServiceError(502, "The email could not be sent: the mail server refused it. "
                                "An admin needs to check the email (SMTP) settings.") from None
    acc.log_activity(conn, "section_sent", user=user, client=client, target_type="section", target_id=section["id"],
                     details={**details, "via": how})
    return how


def start_run(conn, user: dict, section_id, trigger: str, *, client=None, actor: dict | None = None, retry_of=None) -> dict:
    """Record a new run as 'running' (the runner fills it in). Refuses while another run is in progress."""
    if ops.is_stopped(conn):
        raise ServiceError(423, ops.STOPPED)
    section = get_section(conn, user["id"] if actor is None or actor.get("role") != "admin" else None, section_id)
    busy = query_one(conn, """SELECT id FROM core.section_runs WHERE section_id = %s AND status = 'running'
                              AND started_at > now() - %s::interval""",
                     (section["id"], f"{int(RUN_STALE_AFTER.total_seconds())} seconds"))
    if busy:
        raise ServiceError(409, "I'm already working on this. Wait a moment and refresh.")
    row = query_one(conn, """INSERT INTO core.section_runs (section_id, user_id, trigger, retry_of) VALUES (%s, %s, %s, %s)
                             RETURNING id""", (section["id"], section["user_id"], trigger, retry_of))
    acc.log_activity(conn, "section_run_started", user=user, actor=actor, client=client, target_type="section",
                     target_id=section["id"], details={"trigger": trigger, "run_id": str(row["id"])})
    return {"run_id": row["id"], "section": section}

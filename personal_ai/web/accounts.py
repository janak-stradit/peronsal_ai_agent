"""Users, sessions, one-time tokens and the activity log (core.users, core.auth_tokens, core.activity_log).

Functions take an open pg8000 connection and never commit: the caller (one web request, one CLI
command) owns the transaction.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import as_json, execute, query, query_one
from .security import DUMMY_HASH, hash_password, new_token, token_hash, verify_password

USER_COLS = ("id, full_name, email, timezone, role, status, helper_name, outfit, festivals, keep_talks, email_verified_at, last_login_at, "
             "advisory_profile, allowed_use_cases, created_at, updated_at, password_hash IS NOT NULL AS has_password")

# Login throttling: failures inside the window that lock further attempts.
LOGIN_WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_IP = 20

RESET_TTL = timedelta(hours=1)
INVITE_TTL = timedelta(hours=72)
VERIFY_TTL = timedelta(hours=48)
SESSION_TOUCH_EVERY = timedelta(minutes=5)


@dataclass
class Client:
    """Where a request came from, for the activity log."""
    ip: str | None = None
    user_agent: str | None = None


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------- activity log

def log_activity(conn, action: str, *, user: dict | None = None, actor: dict | None = None,
                 result: str = "success", target_type: str | None = None, target_id: Any = None,
                 client: Client | None = None, details: dict | None = None,
                 user_email: str | None = None) -> None:
    """Append one entry. `user` = the account it is about; `actor` = who did it (defaults to `user`)."""
    actor = actor if actor is not None else user
    client = client or Client()
    execute(conn, """
        INSERT INTO core.activity_log (user_id, user_email, actor_id, actor_email, action, result,
                                       target_type, target_id, ip, user_agent, details)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)""",
            (user["id"] if user else None, user["email"] if user else user_email,
             actor["id"] if actor else None, actor["email"] if actor else None,
             action, result, target_type, str(target_id) if target_id is not None else None,
             client.ip, (client.user_agent or "")[:500] or None,
             as_json(details) if details is not None else None))


def recent_failures(conn, *, email: str, ip: str | None) -> tuple[int, int]:
    since = now() - LOGIN_WINDOW
    by_email = query_one(conn, """
        SELECT count(*) AS n FROM core.activity_log
        WHERE action = 'login_failed' AND lower(user_email) = %s AND occurred_at >= %s""", (email, since))["n"]
    by_ip = 0
    if ip:
        by_ip = query_one(conn, """
            SELECT count(*) AS n FROM core.activity_log
            WHERE action = 'login_failed' AND ip = %s AND occurred_at >= %s""", (ip, since))["n"]
    return by_email, by_ip


def login_locked(conn, *, email: str, ip: str | None) -> bool:
    by_email, by_ip = recent_failures(conn, email=email, ip=ip)
    return by_email >= MAX_FAILURES_PER_EMAIL or by_ip >= MAX_FAILURES_PER_IP


ACTIVITY_PAGE = 100


def activity_filters(*, user_id: str | None = None, action: str | None = None, result: str | None = None,
                     q: str | None = None, date_from: str | None = None,
                     date_to: str | None = None) -> tuple[str, list]:
    where, params = ["true"], []
    if user_id:
        where.append("(a.user_id = %s OR a.actor_id = %s)")
        params += [user_id, user_id]
    if action:
        where.append("a.action = %s")
        params.append(action)
    if result in ("success", "failure"):
        where.append("a.result = %s")
        params.append(result)
    if q:
        where.append("(a.user_email ILIKE %s OR a.actor_email ILIKE %s OR a.ip ILIKE %s)")
        params += [f"%{q}%"] * 3
    if date_from:
        where.append("a.occurred_at >= %s::date")
        params.append(date_from)
    if date_to:
        where.append("a.occurred_at < %s::date + 1")
        params.append(date_to)
    return " AND ".join(where), params


def list_activity(conn, *, limit: int = ACTIVITY_PAGE, offset: int = 0, **filters) -> list[dict]:
    where, params = activity_filters(**filters)
    return query(conn, f"""
        SELECT a.id, a.occurred_at, a.user_id, a.user_email, a.actor_id, a.actor_email, a.action, a.result,
               a.target_type, a.target_id, a.ip, a.user_agent, a.details,
               sr.cost_usd AS run_cost_usd, sr.tokens_in AS run_tokens_in, sr.tokens_out AS run_tokens_out
        FROM core.activity_log a
        LEFT JOIN core.section_runs sr ON (a.details ? 'run_id') AND sr.id::text = (a.details->>'run_id')
        WHERE {where}
        ORDER BY a.occurred_at DESC, a.id DESC LIMIT %s OFFSET %s""", params + [limit, offset])


def activity_actions(conn) -> list[str]:
    return [r["action"] for r in query(conn, "SELECT DISTINCT action FROM core.activity_log ORDER BY action")]


# ---------------------------------------------------------------------------- users

def get_user(conn, user_id) -> dict | None:
    try:
        uid = str(uuid.UUID(str(user_id)))
    except ValueError:
        return None
    return query_one(conn, f"SELECT {USER_COLS} FROM core.users WHERE id = %s::uuid", (uid,))


def get_user_by_email(conn, email: str) -> dict | None:
    return query_one(conn, f"SELECT {USER_COLS}, password_hash FROM core.users WHERE lower(email) = %s",
                     (email.lower(),))


def create_user(conn, *, full_name: str, email: str, password: str | None, role: str = "user",
                timezone_name: str = "UTC", verified: bool = False) -> dict:
    return query_one(conn, f"""
        INSERT INTO core.users (full_name, email, timezone, password_hash, role, email_verified_at)
        VALUES (%s, %s, %s, %s, %s, CASE WHEN %s THEN now() END)
        RETURNING {USER_COLS}""",
                     (full_name, email.lower(), timezone_name, hash_password(password) if password else None,
                      role, verified))


def authenticate(conn, email: str, password: str) -> dict | None:
    """Return the user when the password matches; spends the same time on unknown emails."""
    user = get_user_by_email(conn, email)
    if user is None or not user["password_hash"]:
        verify_password(password, DUMMY_HASH)
        return None
    return user if verify_password(password, user["password_hash"]) else None


def set_password(conn, user_id, password: str) -> None:
    execute(conn, "UPDATE core.users SET password_hash = %s, updated_at = now() WHERE id = %s",
            (hash_password(password), user_id))


def update_profile(conn, user_id, *, full_name: str, timezone_name: str) -> None:
    execute(conn, "UPDATE core.users SET full_name = %s, timezone = %s, updated_at = now() WHERE id = %s",
            (full_name, timezone_name, user_id))


def set_advisory_profile(conn, user_id, advisory_profile: str) -> None:
    execute(conn, "UPDATE core.users SET advisory_profile = %s, updated_at = now() WHERE id = %s",
            (advisory_profile or None, user_id))


def set_allowed_use_cases(conn, user_id, keys: list[str] | None) -> None:
    execute(conn, "UPDATE core.users SET allowed_use_cases = %s, updated_at = now() WHERE id = %s",
            (keys, user_id))


def user_allows_use_case(user: dict, key: str) -> bool:
    if user.get("role") == "admin":
        return True
    allowed = user.get("allowed_use_cases")
    return True if allowed is None else key in allowed


def set_role(conn, user_id, role: str) -> None:
    execute(conn, "UPDATE core.users SET role = %s, updated_at = now() WHERE id = %s", (role, user_id))


def set_status(conn, user_id, status: str) -> None:
    execute(conn, "UPDATE core.users SET status = %s, updated_at = now() WHERE id = %s", (status, user_id))
    if status == "disabled":
        revoke_sessions(conn, user_id)


def mark_verified(conn, user_id) -> None:
    execute(conn, """UPDATE core.users SET email_verified_at = coalesce(email_verified_at, now()), updated_at = now()
                     WHERE id = %s""", (user_id,))


def delete_user(conn, user_id) -> None:
    execute(conn, "DELETE FROM core.users WHERE id = %s", (user_id,))


def count_admins(conn, *, active_only: bool = True) -> int:
    sql = "SELECT count(*) AS n FROM core.users WHERE role = 'admin'"
    if active_only:
        sql += " AND status = 'active'"
    return query_one(conn, sql)["n"]


def list_users(conn, *, q: str | None = None, role: str | None = None, status: str | None = None) -> list[dict]:
    where, params = ["true"], []
    if q:
        where.append("(u.email ILIKE %s OR u.full_name ILIKE %s)")
        params += [f"%{q}%", f"%{q}%"]
    if role in ("user", "admin"):
        where.append("u.role = %s")
        params.append(role)
    if status in ("active", "disabled"):
        where.append("u.status = %s")
        params.append(status)
    return query(conn, f"""
        SELECT u.id, u.full_name, u.email, u.timezone, u.role, u.status, u.email_verified_at, u.last_login_at, u.created_at,
               u.password_hash IS NOT NULL AS has_password,
               (SELECT count(*) FROM core.auth_tokens t WHERE t.user_id = u.id AND t.purpose = 'session'
                  AND t.used_at IS NULL AND t.expires_at > now()) AS active_sessions,
               (SELECT count(*) FROM core.activity_log a WHERE a.user_id = u.id
                  AND a.occurred_at >= now() - interval '7 days') AS events_7d
        FROM core.users u WHERE {' AND '.join(where)}
        ORDER BY u.created_at DESC""", params)


def user_stats(conn) -> dict:
    return query_one(conn, """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE status = 'active') AS active,
               count(*) FILTER (WHERE status = 'disabled') AS disabled,
               count(*) FILTER (WHERE role = 'admin') AS admins,
               count(*) FILTER (WHERE last_login_at >= now() - interval '7 days') AS active_7d,
               (SELECT count(*) FROM core.activity_log WHERE action = 'login_failed'
                  AND occurred_at >= now() - interval '24 hours') AS failed_logins_24h
        FROM core.users""")


# ---------------------------------------------------------------------------- sessions

def create_session(conn, user: dict, *, days: int, client: Client) -> str:
    raw, digest = new_token()
    execute(conn, """
        INSERT INTO core.auth_tokens (user_id, purpose, token_hash, ip, user_agent, expires_at)
        VALUES (%s, 'session', %s, %s, %s, %s)""",
            (user["id"], digest, client.ip, (client.user_agent or "")[:500] or None, now() + timedelta(days=days)))
    execute(conn, "UPDATE core.users SET last_login_at = now() WHERE id = %s", (user["id"],))
    return raw


def session_user(conn, raw: str | None) -> tuple[dict, dict] | None:
    """(session, user) for a valid session cookie of an active user, else None."""
    if not raw:
        return None
    row = query_one(conn, """
        SELECT t.id AS session_id, t.last_seen_at, t.expires_at, u.id
        FROM core.auth_tokens t JOIN core.users u ON u.id = t.user_id
        WHERE t.token_hash = %s AND t.purpose = 'session' AND t.used_at IS NULL
          AND t.expires_at > now() AND u.status = 'active'""", (token_hash(raw),))
    if row is None:
        return None
    if now() - row["last_seen_at"] > SESSION_TOUCH_EVERY:
        execute(conn, "UPDATE core.auth_tokens SET last_seen_at = now() WHERE id = %s", (row["session_id"],))
    return {"id": row["session_id"], "expires_at": row["expires_at"]}, get_user(conn, row["id"])


def end_session(conn, session_id) -> None:
    execute(conn, "UPDATE core.auth_tokens SET used_at = now() WHERE id = %s AND used_at IS NULL", (session_id,))


def revoke_sessions(conn, user_id, *, keep_session_id=None) -> int:
    rows = query(conn, """
        UPDATE core.auth_tokens SET used_at = now()
        WHERE user_id = %s AND purpose = 'session' AND used_at IS NULL AND id IS DISTINCT FROM %s
        RETURNING id""", (user_id, keep_session_id))
    return len(rows)


def list_sessions(conn, user_id) -> list[dict]:
    return query(conn, """
        SELECT id, ip, user_agent, created_at, last_seen_at, expires_at FROM core.auth_tokens
        WHERE user_id = %s AND purpose = 'session' AND used_at IS NULL AND expires_at > now()
        ORDER BY last_seen_at DESC""", (user_id,))


# ---------------------------------------------------------------------------- one-time tokens

def issue_token(conn, user_id, purpose: str, ttl: timedelta) -> str:
    """New one-time token; earlier unused tokens of the same purpose stop working."""
    execute(conn, """UPDATE core.auth_tokens SET used_at = now()
                     WHERE user_id = %s AND purpose = %s AND used_at IS NULL""", (user_id, purpose))
    raw, digest = new_token()
    execute(conn, """INSERT INTO core.auth_tokens (user_id, purpose, token_hash, expires_at)
                     VALUES (%s, %s, %s, %s)""", (user_id, purpose, digest, now() + ttl))
    return raw


def peek_token(conn, raw: str | None, purpose: str) -> dict | None:
    """The active user a valid, unused token belongs to (does not use it)."""
    if not raw:
        return None
    row = query_one(conn, """
        SELECT t.id AS token_id, t.user_id FROM core.auth_tokens t JOIN core.users u ON u.id = t.user_id
        WHERE t.token_hash = %s AND t.purpose = %s AND t.used_at IS NULL AND t.expires_at > now()
          AND u.status = 'active'""", (token_hash(raw), purpose))
    if row is None:
        return None
    user = get_user(conn, row["user_id"])
    user["token_id"] = row["token_id"]
    return user


def use_token(conn, raw: str | None, purpose: str) -> dict | None:
    """Mark the token used and return its user; None if invalid, expired or already used."""
    if not raw:
        return None
    row = query_one(conn, """
        UPDATE core.auth_tokens t SET used_at = now()
        FROM core.users u
        WHERE u.id = t.user_id AND t.token_hash = %s AND t.purpose = %s AND t.used_at IS NULL
          AND t.expires_at > now() AND u.status = 'active'
        RETURNING t.user_id""", (token_hash(raw), purpose))
    return get_user(conn, row["user_id"]) if row else None

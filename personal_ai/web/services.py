"""Account actions shared by the JSON API and the HTML pages.

Each function validates, changes the database, writes the activity log and sends emails. Problems
raise ServiceError(status, message); callers turn that into a JSON error or a form message.
Nothing here commits: the caller owns the transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
from zoneinfo import available_timezones

from ..config import Settings
from ..db import query_one
from . import accounts as acc
from . import mailer
from .security import normalize_email, password_problem, valid_email

TIMEZONES = sorted(tz for tz in available_timezones() if "/" in tz or tz == "UTC")
_TZ_SET = set(TIMEZONES)
RESET_REQUESTS_PER_HOUR = 3


class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class Ctx:
    conn: object
    settings: Settings
    send_mail: Callable[..., str]
    client: acc.Client


def _send(ctx: Ctx, user: dict, kind: str, path: str, token: str, actor: dict | None = None) -> None:
    builder = {"verify": mailer.verify_email, "reset": mailer.reset_password, "invite": mailer.invitation}[kind]
    link = f"{ctx.settings.app_base_url}{path}?token={token}"
    message = builder(ctx.settings, to=user["email"], name=user["full_name"], link=link)
    try:
        channel = ctx.send_mail(**message)
        acc.log_activity(ctx.conn, "email_sent", user=user, actor=actor, client=ctx.client,
                         details={"kind": kind, "channel": channel})
    except Exception as e:  # the account change still stands; the admin sees the failure in the log
        acc.log_activity(ctx.conn, "email_failed", user=user, actor=actor, result="failure", client=ctx.client,
                         details={"kind": kind, "error": str(e)[:300]})


def _check(*problems: str | None) -> None:
    for p in problems:
        if p:
            raise ServiceError(400, p)


# ---------------------------------------------------------------------------- sign in / out

class CodeNeeded(ServiceError):
    """The password is right, and the account also asks for a code."""

    def __init__(self, ticket: str):
        super().__init__(401, "Enter the code from your authenticator app.")
        self.ticket = ticket


def login(ctx: Ctx, email: str, password: str, code: str | None = None) -> tuple[dict, str]:
    """Return (user, raw session token). Raises CodeNeeded when two-step sign-in is on and no code came along."""
    email = normalize_email(email)
    if acc.login_locked(ctx.conn, email=email, ip=ctx.client.ip):
        acc.log_activity(ctx.conn, "login_blocked", user_email=email, result="failure", client=ctx.client)
        raise ServiceError(429, "Too many failed attempts. Wait 15 minutes, or reset your password.")
    user = acc.authenticate(ctx.conn, email, password) if email and password else None
    if user is None:
        known = acc.get_user_by_email(ctx.conn, email) if email else None
        acc.log_activity(ctx.conn, "login_failed", user=known, user_email=email, result="failure", client=ctx.client,
                         details={"reason": "bad_password" if known else "unknown_email"})
        raise ServiceError(401, "Email or password is incorrect.")
    if user["status"] != "active":
        acc.log_activity(ctx.conn, "login_failed", user=user, result="failure", client=ctx.client,
                         details={"reason": "disabled"})
        raise ServiceError(403, "This account is disabled. Contact the administrator.")
    from . import twostep
    if twostep.is_on(ctx.conn, user["id"]):
        if not code:
            raise CodeNeeded(twostep.give_ticket(ctx.conn, user["id"]))
        return _with_code(ctx, user, code)
    return _signed_in(ctx, user)


def login_code(ctx: Ctx, ticket: str, code: str) -> tuple[dict, str]:
    """The second step on the sign-in page."""
    from . import twostep
    user = twostep.ticket_user(ctx.conn, ticket)
    if user is None or user["status"] != "active":
        raise ServiceError(410, "That took a while, so please sign in again.")
    if acc.login_locked(ctx.conn, email=normalize_email(user["email"]), ip=ctx.client.ip):
        raise ServiceError(429, "Too many failed attempts. Wait 15 minutes, then sign in again.")
    out = _with_code(ctx, user, code)
    twostep.use_ticket(ctx.conn, ticket)
    return out


def _with_code(ctx: Ctx, user: dict, code: str) -> tuple[dict, str]:
    from . import twostep
    if not twostep.check(ctx.conn, user["id"], code):
        acc.log_activity(ctx.conn, "login_failed", user=user, result="failure", client=ctx.client, details={"reason": "bad_code"})
        raise ServiceError(401, "That code isn't right. Try the next one in your app.")
    return _signed_in(ctx, user)


def _signed_in(ctx: Ctx, user: dict) -> tuple[dict, str]:
    raw = acc.create_session(ctx.conn, user, days=ctx.settings.session_days, client=ctx.client)
    acc.log_activity(ctx.conn, "login_succeeded", user=user, client=ctx.client)
    return acc.get_user(ctx.conn, user["id"]), raw


def logout(ctx: Ctx, session: dict, user: dict) -> None:
    acc.end_session(ctx.conn, session["id"])
    acc.log_activity(ctx.conn, "logout", user=user, client=ctx.client)


def signup(ctx: Ctx, *, full_name: str, email: str, password: str, password2: str | None,
           timezone_name: str) -> tuple[dict, str]:
    if not ctx.settings.allow_signup:
        raise ServiceError(403, "Sign-up is by invitation only. Ask the administrator for an account.")
    full_name, email = full_name.strip()[:200], normalize_email(email)
    _check(None if full_name else "Enter your name.",
           None if valid_email(email) else "Enter a valid email.",
           password_problem(password, email=email),
           None if password2 is None or password == password2 else "The two passwords do not match.",
           None if timezone_name in _TZ_SET else "Pick a valid time zone, such as Asia/Kolkata.")
    if acc.get_user_by_email(ctx.conn, email):
        raise ServiceError(409, "An account with this email already exists. Sign in or reset your password.")
    user = acc.create_user(ctx.conn, full_name=full_name, email=email, password=password,
                           timezone_name=timezone_name)
    acc.log_activity(ctx.conn, "signed_up", user=user, client=ctx.client, target_type="user", target_id=user["id"])
    _send(ctx, user, "verify", "/verify-email", acc.issue_token(ctx.conn, user["id"], "email_verify", acc.VERIFY_TTL))
    raw = acc.create_session(ctx.conn, user, days=ctx.settings.session_days, client=ctx.client)
    acc.log_activity(ctx.conn, "login_succeeded", user=user, client=ctx.client, details={"via": "signup"})
    return acc.get_user(ctx.conn, user["id"]), raw


# ---------------------------------------------------------------------------- email + password links

def verify_email(ctx: Ctx, token: str) -> dict:
    user = acc.use_token(ctx.conn, token, "email_verify")
    if user is None:
        raise ServiceError(400, "This confirmation link is invalid, used or expired.")
    acc.mark_verified(ctx.conn, user["id"])
    acc.log_activity(ctx.conn, "email_verified", user=user, client=ctx.client)
    return user


def resend_verification(ctx: Ctx, user: dict) -> None:
    if user["email_verified_at"]:
        return
    _send(ctx, user, "verify", "/verify-email", acc.issue_token(ctx.conn, user["id"], "email_verify", acc.VERIFY_TTL))


def request_password_reset(ctx: Ctx, email: str) -> None:
    """Always succeeds from the caller's point of view, so it never reveals which emails have accounts."""
    email = normalize_email(email)
    user = acc.get_user_by_email(ctx.conn, email) if valid_email(email) else None
    recent = query_one(ctx.conn, """
        SELECT count(*) AS n FROM core.activity_log WHERE action = 'password_reset_requested'
          AND lower(user_email) = %s AND occurred_at >= now() - interval '1 hour'""", (email,))["n"]
    if user and user["status"] == "active" and recent < RESET_REQUESTS_PER_HOUR:
        acc.log_activity(ctx.conn, "password_reset_requested", user=user, client=ctx.client)
        _send(ctx, user, "reset", "/reset-password",
              acc.issue_token(ctx.conn, user["id"], "password_reset", acc.RESET_TTL))
        return
    reason = "throttled" if user and recent >= RESET_REQUESTS_PER_HOUR else "disabled" if user else "unknown_email"
    acc.log_activity(ctx.conn, "password_reset_requested", user=user, user_email=email, result="failure",
                     client=ctx.client, details={"reason": reason})


def check_reset_token(ctx: Ctx, token: str) -> dict:
    user = acc.peek_token(ctx.conn, token, "password_reset")
    if user is None:
        raise ServiceError(400, "This link is invalid, used or expired. Ask for a new one.")
    return user


def reset_password(ctx: Ctx, token: str, password: str, password2: str | None) -> dict:
    peek = check_reset_token(ctx, token)
    _check(password_problem(password, email=peek["email"]),
           None if password2 is None or password == password2 else "The two passwords do not match.")
    user = acc.use_token(ctx.conn, token, "password_reset")
    if user is None:  # used by a parallel request in between
        raise ServiceError(400, "This link was just used. Ask for a new one.")
    acc.set_password(ctx.conn, user["id"], password)
    acc.mark_verified(ctx.conn, user["id"])  # they proved they read that mailbox
    revoked = acc.revoke_sessions(ctx.conn, user["id"])
    acc.log_activity(ctx.conn, "password_reset", user=user, client=ctx.client, details={"sessions_revoked": revoked})
    return user


# ---------------------------------------------------------------------------- own account

def update_profile(ctx: Ctx, user: dict, *, full_name: str | None, timezone_name: str | None) -> dict:
    name = (full_name if full_name is not None else user["full_name"]).strip()[:200]
    tz = timezone_name if timezone_name is not None else user["timezone"]
    _check(None if name else "Enter your name.",
           None if tz in _TZ_SET else "Pick a valid time zone, such as Asia/Kolkata.")
    acc.update_profile(ctx.conn, user["id"], full_name=name, timezone_name=tz)
    if tz != user["timezone"]:  # scheduled sections run in the user's time zone
        from ..sections.service import reschedule_user
        reschedule_user(ctx.conn, {**user, "timezone": tz})
    acc.log_activity(ctx.conn, "profile_updated", user=user, client=ctx.client,
                     details={"from": {"full_name": user["full_name"], "timezone": user["timezone"]},
                              "to": {"full_name": name, "timezone": tz}})
    return acc.get_user(ctx.conn, user["id"])


def change_password(ctx: Ctx, session: dict, user: dict, *, current: str, new: str, new2: str | None) -> int:
    ok = acc.authenticate(ctx.conn, user["email"], current or "") is not None
    error = (None if ok else "Your current password is not correct.") \
        or password_problem(new, email=user["email"]) \
        or (None if new2 is None or new == new2 else "The two new passwords do not match.")
    if error:
        acc.log_activity(ctx.conn, "password_change_failed", user=user, result="failure", client=ctx.client,
                         details={"reason": error})
        raise ServiceError(400, error)
    acc.set_password(ctx.conn, user["id"], new)
    revoked = acc.revoke_sessions(ctx.conn, user["id"], keep_session_id=session["id"])
    acc.log_activity(ctx.conn, "password_changed", user=user, client=ctx.client, details={"sessions_revoked": revoked})
    return revoked


def revoke_other_sessions(ctx: Ctx, session: dict, user: dict) -> int:
    n = acc.revoke_sessions(ctx.conn, user["id"], keep_session_id=session["id"])
    acc.log_activity(ctx.conn, "sessions_revoked", user=user, client=ctx.client, details={"count": n})
    return n


# ---------------------------------------------------------------------------- admin

def admin_create_user(ctx: Ctx, admin: dict, *, full_name: str, email: str, role: str) -> dict:
    full_name, email = full_name.strip()[:200], normalize_email(email)
    _check(None if full_name else "Enter the user's name.",
           None if valid_email(email) else "Enter a valid email.",
           None if role in ("user", "admin") else "Role must be user or admin.")
    if acc.get_user_by_email(ctx.conn, email):
        raise ServiceError(409, "A user with this email already exists.")
    new = acc.create_user(ctx.conn, full_name=full_name, email=email, password=None, role=role,
                          timezone_name=admin["timezone"])
    acc.log_activity(ctx.conn, "user_created", user=new, actor=admin, client=ctx.client,
                     target_type="user", target_id=new["id"], details={"role": role})
    _send(ctx, new, "invite", "/reset-password",
          acc.issue_token(ctx.conn, new["id"], "password_reset", acc.INVITE_TTL), actor=admin)
    return new


def get_target(ctx: Ctx, user_id) -> dict:
    target = acc.get_user(ctx.conn, user_id)
    if target is None:
        raise ServiceError(404, "User not found.")
    return target


def admin_set_status(ctx: Ctx, admin: dict, target: dict, status: str) -> dict:
    _check(None if status in ("active", "disabled") else "Status must be active or disabled.")
    if target["id"] == admin["id"]:
        raise ServiceError(400, "You cannot disable your own account.")
    if status != target["status"]:
        acc.set_status(ctx.conn, target["id"], status)
        acc.log_activity(ctx.conn, "user_disabled" if status == "disabled" else "user_enabled", user=target,
                         actor=admin, client=ctx.client, target_type="user", target_id=target["id"])
    return acc.get_user(ctx.conn, target["id"])


def admin_set_role(ctx: Ctx, admin: dict, target: dict, role: str) -> dict:
    _check(None if role in ("user", "admin") else "Role must be user or admin.")
    if target["id"] == admin["id"]:
        raise ServiceError(400, "You cannot change your own role. Ask another admin.")
    if role != target["role"]:
        acc.set_role(ctx.conn, target["id"], role)
        acc.log_activity(ctx.conn, "role_changed", user=target, actor=admin, client=ctx.client,
                         target_type="user", target_id=target["id"], details={"from": target["role"], "to": role})
    return acc.get_user(ctx.conn, target["id"])


def admin_send_reset(ctx: Ctx, admin: dict, target: dict) -> None:
    if target["status"] != "active":
        raise ServiceError(400, "Enable the account before sending a reset link.")
    kind, ttl = ("reset", acc.RESET_TTL) if target["has_password"] else ("invite", acc.INVITE_TTL)
    acc.log_activity(ctx.conn, "password_reset_sent", user=target, actor=admin, client=ctx.client,
                     target_type="user", target_id=target["id"])
    _send(ctx, target, kind, "/reset-password",
          acc.issue_token(ctx.conn, target["id"], "password_reset", ttl), actor=admin)


def admin_revoke_sessions(ctx: Ctx, admin: dict, admin_session: dict, target: dict) -> int:
    keep = admin_session["id"] if target["id"] == admin["id"] else None
    n = acc.revoke_sessions(ctx.conn, target["id"], keep_session_id=keep)
    acc.log_activity(ctx.conn, "sessions_revoked", user=target, actor=admin, client=ctx.client,
                     target_type="user", target_id=target["id"], details={"count": n})
    return n


def admin_delete_user(ctx: Ctx, admin: dict, target: dict, confirm_email: str) -> None:
    if target["id"] == admin["id"]:
        raise ServiceError(400, "You cannot delete your own account.")
    if normalize_email(confirm_email) != target["email"].lower():
        raise ServiceError(400, "Type the user's email exactly to confirm the delete.")
    acc.log_activity(ctx.conn, "user_deleted", user=target, actor=admin, client=ctx.client,
                     target_type="user", target_id=target["id"],
                     details={"full_name": target["full_name"], "role": target["role"]})
    acc.delete_user(ctx.conn, target["id"])

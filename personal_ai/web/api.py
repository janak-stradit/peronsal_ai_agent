"""JSON API, /api/v1. Interactive docs: /docs.

Auth: POST /api/v1/auth/login returns an access token; send it as `Authorization: Bearer <token>`.
Tokens are server-side sessions (core.auth_tokens), so logout, password changes and admin
sign-outs revoke them immediately. The API never reads cookies, so it needs no CSRF token.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import accounts as acc
from . import services as svc
from .runtime import ctx, tx

router = APIRouter(prefix="/api/v1")
bearer = HTTPBearer(auto_error=False, description="Access token from POST /api/v1/auth/login")


# ---------------------------------------------------------------------------- schemas

class UserOut(BaseModel):
    id: UUID
    full_name: str
    email: str
    timezone: str
    role: Literal["user", "admin"]
    status: Literal["active", "disabled"]
    email_verified: bool
    has_password: bool
    last_login_at: datetime | None
    created_at: datetime


class AdminUserRow(UserOut):
    active_sessions: int
    events_7d: int


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the token expires")
    user: UserOut


class LoginIn(BaseModel):
    email: str
    password: str
    code: str | None = None  # needed when two-step sign-in is on


class SignupIn(BaseModel):
    full_name: str
    email: str
    password: str
    timezone: str = "UTC"


class TokenIn(BaseModel):
    token: str


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    token: str
    password: str


class ProfileIn(BaseModel):
    full_name: str | None = None
    timezone: str | None = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


class SessionOut(BaseModel):
    id: UUID
    ip: str | None
    user_agent: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    current: bool = False


class Message(BaseModel):
    message: str


class Count(BaseModel):
    count: int


class AdminCreateIn(BaseModel):
    full_name: str
    email: str
    role: Literal["user", "admin"] = "user"


class AdminPatchIn(BaseModel):
    role: Literal["user", "admin"] | None = None
    status: Literal["active", "disabled"] | None = None


class DeleteIn(BaseModel):
    confirm_email: str = Field(description="The user's email, typed again to confirm")


class ActivityOut(BaseModel):
    id: int
    occurred_at: datetime
    user_id: UUID | None
    user_email: str | None
    actor_id: UUID | None
    actor_email: str | None
    action: str
    result: str
    target_type: str | None
    target_id: str | None
    ip: str | None
    user_agent: str | None
    details: Any


class ActivityPage(BaseModel):
    items: list[ActivityOut]
    next_offset: int | None


class AdminUserDetail(BaseModel):
    user: UserOut
    sessions: list[SessionOut]
    recent_activity: list[ActivityOut]


class Stats(BaseModel):
    total: int
    active: int
    disabled: int
    admins: int
    active_7d: int
    failed_logins_24h: int


def user_out(u: dict) -> UserOut:
    return UserOut(**{k: u[k] for k in ("id", "full_name", "email", "timezone", "role", "status",
                                        "has_password", "last_login_at", "created_at")},
                   email_verified=u["email_verified_at"] is not None)


# ---------------------------------------------------------------------------- auth dependencies

class Auth:
    """The signed-in caller, with an open transaction for the request."""

    def __init__(self, request: Request, conn, session: dict, user: dict):
        self.request, self.conn, self.session, self.user = request, conn, session, user
        self.ctx = ctx(request, conn)


def _authenticated(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)):
    with tx(request) as conn:
        found = acc.session_user(conn, creds.credentials if creds else None)
        if found is None:
            raise HTTPException(401, "Not signed in, or the token expired.", headers={"WWW-Authenticate": "Bearer"})
        yield Auth(request, conn, *found)


def _admin(auth: Auth = Depends(_authenticated)) -> Auth:
    if auth.user["role"] != "admin":
        raise HTTPException(403, "Admins only.")
    return auth


def _commit(auth: Auth) -> None:
    """Commit before the response is sent (the dependency's own exit may run after it)."""
    auth.conn.commit()


# ---------------------------------------------------------------------------- auth

@router.post("/auth/login", response_model=TokenOut, tags=["auth"])
def login(body: LoginIn, request: Request):
    with tx(request) as conn:
        try:
            user, raw = svc.login(ctx(request, conn), body.email, body.password, body.code)
        except svc.ServiceError:
            conn.commit()  # keep the failed-attempt log entry
            raise
    return TokenOut(access_token=raw, expires_in=request.app.state.settings.session_days * 86400, user=user_out(user))


@router.post("/auth/signup", response_model=TokenOut, status_code=201, tags=["auth"])
def signup(body: SignupIn, request: Request):
    with tx(request) as conn:
        user, raw = svc.signup(ctx(request, conn), full_name=body.full_name, email=body.email,
                               password=body.password, password2=None, timezone_name=body.timezone)
    return TokenOut(access_token=raw, expires_in=request.app.state.settings.session_days * 86400, user=user_out(user))


@router.post("/auth/logout", response_model=Message, tags=["auth"])
def logout(auth: Auth = Depends(_authenticated)):
    svc.logout(auth.ctx, auth.session, auth.user)
    _commit(auth)
    return Message(message="Signed out.")


@router.post("/auth/verify-email", response_model=Message, tags=["auth"])
def verify_email(body: TokenIn, request: Request):
    with tx(request) as conn:
        svc.verify_email(ctx(request, conn), body.token)
    return Message(message="Email confirmed.")


@router.post("/auth/forgot-password", response_model=Message, tags=["auth"])
def forgot_password(body: ForgotIn, request: Request):
    with tx(request) as conn:
        svc.request_password_reset(ctx(request, conn), body.email)
    return Message(message="If an account exists for that address, a reset link was sent.")


@router.post("/auth/reset-password", response_model=Message, tags=["auth"])
def reset_password(body: ResetIn, request: Request):
    with tx(request) as conn:
        svc.reset_password(ctx(request, conn), body.token, body.password, None)
    return Message(message="Password set. Sign in with it now.")


# ---------------------------------------------------------------------------- me

@router.get("/me", response_model=UserOut, tags=["me"])
def me(auth: Auth = Depends(_authenticated)):
    return user_out(auth.user)


@router.patch("/me", response_model=UserOut, tags=["me"])
def update_me(body: ProfileIn, auth: Auth = Depends(_authenticated)):
    user = svc.update_profile(auth.ctx, auth.user, full_name=body.full_name, timezone_name=body.timezone)
    _commit(auth)
    return user_out(user)


@router.post("/me/password", response_model=Count, tags=["me"],
             description="Change password. Returns how many other sessions were signed out.")
def change_password(body: PasswordIn, auth: Auth = Depends(_authenticated)):
    try:
        n = svc.change_password(auth.ctx, auth.session, auth.user, current=body.current_password,
                                new=body.new_password, new2=None)
    finally:
        _commit(auth)  # a failed attempt is logged too
    return Count(count=n)


@router.post("/me/resend-verification", response_model=Message, tags=["me"])
def resend_verification(auth: Auth = Depends(_authenticated)):
    svc.resend_verification(auth.ctx, auth.user)
    _commit(auth)
    return Message(message="Sent, unless the email is already confirmed.")


@router.get("/me/sessions", response_model=list[SessionOut], tags=["me"])
def my_sessions(auth: Auth = Depends(_authenticated)):
    return [SessionOut(**s, current=s["id"] == auth.session["id"]) for s in acc.list_sessions(auth.conn, auth.user["id"])]


@router.post("/me/sessions/revoke-others", response_model=Count, tags=["me"])
def revoke_others(auth: Auth = Depends(_authenticated)):
    n = svc.revoke_other_sessions(auth.ctx, auth.session, auth.user)
    _commit(auth)
    return Count(count=n)


@router.get("/me/activity", response_model=list[ActivityOut], tags=["me"])
def my_activity(limit: int = Query(20, ge=1, le=200), auth: Auth = Depends(_authenticated)):
    return acc.list_activity(auth.conn, user_id=str(auth.user["id"]), limit=limit)


# ---------------------------------------------------------------------------- admin

@router.get("/admin/stats", response_model=Stats, tags=["admin"])
def admin_stats(auth: Auth = Depends(_admin)):
    return acc.user_stats(auth.conn)


@router.get("/admin/users", response_model=list[AdminUserRow], tags=["admin"])
def admin_users(q: str | None = None, role: Literal["user", "admin"] | None = None,
                status: Literal["active", "disabled"] | None = None, auth: Auth = Depends(_admin)):
    rows = acc.list_users(auth.conn, q=q, role=role, status=status)
    return [AdminUserRow(**user_out(r).model_dump(), active_sessions=r["active_sessions"],
                         events_7d=r["events_7d"]) for r in rows]


@router.post("/admin/users", response_model=UserOut, status_code=201, tags=["admin"],
             description="Create a user without a password; they are emailed a link to set one (valid 72 hours).")
def admin_create_user(body: AdminCreateIn, auth: Auth = Depends(_admin)):
    user = svc.admin_create_user(auth.ctx, auth.user, full_name=body.full_name, email=body.email, role=body.role)
    _commit(auth)
    return user_out(user)


@router.get("/admin/users/{user_id}", response_model=AdminUserDetail, tags=["admin"])
def admin_user(user_id: UUID, auth: Auth = Depends(_admin)):
    target = svc.get_target(auth.ctx, user_id)
    return AdminUserDetail(user=user_out(target),
                           sessions=[SessionOut(**s) for s in acc.list_sessions(auth.conn, target["id"])],
                           recent_activity=acc.list_activity(auth.conn, user_id=str(target["id"]), limit=50))


@router.patch("/admin/users/{user_id}", response_model=UserOut, tags=["admin"],
              description="Change role and/or status. Disabling signs the user out everywhere.")
def admin_patch_user(user_id: UUID, body: AdminPatchIn, auth: Auth = Depends(_admin)):
    target = svc.get_target(auth.ctx, user_id)
    if body.role is not None:
        target = svc.admin_set_role(auth.ctx, auth.user, target, body.role)
    if body.status is not None:
        target = svc.admin_set_status(auth.ctx, auth.user, target, body.status)
    _commit(auth)
    return user_out(target)


@router.post("/admin/users/{user_id}/send-reset", response_model=Message, tags=["admin"])
def admin_send_reset(user_id: UUID, auth: Auth = Depends(_admin)):
    svc.admin_send_reset(auth.ctx, auth.user, svc.get_target(auth.ctx, user_id))
    _commit(auth)
    return Message(message="Password link sent.")


@router.post("/admin/users/{user_id}/revoke-sessions", response_model=Count, tags=["admin"])
def admin_revoke_sessions(user_id: UUID, auth: Auth = Depends(_admin)):
    n = svc.admin_revoke_sessions(auth.ctx, auth.user, auth.session, svc.get_target(auth.ctx, user_id))
    _commit(auth)
    return Count(count=n)


@router.delete("/admin/users/{user_id}", response_model=Message, tags=["admin"])
def admin_delete_user(user_id: UUID, body: DeleteIn, auth: Auth = Depends(_admin)):
    svc.admin_delete_user(auth.ctx, auth.user, svc.get_target(auth.ctx, user_id), body.confirm_email)
    _commit(auth)
    return Message(message="User deleted.")


@router.get("/admin/activity", response_model=ActivityPage, tags=["admin"])
def admin_activity(user_id: UUID | None = None, action: str | None = None,
                   result: Literal["success", "failure"] | None = None,
                   q: str | None = Query(None, description="Matches user email, actor email or IP"),
                   date_from: date | None = None, date_to: date | None = None,
                   limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                   auth: Auth = Depends(_admin)):
    rows = acc.list_activity(auth.conn, limit=limit + 1, offset=offset, user_id=str(user_id) if user_id else None,
                             action=action, result=result, q=q,
                             date_from=date_from.isoformat() if date_from else None,
                             date_to=date_to.isoformat() if date_to else None)
    return ActivityPage(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None)


@router.get("/admin/activity/actions", response_model=list[str], tags=["admin"])
def admin_activity_actions(auth: Auth = Depends(_admin)):
    return acc.activity_actions(auth.conn)

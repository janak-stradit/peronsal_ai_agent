"""FastAPI app: the JSON API (/api/v1, docs at /docs) and simple HTML pages for login, account and admin.

Run:          python -m personal_ai.cli web              -> http://127.0.0.1:8000  (API docs: /docs)
First admin:  python -m personal_ai.cli create-admin --email you@example.com --name "Your Name"

The HTML pages use a session cookie + CSRF token; the API uses Bearer tokens. Both call the same
service layer (services.py), so validation, throttling and activity logging are identical.
"""
import csv
import io
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import Settings, load_settings
from ..db import connect, execute, query_one
from . import accounts as acc
from . import mailer
from . import services as svc
from .api import router as api_router
from .sections_api import router as sections_api_router
from . import sections_web
from . import connections, ears, clothes, helper, learning, listen, push, skills, talk, talks, today, twostep, voice
from ..desk import attention
from ..desk import web as desk_web
from ..sections.service import Deps, list_sections
from .runtime import client, ctx, tx
from .services import TIMEZONES, ServiceError

HERE = Path(__file__).parent
SESSION_COOKIE = "pa_session"
CSRF_COOKIE = "pa_csrf"

# Fixed texts shown after a redirect (?msg=key), so no free text is reflected into the page.
MESSAGES = {
    "app_connected": "Connected. In Talk, say: order a paneer dosa.", "app_disconnected": "Disconnected. I deleted the key.", "saved": "Saved.", "orders_deleted": "Your orders are deleted here. Swiggy keeps its own list.", "outlook_connected": "Outlook is connected. In Talk, say: check my mail.",
    "welcome": "Welcome! Check your email to confirm your address.",
    "logged_out": "You are signed out.",
    "password_set": "Your password is set. Sign in with it now.",
    "profile_saved": "Profile saved.",
    "password_changed": "Password changed. Your other sessions were signed out.",
    "others_signed_out": "Your other sessions were signed out.",
    "verification_sent": "We sent a new confirmation link to your email.",
    "invited": "User created. They were emailed a link to set their password.",
    "reset_sent": "Password link sent.",
    "signed_out_user": "All of this user's sessions were signed out.",
    "status_changed": "Status changed.",
    "role_changed": "Role changed.",
    "deleted": "User deleted.",
    "section_created": "Saved. I'll do it at the time you picked, or press Do it now.",
    "section_running": "Working on it. The result will appear here.",
    "section_saved": "Saved.",
    "section_paused": "Switched off. I'll leave it alone until you switch it back on.",
    "section_resumed": "Switched on again.",
    "section_deleted": "Deleted.",
    "upload_saved": "Thanks. Your file was uploaded and will be in this week's team report.",
    "upload_replaced": "Your earlier file for that week was replaced with the new one.",
    "upload_deleted": "The file was removed.",
    "section_sent": "Sent. The briefing is on its way to your email.",
    "section_sent_outbox": "Email isn't set up on the server, so the briefing was saved to the outbox folder.",
    "send_nothing": "There is no result to send yet. Press Do it now first.",
    "send_unconfirmed": "Confirm your email address before sending briefings to it.",
    "send_limit": "You've sent 10 emails in the last hour. Try again later.",
    "send_failed": "The email could not be sent: the mail server refused it. An admin needs to check the SMTP settings.",
    "email_confirmed": "Email address marked as confirmed.",
    "all_set": "All set. I'm getting your first results now.",
    "trying_again": "Trying again now.",
    "routine_paused": "Switched off. I'll leave it alone until you switch it back on.",
    "routine_resumed": "Switched on again.",
    "two_step_off": "Two-step sign-in is off.",
    "desk_saved": "Saved.",
    "google_connected": "Google is connected. I can look, never change anything.",
    "google_disconnected": "Disconnected. I deleted what I read and told Google.",
    "skill_forgotten": "Forgotten.",
    "skill_back": "The earlier version is back.",
    "talks_on": "I'll keep our talks from now on.",
    "talks_off": "I've stopped keeping our talks. The ones below stay until you delete them.",
    "talk_deleted": "Deleted.",
    "talks_deleted": "All your past talks are deleted.",
    "mail_connected": "Connected. I change nothing in it, and send only what you say yes to.",
    "mail_disconnected": "Disconnected. I deleted the password and the list.",
    "helper_named": "Got it. That's my name now.",
    "clothes_chosen": "Thank you. I'll wear what you picked.",
    "calendar_read": "Added. If I had trouble reading it, the reason is below.",
    "meeting_read": "I've read all of it. Keep what's right and drop the rest.",
    "chapter_drafted": "I wrote a new version. Yours is still in the list of versions.",
    "chapter_approved": "Approved.",
    "memory_forgotten": "Forgotten. I deleted it and its earlier versions.",
    "message_waiting": "It's ready for you to read. Nothing goes out until you approve it and send it yourself.",
    "message_approved": "Approved for 24 hours. Open it in your mail and press send.",
    "message_sent": "Good. I've noted that you sent it.",
    "message_rejected": "Okay, I've dropped it.",
    "alert_useful": "Thanks. I'll keep telling you about things like this.",
    "alert_snoozed": "I'll remind you tomorrow.",
    "alert_dismissed": "Okay. I won't bring that up again unless it changes.",
    "alert_muted": "I'll stop telling you about those. You can switch them back on at the bottom of this page.",
    "all_stopped": "Everything is stopped: no routine runs, no email goes out and nothing can be approved.",
    "all_resumed": "Everything is running again. Routines that were missed run once now.",
    "ask_unsure": "I'm not sure which kind of help fits that. Pick the closest one here.",
}


class LoginRequired(Exception):
    pass


class CSRFError(Exception):
    pass


def default_deps(settings: Settings, send_mail) -> Deps:
    from ..llm import LLM, make_client
    from ..sections.providers import geocode, provider_chain
    return Deps(settings=settings, providers=lambda kind: provider_chain(kind, settings), geocode=geocode,
                llm_factory=lambda: LLM(make_client(settings), settings), send_mail=send_mail)


def create_app(settings: Settings | None = None, *, connect_fn=None, send_mail_fn=None, deps: Deps | None = None,
               run_inline: bool = False) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler = None
        if settings.scheduler_enabled:
            from ..sections.scheduler import Scheduler
            scheduler = Scheduler(app.state.connect, app.state.deps)
            scheduler.start()
        yield
        if scheduler:
            scheduler.stop()

    app = FastAPI(lifespan=lifespan, title="Personal AI API", version="1.0",
                  description="Login, account and admin API. Sign in with POST /api/v1/auth/login, then "
                              "click Authorize and paste the access token.",
                  redoc_url=None)
    app.state.settings = settings
    app.state.connect = connect_fn or (lambda: connect(settings))
    app.state.send_mail = send_mail_fn or (lambda **m: mailer.send_mail(settings, **m))
    app.state.deps = deps or default_deps(settings, app.state.send_mail)
    app.state.run_inline = run_inline
    app.include_router(api_router)
    app.include_router(sections_api_router)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")

    @pass_context
    def fmt_dt(context, value):
        if not value or isinstance(value, str):
            return value or ""
        try:
            local = value.astimezone(ZoneInfo(context.get("tz") or "UTC"))
        except Exception:
            local = value.astimezone(timezone.utc)
        return local.strftime("%d %b %Y, %H:%M ") + (local.tzname() or "")

    templates.env.filters["upfirst"] = lambda t: t[:1].upper() + t[1:]
    templates.env.filters["dt"] = fmt_dt
    templates.env.globals["helper_name"] = helper.name_of
    templates.env.globals["giant_in"] = clothes.folder
    templates.env.globals["wish"] = clothes.wish
    templates.env.filters["initials"] = _initials
    templates.env.filters["action_label"] = _action_label
    templates.env.filters["device"] = _device

    # ------------------------------------------------------------------ helpers

    def current(request: Request, conn):
        if not hasattr(request.state, "auth"):
            request.state.auth = acc.session_user(conn, request.cookies.get(SESSION_COOKIE))
        return request.state.auth

    def require_user(request: Request, conn) -> tuple[dict, dict]:
        auth = current(request, conn)
        if auth is None:
            raise LoginRequired()
        return auth

    def require_admin(request: Request, conn) -> tuple[dict, dict]:
        session, user = require_user(request, conn)
        if user["role"] != "admin":
            raise HTTPException(403, "Admins only.")
        return session, user

    async def read_form(request: Request) -> dict:
        form = await request.form()
        sent, cookie = str(form.get("csrf", "")), request.cookies.get(CSRF_COOKIE, "")
        if not cookie or not secrets.compare_digest(sent, cookie):
            raise CSRFError()
        return {k: (v.strip() if isinstance(v, str) and not k.startswith("password") else v)
                for k, v in form.items()}

    def render(request: Request, name: str, status: int = 200, user: dict | None = None, **context):
        context = {"user": user, "csrf": request.state.csrf, "settings": settings,
                   "msg": MESSAGES.get(request.query_params.get("msg", "")),
                   "tz": (user or {}).get("timezone") or "UTC", **context}
        return templates.TemplateResponse(request, name, context, status_code=status)

    def message(request: Request, title: str, text: str, status: int = 200, next_url: str | None = None, user=None):
        return render(request, "message.html", status, user=user, title=title, text=text, next_url=next_url)

    def redirect(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    def with_session_cookie(response: Response, raw: str) -> Response:
        response.set_cookie(SESSION_COOKIE, raw, max_age=settings.session_days * 86400, httponly=True,
                            samesite="lax", secure=settings.cookie_secure, path="/")
        return response

    def target_of(c, user_id: str) -> dict:
        return svc.get_target(c, user_id)  # 404 for unknown or malformed ids

    # ------------------------------------------------------------------ middleware + errors

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        token = request.cookies.get(CSRF_COOKIE)
        request.state.csrf = token or secrets.token_urlsafe(32)
        response = await call_next(request)
        if token is None and not request.url.path.startswith("/api/"):
            response.set_cookie(CSRF_COOKIE, request.state.csrf, httponly=True, samesite="lax",
                                secure=settings.cookie_secure, path="/")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"  # keeps reset tokens out of Referer headers
        if request.url.path not in ("/docs", "/openapi.json"):
            response.headers["X-Frame-Options"] = "DENY"
        if not request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def is_api(request: Request) -> bool:
        return request.url.path.startswith("/api/")

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError):
        if is_api(request):
            return JSONResponse({"detail": exc.message}, status_code=exc.status)
        return message(request, "Something went wrong", exc.message, exc.status)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        if is_api(request):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
        return message(request, f"Error {exc.status_code}", str(exc.detail), exc.status_code)

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        return redirect("/login")

    @app.exception_handler(CSRFError)
    async def _csrf(request: Request, exc: CSRFError):
        return message(request, "Form expired",
                       "The form expired or was sent from another site. Go back, reload the page and try again.", 400)

    # ------------------------------------------------------------------ public pages

    @app.get("/", include_in_schema=False)
    def home(request: Request):
        with tx(request) as conn:
            return redirect("/dashboard" if current(request, conn) else "/login")

    @app.get("/healthz", tags=["health"])
    def healthz(request: Request):
        with tx(request) as conn:
            query_one(conn, "SELECT 1 AS ok")
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_page(request: Request):
        with tx(request) as conn:
            if current(request, conn):
                return redirect("/dashboard")
        return render(request, "login.html", email="")

    @app.post("/login", include_in_schema=False)
    async def login(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            try:
                user, raw = svc.login(ctx(request, conn), form.get("email", ""), form.get("password", ""))
            except svc.CodeNeeded as e:
                return render(request, "login_code.html", ticket=e.ticket)
            except ServiceError as e:  # returned, not raised, so the failure log entry is committed
                return render(request, "login.html", e.status, email=form.get("email", ""), error=e.message)
        return with_session_cookie(redirect("/admin/users" if user["role"] == "admin" else "/dashboard"), raw)

    @app.post("/login/code", include_in_schema=False)
    async def login_code(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            try:
                user, raw = svc.login_code(ctx(request, conn), form.get("ticket", ""), form.get("code", ""))
            except ServiceError as e:
                if e.status == 401:
                    return render(request, "login_code.html", 401, ticket=form.get("ticket", ""), error=e.message)
                return render(request, "login.html", e.status, email="", error=e.message)
        return with_session_cookie(redirect("/admin/users" if user["role"] == "admin" else "/dashboard"), raw)

    @app.post("/logout", include_in_schema=False)
    async def logout(request: Request):
        await read_form(request)
        with tx(request) as conn:
            auth = current(request, conn)
            if auth:
                svc.logout(ctx(request, conn), *auth)
        response = redirect("/login?msg=logged_out")
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/signup", response_class=HTMLResponse, include_in_schema=False)
    def signup_page(request: Request):
        if not settings.allow_signup:
            raise HTTPException(404, "Sign-up is by invitation only. Ask the administrator for an account.")
        return render(request, "signup.html", form={}, timezones=TIMEZONES)

    @app.post("/signup", include_in_schema=False)
    async def signup(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            try:
                _, raw = svc.signup(ctx(request, conn), full_name=form.get("full_name", ""),
                                    email=form.get("email", ""), password=form.get("password", ""),
                                    password2=form.get("password2", ""), timezone_name=form.get("timezone", ""))
            except ServiceError as e:
                return render(request, "signup.html", e.status, form=form, timezones=TIMEZONES, error=e.message)
        return with_session_cookie(redirect("/dashboard?msg=welcome"), raw)

    @app.get("/verify-email", response_class=HTMLResponse, include_in_schema=False)
    def verify_email(request: Request, token: str = ""):
        with tx(request) as conn:
            try:
                svc.verify_email(ctx(request, conn), token)
            except ServiceError as e:
                return message(request, "Link not valid", e.message + " Sign in and ask for a new one.", 400)
        return message(request, "Email confirmed", "Thanks, your email address is confirmed.", next_url="/dashboard")

    @app.post("/verify-email/resend", include_in_schema=False)
    async def resend_verification(request: Request):
        await read_form(request)
        with tx(request) as conn:
            _, user = require_user(request, conn)
            svc.resend_verification(ctx(request, conn), user)
        return redirect("/dashboard?msg=verification_sent")

    @app.get("/forgot-password", response_class=HTMLResponse, include_in_schema=False)
    def forgot_page(request: Request):
        return render(request, "forgot.html")

    @app.post("/forgot-password", include_in_schema=False)
    async def forgot(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            svc.request_password_reset(ctx(request, conn), form.get("email", ""))
        return message(request, "Check your email", "If an account exists for that address, we sent a link to "
                                                    "reset the password. It works for 1 hour.", next_url="/login")

    @app.get("/reset-password", response_class=HTMLResponse, include_in_schema=False)
    def reset_page(request: Request, token: str = ""):
        with tx(request) as conn:
            try:
                user = svc.check_reset_token(ctx(request, conn), token)
            except ServiceError as e:
                return message(request, "Link not valid", e.message, 400, next_url="/forgot-password")
        return render(request, "reset.html", token=token, email=user["email"])

    @app.post("/reset-password", include_in_schema=False)
    async def reset(request: Request):
        form = await read_form(request)
        token = form.get("token", "")
        with tx(request) as conn:
            c = ctx(request, conn)
            try:
                peek = svc.check_reset_token(c, token)
            except ServiceError as e:
                return message(request, "Link not valid", e.message, 400, next_url="/forgot-password")
            try:
                svc.reset_password(c, token, form.get("password", ""), form.get("password2", ""))
            except ServiceError as e:
                return render(request, "reset.html", e.status, token=token, email=peek["email"], error=e.message)
        return redirect("/login?msg=password_set")

    # ------------------------------------------------------------------ installable app (PWA)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():  # served from the root so that it covers every page
        return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript")

    @app.get("/install", response_class=HTMLResponse, include_in_schema=False)
    def install_page(request: Request):
        with tx(request) as conn:
            _, user = require_user(request, conn)
        return render(request, "install.html", user=user)

    # ------------------------------------------------------------------ signed-in user

    @app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
    def dashboard(request: Request):
        with tx(request) as conn:
            _, user = require_user(request, conn)
            sections = list_sections(conn, user["id"])
            needs = attention.overview(conn, user, settings.work_space_name)[0]
        if not sections:
            return render(request, "first_visit.html", user=user, starters=sections_web.starters_for(user), v={}, errors={})
        return render(request, "today.html", user=user, today=today.build(user, sections), needs=needs)

    def account_page(request: Request, conn, session, user, status=200, error=None):
        return render(request, "account.html", status, user=user, sessions=acc.list_sessions(conn, user["id"]),
                      recent=acc.list_activity(conn, user_id=str(user["id"]), limit=10),
                      this_session=session["id"], timezones=TIMEZONES, error=error, clothes=clothes.choices(user))

    @app.get("/account", response_class=HTMLResponse, include_in_schema=False)
    def account(request: Request):
        with tx(request) as conn:
            session, user = require_user(request, conn)
            return account_page(request, conn, session, user)

    @app.post("/account/profile", include_in_schema=False)
    async def account_profile(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            session, user = require_user(request, conn)
            try:
                svc.update_profile(ctx(request, conn), user, full_name=form.get("full_name", ""),
                                   timezone_name=form.get("timezone", ""))
            except ServiceError as e:
                return account_page(request, conn, session, user, e.status, e.message)
        return redirect("/account?msg=profile_saved")

    @app.post("/account/helper", include_in_schema=False)
    async def account_helper(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            session, user = require_user(request, conn)
            try:
                name = helper.clean(form.get("helper_name"))
            except ServiceError as e:
                return account_page(request, conn, session, user, e.status, e.message)
            execute(conn, "UPDATE core.users SET helper_name = %s WHERE id = %s", (name, user["id"]))
            acc.log_activity(conn, "helper_named", user=user, client=client(request))
        return redirect("/account?msg=helper_named")

    @app.post("/account/clothes", include_in_schema=False)
    async def account_clothes(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            session, user = require_user(request, conn)
            try:
                outfit, festivals = clothes.clean(form.get("outfit"), [f for f in clothes.FESTIVALS if form.get(f"festival_{f}")],
                                                  user["festivals"])
            except ServiceError as e:
                return account_page(request, conn, session, user, e.status, e.message)
            execute(conn, "UPDATE core.users SET outfit = %s, festivals = %s::text[] WHERE id = %s", (outfit, festivals, user["id"]))
            acc.log_activity(conn, "clothes_chosen", user=user, client=client(request))
        return redirect("/account?msg=clothes_chosen#clothes")

    @app.post("/account/password", include_in_schema=False)
    async def account_password(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            session, user = require_user(request, conn)
            try:
                svc.change_password(ctx(request, conn), session, user, current=form.get("current_password", ""),
                                    new=form.get("password", ""), new2=form.get("password2", ""))
            except ServiceError as e:
                return account_page(request, conn, session, user, e.status, e.message)
        return redirect("/account?msg=password_changed")

    @app.post("/account/signout-others", include_in_schema=False)
    async def signout_others(request: Request):
        await read_form(request)
        with tx(request) as conn:
            session, user = require_user(request, conn)
            svc.revoke_other_sessions(ctx(request, conn), session, user)
        return redirect("/account?msg=others_signed_out")

    # ------------------------------------------------------------------ admin pages

    @app.get("/admin", include_in_schema=False)
    def admin_home():
        return redirect("/admin/users")

    @app.get("/admin/users", response_class=HTMLResponse, include_in_schema=False)
    def admin_users(request: Request, q: str = "", role: str = "", status: str = ""):
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
            users = acc.list_users(conn, q=q or None, role=role or None, status=status or None)
            stats = acc.user_stats(conn)
        return render(request, "admin_users.html", user=admin, users=users, stats=stats,
                      filters={"q": q, "role": role, "status": status})

    @app.get("/admin/users/new", response_class=HTMLResponse, include_in_schema=False)
    def admin_new_user_page(request: Request):
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
        return render(request, "admin_user_new.html", user=admin, form={})

    @app.post("/admin/users/new", include_in_schema=False)
    async def admin_new_user(request: Request):
        form = await read_form(request)
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
            try:
                new = svc.admin_create_user(ctx(request, conn), admin, full_name=form.get("full_name", ""),
                                            email=form.get("email", ""), role=form.get("role", ""))
            except ServiceError as e:
                return render(request, "admin_user_new.html", e.status, user=admin, form=form, error=e.message)
        return redirect(f"/admin/users/{new['id']}?msg=invited")

    @app.get("/admin/users/{user_id}", response_class=HTMLResponse, include_in_schema=False)
    def admin_user(request: Request, user_id: str):
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
            target = target_of(ctx(request, conn), user_id)
            sessions = acc.list_sessions(conn, target["id"])
            activity = acc.list_activity(conn, user_id=str(target["id"]), limit=50)
            sections = list_sections(conn, target["id"])
        return render(request, "admin_user.html", user=admin, target=target, sessions=sessions, activity=activity,
                      sections=sections)

    @app.post("/admin/users/{user_id}/{action}", include_in_schema=False)
    async def admin_user_action(request: Request, user_id: str, action: str):
        form = await read_form(request)
        with tx(request) as conn:
            session, admin = require_admin(request, conn)
            c = ctx(request, conn)
            target = target_of(c, user_id)
            if action == "status":
                svc.admin_set_status(c, admin, target, form.get("status", ""))
                msg = "status_changed"
            elif action == "role":
                svc.admin_set_role(c, admin, target, form.get("role", ""))
                msg = "role_changed"
            elif action == "send-reset":
                svc.admin_send_reset(c, admin, target)
                msg = "reset_sent"
            elif action == "signout":
                svc.admin_revoke_sessions(c, admin, session, target)
                msg = "signed_out_user"
            elif action == "verify-email":
                if not target["email_verified_at"]:
                    acc.mark_verified(conn, target["id"])
                    acc.log_activity(conn, "email_verified", user=target, actor=admin, client=client(request),
                                     target_type="user", target_id=target["id"], details={"by": "admin"})
                msg = "email_confirmed"
            elif action == "use-cases":
                from ..sections.usecases import USE_CASES
                raw_keys = (await request.form()).getlist("use_cases")
                keys = [k for k in raw_keys if k in USE_CASES]
                acc.set_allowed_use_cases(conn, target["id"], keys)
                acc.log_activity(conn, "user_sections_updated", user=target, actor=admin, client=client(request),
                                 target_type="user", target_id=target["id"], details={"allowed": keys})
                msg = "profile_saved"
            elif action == "delete":
                svc.admin_delete_user(c, admin, target, form.get("confirm_email", ""))
                return redirect("/admin/users?msg=deleted")
            else:
                raise HTTPException(404, "Not found.")
        return redirect(f"/admin/users/{target['id']}?msg={msg}")

    def activity_filters(request: Request) -> dict:
        p = request.query_params
        filters = {"user_id": p.get("user_id") or None, "action": p.get("action") or None,
                   "result": p.get("result") or None, "q": p.get("q") or None}
        if filters["user_id"]:
            try:
                filters["user_id"] = str(uuid.UUID(filters["user_id"]))
            except ValueError:
                filters["user_id"] = None
        for key in ("date_from", "date_to"):
            value = p.get(key) or None
            try:
                filters[key] = datetime.strptime(value, "%Y-%m-%d").date().isoformat() if value else None
            except ValueError:
                filters[key] = None
        return filters

    @app.get("/admin/activity", response_class=HTMLResponse, include_in_schema=False)
    def admin_activity(request: Request, page: int = 1):
        filters = activity_filters(request)
        page = max(page, 1)
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
            rows = acc.list_activity(conn, limit=acc.ACTIVITY_PAGE + 1, offset=(page - 1) * acc.ACTIVITY_PAGE,
                                     **filters)
            actions = acc.activity_actions(conn)
            subject = acc.get_user(conn, filters["user_id"]) if filters["user_id"] else None
        keep = {k: v for k, v in filters.items() if v}
        return render(request, "admin_activity.html", user=admin, rows=rows[:acc.ACTIVITY_PAGE],
                      has_next=len(rows) > acc.ACTIVITY_PAGE, page=page, actions=actions, subject=subject,
                      filters={k: v or "" for k, v in filters.items()}, keep=keep)

    @app.get("/admin/activity.csv", include_in_schema=False)
    def admin_activity_csv(request: Request):
        filters = activity_filters(request)
        with tx(request) as conn:
            _, admin = require_admin(request, conn)
            rows = acc.list_activity(conn, limit=50000, **filters)
            acc.log_activity(conn, "activity_exported", user=admin, client=client(request),
                             details={"rows": len(rows), "filters": {k: v for k, v in filters.items() if v}})
        cols = ["occurred_at", "user_email", "actor_email", "action", "result", "target_type", "target_id",
                "ip", "user_agent", "details"]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(cols)
        for r in rows:
            writer.writerow([_csv_safe(r[c].isoformat() if c == "occurred_at" else r[c]) for c in cols])
        name = f"activity-{datetime.now(timezone.utc):%Y%m%d-%H%M}.csv"
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    from types import SimpleNamespace
    helpers = SimpleNamespace(current=current, LoginRequired=LoginRequired, render=render, read_form=read_form, require_user=require_user,
                              require_admin=require_admin, redirect=redirect)
    sections_web.register(app, templates, helpers)
    talk.register(app, helpers)
    push.register(app, templates, helpers)
    desk_web.register(app, templates, helpers)
    twostep.register(app, helpers)
    voice.register(app, templates, helpers)
    ears.register(app, templates, helpers)
    listen.register(app, templates, helpers)
    skills.register(app, helpers)
    learning.register(app, helpers)
    connections.register(app, helpers)
    talks.register(app, helpers)
    return app


ACTION_LABELS = {
    "app_connected": "Connected an app", "app_disconnected": "Disconnected an app", "outlook_connected": "Connected Outlook", "app_limit": "Changed a spending limit", "food_ordered": "Ordered food", "orders_deleted": "Deleted their food orders",
    "google_connected": "Connected Google", "google_disconnected": "Disconnected Google",
    "helper_named": "Named the assistant", "clothes_chosen": "Chose the assistant's clothes",
    "talks_on": "Started keeping past talks", "talks_off": "Stopped keeping past talks", "talks_deleted": "Deleted past talks",
    "habit_learned": "Taught how they like to talk", "habit_forgotten": "Removed something learned from talking",
    "skill_added": "Taught a skill", "skill_changed": "Changed a skill", "skill_deleted": "Deleted a skill",
    "mail_connected": "Connected an inbox", "mail_disconnected": "Disconnected an inbox",
    "voice_learned": "Taught the assistant their voice", "voice_forgotten": "Deleted their voice",
    "two_step_on": "Turned on two-step sign-in", "two_step_off": "Turned off two-step sign-in",
    "memory_added": "Saved something to remember", "memory_forgotten": "Deleted something remembered",
    "message_approved": "Approved a message", "message_marked_sent": "Marked a message as sent", "space_downloaded": "Downloaded a space",
    "scheduler_kill_switch": "Stopped everything", "scheduler_resumed": "Started everything again",
    "login_succeeded": "Signed in", "login_failed": "Sign-in failed", "login_blocked": "Sign-in blocked",
    "logout": "Signed out", "signed_up": "Created account", "email_verified": "Confirmed email",
    "email_sent": "Email sent", "email_failed": "Email failed", "password_reset_requested": "Requested password reset",
    "password_reset": "Reset password", "password_changed": "Changed password",
    "password_change_failed": "Password change failed", "password_set_by_admin": "Password set by admin",
    "password_reset_sent": "Reset link sent", "profile_updated": "Updated profile",
    "sessions_revoked": "Sessions signed out", "user_created": "User created", "user_disabled": "User disabled",
    "user_enabled": "User enabled", "role_changed": "Role changed", "user_deleted": "User deleted",
    "admin_bootstrapped": "Admin account set up", "activity_exported": "Exported activity log",
    "section_created": "Added routine", "section_updated": "Changed routine", "section_paused": "Switched off routine",
    "section_resumed": "Switched on routine", "section_deleted": "Deleted routine", "section_run_started": "Routine started",
    "section_run_finished": "Routine finished", "section_sent": "Emailed briefing", "team_upload": "Uploaded weekly work file",
    "team_upload_deleted": "Removed weekly work file",
    "section_send_failed": "Briefing email failed", "user_sections_updated": "Changed what they can use",
}


def _action_label(action: str) -> str:
    return ACTION_LABELS.get(action) or (action or "").replace("_", " ").capitalize()


def _initials(name: str) -> str:
    parts = [p for p in (name or "").replace("@", " ").split() if p[:1].isalnum()]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def _device(user_agent: str | None) -> str:
    ua = user_agent or ""
    if not ua:
        return "Unknown device"
    browser = next((name for key, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                           ("Chrome/", "Chrome"), ("Safari/", "Safari")) if key in ua), None)
    system = next((name for key, name in (("Windows", "Windows"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                          ("Android", "Android"), ("Mac OS X", "macOS"), ("Linux", "Linux"))
                   if key in ua), None)
    if browser or system:
        return " on ".join(x for x in (browser, system) if x)
    return ua[:40]


def _csv_safe(value) -> str:
    """Stop spreadsheet formula injection from logged values such as user agents."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def __getattr__(name):  # `uvicorn personal_ai.web.app:app` builds the app on first access
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)

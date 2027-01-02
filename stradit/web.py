"""The StradIT pages. Run: python -m stradit.cli web"""
from __future__ import annotations

import secrets
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from personal_ai.db import connect

from . import day, store
from .settings import Settings, load
from .store import Refused

HERE = Path(__file__).parent
SESSION, CSRF = "stradit_session", "stradit_csrf"   # browsers share cookies between ports, so never the personal app's names
DONE = {"prepared": "It's on the list, waiting for a yes.", "changed": "Saved. It needs a new yes.", "approved": "Approved.", "rejected": "Turned down. It won't go out.",
        "saved": "Saved.", "password": "Your password is set. Sign in with it now.", "stopped": "Everything is stopped. Nothing can be approved or sent.", "started": "Everything is running again.",
        "replied": "Your reply is on the list, waiting for a yes.", "moved": "Moved.", "finished": "Done. It left your inbox.", "back": "It's back in your inbox."}


def create_app(settings: Settings | None = None, sender=store.practice, source=None) -> FastAPI:
    settings, source = settings or load(), source or day.Practice()
    here = ZoneInfo(settings.timezone)
    app = FastAPI(title="StradIT Chief of Staff", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    pages = Jinja2Templates(directory=HERE / "templates")
    pages.env.globals.update(ROLES=store.ROLES, KINDS=store.KINDS, PILES=day.PILES, READY=day.READY)
    pages.env.filters["clock"] = lambda v: v.astimezone(here).strftime("%H:%M")
    pages.env.filters["ago"] = lambda v: f"{(store.now() - v).days} days ago" if (store.now() - v).days > 1 else "yesterday" if (here_day(store.now()) - here_day(v)).days == 1 else v.astimezone(here).strftime("%H:%M") if here_day(v) == here_day(store.now()) else "1 day ago"
    pages.env.filters["when"] = lambda v: datetime.strptime(v, "%Y-%m-%dT%H:%M").strftime("%a %d %b %Y, %H:%M") if v else ""
    pages.env.filters["at"] = lambda v: v.astimezone(here).strftime("%d %b, %H:%M") if v else ""

    def here_day(v):
        return v.astimezone(here).date()

    @contextmanager
    def tx():
        conn = connect(settings)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def me_of(request: Request, conn) -> dict:
        me = store.holder(conn, request.cookies.get(SESSION))
        if not me:
            raise Refused(401, "Sign in first.")
        return me

    def page(request: Request, name: str, status: int = 200, **has):
        return pages.TemplateResponse(request, name, {"csrf": request.state.csrf, "me": None, "done": DONE.get(request.query_params.get("done", "")), **has}, status_code=status)

    def to(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    async def form_of(request: Request) -> dict:
        form = await request.form()
        if not secrets.compare_digest(str(form.get("csrf", "")).encode(), request.cookies.get(CSRF, "-").encode()):
            raise Refused(400, "This page is out of date. Go back, reload it and try again.")
        return {**{k: v for k, v in form.items() if isinstance(v, str)}, "kinds": [str(k) for k in form.getlist("kinds")]}

    @app.middleware("http")
    async def every_answer(request: Request, call_next):
        token = request.cookies.get(CSRF)
        request.state.csrf = token or secrets.token_urlsafe(32)
        response = await call_next(request)
        if not token:
            response.set_cookie(CSRF, request.state.csrf, httponly=True, samesite="lax", secure=settings.cookie_secure)
        response.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                                 "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"})
        if not request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Refused)
    async def refused(request: Request, e: Refused):
        return to("/login") if e.status == 401 else page(request, "message.html", e.status, text=e.message)

    def post(path: str):
        """A form: checked, then run with the signed-in person in one transaction, which returns where to go."""
        def wrap(work):
            async def handler(request: Request):
                form = await form_of(request)

                def run():
                    with tx() as conn:
                        return work(conn, me_of(request, conn), form, **request.path_params)
                went = await run_in_threadpool(run)
                return went if not isinstance(went, str) else to(went)
            app.post(path)(handler)
            return work
        return wrap

    # ---------------------------------------------------------------- signing in
    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return page(request, "login.html")

    @app.post("/login")
    async def login(request: Request):
        form = await form_of(request)

        def run():
            with tx() as conn:
                raw, problem = store.sign_in(conn, form.get("email", ""), form.get("password", ""), settings.session_hours)
                return raw, problem, (store.holder(conn, raw) or {}).get("role")
        raw, problem, role = await run_in_threadpool(run)
        if problem:
            return page(request, "login.html", 401, problem=problem, email=form.get("email", ""))
        answer = to("/brief" if role == "ceo" else "/")
        answer.set_cookie(SESSION, raw, max_age=settings.session_hours * 3600, httponly=True, samesite="lax", secure=settings.cookie_secure)
        return answer

    @app.post("/logout")
    async def logout(request: Request):
        await form_of(request)
        with tx() as conn:
            store.sign_out(conn, request.cookies.get(SESSION))
        answer = to("/login")
        answer.delete_cookie(SESSION)
        return answer

    @app.get("/password", response_class=HTMLResponse)
    def password_page(request: Request, code: str = ""):
        with tx() as conn:
            p = store.holder(conn, code, "password")
        if not p:
            raise Refused(400, "This link no longer works. Ask the CEO for a new one.")
        return page(request, "password.html", code=code, who=p)

    @app.post("/password")
    async def password(request: Request):
        form = await form_of(request)

        def run():
            with tx() as conn:
                store.set_password(conn, form.get("code", ""), form.get("password", ""), form.get("again", ""))
        await run_in_threadpool(run)
        return to("/login?done=password")

    # ---------------------------------------------------------------- the approval screen
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        with tx() as conn:
            me, rules = me_of(request, conn), store.rules(conn)
            rows = store.actions(conn, me)
        mine = [a for a in rows if a["status"] in ("waiting", "failed", "sending", "approved") and store.may_approve(me, a, rules["chief_kinds"])]
        other = [a for a in rows if a["status"] in ("waiting", "failed", "sending", "approved") and a not in mine]
        return page(request, "home.html", me=me, rules=rules, mine=mine, other=other, past=[a for a in rows if a["status"] in ("done", "rejected")][:30])

    @app.get("/new", response_class=HTMLResponse)
    def new_page(request: Request, kind: str = "email"):
        with tx() as conn:
            me, rules = me_of(request, conn), store.rules(conn)
        return page(request, "edit.html", me=me, rules=rules, a={"kind": kind if kind in store.KINDS else "email"})

    @post("/new")
    def new(conn, me, form):
        store.prepare(conn, me, kind=form.get("kind", ""), to_whom=form.get("to_whom", ""), title=form.get("title", ""), body=form.get("body", ""),
                      happens_at=form.get("happens_at", ""), private=form.get("private") == "on")
        return "/?done=prepared"

    @app.get("/action/{action_id}", response_class=HTMLResponse)
    def one(request: Request, action_id: str):
        with tx() as conn:
            me, rules = me_of(request, conn), store.rules(conn)
            a = store.action(conn, me, action_id)
        return page(request, "action.html", me=me, rules=rules, a=a, may=store.may_approve(me, a, rules["chief_kinds"]))

    @app.get("/action/{action_id}/edit", response_class=HTMLResponse)
    def edit_page(request: Request, action_id: str):
        with tx() as conn:
            me = me_of(request, conn)
            return page(request, "edit.html", me=me, rules=store.rules(conn), a=store.action(conn, me, action_id))

    @post("/action/{action_id}/edit")
    def edit(conn, me, form, action_id):
        store.edit(conn, me, action_id, to_whom=form.get("to_whom", ""), title=form.get("title", ""), body=form.get("body", ""), happens_at=form.get("happens_at", ""))
        return f"/action/{action_id}?done=changed"

    @app.post("/action/{action_id}/approve")
    async def approve(request: Request, action_id: str):
        form = await form_of(request)

        def run():
            with tx() as conn:
                me = me_of(request, conn)
                store.approve(conn, me, action_id, form.get("seen", ""))
            store.carry_out(tx, me, action_id, sender)
        await run_in_threadpool(run)
        return to(f"/action/{action_id}?done=approved")

    @post("/action/{action_id}/reject")
    def reject(conn, me, form, action_id):
        store.reject(conn, me, action_id, form.get("note", ""))
        return "/?done=rejected"

    @post("/stop")
    def stop(conn, me, form):
        store.set_stopped(conn, me, True)
        return "/?done=stopped"

    @post("/start")
    def start(conn, me, form):
        store.set_stopped(conn, me, False)
        return "/?done=started"

    # ---------------------------------------------------------------- the day: brief and inbox
    @app.get("/brief", response_class=HTMLResponse)
    def brief(request: Request):
        with tx() as conn:
            me = me_of(request, conn)
            source.fresh(conn, day.owner(conn, me), store.now(), settings.timezone)
            return page(request, "brief.html", me=me, rules=store.rules(conn), b=day.brief(conn, me, store.now(), settings.timezone))

    @app.get("/inbox", response_class=HTMLResponse)
    def inbox(request: Request):
        with tx() as conn:
            me = me_of(request, conn)
            whose = day.owner(conn, me)
            source.fresh(conn, whose, store.now(), settings.timezone)
            return page(request, "inbox.html", me=me, rules=store.rules(conn), whose=whose, piles=day.inbox(conn, me, whose, store.now()))

    @app.get("/mail/{mail_id}", response_class=HTMLResponse)
    def one_mail(request: Request, mail_id: str, reply: str = ""):
        with tx() as conn:
            me = me_of(request, conn)
            m, whose = day.mail(conn, me, mail_id), day.owner(conn, me)
            day.read(conn, me, m)
            home = whose["email"].split("@")[1]
            return page(request, "mail.html", me=me, rules=store.rules(conn), m=m, mine=str(m["owner"]) == str(me["id"]), now_in=m["pile"] or day.sort(m, home)[0], why=day.sort(m, home)[1],
                        draft=day.start_reply(me, m, whose, reply) if reply in day.READY else None)

    @post("/mail/{mail_id}/reply")
    def send_reply(conn, me, form, mail_id):
        return f"/action/{day.reply(conn, me, mail_id, title=form.get('title', ''), body=form.get('body', ''), private=form.get('private') == 'on')}?done=replied"

    @post("/mail/{mail_id}/move")
    def move(conn, me, form, mail_id):
        day.move(conn, me, mail_id, form.get("pile", ""))
        return "/inbox?done=moved"

    @post("/mail/{mail_id}/done")
    def finish(conn, me, form, mail_id):
        day.finish(conn, me, mail_id, form.get("back") != "1")
        return f"/mail/{mail_id}?done=back" if form.get("back") == "1" else "/inbox?done=finished"

    @post("/mail/{mail_id}/private")
    def private(conn, me, form, mail_id):
        day.set_private(conn, me, mail_id, form.get("private") == "1")
        return f"/mail/{mail_id}?done=saved"

    # ---------------------------------------------------------------- people, rules, activity
    def people_page(request, conn, me, **has):
        store.only_ceo(me)
        return page(request, "people.html", me=me, rules=store.rules(conn), people=store.people(conn), **has)

    @app.get("/people", response_class=HTMLResponse)
    def people(request: Request):
        with tx() as conn:
            return people_page(request, conn, me_of(request, conn))

    async def with_link(request: Request, make):
        """Shows the one-time link once: it isn't stored anywhere it could be read again."""
        form = await form_of(request)

        def run():
            with tx() as conn:
                me = me_of(request, conn)
                code = make(conn, me, form)
                return people_page(request, conn, me, link=f"{settings.base_url}/password?code={code}")
        return await run_in_threadpool(run)

    @app.post("/people")
    async def add(request: Request):
        return await with_link(request, lambda conn, me, f: store.add_person(conn, me, name=f.get("name", ""), email=f.get("email", ""), role=f.get("role", ""), team=f.get("team", "")))

    @app.post("/people/{person_id}/link")
    async def link(request: Request, person_id: str):
        return await with_link(request, lambda conn, me, f: store.new_link(conn, me, person_id))

    @post("/people/{person_id}")
    def change(conn, me, form, person_id):
        store.change_person(conn, me, person_id, role=form.get("role", ""), active=form.get("active") == "on")
        return "/people?done=saved"

    @post("/rules")
    def rules(conn, me, form):
        store.set_rules(conn, me, chief_kinds=form["kinds"], chief_inbox=form.get("inbox") == "on")
        return "/people?done=saved"

    @app.get("/activity", response_class=HTMLResponse)
    def activity(request: Request):
        with tx() as conn:
            me = me_of(request, conn)
            return page(request, "activity.html", me=me, rules=store.rules(conn), rows=store.activity(conn, me))

    return app

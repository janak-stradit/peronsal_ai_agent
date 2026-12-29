"""The desk pages, part two: People, Meetings, Think and Book."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from ..web import accounts as acc
from ..web.runtime import client, tx
from ..web.services import ServiceError
from ..web.today import zone
from . import agenda, ai, attention, book, google, mail, meetings, people, store, thinking

MAX_FILE = 5_000_000


def register(app: FastAPI, h: SimpleNamespace) -> None:
    settings = app.state.settings

    def page(request: Request, name: str, build, code: int = 200, coming: bool = False, **more):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                data = {**build(d), **({"rows": agenda.coming(d, zone(user))} if coming else {}), "spaces": list(d.spaces.values()), "space_names": {k: s["name"] for k, s in d.spaces.items()}}
        today = datetime.now(timezone.utc).astimezone(zone(user)).date()
        return h.render(request, name, code, user=user, this_day=today, day_name=lambda x: attention.day_name(x, today),
                        ai_works=store.router_ok(settings), **data, **more)

    def change(request: Request, work, back, action: str, msg: str = "desk_saved"):
        """Do one thing, note it in the activity log without its content, go back. back may use what work returned."""
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                out = work(d)
            acc.log_activity(conn, action, user=user, client=client(request))
        url = back(out) if callable(back) else back
        path, _, part = url.partition("#")
        return h.redirect(f"{path}?msg={msg}" + (f"#{part}" if part else ""))

    async def with_ai(request: Request, space_id, gather, system, keep, **how):
        """gather(desk) reads the material inside one space; the model answers; keep(desk, answer) stores it."""
        def go():
            def db():
                return tx(request)
            with db() as conn:
                _, user = h.require_user(request, conn)
                with store.scope(conn, user["id"], space_id) as d:  # only this space is open
                    space = d.space(space_id)
                    ai.allowed(settings, space)
                    text = gather(d)
            answer = ai.ask(app.state.deps, db, space, system(user) if callable(system) else system, text, **how)
            with db() as conn:
                with store.scope(conn, user["id"], space_id) as d:
                    return keep(d, answer)
        return await run_in_threadpool(go)

    async def file_text(form: dict, name: str) -> tuple[str, bytes]:
        upload = form.get(name)
        if not getattr(upload, "filename", ""):
            return "", b""
        raw = await upload.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise ServiceError(413, "That file is too big. Keep it under 5 MB.")
        return upload.filename, raw

    # ---- calendar

    def calendar_page(request: Request, code=200, **more):
        return page(request, "desk_calendar.html", lambda d: {"calendars": agenda.calendars(d), "google": google.accounts(d)}, code, coming=True, google_ready=google.ready(settings), **more)

    async def read_now(request: Request, calendar_id) -> None:
        def go():
            with tx(request) as conn:
                _, user = h.require_user(request, conn)
            agenda.refresh(lambda: tx(request), user, app.state.deps, calendar_id)
        await run_in_threadpool(go)

    @app.get("/desk/calendar", response_class=HTMLResponse, include_in_schema=False)
    def calendar(request: Request):
        return calendar_page(request)

    @app.post("/desk/calendar", include_in_schema=False)
    async def calendar_add(request: Request):
        f, made = await h.read_form(request), {}
        try:
            done = change(request, lambda d: made.update(agenda.add(d, f.get("space"), f.get("name", ""), f.get("link", ""))),
                          "/desk/calendar", "calendar_added", "calendar_read")
        except ServiceError as e:
            f.pop("link", None)
            return calendar_page(request, e.status, v=f, error=e.message)
        await read_now(request, made["id"])
        return done

    @app.post("/desk/calendar/{calendar_id}/{what}", include_in_schema=False)
    async def calendar_action(request: Request, calendar_id: str, what: str):
        await h.read_form(request)
        if what == "delete":
            return change(request, lambda d: agenda.delete(d, calendar_id), "/desk/calendar", "calendar_deleted", "section_deleted")
        if what == "read":
            store._id(calendar_id)
            await read_now(request, calendar_id)
            return h.redirect("/desk/calendar")
        raise ServiceError(404, "I don't know how to do that.")

    # ---- mail

    def mail_page(request: Request, code=200, **more):
        return page(request, "desk_mail.html", lambda d: {"mailboxes": mail.mailboxes(d), "mail": mail.newest(d), "google": google.accounts(d)}, code,
                    mail_ready=mail.ready(settings), google_ready=google.ready(settings), **more)

    async def with_mail(request: Request, work, action: str = "") -> None:
        """work(db, user) talks to Gmail, so it runs outside any transaction."""
        def go():
            with tx(request) as conn:
                _, user = h.require_user(request, conn)
            work(lambda: tx(request), user)
            if action:
                with tx(request) as conn:
                    acc.log_activity(conn, action, user=user, client=client(request))
        await run_in_threadpool(go)

    @app.get("/desk/mail", response_class=HTMLResponse, include_in_schema=False)
    def mail_list(request: Request):
        return mail_page(request)

    @app.post("/desk/mail", include_in_schema=False)
    async def mail_connect(request: Request):
        f = await h.read_form(request)
        password = f.pop("password", "")
        try:
            await with_mail(request, lambda db, user: mail.connect(db, user, app.state.deps, f.get("space"), f.get("email", ""), password), "mail_connected")
        except ServiceError as e:
            return mail_page(request, e.status, v=f, error=e.message)
        return h.redirect("/desk/mail?msg=mail_connected")

    @app.post("/desk/mail/{box_id}/{what}", include_in_schema=False)
    async def mail_action(request: Request, box_id: str, what: str):
        await h.read_form(request)
        if what == "delete":
            return change(request, lambda d: mail.delete(d, box_id), "/desk/mail", "mail_disconnected", "mail_disconnected")
        if what == "read":
            store._id(box_id)
            await with_mail(request, lambda db, user: mail.refresh(db, user, app.state.deps, box_id))
            return h.redirect("/desk/mail")
        raise ServiceError(404, "I don't know how to do that.")

    # ---- Google, for both

    @app.post("/desk/google", include_in_schema=False)
    async def google_start(request: Request):
        f = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                space = str(d.space(f.get("space"))["id"])
        try:
            url, keep = google.start(settings, user, space)
        except ServiceError as e:
            return mail_page(request, e.status, error=e.message)
        out = h.redirect(url)
        out.set_cookie(google.COOKIE, keep, max_age=google.MINUTES * 60, httponly=True, samesite="lax", secure=settings.cookie_secure, path=google.BACK_PATH)
        return out

    @app.get(google.BACK_PATH, include_in_schema=False)
    async def google_back(request: Request, state: str = "", code: str = "", error: str = ""):
        def work(db, user):
            if error:
                raise ServiceError(400, "You didn't allow it at Google, so nothing is connected." if error == "access_denied" else "Google stopped the connection. Try again.")
            got = google.finish(settings, user, request.cookies.get(google.COOKIE, ""), state, code)
            with db() as conn:
                with store.scope(conn, user["id"], work_name=settings.work_space_name) as d:
                    google.save(d, settings, got)
            mail.refresh(db, user, app.state.deps)
            agenda.refresh(db, user, app.state.deps)
        try:
            await with_mail(request, work, "google_connected")
            out = h.redirect("/desk/mail?msg=google_connected")
        except ServiceError as e:
            if e.status == 401:
                raise
            out = mail_page(request, e.status, error=e.message)
        out.delete_cookie(google.COOKIE, path=google.BACK_PATH)
        return out

    @app.post("/desk/google/{google_id}/delete", include_in_schema=False)
    async def google_delete(request: Request, google_id: str):
        await h.read_form(request)
        token = []
        out = change(request, lambda d: token.append(google.disconnect(d, settings, google_id)), "/desk/mail", "google_disconnected", "google_disconnected")
        await run_in_threadpool(google.withdraw, token[0])
        return out

    # ---- people

    def people_page(request: Request, code=200, q="", **more):
        return page(request, "desk_people.html", lambda d: {"rows": people.everyone(d, q)}, code, q=q, **more)

    @app.get("/desk/people", response_class=HTMLResponse, include_in_schema=False)
    def people_list(request: Request, q: str = ""):
        return people_page(request, q=q)

    @app.post("/desk/people", include_in_schema=False)
    async def person_add(request: Request):
        f = await h.read_form(request)
        try:
            return change(request, lambda d: people.add(d, f.get("space"), f), lambda c: f"/desk/people/{c['id']}", "person_added")
        except ServiceError as e:
            return people_page(request, e.status, v=f, error=e.message)

    @app.post("/desk/people/file", include_in_schema=False)
    async def people_file(request: Request):
        f = await h.read_form(request)
        name, raw = await file_text(f, "file")
        try:
            if not raw:
                raise ServiceError(400, "Choose a contacts file first.")
            found = people.read_file(name, raw)
            return change(request, lambda d: people.add_all(d, f.get("space"), found), "/desk/people", "people_imported")
        except ServiceError as e:
            return people_page(request, e.status, error=e.message)

    @app.get("/desk/people/{contact_id}", response_class=HTMLResponse, include_in_schema=False)
    def person(request: Request, contact_id: str):
        return page(request, "desk_person.html", lambda d: {"p": people.get(d, contact_id), "touches": people.touches(d, contact_id)})

    @app.post("/desk/people/{contact_id}/{what}", include_in_schema=False)
    async def person_action(request: Request, contact_id: str, what: str):
        f = await h.read_form(request)
        here = f"/desk/people/{contact_id}"
        if what == "save":
            return change(request, lambda d: people.change(d, contact_id, f), here, "person_changed")
        if what == "touch":
            return change(request, lambda d: people.touch(d, contact_id, f.get("on_day") or "", f.get("note", "")), here, "person_contacted")
        if what == "delete":
            return change(request, lambda d: people.delete(d, contact_id), "/desk/people", "person_deleted", "section_deleted")
        raise ServiceError(404, "I don't know how to do that.")

    # ---- meetings

    def meetings_page(request: Request, code=200, **more):
        return page(request, "desk_meetings.html", lambda d: {"rows": meetings.everything(d), "objections": meetings.objections(d)}, code, **more)

    @app.get("/desk/meetings", response_class=HTMLResponse, include_in_schema=False)
    def meeting_list(request: Request):
        return meetings_page(request)

    @app.post("/desk/meetings", include_in_schema=False)
    async def meeting_add(request: Request):
        f = await h.read_form(request)
        _, raw = await file_text(f, "file")
        try:
            text = raw.decode("utf-8-sig", errors="replace") if raw else f.get("text", "")
            return change(request, lambda d: meetings.add(d, f.get("space"), title=f.get("title", ""), held_on=f.get("held_on", ""),
                                                          my_name=f.get("my_name", ""), text=text, consent=f.get("consent") == "on"),
                          lambda m: f"/desk/meetings/{m['id']}", "meeting_added")
        except ServiceError as e:
            f.pop("file", None)
            return meetings_page(request, e.status, v=f, error=e.message)

    def meeting_page(request: Request, meeting_id: str, code=200, **more):
        def build(d):
            m = meetings.get(d, meeting_id)
            return {"m": m, "space_ai": d.spaces[str(m["space_id"])]["ai_allowed"],
                    "objections": [o for o in meetings.objections(d) if o["meeting_id"] == m["id"]]}
        return page(request, "desk_meeting.html", build, code, **more)

    @app.get("/desk/meetings/{meeting_id}", response_class=HTMLResponse, include_in_schema=False)
    def meeting(request: Request, meeting_id: str):
        return meeting_page(request, meeting_id)

    @app.post("/desk/meetings/{meeting_id}/{what}", include_in_schema=False)
    async def meeting_action(request: Request, meeting_id: str, what: str):
        f = await h.read_form(request)
        here = f"/desk/meetings/{meeting_id}"
        if what == "delete":
            return change(request, lambda d: meetings.delete(d, meeting_id), "/desk/meetings", "meeting_deleted", "section_deleted")
        if what in ("keep", "drop"):
            n = int(f["n"]) if f.get("n", "").isdigit() else -1
            return change(request, lambda d: meetings.settle(d, meeting_id, f.get("list", ""), n, what == "keep"), here + "#found", "meeting_reviewed")
        if what == "read":
            def find_space():
                with tx(request) as conn:
                    _, user = h.require_user(request, conn)
                    with store.scope(conn, user["id"]) as d:
                        return meetings.get(d, meeting_id)
            m = await run_in_threadpool(find_space)
            try:
                if not m["transcript"]:
                    raise ServiceError(410, "The transcript was deleted, as planned.")
                turns = meetings.parse(m["transcript"])
                await with_ai(request, m["space_id"], lambda d: f"<transcript>\n{m['transcript']}\n</transcript>",
                              meetings.SYSTEM.format(me=m["my_name"], day=m["held_on"]),
                              lambda d, found: meetings.save_found(d, meeting_id, meetings.checked(found, turns, m["my_name"])),
                              schema=meetings.SCHEMA, max_tokens=12000)
            except ServiceError as e:
                return meeting_page(request, meeting_id, e.status, error=e.message)
            return h.redirect(here + "?msg=meeting_read#found")
        raise ServiceError(404, "I don't know how to do that.")

    @app.post("/desk/objections/{objection_id}", include_in_schema=False)
    async def objection(request: Request, objection_id: str):
        f = await h.read_form(request)
        return change(request, lambda d: meetings.mark_objection(d, objection_id, f.get("response", ""), f.get("worked", "")),
                      "/desk/meetings#objections", "objection_saved")

    # ---- think

    def think_page(request: Request, code=200, **more):
        return page(request, "desk_think.html", lambda d: {"rows": thinking.everything(d)}, code, tools=thinking.TOOLS, **more)

    @app.get("/desk/think", response_class=HTMLResponse, include_in_schema=False)
    def think(request: Request):
        return think_page(request)

    @app.post("/desk/think", include_in_schema=False)
    async def think_ask(request: Request):
        f = await h.read_form(request)
        tool, question = f.get("tool", ""), f.get("question", "")[:6000]
        try:
            if tool not in thinking.TOOLS or not question:
                raise ServiceError(400, "Pick one, and tell me about it.")
            await with_ai(request, f.get("space"), lambda d: thinking.material(d, tool, question), f"{thinking.TOOLS[tool][2]}\n\n{thinking.COMMON}",
                          lambda d, answer: thinking.save(d, f.get("space"), tool, question, answer), effort="medium")
        except ServiceError as e:
            return think_page(request, e.status, v=f, error=e.message)
        return h.redirect("/desk/think#latest")

    @app.post("/desk/think/{thought_id}/{what}", include_in_schema=False)
    async def think_action(request: Request, thought_id: str, what: str):
        await h.read_form(request)
        if what == "delete":
            return change(request, lambda d: thinking.delete(d, thought_id), "/desk/think", "thought_deleted", "section_deleted")
        if what in ("useful", "not-useful"):
            return change(request, lambda d: thinking.rate(d, thought_id, what == "useful"), "/desk/think", "thought_rated")
        raise ServiceError(404, "I don't know how to do that.")

    # ---- the book

    def book_page(request: Request, code=200, **more):
        return page(request, "desk_book.html", lambda d: {"rows": book.chapters(d), "books": [s for s in d.spaces.values() if s["kind"] == "book"]}, code, **more)

    @app.get("/desk/book", response_class=HTMLResponse, include_in_schema=False)
    def book_list(request: Request):
        return book_page(request)

    @app.post("/desk/book", include_in_schema=False)
    async def chapter_add(request: Request):
        f = await h.read_form(request)

        def work(d):
            space = f.get("space") or store.add_space(d, "book", f.get("book") or "My book")["id"]
            return book.add(d, space, f.get("title", ""), f.get("body", ""))
        return change(request, work, lambda c: f"/desk/book/{c['id']}", "chapter_added")

    @app.get("/desk/book/file/{space_id}", include_in_schema=False)
    def book_file(request: Request, space_id: str):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            with store.scope(conn, user["id"], space_id) as d:
                name, text = book.is_book(d, space_id)["name"], book.export(d, space_id)
            acc.log_activity(conn, "book_downloaded", user=user, client=client(request))
        name = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") or "book"
        return Response(text, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})

    def chapter_page(request: Request, chapter_id: str, code=200, **more):
        def build(d):
            c = book.get(d, chapter_id)
            return {"c": c, "versions": book.versions(d, chapter_id), "space_ai": d.spaces[str(c["space_id"])]["ai_allowed"]}
        return page(request, "desk_chapter.html", build, code, **more)

    @app.get("/desk/book/{chapter_id}", response_class=HTMLResponse, include_in_schema=False)
    def chapter(request: Request, chapter_id: str):
        return chapter_page(request, chapter_id)

    @app.post("/desk/book/{chapter_id}/{what}", include_in_schema=False)
    async def chapter_action(request: Request, chapter_id: str, what: str):
        f = await h.read_form(request)
        here, n = f"/desk/book/{chapter_id}", int(f["n"]) if f.get("n", "").isdigit() else 0
        try:
            if what == "save":
                return change(request, lambda d: book.save(d, chapter_id, f.get("body", ""), based_on=n, title=f.get("title")), here, "chapter_saved")
            if what == "restore":
                old = int(f["old"]) if f.get("old", "").isdigit() else 0
                return change(request, lambda d: book.restore(d, chapter_id, old, n), here, "chapter_saved")
            if what == "approve":
                return change(request, lambda d: book.approve(d, chapter_id, n), here, "chapter_approved")
            if what == "delete":
                return change(request, lambda d: book.delete(d, chapter_id), "/desk/book", "chapter_deleted", "section_deleted")
            if what == "help":
                if not f.get("request"):
                    raise ServiceError(400, "Tell me what to do with the chapter.")

                def where():
                    with tx(request) as conn:
                        _, user = h.require_user(request, conn)
                        with store.scope(conn, user["id"]) as d:
                            c = book.get(d, chapter_id)
                            if len(c["body"]) > 60000:
                                raise ServiceError(400, "This chapter is too long for me to rewrite in one go. Split it in two first.")
                            return c["space_id"]
                space = await run_in_threadpool(where)
                await with_ai(request, space, lambda d: book.material(d, chapter_id, f["request"][:2000])[1], book.SYSTEM,
                              lambda d, text: book.save(d, chapter_id, text, based_on=n, by="ai"), max_tokens=24000)
                return h.redirect(here + "?msg=chapter_drafted")
        except ServiceError as e:
            return chapter_page(request, chapter_id, e.status, error=e.message, mine=f.get("body") if what == "save" else None)
        raise ServiceError(404, "I don't know how to do that.")

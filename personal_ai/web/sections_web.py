"""HTML pages for sections (signed-in users) and the admin runs page."""
from __future__ import annotations

import logging
import threading
from datetime import date
from types import SimpleNamespace
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from markupsafe import Markup

from ..delivery import markdown_fragment
from ..sections import ops
from ..sections import service as sec
from ..sections import team_report as team
from ..sections.runner import run_section
from ..sections.usecases import COUNTRIES, DAY_NAMES, LANGUAGES, USE_CASES, SettingsError
from . import accounts as acc
from . import today, weather_ui
from .runtime import client, tx
from .services import ServiceError

log = logging.getLogger("personal_ai.web")
SETTINGS_FIELDS = ("topics", "language", "country", "max_items", "location_query", "units",
                   "team_name", "members", "week", "focus", "group_by", "products", "source",
                   "radius", "days_ahead", "categories", "keyword",
                   "company_name", "domain", "target_persona", "advisory_focus",
                   "source_type", "source_text", "audience", "tone", "target_seconds")
UC_ICONS = {"news": "news", "weather": "cloud", "team_report": "users", "team_digest": "users",
            "events": "calendar", "prospect_brief": "search", "thirty_sec_pitch": "sparkle"}


def available_use_cases(user: dict) -> list:
    """Use cases this user may add."""
    admin = user["role"] == "admin"
    return [uc for uc in USE_CASES.values()
            if not (getattr(uc, "admin_only", False) and not admin) and not (getattr(uc, "users_only", False) and admin)
            and acc.user_allows_use_case(user, uc.key)]


def starters_for(user: dict) -> list[dict]:
    allowed = {uc.key for uc in available_use_cases(user)}
    return [s for s in today.STARTERS if s["key"] in allowed]


def schedule_text(section: dict, friendly: bool = False) -> str:
    days = sorted(section.get("schedule_days") or [])
    at = section["schedule_time"].strftime("%H:%M") if section.get("schedule_time") else ""
    if friendly and at:
        at = today.clock(section["schedule_time"])
    if days == list(range(7)):
        when = "Every day"
    elif days == [0, 1, 2, 3, 4]:
        when = "Weekdays"
    elif days == [5, 6]:
        when = "Weekends"
    else:
        when = ", ".join(DAY_NAMES[d] for d in days)
    return f"{when} at {at}"


def launch_run(app: FastAPI, run_id) -> None:
    """Run in the background (or inline in tests), with its own database connection."""
    def work():
        conn = app.state.connect()
        try:
            run_section(conn, app.state.deps, run_id)
        except Exception:
            log.exception("run %s crashed", run_id)
        finally:
            conn.close()

    if app.state.run_inline:
        work()
    else:
        threading.Thread(target=work, name=f"run-{run_id}", daemon=True).start()


def section_form(use_case: str, form: dict, days: list[str]) -> dict:
    settings = {k: form.get(k) for k in SETTINGS_FIELDS if k in form}
    if form.get("places_exact") and isinstance(settings.get("location_query"), str):
        # One place per line, as picked: the commas in "Pune, Pune City, Maharashtra, India" don't separate places.
        settings["location_query"] = [p.strip() for p in settings["location_query"].splitlines() if p.strip()]
    return {"use_case": use_case, "title": form.get("title", ""),
            "settings": settings,
            "schedule_time": form.get("schedule_time", ""), "schedule_days": days,
            "channel": form.get("channel", "app"), "active": form.get("active") == "on"}


def form_values(section: dict | None, use_case: str, posted: dict | None = None, days=None) -> dict:
    """Values to show in the form: what was posted, else the section, else defaults."""
    if posted is not None:
        v = dict(posted)
        v["days"] = [int(d) for d in (days or []) if str(d).isdigit()]
        v["active"] = posted.get("active") == "on"
        return v
    if section:
        s = section["settings"]
        return {"title": section["title"], "topics": ", ".join(s.get("topics", [])), "language": s.get("language", "en"),
                "country": s.get("country", ""), "max_items": max(6, min(int(s.get("max_items", 7)), 10)),
                "location_query": "\n".join(c["query"] for c in USE_CASES["weather"].cities(s)) if section["use_case"] == "weather"
                else ("\n".join(p["query"] for p in USE_CASES["events"].places(s)) if section["use_case"] == "events"
                      else s.get("location_query", "")), "units": s.get("units", "metric"),
                "team_name": s.get("team_name", ""), "members": ", ".join(s.get("members", [])),
                "week": s.get("week", "current"), "focus": s.get("focus", ""),
                "group_by": s.get("group_by", "product"), "products": ", ".join(s.get("products", [])),
                "source": s.get("source", ""), "radius": s.get("radius", 10), "days_ahead": s.get("days", 7),
                "categories": s.get("categories", []), "keyword": s.get("keyword", ""),
                "company_name": s.get("company_name", ""), "domain": s.get("domain", ""),
                "target_persona": s.get("target_persona", ""),
                "advisory_focus": s.get("advisory_focus", ""),
                "source_type": s.get("source_type", "idea"), "source_text": s.get("source_text", ""),
                "audience": s.get("audience", "Client CEO / Executive"), "tone": s.get("tone", "Executive & Crisp"),
                "target_seconds": s.get("target_seconds", 30),
                "schedule_time": section["schedule_time"].strftime("%H:%M"), "days": list(section["schedule_days"]),
                "channel": section["channel"], "active": section["active"]}
    d = USE_CASES[use_case].defaults()
    if use_case == "events":  # Friday morning: the weekend and the week ahead
        return {"title": "", "location_query": "", "radius": 10, "days_ahead": 7, "categories": [], "keyword": "",
                "max_items": 10, "schedule_time": "09:00", "days": [4], "channel": "app", "active": True}
    if use_case == "team_digest":  # weekly: Monday morning, by email
        return {"title": "", "source": "", "schedule_time": "10:00", "days": [0], "channel": "email", "active": True}
    if use_case == "team_report":  # weekly: Friday evening, by email
        return {"title": "", "team_name": d["team_name"], "members": "", "week": "current", "focus": "",
                "group_by": "product", "products": "",
                "schedule_time": "18:00", "days": [4], "channel": "email", "active": True}
    if use_case == "prospect_brief":
        return {"title": "", "company_name": "", "domain": "", "target_persona": "", "advisory_focus": "",
                "schedule_time": "08:00", "days": [0], "channel": "app", "active": True}
    if use_case == "thirty_sec_pitch":
        return {"title": "", "source_type": "idea", "source_text": "", "audience": "Client CEO / Executive",
                "tone": "Executive & Crisp", "target_seconds": 30,
                "schedule_time": "08:30", "days": [0], "channel": "app", "active": True}
    return {"title": "", "topics": "", "language": d.get("language", "en"), "country": d.get("country", ""),
            "max_items": d.get("max_items", 7), "location_query": "", "units": d.get("units", "metric"),
            "schedule_time": "07:00", "days": list(range(7)), "channel": "app", "active": True}


def register(app: FastAPI, templates, h: SimpleNamespace) -> None:
    """h: render, read_form, require_user, require_admin, redirect, ctx_client."""
    templates.env.filters["md"] = lambda text: Markup(markdown_fragment(text or ""))
    templates.env.filters["schedule"] = schedule_text
    weather_ui.register(templates.env)
    def team_sources():
        conn = app.state.connect()
        try:
            return [{"id": str(s["id"]), "title": s["title"], "owner": s["owner_name"]} for s in team.team_sections(conn)]
        finally:
            conn.close()

    from ..sections.usecases import EVENT_CATEGORIES, event_price, event_when
    import re as _re

    def parse_prospect_md(md: str) -> dict:
        text = md or ""
        words = len(text.split())
        if "## Strategy Priorities" not in text:
            return {"structured": False, "words": words, "priorities": [], "news": [], "pains": [], "offer": "", "hook": ""}
        sections_map: dict[str, list[str]] = {}
        cur = ""
        for line in text.splitlines():
            if line.startswith("## "):
                cur = line[3:].strip().lower()
                sections_map[cur] = []
            elif cur:
                sections_map[cur].append(line)

        def bullets(key: str) -> list[str]:
            return [ln[2:].strip() for ln in sections_map.get(key, []) if ln.startswith("- ")]

        news = []
        link_re = _re.compile(r"^- \[([^\]]+)\]\(([^)]+)\)\s*(?:—\s*(.*?))?(?:\s*\*([^*]+)\*)?$")
        for ln in sections_map.get("recent news", []):
            m = link_re.match(ln.strip())
            if m:
                news.append({"title": m.group(1), "url": m.group(2), "detail": (m.group(3) or "").strip(), "meta": (m.group(4) or "").strip()})
        offer = " ".join(ln.strip() for ln in sections_map.get("suggested advisory offer", []) if ln.strip())
        hook = " ".join(ln.lstrip("> ").strip() for ln in sections_map.get("first-line hook", []) if ln.strip())
        return {"structured": True, "words": words, "priorities": bullets("strategy priorities"),
                "news": news, "pains": bullets("likely pain points"), "offer": offer, "hook": hook}

    def parse_pitch_md(md: str) -> dict:
        text = md or ""
        if "## 30-Second Pitch" not in text:
            return {"structured": False, "pitch_30s": text.strip(), "hook_15s": "", "problem": "", "value": "", "ask": ""}
        sec_map: dict[str, list[str]] = {}
        cur = ""
        for line in text.splitlines():
            if line.startswith("## "):
                cur = line[3:].strip().lower()
                sec_map[cur] = []
            elif cur:
                sec_map[cur].append(line)
        get_txt = lambda k: " ".join(ln.strip() for ln in sec_map.get(k, []) if ln.strip())
        p30 = get_txt("30-second pitch")
        words = len(p30.split())
        return {"structured": True, "pitch_30s": p30, "hook_15s": get_txt("15-second hook"),
                "problem": get_txt("problem"), "value": get_txt("value"), "ask": get_txt("ask"),
                "words": words, "seconds": max(1, round(words / 2.5)) if words else 0}

    templates.env.globals.update(EVENT_CATEGORIES=EVENT_CATEGORIES, ev_price=event_price, ev_when=event_when,
                                 parse_prospect_md=parse_prospect_md, parse_pitch_md=parse_pitch_md,
                                 team_sources=team_sources, UC_ICONS=UC_ICONS, USE_CASES=USE_CASES, LANGUAGES=LANGUAGES, COUNTRIES=COUNTRIES, DAY_NAMES=DAY_NAMES)

    def form_page(request, user, use_case, values, section=None, status=200, error=None):
        return h.render(request, "section_form.html", status, user=user, uc=USE_CASES[use_case], v=values,
                        section=section, error=error)

    @app.get("/api/places", include_in_schema=False)
    def search_places(request: Request, q: str = ""):
        from ..sections.providers import ProviderError, geocode_search
        with tx(request) as conn:
            h.require_user(request, conn)
        try:
            return geocode_search(q, count=6)
        except ProviderError:
            return []

    @app.get("/api/places/here", include_in_schema=False)
    def place_here(request: Request, lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
        """The city at a position, for "Use my location". The position is not stored."""
        from ..sections.providers import ProviderError, reverse_geocode
        with tx(request) as conn:
            h.require_user(request, conn)
        try:
            label = reverse_geocode(lat, lon)
        except ProviderError:
            raise HTTPException(502, "The place service did not answer.") from None
        if not label:
            raise HTTPException(404, "No town there.")
        return {"label": label}

    @app.get("/sections/new", response_class=HTMLResponse, include_in_schema=False)
    def choose_use_case(request: Request):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        return h.render(request, "section_choose.html", user=user, choices=available_use_cases(user))

    @app.get("/ask", include_in_schema=False)
    def ask(request: Request, q: str = ""):
        """The ask box: open the right form, filled in with what was understood. Nothing is saved here."""
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        allowed = {uc.key for uc in available_use_cases(user)}
        kind, values = today.understand(q) or (None, {})
        if kind == "team":
            kind = "team_report" if user["role"] == "admin" else "team_digest"
        if kind not in allowed:
            return h.redirect("/sections/new?msg=ask_unsure")
        query = urlencode({k: v for k, v in values.items() if v})
        return h.redirect(f"/sections/new/{kind}" + (f"?{query}" if query else ""))

    @app.get("/routines", response_class=HTMLResponse, include_in_schema=False)
    def routines(request: Request):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            sections = sec.list_sections(conn, user["id"])
        return h.render(request, "routines.html", user=user, sections=sections)

    @app.post("/welcome", include_in_schema=False)
    async def first_setup(request: Request):
        """First visit: set up everything that was ticked and run it once. All or nothing."""
        form = await h.read_form(request)
        picked = (await request.form()).getlist("pick")
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            starters = starters_for(user)
            chosen = [s for s in starters if s["key"] in picked]
            new, errors = [], {}
            for s in chosen:
                fields = {**form_values(None, s["key"]), s["field"]: form.get(s["key"], "")}
                data = section_form(s["key"], {**fields, "active": "on", "places_exact": "1"}, fields["days"])
                try:
                    USE_CASES[s["key"]].validate(data["settings"], None, app.state.deps.geocode)
                    new.append(data)
                except SettingsError as e:
                    errors[s["key"]] = str(e)
            if errors or not chosen:
                return h.render(request, "first_visit.html", 400, user=user, starters=starters, errors=errors,
                                v={**form, "pick": picked},
                                error=None if errors else "Tick at least one thing you'd like help with.")
            runs = []
            for data in new:
                section = sec.create_section(conn, app.state.deps, user, data, client=client(request))
                runs.append(sec.start_run(conn, user, section["id"], "manual", client=client(request))["run_id"])
        for run_id in runs:
            launch_run(app, run_id)
        return h.redirect("/dashboard?msg=all_set")

    @app.get("/sections/new/{use_case}", response_class=HTMLResponse, include_in_schema=False)
    def new_section_page(request: Request, use_case: str, company: str = "", topics: str = "", place: str = ""):
        if use_case not in USE_CASES:
            raise HTTPException(404, "Unknown use case.")
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
        uc = USE_CASES[use_case]
        if (getattr(uc, "admin_only", False) and user["role"] != "admin") or \
                (getattr(uc, "users_only", False) and user["role"] == "admin") or \
                not acc.user_allows_use_case(user, uc.key):
            raise HTTPException(404, "Unknown use case.")
        vals = form_values(None, use_case)
        if use_case == "prospect_brief" and company:
            vals["company_name"] = company[:100]
        if use_case == "news" and topics:
            vals["topics"] = topics[:200]
        if use_case in ("weather", "events") and place:
            vals["location_query"] = place[:100]
        return form_page(request, user, use_case, vals)

    @app.post("/sections/new/{use_case}", include_in_schema=False)
    async def create_section(request: Request, use_case: str):
        if use_case not in USE_CASES:
            raise HTTPException(404, "Unknown use case.")
        from ..sections.text import read_uploaded_text
        form = await h.read_form(request)
        uploaded = await read_uploaded_text(form.get("advisory_file"), limit=2000)
        if uploaded:
            form["advisory_focus"] = uploaded
        pitch_up = await read_uploaded_text(form.get("pitch_file"), limit=8000)
        if pitch_up:
            form["source_text"] = pitch_up
        days = (await request.form()).getlist("days")
        form["categories"] = (await request.form()).getlist("categories")
        run_now = "run_now" in form
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            try:
                section = sec.create_section(conn, app.state.deps, user, section_form(use_case, form, days),
                                             client=client(request))
            except ServiceError as e:
                return form_page(request, user, use_case, form_values(None, use_case, form, days), status=e.status,
                                 error=e.message)
            run = sec.start_run(conn, user, section["id"], "manual", client=client(request)) if run_now else None
        if run:
            launch_run(app, run["run_id"])
        return h.redirect(f"/sections/{section['id']}?msg=" + ("section_running" if run else "section_created"))

    @app.get("/sections/{section_id}", response_class=HTMLResponse, include_in_schema=False)
    def section_page(request: Request, section_id: str, run: str = ""):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
            runs = sec.list_runs(conn, section["id"], limit=20)
            shown = sec.get_run(conn, user["id"], run) if run else (runs[0] if runs else None)
            if shown and section["use_case"] in ("weather", "events") and shown["status"] in ("succeeded", "partial"):
                shown = sec.get_run(conn, user["id"], shown["id"])  # with its data, for the weather cards
            uploads = week = None
            if section["use_case"] == "team_report":
                week = team.current_week(user["timezone"], previous=section["settings"].get("week") == "previous")
                uploads = team.list_uploads(conn, section["id"], week=week)
        return h.render(request, "section_detail.html", user=user, section=section, runs=runs, shown=shown,
                        uploads=uploads, week_label=team.week_label(week) if week else "",
                        uc=USE_CASES[section["use_case"]],
                        running=any(r["status"] == "running" for r in runs[:1]))

    @app.get("/sections/{section_id}/edit", response_class=HTMLResponse, include_in_schema=False)
    def edit_section_page(request: Request, section_id: str):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
        return form_page(request, user, section["use_case"], form_values(section, section["use_case"]), section)

    @app.post("/sections/{section_id}/edit", include_in_schema=False)
    async def edit_section(request: Request, section_id: str):
        from ..sections.text import read_uploaded_text
        form = await h.read_form(request)
        uploaded = await read_uploaded_text(form.get("advisory_file"), limit=2000)
        if uploaded:
            form["advisory_focus"] = uploaded
        pitch_up = await read_uploaded_text(form.get("pitch_file"), limit=8000)
        if pitch_up:
            form["source_text"] = pitch_up
        days = (await request.form()).getlist("days")
        form["categories"] = (await request.form()).getlist("categories")
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
            try:
                sec.update_section(conn, app.state.deps, user, section["id"],
                                   section_form(section["use_case"], form, days), client=client(request))
            except ServiceError as e:
                return form_page(request, user, section["use_case"],
                                 form_values(section, section["use_case"], form, days), section, e.status, e.message)
        return h.redirect(f"/sections/{section['id']}?msg=section_saved")

    @app.get("/sections/{section_id}/pdf", include_in_schema=False)
    def section_pdf(request: Request, section_id: str, run: str = ""):
        """The shown result (or the latest finished one) as a PDF download."""
        from zoneinfo import ZoneInfo
        from ..db import query_one
        from ..pdf_export import pdf_filename, section_pdf as make_pdf
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
            if run:
                shown = sec.get_run(conn, user["id"], run)
                if str(shown["section_id"]) != str(section["id"]):
                    raise HTTPException(404, "Run not found.")
            else:
                shown = query_one(conn, """SELECT id, status, summary_md, started_at, finished_at FROM core.section_runs
                                           WHERE section_id = %s AND status IN ('succeeded', 'partial')
                                           AND summary_md IS NOT NULL ORDER BY started_at DESC LIMIT 1""",
                                  (section["id"],))
            if not shown or shown["status"] not in ("succeeded", "partial") or not shown["summary_md"]:
                raise HTTPException(404, "There is no finished result to download yet.")
        when = (shown["finished_at"] or shown["started_at"]).astimezone(ZoneInfo(user["timezone"] or "UTC"))
        pdf = make_pdf(section["title"], shown["summary_md"], when=when, subtitle=USE_CASES[section["use_case"]].name)
        return Response(pdf, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{pdf_filename(section["title"], when)}"'})

    @app.get("/sections/{section_id}/csv", include_in_schema=False)
    def section_csv(request: Request, section_id: str):
        """Export uploaded team weekly report rows as CSV."""
        import csv
        import io
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
            if section["use_case"] != "team_report":
                raise HTTPException(404, "CSV export is only available for team weekly reports.")
            week = team.current_week(user["timezone"], previous=section["settings"].get("week") == "previous")
            uploads = team.list_uploads(conn, section["id"], week=week)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["member", "filename", "sheet", "row"])
        for u in uploads:
            for sh in u.get("sheets") or []:
                for row in sh.get("rows") or []:
                    w.writerow([u["member_name"], u["filename"], sh.get("name", ""), " | ".join(str(c) for c in row if c is not None)])
        return Response(buf.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": f'attachment; filename="team_report_{week.isoformat()}.csv"'})

    @app.post("/sections/{section_id}/run", include_in_schema=False)
    async def run_now(request: Request, section_id: str):
        form = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            run = sec.start_run(conn, user, section_id, "manual", client=client(request))
        launch_run(app, run["run_id"])
        if form.get("back") == "dashboard":
            return h.redirect("/dashboard?msg=trying_again")
        return h.redirect(f"/sections/{run['section']['id']}?msg=section_running")

    @app.post("/sections/{section_id}/send", include_in_schema=False)
    async def send_now(request: Request, section_id: str):
        form = await h.read_form(request)
        back = "/dashboard" if form.get("back") == "dashboard" else f"/sections/{section_id}"
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            sec.get_section(conn, user["id"], section_id)
            try:
                how = sec.send_latest(conn, app.state.deps, user, section_id, client=client(request))
            except ServiceError as e:
                if e.status == 404:
                    raise
                return h.redirect(f"{back}?msg=" + {400: "send_nothing", 403: "send_unconfirmed",
                                                     429: "send_limit"}.get(e.status, "send_failed"))
        return h.redirect(f"{back}?msg=" + ("section_sent" if how == "email" else "section_sent_outbox"))

    @app.post("/sections/{section_id}/toggle", include_in_schema=False)
    async def toggle(request: Request, section_id: str):
        form = await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            section = sec.get_section(conn, user["id"], section_id)
            sec.update_section(conn, app.state.deps, user, section["id"], {"active": not section["active"]},
                               client=client(request))
        if form.get("back") == "routines":
            return h.redirect(f"/routines?msg={'routine_paused' if section['active'] else 'routine_resumed'}")
        return h.redirect(f"/sections/{section['id']}?msg={'section_paused' if section['active'] else 'section_resumed'}")

    @app.post("/sections/{section_id}/delete", include_in_schema=False)
    async def delete(request: Request, section_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            sec.delete_section(conn, user, section_id, client=client(request))
        return h.redirect("/dashboard?msg=section_deleted")

    # ------------------------------------------------------------------ team weekly report uploads

    def upload_page(request, conn, user, section, status=200, error=None, member=""):
        this_week = team.current_week(section["owner_timezone"])
        files = team.list_uploads(conn, section["id"])[:30]
        known = sorted({*section["settings"].get("members", []), *(u["member_name"] for u in files)}, key=str.lower)
        return h.render(request, "team_upload.html", status, user=user, section=section, uploads=files,
                        known_members=known, error=error, member=member, weeks=[
                            (this_week.isoformat(), "This week, " + team.week_label(this_week)),
                            ((this_week - team.timedelta(days=7)).isoformat(),
                             "Last week, " + team.week_label(this_week - team.timedelta(days=7)))])

    @app.get("/team-reports", response_class=HTMLResponse, include_in_schema=False)
    def team_reports(request: Request):
        with tx(request) as conn:
            _, user = h.require_admin(request, conn)  # admins upload for the team
            sections = team.team_sections(conn)
            if len(sections) == 1:
                return h.redirect(f"/team-reports/{sections[0]['id']}")
        return h.render(request, "team_reports.html", user=user, sections=sections)

    @app.get("/team-reports/{section_id}", response_class=HTMLResponse, include_in_schema=False)
    def team_upload_page(request: Request, section_id: str):
        with tx(request) as conn:
            _, user = h.require_admin(request, conn)  # admins upload for the team
            section = team.get_team_section(conn, section_id)
            if section is None:
                raise HTTPException(404, "Team report not found.")
            return upload_page(request, conn, user, section)

    @app.post("/team-reports/{section_id}", include_in_schema=False)
    async def team_upload(request: Request, section_id: str):
        form = await h.read_form(request)
        file = form.get("file")
        with tx(request) as conn:
            _, user = h.require_admin(request, conn)  # admins upload for the team
            section = team.get_team_section(conn, section_id)
            if section is None:
                raise HTTPException(404, "Team report not found.")
            member = (form.get("member_name") or "").strip()[:80]
            this_week = team.current_week(section["owner_timezone"])
            try:
                week = date.fromisoformat(form.get("week") or this_week.isoformat())
                if week not in (this_week, this_week - team.timedelta(days=7)):
                    raise ValueError
            except ValueError:
                return upload_page(request, conn, user, section, 400, "Pick this week or last week.", member)
            if not member:
                return upload_page(request, conn, user, section, 400, "Enter the team member this file belongs to.")
            if file is None or not getattr(file, "filename", ""):
                return upload_page(request, conn, user, section, 400, "Choose a file to upload.", member)
            content = await file.read(team.MAX_FILE_BYTES + 1)
            try:
                sheets = team.read_sheets(file.filename, content)
            except team.UploadError as e:
                return upload_page(request, conn, user, section, 400, str(e), member)
            saved = team.save_upload(conn, section["id"], user_id=user["id"], member_name=member, week=week,
                                     filename=file.filename, sheets=sheets)
            acc.log_activity(conn, "team_upload", user=user, client=client(request), target_type="section",
                             target_id=section["id"], details={"member": member, "week": week.isoformat(),
                                                               "file": file.filename[:200], "replaced": saved["replaced"]})
        return h.redirect(f"/team-reports/{section['id']}?msg=" + ("upload_replaced" if saved["replaced"] else "upload_saved"))

    @app.post("/team-reports/{section_id}/uploads/{upload_id}/delete", include_in_schema=False)
    async def team_upload_delete(request: Request, section_id: str, upload_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_admin(request, conn)  # admins upload for the team
            section = team.get_team_section(conn, section_id)
            if section is None:
                raise HTTPException(404, "Team report not found.")
            try:
                ok = team.delete_upload(conn, section["id"], upload_id)
            except Exception:
                ok = False
            if not ok:
                raise HTTPException(404, "File not found.")
            acc.log_activity(conn, "team_upload_deleted", user=user, client=client(request), target_type="section",
                             target_id=section["id"], details={"upload_id": upload_id})
        return h.redirect(f"/team-reports/{section['id']}?msg=upload_deleted")

    @app.get("/admin/runs", response_class=HTMLResponse, include_in_schema=False)
    def admin_runs(request: Request, status: str = "", page: int = 1):
        page = max(page, 1)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            rows = sec.list_all_runs(conn, status=status or None, limit=51, offset=(page - 1) * 50)
            usage, stopped = sec.provider_usage(conn, days=7), ops.is_stopped(conn)
        return h.render(request, "admin_runs.html", stopped=stopped, user=admin, rows=rows[:50], has_next=len(rows) > 50, page=page,
                        run_status=status, usage=usage)

    @app.post("/admin/runs/kill-switch", include_in_schema=False)
    async def admin_kill_switch(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            ops.stop(conn)
            acc.log_activity(conn, "scheduler_kill_switch", user=admin, actor=admin, client=client(request))
        return h.redirect("/admin/runs?msg=all_stopped")

    @app.post("/admin/runs/resume", include_in_schema=False)
    async def admin_resume(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            ops.resume(conn)
            acc.log_activity(conn, "scheduler_resumed", user=admin, actor=admin, client=client(request))
        return h.redirect("/admin/runs?msg=all_resumed")

    @app.post("/admin/runs/{run_id}/retry", include_in_schema=False)
    async def admin_retry_run(request: Request, run_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            old = sec.get_run(conn, None, run_id)
            target = acc.get_user(conn, old["user_id"])
            if target is None:
                raise HTTPException(404, "User not found.")
            new_run = sec.start_run(conn, target, old["section_id"], "manual", client=client(request),
                                    retry_of=old["retry_of"] or old["id"])
            acc.log_activity(conn, "admin_run_retry", user=target, actor=admin, client=client(request),
                             target_type="section", target_id=old["section_id"])
        launch_run(app, new_run["run_id"])
        return h.redirect("/admin/runs?msg=section_running")

    @app.post("/admin/users/{user_id}/sections/{section_id}/run", include_in_schema=False)
    async def admin_user_section_run(request: Request, user_id: str, section_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            target = acc.get_user(conn, user_id)
            if target is None:
                raise HTTPException(404, "User not found.")
            run = sec.start_run(conn, target, section_id, "manual", client=client(request))
            acc.log_activity(conn, "admin_section_run", user=target, actor=admin, client=client(request),
                             target_type="section", target_id=section_id)
        launch_run(app, run["run_id"])
        return h.redirect(f"/admin/users/{user_id}?msg=section_running")

    @app.post("/admin/users/{user_id}/sections/{section_id}/toggle", include_in_schema=False)
    async def admin_user_section_toggle(request: Request, user_id: str, section_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            target = acc.get_user(conn, user_id)
            if target is None:
                raise HTTPException(404, "User not found.")
            section = sec.get_section(conn, target["id"], section_id)
            sec.update_section(conn, app.state.deps, target, section["id"], {"active": not section["active"]},
                               client=client(request))
            acc.log_activity(conn, "admin_section_toggled", user=target, actor=admin, client=client(request),
                             target_type="section", target_id=section_id)
        return h.redirect(f"/admin/users/{user_id}?msg={'section_paused' if section['active'] else 'section_resumed'}")

    @app.get("/admin/usage", response_class=HTMLResponse, include_in_schema=False)
    def admin_usage(request: Request, section_type: str = "", user_id: str = ""):
        from ..db import query, query_one
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            tot = query_one(conn, """
                SELECT count(*) AS calls, coalesce(sum(input_tokens),0) AS tokens_in,
                       coalesce(sum(output_tokens),0) AS tokens_out, coalesce(sum(cost_usd),0) AS cost_usd
                FROM core.cost_ledger WHERE occurred_at >= date_trunc('month', now())""")
            by_agent = query(conn, """
                SELECT agent, model, count(*) AS calls, coalesce(sum(input_tokens),0) AS input_tokens,
                       coalesce(sum(output_tokens),0) AS output_tokens, coalesce(sum(web_searches),0) AS searches,
                       coalesce(sum(cost_usd),0) AS usd
                FROM core.cost_ledger WHERE occurred_at >= date_trunc('month', now())
                GROUP BY agent, model ORDER BY usd DESC, agent, model""")
            by_user = query(conn, """
                SELECT u.id, u.full_name, u.email,
                       (SELECT count(*) FROM core.sections s WHERE s.user_id = u.id) AS section_count,
                       count(r.id) AS runs, coalesce(sum(r.tokens_in),0) AS tokens_in,
                       coalesce(sum(r.tokens_out),0) AS tokens_out, coalesce(sum(r.cost_usd),0) AS usd
                FROM core.users u
                LEFT JOIN core.section_runs r ON r.user_id = u.id AND r.started_at >= date_trunc('month', now())
                GROUP BY u.id, u.full_name, u.email ORDER BY usd DESC, u.email""")
            by_section = query(conn, """
                SELECT s.id, s.title, s.use_case, uc.name AS use_case_name, s.user_id, u.email AS user_email,
                       count(r.id) AS runs, coalesce(sum(r.tokens_in),0) AS tokens_in,
                       coalesce(sum(r.tokens_out),0) AS tokens_out, coalesce(sum(r.cost_usd),0) AS usd
                FROM core.sections s
                JOIN core.use_cases uc ON uc.key = s.use_case
                JOIN core.users u ON u.id = s.user_id
                LEFT JOIN core.section_runs r ON r.section_id = s.id AND r.started_at >= date_trunc('month', now())
                GROUP BY s.id, s.title, s.use_case, uc.name, s.user_id, u.email
                HAVING count(r.id) > 0
                ORDER BY uc.name, usd DESC, runs DESC, s.title""")
            budgets = query(conn, "SELECT agent, monthly_cap_usd FROM core.budgets ORDER BY agent")
            agent_spend = {r["agent"]: float(r["usd"]) for r in by_agent}
            # aggregate by agent for budget percentage display
            agg_agent: dict[str, float] = {}
            for r in by_agent:
                agg_agent[r["agent"]] = agg_agent.get(r["agent"], 0.0) + float(r["usd"])
            global_cap = next((float(b["monthly_cap_usd"]) for b in budgets if b["agent"] == "*"), None)
            totals = {"calls": tot["calls"], "tokens_in": tot["tokens_in"], "tokens_out": tot["tokens_out"],
                      "cost_usd": float(tot["cost_usd"])}
        return h.render(request, "admin_usage.html", user=admin, totals=totals, by_agent=by_agent,
                        by_section=by_section, by_user=by_user, budgets=budgets, agent_spend=agg_agent,
                        global_cap=global_cap, filter_section_type=section_type, filter_user_id=user_id)

    @app.post("/admin/usage/budget", include_in_schema=False)
    async def admin_update_budget(request: Request):
        from ..db import execute
        form = await h.read_form(request)
        agent = (form.get("agent") or "").strip()[:40]
        try:
            cap = round(max(0.0, float(form.get("monthly_cap_usd") or 0)), 2)
        except ValueError:
            raise HTTPException(400, "Invalid budget amount.") from None
        with tx(request) as conn:
            _, admin = h.require_admin(request, conn)
            if agent:
                execute(conn, """
                    INSERT INTO core.budgets (agent, monthly_cap_usd) VALUES (%s, %s)
                    ON CONFLICT (agent) DO UPDATE SET monthly_cap_usd = EXCLUDED.monthly_cap_usd""", (agent, cap))
                acc.log_activity(conn, "budget_updated", user=admin, actor=admin, client=client(request),
                                 details={"agent": agent, "monthly_cap_usd": cap})
        return h.redirect("/admin/usage?msg=profile_saved")

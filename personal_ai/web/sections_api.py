"""JSON API for sections, /api/v1. Same Bearer-token auth as api.py."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..sections import service as sec
from ..sections.usecases import COUNTRIES, LANGUAGES, USE_CASES
from .api import Auth, Message, _admin, _authenticated, _commit
from .sections_web import launch_run

router = APIRouter(prefix="/api/v1")


class UseCaseOut(BaseModel):
    key: str
    name: str
    description: str
    settings: dict[str, Any] = Field(description="Settings fields and allowed values")


class SectionIn(BaseModel):
    use_case: Literal["news", "weather", "events", "team_report", "team_digest", "prospect_brief", "thirty_sec_pitch"]
    title: str = ""
    settings: dict[str, Any] = Field(
        description='news: {"topics": ["AI", "startups"], "language": "en", "country": "in", "max_items": 7 (stories per topic, 6-10)}; '
                    'weather: {"location_query": "Pune, India", "units": "metric"}; '
                    'team_report (admins only, one each): {"team_name": "Stradit team", "members": ["Asha", "Ravi"], '
                    '"week": "current" | "previous", "focus": "client deadlines", "group_by": "product" | "member", '
                    '"products": ["Stradit CRM"]}')
    schedule_time: str = Field("07:00", description="HH:MM in your time zone")
    schedule_days: list[int] = Field([0, 1, 2, 3, 4, 5, 6], description="0 = Monday ... 6 = Sunday")
    channel: Literal["app", "email"] = "app"
    active: bool = True


class SectionPatch(BaseModel):
    title: str | None = None
    settings: dict[str, Any] | None = None
    schedule_time: str | None = None
    schedule_days: list[int] | None = None
    channel: Literal["app", "email"] | None = None
    active: bool | None = None


class RunOut(BaseModel):
    id: UUID
    section_id: UUID
    trigger: str
    status: str
    provider: str | None
    from_cache: bool
    items_count: int
    summary_md: str | None
    llm_model: str | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    warnings: list[str]
    error: str | None
    delivered_via: str | None
    started_at: datetime
    finished_at: datetime | None


class RunDetail(RunOut):
    data: Any = None


class SectionOut(BaseModel):
    id: UUID
    use_case: str
    title: str
    description: str
    settings: dict[str, Any]
    schedule_time: str
    schedule_days: list[int]
    channel: str
    active: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_at: datetime


class AdminRunOut(RunOut):
    section_title: str
    use_case: str
    user_email: str


class UsageOut(BaseModel):
    provider: str
    day: date
    calls: int
    errors: int


def section_out(s: dict) -> SectionOut:
    return SectionOut(**{k: s[k] for k in ("id", "use_case", "title", "settings", "channel", "active", "next_run_at",
                                           "last_run_at", "created_at")},
                      description=s.get("description") or sec.describe(s),
                      schedule_time=s["schedule_time"].strftime("%H:%M"), schedule_days=list(s["schedule_days"]))


def run_out(r: dict, cls=RunOut):
    return cls(**{k: r[k] for k in cls.model_fields if k in r}, )


@router.get("/use-cases", response_model=list[UseCaseOut], tags=["sections"])
def use_cases():
    fields = {
        "news": {"topics": "list of 1-10 strings", "language": list(LANGUAGES), "country": list(COUNTRIES),
                 "max_items": "stories per topic, 6-10 (default 7)"},
        "weather": {"location_query": "place name, e.g. 'Pune, India'", "units": ["metric", "imperial"]},
        "team_report": {"team_name": "string", "members": "list of expected member names (optional)",
                        "week": ["current", "previous"], "focus": "optional note for the AI",
                        "group_by": ["product", "member"], "products": "list of product names (optional)"},
        "events": {"location_query": "place name", "radius": "miles, 1-100 (default 10)", "days": "days ahead, 1-30",
                   "categories": ["Music", "Sports", "Arts & Theatre", "Film", "Family", "Miscellaneous"],
                   "keyword": "optional", "max_items": "3-25 (default 10)"},
        "team_digest": {"source": "id of the admin's team_report section to follow (regular users only)"},
        "prospect_brief": {"company_name": "target company name (required)", "domain": "optional domain",
                           "advisory_focus": "optional advisory offer/perspective"},
        "thirty_sec_pitch": {"source_type": ["deck", "email", "idea"], "source_text": "text to condense",
                             "audience": "optional target audience", "tone": "optional tone",
                             "target_seconds": [30, 15]},
    }
    return [UseCaseOut(key=uc.key, name=uc.name, description=uc.description, settings=fields[uc.key])
            for uc in USE_CASES.values()]


@router.get("/sections", response_model=list[SectionOut], tags=["sections"])
def list_sections(auth: Auth = Depends(_authenticated)):
    return [section_out(s) for s in sec.list_sections(auth.conn, auth.user["id"])]


@router.post("/sections", response_model=SectionOut, status_code=201, tags=["sections"])
def create_section(body: SectionIn, auth: Auth = Depends(_authenticated)):
    section = sec.create_section(auth.conn, auth.request.app.state.deps, auth.user, body.model_dump(),
                                 client=auth.ctx.client)
    _commit(auth)
    return section_out(section)


@router.get("/sections/{section_id}", response_model=SectionOut, tags=["sections"])
def get_section(section_id: UUID, auth: Auth = Depends(_authenticated)):
    return section_out(sec.get_section(auth.conn, auth.user["id"], section_id))


@router.patch("/sections/{section_id}", response_model=SectionOut, tags=["sections"])
def update_section(section_id: UUID, body: SectionPatch, auth: Auth = Depends(_authenticated)):
    section = sec.update_section(auth.conn, auth.request.app.state.deps, auth.user, section_id,
                                 body.model_dump(exclude_none=True), client=auth.ctx.client)
    _commit(auth)
    return section_out(section)


@router.delete("/sections/{section_id}", response_model=Message, tags=["sections"])
def delete_section(section_id: UUID, auth: Auth = Depends(_authenticated)):
    sec.delete_section(auth.conn, auth.user, section_id, client=auth.ctx.client)
    _commit(auth)
    return Message(message="Section deleted.")


@router.post("/sections/{section_id}/run", response_model=RunOut, status_code=202, tags=["sections"],
             description="Start a run now. With wait=true the response is the finished run (can take up to a minute).")
def run_section_now(section_id: UUID, request: Request, wait: bool = False, auth: Auth = Depends(_authenticated)):
    run = sec.start_run(auth.conn, auth.user, section_id, "api", client=auth.ctx.client)
    _commit(auth)
    if wait:
        from ..sections.runner import run_section
        conn = request.app.state.connect()
        try:
            run_section(conn, request.app.state.deps, run["run_id"])
        finally:
            conn.close()
    else:
        launch_run(request.app, run["run_id"])
    return run_out(sec.get_run(auth.conn, auth.user["id"], run["run_id"]))


@router.post("/sections/{section_id}/send", response_model=Message, tags=["sections"],
             description="Email the section's latest result to your (confirmed) email address now.")
def send_section_now(section_id: UUID, auth: Auth = Depends(_authenticated)):
    how = sec.send_latest(auth.conn, auth.request.app.state.deps, auth.user, section_id, client=auth.ctx.client)
    _commit(auth)
    return Message(message="Sent to your email." if how == "email" else "Email isn't set up; saved to the outbox.")


@router.get("/sections/{section_id}/runs", response_model=list[RunOut], tags=["sections"])
def section_runs(section_id: UUID, limit: int = Query(20, ge=1, le=100), auth: Auth = Depends(_authenticated)):
    section = sec.get_section(auth.conn, auth.user["id"], section_id)
    return [run_out(r) for r in sec.list_runs(auth.conn, section["id"], limit)]


@router.get("/runs/{run_id}", response_model=RunDetail, tags=["sections"])
def get_run(run_id: UUID, auth: Auth = Depends(_authenticated)):
    return run_out(sec.get_run(auth.conn, auth.user["id"], run_id), RunDetail)


@router.get("/admin/runs", response_model=list[AdminRunOut], tags=["admin"])
def admin_runs(status: Literal["running", "succeeded", "partial", "failed"] | None = None, user_id: UUID | None = None,
               limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), auth: Auth = Depends(_admin)):
    rows = sec.list_all_runs(auth.conn, status=status, user_id=str(user_id) if user_id else None, limit=limit,
                             offset=offset)
    return [run_out(r, AdminRunOut) for r in rows]


@router.get("/admin/provider-usage", response_model=list[UsageOut], tags=["admin"])
def admin_usage(days: int = Query(7, ge=1, le=90), auth: Auth = Depends(_admin)):
    return sec.provider_usage(auth.conn, days)

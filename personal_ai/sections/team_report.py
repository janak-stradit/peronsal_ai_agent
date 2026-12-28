"""Team weekly report: team members upload their weekly work sheet (Excel or CSV) to an admin's section;
each run reads that week's files and writes one digest of the whole team.

The plain digest (no LLM) lists each member's file and its first rows. With the LLM it becomes a team
overview, highlights, risks and a short summary per member, using only what is in the files.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from ..db import as_json, query, query_one
from .gateway import FetchResult
from .text import SettingsError
from .text import md_escape as _md_escape
from .text import plain as _plain

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_SHEETS, MAX_ROWS, MAX_COLS, MAX_CELL = 10, 500, 40, 200
PROMPT_CHARS_PER_FILE, PROMPT_CHARS_TOTAL = 12_000, 90_000
EXTENSIONS = (".xlsx", ".xlsm", ".csv")
PREVIEW_ROWS = 6


class UploadError(ValueError):
    pass


# ---------------------------------------------------------------------------- reading files

def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M").removesuffix(" 00:00")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value)).strip()[:MAX_CELL]


def _clean_rows(raw_rows) -> list[list[str]]:
    rows = []
    for raw in raw_rows:
        row = [_cell(v) for v in list(raw)[:MAX_COLS]]
        while row and not row[-1]:
            row.pop()
        if row:
            rows.append(row)
        if len(rows) >= MAX_ROWS:
            break
    return rows


def read_sheets(filename: str, content: bytes) -> list[dict]:
    """The file's sheets as [{"name", "rows"}], empty rows dropped. Raises UploadError with a readable message."""
    name = (filename or "").lower()
    if not content:
        raise UploadError("The file is empty.")
    if len(content) > MAX_FILE_BYTES:
        raise UploadError(f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    if name.endswith(".xls"):
        raise UploadError("Old .xls files are not supported. In Excel use File > Save As > .xlsx, then upload that.")
    if not name.endswith(EXTENSIONS):
        raise UploadError("Upload an Excel file (.xlsx) or a CSV file.")
    sheets = []
    if name.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
        sheets.append({"name": "Sheet1", "rows": _clean_rows(csv.reader(io.StringIO(text)))})
    else:
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise UploadError("This file could not be opened as an Excel workbook.") from None
        try:
            for ws in wb.worksheets[:MAX_SHEETS]:
                rows = _clean_rows(ws.iter_rows(values_only=True))
                if rows:
                    sheets.append({"name": ws.title[:60], "rows": rows})
        finally:
            wb.close()
    sheets = [s for s in sheets if s["rows"]]
    if not sheets:
        raise UploadError("The file has no data in it.")
    return sheets


# ---------------------------------------------------------------------------- weeks

def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def current_week(tz_name: str | None, *, previous: bool = False) -> date:
    today = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name or "UTC")).date()
    return week_start(today) - timedelta(days=7 if previous else 0)


def week_label(start: date) -> str:
    end = start + timedelta(days=6)
    return f"{start:%d %b} - {end:%d %b %Y}"


# ---------------------------------------------------------------------------- storage

def team_sections(conn) -> list[dict]:
    """Every team report section, with its owner's name: where members can upload."""
    return query(conn, """
        SELECT s.id, s.title, s.settings, s.user_id, s.active, u.full_name AS owner_name, u.timezone AS owner_timezone
        FROM core.sections s JOIN core.users u ON u.id = s.user_id
        WHERE s.use_case = 'team_report' AND u.status = 'active' ORDER BY s.created_at""")


def get_team_section(conn, section_id) -> dict | None:
    import uuid
    try:
        sid = str(uuid.UUID(str(section_id)))
    except ValueError:
        return None
    return query_one(conn, """
        SELECT s.id, s.title, s.settings, s.user_id, s.active, u.full_name AS owner_name, u.timezone AS owner_timezone
        FROM core.sections s JOIN core.users u ON u.id = s.user_id
        WHERE s.id = %s AND s.use_case = 'team_report' AND u.status = 'active'""", (sid,))


def save_upload(conn, section_id, *, user_id, member_name: str, week: date, filename: str, sheets: list[dict]) -> dict:
    """Store a member's file for a week, replacing their earlier file for the same week."""
    rows = sum(len(s["rows"]) for s in sheets)
    return query_one(conn, """
        INSERT INTO core.team_uploads (section_id, uploaded_by, member_name, week_start, filename, sheets, row_count)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (section_id, week_start, lower(member_name)) DO UPDATE
            SET uploaded_by = EXCLUDED.uploaded_by, member_name = EXCLUDED.member_name, filename = EXCLUDED.filename,
                sheets = EXCLUDED.sheets, row_count = EXCLUDED.row_count, created_at = now()
        RETURNING id, (xmax <> 0) AS replaced""",
                     (section_id, user_id, member_name.strip()[:80], week, filename[:200], as_json(sheets), rows))


def list_uploads(conn, section_id, *, week: date | None = None, uploaded_by=None, with_sheets: bool = False) -> list[dict]:
    cols = "t.id, t.member_name, t.week_start, t.filename, t.row_count, t.created_at, t.uploaded_by, u.full_name AS uploader"
    where, params = ["t.section_id = %s"], [section_id]
    if week is not None:
        where.append("t.week_start = %s")
        params.append(week)
    if uploaded_by is not None:
        where.append("t.uploaded_by = %s")
        params.append(uploaded_by)
    return query(conn, f"""SELECT {cols}{', t.sheets' if with_sheets else ''}
                           FROM core.team_uploads t LEFT JOIN core.users u ON u.id = t.uploaded_by
                           WHERE {' AND '.join(where)} ORDER BY t.week_start DESC, lower(t.member_name)""", params)


def delete_upload(conn, section_id, upload_id, *, user_id=None) -> bool:
    """Delete an upload of the section; with user_id, only one that user uploaded."""
    sql, params = "DELETE FROM core.team_uploads WHERE id = %s AND section_id = %s", [str(upload_id), section_id]
    if user_id is not None:
        sql += " AND uploaded_by = %s"
        params.append(user_id)
    return query_one(conn, sql + " RETURNING id", params) is not None


# ---------------------------------------------------------------------------- use case

_WORK = {"summary": {"type": "string"}, "done": {"type": "array", "items": {"type": "string"}},
         "next": {"type": "array", "items": {"type": "string"}}, "blockers": {"type": "array", "items": {"type": "string"}}}
PRODUCT_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "products": {"type": "array", "items": {
            "type": "object", "properties": {"product": {"type": "string"}, "summary": {"type": "string"}},
            "required": ["product", "summary"], "additionalProperties": False}},
    },
    "required": ["overview", "products"], "additionalProperties": False,
}
MAX_PRODUCTS = 15

REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "highlights": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
        "members": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "summary": {"type": "string"},
                "done": {"type": "array", "items": {"type": "string"}},
                "next": {"type": "array", "items": {"type": "string"}},
                "blockers": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["member", "summary", "done", "next", "blockers"], "additionalProperties": False}},
    },
    "required": ["overview", "highlights", "risks", "members"], "additionalProperties": False,
}


def _names(raw) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,\n]", raw or "")
    return list(dict.fromkeys(n.strip()[:80] for n in items if n and n.strip()))


def _table_text(sheets: list[dict], limit: int) -> str:
    out, used = [], 0
    for s in sheets:
        lines = [f"Sheet: {s['name']}"] + [" | ".join(r) for r in s["rows"]]
        for line in lines:
            if used + len(line) > limit:
                out.append("(rest of the file cut for length)")
                return "\n".join(out)
            out.append(line)
            used += len(line) + 1
    return "\n".join(out)


class TeamReportUseCase:
    key, name, kind = "team_report", "Team weekly report", "team"
    description = "Team members upload their weekly work sheet (Excel or CSV); you get one AI digest of the whole team."
    output_schema = REPORT_SCHEMA
    max_tokens = 8000
    admin_only = True
    max_per_user = 1

    def defaults(self) -> dict:
        return {"team_name": "Stradit team", "members": [], "week": "current", "focus": "", "group_by": "product",
                "products": []}

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        team = (form.get("team_name") or "").strip()[:80] or "Stradit team"
        members = _names(form.get("members"))
        if len(members) > 100:
            raise SettingsError("List at most 100 team members.")
        week = form.get("week") or "current"
        if week not in ("current", "previous"):
            raise SettingsError("Pick which week the report covers.")
        focus = (form.get("focus") or "").strip()[:500]
        group_by = form.get("group_by") or (previous or {}).get("group_by") or "product"
        if group_by not in ("product", "member"):
            raise SettingsError("Group the report by product or by team member.")
        products = _names(form.get("products") if form.get("products") is not None else (previous or {}).get("products"))
        if len(products) > MAX_PRODUCTS:
            raise SettingsError(f"List at most {MAX_PRODUCTS} products.")
        return {"team_name": team, "members": members, "week": week, "focus": focus, "group_by": group_by,
                "products": products}

    def default_title(self, settings: dict) -> str:
        return f"{settings['team_name']} weekly report"[:120]

    def describe(self, settings: dict) -> str:
        n = len(settings.get("members") or [])
        who = f"{n} member{'s' if n != 1 else ''} expected" if n else "anyone on the team can upload"
        by = "by product" if settings.get("group_by", "product") == "product" else "by team member"
        return f"{settings.get('team_name', 'Team')} · {by} · {who}"

    def request(self, settings: dict) -> dict:
        return {}

    @staticmethod
    def by_product(settings: dict) -> bool:
        return settings.get("group_by", "product") == "product"

    def schema_for(self, settings: dict) -> dict:
        return PRODUCT_SCHEMA if self.by_product(settings) else REPORT_SCHEMA

    def items_count(self, data: dict) -> int:
        return len(data.get("uploads", []))

    # -- data comes from the uploads table, not from a provider
    def collect(self, conn, section: dict, owner: dict, deps=None) -> FetchResult:
        settings = section["settings"]
        week = current_week(owner.get("timezone"), previous=settings.get("week") == "previous")
        uploads = list_uploads(conn, section["id"], week=week, with_sheets=True)
        got = {u["member_name"].lower() for u in uploads}
        data = {"week_start": week.isoformat(), "week_label": week_label(week), "team_name": settings["team_name"],
                "uploads": [{"member": u["member_name"], "filename": u["filename"], "rows": u["row_count"],
                             "sheets": u["sheets"]} for u in uploads],
                "missing": [m for m in settings.get("members") or [] if m.lower() not in got]}
        return FetchResult("uploads", "Team uploads", data, False, [])

    # -- plain digest
    @staticmethod
    def _head(data: dict) -> list[str]:
        n = len(data["uploads"])
        expected = n + len(data["missing"])
        count = f"{n} of {expected} members sent their file" if data["missing"] else \
            f"{n} file{'s' if n != 1 else ''} received"
        return [f"**Week {data['week_label']}** · {count}.", ""]

    @staticmethod
    def _missing(data: dict) -> list[str]:
        if not data["missing"]:
            return []
        return ["## No file this week"] + [f"- {_md_escape(m)}" for m in data["missing"]] + [""]

    def _member_plain(self, u: dict) -> list[str]:
        out = [f"*{_md_escape(u['filename'])}, {u['rows']} row{'s' if u['rows'] != 1 else ''}*", ""]
        rows = [r for s in u["sheets"] for r in s["rows"]][:PREVIEW_ROWS]
        out += [f"- {_md_escape(' | '.join(c for c in r if c))[:300]}" for r in rows]
        return out + [""]

    def render(self, settings: dict, data: dict) -> str:
        if not data["uploads"]:
            return "\n".join(self._head(data) + ["No work files were uploaded for this week yet.", ""]
                             + self._missing(data)).strip() + "\n"
        out = self._head(data)
        for u in data["uploads"]:
            out += [f"## {_md_escape(u['member'])}"] + self._member_plain(u)
        return "\n".join(out + self._missing(data)).strip() + "\n"

    # -- AI digest
    def llm_prompt(self, settings: dict, data: dict, reader: dict) -> tuple[str, str] | None:
        if not data["uploads"]:
            return None
        per_file = max(2000, min(PROMPT_CHARS_PER_FILE, PROMPT_CHARS_TOTAL // len(data["uploads"])))
        blocks = [f'<member name="{u["member"]}" file="{u["filename"]}">\n{_table_text(u["sheets"], per_file)}\n</member>'
                  for u in data["uploads"]]
        system = ("You write a weekly team report for a manager from the team members' own weekly work sheets. "
                  "Use only what is in the sheets: never invent tasks, numbers, dates or names. Be concise and "
                  "concrete; prefer outcomes over activity. Write in English.")
        focus = f"\nThe manager asks you to pay special attention to: {settings['focus']}\n" if settings.get("focus") else ""
        if self.by_product(settings):
            known = settings.get("products") or []
            names = (f"Use these product names where the work fits: {', '.join(known)}. Put work that fits none of "
                     f"them under the closest name the sheets use, or under \"Other\".\n" if known else
                     "Take product names from the sheets (a product, project or client column, or the task text); "
                     "merge spellings of the same product. Put work with no clear product under \"Other\".\n")
            user = (f"Manager: {reader['full_name']}. Team: {settings['team_name']}. Week: {data['week_label']}.\n{focus}\n"
                    f"Write a product-wise report: combine the work of all team members per product. Do not organise "
                    f"it by person and do not name team members.\n{names}\n"
                    f"Return:\n"
                    f"- overview: 2-3 sentences (max 70 words) on where the products stand this week.\n"
                    f"- products: one entry per product, most important first, at most {MAX_PRODUCTS}. product is its "
                    f"name; summary is one flowing paragraph of 3-5 sentences (max 110 words) for a manager: what was "
                    f"delivered and why it matters, what is in progress or next, and any blockers or risks. Write it as "
                    f"prose: no lists, no labels such as Done or Next, no item-by-item task log; group related work and "
                    f"name only the most important features, clients or numbers.\n\n" + "\n\n".join(blocks))
            return system, user
        user = (f"Manager: {reader['full_name']}. Team: {settings['team_name']}. Week: {data['week_label']}.\n{focus}\n"
                f"Return:\n"
                f"- overview: 3-4 sentences (max 90 words) on what the team achieved this week and where it stands.\n"
                f"- highlights: up to 5 of the most important results across the team, each one sentence naming who.\n"
                f"- risks: up to 5 blockers, delays or risks found in the sheets, each one sentence naming who. "
                f"Empty if none.\n"
                f"- members: one entry per member below, in the same order. member is the name exactly as given; "
                f"summary is 1-2 sentences (max 40 words); done is up to 5 completed items; next is up to 3 planned "
                f"items; blockers is any blockers or help needed. Each item max 18 words. Empty lists when the sheet "
                f"has nothing for them.\n\n" + "\n\n".join(blocks))
        return system, user

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        text = llm_text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```\w*\s*|\s*```$", "", text)
        if self.by_product(settings):
            return self._finish_products(text, data), 0
        try:
            parsed = json.loads(text)
            overview = _plain(parsed["overview"], 900)
            members = {str(m.get("member", "")).strip().lower(): m for m in parsed["members"] if isinstance(m, dict)}
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ValueError("summary was not in the expected format") from None
        if not overview:
            raise ValueError("summary had no overview")

        def items(values, limit):
            return [t for t in (_plain(v, 240) for v in (values or [])[:limit] if isinstance(v, str)) if t]

        out = self._head(data) + ["## Team overview", overview, ""]
        for title, values in (("Highlights", items(parsed.get("highlights"), 5)),
                              ("Risks and blockers", items(parsed.get("risks"), 5))):
            if values:
                out += [f"### {title}"] + [f"- {v}" for v in values] + [""]
        skipped = 0
        for u in data["uploads"]:
            out.append(f"## {_md_escape(u['member'])}")
            m = members.get(u["member"].strip().lower())
            if m is None:  # the LLM left this member out: show their file as it is
                skipped += 1
                out += self._member_plain(u)
                continue
            summary = _plain(m.get("summary", ""), 400)
            if summary:
                out += [summary, ""]
            for label, values in (("Done", items(m.get("done"), 5)), ("Next", items(m.get("next"), 3)),
                                  ("Blocker", items(m.get("blockers"), 3))):
                out += [f"- **{label}:** {v}" for v in values]
            out += [f"*From {_md_escape(u['filename'])}*", ""]
        return "\n".join(out + self._missing(data)).strip() + "\n", skipped

    def _finish_products(self, text: str, data: dict) -> str:
        try:
            parsed = json.loads(text)
            overview = _plain(parsed["overview"], 900)
            products = [p for p in parsed["products"] if isinstance(p, dict)]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ValueError("summary was not in the expected format") from None

        out = self._head(data) + (["## Overview", overview, ""] if overview else [])
        shown = 0
        for p in products[:MAX_PRODUCTS]:
            name = _plain(p.get("product", ""), 80)
            summary = _plain(p.get("summary", ""), 1000)
            if not name or not summary:
                continue
            out += [f"## {name}", summary, ""]
            shown += 1
        if not shown:
            raise ValueError("summary had no products")
        return "\n".join(out + self._missing(data)).strip() + "\n"


# ---------------------------------------------------------------------------- read-only copy for team members

class TeamDigestUseCase:
    """A regular user's view of an admin's team report: no uploads, no AI call, just its latest result."""
    key, name, kind = "team_digest", "Team weekly report", "team_digest"
    description = "The latest team weekly report, prepared by your admin, on your Today page and by email."
    output_schema = None
    max_tokens = 0
    users_only = True  # admins own the report itself

    def defaults(self) -> dict:
        return {"source": ""}

    def validate(self, form: dict, previous: dict | None, geocode: Callable) -> dict:
        import uuid
        source = str(form.get("source") or (previous or {}).get("source") or "").strip()
        try:
            return {"source": str(uuid.UUID(source))}
        except ValueError:
            raise SettingsError("Pick the team report to follow.") from None

    def default_title(self, settings: dict) -> str:
        return "Team weekly report"

    def describe(self, settings: dict) -> str:
        return "Prepared by your admin"

    def request(self, settings: dict) -> dict:
        return {}

    def items_count(self, data: dict) -> int:
        return 1 if data.get("summary_md") else 0

    def collect(self, conn, section: dict, owner: dict, deps=None) -> FetchResult:
        from .gateway import NoProviderAvailable
        src = get_team_section(conn, section["settings"].get("source"))
        if src is None:
            raise NoProviderAvailable("The team report this section follows no longer exists. Edit the section and "
                                      "pick another one.")
        run = query_one(conn, """SELECT summary_md, finished_at FROM core.section_runs
                                 WHERE section_id = %s AND status IN ('succeeded', 'partial') AND summary_md IS NOT NULL
                                 ORDER BY started_at DESC LIMIT 1""", (src["id"],))
        data = {"source_title": src["title"], "summary_md": run["summary_md"] if run else None,
                "report_at": run["finished_at"].isoformat() if run else None}
        return FetchResult("team_report", "Team report", data, False, [])

    def render(self, settings: dict, data: dict) -> str:
        if not data.get("summary_md"):
            return (f"The {_md_escape(data['source_title'])} has not been written yet. It appears here once your "
                    f"admin has uploaded the team's files and run it.\n")
        return data["summary_md"]

    def llm_prompt(self, settings: dict, data: dict, reader: dict):
        return None

    def finish(self, llm_text: str, settings: dict, data: dict) -> tuple[str, int]:
        return self.render(settings, data), 0

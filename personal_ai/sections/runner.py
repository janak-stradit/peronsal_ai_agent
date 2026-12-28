"""Runs one section: fetch data (with fallback), write the briefing, deliver it, record everything."""
from __future__ import annotations

import logging
import traceback
from datetime import datetime

from ..db import as_json, execute, query_one
from ..delivery import markdown_fragment
from ..llm import RefusalError
from ..runlog import record_costs
from ..web import accounts as acc
from . import gateway, ops
from .service import Deps
from .usecases import USE_CASES

log = logging.getLogger("personal_ai.sections")
AGENT = "sections"
SYSTEM_ACTOR = {"id": None, "email": "scheduler"}


def _preferences(conn, deps: Deps, reader: dict | None) -> str:
    """What the reader told the assistant about how they like things: only from their personal space, and only if allowed."""
    if not reader:
        return ""
    from ..desk import store
    with store.scope(conn, reader["id"], work_name=deps.settings.work_space_name) as d:
        space = d.personal()
        found = [m["body"] for m in store.memories(d, kind="preference") if m["space_id"] == space["id"]][:10] \
            if store.may_use_ai(deps.settings, space) else []
    return "\n\nHow the reader likes things (follow this where it fits, but keep the required format):\n" + \
        "\n".join(f"- {b[:300]}" for b in found) if found else ""


def _summarize(conn, deps: Deps, uc, section: dict, data: dict, reader: dict, run_id) -> tuple[str, dict, list[str]]:
    """Return (markdown, llm info, warnings). Falls back to the data-only briefing on any LLM problem."""
    plain = uc.render(section["settings"], data)
    info = {"model": None, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    prompt = uc.llm_prompt(section["settings"], data, reader)
    if prompt is None or deps.llm_factory is None:
        return plain, info, []
    system = prompt[0] + _preferences(conn, deps, reader)
    model = deps.settings.model_writer if uc.kind in ("news", "team", "pitch") else deps.settings.model_filter
    try:
        llm = deps.llm_factory()
        output_config = {"effort": "low"}
        schema = uc.schema_for(section["settings"]) if hasattr(uc, "schema_for") else uc.output_schema
        if schema:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        result = llm.create(model=model, system=system, max_tokens=uc.max_tokens,
                            messages=[{"role": "user", "content": prompt[1]}], output_config=output_config)
    except RefusalError as e:
        records = getattr(e, "records", [])
        info["cost_usd"] = record_costs(conn, run_id=None, agent=AGENT, records=records) if records else 0.0
        return plain, info, [f"AI summary declined ({e.category}); showing the plain briefing."]
    except Exception as e:  # no credit, no key, network: the user still gets the data
        return plain, info, [f"AI summary unavailable ({type(e).__name__}: {str(e)[:160]}); showing the plain briefing."]
    if deps.settings.llm_provider == "zerouter":  # its backup model may have answered
        model = getattr(result.response, "model", None) or model
    info.update(model=model, tokens_in=sum(r.input_tokens for r in result.records),
                tokens_out=sum(r.output_tokens for r in result.records),
                cost_usd=record_costs(conn, run_id=None, agent=AGENT, records=result.records))
    if result.response.stop_reason == "max_tokens":
        return plain, info, ["AI summary was cut off; showing the plain briefing."]
    try:
        markdown, removed = uc.finish(result.text.strip(), section["settings"], data)
    except ValueError as e:
        return plain, info, [f"AI summary was not usable ({e}); showing the plain briefing."]
    warnings = [f"Removed {removed} summary line(s) without a valid source link."] if removed else []
    return markdown, info, warnings


def _email_styles(html: str) -> str:
    """Inline styles for the briefing body; many mail clients drop <style> blocks."""
    return (html.replace("<h3>", '<h3 style="font-size:15px;color:#111827;margin:18px 0 6px">')
                .replace("<h2>", '<h2 style="font-size:17px;color:#111827;margin:26px 0 8px;padding-bottom:6px;'
                                 'border-bottom:2px solid #eef2ff">')
                .replace("<p>", '<p style="margin:0 0 12px;color:#374151">')
                .replace("<ul>", '<ul style="margin:0 0 8px;padding-left:20px">')
                .replace("<li>", '<li style="margin:0 0 9px;color:#374151">')
                .replace("<a href=", '<a style="color:#4f46e5;text-decoration:none;font-weight:600" href=')
                .replace("<em>", '<em style="color:#6b7280;font-style:normal;font-size:13px">'))


class EmailNotConfirmed(Exception):
    pass


def email_briefing(deps: Deps, section: dict, owner: dict, markdown: str, when: datetime | None = None) -> str:
    """Email a briefing to the section's owner (only to a confirmed address). Returns how it went out."""
    if not owner.get("email_verified_at"):
        raise EmailNotConfirmed("the account's email address is not confirmed yet")
    day = (when or datetime.now()).strftime("%d %b %Y")
    link = f"{deps.settings.app_base_url}/sections/{section['id']}"
    subject = f"{section['title']} - {day}"
    body = (f"{section['title']} - {day}\n\n{markdown}\n\n--\nFrom a section in your Personal AI account. "
            f"Change or pause it at {link}")
    html = ('<!DOCTYPE html><html><body style="margin:0;background:#f4f5f7;padding:24px 12px;'
            'font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#1f2937;font-size:15px;line-height:1.55">'
            '<div style="max-width:640px;margin:auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;'
            'padding:28px 32px">'
            f'<div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:.06em">{day}</div>'
            f'<h1 style="font-size:21px;margin:4px 0 18px;color:#111827">{markdown_fragment(section["title"])[3:-4]}</h1>'
            f'{_email_styles(markdown_fragment(markdown))}'
            '<hr style="border:0;border-top:1px solid #e5e7eb;margin:24px 0 12px">'
            f'<p style="font-size:12px;color:#6b7280">From a section in your Personal AI account. '
            f'<a href="{link}" style="color:#4f46e5">Change or pause it</a>.</p></div></body></html>')
    return deps.send_mail(to=owner["email"], subject=subject, body=body, html=html)


def _deliver(conn, deps: Deps, section: dict, owner: dict, markdown: str, run: dict) -> str:
    if section["channel"] != "email":
        return "app"
    return ops.email_once(conn, run["retry_of"] or run["id"], lambda: email_briefing(deps, section, owner, markdown))


def run_section(conn, deps: Deps, run_id) -> dict:
    """Fill in a run created by service.start_run. Commits as it goes (the caller passes its own connection)."""
    run = query_one(conn, "SELECT id, section_id, trigger, retry_of FROM core.section_runs WHERE id = %s", (run_id,))
    section = query_one(conn, """SELECT id, user_id, use_case, title, settings, channel FROM core.sections
                                 WHERE id = %s""", (run["section_id"],))
    owner = acc.get_user(conn, section["user_id"])
    if owner and not owner.get("advisory_profile") and deps.settings.principal_profile:
        owner = {**owner, "advisory_profile": deps.settings.principal_profile}
    uc = USE_CASES[section["use_case"]]
    actor = SYSTEM_ACTOR if run["trigger"] == "schedule" else None
    try:
        if hasattr(uc, "collect"):  # data from this app (team uploads), not from an outside provider
            fetched = uc.collect(conn, section, owner, deps)
        else:
            fetched = gateway.fetch(conn, deps.providers(uc.kind), uc.request(section["settings"]))
        ops.clear_retry(conn, section["id"])
        conn.commit()  # keep provider usage and cache even if a later step fails
        markdown, info, llm_warnings = _summarize(conn, deps, uc, section, fetched.data, owner, run_id)
        warnings = fetched.warnings + llm_warnings
        try:
            delivered = _deliver(conn, deps, section, owner, markdown, run)
        except ops.AlreadyEmailed as e:
            delivered = "email"
            if e.status != "sent":
                delivered, warnings = "app", warnings + ["I couldn't tell whether an earlier email arrived, so I didn't send it twice."]
        except Exception as e:
            delivered, warnings = "app", warnings + [f"Email could not be sent ({str(e)[:160]}); result kept in the app."]
        status = "partial" if llm_warnings or delivered == "app" and section["channel"] == "email" else "succeeded"
        execute(conn, """
            UPDATE core.section_runs SET status = %s, provider = %s, from_cache = %s, items_count = %s, summary_md = %s,
                   data = %s::jsonb, llm_model = %s, tokens_in = %s, tokens_out = %s, cost_usd = %s, warnings = %s,
                   delivered_via = %s, finished_at = now()
            WHERE id = %s""",
                (status, fetched.provider, fetched.from_cache, uc.items_count(fetched.data), markdown,
                 as_json(fetched.data), info["model"], info["tokens_in"], info["tokens_out"], info["cost_usd"],
                 warnings, delivered, run_id))
        acc.log_activity(conn, "section_run_finished", user=owner, actor=actor, target_type="section",
                         target_id=section["id"],
                         details={"run_id": str(run_id), "status": status, "provider": fetched.provider,
                                  "cached": fetched.from_cache, "delivered": delivered})
    except Exception as e:
        conn.rollback()
        status = "failed"
        message = str(e)[:500] if isinstance(e, gateway.NoProviderAvailable) else f"{type(e).__name__}: {str(e)[:400]}"
        if not isinstance(e, gateway.NoProviderAvailable):
            log.error("section run %s failed\n%s", run_id, traceback.format_exc())
        execute(conn, "UPDATE core.section_runs SET status = 'failed', error = %s, finished_at = now() WHERE id = %s",
                (message, run_id))
        acc.log_activity(conn, "section_run_finished", user=owner, actor=actor, result="failure", target_type="section",
                         target_id=section["id"], details={"run_id": str(run_id), "status": "failed", "error": message[:200]})
    execute(conn, "UPDATE core.sections SET last_run_at = now() WHERE id = %s", (section["id"],))
    conn.commit()
    return query_one(conn, "SELECT id, status FROM core.section_runs WHERE id = %s", (run_id,))

"""Past talks: what was said, kept for the person to read, search, continue or delete.

Off until they switch it on. The words are in this app's own database and nowhere else. Only when they continue a talk does its
last part go to the AI again, as in any talk, and then without the answers that came from their Desk.
"""
from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from ..db import execute, query, query_one
from . import accounts as acc
from .runtime import client, tx
from .services import ServiceError

log = logging.getLogger("personal_ai.web")
PAGE, SHOWN_AGAIN = 30, 30


def _number(value) -> int:
    try:
        return min(max(int(value or 0), 0), 1_000_000)
    except (TypeError, ValueError):
        return 0


def begin(conn, user: dict, form: dict, text: str, lang: str) -> tuple[str, int] | None:
    """Write down the question before it is answered. `over`: the turn it replaces, because they went on talking."""
    n = _number(form.get("n"))
    if not user.get("keep_talks") or not n:
        return None
    try:
        talk = str(uuid.UUID(str(form.get("talk"))))
    except ValueError:
        return None
    row = query_one(conn, """INSERT INTO core.talks AS t (id, user_id, title, lang) VALUES (%s, %s, %s, %s)
                             ON CONFLICT (id) DO UPDATE SET last_at = now(), lang = EXCLUDED.lang WHERE t.user_id = EXCLUDED.user_id
                             RETURNING id""", (talk, user["id"], text[:80].strip(), lang))
    if not row:                              # somebody else's
        return None
    if _number(form.get("over")):
        execute(conn, "DELETE FROM core.talk_turns WHERE talk_id = %s AND n = %s", (talk, _number(form.get("over"))))
        if not query_one(conn, "SELECT 1 AS x FROM core.talk_turns WHERE talk_id = %s LIMIT 1", (talk,)):
            execute(conn, "UPDATE core.talks SET title = %s WHERE id = %s", (text[:80].strip(), talk))
    execute(conn, "INSERT INTO core.talk_turns (talk_id, n, asked) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (talk, n, text))
    return talk, n


def finish(conn, kept: tuple[str, int], out: dict) -> None:
    """The answer. Nothing happens when the question was replaced or deleted meanwhile."""
    execute(conn, "UPDATE core.talk_turns SET answered = %s, private = %s WHERE talk_id = %s AND n = %s",
            (out.get("kept") or out.get("say") or "", bool(out.get("private")), *kept))


def get(conn, user_id, talk_id) -> dict:
    try:
        row = query_one(conn, "SELECT id, title, lang, started_at FROM core.talks WHERE id = %s AND user_id = %s", (str(uuid.UUID(str(talk_id))), user_id))
    except ValueError:
        row = None
    if not row:
        raise ServiceError(404, "I can't find that talk. It may have been deleted.")
    row["turns"] = query(conn, "SELECT n, asked, answered, private FROM core.talk_turns WHERE talk_id = %s ORDER BY n", (row["id"],))
    return row


def to_continue(conn, user: dict, talk_id) -> dict | None:
    """The last part of a talk, for the Talk page."""
    if not talk_id:
        return None
    try:
        t = get(conn, user["id"], talk_id)
    except ServiceError:
        return None
    return {"id": str(t["id"]), "lang": t["lang"], "last": max((x["n"] for x in t["turns"]), default=0), "turns": t["turns"][-SHOWN_AGAIN:]}


def listed(conn, user_id, words: str, page: int) -> list[dict]:
    like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return query(conn, """SELECT t.id, t.title, t.last_at, f.asked, f.answered,
                                 (SELECT count(*) FROM core.talk_turns c WHERE c.talk_id = t.id) AS turns
                          FROM core.talks t JOIN LATERAL (SELECT asked, answered FROM core.talk_turns x
                               WHERE x.talk_id = t.id AND (x.asked ILIKE %s OR x.answered ILIKE %s) ORDER BY x.n LIMIT 1) f ON true
                          WHERE t.user_id = %s ORDER BY t.last_at DESC, t.id LIMIT %s OFFSET %s""", (like, like, user_id, PAGE + 1, page * PAGE))


def part(row: dict, words: str) -> str:
    """A few words around what was searched for; else how the talk began."""
    texts = [row["answered"], row["asked"]] if words else [row["answered"] or row["asked"]]
    text, at = next(((t, t.lower().find(words.lower())) for t in texts if words.lower() in t.lower()), (texts[0], 0))
    start = max(at - 40, 0)
    return ("…" if start else "") + text[start:start + 140].strip() + ("…" if len(text) > start + 140 else "")


def register(app: FastAPI, h: SimpleNamespace) -> None:
    @app.get("/talks", response_class=HTMLResponse, include_in_schema=False)
    def page(request: Request, q: str = "", page: str = "0"):
        words, at = " ".join(q.split())[:100], min(_number(page), 10_000)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            rows = listed(conn, user["id"], words, at)
        return h.render(request, "talks.html", user=user, words=words, at=at, more=len(rows) > PAGE,
                        talks=[{**r, "part": part(r, words)} for r in rows[:PAGE]])

    @app.get("/talks/{talk_id}", response_class=HTMLResponse, include_in_schema=False)
    def one(request: Request, talk_id: str):
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            talk = get(conn, user["id"], talk_id)
        return h.render(request, "past_talk.html", user=user, talk=talk)

    @app.post("/talks/keep", include_in_schema=False)
    async def keep(request: Request):
        form = await h.read_form(request)
        on = form.get("on") == "1"
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            execute(conn, "UPDATE core.users SET keep_talks = %s WHERE id = %s", (on, user["id"]))
            acc.log_activity(conn, "talks_on" if on else "talks_off", user=user, client=client(request))
        return h.redirect("/talks?msg=" + ("talks_on" if on else "talks_off"))

    @app.post("/talks/delete-all", include_in_schema=False)
    async def delete_all(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            execute(conn, "DELETE FROM core.talks WHERE user_id = %s", (user["id"],))
            acc.log_activity(conn, "talks_deleted", user=user, client=client(request))
        return h.redirect("/talks?msg=talks_deleted")

    @app.post("/talks/{talk_id}/delete", include_in_schema=False)
    async def delete(request: Request, talk_id: str):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            execute(conn, "DELETE FROM core.talks WHERE id = %s", (get(conn, user["id"], talk_id)["id"],))
            acc.log_activity(conn, "talks_deleted", user=user, client=client(request))
        return h.redirect("/talks?msg=talk_deleted")

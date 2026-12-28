"""The book: chapters in a book space. Every version is kept, and nothing outside this module reads the chapters."""
from __future__ import annotations

from ..db import execute, query, query_one
from ..web.services import ServiceError
from .store import Desk, _id, _one, _text

MAX_CHARS = 200_000
SYSTEM = """You help an author write their book. Match the author's own voice, shown in the samples: their sentence length, rhythm, words \
and humour. Do what the request asks to the chapter and return the complete new chapter text only, with no comments before or after. Never \
invent events, people, quotes or facts about the author's life; where something is missing write [AUTHOR: what is needed]."""


def is_book(d: Desk, space_id) -> dict:
    space = d.space(space_id)
    if space["kind"] != "book":
        raise ServiceError(400, "Chapters belong in a book space. Create one under Spaces first.")
    return space


def chapters(d: Desk) -> list[dict]:
    return query(d.conn, """SELECT c.*, v.n, v.body, v.written_by, v.created_at AS saved_at FROM desk.chapters c
                            JOIN LATERAL (SELECT * FROM desk.chapter_versions WHERE chapter_id = c.id ORDER BY n DESC LIMIT 1) v ON true
                            ORDER BY c.space_id, c.place, c.created_at""")


def get(d: Desk, chapter_id) -> dict:
    return _one(next((c for c in chapters(d) if str(c["id"]) == _id(chapter_id)), None))


def add(d: Desk, space_id, title: str, body: str = "") -> dict:
    space = is_book(d, space_id)
    row = query_one(d.conn, """INSERT INTO desk.chapters (space_id, title, place)
                               SELECT %s, %s, coalesce(max(place), 0) + 1 FROM desk.chapters WHERE space_id = %s RETURNING id""",
                    (space["id"], _text(title, 200, "Give the chapter a title."), space["id"]))
    execute(d.conn, "INSERT INTO desk.chapter_versions (chapter_id, space_id, n, body, written_by) VALUES (%s, %s, 1, %s, 'you')",
            (row["id"], space["id"], _text(body, MAX_CHARS)))
    return row


def save(d: Desk, chapter_id, body: str, *, based_on: int, by: str = "you", title: str | None = None) -> int:
    """A new version. Refused when someone saved in the meantime, so no text is lost without being noticed."""
    c = _one(query_one(d.conn, "SELECT * FROM desk.chapters WHERE id = %s FOR UPDATE", (_id(chapter_id),)))
    now = get(d, chapter_id)
    if now["n"] != based_on:
        raise ServiceError(409, "This chapter changed since you opened it. Copy your text, reload the page and add it again.")
    if title:
        execute(d.conn, "UPDATE desk.chapters SET title = %s WHERE id = %s", (_text(title, 200), c["id"]))
    body = _text(body, MAX_CHARS).replace("\r\n", "\n")
    if body == now["body"]:
        return now["n"]
    execute(d.conn, "INSERT INTO desk.chapter_versions (chapter_id, space_id, n, body, written_by) VALUES (%s, %s, %s, %s, %s)",
            (c["id"], c["space_id"], now["n"] + 1, body, by))
    return now["n"] + 1


def versions(d: Desk, chapter_id) -> list[dict]:
    return query(d.conn, """SELECT n, written_by, created_at, length(body) AS size FROM desk.chapter_versions WHERE chapter_id = %s
                            ORDER BY n DESC LIMIT 100""", (_id(chapter_id),))


def restore(d: Desk, chapter_id, n: int, based_on: int) -> int:
    old = _one(query_one(d.conn, "SELECT body FROM desk.chapter_versions WHERE chapter_id = %s AND n = %s", (_id(chapter_id), n)))
    return save(d, chapter_id, old["body"], based_on=based_on)


def approve(d: Desk, chapter_id, n: int) -> None:
    if get(d, chapter_id)["n"] != n:
        raise ServiceError(409, "This chapter changed since you opened it. Read it again, then approve it.")
    execute(d.conn, "UPDATE desk.chapters SET approved = %s WHERE id = %s", (n, _id(chapter_id)))


def delete(d: Desk, chapter_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.chapters WHERE id = %s RETURNING id", (_id(chapter_id),)))


def material(d: Desk, chapter_id, request: str) -> tuple[dict, str]:
    c = get(d, chapter_id)
    samples = [x["body"][:3000] for x in chapters(d) if x["space_id"] == c["space_id"] and x["written_by"] == "you" and x["body"]][:3]
    return c, (f"<voice_samples>\n{chr(10).join(samples) or 'none yet'}\n</voice_samples>\n\n<chapter title=\"{c['title']}\">\n"
               f"{c['body'][:60000]}\n</chapter>\n\nRequest: {request}")


def export(d: Desk, space_id) -> str:
    return "\n\n".join(f"# {c['title']}\n\n{c['body']}" for c in chapters(d) if str(c["space_id"]) == str(space_id)) + "\n"

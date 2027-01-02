"""Spaces, memory, promises and messages. Every read and write goes through `scope`.

`scope` switches the transaction to a restricted database role and names the person and the open spaces, so PostgreSQL
itself refuses everything else. Inside a scope only the desk tables can be used: write to the activity log after it.
Never commit inside a scope.
"""
from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pg8000.dbapi

from ..db import execute, query, query_one
from ..web.services import ServiceError

ROLE = "personal_ai_desk"
KINDS = {"preference": "Preference", "priority": "Priority", "decision": "Decision", "person": "Person",
         "company": "Company", "fact": "Fact"}
SPACE_KINDS = {"personal": "Personal", "work": "Work", "client": "Client", "book": "Book"}
APPROVAL_LASTS = timedelta(hours=24)
TOLD = "You told me"


class Desk:
    """An open scope. `spaces`: the ones open now, by id."""

    def __init__(self, conn, user_id, spaces: list[dict]):
        self.conn, self.user_id = conn, user_id
        self.spaces = {str(s["id"]): s for s in spaces}

    def space(self, space_id) -> dict:
        if str(space_id) not in self.spaces:
            raise ServiceError(404, "That space doesn't exist.")
        return self.spaces[str(space_id)]

    def personal(self) -> dict:
        return next(s for s in self.spaces.values() if s["kind"] == "personal")


def _spaces(conn) -> list[dict]:
    return query(conn, """SELECT id, kind, name, ai_allowed, created_at FROM desk.spaces
                          ORDER BY array_position(ARRAY['personal','work','client','book'], kind), lower(name)""")


@contextmanager
def scope(conn, user_id, space_id=None, work_name: str = "Work"):
    """Open all of a person's spaces, or just one. The first use creates a personal and a work space."""
    query(conn, "SELECT set_config('app.user_id', %s, true), set_config('app.spaces', '', true)", (str(user_id),))
    execute(conn, f"SET LOCAL ROLE {ROLE}")
    try:
        spaces = _spaces(conn)
        if not any(s["kind"] == "personal" for s in spaces):
            for kind, name in (("personal", "Personal"), ("work", work_name)):
                execute(conn, """INSERT INTO desk.spaces (owner_id, kind, name, ai_allowed) VALUES (%s, %s, %s, true)
                                 ON CONFLICT DO NOTHING""", (user_id, kind, name))
            spaces = _spaces(conn)
        if space_id is not None:
            spaces = [s for s in spaces if str(s["id"]) == str(space_id)]
            if not spaces:
                raise ServiceError(404, "That space doesn't exist.")
        query(conn, "SELECT set_config('app.spaces', %s, true)", (",".join(str(s["id"]) for s in spaces),))
        yield Desk(conn, user_id, spaces)
    finally:
        try:
            execute(conn, "RESET ROLE")
            query(conn, "SELECT set_config('app.user_id', '', true), set_config('app.spaces', '', true)")
        except pg8000.dbapi.DatabaseError:
            pass  # the transaction already failed: its rollback resets the role


def _one(row: dict | None) -> dict:
    if row is None:
        raise ServiceError(404, "I can't find that any more.")
    return row


def _id(value) -> str:
    """Malformed ids are "not found", not a database error."""
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", str(value).lower()):
        raise ServiceError(404, "I can't find that any more.")
    return str(value)


def _text(value, size: int, missing: str = "") -> str:
    text = str(value or "").replace("\x00", "").strip()
    if missing and not text:
        raise ServiceError(400, missing)
    if len(text) > size:
        raise ServiceError(400, f"That's too long. Keep it under {size} characters.")
    return text


def may_use_ai(settings, space: dict) -> bool:
    """A space's contents go to the model only if the person allowed it, and through a third-party router only if the
    owner of this app allowed that too (ZEROUTER_PRIVATE)."""
    return bool(space["ai_allowed"]) and router_ok(settings)


def router_ok(settings) -> bool:
    return settings.llm_provider != "zerouter" or settings.zerouter_private


# ---------------------------------------------------------------------------- spaces

def add_space(d: Desk, kind: str, name: str) -> dict:
    if kind not in ("work", "client", "book"):
        raise ServiceError(400, "Choose what kind of space it is.")
    name = _text(name, 60, "Give the space a name.")
    row = query_one(d.conn, """INSERT INTO desk.spaces (owner_id, kind, name, ai_allowed) VALUES (%s, %s, %s, %s)
                               ON CONFLICT DO NOTHING RETURNING id, kind, name, ai_allowed""", (d.user_id, kind, name, kind == "work"))
    if row is None:
        raise ServiceError(409, "You already have a space with that name.")
    d.spaces[str(row["id"])] = row
    query(d.conn, "SELECT set_config('app.spaces', %s, true)", (",".join(d.spaces),))
    return row


def allow_ai(d: Desk, space_id, allowed: bool) -> None:
    execute(d.conn, "UPDATE desk.spaces SET ai_allowed = %s WHERE id = %s", (allowed, d.space(space_id)["id"]))


def delete_space(d: Desk, space_id, typed_name: str) -> None:
    space = d.space(space_id)
    if space["kind"] == "personal":
        raise ServiceError(400, "Your personal space can't be deleted.")
    if typed_name.strip().lower() != space["name"].lower():
        raise ServiceError(400, "The name doesn't match, so I deleted nothing.")
    execute(d.conn, "DELETE FROM desk.spaces WHERE id = %s", (space["id"],))


# ---------------------------------------------------------------------------- memory

def memories(d: Desk, *, q: str = "", kind: str = "", status: tuple = ("confirmed",)) -> list[dict]:
    where, params = [f"status IN ({', '.join(['%s'] * len(status))})"], list(status)
    if kind:
        where.append("kind = %s")
        params.append(kind)
    if q:
        where.append("(name || ' ' || body) ILIKE %s")
        params.append("%" + re.sub(r"([\\%_])", r"\\\1", q[:100]) + "%")
    return query(d.conn, f"""SELECT id, space_id, kind, name, body, status, source, valid_from, valid_to, replaced_by
                             FROM desk.memories WHERE {' AND '.join(where)} ORDER BY valid_from DESC LIMIT 300""", params)


def remember(d: Desk, space_id, *, kind: str, body: str, name: str = "", source: str = TOLD, proposed: bool = False) -> dict:
    if kind not in KINDS:
        raise ServiceError(400, "Choose what kind of thing this is.")
    name = _text(name, 120, "Whose name is it?" if kind in ("person", "company") else "")
    body = _text(body, 2000, "Tell me what to remember.")
    space = d.space(space_id)
    same = query_one(d.conn, """SELECT id, status FROM desk.memories WHERE space_id = %s AND kind = %s AND status <> 'replaced'
                                AND lower(body) = lower(%s) AND lower(name) = lower(%s)""", (space["id"], kind, body, name))
    if same:
        if not proposed and same["status"] == "proposed":
            confirm(d, same["id"])
        return same
    return query_one(d.conn, """INSERT INTO desk.memories (space_id, kind, name, body, status, source)
                                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                     (space["id"], kind, name, body, "proposed" if proposed else "confirmed", source))


def confirm(d: Desk, memory_id) -> None:
    _one(query_one(d.conn, "UPDATE desk.memories SET status = 'confirmed' WHERE id = %s AND status = 'proposed' RETURNING id",
                   (_id(memory_id),)))


def correct(d: Desk, memory_id, body: str) -> dict:
    """A new version; the old one is kept as history until the fact is deleted."""
    body = _text(body, 2000, "Tell me what to remember.")
    old = _one(query_one(d.conn, "SELECT * FROM desk.memories WHERE id = %s AND status <> 'replaced' FOR UPDATE", (_id(memory_id),)))
    if old["body"] == body:
        return old
    new = query_one(d.conn, """INSERT INTO desk.memories (space_id, kind, name, body, status, source)
                               VALUES (%s, %s, %s, %s, 'confirmed', 'You corrected me') RETURNING id""",
                    (old["space_id"], old["kind"], old["name"], body))
    execute(d.conn, "UPDATE desk.memories SET status = 'replaced', valid_to = now(), replaced_by = %s WHERE id = %s",
            (new["id"], old["id"]))
    return new


def forget(d: Desk, memory_id) -> None:
    """Deletes the fact and every earlier version of it."""
    _one(query_one(d.conn, "DELETE FROM desk.memories WHERE id = %s RETURNING id", (_id(memory_id),)))


# ---------------------------------------------------------------------------- promises

def promises(d: Desk, *, closed: bool = False) -> list[dict]:
    if closed:
        return query(d.conn, """SELECT * FROM desk.commitments WHERE status <> 'open' ORDER BY closed_at DESC LIMIT 30""")
    return query(d.conn, "SELECT * FROM desk.commitments WHERE status = 'open' ORDER BY due_on NULLS LAST, created_at LIMIT 300")


def promise(d: Desk, space_id, *, what: str, due_on: str | date | None = None, other: str = "", owed_by: str = "",
            source: str = TOLD) -> dict:
    if isinstance(due_on, str):
        try:
            due_on = date.fromisoformat(due_on) if due_on else None
        except ValueError:
            raise ServiceError(400, "I didn't understand that date.") from None
    return query_one(d.conn, """INSERT INTO desk.commitments (space_id, what, owed_by, other, due_on, source)
                                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                     (d.space(space_id)["id"], _text(what, 500, "Tell me what was promised."), _text(owed_by, 120),
                      _text(other, 120), due_on, source))


def close_promise(d: Desk, promise_id, status: str) -> None:
    if status not in ("done", "dropped", "open"):
        raise ServiceError(400, "I don't know how to do that.")
    _one(query_one(d.conn, """UPDATE desk.commitments SET status = %s, closed_at = CASE WHEN %s = 'open' THEN NULL ELSE now() END
                              WHERE id = %s RETURNING id""", (status, status, _id(promise_id))))


def delete_promise(d: Desk, promise_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.commitments WHERE id = %s RETURNING id", (_id(promise_id),)))


# ---------------------------------------------------------------------------- messages to other people

def content_key(recipient: str, subject: str, body: str) -> str:
    """Identifies one exact message: what is approved, and what must not go out twice."""
    parts = (recipient.strip().lower(), " ".join(subject.split()), body.replace("\r\n", "\n").strip())
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _message_fields(recipient: str, subject: str, body: str) -> tuple[str, str, str]:
    recipient = _text(recipient, 254)
    if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", recipient):
        raise ServiceError(400, "Enter one email address for the person it goes to.")
    return recipient, " ".join(_text(subject, 200, "Give it a subject.").split()), \
        _text(body, 8000, "Write the message first.").replace("\r\n", "\n")


def messages(d: Desk) -> list[dict]:
    """Newest first. An approval that has run out counts as waiting again."""
    execute(d.conn, """UPDATE desk.messages SET status = 'waiting', approved_key = NULL, approved_at = NULL, expires_at = NULL
                       WHERE status = 'approved' AND expires_at < now()""")
    return query(d.conn, """SELECT * FROM desk.messages ORDER BY array_position(ARRAY['approved','waiting','sent','rejected'], status),
                            created_at DESC LIMIT 100""")


def get_message(d: Desk, message_id) -> dict:
    return _one(query_one(d.conn, "SELECT * FROM desk.messages WHERE id = %s", (_id(message_id),)))


def _already(d: Desk, space_id, key: str, but=None) -> None:
    if query_one(d.conn, """SELECT 1 AS x FROM desk.messages WHERE space_id = %s AND content_key = %s AND status <> 'rejected'
                            AND (%s::uuid IS NULL OR id <> %s::uuid)""", (space_id, key, but, but)):
        raise ServiceError(409, "You already have this exact message for this person, so I didn't add it twice.")


def write_message(d: Desk, space_id, *, recipient: str, subject: str, body: str, by: str = "you") -> dict:
    recipient, subject, body = _message_fields(recipient, subject, body)
    space, key = d.space(space_id), content_key(recipient, subject, body)
    _already(d, space["id"], key)
    return query_one(d.conn, """INSERT INTO desk.messages (space_id, recipient, subject, body, first_body, drafted_by, content_key)
                                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                     (space["id"], recipient, subject, body, body, by, key))


def edit_message(d: Desk, message_id, *, recipient: str, subject: str, body: str) -> None:
    """Any change cancels the approval."""
    old = get_message(d, message_id)
    if old["status"] in ("sent", "rejected"):
        raise ServiceError(409, "That message is finished. Write a new one instead.")
    recipient, subject, body = _message_fields(recipient, subject, body)
    key = content_key(recipient, subject, body)
    if key == old["content_key"]:
        return
    _already(d, old["space_id"], key, old["id"])
    execute(d.conn, """UPDATE desk.messages SET recipient = %s, subject = %s, body = %s, content_key = %s, status = 'waiting',
                       approved_key = NULL, approved_at = NULL, expires_at = NULL WHERE id = %s""",
            (recipient, subject, body, key, old["id"]))


def approve(d: Desk, message_id, seen_key: str) -> None:
    """Approves exactly what the person was looking at."""
    old = _one(query_one(d.conn, "SELECT * FROM desk.messages WHERE id = %s FOR UPDATE", (_id(message_id),)))
    if old["status"] != "waiting" or old["content_key"] != seen_key:
        raise ServiceError(409, "The message changed since you opened it. Read it again, then approve it.")
    execute(d.conn, """UPDATE desk.messages SET status = 'approved', approved_key = content_key, approved_at = now(), expires_at = %s
                       WHERE id = %s""", (datetime.now(timezone.utc) + APPROVAL_LASTS, old["id"]))
    _learn_from_edits(d, old["space_id"])


def finish_message(d: Desk, message_id, status: str, touch: bool = True) -> None:
    """The person sent it from their own mail ("sent"), or doesn't want it ("rejected")."""
    sql = {"sent": "status = 'sent', sent_at = now() WHERE id = %s AND status = 'approved' AND expires_at >= now()",
           "rejected": "status = 'rejected' WHERE id = %s AND status IN ('waiting', 'approved')"}[status]
    if not query_one(d.conn, f"UPDATE desk.messages SET {sql} RETURNING id", (_id(message_id),)):
        raise ServiceError(409, "Approve the message first." if status == "sent" else "That message is already finished.")
    if status == "sent" and touch:
        wrote_to(d, message_id)


def wrote_to(d: Desk, message_id) -> None:
    """Writing to someone counts as contact."""
    execute(d.conn, """INSERT INTO desk.touches (space_id, contact_id, on_day, note)
                       SELECT c.space_id, c.id, current_date, 'You wrote: ' || m.subject FROM desk.messages m
                       JOIN desk.contacts c ON c.space_id = m.space_id AND lower(c.email) = lower(m.recipient) WHERE m.id = %s""",
            (_id(message_id),))


def _learn_from_edits(d: Desk, space_id) -> None:
    """After three of the assistant's drafts were cut by a third or more, ask whether shorter is a preference."""
    cut = query_one(d.conn, """SELECT count(*) AS n FROM desk.messages WHERE space_id = %s AND drafted_by = 'ai'
                               AND status IN ('approved', 'sent') AND length(body) < 0.67 * length(first_body)""", (space_id,))["n"]
    known = query_one(d.conn, "SELECT 1 AS x FROM desk.memories WHERE space_id = %s AND body = %s", (space_id, SHORTER))
    if cut >= 3 and not known:
        remember(d, space_id, kind="preference", body=SHORTER, source=f"You shortened {cut} of my drafts", proposed=True)


SHORTER = "Keep messages short"

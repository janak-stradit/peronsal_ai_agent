"""People, roles and the approval screen's rules. Nothing goes out without a yes to its exact content."""
from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pg8000.dbapi

from personal_ai.db import execute, query, query_one
from personal_ai.web import security

ROLES = {"ceo": "CEO", "chief": "Chief of Staff", "leader": "Leader"}
KINDS = {"email": "Email", "meeting": "Meeting", "post": "Post"}
APPROVAL_LASTS = timedelta(hours=24)
MAIL = r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+"


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def now() -> datetime:
    return datetime.now(timezone.utc)


def log(conn, who: dict | str, what: str, action_id=None) -> None:
    """Who did what. Never the title or text of an action: the Chief of Staff reads this, and some are private."""
    name = who if isinstance(who, str) else f"{who['name']} ({ROLES[who['role']]})"
    execute(conn, "INSERT INTO activity (who, what, action_id) VALUES (%s, %s, %s)", (name, what, action_id))


def _id(value) -> str:
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", str(value).lower()):
        raise Refused(404, "I can't find that.")
    return str(value)


def _text(value, size: int, missing: str = "") -> str:
    text = str(value or "").replace("\x00", "").replace("\r\n", "\n").strip()
    if missing and not text:
        raise Refused(400, missing)
    if len(text) > size:
        raise Refused(400, f"That's too long. Keep it under {size} characters.")
    return text


# ---------------------------------------------------------------- signing in

def sign_in(conn, email: str, password: str, hours: int) -> tuple[str | None, str]:
    """(cookie, "") or (None, why not). Doesn't raise, so that the failed try is saved."""
    email = security.normalize_email(email)[:254]
    tries = query_one(conn, "SELECT count(*) AS n FROM activity WHERE who = %s AND what = 'Wrong password' AND at > now() - interval '15 minutes'", (email,))["n"]
    if tries >= 5:
        return None, "Too many tries. Wait 15 minutes, then try again."
    p = query_one(conn, "SELECT * FROM people WHERE lower(email) = %s", (email,))
    right = security.verify_password(password, (p or {}).get("password_hash") or security.DUMMY_HASH)
    if not (p and p["password_hash"] and p["active"] and right):
        log(conn, email, "Wrong password")
        return None, "That email and password don't match."
    log(conn, p, "Signed in")
    return _token(conn, p["id"], "session", timedelta(hours=hours)), ""


def _token(conn, person_id, purpose: str, lasts: timedelta) -> str:
    raw, hashed = security.new_token()
    execute(conn, "DELETE FROM tokens WHERE expires_at < now()")
    execute(conn, "INSERT INTO tokens (token_hash, person_id, purpose, expires_at) VALUES (%s, %s, %s, %s)", (hashed, person_id, purpose, now() + lasts))
    return raw


def holder(conn, raw: str | None, purpose: str = "session") -> dict | None:
    return raw and query_one(conn, """SELECT p.* FROM tokens t JOIN people p ON p.id = t.person_id
                                      WHERE t.token_hash = %s AND t.purpose = %s AND t.expires_at > now() AND p.active""", (security.token_hash(raw), purpose)) or None


def sign_out(conn, raw: str | None) -> None:
    execute(conn, "DELETE FROM tokens WHERE token_hash = %s", (security.token_hash(raw or ""),))


def set_password(conn, raw: str, password: str, again: str) -> None:
    p = holder(conn, raw, "password")
    if not p:
        raise Refused(400, "This link no longer works. Ask the CEO for a new one.")
    problem = security.password_problem(password, email=p["email"]) or ("The two passwords are different." if password != again else None)
    if problem:
        raise Refused(400, problem)
    execute(conn, "UPDATE people SET password_hash = %s WHERE id = %s", (security.hash_password(password), p["id"]))
    execute(conn, "DELETE FROM tokens WHERE person_id = %s", (p["id"],))   # every other sign-in ends too
    log(conn, p, "Set a password")


# ---------------------------------------------------------------- people and rules: the CEO's

def only_ceo(me: dict) -> None:
    if me["role"] != "ceo":
        raise Refused(403, "Only the CEO can do that.")


def people(conn) -> list[dict]:
    return query(conn, """SELECT id, name, email, role, team, active, password_hash IS NOT NULL AS ready FROM people
                          ORDER BY active DESC, array_position(ARRAY['ceo','chief','leader'], role), lower(name)""")


def add_person(conn, me: dict | None, *, name: str, email: str, role: str, team: str = "") -> str:
    """Returns the code of a one-time link, with which they set their password."""
    if me:
        only_ceo(me)
    name, team, email = _text(name, 100, "Enter their name."), _text(team, 100), security.normalize_email(email)
    if role not in ROLES or not security.valid_email(email):
        raise Refused(400, "Enter a work email and pick a role.")
    if query_one(conn, "SELECT 1 AS x FROM people WHERE lower(email) = %s", (email,)):
        raise Refused(409, "Someone with that email is already here.")
    new = query_one(conn, "INSERT INTO people (name, email, role, team) VALUES (%s, %s, %s, %s) RETURNING id", (name, email, role, team))
    log(conn, me or "Setup", f"Added {name} as {ROLES[role]}")
    return _token(conn, new["id"], "password", timedelta(days=3))


def _other(conn, me: dict, person_id) -> dict:
    only_ceo(me)
    p = query_one(conn, "SELECT * FROM people WHERE id = %s", (_id(person_id),))
    if not p:
        raise Refused(404, "I can't find that person.")
    if str(p["id"]) == str(me["id"]):
        raise Refused(400, "You can't change your own access.")   # so there is always a CEO who can get in
    return p


def change_person(conn, me: dict, person_id, *, role: str, active: bool) -> None:
    p = _other(conn, me, person_id)
    if role not in ROLES:
        raise Refused(400, "Pick a role.")
    execute(conn, "UPDATE people SET role = %s, active = %s WHERE id = %s", (role, active, p["id"]))
    if not active:
        execute(conn, "DELETE FROM tokens WHERE person_id = %s", (p["id"],))
    log(conn, me, f"{p['name']}: {ROLES[role]}, access {'on' if active else 'off'}")


def new_link(conn, me: dict, person_id) -> str:
    p = _other(conn, me, person_id)
    log(conn, me, f"Made a password link for {p['name']}")
    return _token(conn, p["id"], "password", timedelta(days=3))


def rules(conn) -> dict:
    return query_one(conn, "SELECT stopped, chief_kinds, chief_inbox FROM rules")


def set_rules(conn, me: dict, *, chief_kinds: list[str], chief_inbox: bool = False) -> None:
    only_ceo(me)
    kinds = [k for k in KINDS if k in chief_kinds]
    execute(conn, "UPDATE rules SET chief_kinds = %s, chief_inbox = %s", (kinds, chief_inbox))
    log(conn, me, "The Chief of Staff may approve: " + (", ".join(KINDS[k].lower() for k in kinds) or "nothing") + f"; sees the CEO's inbox and brief: {'yes' if chief_inbox else 'no'}")


def set_stopped(conn, me: dict, stopped: bool) -> None:
    """Anyone trusted to approve may stop everything; only the CEO starts it again."""
    if me["role"] == "leader" or (not stopped and me["role"] != "ceo"):
        raise Refused(403, "Only the CEO can do that.")
    execute(conn, "UPDATE rules SET stopped = %s", (stopped,))
    log(conn, me, "Stopped everything" if stopped else "Started everything again")


# ---------------------------------------------------------------- actions

@contextmanager
def scope(conn, me: dict):
    """Inside it PostgreSQL shows only the actions this person may see. Write to the log after it, never inside."""
    query(conn, "SELECT set_config('app.person', %s, true), set_config('app.role', %s, true)", (str(me["id"]), me["role"]))
    execute(conn, "SET LOCAL ROLE stradit_staff_scope")
    try:
        yield
    finally:
        try:
            execute(conn, "RESET ROLE")
            query(conn, "SELECT set_config('app.person', '', true), set_config('app.role', '', true)")
        except pg8000.dbapi.DatabaseError:
            pass   # the transaction already failed; its rollback resets the role


def may_approve(me: dict, action: dict, chief_kinds: list[str]) -> bool:
    return me["role"] == "ceo" or (me["role"] == "chief" and not action["private"] and action["kind"] in chief_kinds)


def content_key(f: dict) -> str:
    return hashlib.sha256("\x1f".join((f["kind"], f["to_whom"].lower(), f["happens_at"], f["title"], f["body"])).encode()).hexdigest()


def _fields(kind: str, to_whom: str, happens_at: str, title: str, body: str) -> dict:
    if kind not in KINDS:
        raise Refused(400, "Pick what it is.")
    to_whom, happens_at = _text(to_whom, 1000, "Say who or where it goes to."), ""
    if kind != "post":
        list_ = [t for t in re.split(r"[\s,;]+", to_whom) if t]
        if not all(re.fullmatch(MAIL, t) for t in list_):
            raise Refused(400, "Enter email addresses, with commas between them.")
        to_whom = ", ".join(dict.fromkeys(t.lower() for t in list_))
    return {"kind": kind, "to_whom": to_whom, "happens_at": happens_at, "title": " ".join(_text(title, 200, "Give it a title.").split()), "body": _text(body, 20000, "Write the text first.")}


def _when(f: dict, happens_at: str) -> dict:
    if f["kind"] == "meeting":
        try:
            f["happens_at"] = datetime.strptime(str(happens_at)[:16], "%Y-%m-%dT%H:%M").strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            raise Refused(400, "Pick a day and time for the meeting.") from None
    f["content_key"] = content_key(f)
    return f


def _once(conn, key: str, but=None) -> None:
    if query_one(conn, "SELECT 1 AS x FROM actions WHERE content_key = %s AND status <> 'rejected' AND id::text <> %s", (key, str(but or ""))):
        raise Refused(409, "This exact one is already on the list.")


def prepare(conn, me: dict, *, kind: str, to_whom: str, title: str, body: str, happens_at: str = "", private: bool = False, mail_id=None) -> str:
    f = _when(_fields(kind, to_whom, "", title, body), happens_at)
    _once(conn, f["content_key"])
    with scope(conn, me):
        new = query_one(conn, """INSERT INTO actions (kind, to_whom, happens_at, title, body, private, prepared_by, content_key, mail_id)
                                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (f["kind"], f["to_whom"], f["happens_at"], f["title"], f["body"], private, me["id"], f["content_key"], mail_id))["id"]
    log(conn, me, f"Prepared: {KINDS[kind].lower()}", new)
    return str(new)


def actions(conn, me: dict) -> list[dict]:
    with scope(conn, me):
        return query(conn, """SELECT a.*, p.name AS by_name FROM actions a JOIN people p ON p.id = a.prepared_by
                              ORDER BY array_position(ARRAY['waiting','sending','failed','approved','done','rejected'], a.status), a.created_at DESC LIMIT 200""")


def action(conn, me: dict, action_id, lock: bool = False) -> dict:
    with scope(conn, me):
        a = query_one(conn, "SELECT a.*, p.name AS by_name, q.name AS yes_name FROM actions a JOIN people p ON p.id = a.prepared_by LEFT JOIN people q ON q.id = a.approved_by WHERE a.id = %s"
                      + (" FOR UPDATE OF a" if lock else ""), (_id(action_id),))
    if not a:
        raise Refused(404, "I can't find that.")
    return a


def edit(conn, me: dict, action_id, *, to_whom: str, title: str, body: str, happens_at: str = "") -> None:
    """Any change needs a new yes."""
    a = action(conn, me, action_id, lock=True)
    if a["status"] not in ("waiting", "failed"):
        raise Refused(409, "This one is finished. Prepare a new one instead.")
    f = _when(_fields(a["kind"], to_whom, "", title, body), happens_at)
    if f["content_key"] == a["content_key"]:
        return
    _once(conn, f["content_key"], a["id"])
    with scope(conn, me):
        execute(conn, """UPDATE actions SET to_whom = %s, happens_at = %s, title = %s, body = %s, content_key = %s, status = 'waiting', approved_key = NULL,
                         approved_by = NULL, approved_at = NULL, note = '' WHERE id = %s""", (f["to_whom"], f["happens_at"], f["title"], f["body"], f["content_key"], a["id"]))
    log(conn, me, f"Changed: {KINDS[a['kind']].lower()}", a["id"])


def _deciding(conn, me: dict, action_id) -> tuple[dict, dict]:
    r, a = rules(conn), action(conn, me, action_id, lock=True)
    if not may_approve(me, a, r["chief_kinds"]):
        raise Refused(403, "This one needs the CEO's yes.")
    return r, a


def approve(conn, me: dict, action_id, seen_key: str) -> None:
    """A yes to exactly what was on the screen."""
    r, a = _deciding(conn, me, action_id)
    if r["stopped"]:
        raise Refused(409, "Everything is stopped. The CEO can start it again.")
    if a["status"] not in ("waiting", "failed") or a["content_key"] != seen_key:
        raise Refused(409, "It changed since you opened it. Read it again, then decide.")
    with scope(conn, me):
        execute(conn, "UPDATE actions SET status = 'approved', approved_key = content_key, approved_by = %s, approved_at = now(), note = '' WHERE id = %s", (me["id"], a["id"]))
    log(conn, me, f"Approved: {KINDS[a['kind']].lower()}", a["id"])


def reject(conn, me: dict, action_id, note: str = "") -> None:
    a = action(conn, me, action_id, lock=True)
    if str(a["prepared_by"]) != str(me["id"]):
        _deciding(conn, me, action_id)
    if a["status"] not in ("waiting", "approved", "failed"):
        raise Refused(409, "This one is already finished.")
    with scope(conn, me):
        execute(conn, "UPDATE actions SET status = 'rejected', note = %s WHERE id = %s", (_text(note, 500), a["id"]))
    log(conn, me, f"Turned down: {KINDS[a['kind']].lower()}", a["id"])


def carry_out(tx, me: dict, action_id, sender) -> None:
    """Send one approved action, at most once. `tx` opens a transaction that is saved at its end.

    It is marked 'sending' and saved before the sender is called. If the server stops in between, it stays 'sending'
    and a person has to check: sending it again by itself could send it twice.
    """
    with tx() as conn:
        if rules(conn)["stopped"]:
            raise Refused(409, "Everything is stopped. The CEO can start it again.")
        a = action(conn, me, action_id, lock=True)
        if a["status"] != "approved" or a["approved_key"] != content_key(a) or a["approved_at"] < now() - APPROVAL_LASTS:
            raise Refused(409, "This needs a fresh yes first.")
        with scope(conn, me):
            execute(conn, "UPDATE actions SET status = 'sending' WHERE id = %s", (a["id"],))
    try:
        status, note = "done", str(sender(a))[:500]
    except Exception as e:  # noqa: BLE001 - whatever went wrong, it is shown and can be approved again
        status, note = "failed", f"It didn't go out ({type(e).__name__}). Approve it again to retry."
    with tx() as conn:
        with scope(conn, me):
            execute(conn, "UPDATE actions SET status = %s, note = %s WHERE id = %s AND status = 'sending'", (status, note, a["id"]))
            if status == "done" and a["mail_id"]:
                execute(conn, "UPDATE mails SET done_at = now(), unread = false WHERE id = %s", (a["mail_id"],))
        log(conn, "Assistant", f"{'Carried out' if status == 'done' else 'Could not carry out'}: {KINDS[a['kind']].lower()}", a["id"])


def practice(action: dict) -> str:
    """Stands in for Microsoft 365 until it is connected."""
    return "Practice only: nothing was really sent."


def activity(conn, me: dict) -> list[dict]:
    if me["role"] == "leader":
        raise Refused(403, "Only the CEO and the Chief of Staff can see this.")
    return query(conn, "SELECT at, who, what FROM activity ORDER BY id DESC LIMIT 200")

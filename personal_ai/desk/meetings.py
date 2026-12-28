"""Meetings, from a transcript the person pastes or uploads: talk-time, promises, decisions, objections and coaching.

Talk-time and a first list of promises come from rules. With AI allowed, the model reads it too; whatever it reports must
quote words that are really in the transcript, or it is thrown away. Everything found is a proposal until the person keeps it.
"""
from __future__ import annotations

import re
from datetime import date

from ..db import as_json, execute, query, query_one
from ..web.services import ServiceError
from .store import Desk, _id, _one, _text

MAX_CHARS = 200_000
CATEGORIES = ("price", "timing", "trust", "current provider", "need", "risk", "other")
TIME = r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,]\d+)?"
WORDS_PER_SECOND = 2.5


def _seconds(h, m, s) -> int:
    return int(h or 0) * 3600 + int(m) * 60 + int(s)


def parse(text: str) -> list[dict]:
    """[{who, text, start, end}] from Zoom or Teams captions (.vtt), or lines such as "[00:01:10] Dana: Hello"."""
    out: list[dict] = []
    span = (None, None)
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        cue = re.match(rf"{TIME}\s*-->\s*{TIME}", line)
        if cue:
            g = cue.groups()
            span = (_seconds(*g[:3]), _seconds(*g[3:]))
            continue
        if not line or line == "WEBVTT" or line.isdigit() or line.startswith("NOTE"):
            continue
        tag = re.match(r"<v\s+([^>]+)>(.*?)(?:</v>)?$", line)
        named = tag or re.match(rf"(?:[\[(]?{TIME}[\])]?\s*[-–]?\s*)?([^\W\d_][\w .'’()-]{{0,50}}?)\s*(?:[\[(]{TIME}[\])])?\s*:\s+(.+)$", line)
        if tag:
            who, said, start = tag[1], tag[2], span[0]
        elif named:
            g = named.groups()
            who, said = g[3], g[7]
            stamp = g[:3] if g[1] else g[4:7] if g[5] else None
            start = _seconds(*stamp) if stamp else span[0]
        elif out:
            out[-1]["text"] += " " + line
            if span[1] is not None:
                out[-1]["end"] = span[1]
            continue
        else:
            continue
        out.append({"who": who.strip(), "text": said.strip(), "start": start, "end": span[1] if start == span[0] else None})
    for a, b in zip(out, out[1:]):  # only start times: a turn lasts until the next one, but no longer than its words need
        if a["end"] is None and a["start"] is not None and b["start"] is not None:
            a["end"] = min(b["start"], a["start"] + int(len(a["text"].split()) / 1.5) + 2)
    return out


def talk_time(turns: list[dict]) -> dict:
    """Share of the talking for each speaker. Measured when there are times, else estimated from the number of words."""
    timed = bool(turns) and all(t["start"] is not None and t["end"] is not None and t["end"] >= t["start"] for t in turns[:-1])
    total: dict[str, dict] = {}
    for t in turns:
        words = len(t["text"].split())
        secs = t["end"] - t["start"] if timed and t["end"] is not None else words / WORDS_PER_SECOND
        s = total.setdefault(t["who"], {"who": t["who"], "seconds": 0.0, "words": 0, "turns": 0, "longest": 0.0, "questions": 0})
        s["seconds"] += secs
        s["words"] += words
        s["turns"] += 1
        s["longest"] = max(s["longest"], secs)
        s["questions"] += t["text"].count("?")
    whole = sum(s["seconds"] for s in total.values()) or 1
    people = [{**s, "seconds": round(s["seconds"]), "longest": round(s["longest"]), "share": round(100 * s["seconds"] / whole)} for s in total.values()]
    return {"timed": timed, "people": sorted(people, key=lambda s: -s["seconds"])}


_WILL = re.compile(r"\b(I'll|I will|I can|we'll|we will|let me)\s+(?!be\b|have to\b|see\b|say\b|just say\b|think\b)((?:\w[\w'’-]*\W+){2,}\w+)", re.I)
_VERB = re.compile(r"\b(send|share|email|call|write|draft|prepare|review|check|book|schedule|set up|follow up|get back|introduce|update|finish|deliver|bring|find|ask|confirm|sign|pay)\b", re.I)


def promises_in(turns: list[dict], my_name: str) -> list[dict]:
    """"I'll send you the draft by Friday." Simple, and it misses some: the person can add more."""
    out = []
    for t in turns:
        for sentence in re.split(r"(?<=[.!?])\s+", t["text"]):
            m = _WILL.search(sentence.replace("’", "'"))
            if m and _VERB.search(m[2]) and "?" not in sentence:
                what = m[2].strip(" .,!")
                out.append({"what": what[:1].upper() + what[1:300], "who": "" if t["who"].lower() == my_name.lower() else t["who"],
                            "to": "", "due": "", "quote": sentence.strip()[:400]})
    return out[:30]


SYSTEM = """You read a meeting transcript and pull out what matters, for {me}. Report only what was really said.
Each item needs a quote: the exact words from the transcript, copied without any change, at most 30 words.
- promises: things someone said they would do. who: the speaker's name. to: whom they promised it, or "". due: YYYY-MM-DD if a day was \
said (the meeting was on {day}), or "".
- decisions: what was agreed.
- objections: doubts or reasons against, from the other side. response: how {me} answered, or "".
- coaching: at most four points on how {me} came across (clarity, brevity, tone, impact), score 1 to 10, with one practical tip each. \
Leave it empty if {me} hardly speaks.
Leave a list empty rather than guess."""


def _list(**fields) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}}


_S = {"type": "string"}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["promises", "decisions", "objections", "coaching"], "properties": {
    "promises": _list(what=_S, who=_S, to=_S, due=_S, quote=_S), "decisions": _list(what=_S, quote=_S),
    "objections": _list(objection=_S, category={"type": "string", "enum": list(CATEGORIES)}, response=_S, quote=_S),
    "coaching": _list(area=_S, score={"type": "integer"}, tip=_S, quote=_S)}}


def _flat(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower().replace("’", "").replace("'", "")))


def checked(found: dict, turns: list[dict], my_name: str) -> dict:
    """Keep only items whose quote is really in the transcript."""
    said = _flat(" ".join(t["text"] for t in turns))
    names = {t["who"].lower() for t in turns}
    out: dict = {}
    for key in ("promises", "decisions", "objections", "coaching"):
        out[key] = []
        for item in (found.get(key) or [])[:30]:
            quote = _flat(str(item.get("quote", "")))
            if len(quote.split()) < 3 or f" {quote} " not in f" {said} ":
                continue
            item = {k: v if isinstance(v, int) else str(v).strip()[:500] for k, v in item.items()}
            if key == "promises":
                if item["who"].lower() == my_name.lower():
                    item["who"] = ""
                elif item["who"].lower() not in names:
                    continue
                try:
                    item["due"] = date.fromisoformat(item["due"]).isoformat() if item["due"] else ""
                except ValueError:
                    item["due"] = ""
            if key == "coaching" and not 1 <= item["score"] <= 10:
                continue
            out[key].append(item)
    return out


def speakers(text: str) -> list[str]:
    return list(dict.fromkeys(t["who"] for t in parse(text)))


def add(d: Desk, space_id, *, title: str, held_on: str, my_name: str, text: str, consent: bool) -> dict:
    if not consent:
        raise ServiceError(400, "I can only take a transcript when everyone in the meeting agreed to it being recorded.")
    try:
        day = date.fromisoformat(held_on or "")
    except ValueError:
        raise ServiceError(400, "When was the meeting?") from None
    text = _text(text, MAX_CHARS, "Paste the transcript, or choose a file.")
    turns = parse(text)
    if len(turns) < 2:
        raise ServiceError(400, "I can't tell who is speaking. Each line should start with a name, like “Dana: Hello”.")
    names = {t["who"].lower(): t["who"] for t in turns}
    me = names.get(my_name.strip().lower()) or next((n for low, n in names.items() if my_name.strip() and low.split()[0] == my_name.strip().lower().split()[0]), "")
    if not me:
        raise ServiceError(400, "Which speaker are you? I found: " + ", ".join(list(names.values())[:10]) + ".")
    return query_one(d.conn, """INSERT INTO desk.meetings (space_id, title, held_on, consent, my_name, transcript, stats, found)
                                VALUES (%s, %s, %s, true, %s, %s, %s::jsonb, %s::jsonb) RETURNING id""",
                     (d.space(space_id)["id"], _text(title, 200, "Give the meeting a name."), day, me, text, as_json(talk_time(turns)),
                      as_json({"by": "rules", "promises": promises_in(turns, me)})))


def everything(d: Desk) -> list[dict]:
    return query(d.conn, "SELECT id, space_id, title, held_on, stats, found, my_name FROM desk.meetings ORDER BY held_on DESC, created_at DESC LIMIT 200")


def get(d: Desk, meeting_id) -> dict:
    return _one(query_one(d.conn, "SELECT * FROM desk.meetings WHERE id = %s", (_id(meeting_id),)))


def save_found(d: Desk, meeting_id, found: dict) -> None:
    """The model's results replace the rules' proposals; what was already kept or dropped stays settled."""
    m = get(d, meeting_id)
    settled = [p for p in m["found"].get("promises", []) + m["found"].get("decisions", []) if p.get("state")]
    done = {_flat(p["quote"]) for p in settled}
    for key in ("promises", "decisions"):
        found[key] = [p for p in m["found"].get(key, []) if p.get("state")] + [p for p in found[key] if _flat(p["quote"]) not in done]
    execute(d.conn, "UPDATE desk.meetings SET found = %s::jsonb WHERE id = %s", (as_json({**found, "by": "ai"}), m["id"]))
    execute(d.conn, "DELETE FROM desk.objections WHERE meeting_id = %s AND worked IS NULL", (m["id"],))
    for o in found["objections"]:
        execute(d.conn, """INSERT INTO desk.objections (space_id, meeting_id, category, objection, quote, response) VALUES (%s, %s, %s, %s, %s, %s)""",
                (m["space_id"], m["id"], o["category"], o["objection"], o["quote"], o["response"]))


def settle(d: Desk, meeting_id, key: str, n: int, keep: bool) -> None:
    """Keep a proposal (as a promise or a remembered decision) or drop it. Once each."""
    from . import store
    m = _one(query_one(d.conn, "SELECT * FROM desk.meetings WHERE id = %s FOR UPDATE", (_id(meeting_id),)))
    items = m["found"].get(key) if key in ("promises", "decisions") else None
    if not items or not 0 <= n < len(items) or items[n].get("state"):
        raise ServiceError(409, "That one is already settled.")
    item, source = items[n], f"{m['title']}, {m['held_on'].day} {m['held_on']:%B}"
    if keep and key == "promises":
        store.promise(d, m["space_id"], what=item["what"], owed_by=item["who"], other=item["to"], due_on=item["due"] or None, source=source)
    elif keep:
        store.remember(d, m["space_id"], kind="decision", body=item["what"], source=source)
    item["state"] = "kept" if keep else "dropped"
    execute(d.conn, "UPDATE desk.meetings SET found = %s::jsonb WHERE id = %s", (as_json(m["found"]), m["id"]))


def delete(d: Desk, meeting_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.meetings WHERE id = %s RETURNING id", (_id(meeting_id),)))


def objections(d: Desk) -> list[dict]:
    return query(d.conn, """SELECT o.*, m.title AS meeting, m.held_on FROM desk.objections o JOIN desk.meetings m ON m.id = o.meeting_id
                            ORDER BY o.category, o.worked DESC NULLS LAST, m.held_on DESC LIMIT 300""")


def mark_objection(d: Desk, objection_id, response: str, worked: str) -> None:
    _one(query_one(d.conn, "UPDATE desk.objections SET response = %s, worked = %s WHERE id = %s RETURNING id",
                   (_text(response, 1000), {"yes": True, "no": False}.get(worked), _id(objection_id))))


def patterns(d: Desk) -> list[dict]:
    """The same kind of objection in three meetings or more in 90 days."""
    return query(d.conn, """SELECT o.space_id, o.category, count(DISTINCT o.meeting_id) AS n, (array_agg(o.quote ORDER BY m.held_on DESC))[1] AS quote
                            FROM desk.objections o JOIN desk.meetings m ON m.id = o.meeting_id
                            WHERE m.held_on > current_date - 90 AND o.category <> 'other'
                            GROUP BY o.space_id, o.category HAVING count(DISTINCT o.meeting_id) >= 3""")


def forget_transcripts(conn) -> None:
    """After 90 days only the results stay. Runs from the scheduler, one person at a time; commits after each."""
    from . import store
    for u in query(conn, "SELECT DISTINCT id FROM core.users"):
        with store.scope(conn, u["id"]):
            execute(conn, "UPDATE desk.meetings SET transcript = NULL WHERE transcript IS NOT NULL AND delete_on < current_date")
        conn.commit()

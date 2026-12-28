"""The weekly review: what I learned, and three numbers that show whether I'm getting more useful."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from ..db import query, query_one
from . import attention, store
from .store import Desk


def _share(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


def numbers(d: Desk, days: int = 30, before: int = 0) -> dict:
    """Percentages over a period that ended `before` days ago; None where there is nothing to measure yet."""
    end = datetime.now(timezone.utc) - timedelta(days=before)
    span = (end - timedelta(days=days), end)
    drafts = query(d.conn, """SELECT first_body, body FROM desk.messages WHERE drafted_by = 'ai' AND status IN ('approved', 'sent')
                              AND created_at BETWEEN %s AND %s LIMIT 200""", span)
    changed = [1 - SequenceMatcher(None, m["first_body"], m["body"], autojunk=False).ratio() for m in drafts]
    said = {r["state"]: r["n"] for r in query(d.conn, """SELECT state, count(*) AS n FROM desk.signal_state
                                WHERE state IN ('useful', 'dismissed') AND updated_at BETWEEN %s AND %s GROUP BY state""", span)}
    facts = query_one(d.conn, """SELECT count(*) AS n, count(*) FILTER (WHERE status = 'replaced') AS wrong FROM desk.memories
                                 WHERE valid_from BETWEEN %s AND %s""", span)
    return {"edited": round(100 * sum(changed) / len(changed)) if changed else None, "drafts": len(changed),
            "useful": _share(said.get("useful", 0), sum(said.values())), "alerts": sum(said.values()),
            "corrected": _share(facts["wrong"], facts["n"]), "facts": facts["n"]}


def week(d: Desk) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=7)
    rows = [m for m in store.memories(d, status=("confirmed", "proposed")) if m["valid_from"] >= since]
    kept = query_one(d.conn, "SELECT count(*) AS n FROM desk.commitments WHERE status = 'done' AND owed_by = '' AND closed_at >= %s", (since,))["n"]
    return {"check": [m for m in rows if m["status"] == "proposed"], "learned": [m for m in rows if m["status"] == "confirmed"],
            "kept": kept, "open": sum(not p["owed_by"] for p in store.promises(d)), "now": numbers(d), "before": numbers(d, before=30),
            "lowered": [attention.KINDS[k] for k in sorted(attention.quiet_kinds(d))]}

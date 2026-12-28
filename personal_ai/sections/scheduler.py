"""Runs due sections. Safe with several server processes: each due section is claimed with
FOR UPDATE SKIP LOCKED and its next_run_at is moved forward in the same transaction, so it runs once.

A section whose time passed while the server was down runs once when the server comes back.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Callable

from ..db import execute, query
from ..web import accounts as acc
from . import gateway, ops
from .runner import SYSTEM_ACTOR, run_section
from .service import Deps, next_run

log = logging.getLogger("personal_ai.scheduler")
POLL_SECONDS = 30
BATCH = 10


def claim_due(conn) -> list[dict]:
    """Claim due sections, move their next run forward and create their runs. Commits."""
    rows = query(conn, """
        SELECT s.id, s.user_id, s.schedule_time, s.schedule_days, coalesce(s.next_run_at <= now(), false) AS due, u.timezone, u.email
        FROM core.sections s JOIN core.users u ON u.id = s.user_id
        WHERE s.active AND u.status = 'active' AND (s.next_run_at <= now() OR s.retry_at <= now())
        ORDER BY least(s.next_run_at, s.retry_at) LIMIT %s
        FOR UPDATE OF s SKIP LOCKED""", (BATCH,))
    claimed = []
    now = datetime.now(timezone.utc)
    for r in rows:
        first = None
        if r["due"]:
            execute(conn, "UPDATE core.sections SET next_run_at = %s, retry_at = NULL, retry_count = 0 WHERE id = %s",
                    (next_run(now, r["schedule_time"], list(r["schedule_days"]), r["timezone"]), r["id"]))
        else:  # another try of a scheduled run that failed
            execute(conn, "UPDATE core.sections SET retry_at = NULL WHERE id = %s", (r["id"],))
            first = (query(conn, """SELECT coalesce(retry_of, id) AS id FROM core.section_runs WHERE section_id = %s
                                    AND trigger = 'schedule' ORDER BY started_at DESC LIMIT 1""", (r["id"],)) or [{"id": None}])[0]["id"]
        busy = query(conn, """SELECT 1 FROM core.section_runs WHERE section_id = %s AND status = 'running'
                              AND started_at > now() - interval '15 minutes'""", (r["id"],))
        if busy:
            continue
        run = query(conn, """INSERT INTO core.section_runs (section_id, user_id, trigger, retry_of) VALUES (%s, %s, 'schedule', %s)
                             RETURNING id""", (r["id"], r["user_id"], first))[0]
        acc.log_activity(conn, "section_run_started", user={"id": r["user_id"], "email": r["email"]},
                         actor=SYSTEM_ACTOR, target_type="section", target_id=r["id"],
                         details={"trigger": "schedule", "run_id": str(run["id"])})
        claimed.append({"section_id": r["id"], "run_id": run["id"]})
    conn.commit()
    return claimed


def run_due(connect: Callable, deps: Deps) -> int:
    """One scheduler pass. Returns how many sections ran."""
    conn = connect()
    try:
        if ops.is_stopped(conn):
            return 0
        claimed, final = claim_due(conn), []
        for c in claimed:
            try:
                done = run_section(conn, deps, c["run_id"])
                if done["status"] == "failed" and ops.plan_retry(conn, c["section_id"]):
                    conn.commit()
                    continue  # say nothing yet: it may still work
            except Exception:
                log.exception("scheduled run %s crashed", c["run_id"])
                conn.rollback()
            final.append(c["run_id"])
        try:
            from ..web.push import tell_finished
            tell_finished(conn, deps, final)
            from ..desk.attention import nudge
            nudge(conn, deps)
            from ..web.quiet import tidy
            tidy(conn)
            from ..desk.meetings import forget_transcripts
            forget_transcripts(conn)
        except Exception:  # a notification must never stop the schedule
            log.exception("notifications failed")
            conn.rollback()
        # Runs left "running" by a crash or restart: mark them failed so the section can run again.
        for r in query(conn, """UPDATE core.section_runs SET status = 'failed', finished_at = now(),
                                       error = 'Interrupted (server stopped or crashed during the run).'
                                WHERE status = 'running' AND started_at < now() - interval '30 minutes'
                                RETURNING section_id, trigger"""):
            if r["trigger"] == "schedule":
                ops.plan_retry(conn, r["section_id"])
        gateway.purge_cache(conn)
        conn.commit()
        return len(claimed)
    finally:
        conn.close()


def read_calendars(connect: Callable, deps: Deps) -> None:
    from ..desk.agenda import refresh_all
    conn = connect()
    try:
        stopped = ops.is_stopped(conn)
    finally:
        conn.close()
    if not stopped:
        refresh_all(connect, deps)


class Scheduler:
    def __init__(self, connect: Callable, deps: Deps, poll_seconds: int = POLL_SECONDS):
        self.connect, self.deps, self.poll = connect, deps, poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="section-scheduler", daemon=True)
        self._thread.start()
        log.info("section scheduler started (every %s s)", self.poll)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _beat(self) -> None:
        conn = self.connect()
        try:
            ops.heartbeat(conn)
            conn.commit()
        finally:
            conn.close()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._beat()
                n = run_due(self.connect, self.deps)
                if n:
                    log.info("ran %s scheduled section(s)", n)
                read_calendars(self.connect, self.deps)
            except Exception:
                log.exception("scheduler pass failed")
            self._stop.wait(self.poll)

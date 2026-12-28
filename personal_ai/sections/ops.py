"""Keeping things running: the stop switch, automatic retries, one email per run, and the scheduler's sign of life."""
from __future__ import annotations

import smtplib
import socket
from datetime import datetime

from ..db import execute, query_one

RETRY_MINUTES = (1, 5, 15)
STOPPED = "Everything is stopped for now. An admin can start it again."


class AlreadyEmailed(Exception):
    """This run's email went out earlier, or may have: it is not sent again."""

    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


def is_stopped(conn) -> bool:
    return query_one(conn, "SELECT 1 AS x FROM core.system_state WHERE key = 'stopped'") is not None


def stop(conn) -> None:
    execute(conn, "INSERT INTO core.system_state (key) VALUES ('stopped') ON CONFLICT (key) DO NOTHING")


def resume(conn) -> None:
    execute(conn, "DELETE FROM core.system_state WHERE key = 'stopped'")


def heartbeat(conn) -> None:
    execute(conn, """INSERT INTO core.system_state (key) VALUES ('scheduler')
                     ON CONFLICT (key) DO UPDATE SET updated_at = now()""")


def last_heartbeat(conn) -> datetime | None:
    return (query_one(conn, "SELECT updated_at FROM core.system_state WHERE key = 'scheduler'") or {}).get("updated_at")


def plan_retry(conn, section_id) -> bool:
    """After a failed scheduled run: try again in 1, 5, then 15 minutes. False when the tries are used up."""
    row = query_one(conn, "SELECT retry_count FROM core.sections WHERE id = %s", (section_id,))
    if row is None or row["retry_count"] >= len(RETRY_MINUTES):
        return False
    execute(conn, """UPDATE core.sections SET retry_count = retry_count + 1, retry_at = now() + %s * interval '1 minute'
                     WHERE id = %s""", (RETRY_MINUTES[row["retry_count"]], section_id))
    return True


def clear_retry(conn, section_id) -> None:
    execute(conn, "UPDATE core.sections SET retry_at = NULL, retry_count = 0 WHERE id = %s", (section_id,))


def _never_left(error: Exception) -> bool:
    """True when the mail server certainly didn't take the message, so sending again can't make a second copy."""
    from .runner import EmailNotConfirmed
    return isinstance(error, (EmailNotConfirmed, smtplib.SMTPConnectError, smtplib.SMTPAuthenticationError, smtplib.SMTPHeloError,
                              smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError,
                              ConnectionRefusedError, socket.gaierror))


def email_once(conn, first_run_id, send) -> str:
    """Call send() unless this run, or an earlier try of it, already emailed the person. Commits, so a crash is remembered."""
    claimed = query_one(conn, """INSERT INTO core.run_emails (run_id, status) VALUES (%s, 'sending')
                                 ON CONFLICT (run_id) DO UPDATE SET status = 'sending', updated_at = now()
                                 WHERE core.run_emails.status = 'failed' RETURNING run_id""", (first_run_id,))
    conn.commit()
    if claimed is None:
        raise AlreadyEmailed(query_one(conn, "SELECT status FROM core.run_emails WHERE run_id = %s", (first_run_id,))["status"])

    def mark(status):
        execute(conn, "UPDATE core.run_emails SET status = %s, updated_at = now() WHERE run_id = %s", (status, first_run_id))
        conn.commit()
    try:
        how = send()
    except Exception as e:
        mark("failed" if _never_left(e) else "unknown")
        raise
    mark("sent")
    return how

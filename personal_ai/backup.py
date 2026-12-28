"""Database backups: make one, keep 14 days, and prove that it can be restored.

    python -m personal_ai.cli backup          writes backups/personal_ai-<time>.dump
    python -m personal_ai.cli backup-check    restores the newest into a temporary database, compares it, removes it

The files hold everyone's data and are not encrypted: keep the folder on an encrypted disk and never commit it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from glob import glob
from pathlib import Path

from .config import PROJECT_ROOT, Settings
from .db import connect, query, query_one

FOLDER = PROJECT_ROOT / "backups"
KEEP_DAYS = 14


def _tool(name: str) -> str:
    places = [os.path.join(os.environ["PG_BIN"], name)] if os.environ.get("PG_BIN") else []
    places += [shutil.which(name) or ""] + sorted(glob(f"/Library/PostgreSQL/*/bin/{name}") + glob(f"/usr/lib/postgresql/*/bin/{name}"), reverse=True)
    for p in places:
        if p and os.path.exists(p):
            return p
    raise RuntimeError(f"I can't find {name}. Set PG_BIN to the folder with PostgreSQL's programs.")


def _run(settings: Settings, name: str, *args: str) -> None:
    where = ["-h", settings.pg_host, "-p", str(settings.pg_port), "-U", settings.pg_user]
    done = subprocess.run([_tool(name), *where, *args], env={**os.environ, "PGPASSWORD": settings.pg_password}, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{name} failed: {done.stderr.strip()[:500]}")


def make(settings: Settings, folder: Path = FOLDER) -> Path:
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{settings.pg_database}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.dump"
    part = target.with_suffix(".part")
    os.close(os.open(part, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))
    try:
        _run(settings, "pg_dump", "-Fc", "-f", str(part), settings.pg_database)
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)
    for old in folder.glob(f"{settings.pg_database}-*.dump"):  # only after a new one exists
        if time.time() - old.stat().st_mtime > KEEP_DAYS * 86400:
            old.unlink()
    return target


def _counts(conn) -> dict:
    tables = query(conn, """SELECT format('%%I.%%I', schemaname, tablename) AS t FROM pg_tables
                            WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1""", ())
    return {r["t"]: query_one(conn, f"SELECT count(*) AS n FROM {r['t']}")["n"] for r in tables}


def check(settings: Settings, file: Path | None = None, folder: Path = FOLDER) -> dict:
    """Restore into a new temporary database and count every table. The real database is only read."""
    file = file or max(folder.glob(f"{settings.pg_database}-*.dump"), default=None)
    if file is None:
        raise RuntimeError("There is no backup yet. Make one first.")
    import dataclasses
    began, name = time.monotonic(), f"restore_check_{os.getpid()}_{int(time.time())}"
    admin = connect(settings)
    admin.autocommit = True
    try:
        admin.cursor().execute(f"CREATE DATABASE {name}")
        try:
            _run(settings, "pg_restore", "--exit-on-error", "-d", name, str(file))
            copy = connect(dataclasses.replace(settings, pg_database=name))
            try:
                restored = _counts(copy)
                locked = query_one(copy, "SELECT count(*) AS n FROM pg_policies WHERE schemaname = 'desk'")["n"]
            finally:
                copy.close()
        finally:
            admin.cursor().execute(f"DROP DATABASE IF EXISTS {name}")
        live = _counts(admin)
    finally:
        admin.close()
    return {"file": file, "seconds": round(time.monotonic() - began, 1), "tables": len(restored), "rows": sum(restored.values()),
            "policies": locked, "missing": sorted(set(live) - set(restored)),
            "fewer": {t: (restored[t], n) for t, n in live.items() if t in restored and restored[t] < n}}

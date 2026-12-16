"""Thin PostgreSQL helpers on pg8000 (pure Python - works where psycopg's DLL is blocked)."""
from __future__ import annotations

import json
from typing import Any

import pg8000.dbapi

from .config import Settings


def connect(settings: Settings) -> pg8000.dbapi.Connection:
    return pg8000.dbapi.connect(
        host=settings.pg_host, port=settings.pg_port, user=settings.pg_user,
        password=settings.pg_password, database=settings.pg_database,
    )


def query(conn, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(sql, tuple(params))
    if cur.description is None:
        return []
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def query_one(conn, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    rows = query(conn, sql, params)
    return rows[0] if rows else None


def execute(conn, sql: str, params: tuple | list = ()) -> None:
    conn.cursor().execute(sql, tuple(params))


def as_json(value: Any) -> str:
    """Serialize for a %s::jsonb parameter."""
    return json.dumps(value, default=str)

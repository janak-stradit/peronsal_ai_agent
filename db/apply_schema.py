"""Apply db/schema.sql and db/schema_auth.sql, then the optional extras (triggers, pgvector) if the server allows them.

Idempotent - safe to re-run.
Connection defaults: postgresql://postgres:root@localhost:5432/personal_ai
Override with PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE.
"""
import os
from pathlib import Path

import pg8000.dbapi

HERE = Path(__file__).parent


def connect():
    return pg8000.dbapi.connect(
        user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD", "root"),
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5432")),
        database=os.getenv("PGDATABASE", "personal_ai"),
    )


def run_script(conn, filename):
    cur = conn.cursor()
    try:
        cur.execute((HERE / filename).read_text(encoding="utf-8"))  # whole file, one transaction
        conn.commit()
    except Exception:
        conn.rollback()
        raise


conn = connect()
try:
    run_script(conn, "schema.sql")
    print("core schema applied")
    run_script(conn, "schema_auth.sql")
    print("auth schema applied (login, sessions, activity log)")
    run_script(conn, "schema_sections.sql")
    print("sections schema applied (use cases, sections, runs, provider cache)")
    for extra, label in [("schema_triggers.sql", "updated_at triggers (PL/pgSQL)"),
                         ("schema_vector.sql", "pgvector embeddings")]:
        try:
            run_script(conn, extra)
            print(f"{label} applied")
        except pg8000.dbapi.DatabaseError as e:
            msg = e.args[0].get("M", str(e)) if e.args and isinstance(e.args[0], dict) else str(e)
            print(f"SKIPPED {label}: {msg.strip()}")

    cur = conn.cursor()
    cur.execute("""
        SELECT table_schema, count(*) FROM information_schema.tables
        WHERE table_schema IN ('core','brief','people','meet','think','book','ops')
        GROUP BY table_schema ORDER BY table_schema""")
    rows = cur.fetchall()
    for schema, n in rows:
        print(f"  {schema:8} {n} tables")
    print(f"  total    {sum(n for _, n in rows)} tables")
finally:
    conn.close()

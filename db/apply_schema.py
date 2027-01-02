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
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'personal_ai_desk'")
    if not cur.fetchall():
        cur.execute("CREATE ROLE personal_ai_desk NOLOGIN")
    # The app's own login must be able to switch to the role (superusers always can).
    cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    if not cur.fetchall()[0][0]:
        cur.execute("GRANT personal_ai_desk TO CURRENT_USER")
    conn.commit()
    run_script(conn, "schema_desk.sql")
    print("desk schema applied (spaces, memory, promises, messages, separated by row-level security)")
    run_script(conn, "schema_desk_more.sql")
    print("desk schema, part two applied (people, meetings, thinking, book)")
    run_script(conn, "schema_desk_calendar.sql")
    print("desk schema, part three applied (calendars)")
    run_script(conn, "schema_alerts.sql")
    print("alerts schema applied (quiet hours, daily limit)")
    run_script(conn, "schema_voice.sql")
    print("voice schema applied (whose voice to listen to)")
    run_script(conn, "schema_skills.sql")
    print("skills schema applied (what people taught the assistant)")
    run_script(conn, "schema_desk_mail.sql")
    print("desk schema, part four applied (mail)")
    run_script(conn, "schema_desk_google.sql")
    print("desk schema, part five applied (Google)")
    run_script(conn, "schema_desk_outlook.sql")
    print("desk schema, part six applied (Outlook)")
    run_script(conn, "schema_helper.sql")
    print("helper schema applied (the assistant's name)")
    run_script(conn, "schema_clothes.sql")
    print("clothes schema applied (what the assistant wears)")
    run_script(conn, "schema_learning.sql")
    print("learning schema applied (how people like to talk, and what is missing)")
    run_script(conn, "schema_talks.sql")
    print("talks schema applied (past talks, for people who keep them)")
    run_script(conn, "schema_connections.sql")
    print("connections schema applied (connected apps and orders)")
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
        WHERE table_schema IN ('core','brief','people','meet','think','book','ops','desk')
        GROUP BY table_schema ORDER BY table_schema""")
    rows = cur.fetchall()
    for schema, n in rows:
        print(f"  {schema:8} {n} tables")
    print(f"  total    {sum(n for _, n in rows)} tables")
finally:
    conn.close()

"""python -m stradit.cli setup [--sample] | add-ceo NAME EMAIL | web"""
from __future__ import annotations

import argparse
import dataclasses
import secrets
from pathlib import Path

from personal_ai.db import connect, execute, query_one
from personal_ai.web import security

from . import store
from .settings import Settings, load


def setup(settings: Settings) -> None:
    """Creates the StradIT database and its tables. Safe to run again."""
    if settings.pg_database == "personal_ai":
        raise SystemExit("StradIT must have its own database.")
    admin = connect(dataclasses.replace(settings, pg_database="postgres"))
    admin.autocommit = True
    try:
        if not query_one(admin, "SELECT 1 AS x FROM pg_roles WHERE rolname = 'stradit_staff_scope'"):
            execute(admin, "CREATE ROLE stradit_staff_scope NOLOGIN")
        if not query_one(admin, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user")["rolsuper"]:
            execute(admin, "GRANT stradit_staff_scope TO CURRENT_USER")
        if not query_one(admin, "SELECT 1 AS x FROM pg_database WHERE datname = %s", (settings.pg_database,)):
            execute(admin, f'CREATE DATABASE "{settings.pg_database}"')
    finally:
        admin.close()
    conn = connect(settings)
    try:
        execute(conn, (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


SAMPLE = [("Asha Sample", "ceo@stradit.example", "ceo", ""), ("Ravi Sample", "chief@stradit.example", "chief", ""), ("Meera Sample", "sales@stradit.example", "leader", "Sales")]


def sample(settings: Settings) -> str:
    """Made-up people and actions, all with one new password, which is returned."""
    conn, password = connect(settings), secrets.token_urlsafe(9)
    try:
        if query_one(conn, "SELECT 1 AS x FROM people"):
            raise SystemExit("There are people here already, so I added nothing.")
        for name, email, role, team in SAMPLE:
            execute(conn, "INSERT INTO people (name, email, role, team, password_hash) VALUES (%s, %s, %s, %s, %s)", (name, email, role, team, security.hash_password(password)))
        who = {r: query_one(conn, "SELECT * FROM people WHERE role = %s", (r,)) for r in store.ROLES}
        store.prepare(conn, who["leader"], kind="email", to_whom="buyer@client.example", title="Renewal proposal", body="Hello,\n\nHere is the renewal proposal we discussed. Could we talk it through this week?\n\nThank you,\nMeera")
        store.prepare(conn, who["chief"], kind="meeting", to_whom="sales@stradit.example, finance@stradit.example", title="Quarter review", body="Sales and finance, 30 minutes. Please bring your three main numbers.", happens_at="2027-01-12T10:30")
        store.prepare(conn, who["chief"], kind="post", to_whom="LinkedIn", title="New year note", body="A new year, and a team I am proud of. Thank you to every client who trusted us in 2026.")
        store.prepare(conn, who["ceo"], kind="email", to_whom="advisor@board.example", title="A private question", body="Could we speak before the board meeting?", private=True)
        conn.commit()
    finally:
        conn.close()
    return password


def main() -> None:
    p = argparse.ArgumentParser(prog="stradit", description=__doc__)
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("setup").add_argument("--sample", action="store_true", help="add made-up people and actions")
    ceo = sub.add_parser("add-ceo")
    ceo.add_argument("name"), ceo.add_argument("email")
    sub.add_parser("web")
    args, settings = p.parse_args(), load()
    if args.what == "setup":
        setup(settings)
        print(f"Ready: database {settings.pg_database}")
        if args.sample:
            password = sample(settings)
            print("Sample sign-ins, all with the password " + password + "\n" + "\n".join(f"  {store.ROLES[r]}: {e}" for _, e, r, _ in SAMPLE))
    elif args.what == "add-ceo":
        conn = connect(settings)
        try:
            code = store.add_person(conn, None, name=args.name, email=args.email, role="ceo")
            conn.commit()
            print(f"Open this within 3 days to set the password: {settings.base_url}/password?code={code}")
        except store.Refused as e:
            raise SystemExit(e.message) from None
        finally:
            conn.close()
    else:
        import uvicorn

        from .web import create_app
        uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, access_log=False)   # links carry codes: keep them out of logs


if __name__ == "__main__":
    main()

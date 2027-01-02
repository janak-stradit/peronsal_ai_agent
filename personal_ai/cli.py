"""Command line.

  python -m personal_ai.cli digest [--cadence daily|weekly] [--no-deliver] [--no-web-search]
  python -m personal_ai.cli watch add "Envestnet" --as competitor
  python -m personal_ai.cli watch list | watch remove "Envestnet"
  python -m personal_ai.cli feeds list | feeds add NAME URL | feeds disable NAME
  python -m personal_ai.cli spend
  python -m personal_ai.cli create-admin --email you@example.com --name "Your Name" [--password-stdin]
  python -m personal_ai.cli web [--host 127.0.0.1] [--port 8000] [--reload]
"""
from __future__ import annotations

import argparse
import dataclasses
import sys

from .config import load_settings
from .db import connect, execute, query, query_one


def cmd_digest(args, settings, conn) -> int:
    from .agents.briefing.market_digest import run
    from .llm import LLM, make_client
    if args.no_web_search:
        settings = dataclasses.replace(settings, web_search=False)
    result = run(conn, LLM(make_client(settings), settings), settings, cadence=args.cadence,
                 trigger="api", deliver=not args.no_deliver)
    print(result["markdown"])
    print("-" * 60)
    print(f"articles used: {result['articles_used']}  sources: {result['sources']}  "
          f"new items: {result['new_items']}  feeds failed: {result['feeds_failed']}  cost: ${result['cost_usd']}")
    if result["delivery"]:
        print(f"delivered via {result['delivery']['channel']} -> {result['delivery']['recipient']}")
    return 0


def cmd_watch(args, settings, conn) -> int:
    if args.action == "add":
        execute(conn, """
            INSERT INTO brief.companies (name, domain, relationship) VALUES (%s, %s, %s)
            ON CONFLICT (name) DO UPDATE SET relationship = EXCLUDED.relationship,
                                             domain = coalesce(EXCLUDED.domain, brief.companies.domain)""",
                (args.name, args.domain, args.kind))
        conn.commit()
        print(f"watching {args.name} as {args.kind}")
    elif args.action == "remove":
        execute(conn, "UPDATE brief.companies SET relationship = 'other' WHERE name = %s", (args.name,))
        conn.commit()
        print(f"stopped watching {args.name}")
    else:
        rows = query(conn, """SELECT name, relationship, domain FROM brief.companies
                              WHERE relationship IN ('watchlist','competitor','prospect') ORDER BY relationship, name""")
        for r in rows:
            print(f"{r['relationship']:11} {r['name']}" + (f"  ({r['domain']})" if r["domain"] else ""))
        if not rows:
            print("watchlist is empty - add names with: watch add \"Name\" --as competitor|prospect|watchlist")
    return 0


def cmd_feeds(args, settings, conn) -> int:
    if args.action == "add":
        execute(conn, "INSERT INTO brief.feeds (name, url) VALUES (%s, %s) ON CONFLICT (name) DO UPDATE SET url = EXCLUDED.url, active = true",
                (args.name, args.url))
        conn.commit()
    elif args.action == "disable":
        execute(conn, "UPDATE brief.feeds SET active = false WHERE name = %s", (args.name,))
        conn.commit()
    for r in query(conn, "SELECT name, active, last_status FROM brief.feeds ORDER BY id"):
        print(f"{'on ' if r['active'] else 'off'} {r['name']:22} {r['last_status'] or 'never fetched'}")
    return 0


def cmd_spend(args, settings, conn) -> int:
    rows = query(conn, """
        SELECT agent, model, count(*) AS calls, sum(input_tokens) AS input, sum(output_tokens) AS output,
               sum(web_searches) AS searches, sum(cost_usd) AS usd
        FROM core.cost_ledger WHERE occurred_at >= date_trunc('month', now())
        GROUP BY agent, model ORDER BY agent, model""")
    for r in rows:
        print(f"{r['agent']:14} {r['model']:20} calls={r['calls']:<4} in={r['input']:<9} out={r['output']:<7} "
              f"searches={r['searches']:<3} ${float(r['usd']):.4f}")
    total = query_one(conn, "SELECT coalesce(sum(cost_usd),0) AS s FROM core.cost_ledger WHERE occurred_at >= date_trunc('month', now())")
    cap = query_one(conn, "SELECT monthly_cap_usd FROM core.budgets WHERE agent = '*'")
    print(f"month to date: ${float(total['s']):.4f}" + (f" of ${cap['monthly_cap_usd']} cap" if cap else ""))
    return 0


def cmd_create_admin(args, settings, conn) -> int:
    import getpass

    from .web import accounts as acc
    from .web.security import normalize_email, password_problem, valid_email

    email = normalize_email(args.email)
    if not valid_email(email):
        print("not a valid email address", file=sys.stderr)
        return 2
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Admin password: ")
        if getpass.getpass("Repeat password: ") != password:
            print("passwords do not match", file=sys.stderr)
            return 2
    problem = password_problem(password, email=email)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    actor = {"id": None, "email": "cli"}
    user = acc.get_user_by_email(conn, email)
    if user:
        acc.set_password(conn, user["id"], password)
        acc.set_role(conn, user["id"], "admin")
        acc.set_status(conn, user["id"], "active")
        acc.mark_verified(conn, user["id"])
        acc.log_activity(conn, "admin_bootstrapped", user=user, actor=actor, target_type="user",
                         target_id=user["id"], details={"existing_user": True})
        print(f"{email} is now an active admin with the new password")
    else:
        user = acc.create_user(conn, full_name=args.name or email.split("@")[0], email=email, password=password,
                               role="admin", timezone_name=args.timezone, verified=True)
        acc.log_activity(conn, "admin_bootstrapped", user=user, actor=actor, target_type="user",
                         target_id=user["id"], details={"existing_user": False})
        print(f"created admin {email}")
    conn.commit()
    return 0


def cmd_web(args, settings, conn) -> int:
    import uvicorn
    conn.close()
    print(f"Personal AI on http://{args.host}:{args.port}  (API docs: /docs)")
    from .llm import load_early
    load_early()
    uvicorn.run("personal_ai.web.app:app", host=args.host, port=args.port, reload=args.reload,
                proxy_headers=False)
    return 0


def cmd_push_key(args, settings, conn) -> int:
    from .web.push import new_private_key
    print(f"VAPID_PRIVATE_KEY={new_private_key()}")
    print("# Add the line above to .env and restart. Keep it secret, and keep it: changing it turns notifications off on every device.")
    return 0


def cmd_mail_key(args, settings, conn) -> int:
    from .desk.mail import new_key
    print(f"MAIL_KEY={new_key()}")
    print("# Add the line above to .env and restart. Keep it secret, and keep it: without it people must connect their mail again.")
    return 0


def cmd_voice_setup(args, settings, conn) -> int:
    from .web import ears, listen
    from .web.voice import FILES, VOICES, download
    name = args.voice or settings.voice_name
    if name not in VOICES:
        print(f"Choose one of: {', '.join(VOICES)}", file=sys.stderr)
        return 2
    print(f"Voice check ready: {ears.download()}")
    print(f"Live listening ready: {listen.download()}")
    for other in FILES:
        print(f"Voice ready: {download(other)}")
    print(f"Voice ready: {download(name)}\nRestart the app to use it (VOICE_NAME={name}).")
    return 0


def cmd_two_step_off(args, settings, conn) -> int:
    """For someone who lost both their phone and their recovery codes. Make sure it is really them first."""
    from .web import accounts as acc, twostep
    user = acc.get_user_by_email(conn, args.email)
    if user is None:
        print("There is no account with that email.", file=sys.stderr)
        return 2
    twostep.turn_off(conn, user["id"])
    acc.log_activity(conn, "two_step_off", user=user, actor={"id": None, "email": "cli"})
    conn.commit()
    print("Two-step sign-in is off for that account.")
    return 0


def cmd_backup(args, settings, conn) -> int:
    from . import backup
    file = backup.make(settings)
    print(f"Backup written: {file} ({file.stat().st_size / 1024:.0f} KB)")
    return 0


def cmd_backup_check(args, settings, conn) -> int:
    from . import backup
    r = backup.check(settings)
    print(f"Restored {r['file'].name} in {r['seconds']} s: {r['tables']} tables, {r['rows']} rows, {r['policies']} separation rules.")
    if r["missing"]:
        print("Missing tables: " + ", ".join(r["missing"]))
    for t, (was, now) in r["fewer"].items():
        print(f"{t}: {was} rows in the backup, {now} now (normal if they were added since)")
    return 1 if r["missing"] or not r["policies"] else 0


def cmd_run_due(args, settings, conn) -> int:
    """Run sections that are due now (for Task Scheduler / cron when the web server's scheduler is off)."""
    from .db import connect as db_connect
    from .web import mailer
    from .web.app import default_deps
    from .sections.scheduler import run_due
    conn.close()
    deps = default_deps(settings, lambda **m: mailer.send_mail(settings, **m))
    n = run_due(lambda: db_connect(settings), deps)
    print(f"Ran {n} due section(s).")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="personal_ai")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("digest", help="run the market and tech digest now")
    d.add_argument("--cadence", choices=["daily", "weekly"], default="daily")
    d.add_argument("--no-deliver", action="store_true", help="save it, but don't email or write to the outbox")
    d.add_argument("--no-web-search", action="store_true")
    d.set_defaults(fn=cmd_digest)

    w = sub.add_parser("watch", help="manage watchlist, competitors and prospects")
    w.add_argument("action", choices=["add", "remove", "list"])
    w.add_argument("name", nargs="?")
    w.add_argument("--as", dest="kind", choices=["watchlist", "competitor", "prospect"], default="watchlist")
    w.add_argument("--domain")
    w.set_defaults(fn=cmd_watch)

    f = sub.add_parser("feeds", help="manage news feeds")
    f.add_argument("action", choices=["list", "add", "disable"])
    f.add_argument("name", nargs="?")
    f.add_argument("url", nargs="?")
    f.set_defaults(fn=cmd_feeds)

    s = sub.add_parser("spend", help="month-to-date LLM spend")
    s.set_defaults(fn=cmd_spend)

    a = sub.add_parser("create-admin", help="create the admin account, or make an existing user admin")
    a.add_argument("--email", required=True)
    a.add_argument("--name", help="full name (new account only)")
    a.add_argument("--timezone", default="UTC")
    a.add_argument("--password-stdin", action="store_true", help="read the password from stdin instead of prompting")
    a.set_defaults(fn=cmd_create_admin)

    wb = sub.add_parser("web", help="run the web app and API")
    wb.add_argument("--host", default="127.0.0.1")
    wb.add_argument("--port", type=int, default=8000)
    wb.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    wb.set_defaults(fn=cmd_web)

    rd = sub.add_parser("run-due", help="run news and weather sections that are due now")
    rd.set_defaults(fn=cmd_run_due)

    pk = sub.add_parser("push-key", help="make the key that notifications need")
    pk.set_defaults(fn=cmd_push_key)
    mk = sub.add_parser("mail-key", help="make the key that locks saved mail passwords")
    mk.set_defaults(fn=cmd_mail_key)

    vs = sub.add_parser("voice-setup", help="download the assistant's natural voice and the check for whose voice it hears")
    vs.add_argument("--voice")
    vs.set_defaults(fn=cmd_voice_setup)
    ts = sub.add_parser("two-step-off", help="switch two-step sign-in off for someone who lost their phone")
    ts.add_argument("--email", required=True)
    ts.set_defaults(fn=cmd_two_step_off)
    sub.add_parser("backup", help="back up the database, keeping 14 days").set_defaults(fn=cmd_backup)
    sub.add_parser("backup-check", help="prove the newest backup can be restored").set_defaults(fn=cmd_backup_check)

    args = p.parse_args(argv)
    if args.cmd in {"watch", "feeds"} and args.action in {"add", "remove", "disable"} and not args.name:
        p.error(f"{args.cmd} {args.action} needs a name")
    if args.cmd == "feeds" and args.action == "add" and not args.url:
        p.error("feeds add needs NAME and URL")

    settings = load_settings()
    conn = connect(settings)
    try:
        return args.fn(args, settings, conn)
    finally:
        try:
            conn.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())

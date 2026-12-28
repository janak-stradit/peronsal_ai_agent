"""What needs the person's attention. Rules only: no model call, so it is instant, free and predictable.

Each item says what happened, why it matters, where it came from, and what to do next.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from ..db import execute, query, query_one
from ..web.services import ServiceError
from ..web.today import zone
from . import agenda, meetings, people, store

KINDS = {"overdue": "Overdue promises", "due": "Promises due soon", "waiting": "What others owe you", "clash": "Busy days",
         "approval": "Messages to approve", "mention": "People and companies in your news", "review": "Things to confirm",
         "quiet": "People you haven't spoken to", "birthday": "Birthdays", "pattern": "Objections that keep coming up",
         "meeting": "Meetings to prepare for", "weekly": "Your weekly review", "cost": "AI budget"}
SOON = timedelta(minutes=30)  # how long before a meeting to say so
NEVER_QUIET = ("overdue",)  # only the person can silence these, never the learning


def day_name(day: date, today: date) -> str:
    return {0: "today", 1: "tomorrow", -1: "yesterday"}.get((day - today).days) or \
        (f"{day:%A}" if 0 < (day - today).days < 7 else f"{day.day} {day:%B}")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{4,}", text.lower())}


def headlines(conn, user_id) -> list[dict]:
    """Stories in the latest good result of each of the person's news routines, from the last three days."""
    rows = query(conn, """SELECT s.id, s.title, r.data -> 'articles' AS articles FROM core.sections s
                          JOIN LATERAL (SELECT data FROM core.section_runs WHERE section_id = s.id AND status IN ('succeeded', 'partial')
                                        AND started_at > now() - interval '3 days' ORDER BY started_at DESC LIMIT 1) r ON true
                          WHERE s.user_id = %s AND s.use_case = 'news'""", (user_id,))
    return [{"title": a["title"], "url": a.get("url"), "section_id": r["id"], "section": r["title"]}
            for r in rows for a in r["articles"] or [] if isinstance(a, dict) and a.get("title")]


def find(d: store.Desk, stories: list[dict], today: date, tz=timezone.utc, costs: list[dict] = ()) -> list[dict]:
    out: list[dict] = []

    def add(kind, about, title, why, source, url, label, urgent=False, space=None, **more):
        key = f"{kind}:" + hashlib.sha256("|".join(map(str, about)).encode()).hexdigest()[:32]
        out.append({"kind": kind, "key": key, "title": title, "why": why, "source": source, "url": url, "label": label,
                    "urgent": urgent, "space": d.spaces[str(space)]["name"] if space else "", **more})

    mine = defaultdict(list)
    for p in store.promises(d):
        due, link = p["due_on"], f"/desk/promises#p{p['id']}"
        since = f"{p['source']} on {p['created_at'].day} {p['created_at']:%B}"
        if due is None:
            continue
        late = (today - due).days
        who = f" to {p['other']}" if p["other"] else ""
        if p["owed_by"]:
            if late > 0:
                add("waiting", (p["id"], due), f"{p['owed_by']} owes you: {p['what']}", f"It was due {day_name(due, today)}.",
                    since, link, "Open", space=p["space_id"], promise=p["id"])
            continue
        if late > 0:
            add("overdue", (p["id"], due), p["what"], f"You promised this{who}. It was due {day_name(due, today)}"
                + (f", {late} days ago." if late > 1 else "."), since, link, "Open", True, p["space_id"], promise=p["id"])
        elif late >= -2:
            add("due", (p["id"], due), p["what"], f"You promised this{who}. It's due {day_name(due, today)}.", since, link, "Open",
                late == 0, p["space_id"], promise=p["id"])
        if -7 <= late <= 0:
            mine[due].append(p)

    known = store.memories(d)
    priorities = [m for m in known if m["kind"] == "priority"]
    for due, items in mine.items():
        if len(items) < 2:
            continue
        first = next((p for p in items for m in priorities if m["space_id"] == p["space_id"] and _words(m["body"]) & _words(p["what"])), None)
        add("clash", sorted(str(p["id"]) for p in items) + [due], f"{len(items)} promises are due {day_name(due, today)}",
            f"“{first['what']}” fits a priority of yours, so I'd start there." if first else
            "Decide which one matters most, or move one now.", "Your promises", "/desk/promises", "See them")

    names = [m for m in known if m["kind"] in ("person", "company") and len(m["name"]) >= 3]
    for story in stories:
        hit = next((m for m in names if re.search(rf"(?<!\w){re.escape(m['name'])}(?!\w)", story["title"], re.I)), None)
        if hit:
            add("mention", (hit["name"].lower(), story.get("url") or story["title"]), f"{hit['name']} is in your news", story["title"],
                f"{story['section']}. You asked me to remember them", f"/sections/{story['section_id']}", "Read it",
                space=hit["space_id"])

    for m in store.messages(d):
        if m["status"] in ("waiting", "approved"):
            add("approval", (m["id"], m["content_key"], m["status"]), f"Message to {m['recipient']}",
                "Approved. Open it in your mail and send it." if m["status"] == "approved" else "It's waiting for you to read and approve it.",
                m["subject"], f"/desk/messages#m{m['id']}", "Open", space=m["space_id"])
    for m in store.memories(d, status=("proposed",)):
        add("review", (m["id"],), f"Is this right? {m['body']}", "I noticed it, and won't use it until you confirm.", m["source"],
            "/desk/memory#review", "Check", space=m["space_id"])
    for m in meetings.everything(d):
        n = sum(not i.get("state") for key in ("promises", "decisions") for i in m["found"].get(key, []))
        if n and (today - m["held_on"]).days <= 14:
            add("review", (m["id"], "found"), f"{n} thing{'s' if n > 1 else ''} to check from {m['title']}",
                "I found possible promises or decisions. Keep the ones that are right.", f"Meeting on {m['held_on'].day} {m['held_on']:%B}",
                f"/desk/meetings/{m['id']}#found", "Check", space=m["space_id"])
    for p in meetings.patterns(d):
        add("pattern", (p["space_id"], p["category"], p["n"]), f"“{p['category'].capitalize()}” came up in {p['n']} meetings",
            f"Most recently: “{p['quote'][:160]}”. It may be time to prepare a better answer.", "Your meetings in the last 90 days",
            "/desk/meetings#objections", "See them", space=p["space_id"])
    for s in people.signals(d, today):
        c = s["contact"]
        if s["kind"] == "quiet":
            add("quiet", (c["id"], c["last_on"]), f"It's been {s['days']} days since you spoke to {c['full_name']}",
                f"You asked me to tell you after {c['quiet_days']}.", "People", f"/desk/people/{c['id']}", "Open", space=c["space_id"])
        else:
            add("birthday", (c["id"], s["when"]), f"{c['full_name']}'s birthday is {day_name(s['when'], today)}",
                "A short note would be nice.", "People", f"/desk/people/{c['id']}", "Open", space=c["space_id"])
    for e in agenda.coming(d, tz, days=2):
        if e["all_day"] or not (e["known"] or e["promises"]):
            continue
        with_ = " and ".join(c["full_name"] for c in e["known"][:2])
        n = len(e["promises"])
        add("meeting", (e["uid"], e["starts_at"]), f"{e['title']}, {day_name(e['day'], today)} at {e['time']}",
            " ".join(filter(None, (f"You're meeting {with_}." if with_ else "",
                                   f"{n} promise{'s are' if n > 1 else ' is'} still open between you." if n else ""))),
            "Your calendar", "/desk/calendar", "Prepare", space=e["space_id"])
    for c in costs:
        add("cost", (c["key"],), c["title"], c["why"], "AI costs", "/admin/usage", "See costs", c["full"])
    return out


def sort(d: store.Desk, items: list[dict]) -> tuple[list[dict], list[dict]]:
    """(needs attention, quieter ones). Leaves out what was dismissed, snoozed or muted."""
    rows = query(d.conn, "SELECT key, kind, state, until, updated_at FROM desk.signal_state")
    now = datetime.now(timezone.utc)
    hidden = {r["key"] for r in rows if r["state"] == "dismissed" or r["state"] == "snoozed" and r["until"] and r["until"] > now}
    muted = {r["kind"] for r in rows if r["state"] == "muted"}
    recent = [r for r in rows if r["updated_at"] > now - timedelta(days=30)]
    quiet = _quiet(recent)
    kept = [{**i, "useful": any(r["key"] == i["key"] and r["state"] == "useful" for r in rows)} for i in items
            if i["key"] not in hidden and i["kind"] not in muted]
    order = list(KINDS)
    kept.sort(key=lambda i: (not i["urgent"], order.index(i["kind"])))
    return [i for i in kept if i["kind"] not in quiet], [i for i in kept if i["kind"] in quiet]


def _quiet(recent: list[dict]) -> set[str]:
    return {k for k in KINDS if k not in NEVER_QUIET and sum(r["kind"] == k and r["state"] == "dismissed" for r in recent) >= 3
            and not any(r["kind"] == k and r["state"] == "useful" for r in recent)}


def quiet_kinds(d: store.Desk) -> set[str]:
    """The kinds the person keeps dismissing."""
    return _quiet(query(d.conn, "SELECT kind, state FROM desk.signal_state WHERE updated_at > now() - interval '30 days'"))


def respond(d: store.Desk, key: str, state: str) -> None:
    kind = key.removeprefix("mute:").split(":")[0]
    if kind not in KINDS or len(key) > 80 or state not in ("useful", "snoozed", "dismissed", "muted"):
        raise ServiceError(400, "I don't know how to do that.")
    if state == "muted":
        key = f"mute:{kind}"
    until = datetime.now(timezone.utc) + timedelta(days=1) if state == "snoozed" else None
    execute(d.conn, """INSERT INTO desk.signal_state (user_id, key, kind, state, until) VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, key) DO UPDATE SET state = EXCLUDED.state, until = EXCLUDED.until, updated_at = now()""",
            (d.user_id, key, kind, state, until))


def muted(d: store.Desk) -> dict:
    return {r["kind"]: KINDS.get(r["kind"], r["kind"]) for r in query(d.conn, "SELECT kind FROM desk.signal_state WHERE state = 'muted'")}


def unmute(d: store.Desk, kind: str) -> None:
    """Also forgets the dismissals, so the kind isn't quiet straight away again."""
    execute(d.conn, "DELETE FROM desk.signal_state WHERE kind = %s AND state IN ('muted', 'dismissed')", (kind,))


def weekly(today: date) -> list[dict]:
    """On Mondays."""
    return [{"kind": "weekly", "key": f"weekly:{today}", "title": "Your weekly review is ready", "why": "See what I learned, and keep, fix or forget it.",
             "source": "Every Monday", "url": "/desk/review", "label": "Open", "urgent": False, "space": ""}] if today.weekday() == 0 else []


def overview(conn, user: dict, work_name: str = "Work") -> tuple[list[dict], list[dict]]:
    stories, costs, tz = headlines(conn, user["id"]), budgets(conn, user), zone(user)
    with store.scope(conn, user["id"], work_name=work_name) as d:
        today = datetime.now(timezone.utc).astimezone(tz).date()
        return sort(d, find(d, stories, today, tz, costs) + weekly(today))


def nudge(conn, deps) -> int:
    """My own alerts, for everyone with a device: a meeting that starts soon, what is due today (looked at once a day, when
    the quiet hours end), and for admins the AI budget. They give times and numbers only, so nothing private shows on a
    locked screen. `quiet.interrupt` decides whether each may go out."""
    from ..web import push, quiet
    if not push.public_key(deps.settings.vapid_private_key):
        return 0
    told = 0
    for u in query(conn, """SELECT DISTINCT u.id, u.timezone, u.role FROM core.users u JOIN core.push_devices p ON p.user_id = u.id
                            WHERE u.status = 'active'"""):
        tz = zone(u)
        now = datetime.now(timezone.utc).astimezone(tz)
        if quiet.is_quiet(quiet.hours(conn, u["id"]), now.hour):
            continue
        out = []
        with store.scope(conn, u["id"], work_name=deps.settings.work_space_name) as d:
            off = muted(d)
            if "meeting" not in off:
                for e in agenda.starting(d, SOON):
                    at = f"{e['starts_at'].astimezone(tz):%H:%M}"
                    out.append((f"meeting:{e['uid']}:{e['starts_at'].isoformat()}",
                                {"title": f"You have a meeting at {at}", "body": "Open me to see what I know about it.", "url": "/desk/calendar"}))
            first = query_one(conn, "INSERT INTO desk.nudges (user_id, day) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING day",
                              (u["id"], now.date()))
            n = len([i for i in sort(d, find(d, [], now.date()))[0] if i["urgent"]]) if first else 0
            if n:
                out.append((f"needs:{now.date()}", {"title": f"{n} thing{'s need' if n > 1 else ' needs'} you today",
                                                    "body": "Open me to see what's due.", "url": "/desk"}))
        conn.commit()
        if "cost" not in off:
            out += [(f"cost:{c['key']}", {"title": c["title"], "body": "Open me to see where it went.", "url": "/admin/usage"}) for c in budgets(conn, u)]
        for key, payload in out:
            told += quiet.interrupt(conn, deps, u, key, payload)
    return told


def budgets(conn, user: dict) -> list[dict]:
    """For admins: each AI budget that is nearly or completely used this month."""
    if user.get("role") != "admin":
        return []
    out = []
    for b in query(conn, """SELECT b.agent, b.monthly_cap_usd AS cap, b.alert_pct AS pct, coalesce(sum(c.cost_usd), 0) AS spent, to_char(now(), 'YYYY-MM') AS month
                            FROM core.budgets b LEFT JOIN core.cost_ledger c ON (b.agent = '*' OR c.agent = b.agent)
                                 AND c.occurred_at >= date_trunc('month', now())
                            WHERE b.monthly_cap_usd > 0 GROUP BY b.agent, b.monthly_cap_usd, b.alert_pct ORDER BY b.agent"""):
        share = 100 * float(b["spent"]) / float(b["cap"])
        if share >= b["pct"]:
            full, what = share >= 100, "The AI budget" if b["agent"] == "*" else f"The AI budget for {b['agent']}"
            out.append({"key": f"{b['month']}:{b['agent']}:{'full' if full else 'near'}", "full": full,
                        "title": f"{what} is {'used up' if full else f'{int(share)}% used'}",
                        "why": f"${float(b['spent']):.2f} of ${float(b['cap']):.2f} this month. "
                               + ("AI work pauses until next month or until you raise it. Reminders carry on." if full else "At 100% AI work pauses.")})
    return out

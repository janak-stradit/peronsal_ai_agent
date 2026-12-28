"""Proactive alerts: daily limit, quiet hours, meetings, budget, weekly review. Run: python -m unittest tests.test_alerts -v"""
from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from personal_ai.db import execute, query, query_one
from personal_ai.desk import agenda, attention, people, review, store
from personal_ai.web import quiet
from tests.test_desk import DeskBase
from tests.test_push import KEY, device


class AlertBase(DeskBase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.deps.settings = dataclasses.replace(self.deps.settings, vapid_private_key=KEY)
        self.deps.extra["push"] = lambda settings, d, payload: self.sent.append(payload)
        self.assertEqual(self.post("/api/push/on", {"device": device()}).status_code, 200)
        self.at_noon()

    def at_noon(self):
        """Give the person a time zone where it is the middle of the day."""
        off = 12 - datetime.now(timezone.utc).hour
        name = "UTC" if not off else f"Etc/GMT{-off:+d}"
        self.assertEqual(datetime.now(ZoneInfo(name)).hour, 12)
        execute(self.conn, "UPDATE core.users SET timezone = %s WHERE id = %s", (name, self.user["id"]))
        self.user["timezone"] = name

    def nudge(self):
        """For this person only: other people in the shared database are left alone."""
        def mine(c, sql, p=()):
            rows = query(c, sql, p)
            return [r for r in rows if r["id"] == self.user["id"]] if "push_devices" in sql else rows
        with patch.object(attention, "query", side_effect=mine):
            return attention.nudge(self.conn, self.deps)

    def event(self, minutes, title="Secret client call", who=("dana@acme.com",), uid="1"):
        with self.scope() as d:
            c = query_one(self.conn, "SELECT id FROM desk.calendars LIMIT 1") or agenda.add(
                d, d.personal()["id"], "Mine", "https://calendar.google.com/calendar/ical/x/basic.ics")
            at = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            agenda.keep(d, c["id"], [{"uid": uid, "title": title, "starts_at": at, "ends_at": at + timedelta(hours=1), "all_day": False,
                                      "place": "", "people": [{"name": "", "email": w} for w in who]}])


class Gate(AlertBase):
    def go(self, key, **kw):
        return quiet.interrupt(self.conn, self.deps, self.user, key, {"title": key}, **kw)

    def test_three_a_day_with_one_kept_free(self):
        self.assertEqual([self.go(f"r{n}", routine=True) for n in range(4)], [True, True, False, False])
        self.assertEqual([self.go(f"a{n}") for n in range(3)], [True, False, False])
        self.assertEqual(len(self.sent), 3)
        execute(self.conn, "UPDATE core.interruptions SET day = day - 1 WHERE user_id = %s", (self.user["id"],))
        self.assertTrue(self.go("tomorrow"))

    def test_the_same_thing_only_once(self):
        self.assertEqual([self.go("a"), self.go("a")], [True, False])

    def test_quiet_hours(self):
        for start, end, hour, want in ((20, 8, 23, True), (20, 8, 3, True), (20, 8, 8, False), (20, 8, 19, False),
                                       (12, 14, 13, True), (12, 14, 14, False), (9, 9, 9, False)):
            self.assertEqual(quiet.is_quiet({"quiet_from": start, "quiet_to": end}, hour), want, (start, end, hour))
        self.assertEqual(self.post("/notifications/quiet", {"quiet_from": "11", "quiet_to": "14"}).status_code, 303)
        self.assertFalse(self.go("mine"))
        self.assertTrue(self.go("asked for", routine=True))
        self.assertEqual(self.post("/notifications/quiet", {"quiet_from": "25", "quiet_to": "x"}).status_code, 400)
        self.assertIn('<option value="11" selected>', self.client.get("/notifications").text)

    def test_held_back_things_are_not_used_up(self):
        self.post("/notifications/quiet", {"quiet_from": "11", "quiet_to": "14"})
        self.go("later")
        self.post("/notifications/quiet", {"quiet_from": "20", "quiet_to": "8"})
        self.assertTrue(self.go("later"))


class Alerts(AlertBase):
    def test_a_meeting_is_announced_once_without_its_name(self):
        self.event(120)
        self.nudge()
        self.assertEqual(self.sent, [])
        self.event(20)
        self.nudge(), self.nudge()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("You have a meeting at", self.sent[0]["title"])
        self.assertNotIn("Secret", json.dumps(self.sent))

    def test_no_reminder_when_alone_or_switched_off(self):
        self.event(20, who=())
        self.nudge()
        self.event(20, uid="2")
        with self.scope() as d:
            attention.respond(d, "meeting:x", "muted")
        self.nudge()
        self.assertEqual(self.sent, [])

    def test_prepare_shows_only_what_i_know(self):
        self.event(180)
        with self.scope() as d:
            self.assertNotIn("meeting", {i["kind"] for i in attention.find(d, [], self.today())})
            people.add(d, d.personal()["id"], {"full_name": "Dana Lee", "email": "dana@acme.com"})
            store.promise(d, d.personal()["id"], what="Send it", other="Dana Lee")
            got = [i for i in attention.find(d, [], self.today()) if i["kind"] == "meeting"]
        self.assertEqual([i["why"] for i in got], ["You're meeting Dana Lee. 1 promise is still open between you."])

    def test_budget_warning_for_admins_only(self):
        name = f"test-{self.user['id']}"
        execute(self.conn, "INSERT INTO core.budgets (agent, monthly_cap_usd) VALUES (%s, 10)", (name,))

        def mine():
            return [b for b in attention.budgets(self.conn, {**self.user, "role": "admin"}) if name in b["key"]]

        def spend(usd):
            execute(self.conn, "INSERT INTO core.cost_ledger (agent, model, cost_usd) VALUES (%s, 'm', %s)", (name, usd))
        spend(7.9)
        self.assertEqual(mine(), [])
        spend(0.2)
        near = mine()
        self.assertIn("81% used", near[0]["title"])
        spend(2)
        self.assertTrue(mine()[0]["full"])
        self.assertNotEqual(mine()[0]["key"], near[0]["key"])  # told again when it runs out
        self.assertEqual(attention.budgets(self.conn, self.user), [])


class Review(AlertBase):
    def test_numbers(self):
        with self.scope() as d:
            self.assertEqual(review.numbers(d)["edited"], None)
            s = d.personal()["id"]
            m = store.write_message(d, s, recipient="a@b.co", subject="s", body="Hello there", by="ai")["id"]
            store.approve(d, m, store.get_message(d, m)["content_key"])
            attention.respond(d, "due:1", "useful")
            attention.respond(d, "due:2", "dismissed")
            a = store.remember(d, s, kind="fact", body="Old")["id"]
            store.correct(d, a, "New")
            got = review.numbers(d)
            self.assertEqual((got["edited"], got["useful"], got["corrected"]), (0, 50, 50))

    def test_page_keeps_and_forgets(self):
        with self.scope() as d:
            s = d.personal()["id"]
            a = store.remember(d, s, kind="fact", body="<u>Guess</u>", proposed=True, source="I noticed")["id"]
            b = store.remember(d, s, kind="fact", body="Wrong")["id"]
        r = self.client.get("/desk/review")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("<u>", r.text)
        self.assertEqual(self.post(f"/desk/memory/{a}/confirm", {"back": "review"}).headers["location"].split("?")[0], "/desk/review")
        self.post(f"/desk/memory/{b}/forget", {"back": "review"})
        with self.scope() as d:
            self.assertEqual([m["body"] for m in review.week(d)["learned"]], ["<u>Guess</u>"])

    def test_mondays(self):
        self.assertEqual([len(attention.weekly(date(2026, 12, n))) for n in (28, 29)], [1, 0])


if __name__ == "__main__":
    unittest.main()

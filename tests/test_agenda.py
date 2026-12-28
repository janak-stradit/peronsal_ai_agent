"""The calendar. Nothing is downloaded: a fake reader. Run: python -m unittest tests.test_agenda -v"""
from __future__ import annotations

import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest import mock

from personal_ai.db import query
from personal_ai.desk import agenda, people, store
from personal_ai.web.services import ServiceError
from personal_ai.web.today import zone
from tests.test_desk import DeskBase

LINK = "https://calendar.google.com/calendar/ical/me/private-SECRET/basic.ics"


def ics(*events):
    body = "".join(f"BEGIN:VEVENT\r\nDTSTAMP:20260101T000000Z\r\n{e}\r\nEND:VEVENT\r\n" for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n{body}END:VCALENDAR\r\n".encode()


def at(when, uid="1", title="Call", more=""):
    f = "%Y%m%dT%H%M%SZ"
    return f"UID:{uid}\r\nSUMMARY:{title}\r\nDTSTART:{when.strftime(f)}\r\nDTEND:{(when + timedelta(hours=1)).strftime(f)}{more}"


class Reading(unittest.TestCase):
    def read(self, raw, start=datetime(2026, 6, 1, tzinfo=timezone.utc), days=14):
        return agenda.read(raw, start, start + timedelta(days=days), timezone.utc)

    def test_repeats_changes_cancellations_and_zones(self):
        raw = ics("UID:a\r\nSUMMARY:Standup\r\nDTSTART;TZID=Asia/Kolkata:20260601T100000\r\nDTEND;TZID=Asia/Kolkata:20260601T103000\r\n"
                  "RRULE:FREQ=WEEKLY;COUNT=5\r\nEXDATE;TZID=Asia/Kolkata:20260608T100000",
                  "UID:b\r\nSUMMARY:Holiday\r\nDTSTART;VALUE=DATE:20260603\r\nDTEND;VALUE=DATE:20260604",
                  "UID:c\r\nSUMMARY:Off\r\nSTATUS:CANCELLED\r\nDTSTART:20260604T100000Z\r\nDTEND:20260604T110000Z")
        got = self.read(raw, days=20)
        self.assertEqual([(e["title"], e["starts_at"].astimezone(timezone.utc).strftime("%d %H:%M"), e["all_day"]) for e in got],
                         [("Standup", "01 04:30", False), ("Holiday", "03 00:00", True), ("Standup", "15 04:30", False)])

    def test_people(self):
        more = '\r\nATTENDEE;CN="Dana Lee":mailto:Dana@Acme.com\r\nATTENDEE;CN=omar@x.co:mailto:omar@x.co'
        got = self.read(ics(at(datetime(2026, 6, 2, 9), more=more)))[0]
        self.assertEqual(got["people"], [{"name": "Dana Lee", "email": "dana@acme.com"}, {"name": "", "email": "omar@x.co"}])

    def test_not_a_calendar(self):
        with self.assertRaises(ServiceError):
            self.read(b"<html>Sign in</html>")

    def test_only_known_calendar_services(self):
        self.assertEqual(agenda.clean_link(LINK.replace("https", "webcal")), LINK)
        for bad in ("http://calendar.google.com/x.ics", "https://127.0.0.1/x.ics", "https://calendar.google.com.evil.test/x", "file:///etc/passwd",
                    "https://u@calendar.google.com/x", "https://calendar.google.com:8080/x", "https://evil.test/calendar.google.com", ""):
            with self.assertRaises(ServiceError, msg=bad):
                agenda.clean_link(bad)

    def test_no_redirects_and_errors_never_hold_the_link(self):
        r = mock.MagicMock(status_code=302)
        r.__enter__.return_value = r
        with mock.patch("personal_ai.desk.agenda.requests.get", return_value=r) as get, self.assertRaises(ServiceError) as e:
            agenda.download(LINK)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertNotIn("SECRET", e.exception.message)


class Agenda(DeskBase):
    def setUp(self):
        super().setUp()
        self.raw = ics()
        self.deps.extra["calendar"] = lambda link: self.raw

    def add(self, space=None):
        with self.scope() as d:
            space = space or d.personal()["id"]
        return self.post("/desk/calendar", {"name": "Mine", "link": LINK, "space": str(space)})

    def test_prepares_from_the_same_space_only(self):
        acme, beta = self.client_space("Acme"), self.client_space("Beta")
        with self.scope() as d:
            for s, note in ((acme, "Likes short calls"), (beta, "Beta secret")):
                people.add(d, s, {"full_name": "Dana Lee", "email": "dana@acme.com", "notes": note})
                store.promise(d, s, what=f"Promise in {note}", other="Dana Lee")
        soon = datetime.now(timezone.utc) + timedelta(hours=3)
        self.raw = ics(at(soon, title="<b>Acme</b> review", more="\r\nATTENDEE;CN=Dana Lee:mailto:dana@acme.com"))
        self.assertEqual(self.add(acme).status_code, 303)
        text = self.client.get("/desk/calendar").text
        self.assertIn("Likes short calls", text)
        self.assertIn("Promise in Likes short calls", text)
        self.assertNotIn("Beta secret", text)
        self.assertNotIn("<b>Acme</b>", text)
        self.assertNotIn("SECRET", text)

    def test_a_failure_keeps_the_last_copy(self):
        self.raw = ics(at(datetime.now(timezone.utc) + timedelta(hours=3), title="Dentist"))
        self.add()

        def broken(link):
            raise ServiceError(503, "I couldn't reach the calendar service.")
        self.deps.extra["calendar"] = broken
        with self.scope() as d:
            c = agenda.calendars(d)[0]["id"]
        self.post(f"/desk/calendar/{c}/read", {})
        text = self.client.get("/desk/calendar").text
        self.assertIn("Dentist", text)
        self.assertIn("couldn&#39;t reach", text)

    def test_past_meetings_count_as_contact_once(self):
        with self.scope() as d:
            people.add(d, d.personal()["id"], {"full_name": "Dana", "email": "dana@acme.com"})
        past = datetime.now(timezone.utc) - timedelta(hours=5)
        self.raw = ics(at(past, more="\r\nATTENDEE:mailto:dana@acme.com"))
        self.add()
        with self.scope() as d:
            c = agenda.calendars(d)[0]["id"]
        self.post(f"/desk/calendar/{c}/read", {})
        with self.scope() as d:
            dana = people.everyone(d)[0]
            self.assertEqual(dana["last_on"], past.astimezone(zone(self.user)).date())
            self.assertEqual(len(people.touches(d, dana["id"])), 1)

    def test_read_every_half_hour_and_closed_to_others(self):
        self.add()
        calls = []
        self.deps.extra["calendar"] = lambda link: calls.append(1) or self.raw
        agenda.refresh(lambda: nullcontext(self.conn), self.user, self.deps)
        self.assertEqual(calls, [])  # read a moment ago
        with self.scope(self.make_user()):
            self.assertEqual(query(self.conn, "SELECT * FROM desk.calendars") + query(self.conn, "SELECT * FROM desk.events"), [])
        other = self.make_user()
        c2 = self.new_client()
        self.login_html(other["email"], client=c2)
        with self.scope() as d:
            c = agenda.calendars(d)[0]["id"]
        self.assertEqual(self.post(f"/desk/calendar/{c}/delete", {}, client=c2).status_code, 404)

    def test_download_leaves_the_link_out(self):
        self.add()
        with self.scope() as d:
            s = d.personal()["id"]
        text = self.client.get(f"/desk/spaces/{s}/download").text
        self.assertIn("Mine", text)
        self.assertNotIn("SECRET", text)


if __name__ == "__main__":
    unittest.main()

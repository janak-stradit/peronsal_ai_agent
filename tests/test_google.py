"""Connect Google. Google is never contacted: fake answers. Run: python -m unittest tests.test_google -v"""
from __future__ import annotations

import base64
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests

from personal_ai.db import query
from personal_ai.desk import agenda, google, mail
from tests.test_desk import DeskBase

NOW = datetime.now(timezone.utc)


def answer(status, body):
    return mock.MagicMock(status_code=status, json=lambda: body)


class Pages(DeskBase):
    def setUp(self):
        super().setUp()
        for obj in {id(x): x for x in (self.app.state.settings, self.deps.settings)}.values():
            for k, v in (("mail_key", mail.new_key()), ("google_client_id", "client-1"), ("google_client_secret", "CLIENTSECRET")):
                self.addCleanup(object.__setattr__, obj, k, getattr(obj, k))
                object.__setattr__(obj, k, v)
        self.scopes, self.posts, self.gets, self.ended = f"openid email {google.MAIL} {google.CALENDAR}", [], [], False
        for name, fake in (("requests.post", self.post_), ("requests.Session.get", lambda s, url, **k: self.get_(s, url, **k))):
            p = mock.patch(f"personal_ai.desk.google.{name}", fake)
            p.start()
            self.addCleanup(p.stop)

    def post_(self, url, data, **k):
        self.posts.append((url, data))
        if self.ended:
            return answer(400, {"error": "invalid_grant"})
        who = base64.urlsafe_b64encode(json.dumps({"email": "Me@Gmail.com"}).encode()).rstrip(b"=").decode()
        return answer(200, {"access_token": "ACCESS", "refresh_token": "REFRESHTOKEN", "scope": self.scopes, "id_token": f"x.{who}.y"})

    def get_(self, session, url, params, **k):
        self.gets.append((url, params))
        self.assertEqual(session.headers["Authorization"], "Bearer ACCESS")
        if url == google.EVENTS_API:
            soon = NOW + timedelta(hours=3)
            return answer(200, {"items": [
                {"iCalUID": "e1", "summary": "Pricing call", "start": {"dateTime": soon.isoformat()}, "end": {"dateTime": (soon + timedelta(hours=1)).isoformat()},
                 "attendees": [{"email": "me@gmail.com", "self": True}, {"email": "Dana@acme.com", "displayName": "Dana Lee"}]},
                {"id": "e2", "summary": "Holiday", "start": {"date": (NOW + timedelta(days=2)).date().isoformat()}, "end": {"date": (NOW + timedelta(days=3)).date().isoformat()}},
                {"id": "e3", "status": "cancelled"}]})
        if url == google.GMAIL_API:
            return answer(200, {"messages": [{"id": "a1"}, {"id": "a2"}, {"id": "a3"}]})
        days = {"a1": 0, "a2": 30, "a3": 40}[url.rsplit("/", 1)[1]]
        return answer(200, {"internalDate": str(int((NOW - timedelta(days=days)).timestamp() * 1000)), "labelIds": ["INBOX", "UNREAD"], "payload": {"headers": [
            {"name": "From", "value": '"Lee, Dana" <dana@acme.com>'}, {"name": "Subject", "value": f"<i>Offer</i> {days}"}, {"name": "Message-Id", "value": "<m1@acme.com>"}]}})

    def press(self, client=None):
        with self.scope() as d:
            space = str(d.personal()["id"])
        return self.post("/desk/google", {"space": space}, client=client)

    def back(self, state, client=None, **more):
        return (client or self.client).get("/desk/google/back", params={"state": state, "code": "CODE", **more}, follow_redirects=False)

    def connect(self):
        r = self.press()
        return self.back(parse_qs(urlsplit(r.headers["location"]).query)["state"][0])

    def test_connect_show_disconnect(self):
        r = self.press()
        to = urlsplit(r.headers["location"])
        q = {k: v[0] for k, v in parse_qs(to.query).items()}
        self.assertEqual((to.netloc, q["access_type"], q["code_challenge_method"]), ("accounts.google.com", "offline", "S256"))
        self.assertEqual(set(q["scope"].split()), {"openid", "email", google.MAIL, google.CALENDAR})     # view only
        self.assertTrue(q["redirect_uri"].endswith("/desk/google/back"))
        self.assertNotIn("CLIENTSECRET", r.headers["location"] + r.headers["set-cookie"])
        r = self.back(q["state"])
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/desk/mail?msg=google_connected"))
        page = self.client.get("/desk/mail").text
        for part in ("Lee, Dana", "&lt;i&gt;Offer&lt;/i&gt; 0", "me@gmail.com", "your mail and your calendar"):
            self.assertIn(part, page)
        self.assertNotIn("Offer&lt;/i&gt; 30", page)       # older than two weeks
        self.assertNotIn(f"{google.GMAIL_API}/a3", [u for u, _ in self.gets])
        self.assertTrue(all(p.get("format", "metadata") == "metadata" for _, p in self.gets))
        page = self.client.get("/desk/calendar").text
        self.assertIn("Pricing call", page)
        self.assertIn("Holiday", page)
        with self.scope() as d:
            rows = query(self.conn, "SELECT title, people, all_day FROM desk.events ORDER BY starts_at")
            self.assertEqual((rows[0]["people"], rows[1]["all_day"]), ([{"name": "Dana Lee", "email": "dana@acme.com"}], True))
            stored = query(self.conn, "SELECT secret FROM desk.google")[0]["secret"]
            g, box, cal, space = google.accounts(d)[0]["id"], mail.mailboxes(d)[0]["id"], agenda.calendars(d)[0]["id"], d.personal()["id"]
        self.assertNotIn("REFRESH", stored)
        self.assertNotIn(stored, self.client.get(f"/desk/spaces/{space}/download").text)
        self.assertEqual([self.post(f"/desk/{p}/delete", {}).status_code for p in (f"mail/{box}", f"calendar/{cal}")], [404, 404])  # only as one
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertEqual(self.post(f"/desk/google/{g}/delete", {}, client=other).status_code, 404)
        self.posts.clear()
        self.assertEqual(self.post(f"/desk/google/{g}/delete", {}).status_code, 303)
        self.assertEqual(self.posts, [(google.REVOKE, {"token": "REFRESHTOKEN"})])
        with self.scope():
            self.assertEqual([r for t in ("google", "mailboxes", "mail", "calendars", "events") for r in query(self.conn, f"SELECT 1 FROM desk.{t}")], [])

    def test_only_the_person_who_pressed_the_button(self):
        self.assertEqual(self.back("made-up").status_code, 400)                    # no button pressed
        state = parse_qs(urlsplit(self.press().headers["location"]).query)["state"][0]
        self.assertEqual(self.back("made-up").status_code, 400)
        kept = self.press().cookies.get(google.COOKIE)
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        other.cookies.set(google.COOKIE, kept)
        self.assertEqual(self.back(state, client=other).status_code, 400)
        self.assertIn("nothing is connected", self.back(state, code="", error="access_denied").text)
        self.assertEqual(self.posts, [])
        out = self.new_client().get("/desk/google/back?state=x&code=y", follow_redirects=False)
        self.assertEqual((out.status_code, out.headers["location"].split("?")[0]), (303, "/login"))

    def test_only_what_was_allowed(self):
        self.scopes = f"openid email {google.CALENDAR}"
        self.connect()
        with self.scope() as d:
            self.assertEqual((google.accounts(d)[0]["mail"], google.accounts(d)[0]["calendar"], mail.mailboxes(d)), (False, True, []))
        self.scopes = "openid email"
        r = self.connect()
        self.assertEqual(r.status_code, 400)
        self.assertIn("tick the boxes", r.text)

    def test_when_google_ends_it_and_connecting_again(self):
        self.connect()
        self.ended = True
        with self.scope() as d:
            box = mail.mailboxes(d)[0]["id"]
        self.post(f"/desk/mail/{box}/read", {})
        page = self.client.get("/desk/mail").text
        self.assertIn("Google ended this connection", page)
        self.assertIn("Lee, Dana", page)            # the last good list stays
        self.ended = False
        self.connect()
        with self.scope() as d:
            self.assertEqual([(b["problem"], b["refused"]) for b in mail.mailboxes(d)], [("", False)])
            self.assertEqual((len(google.accounts(d)), len(agenda.calendars(d))), (1, 1))

    def test_errors_hold_nothing_private_and_no_button_without_settings(self):
        with mock.patch("personal_ai.desk.google.requests.post", side_effect=requests.ConnectionError("CLIENTSECRET CODE")):
            r = self.connect()
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("CLIENTSECRET", r.text)
        self.assertIn('action="/desk/google"', self.client.get("/desk/calendar").text)
        object.__setattr__(self.app.state.settings, "google_client_id", "")
        self.assertNotIn('action="/desk/google"', self.client.get("/desk/calendar").text)
        self.assertEqual(self.press().status_code, 503)


if __name__ == "__main__":
    unittest.main()

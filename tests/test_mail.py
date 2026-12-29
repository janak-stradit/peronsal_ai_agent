"""Reading Gmail. Nothing is connected: a fake server. Run: python -m unittest tests.test_mail -v"""
from __future__ import annotations

import imaplib
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from personal_ai.db import execute, query
from personal_ai.desk import mail
from personal_ai.web.services import ServiceError
from tests.test_desk import DeskBase

PASSWORD, KEY = "abcd efgh ijkl mnop", mail.new_key()


def one(sender="Dana Lee <dana@acme.com>", subject="Hello", n=1, flags="", when="28-Dec-2026 10:00:00 +0530"):
    return (f'1 (UID {n} FLAGS ({flags}) INTERNALDATE "{when}" BODY[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)] {{99}} )'.encode(),
            f"From: {sender}\r\nSubject: {subject}\r\nMessage-ID: <m{n}@acme.com>\r\nDate: Mon, 28 Dec 2026 04:30:00 +0000\r\n\r\n".encode())


class Reading(unittest.TestCase):
    def test_headers(self):
        got = mail.read([one(flags="\\Seen"), one("=?utf-8?b?4KSc4KSo4KSV?= <j@x.in>", "=?utf-8?q?Caf=C3=A9?=", 2, when=" 8-Dec-2026 10:00:00 +0000"), one("", "", 3), (b"junk", b"\xff\xfe")])
        first = next(m for m in got if m["message_id"] == "m1@acme.com")
        self.assertEqual((first["from_name"], first["from_email"], first["subject"], first["unread"]), ("Dana Lee", "dana@acme.com", "Hello", False))
        self.assertEqual(first["sent_at"].astimezone(timezone.utc).hour, 4)
        second = next(m for m in got if m["message_id"] == "m2@acme.com")
        self.assertEqual((second["from_name"], second["subject"], second["unread"], second["sent_at"].day), ("जनक", "Café", True, 8))
        self.assertEqual(len(got), 3)

    def test_only_app_passwords(self):
        self.assertEqual(mail.clean(" Me@Gmail.com ", PASSWORD), ("me@gmail.com", "abcdefghijklmnop"))
        for a, p in (("me@gmail.com", "MyRealPassword1!"), ("me@gmail.com", ""), ("me", PASSWORD), ('a"b@gmail.com', PASSWORD), ("a@b.co\r\nX", PASSWORD)):
            with self.assertRaises(ServiceError, msg=(a, p)):
                mail.clean(a, p)

    def server(self, **more):
        box = mock.MagicMock()
        box.select.return_value = ("OK", [b"2"])
        box.uid.side_effect = lambda what, *a: ("OK", [b" ".join(str(i).encode() for i in range(1, 81))]) if what == "SEARCH" else ("OK", [one(), b")"])
        for k, v in more.items():
            getattr(box, k).side_effect = v
        return box

    def test_reads_only_headers_and_changes_nothing(self):
        box = self.server()
        with mock.patch("personal_ai.desk.mail.imaplib.IMAP4_SSL", return_value=box) as made:
            self.assertEqual(len(mail.download("me@gmail.com", "x" * 16)), 1)
        self.assertEqual(made.call_args.args[0], "imap.gmail.com")
        self.assertTrue(made.call_args.kwargs["ssl_context"].check_hostname)
        box.select.assert_called_once_with("INBOX", readonly=True)
        self.assertEqual([c.args[0] for c in box.uid.call_args_list], ["SEARCH", "FETCH"])
        self.assertIn("BODY.PEEK[HEADER.FIELDS", box.uid.call_args_list[1].args[2])
        self.assertEqual(len(box.uid.call_args_list[1].args[1].split(",")), mail.MOST)
        box.logout.assert_called_once()

    def test_errors_never_hold_the_password(self):
        for error, kind in ((imaplib.IMAP4.error("bad secretsecret"), mail.Refused), (OSError("secretsecret"), ServiceError), (imaplib.IMAP4.abort("secretsecret"), ServiceError)):
            with mock.patch("personal_ai.desk.mail.imaplib.IMAP4_SSL", return_value=self.server(login=error)), self.assertRaises(ServiceError) as e:
                mail.download("me@gmail.com", "secretsecret")
            self.assertIs(type(e.exception), kind)
            self.assertNotIn("secret", e.exception.message)


class Pages(DeskBase):
    def setUp(self):
        super().setUp()
        s = self.app.state.settings
        for obj in {id(x): x for x in (s, self.deps.settings)}.values():
            old = obj.mail_key
            object.__setattr__(obj, "mail_key", KEY)
            self.addCleanup(object.__setattr__, obj, "mail_key", old)
        self.calls, self.raw = [], [one(subject="<b>Offer</b>")]
        self.deps.extra["mail"] = self.fake
        self.addCleanup(self.deps.extra.pop, "mail", None)

    def fake(self, address, password):
        self.calls.append((address, password))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw

    def add(self, password=PASSWORD, client=None):
        with self.scope() as d:
            space = d.personal()["id"]
        return self.post("/desk/mail", {"email": "me@gmail.com", "password": password, "space": str(space)}, client=client)

    def box(self):
        with self.scope() as d:
            return mail.mailboxes(d)[0]

    def secret(self):
        with self.scope():
            return query(self.conn, "SELECT secret FROM desk.mailboxes")[0]["secret"]

    def test_connect_show_disconnect(self):
        self.assertEqual(self.add().status_code, 303)
        self.assertEqual(self.calls, [("me@gmail.com", "abcdefghijklmnop")])
        self.assertNotIn("abcdefgh", self.secret())
        page = self.client.get("/desk/mail").text
        for part in ("Dana Lee", "&lt;b&gt;Offer", "authuser=me%40gmail.com#search/rfc822msgid%3Am1%40acme.com"):
            self.assertIn(part, page)
        self.assertNotIn(self.secret(), page)
        with self.scope() as d:
            space = d.personal()["id"]
        text = self.client.get(f"/desk/spaces/{space}/download").text
        self.assertIn("dana@acme.com", text)
        self.assertNotIn(self.secret(), text)
        self.assertEqual(self.post(f"/desk/mail/{self.box()['id']}/delete", {}).status_code, 303)
        with self.scope():
            self.assertEqual(query(self.conn, "SELECT 1 FROM desk.mailboxes") + query(self.conn, "SELECT 1 FROM desk.mail"), [])

    def test_a_refused_password_is_not_saved_or_shown(self):
        self.raw = mail.Refused(422, "Google said no.")
        r = self.add()
        self.assertEqual(r.status_code, 422)
        self.assertIn("Google said no.", r.text)
        self.assertNotIn("abcd", r.text)
        r = self.add("MyRealPassword1!")
        self.assertEqual((r.status_code, "MyRealPassword1!" in r.text, len(self.calls)), (400, False, 1))
        with self.scope():
            self.assertEqual(query(self.conn, "SELECT 1 FROM desk.mailboxes"), [])

    def later(self):
        with self.scope():
            execute(self.conn, "UPDATE desk.mailboxes SET tried_at = now() - interval '1 hour'")
        mail.refresh(lambda: nullcontext(self.conn), self.user, self.deps)

    def test_reading_again_and_stopping(self):
        self.add()
        mail.refresh(lambda: nullcontext(self.conn), self.user, self.deps)
        self.assertEqual(len(self.calls), 1)      # read a moment ago
        self.raw = ServiceError(503, "I couldn't reach Gmail.")
        self.later()
        self.assertEqual((self.box()["problem"], self.box()["refused"]), ("I couldn't reach Gmail.", False))
        self.assertIn("Dana Lee", self.client.get("/desk/mail").text)   # the last good list stays
        self.raw = mail.Refused(422, "Google said no.")
        self.later()
        self.later()
        self.assertEqual(len(self.calls), 3)      # refused: not tried again by itself
        self.raw = [one(subject="Back")]
        self.post(f"/desk/mail/{self.box()['id']}/read", {})
        self.assertIn("Back", self.client.get("/desk/mail").text)
        self.assertFalse(self.box()["refused"])

    def test_closed_to_others_and_without_a_key(self):
        self.add()
        with self.scope(self.make_user()):
            self.assertEqual(query(self.conn, "SELECT 1 FROM desk.mailboxes") + query(self.conn, "SELECT 1 FROM desk.mail"), [])
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertEqual(self.post(f"/desk/mail/{self.box()['id']}/delete", {}, client=other).status_code, 404)
        out = self.new_client().get("/desk/mail", follow_redirects=False)
        self.assertEqual((out.status_code, out.headers["location"].split("?")[0]), (303, "/login"))
        self.assertFalse(mail.ready(SimpleNamespace(mail_key="")))
        with self.assertRaises(ServiceError):
            mail.connect(None, self.user, SimpleNamespace(settings=SimpleNamespace(mail_key="")), None, "me@gmail.com", PASSWORD)


if __name__ == "__main__":
    unittest.main()

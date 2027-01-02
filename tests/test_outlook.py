"""Connect Outlook, and its mail in Talk. Microsoft is never contacted: a small server on this computer stands in. Run: python -m unittest tests.test_outlook -v"""
from __future__ import annotations

import base64
import email
import email.policy
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from personal_ai.db import query
from personal_ai.desk import letters, mail, outlook
from personal_ai.web import mailtalk
from tests.test_desk import DeskBase
from tests.test_talk import Script, TalkBase, use

NOW, P = datetime.now(timezone.utc), "/desk/connections"
SECRET = "The launch code is pelican."


class Microsoft(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, status, body=b"", kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        s, body = self.server, self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/login/token":
            form = {k: v[0] for k, v in parse_qs(body).items()}
            s.forms.append(form)
            if s.ended or (form["grant_type"] == "refresh_token" and form["refresh_token"] != f"REFRESH{s.n}"):
                return self.answer(400, {"error": "invalid_grant", "error_description": "secret detail"})
            s.n += 1
            return self.answer(200, {"access_token": "ACCESS", "refresh_token": f"REFRESH{s.n}", "scope": "Mail.Read Mail.Send User.Read"})
        assert self.path == "/me/sendMail" and self.headers["Content-Type"] == "text/plain"
        s.sent.append(email.message_from_bytes(base64.b64decode(body), policy=email.policy.default))
        if s.send == 0:
            return self.connection.close()
        return self.answer(s.send)

    def do_GET(self):
        s, u = self.server, urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        s.gets.append((u.path, q))
        if self.headers["Authorization"] != "Bearer ACCESS":
            return self.answer(401)
        if u.path == "/me":
            return self.answer(200, {"mail": None, "userPrincipalName": "Me@Outlook.com"})
        if u.path == "/me/mailFolders/inbox/messages":
            return self.answer(200, {"value": [
                {"internetMessageId": "<m1@acme.co>", "from": {"emailAddress": {"name": "Ravi Shah", "address": "ravi@acme.co"}}, "subject": "Offer", "receivedDateTime": (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "isRead": False},
                {"internetMessageId": "<m2'x@acme.co>", "from": None, "subject": None, "receivedDateTime": (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "isRead": True}, {"receivedDateTime": "broken"}]})
        if u.path == "/me/messages":
            return self.answer(200, {"value": [{"id": "AAk-1_=="}]})
        if u.path == "/me/messages/AAk-1_==/$value":
            return self.answer(200, f"Content-Type: text/plain\r\n\r\n{SECRET}\r\n".encode() + b"x" * s.extra, "text/plain")
        self.answer(404)


class Outlook(DeskBase, TalkBase):
    def setUp(self):
        super().setUp()
        for obj in {id(x): x for x in (self.app.state.settings, self.deps.settings)}.values():
            for k, v in (("mail_key", KEY), ("microsoft_client_id", "client-1"), ("microsoft_client_secret", "CLIENTSECRET"), ("app_base_url", "http://testserver")):
                self.addCleanup(object.__setattr__, obj, k, getattr(obj, k))
                object.__setattr__(obj, k, v)
        s = self.ms = ThreadingHTTPServer(("127.0.0.1", 0), Microsoft)
        s.handle_error = lambda *a: None       # a big mail is cut off on purpose
        s.forms, s.gets, s.sent, s.ended, s.send, s.n, s.extra = [], [], [], False, 202, 0, 0
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        for name, path in (("LOGIN", "/login"), ("GRAPH", "/me")):
            p = mock.patch.object(outlook, name, f"http://127.0.0.1:{s.server_port}{path}")
            p.start()
            self.addCleanup(p.stop)
        mailtalk._at.clear()

    def press(self, client=None):
        r = self.post(P + "/outlook", {}, client=client)
        self.assertEqual(r.status_code, 303, r.text[-400:])
        return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}

    def back(self, client=None, **q):
        return (client or self.client).get(outlook.BACK_PATH, params={"code": "CODE", **q}, follow_redirects=False)

    def connect(self):
        r = self.back(state=self.press()["state"])
        self.assertEqual(r.headers.get("location"), P + "?msg=outlook_connected", r.text[-400:])

    def boxes(self):
        with self.scope():
            return query(self.conn, "SELECT * FROM desk.mailboxes")

    def test_connect_read_disconnect(self):
        q = self.press()
        self.assertEqual((q["redirect_uri"], q["code_challenge_method"]), ("http://testserver/desk/outlook/back", "S256"))
        self.assertNotIn("ReadWrite", q["scope"])
        self.connect()
        self.assertNotEqual(self.ms.forms[0]["code_verifier"], q["code_challenge"])
        box = self.boxes()[0]
        self.assertEqual((box["email"], box["kind"], box["problem"]), ("me@outlook.com", "outlook", ""))
        self.assertEqual(mail._lock(self.deps.settings).decrypt(box["secret"].encode()), b"REFRESH2")      # the newest key, encrypted
        page = self.client.get("/desk/mail").text
        for words in ("Ravi Shah", "Offer", "No subject", "in Outlook"):
            self.assertIn(words, page)
        self.assertNotIn(box["secret"], page + self.client.get(P).text)
        self.post(f"/desk/mail/{box['id']}/read", {})
        self.assertEqual(self.ms.n, 3)
        self.post(f"/desk/mail/{box['id']}/delete", {})
        self.assertEqual(self.boxes(), [])

    def test_only_their_own_button_connects(self):
        state = self.press()["state"]
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertEqual([self.back(state="x").status_code, self.back(client=other, state=state).status_code], [400, 400])
        self.assertIn("didn&#39;t allow it", self.back(state=self.press()["state"], error="access_denied").text)
        self.assertEqual((self.boxes(), self.ms.forms), ([], []))
        object.__setattr__(self.app.state.settings, "app_base_url", "http://127.0.0.1:8000")
        r = self.post(P + "/outlook", {})
        self.assertIn("http://localhost:8000", r.text)
        object.__setattr__(self.app.state.settings, "microsoft_client_id", "")
        self.assertEqual(self.post(P + "/outlook", {}).status_code, 503)
        self.assertNotIn(">Connect Outlook<", self.client.get(P).text)

    def test_talk_reads_and_answers(self):
        self.connect()
        self.assertIn("1 unread mail. 1: Ravi Shah, Offer.", self.say("check my mail")["say"])
        self.ms.extra = 2_000_000                              # a big attachment
        r = self.say("read the mail from ravi")
        self.assertIn("Ravi Shah wrote, Offer. " + SECRET, r["say"])
        self.assertEqual(r["screen"]["app"], "Outlook")
        script, old = Script([use("write_mail", to="", reply=True, subject="", text="Hi Ravi, yes. Sam")]), self.deps.llm_factory
        self.deps.llm_factory = lambda: script
        self.addCleanup(setattr, self.deps, "llm_factory", old)
        r = self.say("reply yes")
        self.assertEqual(self.ms.sent, [])
        self.assertNotIn(SECRET, json.dumps(script.talks, default=str))
        self.assertEqual(self.say("yes, send it", r)["say"], "Sent to Ravi Shah.")
        self.say("yes", r)
        self.assertEqual(len(self.ms.sent), 1)
        m = self.ms.sent[0]
        self.assertEqual((m["From"], m["To"], m["Subject"], m["In-Reply-To"], m.get_content().strip()), ("me@outlook.com", "ravi@acme.co", "Re: Offer", "<m1@acme.co>", "Hi Ravi, yes. Sam"))

    def test_sending_that_fails(self):
        for status, kind in ((400, letters.NotSent), (429, letters.NotSent), (503, letters.Unsure), (0, letters.Unsure)):
            self.ms.send = status
            self.assertRaises(kind, outlook.send, "ACCESS", "me@outlook.com", to="a@b.co", subject="s", body="b")

    def test_a_strangers_message_id(self):
        outlook.fetch("ACCESS", "m2'x@acme.co")
        self.assertEqual(self.ms.gets[0][1]["$filter"], "internetMessageId eq '<m2''x@acme.co>'")
        self.assertRaises(Exception, outlook.fetch, "ACCESS", 'a" or 1')

    def test_when_microsoft_ends_it(self):
        self.connect()
        self.ms.ended = True
        box = self.boxes()[0]
        self.post(f"/desk/mail/{box['id']}/read", {})
        got = self.boxes()[0]
        self.assertTrue(got["refused"])
        self.assertNotIn("secret detail", got["problem"])
        self.assertIn("Press Connect Outlook again", self.client.get(P).text)
        self.ms.ended = False
        self.connect()                                         # again, over the old one
        self.assertEqual([b["refused"] for b in self.boxes()], [False])


KEY = mail.new_key()

if __name__ == "__main__":
    unittest.main()

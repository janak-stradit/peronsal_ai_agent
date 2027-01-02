"""Mail by talking: read out, answered and sent after a yes. Gmail is never contacted. Run: python -m unittest tests.test_mail_talk -v"""
from __future__ import annotations

import json
import smtplib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from personal_ai.db import execute, query
from personal_ai.desk import letters, mail
from personal_ai.sections import ops
from personal_ai.web import mailtalk
from personal_ai.web.services import ServiceError
from tests.test_desk import DeskBase
from tests.test_talk import Script, TalkBase, use

NOW = datetime.now(timezone.utc)
SECRET = "The launch code is pelican."


def header(name, address, subject, mid, hours, seen=False):
    when = (NOW - timedelta(hours=hours)).strftime("%d-%b-%Y %H:%M:%S +0000")
    return (f'1 (FLAGS ({chr(92) + "Seen" if seen else ""}) INTERNALDATE "{when}"'.encode(),
            f"From: {name} <{address}>\r\nSubject: {subject}\r\nMessage-ID: <{mid}>\r\n\r\n".encode())


class Words(unittest.TestCase):
    def test_what_asks_for_mail(self):
        for said, want in (("Check my mail", {}), ("read my emails please", {}), ("Do I have any new mail?", {}), ("what's in my inbox", {}), ("hey, any new emails today?", {}),
                           ("read the mail from Ravi", {"who": "Ravi"}), ("any mail from Dana Lee?", {"who": "Dana Lee"}), ("read the latest mail", {"number": 0}), ("Read mail number 2", {"number": 1}),
                           ("fetch my new mails", {}), ("any new mails received?", {}), ("have I received any new email today", {}), ("check my mail again", {}), ("new mail", {}),
                           ("new mail to Ravi", None), ("what is gmail", None), ("email me the news", None), ("send a mail to Ravi", None), ("reply to the mail from Ravi", None), ("read me my news", None), ("write an email", None),
                           ("news every morning by email", None), ("the second one", None), ("next", None), ("delete my mail", None)):
            self.assertEqual(mailtalk.asked(said, False), want, said)
        for said, want in (("the second one", 1), ("next", "next"), ("read the last one", -1), ("number 3", 2)):
            self.assertEqual(mailtalk.asked(said, True), {"number": want}, said)

    def test_spoken_addresses(self):
        for said, want in (("ravi at gmail dot com", "ravi@gmail.com"), ("ravi.shah@acme.co.in", "ravi.shah@acme.co.in"), ("Ravi", ""), ("meet at noon", ""), ("a@b.co, c@d.co", "")):
            self.assertEqual(mailtalk._address(said), want, said)

    def test_the_text_of_a_mail(self):
        plain = b"Subject: x\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nHi,\r\nsee you at 5.\r\n\r\nOn Mon, 1 Jan 2027, Me wrote:\r\n> old words\r\n"
        self.assertEqual(letters.words(plain), "Hi,\nsee you at 5.")
        page = b"Content-Type: text/html\r\n\r\n<style>p{}</style><p>Hello &amp; bye</p><script>alert(1)</script><div>Two</div><blockquote>old</blockquote>"
        self.assertEqual(letters.words(page), "Hello & bye\nTwo")
        for bad in (b"", b"\xff\xfe", b"Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\nContent-Type: application/pdf\r\n\r\nzz"):
            self.assertIsInstance(letters.words(bad), str)

    def test_a_strangers_message_id_reaches_no_command(self):
        with mock.patch("imaplib.IMAP4_SSL") as imap:
            for bad in ('x"> LOGOUT', "a\r\nb", "", "a b"):
                with self.assertRaises(Exception):
                    letters.fetch("me@gmail.com", "p", bad)
            imap.assert_not_called()

    def test_what_gmail_gets_and_when_it_is_surely_not_sent(self):
        with mock.patch("smtplib.SMTP_SSL") as s:
            letters.send("me@gmail.com", "pw", to="r@x.co", subject="Re: Hi", body="Yes", reply_to="m1@x.co")
            m = s.return_value.send_message.call_args[0][0]
            self.assertEqual((m["From"], m["To"], m["In-Reply-To"], m.get_content().strip()), ("me@gmail.com", "r@x.co", "<m1@x.co>", "Yes"))
            letters.send("me@gmail.com", "pw", to="r@x.co", subject="Hi", body="Yes", reply_to="bad\r\nBcc: x@y.z")
            self.assertNotIn("Bcc", str(s.return_value.send_message.call_args[0][0]))
            for error, kind in ((smtplib.SMTPRecipientsRefused({}), letters.NotSent), (smtplib.SMTPServerDisconnected("x"), letters.Unsure), (TimeoutError(), letters.Unsure)):
                s.return_value.send_message.side_effect = error
                self.assertRaises(kind, letters.send, "me@gmail.com", "pw", to="r@x.co", subject="Hi", body="Yes")
            s.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"pw")
            self.assertRaises(letters.NotSent, letters.send, "me@gmail.com", "pw", to="r@x.co", subject="Hi", body="Yes")


class Talking(DeskBase, TalkBase):
    def setUp(self):
        super().setUp()
        for obj in {id(x): x for x in (self.app.state.settings, self.deps.settings)}.values():
            self.addCleanup(object.__setattr__, obj, "mail_key", obj.mail_key)
            object.__setattr__(obj, "mail_key", "x" * 43 + "=")
        key = mail.new_key()
        for obj in (self.app.state.settings, self.deps.settings):
            object.__setattr__(obj, "mail_key", key)
        self.sent, self.opened, self.broken = [], [], None
        self.inbox = [header("Ravi Shah", "ravi@acme.co", "Offer", "m1@acme.co", 1), header("Dana Lee", "dana@x.co", "Lunch", "m2@x.co", 2), header("Shop", "no-reply@shop.co", "Sale", "m3@shop.co", 30, True)]

        def letter(address, password, mid):
            self.opened.append(mid)
            return f"Content-Type: text/plain\r\n\r\n{SECRET} See https://x.co/y?z=1\r\n".encode()

        def send(address, password, **m):
            if self.broken:
                raise self.broken
            self.sent.append((address, password, m))
        for k, v in (("mail", lambda a, p: self.inbox), ("letter", letter), ("send_letter", send)):
            self.deps.extra[k] = v
            self.addCleanup(self.deps.extra.pop, k, None)
        mailtalk._at.clear()

    def connect(self):
        with self.scope() as d:
            space = str(d.personal()["id"])
        r = self.post("/desk/mail", {"space": space, "email": "me@gmail.com", "password": "abcd efgh ijkl mnop"})
        self.assertEqual(r.status_code, 303, r.text[-600:])

    def ai(self, *replies):
        script = Script(*[r if isinstance(r, str) else [use(r[0], **r[1])] for r in replies])
        old = self.deps.llm_factory
        self.deps.llm_factory = lambda: script
        self.addCleanup(setattr, self.deps, "llm_factory", old)
        return script

    def status(self):
        with self.scope():
            return [(m["recipient"], m["subject"], m["status"]) for m in query(self.conn, "SELECT * FROM desk.messages ORDER BY created_at")]

    def test_reading_never_asks_the_ai(self):
        self.connect()
        script = self.ai()
        r = self.say("Check my mail")
        self.assertIn("2 unread mails. 1: Ravi Shah, Offer. 2: Dana Lee, Lunch.", r["say"])
        self.assertTrue(r["private"])
        self.assertNotIn("kept", r)
        r = self.say("the second one", screen="A card with their mail. You can't see what is on it.")
        self.assertIn("Dana Lee wrote, Lunch. " + SECRET, r["say"])
        self.assertNotIn("https", r["say"])
        self.assertIn("https://x.co/y?z=1", r["screen"]["text"])
        self.assertIn("Ravi Shah wrote", self.say("read the mail from ravi")["say"])
        self.assertIn("nothing from Zed", self.say("any mail from Zed?")["say"])
        self.assertEqual((self.opened, script.talks), (["m2@x.co", "m1@acme.co"], []))
        self.ai(("read_mail", {"who": "Dana", "number": 1}), ("write_mail", {"to": "", "reply": True, "subject": "", "text": "ठीक है, कल मिलते हैं।"}))
        self.assertIn("Dana Lee wrote", self.say("so what did Dana tell me")["say"])      # a name beats a number
        self.assertEqual(self.say("जवाब दो", lang="hi")["lang"], "hi")

    def test_a_mail_that_just_came_is_there_when_they_ask(self):
        self.connect()
        self.say("check my mail")
        self.inbox.append(header("Mina", "mina@x.co", "Just now", "m9@x.co", 0))
        execute(self.conn, "UPDATE desk.mailboxes SET tried_at = now() - interval '1 minute'")
        self.assertIn("1: Mina, Just now.", self.say("check my mail again")["say"])

        def broken(a, p):
            raise ServiceError(503, "I couldn't reach Gmail.")
        self.deps.extra["mail"] = broken
        execute(self.conn, "UPDATE desk.mailboxes SET tried_at = now() - interval '1 minute'")
        self.assertIn("I couldn't reach Gmail. So this may not be the newest. You have 3", self.say("check my mail")["say"])

    def test_a_reply_goes_out_after_a_yes_and_once(self):
        self.connect()
        self.say("read the latest mail")
        script = self.ai(("write_mail", {"to": "", "reply": True, "subject": "", "text": "Hi Ravi, I agree. Sam"}))
        r = self.say("reply that I agree")
        self.assertIn("ravi@acme.co", r["say"])
        self.assertEqual((r["card"]["title"], r["card"]["yes"], self.sent), ("To Ravi Shah (ravi@acme.co)", "Yes, send it", []))
        self.assertNotIn(SECRET, json.dumps(script.talks, default=str))
        self.assertNotIn("ravi@acme.co", json.dumps(script.talks, default=str))
        done = self.say("yes, send it", r)
        self.assertEqual(done["say"], "Sent to Ravi Shah.")
        self.assertEqual(self.sent[0], ("me@gmail.com", "abcdefghijklmnop", {"to": "ravi@acme.co", "subject": "Re: Offer", "body": "Hi Ravi, I agree. Sam", "reply_to": "m1@acme.co"}))
        self.say("yes", r)                                     # the same yes again
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.status(), [("ravi@acme.co", "Re: Offer", "sent")])

    def test_changing_it_then_no(self):
        self.connect()
        first = ("write_mail", {"to": "dana", "reply": False, "subject": "Lunch", "text": "At one? Sam"})
        script = self.ai(first, ("write_mail", {**first[1], "text": "At two? Sam"}))
        a = self.say("write to Dana, lunch at one")
        b = self.say("make it two", a)
        self.assertIn("At one? Sam", script.talks[1]["system"])        # it knows its own draft
        self.assertNotIn("dana@x.co", script.talks[1]["system"])
        self.say("yes", a)                                     # a yes to the old words
        self.assertEqual(self.sent, [])
        self.assertIn("didn't send", self.say("no", b)["say"])
        self.assertEqual((self.sent, self.status()), ([], [("dana@x.co", "Lunch", "waiting")]))

    def test_who_it_goes_to(self):
        self.connect()
        with self.scope() as d:
            execute(self.conn, "INSERT INTO desk.contacts (space_id, full_name, email) VALUES (%s, 'Ravi Patel', 'rp@y.co')", (d.personal()["id"],))
        mails = [("write_mail", {"to": to, "reply": False, "subject": "Hi", "text": "Hello. Sam"}) for to in ("Ravi", "Nobody", "ravi patel", "new at y dot co")]
        self.ai(*mails)
        self.assertIn("more than one Ravi", self.say("write to Ravi")["say"])
        self.assertIn("don't have an address for Nobody", self.say("write to Nobody")["say"])
        self.assertIn("rp@y.co", self.say("write to Ravi Patel")["card"]["title"])
        self.assertIn("new@y.co", self.say("write to new at y dot co")["card"]["title"])

    def test_when_it_does_not_go_out(self):
        self.connect()
        draft = ("write_mail", {"to": "dana", "reply": False, "subject": "Lunch", "text": "At one? Sam"})
        self.ai(draft, draft, draft)
        r = self.say("write to Dana")
        ops.stop(self.conn)
        self.assertIn("stopped", self.say("yes", r)["say"])
        execute(self.conn, "DELETE FROM core.system_state WHERE key = 'stopped'")
        self.broken = letters.NotSent(422, "Gmail didn't take it.")
        self.assertIn("still on your Desk", self.say("yes", self.say("write to Dana"))["say"])
        self.assertEqual(self.status()[0][2], "waiting")
        self.broken = letters.Unsure(502, "Look in your Sent folder.")
        self.assertIn("Sent folder", self.say("yes", self.say("write to Dana"))["say"])
        self.assertEqual(self.status()[0][2], "sent")           # so it isn't sent a second time by itself

    def test_others_and_the_unconnected(self):
        self.assertIn("isn't connected", self.say("check my mail")["say"])
        script = self.ai("Hi!")
        self.say("hello there my friend")
        self.assertNotIn("write_mail", json.dumps(script.talks[0]["tools"]))
        self.connect()
        self.ai(("write_mail", {"to": "dana", "reply": False, "subject": "Lunch", "text": "At one? Sam"}))
        r = self.say("write to Dana")
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertIn("isn't connected", self.say("check my mail", client=other)["say"])
        self.say("yes", r, client=other)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()

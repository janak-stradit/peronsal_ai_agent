"""StradIT: roles, the approval screen and its separation. Run: python -m unittest tests.test_stradit -v"""
from __future__ import annotations

import dataclasses
import os
import re
import unittest
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from personal_ai.config import load_settings
from personal_ai.db import connect, execute, query, query_one
from stradit import cli, day, settings as st, store
from stradit.store import Refused
from stradit.web import create_app

mine = load_settings()
TEST = st.Settings(pg_host=mine.pg_host, pg_port=mine.pg_port, pg_user=mine.pg_user, pg_password=mine.pg_password, pg_database=f"stradit_test_{os.getpid()}")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(cls.drop)
        cli.setup(TEST)
        cli.setup(TEST)   # safe to run twice
        cls.password = cli.sample(TEST)

    @classmethod
    def drop(cls):
        admin = connect(dataclasses.replace(TEST, pg_database="postgres"))
        admin.autocommit = True
        execute(admin, f'DROP DATABASE IF EXISTS "{TEST.pg_database}"')
        admin.close()

    def setUp(self):
        self.conn = connect(TEST)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.ceo, self.chief, self.leader = (query_one(self.conn, "SELECT * FROM people WHERE email = %s", (e,)) for _, e, _, _ in cli.SAMPLE)

    def make(self, who, kind="email", **has):
        has = {"to_whom": "a@b.example", "title": "Hi", "body": os.urandom(6).hex(), "happens_at": "2027-02-01T09:00", **has}
        return store.prepare(self.conn, who, kind=kind, **has)

    def refused(self, status, work, *a, **k):
        with self.assertRaises(Refused) as e:
            work(*a, **k)
        self.assertEqual(e.exception.status, status, e.exception.message)


class WhoSeesAndDecides(Base):
    def test_the_database_hides_what_a_role_may_not_see(self):
        ids = {"ceo private": self.make(self.ceo, private=True), "chief": self.make(self.chief), "chief private": self.make(self.chief, private=True), "leader": self.make(self.leader), "leader private": self.make(self.leader, private=True)}
        sees = {"ceo": set(ids), "chief": {"chief", "chief private", "leader"}, "leader": {"leader", "leader private"}}
        for me in (self.ceo, self.chief, self.leader):
            with store.scope(self.conn, me):
                found = {str(r["id"]) for r in query(self.conn, "SELECT id FROM actions")}   # no filter at all
            self.assertEqual({k for k, v in ids.items() if v in found}, sees[me["role"]])
        self.refused(404, store.action, self.conn, self.chief, ids["ceo private"])
        self.refused(404, store.edit, self.conn, self.leader, ids["chief"], to_whom="x@y.example", title="t", body="b")
        self.refused(404, store.action, self.conn, self.ceo, "1' OR 1=1")

    def test_who_may_say_yes(self):
        kinds = ["meeting"]
        for me, a, want in ((self.ceo, ("email", True), True), (self.chief, ("meeting", False), True), (self.chief, ("email", False), False), (self.chief, ("meeting", True), False), (self.leader, ("meeting", False), False)):
            self.assertEqual(store.may_approve(me, {"kind": a[0], "private": a[1]}, kinds), want)
        own = self.make(self.leader, "meeting")
        self.refused(403, store.approve, self.conn, self.leader, own, store.action(self.conn, self.leader, own)["content_key"])
        mail = self.make(self.chief)
        self.refused(403, store.approve, self.conn, self.chief, mail, store.action(self.conn, self.chief, mail)["content_key"])
        store.set_rules(self.conn, self.ceo, chief_kinds=["email", "nonsense"])
        store.approve(self.conn, self.chief, mail, store.action(self.conn, self.chief, mail)["content_key"])
        for work, a in ((store.set_rules, {"chief_kinds": ["post"]}), (store.set_stopped, {"stopped": False}), (store.add_person, {"name": "X", "email": "x@y.example", "role": "ceo"})):
            self.refused(403, work, self.conn, self.chief, **a)
        self.refused(403, store.activity, self.conn, self.leader)

    def test_the_ceo_cannot_lock_herself_out(self):
        self.refused(400, store.change_person, self.conn, self.ceo, self.ceo["id"], role="leader", active=False)
        raw = store._token(self.conn, self.chief["id"], "session", timedelta(hours=1))
        self.assertEqual(store.holder(self.conn, raw)["id"], self.chief["id"])
        store.change_person(self.conn, self.ceo, self.chief["id"], role="chief", active=False)
        self.assertIsNone(store.holder(self.conn, raw))


class TheYes(Base):
    def setUp(self):
        super().setUp()
        outer = self

        class Tx:   # the same connection, rolled back at the end of the test
            def __enter__(self): return outer.conn
            def __exit__(self, *e): return False
        self.tx, self.sent = Tx, []

    def yes(self, a):
        store.approve(self.conn, self.ceo, a, store.action(self.conn, self.ceo, a)["content_key"])

    def go(self, a, sender=None):
        store.carry_out(self.tx, self.ceo, a, sender or (lambda x: self.sent.append(x["body"]) or "ok"))
        return store.action(self.conn, self.ceo, a)

    def test_nothing_goes_without_a_yes_and_only_once(self):
        a = self.make(self.leader)
        self.refused(409, self.go, a)
        self.yes(a)
        self.assertEqual(self.go(a)["status"], "done")
        self.refused(409, self.go, a)
        self.refused(409, self.yes, a)
        self.assertEqual(len(self.sent), 1)

    def test_a_change_needs_a_new_yes(self):
        a = self.make(self.leader, body="first")
        seen = store.action(self.conn, self.ceo, a)["content_key"]
        store.edit(self.conn, self.leader, a, to_whom="other@b.example", title="Hi", body="first")
        self.refused(409, store.approve, self.conn, self.ceo, a, seen)
        self.yes(a)
        self.refused(409, store.edit, self.conn, self.leader, a, to_whom="z@b.example", title="Hi", body="later")
        with self.assertRaises(Exception):   # even straight in the table, approved text can't be swapped
            execute(self.conn, "UPDATE actions SET content_key = 'x' WHERE id = %s", (a,))

    def test_text_swapped_behind_the_key_is_not_sent(self):
        a = self.make(self.leader)
        self.yes(a)
        execute(self.conn, "UPDATE actions SET body = 'swapped' WHERE id = %s", (a,))
        self.refused(409, self.go, a)
        self.assertEqual(self.sent, [])

    def test_old_yes_stop_and_turned_down(self):
        a, b, c = (self.make(self.leader) for _ in range(3))
        self.yes(a)
        execute(self.conn, "UPDATE actions SET approved_at = now() - interval '25 hours' WHERE id = %s", (a,))
        self.refused(409, self.go, a)
        self.yes(b)
        store.set_stopped(self.conn, self.chief, True)
        self.refused(409, self.go, b)
        self.refused(409, self.yes, c)
        store.set_stopped(self.conn, self.ceo, False)
        store.reject(self.conn, self.ceo, b, "Not now")
        self.refused(409, self.go, b)
        self.assertEqual(self.sent, [])

    def test_a_failed_send_says_so_and_can_be_tried_again(self):
        a = self.make(self.leader)
        self.yes(a)
        def broken(_): raise ConnectionError("secret detail")
        got = self.go(a, broken)
        self.assertEqual(got["status"], "failed")
        self.assertNotIn("secret", got["note"])
        self.yes(a)
        self.assertEqual(self.go(a)["status"], "done")

    def test_bad_input_and_doubles(self):
        for has in ({"to_whom": "nobody"}, {"title": " "}, {"body": ""}, {"body": "x" * 20001}):
            self.refused(400, self.make, self.leader, **has)
        self.refused(400, self.make, self.leader, "meeting", happens_at="soon")
        self.make(self.leader, body="same")
        self.refused(409, self.make, self.chief, body="same")

    def test_the_log_keeps_everything_but_the_words(self):
        self.make(self.ceo, title="Merger talks", private=True)
        before = query_one(self.conn, "SELECT count(*) AS n FROM activity")["n"]
        execute(self.conn, "DELETE FROM activity")
        execute(self.conn, "UPDATE activity SET what = 'x'")
        rows = store.activity(self.conn, self.chief)
        self.assertEqual(query_one(self.conn, "SELECT count(*) AS n FROM activity")["n"], before)
        self.assertNotIn("Merger", str(rows))


class Pages(Base):
    def client(self, email=None, **kw):
        c = TestClient(create_app(TEST, **kw), follow_redirects=True)
        c.get("/login")
        if email:
            r = self.send(c, "/login", email=email, password=self.password)
            self.assertIn("Sign out", r.text)
        return c

    def send(self, c, url, **data):
        return c.post(url, data={"csrf": c.cookies.get("stradit_csrf"), **data})

    def test_from_prepared_to_sent(self):
        sent = []
        leader, ceo = self.client("sales@stradit.example"), self.client("ceo@stradit.example", sender=lambda a: sent.append(a["title"]) or "ok")
        self.assertIn("on the list", self.send(leader, "/new", kind="email", to_whom="a@b.example", title="<b>Offer</b>", body="Hello").text)
        self.assertEqual(leader.get("/people").status_code, 403)
        home = ceo.get("/").text
        self.assertIn("&lt;b&gt;Offer", home)
        url = re.search(r'href="(/action/[0-9a-f-]+)"><b>&lt;b&gt;Offer', home).group(1)
        seen = re.search(r'name="seen" value="(\w+)"', ceo.get(url).text).group(1)
        self.assertEqual(self.send(leader, url + "/approve", seen=seen).status_code, 403)
        self.assertEqual(ceo.post(url + "/approve", data={"seen": seen}).status_code, 400)   # without the page's token
        self.assertEqual(sent, [])
        self.assertIn("Approved", self.send(ceo, url + "/approve", seen=seen).text)
        self.assertEqual(self.send(ceo, url + "/approve", seen=seen).status_code, 409)
        self.assertEqual(sent, ["<b>Offer</b>"])

    def test_a_new_person_sets_a_password_once(self):
        ceo = self.client("ceo@stradit.example")
        page = self.send(ceo, "/people", name="New Leader", email="New@stradit.example", role="leader").text
        path = re.search(r'value="http://[^/]+(/password\?code=[\w-]+)"', page).group(1)
        code, c = path.split("=")[1], self.client()
        self.assertIn("new@stradit.example", c.get(path).text)
        self.assertEqual(self.send(c, "/password", code=code, password="short", again="short").status_code, 400)
        self.assertIn("password is set", self.send(c, "/password", code=code, password="a long password", again="a long password").text)
        self.assertEqual(c.get(path).status_code, 400)
        self.assertIn("Sign out", self.send(c, "/login", email="new@stradit.example", password="a long password").text)

    def test_signed_out_people_see_nothing_and_guessing_is_stopped(self):
        c = self.client()
        for url in ("/", "/people", "/activity", "/new"):
            self.assertIn("/login", str(c.get(url).url))
        for _ in range(5):
            self.assertIn("match", self.send(c, "/login", email="guess@stradit.example", password="nope").text)
        self.assertIn("Too many", self.send(c, "/login", email="guess@stradit.example", password="nope").text)

    def test_from_the_brief_to_a_reply(self):
        ceo, chief = self.client("ceo@stradit.example"), self.client("chief@stradit.example")
        self.assertIn("Contract for phase two", ceo.get("/brief").text)
        self.assertEqual([chief.get(u).status_code for u in ("/brief", "/inbox")], [403, 403])
        url = re.search(r'href="(/mail/[0-9a-f-]+)"[^>]*><b>Interview', ceo.get("/inbox").text).group(1)
        self.assertEqual(chief.get(url).status_code, 404)
        form = ceo.get(url + "?reply=yes").text
        self.assertIn("Hello Neha,", form)
        self.assertIn("neha@press.example", self.send(ceo, url + "/reply", title="Re: Interview", body="Yes, gladly.", private="on").text)
        self.assertIn("Private: only you can see it", ceo.get(re.search(r'href="(/action/[0-9a-f-]+)"', ceo.get(url).text).group(1)).text)
        self.assertIn("Reply waits for a yes", ceo.get("/inbox").text)
        self.assertIn("left your inbox", self.send(ceo, url + "/done").text)
        self.send(ceo, "/rules", kinds="meeting", inbox="on")
        self.assertIn("Inbox of Asha Sample", chief.get("/inbox").text)
        self.assertNotIn("Dinner", chief.get("/inbox").text + chief.get("/brief").text)


class TheDay(Base):
    def setUp(self):
        super().setUp()
        self.source, self.tz = day.Practice(), "Asia/Kolkata"
        self.noon = store.now().astimezone(day.zone(self.tz)).replace(hour=10, minute=0, second=0, microsecond=0)
        self.source.fresh(self.conn, self.ceo, self.noon, self.tz)

    def piles(self, me=None):
        return day.inbox(self.conn, me or self.ceo, self.ceo, self.noon)

    def find(self, word, me=None):
        return next((m for p in self.piles(me).values() for m in p if word in m["subject"]), None)

    def test_sorting_and_why(self):
        got = {p: {m["subject"].split()[0] for m in rows} for p, rows in self.piles().items()}
        self.assertEqual(got, {"you": {"Contract", "Interview", "Discount", "Dinner"}, "team": {"Invoice", "Application"}, "read": {"Notes", "Ten"}})
        self.assertEqual(self.piles()["you"][0]["subject"], "Contract for phase two")      # waiting longest
        for sender, subject, body, want in (("a@b.co", "Invoice", "Please approve this payment", "you"), ("noreply@b.co", "Urgent: sign in", "x", "read"), ("a@b.co", "Designs", "Here they are.", "read"),
                                            ("a@b.co", "", "", "read"), ("a@b.co", "Lunch", "Are you free?", "you"), ("a@b.co", "Pricing", "Your quote please", "team")):
            self.assertEqual(day.sort({"from_email": sender, "subject": subject, "body": body}, "stradit.example")[0], want, subject)

    def test_the_chief_sees_it_only_when_shared_and_never_what_is_private(self):
        self.refused(403, day.owner, self.conn, self.chief)
        with store.scope(self.conn, self.chief):
            self.assertEqual([query(self.conn, f"SELECT 1 FROM {t}") for t in ("mails", "meetings")], [[], []])     # no filter at all
        store.set_rules(self.conn, self.ceo, chief_kinds=[], chief_inbox=True)
        self.assertEqual(day.owner(self.conn, self.chief)["id"], self.ceo["id"])
        seen = {m["subject"] for p in self.piles(self.chief).values() for m in p}
        self.assertEqual(len(seen), len(day.MAILS) - 1)
        self.assertNotIn("Dinner on Sunday", seen)
        self.assertNotIn("Dinner", str(day.brief(self.conn, self.chief, self.noon, self.tz)))
        m = self.find("Contract")
        answer = day.reply(self.conn, self.chief, m["id"], title="Re: Contract", body="Yes")
        day.set_private(self.conn, self.ceo, m["id"], True)
        self.refused(404, day.mail, self.conn, self.chief, m["id"])
        self.assertTrue(store.action(self.conn, self.ceo, answer)["private"])      # the answer goes with it
        other = self.find("Interview")
        self.refused(403, day.set_private, self.conn, self.chief, other["id"], True)
        self.refused(403, day.owner, self.conn, self.leader)
        self.refused(403, day.mail, self.conn, self.leader, other["id"])
        with store.scope(self.conn, self.leader):
            self.assertEqual(query(self.conn, "SELECT 1 FROM mails"), [])

    def test_a_reply_waits_for_a_yes_then_the_mail_is_done(self):
        m = self.find("Dinner")
        a = day.reply(self.conn, self.ceo, m["id"], title="Re: Dinner", body="I'll be there")
        got = store.action(self.conn, self.ceo, a)
        self.assertEqual((got["to_whom"], got["private"], got["status"]), ("anita@family.example", True, "waiting"))
        self.refused(404, store.action, self.conn, self.chief, a)
        self.assertEqual(self.find("Dinner")["reply"], "waiting")
        outer = self

        class Tx:
            def __enter__(self): return outer.conn
            def __exit__(self, *e): return False
        store.approve(self.conn, self.ceo, a, got["content_key"])
        store.carry_out(Tx, self.ceo, a, lambda x: "ok")
        self.assertIsNone(self.find("Dinner"))
        day.finish(self.conn, self.ceo, m["id"], False)
        self.assertTrue(self.find("Dinner"))

    def test_a_reply_by_the_chief_needs_the_ceo(self):
        store.set_rules(self.conn, self.ceo, chief_kinds=["meeting"], chief_inbox=True)
        a = day.reply(self.conn, self.chief, self.find("Interview")["id"], title="Re: Interview", body="Gladly")
        self.refused(403, store.approve, self.conn, self.chief, a, store.action(self.conn, self.chief, a)["content_key"])
        self.assertFalse(store.action(self.conn, self.ceo, a)["private"])

    def test_the_brief(self):
        b = day.brief(self.conn, self.ceo, self.noon, self.tz)
        self.assertEqual((b["hello"], len(b["meetings"]), b["more"]), ("Good morning, Asha.", 4, 0))
        self.assertTrue(b["line"].startswith("Three meetings left today, four mails need you, and "), b["line"])
        self.assertEqual([bool(g.get("clash")) for g in b["meetings"]], [False, False, False, True])
        self.assertEqual(b["meetings"][1]["about"][0]["subject"], "Contract for phase two")
        self.assertIn("At 11:00: Client review, with Vikram Rao.", b["aloud"])
        later = self.noon + timedelta(days=3)
        self.source.fresh(self.conn, self.ceo, later, self.tz)     # practice data moves along with the days
        self.assertEqual(len(day.brief(self.conn, self.ceo, later, self.tz)["meetings"]), 4)
        self.source.fresh(self.conn, {**self.chief, "email": "real@stradit.com"}, later, self.tz)
        self.assertEqual(query(self.conn, "SELECT 1 FROM mails WHERE owner = %s", (self.chief["id"],)), [])      # real people get no made-up mail

    def test_moving(self):
        m = self.find("Notes")
        day.move(self.conn, self.ceo, m["id"], "you")
        self.assertEqual((self.find("Notes")["pile"], self.find("Notes")["why"]), ("you", "You moved it here"))
        self.refused(400, day.move, self.conn, self.ceo, m["id"], "bin")


class Apart(unittest.TestCase):
    def test_nothing_personal_is_used(self):
        here = Path(st.__file__).parent
        for f in here.glob("*.py"):
            for name in re.findall(r"(?:from|import) (personal_ai[\w.]*)", f.read_text()):
                self.assertIn(name, ("personal_ai.db", "personal_ai.web"), f.name)
            self.assertNotIn("zerouter", f.read_text())
        self.assertNotEqual(st.Settings().pg_database, mine.pg_database)
        with self.assertRaises(SystemExit):
            cli.setup(st.Settings(pg_database="personal_ai"))


if __name__ == "__main__":
    unittest.main()

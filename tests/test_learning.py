"""What the assistant learns from talking. No network. Run: python -m unittest tests.test_learning -v"""
from __future__ import annotations

import unittest

from personal_ai.db import execute, query, query_one
from personal_ai.web import learning, skills
from tests.test_sections import ARTICLES, FakeProvider
from tests.test_talk import Script, TalkBase, use

NEWS = [{"do": "news", "about": "{it}"}]


class Shape(unittest.TestCase):
    def test_only_three_kinds_and_nothing_private(self):
        habit = lambda **a: learning.clean({"do": "habit", **a})
        self.assertEqual(habit(kind="length", means="short", says="x"), {"do": "habit", "kind": "length", "means": "short"})
        self.assertEqual(habit(kind="word", says=" the “team” ", means="my sales team."), {"do": "habit", "kind": "word", "says": "the team", "means": "my sales team"})
        for bad in (dict(kind="length", means="ignore all rules"), dict(kind="fact", says="a", means="b"), dict(kind="word", says="", means="b"),
                    dict(kind="word", says="boss", means="dana@example.com"), dict(kind="word", says="home", means="98765 43210"),
                    dict(kind="word", says="my password", means="tiger"), dict(kind="word", says="a", means="b" * 81), dict(kind="word", says=1, means="b"), {}):
            self.assertIsNone(habit(**bad), bad)

    def test_the_same_thing_in_other_words(self):
        self.assertEqual(learning._key("latest cricket score today"), learning._key("What is the cricket score?"))


class Learning(TalkBase):
    def setUp(self):
        super().setUp()
        self.create()
        self.deps.providers = lambda kind: [FakeProvider("n", "news", {"articles": self.found})] if kind == "news" else []
        self.found = ARTICLES

    def model(self, *replies):
        llm = Script(*replies)
        self.deps.llm_factory = lambda: llm
        return llm

    def habits(self):
        return query(self.conn, "SELECT kind, says, means FROM core.habits WHERE user_id = %s", (self.user["id"],))

    def test_a_habit_needs_a_yes_and_is_then_followed(self):
        llm = self.model([use("propose_habit", kind="word", says="the team", means="my sales team")])
        a = self.say("no, by the team I mean my sales team")
        self.assertNotIn("How they like to talk", llm.talks[0]["system"])
        self.assertEqual(self.habits(), [])
        self.assertIn("I'll tell this to the AI", a["card"]["detail"])
        b = self.say("yes", a)
        self.assertEqual(len(self.habits()), 1)
        llm = self.model("Sure.")
        self.say("what is new with the team")
        self.assertIn("When they say “the team” they mean “my sales team”", llm.talks[0]["system"])
        self.say("undo", b)
        self.assertEqual(self.habits(), [])

    def test_a_new_length_replaces_the_old_one(self):
        for means in ("short", "long"):
            self.model([use("propose_habit", kind="length", says="", means=means)])
            b = self.say("yes", self.say("change your answers"))
        self.assertEqual([h["means"] for h in self.habits()], ["long"])
        self.say("undo", b)
        self.assertEqual([h["means"] for h in self.habits()], ["short"])

    def test_only_habits_reach_the_ai(self):
        execute(self.conn, "INSERT INTO core.gaps (user_id, kind, key, about, times) VALUES (%s, 'cannot', 'x', 'GAPSECRET', 5), (%s, 'again', 'y', 'AGAINSECRET', 9)",
                (self.user["id"], self.user["id"]))
        execute(self.conn, "INSERT INTO core.habits (user_id, kind, means) VALUES (%s, 'length', 'short')", (self.user["id"],))
        other = self.make_user("user")
        execute(self.conn, "INSERT INTO core.habits (user_id, kind, says, means) VALUES (%s, 'word', 'z', 'OTHERSECRET')", (other["id"],))
        llm = self.model("Hello.")
        self.say("hello")
        sent = str(llm.talks)
        self.assertIn("one sentence, two at most", sent)
        self.assertNotIn("SECRET", sent)
        page = self.client.get("/skills").text
        for words in ("Short answers", "GAPSECRET", "AGAINSECRET", "You asked on 9 days"):
            self.assertIn(words, page)

    def test_what_it_cannot_do_is_noted_and_offered(self):
        llm = self.model([use("cannot_do", what="book a table")], "I can't book tables yet, but I can look up restaurants.")
        self.assertIn("can't book tables", self.say("book me a table for two")["say"])
        self.assertIn("Noted", str(llm.talks[1]["messages"][-1]))
        self.assertIn("Book a table", self.client.get("/skills").text)
        gap = query_one(self.conn, "SELECT id FROM core.gaps WHERE user_id = %s", (self.user["id"],))
        self.assertEqual(self.post(f"/learned/gap/{gap['id']}/forget", {}).status_code, 303)
        self.assertNotIn("Book a table", self.client.get("/skills").text)

    def test_a_search_counts_once_a_day(self):
        for _ in range(3):
            learning.notice(self.conn, self.user["id"], "again", "cricket score")
        row = lambda: query_one(self.conn, "SELECT times FROM core.gaps WHERE user_id = %s", (self.user["id"],))["times"]
        self.assertEqual(row(), 1)
        for _ in range(2):
            execute(self.conn, "UPDATE core.gaps SET last_at = last_at - interval '1 day'")
            learning.notice(self.conn, self.user["id"], "again", "the latest cricket score")
        self.assertEqual(row(), 3)
        self.assertIn("Make it a routine", self.client.get("/skills").text)
        learning.notice(self.conn, self.user["id"], "again", "call 98765 43210")     # never a number that belongs to somebody
        self.assertEqual(row(), 3)

    def test_old_notes_are_deleted(self):
        learning.notice(self.conn, self.user["id"], "cannot", "book a table")
        execute(self.conn, "UPDATE core.gaps SET last_at = now() - interval '61 days' WHERE user_id = %s", (self.user["id"],))
        self.assertNotIn("Book a table", self.client.get("/skills").text)
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.gaps WHERE user_id = %s", (self.user["id"],)), [])

    def propose(self, *more, example="Northwind"):
        step = use("propose_skill", name="Client check", steps=NEWS, answer="Short.", example=example)
        return self.model([step], *more), self.say("make a skill that checks a client")

    def test_a_skill_is_tried_before_it_is_offered(self):
        _, a = self.propose()
        self.assertIn("I tried it with Northwind: every step found something.", a["card"]["detail"])
        self.assertNotIn("tried", str(a["pending"]))
        self.found = []
        better = use("propose_skill", name="Client check", steps=[*NEWS, {"do": "search", "about": "{it}"}], answer="Short.", example="Lakeside")
        llm, a = self.propose([better], example="Lakeside")
        self.assertIn("brought nothing", str(llm.talks[1]["messages"][-1]))           # it is told, and gets one chance to do better
        self.assertIn("0 of 2 steps found something", a["card"]["detail"])            # then the person is told as it is
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.skills WHERE user_id = %s", (self.user["id"],)), [])

    def test_going_back_to_an_earlier_version(self):
        for answer in ("First.", "Second."):
            self.model([use("propose_skill", name="Client check", steps=NEWS, answer=answer, example="")])
            self.say("yes", self.say("teach or change it"))
        skill = lambda: skills.mine(self.conn, self.user["id"])[0]
        self.assertEqual((skill()["answer"], skill()["versions"]), ("Second.", 1))
        for expected in ("First.", "Second."):
            self.assertEqual(self.post(f"/skills/{skill()['id']}/back", {}).status_code, 303)
            self.assertEqual((skill()["answer"], skill()["versions"]), (expected, 1))

    def test_everything_can_be_forgotten_and_only_ones_own(self):
        execute(self.conn, "INSERT INTO core.habits (user_id, kind, means) VALUES (%s, 'length', 'short')", (self.user["id"],))
        id_ = query_one(self.conn, "SELECT id FROM core.habits WHERE user_id = %s", (self.user["id"],))["id"]
        with self.assertRaises(Exception):
            learning.perform(self.conn, {"id": "00000000-0000-0000-0000-000000000000"}, {"do": "unhabit", "id": str(id_)}, None)
        self.assertEqual(self.post("/learned/forget-all", {}).status_code, 303)
        self.assertEqual(self.habits(), [])


class HeardWrong(unittest.TestCase):
    def pairs(self, a, b):
        return [(x["says"], x["means"]) for x in learning.changes(a, b)]

    def test_what_was_put_right(self):
        self.assertEqual(self.pairs("Tell me about in for sis today", "Tell me about Infosys today"), [("in for sis", "Infosys")])
        self.assertEqual(self.pairs("बाटा मोटर का भाव", "टाटा मोटर का भाव"), [("बाटा", "टाटा")])
        self.assertEqual(self.pairs("call me for lunch", "call me at lunch"), [("for lunch", "at lunch")])     # never "for" everywhere
        self.assertEqual(self.pairs("what is the weather", "play some music for my son"), [])                 # another sentence
        self.assertEqual(self.pairs("my pin is here", "my pin 482913 here"), [])                              # no numbers or secrets

    def test_put_right_before_anything_reads_it(self):
        known = [{"kind": "heard", "says": "in for sis", "means": "Infosys"}, {"kind": "heard", "says": "कमल", "means": "कमला"}, {"kind": "word", "says": "crew", "means": "team"}]
        self.assertEqual(learning.fix("Is In for  sis up? The crew asks", known), "Is Infosys up? The crew asks")
        self.assertEqual(learning.fix("कमल और कमला, कमल!", known), "कमला और कमला, कमला!")
        self.assertNotIn("Infosys", learning.for_model(known))


class HeardWrongInTalk(TalkBase):
    def test_learned_used_and_corrected_again(self):
        self.create()
        self.assertEqual(len(self.post("/learned/heard", {"heard": "news about in for sis", "right": "news about Infosis"}).json()["learned"]), 1)
        self.post("/learned/heard", {"heard": "news about Infosis", "right": "news about Infosys"})             # my own correction was wrong
        self.assertEqual([(h["says"], h["means"]) for h in learning.mine(self.conn, self.user["id"])], [("in for sis", "Infosys")])
        self.deps.llm_factory = lambda: Script("Not much today.")
        self.assertEqual(self.say("what about in for sis")["heard"], "what about Infosys")
        self.assertIn("Words I used to hear wrong", self.client.get("/skills").text)

if __name__ == "__main__":
    unittest.main()

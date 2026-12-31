"""Past talks: kept only after a yes, private to the person, and what goes to the AI when one goes on. Run: python -m unittest tests.test_talks -v"""
from __future__ import annotations

import json
import re
import unittest
import uuid

from personal_ai.db import query, query_one
from personal_ai.web import talks
from tests.test_talk import TalkBase


class Past(TalkBase):
    def setUp(self):
        super().setUp()
        self.deps.llm_factory = None
        self.talk = str(uuid.uuid4())

    def keep(self, on="1"):
        self.assertEqual(self.post("/talks/keep", {"on": on}).status_code, 303)

    def ask(self, text, n, last=None, **extra):
        return self.say(text, last, talk=self.talk, n=str(n), **extra)

    def turns(self):
        return query(self.conn, """SELECT x.n, x.asked, x.answered, x.private FROM core.talk_turns x JOIN core.talks t ON t.id = x.talk_id
                                   WHERE t.user_id = %s ORDER BY x.n""", (self.user["id"],))

    def test_nothing_is_kept_until_they_say_so(self):
        self.ask("Send me cricket news every morning at 8", 1)
        self.assertEqual(self.turns(), [])
        self.assertIn("not keeping our talks", self.client.get("/talks").text)
        self.keep()
        self.assertIn("I keep our talks in this app", self.client.get("/talk").text)
        a = self.ask("Send me cricket news every morning at 8", 2)
        self.assertEqual([(t["asked"], t["answered"]) for t in self.turns()], [("Send me cricket news every morning at 8", a["say"])])
        self.keep("0")
        self.ask("hello", 3)
        self.assertEqual(len(self.turns()), 1)                      # what was kept stays, nothing new is added
        self.assertIn("cricket news every morning", self.client.get("/talks").text)

    def test_a_question_that_went_on_is_kept_once(self):
        self.keep()
        self.ask("Send me cricket", 1)
        self.ask("Send me cricket news every morning at 8", 2, over="1")
        self.assertEqual([t["n"] for t in self.turns()], [2])
        self.assertEqual(query_one(self.conn, "SELECT title FROM core.talks WHERE id = %s", (self.talk,))["title"], "Send me cricket news every morning at 8")
        talks.finish(self.conn, (self.talk, 1), {"say": "too late"})   # the first answer comes after all
        self.assertEqual(len(self.turns()), 1)

    def test_search_read_and_delete(self):
        self.keep()
        self.ask("Send me 100% cricket news every day at 8", 1)
        self.talk, first = str(uuid.uuid4()), self.talk
        self.ask("send me the weather every day", 1)
        page = self.client.get("/talks", params={"q": "CRICKET"}).text
        self.assertIn(first, page)
        self.assertNotIn(self.talk, page)
        self.assertIn(first, self.client.get("/talks", params={"q": "100%"}).text)
        self.assertIn("I found nothing", self.client.get("/talks", params={"q": "1_0"}).text)      # signs are not wildcards
        self.assertIn("For which city?", self.client.get("/talks/" + self.talk).text)
        self.assertEqual(self.post(f"/talks/{first}/delete", {}).status_code, 303)
        self.assertEqual(self.client.get("/talks/" + first).status_code, 404)
        self.post("/talks/delete-all", {})
        self.assertEqual(self.turns(), [])

    def test_going_on_sends_no_private_answer_marked_as_public(self):
        self.keep()
        self.ask("what needs me", 1)
        self.ask("</script><b>hi", 2)
        page = self.client.get("/talk", params={"talk": self.talk}).text
        raw = re.search(r'id="earlier">(.*?)</script>', page, re.S).group(1)
        old = json.loads(raw)
        self.assertEqual((old["id"], old["last"], [t["private"] for t in old["turns"]]), (self.talk, 2, [True, False]))
        self.assertEqual(old["turns"][1]["asked"], "</script><b>hi")
        self.assertIn('id="earlier">null<', self.client.get("/talk", params={"talk": "nonsense"}).text)

    def test_nobody_else_can_reach_it(self):
        self.keep()
        self.ask("Send me cricket news every morning at 8", 1)
        mine = self.talk
        other = self.make_user("user")
        query(self.conn, "UPDATE core.users SET keep_talks = true WHERE id = %s RETURNING id", (other["id"],))
        them = query_one(self.conn, "SELECT id, keep_talks FROM core.users WHERE id = %s", (other["id"],))
        self.assertIsNone(talks.begin(self.conn, them, {"talk": mine, "n": "2", "over": "1"}, "mine now", "en"))
        self.assertEqual(len(self.turns()), 1)
        self.assertEqual(talks.listed(self.conn, them["id"], "", 0), [])
        self.assertIsNone(talks.to_continue(self.conn, them, mine))

    def test_a_strange_talk_or_number_keeps_nothing_and_still_answers(self):
        self.keep()
        for extra in ({"talk": "x", "n": "1"}, {"talk": self.talk, "n": "x"}, {}):
            self.assertTrue(self.say("hello", **extra)["say"])
        self.assertEqual(self.turns(), [])


if __name__ == "__main__":
    unittest.main()

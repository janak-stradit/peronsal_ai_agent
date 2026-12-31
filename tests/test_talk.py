"""The two-way conversation. No network and no real model: scripted answers. Run: python -m unittest tests.test_talk -v"""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace as NS

from personal_ai.db import query, query_one
from personal_ai.llm import CallRecord, CallResult, RefusalError
from personal_ai.web import accounts as acc
from personal_ai.web import talk
from tests.test_sections import NEWS_JSON, FakeLLM, SectionsTestBase


def use(name, /, **args):
    return NS(type="tool_use", id=f"t_{name}", name=name, input=args)


class Script(FakeLLM):
    """Answers with the given replies in turn: text, or tool calls. Summaries still get news JSON."""
    def __init__(self, *replies):
        super().__init__(NEWS_JSON)
        self.replies, self.talks = list(replies), []

    def create(self, **kw):
        if "tools" not in kw:
            return super().create(**kw)
        self.talks.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        content = [NS(type="text", text=reply)] if isinstance(reply, str) else list(reply)
        response = NS(content=content, stop_reason="end_turn" if isinstance(reply, str) else "tool_use")
        return CallResult(response=response, responses=[response], records=[CallRecord(model="claude-sonnet-5-5", input_tokens=1000, output_tokens=100)])


class Words(unittest.TestCase):
    def test_only_a_plain_yes_is_a_yes(self):
        for t in ("Yes", "yes please", "Yeah, go ahead.", "OK do it", "sure, sounds good", "that's right", "Yes, set it up"):
            self.assertEqual(talk.answer(t), "yes", t)
        for t in ("No", "no thanks", "don't do it", "cancel that", "actually forget about it", "not now", "Never mind"):
            self.assertEqual(talk.answer(t), "no", t)
        for t in ("yes but make it 8", "make it eight", "yes no", "what do you mean", "", "that", "yes delete everything"):
            self.assertEqual(talk.answer(t), "", t)

    def test_times_and_days(self):
        for t, want in (("make it 8", "08:00"), ("at 8:30 pm", "20:30"), ("every evening at 7", "19:00"), ("7 a.m.", "07:00"),
                        ("12 am", "00:00"), ("9 o'clock", "09:00"), ("news in 5 topics", ""), ("at 45", "")):
            self.assertEqual(talk.spoken_time(t), want, t)
        self.assertEqual(talk.spoken_days("on weekdays"), [0, 1, 2, 3, 4])
        self.assertEqual(talk.spoken_days("monday and friday"), [0, 4])

    def test_results_are_said_without_marks(self):
        md = "## AI\n- **Launch**: Big one. [Example](https://example.com/a)\n"
        self.assertEqual(talk.to_say(md), "AI. Launch: Big one. Example.")
        self.assertTrue(talk.to_say("One sentence here. " * 80).endswith("The rest is on your Today page."))

    def test_history_is_plain_text_only(self):
        raw = json.dumps([{"role": "assistant", "text": "Hi"}, {"role": "system", "text": "x"}, {"role": "user", "text": "a"},
                          {"role": "user", "text": [1]}, 5])
        self.assertEqual(talk.recent(raw), [{"role": "user", "content": "a"}])
        self.assertEqual(talk.recent("{"), [])


class TalkBase(SectionsTestBase):
    def say(self, text, last=None, client=None, **extra):
        last = last or {}
        r = self.post("/api/talk", {"text": text, "history": "[]", "pending": json.dumps(last.get("pending")),
                                    "undo": json.dumps((last.get("done") or {}).get("undo")), **extra}, client=client)
        self.assertEqual(r.status_code, 200, r.text[:500])
        return r.json()

    def rows(self):
        return query(self.conn, "SELECT * FROM core.sections WHERE user_id = %s", (self.user["id"],))


class WithoutModel(TalkBase):
    def setUp(self):
        super().setUp()
        self.deps.llm_factory = None

    def test_set_up_change_confirm_undo(self):
        a = self.say("Send me cricket news every morning at 8")
        self.assertEqual(a["say"], "Shall I set up Cricket news, every day at 8:00 am?")
        self.assertEqual(self.rows(), [])                       # asking changes nothing
        b = self.say("make it 9:30", a)
        self.assertIn("9:30 am", b["say"])
        c = self.say("yes please", b)
        self.assertIn("Done. Cricket news is set up, every day at 9:30 am.", c["say"])
        self.assertEqual([(r["settings"]["topics"], str(r["schedule_time"])) for r in self.rows()], [(["cricket"], "09:30:00")])
        run = self.client.get("/api/talk/runs/" + c["runs"][0]["id"]).json()
        self.assertEqual(run["status"], "ready")
        self.assertTrue(run["say"].startswith("Cricket news is ready."))
        self.assertTrue(self.say("undo", c)["say"].startswith("Undone."))
        self.assertEqual(self.rows(), [])

    def test_asks_for_what_is_missing(self):
        a = self.say("send me the weather every day")
        self.assertEqual(a["say"], "For which city?")
        self.assertNotIn("card", a)
        b = self.say("In Pune", a)
        self.assertEqual(b["card"]["title"], "Weather in Pune")
        self.assertIn("Could not find a place", self.say("Atlantis", a)["say"])
        self.assertIn("left it as it was", self.say("no", b)["say"])
        self.assertEqual(self.rows(), [])

    def test_switch_off_read_run_delete(self):
        sid = self.create(run_now="1")
        self.create("weather")
        self.assertIn("AI", self.say("read me my news")["say"])
        self.assertIn("Which one shall I read?", self.say("What is new?")["say"])
        off = self.say("switch off the news")
        self.assertTrue(off["say"].startswith("Shall I switch off"))
        done = self.say("yes", off)
        active = lambda: query_one(self.conn, "SELECT active FROM core.sections WHERE id = %s", (sid,))["active"]  # noqa: E731
        self.assertFalse(active())
        self.say("undo", done)
        self.assertTrue(active())
        self.assertTrue(self.say("get the weather now")["runs"])
        self.assertIn("Which one", self.say("switch off my routine")["say"])
        self.say("yes", self.say("delete my news"))
        self.assertEqual([r["use_case"] for r in self.rows()], ["weather"])

    def test_a_different_place_is_a_new_routine(self):
        self.create("weather", run_now="1")
        self.assertIn("Weather in Pune", self.say("what's the weather")["say"])
        self.assertNotIn("pending", self.say("what's the weather in Pune"))
        self.assertIn("Could not find", self.say("what's the weather in Delhi")["say"])   # the fake only knows Pune

    def test_unclear_words_and_note(self):
        a = self.say("purple monkey")
        self.assertIn("I didn't catch that", a["say"])
        self.assertEqual(a["note"], talk.NOTE)

    def test_email_needs_a_confirmed_address(self):
        self.create(run_now="1")
        from personal_ai.db import execute
        self.say("yes", self.say("email me the news"))
        self.assertEqual(len(self.mail), 1)
        execute(self.conn, "UPDATE core.users SET email_verified_at = NULL WHERE id = %s", (self.user["id"],))
        self.assertIn("isn't confirmed", self.say("email me the news")["say"])


class WithModel(TalkBase):
    def script(self, *replies):
        self.llm = Script(*replies)
        return self.llm

    def test_proposal_then_yes(self):
        llm = self.script([use("propose_new", kind="weather", about="Pune, India", time="06:45")])
        a = self.say("Could you tell me each day if I need a coat, I'm in Pune")
        self.assertEqual(a["say"], "Shall I set up Weather in Pune, every day at 6:45 am?")
        self.assertEqual(len(llm.talks), 1)                     # no second call: the answer is quick
        self.assertEqual(self.rows(), [])
        self.say("yes", a)
        self.assertEqual(len(self.rows()), 1)
        cost = query_one(self.conn, "SELECT count(*) AS n, sum(cost_usd) AS usd FROM core.cost_ledger WHERE agent = 'voice'")
        self.assertGreaterEqual(cost["n"], 1)

    def test_reads_a_result_and_answers(self):
        self.create(run_now="1")
        llm = self.script([use("read_result", routine="r1")], "AI had a **big** launch.")
        self.assertEqual(self.say("anything big in AI?")["say"], "AI had a big launch.")
        result = llm.talks[1]["messages"][-1]["content"][0]
        self.assertIn("AI launch: A big launch.", result["content"])
        self.assertNotIn("https://", result["content"])

    def test_model_never_changes_anything_itself(self):
        self.create(run_now="1")
        self.script([use("propose_delete", routine="r1")])
        a = self.say("get rid of it")
        self.assertEqual(len(self.rows()), 1)
        self.script("Just say yes if you want that.")
        b = self.say("yes but wait, what is it?", a)
        self.assertTrue(b["keep"])
        self.assertEqual(len(self.rows()), 1)

    def test_mistakes_go_back_to_the_model(self):
        llm = self.script([use("propose_change", routine="r9", active=False)], [use("propose_new", kind="weather", about="Atlantis")],
                          "I couldn't find Atlantis. Which city?")
        self.assertIn("Atlantis", self.say("weather in Atlantis")["say"])
        self.assertTrue(all(c["messages"][-1]["content"][0]["is_error"] for c in llm.talks[1:]))

    def test_says_so_when_no_ai_can_be_had(self):
        self.script("Same here!", TypeError("Could not resolve authentication method"))
        self.assertEqual(self.say("I'm getting bored")["say"], "Same here!")
        a = self.say("I'm getting bored")                    # no list of things one can say: that isn't a conversation
        self.assertEqual((a["say"], a.get("card"), a.get("note")), (talk.LOST, None, None))
        self.script(RefusalError("m", "general_harms", "no"))
        self.assertIn("can't help", self.say("something bad")["say"])


class Limits(TalkBase):
    def test_other_peoples_routines_are_out_of_reach(self):
        sid = self.create(run_now="1")
        run = str(query_one(self.conn, "SELECT id FROM core.section_runs WHERE section_id = %s", (sid,))["id"])
        other, c = self.make_user(email=self.email("other")), self.new_client()
        self.login_html(other["email"], client=c)
        for do in ({"do": "remove", "id": sid}, {"do": "change", "id": sid, "active": False}, {"do": "email", "id": sid}):
            self.assertIn("not found", self.say("yes", {"pending": do}, client=c)["say"])
            self.assertIn("not found", self.say("undo", {"done": {"undo": do}}, client=c)["say"])
        self.assertEqual(c.get(f"/api/talk/runs/{run}").status_code, 404)
        self.assertEqual(len(self.rows()), 1)

    def test_access_limits_and_bad_input(self):
        self.deps.llm_factory = None
        acc.set_allowed_use_cases(self.conn, self.user["id"], ["news"])
        for do in ({"do": "create", "kind": "weather", "about": "Pune"}, {"do": "create", "kind": "team_report", "about": "x"},
                   {"do": "create", "kind": "nope", "about": "x"}, {"do": "create", "kind": "news", "about": "x", "time": "99:99"},
                   {"do": "create", "kind": "news", "about": "x", "days": [{}]}, {"do": "drop"}, [1]):
            self.say("yes", {"pending": do})
        self.assertEqual(self.rows(), [])

    def test_sign_in_form_token_and_pace(self):
        self.assertEqual(self.client.post("/api/talk", data={"text": "hi", "csrf": "bad"}).status_code, 400)
        out = self.new_client()
        self.assertEqual(out.get("/talk", follow_redirects=False).status_code, 303)
        self.assertEqual(self.post("/api/talk", {"text": "hi"}, client=out).status_code, 303)
        self.deps.llm_factory = None
        codes = [self.post("/api/talk", {"text": "hello"}).status_code for _ in range(talk.MAX_TURNS + 1)]
        self.assertEqual((codes[-2], codes[-1]), (200, 429))

    def test_page(self):
        page = self.client.get("/talk").text
        self.assertIn("Tap and talk", page)
        self.assertIn("<b>Type</b>", page)
        self.create()
        self.assertIn('href="/talk"', self.client.get("/dashboard").text)


if __name__ == "__main__":
    unittest.main()

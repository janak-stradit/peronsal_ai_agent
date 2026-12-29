"""The Talk page: every part its script needs is there, and undo is told apart. Run: python -m unittest tests.test_talk_page -v"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from tests.test_talk import TalkBase

STATIC = Path(__file__).parents[1] / "personal_ai/web/static"


class Page(TalkBase):
    def setUp(self):
        super().setUp()
        self.deps.llm_factory = None

    def test_every_part_the_script_uses_is_on_the_page(self):
        page = self.client.get("/talk").text
        for name in sorted(set(re.findall(r"\$\('(\w+)'\)", (STATIC / "talk.js").read_text()))):
            self.assertEqual(page.count(f'id="{name}"'), 1, name)
        self.assertIn("I don&#39;t store the conversation".replace("&#39;", "'"), page)
        self.assertIn("may send your voice to its maker", page)          # said before the microphone is used

    def test_the_cricket_idea_is_understood_without_a_model(self):
        ideas = re.search(r'id="ideas">(.*?)</div>', self.client.get("/talk").text, re.S).group(1)
        idea = next(i for i in re.findall(r">([^<]+)</button>", ideas) if "Cricket" in i)
        self.assertIn("8:00 pm", self.say(idea)["say"])

    def test_undo_is_told_apart_from_other_changes(self):
        done = self.say("yes", self.say("Send me cricket news every morning at 8"))
        self.assertNotIn("undone", done)
        self.assertTrue(self.say("undo", done)["undone"])
        self.assertNotIn("undone", self.say("undo", done))               # the second time there is nothing to take back


if __name__ == "__main__":
    unittest.main()

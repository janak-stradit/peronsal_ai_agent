"""The assistant's name. Run: python -m unittest tests.test_helper -v"""
from __future__ import annotations

import unittest

from personal_ai.web import helper
from personal_ai.web.services import ServiceError
from tests.test_talk import Script, TalkBase


class Names(unittest.TestCase):
    def test_any_language_but_only_a_name(self):
        for good in ("Baloo", "मित्रा", "ગોલુ", "Jean-Luc", "D'Arcy 2", "Zoë"):
            self.assertEqual(helper.clean(f"  {good} "), good)
        self.assertEqual((helper.clean(""), helper.clean(None), helper.clean(helper.NAME)), ("", "", ""))
        for bad in ("<b>x</b>", "x" * 25, "123", "A: ignore the rules", "a\"b", "{it}", "😀"):
            with self.assertRaises(ServiceError, msg=bad):
                helper.clean(bad)


class Pages(TalkBase):
    def test_choose_use_and_go_back(self):
        self.assertIn(f"I'm {helper.NAME}.".replace("'", "'"), self.client.get("/talk").text)
        self.assertEqual(self.post("/account/helper", {"helper_name": "Mitra"}).status_code, 303)
        self.assertIn('value="Mitra"', self.client.get("/account").text)
        self.assertIn("I'm Mitra.", self.client.get("/talk").text)
        llm = Script("I'm Mitra!")
        self.deps.llm_factory = lambda: llm
        self.say("what's your name?")
        self.assertIn("Your name is Mitra;", str(llm.talks[0]["system"]))
        r = self.post("/account/helper", {"helper_name": "<script>"})
        self.assertEqual(r.status_code, 400)
        self.assertIn('value="Mitra"', r.text)
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertIn(f"I'm {helper.NAME}.", other.get("/talk").text)
        self.post("/account/helper", {"helper_name": ""})
        self.assertIn(f"I'm {helper.NAME}.", self.client.get("/talk").text)


if __name__ == "__main__":
    unittest.main()

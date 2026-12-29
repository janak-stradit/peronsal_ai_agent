"""Talking in other languages. No network. Run: python -m unittest tests.test_languages -v"""
from __future__ import annotations

import json
import unittest

from personal_ai.web import languages
from tests.test_talk import Script, TalkBase, use


class Words(unittest.TestCase):
    def test_yes_and_no(self):
        for code, yes, no in (("hi", ("हाँ", "हां जी", "ठीक है।", "जी", "हाँ, कर दो"), ("नहीं", "जी नहीं", "मत करो")), ("gu", ("હા", "ઠીક છે"), ("ના", "નહીં")),
                              ("mr", ("हो", "ठीक आहे"), ("नको", "नाही")), ("bn", ("হ্যাঁ", "ঠিক আছে"), ("না",)), ("ta", ("ஆம்", "சரி"), ("வேண்டாம்",)),
                              ("te", ("అవును", "సరే"), ("వద్దు",)), ("es", ("Sí, por favor",), ("no gracias",)), ("fr", ("oui", "d'accord"), ("non merci",)), ("de", ("Ja, bitte!",), ("nein danke",))):
            for t in yes:
                self.assertEqual(languages.answer(t, code), "yes", t)
            for t in no:
                self.assertEqual(languages.answer(t, code), "no", t)
        for t in ("हाँ लेकिन आठ बजे", "हाँ नहीं", "", "है", "सब हटा दो"):
            self.assertEqual(languages.answer(t, "hi"), "", t)
        self.assertEqual(languages.answer("हाँ", "xx"), "")


class Hindi(TalkBase):
    def hindi(self, *replies, texts=None):
        llm = Script(*replies)
        llm.text = json.dumps(texts) if texts else llm.text
        self.deps.llm_factory = lambda: llm
        return llm

    def test_the_model_answers_in_hindi(self):
        llm = self.hindi("आज मौसम अच्छा है।")
        a = self.say("मौसम कैसा है", lang="hi")
        self.assertEqual((a["say"], a["lang"]), ("आज मौसम अच्छा है।", "hi"))
        self.assertIn("The person chose Hindi", llm.talks[0]["system"])
        self.assertEqual(llm.calls, [])                                    # nothing left to translate

    def test_a_proposal_and_a_hindi_yes(self):
        self.hindi([use("propose_new", kind="news", about="cricket", time="08:00")],
                   texts={"say": "क्रिकेट न्यूज़ शुरू करूँ?", "card_title": "क्रिकेट", "card_detail": "रोज़ सुबह आठ बजे", "card_yes": "हाँ, शुरू करो"})
        a = self.say("मुझे रोज़ क्रिकेट की ख़बरें दो", lang="hi")
        self.assertEqual((a["say"], a["card"]["yes"], a["lang"]), ("क्रिकेट न्यूज़ शुरू करूँ?", "हाँ, शुरू करो", "hi"))
        self.assertEqual(a["pending"]["about"], "cricket")                  # what will be done is never translated
        self.assertEqual(self.rows(), [])
        self.hindi()
        b = self.say("हाँ, कर दो", a, lang="hi")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(b["lang"], "en")                                   # the translation failed: English, and marked so

    def test_private_answers_are_not_sent_for_translation(self):
        llm = self.hindi()
        a = self.say("what needs me", lang="hi")
        self.assertTrue(a["private"])
        self.assertEqual((a["lang"], llm.calls, llm.talks), ("en", [], []))

    def test_unknown_language_is_english(self):
        llm = self.hindi("Hello.")
        self.assertEqual(self.say("hi", lang="klingon")["lang"], "en")
        self.assertNotIn("The person chose", llm.talks[0]["system"])

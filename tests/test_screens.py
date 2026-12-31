"""What is shown next to an answer, and the look on the assistant's face. Run: python -m unittest tests.test_screens -v"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from personal_ai.web import screens
from tests.test_listen import Streaming
from tests.test_talk import TalkBase, use

STATIC = Path(__file__).parent.parent / "personal_ai" / "web" / "static"
SOUP = "Easy one! [steps: Dal] [step: Rinse the dal.] [step: Boil it for twenty minutes.] Let's begin."


def read(text, size=0):
    got = []
    notes = screens.Notes(got.append)
    parts = [text[i:i + size] for i in range(0, len(text), size)] if size else [text]
    return re.sub(r"\s+", " ", "".join(notes.take(p) for p in parts) + notes.rest()).strip(), got


class TheNotes(unittest.TestCase):
    def test_taken_out_whatever_the_pieces(self):
        for size in (0, 1, 3, 7):
            words, got = read("Oh! [glad] That's great. " + SOUP, size)
            self.assertEqual(words, "Oh! That's great. Easy one! Let's begin.", size)
            self.assertEqual(got[0], {"mood": "glad"})
            self.assertEqual(got[-1]["screen"], {"kind": "steps", "title": "Dal", "steps": ["Rinse the dal.", "Boil it for twenty minutes."]})
            self.assertEqual([len(g["screen"]["steps"]) for g in got[1:]], [1, 2])      # each line stands on its own

    def test_a_comparison(self):
        words, got = read("[compare: Tea or coffee | Tea | Coffee][row: Caffeine | Some | More][row: wrong | one][row: Price | Low | Higher] I'd take tea.")
        self.assertEqual(words, "I'd take tea.")
        self.assertEqual(got[-1]["screen"]["rows"], [["Caffeine", "Some", "More"], ["Price", "Low", "Higher"]])

    def test_a_note_that_was_never_closed_is_not_heard(self):
        self.assertEqual(read("Right. [step: Boil the")[0], "Right.")

    def test_other_brackets_stay(self):
        self.assertEqual(read("See [the page](https://example.com) or [1], ok.", 2)[0], "See [the page](https://example.com) or [1], ok.")
        long = "[" + "x" * 700
        self.assertEqual(read(long, 50)[0], long)

    def test_limits(self):
        got = read("".join(f"[step: number {i}]" for i in range(40)))[1]
        self.assertEqual(len(got[-1]["screen"]["steps"]), screens.MOST_STEPS)

    def test_cards_from_what_was_found(self):
        card = screens.weather("Pune", {"current": {"temp": 27.6, "feels_like": None, "condition": "Rain"}, "daily": [{"date": "2026-12-31", "temp_max": 30.2}] * 9}, "open_meteo")
        self.assertEqual((card["now"], card["feels"], len(card["days"]), card["days"][0]["max"], card["by"]), (28, None, 4, 30, "Open-Meteo"))
        self.assertIsNone(screens.weather("Pune", {}))
        got = screens.news("AI", [{"title": "Bad", "url": "javascript:alert(1)"}, {"title": "Good", "source": "Example", "url": "https://example.com/a"}])
        self.assertEqual([i["title"] for i in got["items"]], ["Good"])
        self.assertIsNone(screens.news("AI", []))
        mine = {"use_case": "news", "title": "My AI news"}
        self.assertEqual(screens.of_result(mine, {"articles": [{"title": "Good", "url": "https://example.com/a"}]})["title"], "My AI news")
        self.assertIsNone(screens.of_result(mine, None))
        self.assertIsNone(screens.of_result({"use_case": "prospect_brief", "title": "x"}, {"articles": [{"title": "a", "url": "https://example.com"}]}))


class InTheTalk(TalkBase):
    def ask(self, *replies, **extra):
        self.create()
        self.model = Streaming(*replies)
        self.deps.llm_factory = lambda: self.model
        r = self.post("/api/talk", {"text": "hello", "history": "[]", "pending": "null", "undo": "null", "stream": "1", **extra})
        self.assertEqual(r.status_code, 200)
        return [json.loads(x) for x in r.text.splitlines()]

    def test_a_look_comes_before_its_words(self):
        lines = self.ask("I heard about your day. [glad] That is really wonderful news. " + SOUP)
        kinds = [next(iter(x)) for x in lines]
        self.assertEqual(kinds[:3], ["say", "mood", "say"])
        self.assertEqual(lines[0]["say"], "I heard about your day.")
        end = lines[-1]["end"]
        self.assertNotIn("[", end["say"])
        self.assertEqual(len(end["screen"]["steps"]), 2)
        self.assertNotIn("[", "".join(x.get("say", "") for x in lines[:-1]))

    def test_news_is_shown_and_the_model_gets_the_words(self):
        lines = self.ask([use("news", topic="AI")], "Banks are trying it out.")
        card = next(x["screen"] for x in lines if "screen" in x)
        self.assertEqual((card["kind"], card["title"]), ("news", "AI"))
        told = json.dumps(self.model.talks[1]["messages"], default=str)
        self.assertIn("on their screen", told)
        self.assertEqual(lines[-1]["end"]["screen"], card)

    def test_a_place_nobody_knows(self):
        lines = self.ask([use("weather", place="Nowhereville")], "Which place do you mean?")
        self.assertFalse([x for x in lines if "screen" in x])
        self.assertEqual(lines[-1]["end"]["say"].endswith("Which place do you mean?"), True)

    def test_the_model_is_told_what_is_on_the_screen(self):
        self.ask("Sure.", screen="Steps, Dal. They are at step 2 of 5: Boil it. " + "x" * 2000)
        told = json.dumps(self.model.talks[0], default=str)
        self.assertIn("They are at step 2 of 5: Boil it.", told)
        self.assertNotIn("x" * 900, told)


class ThePage(unittest.TestCase):
    def test_moods_have_a_look(self):
        css = (STATIC / "talk.css").read_text()
        for mood in screens.MOODS:
            self.assertIn(f"[data-feel={mood}]", css)

    def test_outside_words_are_never_put_in_as_html(self):
        self.assertNotRegex((STATIC / "screens.js").read_text(), r"innerHTML|insertAdjacentHTML|document\.write")


if __name__ == "__main__":
    unittest.main()

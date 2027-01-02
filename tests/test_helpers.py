"""The player, prices, scores, quizzes, phrases and helpers. No network. Run: python -m unittest tests.test_helpers -v"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from personal_ai.sections.live_data import AlphaVantage, CricketData, Movies, YouTube, matches_of
from personal_ai.sections.providers import ProviderError, provider_chain
from personal_ai.web import helpers, screens, talk
from tests.test_listen import Streaming
from tests.test_screens import read
from tests.test_sections import FakeProvider
from tests.test_talk import TalkBase, use

VIDEO = {"id": "abcdefghij1", "title": "Kesariya", "by": "Example Music"}


class Http:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def __call__(self, url, params=None, **kw):
        self.asked.append(params)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class TheServices(unittest.TestCase):
    def test_videos(self):
        item = lambda id_, title, live="none": {"id": {"videoId": id_}, "snippet": {"title": title, "channelTitle": "C", "liveBroadcastContent": live}}
        got = YouTube("k", Http({"items": [item("abcdefghij1", "Rock &amp; roll"), item('x"><script>', "Bad"), item("abcdefghij2", "Later", "upcoming")]})).fetch({"query": "x"})
        self.assertEqual(got["videos"], [{"id": "abcdefghij1", "title": "Rock & roll", "by": "C"}])

    def test_a_known_symbol_takes_one_request(self):
        quote = {"Global Quote": {"01. symbol": "RELIANCE.BSE", "05. price": "1500.5", "09. change": "-3.5", "10. change percent": "-0.23%", "07. latest trading day": "2026-12-31"}}
        http = Http(quote)
        got = AlphaVantage("k", http).fetch({"name": "Reliance", "symbol": "RELIANCE.BSE"})["shares"][0]
        self.assertEqual((got["price"], got["percent"], got["currency"], len(http.asked)), (1500.5, -0.23, "INR", 1))

    def test_an_unknown_symbol_is_looked_up(self):
        http = Http({"Global Quote": {}}, {"bestMatches": [{"1. symbol": "TSCO.LON", "2. name": "Tesco PLC", "8. currency": "GBX"}]}, {"Global Quote": {"05. price": "400"}})
        got = AlphaVantage("k", http, sleep=lambda s: None).fetch({"name": "Tesco", "symbol": "TESCO"})["shares"][0]
        self.assertEqual((got["symbol"], got["name"], got["currency"], got["change"]), ("TSCO.LON", "Tesco PLC", "GBX", None))

    def test_keys_stay_out_of_messages(self):
        for make, http in ((AlphaVantage, Http({"Information": "the key SECRET is used up"})), (CricketData, Http({"status": "failure", "reason": "bad SECRET"})),
                           (YouTube, Http(ProviderError("HTTP 403: SECRET")))):
            with self.assertRaises(ProviderError) as e:
                make("SECRET", http).fetch({"name": "x", "query": "x", "symbol": ""})
            self.assertNotIn("SECRET", str(e.exception))

    def test_matches(self):
        data = {"status": "success", "data": [{"name": "Australia vs England, India Cup", "teams": ["Australia", "England"], "status": "Won", "matchStarted": True, "matchEnded": True},
                {"name": "India vs Australia", "teams": ["India", "Australia"], "status": "Live", "matchStarted": True, "matchEnded": False, "score": [{"r": 245, "w": 6, "o": 45.2, "inning": "india,Australia Inning 1"}]}]}
        got = CricketData("k", Http(data)).fetch({})["matches"]
        self.assertEqual([m["title"] for m in matches_of(got, "australia")], ["India vs Australia", "Australia vs England, India Cup"])
        self.assertEqual(len(matches_of(got, "India")), 1)               # the name of a series is not a team
        self.assertEqual(matches_of(got, "India")[0]["innings"], ["India Inning 1: 245/6 (45.2 overs)"])

    def test_all_pages_of_matches(self):
        page = lambda name: {"status": "success", "info": {"totalRows": 2}, "data": [{"name": name, "teams": [name]}]}
        http = Http(page("A"), page("B"))
        self.assertEqual([m["title"] for m in CricketData("k", http).fetch({})["matches"]], ["A", "B"])
        self.assertEqual(http.asked[1]["offset"], 1)
        self.assertEqual(len(CricketData("k", Http(page("A"), ProviderError("slow"))).fetch({})["matches"]), 1)

    def test_a_film_and_where_to_watch_it(self):
        found = {"results": [{"media_type": "person", "id": 1, "name": "Somebody"}, {"media_type": "movie", "id": 7, "title": "Dangal", "release_date": "2016-12-21", "vote_average": 7.91, "vote_count": 900, "overview": "Wrestling."},
                             {"media_type": "tv", "id": 8, "name": "Dangal TV", "first_air_date": "", "vote_average": 9, "vote_count": 2}]}
        http = Http(found, {"results": {"US": {"flatrate": [{"provider_name": "Wrong country"}]}, "IN": {"flatrate": [{"provider_name": "Stream One"}], "rent": [{"provider_name": "Shop"}], "buy": [{"provider_name": "Shop"}]}}})
        got = Movies("k", http).fetch({"name": "dangal", "region": "IN"})["movies"]
        self.assertEqual([(m["title"], m["year"], m["rating"]) for m in got], [("Dangal", "2016", 7.9), ("Dangal TV", "", None)])
        self.assertEqual((got[0]["where"], got[0]["buy"], len(http.asked)), (["Stream One"], ["Shop"], 2))

    def test_where_to_watch_not_known_is_not_nowhere(self):
        found = {"results": [{"media_type": "movie", "id": 7, "title": "Dangal"}]}
        self.assertIsNone(Movies("k", Http(found, ProviderError("slow"))).fetch({"name": "dangal", "region": "IN"})["movies"][0]["where"])

    def test_the_film_key_stays_out_of_messages(self):
        with self.assertRaises(ProviderError) as e:
            Movies("SECRET", Http(ProviderError("HTTP 401: api_key=SECRET"))).fetch({"name": "x", "region": "IN"})
        self.assertNotIn("SECRET", str(e.exception))

    def test_left_out_without_a_key(self):
        from personal_ai.config import Settings
        for kind in ("video", "shares", "cricket", "movies"):
            self.assertEqual(provider_chain(kind, Settings()), [])


class TheNotes(unittest.TestCase):
    def test_a_quiz_knows_its_answer_after_mixing(self):
        for size in (0, 3):
            words, got = read("[as: explainer] Ready? [quiz: India][ask: Capital? | New Delhi | Mumbai | Pune][ask: bad | same | same] Go!", size)
            self.assertEqual(words, "Ready? Go!")
            self.assertEqual(got[0], {"helper": {"name": "Explainer"}})
            (q,) = got[-1]["screen"]["asks"]
            self.assertEqual(q["options"][q["right"]], "New Delhi")

    def test_phrases_and_marks(self):
        words, got = read("[practice: Hello | es][phrase: Hola | Hi][phrase: alone] [wrong] Close!")
        self.assertEqual((words, got[0]["screen"]["lang"], got[0]["screen"]["phrases"], got[-1]), ("Close!", "es", [["Hola", "Hi"]], {"mark": False}))
        self.assertEqual(read("[as: hacker] Hi")[1], [])


class TheGame(unittest.TestCase):
    def test_the_level_is_one_we_know(self):
        words, got = read("[as: company] [game: hard] You go first!")
        self.assertEqual((words, got[-1]["screen"]["level"]), ("You go first!", "hard"))
        self.assertEqual(read("[game: <b>]")[1][0]["screen"]["level"], "normal")

    def test_which_game(self):
        for note, want in (("four | hard", ("four", "hard")), ("hands", ("hands", "normal")), ("easy | number", ("number", "easy")), ("snakes", ("snakes", "normal")), ("memory | hard", ("memory", "hard")), ("chess", ("xo", "normal"))):
            got = read(f"[game: {note}] Ready?")[1][0]["screen"]
            self.assertEqual((got["game"], got["level"]), want, note)

    def test_games_asked_for_in_words(self):
        for said, want in (("play connect four", "four"), ("let's play four in a row", "four"), ("Stone paper scissors!", "hands"), ("rock, paper, scissors", "hands"), ("can we play guess the number", "number"),
                           ("Play x or 0", "xo"), ("play snakes and ladders", "snakes"), ("snake & ladder please", "snakes"), ("are snakes dangerous", ""), ("play memory cards", "memory"), ("a memory game please", "memory"), ("I have a bad memory", ""), ("play some music", ""), ("put four eggs in a bowl", ""), ("I need paper and scissors", "")):
            self.assertEqual(screens.spoken_game(said), want, said)
            self.assertFalse(want and talk.spoken_play(said), said)

    def test_the_page_has_every_game(self):
        static = Path(screens.__file__).parent / "static"
        offered = re.search(r"window\.Games = \{([^}]*)\}", (static / "games.js").read_text()).group(1)
        for name in set(screens.GAMES) - {"xo"}:
            self.assertIn(f"{name}:", offered)
            self.assertIn(f"{name} (", screens.ABOUT_NOTES)
        self.assertIn("/static/games.js", (static.parent / "templates/talk.html").read_text())


class InTheTalk(TalkBase):
    def setUp(self):
        super().setUp()
        self.extra, before = {}, self.deps.providers
        self.deps.providers = lambda kind: self.extra.get(kind, []) if kind in ("video", "shares", "cricket", "movies") else before(kind)

    def ask(self, *replies):
        self.model = Streaming(*replies)
        self.deps.llm_factory = lambda: self.model
        r = self.post("/api/talk", {"text": "hello", "history": "[]", "pending": "null", "undo": "null", "stream": "1"})
        return [json.loads(x) for x in r.text.splitlines()]

    def told(self):
        return json.dumps(self.model.talks[1]["messages"], default=str)

    def test_a_song(self):
        self.extra["video"] = [FakeProvider("youtube_t", "video", {"videos": [VIDEO]})]
        end = self.ask([use("play", what="Kesariya")], "Here it comes.")[-1]["end"]
        self.assertEqual((end["screen"]["kind"], end["screen"]["items"]), ("player", [VIDEO]))

    def test_a_song_without_a_key_opens_youtube(self):
        end = self.ask([use("play", what="A & B")], "You can open it on YouTube.")[-1]["end"]
        self.assertEqual((end["screen"]["items"], end["screen"]["more"]), ([], "https://www.youtube.com/results?search_query=A+%26+B"))
        self.assertIn("isn't set up", self.told())

    def test_without_the_model(self):
        self.deps.llm_factory = None
        self.assertEqual(self.say("Play Kesariya")["screen"]["kind"], "player")

    def test_x_and_o_without_the_model(self):
        self.deps.llm_factory = None
        for said in ("Play X and O with me", "play x and 0", "let's play tic-tac-toe"):
            self.assertEqual(self.say(said)["screen"]["kind"], "game", said)

    def test_prices_and_scores_are_offered_only_with_a_key(self):
        names = lambda: {x["name"] for x in self.model.talks[0]["tools"]}
        self.ask("Hi.")
        self.assertFalse({"shares", "cricket"} & names())
        self.extra["shares"] = [FakeProvider("av_t", "shares", {"shares": [{"name": "X", "symbol": "X", "price": 5.0, "currency": "INR", "change": 1.0, "percent": 2.0, "day": "2026-12-31"}]})]
        lines = self.ask([use("shares", name="X", symbol="")], "It went up.")
        self.assertIn("shares", names())
        self.assertIn("not a live price", self.told())
        self.assertIn({"helper": {"name": "News reader"}}, lines)
        self.extra["cricket"] = [FakeProvider("cr_t", "cricket", {"matches": [{"title": "India vs Nepal", "status": "Live", "innings": [], "live": True}]})]
        self.assertEqual(self.ask([use("cricket", team="india")], "On now.")[-1]["end"]["screen"]["items"][0]["title"], "India vs Nepal")

    def test_films_are_offered_only_with_a_key(self):
        names = lambda: {t["name"] for t in talk.tools([], [k for k in ("shares", "cricket", "movies") if self.deps.providers(k)])}
        self.assertNotIn("movies", names())
        self.assertIn("trains", names())
        self.extra["movies"] = [FakeProvider("tm_t", "movies", {"movies": [{"id": 1, "kind": "movie", "title": "Dangal", "year": "2016", "rating": 7.9, "about": "Wrestling.", "where": ["Stream One"], "buy": []}]})]
        self.assertIn("movies", names())
        screen = self.ask([use("movies", name="Dangal")], "It's on Stream One.")[-1]["end"]["screen"]
        self.assertEqual((screen["kind"], screen["items"][0]["where"]), ("movies", ["Stream One"]))

    def test_trains_between_two_places(self):
        screen = self.ask([use("trains", start="Mumbai", end="Delhi", train="", day="", after="")], "Take the Rajdhani.")[-1]["end"]["screen"]
        self.assertEqual(screen["kind"], "trains")
        self.assertIn("12951", [t["number"] for t in screen["items"]])

    def test_one_train_and_its_stops(self):
        screen = self.ask([use("trains", start="", end="", train="12951", day="", after="")], "It leaves at five.")[-1]["end"]["screen"]
        self.assertEqual((screen["kind"], screen["stops"][0]["leaves"], screen["stops"][-1]["name"]), ("train", "17:00", "New Delhi"))

    def test_an_unknown_place_shows_nothing(self):
        for args in (dict(start="Zzyzx", end="Delhi"), dict(start="Delhi", end=""), dict(start="Delhi", end="Pune", day="soon")):
            end = self.ask([use("trains", **{"start": "", "end": "", "train": "", "day": "", "after": "", **args})], "Which station?")[-1]["end"]
            self.assertNotEqual((end.get("screen") or {}).get("kind"), "trains")

    def test_my_day_has_what_came_in(self):
        self.create()
        self.ask([use("my_day")], "Good morning!")
        self.assertIn("tool_result", self.told())

    def test_the_helpers_are_on_the_skills_page(self):
        page = self.client.get("/skills").text
        for name, *_ in helpers.HELPERS.values():
            self.assertIn(name, page)


class Words(unittest.TestCase):
    def test_what_to_play(self):
        for said, want in (("Play Kesariya", "Kesariya"), ("Can you play the song Tum Hi Ho on YouTube?", "Tum Hi Ho"), ("put on some jazz please", "jazz"), ("let's play a game", ""), ("play a quiz", "")):
            self.assertEqual(talk.spoken_play(said), want)

    def test_every_helper_is_told_to_the_model(self):
        for key in helpers.HELPERS:
            self.assertIn(f"[as: {key}]", screens.ABOUT_NOTES)


if __name__ == "__main__":
    unittest.main()

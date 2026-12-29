"""The Today page: one thing first, lines that open, and the sky. Run: python -m unittest tests.test_today_page -v"""
from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone

from personal_ai.desk import store
from personal_ai.web import today
from tests.test_talk import TalkBase
from tests.test_today import NOW, USER, section


def city(condition="Clear", chance=5):
    return {"cities": [{"short": "Pune", "units": {"temp": "°C"}, "current": {"temp": 24.4, "condition": condition},
                        "daily": [{"condition": condition, "precip_chance": chance, "temp_max": 27, "temp_min": 18}]}]}


class Words(unittest.TestCase):
    def test_one_plain_line_for_each_result(self):
        for text, expected in (("## AI\n\n- **Banks**: Trials [Post](https://x.y) *2 h ago*", "Banks: Trials Post 2 h ago"),
                               ("> Hello there", "Hello there"), ("", ""), ("# Only a title", ""), ("1. First", "First")):
            self.assertEqual(today.plain(text), expected)
        self.assertTrue(today.gist(section(run_summary="word " * 60)).endswith("word…"))
        brief = section(use_case="prospect_brief", run_summary="## Strategy\n- Growth\n\n## Hook\n> I saw your news.")
        self.assertEqual(today.gist(brief), "I saw your news.")
        shows = section(use_case="events", run_data={"events": [{"name": "Jazz", "date": "2027-01-01"}, {"name": "B"}, {"name": "C"}]})
        self.assertEqual(today.gist(shows), "Jazz on Friday, and 2 more.")
        self.assertEqual(today.gist(section(use_case="events", run_data={"events": [{"name": None, "date": "?"}]})), "An event.")

    def test_the_sky_follows_the_weather_and_the_hour(self):
        noon, night = datetime(2027, 1, 5, 12, tzinfo=timezone.utc), datetime(2027, 1, 5, 21, tzinfo=timezone.utc)
        def look(data, now=noon, **kw):
            return today.sky([{**section(use_case="weather", run_data=data), "id": 7, "fresh": True, **kw}], now)
        self.assertEqual({k: look(city())[k] for k in ("kind", "temp", "line", "id")}, {"kind": "sun", "temp": "24°", "line": "Clear", "id": 7})
        self.assertEqual(look(city("Cloudy"))["kind"], "cloud")
        self.assertEqual(look(city("Showers", 80))["line"], "Rain likely today")
        self.assertEqual(look(city("Snow"))["kind"], "snow")
        self.assertEqual(look(city(), night)["kind"], "night")
        self.assertEqual(look(city(), fresh=False)["temp"], "")   # yesterday's weather is not today's
        self.assertEqual(look({})["kind"], "plain")

    def test_what_comes_later(self):
        soon, tomorrow = NOW + timedelta(minutes=30), NOW + timedelta(days=1)
        t = today.build(USER, [section("A", next_run_at=tomorrow), section("B", next_run_at=soon)], NOW)
        self.assertEqual((t["later_title"], [x["title"] for x in t["later"]]), ("Later today", ["B"]))
        t = today.build(USER, [section("A", next_run_at=tomorrow)], NOW)
        self.assertEqual((t["later_title"], [x["title"] for x in t["later"]]), ("Coming up", ["A"]))


class Page(TalkBase):
    def test_one_thing_at_a_time(self):
        self.create()
        with store.scope(self.conn, self.user["id"], work_name="Work") as d:
            me = d.personal()["id"]
            for i, what in enumerate(("Send the plan", "Book the <b>dentist")):
                store.promise(d, me, what=what, due_on=date.today() - timedelta(days=3 - i))
        page = self.client.get("/dashboard").text
        self.assertEqual(page.count('class="first"'), 1)
        self.assertIn("Send the plan</h2>", page)
        self.assertNotIn("<b>dentist", page)
        first = page.split('class="first"')[1]
        done = first.split('action="')[1].split('"')[0]
        self.assertEqual(self.post(done, {"back": "dashboard"}).status_code, 303)
        self.assertIn("Book the &lt;b&gt;dentist</h2>", self.client.get("/dashboard").text)

    def test_nothing_to_do_shows_no_card(self):
        self.create()
        page = self.client.get("/dashboard").text
        self.assertNotIn('class="first"', page)
        self.assertIn("everything for now", page)
        self.assertIn('id="ask"', page)


if __name__ == "__main__":
    unittest.main()

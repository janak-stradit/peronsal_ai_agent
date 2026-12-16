"""Events sections (Ticketmaster). Run:  .venv\\Scripts\\python.exe -m unittest tests.test_events -v

No network and no LLM calls: fake HTTP, provider, geocoder and LLM.
"""
from __future__ import annotations

import unittest

from personal_ai.db import query_one
from datetime import date

from personal_ai.sections.providers import GoogleEventsSerpApi, ProviderError, Ticketmaster
from personal_ai.sections.usecases import USE_CASES, SettingsError
from tests.test_sections import PUNE, FakeProvider, SectionsTestBase

TM_RESPONSE = {"_embedded": {"events": [
    {"id": "1", "name": "Jazz Night", "url": "https://tm.example/1",
     "dates": {"start": {"localDate": "2026-12-19", "localTime": "19:30:00"}, "status": {"code": "onsale"}},
     "classifications": [{"segment": {"name": "Music"}, "genre": {"name": "Jazz"}}],
     "priceRanges": [{"min": 25.0, "max": 60.0, "currency": "USD"}],
     "images": [{"ratio": "3_2", "width": 640, "url": "https://img/a.jpg"}, {"ratio": "16_9", "width": 640, "url": "https://img/b.jpg"}],
     "_embedded": {"venues": [{"name": "Blue Room", "city": {"name": "Pune"}, "distance": 2.37}]}},
    {"id": "2", "name": "Jazz Night", "url": "https://tm.example/2",  # same show, other ticket type: dropped
     "dates": {"start": {"localDate": "2026-12-19", "localTime": "19:30:00"}, "status": {"code": "onsale"}},
     "_embedded": {"venues": [{"name": "Blue Room"}]}},
    {"id": "3", "name": "City Derby", "url": "https://tm.example/3",
     "dates": {"start": {"localDate": "2026-12-20"}, "status": {"code": "cancelled"}},
     "classifications": [{"segment": {"name": "Sports"}}], "_embedded": {"venues": [{"name": "Stadium", "distance": 8}]}},
    {"id": "4", "name": "Hamlet", "url": "https://tm.example/4",
     "dates": {"start": {"localDate": "2026-12-21", "localTime": "18:00:00"}, "status": {"code": "onsale"}},
     "classifications": [{"segment": {"name": "Arts & Theatre"}, "genre": {"name": "Theatre"}}],
     "priceRanges": [{"min": 40.0, "currency": "GBP"}], "_embedded": {"venues": [{"name": "Old Vic", "distance": 4.1}]}},
]}}
EVENTS = Ticketmaster("key", http=lambda url, params: TM_RESPONSE).fetch({"latitude": 1, "longitude": 2})
SERP_RESPONSE = {"events_results": [
    {"title": "Sunburn Arena ft. DJ", "date": {"start_date": "Dec 19", "when": "Sat, Dec 19, 7 – 11 PM"},
     "address": ["Mahalaxmi Lawns, Karve Nagar", "Pune, Maharashtra"], "link": "https://google.example/sunburn",
     "ticket_info": [{"source": "BookMyShow", "link": "https://bms.example/sunburn", "link_type": "tickets"}],
     "venue": {"name": "Mahalaxmi Lawns"}, "image": "https://img/sunburn.jpg", "description": "EDM night"},
    {"title": "Sunburn Arena ft. DJ", "date": {"start_date": "Dec 19", "when": "Sat, Dec 19, 7 – 11 PM"},
     "address": ["Mahalaxmi Lawns"], "link": "https://google.example/dup", "venue": {"name": "Mahalaxmi Lawns"}},
    {"title": "Stand-up Comedy Night", "date": {"start_date": "Dec 17", "when": "Thu, Dec 17, 8:30 PM"},
     "address": ["The Comedy Store", "Pune"], "link": "https://google.example/comedy"},
    {"title": "New Year Bash", "date": {"start_date": "Jan 31", "when": "Sat, Jan 31, 9 PM"},
     "address": ["Hotel", "Pune"], "link": "https://google.example/ny"},   # beyond 7 days: dropped
]}
PUNE_IN = {**PUNE, "country_code": "in"}


class EventsUnitTests(unittest.TestCase):
    def test_ticketmaster_request_and_parsing(self):
        seen = {}
        tm = Ticketmaster("key", http=lambda url, params: seen.update(params) or TM_RESPONSE)
        data = tm.fetch({"latitude": 18.5, "longitude": 73.8, "radius": 10, "days": 7, "categories": ["Music"],
                         "keyword": "jazz"})
        self.assertEqual((seen["latlong"], seen["radius"], seen["unit"], seen["classificationName"], seen["keyword"]),
                         ("18.5,73.8", 10, "miles", "Music", "jazz"))
        self.assertEqual([e["name"] for e in data["events"]], ["Jazz Night", "City Derby", "Hamlet"])
        jazz = data["events"][0]
        self.assertEqual((jazz["time"], jazz["venue"], jazz["genre"], jazz["image"]), ("19:30", "Blue Room", "Jazz", "https://img/b.jpg"))
        with self.assertRaises(ProviderError) as e:
            Ticketmaster("").fetch({"latitude": 1, "longitude": 2})
        self.assertIn("TICKETMASTER_API_KEY", str(e.exception))

    def test_settings(self):
        uc = USE_CASES["events"]
        s = uc.validate({"location_query": "Pune", "radius": "10", "days_ahead": "7",
                         "categories": ["Music", "Bogus"], "max_items": "10"}, None, lambda q: PUNE)
        self.assertEqual((s["radius"], s["days"], s["categories"]), (10, 7, ["Music"]))
        self.assertEqual(uc.default_title(s), "Events near Pune")
        for bad in ({"location_query": ""}, {"location_query": "Pune", "radius": "500"},
                    {"location_query": "Pune", "days_ahead": "90"}, {"location_query": "Atlantis"}):
            with self.assertRaises(SettingsError):
                uc.validate(bad, None, lambda q: PUNE if "pune" in q.lower() else None)

    def test_render_groups_by_day_and_skips_cancelled(self):
        uc = USE_CASES["events"]
        settings = {"location": PUNE, "radius": 10, "days": 7, "max_items": 10}
        md = uc.render(settings, EVENTS)
        self.assertIn("## Sat 19 Dec\n- [Jazz Night](https://tm.example/1) *19:30 · Blue Room · 2.4 mi · Jazz · $25-60*", md)
        self.assertIn("## Mon 21 Dec\n- [Hamlet](https://tm.example/4) *18:00 · Old Vic · 4.1 mi · Theatre · from £40*", md)
        self.assertNotIn("City Derby", md)
        self.assertIn("No events found within 10 miles", uc.render(settings, {"events": []}))
        md2, _ = uc.finish("Jazz on Saturday and Hamlet on Monday.", settings, EVENTS)
        self.assertTrue(md2.startswith("Jazz on Saturday"))
        with self.assertRaises(ValueError):
            uc.finish("See https://evil.example", settings, EVENTS)


class GoogleEventsTests(unittest.TestCase):
    def test_serpapi_request_and_parsing(self):
        seen = {}
        g = GoogleEventsSerpApi("key", http=lambda url, params: seen.update(params) or SERP_RESPONSE,
                                today=date(2026, 12, 15))
        data = g.fetch({"place": "Pune, Maharashtra, India", "country_code": "in", "days": 7,
                        "categories": ["Music"], "max_items": 10})
        self.assertEqual((seen["engine"], seen["q"], seen["gl"], seen["htichips"]),
                         ("google_events", "concerts in Pune", "in", "date:week"))
        q = GoogleEventsSerpApi.queries
        self.assertEqual(q("Mumbai", {"categories": ["Music", "Sports", "Film", "Family"]}), ["events in Mumbai"])
        self.assertEqual(q("Mumbai", {"keyword": "jazz", "categories": ["Music"]}), ["jazz events in Mumbai", "events in Mumbai"])
        self.assertEqual(q("Mumbai", {"categories": ["Miscellaneous"]}), ["events in Mumbai"])
        asked = []
        empty_then_full = lambda url, params: asked.append(params["q"]) or ({} if len(asked) == 1 else SERP_RESPONSE)  # noqa: E731
        got = GoogleEventsSerpApi("key", http=empty_then_full, today=date(2026, 12, 15)).fetch(
            {"place": "Pune, Maharashtra, India", "categories": ["Film"], "days": 7})
        self.assertEqual(asked, ["film screenings in Pune", "events in Pune"])  # narrow search empty: plain retry
        self.assertEqual(len(got["events"]), 2)
        self.assertEqual([(e["name"], e["date"], e["time"]) for e in data["events"]],
                         [("Stand-up Comedy Night", "2026-12-17", "20:30"), ("Sunburn Arena ft. DJ", "2026-12-19", "19:00")])
        sunburn = data["events"][1]
        self.assertEqual((sunburn["url"], sunburn["venue"], sunburn["distance"]), ("https://bms.example/sunburn", "Mahalaxmi Lawns", None))
        self.assertEqual(g._date("Jan 3"), date(2027, 1, 3))  # Google leaves the year out
        self.assertFalse(GoogleEventsSerpApi("").available())
        with self.assertRaises(ProviderError):
            GoogleEventsSerpApi("key", http=lambda u, p: {"error": "Invalid API key."}).fetch({"place": "Pune"})


class EventsPageTests(SectionsTestBase):
    def test_create_run_and_show_cards(self):
        self.chains["events"] = [FakeProvider("ticketmaster", "events", EVENTS)]
        self.llm.text = "A jazz night on Saturday and Hamlet on Monday stand out."
        r = self.post("/sections/new/events", {"location_query": "Pune", "radius": "10", "days_ahead": "7",
                                               "max_items": "10", "categories": ["Music", "Arts & Theatre"],
                                               "schedule_time": "09:00", "days": ["4"], "channel": "app",
                                               "active": "on", "run_now": "1"})
        self.assertEqual(r.status_code, 303, r.text[:1500])
        sid = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
        s = query_one(self.conn, "SELECT title, settings FROM core.sections WHERE id = %s", (sid,))
        self.assertEqual((s["title"], s["settings"]["categories"]), ("Events near Pune", ["Music", "Arts & Theatre"]))
        run = query_one(self.conn, "SELECT status, provider, items_count FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["provider"], run["items_count"]), ("succeeded", "ticketmaster", 3))
        page = self.client.get(f"/sections/{sid}").text
        self.assertEqual(page.count('class="ev-card"'), 2)  # the cancelled one is hidden
        self.assertIn("Hamlet on Monday stand out", page)
        self.assertIn('href="https://tm.example/1"', page)
        self.assertIn("10 miles", page)
        self.assertEqual(self.client.get("/dashboard").text.count('class="ev-card"'), 2)
        edit = self.client.get(f"/sections/{sid}/edit").text
        self.assertIn('value="Music" checked', edit)
        self.assertIn('name="days_ahead" min="1" max="30" value="7"', edit)

    def test_india_uses_google_events_first(self):
        tm = FakeProvider("ticketmaster", "events", EVENTS)
        google = FakeProvider("serpapi_events", "events", GoogleEventsSerpApi(
            "k", http=lambda u, p: SERP_RESPONSE, today=date(2026, 12, 15)).fetch({"place": "Pune", "days": 7}))
        self.chains["events"] = [tm, google]
        self.deps.geocode = lambda q: PUNE_IN
        r = self.post("/sections/new/events", {"location_query": "Pune", "schedule_time": "09:00", "days": ["4"],
                                               "run_now": "1"})
        sid = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
        run = query_one(self.conn, "SELECT status, provider, items_count FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["provider"], run["items_count"], tm.calls, google.calls), ("serpapi_events", 2, 0, 1))
        page = self.client.get(f"/sections/{sid}").text
        self.assertIn('href="https://bms.example/sunburn"', page)
        # an older place without a country code is still recognised by its name
        self.assertEqual(USE_CASES["events"].country_code({"name": "Mumbai, Maharashtra, India"}), "in")
        self.assertEqual(USE_CASES["events"].country_code({"name": "London, England, United Kingdom"}), "")

    def test_google_falls_back_to_ticketmaster_when_empty(self):
        google = FakeProvider("serpapi_events", "events", {"events": []})
        tm = FakeProvider("ticketmaster", "events", EVENTS)
        self.chains["events"] = [tm, google]
        self.deps.geocode = lambda q: PUNE_IN
        r = self.post("/sections/new/events", {"location_query": "Pune", "schedule_time": "09:00", "days": ["4"],
                                               "run_now": "1"})
        sid = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
        run = query_one(self.conn, "SELECT provider, warnings FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual(run["provider"], "ticketmaster")
        self.assertIn("Serpapi_Events: no results", run["warnings"])

    def test_missing_key_fails_with_clear_message(self):
        self.chains["events"] = [Ticketmaster("")]
        r = self.post("/sections/new/events", {"location_query": "Pune", "schedule_time": "09:00", "days": ["4"],
                                               "run_now": "1"})
        sid = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
        run = query_one(self.conn, "SELECT status, error FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual(run["status"], "failed")
        self.assertIn("TICKETMASTER_API_KEY", run["error"])


if __name__ == "__main__":
    unittest.main()

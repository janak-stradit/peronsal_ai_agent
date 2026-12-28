"""Today page, first visit, ask box, routines and the installable app. Run: python -m unittest tests.test_today -v"""
from __future__ import annotations

import json
import re
import unittest
from datetime import datetime, time, timezone

from personal_ai.db import query
from personal_ai.sections.providers import reverse_geocode
from personal_ai.web import today
from tests.test_sections import SectionsTestBase

NOW = datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)  # 8:30 am in Kolkata, a Monday
USER = {"full_name": "Asha Rao", "timezone": "Asia/Kolkata"}


def section(title="News", **kw):
    return {"id": title, "title": title, "use_case": "news", "active": True, "run_status": None, "run_finished_at": None,
            "next_run_at": None, "run_data": None, "schedule_time": time(7, 0), **kw}


def wet(chance):
    return {"cities": [{"short": "Pune", "units": {"temp": "°C"}, "current": {"condition": "Cloudy"},
                        "daily": [{"condition": "Showers", "precip_chance": chance, "temp_max": 27}]}]}


class TodayRules(unittest.TestCase):
    def test_weather_leads_when_it_matters(self):
        done = {"run_status": "succeeded", "run_finished_at": NOW}
        t = today.build(USER, [section("Rain", use_case="weather", run_data=wet(80), **done), section(**done)], NOW)
        self.assertEqual((t["greeting"], t["headline"]), ("Good morning, Asha.", "Take an umbrella today."))
        self.assertEqual(t["lead"], "There's an 80% chance of rain in Pune. One more thing is ready for you below.")
        t = today.build(USER, [section("Dry", use_case="weather", run_data=wet(10), **done)], NOW)
        self.assertEqual(t["headline"], "One thing is ready for you.")

    def test_old_results_are_not_called_ready(self):
        old = section(run_status="succeeded", run_finished_at=datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc),
                      next_run_at=datetime(2026, 12, 28, 11, 30, tzinfo=timezone.utc))
        t = today.build(USER, [old], NOW)
        self.assertEqual((t["headline"], t["lead"]), ("Nothing new yet today.", "News comes next: 5:00 pm."))
        self.assertEqual(t["ready"][0]["when"], "yesterday, 8:30 am")
        self.assertEqual([(d["time"], d["state"]) for d in t["day"]], [("5:00 pm", "Coming up")])

    def test_other_states(self):
        self.assertEqual(today.build(USER, [section(run_status="running")], NOW)["headline"], "I'm working on it now.")
        self.assertEqual(today.build(USER, [section(run_status="failed", run_finished_at=NOW)], NOW)["headline"],
                         "Something needs your help.")
        self.assertEqual(today.build(USER, [section(active=False)], NOW)["headline"], "Everything is paused.")

    def test_understand(self):
        for text, expected in {
            "Send me cricket news every morning": ("news", {"topics": "cricket"}),
            "news about AI and wealth management": ("news", {"topics": "AI and wealth management"}),
            "will it rain in New York tomorrow?": ("weather", {"place": "New York"}),
            "weather": ("weather", {"place": ""}),
            "concerts near London, UK this weekend": ("events", {"place": "London, UK"}),
            "Research Northwind": ("prospect_brief", {"company": "Northwind"}),
            "Write a brief on Acme Bank": ("prospect_brief", {"company": "Acme Bank"}),
            "shorten my pitch": ("thirty_sec_pitch", {}),
            "book me a flight": None, "": None, "training plan": None,
        }.items():
            with self.subTest(text):
                self.assertEqual(today.understand(text), expected)


class TodayPages(SectionsTestBase):
    def test_first_visit_sets_up_what_was_ticked(self):
        page = self.client.get("/dashboard").text
        self.assertIn("What should I take care of for you?", page)
        r = self.post("/welcome", {"pick": ["news", "weather"], "news": "AI, startups", "weather": "Pune"})
        self.assertEqual((r.status_code, r.headers.get("location")), (303, "/dashboard?msg=all_set"), r.text[:500])
        rows = query(self.conn, "SELECT use_case, active, next_run_at FROM core.sections WHERE user_id = %s ORDER BY use_case",
                     (self.user["id"],))
        self.assertEqual([(s["use_case"], s["active"]) for s in rows], [("news", True), ("weather", True)])
        self.assertTrue(all(s["next_run_at"] for s in rows))
        page = self.client.get("/dashboard").text
        self.assertIn("Two things are ready", page)
        self.assertIn('class="wx-card"', page)

    def test_first_visit_is_all_or_nothing(self):
        r = self.post("/welcome", {"pick": ["news", "weather"], "news": "AI", "weather": "Atlantis"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Could not find a place", r.text)
        self.assertIn('value="AI"', r.text)  # what was typed is kept
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.sections WHERE user_id = %s", (self.user["id"],)), [])
        self.assertIn("Tick at least one", self.post("/welcome").text)

    def test_picked_place_is_one_place(self):
        label = "Pune, Pune City, Maharashtra, India"
        self.post("/welcome", {"pick": ["weather"], "weather": label})
        self.create("weather", location_query=f"{label}\nPune Camp, Pune, India", places_exact="1")
        rows = query(self.conn, "SELECT settings FROM core.sections WHERE user_id = %s", (self.user["id"],))
        self.assertEqual(sorted([c["query"] for c in r["settings"]["cities"]] for r in rows),
                         [[label], [label, "Pune Camp, Pune, India"]])

    def test_use_my_location(self):
        from unittest.mock import patch
        self.assertEqual(self.client.get("/dashboard").text.count(" data-place"), 2)
        reply = {"address": {"city": "Pune", "state": "Maharashtra", "country": "India"}}
        with patch("personal_ai.sections.providers.reverse_geocode", return_value="Pune, Maharashtra, India"):
            self.assertEqual(self.client.get("/api/places/here?lat=18.52&lon=73.86").json(), {"label": "Pune, Maharashtra, India"})
        with patch("personal_ai.sections.providers.reverse_geocode", return_value=None):
            self.assertEqual(self.client.get("/api/places/here?lat=0&lon=0").status_code, 404)
        self.assertEqual(self.client.get("/api/places/here?lat=99&lon=0").status_code, 422)
        self.assertEqual(self.new_client().get("/api/places/here?lat=1&lon=1", follow_redirects=False).status_code, 303)
        sent = {}
        self.assertEqual(reverse_geocode(18.52043, 73.85674, lambda url, p: sent.update(p) or reply), "Pune, Maharashtra, India")
        self.assertEqual((sent["lat"], sent["lon"]), (18.52, 73.86))  # rounded before it leaves the server
        self.assertIsNone(reverse_geocode(0, 0, lambda url, p: {"error": "Unable to geocode"}))

    def test_access_limits_apply(self):
        from personal_ai.web import accounts as acc
        acc.set_allowed_use_cases(self.conn, self.user["id"], ["news"])
        self.assertNotIn('value="weather"', self.client.get("/dashboard").text)
        self.post("/welcome", {"pick": ["weather"], "weather": "Pune"})
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.sections WHERE user_id = %s", (self.user["id"],)), [])
        r = self.client.get("/ask?q=weather in Pune", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/sections/new?msg=ask_unsure")

    def test_ask_opens_a_filled_in_form(self):
        r = self.client.get("/ask", params={"q": "cricket news every morning"}, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/sections/new/news?topics=cricket")
        self.assertIn("cricket", self.client.get(r.headers["location"]).text)
        self.assertIn("&lt;b&gt;x", self.client.get("/sections/new/news", params={"topics": "<b>x"}).text)

    def test_failed_run_is_explained_plainly(self):
        self.news.error = "HTTP 500: boom"
        sid = self.create(run_now="1")
        page = self.client.get("/dashboard").text
        self.assertIn("I couldn't get", page)
        self.assertNotIn("boom", page)
        self.news.error = None
        r = self.post(f"/sections/{sid}/run", {"back": "dashboard"})
        self.assertEqual(r.headers["location"], "/dashboard?msg=trying_again")

    def test_routines_switch(self):
        sid = self.create()
        self.assertIn('aria-checked="true"', self.client.get("/routines").text)
        r = self.post(f"/sections/{sid}/toggle", {"back": "routines"})
        self.assertEqual(r.headers["location"], "/routines?msg=routine_paused")
        self.assertIn('aria-checked="false"', self.client.get("/routines").text)

    def test_signed_out_is_sent_to_login(self):
        c = self.new_client()
        for path in ("/routines", "/ask?q=news", "/install"):
            self.assertEqual(c.get(path, follow_redirects=False).headers["location"], "/login", path)

    def test_installable(self):
        page = self.client.get("/login").text
        self.assertIn('rel="manifest"', page)
        manifest = json.loads(self.client.get("/static/manifest.webmanifest").text)
        for i in manifest["icons"]:
            self.assertEqual(self.client.get(i["src"]).status_code, 200)
        sw = self.client.get("/sw.js")
        self.assertIn("javascript", sw.headers["content-type"])
        for path in re.findall(r"'(/static/[^']+)'", sw.text):
            if path != "/static/":
                self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/install").status_code, 200)

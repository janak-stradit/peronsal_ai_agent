"""Phase 2 tests: news and weather sections. Run:  .venv\\Scripts\\python.exe -m unittest -v

No network and no LLM calls: fake providers, geocoder and LLM. Uses the local database inside a
rolled-back transaction, like tests/test_web_auth.py.
"""
from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import datetime, time, timezone
from types import SimpleNamespace as NS

from personal_ai.db import query, query_one
from personal_ai.llm import CallRecord, CallResult
from personal_ai.sections import gateway
from personal_ai.sections import service as sec
from personal_ai.sections.providers import ProviderError
from personal_ai.sections.scheduler import claim_due
from personal_ai.sections.usecases import USE_CASES, SettingsError
from personal_ai.web.app import create_app
from tests.test_web_auth import PASSWORD, SharedConn, WebTestBase

from fastapi.testclient import TestClient

ARTICLES = [
    {"title": "Big AI launch", "url": "https://example.com/a", "source": "Example", "published_at": "2026-12-15T08:00:00Z", "summary": "x"},
    {"title": "Startup raises $10M", "url": "https://example.com/b", "source": "Daily", "published_at": "2026-12-15T07:00:00Z", "summary": "y"},
]
WEATHER = {"current": {"temp": 24, "feels_like": 25, "humidity": 60, "wind": 10, "condition": "Partly cloudy"},
           "daily": [{"date": "2026-12-15", "condition": "Sunny", "temp_max": 31, "temp_min": 18, "precip_chance": 10, "uv_max": 6},
                     {"date": "2026-12-16", "condition": "Rain", "temp_max": 27, "temp_min": 19, "precip_chance": 80, "uv_max": 3}],
           "units": {"temp": "°C", "wind": "km/h", "precip": "mm"}, "alerts": []}
NEWS_JSON = '{"topics": [{"topic": "AI", "summary": "AI and funding lead today.", "stories": [{"article": 1, "headline": "AI launch", "detail": "A big launch."}]}, {"topic": "startups", "summary": "Startups keep raising money.", "stories": [{"article": 2, "headline": "Funding round", "detail": "A startup raised $10M."}]}]}'
PUNE = {"name": "Pune, Maharashtra, India", "latitude": 18.52, "longitude": 73.86, "timezone": "Asia/Kolkata"}


class FakeProvider:
    def __init__(self, name, kind, data=None, error=None, limit=1000):
        self.name, self.label, self.kind, self.daily_limit, self.ttl_minutes = name, name.title(), kind, limit, 15
        self.data, self.error, self.calls = data, error, 0

    def available(self):
        return True

    def fetch(self, request):
        self.calls += 1
        if self.error:
            raise ProviderError(self.error)
        return self.data


class FakeLLM:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        response = NS(content=[NS(type="text", text=self.text)], stop_reason="end_turn")
        return CallResult(response=response, responses=[response], records=[CallRecord(model="fake", input_tokens=50, output_tokens=20)])


class ScheduleTests(unittest.TestCase):
    def test_next_run_daily_and_weekdays(self):
        after = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)          # Tue 07:30 in Kolkata
        nxt = sec.next_run(after, time(7, 0), list(range(7)), "Asia/Kolkata")
        self.assertEqual(nxt, datetime(2026, 12, 16, 1, 30, tzinfo=timezone.utc))   # Wed 07:00 IST
        nxt = sec.next_run(after, time(9, 0), [5, 6], "Asia/Kolkata")       # weekends only
        self.assertEqual(nxt, datetime(2026, 12, 19, 3, 30, tzinfo=timezone.utc))   # Sat 09:00 IST

    def test_next_run_dst(self):
        after = datetime(2026, 3, 7, 20, 0, tzinfo=timezone.utc)
        nxt = sec.next_run(after, time(7, 0), list(range(7)), "America/New_York")
        self.assertEqual(nxt, datetime(2026, 3, 8, 11, 0, tzinfo=timezone.utc))      # after the switch to EDT

    def test_bad_schedule_input(self):
        for bad in ("25:00", "7", "ab:cd"):
            with self.assertRaises(Exception):
                sec.parse_time(bad)
        with self.assertRaises(Exception):
            sec.parse_days([])


class UseCaseTests(unittest.TestCase):
    def test_news_validation(self):
        uc = USE_CASES["news"]
        s = uc.validate({"topics": "AI, startups, AI", "max_items": "7"}, None, None)
        self.assertEqual(s["max_items"], 7)
        self.assertEqual(s["topics"], ["AI", "startups"])
        for bad in ({"topics": ""}, {"topics": ",".join(str(i) for i in range(11))}, {"topics": "x", "max_items": "99"}, {"topics": "x", "max_items": "3"},
                    {"topics": "x", "language": "xx"}):
            with self.assertRaises(SettingsError):
                uc.validate(bad, None, None)

    def test_weather_validation_and_reuse(self):
        uc, calls = USE_CASES["weather"], []
        geo = lambda q: calls.append(q) or (PUNE if "pune" in q.lower() else None)  # noqa: E731
        s = uc.validate({"location_query": "Pune"}, None, geo)
        self.assertEqual(s["location"]["name"], PUNE["name"])
        uc.validate({"location_query": "pune", "units": "imperial"}, s, geo)  # same place: no new lookup
        self.assertEqual(calls, ["Pune"])
        with self.assertRaises(SettingsError):
            uc.validate({"location_query": "Atlantis"}, None, geo)

    def test_news_grouped_by_topic(self):
        uc = USE_CASES["news"]
        settings = {"topics": ["AI", "startups", "space"], "language": "en", "country": "", "max_items": 3}
        groups = dict(uc.group(settings, {"articles": ARTICLES}))
        self.assertEqual([a["url"] for a in groups["AI"]], ["https://example.com/a"])
        self.assertEqual([a["url"] for a in groups["startups"]], ["https://example.com/b"])  # plural matches
        md = uc.render(settings, {"articles": ARTICLES})
        self.assertIn("## AI\n- [Big AI launch](https://example.com/a)", md)
        self.assertIn("## space\n*No new stories in the last two days.*", md)
        system, prompt = uc.llm_prompt(settings, {"articles": ARTICLES}, {"full_name": "Test"})
        self.assertIn('<topic name="startups">\n[2] Startup raises', prompt)
        self.assertNotIn("https://", prompt)  # the model never sees URLs, so it cannot invent them

    def test_news_summary_links_come_from_articles(self):
        uc = USE_CASES["news"]
        settings = {"topics": ["AI", "startups"], "language": "en", "country": "", "max_items": 3}
        answer = {"topics": [
            {"topic": "ai", "summary": "AI dominated. See https://evil.example now.",
             "stories": [{"article": 1, "headline": "Launch", "detail": "Big [x](https://made-up.example)."},
                         {"article": 2, "headline": "Wrong topic", "detail": "Not listed under AI."},
                         {"article": 99, "headline": "Invented", "detail": "No such article."}]}]}
        md, removed = uc.finish(json.dumps(answer), settings, {"articles": ARTICLES})
        self.assertIn("## AI\nAI dominated. See now.\n\n- **Launch**: Big x. [Example](https://example.com/a)", md)
        self.assertIn("## startups\n- [Startup raises $10M](https://example.com/b)", md)  # skipped topic: plain list
        self.assertNotIn("made-up", md)
        self.assertNotIn("evil", md)
        self.assertEqual(removed, 2)
        with self.assertRaises(ValueError):
            uc.finish("not json", settings, {"articles": ARTICLES})

    def test_weather_render(self):
        md = USE_CASES["weather"].render({"location": PUNE, "units": "metric"}, WEATHER)
        self.assertIn("**Today:** Sunny, high 31°C", md)
        self.assertIn("rain chance 80%", md)


class SectionsTestBase(WebTestBase):
    def setUp(self):
        super().setUp()
        self.news = FakeProvider("news_a", "news", {"articles": ARTICLES})
        self.weather = FakeProvider("weather_a", "weather", WEATHER)
        self.llm = FakeLLM(NEWS_JSON)
        self.chains = {"news": [self.news], "weather": [self.weather]}
        deps = sec.Deps(settings=dataclasses.replace(self.settings, scheduler_enabled=False, llm_provider="anthropic"),
                        providers=lambda kind: self.chains.get(kind, []),
                        geocode=lambda q: PUNE if "pune" in q.lower() else None,
                        llm_factory=lambda: self.llm, send_mail=self._capture_mail)
        self.deps = deps
        self.app = create_app(deps.settings, connect_fn=lambda: self.conn, send_mail_fn=self._capture_mail, deps=deps,
                              run_inline=True)
        self.client = TestClient(self.app)
        self.client.get("/login")
        self.user = self.make_user()
        self.login_html(self.user["email"])

    def _capture_mail(self, **m):
        self.mail.append(m)
        return "test"

    def create(self, use_case="news", **fields):
        data = {"topics": "AI, startups", "language": "en", "country": "", "max_items": "7",
                "schedule_time": "07:00", "days": ["0", "1", "2", "3", "4"], "channel": "app", "active": "on"} \
            if use_case == "news" else {"location_query": "Pune", "units": "metric", "schedule_time": "06:30",
                                        "days": [str(i) for i in range(7)], "channel": "app", "active": "on"}
        data.update(fields)
        r = self.post(f"/sections/new/{use_case}", data)
        self.assertEqual(r.status_code, 303, r.text[:2000])
        return r.headers["location"].split("?")[0].rsplit("/", 1)[1]


class SectionPageTests(SectionsTestBase):
    def test_create_news_and_run_now(self):
        sid = self.create(run_now="1")
        page = self.client.get(f"/sections/{sid}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("AI and funding lead today.", page.text)
        self.assertIn('href="https://example.com/a"', page.text)
        run = query_one(self.conn, "SELECT * FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["provider"], run["items_count"], run["llm_model"], run["delivered_via"]),
                         ("succeeded", "news_a", 2, self.settings.model_writer, "app"))
        section = query_one(self.conn, "SELECT next_run_at, schedule_days FROM core.sections WHERE id = %s", (sid,))
        self.assertIsNotNone(section["next_run_at"])
        self.assertEqual(list(section["schedule_days"]), [0, 1, 2, 3, 4])
        dash = self.client.get("/dashboard")
        self.assertIn("AI, startups", dash.text)
        self.assertIn("AI and funding lead today.", dash.text)
        actions = [a["action"] for a in query(self.conn,
                   "SELECT action FROM core.activity_log WHERE target_id = %s ORDER BY id", (sid,))]
        self.assertEqual(actions, ["section_created", "section_run_started", "section_run_finished"])

    def test_llm_failure_falls_back_to_plain_briefing(self):
        self.llm.error = RuntimeError("insufficient balance")
        sid = self.create(run_now="1")
        run = query_one(self.conn, "SELECT status, summary_md, warnings FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual(run["status"], "partial")
        self.assertIn("[Big AI launch](https://example.com/a)", run["summary_md"])
        self.assertIn("AI summary unavailable", run["warnings"][0])
        self.assertIn("showing the plain briefing", self.client.get(f"/sections/{sid}").text)

    def test_provider_failure_marks_run_failed(self):
        self.news.error = "HTTP 500: boom"
        sid = self.create(run_now="1")
        run = query_one(self.conn, "SELECT status, error FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual(run["status"], "failed")
        self.assertIn("boom", run["error"])
        self.assertIn("This didn't work", self.client.get(f"/sections/{sid}").text)

    def test_weather_by_email(self):
        self.llm.text = "A warm, dry day. Rain arrives tomorrow, so keep an umbrella handy."
        sid = self.create("weather", channel="email", run_now="1")
        run = query_one(self.conn, "SELECT status, summary_md, delivered_via, llm_model FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["delivered_via"]), ("succeeded", "test"))
        self.assertTrue(run["summary_md"].startswith("A warm, dry day."))  # LLM sentences, then the data lines
        self.assertIn("**Tomorrow:** Rain", run["summary_md"])
        self.assertEqual(self.mail[-1]["to"], self.user["email"])
        self.assertIn("Weather in Pune", self.mail[-1]["subject"])

    def test_weather_several_cities_as_cards(self):
        places = {"pune": PUNE, "mumbai": {"name": "Mumbai, Maharashtra, India", "latitude": 19.07, "longitude": 72.88}}
        self.deps.geocode = lambda q: next((v for k, v in places.items() if k in q.lower()), None)
        hourly = [{"time": f"2026-12-15T{h:02d}:00", "temp": 20 + h % 7, "precip_chance": 10, "condition": "Clear sky"}
                  for h in range(24)]
        self.weather.data = {**WEATHER, "hourly": hourly}
        self.llm.text = "Pune is dry and warm; Mumbai is humid, so carry water."
        sid = self.create("weather", location_query="Mumbai,India ,Pune,India", run_now="1")
        s = query_one(self.conn, "SELECT title, settings FROM core.sections WHERE id = %s", (sid,))
        self.assertEqual([c["query"] for c in s["settings"]["cities"]], ["Mumbai, India", "Pune, India"])
        self.assertEqual(s["title"], "Weather in Mumbai, Pune")
        run = query_one(self.conn, "SELECT status, items_count, summary_md FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["items_count"]), ("succeeded", 2))
        self.assertIn("## Mumbai\n**Now in Mumbai", run["summary_md"])  # email and PDF keep a text version
        page = self.client.get(f"/sections/{sid}").text
        self.assertEqual(page.count('class="wx-card"'), 2)
        self.assertIn("Mumbai is humid", page)          # the AI tip above the cards
        self.assertIn("<polyline", page)                 # hourly curve
        self.assertIn("Mumbai, India\nPune, India", self.client.get(f"/sections/{sid}/edit").text)
        self.assertEqual(self.client.get("/dashboard").text.count('class="wx-card"'), 2)
        with self.assertRaises(SettingsError):
            USE_CASES["weather"].validate({"location_query": "\n".join(f"Pune {i}" for i in range(7))}, None,
                                          lambda q: PUNE)

    def test_validation_errors_keep_form_values(self):
        r = self.post("/sections/new/news", {"topics": "", "schedule_time": "07:00", "days": ["0"]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Add at least one topic", r.text)
        r = self.post("/sections/new/weather", {"location_query": "Atlantis", "schedule_time": "07:00", "days": ["0"]})
        self.assertIn("Could not find a place", r.text)
        self.assertIn('>Atlantis</textarea>', r.text)
        r = self.post("/sections/new/news", {"topics": "AI", "schedule_time": "07:00"})
        self.assertIn("Pick at least one day", r.text)

    def test_edit_pause_delete(self):
        sid = self.create()
        r = self.post(f"/sections/{sid}/edit", {"title": "Morning AI", "topics": "AI", "language": "en", "country": "in",
                                                "max_items": "8", "schedule_time": "08:15", "days": ["5", "6"],
                                                "channel": "app", "active": "on"})
        self.assertEqual(r.status_code, 303)
        s = query_one(self.conn, "SELECT title, settings, schedule_time FROM core.sections WHERE id = %s", (sid,))
        self.assertEqual((s["title"], s["settings"]["country"], s["schedule_time"]), ("Morning AI", "in", time(8, 15)))
        self.post(f"/sections/{sid}/toggle")
        self.assertIsNone(query_one(self.conn, "SELECT next_run_at FROM core.sections WHERE id = %s", (sid,))["next_run_at"])
        self.assertIn("Switched off", self.client.get(f"/sections/{sid}").text)
        self.post(f"/sections/{sid}/toggle")
        self.assertIsNotNone(query_one(self.conn, "SELECT next_run_at FROM core.sections WHERE id = %s", (sid,))["next_run_at"])
        self.assertEqual(self.post(f"/sections/{sid}/delete").headers["location"], "/dashboard?msg=section_deleted")
        self.assertEqual(self.client.get(f"/sections/{sid}").status_code, 404)

    def test_other_users_cannot_see_or_run(self):
        sid = self.create()
        other = self.make_user()
        c = self.new_client()
        self.login_html(other["email"], client=c)
        self.assertEqual(c.get(f"/sections/{sid}").status_code, 404)
        self.assertEqual(self.post(f"/sections/{sid}/run", client=c).status_code, 404)
        self.assertEqual(self.post(f"/sections/{sid}/delete", client=c).status_code, 404)

    def test_admin_sees_runs(self):
        sid = self.create(run_now="1")
        admin = self.make_user("admin")
        c = self.new_client()
        self.login_html(admin["email"], client=c)
        page = c.get("/admin/runs")
        self.assertEqual(page.status_code, 200)
        self.assertIn(self.user["email"], page.text)
        self.assertIn("news a", page.text)  # provider usage table
        self.assertIn("AI, startups", c.get(f"/admin/users/{self.user['id']}").text)
        self.assertEqual(self.client.get("/admin/runs").status_code, 403)


class PdfTests(SectionsTestBase):
    def test_download_pdf_of_latest_and_chosen_run(self):
        sid = self.create()
        self.assertEqual(self.client.get(f"/sections/{sid}/pdf").status_code, 404)  # nothing to download yet
        self.post(f"/sections/{sid}/run")
        page = self.client.get(f"/sections/{sid}").text
        self.assertIn(f"/sections/{sid}/pdf?run=", page)
        self.assertIn(f'href="/sections/{sid}/pdf"', self.client.get("/dashboard").text)
        r = self.client.get(f"/sections/{sid}/pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn('filename="AI-startups-', r.headers["content-disposition"])
        run_id = query_one(self.conn, "SELECT id FROM core.section_runs WHERE section_id = %s", (sid,))["id"]
        self.assertEqual(self.client.get(f"/sections/{sid}/pdf?run={run_id}").status_code, 200)
        other = self.new_client()
        stranger = self.make_user(email="stranger-pdf@example.test")
        self.login_html(stranger["email"], client=other)
        self.assertEqual(other.get(f"/sections/{sid}/pdf").status_code, 404)  # not their section

    def test_pdf_renders_markdown_and_unicode(self):
        from personal_ai.pdf_export import section_pdf
        md = ("**Week 07 Dec - 13 Dec 2026** · 4 files received.\n\n## Overview\nAVIR’s Meta work — €12m, “quoted”.\n\n"
              "## Sales AI Agent\n- **Done:** a [link](https://example.com/x)\n- *note*\n\n### Sub\nText <b>not</b> markup & more\n")
        pdf = section_pdf("Stradit weekly product update", md, subtitle="Team weekly report")
        self.assertTrue(pdf.startswith(b"%PDF") and len(pdf) > 1500)


class SendNowTests(SectionsTestBase):
    def test_send_now_emails_latest_result(self):
        sid = self.create(run_now="1")
        self.mail.clear()
        r = self.post(f"/sections/{sid}/send", {"back": "dashboard"})
        self.assertEqual(r.headers["location"], "/dashboard?msg=section_sent_outbox")  # fake mailer returns "test"
        m = self.mail[-1]
        self.assertEqual(m["to"], self.user["email"])
        self.assertIn("AI, startups", m["subject"])
        self.assertIn("AI and funding lead today.", m["body"])
        self.assertIn('href="https://example.com/a"', m["html"])
        self.assertIn("Email it to me", self.client.get("/dashboard").text)
        self.assertEqual(self.actions(self.user["id"])[0], "section_sent")

    def test_send_now_needs_a_result(self):
        sid = self.create()
        self.assertNotIn("Email it to me", self.client.get(f"/sections/{sid}").text)
        r = self.post(f"/sections/{sid}/send")
        self.assertEqual(r.headers["location"], f"/sections/{sid}?msg=send_nothing")
        self.assertEqual(self.mail, [])

    def test_unconfirmed_email_is_not_sent_to(self):
        sid = self.create(channel="email", run_now="1")
        self.mail.clear()
        self.conn.cursor().execute("UPDATE core.users SET email_verified_at = NULL WHERE id = %s", (self.user["id"],))
        self.assertEqual(self.post(f"/sections/{sid}/send").headers["location"], f"/sections/{sid}?msg=send_unconfirmed")
        self.post(f"/sections/{sid}/run")   # scheduled-style email delivery is skipped too
        run = query_one(self.conn, """SELECT status, delivered_via, warnings FROM core.section_runs WHERE section_id = %s
                                      AND delivered_via = 'app'""", (sid,))  # the second run (same now() in one tx)
        self.assertEqual((run["status"], run["delivered_via"]), ("partial", "app"))
        self.assertIn("not confirmed", run["warnings"][-1])
        self.assertEqual(self.mail, [])
        admin = self.make_user("admin")
        c = self.new_client()
        self.login_html(admin["email"], client=c)
        self.assertIn("Mark confirmed", c.get(f"/admin/users/{self.user['id']}").text)
        self.post(f"/admin/users/{self.user['id']}/verify-email", client=c)
        self.assertEqual(self.post(f"/sections/{sid}/send").headers["location"], f"/sections/{sid}?msg=section_sent_outbox")

    def test_mail_server_failure_and_limit(self):
        sid = self.create(run_now="1")
        def broken(**m):
            raise OSError("535 Authentication unsuccessful")
        self.deps.send_mail = broken
        self.assertEqual(self.post(f"/sections/{sid}/send").headers["location"], f"/sections/{sid}?msg=send_failed")
        self.assertEqual(self.actions(self.user["id"])[0], "section_send_failed")
        self.deps.send_mail = self._capture_mail
        for _ in range(sec.MAX_SENDS_PER_HOUR):
            self.post(f"/sections/{sid}/send")
        self.assertEqual(self.post(f"/sections/{sid}/send").headers["location"], f"/sections/{sid}?msg=send_limit")

    def test_send_api(self):
        r = self.client.post("/api/v1/auth/login", json={"email": self.user["email"], "password": PASSWORD})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        sid = self.create(run_now="1")
        r = self.client.post(f"/api/v1/sections/{sid}/send", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.mail[-1]["to"], self.user["email"])


class GatewayAndSchedulerTests(SectionsTestBase):
    def test_fallback_cache_and_limit(self):
        broken = FakeProvider("broken", "news", error="HTTP 503")
        good = FakeProvider("good", "news", {"articles": ARTICLES})
        req = {"topics": ["AI"], "language": "en", "country": "", "max_items": 5}
        r1 = gateway.fetch(self.conn, [broken, good], req)
        self.assertEqual((r1.provider, r1.from_cache), ("good", False))
        self.assertIn("Broken: HTTP 503", r1.warnings[0])
        r2 = gateway.fetch(self.conn, [good], req)
        self.assertEqual((r2.from_cache, good.calls), (True, 1))
        limited = FakeProvider("limited", "news", {"articles": ARTICLES}, limit=0)
        with self.assertRaises(gateway.NoProviderAvailable):
            gateway.fetch(self.conn, [limited], {**req, "topics": ["other"]})
        usage = {r["provider"]: r for r in sec.provider_usage(self.conn, 1)}
        self.assertEqual((usage["broken"]["errors"], usage["good"]["calls"]), (1, 1))

    def test_scheduler_claims_due_section_once(self):
        sid = self.create()
        self.conn.cursor().execute("UPDATE core.sections SET next_run_at = now() - interval '1 minute' WHERE id = %s", (sid,))
        claimed = [c for c in claim_due(self.conn) if str(c["section_id"]) == sid]
        self.assertEqual(len(claimed), 1)
        nxt = query_one(self.conn, "SELECT next_run_at FROM core.sections WHERE id = %s", (sid,))["next_run_at"]
        self.assertGreater(nxt, datetime.now(timezone.utc))
        self.assertEqual([c for c in claim_due(self.conn) if str(c["section_id"]) == sid], [])
        from personal_ai.sections.runner import run_section
        self.assertEqual(run_section(self.conn, self.deps, claimed[0]["run_id"])["status"], "succeeded")
        log = query_one(self.conn, """SELECT actor_email FROM core.activity_log WHERE target_id = %s
                                      AND action = 'section_run_finished'""", (sid,))
        self.assertEqual(log["actor_email"], "scheduler")

    def test_timezone_change_reschedules(self):
        sid = self.create()
        before = query_one(self.conn, "SELECT next_run_at FROM core.sections WHERE id = %s", (sid,))["next_run_at"]
        self.post("/account/profile", {"full_name": "Test user", "timezone": "Pacific/Auckland"})
        after = query_one(self.conn, "SELECT next_run_at FROM core.sections WHERE id = %s", (sid,))["next_run_at"]
        self.assertNotEqual(before, after)


class SectionsApiTests(SectionsTestBase):
    def headers(self):
        r = self.client.post("/api/v1/auth/login", json={"email": self.user["email"], "password": PASSWORD})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_crud_and_run(self):
        h = self.headers()
        self.llm.text = "Warm and dry today."
        self.assertEqual({u["key"] for u in self.client.get("/api/v1/use-cases").json()}, {"news", "weather", "events", "team_report", "team_digest", "prospect_brief", "thirty_sec_pitch"})
        r = self.client.post("/api/v1/sections", headers=h, json={
            "use_case": "weather", "settings": {"location_query": "Pune", "units": "metric"}, "schedule_time": "06:00"})
        self.assertEqual(r.status_code, 201, r.text)
        s = r.json()
        self.assertEqual((s["title"], s["schedule_days"]), ("Weather in Pune", [0, 1, 2, 3, 4, 5, 6]))
        bad = self.client.post("/api/v1/sections", headers=h, json={"use_case": "news", "settings": {"topics": []}})
        self.assertEqual(bad.status_code, 400)
        run = self.client.post(f"/api/v1/sections/{s['id']}/run?wait=true", headers=h)
        self.assertEqual(run.status_code, 202, run.text)
        self.assertEqual(run.json()["status"], "succeeded")
        detail = self.client.get(f"/api/v1/runs/{run.json()['id']}", headers=h).json()
        self.assertEqual(detail["data"]["current"]["temp"], 24)
        self.assertEqual(len(self.client.get(f"/api/v1/sections/{s['id']}/runs", headers=h).json()), 1)
        p = self.client.patch(f"/api/v1/sections/{s['id']}", headers=h, json={"active": False})
        self.assertEqual((p.json()["active"], p.json()["next_run_at"]), (False, None))
        self.assertEqual(len(self.client.get("/api/v1/sections", headers=h).json()), 1)
        self.assertEqual(self.client.delete(f"/api/v1/sections/{s['id']}", headers=h).status_code, 200)
        self.assertEqual(self.client.get(f"/api/v1/sections/{s['id']}", headers=h).status_code, 404)

    def test_admin_api(self):
        h = self.headers()
        sid = self.client.post("/api/v1/sections", headers=h, json={"use_case": "news", "settings": {"topics": ["AI"]}}).json()["id"]
        self.client.post(f"/api/v1/sections/{sid}/run?wait=true", headers=h)
        self.assertEqual(self.client.get("/api/v1/admin/runs", headers=h).status_code, 403)
        admin = self.make_user("admin")
        r = self.client.post("/api/v1/auth/login", json={"email": admin["email"], "password": PASSWORD})
        ha = {"Authorization": f"Bearer {r.json()['access_token']}"}
        runs = self.client.get("/api/v1/admin/runs", headers=ha, params={"user_id": self.user["id"]}).json()
        self.assertEqual(runs[0]["section_title"], "AI")
        self.assertTrue(any(u["provider"] == "news_a" for u in self.client.get("/api/v1/admin/provider-usage", headers=ha).json()))


if __name__ == "__main__":
    unittest.main()

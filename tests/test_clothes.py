"""What the giant wears, and when. Run: python -m unittest tests.test_clothes -v"""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from personal_ai.db import query_one
from personal_ai.web import clothes
from personal_ai.web.services import ServiceError
from tests.test_talk import TalkBase

ALL = {"outfit": "chef", "festivals": list(clothes.FESTIVALS), "timezone": "Asia/Kolkata"}


class Calendar(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(clothes, "made", lambda name: True)
        p.start()
        self.addCleanup(p.stop)

    def test_the_festival_comes_before_the_job(self):
        for day, outfit in ((date(2026, 12, 30), "chef"), (date(2026, 12, 31), "new-year"), (date(2027, 1, 1), "new-year"), (date(2027, 1, 2), "chef"),
                            (date(2027, 3, 10), "eid"), (date(2027, 3, 22), "holi"), (date(2027, 8, 15), "independence-day"),
                            (date(2027, 9, 30), "navratri"), (date(2027, 10, 29), "diwali"), (date(2027, 12, 25), "christmas")):
            self.assertEqual(clothes.wears(ALL, day), outfit, day)

    def test_only_what_the_person_picked(self):
        self.assertEqual(clothes.wears({**ALL, "festivals": ["holi"]}, date(2027, 10, 29)), "chef")
        self.assertEqual(clothes.wears({"outfit": "", "festivals": []}, date(2027, 1, 1)), "")
        self.assertEqual(clothes.wears(None), "")

    def test_no_two_festivals_share_a_day_and_an_unknown_year_is_quiet(self):
        seen = {}
        for f in clothes.FESTIVALS:
            self.assertTrue(clothes.days(f, 2027), f)
            for a, b in clothes.days(f, 2027):
                self.assertLessEqual(a, b)
                for n in range(a.toordinal(), b.toordinal() + 1):
                    self.assertNotIn(n, seen, f)
                    seen[n] = f
        self.assertEqual(clothes.days("diwali", 2050), [])
        self.assertIsNone(clothes.coming("diwali", date(2050, 1, 1)))

    def test_the_next_festival_is_listed_first(self):
        with mock.patch.object(clothes, "today_for", lambda user: date(2027, 1, 5)):
            self.assertEqual([f["id"] for f in clothes.choices(ALL)["festivals"]],
                             ["eid", "holi", "independence-day", "navratri", "diwali", "christmas", "new-year"])

    def test_the_day_is_the_persons_own(self):
        self.assertIsInstance(clothes.today_for({"timezone": "Nowhere/Else"}), date)


class Pictures(unittest.TestCase):
    def test_an_outfit_without_pictures_is_never_worn_or_offered(self):
        with mock.patch.object(clothes, "made", lambda name: False):
            self.assertEqual(clothes.wears(ALL, date(2027, 1, 1)), "")
            self.assertEqual(clothes.choices(ALL), {"jobs": [], "festivals": []})
            with self.assertRaises(ServiceError):
                clothes.clean("chef", [], [])

    def test_what_is_ready(self):
        for name in (*clothes.FESTIVALS, *clothes.JOBS):
            self.assertTrue(clothes.made(name), name)


class Pages(TalkBase):
    def test_dressed_on_the_day_and_plain_on_other_days(self):
        self.create()
        with mock.patch.object(clothes, "today_for", lambda user: date(2027, 1, 1)):
            page = self.client.get("/dashboard").text
            self.assertRegex(page, r'src="/static/giant/new-year/\w+\.webp"')
            self.assertIn('data-wish="Happy New Year!"', page)
            self.assertIn("/static/giant/new-year/wave.webp", self.client.get("/talk").text)
        with mock.patch.object(clothes, "today_for", lambda user: date(2027, 2, 1)):
            page = self.client.get("/dashboard").text
            self.assertNotIn("new-year", page)
            self.assertNotIn("data-wish", page)

    def test_choose_on_the_account_page(self):
        page = self.client.get("/account").text
        self.assertRegex(page, r'name="festival_new-year" value="on" checked')
        self.assertEqual(self.post("/account/clothes", {"outfit": ""}).status_code, 303)
        self.assertNotRegex(self.client.get("/account").text, r'name="festival_new-year" value="on" checked')
        with mock.patch.object(clothes, "today_for", lambda user: date(2027, 1, 1)):
            self.assertNotIn("giant/new-year/", self.client.get("/talk").text)
        self.assertEqual(self.post("/account/clothes", {"outfit": "../secret"}).status_code, 400)
        self.assertEqual(self.post("/account/clothes", {"outfit": "", "festival_new-year": "on"}).status_code, 303)
        row = query_one(self.conn, "SELECT festivals FROM core.users WHERE id = %s", (self.user["id"],))
        self.assertEqual(row["festivals"], ["new-year"])

    def test_a_job_outfit_is_worn_on_every_page_until_a_festival(self):
        self.create()
        with mock.patch.object(clothes, "today_for", lambda user: date(2027, 2, 1)):
            page = self.client.get("/account").text
            for job in clothes.JOBS:
                self.assertIn(f'name="outfit" value="{job}"', page)
            self.assertEqual(self.post("/account/clothes", {"outfit": "chef", "festival_new-year": "on"}).status_code, 303)
            self.assertRegex(self.client.get("/account").text, r'name="outfit" value="chef" checked')
            for path in ("/dashboard", "/talk", "/install"):
                self.assertRegex(self.client.get(path).text, r'src="/static/giant/chef/\w+\.webp"', path)
            self.assertNotIn("data-wish", self.client.get("/dashboard").text)
        with mock.patch.object(clothes, "today_for", lambda user: date(2026, 12, 31)):
            self.assertIn("/static/giant/new-year/", self.client.get("/dashboard").text)

    def test_every_festival_is_worn_with_its_own_greeting(self):
        self.create()
        page = self.client.get("/account").text
        for f in clothes.FESTIVALS:
            on = "checked" in page.split(f'name="festival_{f}"')[1].split(">")[0]
            self.assertEqual(on, f == "new-year", f)   # nothing else is on until the person says so
        self.assertEqual(self.post("/account/clothes", {f"festival_{f}": "on" for f in clothes.FESTIVALS}).status_code, 303)
        for f in clothes.FESTIVALS:
            with mock.patch.object(clothes, "today_for", lambda user, f=f: clothes.days(f, 2027)[0][0]):
                page = self.client.get("/dashboard").text
                self.assertIn(f"/static/giant/{f}/", page, f)
                self.assertIn(f'data-wish="{clothes.WISHES[f]}"', page, f)


if __name__ == "__main__":
    unittest.main()

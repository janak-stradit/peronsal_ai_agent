"""The soft giant is on every page, and every picture it needs exists. Run: python -m unittest tests.test_giant -v"""
from __future__ import annotations

import re
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personal_ai.web import clothes
from tests.test_talk import TalkBase

STATIC = Path(__file__).parents[1] / "personal_ai/web/static"


class Pictures(unittest.TestCase):
    def test_everything_kept_for_offline_exists(self):
        sw = (STATIC / "sw.js").read_text()
        files = re.findall(r"'/static/([^'$]+)'", sw)
        poses = re.search(r"\[([^\]]+)\]\.map\(\(m\) => `/static/giant/", sw).group(1)
        files += [f"giant/{p}.webp" for p in re.findall(r"'(\w+)'", poses)]
        self.assertGreater(len(files), 10)
        for f in files:                                  # one missing file stops the whole offline copy
            self.assertTrue((STATIC / f).is_file(), f)

    def test_the_offline_page_has_the_same_face(self):
        face = (STATIC.parent / "templates/_giant_face.svg").read_text().strip()
        self.assertIn(face, (STATIC / "offline.html").read_text())

    def test_the_bird_is_gone(self):
        for f in [*STATIC.glob("*.*"), *(STATIC.parent / "templates").glob("*")]:
            if f.is_file():
                self.assertNotIn("static/bird", f.read_text(errors="ignore"), f.name)


class Pages(TalkBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(clothes, "today_for", lambda user: date(2027, 2, 1))   # not a festival, whatever today is
        p.start()
        self.addCleanup(p.stop)

    def test_on_today_talk_and_sign_in(self):
        today = self.client.get("/dashboard").text
        self.assertIn('class="face giant"', today)
        self.assertIn('data-helper="Golu"', today)
        talk = self.client.get("/talk").text
        for mood, pose in (("happy", "rest"), ("work", "work"), ("sorry", "shy")):
            self.assertRegex(talk, rf'data-mood="{mood}"[^>]*><img src="/static/giant/{pose}\.webp"')
        self.client.cookies.clear()
        self.assertIn('class="face giant"', self.client.get("/login").text)

    def test_a_name_cannot_break_the_page(self):
        self.post("/account/helper", {"helper_name": "D'Arcy"})
        self.assertRegex(self.client.get("/dashboard").text, r'data-helper="D(&#39;|\')Arcy"')

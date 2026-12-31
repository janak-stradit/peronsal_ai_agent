"""Only my voice: the decision, the pages, the storage. Run: python -m unittest tests.test_ears -v"""
from __future__ import annotations

import io
import unittest
import wave
from unittest import mock

import numpy as np

from personal_ai.db import execute, query, query_one
from personal_ai.web import ears
from personal_ai.web.services import ServiceError
from tests.test_web_auth import WebTestBase


def wav(seconds=2.0, rate=16000, tone=200, channels=1):
    t = np.arange(int(seconds * rate)) / rate
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((np.sin(t * tone * 6.283) * 9000).astype("<i2").tobytes() * channels)
    return out.getvalue()


class Decision(unittest.TestCase):
    def test_short_medium_long(self):
        always = lambda score: lambda a, b: score
        for seconds, score, expected in ((.2, .9, "unsure"), (.5, .4, "me"), (.5, .1, "unsure"), (1, .4, "me"), (1, .3, "unsure"), (1, .2, "other"),
                                         (2, .4, "unsure"), (2, .1, "other"), (2, .5, "me"), (6, .6, "me"), (6, .2, "other"), (6, .35, "unsure")):
            self.assertEqual(ears.verdict(seconds, always(score)), expected, (seconds, score))

    def test_somebody_else_talked_as_well(self):
        self.assertEqual(ears.verdict(6, lambda a, b: .7 if b <= 3 else .55 if b - a > 2 else .1), "both")
        self.assertEqual(ears.verdict(6, lambda a, b: .1 if a == 3 else .6), "me")       # one odd moment

    def test_reading_and_pauses(self):
        sound, rate = ears.read_wav(wav(1, 48000))
        self.assertEqual((len(sound), rate), (48000, 48000))
        self.assertAlmostEqual(len(ears.speech(np.concatenate([sound, np.zeros(96000, "float32")]), rate)) / rate, 1, delta=.05)
        for bad in (b"", b"RIFF", wav(1, channels=2)):
            with self.assertRaises(ServiceError):
                ears.read_wav(bad)

    def test_learning_needs_enough_of_one_voice(self):
        e = ears.Ears()
        a, b = np.eye(4, dtype="float32")[:2]
        with mock.patch.object(e, "numbers", side_effect=[a, a, a]):
            self.assertTrue(np.allclose(np.frombuffer(e.learn([wav()] * 3), "<f4"), a))
        with mock.patch.object(e, "numbers", side_effect=[a, a, b]), self.assertRaisesRegex(ServiceError, "one person"):
            e.learn([wav()] * 3)
        with self.assertRaisesRegex(ServiceError, "enough"):
            e.learn([wav(.5)] * 3)


class Pages(WebTestBase):
    def sounds(self, n, client=None, data=None, token=True):
        client = client or self.client
        return {"files": {f"sound{i + 1}": ("s.wav", data or wav(), "audio/wav") for i in range(n)},
                "data": {"csrf": self.csrf(client)} if token else {}, "follow_redirects": False}

    def test_learn_use_forget(self):
        fake = self.app.state.ears = mock.Mock(ready=True)
        fake.learn.return_value, fake.who_said.return_value = b"\0" * 16, "other"
        self.assertEqual(self.client.post("/api/talk/who", **self.sounds(1)).status_code, 303)
        user = self.make_user()
        self.login_html(user["email"])
        self.assertNotIn("data-only-me", self.client.get("/talk").text)
        self.assertEqual(self.client.post("/api/talk/who", **self.sounds(1)).status_code, 404)      # not taught yet
        self.assertEqual(self.client.post("/my-voice/learn", **self.sounds(3, token=False)).status_code, 400)
        self.assertEqual(self.client.post("/my-voice/learn", **self.sounds(2)).status_code, 400)
        self.assertEqual(self.client.post("/my-voice/learn", **self.sounds(3)).json(), {"known": True})
        self.assertIn("data-only-me", self.client.get("/talk").text)
        self.assertEqual(self.client.post("/api/talk/who", **self.sounds(1)).json(), {"who": "other"})
        self.assertEqual(self.client.post("/api/talk/who", **self.sounds(1, data=b"x" * (ears.MAX_BYTES + 1))).status_code, 400)
        self.assertIn("Forget my voice", self.client.get("/my-voice").text)
        fake.ready = False
        self.assertNotIn("data-only-me", self.client.get("/talk").text)                              # falls back to plain listening
        self.assertEqual(self.client.get("/my-voice").status_code, 404)
        self.assertEqual(self.post("/my-voice/forget").status_code, 303)
        self.assertIsNone(query_one(self.conn, "SELECT 1 AS x FROM core.voice_prints WHERE user_id = %s", (user["id"],)))

    def test_each_person_has_their_own(self):
        fake = self.app.state.ears = mock.Mock(ready=True)
        fake.learn.return_value = b"\1" * 16
        self.login_html(self.make_user()["email"])
        self.client.post("/my-voice/learn", **self.sounds(3))
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.assertNotIn("data-only-me", other.get("/talk").text)
        self.assertEqual(other.post("/api/talk/who", **self.sounds(1, other)).status_code, 404)


@unittest.skipUnless(ears.Ears().ready, "the voice check isn't set up here")
def like(near: float):
    """Numbers of a voice that is this much like the one that was taught."""
    v = np.zeros(512, "float32")
    v[0], v[1] = near, (1 - near ** 2) ** .5
    return v


class Learning(WebTestBase):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.login_html(self.user["email"])
        self.fake = self.app.state.ears = ears.Ears()
        self.enterContext(mock.patch.object(ears.Ears, "ready", True))
        execute(self.conn, "INSERT INTO core.voice_prints (user_id, model, numbers) VALUES (%s, %s, %s)", (self.user["id"], ears.MODEL, like(1).tobytes()))

    def who(self, near, seconds=3, lang="hi"):
        with mock.patch.object(ears.Ears, "numbers", return_value=like(near)):
            return self.client.post("/api/talk/who", files={"sound1": ("s.wav", wav(seconds), "audio/wav")}, data={"csrf": self.csrf(), "lang": lang}).json()["who"]

    def times(self):
        return {r["lang"]: r["times"] for r in query(self.conn, "SELECT lang, times FROM core.voice_learned WHERE user_id = %s", (self.user["id"],))}

    def mine(self):
        return self.post("/api/talk/mine", {}).json()["learned"]

    def test_that_was_me_makes_it_know_the_voice(self):
        self.assertEqual(self.who(.3), "unsure")                          # another language or microphone
        self.assertTrue(self.mine())
        self.assertFalse(self.mine())                                     # once for each time
        self.assertEqual(self.who(.3), "me")
        self.assertEqual(self.who(.3, lang="gu"), "unsure")               # each language is learned apart
        self.assertEqual(self.times(), {"hi": 1})                         # .3 is not enough to learn from by itself

    def test_a_stranger_is_not_learned(self):
        self.assertEqual(self.who(.1), "other")
        self.assertFalse(self.mine())
        self.assertEqual(self.who(.3, seconds=1), "unsure")               # too short
        self.assertFalse(self.mine())
        self.assertEqual(self.times(), {})

    def test_learns_by_itself_and_forgets(self):
        self.assertEqual([self.who(.6), self.who(.5)], ["me", "me"])
        self.assertEqual(self.times(), {"hi": 2})
        self.assertIn("Hindi, 2 times", self.client.get("/my-voice").text)
        self.post("/my-voice/forget-learned", {})
        self.assertEqual(self.times(), {})
        self.who(.6)
        self.post("/my-voice/forget", {})
        self.assertEqual(self.times(), {})


class Real(unittest.TestCase):
    def test_the_model_answers(self):
        e = ears.Ears()
        numbers = e.learn([wav(3)] * 3)
        self.assertEqual(len(numbers), 512 * 4)
        self.assertEqual(e.who_said([numbers], *ears.read_wav(wav(3))), "me")

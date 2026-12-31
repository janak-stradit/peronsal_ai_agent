"""Live listening: when a turn ends, who may connect, and answers that come sentence by sentence. Run: python -m unittest tests.test_listen -v"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import numpy as np
from starlette.websockets import WebSocketDisconnect

from personal_ai.web import listen, talk
from personal_ai.zerouter import RouterClient, ZerouterError, _joined
from tests.test_talk import Script, TalkBase, use

STEP = 512


def run(turns, talking: bool, seconds: float) -> list[str]:
    out = []
    for _ in range(round(seconds * listen.RATE / STEP)):
        out += turns.feed(np.full(STEP, 1.0 if talking else 0.0, "float32"))
    return out


class WhenATurnEnds(unittest.TestCase):
    def setUp(self):
        self.turns = listen.Turns(lambda sound: bool(sound[0]))

    def test_a_finished_sentence(self):
        run(self.turns, False, 2)
        self.assertEqual(run(self.turns, True, 1), ["start", "sure"])
        self.assertEqual(run(self.turns, False, 1), ["pause"])            # never over before the words are known
        self.assertEqual(run(self.turns, False, .5), ["quiet"])           # but they are told that it takes a moment
        self.assertTrue(self.turns.decided(self.turns.number, listen.TURN))
        self.assertEqual(run(self.turns, False, .04), ["end"])
        self.assertLess(len(self.turns.sound()) / listen.RATE, 3.2)       # the silence before it isn't kept

    def test_going_on_after_a_pause_is_one_turn(self):
        run(self.turns, True, 1)
        self.assertEqual(run(self.turns, False, .4), ["pause"])
        old = self.turns.number
        self.assertEqual(run(self.turns, True, 1), [])
        self.assertFalse(self.turns.decided(old, listen.TURN))            # those words were only the first half
        self.assertEqual(run(self.turns, False, 1), ["pause"])
        self.assertGreater(len(self.turns.sound()) / listen.RATE, 2.9)

    def test_a_cough_is_not_an_interruption(self):
        self.assertEqual(run(self.turns, True, .2), ["start"])

    def test_nobody_can_talk_for_ever(self):
        with mock.patch.object(listen, "MOST", 40):
            self.assertEqual(run(self.turns, True, 45), ["start", "sure", "cut", "pause"])
        self.assertLess(len(self.turns.sound()) / listen.RATE, listen.LONGEST + 1)
        self.turns.decided(self.turns.number, listen.TURN)
        self.assertIn("end", run(self.turns, True, .04))

    def test_a_long_talk_is_written_down_in_parts(self):
        run(self.turns, True, listen.PART + 1)
        self.assertEqual(run(self.turns, False, .5), ["pause"])
        self.turns.decided(self.turns.number, listen.THINK)
        self.assertEqual(run(self.turns, False, .5), [])                  # still thinking
        self.assertEqual(run(self.turns, True, 1), ["keep"])              # and going on: nothing was sent
        self.assertLess(len(self.turns.sound()) / listen.RATE, 1.5)
        self.assertEqual(run(self.turns, False, 1), ["pause"])
        self.turns.decided(self.turns.number, listen.TURN)
        self.assertEqual(run(self.turns, False, .04), ["end"])
        self.assertEqual([listen.whose(x) for x in (["me", "unsure"], ["me", "other"], ["other", "unsure"], ["unsure"], [])],
                         ["me", "both", "other", "unsure", "me"])

    def test_a_sentence_that_breaks_off_gets_more_time(self):
        for words in ("Remind me to", "I want the news and", "Tell me about the.", "Well,"):
            self.assertEqual(listen.patience(words), listen.LONGER, words)
        for words in ("Yes.", "What is the weather in Pune?", "Stop"):
            self.assertEqual(listen.patience(words), listen.TURN, words)
        self.assertEqual(listen.patience("I was talking to my brother about the shop yesterday."), listen.THINK)


class Fake:
    ready = True

    def languages(self):
        return ["en", "hi"]

    def talking(self):
        return lambda sound: bool(abs(sound[0]) > .1)

    def words(self, sound, lang="en"):
        if lang == "hi":
            return "मौसम कैसा है" if len(sound) > 8000 else ""
        return "What is the weather?" if len(sound) > 8000 else ""


class Connection(TalkBase):
    HOST = {"origin": "http://testserver", "host": "testserver"}

    def setUp(self):
        super().setUp()
        self.app.state.listener = Fake()
        self.deps.llm_factory = None                                      # connecting wakes the AI, which has no place here

    def refused(self, headers, client=None):
        with self.assertRaises(WebSocketDisconnect) as e, (client or self.client).websocket_connect("/api/talk/listen", headers=headers) as ws:
            ws.receive_json()
        return e.exception.code

    def test_only_a_signed_in_person_on_our_own_page(self):
        self.create()
        self.assertEqual(self.refused({"origin": "https://evil.test", "host": "testserver"}), 4401)
        self.assertEqual(self.refused({"host": "testserver"}), 4401)
        self.client.cookies.clear()
        self.assertEqual(self.refused(self.HOST), 4401)

    def test_talk_then_words_then_noise(self):
        self.create()
        loud = np.full(STEP, 9000, "<i2").tobytes()
        with self.client.websocket_connect("/api/talk/listen", headers=self.HOST) as ws:
            self.assertEqual(ws.receive_json(), {"t": "ready"})
            for _ in range(32):
                ws.send_bytes(loud)
            self.assertEqual([ws.receive_json()["t"] for _ in range(2)], ["start", "sure"])
            ws.send_text('{"done": true}')
            self.assertEqual(ws.receive_json(), {"t": "heard", "text": "What is the weather?", "who": "me"})
            for _ in range(round((listen.LONGEST + 2) * listen.RATE / STEP)):   # longer than one part: both come back as one
                ws.send_bytes(loud)
            self.assertEqual([ws.receive_json()["t"] for _ in range(2)], ["start", "sure"])
            ws.send_text('{"done": true}')
            self.assertEqual(ws.receive_json()["text"], "What is the weather? What is the weather?")
            ws.send_text("not json"), ws.send_text("[]"), ws.send_text('{"on": false}')
            ws.send_bytes(loud)                                           # muted: nothing is listened to
            ws.send_text('{"on": true}')
            for _ in range(4):
                ws.send_bytes(loud)
            self.assertEqual(ws.receive_json()["t"], "start")
            ws.send_text('{"done": true}')
            self.assertEqual(ws.receive_json(), {"t": "nothing"})
            ws.send_bytes(bytes(listen.MAX_FRAME + 2))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()


    def test_hindi_is_listened_to_here_and_others_are_not(self):
        self.create()
        with self.client.websocket_connect("/api/talk/listen?lang=hi", headers=self.HOST) as ws:
            ws.receive_json()
            for _ in range(32):
                ws.send_bytes(np.full(STEP, 9000, "<i2").tobytes())
            ws.send_text('{"done": true}')
            self.assertEqual([ws.receive_json() for _ in range(3)][-1]["text"], "मौसम कैसा है")
        with self.assertRaises(WebSocketDisconnect) as e, self.client.websocket_connect("/api/talk/listen?lang=fr", headers=self.HOST) as ws:
            ws.receive_json()
        self.assertEqual(e.exception.code, 4404)
        self.assertEqual([listen.patience(w, "hi") for w in ("हाँ", "मुझे अपनी दुकान के बारे में", "मौसम कैसा है आज पुणे शहर")], [listen.TURN, listen.LONGER, listen.THINK])


    def test_a_busy_computer_hands_over_to_the_browser(self):
        self.create()
        loud = np.full(STEP, 9000, "<i2").tobytes()
        with mock.patch.object(listen, "SLOW", -9), self.client.websocket_connect("/api/talk/listen", headers=self.HOST) as ws:
            ws.receive_json()
            for slow in (None, True):
                for _ in range(32):
                    ws.send_bytes(loud)
                ws.send_text('{"done": true}')
                self.assertEqual([ws.receive_json() for _ in range(3)][-1].get("slow"), slow)


class Streaming(Script):
    """Writes its answers a few letters at a time, as the real ones do."""
    def create(self, *, on_text=None, **kw):
        out = super().create(**kw)
        for b in out.response.content if on_text else []:
            if b.type == "text":
                for i in range(0, len(b.text), 7):
                    on_text(b.text[i:i + 7])
        return out


class SentenceBySentence(TalkBase):
    def ask(self, *replies, text="hello", **extra):
        self.create()
        self.model = Streaming(*replies)
        self.deps.llm_factory = lambda: self.model
        r = self.post("/api/talk", {"text": text, "history": "[]", "pending": "null", "undo": "null", "stream": "1", **extra})
        self.assertEqual(r.status_code, 200)
        return [json.loads(x) for x in r.text.splitlines()]

    def test_sentences_then_the_whole(self):
        *said, last = self.ask("It's 3.5 degrees. Dr. Rao says wrap up! **Really.**")
        self.assertEqual([s["say"] for s in said], ["It's 3.5 degrees.", "Dr. Rao says wrap up!", "Really."])
        self.assertEqual((last["end"]["say"], last["end"]["rest"]), ("It's 3.5 degrees. Dr. Rao says wrap up! Really.", ""))

    def test_a_long_first_sentence_begins_at_its_comma(self):
        whole = "Basil really hates the cold in winter, so bring it inside to a sunny windowsill, please. Then wait, and see how it does."
        *said, last = self.ask(whole)
        self.assertEqual([s["say"] for s in said], ["Basil really hates the cold in winter,", "so bring it inside to a sunny windowsill, please.",
                                                    "Then wait, and see how it does."])
        self.assertEqual((last["end"]["say"], last["end"]["rest"]), (whole, ""))

    def test_a_proposal_after_a_few_words(self):
        from types import SimpleNamespace as NS
        *said, last = self.ask([NS(type="text", text="Nice idea."), use("propose_new", kind="news", about="cricket", time="20:00")], text="cricket at eight")
        self.assertEqual([s["say"] for s in said], ["Nice idea."])
        self.assertEqual(last["end"]["rest"], last["end"]["say"])         # the question itself has not been read out yet
        self.assertIn("card", last["end"])

    def test_no_model_is_said_plainly(self):
        out = self.ask(RuntimeError("down"), text="I'm getting bored")
        self.assertEqual(out[-1]["end"]["say"], talk.LOST)
        self.assertNotIn("You can say", out[-1]["end"]["say"])


class Models(unittest.TestCase):
    def router(self, answers):
        c = RouterClient(api_key="k", base_url="https://example.test/v1", backup="b,c")
        self.asked = []

        def send(params, on_text=None):
            self.asked.append(params["model"])
            a = answers[params["model"]]
            if callable(a):
                return a(on_text)
            if isinstance(a, Exception):
                raise a
            return a
        c._send = send
        return c

    def setUp(self):
        p = mock.patch.object(RouterClient, "_unavailable", {})
        p.start()
        self.addCleanup(p.stop)

    def test_the_first_that_can_be_had_and_the_others_are_left_alone_for_a_while(self):
        c = self.router({"a": ZerouterError(400, '{"code":"model_not_found"}'), "b": ZerouterError(503, '{"code":"new_api_error"}'), "c": "yes"})
        self.assertEqual(c.complete({"model": "a"}), "yes")
        self.assertEqual(c.complete({"model": "a"}), "yes")
        self.assertEqual(self.asked, ["a", "b", "c", "c"])

    def test_a_silent_model_is_passed_over_only_for_a_listener(self):
        with self.assertRaises(TimeoutError):
            self.router({"a": TimeoutError(), "b": "yes"}).complete({"model": "a"})
        RouterClient._unavailable.clear()
        self.assertEqual(self.router({"a": TimeoutError(), "b": "yes"}).complete({"model": "a"}, lambda w: None), "yes")

    def test_nothing_is_said_twice(self):
        def breaks(on_text):
            on_text("Well")
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            self.router({"a": breaks, "b": "yes"}).complete({"model": "a"}, lambda w: None)
        self.assertEqual(self.asked, ["a"])

    def test_a_key_problem_is_not_hidden(self):
        with self.assertRaises(ZerouterError):
            self.router({"a": ZerouterError(401, "bad key"), "b": "yes"}).complete({"model": "a"})

    def test_pieces_are_put_together(self):
        def line(**d):
            return b"data: " + json.dumps(d).encode() + b"\n"
        said = []
        out = _joined([line(model="m", choices=[{"delta": {"content": "Hel"}}]), b"\n", line(choices=[{"delta": {"content": "lo"}}]),
                       line(choices=[{"delta": {"tool_calls": [{"index": 0, "id": "t", "function": {"name": "look", "arguments": '{"a"'}}]}}]),
                       line(choices=[{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ":1}"}}]}, "finish_reason": "tool_calls"}]),
                       line(choices=[], usage={"prompt_tokens": 5}), b"data: [DONE]\n"], said.append)
        self.assertEqual((said, out["choices"][0]["message"]["content"]), (["Hel", "lo"], "Hello"))
        self.assertEqual(out["choices"][0]["message"]["tool_calls"][0]["function"], {"name": "look", "arguments": '{"a":1}'})
        self.assertEqual(out["usage"], {"prompt_tokens": 5})
        with self.assertRaises(ZerouterError):
            _joined([line(choices=[{"delta": {"content": "Hel"}}])], said.append)


if __name__ == "__main__":
    unittest.main()

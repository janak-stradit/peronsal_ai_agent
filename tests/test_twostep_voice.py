"""Two-step sign-in, the spoken voice, ZeRouter's client. Run: python -m unittest tests.test_twostep_voice -v"""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from personal_ai.config import load_settings
from personal_ai.db import query_one
from personal_ai.web import twostep, voice
from personal_ai.zerouter import RouterClient
from tests.test_web_auth import WebTestBase


class Codes(unittest.TestCase):
    def test_the_standards_own_examples(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238, appendix B (last 6 digits)
        for at, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
            self.assertEqual(twostep.code_at(secret, at // 30), code)


class SignIn(WebTestBase):
    PASSWORD = None

    def on(self):
        user = self.make_user()
        self.login_html(user["email"])
        self.assertIn("data:image/svg+xml", self.client.get("/account/two-step").text)
        secret = query_one(self.conn, "SELECT secret FROM core.two_step WHERE user_id = %s", (user["id"],))["secret"]
        self.assertEqual(self.post("/account/two-step/on", {"code": "000000"}).status_code, 400)
        step = int(time.time()) // 30
        page = self.post("/account/two-step/on", {"code": twostep.code_at(secret, step - 1)}).text
        import re
        return user, secret, step, re.findall(r"<li>([0-9a-f]{5}-[0-9a-f]{5})</li>", page)

    def start(self, user):
        import re
        c = self.new_client()
        r = self.login_html(user["email"], client=c)
        self.assertEqual(c.get("/dashboard", follow_redirects=False).status_code, 303)  # the password alone is not enough
        return c, re.search(r'name="ticket" value="([^"]+)"', r.text).group(1)

    def test_code_once_recovery_once_and_lock(self):
        user, secret, step, recovery = self.on()
        self.assertEqual(len(recovery), 8)
        c, ticket = self.start(user)
        good = twostep.code_at(secret, step)
        self.assertEqual(self.post("/login/code", {"ticket": "wrong", "code": good}, client=c).status_code, 410)
        self.assertEqual(self.post("/login/code", {"ticket": ticket, "code": good}, client=c).status_code, 303)
        self.assertEqual(c.get("/dashboard").status_code, 200)
        c, ticket = self.start(user)
        self.assertEqual(self.post("/login/code", {"ticket": ticket, "code": good}, client=c).status_code, 401)  # used already
        self.assertEqual(self.post("/login/code", {"ticket": ticket, "code": recovery[0]}, client=c).status_code, 303)
        c, ticket = self.start(user)
        for _ in range(8):
            last = self.post("/login/code", {"ticket": ticket, "code": recovery[0]}, client=c).status_code
        self.assertEqual(last, 429)

    def test_the_api_asks_for_the_code_too(self):
        user, secret, step, _ = self.on()
        from tests import test_web_auth as t
        body = {"email": user["email"], "password": getattr(t, "PASSWORD", None) or getattr(t, "PW", None)}
        c = self.new_client()
        self.assertEqual(c.post("/api/v1/auth/login", json=body).status_code, 401)
        self.assertEqual(c.post("/api/v1/auth/login", json={**body, "code": "123"}).status_code, 401)
        self.assertEqual(c.post("/api/v1/auth/login", json={**body, "code": twostep.code_at(secret, step)}).status_code, 200)


class Speaking(WebTestBase):
    def test_for_ears(self):
        self.assertEqual(voice.for_ears("It's 24°C — wind 9 km/h at 07:00"), "It's 24 degrees, wind 9 kilometres an hour at 7 o'clock")
        self.assertEqual(voice.for_ears("At 7:00 am"), "At 7 am")

    def test_only_signed_in_people_and_sensible_lengths(self):
        self.client.get("/login")
        self.assertEqual(self.post("/api/talk/voice", {"text": "hi"}).status_code, 303)
        self.login_html(self.make_user()["email"])
        self.app.state.speaker = mock.Mock(languages=lambda: [])
        self.assertEqual(self.post("/api/talk/voice", {"text": "hi"}).status_code, 404)
        self.app.state.speaker = mock.Mock(languages=lambda: ["en", "gu"], say=lambda t, lang: b"RIFF" + (lang * (lang != "en") + t).encode())
        self.assertEqual(self.post("/api/talk/voice", {"text": "hi"}).content, b"RIFFhi")
        self.assertEqual(self.post("/api/talk/voice", {"text": "કેમ છો", "lang": "gu"}).content, "RIFFguકેમ છો".encode())
        self.assertEqual(self.post("/api/talk/voice", {"text": "hi", "lang": "hi"}).status_code, 404)   # that voice isn't there
        self.assertEqual(self.post("/api/talk/voice", {"text": "x" * 601}).status_code, 400)
        self.assertEqual(self.client.post("/api/talk/voice", data={"text": "hi"}).status_code, 400)  # no CSRF token


class Router(unittest.TestCase):
    def test_claude_goes_to_the_anthropic_address_with_only_the_routers_key(self):
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body = {"id": "m", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "stop_reason": "tool_use", "stop_sequence": None,
                        "content": [{"type": "tool_use", "id": "t", "name": "x", "input": {"a": 1}}], "usage": {"input_tokens": 1, "output_tokens": 1}} \
                    if "messages" in self.path else {"choices": [{"message": {"content": "hey"}, "finish_reason": "stop"}]}
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-mine"}):
            c = RouterClient(api_key="zr-key", base_url=f"http://127.0.0.1:{server.server_port}/v1").with_options(timeout=5, max_retries=0)
            tool = {"name": "x", "description": "d", "input_schema": {"type": "object", "properties": {}}}
            r = c.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}], tools=[tool], output_config={"effort": "low"})
            self.assertEqual((r.stop_reason, r.content[0].input), ("tool_use", {"a": 1}))
            self.assertEqual(c.messages.create(model="gemini-4-neon", max_tokens=10, messages=[{"role": "user", "content": "hi"}]).content[0].text, "hey")
        self.assertEqual([s[0] for s in seen], ["/v1/messages", "/v1/chat/completions"])
        for _, headers, _ in seen:
            self.assertEqual(headers["authorization"], "Bearer zr-key")
            self.assertNotIn("sk-ant-mine", json.dumps(headers))

    def test_backup_only_when_the_model_cannot_be_had(self):
        from personal_ai.zerouter import ZerouterError
        c, sent = RouterClient(api_key="k", base_url="http://127.0.0.1:1/v1", backup="b"), []

        def send(params, error=None):
            sent.append(params["model"])
            if params["model"] != "b" and error:
                raise error
            return params["model"]
        with mock.patch.dict(RouterClient._unavailable, clear=True):
            for status, text, falls_back in ((429, "No hosted capacity is currently available", True), (403, "type: unsupported_client", True),
                                             (429, "too many requests", False), (401, "bad key", False), (402, "no credit", False)):
                RouterClient._unavailable.clear()
                with mock.patch.object(c, "_send", side_effect=lambda p, on_text=None: send(p, ZerouterError(status, text))):
                    if falls_back:
                        self.assertEqual(c.complete({"model": "a"}), "b")
                        sent.clear()
                        c.complete({"model": "a"})
                        self.assertEqual(sent, ["b"])  # doesn't ask the refused one again straight away
                    else:
                        with self.assertRaises(ZerouterError):
                            c.complete({"model": "a"})

    def test_settings_when_only_the_key_is_given(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "zerouter", "ZEROUTER_LLM_MODEL": "", "ZEROUTER_API_BASE": ""}):
            s = load_settings()
        self.assertEqual((s.model_filter, s.model_writer, s.zerouter_api_base), ("gpt-6.2-sol", "gpt-6.2-sol", "https://api.zerouter.ai/v1"))



class Voices(unittest.TestCase):
    def test_every_language_of_the_conversation_has_a_voice(self):
        from personal_ai.web import languages, voice
        self.assertEqual({"en", *voice.OTHERS}, set(languages.LANGUAGES))
        self.assertEqual({name for name, _ in voice.OTHERS.values()}, set(voice.FILES))
        self.assertEqual(set(voice.DEGREES), set(languages.LANGUAGES))
        self.assertEqual(voice.for_ears("આજે 30°C છે", "gu"), "આજે 30 ડિગ્રી છે")
        self.assertEqual(voice.for_ears("um 7:00", "de"), "um 7:00")          # the English way to say a time is only for English

    def test_they_speak(self):
        from personal_ai.web import voice
        s = voice.Speaker("en_US-kristin-medium")
        for c, words in (("gu", "કેમ છો?"), ("hi", "कैसे हो?"), ("ta", "வணக்கம்"), ("gu", "આવજો!")):
            if c in s.languages():
                self.assertGreater(len(s.say(words, c)), 10_000, c)
        self.assertLessEqual(len(s._others), voice.LOADED)


if __name__ == "__main__":
    unittest.main()

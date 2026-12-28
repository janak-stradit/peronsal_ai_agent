"""Notifications. Nothing is sent: a fake sender. Run: python -m unittest tests.test_push -v"""
from __future__ import annotations

import base64
import dataclasses
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch


from personal_ai.db import query
from personal_ai.sections import service as sec
from personal_ai.sections.scheduler import run_due
from personal_ai.web import push
from tests.test_sections import SectionsTestBase

KEY = push.new_private_key()


def b64(n):
    return base64.urlsafe_b64encode(b"\x04" + b"x" * (n - 1)).decode().rstrip("=")


def device(name="a", host="fcm.googleapis.com", **kw):
    return json.dumps({"endpoint": f"https://{host}/send/{name}", "keys": {"p256dh": b64(65), "auth": b64(16)}, **kw})


class Messages(unittest.TestCase):
    def test_wording(self):
        def r(title, status="succeeded", uc="news", data=None):
            return {"id": title, "use_case": uc, "title": title, "status": status, "data": data}
        rain = {"cities": [{"short": "Pune", "daily": [{"condition": "Rain", "precip_chance": 80}]}]}
        self.assertEqual(push.message([r("cricket")]), {"title": "Cricket news is ready", "body": "Tap to see it.", "url": "/sections/cricket"})
        self.assertEqual(push.message([r("W", uc="weather", data=rain), r("cricket")])["title"], "Take an umbrella today")
        self.assertIn("Cricket news is ready too.", push.message([r("W", uc="weather", data=rain), r("cricket")])["body"])
        self.assertEqual(push.message([r("a"), r("b")]), {"title": "2 things are ready", "body": "A news and B news.", "url": "/dashboard"})
        self.assertEqual(push.message([r("a", "failed")])["body"], "I couldn't get A news. Open me to try again.")

    def test_only_real_push_services(self):
        push.clean(device()), push.clean(device(host="web.push.apple.com"))
        for bad in (device(host="127.0.0.1"), device(host="fcm.googleapis.com.evil.test"), device(host="evilpush.apple.com.x"),
                    device(host="fcm.googleapis.com:22"), device(host="u@fcm.googleapis.com"), "", "[]", "{}", '{"endpoint": 1, "keys": {}}',
                    device(keys={"p256dh": "x", "auth": "y"})):
            with self.assertRaises(push.ServiceError, msg=bad):
                push.clean(bad)

    def test_keys(self):
        self.assertEqual(len(base64.urlsafe_b64decode(push.public_key(KEY) + "=")), 65)
        self.assertEqual((push.public_key(""), push.public_key("nonsense!")), ("", ""))


class Push(SectionsTestBase):
    def setUp(self):
        super().setUp()
        self.sent, self.fail = [], None
        self.deps.settings = dataclasses.replace(self.deps.settings, vapid_private_key=KEY)

        def fake(settings, d, payload):
            if self.fail:
                raise self.fail
            self.sent.append((d["endpoint"].rsplit("/", 1)[1], payload["title"]))
        self.deps.extra["push"] = fake

    def due(self):
        """A scheduler pass for this person only: other rows in the shared database are not locked."""
        mine = query(self.conn, "SELECT id FROM core.sections WHERE user_id = %s ORDER BY created_at", (self.user["id"],))
        runs = [{"section_id": s["id"], "run_id": sec.start_run(self.conn, self.user, s["id"], "schedule")["run_id"]} for s in mine]
        with patch("personal_ai.sections.scheduler.claim_due", return_value=runs):
            return run_due(lambda: self.conn, self.deps)

    def on(self, name="a", client=None):
        r = self.post("/api/push/on", {"device": device(name)}, client=client)
        self.assertEqual(r.status_code, 200, r.text[:300])

    def test_one_message_for_things_due_together(self):
        self.create(), self.create("weather")
        self.on()
        self.assertEqual(self.due(), 2)
        self.assertEqual(self.sent, [("a", "2 things are ready")])

    def test_a_failure_is_told_once_the_retries_are_used_up(self):
        self.create(topics=f"topic {self.user['id']}")   # not in the cache
        self.on()
        self.news.error = "HTTP 500"
        for _ in range(3):  # it tries again by itself first, without bothering anyone
            self.due()
            self.assertEqual(self.sent, [])
        self.due()
        self.assertEqual(self.sent, [("a", "Something didn't work")])

    def test_the_message_is_encrypted_for_the_device(self):
        import http_ece
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        key, auth, seen = ec.generate_private_key(ec.SECP256R1()), b"a" * 16, {}
        point = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        text = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")  # noqa: E731

        def fake_post(url, data=None, headers=None, **kw):
            seen.update(url=url, data=data, headers={k.lower(): v for k, v in headers.items()})
            return NS(status_code=self.status, text="", reason="", headers={})
        d = {"endpoint": "https://fcm.googleapis.com/send/x", "p256dh": text(point), "auth": text(auth)}
        with patch("pywebpush.requests.post", fake_post):
            self.status = 201
            push.post(self.deps.settings, d, {"title": "Hello"})
            self.assertNotIn(b"Hello", seen["data"])
            self.assertEqual(json.loads(http_ece.decrypt(seen["data"], private_key=key, auth_secret=auth, version="aes128gcm")), {"title": "Hello"})
            self.assertIn("vapid", seen["headers"]["authorization"])
            self.status = 410
            with self.assertRaises(push.Gone):
                push.post(self.deps.settings, d, {"title": "Hello"})

    def test_signing_out_and_turning_off_stop_it(self):
        self.create()
        self.on()
        self.post("/logout")
        self.due()
        self.assertEqual(self.sent, [])
        self.login_html(self.user["email"])
        self.on()
        self.due()
        self.assertEqual(len(self.sent), 1)
        self.post("/api/push/off", {"endpoint": json.loads(device())["endpoint"]})
        self.due()
        self.assertEqual(len(self.sent), 1)

    def test_gone_devices_are_forgotten_and_errors_do_not_stop_the_schedule(self):
        self.create()
        self.on()
        self.fail = RuntimeError("500")
        self.assertEqual(self.due(), 1)
        self.fail = push.Gone()
        self.assertEqual(self.due(), 1)
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.push_devices WHERE user_id = %s", (self.user["id"],)), [])

    def test_a_shared_device_has_one_owner(self):
        self.create()
        self.on()
        other, c = self.make_user(email=self.email("other")), self.new_client()
        self.login_html(other["email"], client=c)
        self.assertEqual(self.post("/api/push/try", {"endpoint": json.loads(device())["endpoint"]}, client=c).status_code, 404)
        self.post("/api/push/off", {"endpoint": json.loads(device())["endpoint"]}, client=c)   # not theirs: nothing happens
        self.due()
        self.assertEqual(len(self.sent), 1)
        self.on(client=c)
        self.due()
        self.assertEqual(len(self.sent), 1)

    def test_pages_and_limits(self):
        self.create()
        self.assertIn("data-push-key", self.client.get("/dashboard").text)
        self.assertIn("Turn on notifications", self.client.get("/notifications").text)
        self.assertEqual(self.post("/api/push/on", {"device": device(host="localhost")}).status_code, 400)
        for i in range(push.MAX_DEVICES + 2):
            self.on(str(i))
        self.assertEqual(len(push.devices(self.conn, self.user["id"])), push.MAX_DEVICES)
        self.assertEqual(self.client.post("/api/push/on", data={"device": device()}).status_code, 400)       # no form token
        self.assertEqual(self.new_client().get("/notifications", follow_redirects=False).status_code, 303)

    def test_hidden_without_a_key(self):
        self.deps.settings = dataclasses.replace(self.deps.settings, vapid_private_key="")
        self.create()
        self.assertNotIn("push.js", self.client.get("/dashboard").text)
        self.assertEqual(self.client.get("/notifications").status_code, 404)


if __name__ == "__main__":
    unittest.main()

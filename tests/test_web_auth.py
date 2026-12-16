"""Login, account and admin tests (HTML pages + JSON API). Run:  .venv\\Scripts\\python.exe -m unittest -v

Uses the local personal_ai database inside one transaction per test that is rolled back, so nothing
is left behind (skipped if the database is unreachable). Emails are captured, not sent.
"""
from __future__ import annotations

import re
import unittest
import uuid

from personal_ai.config import load_settings
from personal_ai.web import accounts as acc
from personal_ai.web.app import _csv_safe, create_app
from personal_ai.web.security import hash_password, new_token, token_hash, verify_password

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

PASSWORD = "correct horse battery"


class SecurityTests(unittest.TestCase):
    def test_hash_and_verify(self):
        h = hash_password(PASSWORD)
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(verify_password(PASSWORD, h))
        self.assertFalse(verify_password("wrong password!", h))
        self.assertNotEqual(h, hash_password(PASSWORD))  # salted

    def test_bad_stored_values(self):
        for stored in (None, "", "plain", "bcrypt$1$2$3$4$5", "scrypt$x$y$z$!!$!!"):
            self.assertFalse(verify_password(PASSWORD, stored))

    def test_tokens(self):
        raw, digest = new_token()
        self.assertEqual(digest, token_hash(raw))
        self.assertNotIn(raw, digest)

    def test_csv_safe(self):
        self.assertEqual(_csv_safe("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(_csv_safe("Mozilla/5.0"), "Mozilla/5.0")
        self.assertEqual(_csv_safe(None), "")


class SharedConn:
    """One real connection for the whole test; commit/close do nothing so the test can roll back."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return self._conn.cursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@unittest.skipIf(TestClient is None, "fastapi not installed")
class WebTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from personal_ai.db import connect
        cls.settings = load_settings()
        try:
            cls.raw_conn = connect(cls.settings)
        except Exception as e:  # pragma: no cover
            raise unittest.SkipTest(f"database unreachable: {e}")

    @classmethod
    def tearDownClass(cls):
        cls.raw_conn.close()

    def setUp(self):
        self.raw_conn.rollback()
        self.conn = SharedConn(self.raw_conn)
        self.mail: list[dict] = []

        def capture(**m):
            self.mail.append(m)
            return "test"

        self.app = create_app(self.settings, connect_fn=lambda: self.conn, send_mail_fn=capture)
        self.client = TestClient(self.app)
        self.client.get("/login")  # sets the CSRF cookie

    def tearDown(self):
        self.raw_conn.rollback()

    # helpers
    @staticmethod
    def email(tag="u"):
        return f"{tag}-{uuid.uuid4().hex[:10]}@example.test"

    def csrf(self, client=None):
        return (client or self.client).cookies.get("pa_csrf")

    def post(self, path, data=None, client=None, **kw):
        client = client or self.client
        return client.post(path, data={"csrf": self.csrf(client), **(data or {})}, follow_redirects=False, **kw)

    def make_user(self, role="user", password=PASSWORD, email=None):
        return acc.create_user(self.conn, full_name=f"Test {role}", email=email or self.email(role),
                               password=password, role=role, verified=True)

    def login_html(self, email, password=PASSWORD, client=None):
        return self.post("/login", {"email": email, "password": password}, client=client)

    def last_token(self, path):
        m = re.search(re.escape(path) + r"\?token=([A-Za-z0-9_-]+)", self.mail[-1]["body"])
        self.assertIsNotNone(m, self.mail[-1]["body"])
        return m.group(1)

    def actions(self, user_id):
        return [a["action"] for a in acc.list_activity(self.conn, user_id=str(user_id), limit=200)]

    def new_client(self):
        c = TestClient(self.app)
        c.get("/login")
        return c


class HtmlFlowTests(WebTestBase):
    def test_signup_verify_logout_login(self):
        email = self.email("signup")
        r = self.post("/signup", {"full_name": "New Person", "email": email.upper(), "password": PASSWORD,
                                  "password2": PASSWORD, "timezone": "Asia/Kolkata"})
        self.assertEqual(r.status_code, 303, r.text)
        self.assertEqual(r.headers["location"], "/dashboard?msg=welcome")
        page = self.client.get("/dashboard")
        self.assertIn("Please confirm your email", page.text)

        user = acc.get_user_by_email(self.conn, email)
        self.assertEqual(user["email"], email)  # stored lower-case
        self.assertEqual(user["timezone"], "Asia/Kolkata")
        r = self.client.get(f"/verify-email?token={self.last_token('/verify-email')}")
        self.assertIn("Email confirmed", r.text)
        self.assertIsNotNone(acc.get_user(self.conn, user["id"])["email_verified_at"])

        self.assertEqual(self.post("/logout").headers["location"], "/login?msg=logged_out")
        self.assertEqual(self.client.get("/dashboard", follow_redirects=False).headers["location"], "/login")
        self.assertEqual(self.login_html(email, "wrong password!!").status_code, 401)
        self.assertEqual(self.login_html(email).status_code, 303)
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.actions(user["id"])[:4], ["login_succeeded", "login_failed", "logout", "email_verified"])

    def test_signup_validation(self):
        base = {"full_name": "X", "email": self.email(), "password": PASSWORD, "password2": PASSWORD, "timezone": "UTC"}
        for change, text in [({"password": "short", "password2": "short"}, "at least 10"),
                             ({"password2": "different password"}, "do not match"),
                             ({"email": "not-an-email"}, "valid email"),
                             ({"timezone": "Mars/Base"}, "time zone")]:
            r = self.post("/signup", {**base, **change})
            self.assertEqual(r.status_code, 400)
            self.assertIn(text, r.text)
        existing = self.make_user()
        r = self.post("/signup", {**base, "email": existing["email"]})
        self.assertEqual(r.status_code, 409)

    def test_csrf_required(self):
        r = self.client.post("/login", data={"email": "a@b.c", "password": "x"}, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Form expired", r.text)

    def test_lockout_after_failures(self):
        user = self.make_user()
        for _ in range(acc.MAX_FAILURES_PER_EMAIL):
            self.assertEqual(self.login_html(user["email"], "wrong password!!").status_code, 401)
        r = self.login_html(user["email"])  # right password, but locked
        self.assertEqual(r.status_code, 429)
        self.assertIn("login_blocked", [a["action"] for a in acc.list_activity(self.conn, q=user["email"], limit=20)])

    def test_unknown_email_is_logged(self):
        email = self.email("ghost")
        self.assertEqual(self.login_html(email).status_code, 401)
        row = acc.list_activity(self.conn, q=email, limit=1)[0]
        self.assertEqual((row["action"], row["result"], row["details"]["reason"]),
                         ("login_failed", "failure", "unknown_email"))

    def test_forgot_and_reset_password(self):
        user = self.make_user()
        other = self.new_client()
        self.login_html(user["email"], client=other)
        self.assertEqual(other.get("/dashboard").status_code, 200)

        r = self.post("/forgot-password", {"email": user["email"]})
        self.assertIn("If an account exists", r.text)
        token = self.last_token("/reset-password")
        self.assertIn(user["email"], self.client.get(f"/reset-password?token={token}").text)
        r = self.post("/reset-password", {"token": token, "password": "a brand new password", "password2": "a brand new password"})
        self.assertEqual(r.headers["location"], "/login?msg=password_set")

        self.assertEqual(other.get("/dashboard", follow_redirects=False).status_code, 303)  # signed out
        self.assertEqual(self.login_html(user["email"]).status_code, 401)  # old password gone
        self.assertEqual(self.login_html(user["email"], "a brand new password").status_code, 303)
        r = self.post("/reset-password", {"token": token, "password": "another password!", "password2": "another password!"})
        self.assertEqual(r.status_code, 400)  # one-time link

    def test_forgot_unknown_email_same_answer(self):
        r = self.post("/forgot-password", {"email": self.email("nobody")})
        self.assertIn("If an account exists", r.text)
        self.assertEqual(self.mail, [])

    def test_change_password_signs_out_other_sessions(self):
        user = self.make_user()
        other = self.new_client()
        self.login_html(user["email"], client=other)
        self.login_html(user["email"])
        r = self.post("/account/password", {"current_password": "wrong password!!", "password": "new password 123",
                                            "password2": "new password 123"})
        self.assertEqual(r.status_code, 400)
        r = self.post("/account/password", {"current_password": PASSWORD, "password": "new password 123",
                                            "password2": "new password 123"})
        self.assertEqual(r.headers["location"], "/account?msg=password_changed")
        self.assertEqual(self.client.get("/account").status_code, 200)
        self.assertEqual(other.get("/account", follow_redirects=False).status_code, 303)
        self.assertIn("password_change_failed", self.actions(user["id"]))


class AdminHtmlTests(WebTestBase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_user("admin")
        self.login_html(self.admin["email"])

    def test_regular_user_cannot_open_admin(self):
        user = self.make_user()
        c = self.new_client()
        self.login_html(user["email"], client=c)
        self.assertEqual(c.get("/admin/users").status_code, 403)
        self.assertEqual(c.get("/admin/activity").status_code, 403)
        r = self.post(f"/admin/users/{self.admin['id']}/status", {"status": "disabled"}, client=c)
        self.assertEqual(r.status_code, 403)

    def test_users_page_and_invite(self):
        email = self.email("invitee")
        r = self.post("/admin/users/new", {"full_name": "Invited Person", "email": email, "role": "user"})
        self.assertEqual(r.status_code, 303, r.text)
        new = acc.get_user_by_email(self.conn, email)
        self.assertIsNone(new["password_hash"])
        self.assertEqual(self.mail[-1]["subject"], "Your Personal AI account")
        page = self.client.get(f"/admin/users?q={email}")
        self.assertIn("Invited Person", page.text)
        self.assertIn("Invited", page.text)

        token = self.last_token("/reset-password")
        c = self.new_client()
        r = self.post("/reset-password", {"token": token, "password": "invitee password", "password2": "invitee password"}, client=c)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.login_html(email, "invitee password", client=c).status_code, 303)
        log = acc.list_activity(self.conn, user_id=str(new["id"]), limit=20)
        created = [a for a in log if a["action"] == "user_created"][0]
        self.assertEqual(created["actor_email"], self.admin["email"])

    def test_disable_enable_role_delete(self):
        user = self.make_user()
        c = self.new_client()
        self.login_html(user["email"], client=c)
        base = f"/admin/users/{user['id']}"

        self.post(f"{base}/status", {"status": "disabled"})
        self.assertEqual(c.get("/dashboard", follow_redirects=False).status_code, 303)  # session revoked
        self.assertEqual(self.login_html(user["email"], client=c).status_code, 403)
        self.post(f"{base}/status", {"status": "active"})
        self.assertEqual(self.login_html(user["email"], client=c).status_code, 303)

        self.post(f"{base}/role", {"role": "admin"})
        self.assertEqual(c.get("/admin/users").status_code, 200)

        self.assertEqual(self.post(f"{base}/delete", {"confirm_email": "wrong@example.test"}).status_code, 400)
        self.assertEqual(self.post(f"{base}/delete", {"confirm_email": user["email"]}).headers["location"],
                         "/admin/users?msg=deleted")
        self.assertIsNone(acc.get_user(self.conn, user["id"]))
        actions = [a["action"] for a in acc.list_activity(self.conn, q=user["email"], limit=50)]
        for expected in ("user_disabled", "user_enabled", "role_changed", "user_deleted"):
            self.assertIn(expected, actions)

    def test_admin_cannot_lock_self_out(self):
        base = f"/admin/users/{self.admin['id']}"
        self.assertEqual(self.post(f"{base}/status", {"status": "disabled"}).status_code, 400)
        self.assertEqual(self.post(f"{base}/role", {"role": "user"}).status_code, 400)
        self.assertEqual(self.post(f"{base}/delete", {"confirm_email": self.admin["email"]}).status_code, 400)
        self.assertEqual(self.client.get("/admin/users/not-a-uuid").status_code, 404)

    def test_activity_page_and_csv(self):
        user = self.make_user()
        self.login_html(user["email"], "wrong password!!", client=self.new_client())
        r = self.client.get(f"/admin/activity?user_id={user['id']}&action=login_failed")
        self.assertEqual(r.status_code, 200)
        self.assertIn(user["email"], r.text)
        csv_r = self.client.get(f"/admin/activity.csv?q={user['email']}")
        self.assertEqual(csv_r.headers["content-type"].split(";")[0], "text/csv")
        self.assertIn("login_failed", csv_r.text)
        self.assertIn("activity_exported", self.actions(self.admin["id"]))


class ApiTests(WebTestBase):
    def api_login(self, email, password=PASSWORD):
        r = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_login_me_logout(self):
        user = self.make_user()
        self.assertEqual(self.client.post("/api/v1/auth/login", json={"email": user["email"], "password": "nope nope nope"}).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)
        h = self.api_login(user["email"])
        me = self.client.get("/api/v1/me", headers=h).json()
        self.assertEqual((me["email"], me["role"], me["email_verified"]), (user["email"], "user", True))
        r = self.client.patch("/api/v1/me", headers=h, json={"timezone": "Europe/London"})
        self.assertEqual(r.json()["timezone"], "Europe/London")
        self.assertEqual(self.client.patch("/api/v1/me", headers=h, json={"timezone": "Nowhere"}).status_code, 400)
        self.assertEqual(len(self.client.get("/api/v1/me/sessions", headers=h).json()), 1)
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=h).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/me", headers=h).status_code, 401)

    def test_api_ignores_cookies(self):
        user = self.make_user()
        self.login_html(user["email"])  # cookie session only
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)

    def test_signup_and_reset(self):
        email = self.email("apisignup")
        r = self.client.post("/api/v1/auth/signup", json={"full_name": "Api Person", "email": email,
                                                         "password": PASSWORD, "timezone": "UTC"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertFalse(r.json()["user"]["email_verified"])
        r = self.client.post("/api/v1/auth/verify-email", json={"token": self.last_token("/verify-email")})
        self.assertEqual(r.status_code, 200)
        self.client.post("/api/v1/auth/forgot-password", json={"email": email})
        r = self.client.post("/api/v1/auth/reset-password", json={"token": self.last_token("/reset-password"),
                                                                 "password": "api new password"})
        self.assertEqual(r.status_code, 200)
        self.api_login(email, "api new password")

    def test_admin_endpoints(self):
        admin, user = self.make_user("admin"), self.make_user()
        ha, hu = self.api_login(admin["email"]), self.api_login(user["email"])
        self.assertEqual(self.client.get("/api/v1/admin/users", headers=hu).status_code, 403)

        users = self.client.get("/api/v1/admin/users", headers=ha, params={"q": user["email"]}).json()
        self.assertEqual([u["email"] for u in users], [user["email"]])
        self.assertEqual(users[0]["active_sessions"], 1)
        self.assertGreaterEqual(self.client.get("/api/v1/admin/stats", headers=ha).json()["total"], 2)

        r = self.client.patch(f"/api/v1/admin/users/{user['id']}", headers=ha, json={"status": "disabled"})
        self.assertEqual(r.json()["status"], "disabled")
        self.assertEqual(self.client.get("/api/v1/me", headers=hu).status_code, 401)  # token revoked
        self.assertEqual(self.client.patch(f"/api/v1/admin/users/{admin['id']}", headers=ha,
                                           json={"role": "user"}).status_code, 400)

        detail = self.client.get(f"/api/v1/admin/users/{user['id']}", headers=ha).json()
        self.assertIn("user_disabled", [a["action"] for a in detail["recent_activity"]])
        self.assertEqual(self.client.get(f"/api/v1/admin/users/{uuid.uuid4()}", headers=ha).status_code, 404)

        page = self.client.get("/api/v1/admin/activity", headers=ha,
                               params={"user_id": user["id"], "limit": 1}).json()
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["next_offset"], 1)

        email = self.email("apinew")
        r = self.client.post("/api/v1/admin/users", headers=ha, json={"full_name": "Api New", "email": email})
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.json()["has_password"])
        r = self.client.request("DELETE", f"/api/v1/admin/users/{r.json()['id']}", headers=ha,
                                json={"confirm_email": email})
        self.assertEqual(r.status_code, 200)

    def test_docs_available(self):
        self.assertEqual(self.client.get("/docs").status_code, 200)
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertIn("/api/v1/auth/login", paths)
        self.assertNotIn("/login", paths)  # HTML pages stay out of the API docs


if __name__ == "__main__":
    unittest.main()

"""Spaces, memory, promises, messages, attention, operations. Run: python -m unittest tests.test_desk -v"""
from __future__ import annotations

import json
import smtplib
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personal_ai.db import execute, query, query_one
from personal_ai.desk import attention, store
from personal_ai.sections import ops, scheduler
from personal_ai.sections import service as sec
from personal_ai.sections.runner import run_section
from personal_ai.web.services import ServiceError
from personal_ai.web.today import zone
from tests.test_sections import SectionsTestBase
from tests.test_talk import Script, TalkBase, use


class DeskBase(SectionsTestBase):
    def scope(self, user=None, space=None):
        return store.scope(self.conn, (user or self.user)["id"], space)

    def client_space(self, name="Acme"):
        with self.scope() as d:
            return store.add_space(d, "client", name)["id"]

    def today(self):
        return datetime.now(timezone.utc).astimezone(zone(self.user)).date()


class Separation(DeskBase):
    def test_the_database_refuses_other_spaces_and_people(self):
        acme, beta = self.client_space("Acme"), self.client_space("Beta")
        other = self.make_user()
        with self.scope() as d:
            for s in (acme, beta):
                store.remember(d, s, kind="fact", body=f"secret of {s}")
                store.promise(d, s, what=f"promise {s}")
                store.write_message(d, s, recipient="a@b.co", subject="s", body=f"body {s}")
        with self.scope(space=acme):
            for table in ("memories", "commitments", "messages"):  # no filter at all in these queries
                rows = query(self.conn, f"SELECT space_id FROM desk.{table}")
                self.assertEqual([str(r["space_id"]) for r in rows], [str(acme)], table)
            self.assertEqual(execute(self.conn, "DELETE FROM desk.memories WHERE space_id = %s", (beta,)), None)
        with self.scope(other):
            for table in ("memories", "commitments", "messages", "signal_state"):
                self.assertEqual(query(self.conn, f"SELECT * FROM desk.{table}"), [])
            self.assertFalse({str(acme), str(beta)} & {str(r["id"]) for r in query(self.conn, "SELECT id FROM desk.spaces")})
            # naming someone else's space doesn't open it
            query(self.conn, "SELECT set_config('app.spaces', %s, true)", (str(acme),))
            self.assertEqual(query(self.conn, "SELECT * FROM desk.memories"), [])
        with self.scope() as d:
            self.assertEqual(len(store.memories(d)), 2)  # the delete from inside Acme didn't reach Beta

    def test_writing_into_another_space_is_refused(self):
        acme, beta = self.client_space("Acme"), self.client_space("Beta")
        for who, space in ((self.user, beta), (self.make_user(), acme)):
            execute(self.conn, "SAVEPOINT a")
            with self.assertRaisesRegex(Exception, "row-level security"):
                with self.scope(who, acme if who is self.user else None):
                    execute(self.conn, "INSERT INTO desk.memories (space_id, kind, body, status, source) VALUES (%s,'fact','x','confirmed','x')", (space,))
            execute(self.conn, "ROLLBACK TO SAVEPOINT a")
        with self.assertRaises(ServiceError):
            with self.scope(self.make_user(), acme):
                pass

    def test_the_role_reaches_nothing_else_and_is_put_back(self):
        execute(self.conn, "SAVEPOINT a")
        with self.assertRaisesRegex(Exception, "permission denied"):
            with self.scope():
                query(self.conn, "SELECT * FROM core.users")
        execute(self.conn, "ROLLBACK TO SAVEPOINT a")
        with self.scope():
            pass
        self.assertNotEqual(query_one(self.conn, "SELECT current_user AS u")["u"], store.ROLE)

    def test_pages_of_another_person(self):
        with self.scope() as d:
            m = store.remember(d, d.personal()["id"], kind="fact", body="Only mine")["id"]
        other = self.make_user(role="admin")
        c = self.new_client()
        self.login_html(other["email"], client=c)
        self.assertNotIn("Only mine", c.get("/desk/memory").text)
        self.assertEqual(self.post(f"/desk/memory/{m}/forget", {}, client=c).status_code, 404)
        self.assertEqual(self.post("/desk/memory/not-an-id/forget", {}, client=c).status_code, 404)


class Memory(DeskBase):
    def test_correct_keeps_history_and_forget_removes_it(self):
        with self.scope() as d:
            p = d.personal()["id"]
            a = store.remember(d, p, kind="person", name="Dana", body="Works at Acme")["id"]
            b = store.correct(d, a, "Moved to Beta")["id"]
            self.assertEqual([m["body"] for m in store.memories(d)], ["Moved to Beta"])
            self.assertEqual(store.memories(d, status=("replaced",))[0]["body"], "Works at Acme")
            store.forget(d, b)
            self.assertEqual(store.memories(d, status=("confirmed", "replaced", "proposed")), [])

    def run_news(self, **fields):
        self.create(**fields)
        s = query_one(self.conn, "SELECT id FROM core.sections WHERE user_id = %s ORDER BY created_at DESC, id LIMIT 1", (self.user["id"],))
        execute(self.conn, "UPDATE core.sections SET created_at = created_at - interval '1 minute' WHERE user_id = %s", (self.user["id"],))
        run_section(self.conn, self.deps, sec.start_run(self.conn, self.user, s["id"], "manual")["run_id"])

    def test_search_takes_wildcards_literally(self):
        with self.scope() as d:
            store.remember(d, d.personal()["id"], kind="fact", body="100% sure")
            store.remember(d, d.personal()["id"], kind="fact", body="Something else")
            self.assertEqual(len(store.memories(d, q="%")), 1)

    def test_preferences_reach_briefings_only_when_allowed(self):
        with self.scope() as d:
            p = d.personal()["id"]
            store.remember(d, p, kind="preference", body="Numbers first")
            store.remember(d, p, kind="preference", body="Guessed one", proposed=True)
            store.remember(d, store.add_space(d, "client", "Acme")["id"], kind="preference", body="Client secret")
        self.run_news()
        sent = json.dumps(self.llm.calls[-1], default=str)
        self.assertIn("Numbers first", sent)
        self.assertNotIn("Guessed one", sent)
        self.assertNotIn("Client secret", sent)
        with self.scope() as d:
            store.allow_ai(d, p, False)
        n = len(self.llm.calls)
        self.run_news()
        self.assertEqual(len(self.llm.calls), n + 1)
        self.assertNotIn("Numbers first", json.dumps(self.llm.calls[-1], default=str))

    def test_router_needs_its_own_permission(self):
        import dataclasses
        z = dataclasses.replace(self.settings, llm_provider="zerouter")
        self.assertFalse(store.may_use_ai(z, {"ai_allowed": True}))
        self.assertTrue(store.may_use_ai(dataclasses.replace(z, zerouter_private=True), {"ai_allowed": True}))
        self.assertFalse(store.may_use_ai(dataclasses.replace(z, zerouter_private=True), {"ai_allowed": False}))


class Messages(DeskBase):
    def write(self, d, **kw):
        return store.write_message(d, d.personal()["id"], **{"recipient": "dana@example.com", "subject": "Hi", "body": "Hello Dana", **kw})["id"]

    def test_every_edit_cancels_the_approval(self):
        with self.scope() as d:
            m = self.write(d)
            for change in ({"recipient": "eve@example.com"}, {"subject": "Other"}, {"body": "Hello Eve"}):
                now = store.get_message(d, m)
                store.approve(d, m, now["content_key"])
                store.edit_message(d, m, **{"recipient": now["recipient"], "subject": now["subject"], "body": now["body"], **change})
                self.assertEqual(store.get_message(d, m)["status"], "waiting")
                with self.assertRaises(ServiceError):
                    store.finish_message(d, m, "sent")

    def test_approval_is_for_the_words_that_were_seen(self):
        with self.scope() as d:
            m = self.write(d)
            seen = store.get_message(d, m)["content_key"]
            store.edit_message(d, m, recipient="dana@example.com", subject="Hi", body="Changed in another tab")
            with self.assertRaises(ServiceError):
                store.approve(d, m, seen)

    def test_the_database_itself_refuses_an_unapproved_change(self):
        with self.scope() as d:
            m = self.write(d)
            store.approve(d, m, store.get_message(d, m)["content_key"])
        execute(self.conn, "SAVEPOINT a")
        with self.assertRaisesRegex(Exception, "check constraint"):
            with self.scope():
                execute(self.conn, "UPDATE desk.messages SET content_key = 'other' WHERE id = %s", (m,))
        execute(self.conn, "ROLLBACK TO SAVEPOINT a")

    def test_approval_runs_out(self):
        with self.scope() as d:
            m = self.write(d)
            store.approve(d, m, store.get_message(d, m)["content_key"])
            execute(self.conn, "UPDATE desk.messages SET expires_at = now() - interval '1 minute' WHERE id = %s", (m,))
            with self.assertRaises(ServiceError):
                store.finish_message(d, m, "sent")
            self.assertEqual(store.messages(d)[0]["status"], "waiting")

    def test_the_same_message_only_once(self):
        with self.scope() as d:
            m = self.write(d)
            with self.assertRaises(ServiceError):
                self.write(d, recipient="DANA@example.com ", body="Hello Dana\n")
            store.finish_message(d, m, "rejected")
            self.write(d)

    def test_shortened_drafts_become_a_question(self):
        with self.scope() as d:
            for i in range(3):
                m = self.write(d, body=f"{i} " + "long words " * 20, by="ai")
                store.edit_message(d, m, recipient="dana@example.com", subject="Hi", body=f"{i} short")
                store.approve(d, m, store.get_message(d, m)["content_key"])
            self.assertEqual([m["body"] for m in store.memories(d, status=("proposed",))], [store.SHORTER])
            self.assertEqual(store.memories(d), [])

    def test_page_write_approve_open_and_mark_sent(self):
        with self.scope() as d:
            p = str(d.personal()["id"])
        self.post("/desk/messages", {"space": p, "recipient": "dana@example.com", "subject": "A & B", "body": "Line 1\nLine <b>2</b>", "do": "own"})
        page = self.client.get("/desk/messages").text
        self.assertIn("Line &lt;b&gt;2&lt;/b&gt;", page)
        self.assertNotIn("mailto:", page)
        with self.scope() as d:
            m = store.messages(d)[0]
        self.post(f"/desk/messages/{m['id']}/approve", {"seen": m["content_key"]})
        self.assertIn("mailto:dana@example.com?subject=A%20%26%20B&amp;body=Line%201%0D%0ALine", self.client.get("/desk/messages").text)
        self.post(f"/desk/messages/{m['id']}/sent", {})
        with self.scope() as d:
            self.assertEqual(store.messages(d)[0]["status"], "sent")
        self.assertEqual(self.mail_to("dana@example.com"), [])

    def mail_to(self, who):
        return [m for m in self.mail if m.get("to") == who]

    def test_drafts_use_one_space_and_need_permission(self):
        acme = str(self.client_space())
        with self.scope() as d:
            p = str(d.personal()["id"])
            store.remember(d, p, kind="fact", body="Likes tea")
            store.remember(d, acme, kind="fact", body="Acme secret")
        form = {"recipient": "dana@example.com", "request": "Say thanks", "do": "draft"}
        n = len(self.llm.calls)
        r = self.post("/desk/messages", {**form, "space": acme})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(len(self.llm.calls), n)
        self.llm.text = "Subject: Thanks\n\nHi Dana,\n\nThank you."
        with mock.patch.object(type(self.llm), "create", autospec=True, side_effect=self.draft) as create:
            self.post("/desk/messages", {**form, "space": p})
            sent = json.dumps(create.call_args.kwargs)
        self.assertIn("Likes tea", sent)
        self.assertNotIn("Acme secret", sent)
        with self.scope() as d:
            self.assertEqual([(m["subject"], m["status"], m["drafted_by"]) for m in store.messages(d)], [("Thanks", "waiting", "ai")])

    @staticmethod
    def draft(_self, **kw):
        from types import SimpleNamespace as NS
        from personal_ai.llm import CallResult
        r = NS(content=[NS(type="text", text="Subject: Thanks\n\nHi Dana,\n\nThank you.")], stop_reason="end_turn")
        return CallResult(response=r, responses=[r], records=[])


class Attention(DeskBase):
    def find(self, stories=()):
        with self.scope() as d:
            return attention.sort(d, attention.find(d, list(stories), self.today()))

    def owe(self, what, days, **kw):
        with self.scope() as d:
            return store.promise(d, d.personal()["id"], what=what, due_on=self.today() + timedelta(days=days), **kw)["id"]

    def test_no_overdue_promise_is_missed(self):
        for i in range(30):
            self.owe(f"thing {i}", -1 - i)
        self.owe("later", 10)
        items, _ = self.find()
        self.assertEqual(sum(i["kind"] == "overdue" for i in items), 30)
        self.assertFalse(any(i["title"] == "later" for i in items))
        self.assertTrue(all(i["why"] and i["source"] and i["url"] and i["label"] for i in items))

    def test_due_soon_clash_and_priority(self):
        with self.scope() as d:
            store.remember(d, d.personal()["id"], kind="priority", body="Win the Acme proposal")
        self.owe("Book flights", 1)
        self.owe("Finish the proposal", 1)
        items, _ = self.find()
        self.assertEqual(sorted(i["kind"] for i in items), ["clash", "due", "due"])
        self.assertIn("Finish the proposal", next(i for i in items if i["kind"] == "clash")["why"])

    def test_people_in_the_news_are_whole_words(self):
        with self.scope() as d:
            store.remember(d, d.personal()["id"], kind="company", name="Acme", body="A very private note")
        story = {"title": "Acme names a new CFO", "url": "https://e.com/1", "section": "AI", "section_id": uuid.uuid4()}
        items, _ = self.find([story, {**story, "title": "Acmeville opens", "url": "https://e.com/2"}])
        self.assertEqual([i["kind"] for i in items], ["mention"])
        self.assertNotIn("private note", json.dumps(items, default=str))

    def test_dismiss_snooze_mute_and_learning(self):
        self.owe("one", 2)
        items, _ = self.find()
        with self.scope() as d:
            attention.respond(d, items[0]["key"], "dismissed")
        self.assertEqual(self.find()[0], [])
        with self.scope() as d:
            for i in range(2):
                attention.respond(d, f"due:{i}", "dismissed")
        self.owe("two", 2)
        items, quiet = self.find()
        self.assertEqual(([i for i in items if i["kind"] == "due"], [i["title"] for i in quiet]), ([], ["two"]))
        self.owe("late", -1)
        with self.scope() as d:
            attention.respond(d, "overdue:x", "muted")
        self.assertFalse(any(i["kind"] == "overdue" for i in self.find()[0]))
        with self.scope() as d:
            attention.unmute(d, "overdue")
        self.assertTrue(any(i["kind"] == "overdue" for i in self.find()[0]))

    def test_one_nudge_a_day_without_content(self):
        from personal_ai.web import push
        import dataclasses
        self.owe("Private thing", 0)
        self.deps.settings = dataclasses.replace(self.deps.settings, vapid_private_key=push.new_private_key())
        noon = next(f"Etc/GMT{h:+d}" for h in range(-12, 13)
                    if 8 <= datetime.now(timezone.utc).astimezone(__import__("zoneinfo").ZoneInfo(f"Etc/GMT{h:+d}" if h else "UTC")).hour < 20 and h)
        execute(self.conn, "UPDATE core.users SET timezone = %s WHERE id = %s", (noon, self.user["id"]))
        self.user["timezone"] = noon
        with self.scope() as d:
            execute(self.conn, "UPDATE desk.commitments SET due_on = %s", (self.today(),))
        with mock.patch.object(attention, "query", wraps=query) as q, mock.patch.object(push, "send", return_value=1) as send, \
                mock.patch.object(push, "devices", return_value=[{"id": 1}]):
            q.side_effect = lambda c, sql, p=(): [{"id": self.user["id"], "timezone": noon}] if "push_devices" in sql else query(c, sql, p)
            self.assertEqual((attention.nudge(self.conn, self.deps), attention.nudge(self.conn, self.deps)), (1, 0))
        self.assertNotIn("Private", json.dumps(send.call_args.args[3]))


class Operations(DeskBase):
    def setUp(self):
        super().setUp()
        self.create()
        self.section = query_one(self.conn, "SELECT * FROM core.sections WHERE user_id = %s", (self.user["id"],))

    def row(self):
        return query_one(self.conn, "SELECT * FROM core.sections WHERE id = %s", (self.section["id"],))

    def claim(self):
        """Only this test's own routine, so tests running side by side don't lock each other's rows."""
        real = query
        with mock.patch.object(scheduler, "query", side_effect=lambda c, sql, p=(): real(c, sql.replace("WHERE s.active", f"WHERE s.id = '{self.section['id']}' AND s.active"), p)):
            return scheduler.claim_due(self.conn)

    def test_three_retries_with_growing_pauses(self):
        waits = []
        for _ in range(3):
            self.assertTrue(ops.plan_retry(self.conn, self.section["id"]))
            waits.append(query_one(self.conn, "SELECT round(extract(epoch FROM retry_at - now()) / 60) AS m FROM core.sections WHERE id = %s", (self.section["id"],))["m"])
        self.assertEqual([int(w) for w in waits], [1, 5, 15])
        self.assertFalse(ops.plan_retry(self.conn, self.section["id"]))

    def test_a_retry_belongs_to_the_first_try_and_keeps_the_schedule(self):
        execute(self.conn, "UPDATE core.sections SET next_run_at = now() - interval '1 minute' WHERE id = %s", (self.section["id"],))
        first = self.claim()[0]["run_id"]
        execute(self.conn, "UPDATE core.section_runs SET status = 'failed', finished_at = now() WHERE id = %s", (first,))
        planned = self.row()["next_run_at"]
        ops.plan_retry(self.conn, self.section["id"])
        self.assertEqual(self.claim(), [])
        execute(self.conn, "UPDATE core.sections SET retry_at = now() - interval '1 second' WHERE id = %s", (self.section["id"],))
        again = self.claim()[0]["run_id"]
        self.assertEqual(query_one(self.conn, "SELECT retry_of FROM core.section_runs WHERE id = %s", (again,))["retry_of"], first)
        self.assertEqual(self.row()["next_run_at"], planned)

    def test_a_hundred_failures_never_email_twice(self):
        failures = [smtplib.SMTPServerDisconnected("dropped"), TimeoutError(), smtplib.SMTPConnectError(421, b"x"), ConnectionRefusedError(), None]
        for i in range(100):
            run = query_one(self.conn, "INSERT INTO core.section_runs (section_id, user_id, trigger, status) VALUES (%s, %s, 'schedule', 'failed') RETURNING id",
                            (self.section["id"], self.user["id"]))["id"]
            arrived, tries = [], [failures[i % 5], failures[(i // 5) % 5], None]

            def send(error):
                if error is None or isinstance(error, (smtplib.SMTPServerDisconnected, TimeoutError)):
                    arrived.append(1)  # the worst case: it was delivered before the connection dropped
                if error:
                    raise error
                return "smtp"
            for error in tries:
                try:
                    ops.email_once(self.conn, run, lambda: send(error))
                except Exception:
                    pass
            self.assertEqual(len(arrived), 1, tries)

    def test_admin_retry_does_not_email_again(self):
        execute(self.conn, "UPDATE core.sections SET channel = 'email' WHERE id = %s", (self.section["id"],))
        execute(self.conn, "UPDATE core.section_runs SET status = 'failed' WHERE section_id = %s", (self.section["id"],))
        n = len(self.mail)
        run = sec.start_run(self.conn, self.user, self.section["id"], "manual")["run_id"]
        run_section(self.conn, self.deps, run)
        self.assertEqual(len(self.mail), n + 1)
        admin = self.make_user(role="admin")
        c = self.new_client()
        self.login_html(admin["email"], client=c)
        self.assertEqual(self.post(f"/admin/runs/{run}/retry", {}, client=c).status_code, 303)
        self.assertEqual(len(self.mail), n + 1)

    def test_stop_switch_blocks_everything_and_keeps_settings(self):
        admin = self.make_user(role="admin")
        c = self.new_client()
        self.login_html(admin["email"], client=c)
        with self.scope() as d:
            m = store.write_message(d, d.personal()["id"], recipient="a@b.co", subject="s", body="b")["id"]
            key = store.get_message(d, m)["content_key"]
        with mock.patch.object(ops, "stop", side_effect=ops.stop):
            self.post("/admin/runs/kill-switch", {}, client=c)
        self.assertEqual(scheduler.run_due(lambda: self.conn, self.deps), 0)
        with self.assertRaises(ServiceError):
            sec.start_run(self.conn, self.user, self.section["id"], "manual")
        self.assertEqual(self.post(f"/desk/messages/{m}/approve", {"seen": key}).status_code, 423)
        self.assertIn("Everything is stopped", self.client.get("/desk/status").text)
        self.assertTrue(self.row()["active"])
        self.assertEqual(self.post("/admin/runs/resume", {}).status_code, 403)
        self.post("/admin/runs/resume", {}, client=c)
        self.assertFalse(ops.is_stopped(self.conn))

    def test_pages_open(self):
        self.client_space("<b>Acme</b>")
        for page in ("/desk", "/desk/promises", "/desk/messages", "/desk/memory", "/desk/spaces", "/desk/status", "/dashboard"):
            r = self.client.get(page)
            self.assertEqual(r.status_code, 200, page)
            self.assertNotIn("<b>Acme</b>", r.text)

    def test_space_download_and_delete(self):
        acme = self.client_space()
        with self.scope() as d:
            store.remember(d, acme, kind="fact", body="In Acme")
            store.remember(d, d.personal()["id"], kind="fact", body="In personal")
        text = self.client.get(f"/desk/spaces/{acme}/download").text
        self.assertIn("In Acme", text)
        self.assertNotIn("In personal", text)
        self.assertEqual(self.post(f"/desk/spaces/{acme}/delete", {"name": "wrong"}).status_code, 400)
        self.post(f"/desk/spaces/{acme}/delete", {"name": "acme"})
        with self.scope() as d:
            self.assertEqual([m["body"] for m in store.memories(d)], ["In personal"])


class Voice(TalkBase):
    def test_remember_and_promise_need_a_yes(self):
        self.deps.llm_factory = None
        for text, want in (("Remember that I like short summaries", "memories"), ("I promised Dana to send the draft by tomorrow", "commitments")):
            out = self.say(text)
            with store.scope(self.conn, self.user["id"]):
                self.assertEqual(query(self.conn, f"SELECT * FROM desk.{want}"), [])
            done = self.say("yes", out)
            with store.scope(self.conn, self.user["id"]):
                self.assertEqual(len(query(self.conn, f"SELECT * FROM desk.{want}")), 1, out)
            if want == "commitments":
                self.assertIn("Dana", out["say"])
                self.assertIn("tomorrow", out["say"])
                self.assertIn("draft", self.say("what needs me?")["say"])
            self.say("undo", done)
            with store.scope(self.conn, self.user["id"]):
                self.assertEqual(query(self.conn, f"SELECT * FROM desk.{want}"), [])

    def test_what_needs_me_never_reaches_the_model(self):
        with store.scope(self.conn, self.user["id"]) as d:
            store.promise(d, store.add_space(d, "client", "Acme")["id"], what="Secret client thing", due_on=date.today())
        self.llm = Script("hi")
        out = self.say("What needs me?")
        self.assertIn("Secret client thing", out["say"])
        self.assertTrue(out["private"])
        self.assertEqual(self.llm.talks, [])

    def test_the_model_can_propose_and_sees_only_personal_memory(self):
        with store.scope(self.conn, self.user["id"]) as d:
            store.remember(d, d.personal()["id"], kind="fact", body="Has two kids")
            store.remember(d, store.add_space(d, "client", "Acme")["id"], kind="fact", body="Acme secret")
        self.llm = Script([use("remember", kind="person", who="Dana", about="Dana moved to Beta")])
        out = self.say("Dana moved to Beta, keep that in mind")
        self.assertEqual(out["pending"]["do"], "remember")
        self.assertIn("Has two kids", self.llm.talks[0]["system"])
        self.assertNotIn("Acme secret", self.llm.talks[0]["system"])


if __name__ == "__main__":
    unittest.main()

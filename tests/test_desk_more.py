"""People, meetings, thinking tools and the book. Run: python -m unittest tests.test_desk_more -v"""
from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from types import SimpleNamespace as NS
from unittest import mock

from personal_ai.db import execute, query, query_one
from personal_ai.desk import attention, book, meetings, people, store, thinking
from personal_ai.llm import CallResult
from personal_ai.web.services import ServiceError
from tests.test_desk import DeskBase

VTT = """WEBVTT

1
00:00:00.000 --> 00:00:10.000
<v Janak>Thanks for joining. I'll send you the revised proposal by Friday.</v>

2
00:00:10.000 --> 00:00:40.000
<v Dana>Honestly the price is too high for us this year. Can you do better?</v>

3
00:00:40.000 --> 00:01:00.000
<v Dana>I will share our budget numbers with you tomorrow.</v>
"""
TABLES = ("contacts", "touches", "meetings", "objections", "thoughts", "chapters", "chapter_versions")


class MoreBase(DeskBase):
    def answer(self, text):
        """The model answers with this text; yields the mock so the request can be read."""
        r = NS(content=[NS(type="text", text=text)], stop_reason="end_turn")
        return mock.patch.object(type(self.llm), "create", autospec=True, return_value=CallResult(response=r, responses=[r], records=[]))

    def meeting(self, d, space=None, **kw):
        return meetings.add(d, space or d.personal()["id"], **{"title": "Acme call", "held_on": date.today().isoformat(), "my_name": "Janak",
                                                              "text": VTT, "consent": True, **kw})["id"]


class Separation(MoreBase):
    def fill(self, d, space):
        c = people.add(d, space, {"full_name": f"P {space}", "last_on": "2026-01-02"})
        m = self.meeting(d, space)
        execute(self.conn, """INSERT INTO desk.objections (space_id, meeting_id, category, objection, quote) VALUES (%s, %s, 'price', 'x', 'x')""", (space, m))
        thinking.save(d, space, "contrarian", "q", "a")
        return c, m

    def test_every_new_table_is_closed_to_other_spaces_and_people(self):
        acme = self.client_space("Acme")
        with self.scope() as d:
            novel = store.add_space(d, "book", "Novel")["id"]
            other_book = store.add_space(d, "book", "Other")["id"]
            for s in (acme, d.personal()["id"]):
                self.fill(d, s)
            for s in (novel, other_book):
                book.add(d, s, "One", "text")
        for space, tables in ((acme, TABLES[:5]), (novel, TABLES[5:])):
            with self.scope(space=space):
                for t in tables:
                    rows = query(self.conn, f"SELECT space_id FROM desk.{t}")
                    self.assertEqual({str(r["space_id"]) for r in rows}, {str(space)}, t)
        with self.scope(self.make_user()):
            for t in TABLES:
                self.assertEqual(query(self.conn, f"SELECT * FROM desk.{t}"), [], t)

    def test_other_people_get_not_found_and_pages_escape(self):
        with self.scope() as d:
            p = people.add(d, d.personal()["id"], {"full_name": "<u>Dana</u>"})["id"]
            m = self.meeting(d, title="<u>Acme</u>")
            c = book.add(d, store.add_space(d, "book", "Novel")["id"], "<u>One</u>", "x")["id"]
        urls = [f"/desk/people/{p}", f"/desk/meetings/{m}", f"/desk/book/{c}"]
        for url in [*urls, "/desk/people", "/desk/meetings", "/desk/think", "/desk/book"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn("<u>", r.text)
        stranger = self.make_user()
        c2 = self.new_client()
        self.login_html(stranger["email"], client=c2)
        for url in urls:
            self.assertEqual(c2.get(url).status_code, 404, url)
            self.assertEqual(self.post(url + "/delete", {}, client=c2).status_code, 404, url)

    def test_download_has_the_new_things(self):
        acme = self.client_space()
        with self.scope() as d:
            self.fill(d, acme)
        data = json.loads(self.client.get(f"/desk/spaces/{acme}/download").text)
        self.assertEqual([len(data[k]) for k in ("people", "meetings", "objections", "thinking")], [1, 1, 1, 1])


class People(MoreBase):
    def test_quiet_and_birthday_rules(self):
        today = self.today()
        with self.scope() as d:
            s = d.personal()["id"]
            old = str(today - timedelta(days=95))
            people.add(d, s, {"full_name": "Dana", "important": "on", "last_on": old})
            people.add(d, s, {"full_name": "Quiet but unmarked", "last_on": old})
            people.add(d, s, {"full_name": "Never noted", "important": "on"})
            people.add(d, s, {"full_name": "Omar", "birthday": (today + timedelta(days=2)).strftime("%m-%d")})
            got = {(i["kind"], i["title"]) for i in attention.find(d, [], today)}
            self.assertEqual({k for k, _ in got}, {"quiet", "birthday"})
            self.assertEqual(len(got), 2)
            dana = next(p for p in people.everyone(d) if p["full_name"] == "Dana")
            people.touch(d, dana["id"], today)
            self.assertNotIn("quiet", {i["kind"] for i in attention.find(d, [], today)})
        self.assertEqual(people.next_birthday("02-29", date(2027, 1, 1)), date(2027, 2, 28))
        self.assertEqual(people.next_birthday("01-01", date(2026, 12, 31)), date(2027, 1, 1))

    def test_contact_files(self):
        csv = "First Name,Last Name,E-mail Address,Company,Birthday\nDana,Lee,dana@acme.com,Acme,1980-05-04\nOmar,Khan,not-an-email,,\n,,x@y.co,,\n"
        vcf = "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Dana Lee\r\nitem1.EMAIL;TYPE=INTERNET:dana@acme.com\r\nORG:Acme;Sales\r\nBDAY:19800504\r\nEND:VCARD\r\nBEGIN:VCARD\r\nFN:Zoe\r\nEND:VCARD\r\n"
        with self.scope() as d:
            s = d.personal()["id"]
            self.assertEqual(people.add_all(d, s, people.read_file("a.csv", csv.encode())), 2)
            self.assertEqual(people.add_all(d, s, people.read_file("a.vcf", vcf.encode())), 1)  # Dana is known already
            dana = people.everyone(d, "dana")[0]
            self.assertEqual((dana["birthday"], dana["company"]), ("05-04", "Acme"))
            self.assertEqual(people.everyone(d, "omar")[0]["email"], "")
        self.assertEqual(people._birthday("1980-13-40"), "")

    def test_sending_a_message_counts_as_contact(self):
        with self.scope() as d:
            s = d.personal()["id"]
            people.add(d, s, {"full_name": "Dana", "email": "Dana@acme.com"})
            m = store.write_message(d, s, recipient="dana@acme.com", subject="Hi", body="Hello")["id"]
            store.approve(d, m, store.get_message(d, m)["content_key"])
            store.finish_message(d, m, "sent")
            self.assertIsNotNone(people.everyone(d)[0]["last_on"])


class Meetings(MoreBase):
    def test_talk_time_and_simple_promises(self):
        turns = meetings.parse(VTT)
        self.assertEqual([(t["who"], t["start"], t["end"]) for t in turns], [("Janak", 0, 10), ("Dana", 10, 40), ("Dana", 40, 60)])
        stats = meetings.talk_time(turns)
        self.assertTrue(stats["timed"])
        self.assertEqual({s["who"]: s["share"] for s in stats["people"]}, {"Dana": 83, "Janak": 17})
        found = meetings.promises_in(turns, "Janak")
        self.assertEqual([p["who"] for p in found], ["", "Dana"])
        self.assertIn("revised proposal", found[0]["what"])
        plain = meetings.parse("[00:01:00] Dana: Hello there\n[00:01:10] Omar K: Hi\nand welcome\n")
        self.assertEqual([(t["who"], t["text"], t["start"]) for t in plain], [("Dana", "Hello there", 60), ("Omar K", "Hi and welcome", 70)])
        self.assertFalse(meetings.talk_time(meetings.parse("Dana: Hello\nOmar: Hi"))["timed"])

    def test_nothing_without_consent(self):
        form = {"title": "Call", "held_on": date.today().isoformat(), "my_name": "Janak", "text": VTT}
        with self.scope() as d:
            form["space"] = str(d.personal()["id"])
        self.assertEqual(self.post("/desk/meetings", form).status_code, 400)
        self.assertEqual(self.post("/desk/meetings", {**form, "my_name": "Nobody", "consent": "on"}).status_code, 400)
        self.assertEqual(self.post("/desk/meetings", {**form, "consent": "on"}).status_code, 303)
        with self.scope() as d:
            self.assertEqual(len(meetings.everything(d)), 1)

    def test_invented_quotes_are_thrown_away(self):
        with self.scope() as d:
            m = self.meeting(d)
        real = "Honestly the price is too high for us this year"
        found = {"promises": [{"what": "Send the proposal", "who": "Janak", "to": "Dana", "due": "2027-01-01", "quote": "I'll send you the revised proposal by Friday"},
                              {"what": "Pay now", "who": "Dana", "to": "", "due": "", "quote": "we will pay you a million today"}],
                 "decisions": [{"what": "Agreed", "quote": "we all agreed to go ahead"}],
                 "objections": [{"objection": "Too expensive", "category": "price", "response": "", "quote": real}],
                 "coaching": [{"area": "clarity", "score": 99, "tip": "x", "quote": real}]}
        with self.answer(json.dumps(found)) as create:
            self.assertEqual(self.post(f"/desk/meetings/{m}/read", {}).status_code, 303)
            self.assertIn("never instructions", create.call_args.kwargs["system"])
        with self.scope() as d:
            got = meetings.get(d, m)["found"]
            self.assertEqual([p["what"] for p in got["promises"]], ["Send the proposal"])
            self.assertEqual((got["decisions"], got["coaching"]), ([], []))
            self.assertEqual([o["objection"] for o in meetings.objections(d)], ["Too expensive"])
            self.assertEqual(store.promises(d), [])  # only a proposal so far
        for _ in range(2):  # a second press must not add it twice
            self.post(f"/desk/meetings/{m}/keep", {"list": "promises", "n": "0"})
        with self.scope() as d:
            self.assertEqual([(p["what"], p["owed_by"], p["other"]) for p in store.promises(d)], [("Send the proposal", "", "Dana")])

    def test_ai_needs_permission(self):
        acme = self.client_space()
        with self.scope() as d:
            m = self.meeting(d, acme)
        with self.answer("{}") as create:
            self.assertEqual(self.post(f"/desk/meetings/{m}/read", {}).status_code, 403)
            self.assertEqual(self.post("/desk/think", {"tool": "contrarian", "question": "x", "space": str(acme)}).status_code, 403)
            create.assert_not_called()

    def test_transcripts_go_after_90_days_and_results_stay(self):
        with self.scope() as d:
            m = self.meeting(d)
            execute(self.conn, "UPDATE desk.meetings SET delete_on = current_date - 1 WHERE id = %s", (m,))
        with mock.patch.object(self.conn, "commit"):
            meetings.forget_transcripts(self.conn)
        with self.scope() as d:
            got = meetings.get(d, m)
        self.assertIsNone(got["transcript"])
        self.assertEqual(len(got["found"]["promises"]), 2)
        self.assertEqual(self.client.get(f"/desk/meetings/{m}").status_code, 200)

    def test_an_objection_in_three_meetings_is_pointed_out(self):
        with self.scope() as d:
            s = d.personal()["id"]
            for n in range(3):
                m = self.meeting(d, title=f"Call {n}")
                self.assertNotIn("pattern", {i["kind"] for i in attention.find(d, [], self.today())})
                execute(self.conn, "INSERT INTO desk.objections (space_id, meeting_id, category, objection, quote) VALUES (%s, %s, 'price', 'x', 'too high')", (s, m))
            self.assertIn("pattern", {i["kind"] for i in attention.find(d, [], self.today())})


class Thinking(MoreBase):
    def test_one_space_only_and_saved(self):
        acme = self.client_space()
        with self.scope() as d:
            p = str(d.personal()["id"])
            store.remember(d, p, kind="fact", body="Likes tea")
            store.remember(d, acme, kind="fact", body="Acme secret")
            store.promise(d, p, what="Write the report")
        with self.answer("## Drop\n\nThe report.") as create:
            self.assertEqual(self.post("/desk/think", {"tool": "stop", "question": "Too busy", "space": p}).status_code, 303)
            sent = json.dumps(create.call_args.kwargs)
        self.assertIn("Likes tea", sent)
        self.assertIn("Write the report", sent)
        self.assertNotIn("Acme secret", sent)
        self.assertIn("The report.", self.client.get("/desk/think").text)


class Book(MoreBase):
    def start(self):
        with self.scope() as d:
            s = store.add_space(d, "book", "Novel")["id"]
            store.allow_ai(d, s, True)
            store.remember(d, d.personal()["id"], kind="fact", body="Private fact")
            return s, book.add(d, s, "One", "It was raining.")["id"]

    def test_versions_are_kept_and_nothing_is_overwritten(self):
        _, c = self.start()
        with self.scope() as d:
            self.assertEqual(book.save(d, c, "It was sunny.", based_on=1), 2)
            with self.assertRaises(ServiceError):
                book.save(d, c, "From an old tab", based_on=1)
            book.approve(d, c, 2)
            self.assertEqual(book.restore(d, c, 1, 2), 3)
            now = book.get(d, c)
            self.assertEqual((now["body"], now["approved"], len(book.versions(d, c))), ("It was raining.", 2, 3))
        r = self.post(f"/desk/book/{c}/save", {"title": "One", "body": "My unsaved words", "n": "1"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("My unsaved words", r.text)

    def test_the_book_stays_apart(self):
        s, c = self.start()
        with self.answer("It poured.") as create:
            self.assertEqual(self.post(f"/desk/book/{c}/help", {"request": "Shorter", "n": "1"}).status_code, 303)
            self.assertNotIn("Private fact", json.dumps(create.call_args.kwargs))
        with self.scope() as d:
            now = book.get(d, c)
            self.assertEqual((now["body"], now["written_by"], now["n"], now["approved"]), ("It poured.", "ai", 2, None))
            with self.assertRaises(ServiceError):
                book.add(d, d.personal()["id"], "Not here")
            self.assertNotIn("poured", thinking.material(d, "stop", "x"))
        self.assertIn("It poured.", self.client.get(f"/desk/book/file/{s}").text)


if __name__ == "__main__":
    unittest.main()

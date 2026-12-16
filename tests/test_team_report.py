"""Team weekly report: members upload weekly work sheets, the admin's section summarises them. Run:
    .venv\\Scripts\\python.exe -m unittest tests.test_team_report -v

No LLM calls (fake LLM). Uses the local database inside a rolled-back transaction.
"""
from __future__ import annotations

import io
import json
import unittest
from datetime import date, datetime

import openpyxl

from personal_ai.db import execute, query_one
from personal_ai.sections import team_report as team
from personal_ai.sections.usecases import USE_CASES, SettingsError
from personal_ai.web import accounts as acc
from tests.test_sections import FakeLLM, SectionsTestBase
from tests.test_web_auth import PASSWORD


def xlsx(rows, sheet="Week") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ASHA_ROWS = [["Date", "Project", "Task", "Status", "Hours"],
             [datetime(2026, 12, 14), "Acme CRM", "Built login page", "Done", 6.0],
             [None, None, None, None, None],
             [datetime(2026, 12, 15), "Acme CRM", "API for reports", "Blocked: waiting for client data", 3.5]]
REPORT_JSON = json.dumps({
    "overview": "The team shipped the Acme login page; reporting is blocked on client data.",
    "highlights": ["Asha finished the Acme CRM login page."],
    "risks": ["Asha's reporting API waits for client data."],
    "members": [{"member": "Asha Patil", "summary": "Login page done, reports blocked.",
                 "done": ["Built login page"], "next": ["Finish reports API"], "blockers": ["Client data missing"]}]})


class ParsingTests(unittest.TestCase):
    def test_reads_xlsx_and_drops_empty_rows(self):
        sheets = team.read_sheets("week.xlsx", xlsx(ASHA_ROWS))
        self.assertEqual(sheets[0]["name"], "Week")
        self.assertEqual(sheets[0]["rows"][1], ["2026-12-14", "Acme CRM", "Built login page", "Done", "6"])
        self.assertEqual(len(sheets[0]["rows"]), 3)

    def test_reads_csv(self):
        sheets = team.read_sheets("week.csv", "Task,Status\nDeploy,Done\n".encode("utf-8-sig"))
        self.assertEqual(sheets[0]["rows"], [["Task", "Status"], ["Deploy", "Done"]])

    def test_rejects_bad_files(self):
        for name, content in (("a.xls", b"x"), ("a.pdf", b"x"), ("a.xlsx", b"not a zip"), ("a.csv", b""),
                              ("a.xlsx", xlsx([])), ("a.csv", b"x" * (team.MAX_FILE_BYTES + 1))):
            with self.assertRaises(team.UploadError, msg=name):
                team.read_sheets(name, content)

    def test_week_start(self):
        self.assertEqual(team.week_start(date(2026, 12, 17)), date(2026, 12, 14))  # Thursday -> Monday

    def test_settings(self):
        uc = USE_CASES["team_report"]
        s = uc.validate({"team_name": "", "members": "Asha Patil, Ravi Kumar, asha patil"}, None, None)
        self.assertEqual((s["team_name"], s["members"], s["week"]), ("Stradit team", ["Asha Patil", "Ravi Kumar", "asha patil"], "current"))
        with self.assertRaises(SettingsError):
            uc.validate({"week": "next"}, None, None)

    def test_digest_from_llm_json(self):
        uc = USE_CASES["team_report"]
        data = {"week_label": "14 Dec - 20 Dec 2026", "team_name": "Stradit team", "missing": ["Ravi Kumar"],
                "uploads": [{"member": "Asha Patil", "filename": "asha.xlsx", "rows": 3,
                             "sheets": team.read_sheets("a.xlsx", xlsx(ASHA_ROWS))},
                            {"member": "Neha Shah", "filename": "neha.csv", "rows": 1,
                             "sheets": [{"name": "Sheet1", "rows": [["Wrote tests"]]}]}]}
        md, skipped = uc.finish(REPORT_JSON, {"group_by": "member"}, data)
        self.assertIn("**Week 14 Dec - 20 Dec 2026** · 2 of 3 members sent their file.", md)
        self.assertIn("## Team overview\nThe team shipped", md)
        self.assertIn("### Risks and blockers\n- Asha's reporting API", md)
        self.assertIn("## Asha Patil\nLogin page done, reports blocked.\n\n- **Done:** Built login page\n"
                      "- **Next:** Finish reports API\n- **Blocker:** Client data missing", md)
        self.assertIn("## Neha Shah\n*neha.csv, 1 row*\n\n- Wrote tests", md)  # left out by the LLM: plain
        self.assertIn("## No file this week\n- Ravi Kumar", md)
        self.assertEqual(skipped, 1)
        system, prompt = uc.llm_prompt({"team_name": "Stradit team", "focus": "blockers", "group_by": "member"}, data,
                                       {"full_name": "Boss"})
        self.assertIn('<member name="Asha Patil" file="asha.xlsx">', prompt)
        self.assertIn("Built login page | Done | 6", prompt)
        self.assertIn("special attention to: blockers", prompt)
        with self.assertRaises(ValueError):
            uc.finish("not json", {"group_by": "member"}, data)

    def test_product_wise_digest(self):
        uc = USE_CASES["team_report"]
        self.assertEqual(uc.validate({}, None, None)["group_by"], "product")  # the default
        settings = {"team_name": "Stradit team", "group_by": "product", "products": ["Acme CRM", "Billing"]}
        self.assertIs(uc.schema_for(settings), team.PRODUCT_SCHEMA)
        data = {"week_label": "14 Dec - 20 Dec 2026", "team_name": "Stradit team", "missing": [],
                "uploads": [{"member": "Asha Patil", "filename": "asha.xlsx", "rows": 3,
                             "sheets": team.read_sheets("a.xlsx", xlsx(ASHA_ROWS))}]}
        system, prompt = uc.llm_prompt(settings, data, {"full_name": "Boss"})
        self.assertIn("product-wise report", prompt)
        self.assertIn("Use these product names where the work fits: Acme CRM, Billing", prompt)
        self.assertIn("no labels such as Done or Next", prompt)
        answer = {"overview": "CRM moved ahead; billing is stable.", "products": [
            {"product": "Acme CRM", "summary": "The login page shipped. Reports wait for client data."},
            {"product": "Empty", "summary": ""}]}
        md, _ = uc.finish(json.dumps(answer), settings, data)
        self.assertIn("## Overview\nCRM moved ahead; billing is stable.", md)
        self.assertIn("## Acme CRM\nThe login page shipped. Reports wait for client data.\n", md)
        for absent in ("Highlights", "Asha Patil", "## Empty", "Team overview", "**Done:**", "\n- "):
            self.assertNotIn(absent, md)
        with self.assertRaises(ValueError):
            uc.finish(json.dumps({"overview": "x", "products": []}), settings, data)


class TeamReportWebTests(SectionsTestBase):
    def setUp(self):
        super().setUp()  # signed in as self.user (role user)
        self.admin = self.make_user("admin")
        acc.update_profile(self.conn, self.admin["id"], full_name="Boss Admin", timezone_name="Asia/Kolkata")
        acc.update_profile(self.conn, self.user["id"], full_name="Asha Patil", timezone_name="Asia/Kolkata")
        self.admin_client = self.new_client()
        self.login_html(self.admin["email"], client=self.admin_client)
        self.llm = FakeLLM(REPORT_JSON)

    def create_report(self, **fields):
        data = {"team_name": "Stradit team", "members": "Asha Patil, Ravi Kumar", "week": "current", "group_by": "member",
                "schedule_time": "18:00", "days": ["4"], "channel": "email", "active": "on", **fields}
        r = self.post("/sections/new/team_report", data, client=self.admin_client)
        self.assertEqual(r.status_code, 303, r.text[:1500])
        return r.headers["location"].split("?")[0].rsplit("/", 1)[1]

    def upload(self, sid, content, name="week.xlsx", client=None, **fields):
        return self.post(f"/team-reports/{sid}", fields, client=client, files={"file": (name, content)})

    def test_only_admins_add_it_and_only_once(self):
        self.assertNotIn("/sections/new/team_report", self.client.get("/sections/new").text)
        self.assertEqual(self.client.get("/sections/new/team_report").status_code, 404)
        r = self.post("/sections/new/team_report", {"schedule_time": "18:00", "days": ["4"]})
        self.assertEqual(r.status_code, 403)
        self.assertIn("/sections/new/team_report", self.admin_client.get("/sections/new").text)
        self.create_report()
        r = self.post("/sections/new/team_report", {"schedule_time": "18:00", "days": ["4"]}, client=self.admin_client)
        self.assertEqual(r.status_code, 400)
        self.assertIn("already have", r.text)

    def test_admin_uploads_and_gets_digest_by_email(self):
        sid = self.create_report()
        a = self.admin_client
        page = a.get("/team-reports")  # one report: straight to it; several (real data too): a list
        self.assertTrue(str(page.url).endswith(f"/team-reports/{sid}") or f'href="/team-reports/{sid}"' in page.text)
        self.assertIn('<option value="Ravi Kumar">', a.get(f"/team-reports/{sid}").text)  # expected members offered
        self.assertIn(f'href="/team-reports/{sid}"', a.get("/dashboard").text)  # Upload button on the dashboard card

        r = self.upload(sid, b"junk", name="week.pdf", client=a, member_name="Asha Patil")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Upload an Excel file", r.text)
        r = self.upload(sid, xlsx(ASHA_ROWS), client=a)  # no member name
        self.assertEqual(r.status_code, 400)
        self.assertIn("Enter the team member", r.text)
        r = self.upload(sid, xlsx(ASHA_ROWS), client=a, member_name="Asha Patil")
        self.assertEqual(r.headers["location"], f"/team-reports/{sid}?msg=upload_saved")
        r = self.upload(sid, xlsx(ASHA_ROWS), name="week-v2.xlsx", client=a, member_name="asha patil")  # replaces
        self.assertEqual(r.headers["location"], f"/team-reports/{sid}?msg=upload_replaced")
        rows = team.list_uploads(self.conn, sid)
        self.assertEqual([(u["member_name"], u["filename"], u["row_count"]) for u in rows],
                         [("asha patil", "week-v2.xlsx", 3)])
        self.assertIn("Waiting for", a.get(f"/sections/{sid}").text)

        self.mail.clear()
        self.post(f"/sections/{sid}/run", client=a)
        run = query_one(self.conn, "SELECT * FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["provider"], run["items_count"], run["llm_model"]),
                         ("succeeded", "uploads", 1, self.settings.model_writer), run["warnings"])
        self.assertIn("## No file this week\n- Ravi Kumar", run["summary_md"])
        prompt = self.llm.calls[-1]["messages"][0]["content"]
        self.assertIn("Blocked: waiting for client data", prompt)
        m = self.mail[-1]
        self.assertEqual(m["to"], self.admin["email"])
        self.assertIn("Stradit team weekly report", m["subject"])
        self.assertIn("Team overview", m["html"])
        self.assertIn("<h3", m["html"])

    def test_upload_pages_are_admin_only(self):
        sid = self.create_report()
        self.upload(sid, xlsx(ASHA_ROWS), client=self.admin_client, member_name="Ravi Kumar")
        upload_id = team.list_uploads(self.conn, sid)[0]["id"]
        self.assertNotIn("Weekly work upload", self.client.get("/dashboard").text)  # not in a member's menu
        self.assertEqual(self.client.get("/team-reports").status_code, 403)
        self.assertEqual(self.client.get(f"/team-reports/{sid}").status_code, 403)
        self.assertEqual(self.upload(sid, xlsx(ASHA_ROWS), member_name="Asha Patil").status_code, 403)
        self.assertEqual(self.post(f"/team-reports/{sid}/uploads/{upload_id}/delete").status_code, 403)
        self.assertEqual(len(team.list_uploads(self.conn, sid)), 1)
        r = self.post(f"/team-reports/{sid}/uploads/{upload_id}/delete", client=self.admin_client)
        self.assertEqual(r.headers["location"], f"/team-reports/{sid}?msg=upload_deleted")

    def test_members_follow_the_admins_report(self):
        sid = self.create_report()
        # members see the read-only option under Add section; admins do not
        self.assertIn("/sections/new/team_digest", self.client.get("/sections/new").text)
        self.assertNotIn("/sections/new/team_digest", self.admin_client.get("/sections/new").text)
        self.assertEqual(self.admin_client.get("/sections/new/team_digest").status_code, 404)
        form = self.client.get("/sections/new/team_digest").text
        self.assertIn(f'<option value="{sid}"', form)
        r = self.post("/sections/new/team_digest", {"source": sid, "schedule_time": "10:00", "days": ["0"],
                                                    "channel": "email", "active": "on", "run_now": "1"})
        self.assertEqual(r.status_code, 303, r.text[:800])
        mine = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
        run = query_one(self.conn, "SELECT status, summary_md FROM core.section_runs WHERE section_id = %s", (mine,))
        self.assertIn("has not been written yet", run["summary_md"])  # the admin has not run it

        self.upload(sid, xlsx(ASHA_ROWS), client=self.admin_client, member_name="Asha Patil")
        self.post(f"/sections/{sid}/run", client=self.admin_client)
        admin_md = query_one(self.conn, "SELECT summary_md FROM core.section_runs WHERE section_id = %s", (sid,))["summary_md"]
        calls = len(self.llm.calls)
        self.mail.clear()
        # runs in one test transaction share a timestamp: drop the first so "latest" is unambiguous
        execute(self.conn, "DELETE FROM core.section_runs WHERE section_id = %s", (mine,))
        self.post(f"/sections/{mine}/run")
        run = query_one(self.conn, """SELECT status, summary_md, llm_model, delivered_via FROM core.section_runs
                                      WHERE section_id = %s ORDER BY started_at DESC LIMIT 1""", (mine,))
        self.assertEqual((run["status"], run["summary_md"], run["llm_model"]), ("succeeded", admin_md, None))
        self.assertEqual(len(self.llm.calls), calls)  # no AI call of its own
        self.assertEqual(self.mail[-1]["to"], self.user["email"])
        self.assertIn("Team overview", self.client.get("/dashboard").text)
        self.assertEqual(self.client.get(f"/team-reports/{sid}").status_code, 403)  # still cannot upload

    def test_no_uploads_gives_plain_note_without_llm(self):
        sid = self.create_report(channel="app")
        self.post(f"/sections/{sid}/run", client=self.admin_client)
        run = query_one(self.conn, "SELECT status, summary_md, llm_model FROM core.section_runs WHERE section_id = %s", (sid,))
        self.assertEqual((run["status"], run["llm_model"]), ("succeeded", None))
        self.assertIn("No work files were uploaded", run["summary_md"])
        self.assertEqual(self.llm.calls, [])


if __name__ == "__main__":
    unittest.main()

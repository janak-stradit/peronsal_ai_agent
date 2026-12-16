"""Offline tests for the market digest. Run:  .venv\\Scripts\\python.exe -m unittest -v

No network and no Claude calls: a fake client stands in for the API. The end-to-end test uses the
local personal_ai database inside a transaction that is rolled back (skipped if the DB is unreachable).
"""
from __future__ import annotations

import dataclasses
import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

from personal_ai.agents.briefing.feeds import Article, Feed, FeedResult, parse_feed
from personal_ai.agents.briefing.writer import enforce, validate, word_count
from personal_ai.config import Settings
from personal_ai.delivery import markdown_to_html
from personal_ai.llm import LLM, CallRecord, RefusalError

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>
<item><title>Acme &amp; Co launch advisor AI</title><link>https://example.com/a</link>
<pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Big &lt;b&gt;news&lt;/b&gt;&lt;/p&gt;</description>
<source url="https://pub.example">Publisher X</source></item>
<item><title>No link</title></item></channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>A</title>
<entry><title>AWS launches thing</title><link rel="alternate" href="https://aws.example/x"/>
<updated>2026-12-15T09:00:00Z</updated><summary>Summary here</summary></entry></feed>"""


def usage(i=1000, o=200, searches=0):
    return NS(input_tokens=i, output_tokens=o, cache_read_input_tokens=0, cache_creation_input_tokens=0,
              server_tool_use=NS(web_search_requests=searches) if searches else None)


def message(text, stop="end_turn", u=None):
    return NS(content=[NS(type="text", text=text, citations=None)], stop_reason=stop,
              usage=u or usage(), stop_details=None, model="x")


class FakeClient:
    """Records calls; `handler(endpoint, params)` returns a fake Message."""

    def __init__(self, handler):
        self.calls = []
        outer = self

        class _Endpoint:
            def __init__(self, name):
                self.name = name

            def create(self, **params):
                outer.calls.append((self.name, params))
                return handler(self.name, params)

        self.messages = _Endpoint("messages")
        self.beta = NS(messages=_Endpoint("beta"))


class FeedParsingTests(unittest.TestCase):
    def test_rss(self):
        arts = parse_feed(RSS, Feed("Feed", "u"))
        self.assertEqual(len(arts), 1)
        a = arts[0]
        self.assertEqual((a.title, a.url, a.source, a.summary), ("Acme & Co launch advisor AI", "https://example.com/a", "Publisher X", "Big news"))
        self.assertEqual(a.published_at, datetime(2026, 12, 15, 10, tzinfo=timezone.utc))

    def test_atom(self):
        a = parse_feed(ATOM, Feed("AWS", "u"))[0]
        self.assertEqual((a.url, a.source), ("https://aws.example/x", "AWS"))
        self.assertEqual(a.published_at.hour, 9)


class WriterValidationTests(unittest.TestCase):
    MD = ("# Market & Tech Digest - Tue\n**Top 3 for you:**\n- Good item - matters ([S](https://ok.com/1))\n"
          "## AI\n- Invented item - hmm ([S](https://made-up.com/x))\n## AWS & Cloud\n- No source here\n")

    def test_validate_flags_bad_and_missing_links(self):
        problems = validate(self.MD, {"https://ok.com/1"}, 450)
        self.assertTrue(any("not in the provided" in p for p in problems))
        self.assertTrue(any("no source link" in p for p in problems))

    def test_enforce_drops_bad_bullets_and_empty_sections(self):
        out, removed = enforce(self.MD, {"https://ok.com/1"})
        self.assertEqual(removed, 2)
        self.assertNotIn("## AI", out)
        self.assertNotIn("## AWS", out)
        self.assertIn("https://ok.com/1", out)

    def test_word_count_ignores_urls(self):
        self.assertEqual(word_count("- one two ([Src](https://a.com/very/long/path))"), 4)

    def test_html_escapes_untrusted_text(self):
        page = markdown_to_html("- <script>x</script> ([S](https://ok.com/?a=1&b=2))", "t")
        self.assertNotIn("<script>", page)
        self.assertIn('href="https://ok.com/?a=1&amp;b=2"', page)


class LLMWrapperTests(unittest.TestCase):
    def test_cost(self):
        self.assertAlmostEqual(CallRecord("claude-sonnet-5-5", 1_000_000, 100_000, web_searches=3).cost_usd, 3.03)
        self.assertAlmostEqual(CallRecord("anthropic.claude-haiku-5-5", 1_000_000, 0).cost_usd, 0.10)

    def test_fallbacks_only_for_sonnet_on_claude_api(self):
        fake = FakeClient(lambda ep, p: message("ok"))
        llm = LLM(fake, Settings(llm_provider="anthropic"))
        llm.create(model="claude-sonnet-5-5", messages=[], use_fallbacks=True)
        llm.create(model="claude-haiku-5-5", messages=[], use_fallbacks=True)
        (ep1, p1), (ep2, p2) = fake.calls
        self.assertEqual((ep1, p1["fallbacks"], p1["betas"]), ("beta", "default", ["server-side-fallback-2026-07-01"]))
        self.assertEqual(ep2, "messages")
        self.assertNotIn("fallbacks", p2)

    def test_bedrock_prefix_and_no_fallbacks(self):
        fake = FakeClient(lambda ep, p: message("ok"))
        LLM(fake, Settings(llm_provider="bedrock")).create(model="claude-sonnet-5-5", messages=[], use_fallbacks=True)
        ep, p = fake.calls[0]
        self.assertEqual((ep, p["model"]), ("messages", "anthropic.claude-sonnet-5-5"))

    def test_pause_turn_is_resumed(self):
        replies = iter([message("", stop="pause_turn"), message("done")])
        fake = FakeClient(lambda ep, p: next(replies))
        res = LLM(fake, Settings()).create(model="claude-haiku-5-5", messages=[{"role": "user", "content": "q"}])
        self.assertEqual(res.text, "done")
        self.assertEqual(len(res.records), 2)
        self.assertEqual(fake.calls[1][1]["messages"][-1]["role"], "assistant")

    def test_refusal_raises_with_records(self):
        r = message("")
        r.stop_reason, r.stop_details = "refusal", NS(category="cyber", explanation="no")
        with self.assertRaises(RefusalError) as ctx:
            LLM(FakeClient(lambda ep, p: r), Settings()).create(model="claude-haiku-5-5", messages=[])
        self.assertEqual(len(ctx.exception.records), 1)


class PipelineEndToEndTests(unittest.TestCase):
    """Full run against the local DB with fake feeds and a fake Claude; rolled back afterwards."""

    def setUp(self):
        from personal_ai.config import load_settings
        from personal_ai.db import connect
        try:
            self.conn = connect(load_settings())
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"database not reachable: {exc}")

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def test_run(self):
        from personal_ai.agents.briefing.market_digest import run
        from personal_ai.db import query, query_one

        now = datetime.now(timezone.utc)
        tag = now.strftime("%H%M%S%f")
        good = f"https://test.invalid/{tag}/relevant-wealthtech"
        arts = [Article(good, "Relevant WealthTech launch", "Finextra", now, "An advisor platform launch."),
                Article(f"https://test.invalid/{tag}/noise", "Celebrity phone review", "Blog", now, "Consumer gadget.")]

        def handler(endpoint, params):
            fmt = (params.get("output_config") or {}).get("format")
            if fmt:  # Haiku scoring call
                items = json.loads(re.search(r"<items>\n(.*)\n</items>", params["messages"][0]["content"], re.S).group(1))
                out = [{"i": it["i"], "relevance": 0.9 if "Relevant" in it["title"] else 0.1,
                        "label": "WealthTech" if "Relevant" in it["title"] else "none", "why": "test"} for it in items]
                return message(json.dumps({"items": out}), u=usage(2000, 300))
            if len(params["messages"]) == 1:  # first draft includes a hallucinated link -> repair pass
                return message(f"# Market & Tech Digest - Test\n**Top 3 for you:**\n- Launch - matters ([Finextra]({good}))\n"
                               "## AI\n- Fake - x ([S](https://hallucinated.example/x))\n", u=usage(5000, 400))
            return message(f"# Market & Tech Digest - Test\n**Top 3 for you:**\n- Launch - matters ([Finextra]({good}))\n",
                           u=usage(6000, 300))

        fake = FakeClient(handler)
        with tempfile.TemporaryDirectory() as tmp:
            settings = dataclasses.replace(Settings(), web_search=False, outbox_dir=Path(tmp))
            result = run(self.conn, LLM(fake, settings), settings, cadence="daily", trigger="api", commit=False,
                         fetcher=lambda feeds: [FeedResult(Feed("fake", "fake://"), arts)])
            outbox = list(Path(tmp).glob("*.html"))
            self.assertEqual(len(outbox), 1)

        self.assertNotIn("hallucinated", result["markdown"])
        self.assertEqual(result["sources"], 1)
        self.assertEqual(result["articles_used"], 1)                     # noise filtered out
        self.assertEqual([c[0] for c in fake.calls], ["messages", "beta", "beta"])  # Haiku plain, Sonnet with fallbacks
        run_row = query_one(self.conn, "SELECT status, output_ref FROM core.agent_runs WHERE id = %s", (result["run_id"],))
        self.assertEqual(run_row["status"], "succeeded")
        actions = [r["action"] for r in query(self.conn, "SELECT action FROM core.audit_log WHERE run_id = %s ORDER BY id", (result["run_id"],))]
        self.assertEqual(actions, ["run_started", "feeds_fetched", "items_scored", "digest_written", "delivered", "run_succeeded"])
        ledger = query(self.conn, "SELECT model FROM core.cost_ledger WHERE run_id = %s ORDER BY id", (result["run_id"],))
        self.assertEqual([r["model"] for r in ledger], ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-sonnet-5-5"])
        self.assertGreater(result["cost_usd"], 0)
        rel = query_one(self.conn, "SELECT relevance, topic_ids FROM brief.news_items WHERE url = %s", (good,))
        self.assertAlmostEqual(rel["relevance"], 0.9, places=5)
        self.assertEqual(len(rel["topic_ids"]), 1)


if __name__ == "__main__":
    unittest.main()

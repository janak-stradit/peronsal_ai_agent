"""Offline tests for the ZeRouter adapter (no network)."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace as NS

from personal_ai.config import Settings
from personal_ai.llm import LLM, RefusalError
from personal_ai.zerouter import ZerouterClient, ZerouterError, from_openai, to_openai


def completion(text, finish="stop", prompt=100, completion_tokens=20, cached=0, refusal=None):
    return {"id": "x", "model": "gpt-5.6-terra",
            "choices": [{"message": {"role": "assistant", "content": text, "refusal": refusal},
                         "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion_tokens,
                      "prompt_tokens_details": {"cached_tokens": cached}}}


class FakeZerouter(ZerouterClient):
    def __init__(self, replies):
        super().__init__(api_key="k", base_url="https://example.test/v1")
        self.replies, self.sent = list(replies), []

    def _post(self, path, body):
        self.sent.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class ZerouterTests(unittest.TestCase):
    def test_request_translation(self):
        schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
        body = to_openai({"model": "m", "max_tokens": 500, "system": [{"type": "text", "text": "Be brief."}],
                          "messages": [{"role": "user", "content": "hi"},
                                       {"role": "assistant", "content": [NS(type="text", text="earlier")]},
                                       {"role": "user", "content": [{"type": "text", "text": "fix it"}]}],
                          "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}},
                         send_effort=True)
        self.assertEqual(body["messages"], [{"role": "system", "content": "Be brief."},
                                            {"role": "user", "content": "hi"},
                                            {"role": "assistant", "content": "earlier"},
                                            {"role": "user", "content": "fix it"}])
        self.assertEqual(body["max_completion_tokens"], 500)
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(body["response_format"]["json_schema"]["schema"], schema)

    def test_tools_rejected(self):
        with self.assertRaises(ValueError):
            to_openai({"model": "m", "messages": [], "tools": [{"type": "web_search_20260318"}]}, send_effort=True)

    def test_response_translation(self):
        r = from_openai(completion("hello", cached=30), "m")
        self.assertEqual((r.content[0].text, r.stop_reason), ("hello", "end_turn"))
        self.assertEqual((r.usage.input_tokens, r.usage.cache_read_input_tokens, r.usage.output_tokens), (70, 30, 20))
        self.assertEqual(from_openai(completion("", finish="length"), "m").stop_reason, "max_tokens")
        self.assertEqual(from_openai(completion(None, refusal="no"), "m").stop_reason, "refusal")

    def test_through_llm_wrapper(self):
        settings = Settings(llm_provider="zerouter")
        client = FakeZerouter([completion(json.dumps({"a": 1}))])
        result = LLM(client, settings).create(model="gpt-5.6-terra", messages=[{"role": "user", "content": "x"}],
                                              use_fallbacks=True)
        self.assertEqual(json.loads(result.text), {"a": 1})
        self.assertEqual(result.records[0].input_tokens, 100)

        refusing = FakeZerouter([completion(None, refusal="cannot help")])
        with self.assertRaises(RefusalError):
            LLM(refusing, settings).create(model="m", messages=[{"role": "user", "content": "x"}])

    def test_effort_dropped_when_rejected(self):
        client = FakeZerouter([ZerouterError(400, '{"error":"Unrecognized request argument: reasoning_effort"}'),
                               completion("ok")])
        client.messages.create(model="m", messages=[{"role": "user", "content": "x"}], output_config={"effort": "low"})
        self.assertIn("reasoning_effort", client.sent[0])
        self.assertNotIn("reasoning_effort", client.sent[1])
        self.assertFalse(client.send_effort)

    def test_other_errors_raised(self):
        client = FakeZerouter([ZerouterError(402, '{"error":{"code":"insufficient_balance"}}')])
        with self.assertRaises(ZerouterError) as ctx:
            client.messages.create(model="m", messages=[{"role": "user", "content": "x"}])
        self.assertEqual(ctx.exception.status, 402)


if __name__ == "__main__":
    unittest.main()

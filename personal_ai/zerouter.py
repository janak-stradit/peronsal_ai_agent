"""ZeRouter (OpenAI-compatible /chat/completions) behind the same interface as the Anthropic client.

`ZerouterClient().messages.create(**params)` accepts the Messages-API parameters LLM.create sends
(model, max_tokens, system, messages, output_config) and returns an object shaped like a Message
(content blocks, stop_reason, usage), so the agents run unchanged.

Not available through this provider: the server-side web search tool (Settings.web_search_available
is False for it) and refusal fallbacks.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from types import SimpleNamespace as NS
from typing import Any

STOP_REASONS = {"stop": "end_turn", "length": "max_tokens", "content_filter": "refusal",
                "tool_calls": "tool_use", "function_call": "tool_use"}
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}


class ZerouterError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"ZeRouter HTTP {status}: {body[:500]}")
        self.status, self.body = status, body


def _text_of(content: Any) -> str:
    """Flatten Messages-API content (str, dict blocks or SDK/namespace blocks) to plain text."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        btype = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        if btype == "text" and text:
            parts.append(text)
    return "\n\n".join(parts)


def to_openai(params: dict, *, send_effort: bool) -> dict:
    if params.get("tools"):
        raise ValueError("Tools (such as web search) are not supported with LLM_PROVIDER=zerouter. "
                         "Set WEB_SEARCH=false or use the anthropic provider.")
    messages = []
    if params.get("system"):
        messages.append({"role": "system", "content": _text_of(params["system"])})
    for m in params["messages"]:
        messages.append({"role": m["role"], "content": _text_of(m["content"])})
    body: dict[str, Any] = {"model": params["model"], "messages": messages,
                            "max_completion_tokens": params.get("max_tokens", 16000)}
    oc = params.get("output_config") or {}
    fmt = oc.get("format")
    if fmt and fmt.get("type") == "json_schema":
        body["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "output", "schema": fmt["schema"], "strict": True}}
    if send_effort and oc.get("effort") in ("low", "medium", "high"):
        body["reasoning_effort"] = oc["effort"]
    return body


def from_openai(data: dict, model: str) -> NS:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    finish = choice.get("finish_reason") or "stop"
    text = msg.get("content") or ""
    refusal = msg.get("refusal")
    stop = "refusal" if refusal else STOP_REASONS.get(finish, "end_turn")
    usage = data.get("usage") or {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return NS(
        id=data.get("id"), model=data.get("model", model), stop_reason=stop,
        stop_details=NS(category="provider", explanation=refusal or finish) if stop == "refusal" else None,
        content=[NS(type="text", text=text, citations=None)],
        usage=NS(input_tokens=(usage.get("prompt_tokens") or 0) - cached,
                 output_tokens=usage.get("completion_tokens") or 0,
                 cache_read_input_tokens=cached, cache_creation_input_tokens=0, server_tool_use=None),
    )


class _Messages:
    def __init__(self, client: "ZerouterClient"):
        self._client = client

    def create(self, **params) -> NS:
        return self._client.complete(params)


class ZerouterClient:
    def __init__(self, *, api_key: str, base_url: str, timeout: float = 300, max_retries: int = 2):
        if not api_key:
            raise ValueError("ZEROUTER_API_KEY is not set")
        self.api_key, self.base_url = api_key, base_url.rstrip("/")
        self.timeout, self.max_retries = timeout, max_retries
        self.send_effort = True  # switched off if the endpoint rejects reasoning_effort
        self.messages = _Messages(self)

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                     "Accept": "application/json", "User-Agent": "personal-ai/0.1"})
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err = ZerouterError(e.code, e.read().decode("utf-8", errors="replace"))
                if e.code not in RETRY_STATUS or attempt == self.max_retries:
                    raise err from None
                retry_after = e.headers.get("retry-after")
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt * 2)
            except urllib.error.URLError:
                if attempt == self.max_retries:
                    raise
                time.sleep(2 ** attempt * 2)
        raise AssertionError("unreachable")

    def complete(self, params: dict) -> NS:
        try:
            data = self._post("/chat/completions", to_openai(params, send_effort=self.send_effort))
        except ZerouterError as e:
            if e.status == 400 and self.send_effort and "reasoning" in e.body.lower():
                self.send_effort = False
                data = self._post("/chat/completions", to_openai(params, send_effort=False))
            else:
                raise
        return from_openai(data, params["model"])

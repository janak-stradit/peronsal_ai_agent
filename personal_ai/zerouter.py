"""ZeRouter behind the same interface as the Anthropic client.

GPT and Gemini models go through its OpenAI-compatible /chat/completions, Claude and Kimi models through its
Anthropic-compatible address with the official SDK. On 28 December 2026 ZeRouter refused its Claude models to any program
but Claude Code (HTTP 403), so the default is a GPT model. When the chosen model is refused or has no capacity, the call
goes to the backup model instead.

For that second path:

`ZerouterClient().messages.create(**params)` accepts the Messages-API parameters LLM.create sends
(model, max_tokens, system, messages, output_config) and returns an object shaped like a Message
(content blocks, stop_reason, usage), so the agents run unchanged.

Not available through this provider: the server-side web search tool (Settings.web_search_available
is False for it) and refusal fallbacks.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace as NS
from typing import Any

log = logging.getLogger("personal_ai.llm")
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


def _message(m: dict) -> list[dict]:
    """One Messages-API message as chat messages: tool calls and their results are written differently there."""
    def get(block, key):
        return block.get(key) if isinstance(block, dict) else getattr(block, key, None)
    blocks = m["content"] if isinstance(m["content"], list) else []
    results = [{"role": "tool", "tool_call_id": get(b, "tool_use_id"),
                "content": ("Error: " if get(b, "is_error") else "") + _text_of(get(b, "content") or "")} for b in blocks if get(b, "type") == "tool_result"]
    calls = [{"id": get(b, "id"), "type": "function", "function": {"name": get(b, "name"), "arguments": json.dumps(get(b, "input"))}}
             for b in blocks if get(b, "type") == "tool_use"]
    text = _text_of(m["content"])
    if calls:
        return [{"role": "assistant", "content": text or None, "tool_calls": calls}]
    return results + ([{"role": m["role"], "content": text}] if text or not results else [])


def _tool_calls(msg: dict) -> list[NS]:
    out = []
    for c in msg.get("tool_calls") or []:
        f = c.get("function") or {}
        try:
            args = json.loads(f.get("arguments") or "{}")
        except ValueError:
            args = None  # the caller tells the model that its input was not understood
        out.append(NS(type="tool_use", id=c.get("id"), name=f.get("name"), input=args))
    return out


def to_openai(params: dict, *, send_effort: bool) -> dict:
    tools = params.get("tools") or []
    if any("input_schema" not in t for t in tools):
        raise ValueError("Server-side tools (such as web search) are not supported with LLM_PROVIDER=zerouter. "
                         "Set WEB_SEARCH=false or use the anthropic provider.")
    messages = []
    if params.get("system"):
        messages.append({"role": "system", "content": _text_of(params["system"])})
    for m in params["messages"]:
        messages.extend(_message(m))
    body: dict[str, Any] = {"model": params["model"], "messages": messages,
                            "max_completion_tokens": params.get("max_tokens", 16000)}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                           "parameters": t["input_schema"]}} for t in tools]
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
    calls = _tool_calls(msg)
    if calls and stop == "end_turn":
        stop = "tool_use"
    usage = data.get("usage") or {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return NS(
        id=data.get("id"), model=data.get("model", model), stop_reason=stop,
        stop_details=NS(category="provider", explanation=refusal or finish) if stop == "refusal" else None,
        content=([NS(type="text", text=text, citations=None)] if text or not calls else []) + calls,
        usage=NS(input_tokens=(usage.get("prompt_tokens") or 0) - cached,
                 output_tokens=usage.get("completion_tokens") or 0,
                 cache_read_input_tokens=cached, cache_creation_input_tokens=0, server_tool_use=None),
    )


class _Messages:
    def __init__(self, client: "ZerouterClient"):
        self._client = client

    def create(self, *, on_text=None, **params) -> NS:
        """on_text(words): called with each bit of the answer as it is written, for somebody who is listening."""
        return self._client.complete(params, on_text) if on_text else self._client.complete(params)


_open = threading.local()   # one kept connection for each worker
BACKUP_FOR = 1800  # seconds before a model that was refused is tried again: each try costs somebody a second or two
# ZeRouter's published rates (Dec 2026), USD per 1M tokens. It lists no cache rates: cached input is counted at the full rate.
ROUTER_PRICES = {"gpt-6-sol": (0.11, 0.57), "gpt-6.2-sol": (0.11, 0.57), "gemini-4-hydrogen": (0.34, 1.68), "gemini-helium-low": (0.34, 1.68), "claude-opus-5-6": (1.11, 5.57), "claude-opus-5-5": (1.11, 5.57), "claude-sonnet-5-6": (0.56, 2.78),
                 "claude-sonnet-5-5": (0.56, 2.78)}
DEFAULT_MODEL = "gpt-6.2-sol"
BACKUPS = "gpt-6.2-sol,gemini-helium-low,gpt-6-sol,gemini-4-hydrogen"   # tried in this order; from two makers, because one can be out altogether


def speaks_anthropic(model: str) -> bool:
    return model.startswith(("claude-", "kimi-"))


def _refused(error: Exception) -> bool:
    """This model can't be had now, though the key and the request are fine."""
    body = str(error)
    status = getattr(error, "status", None) or getattr(error, "status_code", None)
    return status == 404 or (status == 429 and "capacity" in body) or (status == 403 and "unsupported_client" in body) or \
        (status == 400 and "model_not_found" in body) or (status == 503 and "new_api_error" in body)


class RouterClient:
    """Sends each call down the path that fits its model. Used like anthropic.Anthropic()."""

    def __init__(self, *, api_key: str, base_url: str, backup: str = "", timeout: float = 300, max_retries: int = 2):
        if not api_key:
            raise ValueError("ZEROUTER_API_KEY is not set")
        import anthropic
        self.backups = [m.strip() for m in backup.split(",") if m.strip()]
        self._how = {"api_key": api_key, "base_url": base_url, "backup": backup, "timeout": timeout, "max_retries": max_retries}
        # The SDK adds /v1 itself. ZeRouter reads the key as a bearer token; X-Api-Key is removed so that an
        # ANTHROPIC_API_KEY in the environment is never sent to ZeRouter.
        self.claude = anthropic.Anthropic(auth_token=api_key, base_url=base_url.rstrip("/").removesuffix("/v1"), timeout=timeout,
                                          max_retries=max_retries, default_headers={"X-Api-Key": anthropic.Omit()})
        self.other = ZerouterClient(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=max_retries)
        self.messages = _Messages(self)

    def with_options(self, **changes) -> "RouterClient":
        return RouterClient(**{**self._how, **changes})

    _unavailable: dict[str, float] = {}  # model -> when it was last refused; shared, because each request makes a client

    def complete(self, params: dict, on_text=None):
        """The chosen model, else the first backup that can be had. Once words have been handed on, no other model starts again."""
        models = list(dict.fromkeys([params["model"], *self.backups]))
        now = time.monotonic()
        able = [m for m in models if now - self._unavailable.get(m, -BACKUP_FOR) >= BACKUP_FOR] or models
        begun = []

        def heard(words):
            begun.append(1)
            on_text(words)

        for model in able:
            try:
                return self._send({**params, "model": model}, heard if on_text else None)
            except Exception as e:
                last = model == able[-1]
                # Somebody is listening: a model that says nothing in time is passed over like one that is refused.
                slow = on_text and isinstance(getattr(e, "reason", e), TimeoutError)
                if last or begun or not (_refused(e) or slow):
                    raise
                log.warning("ZeRouter: %s is not available (%s), trying another", model, str(e)[:160])
                self._unavailable[model] = time.monotonic()
        raise AssertionError("unreachable")

    def _send(self, params: dict, on_text=None):
        if not speaks_anthropic(params["model"]):
            return self.other.complete(params, on_text)
        if not on_text:
            return self.claude.messages.create(**params)
        return stream_claude(self.claude.messages, params, on_text)


def stream_claude(messages, params: dict, on_text):
    with messages.stream(**params) as answer:
        for words in answer.text_stream:
            on_text(words)
        return answer.get_final_message()


def _joined(lines, on_text) -> dict:
    """The pieces of a streamed answer, put together as one that came whole."""
    text, calls, finish, refusal, whole = [], {}, None, "", {}
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        piece = json.loads(line[5:])
        if piece.get("error"):
            raise ZerouterError(502, json.dumps(piece["error"]))
        whole.update({k: piece[k] for k in ("id", "model", "usage") if piece.get(k)})
        for choice in piece.get("choices") or []:
            d = choice.get("delta") or {}
            finish = choice.get("finish_reason") or finish
            refusal += d.get("refusal") or ""
            if d.get("content"):
                text.append(d["content"])
                on_text(d["content"])
            for c in d.get("tool_calls") or []:
                call = calls.setdefault(c.get("index", 0), {"id": "", "function": {"name": "", "arguments": ""}})
                call["id"] = c.get("id") or call["id"]
                f = c.get("function") or {}
                call["function"]["name"] += f.get("name") or ""
                call["function"]["arguments"] += f.get("arguments") or ""
    if finish is None:
        raise ZerouterError(502, "the answer broke off")
    return {**whole, "choices": [{"finish_reason": finish, "message": {
        "content": "".join(text), "refusal": refusal or None, "tool_calls": [calls[k] for k in sorted(calls)]}}]}


class ZerouterClient:
    def __init__(self, *, api_key: str, base_url: str, timeout: float = 300, max_retries: int = 2):
        if not api_key:
            raise ValueError("ZEROUTER_API_KEY is not set")
        self.api_key, self.base_url = api_key, base_url.rstrip("/")
        self.timeout, self.max_retries = timeout, max_retries
        self.send_effort = True  # switched off if the endpoint rejects reasoning_effort
        self.messages = _Messages(self)

    def _live(self, path: str, body: dict, on_text) -> dict:
        """The answer as it is written, over a connection that stays open: opening one each time costs a listener half a second."""
        import requests
        how = {"json": body, "stream": True, "timeout": (5, self.timeout), "allow_redirects": False,
               "headers": {"Authorization": f"Bearer {self.api_key}", "User-Agent": "personal-ai/0.1"}}
        if not hasattr(_open, "line"):
            _open.line = requests.Session()
            _open.line.trust_env = False     # no other login from a .netrc file
        try:
            try:
                r = _open.line.post(f"{self.base_url}{path}", **how)
            except requests.Timeout:
                raise
            except requests.ConnectionError:   # it was closed at the other end while nobody was talking
                r = _open.line.post(f"{self.base_url}{path}", **how)
            with r:
                if r.status_code != 200:
                    raise ZerouterError(r.status_code, r.text)
                return _joined(r.iter_lines(chunk_size=None), on_text)
        except requests.Timeout as e:
            raise TimeoutError(str(e)) from None
        except requests.ConnectionError as e:  # also when it goes silent in the middle
            raise (TimeoutError if "timed out" in str(e).lower() else ZerouterError(502, "the connection was lost")) from None

    def _post(self, path: str, body: dict, on_text=None) -> dict:
        if on_text:
            return self._live(path, body, on_text)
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
                if e.code not in RETRY_STATUS or _refused(err) or attempt == self.max_retries:
                    raise err from None
                retry_after = e.headers.get("retry-after")
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt * 2)
            except urllib.error.URLError:
                if attempt == self.max_retries:
                    raise
                time.sleep(2 ** attempt * 2)
        raise AssertionError("unreachable")

    def complete(self, params: dict, on_text=None) -> NS:
        extra = {"stream": True, "stream_options": {"include_usage": True}} if on_text else {}
        try:
            data = self._post("/chat/completions", {**to_openai(params, send_effort=self.send_effort), **extra}, on_text)
        except ZerouterError as e:
            if e.status == 400 and self.send_effort and "reasoning" in e.body.lower():
                self.send_effort = False
                data = self._post("/chat/completions", {**to_openai(params, send_effort=False), **extra}, on_text)
            else:
                raise
        return from_openai(data, params["model"])

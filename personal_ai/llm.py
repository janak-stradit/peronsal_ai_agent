"""Claude client factory, a call wrapper (pause_turn, refusals, fallbacks) and cost accounting.

Providers
  anthropic - Claude API. Credentials: `ant auth login` or ANTHROPIC_API_KEY.
  aws       - Claude Platform on AWS (Anthropic-operated, IAM + AWS billing, full feature set).
              Needs `pip install "anthropic[aws]"`, AWS credentials, AWS_REGION, ANTHROPIC_AWS_WORKSPACE_ID.
  bedrock   - Amazon Bedrock (Mantle). No web search tool and no server-side fallbacks there.
  zerouter  - ZeRouter, a third-party router (ZEROUTER_API_KEY, ZEROUTER_API_BASE, ZEROUTER_LLM_MODEL). No web search tool and no server-side fallbacks there.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from .config import Settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per 1M tokens - Anthropic list prices (Dec 2026). Bedrock bills at its own rates.
PRICES = {
    "claude-opus-5-5":   {"in": 4.00, "out": 20.00, "cache_write": 5.00,  "cache_read": 0.20},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_write": 2.50,  "cache_read": 0.10},
    "claude-haiku-5-5":  {"in": 0.10, "out": 0.50,  "cache_write": 0.125, "cache_read": 0.01},
    # ZeRouter published rate for gpt-5.6-terra; overridden if ZEROUTER_PRICE_IN / OUT are set.
    "gpt-5.6-terra":     {"in": 0.15, "out": 0.90,  "cache_write": 0.15,  "cache_read": 0.015},
}
WEB_SEARCH_USD = 0.01  # $10 per 1,000 searches
MAX_PAUSE_RESUMES = 5


class RefusalError(RuntimeError):
    def __init__(self, model: str, category: str | None, explanation: str | None):
        super().__init__(f"{model} declined the request (category={category}): {explanation}")
        self.category = category


@dataclass
class CallRecord:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    web_searches: int = 0

    @property
    def cost_usd(self) -> float:
        p = PRICES.get(self.model.removeprefix("anthropic."))
        if p is None:
            return 0.0
        return round(
            (self.input_tokens * p["in"] + self.output_tokens * p["out"]
             + self.cache_write_tokens * p["cache_write"] + self.cache_read_tokens * p["cache_read"]) / 1e6
            + self.web_searches * WEB_SEARCH_USD, 6)


@dataclass
class CallResult:
    response: Any                      # final Message
    responses: list[Any]               # every Message, including paused turns
    records: list[CallRecord] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(b.text for b in self.response.content if getattr(b, "type", None) == "text")

    @property
    def cost_usd(self) -> float:
        return round(sum(r.cost_usd for r in self.records), 6)


def load_early() -> None:
    """Loading the AI library can take ten seconds or more on a busy computer. Do it at the start, in the background, and not while the first person waits for an answer."""
    def work():
        import anthropic  # noqa: F401
        anthropic.Anthropic     # its parts load when they are first used
    threading.Thread(target=work, name="load-ai", daemon=True).start()


def make_client(settings: Settings):
    if settings.llm_provider == "zerouter":
        from .zerouter import ROUTER_PRICES, RouterClient
        for model, (cost_in, cost_out) in ROUTER_PRICES.items():
            PRICES[model] = {"in": cost_in, "out": cost_out, "cache_write": cost_in, "cache_read": cost_in}
        if settings.zerouter_price_in is not None and settings.zerouter_price_out is not None:
            for model in {settings.model_filter, settings.model_writer}:
                PRICES[model] = {"in": settings.zerouter_price_in, "out": settings.zerouter_price_out,
                                 "cache_write": settings.zerouter_price_in,
                                 "cache_read": settings.zerouter_price_in}
        return RouterClient(api_key=settings.zerouter_api_key, base_url=settings.zerouter_api_base,
                            backup=settings.zerouter_backup)
    import anthropic
    if settings.llm_provider == "anthropic":
        return anthropic.Anthropic()
    if settings.llm_provider == "aws":
        return anthropic.AnthropicAWS()  # AWS_REGION + ANTHROPIC_AWS_WORKSPACE_ID from env
    if settings.llm_provider == "bedrock":
        return anthropic.AnthropicBedrockMantle(aws_region=settings.aws_region)
    raise ValueError(f"Unknown LLM_PROVIDER {settings.llm_provider!r}")


def _record(model: str, usage: Any) -> CallRecord:
    stu = getattr(usage, "server_tool_use", None)
    return CallRecord(
        model=model,
        input_tokens=getattr(usage, "input_tokens", 0) or 0,
        output_tokens=getattr(usage, "output_tokens", 0) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        web_searches=(getattr(stu, "web_search_requests", 0) or 0) if stu else 0,
    )


class LLM:
    def __init__(self, client: Any, settings: Settings):
        self.client = client
        self.settings = settings

    def model_id(self, model: str) -> str:
        return f"anthropic.{model}" if self.settings.llm_provider == "bedrock" else model

    def create(self, *, model: str, messages: list[dict], max_tokens: int = 16000,
               system: str | list | None = None, tools: list | None = None,
               output_config: dict | None = None, use_fallbacks: bool = False, on_text=None) -> CallResult:
        """One logical call. Resumes pause_turn, raises RefusalError on a refusal.

        use_fallbacks: server-side refusal fallback (`fallbacks: "default"`); applied only on the
        Claude API, the one provider where it is documented. Never for Haiku (it has none).
        on_text(words): called while the answer is being written, for somebody who is listening.
        """
        params: dict[str, Any] = {"model": self.model_id(model), "max_tokens": max_tokens,
                                  "messages": list(messages)}
        if system is not None:
            params["system"] = system
        if tools:
            params["tools"] = tools
        if output_config:
            params["output_config"] = output_config

        fallback = (use_fallbacks and self.settings.llm_provider == "anthropic"
                    and not model.startswith("claude-haiku"))
        if on_text and self.settings.llm_provider == "zerouter":
            send = lambda p: self.client.messages.create(on_text=on_text, **p)  # noqa: E731
        elif on_text:
            from .zerouter import stream_claude
            send = lambda p: stream_claude(self.client.beta.messages if fallback else self.client.messages,  # noqa: E731
                                           {**p, **({"betas": [FALLBACK_BETA], "fallbacks": "default"} if fallback else {})}, on_text)
        elif fallback:
            send = lambda p: self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **p)  # noqa: E731
        else:
            send = lambda p: self.client.messages.create(**p)  # noqa: E731

        responses = [send(params)]
        for _ in range(MAX_PAUSE_RESUMES):
            if responses[-1].stop_reason != "pause_turn":
                break
            params["messages"] = params["messages"] + [{"role": "assistant", "content": responses[-1].content}]
            responses.append(send(params))
        final = responses[-1]
        if final.stop_reason == "pause_turn":
            raise RuntimeError(f"{model}: turn still paused after {MAX_PAUSE_RESUMES} resumes")

        # The router may have answered with its backup model, which has its own price.
        routed = self.settings.llm_provider == "zerouter"
        records = [_record(r.model if routed and getattr(r, "model", None) in PRICES else model, r.usage) for r in responses]
        if final.stop_reason == "refusal":
            details = getattr(final, "stop_details", None)
            err = RefusalError(model, getattr(details, "category", None), getattr(details, "explanation", None))
            err.records = records  # type: ignore[attr-defined]  - still billable, log them
            raise err
        return CallResult(response=final, responses=responses, records=records)

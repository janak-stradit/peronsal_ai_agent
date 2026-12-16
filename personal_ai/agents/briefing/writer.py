"""Digest writing with Claude Sonnet 5.5, plus source validation (ground rule: sources, no invented links)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ...llm import LLM, CallRecord
from .prompts import NO_SEARCH_RULE, REPAIR_PROMPT, SEARCH_RULE, WRITER_SYSTEM

LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
URL = re.compile(r"https?://\S+")
MAX_WORDS = {"daily": 450, "weekly": 650}


@dataclass
class Draft:
    markdown: str
    sources: list[dict]                 # [{"title", "url"}] in order of first use
    records: list[CallRecord] = field(default_factory=list)
    problems_fixed: list[str] = field(default_factory=list)
    removed_bullets: int = 0


def word_count(markdown: str) -> int:
    text = LINK.sub(lambda m: m.group(1), markdown)
    return len(URL.sub("", text).split())


def search_result_urls(response) -> set[str]:
    """URLs Claude actually retrieved with web search, plus any cited URLs."""
    urls: set[str] = set()
    for block in response.content:
        btype = getattr(block, "type", None)
        if btype == "web_search_tool_result" and isinstance(getattr(block, "content", None), list):
            urls.update(r.url for r in block.content if getattr(r, "url", None))
        for cite in getattr(block, "citations", None) or []:
            if getattr(cite, "url", None):
                urls.add(cite.url)
    return urls


def validate(markdown: str, allowed_urls: set[str], max_words: int) -> list[str]:
    problems = []
    if not markdown.lstrip().startswith("# "):
        problems.append("The digest must start with the '# Market & Tech Digest' title line.")
    words = word_count(markdown)
    if words > max_words:
        problems.append(f"It has {words} words; the limit is {max_words}. Cut the least important bullets.")
    for line in markdown.splitlines():
        s = line.strip()
        if not s.startswith(("- ", "* ")):
            continue
        links = LINK.findall(s)
        if not links:
            problems.append(f"Bullet has no source link: {s[:90]}")
        bad = [u for _, u in links if u not in allowed_urls]
        if bad:
            problems.append(f"Bullet uses a URL that is not in the provided articles or search results: {bad[0][:120]}")
    return problems


def enforce(markdown: str, allowed_urls: set[str]) -> tuple[str, int]:
    """Last line of defence: drop bullets without a valid source, then drop empty sections."""
    kept, removed = [], 0
    for line in markdown.splitlines():
        s = line.strip()
        if s.startswith(("- ", "* ")):
            links = LINK.findall(s)
            if not links or any(u not in allowed_urls for _, u in links):
                removed += 1
                continue
        kept.append(line)
    out: list[str] = []
    for i, line in enumerate(kept):          # remove "## Section" headings left with no bullets
        if line.startswith("## "):
            nxt = next((l for l in kept[i + 1:] if l.strip()), "")
            if not nxt.strip().startswith(("- ", "* ")):
                continue
        out.append(line)
    return "\n".join(out).strip() + "\n", removed


def collect_sources(markdown: str, titles_by_url: dict[str, str]) -> list[dict]:
    seen, sources = set(), []
    for label, url in LINK.findall(markdown):
        if url not in seen:
            seen.add(url)
            sources.append({"title": titles_by_url.get(url, label), "url": url})
    return sources


def write_digest(llm: LLM, *, model: str, effort: str, profile: str, cadence: str, date_label: str,
                 articles: list[dict], watch_names: list[str], web_search: bool, max_searches: int) -> Draft:
    max_words = MAX_WORDS[cadence]
    days = 1 if cadence == "daily" else 7
    search_rule = SEARCH_RULE.format(max_uses=max_searches, days=days) if web_search and watch_names else NO_SEARCH_RULE
    system = WRITER_SYSTEM.format(cadence=cadence, profile=profile, date_label=date_label,
                                  max_words=max_words, search_rule=search_rule)
    tools = ([{"type": "web_search_20260318", "name": "web_search", "max_uses": max_searches}]
             if web_search and watch_names else None)
    payload = [{"title": a["title"], "source": a["source"], "url": a["url"],
                "published": a["published"], "label": a["label"], "relevance": a["relevance"],
                "why": a["why"], "summary": a["summary"][:500]} for a in articles]
    user = (f"Watchlist, competitors and prospects: {json.dumps(watch_names) if watch_names else 'none set'}\n\n"
            f"<articles>\n{json.dumps(payload, ensure_ascii=False)}\n</articles>\n\n"
            "Write the digest now.")
    messages = [{"role": "user", "content": user}]
    allowed = {a["url"] for a in articles}
    titles = {a["url"]: a["title"] for a in articles}
    output_config = {"effort": effort}

    result = llm.create(model=model, system=system, messages=messages, tools=tools,
                        output_config=output_config, max_tokens=16000, use_fallbacks=True)
    records = list(result.records)
    for r in result.responses:
        allowed |= search_result_urls(r)
    markdown = result.text.strip()
    problems = validate(markdown, allowed, max_words)
    fixed: list[str] = []

    if problems:  # one repair pass, appended to the same conversation (history stays append-only)
        fixed = problems
        history = messages + [{"role": "assistant", "content": r.content} for r in result.responses]
        history.append({"role": "user", "content": REPAIR_PROMPT.format(problems="\n".join(f"- {p}" for p in problems))})
        result = llm.create(model=model, system=system, messages=history, tools=tools,
                            output_config=output_config, max_tokens=16000, use_fallbacks=True)
        records += result.records
        for r in result.responses:
            allowed |= search_result_urls(r)
        markdown = result.text.strip()

    markdown, removed = enforce(markdown, allowed)
    return Draft(markdown=markdown, sources=collect_sources(markdown, titles), records=records,
                 problems_fixed=fixed, removed_bullets=removed)

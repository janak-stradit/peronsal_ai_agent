"""Relevance scoring with Claude Haiku 5.5 and structured outputs (cheap, high volume)."""
from __future__ import annotations

import json
from dataclasses import dataclass

from ...llm import LLM, CallRecord, RefusalError
from .prompts import SCORING_SYSTEM

BATCH_SIZE = 40


@dataclass
class Score:
    relevance: float
    label: str
    why: str


def _schema(labels: list[str]) -> dict:
    return {
        "type": "json_schema",
        "schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "i": {"type": "integer"},
                            "relevance": {"type": "number"},
                            "label": {"type": "string", "enum": labels + ["none"]},
                            "why": {"type": "string"},
                        },
                        "required": ["i", "relevance", "label", "why"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["items"],
            "additionalProperties": False,
        },
    }


def score_items(llm: LLM, *, model: str, profile: str, items: list[dict], labels: list[str]
                ) -> tuple[dict, list[CallRecord], list[str]]:
    """items: dicts with id, title, source, summary. Returns ({id: Score}, cost records, warnings)."""
    scores: dict = {}
    records: list[CallRecord] = []
    warnings: list[str] = []
    system = SCORING_SYSTEM.format(profile=profile)
    for start in range(0, len(items), BATCH_SIZE):
        batch = items[start:start + BATCH_SIZE]
        payload = [{"i": n, "title": it["title"], "source": it["source"], "summary": it["summary"][:400]}
                   for n, it in enumerate(batch)]
        prompt = (f"Allowed labels: {json.dumps(labels + ['none'])}\n\n<items>\n"
                  f"{json.dumps(payload, ensure_ascii=False)}\n</items>")
        try:
            result = llm.create(model=model, max_tokens=8000, system=system,
                                messages=[{"role": "user", "content": prompt}],
                                output_config={"effort": "low", "format": _schema(labels)})
        except RefusalError as exc:
            records += getattr(exc, "records", [])
            warnings.append(f"scoring batch {start // BATCH_SIZE + 1} declined: {exc}")
            continue
        records += result.records
        if result.response.stop_reason == "max_tokens":
            warnings.append(f"scoring batch {start // BATCH_SIZE + 1} truncated - skipped")
            continue
        for entry in json.loads(result.text)["items"]:
            n = entry["i"]
            if 0 <= n < len(batch):
                scores[batch[n]["id"]] = Score(
                    relevance=min(1.0, max(0.0, float(entry["relevance"]))),
                    label=entry["label"], why=entry["why"][:200])
    return scores, records, warnings

"""Small helpers shared by the use cases: settings errors and Markdown-safe text."""
from __future__ import annotations

import re

from ..agents.briefing.writer import LINK

URL_RE = re.compile(r"https?://\S+")


class SettingsError(ValueError):
    pass


def md_escape(text: str) -> str:
    """Brackets would break [title](url) links in the small Markdown renderer: use parentheses."""
    return (text or "").replace("[", "(").replace("]", ")").replace("*", "").replace("\n", " ")


def plain(text: str, limit: int) -> str:
    """LLM text made safe for Markdown: no links, no brackets, one line."""
    text = URL_RE.sub("", LINK.sub(lambda m: m.group(1), text or ""))
    return md_escape(re.sub(r"\s+", " ", text)).strip()[:limit]

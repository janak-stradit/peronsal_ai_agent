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


async def read_uploaded_text(upload, limit: int = 3000) -> str:
    """Extract plain text from an uploaded .txt, .md, .csv, .xlsx, .pptx, or .docx file."""
    if not (hasattr(upload, "read") and getattr(upload, "filename", "")):
        return ""
    raw = await upload.read()
    name = (upload.filename or "").lower()
    if name.endswith(".xlsx"):
        import io
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        rows = [" | ".join(str(c) for c in row if c is not None)
                for ws in wb.worksheets for row in ws.iter_rows(values_only=True) if any(row)]
        return "\n".join(rows).replace("\x00", "").strip()[:limit]
    if name.endswith((".pptx", ".docx")):
        import io
        import xml.etree.ElementTree as ET
        import zipfile
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            xml_names = sorted(
                n for n in zf.namelist()
                if (name.endswith(".pptx") and n.startswith("ppt/slides/slide") and n.endswith(".xml"))
                or (name.endswith(".docx") and n == "word/document.xml")
            )
            chunks = []
            for xn in xml_names:
                root = ET.fromstring(zf.read(xn))
                texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
                if texts:
                    chunks.append(" ".join(texts))
        return "\n".join(chunks).replace("\x00", "").strip()[:limit]
    if b"\x00" in raw:
        return ""
    return raw.decode("utf-8", errors="replace").replace("\x00", "").strip()[:limit]

"""A section result as a PDF: the same small Markdown subset the app and the emails use."""
from __future__ import annotations

import io
import os
import re
from datetime import datetime

from .delivery import _inline

_FONT, _BOLD = "Helvetica", "Helvetica-Bold"


def _fonts() -> tuple[str, str]:
    """A Unicode font when Windows has one (names, currency signs, curly quotes); else the built-in Helvetica."""
    global _FONT, _BOLD
    if _FONT != "Helvetica":
        return _FONT, _BOLD
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    folder = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for regular, bold, name in (("segoeui.ttf", "segoeuib.ttf", "SegoeUI"), ("arial.ttf", "arialbd.ttf", "Arial")):
        r, b = os.path.join(folder, regular), os.path.join(folder, bold)
        if os.path.exists(r) and os.path.exists(b):
            try:
                pdfmetrics.registerFont(TTFont(name, r))
                pdfmetrics.registerFont(TTFont(name + "-Bold", b))
                addMapping(name, 0, 0, name)
                addMapping(name, 1, 0, name + "-Bold")
                addMapping(name, 0, 1, name)
                addMapping(name, 1, 1, name + "-Bold")
                _FONT, _BOLD = name, name + "-Bold"
                break
            except Exception:  # a damaged font file: try the next one
                continue
    return _FONT, _BOLD


def _para_markup(text: str) -> str:
    """Markdown inline (links, bold, italics) as ReportLab paragraph markup. Text is already escaped by _inline."""
    html = _inline(text)
    html = (html.replace("<strong>", "<b>").replace("</strong>", "</b>")
                .replace("<em>", '<font color="#6b7280">').replace("</em>", "</font>"))
    return re.sub(r'<a href="([^"]+)">', r'<a href="\1" color="#4f46e5">', html)


def section_pdf(title: str, markdown: str, *, when: datetime | None = None, subtitle: str = "") -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    font, bold = _fonts()
    ink, muted, line = HexColor("#1f2937"), HexColor("#6b7280"), HexColor("#e5e7eb")
    body = ParagraphStyle("body", fontName=font, fontSize=10.5, leading=15, textColor=ink, spaceAfter=7)
    styles = {
        "meta": ParagraphStyle("meta", parent=body, fontSize=8.5, textColor=muted, spaceAfter=2),
        "title": ParagraphStyle("title", parent=body, fontName=bold, fontSize=19, leading=24, spaceAfter=4),
        "h1": ParagraphStyle("h1", parent=body, fontName=bold, fontSize=15, leading=20, spaceBefore=12, spaceAfter=6),
        "h2": ParagraphStyle("h2", parent=body, fontName=bold, fontSize=13, leading=18, spaceBefore=14, spaceAfter=6,
                             textColor=HexColor("#111827")),
        "h3": ParagraphStyle("h3", parent=body, fontName=bold, fontSize=11.5, leading=16, spaceBefore=10, spaceAfter=4),
        "li": ParagraphStyle("li", parent=body, spaceAfter=4),
    }

    story = []
    stamp = (when or datetime.now()).strftime("%d %b %Y, %H:%M")
    story.append(Paragraph(_para_markup(f"{subtitle + ' · ' if subtitle else ''}{stamp}").upper(), styles["meta"]))
    story.append(Paragraph(_para_markup(title), styles["title"]))
    story.append(HRFlowable(width="100%", thickness=1, color=line, spaceBefore=4, spaceAfter=8))

    bullets: list = []

    def flush():
        if bullets:
            story.append(ListFlowable([ListItem(b, leftIndent=12, value="circle") for b in bullets], bulletType="bullet",
                                      start="•", leftIndent=14, bulletFontSize=8, bulletColor=muted))
            story.append(Spacer(1, 4))
            bullets.clear()

    for raw in (markdown or "").splitlines():
        s = raw.strip()
        if s.startswith(("- ", "* ")):
            bullets.append(Paragraph(_para_markup(s[2:]), styles["li"]))
            continue
        flush()
        if not s:
            continue
        if s.startswith("### "):
            story.append(Paragraph(_para_markup(s[4:]), styles["h3"]))
        elif s.startswith("## "):
            story.append(Paragraph(_para_markup(s[3:]), styles["h2"]))
            story.append(HRFlowable(width="100%", thickness=1.5, color=HexColor("#eef2ff"), spaceBefore=0, spaceAfter=6))
        elif s.startswith("# "):
            story.append(Paragraph(_para_markup(s[2:]), styles["h1"]))
        else:
            story.append(Paragraph(_para_markup(s), body))
    flush()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(muted)
        canvas.drawString(18 * mm, 10 * mm, f"Personal AI · {title}"[:110])
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=18 * mm, title=title, author="Personal AI")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def pdf_filename(title: str, when: datetime | None) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60] or "report"
    return f"{slug}-{(when or datetime.now()):%Y-%m-%d}.pdf"

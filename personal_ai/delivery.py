"""Delivery gateway - the only component allowed to send. It sends only to the principal.

With SMTP configured (Gmail / Microsoft 365 app password, or Amazon SES SMTP credentials) the email
goes to DIGEST_TO. Otherwise the digest is written to the outbox folder as .md and .html.
"""
from __future__ import annotations

import html
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path

from .config import Settings
from .db import query_one

_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")


def _inline(text: str) -> str:
    out, last = [], 0
    for m in _LINK.finditer(text):
        out.append(html.escape(text[last:m.start()]))
        out.append(f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>')
        last = m.end()
    out.append(html.escape(text[last:]))
    s = "".join(out)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    return _ITAL.sub(r"<em>\1</em>", s)


def markdown_fragment(md: str) -> str:
    """Small Markdown subset as an HTML fragment: # / ## / ### headings, - bullets, paragraphs, links, bold, italics.
    All text is escaped; only http(s) links become anchors."""
    body, in_list = [], False
    for line in md.splitlines():
        s = line.strip()
        is_item = s.startswith(("- ", "* "))
        if in_list and not is_item:
            body.append("</ul>")
            in_list = False
        if not s:
            continue
        if is_item:
            if not in_list:
                body.append("<ul>")
                in_list = True
            body.append(f"<li>{_inline(s[2:])}</li>")
        elif s.startswith("### "):
            body.append(f"<h3>{_inline(s[4:])}</h3>")
        elif s.startswith("## "):
            body.append(f"<h2>{_inline(s[3:])}</h2>")
        elif s.startswith("# "):
            body.append(f"<h1>{_inline(s[2:])}</h1>")
        else:
            body.append(f"<p>{_inline(s)}</p>")
    if in_list:
        body.append("</ul>")
    return "".join(body)


def markdown_to_html(md: str, title: str) -> str:
    body = [markdown_fragment(md)]
    style = ("body{font-family:Segoe UI,Helvetica,Arial,sans-serif;max-width:720px;margin:auto;color:#1b1b1b;"
             "font-size:14px;line-height:1.45}h1{color:#14284B;font-size:20px;margin-bottom:4px}"
             "h2{color:#1F7A8C;font-size:15px;margin:14px 0 4px;border-bottom:1px solid #dde5ec}"
             "ul{padding-left:18px;margin:4px 0}li{margin:3px 0}a{color:#1F7A8C}")
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{style}</style></head><body>{''.join(body)}</body></html>")


def deliver_digest(conn, settings: Settings, *, digest_id, subject: str, markdown: str) -> dict:
    page = markdown_to_html(markdown, subject)
    if settings.smtp_configured:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, settings.digest_from, settings.digest_to
        msg.set_content(markdown)
        msg.add_alternative(page, subtype="html")
        smtp_cls = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        with smtp_cls(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
            if settings.smtp_port != 465:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
        channel, recipient, ref = "email", settings.digest_to, msg.get("Message-ID")
    else:
        out: Path = settings.outbox_dir
        out.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", subject).strip("_")
        (out / f"{stem}.md").write_text(markdown, encoding="utf-8")
        (out / f"{stem}.html").write_text(page, encoding="utf-8")
        channel, recipient, ref = "app", str(out / f"{stem}.html"), None

    row = query_one(conn, """
        INSERT INTO ops.deliveries (channel, recipient, subject, item_type, item_id,
                                    provider_message_id, status, sent_at)
        VALUES (%s, %s, %s, 'brief.digests', %s, %s, 'sent', now()) RETURNING id""",
                    (channel, recipient, subject, digest_id, ref))
    return {"delivery_id": row["id"], "channel": channel, "recipient": recipient}

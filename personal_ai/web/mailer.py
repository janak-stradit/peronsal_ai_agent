"""Account emails (verify email, reset password, invitation).

With SMTP configured they are sent; otherwise each one is written to outbox/mail/ as a .txt file,
so links can be opened during local development.
"""
from __future__ import annotations

import re
import smtplib
from datetime import datetime
from email.message import EmailMessage

from ..config import Settings


def send_mail(settings: Settings, *, to: str, subject: str, body: str, html: str | None = None) -> str:
    """Send a plain-text email, with an optional HTML version. Returns "email", or "outbox" without SMTP."""
    sender = settings.mail_from or settings.digest_from
    if settings.smtp_host and sender:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, sender, to
        msg.set_content(body)
        if html:
            msg.add_alternative(html, subtype="html")
        smtp_cls = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        with smtp_cls(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
            if settings.smtp_port != 465:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
        return "email"
    out = settings.outbox_dir / "mail"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M%S-%f}_{re.sub(r'[^A-Za-z0-9]+', '_', subject).strip('_')}"
    (out / f"{stem}.txt").write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
    if html:
        (out / f"{stem}.html").write_text(html, encoding="utf-8")
    return "outbox"


def verify_email(settings: Settings, *, to: str, name: str, link: str) -> dict:
    return {"to": to, "subject": "Confirm your email",
            "body": f"Hi {name},\n\nConfirm your email address for Personal AI:\n{link}\n\n"
                    f"The link works for 48 hours. If you did not sign up, ignore this email."}


def reset_password(settings: Settings, *, to: str, name: str, link: str) -> dict:
    return {"to": to, "subject": "Reset your password",
            "body": f"Hi {name},\n\nReset your Personal AI password here:\n{link}\n\n"
                    f"The link works for 1 hour and only once. If you did not ask for this, ignore this email."}


def invitation(settings: Settings, *, to: str, name: str, link: str) -> dict:
    return {"to": to, "subject": "Your Personal AI account",
            "body": f"Hi {name},\n\nAn account was created for you on Personal AI.\n"
                    f"Set your password here:\n{link}\n\nThe link works for 72 hours and only once."}

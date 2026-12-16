"""Password hashing and tokens - standard library only (scrypt), no compiled dependencies."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

# scrypt cost: n=2**15, r=8, p=1 uses ~32 MiB and ~50-100 ms per hash - slow for attackers, fine for logins.
_N, _R, _P, _DKLEN = 2 ** 15, 8, 1, 32
_MAXMEM = 64 * 1024 * 1024

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=_DKLEN)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, n, r, p, salt, expected = stored.split("$")
        if algo != "scrypt":
            return False
        expected_b = base64.b64decode(expected)
        dk = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r),
                            p=int(p), maxmem=_MAXMEM, dklen=len(expected_b))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected_b)


# A real hash of a random password: checked when the email is unknown, so a failed login takes
# the same time whether or not the account exists.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def password_problem(password: str, *, email: str = "") -> str | None:
    """Return why a new password is not acceptable, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters."
    if email and password.lower() == email.lower():
        return "Password must not be your email address."
    return None


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def valid_email(email: str) -> bool:
    return len(email) <= 254 and bool(EMAIL_RE.match(email))


def new_token() -> tuple[str, str]:
    """Return (raw token for the cookie or link, SHA-256 hex for the database)."""
    raw = secrets.token_urlsafe(32)
    return raw, token_hash(raw)


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

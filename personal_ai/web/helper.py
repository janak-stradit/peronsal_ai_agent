"""The assistant's name. It starts as NAME; each person can choose their own on the Account page, and only they see it."""
from __future__ import annotations

import unicodedata

from .services import ServiceError

NAME, MOST = "Golu", 24


def name_of(user: dict) -> str:
    return user.get("helper_name") or NAME


def clean(name: str | None) -> str:
    """Letters, digits, spaces and ' . - in any language, because the name is also told to the model. Empty = NAME again."""
    name = unicodedata.normalize("NFC", " ".join((name or "").split()))
    if len(name) > MOST:
        raise ServiceError(400, f"Choose a name of up to {MOST} letters.")
    if name and (not any(unicodedata.category(c)[0] == "L" for c in name)
                 or any(unicodedata.category(c)[0] not in "LMN" and c not in " '’.-\u200c\u200d" for c in name)):
        raise ServiceError(400, "Use only letters, numbers and spaces in my name.")
    return "" if name == NAME else name

"""Settings, from the environment (STRADIT_...) and .env.stradit. The personal app's .env is never read."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_user: str = "postgres"
    pg_password: str = "root"
    pg_database: str = "stradit_staff"
    port: int = 8100
    base_url: str = "http://127.0.0.1:8100"
    session_hours: int = 12
    timezone: str = "Asia/Kolkata"   # the company's
    cookie_secure: bool = False      # True behind HTTPS


def load(path: Path = ROOT / ".env.stradit") -> Settings:
    found = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, eq, value = line.strip().partition("=")
            if eq and not key.startswith("#"):
                found[key.strip()] = value.strip().strip("\"'")
    values = {}
    for name, field in Settings.__dataclass_fields__.items():
        raw = os.environ.get("STRADIT_" + name.upper(), found.get("STRADIT_" + name.upper(), ""))
        if raw:
            values[name] = raw.lower() in ("1", "true", "yes") if field.type == "bool" else int(raw) if field.type == "int" else raw
    return Settings(**values)

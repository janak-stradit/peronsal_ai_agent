"""Calls a chain of providers with caching, daily limits and fallback."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..db import as_json, execute, query_one
from .providers import ProviderError


class NoProviderAvailable(RuntimeError):
    pass


@dataclass
class FetchResult:
    provider: str
    provider_label: str
    data: dict
    from_cache: bool
    warnings: list[str] = field(default_factory=list)


def cache_key(provider: str, request: dict) -> str:
    raw = json.dumps(request, sort_keys=True, default=str)
    return f"{provider}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def daily_limit(provider) -> int:
    value = os.environ.get(f"PROVIDER_DAILY_LIMIT_{provider.name.upper()}")
    return int(value) if value and value.isdigit() else provider.daily_limit


def calls_today(conn, provider_name: str) -> int:
    row = query_one(conn, "SELECT calls FROM core.provider_usage WHERE provider = %s AND day = (now() AT TIME ZONE 'utc')::date",
                    (provider_name,))
    return row["calls"] if row else 0


def record_call(conn, provider_name: str, *, ok: bool) -> None:
    execute(conn, """
        INSERT INTO core.provider_usage (provider, day, calls, errors)
        VALUES (%s, (now() AT TIME ZONE 'utc')::date, 1, %s)
        ON CONFLICT (provider, day) DO UPDATE SET calls = core.provider_usage.calls + 1,
                                                  errors = core.provider_usage.errors + EXCLUDED.errors""",
            (provider_name, 0 if ok else 1))


def fetch(conn, providers: list, request: dict) -> FetchResult:
    if not providers:
        raise NoProviderAvailable("No data provider is configured for this use case.")
    warnings: list[str] = []
    for p in providers:
        key = cache_key(p.name, request)
        cached = query_one(conn, "SELECT payload FROM core.provider_cache WHERE cache_key = %s AND expires_at > now()",
                           (key,))
        if cached:
            return FetchResult(p.name, p.label, cached["payload"], True, warnings)
        if calls_today(conn, p.name) >= daily_limit(p):
            warnings.append(f"{p.label}: daily limit of {daily_limit(p)} calls reached")
            continue
        try:
            data = p.fetch(request)
        except ProviderError as e:
            record_call(conn, p.name, ok=False)
            warnings.append(f"{p.label}: {e}")
            continue
        record_call(conn, p.name, ok=True)
        empty = not (data.get("articles") or data.get("daily") or data.get("events"))
        if empty and p is not providers[-1]:
            warnings.append(f"{p.label}: no results")
            continue
        execute(conn, """
            INSERT INTO core.provider_cache (cache_key, provider, payload, expires_at)
            VALUES (%s, %s, %s::jsonb, %s)
            ON CONFLICT (cache_key) DO UPDATE SET payload = EXCLUDED.payload, fetched_at = now(),
                                                  expires_at = EXCLUDED.expires_at""",
                (key, p.name, as_json(data), datetime.now(timezone.utc) + timedelta(minutes=p.ttl_minutes)))
        return FetchResult(p.name, p.label, data, False, warnings)
    raise NoProviderAvailable("All providers failed: " + "; ".join(warnings))


def purge_cache(conn) -> None:
    execute(conn, "DELETE FROM core.provider_cache WHERE expires_at < now() - interval '1 day'")

"""Settings, read from environment variables (and an optional .env file in the project root)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines; existing environment variables win."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # Database
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_user: str = "postgres"
    pg_password: str = "root"
    pg_database: str = "personal_ai"

    # LLM provider: "anthropic" (Claude API, local dev), "aws" (Claude Platform on AWS),
    # "bedrock" (Amazon Bedrock - no web search tool, no server-side fallbacks),
    # or "zerouter" (third-party router - no web search tool, no server-side fallbacks).
    llm_provider: str = "anthropic"
    zerouter_api_key: str = ""
    zerouter_api_base: str = "https://api.zerouter.ai/v1"
    zerouter_model: str = ""
    zerouter_backup: str = ""                  # used in this order when the chosen model is refused or has no capacity
    zerouter_private: bool = False             # may what is on the desk (memory, promises, messages) go through it?
    zerouter_price_in: float | None = None     # USD per 1M input tokens, for the cost ledger
    zerouter_price_out: float | None = None    # USD per 1M output tokens
    aws_region: str = "us-east-1"
    model_filter: str = "claude-haiku-5-5"     # relevance scoring
    model_writer: str = "claude-sonnet-5-5"    # digest writing
    writer_effort: str = "low"                 # low | medium | high
    web_search: bool = True                    # watchlist gap-filling via web search
    web_search_max_uses: int = 8

    # Digest
    digest_max_items: int = 40                 # articles handed to the writer
    digest_min_relevance: float = 0.5
    principal_profile: str = ""                # optional override of the default reader profile

    # Delivery (SMTP works with Gmail, Microsoft 365 and Amazon SES SMTP)
    digest_to: str = ""
    digest_from: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    outbox_dir: Path = PROJECT_ROOT / "outbox"

    # Web app (login + admin)
    app_base_url: str = "http://127.0.0.1:8000"  # used in emailed links
    allow_signup: bool = True                    # False = invite-only (admin adds users)
    session_days: int = 7
    cookie_secure: bool = False                  # True behind HTTPS
    mail_from: str = ""                          # sender for account emails; falls back to digest_from

    # Sections (phase 2): data provider keys; providers without a key are skipped
    gnews_api_key: str = ""
    newsapi_key: str = ""
    weatherapi_key: str = ""
    ticketmaster_api_key: str = ""
    serpapi_api_key: str = ""
    youtube_api_key: str = ""                    # playing songs and videos in Talk, see sections/live_data.py
    alphavantage_api_key: str = ""               # share prices
    cricketdata_api_key: str = ""                # cricket scores
    tmdb_token: str = ""                         # films and where to watch them
    work_space_name: str = "Work"                # what a new person's work space is called
    voice_name: str = "en_US-kristin-medium"     # the assistant's voice, see web/voice.py
    voice_warm_up: bool = False                  # load it when the server starts
    mail_key: str = ""                           # locks the saved mail passwords; make one with: python -m personal_ai.cli mail-key
    google_client_id: str = ""                   # the Connect Google button, see desk/google.py. It needs mail_key too
    google_client_secret: str = ""
    microsoft_client_id: str = ""                # the Connect Outlook button, see desk/outlook.py. It needs mail_key too
    microsoft_client_secret: str = ""
    vapid_private_key: str = ""                  # notifications; make one with: python -m personal_ai.cli push-key
    scheduler_enabled: bool = True               # run due sections inside the web server

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.digest_to and self.digest_from)

    @property
    def web_search_available(self) -> bool:
        return self.web_search and self.llm_provider in {"anthropic", "aws"}


def _float(value: str | None) -> float | None:
    return float(value) if value not in (None, "") else None


def load_settings() -> Settings:
    from .zerouter import BACKUPS, DEFAULT_MODEL
    load_dotenv()
    e = os.environ.get
    provider = e("LLM_PROVIDER", "anthropic").lower()
    zr_model = e("ZEROUTER_LLM_MODEL") or DEFAULT_MODEL
    model_filter = e("MODEL_FILTER", "claude-haiku-5-5")
    model_writer = e("MODEL_WRITER", "claude-sonnet-5-5")
    if provider == "zerouter":  # one model for both jobs, unless another is named
        model_filter = zr_model if model_filter.startswith("claude-") else model_filter
        model_writer = zr_model if model_writer.startswith("claude-") else model_writer
    return Settings(
        pg_host=e("PGHOST", "localhost"),
        pg_port=int(e("PGPORT", "5432")),
        pg_user=e("PGUSER", "postgres"),
        pg_password=e("PGPASSWORD", "root"),
        pg_database=e("PGDATABASE", "personal_ai"),
        llm_provider=provider,
        zerouter_api_key=e("ZEROUTER_API_KEY", ""),
        zerouter_api_base=e("ZEROUTER_API_BASE") or "https://api.zerouter.ai/v1",
        zerouter_model=zr_model,
        zerouter_backup=e("ZEROUTER_BACKUP_MODEL") or BACKUPS,
        zerouter_private=_bool(e("ZEROUTER_PRIVATE"), False),
        zerouter_price_in=_float(e("ZEROUTER_PRICE_IN_PER_M")),
        zerouter_price_out=_float(e("ZEROUTER_PRICE_OUT_PER_M")),
        aws_region=e("AWS_REGION", "us-east-1"),
        model_filter=model_filter,
        model_writer=model_writer,
        writer_effort=e("WRITER_EFFORT", "low"),
        web_search=_bool(e("WEB_SEARCH"), True),
        web_search_max_uses=int(e("WEB_SEARCH_MAX_USES", "8")),
        digest_max_items=int(e("DIGEST_MAX_ITEMS", "40")),
        digest_min_relevance=float(e("DIGEST_MIN_RELEVANCE", "0.5")),
        principal_profile=e("PRINCIPAL_PROFILE", ""),
        digest_to=e("DIGEST_TO", ""),
        digest_from=e("DIGEST_FROM", ""),
        smtp_host=e("SMTP_HOST", ""),
        smtp_port=int(e("SMTP_PORT", "587")),
        smtp_user=e("SMTP_USER", ""),
        smtp_password=e("SMTP_PASSWORD", ""),
        outbox_dir=Path(e("OUTBOX_DIR", str(PROJECT_ROOT / "outbox"))),
        app_base_url=e("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        allow_signup=_bool(e("ALLOW_SIGNUP"), True),
        session_days=int(e("SESSION_DAYS", "7")),
        cookie_secure=_bool(e("COOKIE_SECURE"), False),
        mail_from=e("MAIL_FROM", ""),
        gnews_api_key=e("GNEWS_API_KEY", ""),
        newsapi_key=e("NEWSAPI_KEY", ""),
        weatherapi_key=e("WEATHERAPI_KEY", ""),
        ticketmaster_api_key=e("TICKETMASTER_API_KEY", ""),
        serpapi_api_key=e("SERPAPI_API_KEY", ""),
        youtube_api_key=e("YOUTUBE_API_KEY", ""),
        alphavantage_api_key=e("ALPHAVANTAGE_API_KEY", ""),
        cricketdata_api_key=e("CRICKETDATA_API_KEY", ""),
        tmdb_token=e("TMDB_TOKEN", ""),
        work_space_name=e("WORK_SPACE_NAME", "Work"),
        voice_name=e("VOICE_NAME") or "en_US-kristin-medium",
        voice_warm_up=_bool(e("VOICE_WARM_UP"), True),
        mail_key=e("MAIL_KEY", ""),
        google_client_id=e("GOOGLE_CLIENT_ID", ""),
        google_client_secret=e("GOOGLE_CLIENT_SECRET", ""),
        microsoft_client_id=e("MICROSOFT_CLIENT_ID", ""),
        microsoft_client_secret=e("MICROSOFT_CLIENT_SECRET", ""),
        vapid_private_key=e("VAPID_PRIVATE_KEY", ""),
        scheduler_enabled=_bool(e("SCHEDULER_ENABLED"), True),
    )

"""Application settings, read from environment variables (and an untracked .env for local development)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+psycopg://resolveai:resolveai_local_pw@localhost:5432/resolveai"
    database_pool_size: int = 10
    database_max_overflow: int = 10
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"

    jwt_secret: str = Field(min_length=32)
    jwt_issuer: str = "resolveai-api"
    jwt_audience: str = "resolveai-web"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 7
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    cors_origins: str = "http://localhost:5176"

    rate_limit_enabled: bool = True
    cache_enabled: bool = True
    search_cache_ttl_seconds: int = 300
    analytics_cache_ttl_seconds: int = 30
    log_level: str = "INFO"

    # NLP
    ml_enabled: bool = True
    retrieval_mode: Literal["semantic", "hybrid"] = "semantic"
    inference_concurrency: int = 2  # bounded pool for CPU-heavy encoding inside the API
    auto_assign: bool = True
    model_dir: Path = REPO_ROOT / "machine_learning" / "artifacts"

    # Attachments (private storage, signed short-lived URLs)
    attachment_dir: Path = REPO_ROOT / "storage" / "attachments"
    attachment_signing_secret: str = Field(min_length=32)
    attachment_max_bytes: int = 5 * 1024 * 1024
    attachment_url_ttl_seconds: int = 300

    report_dir: Path = REPO_ROOT / "storage" / "reports"
    report_ttl_hours: int = 24

    # Ticket policy
    reopen_window_days: int = 7
    auto_close_after_days: int = 7
    max_message_chars: int = 10_000
    timezone: str = "UTC"  # dashboards and day buckets are reported in UTC

    @field_validator("model_dir", "attachment_dir", "report_dir", mode="after")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]

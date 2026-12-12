from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALLOWED_ALPACA_PAPER_HOST = "paper-api.alpaca.markets"
DEFAULT_ALPACA_PAPER_BASE_URL = f"https://{ALLOWED_ALPACA_PAPER_HOST}"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["local", "test", "ci", "staging", "paper", "production"] = "local"
    broker_mode: Literal["fake", "alpaca"] = "fake"
    database_url: str = "postgresql+psycopg://app:local_dev@localhost:5432/cashflow"
    redis_url: str = "redis://localhost:6379/0"
    token_signing_key: str = Field(
        default="change-me-local-dev-secret-at-least-32-chars",
        min_length=16,
    )
    allowed_symbol: str = "SPY"
    reconcile_max_attempts: int = Field(default=5, ge=1, le=100)
    alpaca_paper_key_id: str = ""
    alpaca_paper_secret: str = ""
    alpaca_paper_base_url: str = DEFAULT_ALPACA_PAPER_BASE_URL
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_ttl_days: int = Field(default=30, ge=1, le=365)
    claim_ttl_seconds: int = Field(default=60, ge=5, le=3600)
    schedule_lookback_hours: int = Field(default=48, ge=1, le=168)

    @field_validator("allowed_symbol")
    @classmethod
    def _validate_allowed_symbol(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized or len(normalized) > 16 or not normalized.replace(".", "").isalnum():
            raise ValueError(
                "ALLOWED_SYMBOL must be a valid ticker symbol (1-16 alphanumeric chars)."
            )
        return normalized

    @field_validator("alpaca_paper_base_url")
    @classmethod
    def _validate_alpaca_paper_base_url(cls, value: str) -> str:
        raw = value.strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme != "https":
            raise ValueError("ALPACA_PAPER_BASE_URL must use https.")
        if parsed.hostname is None or parsed.hostname.lower() != ALLOWED_ALPACA_PAPER_HOST:
            raise ValueError(
                f"ALPACA_PAPER_BASE_URL must target '{ALLOWED_ALPACA_PAPER_HOST}' only; "
                "live trading hosts are strictly forbidden."
            )
        if parsed.port is not None and parsed.port != 443:
            raise ValueError("ALPACA_PAPER_BASE_URL must not use a non-standard port.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError(
                "ALPACA_PAPER_BASE_URL must not contain credentials, query, or fragment."
            )
        if parsed.path not in ("", "/"):
            raise ValueError("ALPACA_PAPER_BASE_URL must not include a custom path.")
        return DEFAULT_ALPACA_PAPER_BASE_URL

    @model_validator(mode="after")
    def _validate_cross_field_rules(self) -> Settings:
        if self.app_env not in ("local", "test", "ci") and len(self.token_signing_key) < 32:
            raise ValueError(
                "TOKEN_SIGNING_KEY must be at least 32 characters outside local/test/ci."
            )
        if self.broker_mode == "alpaca" and (
            not self.alpaca_paper_key_id.strip() or not self.alpaca_paper_secret.strip()
        ):
            raise ValueError(
                "ALPACA_PAPER_KEY_ID and ALPACA_PAPER_SECRET are required when BROKER_MODE=alpaca."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


def clear_settings_cache() -> None:
    """Clear the cached Settings instance (useful in tests)."""
    get_settings.cache_clear()

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings sourced only from environment or an explicitly selected file."""

    model_config = SettingsConfigDict(
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Telegram Work Bot"
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = (
        "postgresql+asyncpg://telegram_work_bot:telegram_work_bot_dev@localhost:5432/"
        "telegram_work_bot"
    )

    import_storage_root: Path = Path("/var/lib/telegram-work-bot/imports")
    photo_storage_root: Path = Path("/var/lib/telegram-work-bot/photos")
    work_report_backdate_days: int = Field(default=31, ge=0, le=3660)
    fact_import_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)
    fact_import_max_rows: int = Field(default=500, ge=1, le=500)
    fact_import_max_references: int = Field(default=10_000, ge=200, le=100_000)
    work_report_photo_max_bytes: int = Field(
        default=20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024
    )
    work_report_photo_max_pixels: int = Field(default=40_000_000, ge=1, le=200_000_000)

    log_level: str = "INFO"
    log_file: Path | None = None
    log_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    log_backup_count: int = Field(default=5, ge=1, le=100)

    bot_enabled: bool = False
    bot_token: SecretStr | None = None
    bot_health_host: str = "127.0.0.1"
    bot_health_port: int = Field(default=8081, ge=1, le=65535)

    access_requests_enabled: bool = False
    access_public_url: str = ""
    access_bot_username: str = Field(default="", pattern=r"^(?:[A-Za-z0-9_]{5,32})?$")

    session_cookie_name: str = Field(default="twb_session", pattern=r"^[A-Za-z0-9_-]+$")
    session_ttl_seconds: int = Field(default=8 * 60 * 60, ge=300, le=7 * 24 * 60 * 60)
    session_cookie_secure: bool = False
    session_touch_interval_seconds: int = Field(default=300, ge=30, le=3600)
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=300, ge=30, le=3600)
    password_min_length: int = Field(default=12, ge=12, le=128)

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("LOG_LEVEL must be CRITICAL, ERROR, WARNING, INFO, or DEBUG")
        return normalized

    @model_validator(mode="after")
    def require_secure_production_cookie(self) -> Self:
        if self.environment == "production" and not self.session_cookie_secure:
            raise ValueError("SESSION_COOKIE_SECURE must be true in production")
        if self.access_requests_enabled:
            url = urlsplit(self.access_public_url)
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.path not in ("", "/") or url.query or url.fragment
                    or not self.access_bot_username):
                raise ValueError("Access requests require an HTTPS origin and bot username")
            self.access_public_url = self.access_public_url.rstrip("/")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings, optionally loading an env file outside the repository."""

    env_file = os.getenv("ENV_FILE")
    return Settings(_env_file=env_file)

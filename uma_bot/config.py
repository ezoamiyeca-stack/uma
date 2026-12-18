"""Application configuration loaded strictly from environment variables (.env)."""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram Bot
    bot_token: str = Field(default="", alias="BOT_TOKEN")
    owner_ids_raw: str = Field(default="", alias="OWNER_IDS")

    # Security (never hardcoded in source)
    admin_passphrase: str = Field(default="", alias="ADMIN_PASSPHRASE")
    web_secret_key: str = Field(default="", alias="WEB_SECRET_KEY")
    admin_session_timeout_minutes: int = Field(default=60, alias="ADMIN_SESSION_TIMEOUT_MINUTES")

    # Database
    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/uma_shop.db",
        alias="DATABASE_URL",
    )

    # Store localization
    currency_symbol: str = Field(default="сум", alias="CURRENCY_SYMBOL")
    currency_code: str = Field(default="UZS", alias="CURRENCY_CODE")
    timezone: str = Field(default="UTC", alias="TIMEZONE")

    # Scheduler / Automation
    abandoned_cart_hours: int = Field(default=6, alias="ABANDONED_CART_HOURS")
    backup_interval_hours: int = Field(default=24, alias="BACKUP_INTERVAL_HOURS")
    backup_retention_days: int = Field(default=14, alias="BACKUP_RETENTION_DAYS")
    backup_dir: Path = Field(default=Path("./data/backups"), alias="BACKUP_DIR")
    media_dir: Path = Field(default=Path("./data/media"), alias="MEDIA_DIR")

    # Optional Web Admin Panel
    enable_web_admin: bool = Field(default=True, alias="ENABLE_WEB_ADMIN")
    web_admin_host: str = Field(default="127.0.0.1", alias="WEB_ADMIN_HOST")
    web_admin_port: int = Field(default=8080, alias="WEB_ADMIN_PORT")

    # Optional Webhook
    webhook_url: str = Field(default="", alias="WEBHOOK_URL")
    webhook_secret: str = Field(default="", alias="WEBHOOK_SECRET")

    # Logging
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, v: object) -> str:
        url = "" if v is None else str(v).strip()
        if url.startswith("postgres://"):
            return "postgresql+asyncpg://" + url[len("postgres://") :]
        if url.startswith("postgresql://") and "+asyncpg" not in url:
            return "postgresql+asyncpg://" + url[len("postgresql://") :]
        return url

    @model_validator(mode="after")
    def _apply_platform_port(self) -> "Settings":
        # Railway and cloud hosts inject PORT dynamically
        platform_port = os.getenv("PORT")
        if platform_port and platform_port.isdigit() and "WEB_ADMIN_PORT" not in os.environ:
            self.web_admin_port = int(platform_port)
        if os.getenv("RAILWAY_ENVIRONMENT") and "WEB_ADMIN_HOST" not in os.environ:
            self.web_admin_host = "0.0.0.0"
        return self

    @field_validator("owner_ids_raw", mode="before")
    @classmethod
    def _coerce_owner_ids_raw(cls, v: object) -> str:
        return "" if v is None else str(v)

    @property
    def owner_ids(self) -> List[int]:
        ids: List[int] = []
        for part in self.owner_ids_raw.split(","):
            part = part.strip()
            if part.isdigit():
                ids.append(int(part))
        return ids

    @property
    def effective_web_secret_key(self) -> str:
        # Ephemeral random key if not configured in .env (safe fallback, forces re-login after restart)
        if not self.web_secret_key:
            object.__setattr__(self, "web_secret_key", secrets.token_hex(32))
        return self.web_secret_key

    def ensure_directories(self) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        if self.database_url.startswith("sqlite"):
            # Extract file path after sqlite+aiosqlite:///
            prefix = ":///"
            if prefix in self.database_url:
                db_file = self.database_url.split(prefix, 1)[1]
                if db_file and db_file != ":memory:":
                    Path(db_file).parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings

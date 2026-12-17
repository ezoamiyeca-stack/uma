"""Pytest fixtures for isolated UMA Telegram Store testing."""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.db.init_db import initialize_database


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test_uma.db"
    settings = Settings(
        BOT_TOKEN="123456:TEST_TOKEN_DO_NOT_USE",
        OWNER_IDS="900001",
        ADMIN_PASSPHRASE="uma-secure-test-pass",
        WEB_SECRET_KEY="test-web-secret-key-for-ci-only",
        DATABASE_URL=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        CURRENCY_SYMBOL="₽",
        CURRENCY_CODE="RUB",
        BACKUP_DIR=tmp_path / "backups",
        MEDIA_DIR=tmp_path / "media",
        ABANDONED_CART_HOURS=2,
        ADMIN_SESSION_TIMEOUT_MINUTES=60,
    )
    settings.ensure_directories()
    return settings


@pytest_asyncio.fixture
async def db_manager(test_settings: Settings) -> DatabaseManager:
    mgr = DatabaseManager(test_settings.database_url)
    await initialize_database(mgr, owner_ids=test_settings.owner_ids)
    yield mgr
    await mgr.dispose()

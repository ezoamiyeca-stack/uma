"""Safe database backup & retention management service."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from uma_bot.config import Settings

logger = logging.getLogger(__name__)


def _sqlite_path_from_url(database_url: str) -> Path | None:
    if not database_url.startswith("sqlite"):
        return None
    prefix = ":///"
    if prefix not in database_url:
        return None
    raw = database_url.split(prefix, 1)[1]
    if not raw or raw == ":memory:":
        return None
    return Path(raw)


def _perform_sqlite_online_backup(src_path: Path, dst_path: Path) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src_path))
    dst_conn = sqlite3.connect(str(dst_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


async def create_database_backup(settings: Settings) -> Path:
    """Create a timestamped consistent database backup and prune expired backups."""
    settings.backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    sqlite_path = _sqlite_path_from_url(settings.database_url)
    if sqlite_path is not None:
        if not sqlite_path.exists():
            raise FileNotFoundError(f"Файл базы данных не найден: {sqlite_path}")
        backup_file = settings.backup_dir / f"uma_backup_{ts}.db"
        await asyncio.to_thread(_perform_sqlite_online_backup, sqlite_path, backup_file)
        prune_old_backups(settings.backup_dir, settings.backup_retention_days)
        logger.info("SQLite backup created: %s", backup_file)
        return backup_file

    raise RuntimeError(
        "Автоматический локальный дамп поддерживается для SQLite. "
        "Для PostgreSQL используйте pg_dump в cron/инфраструктуре."
    )


def prune_old_backups(backup_dir: Path, retention_days: int) -> int:
    if not backup_dir.exists() or retention_days <= 0:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    removed = 0
    for f in backup_dir.glob("uma_backup_*.db"):
        mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
        if mtime < cutoff:
            f.unlink(missing_ok=True)
            removed += 1
    return removed


def list_backups(backup_dir: Path) -> list[dict]:
    if not backup_dir.exists():
        return []
    files = sorted(backup_dir.glob("uma_backup_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    result = []
    for f in files:
        stat = f.stat()
        result.append(
            {
                "name": f.name,
                "path": str(f),
                "size_kb": round(stat.st_size / 1024, 1),
                "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime(
                    "%Y-%m-%d %H:%M UTC"
                ),
            }
        )
    return result

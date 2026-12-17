"""Background scheduler for abandoned cart reminders & automated database backups."""

from __future__ import annotations

import logging
from typing import Optional

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.services.backup_service import create_database_backup
from uma_bot.services.notification_service import process_abandoned_cart_reminders

logger = logging.getLogger(__name__)


def build_scheduler(
    bot: Optional[Bot],
    db_manager: DatabaseManager,
    settings: Settings,
) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=settings.timezone)

    if settings.abandoned_cart_hours > 0:
        async def _abandoned_cart_job() -> None:
            try:
                async with db_manager.session() as session:
                    count = await process_abandoned_cart_reminders(
                        bot, session, settings.abandoned_cart_hours
                    )
                    if count:
                        logger.info("Sent %d abandoned cart reminders.", count)
            except Exception:
                logger.exception("Error in abandoned cart reminder job")

        scheduler.add_job(_abandoned_cart_job, "interval", minutes=30, id="abandoned_cart_job")

    if settings.backup_interval_hours > 0 and settings.database_url.startswith("sqlite"):
        async def _backup_job() -> None:
            try:
                path = await create_database_backup(settings)
                logger.info("Scheduled DB backup created: %s", path)
            except Exception:
                logger.exception("Error in scheduled DB backup job")

        scheduler.add_job(
            _backup_job,
            "interval",
            hours=settings.backup_interval_hours,
            id="db_backup_job",
        )

    return scheduler

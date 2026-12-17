"""Main entrypoint for UMA Men's Fashion Telegram Bot + Scheduler + Optional Web Admin Panel."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from uma_bot.bot.handlers import register_all_routers
from uma_bot.bot.middlewares import DatabaseSessionMiddleware
from uma_bot.config import get_settings
from uma_bot.db.base import init_db_manager
from uma_bot.db.init_db import initialize_database
from uma_bot.logging_config import setup_logging
from uma_bot.scheduler import build_scheduler
from uma_bot.services.branding_service import ensure_welcome_banner
from uma_bot.web.app import create_web_app

logger = logging.getLogger("uma_bot.main")


async def _configure_bot_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Открыть магазин UMA"),
            BotCommand(command="admin", description="Панель администратора UMA"),
        ]
    )


async def run_application() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, log_file=Path("./logs/uma_bot.log"))

    # Initialize database (structural categories & configured owners only — zero fake products/prices)
    db_manager = init_db_manager(settings.database_url)
    await initialize_database(db_manager, owner_ids=settings.owner_ids)

    # Generate minimalist UMA brand banner
    ensure_welcome_banner(settings.media_dir / "brand")

    bot: Bot | None = None
    dp: Dispatcher | None = None

    if settings.bot_token:
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        dp = Dispatcher(storage=MemoryStorage())
        dp.update.middleware(DatabaseSessionMiddleware(db_manager, settings))
        register_all_routers(dp)
        await _configure_bot_commands(bot)
    else:
        logger.warning(
            "BOT_TOKEN is not configured in .env. Telegram polling will not start until BOT_TOKEN is set."
        )

    scheduler = build_scheduler(bot, db_manager, settings)
    scheduler.start()

    tasks: list[asyncio.Task] = []

    if settings.enable_web_admin:
        web_app = create_web_app(db_manager, settings, bot=bot)
        config = uvicorn.Config(
            web_app,
            host=settings.web_admin_host,
            port=settings.web_admin_port,
            log_level=settings.log_level.lower(),
        )
        server = uvicorn.Server(config)
        logger.info(
            "Starting UMA Web Admin Panel at http://%s:%s",
            settings.web_admin_host,
            settings.web_admin_port,
        )
        tasks.append(asyncio.create_task(server.serve(), name="uma_web_admin"))

    if bot is not None and dp is not None:
        logger.info("Starting UMA Men's Fashion Telegram Bot (polling)...")
        tasks.append(
            asyncio.create_task(
                dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()),
                name="uma_telegram_bot",
            )
        )

    if not tasks:
        logger.error("Neither BOT_TOKEN nor ENABLE_WEB_ADMIN is active. Configure .env and restart.")
        await db_manager.dispose()
        return

    try:
        await asyncio.gather(*tasks)
    finally:
        scheduler.shutdown(wait=False)
        if bot is not None:
            await bot.session.close()
        await db_manager.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(run_application())
    except KeyboardInterrupt:
        sys.exit(0)

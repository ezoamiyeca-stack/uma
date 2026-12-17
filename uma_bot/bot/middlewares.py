"""Aiogram middlewares: database session lifecycle, user tracking & settings injection."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import select

from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.db.models import User, utcnow
from uma_bot.services.store_service import SETTING_CURRENCY_SYMBOL, get_setting

logger = logging.getLogger(__name__)


class DatabaseSessionMiddleware(BaseMiddleware):
    """Provides a managed AsyncSession, upserts the Telegram User, and injects config."""

    def __init__(self, db_manager: DatabaseManager, settings: Settings) -> None:
        self.db_manager = db_manager
        self.settings = settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        async with self.db_manager.session() as session:
            data["session"] = session
            data["settings"] = self.settings
            data["db_manager"] = self.db_manager

            currency = await get_setting(
                session, SETTING_CURRENCY_SYMBOL, default=self.settings.currency_symbol
            )
            data["currency"] = currency or self.settings.currency_symbol

            tg_user = None
            if isinstance(event, Message) and event.from_user:
                tg_user = event.from_user
            elif isinstance(event, CallbackQuery) and event.from_user:
                tg_user = event.from_user
            elif "event_from_user" in data and data["event_from_user"]:
                tg_user = data["event_from_user"]

            if tg_user is not None and not tg_user.is_bot:
                user = await session.scalar(
                    select(User).where(User.telegram_id == tg_user.id)
                )
                if user is None:
                    user = User(
                        telegram_id=tg_user.id,
                        username=tg_user.username,
                        first_name=tg_user.first_name,
                        last_name=tg_user.last_name,
                    )
                    session.add(user)
                    await session.flush()
                else:
                    user.username = tg_user.username
                    if tg_user.first_name and not user.first_name:
                        user.first_name = tg_user.first_name
                    if tg_user.last_name and not user.last_name:
                        user.last_name = tg_user.last_name
                    user.last_active_at = utcnow()
                data["db_user"] = user

            return await handler(event, data)

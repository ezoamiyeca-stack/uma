"""Global error handler for graceful recovery on unexpected exceptions."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import ErrorEvent

from uma_bot.bot.keyboards.customer import back_to_main_kb

logger = logging.getLogger(__name__)
router = Router(name="errors")


@router.error()
async def global_error_handler(event: ErrorEvent) -> bool:
    logger.exception("Unhandled error while processing Telegram update: %s", event.exception)
    try:
        update = event.update
        if update.callback_query:
            await update.callback_query.answer(
                "Произошла временная ошибка. Пожалуйста, попробуйте ещё раз.",
                show_alert=True,
            )
        elif update.message:
            await update.message.answer(
                "⚠️ Произошла временная ошибка. Попробуйте повторить действие или вернуться в главное меню.",
                reply_markup=back_to_main_kb(),
            )
    except Exception:
        pass
    return True

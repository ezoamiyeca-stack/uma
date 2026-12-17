"""Delivery & Payment information page (strictly owner-configured data)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.customer import back_to_main_kb
from uma_bot.bot.utils.formatting import format_delivery_and_payment_info
from uma_bot.services.store_service import (
    get_all_settings,
    list_cities,
    list_delivery_methods,
    list_payment_methods,
)

router = Router(name="info")


@router.callback_query(F.data == "menu:delivery")
async def cb_delivery_info(
    callback: CallbackQuery,
    session: AsyncSession,
    currency: str,
) -> None:
    cities = await list_cities(session, only_active=True)
    deliv = await list_delivery_methods(session, only_active=True)
    pay = await list_payment_methods(session, only_active=True)
    settings_map = await get_all_settings(session)

    await render_text(
        callback,
        format_delivery_and_payment_info(cities, deliv, pay, settings_map, currency),
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()

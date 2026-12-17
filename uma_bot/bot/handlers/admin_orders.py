"""Admin Order Management handlers: list, filter, search by number, status updates with auto-notifications."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.admin_auth import ensure_admin
from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.admin import admin_order_detail_kb, admin_orders_menu_kb
from uma_bot.bot.states import AdminOrderStates
from uma_bot.bot.utils.formatting import format_order_details
from uma_bot.config import Settings
from uma_bot.db.models import ORDER_STATUS_LABELS
from uma_bot.services.notification_service import notify_customer_order_status
from uma_bot.services.order_service import (
    get_order_by_id,
    get_order_by_number,
    list_all_orders,
    update_order_status,
)

router = Router(name="admin_orders")


@router.callback_query(F.data == "adm:orders")
async def cb_admin_orders(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    orders = await list_all_orders(session, limit=20)
    await render_text(
        callback,
        f"📦 <b>УПРАВЛЕНИЕ ЗАКАЗАМИ UMA</b> ({len(orders)})\n━━━━━━━━━━━━━━━━━━\n"
        f"Выберите заказ или используйте поиск по номеру:",
        reply_markup=admin_orders_menu_kb(orders, currency),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:ord:filter:"))
async def cb_admin_orders_filter(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    status_val = callback.data.split(":")[3]
    status = None if status_val == "all" else status_val
    orders = await list_all_orders(session, status=status, limit=20)
    label = ORDER_STATUS_LABELS.get(status_val, "Все заказы")
    await render_text(
        callback,
        f"📦 <b>ЗАКАЗЫ — {label.upper()}</b> ({len(orders)})",
        reply_markup=admin_orders_menu_kb(orders, currency),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:ord:search")
async def cb_admin_order_search_start(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await state.set_state(AdminOrderStates.searching_by_number)
    await render_text(callback, "🔍 Введите номер заказа (например: <code>UMA-20261217-A1B2</code>):")
    await callback.answer()


@router.message(AdminOrderStates.searching_by_number)
async def msg_admin_order_search(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    num = (message.text or "").strip().lstrip("#")
    order = await get_order_by_number(session, num)
    await state.set_state(None)
    if order is None:
        await message.answer("⚠️ Заказ с таким номером не найден.")
        return
    await message.answer(
        format_order_details(order, currency, include_customer=True),
        parse_mode="HTML",
        reply_markup=admin_order_detail_kb(order),
    )


@router.callback_query(F.data.startswith("adm:ord:view:"))
async def cb_admin_order_view(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    order_id = int(callback.data.split(":")[3])
    order = await get_order_by_id(session, order_id)
    if order is None:
        await callback.answer("Заказ не найден.", show_alert=True)
        return
    await render_text(
        callback,
        format_order_details(order, currency, include_customer=True),
        reply_markup=admin_order_detail_kb(order),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:ord:set:"))
async def cb_admin_order_set_status(
    callback: CallbackQuery,
    bot: Bot,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    _, _, _, order_id_s, new_status = callback.data.split(":")
    try:
        order, changed = await update_order_status(session, int(order_id_s), new_status)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    if changed:
        await notify_customer_order_status(bot, order)

    await render_text(
        callback,
        format_order_details(order, currency, include_customer=True),
        reply_markup=admin_order_detail_kb(order),
    )
    label = ORDER_STATUS_LABELS.get(new_status, new_status)
    await callback.answer(f"Статус обновлён: {label}" if changed else "Статус уже установлен")

"""Customer 'My Orders' handlers: current orders, history & order details."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.customer import order_detail_kb, orders_list_kb, orders_tabs_kb
from uma_bot.bot.utils.formatting import format_order_details
from uma_bot.db.models import User
from uma_bot.services.order_service import get_order_by_id, list_user_orders

router = Router(name="orders")


@router.callback_query(F.data == "menu:orders")
async def cb_my_orders(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    active = await list_user_orders(session, db_user.id, active_only=True)
    history = await list_user_orders(session, db_user.id, active_only=False)
    await render_text(
        callback,
        "📦 <b>МОИ ЗАКАЗЫ — UMA</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Текущих заказов: <b>{len(active)}</b>\n"
        f"Завершённых / отменённых: <b>{len(history)}</b>\n\n"
        f"Выберите раздел:",
        reply_markup=orders_tabs_kb(len(active), len(history)),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ord:list:"))
async def cb_orders_list(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    currency: str,
) -> None:
    tab = callback.data.split(":")[2]
    active_only = tab == "active"
    orders = await list_user_orders(session, db_user.id, active_only=active_only)
    title = "📦 ТЕКУЩИЕ ЗАКАЗЫ" if active_only else "🕘 ПРЕДЫДУЩИЕ ЗАКАЗЫ"

    if not orders:
        body = "У вас пока нет заказов в этом разделе."
    else:
        body = "Нажмите на заказ, чтобы увидеть полный состав и статус:"

    await render_text(
        callback,
        f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━\n{body}",
        reply_markup=orders_list_kb(orders, tab, currency),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ord:view:"))
async def cb_order_view(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    currency: str,
) -> None:
    order_id = int(callback.data.split(":")[2])
    order = await get_order_by_id(session, order_id)
    if order is None or order.user_id != db_user.id:
        await callback.answer("Заказ не найден.", show_alert=True)
        return
    await render_text(
        callback,
        format_order_details(order, currency),
        reply_markup=order_detail_kb(order.order_number),
    )
    await callback.answer()

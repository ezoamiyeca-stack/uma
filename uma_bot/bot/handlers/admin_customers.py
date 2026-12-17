"""Admin Customers, Consent-Aware Broadcasts, Support Ticket Replies & Analytics handlers."""

from __future__ import annotations

from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.admin_auth import ensure_admin
from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.admin import (
    admin_customers_kb,
    admin_main_kb,
    admin_support_list_kb,
    admin_support_ticket_kb,
)
from uma_bot.bot.keyboards.customer import customer_ticket_kb
from uma_bot.bot.states import AdminBroadcastStates, AdminSupportReplyStates
from uma_bot.bot.utils.formatting import fmt_price, format_analytics_report, format_ticket_summary
from uma_bot.config import Settings
from uma_bot.db.models import ORDER_STATUS_LABELS, User
from uma_bot.services.analytics_service import build_analytics_report
from uma_bot.services.notification_service import send_marketing_broadcast
from uma_bot.services.order_service import list_user_orders
from uma_bot.services.support_service import close_ticket, get_ticket, list_tickets, reply_to_ticket

router = Router(name="admin_customers")


# ─── Customers & Purchase History ────────────────────────────────────────────

@router.callback_query(F.data == "adm:customers")
async def cb_admin_customers(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    users = list((await session.scalars(select(User).order_by(User.created_at.desc()).limit(25))).all())
    opted_in = int(
        (await session.scalar(select(func.count(User.id)).where(User.marketing_consent.is_(True)))) or 0
    )
    await render_text(
        callback,
        f"👥 <b>КЛИЕНТЫ UMA</b> (показано {len(users)} · согласие на рассылку: {opted_in})\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Выберите клиента для просмотра истории покупок или запустите рассылку:",
        reply_markup=admin_customers_kb(users),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:cust:view:"))
async def cb_admin_customer_view(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, currency: str
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    user_id = int(callback.data.split(":")[3])
    user = await session.get(User, user_id)
    if user is None:
        await callback.answer("Клиент не найден.", show_alert=True)
        return

    orders = await list_user_orders(session, user.id)
    total_spent = sum(o.total_amount for o in orders if o.status != "cancelled")
    consent_str = "✅ Согласен" if user.marketing_consent else "❌ Не подписан"

    lines = [
        f"👤 <b>КЛИЕНТ: {escape(user.display_name)}</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"Telegram ID: <code>{user.telegram_id}</code>",
        f"Username: @{escape(user.username)}" if user.username else "Username: —",
        f"Телефон: {escape(user.phone or '—')}",
        f"Рассылки: {consent_str}",
        f"Заказов: <b>{len(orders)}</b> · Сумма покупок: <b>{fmt_price(total_spent, currency)}</b>",
        "",
        "<b>История заказов:</b>",
    ]
    if orders:
        for o in orders[:10]:
            lbl = ORDER_STATUS_LABELS.get(o.status, o.status)
            lines.append(
                f"• #{escape(o.order_number)} ({o.created_at.strftime('%d.%m.%Y')}) — "
                f"{lbl} — <b>{fmt_price(o.total_amount, currency)}</b>"
            )
    else:
        lines.append("<i>Заказов пока нет.</i>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="◀️ К клиентам", callback_data="adm:customers")],
            [InlineKeyboardButton(text="🛡 Админ-панель", callback_data="adm:main")],
        ]
    )
    await render_text(callback, "\n".join(lines), reply_markup=kb)
    await callback.answer()


# ─── Consent-Aware Broadcasts ────────────────────────────────────────────────

@router.callback_query(F.data == "adm:broadcast")
async def cb_admin_broadcast_start(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    opted_in = int(
        (
            await session.scalar(
                select(func.count(User.id)).where(
                    User.marketing_consent.is_(True), User.is_blocked.is_(False)
                )
            )
        )
        or 0
    )
    await state.set_state(AdminBroadcastStates.choosing_category)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✨ Новая коллекция", callback_data="adm:bc:cat:new_collection")],
            [InlineKeyboardButton(text="🆕 Новинки", callback_data="adm:bc:cat:new_arrivals")],
            [InlineKeyboardButton(text="🏷 Скидки и акции", callback_data="adm:bc:cat:discounts")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:customers")],
        ]
    )
    await render_text(
        callback,
        f"📢 <b>РАССЫЛКА ПОКУПАТЕЛЯМ UMA</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Получателей с активным согласием: <b>{opted_in}</b>\n"
        f"<i>Каждое сообщение содержит кнопку мгновенной отписки.</i>\n\n"
        f"Выберите категорию уведомления:",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:bc:cat:"), AdminBroadcastStates.choosing_category)
async def cb_admin_broadcast_cat(callback: CallbackQuery, state: FSMContext) -> None:
    cat = callback.data.split(":")[3]
    await state.update_data(bc_cat=cat)
    await state.set_state(AdminBroadcastStates.entering_text)
    await render_text(callback, "✍️ Введите текст уведомления для покупателей:")
    await callback.answer()


@router.message(AdminBroadcastStates.entering_text)
async def msg_admin_broadcast_text(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    text = (message.text or "").strip()
    if len(text) < 3:
        await message.answer("⚠️ Текст слишком короткий.")
        return
    opted_in = int(
        (
            await session.scalar(
                select(func.count(User.id)).where(
                    User.marketing_consent.is_(True), User.is_blocked.is_(False)
                )
            )
        )
        or 0
    )
    await state.update_data(bc_text=text)
    await state.set_state(AdminBroadcastStates.confirming)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"✅ Отправить ({opted_in} получ.)", callback_data="adm:bc:send")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:customers")],
        ]
    )
    await message.answer(
        f"📢 <b>ПРЕДПРОСМОТР РАССЫЛКИ</b>\n━━━━━━━━━━━━━━━━━━\n{escape(text)}\n━━━━━━━━━━━━━━━━━━\n"
        f"Получателей с согласием: <b>{opted_in}</b>",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data == "adm:bc:send", AdminBroadcastStates.confirming)
async def cb_admin_broadcast_send(
    callback: CallbackQuery,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    data = await state.get_data()
    log = await send_marketing_broadcast(
        bot,
        session,
        admin_telegram_id=callback.from_user.id,
        category=data["bc_cat"],
        message_text=data["bc_text"],
    )
    await state.set_state(None)
    await render_text(
        callback,
        f"✅ <b>Рассылка завершена!</b>\n"
        f"Получателей с согласием: {log.recipients_count}\n"
        f"Доставлено: {log.sent_count} · Ошибок: {log.failed_count}",
        reply_markup=admin_main_kb(),
    )
    await callback.answer("Рассылка выполнена")


# ─── Support Tickets & Manager Replies ───────────────────────────────────────

@router.callback_query(F.data == "adm:support")
async def cb_admin_support(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    tickets = await list_tickets(session, limit=20)
    await render_text(
        callback,
        f"💬 <b>ОБРАЩЕНИЯ ПОДДЕРЖКИ UMA</b> ({len(tickets)})\n━━━━━━━━━━━━━━━━━━\n"
        f"🟢 Открыто · 🟡 Отвечено · ⚪ Закрыто",
        reply_markup=admin_support_list_kb(tickets),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:sup:view:"))
async def cb_admin_support_view(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    ticket_id = int(callback.data.split(":")[3])
    ticket = await get_ticket(session, ticket_id)
    if ticket is None:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return
    await render_text(
        callback,
        format_ticket_summary(ticket),
        reply_markup=admin_support_ticket_kb(ticket.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:sup:reply:"))
async def cb_admin_support_reply_start(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    ticket_id = int(callback.data.split(":")[3])
    await state.set_state(AdminSupportReplyStates.waiting_for_reply)
    await state.update_data(adm_reply_ticket_id=ticket_id)
    await render_text(callback, "✍️ Введите ответ клиенту (он будет доставлен ему через бота):")
    await callback.answer()


@router.message(AdminSupportReplyStates.waiting_for_reply)
async def msg_admin_support_reply(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("⚠️ Ответ не может быть пустым.")
        return

    data = await state.get_data()
    ticket_id = int(data["adm_reply_ticket_id"])
    ticket = await reply_to_ticket(
        session,
        ticket_id=ticket_id,
        sender_role="admin",
        sender_telegram_id=message.from_user.id if message.from_user else 0,
        text=text,
    )
    await state.set_state(None)

    if ticket.user:
        try:
            await bot.send_message(
                ticket.user.telegram_id,
                f"💬 <b>ОТВЕТ МЕНЕДЖЕРА UMA (#{escape(ticket.ticket_number)})</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n{escape(text)}",
                parse_mode="HTML",
                reply_markup=customer_ticket_kb(ticket.id),
            )
        except Exception:
            pass

    await message.answer(
        f"✅ Ответ отправлен клиенту по обращению #{escape(ticket.ticket_number)}.",
        parse_mode="HTML",
        reply_markup=admin_support_ticket_kb(ticket.id),
    )


@router.callback_query(F.data.startswith("adm:sup:close:"))
async def cb_admin_support_close(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    ticket_id = int(callback.data.split(":")[3])
    await close_ticket(session, ticket_id)
    await cb_admin_support(callback, session, settings)


# ─── Analytics ───────────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:analytics")
async def cb_admin_analytics(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, currency: str
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    report = await build_analytics_report(session)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Обновить отчёт", callback_data="adm:analytics")],
            [InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main")],
        ]
    )
    await render_text(callback, format_analytics_report(report, currency), reply_markup=kb)
    await callback.answer()

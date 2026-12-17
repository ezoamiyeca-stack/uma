"""CONTACT US / Customer Support handlers with bidirectional manager relay."""

from __future__ import annotations

from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.customer import back_to_main_kb, customer_ticket_kb, support_menu_kb
from uma_bot.bot.states import SupportStates
from uma_bot.bot.utils.formatting import format_ticket_summary
from uma_bot.db.models import SUPPORT_TOPIC_LABELS, SupportTopic, User
from uma_bot.services.catalog_service import get_product
from uma_bot.services.security import list_active_admins
from uma_bot.services.store_service import (
    SETTING_SOCIAL_LINKS,
    SETTING_STORE_CONTACTS,
    SETTING_WORKING_HOURS,
    get_all_settings,
)
from uma_bot.services.support_service import create_ticket, get_ticket, list_tickets, reply_to_ticket

router = Router(name="support")


async def _notify_admins_support_message(
    bot: Bot,
    session: AsyncSession,
    ticket_id: int,
    ticket_number: str,
    topic: str,
    user: User,
    text: str,
) -> None:
    admins = await list_active_admins(session)
    topic_label = SUPPORT_TOPIC_LABELS.get(topic, topic)
    admin_msg = (
        f"💬 <b>ОБРАЩЕНИЕ В ПОДДЕРЖКУ #{escape(ticket_number)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Тема: <b>{escape(topic_label)}</b>\n"
        f"Клиент: {escape(user.display_name)} (ID: <code>{user.telegram_id}</code>)\n\n"
        f"{escape(text)}"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✍️ Ответить клиенту",
                    callback_data=f"adm:sup:reply:{ticket_id}",
                ),
                InlineKeyboardButton(
                    text="📋 Открыть диалог",
                    callback_data=f"adm:sup:view:{ticket_id}",
                ),
            ]
        ]
    )
    for admin in admins:
        try:
            await bot.send_message(admin.telegram_id, admin_msg, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


@router.callback_query(F.data == "menu:support")
async def cb_support_menu(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
) -> None:
    await state.set_state(None)
    settings_map = await get_all_settings(session)
    tickets = await list_tickets(session, user_id=db_user.id, limit=5)

    lines = [
        "💬 <b>CONTACT US — ПОДДЕРЖКА UMA</b>",
        "━━━━━━━━━━━━━━━━━━",
        "Выберите тему обращения — наш консультант ответит вам прямо здесь в боте.",
    ]
    contacts = settings_map.get(SETTING_STORE_CONTACTS, "").strip()
    hours = settings_map.get(SETTING_WORKING_HOURS, "").strip()
    socials = settings_map.get(SETTING_SOCIAL_LINKS, "").strip()
    if contacts or hours or socials:
        lines.append("")
        if contacts:
            lines.append(f"📞 <b>Контакты:</b>\n{escape(contacts)}")
        if hours:
            lines.append(f"🕒 <b>Режим работы:</b> {escape(hours)}")
        if socials:
            lines.append(f"🌐 <b>Социальные сети:</b>\n{escape(socials)}")

    await render_text(callback, "\n".join(lines), reply_markup=support_menu_kb(tickets))
    await callback.answer()


@router.callback_query(F.data.startswith("sup:topic:"))
async def cb_support_topic(callback: CallbackQuery, state: FSMContext) -> None:
    topic = callback.data.split(":")[2]
    topic_label = SUPPORT_TOPIC_LABELS.get(topic, "Обращение")
    prompts = {
        SupportTopic.SIZE_HELP.value: (
            "Напишите ваши параметры (рост, вес, обхват груди/талии) и интересующую модель — "
            "консультант UMA подберёт идеальный размер:"
        ),
        SupportTopic.ORDER_STATUS.value: "Напишите номер заказа (например, UMA-...) и ваш вопрос:",
        SupportTopic.PRODUCT.value: "Напишите название или артикул товара и ваш вопрос:",
        SupportTopic.MANAGER.value: "Напишите сообщение для менеджера UMA:",
        SupportTopic.QUESTION.value: "Напишите ваш вопрос:",
    }
    await state.set_state(SupportStates.waiting_for_message)
    await state.update_data(sup_topic=topic, sup_product_id=None, sup_order_number=None)
    await render_text(
        callback,
        f"💬 <b>{escape(topic_label.upper())}</b>\n━━━━━━━━━━━━━━━━━━\n{prompts.get(topic, 'Напишите ваш вопрос:')}",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sup:product:"))
async def cb_support_about_product(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    product_id = int(callback.data.split(":")[2])
    product = await get_product(session, product_id)
    prod_name = f"{product.name} ({product.sku})" if product else f"#{product_id}"
    await state.set_state(SupportStates.waiting_for_message)
    await state.update_data(
        sup_topic=SupportTopic.PRODUCT.value,
        sup_product_id=product_id,
        sup_order_number=None,
    )
    await render_text(
        callback,
        f"👕 <b>ВОПРОС О ТОВАРЕ</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Товар: <b>{escape(prod_name)}</b>\n\n"
        f"Напишите ваш вопрос — менеджер UMA ответит в ближайшее время:",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sup:order:"))
async def cb_support_about_order(callback: CallbackQuery, state: FSMContext) -> None:
    order_number = callback.data.split(":")[2]
    await state.set_state(SupportStates.waiting_for_message)
    await state.update_data(
        sup_topic=SupportTopic.ORDER_STATUS.value,
        sup_product_id=None,
        sup_order_number=order_number,
    )
    await render_text(
        callback,
        f"📦 <b>ВОПРОС ПО ЗАКАЗУ #{escape(order_number)}</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Напишите ваш вопрос по этому заказу:",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()


@router.message(SupportStates.waiting_for_message)
async def msg_support_create(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Пожалуйста, введите текстовое сообщение.")
        return

    data = await state.get_data()
    ticket = await create_ticket(
        session,
        user_id=db_user.id,
        sender_telegram_id=db_user.telegram_id,
        topic=data.get("sup_topic", SupportTopic.QUESTION.value),
        text=text,
        related_product_id=data.get("sup_product_id"),
        related_order_number=data.get("sup_order_number"),
    )
    await state.set_state(None)

    await _notify_admins_support_message(
        bot, session, ticket.id, ticket.ticket_number, ticket.topic, db_user, text
    )

    await message.answer(
        f"✅ <b>Обращение #{escape(ticket.ticket_number)} принято!</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Менеджер UMA получил ваше сообщение и ответит вам прямо здесь в боте.",
        parse_mode="HTML",
        reply_markup=customer_ticket_kb(ticket.id),
    )


@router.callback_query(F.data.startswith("sup:view:"))
async def cb_support_view_ticket(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    ticket_id = int(callback.data.split(":")[2])
    ticket = await get_ticket(session, ticket_id)
    if ticket is None or ticket.user_id != db_user.id:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return
    await render_text(callback, format_ticket_summary(ticket), reply_markup=customer_ticket_kb(ticket.id))
    await callback.answer()


@router.callback_query(F.data.startswith("sup:reply:"))
async def cb_support_customer_reply_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    ticket_id = int(callback.data.split(":")[2])
    await state.set_state(SupportStates.waiting_for_reply)
    await state.update_data(sup_reply_ticket_id=ticket_id)
    await render_text(
        callback,
        "✍️ Напишите дополнительное сообщение по вашему обращению:",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()


@router.message(SupportStates.waiting_for_reply)
async def msg_support_customer_reply(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Введите текстовое сообщение.")
        return

    data = await state.get_data()
    ticket_id = int(data["sup_reply_ticket_id"])
    ticket = await reply_to_ticket(
        session,
        ticket_id=ticket_id,
        sender_role="customer",
        sender_telegram_id=db_user.telegram_id,
        text=text,
    )
    await state.set_state(None)

    await _notify_admins_support_message(
        bot, session, ticket.id, ticket.ticket_number, ticket.topic, db_user, text
    )
    await message.answer(
        f"✅ Сообщение добавлено в обращение #{escape(ticket.ticket_number)}.",
        parse_mode="HTML",
        reply_markup=customer_ticket_kb(ticket.id),
    )

"""Notification dispatch service: order alerts, back-in-stock, consent-aware broadcasts & abandoned carts."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from uma_bot.db.models import (
    ORDER_STATUS_EMOJI,
    ORDER_STATUS_LABELS,
    BroadcastLog,
    CartItem,
    Order,
    Product,
    ProductVariant,
    User,
    utcnow,
)
from uma_bot.services.security import list_active_admins

logger = logging.getLogger(__name__)


async def _safe_send(
    bot: Optional[Bot],
    chat_id: int,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> bool:
    if bot is None:
        return False
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
        return True
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning("Failed to deliver message to %s: %s", chat_id, exc)
        return False
    except Exception as exc:
        logger.exception("Unexpected error delivering message to %s: %s", chat_id, exc)
        return False


async def notify_admins_new_order(
    bot: Optional[Bot],
    session: AsyncSession,
    order: Order,
    currency: str,
) -> int:
    admins = await list_active_admins(session)
    items_text = "\n".join(
        f"  • {item.product_name} ({item.size} / {item.color}) × {item.quantity}"
        for item in order.items
    )
    text = (
        f"🆕 <b>НОВЫЙ ЗАКАЗ #{order.order_number}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 Покупатель: {order.customer_name}\n"
        f"📞 Телефон: {order.customer_phone}\n"
        f"🏙 Город: {order.city_name}\n"
        f"📍 Адрес: {order.delivery_address}\n"
        f"🚚 Доставка: {order.delivery_method_name}\n"
        f"💳 Оплата: {order.payment_method_name}\n\n"
        f"<b>Товары:</b>\n{items_text}\n\n"
        f"💰 <b>Итого: {order.total_amount:,.0f} {currency}</b>"
    ).replace(",", " ")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить заказ",
                    callback_data=f"adm:ord:set:{order.id}:confirmed",
                ),
                InlineKeyboardButton(
                    text="📋 Открыть заказ",
                    callback_data=f"adm:ord:view:{order.id}",
                ),
            ]
        ]
    )

    sent = 0
    for admin in admins:
        if await _safe_send(bot, admin.telegram_id, text, reply_markup=kb):
            sent += 1
    return sent


async def notify_customer_order_status(
    bot: Optional[Bot],
    order: Order,
) -> bool:
    if order.user is None:
        return False
    label = ORDER_STATUS_LABELS.get(order.status, order.status)
    emoji = ORDER_STATUS_EMOJI.get(order.status, "📦")
    text = (
        f"{emoji} <b>ОБНОВЛЕНИЕ СТАТУСА ЗАКАЗА</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Заказ: <b>#{order.order_number}</b>\n"
        f"Новый статус: <b>{label}</b>\n\n"
        f"UMA — STYLE IS A STATEMENT."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📦 Посмотреть заказ", callback_data=f"ord:view:{order.id}")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )
    return await _safe_send(bot, order.user.telegram_id, text, reply_markup=kb)


async def notify_back_in_stock(
    bot: Optional[Bot],
    telegram_ids: list[int],
    product: Product,
    variant: ProductVariant,
    currency: str,
) -> int:
    if not telegram_ids:
        return 0
    price_str = f"{product.effective_price:,.0f} {currency}".replace(",", " ")
    text = (
        f"🔔 <b>ТОВАР СНОВА В НАЛИЧИИ — UMA</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>{product.name}</b>\n"
        f"Размер: <b>{variant.size}</b> | Цвет: <b>{variant.color}</b>\n"
        f"Цена: <b>{price_str}</b>\n\n"
        f"Количество ограничено."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛍 Открыть товар", callback_data=f"prod:view:{product.id}")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )
    sent = 0
    for tg_id in telegram_ids:
        if await _safe_send(bot, tg_id, text, reply_markup=kb):
            sent += 1
        await asyncio.sleep(0.05)
    return sent


async def send_marketing_broadcast(
    bot: Optional[Bot],
    session: AsyncSession,
    *,
    admin_telegram_id: int,
    category: str,
    message_text: str,
) -> BroadcastLog:
    """Send promotional notification ONLY to users with marketing_consent=True.

    Includes a one-click Unsubscribe button in every message.
    """
    users = list(
        (
            await session.scalars(
                select(User).where(User.marketing_consent.is_(True), User.is_blocked.is_(False))
            )
        ).all()
    )

    category_headers = {
        "new_collection": "✨ НОВАЯ КОЛЛЕКЦИЯ UMA",
        "new_arrivals": "🆕 НОВИНКИ UMA",
        "discounts": "🏷 СПЕЦИАЛЬНОЕ ПРЕДЛОЖЕНИЕ UMA",
        "general": "📢 UMA — НОВОСТИ БРЕНДА",
    }
    header = category_headers.get(category, "📢 UMA")
    full_text = (
        f"<b>{header}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{message_text}\n\n"
        f"<i>UMA — STYLE IS A STATEMENT.</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛍 Открыть каталог", callback_data="menu:catalog")],
            [InlineKeyboardButton(text="🔕 Отписаться от рассылки", callback_data="notif:unsub")],
        ]
    )

    sent = 0
    failed = 0
    for user in users:
        ok = await _safe_send(bot, user.telegram_id, full_text, reply_markup=kb)
        if ok:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)

    log = BroadcastLog(
        admin_telegram_id=admin_telegram_id,
        category=category,
        message_text=message_text,
        recipients_count=len(users),
        sent_count=sent,
        failed_count=failed,
    )
    session.add(log)
    await session.flush()
    return log


async def process_abandoned_cart_reminders(
    bot: Optional[Bot],
    session: AsyncSession,
    delay_hours: int,
) -> int:
    """Find users with stale carts (>= delay_hours) not yet reminded and send a gentle reminder."""
    if delay_hours <= 0:
        return 0
    cutoff = utcnow() - timedelta(hours=delay_hours)
    stale_items = list(
        (
            await session.scalars(
                select(CartItem)
                .options(selectinload(CartItem.user))
                .where(
                    CartItem.updated_at <= cutoff,
                    CartItem.reminder_sent_at.is_(None),
                )
            )
        ).all()
    )

    by_user: dict[int, list[CartItem]] = {}
    for item in stale_items:
        if item.user and not item.user.is_blocked:
            by_user.setdefault(item.user.telegram_id, []).append(item)

    reminded = 0
    now = utcnow()
    for tg_id, items in by_user.items():
        total_qty = sum(i.quantity for i in items)
        text = (
            f"🛒 <b>ВАША КОРЗИНА UMA ЖДЁТ ВАС</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"В корзине оставлено товаров: <b>{total_qty}</b>.\n"
            f"Завершите оформление, пока выбранные размеры есть в наличии.\n\n"
            f"UMA — STYLE IS A STATEMENT."
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🛒 Перейти в корзину", callback_data="menu:cart")],
                [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
            ]
        )
        ok = await _safe_send(bot, tg_id, text, reply_markup=kb)
        for item in items:
            item.reminder_sent_at = now
        if ok:
            reminded += 1
    await session.flush()
    return reminded

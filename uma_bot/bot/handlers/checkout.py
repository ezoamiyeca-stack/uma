"""8-step Checkout flow (Cart & Buy Now) with idempotency and atomic stock reservation."""

from __future__ import annotations

import secrets
from decimal import Decimal
from html import escape
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.catalog import _resolve_selected_variant
from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.customer import (
    back_to_main_kb,
    checkout_cancel_kb,
    checkout_cities_kb,
    checkout_confirm_kb,
    checkout_delivery_kb,
    checkout_payment_kb,
    checkout_step1_kb,
    order_detail_kb,
    phone_share_reply_kb,
)
from uma_bot.bot.states import CheckoutStates
from uma_bot.bot.utils.formatting import fmt_price, format_order_details
from uma_bot.bot.utils.validators import validate_address, validate_full_name, validate_phone
from uma_bot.db.models import DeliveryCity, DeliveryMethod, PaymentMethod, User
from uma_bot.services.cart_service import get_cart_summary
from uma_bot.services.catalog_service import get_product, get_variant
from uma_bot.services.notification_service import notify_admins_new_order
from uma_bot.services.order_service import (
    CheckoutItemRequest,
    calculate_delivery_fee,
    create_order_idempotent,
)
from uma_bot.services.promo_service import validate_promo_code
from uma_bot.services.store_service import (
    get_checkout_readiness_issues,
    list_cities,
    list_delivery_methods,
    list_payment_methods,
)

router = Router(name="checkout")


async def _build_checkout_items_summary(
    session: AsyncSession,
    user_id: int,
    direct_variant_id: Optional[int],
    promo_code: Optional[str],
    currency: str,
) -> tuple[str, Decimal, Decimal, Optional[str], bool]:
    """Return (text, subtotal, discount, valid_promo_code, has_error)."""
    if direct_variant_id is not None:
        variant = await get_variant(session, direct_variant_id)
        if variant is None or variant.product is None or variant.stock <= 0 or not variant.product.is_visible:
            return "⚠️ Выбранный товар больше недоступен.", Decimal("0"), Decimal("0"), None, True
        product = variant.product
        subtotal = product.effective_price
        lines_text = (
            f"1. <b>{escape(product.name)}</b> (<code>{escape(product.sku)}</code>)\n"
            f"   {escape(variant.size)} · {escape(variant.color)} × 1 = <b>{fmt_price(subtotal, currency)}</b>"
        )
    else:
        summary = await get_cart_summary(session, user_id, promo_code=promo_code)
        if not summary.lines:
            return "⚠️ Корзина пуста.", Decimal("0"), Decimal("0"), None, True
        if summary.has_unavailable_items:
            return (
                "⚠️ В корзине есть товары, которых нет в наличии. Обновите корзину перед оформлением.",
                Decimal("0"),
                Decimal("0"),
                None,
                True,
            )
        subtotal = summary.subtotal
        lines_text = "\n".join(
            f"{idx}. <b>{escape(l.product_name)}</b> (<code>{escape(l.sku)}</code>)\n"
            f"   {escape(l.size)} · {escape(l.color)} × {l.quantity} = <b>{fmt_price(l.line_total, currency)}</b>"
            for idx, l in enumerate(summary.lines, start=1)
        )

    discount = Decimal("0.00")
    valid_promo = None
    promo_line = ""
    if promo_code:
        res = await validate_promo_code(session, promo_code, user_id, subtotal)
        if res.valid and res.promo:
            discount = res.discount_amount
            valid_promo = res.promo.code
            promo_line = f"\nПромокод <code>{escape(valid_promo)}</code>: <b>-{fmt_price(discount, currency)}</b>"
        else:
            promo_line = f"\n⚠️ Промокод: <i>{escape(res.error or 'недействителен')}</i>"

    after_disc = max(Decimal("0.00"), subtotal - discount)
    text = (
        f"🧾 <b>ШАГ 1 ИЗ 8 — ПРОВЕРКА ЗАКАЗА</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{lines_text}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Сумма товаров: <b>{fmt_price(subtotal, currency)}</b>"
        f"{promo_line}\n"
        f"<b>К оплате (без доставки): {fmt_price(after_disc, currency)}</b>"
    )
    return text, subtotal, discount, valid_promo, False


async def _start_checkout(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
    *,
    direct_variant_id: Optional[int] = None,
) -> None:
    issues = await get_checkout_readiness_issues(session)
    if issues:
        issues_str = "\n".join(f"• {i}" for i in issues)
        await render_text(
            callback,
            f"⚠️ <b>Оформление заказа временно недоступно</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"Администратор магазина ещё завершает настройку условий:\n{issues_str}\n\n"
            f"Вы можете связаться с поддержкой UMA для уточнения деталей.",
            reply_markup=back_to_main_kb(),
        )
        await callback.answer()
        return

    data = await state.get_data()
    promo = data.get("cart_promo_code")

    text, subtotal, discount, valid_promo, has_err = await _build_checkout_items_summary(
        session, db_user.id, direct_variant_id, promo, currency
    )
    if has_err:
        await callback.answer(text.replace("⚠️ ", ""), show_alert=True)
        return

    checkout_token = secrets.token_hex(12)
    await state.set_state(CheckoutStates.step1_review)
    await state.update_data(
        chk_token=checkout_token,
        chk_direct_variant_id=direct_variant_id,
        chk_promo=valid_promo,
    )
    await render_text(callback, text, reply_markup=checkout_step1_kb(has_promo=bool(valid_promo)))
    await callback.answer()


@router.callback_query(F.data == "chk:start:cart")
async def cb_checkout_from_cart(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await _start_checkout(callback, session, state, db_user, currency, direct_variant_id=None)


@router.callback_query(F.data.startswith("prod:buynow:"))
async def cb_product_buy_now(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    product_id = int(callback.data.split(":")[2])
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    variant, err = await _resolve_selected_variant(session, state, product)
    if err or variant is None:
        await callback.answer(err or "Сначала выберите размер и цвет.", show_alert=True)
        return

    await _start_checkout(callback, session, state, db_user, currency, direct_variant_id=variant.id)


@router.callback_query(F.data == "chk:promo:enter", CheckoutStates.step1_review)
async def cb_checkout_promo_enter(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(CheckoutStates.entering_promo)
    await render_text(
        callback,
        "🎟 <b>ПРОМОКОД</b>\nВведите промокод ответным сообщением:",
        reply_markup=checkout_cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "chk:promo:clear", CheckoutStates.step1_review)
async def cb_checkout_promo_clear(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    data = await state.get_data()
    await state.update_data(chk_promo=None, cart_promo_code=None)
    text, _, _, _, _ = await _build_checkout_items_summary(
        session, db_user.id, data.get("chk_direct_variant_id"), None, currency
    )
    await render_text(callback, text, reply_markup=checkout_step1_kb(has_promo=False))
    await callback.answer("Промокод удалён")


@router.message(CheckoutStates.entering_promo)
async def msg_checkout_promo(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    code = (message.text or "").strip().upper()
    data = await state.get_data()
    await state.set_state(CheckoutStates.step1_review)
    text, _, _, valid_promo, _ = await _build_checkout_items_summary(
        session, db_user.id, data.get("chk_direct_variant_id"), code, currency
    )
    await state.update_data(chk_promo=valid_promo, cart_promo_code=valid_promo)
    await message.answer(text, parse_mode="HTML", reply_markup=checkout_step1_kb(has_promo=bool(valid_promo)))


# ─── STEP 2: Full Name ───────────────────────────────────────────────────────

@router.callback_query(F.data == "chk:step2", CheckoutStates.step1_review)
async def cb_checkout_step2(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(CheckoutStates.step2_full_name)
    await render_text(
        callback,
        "👤 <b>ШАГ 2 ИЗ 8 — ИМЯ И ФАМИЛИЯ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Введите ваши имя и фамилию (например: <i>Александр Смирнов</i>):",
        reply_markup=checkout_cancel_kb(),
    )
    await callback.answer()


@router.message(CheckoutStates.step2_full_name)
async def msg_checkout_step2(message: Message, state: FSMContext) -> None:
    ok, result = validate_full_name(message.text or "")
    if not ok:
        await message.answer(f"⚠️ {result}", reply_markup=checkout_cancel_kb())
        return
    await state.update_data(chk_name=result)
    await state.set_state(CheckoutStates.step3_phone)
    await message.answer(
        "📞 <b>ШАГ 3 ИЗ 8 — НОМЕР ТЕЛЕФОНА</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Укажите контактный номер телефона или нажмите кнопку ниже, чтобы отправить его автоматически:",
        parse_mode="HTML",
        reply_markup=phone_share_reply_kb(),
    )


# ─── STEP 3: Phone Number ────────────────────────────────────────────────────

@router.message(CheckoutStates.step3_phone)
async def msg_checkout_step3(message: Message, session: AsyncSession, state: FSMContext) -> None:
    raw_phone = message.contact.phone_number if message.contact else (message.text or "")
    ok, result = validate_phone(raw_phone)
    if not ok:
        await message.answer(f"⚠️ {result}", reply_markup=phone_share_reply_kb())
        return
    await state.update_data(chk_phone=result)

    cities = await list_cities(session, only_active=True)
    await state.set_state(CheckoutStates.step4_city)
    await message.answer("Номер сохранён.", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        "🏙 <b>ШАГ 4 ИЗ 8 — ГОРОД ДОСТАВКИ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Выберите ваш город из списка доступных:",
        parse_mode="HTML",
        reply_markup=checkout_cities_kb(cities),
    )


# ─── STEP 4: City Selection ──────────────────────────────────────────────────

@router.callback_query(F.data.startswith("chk:city:"), CheckoutStates.step4_city)
async def cb_checkout_step4_city(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    city_id = int(callback.data.split(":")[2])
    city = await session.get(DeliveryCity, city_id)
    if city is None or not city.is_active:
        await callback.answer("Город недоступен.", show_alert=True)
        return
    await state.update_data(chk_city_id=city.id, chk_city_name=city.name)
    await state.set_state(CheckoutStates.step5_address)
    await render_text(
        callback,
        f"📍 <b>ШАГ 5 ИЗ 8 — АДРЕС ДОСТАВКИ ({escape(city.name)})</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Введите адрес доставки (улица, дом, корпус, квартира/офис, комментарий курьеру):",
        reply_markup=checkout_cancel_kb(),
    )
    await callback.answer()


# ─── STEP 5: Delivery Address ────────────────────────────────────────────────

@router.message(CheckoutStates.step5_address)
async def msg_checkout_step5_address(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    ok, result = validate_address(message.text or "")
    if not ok:
        await message.answer(f"⚠️ {result}", reply_markup=checkout_cancel_kb())
        return
    await state.update_data(chk_address=result)

    methods = await list_delivery_methods(session, only_active=True)
    await state.set_state(CheckoutStates.step6_delivery)
    await message.answer(
        "🚚 <b>ШАГ 6 ИЗ 8 — СПОСОБ ДОСТАВКИ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Выберите удобный способ доставки:",
        parse_mode="HTML",
        reply_markup=checkout_delivery_kb(methods, currency),
    )


# ─── STEP 6: Delivery Method ─────────────────────────────────────────────────

@router.callback_query(F.data.startswith("chk:deliv:"), CheckoutStates.step6_delivery)
async def cb_checkout_step6_delivery(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    method_id = int(callback.data.split(":")[2])
    method = await session.get(DeliveryMethod, method_id)
    if method is None or not method.is_active:
        await callback.answer("Способ доставки недоступен.", show_alert=True)
        return
    await state.update_data(chk_delivery_id=method.id, chk_delivery_name=method.name)

    pay_methods = await list_payment_methods(session, only_active=True)
    await state.set_state(CheckoutStates.step7_payment)
    await render_text(
        callback,
        "💳 <b>ШАГ 7 ИЗ 8 — СПОСОБ ОПЛАТЫ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Выберите доступный способ оплаты:",
        reply_markup=checkout_payment_kb(pay_methods),
    )
    await callback.answer()


# ─── STEP 7 -> STEP 8: Payment & Final Review ────────────────────────────────

@router.callback_query(F.data.startswith("chk:pay:"), CheckoutStates.step7_payment)
async def cb_checkout_step7_payment(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    pay_id = int(callback.data.split(":")[2])
    pay_method = await session.get(PaymentMethod, pay_id)
    if pay_method is None or not pay_method.is_active:
        await callback.answer("Способ оплаты недоступен.", show_alert=True)
        return

    data = await state.get_data()
    delivery_method = await session.get(DeliveryMethod, data["chk_delivery_id"])
    if delivery_method is None:
        await callback.answer("Способ доставки устарел.", show_alert=True)
        return

    await state.update_data(chk_payment_id=pay_method.id, chk_payment_name=pay_method.name)

    items_text, subtotal, discount, valid_promo, has_err = await _build_checkout_items_summary(
        session, db_user.id, data.get("chk_direct_variant_id"), data.get("chk_promo"), currency
    )
    if has_err:
        await callback.answer("Некоторые товары закончились. Проверьте корзину.", show_alert=True)
        return

    after_disc = max(Decimal("0.00"), subtotal - discount)
    delivery_fee = calculate_delivery_fee(delivery_method, after_disc)
    grand_total = after_disc + delivery_fee

    promo_row = (
        f"Промокод ({escape(valid_promo)}): -{fmt_price(discount, currency)}\n"
        if valid_promo and discount > 0
        else ""
    )
    deliv_str = "Бесплатно" if delivery_fee == 0 else fmt_price(delivery_fee, currency)
    pay_instr = f"\n<i>{escape(pay_method.instructions)}</i>\n" if pay_method.instructions else ""

    summary_text = (
        f"✅ <b>ШАГ 8 ИЗ 8 — ПОДТВЕРЖДЕНИЕ ЗАКАЗА</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Получатель:</b> {escape(data['chk_name'])}\n"
        f"📞 <b>Телефон:</b> {escape(data['chk_phone'])}\n"
        f"🏙 <b>Город:</b> {escape(data['chk_city_name'])}\n"
        f"📍 <b>Адрес:</b> {escape(data['chk_address'])}\n"
        f"🚚 <b>Доставка:</b> {escape(delivery_method.name)} ({deliv_str})\n"
        f"💳 <b>Оплата:</b> {escape(pay_method.name)}\n"
        f"{pay_instr}"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Товары: {fmt_price(subtotal, currency)}\n"
        f"{promo_row}"
        f"Доставка: {deliv_str}\n"
        f"<b>ИТОГО К ОПЛАТЕ: {fmt_price(grand_total, currency)}</b>\n\n"
        f"Проверьте все данные и нажмите <b>«Подтвердить заказ»</b>."
    )

    await state.set_state(CheckoutStates.step8_confirm)
    await render_text(
        callback,
        summary_text,
        reply_markup=checkout_confirm_kb(data["chk_token"]),
    )
    await callback.answer()


# ─── STEP 8: Idempotent Confirmation ─────────────────────────────────────────

@router.callback_query(F.data.startswith("chk:confirm:"))
async def cb_checkout_confirm(
    callback: CallbackQuery,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    token = callback.data.split(":")[2]
    data = await state.get_data()

    # Guard against stale/duplicate clicks even after FSM state was cleared
    if data.get("chk_token") != token:
        await callback.answer("Этот заказ уже обработан или сессия истекла.", show_alert=True)
        return

    direct_var_id = data.get("chk_direct_variant_id")
    direct_items = (
        [CheckoutItemRequest(variant_id=int(direct_var_id), quantity=1)]
        if direct_var_id is not None
        else None
    )

    try:
        result = await create_order_idempotent(
            session,
            user_id=db_user.id,
            idempotency_key=token,
            customer_name=data["chk_name"],
            customer_phone=data["chk_phone"],
            city_id=int(data["chk_city_id"]),
            delivery_address=data["chk_address"],
            delivery_method_id=int(data["chk_delivery_id"]),
            payment_method_id=int(data["chk_payment_id"]),
            promo_code=data.get("chk_promo"),
            direct_items=direct_items,
        )
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    # Clear checkout session immediately to prevent double-submit
    await state.clear()

    order = result.order
    if not result.already_existed:
        await notify_admins_new_order(bot, session, order, currency)

    confirmation_text = (
        f"🎉 <b>СПАСИБО ЗА ЗАКАЗ В UMA!</b>\n\n"
        f"{format_order_details(order, currency)}\n\n"
        f"Мы будем автоматически уведомлять вас о каждом изменении статуса заказа.\n"
        f"<b>UMA — STYLE IS A STATEMENT.</b>"
    )
    await render_text(callback, confirmation_text, reply_markup=order_detail_kb(order.order_number))
    await callback.answer("Заказ успешно оформлен!")


@router.callback_query(F.data == "chk:cancel")
async def cb_checkout_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await render_text(
        callback,
        "❌ Оформление заказа отменено. Товары остались в вашей корзине.",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()

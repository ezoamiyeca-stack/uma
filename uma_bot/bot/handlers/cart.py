"""Shopping Cart handlers: overview, per-item photo viewer, qty +/-, size/color switch, promo codes."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_photo_card, render_text
from uma_bot.bot.keyboards.customer import (
    back_to_main_kb,
    cart_item_detail_kb,
    cart_overview_kb,
    cart_variant_switch_kb,
)
from uma_bot.bot.states import CartPromoStates
from uma_bot.bot.utils.formatting import format_cart_item_detail, format_cart_summary
from uma_bot.db.models import User
from uma_bot.services.cart_service import (
    change_cart_item_variant,
    clear_cart,
    get_cart_summary,
    remove_cart_item,
    update_cart_item_quantity,
)
from uma_bot.services.catalog_service import get_product
from uma_bot.services.promo_service import validate_promo_code

router = Router(name="cart")


async def _render_cart_overview(
    target: CallbackQuery | Message,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    data = await state.get_data()
    promo = data.get("cart_promo_code")
    summary = await get_cart_summary(session, db_user.id, promo_code=promo)
    await render_text(
        target,
        format_cart_summary(summary, currency),
        reply_markup=cart_overview_kb(summary),
    )


async def _render_cart_item_view(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
    idx: int,
) -> None:
    data = await state.get_data()
    promo = data.get("cart_promo_code")
    summary = await get_cart_summary(session, db_user.id, promo_code=promo)
    if not summary.lines:
        await _render_cart_overview(callback, session, state, db_user, currency)
        return

    safe_idx = idx % len(summary.lines)
    item = summary.lines[safe_idx]
    caption = format_cart_item_detail(item, safe_idx + 1, len(summary.lines), currency)
    kb = cart_item_detail_kb(item, safe_idx, len(summary.lines))
    await render_photo_card(
        callback,
        caption=caption,
        reply_markup=kb,
        telegram_file_id=item.photo_file_id,
        local_path=item.photo_local_path,
        image_data=item.photo_image_data,
    )


@router.callback_query(F.data == "menu:cart")
async def cb_cart_overview(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await _render_cart_overview(callback, session, state, db_user, currency)
    await callback.answer()


@router.callback_query(F.data.startswith("cart:item:"))
async def cb_cart_item(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    idx = int(callback.data.split(":")[2])
    await _render_cart_item_view(callback, session, state, db_user, currency, idx)
    await callback.answer()


@router.callback_query(F.data.startswith("cart:qty:"))
async def cb_cart_qty(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, item_id_s, delta_s, idx_s = callback.data.split(":")
    try:
        await update_cart_item_quantity(session, db_user.id, int(item_id_s), int(delta_s))
        await _render_cart_item_view(callback, session, state, db_user, currency, int(idx_s))
        await callback.answer("Корзина обновлена")
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)


@router.callback_query(F.data.startswith("cart:del:"))
async def cb_cart_delete_item(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, item_id_s, idx_s = callback.data.split(":")
    await remove_cart_item(session, db_user.id, int(item_id_s))
    await _render_cart_item_view(callback, session, state, db_user, currency, max(0, int(idx_s) - 1))
    await callback.answer("Позиция удалена")


@router.callback_query(F.data.startswith("cart:chsize:"))
async def cb_cart_change_size(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
) -> None:
    _, _, item_id_s, idx_s = callback.data.split(":")
    cart_item_id, idx = int(item_id_s), int(idx_s)
    summary = await get_cart_summary(session, db_user.id)
    line = next((l for l in summary.lines if l.cart_item_id == cart_item_id), None)
    if line is None:
        await callback.answer("Позиция не найдена.", show_alert=True)
        return
    product = await get_product(session, line.product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    same_color = [v for v in product.variants if v.is_active and v.stock > 0 and v.color == line.color]
    if not same_color:
        await callback.answer("Нет других доступных размеров в этом цвете.", show_alert=True)
        return

    await render_text(
        callback,
        f"📏 <b>Выберите новый размер</b> для {product.name} ({line.color}):",
        reply_markup=cart_variant_switch_kb(cart_item_id, same_color, "size", idx),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cart:chcolor:"))
async def cb_cart_change_color(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
) -> None:
    _, _, item_id_s, idx_s = callback.data.split(":")
    cart_item_id, idx = int(item_id_s), int(idx_s)
    summary = await get_cart_summary(session, db_user.id)
    line = next((l for l in summary.lines if l.cart_item_id == cart_item_id), None)
    if line is None:
        await callback.answer("Позиция не найдена.", show_alert=True)
        return
    product = await get_product(session, line.product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    same_size = [v for v in product.variants if v.is_active and v.stock > 0 and v.size == line.size]
    if not same_size:
        await callback.answer("Нет других доступных цветов в этом размере.", show_alert=True)
        return

    await render_text(
        callback,
        f"🎨 <b>Выберите новый цвет</b> для {product.name} ({line.size}):",
        reply_markup=cart_variant_switch_kb(cart_item_id, same_size, "color", idx),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cart:setvar:"))
async def cb_cart_set_variant(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, item_id_s, new_var_s, idx_s = callback.data.split(":")
    try:
        await change_cart_item_variant(session, db_user.id, int(item_id_s), int(new_var_s))
        await _render_cart_item_view(callback, session, state, db_user, currency, int(idx_s))
        await callback.answer("Параметры обновлены")
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)


@router.callback_query(F.data == "cart:clear")
async def cb_cart_clear(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await clear_cart(session, db_user.id)
    await state.update_data(cart_promo_code=None)
    await _render_cart_overview(callback, session, state, db_user, currency)
    await callback.answer("Корзина очищена")


@router.callback_query(F.data == "cart:promo:enter")
async def cb_cart_promo_enter(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(CartPromoStates.waiting_for_code)
    await render_text(
        callback,
        "🎟 <b>ПРОМОКОД UMA</b>\n━━━━━━━━━━━━━━━━━━\n"
        "Введите промокод ответным сообщением:",
        reply_markup=back_to_main_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "cart:promo:clear")
async def cb_cart_promo_clear(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await state.update_data(cart_promo_code=None)
    await _render_cart_overview(callback, session, state, db_user, currency)
    await callback.answer("Промокод удалён")


@router.message(CartPromoStates.waiting_for_code)
async def msg_cart_promo_code(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    code = (message.text or "").strip().upper()
    summary = await get_cart_summary(session, db_user.id)
    res = await validate_promo_code(session, code, db_user.id, summary.subtotal)
    await state.set_state(None)

    if not res.valid or res.promo is None:
        await message.answer(f"⚠️ {res.error or 'Промокод недействителен.'}", parse_mode="HTML")
    else:
        await state.update_data(cart_promo_code=res.promo.code)
        await message.answer(
            f"✅ Промокод <code>{res.promo.code}</code> применён! Скидка рассчитана в корзине.",
            parse_mode="HTML",
        )

    await _render_cart_overview(message, session, state, db_user, currency)

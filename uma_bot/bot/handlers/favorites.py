"""Favorites management handlers."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_photo_card, render_text
from uma_bot.bot.keyboards.customer import favorites_kb, product_card_kb
from uma_bot.bot.utils.formatting import format_product_card
from uma_bot.db.models import User
from uma_bot.services.cart_service import add_to_cart
from uma_bot.services.catalog_service import get_product, is_favorite, list_favorites, toggle_favorite

router = Router(name="favorites")


async def _render_favorites(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    currency: str,
) -> None:
    favs = await list_favorites(session, db_user.id)
    if not favs:
        await render_text(
            callback,
            "❤️ <b>ИЗБРАННОЕ UMA</b>\n━━━━━━━━━━━━━━━━━━\n"
            "Ваш список избранного пока пуст.\n\n"
            "Сохраняйте понравившиеся модели в карточках товаров, чтобы вернуться к ним позже.",
            reply_markup=favorites_kb([], currency),
        )
        return

    await render_text(
        callback,
        f"❤️ <b>ИЗБРАННОЕ UMA</b> ({len(favs)})\n━━━━━━━━━━━━━━━━━━\n"
        f"Откройте карточку модели или переместите её в корзину:",
        reply_markup=favorites_kb(favs, currency),
    )


@router.callback_query(F.data == "menu:favorites")
async def cb_favorites(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    currency: str,
) -> None:
    await _render_favorites(callback, session, db_user, currency)
    await callback.answer()


@router.callback_query(F.data.startswith("fav:del:"))
async def cb_favorites_delete(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    currency: str,
) -> None:
    product_id = int(callback.data.split(":")[2])
    if await is_favorite(session, db_user.id, product_id):
        await toggle_favorite(session, db_user.id, product_id)
    await _render_favorites(callback, session, db_user, currency)
    await callback.answer("Удалено из избранного")


@router.callback_query(F.data.startswith("fav:tocart:"))
async def cb_favorites_move_to_cart(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    product_id = int(callback.data.split(":")[2])
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар больше недоступен.", show_alert=True)
        return

    in_stock = [v for v in product.variants if v.is_active and v.stock > 0]
    if not in_stock:
        await callback.answer("К сожалению, этого товара сейчас нет в наличии.", show_alert=True)
        return

    if len(in_stock) == 1:
        await add_to_cart(session, db_user.id, in_stock[0].id, quantity=1)
        await callback.answer(
            f"✅ {product.name} ({in_stock[0].size}/{in_stock[0].color}) добавлен в корзину!",
            show_alert=True,
        )
        return

    # Multiple variants available -> open product card WITH photo so customer picks exact size & color
    caption = format_product_card(product, currency)
    kb = product_card_kb(product, is_fav=True, source="favorites")
    photo = product.photos[0] if product.photos else None
    await render_photo_card(
        callback,
        caption=f"Выберите размер и цвет для добавления в корзину:\n\n{caption}",
        reply_markup=kb,
        telegram_file_id=photo.telegram_file_id if photo else None,
        local_path=photo.local_path if photo else None,
        image_data=photo.image_data if photo else None,
    )
    await callback.answer("Выберите размер и цвет")

"""Catalog browsing, New/Bestsellers/Sale, Product Card, Variant Selection, Buy Now & Back-in-Stock."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_photo_card, render_text
from uma_bot.bot.keyboards.customer import (
    back_to_main_kb,
    categories_kb,
    color_picker_kb,
    oos_variants_kb,
    product_card_kb,
    product_list_kb,
    size_picker_kb,
)
from uma_bot.bot.utils.formatting import format_product_card
from uma_bot.db.models import Product, ProductVariant, User
from uma_bot.services.cart_service import add_to_cart
from uma_bot.services.catalog_service import (
    count_visible_products_by_category,
    get_category,
    get_product,
    is_favorite,
    list_categories,
    list_products,
    subscribe_back_in_stock,
    toggle_favorite,
)

router = Router(name="catalog")
PAGE_SIZE = 8


async def _show_product_list(
    callback: CallbackQuery,
    session: AsyncSession,
    currency: str,
    *,
    source: str,
    page: int,
    title: str,
    category_id: int | None = None,
    only_new: bool = False,
    only_bestsellers: bool = False,
    only_sale: bool = False,
) -> None:
    items = await list_products(
        session,
        category_id=category_id,
        only_visible=True,
        only_new=only_new,
        only_bestsellers=only_bestsellers,
        only_sale=only_sale,
        limit=PAGE_SIZE + 1,
        offset=page * PAGE_SIZE,
    )
    has_next = len(items) > PAGE_SIZE
    page_items = items[:PAGE_SIZE]

    if not page_items:
        await render_text(
            callback,
            f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"В данном разделе пока нет опубликованных моделей.\n\n"
            f"Следите за обновлениями коллекции UMA.",
            reply_markup=product_list_kb([], source=source, page=0, has_next=False, currency=currency),
        )
        return

    await render_text(
        callback,
        f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━\nВыберите модель для просмотра карточки:",
        reply_markup=product_list_kb(
            page_items,
            source=source,
            page=page,
            has_next=has_next,
            currency=currency,
        ),
    )


async def _render_product_card_view(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
    product_id: int,
    photo_idx: int = 0,
    source: str = "catalog",
    carousel_idx: int | None = None,
    carousel_total: int = 0,
) -> None:
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар не найден или снят с продажи.", show_alert=True)
        return

    data = await state.get_data()
    sel_map: dict = data.get("prod_selection", {})
    sel = sel_map.get(str(product_id), {})
    selected_size = sel.get("size")
    selected_color = sel.get("color")

    # Auto-select if only one color or one size exists
    active_variants = [v for v in product.variants if v.is_active]
    unique_colors = sorted({v.color for v in active_variants})
    unique_sizes = sorted({v.size for v in active_variants})
    if not selected_color and len(unique_colors) == 1:
        selected_color = unique_colors[0]
    if not selected_size and len(unique_sizes) == 1:
        selected_size = unique_sizes[0]
    if selected_size or selected_color:
        sel_map[str(product_id)] = {"size": selected_size, "color": selected_color}
        await state.update_data(prod_selection=sel_map)

    fav = await is_favorite(session, db_user.id, product_id)
    safe_idx = photo_idx % len(product.photos) if product.photos else 0
    caption = format_product_card(
        product,
        currency,
        selected_size=selected_size,
        selected_color=selected_color,
        photo_index=safe_idx,
    )
    kb = product_card_kb(
        product,
        is_fav=fav,
        selected_size=selected_size,
        selected_color=selected_color,
        photo_idx=safe_idx,
        source=source,
        carousel_idx=carousel_idx,
        carousel_total=carousel_total,
    )

    photo = product.photos[safe_idx] if product.photos else None
    sent_msg = await render_photo_card(
        callback,
        caption=caption,
        reply_markup=kb,
        telegram_file_id=photo.telegram_file_id if photo else None,
        local_path=photo.local_path if photo else None,
        image_data=photo.image_data if photo else None,
    )
    if photo is not None and not photo.telegram_file_id and sent_msg.photo:
        photo.telegram_file_id = sent_msg.photo[-1].file_id
        await session.flush()


async def _browse_section_photo_cards(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
    *,
    source: str,
    item_idx: int,
    title: str,
    category_id: int | None = None,
    only_new: bool = False,
    only_bestsellers: bool = False,
    only_sale: bool = False,
) -> None:
    """Open a section directly as a photo-card carousel so shoppers immediately see product photos."""
    items = await list_products(
        session,
        category_id=category_id,
        only_visible=True,
        only_new=only_new,
        only_bestsellers=only_bestsellers,
        only_sale=only_sale,
        limit=100,
        offset=0,
    )
    if not items:
        await render_text(
            callback,
            f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"В данном разделе пока нет опубликованных моделей.\n\n"
            f"Следите за обновлениями коллекции UMA.",
            reply_markup=product_list_kb([], source=source, page=0, has_next=False, currency=currency),
        )
        return

    safe_idx = item_idx % len(items)
    await _render_product_card_view(
        callback,
        session,
        state,
        db_user,
        currency,
        items[safe_idx].id,
        photo_idx=0,
        source=source,
        carousel_idx=safe_idx,
        carousel_total=len(items),
    )


@router.callback_query(F.data == "menu:catalog")
async def cb_catalog(callback: CallbackQuery, session: AsyncSession) -> None:
    cats = await list_categories(session, only_active=True)
    counts = await count_visible_products_by_category(session)
    await render_text(
        callback,
        "🛍 <b>КАТАЛОГ UMA — MEN'S FASHION</b>\n━━━━━━━━━━━━━━━━━━\nВыберите категорию одежды:",
        reply_markup=categories_kb(cats, counts),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cat:view:"))
async def cb_category_view(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, cat_id_s, idx_s = callback.data.split(":")
    cat_id, idx = int(cat_id_s), int(idx_s)
    cat = await get_category(session, cat_id)
    if cat is None:
        await callback.answer("Категория не найдена.", show_alert=True)
        return
    await _browse_section_photo_cards(
        callback,
        session,
        state,
        db_user,
        currency,
        source=f"cat_{cat_id}",
        item_idx=idx,
        title=f"🛍 {cat.name_ru.upper()} ({cat.name_en})",
        category_id=cat_id,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:new")
async def cb_new_arrivals(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await _browse_section_photo_cards(
        callback,
        session,
        state,
        db_user,
        currency,
        source="new",
        item_idx=0,
        title="🆕 НОВИНКИ UMA",
        only_new=True,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:bestsellers")
async def cb_bestsellers(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await _browse_section_photo_cards(
        callback,
        session,
        state,
        db_user,
        currency,
        source="bestsellers",
        item_idx=0,
        title="🔥 БЕСТСЕЛЛЕРЫ UMA",
        only_bestsellers=True,
    )
    await callback.answer()


@router.callback_query(F.data == "menu:sale")
async def cb_sale(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    await _browse_section_photo_cards(
        callback,
        session,
        state,
        db_user,
        currency,
        source="sale",
        item_idx=0,
        title="🏷 РАСПРОДАЖА UMA",
        only_sale=True,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("browse:"))
async def cb_browse_carousel(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, source, idx_s = callback.data.split(":")
    idx = int(idx_s)
    if source.startswith("cat_"):
        cat_id = int(source.split("_", 1)[1])
        cat = await get_category(session, cat_id)
        title = f"🛍 {cat.name_ru.upper()}" if cat else "🛍 КАТАЛОГ"
        await _browse_section_photo_cards(
            callback, session, state, db_user, currency, source=source, item_idx=idx, title=title, category_id=cat_id
        )
    elif source == "new":
        await _browse_section_photo_cards(
            callback, session, state, db_user, currency, source=source, item_idx=idx, title="🆕 НОВИНКИ UMA", only_new=True
        )
    elif source == "bestsellers":
        await _browse_section_photo_cards(
            callback, session, state, db_user, currency, source=source, item_idx=idx, title="🔥 БЕСТСЕЛЛЕРЫ UMA", only_bestsellers=True
        )
    elif source == "sale":
        await _browse_section_photo_cards(
            callback, session, state, db_user, currency, source=source, item_idx=idx, title="🏷 РАСПРОДАЖА UMA", only_sale=True
        )
    await callback.answer()


@router.callback_query(F.data.startswith("list:"))
async def cb_list_page(callback: CallbackQuery, session: AsyncSession, currency: str) -> None:
    _, source, page_s = callback.data.split(":")
    page = max(0, int(page_s))
    if source.startswith("cat_"):
        cat_id = int(source.split("_", 1)[1])
        cat = await get_category(session, cat_id)
        title = f"🛍 {cat.name_ru.upper()}" if cat else "🛍 КАТАЛОГ"
        await _show_product_list(
            callback, session, currency, source=source, page=page, title=title, category_id=cat_id
        )
    elif source == "new":
        await _show_product_list(
            callback, session, currency, source=source, page=page, title="🆕 НОВИНКИ UMA", only_new=True
        )
    elif source == "bestsellers":
        await _show_product_list(
            callback,
            session,
            currency,
            source=source,
            page=page,
            title="🔥 БЕСТСЕЛЛЕРЫ UMA",
            only_bestsellers=True,
        )
    elif source == "sale":
        await _show_product_list(
            callback, session, currency, source=source, page=page, title="🏷 РАСПРОДАЖА UMA", only_sale=True
        )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:view:"))
async def cb_product_view(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    parts = callback.data.split(":")
    product_id = int(parts[2])
    photo_idx = int(parts[3]) if len(parts) > 3 else 0
    source = parts[4] if len(parts) > 4 else "catalog"
    await _render_product_card_view(
        callback, session, state, db_user, currency, product_id, photo_idx=photo_idx, source=source
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:photo:"))
async def cb_product_photo_nav(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, prod_id_s, idx_s, source = callback.data.split(":")
    await _render_product_card_view(
        callback, session, state, db_user, currency, int(prod_id_s), photo_idx=int(idx_s), source=source
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:sizes:"))
async def cb_product_sizes(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    _, _, prod_id_s, source = callback.data.split(":")
    product_id = int(prod_id_s)
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    if not product.variants:
        await callback.answer("Размеры для этого товара ещё не добавлены.", show_alert=True)
        return

    data = await state.get_data()
    sel = data.get("prod_selection", {}).get(str(product_id), {})
    await render_text(
        callback,
        f"📏 <b>Выберите размер — {product.name}</b>\n\n"
        f"Размеры со значком ✅ есть в наличии. Для отсутствующих размеров можно включить уведомление о поступлении.",
        reply_markup=size_picker_kb(product, sel.get("color"), source),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:setsize:"))
async def cb_product_set_size(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, prod_id_s, size, source = callback.data.split(":")
    product_id = int(prod_id_s)
    data = await state.get_data()
    sel_map = data.get("prod_selection", {})
    sel = sel_map.get(str(product_id), {})
    sel["size"] = size
    sel_map[str(product_id)] = sel
    await state.update_data(prod_selection=sel_map)

    await _render_product_card_view(
        callback, session, state, db_user, currency, product_id, photo_idx=0, source=source
    )
    await callback.answer(f"Выбран размер: {size}")


@router.callback_query(F.data.startswith("prod:colors:"))
async def cb_product_colors(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    _, _, prod_id_s, source = callback.data.split(":")
    product_id = int(prod_id_s)
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    if not product.variants:
        await callback.answer("Цвета для этого товара ещё не добавлены.", show_alert=True)
        return

    data = await state.get_data()
    sel = data.get("prod_selection", {}).get(str(product_id), {})
    await render_text(
        callback,
        f"🎨 <b>Выберите цвет — {product.name}</b>",
        reply_markup=color_picker_kb(product, sel.get("size"), source),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:setcolor:"))
async def cb_product_set_color(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, prod_id_s, variant_id_s, source = callback.data.split(":")
    product_id = int(prod_id_s)
    variant = await session.get(ProductVariant, int(variant_id_s))
    if variant is None:
        await callback.answer("Цвет не найден.", show_alert=True)
        return

    data = await state.get_data()
    sel_map = data.get("prod_selection", {})
    sel = sel_map.get(str(product_id), {})
    sel["color"] = variant.color
    sel_map[str(product_id)] = sel
    await state.update_data(prod_selection=sel_map)

    await _render_product_card_view(
        callback, session, state, db_user, currency, product_id, photo_idx=0, source=source
    )
    await callback.answer(f"Выбран цвет: {variant.color}")


@router.callback_query(F.data.startswith("prod:fav:"))
async def cb_product_fav_toggle(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
    currency: str,
) -> None:
    _, _, prod_id_s, source = callback.data.split(":")
    product_id = int(prod_id_s)
    added = await toggle_favorite(session, db_user.id, product_id)
    await _render_product_card_view(
        callback, session, state, db_user, currency, product_id, photo_idx=0, source=source
    )
    await callback.answer("Добавлено в избранное ❤️" if added else "Удалено из избранного")


async def _resolve_selected_variant(
    session: AsyncSession,
    state: FSMContext,
    product: Product,
) -> tuple[ProductVariant | None, str | None]:
    active_variants = [v for v in product.variants if v.is_active]
    if not active_variants:
        return None, "У этого товара пока нет доступных вариантов."

    data = await state.get_data()
    sel = data.get("prod_selection", {}).get(str(product.id), {})
    size = sel.get("size")
    color = sel.get("color")

    if not size:
        return None, "Сначала выберите размер."
    if not color:
        return None, "Сначала выберите цвет."

    variant = next(
        (v for v in active_variants if v.size == size and v.color == color),
        None,
    )
    if variant is None:
        return None, f"Комбинация {size} / {color} недоступна."
    if variant.stock <= 0:
        return None, f"Размер {size} ({color}) сейчас нет в наличии. Вы можете подписаться на уведомление о поступлении."
    return variant, None


@router.callback_query(F.data.startswith("prod:addcart:"))
async def cb_product_add_to_cart(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    db_user: User,
) -> None:
    product_id = int(callback.data.split(":")[2])
    product = await get_product(session, product_id)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    variant, err = await _resolve_selected_variant(session, state, product)
    if err or variant is None:
        await callback.answer(err or "Выберите размер и цвет.", show_alert=True)
        return

    try:
        await add_to_cart(session, db_user.id, variant.id, quantity=1)
        await callback.answer(
            f"✅ {product.name} ({variant.size} / {variant.color}) добавлен в корзину!",
            show_alert=True,
        )
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)


@router.callback_query(F.data.startswith("prod:oos:"))
async def cb_product_oos_list(callback: CallbackQuery, session: AsyncSession) -> None:
    _, _, prod_id_s, source = callback.data.split(":")
    product = await get_product(session, int(prod_id_s))
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    await render_text(
        callback,
        f"🔔 <b>Уведомление о поступлении — {product.name}</b>\n\n"
        f"Выберите отсутствующий размер/цвет. Мы сразу сообщим вам, когда он поступит на склад:",
        reply_markup=oos_variants_kb(product, source),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod:notify:"))
async def cb_product_notify_stock(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    _, _, variant_id_s, _ = callback.data.split(":")
    try:
        newly = await subscribe_back_in_stock(session, db_user.id, int(variant_id_s))
        msg = (
            "🔔 Готово! Мы сообщим вам сразу, как только этот размер поступит в продажу."
            if newly
            else "Вы уже подписаны на уведомление о поступлении этого размера."
        )
        await callback.answer(msg, show_alert=True)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)

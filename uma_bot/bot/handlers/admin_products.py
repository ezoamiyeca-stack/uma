"""Admin Product, Photo, Price, Discount & Variant Stock management handlers."""

from __future__ import annotations

from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.admin_auth import ensure_admin
from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.admin import (
    admin_categories_select_kb,
    admin_product_detail_kb,
    admin_product_variants_kb,
    admin_products_menu_kb,
)
from uma_bot.bot.states import AdminProductCreateStates, AdminProductEditStates
from uma_bot.bot.utils.formatting import format_product_card
from uma_bot.bot.utils.validators import parse_decimal, parse_non_negative_int, validate_sku
from uma_bot.config import Settings
from uma_bot.services.catalog_service import (
    add_product_photo,
    create_product,
    delete_variant,
    get_product,
    list_categories,
    list_products,
    soft_delete_product,
    update_product,
    update_variant_stock,
    upsert_variant,
)
from uma_bot.services.notification_service import notify_back_in_stock

router = Router(name="admin_products")


async def _render_admin_product(
    target: CallbackQuery | Message,
    session: AsyncSession,
    product_id: int,
    currency: str,
) -> None:
    product = await get_product(session, product_id, include_hidden=True)
    if product is None:
        await render_text(target, "Товар не найден.")
        return
    vis = "👁 Опубликован" if product.is_visible else "🙈 Скрыт"
    header = f"🛡 <b>УПРАВЛЕНИЕ ТОВАРОМ</b> · {vis} · Фото: {len(product.photos)}\n\n"
    await render_text(
        target,
        header + format_product_card(product, currency),
        reply_markup=admin_product_detail_kb(product),
    )


@router.callback_query(F.data == "adm:products")
async def cb_admin_products(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    products = await list_products(session, only_visible=False, limit=30)
    await render_text(
        callback,
        f"👕 <b>УПРАВЛЕНИЕ ТОВАРАМИ UMA</b> ({len(products)})\n━━━━━━━━━━━━━━━━━━\n"
        f"Добавляйте новые модели или выберите товар для редактирования:",
        reply_markup=admin_products_menu_kb(products),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:prod:view:"))
async def cb_admin_product_view(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    product_id = int(callback.data.split(":")[3])
    await _render_admin_product(callback, session, product_id, currency)
    await callback.answer()


# ─── Create Product Wizard ───────────────────────────────────────────────────

@router.callback_query(F.data == "adm:prod:new")
async def cb_admin_product_new(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    cats = await list_categories(session, only_active=True)
    await state.set_state(AdminProductCreateStates.category)
    await render_text(
        callback,
        "➕ <b>НОВЫЙ ТОВАР — ШАГ 1: КАТЕГОРИЯ</b>\nВыберите категорию одежды:",
        reply_markup=admin_categories_select_kb(cats, "adm:pnew:cat"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:pnew:cat:"), AdminProductCreateStates.category)
async def cb_admin_pnew_category(callback: CallbackQuery, state: FSMContext) -> None:
    cat_id = int(callback.data.split(":")[3])
    await state.update_data(pnew_cat_id=cat_id, pnew_photos=[])
    await state.set_state(AdminProductCreateStates.sku)
    await render_text(callback, "Введите уникальный <b>артикул (SKU)</b> товара (например, <code>UMA-TS-001</code>):")
    await callback.answer()


@router.message(AdminProductCreateStates.sku)
async def msg_pnew_sku(message: Message, state: FSMContext) -> None:
    ok, res = validate_sku(message.text or "")
    if not ok:
        await message.answer(f"⚠️ {res}")
        return
    await state.update_data(pnew_sku=res)
    await state.set_state(AdminProductCreateStates.name)
    await message.answer("Введите <b>название</b> товара:", parse_mode="HTML")


@router.message(AdminProductCreateStates.name)
async def msg_pnew_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("⚠️ Введите корректное название товара.")
        return
    await state.update_data(pnew_name=name)
    await state.set_state(AdminProductCreateStates.description)
    await message.answer("Введите <b>подробное описание</b> товара:", parse_mode="HTML")


@router.message(AdminProductCreateStates.description)
async def msg_pnew_desc(message: Message, state: FSMContext) -> None:
    await state.update_data(pnew_desc=(message.text or "").strip())
    await state.set_state(AdminProductCreateStates.price)
    await message.answer("Введите <b>цену</b> товара (числом, например <code>4900</code>):", parse_mode="HTML")


@router.message(AdminProductCreateStates.price)
async def msg_pnew_price(message: Message, state: FSMContext) -> None:
    price = parse_decimal(message.text or "", allow_zero=False)
    if price is None:
        await message.answer("⚠️ Введите корректную положительную цену.")
        return
    await state.update_data(pnew_price=str(price))
    await state.set_state(AdminProductCreateStates.discount_price)
    await message.answer(
        "Введите <b>цену со скидкой</b> (или отправьте <code>-</code>, если скидки нет):",
        parse_mode="HTML",
    )


@router.message(AdminProductCreateStates.discount_price)
async def msg_pnew_discount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw in ("-", "0", "нет", "Нет"):
        await state.update_data(pnew_discount=None)
    else:
        disc = parse_decimal(raw, allow_zero=False)
        data = await state.get_data()
        price = parse_decimal(data["pnew_price"])
        if disc is None or (price is not None and disc >= price):
            await message.answer("⚠️ Цена со скидкой должна быть меньше основной цены. Попробуйте снова или отправьте <code>-</code>:", parse_mode="HTML")
            return
        await state.update_data(pnew_discount=str(disc))
    await state.set_state(AdminProductCreateStates.fabric)
    await message.answer("Введите <b>состав ткани</b> (например, <code>100% органический хлопок, 240 г/м²</code>):", parse_mode="HTML")


@router.message(AdminProductCreateStates.fabric)
async def msg_pnew_fabric(message: Message, state: FSMContext) -> None:
    await state.update_data(pnew_fabric=(message.text or "").strip())
    await state.set_state(AdminProductCreateStates.care)
    await message.answer("Введите <b>рекомендации по уходу</b> (например, <code>Деликатная стирка при 30°C</code>):", parse_mode="HTML")


@router.message(AdminProductCreateStates.care)
async def msg_pnew_care(message: Message, state: FSMContext) -> None:
    await state.update_data(pnew_care=(message.text or "").strip())
    await state.set_state(AdminProductCreateStates.photos)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✅ Готово / Пропустить фото", callback_data="adm:pnew:photos_done")]]
    )
    await message.answer(
        "📷 Отправьте <b>фотографии товара</b> в едином стиле UMA (можно по одной несколько штук).\n"
        "Когда закончите, нажмите кнопку ниже:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.message(AdminProductCreateStates.photos, F.photo)
async def msg_pnew_photo(message: Message, state: FSMContext) -> None:
    file_id = message.photo[-1].file_id
    data = await state.get_data()
    photos = list(data.get("pnew_photos", []))
    photos.append(file_id)
    await state.update_data(pnew_photos=photos)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=f"✅ Завершить загрузку ({len(photos)} фото)", callback_data="adm:pnew:photos_done")]]
    )
    await message.answer(f"📷 Фото #{len(photos)} добавлено. Отправьте ещё или нажмите «Завершить».", reply_markup=kb)


@router.callback_query(F.data == "adm:pnew:photos_done", AdminProductCreateStates.photos)
async def cb_pnew_photos_done(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    data = await state.get_data()
    try:
        product = await create_product(
            session,
            category_id=int(data["pnew_cat_id"]),
            sku=data["pnew_sku"],
            name=data["pnew_name"],
            description=data.get("pnew_desc", ""),
            price=parse_decimal(data["pnew_price"]),  # type: ignore[arg-type]
            discount_price=parse_decimal(data["pnew_discount"]) if data.get("pnew_discount") else None,
            fabric=data.get("pnew_fabric", ""),
            care_instructions=data.get("pnew_care", ""),
            is_new=True,
        )
        for fid in data.get("pnew_photos", []):
            await add_product_photo(session, product.id, telegram_file_id=fid)
    except ValueError as exc:
        await state.set_state(None)
        await render_text(callback, f"⚠️ Ошибка создания товара: {escape(str(exc))}")
        await callback.answer()
        return

    await state.set_state(None)
    await _render_admin_product(callback, session, product.id, currency)
    await callback.answer("Товар создан! Теперь добавьте размеры и остатки.")


# ─── Edit Product Fields, Flags, Photos & Variants ───────────────────────────

@router.callback_query(F.data.startswith("adm:prod:flag:"))
async def cb_admin_product_flag(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
    currency: str,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    _, _, _, prod_id_s, field = callback.data.split(":")
    product_id = int(prod_id_s)
    product = await get_product(session, product_id, include_hidden=True)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    current = getattr(product, field, False)
    await update_product(session, product_id, **{field: not current})
    await _render_admin_product(callback, session, product_id, currency)
    await callback.answer("Обновлено")


@router.callback_query(F.data.startswith("adm:prod:edit:"))
async def cb_admin_product_edit_start(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    _, _, _, prod_id_s, field = callback.data.split(":")
    await state.set_state(AdminProductEditStates.waiting_for_value)
    await state.update_data(edit_prod_id=int(prod_id_s), edit_field=field)
    hint = " (отправьте <code>-</code> чтобы убрать скидку)" if field == "discount_price" else ""
    await render_text(callback, f"✏️ Введите новое значение для поля <b>{escape(field)}</b>{hint}:")
    await callback.answer()


@router.message(AdminProductEditStates.waiting_for_value)
async def msg_admin_product_edit_value(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    data = await state.get_data()
    prod_id = int(data["edit_prod_id"])
    field = data["edit_field"]
    raw = (message.text or "").strip()

    val: object = raw
    if field == "price":
        val = parse_decimal(raw, allow_zero=False)
        if val is None:
            await message.answer("⚠️ Введите корректную цену.")
            return
    elif field == "discount_price":
        if raw in ("-", "0", "нет"):
            val = None
        else:
            val = parse_decimal(raw, allow_zero=False)
            if val is None:
                await message.answer("⚠️ Введите корректную цену со скидкой или <code>-</code>.", parse_mode="HTML")
                return

    try:
        await update_product(session, prod_id, **{field: val})
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}")
        return

    await state.set_state(None)
    await _render_admin_product(message, session, prod_id, currency)


@router.callback_query(F.data.startswith("adm:prod:photo:"))
async def cb_admin_product_add_photo_start(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    prod_id = int(callback.data.split(":")[3])
    await state.set_state(AdminProductEditStates.waiting_for_photo)
    await state.update_data(photo_prod_id=prod_id)
    await render_text(callback, "📷 Отправьте фотографию товара в чат:")
    await callback.answer()


@router.message(AdminProductEditStates.waiting_for_photo, F.photo)
async def msg_admin_product_add_photo(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    data = await state.get_data()
    prod_id = int(data["photo_prod_id"])
    await add_product_photo(session, prod_id, telegram_file_id=message.photo[-1].file_id)
    await state.set_state(None)
    await _render_admin_product(message, session, prod_id, currency)


@router.callback_query(F.data.startswith("adm:prod:del:"))
async def cb_admin_product_delete(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    prod_id = int(callback.data.split(":")[3])
    await soft_delete_product(session, prod_id)
    products = await list_products(session, only_visible=False, limit=30)
    await render_text(
        callback,
        "🗑 Товар удалён из каталога.",
        reply_markup=admin_products_menu_kb(products),
    )
    await callback.answer("Товар удалён")


# ─── Variants & Stock Management ─────────────────────────────────────────────

@router.callback_query(F.data.startswith("adm:prod:vars:"))
async def cb_admin_product_variants(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    prod_id = int(callback.data.split(":")[3])
    product = await get_product(session, prod_id, include_hidden=True)
    if product is None:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    await render_text(
        callback,
        f"📐 <b>РАЗМЕРЫ, ЦВЕТА И ОСТАТКИ — {escape(product.name)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Выберите вариант для изменения остатка или добавьте новый:",
        reply_markup=admin_product_variants_kb(product),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:var:add:"))
async def cb_admin_var_add(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    prod_id = int(callback.data.split(":")[3])
    await state.set_state(AdminProductEditStates.adding_variant_size)
    await state.update_data(var_prod_id=prod_id)
    await render_text(callback, "Введите размер (например: <code>XS</code>, <code>S</code>, <code>M</code>, <code>L</code>, <code>XL</code>, <code>XXL</code>):")
    await callback.answer()


@router.message(AdminProductEditStates.adding_variant_size)
async def msg_admin_var_size(message: Message, state: FSMContext) -> None:
    size = (message.text or "").strip().upper()
    if not size or len(size) > 16:
        await message.answer("⚠️ Введите корректный размер.")
        return
    await state.update_data(var_size=size)
    await state.set_state(AdminProductEditStates.adding_variant_color)
    await message.answer("Введите <b>цвет</b> (например: <code>Тёмно-синий</code>, <code>Белый</code>, <code>Чёрный</code>):", parse_mode="HTML")


@router.message(AdminProductEditStates.adding_variant_color)
async def msg_admin_var_color(message: Message, state: FSMContext) -> None:
    color = (message.text or "").strip()
    if not color or len(color) > 48:
        await message.answer("⚠️ Введите корректное название цвета.")
        return
    await state.update_data(var_color=color)
    await state.set_state(AdminProductEditStates.adding_variant_stock)
    await message.answer("Введите <b>остаток на складе</b> (целое число ≥ 0):", parse_mode="HTML")


@router.message(AdminProductEditStates.adding_variant_stock)
async def msg_admin_var_stock(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    stock = parse_non_negative_int(message.text or "")
    if stock is None:
        await message.answer("⚠️ Введите целое число (0 или больше).")
        return
    data = await state.get_data()
    prod_id = int(data["var_prod_id"])
    variant, notify_ids = await upsert_variant(
        session, prod_id, data["var_size"], data["var_color"], stock
    )
    await state.set_state(None)

    product = await get_product(session, prod_id, include_hidden=True)
    if notify_ids and product:
        await notify_back_in_stock(bot, notify_ids, product, variant, currency)

    await message.answer(
        f"✅ Вариант <b>{escape(variant.size)} / {escape(variant.color)}</b> сохранён (остаток: {variant.stock} шт.).",
        parse_mode="HTML",
        reply_markup=admin_product_variants_kb(product) if product else None,
    )


@router.callback_query(F.data.startswith("adm:var:stock:"))
async def cb_admin_var_edit_stock(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    var_id = int(callback.data.split(":")[3])
    await state.set_state(AdminProductEditStates.editing_variant_stock)
    await state.update_data(edit_var_id=var_id)
    await render_text(callback, "Введите новое количество на складе (целое число ≥ 0):")
    await callback.answer()


@router.message(AdminProductEditStates.editing_variant_stock)
async def msg_admin_var_edit_stock(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    state: FSMContext,
    currency: str,
) -> None:
    stock = parse_non_negative_int(message.text or "")
    if stock is None:
        await message.answer("⚠️ Введите целое число ≥ 0.")
        return
    data = await state.get_data()
    var_id = int(data["edit_var_id"])
    variant, notify_ids = await update_variant_stock(session, var_id, stock)
    await state.set_state(None)

    product = await get_product(session, variant.product_id, include_hidden=True)
    notified_cnt = 0
    if notify_ids and product:
        notified_cnt = await notify_back_in_stock(bot, notify_ids, product, variant, currency)

    extra = f"\n🔔 Уведомлено о поступлении: {notified_cnt} покупат." if notified_cnt else ""
    await message.answer(
        f"✅ Остаток обновлён: <b>{escape(variant.size)} / {escape(variant.color)}</b> = {variant.stock} шт.{extra}",
        parse_mode="HTML",
        reply_markup=admin_product_variants_kb(product) if product else None,
    )


@router.callback_query(F.data.startswith("adm:var:del:"))
async def cb_admin_var_delete(
    callback: CallbackQuery,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    _, _, _, var_id_s, prod_id_s = callback.data.split(":")
    await delete_variant(session, int(var_id_s))
    product = await get_product(session, int(prod_id_s), include_hidden=True)
    if product:
        await render_text(
            callback,
            f"📐 <b>РАЗМЕРЫ, ЦВЕТА И ОСТАТКИ — {escape(product.name)}</b>",
            reply_markup=admin_product_variants_kb(product),
        )
    await callback.answer("Вариант удалён")

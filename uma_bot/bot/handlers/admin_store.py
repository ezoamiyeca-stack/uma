"""Admin Store Settings: Cities, Delivery, Payment, Policies/Contacts, Promos, Size Guides, Staff & Backups."""

from __future__ import annotations

from decimal import Decimal
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.admin_auth import ensure_admin
from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.admin import (
    admin_categories_select_kb,
    admin_cities_kb,
    admin_delivery_methods_kb,
    admin_main_kb,
    admin_payment_methods_kb,
    admin_promos_kb,
    admin_size_guide_sizes_kb,
    admin_store_menu_kb,
)
from uma_bot.bot.states import AdminPromoCreateStates, AdminStoreSettingsStates
from uma_bot.bot.utils.formatting import format_size_guide
from uma_bot.bot.utils.validators import (
    parse_date_yyyy_mm_dd,
    parse_decimal,
    parse_non_negative_int,
    validate_promo_code_format,
)
from uma_bot.config import Settings
from uma_bot.db.models import AdminRole, DiscountType
from uma_bot.services.backup_service import create_database_backup, list_backups
from uma_bot.services.catalog_service import get_category, list_categories
from uma_bot.services.promo_service import (
    create_promo_code,
    delete_promo_code,
    list_promo_codes,
    toggle_promo_active,
)
from uma_bot.services.security import add_or_update_staff, list_active_admins, remove_staff
from uma_bot.services.size_guide_service import (
    get_category_size_guide,
    get_fields_for_category,
    upsert_size_guide_entry,
)
from uma_bot.services.store_service import (
    SETTING_LABELS,
    add_city,
    delete_city,
    delete_delivery_method,
    delete_payment_method,
    get_setting,
    list_cities,
    list_delivery_methods,
    list_payment_methods,
    set_setting,
    upsert_delivery_method,
    upsert_payment_method,
)

router = Router(name="admin_store")


# ─── Store Settings Root ─────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:store")
async def cb_admin_store(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await render_text(
        callback,
        "⚙️ <b>НАСТРОЙКИ МАГАЗИНА UMA</b>\n━━━━━━━━━━━━━━━━━━\n"
        "Настройте города, тарифы доставки, способы оплаты, условия возврата и контакты:",
        reply_markup=admin_store_menu_kb(),
    )
    await callback.answer()


# ─── Cities ──────────────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:store:cities")
async def cb_admin_cities(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    cities = await list_cities(session, only_active=False)
    await render_text(
        callback,
        f"🏙 <b>ДОСТУПНЫЕ ГОРОДА ДОСТАВКИ</b> ({len(cities)})",
        reply_markup=admin_cities_kb(cities),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:city:add")
async def cb_admin_city_add(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await state.set_state(AdminStoreSettingsStates.adding_city)
    await render_text(callback, "Введите название города (можно несколько через запятую):")
    await callback.answer()


@router.message(AdminStoreSettingsStates.adding_city)
async def msg_admin_city_add(message: Message, session: AsyncSession, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    added = 0
    for part in raw.split(","):
        name = part.strip()
        if name:
            await add_city(session, name)
            added += 1
    await state.set_state(None)
    cities = await list_cities(session, only_active=False)
    await message.answer(
        f"✅ Добавлено городов: {added}.",
        reply_markup=admin_cities_kb(cities),
    )


@router.callback_query(F.data.startswith("adm:city:del:"))
async def cb_admin_city_del(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await delete_city(session, int(callback.data.split(":")[3]))
    cities = await list_cities(session, only_active=False)
    await render_text(callback, f"🏙 <b>ДОСТУПНЫЕ ГОРОДА ДОСТАВКИ</b> ({len(cities)})", reply_markup=admin_cities_kb(cities))
    await callback.answer("Удалено")


# ─── Delivery Methods ────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:store:delivery")
async def cb_admin_delivery(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, currency: str
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    methods = await list_delivery_methods(session, only_active=False)
    await render_text(
        callback,
        f"🚚 <b>СПОСОБЫ И ТАРИФЫ ДОСТАВКИ</b> ({len(methods)})",
        reply_markup=admin_delivery_methods_kb(methods, currency),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:deliv:add")
async def cb_admin_deliv_add(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await state.set_state(AdminStoreSettingsStates.adding_delivery_name)
    await render_text(callback, "Введите название способа доставки (например, <code>Курьерская доставка</code>):")
    await callback.answer()


@router.message(AdminStoreSettingsStates.adding_delivery_name)
async def msg_admin_deliv_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("⚠️ Введите корректное название.")
        return
    await state.update_data(deliv_name=name)
    await state.set_state(AdminStoreSettingsStates.adding_delivery_price)
    await message.answer("Введите стоимость доставки (числом, <code>0</code> если бесплатно):", parse_mode="HTML")


@router.message(AdminStoreSettingsStates.adding_delivery_price)
async def msg_admin_deliv_price(message: Message, state: FSMContext) -> None:
    price = parse_decimal(message.text or "", allow_zero=True)
    if price is None:
        await message.answer("⚠️ Введите неотрицательное число.")
        return
    await state.update_data(deliv_price=str(price))
    await state.set_state(AdminStoreSettingsStates.adding_delivery_days)
    await message.answer("Введите срок доставки (например, <code>1–3 рабочих дня</code> или <code>-</code>):", parse_mode="HTML")


@router.message(AdminStoreSettingsStates.adding_delivery_days)
async def msg_admin_deliv_days(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    await state.update_data(deliv_days="" if raw == "-" else raw)
    await state.set_state(AdminStoreSettingsStates.adding_delivery_free_from)
    await message.answer(
        "Введите сумму заказа для бесплатной доставки (или отправьте <code>-</code>, если нет порога):",
        parse_mode="HTML",
    )


@router.message(AdminStoreSettingsStates.adding_delivery_free_from)
async def msg_admin_deliv_free_from(
    message: Message, session: AsyncSession, state: FSMContext, currency: str
) -> None:
    raw = (message.text or "").strip()
    free_from = None if raw in ("-", "нет", "0") else parse_decimal(raw, allow_zero=False)
    data = await state.get_data()
    await upsert_delivery_method(
        session,
        name=data["deliv_name"],
        price=Decimal(data["deliv_price"]),
        estimated_days=data.get("deliv_days", ""),
        free_from_amount=free_from,
    )
    await state.set_state(None)
    methods = await list_delivery_methods(session, only_active=False)
    await message.answer("✅ Способ доставки сохранён.", reply_markup=admin_delivery_methods_kb(methods, currency))


@router.callback_query(F.data.startswith("adm:deliv:del:"))
async def cb_admin_deliv_del(
    callback: CallbackQuery, session: AsyncSession, settings: Settings, currency: str
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await delete_delivery_method(session, int(callback.data.split(":")[3]))
    methods = await list_delivery_methods(session, only_active=False)
    await render_text(
        callback,
        f"🚚 <b>СПОСОБЫ И ТАРИФЫ ДОСТАВКИ</b> ({len(methods)})",
        reply_markup=admin_delivery_methods_kb(methods, currency),
    )
    await callback.answer("Удалено")


# ─── Payment Methods ─────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:store:payment")
async def cb_admin_payment(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    methods = await list_payment_methods(session, only_active=False)
    await render_text(
        callback,
        f"💳 <b>СПОСОБЫ ОПЛАТЫ</b> ({len(methods)})",
        reply_markup=admin_payment_methods_kb(methods),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:pay:add")
async def cb_admin_pay_add(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await state.set_state(AdminStoreSettingsStates.adding_payment_name)
    await render_text(callback, "Введите название способа оплаты (как он будет показан покупателю):")
    await callback.answer()


@router.message(AdminStoreSettingsStates.adding_payment_name)
async def msg_admin_pay_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("⚠️ Введите корректное название.")
        return
    await state.update_data(pay_name=name)
    await state.set_state(AdminStoreSettingsStates.adding_payment_desc)
    await message.answer("Введите краткое описание способа оплаты (или <code>-</code>):", parse_mode="HTML")


@router.message(AdminStoreSettingsStates.adding_payment_desc)
async def msg_admin_pay_desc(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    await state.update_data(pay_desc="" if raw == "-" else raw)
    await state.set_state(AdminStoreSettingsStates.adding_payment_instructions)
    await message.answer("Введите инструкцию при оформлении заказа (или <code>-</code>):", parse_mode="HTML")


@router.message(AdminStoreSettingsStates.adding_payment_instructions)
async def msg_admin_pay_instr(message: Message, session: AsyncSession, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    data = await state.get_data()
    await upsert_payment_method(
        session,
        name=data["pay_name"],
        description=data.get("pay_desc", ""),
        instructions="" if raw == "-" else raw,
    )
    await state.set_state(None)
    methods = await list_payment_methods(session, only_active=False)
    await message.answer("✅ Способ оплаты сохранён.", reply_markup=admin_payment_methods_kb(methods))


@router.callback_query(F.data.startswith("adm:pay:del:"))
async def cb_admin_pay_del(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await delete_payment_method(session, int(callback.data.split(":")[3]))
    methods = await list_payment_methods(session, only_active=False)
    await render_text(callback, f"💳 <b>СПОСОБЫ ОПЛАТЫ</b> ({len(methods)})", reply_markup=admin_payment_methods_kb(methods))
    await callback.answer("Удалено")


# ─── Key-Value Store Settings (Policies, Contacts, Socials, Special Offers) ──

@router.callback_query(F.data.startswith("adm:store:set:"))
async def cb_admin_setting_edit(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    key = callback.data.split(":")[3]
    label = SETTING_LABELS.get(key, key)
    current = await get_setting(session, key, default="не задано")
    await state.set_state(AdminStoreSettingsStates.editing_setting_value)
    await state.update_data(setting_key=key)
    await render_text(
        callback,
        f"✏️ <b>{escape(label)}</b>\n"
        f"Текущее значение:\n<i>{escape(current)}</i>\n\n"
        f"Отправьте новый текст:",
    )
    await callback.answer()


@router.message(AdminStoreSettingsStates.editing_setting_value)
async def msg_admin_setting_save(message: Message, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    key = data["setting_key"]
    await set_setting(session, key, (message.text or "").strip())
    await state.set_state(None)
    await message.answer("✅ Настройка обновлена.", reply_markup=admin_store_menu_kb())


# ─── Promo Codes ─────────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:promos")
async def cb_admin_promos(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    promos = await list_promo_codes(session)
    await render_text(
        callback,
        f"🎟 <b>ПРОМОКОДЫ И СКИДКИ UMA</b> ({len(promos)})\n"
        f"Нажмите на промокод, чтобы включить/приостановить его:",
        reply_markup=admin_promos_kb(promos),
    )
    await callback.answer()


@router.callback_query(F.data == "adm:promo:new")
async def cb_admin_promo_new(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await state.set_state(AdminPromoCreateStates.code)
    await render_text(callback, "🎟 Введите код промокода (латиница/цифры, например <code>UMA10</code>):")
    await callback.answer()


@router.message(AdminPromoCreateStates.code)
async def msg_promo_code(message: Message, state: FSMContext) -> None:
    ok, res = validate_promo_code_format(message.text or "")
    if not ok:
        await message.answer(f"⚠️ {res}")
        return
    await state.update_data(promo_code=res)
    await state.set_state(AdminPromoCreateStates.discount_type)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Процент (%)", callback_data="adm:promo:type:percent"),
                InlineKeyboardButton(text="💰 Фиксированная сумма", callback_data="adm:promo:type:fixed"),
            ]
        ]
    )
    await message.answer("Выберите тип скидки:", reply_markup=kb)


@router.callback_query(F.data.startswith("adm:promo:type:"), AdminPromoCreateStates.discount_type)
async def cb_promo_type(callback: CallbackQuery, state: FSMContext) -> None:
    dtype = callback.data.split(":")[3]
    await state.update_data(promo_type=dtype)
    await state.set_state(AdminPromoCreateStates.discount_value)
    hint = "процент от 1 до 100" if dtype == DiscountType.PERCENT.value else "сумму скидки"
    await render_text(callback, f"Введите размер скидки ({hint}):")
    await callback.answer()


@router.message(AdminPromoCreateStates.discount_value)
async def msg_promo_value(message: Message, state: FSMContext) -> None:
    val = parse_decimal(message.text or "", allow_zero=False)
    data = await state.get_data()
    if val is None or (data["promo_type"] == "percent" and val > 100):
        await message.answer("⚠️ Введите корректный размер скидки.")
        return
    await state.update_data(promo_val=str(val))
    await state.set_state(AdminPromoCreateStates.min_order)
    await message.answer("Минимальная сумма заказа (или <code>0</code> без ограничения):", parse_mode="HTML")


@router.message(AdminPromoCreateStates.min_order)
async def msg_promo_min_order(message: Message, state: FSMContext) -> None:
    val = parse_decimal(message.text or "", allow_zero=True)
    if val is None:
        await message.answer("⚠️ Введите неотрицательное число.")
        return
    await state.update_data(promo_min=str(val))
    await state.set_state(AdminPromoCreateStates.valid_until)
    await message.answer("Срок действия до даты <code>YYYY-MM-DD</code> (или <code>-</code> бессрочно):", parse_mode="HTML")


@router.message(AdminPromoCreateStates.valid_until)
async def msg_promo_valid_until(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw == "-":
        await state.update_data(promo_until=None)
    else:
        dt = parse_date_yyyy_mm_dd(raw)
        if dt is None:
            await message.answer("⚠️ Формат даты: <code>YYYY-MM-DD</code> или <code>-</code>.", parse_mode="HTML")
            return
        await state.update_data(promo_until=dt.isoformat())
    await state.set_state(AdminPromoCreateStates.max_uses)
    await message.answer("Максимальное количество использований (целое число или <code>-</code> без лимита):", parse_mode="HTML")


@router.message(AdminPromoCreateStates.max_uses)
async def msg_promo_max_uses(message: Message, session: AsyncSession, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    max_uses = None
    if raw != "-":
        parsed = parse_non_negative_int(raw)
        if parsed is None or parsed < 1:
            await message.answer("⚠️ Введите целое число ≥ 1 или <code>-</code>.", parse_mode="HTML")
            return
        max_uses = parsed

    data = await state.get_data()
    from datetime import datetime

    valid_until = datetime.fromisoformat(data["promo_until"]) if data.get("promo_until") else None
    try:
        await create_promo_code(
            session,
            code=data["promo_code"],
            discount_type=data["promo_type"],
            discount_value=Decimal(data["promo_val"]),
            min_order_amount=Decimal(data["promo_min"]),
            valid_until=valid_until,
            max_uses=max_uses,
        )
    except ValueError as exc:
        await state.set_state(None)
        await message.answer(f"⚠️ {exc}")
        return

    await state.set_state(None)
    promos = await list_promo_codes(session)
    await message.answer(f"✅ Промокод <code>{data['promo_code']}</code> создан.", parse_mode="HTML", reply_markup=admin_promos_kb(promos))


@router.callback_query(F.data.startswith("adm:promo:toggle:"))
async def cb_admin_promo_toggle(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await toggle_promo_active(session, int(callback.data.split(":")[3]))
    promos = await list_promo_codes(session)
    await render_text(callback, f"🎟 <b>ПРОМОКОДЫ И СКИДКИ UMA</b> ({len(promos)})", reply_markup=admin_promos_kb(promos))
    await callback.answer("Статус промокода изменён")


@router.callback_query(F.data.startswith("adm:promo:del:"))
async def cb_admin_promo_del(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    await delete_promo_code(session, int(callback.data.split(":")[3]))
    promos = await list_promo_codes(session)
    await render_text(callback, f"🎟 <b>ПРОМОКОДЫ И СКИДКИ UMA</b> ({len(promos)})", reply_markup=admin_promos_kb(promos))
    await callback.answer("Промокод удалён")


# ─── Size Guides Management ──────────────────────────────────────────────────

@router.callback_query(F.data == "adm:size_guides")
async def cb_admin_size_guides(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    cats = await list_categories(session, only_active=True)
    await render_text(
        callback,
        "📏 <b>РЕДАКТИРОВАНИЕ РАЗМЕРНЫХ ТАБЛИЦ</b>\nВыберите категорию одежды:",
        reply_markup=admin_categories_select_kb(cats, "adm:sg:cat"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:sg:cat:"))
async def cb_admin_sg_cat(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    cat_id = int(callback.data.split(":")[3])
    cat = await get_category(session, cat_id)
    if cat is None:
        await callback.answer("Категория не найдена.", show_alert=True)
        return
    entries = await get_category_size_guide(session, cat_id)
    await render_text(
        callback,
        format_size_guide(cat, entries) + "\n\nВыберите размер для редактирования:",
        reply_markup=admin_size_guide_sizes_kb(cat_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:sg:edit:"))
async def cb_admin_sg_edit(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    _, _, _, cat_id_s, size = callback.data.split(":")
    cat = await get_category(session, int(cat_id_s))
    if cat is None:
        await callback.answer("Категория не найдена.", show_alert=True)
        return

    fields = get_fields_for_category(cat.slug)
    template_lines = "\n".join(f"<code>{fname}: значение</code>  ({label})" for fname, label in fields)
    await state.set_state(AdminStoreSettingsStates.editing_size_guide)
    await state.update_data(sg_cat_id=cat.id, sg_size=size)
    await render_text(
        callback,
        f"📏 <b>{escape(cat.name_ru)} — Размер {escape(size)}</b>\n"
        f"Отправьте замеры в формате <code>поле: значение</code> (каждое с новой строки):\n\n"
        f"{template_lines}",
    )
    await callback.answer()


@router.message(AdminStoreSettingsStates.editing_size_guide)
async def msg_admin_sg_save(message: Message, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    cat_id = int(data["sg_cat_id"])
    size = data["sg_size"]

    parsed: dict[str, str] = {}
    valid_keys = {
        "chest",
        "waist",
        "hips",
        "garment_length",
        "sleeve_length",
        "shoulder_width",
        "inseam",
        "extra_notes",
    }
    for line in (message.text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip().lower()
            if k in valid_keys:
                parsed[k] = v.strip()

    if not parsed:
        await message.answer("⚠️ Не распознано ни одного поля. Используйте формат <code>chest: 96-100</code>.", parse_mode="HTML")
        return

    await upsert_size_guide_entry(session, category_id=cat_id, size=size, **parsed)
    await state.set_state(None)
    cat = await get_category(session, cat_id)
    entries = await get_category_size_guide(session, cat_id)
    await message.answer(
        f"✅ Замеры размера <b>{size}</b> сохранены!\n\n" + (format_size_guide(cat, entries) if cat else ""),
        parse_mode="HTML",
        reply_markup=admin_size_guide_sizes_kb(cat_id),
    )


# ─── Staff Management (Owner Only) ───────────────────────────────────────────

@router.callback_query(F.data == "adm:staff")
async def cb_admin_staff(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings, owner_only=True) is None:
        return
    admins = await list_active_admins(session)
    lines = ["🛡 <b>СОТРУДНИКИ И ДОСТУП</b>", "━━━━━━━━━━━━━━━━━━"]
    buttons = [[InlineKeyboardButton(text="➕ Назначить менеджера", callback_data="adm:staff:add")]]
    for a in admins:
        lines.append(f"• <b>{escape(a.full_name)}</b> — {a.role.upper()} (ID: <code>{a.telegram_id}</code>)")
        if a.role != AdminRole.OWNER.value:
            buttons.append(
                [InlineKeyboardButton(text=f"🗑 Удалить {a.full_name}", callback_data=f"adm:staff:del:{a.telegram_id}")]
            )
    buttons.append([InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main")])
    await render_text(callback, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await callback.answer()


@router.callback_query(F.data == "adm:staff:add")
async def cb_admin_staff_add(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings
) -> None:
    if await ensure_admin(callback, session, settings, owner_only=True) is None:
        return
    await state.set_state(AdminStoreSettingsStates.adding_staff_id)
    await render_text(callback, "Введите Telegram User ID сотрудника (число):")
    await callback.answer()


@router.message(AdminStoreSettingsStates.adding_staff_id)
async def msg_admin_staff_id(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("⚠️ Telegram ID должен быть числом.")
        return
    await state.update_data(staff_tg_id=int(raw))
    await state.set_state(AdminStoreSettingsStates.adding_staff_name)
    await message.answer("Введите имя сотрудника:")


@router.message(AdminStoreSettingsStates.adding_staff_name)
async def msg_admin_staff_name(message: Message, session: AsyncSession, state: FSMContext) -> None:
    name = (message.text or "").strip()
    data = await state.get_data()
    await add_or_update_staff(session, int(data["staff_tg_id"]), name or "Менеджер", AdminRole.MANAGER.value)
    await state.set_state(None)
    await message.answer("✅ Сотрудник добавлен.", reply_markup=admin_main_kb())


@router.callback_query(F.data.startswith("adm:staff:del:"))
async def cb_admin_staff_del(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings, owner_only=True) is None:
        return
    tg_id = int(callback.data.split(":")[3])
    await remove_staff(session, tg_id)
    await cb_admin_staff(callback, session, settings)


# ─── Database Backups ────────────────────────────────────────────────────────

@router.callback_query(F.data == "adm:backup")
async def cb_admin_backup(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    backups = list_backups(settings.backup_dir)
    lines = ["💾 <b>РЕЗЕРВНОЕ КОПИРОВАНИЕ БД</b>", "━━━━━━━━━━━━━━━━━━"]
    if backups:
        for b in backups[:8]:
            lines.append(f"• <code>{b['name']}</code> — {b['size_kb']} КБ ({b['created_at']})")
    else:
        lines.append("<i>Резервные копии ещё не создавались.</i>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💾 Создать резервную копию сейчас", callback_data="adm:backup:now")],
            [InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main")],
        ]
    )
    await render_text(callback, "\n".join(lines), reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm:backup:now")
async def cb_admin_backup_now(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    if await ensure_admin(callback, session, settings) is None:
        return
    try:
        path = await create_database_backup(settings)
        await callback.answer(f"✅ Бэкап создан: {path.name}", show_alert=True)
    except Exception as exc:
        await callback.answer(f"⚠️ Ошибка бэкапа: {exc}", show_alert=True)
    await cb_admin_backup(callback, session, settings)

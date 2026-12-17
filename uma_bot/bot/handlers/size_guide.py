"""SIZE GUIDE section handlers (category-specific tables XS–XXL + consultant button)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.customer import size_guide_categories_kb, size_guide_detail_kb
from uma_bot.bot.utils.formatting import format_size_guide
from uma_bot.services.catalog_service import get_category, list_categories
from uma_bot.services.size_guide_service import get_category_size_guide

router = Router(name="size_guide")


@router.callback_query(F.data == "menu:size_guide")
async def cb_size_guide_menu(callback: CallbackQuery, session: AsyncSession) -> None:
    cats = await list_categories(session, only_active=True)
    await render_text(
        callback,
        "📏 <b>SIZE GUIDE — РАЗМЕРНАЯ ТАБЛИЦА UMA</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Размеры: <b>XS · S · M · L · XL · XXL</b>\n\n"
        "Выберите категорию одежды, чтобы посмотреть точные замеры:",
        reply_markup=size_guide_categories_kb(cats),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sg:cat:"))
async def cb_size_guide_category(callback: CallbackQuery, session: AsyncSession) -> None:
    cat_id = int(callback.data.split(":")[2])
    cat = await get_category(session, cat_id)
    if cat is None:
        await callback.answer("Категория не найдена.", show_alert=True)
        return
    entries = await get_category_size_guide(session, cat_id)
    await render_text(
        callback,
        format_size_guide(cat, entries),
        reply_markup=size_guide_detail_kb(),
    )
    await callback.answer()

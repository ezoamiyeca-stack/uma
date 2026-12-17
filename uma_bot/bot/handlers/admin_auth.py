"""Protected Admin authentication (/admin), RBAC guard & session unlock."""

from __future__ import annotations

from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_text
from uma_bot.bot.keyboards.admin import admin_main_kb
from uma_bot.bot.states import AdminAuthStates
from uma_bot.config import Settings
from uma_bot.db.models import AdminUser
from uma_bot.services.security import (
    authenticate_admin,
    get_active_admin,
    is_admin_session_valid,
    logout_admin,
)

router = Router(name="admin_auth")

ADMIN_HEADER = (
    "🛡 <b>ПАНЕЛЬ АДМИНИСТРАТОРА UMA</b>\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "Полное управление каталогом, ценами, остатками, заказами, доставкой и аналитикой."
)


async def ensure_admin(
    target: CallbackQuery | Message,
    session: AsyncSession,
    settings: Settings,
    *,
    owner_only: bool = False,
) -> Optional[AdminUser]:
    """Verify Telegram ID is an authorized admin with an active authenticated session."""
    tg_user = target.from_user
    if tg_user is None:
        return None
    valid, admin = await is_admin_session_valid(session, tg_user.id, settings)
    if not valid or admin is None:
        msg = (
            "🔒 Сессия администратора истекла или доступ запрещён. Введите /admin для входа."
            if admin is not None
            else "⛔ Доступ к административной панели ограничен."
        )
        if isinstance(target, CallbackQuery):
            await target.answer(msg, show_alert=True)
        else:
            await target.answer(msg)
        return None

    if owner_only and admin.role != "owner":
        msg = "⛔ Это действие доступно только владельцу магазина."
        if isinstance(target, CallbackQuery):
            await target.answer(msg, show_alert=True)
        else:
            await target.answer(msg)
        return None
    return admin


@router.message(Command("admin"))
async def cmd_admin(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if message.from_user is None:
        return
    valid, admin = await is_admin_session_valid(session, message.from_user.id, settings)
    if admin is None:
        await message.answer("⛔ У вас нет прав администратора.")
        return

    if valid:
        await state.set_state(None)
        await message.answer(ADMIN_HEADER, parse_mode="HTML", reply_markup=admin_main_kb())
        return

    await state.set_state(AdminAuthStates.waiting_for_passphrase)
    await message.answer(
        "🔐 <b>АВТОРИЗАЦИЯ АДМИНИСТРАТОРА UMA</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Введите пароль администратора для разблокировки панели.\n"
        "<i>Ваше сообщение будет автоматически удалено после проверки.</i>",
        parse_mode="HTML",
    )


@router.message(AdminAuthStates.waiting_for_passphrase)
async def msg_admin_passphrase(
    message: Message,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    if message.from_user is None:
        return
    candidate = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass

    ok, admin = await authenticate_admin(session, message.from_user.id, candidate, settings)
    if not ok or admin is None:
        await message.answer("⛔ Неверный пароль администратора. Попробуйте снова или нажмите /start.")
        return

    await state.set_state(None)
    await message.answer(
        f"✅ Вход выполнен ({admin.full_name} · {admin.role.upper()}).\n\n{ADMIN_HEADER}",
        parse_mode="HTML",
        reply_markup=admin_main_kb(),
    )


@router.callback_query(F.data == "adm:main")
async def cb_admin_main(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
    settings: Settings,
) -> None:
    admin = await ensure_admin(callback, session, settings)
    if admin is None:
        return
    await state.set_state(None)
    await render_text(callback, ADMIN_HEADER, reply_markup=admin_main_kb())
    await callback.answer()


@router.callback_query(F.data == "adm:logout")
async def cb_admin_logout(
    callback: CallbackQuery,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    if callback.from_user:
        await logout_admin(session, callback.from_user.id)
    await state.clear()
    await render_text(callback, "🔒 Вы вышли из панели администратора. Для повторного входа введите /admin.")
    await callback.answer("Сессия завершена")

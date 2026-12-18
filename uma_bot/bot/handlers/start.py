"""Welcome flow, Main Menu & notification consent handlers."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.bot.handlers.common import render_photo_card, render_text
from uma_bot.bot.keyboards.customer import main_menu_kb, product_card_kb, welcome_kb
from uma_bot.bot.utils.formatting import MAIN_MENU_HEADER, WELCOME_TEXT, format_product_card
from uma_bot.config import Settings
from uma_bot.db.models import User, utcnow
from uma_bot.services.branding_service import ensure_welcome_banner
from uma_bot.services.cart_service import get_cart_summary
from uma_bot.services.catalog_service import get_product, is_favorite

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    settings: Settings,
    currency: str,
) -> None:
    await state.clear()
    args = (command.args or "").strip() if command else ""
    if args.startswith("prod_") and args[5:].isdigit():
        product_id = int(args[5:])
        product = await get_product(session, product_id)
        if product is not None:
            fav = await is_favorite(session, db_user.id, product.id)
            photo = product.photos[0] if product.photos else None
            caption = format_product_card(product, currency, photo_index=0)
            kb = product_card_kb(product, is_fav=fav, photo_idx=0, source="catalog")
            sent = await render_photo_card(
                message,
                caption=caption,
                reply_markup=kb,
                telegram_file_id=photo.telegram_file_id if photo else None,
                local_path=photo.local_path if photo else None,
                image_data=photo.image_data if photo else None,
            )
            if photo is not None and not photo.telegram_file_id and sent.photo:
                photo.telegram_file_id = sent.photo[-1].file_id
                await session.flush()
            return

    try:
        banner = ensure_welcome_banner(settings.media_dir / "brand")
        await message.answer_photo(
            photo=FSInputFile(banner),
            caption=WELCOME_TEXT,
            parse_mode="HTML",
            reply_markup=welcome_kb(),
        )
    except Exception:
        await message.answer(
            WELCOME_TEXT,
            parse_mode="HTML",
            reply_markup=welcome_kb(),
        )


@router.callback_query(F.data == "menu:main")
async def cb_main_menu(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
) -> None:
    # Keep active promo code if any, clear transient input states
    data = await state.get_data()
    saved_promo = data.get("cart_promo_code")
    await state.clear()
    if saved_promo:
        await state.update_data(cart_promo_code=saved_promo)

    cart = await get_cart_summary(session, db_user.id)
    await render_text(
        callback,
        MAIN_MENU_HEADER,
        reply_markup=main_menu_kb(
            cart_count=cart.total_quantity,
            marketing_consent=db_user.marketing_consent,
        ),
    )
    await callback.answer()


@router.callback_query(F.data == "notif:toggle")
async def cb_toggle_notifications(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    db_user.marketing_consent = not db_user.marketing_consent
    db_user.consent_updated_at = utcnow()
    await session.flush()

    cart = await get_cart_summary(session, db_user.id)
    status_msg = (
        "Вы подписались на уведомления о новинках, коллекциях и скидках UMA."
        if db_user.marketing_consent
        else "Вы отписались от рекламных уведомлений UMA."
    )
    await render_text(
        callback,
        f"{MAIN_MENU_HEADER}\n\n<i>{status_msg}</i>",
        reply_markup=main_menu_kb(
            cart_count=cart.total_quantity,
            marketing_consent=db_user.marketing_consent,
        ),
    )
    await callback.answer(status_msg, show_alert=False)


@router.callback_query(F.data == "notif:unsub")
async def cb_unsubscribe_notifications(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    db_user.marketing_consent = False
    db_user.consent_updated_at = utcnow()
    await session.flush()
    await callback.answer("Вы успешно отписались от рекламных рассылок UMA.", show_alert=True)


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()

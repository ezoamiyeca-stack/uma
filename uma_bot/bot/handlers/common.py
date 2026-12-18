"""Shared message rendering & photo helpers for UMA Telegram handlers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message


def _safe_caption(caption: str, limit: int = 1024) -> str:
    if len(caption) <= limit:
        return caption
    plain = re.sub(r"<[^>]+>", "", caption)
    return plain[: limit - 3] + "..."


async def render_text(
    target: CallbackQuery | Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Message:
    """Safely render a text message whether the previous message was text or media."""
    if isinstance(target, Message):
        return await target.answer(text, parse_mode="HTML", reply_markup=reply_markup)

    msg = target.message
    if msg is None:
        return await target.bot.send_message(  # type: ignore[union-attr]
            target.from_user.id, text, parse_mode="HTML", reply_markup=reply_markup
        )

    if msg.photo or msg.document or msg.video:
        try:
            await msg.delete()
        except TelegramBadRequest:
            pass
        return await msg.answer(text, parse_mode="HTML", reply_markup=reply_markup)

    try:
        edited = await msg.edit_text(text, parse_mode="HTML", reply_markup=reply_markup)
        if isinstance(edited, Message):
            return edited
        return msg
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return msg
        return await msg.answer(text, parse_mode="HTML", reply_markup=reply_markup)


async def render_photo_card(
    target: CallbackQuery | Message,
    *,
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    telegram_file_id: Optional[str] = None,
    local_path: Optional[str] = None,
    image_data: Optional[bytes] = None,
) -> Message:
    """Render a photo card (by file_id, DB bytes, or local path), falling back cleanly to text."""
    photo_input = None
    if telegram_file_id:
        photo_input = telegram_file_id
    elif image_data:
        photo_input = BufferedInputFile(image_data, filename="uma_product.jpg")
    elif local_path and Path(local_path).exists():
        photo_input = FSInputFile(local_path)

    if photo_input is None:
        return await render_text(target, caption, reply_markup=reply_markup)

    safe_cap = _safe_caption(caption)
    if isinstance(target, CallbackQuery) and target.message:
        try:
            await target.message.delete()
        except TelegramBadRequest:
            pass
        return await target.message.answer_photo(
            photo=photo_input,
            caption=safe_cap,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )

    if isinstance(target, Message):
        return await target.answer_photo(
            photo=photo_input,
            caption=safe_cap,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )

    return await target.bot.send_photo(  # type: ignore[union-attr]
        chat_id=target.from_user.id,
        photo=photo_input,
        caption=safe_cap,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )

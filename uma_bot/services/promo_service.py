"""Promo codes & discount calculation service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.db.models import DiscountType, PromoCode, PromoUsage, utcnow


@dataclass
class PromoValidationResult:
    valid: bool
    promo: Optional[PromoCode] = None
    discount_amount: Decimal = Decimal("0.00")
    error: Optional[str] = None


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def list_promo_codes(session: AsyncSession, only_active: bool = False) -> list[PromoCode]:
    stmt = select(PromoCode).order_by(PromoCode.created_at.desc())
    if only_active:
        stmt = stmt.where(PromoCode.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_promo_by_code(session: AsyncSession, code: str) -> Optional[PromoCode]:
    return await session.scalar(
        select(PromoCode).where(func.upper(PromoCode.code) == code.strip().upper())
    )


async def create_promo_code(
    session: AsyncSession,
    *,
    code: str,
    discount_type: str,
    discount_value: Decimal,
    description: str = "",
    min_order_amount: Decimal = Decimal("0"),
    valid_from: Optional[datetime] = None,
    valid_until: Optional[datetime] = None,
    max_uses: Optional[int] = None,
    max_uses_per_user: int = 1,
) -> PromoCode:
    clean_code = code.strip().upper()
    if not clean_code:
        raise ValueError("Промокод не может быть пустым.")
    if discount_type not in (DiscountType.PERCENT.value, DiscountType.FIXED.value):
        raise ValueError("Тип скидки должен быть percent или fixed.")
    if discount_value <= 0:
        raise ValueError("Размер скидки должен быть больше 0.")
    if discount_type == DiscountType.PERCENT.value and discount_value > 100:
        raise ValueError("Процентная скидка не может превышать 100%.")
    if min_order_amount < 0:
        raise ValueError("Минимальная сумма заказа не может быть отрицательной.")
    if max_uses is not None and max_uses < 1:
        raise ValueError("Лимит использований должен быть >= 1.")

    existing = await get_promo_by_code(session, clean_code)
    if existing:
        raise ValueError(f"Промокод {clean_code} уже существует.")

    promo = PromoCode(
        code=clean_code,
        description=description.strip(),
        discount_type=discount_type,
        discount_value=Decimal(discount_value),
        min_order_amount=Decimal(min_order_amount),
        valid_from=_ensure_utc(valid_from),
        valid_until=_ensure_utc(valid_until),
        max_uses=max_uses,
        max_uses_per_user=max(1, max_uses_per_user),
        is_active=True,
    )
    session.add(promo)
    await session.flush()
    return promo


async def toggle_promo_active(session: AsyncSession, promo_id: int) -> Optional[PromoCode]:
    promo = await session.get(PromoCode, promo_id)
    if promo is None:
        return None
    promo.is_active = not promo.is_active
    await session.flush()
    return promo


async def delete_promo_code(session: AsyncSession, promo_id: int) -> bool:
    promo = await session.get(PromoCode, promo_id)
    if promo is None:
        return False
    await session.delete(promo)
    await session.flush()
    return True


async def validate_promo_code(
    session: AsyncSession,
    code: str,
    user_id: int,
    subtotal: Decimal,
) -> PromoValidationResult:
    clean_code = code.strip().upper()
    if not clean_code:
        return PromoValidationResult(valid=False, error="Введите промокод.")

    promo = await get_promo_by_code(session, clean_code)
    if promo is None or not promo.is_active:
        return PromoValidationResult(valid=False, error="Промокод не найден или неактивен.")

    now = utcnow()
    valid_from = _ensure_utc(promo.valid_from)
    valid_until = _ensure_utc(promo.valid_until)
    if valid_from and now < valid_from:
        return PromoValidationResult(valid=False, error="Срок действия промокода ещё не начался.")
    if valid_until and now > valid_until:
        return PromoValidationResult(valid=False, error="Срок действия промокода истёк.")

    if promo.max_uses is not None and promo.current_uses >= promo.max_uses:
        return PromoValidationResult(valid=False, error="Лимит использований промокода исчерпан.")

    user_uses = await session.scalar(
        select(func.count(PromoUsage.id)).where(
            PromoUsage.promo_id == promo.id,
            PromoUsage.user_id == user_id,
        )
    )
    if (user_uses or 0) >= promo.max_uses_per_user:
        return PromoValidationResult(valid=False, error="Вы уже использовали этот промокод.")

    if subtotal < Decimal(promo.min_order_amount):
        return PromoValidationResult(
            valid=False,
            error=f"Минимальная сумма заказа для промокода: {promo.min_order_amount:,.0f}".replace(",", " "),
        )

    if promo.discount_type == DiscountType.PERCENT.value:
        discount = (subtotal * Decimal(promo.discount_value) / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    else:
        discount = min(Decimal(promo.discount_value), subtotal).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    return PromoValidationResult(valid=True, promo=promo, discount_amount=discount)

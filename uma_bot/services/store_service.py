"""Admin-configured Store Settings: Cities, Delivery Methods, Payment Methods, Policies & Contacts.

All values are set strictly by the store owner/administrator — no fabricated tariffs or payment methods.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.db.models import DeliveryCity, DeliveryMethod, PaymentMethod, StoreSetting, utcnow

# Canonical StoreSetting keys
SETTING_RETURN_POLICY = "return_policy"
SETTING_STORE_CONTACTS = "store_contacts"
SETTING_SOCIAL_LINKS = "social_links"
SETTING_WORKING_HOURS = "working_hours"
SETTING_SPECIAL_OFFER = "special_offer"
SETTING_CURRENCY_SYMBOL = "currency_symbol"

SETTING_LABELS: dict[str, str] = {
    SETTING_RETURN_POLICY: "Условия возврата и обмена",
    SETTING_STORE_CONTACTS: "Контакты магазина",
    SETTING_SOCIAL_LINKS: "Социальные сети и сайт",
    SETTING_WORKING_HOURS: "Режим работы поддержки",
    SETTING_SPECIAL_OFFER: "Специальное предложение / акция",
    SETTING_CURRENCY_SYMBOL: "Символ валюты",
}


# ─── Key-Value Store Settings ────────────────────────────────────────────────

async def get_setting(session: AsyncSession, key: str, default: str = "") -> str:
    row = await session.get(StoreSetting, key)
    return row.value if row is not None else default


async def get_all_settings(session: AsyncSession) -> dict[str, str]:
    rows = (await session.scalars(select(StoreSetting))).all()
    return {r.key: r.value for r in rows}


async def set_setting(session: AsyncSession, key: str, value: str) -> StoreSetting:
    row = await session.get(StoreSetting, key)
    if row is None:
        row = StoreSetting(key=key, value=value.strip())
        session.add(row)
    else:
        row.value = value.strip()
        row.updated_at = utcnow()
    await session.flush()
    return row


# ─── Delivery Cities ─────────────────────────────────────────────────────────

async def list_cities(session: AsyncSession, only_active: bool = True) -> list[DeliveryCity]:
    stmt = select(DeliveryCity).order_by(DeliveryCity.sort_order, DeliveryCity.name)
    if only_active:
        stmt = stmt.where(DeliveryCity.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def add_city(session: AsyncSession, name: str) -> DeliveryCity:
    clean = name.strip()
    if not clean:
        raise ValueError("Название города не может быть пустым.")
    existing = await session.scalar(select(DeliveryCity).where(DeliveryCity.name == clean))
    if existing:
        existing.is_active = True
        await session.flush()
        return existing
    city = DeliveryCity(name=clean, is_active=True)
    session.add(city)
    await session.flush()
    return city


async def delete_city(session: AsyncSession, city_id: int) -> bool:
    city = await session.get(DeliveryCity, city_id)
    if city is None:
        return False
    await session.delete(city)
    await session.flush()
    return True


# ─── Delivery Methods ────────────────────────────────────────────────────────

async def list_delivery_methods(session: AsyncSession, only_active: bool = True) -> list[DeliveryMethod]:
    stmt = select(DeliveryMethod).order_by(DeliveryMethod.sort_order, DeliveryMethod.id)
    if only_active:
        stmt = stmt.where(DeliveryMethod.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def upsert_delivery_method(
    session: AsyncSession,
    *,
    name: str,
    price: Decimal,
    estimated_days: str = "",
    description: str = "",
    free_from_amount: Optional[Decimal] = None,
) -> DeliveryMethod:
    clean = name.strip()
    if not clean:
        raise ValueError("Название способа доставки обязательно.")
    if price < 0:
        raise ValueError("Стоимость доставки не может быть отрицательной.")
    if free_from_amount is not None and free_from_amount < 0:
        raise ValueError("Порог бесплатной доставки не может быть отрицательным.")

    existing = await session.scalar(select(DeliveryMethod).where(DeliveryMethod.name == clean))
    if existing:
        existing.price = Decimal(price)
        existing.estimated_days = estimated_days.strip()
        existing.description = description.strip()
        existing.free_from_amount = Decimal(free_from_amount) if free_from_amount is not None else None
        existing.is_active = True
        await session.flush()
        return existing

    method = DeliveryMethod(
        name=clean,
        price=Decimal(price),
        estimated_days=estimated_days.strip(),
        description=description.strip(),
        free_from_amount=Decimal(free_from_amount) if free_from_amount is not None else None,
        is_active=True,
    )
    session.add(method)
    await session.flush()
    return method


async def delete_delivery_method(session: AsyncSession, method_id: int) -> bool:
    method = await session.get(DeliveryMethod, method_id)
    if method is None:
        return False
    await session.delete(method)
    await session.flush()
    return True


# ─── Payment Methods ─────────────────────────────────────────────────────────

async def list_payment_methods(session: AsyncSession, only_active: bool = True) -> list[PaymentMethod]:
    stmt = select(PaymentMethod).order_by(PaymentMethod.sort_order, PaymentMethod.id)
    if only_active:
        stmt = stmt.where(PaymentMethod.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def upsert_payment_method(
    session: AsyncSession,
    *,
    name: str,
    description: str = "",
    instructions: str = "",
) -> PaymentMethod:
    clean = name.strip()
    if not clean:
        raise ValueError("Название способа оплаты обязательно.")
    existing = await session.scalar(select(PaymentMethod).where(PaymentMethod.name == clean))
    if existing:
        existing.description = description.strip()
        existing.instructions = instructions.strip()
        existing.is_active = True
        await session.flush()
        return existing

    method = PaymentMethod(
        name=clean,
        description=description.strip(),
        instructions=instructions.strip(),
        is_active=True,
    )
    session.add(method)
    await session.flush()
    return method


async def delete_payment_method(session: AsyncSession, method_id: int) -> bool:
    method = await session.get(PaymentMethod, method_id)
    if method is None:
        return False
    await session.delete(method)
    await session.flush()
    return True


async def get_checkout_readiness_issues(session: AsyncSession) -> list[str]:
    """Verify owner has configured cities, delivery methods & payment methods."""
    issues: list[str] = []
    if not await list_cities(session, only_active=True):
        issues.append("Не настроены доступные города доставки.")
    if not await list_delivery_methods(session, only_active=True):
        issues.append("Не настроены способы и тарифы доставки.")
    if not await list_payment_methods(session, only_active=True):
        issues.append("Не настроены способы оплаты.")
    return issues

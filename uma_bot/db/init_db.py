"""Database schema initialization.

IMPORTANT:
Only structural categories and configured owner IDs are seeded here.
NO fake products, fake prices, fake payment methods, fake delivery tariffs,
or fake orders are ever created. All commercial data is entered strictly by
the store owner/administrator via the Telegram Admin Panel or Web Admin Panel.
"""

from __future__ import annotations

import logging
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.db.base import Base, DatabaseManager
from uma_bot.db.models import AdminRole, AdminUser, Category

logger = logging.getLogger(__name__)

# Official UMA Men's Fashion categories from specification
OFFICIAL_CATEGORIES: list[tuple[str, str, str, int]] = [
    ("tshirts", "Футболки", "T-shirts", 1),
    ("polo", "Поло", "Polo shirts", 2),
    ("shirts", "Рубашки", "Shirts", 3),
    ("hoodies", "Худи", "Hoodies", 4),
    ("sweatshirts", "Свитшоты", "Sweatshirts", 5),
    ("trousers", "Брюки", "Trousers", 6),
    ("jeans", "Джинсы", "Jeans", 7),
    ("jackets", "Куртки", "Jackets", 8),
    ("suits", "Костюмы", "Suits", 9),
    ("accessories", "Аксессуары", "Accessories", 10),
]


async def seed_structural_data(session: AsyncSession, owner_ids: Iterable[int] = ()) -> None:
    """Create official UMA categories and sync configured OWNER_IDS."""
    existing_slugs = set((await session.scalars(select(Category.slug))).all())
    for slug, name_ru, name_en, sort_order in OFFICIAL_CATEGORIES:
        if slug not in existing_slugs:
            session.add(
                Category(
                    slug=slug,
                    name_ru=name_ru,
                    name_en=name_en,
                    sort_order=sort_order,
                    is_active=True,
                )
            )

    for tg_id in owner_ids:
        existing_admin = await session.scalar(
            select(AdminUser).where(AdminUser.telegram_id == tg_id)
        )
        if existing_admin is None:
            session.add(
                AdminUser(
                    telegram_id=tg_id,
                    full_name=f"Owner ({tg_id})",
                    role=AdminRole.OWNER.value,
                    is_active=True,
                )
            )
        else:
            existing_admin.role = AdminRole.OWNER.value
            existing_admin.is_active = True

    await session.flush()


async def initialize_database(db_manager: DatabaseManager, owner_ids: Iterable[int] = ()) -> None:
    """Create all tables and ensure structural categories & owners exist."""
    async with db_manager.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with db_manager.session() as session:
        await seed_structural_data(session, owner_ids=owner_ids)

    logger.info("UMA database initialized successfully (structural schema ready).")

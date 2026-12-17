"""Category-specific Size Guide management (XS–XXL), fully editable by admin."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.db.models import STANDARD_SIZES, SizeGuideEntry, utcnow

# Category-tailored measurement columns (field_name, Russian label)
CATEGORY_MEASUREMENT_FIELDS: dict[str, list[tuple[str, str]]] = {
    "tshirts": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
    ],
    "polo": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
    ],
    "shirts": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
        ("extra_notes", "Ворот / примечание"),
    ],
    "hoodies": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
    ],
    "sweatshirts": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
    ],
    "trousers": [
        ("waist", "Обхват талии (см)"),
        ("hips", "Обхват бёдер (см)"),
        ("garment_length", "Длина по внешнему шву (см)"),
        ("inseam", "Длина по внутреннему шву (см)"),
        ("extra_notes", "Посадка / примечание"),
    ],
    "jeans": [
        ("waist", "Обхват талии (см)"),
        ("hips", "Обхват бёдер (см)"),
        ("garment_length", "Длина по внешнему шву (см)"),
        ("inseam", "Длина по внутреннему шву (см)"),
        ("extra_notes", "Размер W/L / примечание"),
    ],
    "jackets": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("hips", "Обхват бёдер (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина изделия (см)"),
        ("sleeve_length", "Длина рукава (см)"),
    ],
    "suits": [
        ("chest", "Обхват груди (см)"),
        ("waist", "Обхват талии (см)"),
        ("hips", "Обхват бёдер (см)"),
        ("shoulder_width", "Ширина плеч (см)"),
        ("garment_length", "Длина пиджака (см)"),
        ("sleeve_length", "Длина рукава (см)"),
        ("inseam", "Внутренний шов брюк (см)"),
    ],
    "accessories": [
        ("waist", "Обхват / длина (см)"),
        ("extra_notes", "Дополнительные замеры"),
    ],
}

DEFAULT_FIELDS: list[tuple[str, str]] = [
    ("chest", "Обхват груди (см)"),
    ("waist", "Обхват талии (см)"),
    ("hips", "Обхват бёдер (см)"),
    ("garment_length", "Длина изделия (см)"),
    ("sleeve_length", "Длина рукава (см)"),
    ("shoulder_width", "Ширина плеч (см)"),
    ("inseam", "Внутренний шов (см)"),
    ("extra_notes", "Доп. параметры"),
]


def get_fields_for_category(slug: str) -> list[tuple[str, str]]:
    return CATEGORY_MEASUREMENT_FIELDS.get(slug, DEFAULT_FIELDS)


async def get_category_size_guide(session: AsyncSession, category_id: int) -> list[SizeGuideEntry]:
    entries = list(
        (
            await session.scalars(
                select(SizeGuideEntry).where(SizeGuideEntry.category_id == category_id)
            )
        ).all()
    )
    order_map = {size: idx for idx, size in enumerate(STANDARD_SIZES)}
    entries.sort(key=lambda e: order_map.get(e.size.upper(), 99))
    return entries


async def upsert_size_guide_entry(
    session: AsyncSession,
    *,
    category_id: int,
    size: str,
    chest: Optional[str] = None,
    waist: Optional[str] = None,
    hips: Optional[str] = None,
    garment_length: Optional[str] = None,
    sleeve_length: Optional[str] = None,
    shoulder_width: Optional[str] = None,
    inseam: Optional[str] = None,
    extra_notes: Optional[str] = None,
) -> SizeGuideEntry:
    clean_size = size.strip().upper()
    if clean_size not in STANDARD_SIZES:
        raise ValueError(f"Допустимые размеры для таблицы: {', '.join(STANDARD_SIZES)}")

    entry = await session.scalar(
        select(SizeGuideEntry).where(
            SizeGuideEntry.category_id == category_id,
            SizeGuideEntry.size == clean_size,
        )
    )
    if entry is None:
        entry = SizeGuideEntry(category_id=category_id, size=clean_size)
        session.add(entry)

    def _clean(v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v if v and v != "-" else None

    entry.chest = _clean(chest)
    entry.waist = _clean(waist)
    entry.hips = _clean(hips)
    entry.garment_length = _clean(garment_length)
    entry.sleeve_length = _clean(sleeve_length)
    entry.shoulder_width = _clean(shoulder_width)
    entry.inseam = _clean(inseam)
    entry.extra_notes = _clean(extra_notes)
    entry.updated_at = utcnow()
    await session.flush()
    return entry


async def delete_size_guide_entry(session: AsyncSession, category_id: int, size: str) -> bool:
    entry = await session.scalar(
        select(SizeGuideEntry).where(
            SizeGuideEntry.category_id == category_id,
            SizeGuideEntry.size == size.strip().upper(),
        )
    )
    if entry is None:
        return False
    await session.delete(entry)
    await session.flush()
    return True

"""Catalog, product, photo, variant, stock, favorite & back-in-stock services."""

from __future__ import annotations

from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from uma_bot.db.models import (
    Category,
    Favorite,
    Product,
    ProductPhoto,
    ProductVariant,
    StockSubscription,
    User,
    utcnow,
)


async def list_categories(session: AsyncSession, only_active: bool = True) -> list[Category]:
    stmt = select(Category).order_by(Category.sort_order, Category.id)
    if only_active:
        stmt = stmt.where(Category.is_active.is_(True))
    return list((await session.scalars(stmt)).all())


async def get_category(session: AsyncSession, category_id: int) -> Optional[Category]:
    return await session.get(Category, category_id)


async def get_category_by_slug(session: AsyncSession, slug: str) -> Optional[Category]:
    return await session.scalar(select(Category).where(Category.slug == slug))


async def count_visible_products_by_category(session: AsyncSession) -> dict[int, int]:
    rows = (
        await session.execute(
            select(Product.category_id, func.count(Product.id))
            .where(Product.is_visible.is_(True), Product.is_deleted.is_(False))
            .group_by(Product.category_id)
        )
    ).all()
    return {cat_id: cnt for cat_id, cnt in rows}


def _product_eager_options():
    return (
        selectinload(Product.category),
        selectinload(Product.photos),
        selectinload(Product.variants),
    )


async def list_products(
    session: AsyncSession,
    *,
    category_id: Optional[int] = None,
    only_visible: bool = True,
    only_new: bool = False,
    only_bestsellers: bool = False,
    only_sale: bool = False,
    search: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Product]:
    stmt = (
        select(Product)
        .options(*_product_eager_options())
        .where(Product.is_deleted.is_(False))
        .order_by(Product.created_at.desc(), Product.id.desc())
    )
    if only_visible:
        stmt = stmt.where(Product.is_visible.is_(True))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if only_new:
        stmt = stmt.where(Product.is_new.is_(True))
    if only_bestsellers:
        stmt = stmt.where(Product.is_bestseller.is_(True))
    if only_sale:
        stmt = stmt.where(
            (Product.is_sale.is_(True))
            | ((Product.discount_price.is_not(None)) & (Product.discount_price < Product.price))
        )
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where((Product.name.ilike(pattern)) | (Product.sku.ilike(pattern)))

    stmt = stmt.limit(limit).offset(offset)
    return list((await session.scalars(stmt)).unique().all())


async def get_product(
    session: AsyncSession,
    product_id: int,
    *,
    include_hidden: bool = False,
) -> Optional[Product]:
    stmt = (
        select(Product)
        .options(*_product_eager_options())
        .where(Product.id == product_id, Product.is_deleted.is_(False))
    )
    if not include_hidden:
        stmt = stmt.where(Product.is_visible.is_(True))
    return await session.scalar(stmt)


async def get_product_by_sku(session: AsyncSession, sku: str) -> Optional[Product]:
    return await session.scalar(
        select(Product)
        .options(*_product_eager_options())
        .where(func.upper(Product.sku) == sku.strip().upper(), Product.is_deleted.is_(False))
    )


async def create_product(
    session: AsyncSession,
    *,
    category_id: int,
    sku: str,
    name: str,
    price: Decimal,
    description: str = "",
    discount_price: Optional[Decimal] = None,
    fabric: str = "",
    care_instructions: str = "",
    is_new: bool = False,
    is_bestseller: bool = False,
    is_sale: bool = False,
    is_visible: bool = True,
) -> Product:
    if price < 0:
        raise ValueError("Цена не может быть отрицательной.")
    if discount_price is not None:
        if discount_price < 0:
            raise ValueError("Цена со скидкой не может быть отрицательной.")
        if discount_price >= price:
            raise ValueError("Цена со скидкой должна быть меньше основной цены.")
        is_sale = True

    clean_sku = sku.strip().upper()
    existing = await session.scalar(select(Product).where(func.upper(Product.sku) == clean_sku))
    if existing and not existing.is_deleted:
        raise ValueError(f"Товар с артикулом {clean_sku} уже существует.")

    product = Product(
        category_id=category_id,
        sku=clean_sku,
        name=name.strip(),
        description=description.strip(),
        price=Decimal(price),
        discount_price=Decimal(discount_price) if discount_price is not None else None,
        fabric=fabric.strip(),
        care_instructions=care_instructions.strip(),
        is_new=is_new,
        is_bestseller=is_bestseller,
        is_sale=is_sale,
        is_visible=is_visible,
    )
    session.add(product)
    await session.flush()
    return await get_product(session, product.id, include_hidden=True)  # type: ignore[return-value]


async def update_product(
    session: AsyncSession,
    product_id: int,
    **fields,
) -> Product:
    product = await get_product(session, product_id, include_hidden=True)
    if product is None:
        raise ValueError("Товар не найден.")

    new_price = fields.get("price", product.price)
    new_discount = fields.get("discount_price", product.discount_price)
    if new_price is not None and Decimal(new_price) < 0:
        raise ValueError("Цена не может быть отрицательной.")
    if new_discount is not None:
        if Decimal(new_discount) < 0:
            raise ValueError("Цена со скидкой не может быть отрицательной.")
        if Decimal(new_discount) >= Decimal(new_price):
            raise ValueError("Цена со скидкой должна быть меньше основной цены.")

    allowed = {
        "category_id",
        "sku",
        "name",
        "description",
        "price",
        "discount_price",
        "fabric",
        "care_instructions",
        "is_new",
        "is_bestseller",
        "is_sale",
        "is_visible",
    }
    for key, val in fields.items():
        if key not in allowed:
            continue
        if key == "sku" and isinstance(val, str):
            val = val.strip().upper()
        elif isinstance(val, str):
            val = val.strip()
        setattr(product, key, val)

    # Auto-sync is_sale if discount_price was explicitly set
    if "discount_price" in fields:
        if fields["discount_price"] is not None:
            product.is_sale = True

    product.updated_at = utcnow()
    await session.flush()
    return await get_product(session, product.id, include_hidden=True)  # type: ignore[return-value]


async def soft_delete_product(session: AsyncSession, product_id: int) -> bool:
    product = await get_product(session, product_id, include_hidden=True)
    if product is None:
        return False
    product.is_deleted = True
    product.is_visible = False
    product.updated_at = utcnow()
    await session.flush()
    return True


async def add_product_photo(
    session: AsyncSession,
    product_id: int,
    *,
    telegram_file_id: Optional[str] = None,
    local_path: Optional[str] = None,
    image_data: Optional[bytes] = None,
    content_type: Optional[str] = None,
) -> ProductPhoto:
    if not telegram_file_id and not local_path and not image_data:
        raise ValueError("Необходимо указать фотографию товара.")
    max_order = await session.scalar(
        select(func.coalesce(func.max(ProductPhoto.sort_order), -1)).where(
            ProductPhoto.product_id == product_id
        )
    )
    photo = ProductPhoto(
        product_id=product_id,
        telegram_file_id=telegram_file_id,
        local_path=local_path,
        image_data=image_data,
        content_type=content_type,
        sort_order=(max_order or 0) + 1,
    )
    session.add(photo)
    await session.flush()
    return photo


async def delete_product_photo(session: AsyncSession, photo_id: int) -> bool:
    photo = await session.get(ProductPhoto, photo_id)
    if photo is None:
        return False
    await session.delete(photo)
    await session.flush()
    return True


async def upsert_variant(
    session: AsyncSession,
    product_id: int,
    size: str,
    color: str,
    stock: int,
) -> tuple[ProductVariant, list[int]]:
    """Create or update a product size/color variant.

    Returns (variant, subscriber_telegram_ids_to_notify) when stock transitions from 0 to >0.
    """
    if stock < 0:
        raise ValueError("Остаток не может быть отрицательным.")
    clean_size = size.strip().upper()
    clean_color = color.strip()
    if not clean_size or not clean_color:
        raise ValueError("Размер и цвет обязательны.")

    variant = await session.scalar(
        select(ProductVariant).where(
            ProductVariant.product_id == product_id,
            func.upper(ProductVariant.size) == clean_size,
            func.lower(ProductVariant.color) == clean_color.lower(),
        )
    )
    was_out_of_stock = False
    if variant is None:
        variant = ProductVariant(
            product_id=product_id,
            size=clean_size,
            color=clean_color,
            stock=stock,
            is_active=True,
        )
        session.add(variant)
        await session.flush()
    else:
        was_out_of_stock = variant.stock == 0
        variant.stock = stock
        variant.is_active = True
        await session.flush()

    notify_tg_ids: list[int] = []
    if was_out_of_stock and stock > 0:
        notify_tg_ids = await pop_stock_subscribers(session, variant.id)

    return variant, notify_tg_ids


async def update_variant_stock(
    session: AsyncSession,
    variant_id: int,
    new_stock: int,
) -> tuple[ProductVariant, list[int]]:
    if new_stock < 0:
        raise ValueError("Остаток не может быть отрицательным.")
    variant = await session.scalar(
        select(ProductVariant)
        .options(selectinload(ProductVariant.product))
        .where(ProductVariant.id == variant_id)
    )
    if variant is None:
        raise ValueError("Вариант товара не найден.")

    was_zero = variant.stock == 0
    variant.stock = new_stock
    await session.flush()

    notify_tg_ids: list[int] = []
    if was_zero and new_stock > 0:
        notify_tg_ids = await pop_stock_subscribers(session, variant.id)

    return variant, notify_tg_ids


async def get_variant(session: AsyncSession, variant_id: int) -> Optional[ProductVariant]:
    return await session.scalar(
        select(ProductVariant)
        .options(
            selectinload(ProductVariant.product).selectinload(Product.photos),
            selectinload(ProductVariant.product).selectinload(Product.variants),
        )
        .where(ProductVariant.id == variant_id)
    )


async def delete_variant(session: AsyncSession, variant_id: int) -> bool:
    variant = await session.get(ProductVariant, variant_id)
    if variant is None:
        return False
    await session.delete(variant)
    await session.flush()
    return True


# ─── Favorites ───────────────────────────────────────────────────────────────

async def toggle_favorite(session: AsyncSession, user_id: int, product_id: int) -> bool:
    """Toggle favorite state. Returns True if added, False if removed."""
    existing = await session.scalar(
        select(Favorite).where(Favorite.user_id == user_id, Favorite.product_id == product_id)
    )
    if existing:
        await session.delete(existing)
        await session.flush()
        return False
    session.add(Favorite(user_id=user_id, product_id=product_id))
    await session.flush()
    return True


async def is_favorite(session: AsyncSession, user_id: int, product_id: int) -> bool:
    existing = await session.scalar(
        select(Favorite.id).where(Favorite.user_id == user_id, Favorite.product_id == product_id)
    )
    return existing is not None


async def list_favorites(session: AsyncSession, user_id: int) -> list[Product]:
    stmt = (
        select(Product)
        .join(Favorite, Favorite.product_id == Product.id)
        .options(*_product_eager_options())
        .where(
            Favorite.user_id == user_id,
            Product.is_visible.is_(True),
            Product.is_deleted.is_(False),
        )
        .order_by(Favorite.created_at.desc())
    )
    return list((await session.scalars(stmt)).unique().all())


# ─── Back-in-stock notifications ─────────────────────────────────────────────

async def subscribe_back_in_stock(session: AsyncSession, user_id: int, variant_id: int) -> bool:
    """Subscribe user to back-in-stock alert. Returns True if newly subscribed, False if already subscribed."""
    variant = await session.get(ProductVariant, variant_id)
    if variant is None:
        raise ValueError("Вариант товара не найден.")
    if variant.stock > 0:
        raise ValueError("Этот размер уже есть в наличии.")

    existing = await session.scalar(
        select(StockSubscription).where(
            StockSubscription.user_id == user_id,
            StockSubscription.variant_id == variant_id,
            StockSubscription.is_notified.is_(False),
        )
    )
    if existing:
        return False
    session.add(StockSubscription(user_id=user_id, variant_id=variant_id, is_notified=False))
    await session.flush()
    return True


async def pop_stock_subscribers(session: AsyncSession, variant_id: int) -> list[int]:
    """Mark pending subscribers as notified and return their Telegram IDs."""
    subs: Sequence[StockSubscription] = (
        await session.scalars(
            select(StockSubscription)
            .options(selectinload(StockSubscription.user))
            .where(
                StockSubscription.variant_id == variant_id,
                StockSubscription.is_notified.is_(False),
            )
        )
    ).all()
    tg_ids: list[int] = []
    now = utcnow()
    for sub in subs:
        sub.is_notified = True
        sub.notified_at = now
        if sub.user and not sub.user.is_blocked:
            tg_ids.append(sub.user.telegram_id)
    await session.flush()
    return tg_ids

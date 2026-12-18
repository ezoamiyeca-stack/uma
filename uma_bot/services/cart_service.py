"""Shopping cart management with real-time pricing, variant switching & stock guards."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from uma_bot.db.models import CartItem, Product, ProductVariant, utcnow
from uma_bot.services.promo_service import validate_promo_code


@dataclass
class CartLineView:
    cart_item_id: int
    product_id: int
    variant_id: int
    product_name: str
    sku: str
    size: str
    color: str
    quantity: int
    available_stock: int
    unit_price: Decimal
    original_price: Decimal
    line_total: Decimal
    photo_file_id: Optional[str] = None
    photo_local_path: Optional[str] = None
    photo_image_data: Optional[bytes] = None
    is_available: bool = True
    availability_issue: Optional[str] = None


@dataclass
class CartSummary:
    lines: list[CartLineView] = field(default_factory=list)
    total_quantity: int = 0
    subtotal: Decimal = Decimal("0.00")
    product_discount_savings: Decimal = Decimal("0.00")
    promo_code: Optional[str] = None
    promo_discount: Decimal = Decimal("0.00")
    promo_error: Optional[str] = None
    total_after_discount: Decimal = Decimal("0.00")
    has_unavailable_items: bool = False


async def _load_user_cart_items(session: AsyncSession, user_id: int) -> list[CartItem]:
    stmt = (
        select(CartItem)
        .options(
            selectinload(CartItem.variant)
            .selectinload(ProductVariant.product)
            .selectinload(Product.photos),
            selectinload(CartItem.variant)
            .selectinload(ProductVariant.product)
            .selectinload(Product.variants),
        )
        .where(CartItem.user_id == user_id)
        .order_by(CartItem.created_at.asc(), CartItem.id.asc())
    )
    return list((await session.scalars(stmt)).unique().all())


async def add_to_cart(
    session: AsyncSession,
    user_id: int,
    variant_id: int,
    quantity: int = 1,
) -> CartItem:
    if quantity < 1:
        raise ValueError("Количество должно быть не менее 1.")

    variant = await session.scalar(
        select(ProductVariant)
        .options(selectinload(ProductVariant.product))
        .where(ProductVariant.id == variant_id)
    )
    if variant is None or not variant.is_active:
        raise ValueError("Выбранный вариант товара не найден.")
    if variant.product is None or not variant.product.is_visible or variant.product.is_deleted:
        raise ValueError("Товар недоступен для заказа.")
    if variant.stock <= 0:
        raise ValueError("Выбранного размера нет в наличии.")

    existing = await session.scalar(
        select(CartItem).where(CartItem.user_id == user_id, CartItem.variant_id == variant_id)
    )
    if existing:
        new_qty = existing.quantity + quantity
        if new_qty > variant.stock:
            raise ValueError(f"Доступно только {variant.stock} шт. этого размера.")
        existing.quantity = new_qty
        existing.updated_at = utcnow()
        existing.reminder_sent_at = None
        await session.flush()
        return existing

    if quantity > variant.stock:
        raise ValueError(f"Доступно только {variant.stock} шт. этого размера.")

    item = CartItem(user_id=user_id, variant_id=variant_id, quantity=quantity)
    session.add(item)
    await session.flush()
    return item


async def update_cart_item_quantity(
    session: AsyncSession,
    user_id: int,
    cart_item_id: int,
    delta: int,
) -> Optional[CartItem]:
    """Increment/decrement quantity. Deletes item if resulting quantity <= 0."""
    item = await session.scalar(
        select(CartItem)
        .options(selectinload(CartItem.variant))
        .where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    if item is None:
        raise ValueError("Позиция в корзине не найдена.")

    new_qty = item.quantity + delta
    if new_qty <= 0:
        await session.delete(item)
        await session.flush()
        return None

    if item.variant is None or item.variant.stock <= 0:
        raise ValueError("Товар закончился на складе.")
    if new_qty > item.variant.stock:
        raise ValueError(f"Максимально доступно: {item.variant.stock} шт.")

    item.quantity = new_qty
    item.updated_at = utcnow()
    item.reminder_sent_at = None
    await session.flush()
    return item


async def change_cart_item_variant(
    session: AsyncSession,
    user_id: int,
    cart_item_id: int,
    new_variant_id: int,
) -> CartItem:
    """Switch size or color of an item in cart, merging if target variant already exists."""
    item = await session.scalar(
        select(CartItem).where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    if item is None:
        raise ValueError("Позиция в корзине не найдена.")

    target = await session.scalar(
        select(ProductVariant)
        .options(selectinload(ProductVariant.product))
        .where(ProductVariant.id == new_variant_id)
    )
    if target is None or not target.is_active or target.stock <= 0:
        raise ValueError("Выбранного варианта нет в наличии.")

    if item.variant_id == new_variant_id:
        return item

    duplicate = await session.scalar(
        select(CartItem).where(CartItem.user_id == user_id, CartItem.variant_id == new_variant_id)
    )
    if duplicate:
        combined_qty = min(duplicate.quantity + item.quantity, target.stock)
        duplicate.quantity = combined_qty
        duplicate.updated_at = utcnow()
        duplicate.reminder_sent_at = None
        await session.delete(item)
        await session.flush()
        return duplicate

    item.variant_id = new_variant_id
    item.quantity = min(item.quantity, target.stock)
    item.updated_at = utcnow()
    item.reminder_sent_at = None
    await session.flush()
    return item


async def remove_cart_item(session: AsyncSession, user_id: int, cart_item_id: int) -> bool:
    item = await session.scalar(
        select(CartItem).where(CartItem.id == cart_item_id, CartItem.user_id == user_id)
    )
    if item is None:
        return False
    await session.delete(item)
    await session.flush()
    return True


async def clear_cart(session: AsyncSession, user_id: int) -> None:
    await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    await session.flush()


async def get_cart_summary(
    session: AsyncSession,
    user_id: int,
    promo_code: Optional[str] = None,
) -> CartSummary:
    items = await _load_user_cart_items(session, user_id)
    summary = CartSummary()

    for item in items:
        variant = item.variant
        product = variant.product if variant else None
        if variant is None or product is None or product.is_deleted or not product.is_visible:
            summary.has_unavailable_items = True
            summary.lines.append(
                CartLineView(
                    cart_item_id=item.id,
                    product_id=product.id if product else 0,
                    variant_id=item.variant_id,
                    product_name=product.name if product else "Недоступный товар",
                    sku=product.sku if product else "—",
                    size=variant.size if variant else "—",
                    color=variant.color if variant else "—",
                    quantity=item.quantity,
                    available_stock=0,
                    unit_price=Decimal("0.00"),
                    original_price=Decimal("0.00"),
                    line_total=Decimal("0.00"),
                    is_available=False,
                    availability_issue="Товар снят с продажи",
                )
            )
            continue

        unit_price = product.effective_price
        original_price = Decimal(product.price)
        line_total = unit_price * item.quantity

        is_available = True
        issue = None
        if variant.stock <= 0:
            is_available = False
            issue = "Нет в наличии"
            summary.has_unavailable_items = True
        elif item.quantity > variant.stock:
            is_available = False
            issue = f"В наличии только {variant.stock} шт."
            summary.has_unavailable_items = True

        first_photo = product.photos[0] if product.photos else None
        summary.lines.append(
            CartLineView(
                cart_item_id=item.id,
                product_id=product.id,
                variant_id=variant.id,
                product_name=product.name,
                sku=product.sku,
                size=variant.size,
                color=variant.color,
                quantity=item.quantity,
                available_stock=variant.stock,
                unit_price=unit_price,
                original_price=original_price,
                line_total=line_total,
                photo_file_id=first_photo.telegram_file_id if first_photo else None,
                photo_local_path=first_photo.local_path if first_photo else None,
                photo_image_data=first_photo.image_data if first_photo else None,
                is_available=is_available,
                availability_issue=issue,
            )
        )
        summary.total_quantity += item.quantity
        summary.subtotal += line_total
        if original_price > unit_price:
            summary.product_discount_savings += (original_price - unit_price) * item.quantity

    if promo_code and summary.subtotal > 0:
        res = await validate_promo_code(session, promo_code, user_id, summary.subtotal)
        if res.valid and res.promo:
            summary.promo_code = res.promo.code
            summary.promo_discount = res.discount_amount
        else:
            summary.promo_error = res.error

    summary.total_after_discount = max(Decimal("0.00"), summary.subtotal - summary.promo_discount)
    return summary

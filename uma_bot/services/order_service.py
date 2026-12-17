"""Order creation (idempotent + atomic stock deduction), queries & status lifecycle."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from uma_bot.db.models import (
    ACTIVE_ORDER_STATUSES,
    CartItem,
    DeliveryCity,
    DeliveryMethod,
    Order,
    OrderItem,
    OrderStatus,
    PaymentMethod,
    Product,
    ProductVariant,
    PromoUsage,
    User,
    utcnow,
)
from uma_bot.services.cart_service import clear_cart
from uma_bot.services.promo_service import validate_promo_code


@dataclass
class CheckoutItemRequest:
    variant_id: int
    quantity: int


@dataclass
class OrderCreationResult:
    order: Order
    already_existed: bool


async def _generate_unique_order_number(session: AsyncSession) -> str:
    date_part = utcnow().strftime("%Y%m%d")
    for _ in range(10):
        suffix = secrets.token_hex(2).upper()
        candidate = f"UMA-{date_part}-{suffix}"
        exists = await session.scalar(select(Order.id).where(Order.order_number == candidate))
        if exists is None:
            return candidate
    return f"UMA-{date_part}-{secrets.token_hex(4).upper()}"


def calculate_delivery_fee(delivery_method: DeliveryMethod, order_amount_after_discount: Decimal) -> Decimal:
    if (
        delivery_method.free_from_amount is not None
        and order_amount_after_discount >= Decimal(delivery_method.free_from_amount)
    ):
        return Decimal("0.00")
    return Decimal(delivery_method.price)


async def create_order_idempotent(
    session: AsyncSession,
    *,
    user_id: int,
    idempotency_key: str,
    customer_name: str,
    customer_phone: str,
    city_id: int,
    delivery_address: str,
    delivery_method_id: int,
    payment_method_id: int,
    promo_code: Optional[str] = None,
    direct_items: Optional[list[CheckoutItemRequest]] = None,
    notes: Optional[str] = None,
) -> OrderCreationResult:
    """Atomically create an order with full idempotency and single-deduction stock guard.

    If `idempotency_key` was already processed, returns the existing Order WITHOUT
    re-creating it or re-deducting stock.
    """
    if not idempotency_key:
        raise ValueError("Отсутствует ключ идемпотентности заказа.")

    # 1. Idempotency check
    existing_order = await session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .where(Order.idempotency_key == idempotency_key)
    )
    if existing_order is not None:
        return OrderCreationResult(order=existing_order, already_existed=True)

    # 2. Validate admin-configured city, delivery method & payment method
    city = await session.scalar(
        select(DeliveryCity).where(DeliveryCity.id == city_id, DeliveryCity.is_active.is_(True))
    )
    if city is None:
        raise ValueError("Выбранный город доставки недоступен.")

    delivery_method = await session.scalar(
        select(DeliveryMethod).where(
            DeliveryMethod.id == delivery_method_id, DeliveryMethod.is_active.is_(True)
        )
    )
    if delivery_method is None:
        raise ValueError("Выбранный способ доставки недоступен.")

    payment_method = await session.scalar(
        select(PaymentMethod).where(
            PaymentMethod.id == payment_method_id, PaymentMethod.is_active.is_(True)
        )
    )
    if payment_method is None:
        raise ValueError("Выбранный способ оплаты недоступен.")

    # 3. Resolve requested items (either Buy Now direct items or user's cart)
    requested: list[CheckoutItemRequest] = []
    from_cart = direct_items is None
    if direct_items is not None:
        requested = direct_items
    else:
        cart_rows = (
            await session.scalars(select(CartItem).where(CartItem.user_id == user_id))
        ).all()
        requested = [CheckoutItemRequest(variant_id=c.variant_id, quantity=c.quantity) for c in cart_rows]

    if not requested:
        raise ValueError("Корзина пуста. Добавьте товары перед оформлением заказа.")

    # 4. Load variants & verify stock strictly
    variant_ids = [r.variant_id for r in requested]
    variants_list = (
        await session.scalars(
            select(ProductVariant)
            .options(selectinload(ProductVariant.product))
            .where(ProductVariant.id.in_(variant_ids))
        )
    ).all()
    variant_map = {v.id: v for v in variants_list}

    order_items_to_create: list[OrderItem] = []
    subtotal = Decimal("0.00")

    for req in requested:
        if req.quantity < 1:
            raise ValueError("Некорректное количество товара.")
        variant = variant_map.get(req.variant_id)
        if variant is None or not variant.is_active:
            raise ValueError("Один из выбранных товаров больше недоступен.")
        product: Optional[Product] = variant.product
        if product is None or product.is_deleted or not product.is_visible:
            raise ValueError(f"Товар «{product.name if product else req.variant_id}» снят с продажи.")
        if variant.stock < req.quantity:
            raise ValueError(
                f"Недостаточно остатков для «{product.name}» ({variant.size}, {variant.color}): "
                f"в наличии {variant.stock} шт."
            )

        unit_price = product.effective_price
        original_price = Decimal(product.price)
        line_total = unit_price * req.quantity
        subtotal += line_total

        order_items_to_create.append(
            OrderItem(
                product_id=product.id,
                variant_id=variant.id,
                product_name=product.name,
                product_sku=product.sku,
                size=variant.size,
                color=variant.color,
                unit_price=unit_price,
                original_price=original_price,
                quantity=req.quantity,
                line_total=line_total,
            )
        )

    # 5. Validate & calculate promo code discount
    discount_amount = Decimal("0.00")
    promo_obj = None
    promo_code_used = None
    if promo_code:
        promo_res = await validate_promo_code(session, promo_code, user_id, subtotal)
        if not promo_res.valid or promo_res.promo is None:
            raise ValueError(promo_res.error or "Промокод недействителен.")
        promo_obj = promo_res.promo
        promo_code_used = promo_obj.code
        discount_amount = promo_res.discount_amount

    amount_after_discount = max(Decimal("0.00"), subtotal - discount_amount)
    delivery_fee = calculate_delivery_fee(delivery_method, amount_after_discount)
    total_amount = amount_after_discount + delivery_fee

    # 6. Deduct stock atomically once
    for req in requested:
        variant = variant_map[req.variant_id]
        variant.stock -= req.quantity

    # 7. Persist Order & OrderItems
    order_number = await _generate_unique_order_number(session)
    order = Order(
        order_number=order_number,
        idempotency_key=idempotency_key,
        user_id=user_id,
        status=OrderStatus.ACCEPTED.value,
        customer_name=customer_name.strip(),
        customer_phone=customer_phone.strip(),
        city_name=city.name,
        delivery_address=delivery_address.strip(),
        delivery_method_name=delivery_method.name,
        payment_method_name=payment_method.name,
        subtotal=subtotal,
        discount_amount=discount_amount,
        promo_code_used=promo_code_used,
        delivery_fee=delivery_fee,
        total_amount=total_amount,
        stock_deducted=True,
        stock_restored=False,
        notes=notes,
        items=order_items_to_create,
    )
    session.add(order)
    await session.flush()

    # 8. Record promo usage & update user's saved phone
    if promo_obj is not None:
        promo_obj.current_uses += 1
        session.add(PromoUsage(promo_id=promo_obj.id, user_id=user_id, order_id=order.id))

    user = await session.get(User, user_id)
    if user is not None:
        user.phone = customer_phone.strip()

    # 9. Clear cart if order came from cart
    if from_cart:
        await clear_cart(session, user_id)

    await session.flush()

    loaded = await get_order_by_id(session, order.id)
    return OrderCreationResult(order=loaded or order, already_existed=False)


async def get_order_by_id(session: AsyncSession, order_id: int) -> Optional[Order]:
    return await session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .where(Order.id == order_id)
    )


async def get_order_by_number(session: AsyncSession, order_number: str) -> Optional[Order]:
    return await session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .where(func.upper(Order.order_number) == order_number.strip().upper())
    )


async def list_user_orders(
    session: AsyncSession,
    user_id: int,
    *,
    active_only: Optional[bool] = None,
) -> list[Order]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == user_id)
        .order_by(Order.created_at.desc())
    )
    if active_only is True:
        stmt = stmt.where(Order.status.in_(ACTIVE_ORDER_STATUSES))
    elif active_only is False:
        stmt = stmt.where(Order.status.not_in(ACTIVE_ORDER_STATUSES))
    return list((await session.scalars(stmt)).unique().all())


async def list_all_orders(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Order]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .order_by(Order.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if status:
        stmt = stmt.where(Order.status == status)
    return list((await session.scalars(stmt)).unique().all())


async def update_order_status(
    session: AsyncSession,
    order_id: int,
    new_status: str,
) -> tuple[Order, bool]:
    """Update order status. Returns (order, status_changed).

    Safely restores stock ONCE if order transitions to 'cancelled' and stock was deducted.
    Never deducts stock a second time.
    """
    valid_statuses = {s.value for s in OrderStatus}
    if new_status not in valid_statuses:
        raise ValueError(f"Некорректный статус заказа: {new_status}")

    order = await get_order_by_id(session, order_id)
    if order is None:
        raise ValueError("Заказ не найден.")

    if order.status == new_status:
        return order, False

    old_status = order.status
    order.status = new_status
    order.updated_at = utcnow()

    # Restore stock exactly once if cancelled
    if new_status == OrderStatus.CANCELLED.value and order.stock_deducted and not order.stock_restored:
        for item in order.items:
            if item.variant_id:
                variant = await session.get(ProductVariant, item.variant_id)
                if variant is not None:
                    variant.stock += item.quantity
        order.stock_restored = True

    # If a previously cancelled order is re-opened (rare admin action), re-deduct only if stock was restored
    if old_status == OrderStatus.CANCELLED.value and new_status != OrderStatus.CANCELLED.value and order.stock_restored:
        for item in order.items:
            if item.variant_id:
                variant = await session.get(ProductVariant, item.variant_id)
                if variant is None or variant.stock < item.quantity:
                    raise ValueError(
                        f"Недостаточно остатков для восстановления заказа: {item.product_name} ({item.size})."
                    )
        for item in order.items:
            if item.variant_id:
                variant = await session.get(ProductVariant, item.variant_id)
                if variant is not None:
                    variant.stock -= item.quantity
        order.stock_restored = False

    await session.flush()
    return order, True

"""Business analytics & inventory reporting service for UMA Store."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.db.models import (
    Order,
    OrderItem,
    OrderStatus,
    Product,
    ProductVariant,
    User,
    utcnow,
)


@dataclass
class AnalyticsReport:
    total_orders: int = 0
    orders_by_status: dict[str, int] = field(default_factory=dict)
    total_revenue: Decimal = Decimal("0.00")
    average_order_value: Decimal = Decimal("0.00")
    total_customers: int = 0
    new_customers_7d: int = 0
    new_customers_30d: int = 0
    marketing_opted_in: int = 0
    popular_products: list[tuple[str, str, int, Decimal]] = field(default_factory=list)
    top_sizes: list[tuple[str, int]] = field(default_factory=list)
    total_stock_units: int = 0
    low_stock_variants: list[tuple[str, str, str, str, int]] = field(default_factory=list)
    out_of_stock_count: int = 0


async def build_analytics_report(
    session: AsyncSession,
    low_stock_threshold: int = 3,
) -> AnalyticsReport:
    report = AnalyticsReport()
    now = utcnow()

    # Orders & status distribution
    status_rows = (
        await session.execute(
            select(Order.status, func.count(Order.id)).group_by(Order.status)
        )
    ).all()
    for status, cnt in status_rows:
        report.orders_by_status[status] = cnt
        report.total_orders += cnt

    # Revenue (excluding cancelled orders)
    rev_row = (
        await session.execute(
            select(
                func.coalesce(func.sum(Order.total_amount), 0),
                func.count(Order.id),
            ).where(Order.status != OrderStatus.CANCELLED.value)
        )
    ).one()
    report.total_revenue = Decimal(str(rev_row[0] or 0))
    non_cancelled_orders = int(rev_row[1] or 0)
    if non_cancelled_orders > 0:
        report.average_order_value = (report.total_revenue / non_cancelled_orders).quantize(
            Decimal("0.01")
        )

    # Customers
    report.total_customers = int((await session.scalar(select(func.count(User.id)))) or 0)
    report.new_customers_7d = int(
        (
            await session.scalar(
                select(func.count(User.id)).where(User.created_at >= now - timedelta(days=7))
            )
        )
        or 0
    )
    report.new_customers_30d = int(
        (
            await session.scalar(
                select(func.count(User.id)).where(User.created_at >= now - timedelta(days=30))
            )
        )
        or 0
    )
    report.marketing_opted_in = int(
        (
            await session.scalar(
                select(func.count(User.id)).where(
                    User.marketing_consent.is_(True), User.is_blocked.is_(False)
                )
            )
        )
        or 0
    )

    # Popular products (non-cancelled orders)
    pop_rows = (
        await session.execute(
            select(
                OrderItem.product_name,
                OrderItem.product_sku,
                func.sum(OrderItem.quantity).label("qty"),
                func.sum(OrderItem.line_total).label("rev"),
            )
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.status != OrderStatus.CANCELLED.value)
            .group_by(OrderItem.product_name, OrderItem.product_sku)
            .order_by(desc("qty"))
            .limit(10)
        )
    ).all()
    report.popular_products = [
        (name, sku, int(qty or 0), Decimal(str(rev or 0))) for name, sku, qty, rev in pop_rows
    ]

    # Most demanded sizes
    size_rows = (
        await session.execute(
            select(
                OrderItem.size,
                func.sum(OrderItem.quantity).label("qty"),
            )
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.status != OrderStatus.CANCELLED.value)
            .group_by(OrderItem.size)
            .order_by(desc("qty"))
            .limit(10)
        )
    ).all()
    report.top_sizes = [(size, int(qty or 0)) for size, qty in size_rows]

    # Inventory report
    report.total_stock_units = int(
        (
            await session.scalar(
                select(func.coalesce(func.sum(ProductVariant.stock), 0))
                .join(Product, Product.id == ProductVariant.product_id)
                .where(Product.is_deleted.is_(False), ProductVariant.is_active.is_(True))
            )
        )
        or 0
    )
    report.out_of_stock_count = int(
        (
            await session.scalar(
                select(func.count(ProductVariant.id))
                .join(Product, Product.id == ProductVariant.product_id)
                .where(
                    Product.is_deleted.is_(False),
                    ProductVariant.is_active.is_(True),
                    ProductVariant.stock == 0,
                )
            )
        )
        or 0
    )
    low_rows = (
        await session.execute(
            select(
                Product.name,
                Product.sku,
                ProductVariant.size,
                ProductVariant.color,
                ProductVariant.stock,
            )
            .join(Product, Product.id == ProductVariant.product_id)
            .where(
                Product.is_deleted.is_(False),
                ProductVariant.is_active.is_(True),
                ProductVariant.stock <= low_stock_threshold,
            )
            .order_by(ProductVariant.stock.asc(), Product.name.asc())
            .limit(20)
        )
    ).all()
    report.low_stock_variants = [
        (name, sku, size, color, int(stock)) for name, sku, size, color, stock in low_rows
    ]

    return report

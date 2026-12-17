"""End-to-end business logic verification covering every UMA store requirement."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.db.models import (
    CartItem,
    DiscountType,
    OrderStatus,
    SupportTopic,
    User,
    utcnow,
)
from uma_bot.services.analytics_service import build_analytics_report
from uma_bot.services.backup_service import create_database_backup, list_backups
from uma_bot.services.branding_service import ensure_welcome_banner
from uma_bot.services.cart_service import (
    add_to_cart,
    change_cart_item_variant,
    get_cart_summary,
    update_cart_item_quantity,
)
from uma_bot.services.catalog_service import (
    add_product_photo,
    create_product,
    get_category_by_slug,
    list_categories,
    list_favorites,
    list_products,
    subscribe_back_in_stock,
    toggle_favorite,
    update_product,
    update_variant_stock,
    upsert_variant,
)
from uma_bot.services.notification_service import (
    process_abandoned_cart_reminders,
    send_marketing_broadcast,
)
from uma_bot.services.order_service import (
    create_order_idempotent,
    list_user_orders,
    update_order_status,
)
from uma_bot.services.promo_service import create_promo_code, validate_promo_code
from uma_bot.services.security import (
    add_or_update_staff,
    authenticate_admin,
    hash_secret,
    is_admin_session_valid,
    remove_staff,
    verify_secret,
)
from uma_bot.services.size_guide_service import get_category_size_guide, upsert_size_guide_entry
from uma_bot.services.store_service import (
    SETTING_RETURN_POLICY,
    SETTING_STORE_CONTACTS,
    add_city,
    get_checkout_readiness_issues,
    list_delivery_methods,
    list_payment_methods,
    set_setting,
    upsert_delivery_method,
    upsert_payment_method,
)
from uma_bot.services.support_service import close_ticket, create_ticket, reply_to_ticket


@pytest.mark.asyncio
async def test_clean_initial_database_has_no_fake_commerce_data(db_manager: DatabaseManager):
    """Verify Spec Sections 5, 10, 17: 10 official categories exist, zero fabricated products/prices/payments."""
    async with db_manager.session() as session:
        cats = await list_categories(session)
        assert len(cats) == 10
        assert {c.slug for c in cats} == {
            "tshirts", "polo", "shirts", "hoodies", "sweatshirts",
            "trousers", "jeans", "jackets", "suits", "accessories",
        }
        assert await list_products(session, only_visible=False) == []
        assert await list_delivery_methods(session, only_active=False) == []
        assert await list_payment_methods(session, only_active=False) == []
        issues = await get_checkout_readiness_issues(session)
        assert len(issues) == 3


@pytest.mark.asyncio
async def test_full_customer_and_admin_commerce_lifecycle(
    db_manager: DatabaseManager,
    test_settings: Settings,
):
    """Verify full lifecycle: Admin setup -> Catalog -> Favorites -> Cart -> Promo -> Order -> Idempotency -> Stock -> Support -> Analytics -> Backup."""
    # 1. Security & Admin auth
    hashed = hash_secret("top-secret")
    assert verify_secret("top-secret", hashed)
    assert not verify_secret("wrong", hashed)

    async with db_manager.session() as session:
        ok_bad, _ = await authenticate_admin(session, 900001, "wrong-pass", test_settings)
        assert not ok_bad
        ok_good, admin = await authenticate_admin(session, 900001, test_settings.admin_passphrase, test_settings)
        assert ok_good and admin is not None and admin.role == "owner"
        valid, _ = await is_admin_session_valid(session, 900001, test_settings)
        assert valid

        # Add & remove staff manager
        mgr = await add_or_update_staff(session, 900002, "Менеджер Иван")
        assert mgr.role == "manager"
        assert await remove_staff(session, 900002) is True
        # Owner cannot be removed by manager deletion
        assert await remove_staff(session, 900001) is False

        # 2. Admin configures Store Settings (cities, delivery, payment, size guides)
        city = await add_city(session, "Москва")
        deliv = await upsert_delivery_method(
            session,
            name="Курьерская доставка",
            price=Decimal("500.00"),
            estimated_days="1–2 дня",
            free_from_amount=Decimal("15000.00"),
        )
        pay = await upsert_payment_method(
            session,
            name="Оплата при получении",
            description="Картой или наличными курьеру",
        )
        await set_setting(session, SETTING_RETURN_POLICY, "Возврат в течение 14 дней.")
        await set_setting(session, SETTING_STORE_CONTACTS, "support@uma-menswear.example")
        assert await get_checkout_readiness_issues(session) == []

        tshirts = await get_category_by_slug(session, "tshirts")
        assert tshirts is not None
        await upsert_size_guide_entry(
            session,
            category_id=tshirts.id,
            size="L",
            chest="104–108",
            waist="90–94",
            garment_length="72",
            sleeve_length="23",
        )
        sg_entries = await get_category_size_guide(session, tshirts.id)
        assert len(sg_entries) == 1 and sg_entries[0].chest == "104–108"

        # 3. Admin creates Product, Photos & Variants (including an out-of-stock size)
        product = await create_product(
            session,
            category_id=tshirts.id,
            sku="UMA-TS-101",
            name="UMA Heavyweight Tee",
            description="Премиальный плотный хлопок свободного кроя.",
            price=Decimal("4900.00"),
            fabric="100% органический хлопок, 260 г/м²",
            care_instructions="Стирка при 30°C",
            is_new=True,
        )
        await add_product_photo(session, product.id, telegram_file_id="FAKE_TG_FILE_ID_1")
        v_m_navy, _ = await upsert_variant(session, product.id, "M", "Тёмно-синий", stock=5)
        v_l_navy, _ = await upsert_variant(session, product.id, "L", "Тёмно-синий", stock=3)
        v_xl_white, _ = await upsert_variant(session, product.id, "XL", "Белый", stock=0)

        # Create customer users
        buyer = User(telegram_id=500001, username="alex_buyer", first_name="Алексей", marketing_consent=True)
        buyer2 = User(telegram_id=500002, username="no_spam", first_name="Дмитрий", marketing_consent=False)
        session.add_all([buyer, buyer2])
        await session.flush()

        # 4. Favorites
        assert await toggle_favorite(session, buyer.id, product.id) is True
        assert len(await list_favorites(session, buyer.id)) == 1

        # 5. Out-of-stock guard + Back-in-stock subscription
        with pytest.raises(ValueError, match="нет в наличии"):
            await add_to_cart(session, buyer.id, v_xl_white.id, quantity=1)

        assert await subscribe_back_in_stock(session, buyer.id, v_xl_white.id) is True
        # Duplicate subscription returns False
        assert await subscribe_back_in_stock(session, buyer.id, v_xl_white.id) is False

        # Admin restocks XL White from 0 -> 4 -> buyer should be popped for notification!
        _, notify_ids = await update_variant_stock(session, v_xl_white.id, 4)
        assert notify_ids == [buyer.telegram_id]

        # 6. Cart operations + Real-time Price Update propagation
        cart_item = await add_to_cart(session, buyer.id, v_m_navy.id, quantity=2)
        summary = await get_cart_summary(session, buyer.id)
        assert summary.subtotal == Decimal("9800.00")

        # Admin applies discount price -> cart reflects new price immediately!
        await update_product(session, product.id, discount_price=Decimal("4000.00"))
        summary_disc = await get_cart_summary(session, buyer.id)
        assert summary_disc.subtotal == Decimal("8000.00")
        assert summary_disc.product_discount_savings == Decimal("1800.00")

        # Switch size M -> L in cart and adjust qty
        switched = await change_cart_item_variant(session, buyer.id, cart_item.id, v_l_navy.id)
        assert switched.variant_id == v_l_navy.id
        with pytest.raises(ValueError, match="Максимально доступно"):
            await update_cart_item_quantity(session, buyer.id, switched.id, +5)

        # 7. Promo Codes (valid, expired, min order)
        await create_promo_code(
            session,
            code="UMA10",
            discount_type=DiscountType.PERCENT.value,
            discount_value=Decimal("10"),
            min_order_amount=Decimal("5000"),
            valid_until=utcnow() + timedelta(days=7),
            max_uses=50,
        )
        await create_promo_code(
            session,
            code="EXPIRED",
            discount_type=DiscountType.FIXED.value,
            discount_value=Decimal("1000"),
            valid_until=utcnow() - timedelta(days=1),
        )
        res_exp = await validate_promo_code(session, "EXPIRED", buyer.id, Decimal("8000"))
        assert not res_exp.valid
        res_ok = await validate_promo_code(session, "UMA10", buyer.id, Decimal("8000"))
        assert res_ok.valid and res_ok.discount_amount == Decimal("800.00")

        # 8. Idempotent Order Creation & Single Stock Deduction
        idem_key = "checkout-token-unique-1"
        res1 = await create_order_idempotent(
            session,
            user_id=buyer.id,
            idempotency_key=idem_key,
            customer_name="Алексей Петров",
            customer_phone="+7 999 111-22-33",
            city_id=city.id,
            delivery_address="ул. Тверская, д. 10, кв. 5",
            delivery_method_id=deliv.id,
            payment_method_id=pay.id,
            promo_code="UMA10",
        )
        assert not res1.already_existed
        order = res1.order
        assert order.order_number.startswith("UMA-")
        assert order.subtotal == Decimal("8000.00")
        assert order.discount_amount == Decimal("800.00")
        assert order.delivery_fee == Decimal("500.00")
        assert order.total_amount == Decimal("7700.00")
        assert order.stock_deducted is True

        # Stock for L Navy was 3, bought 2 -> remaining MUST be 1
        await session.refresh(v_l_navy)
        assert v_l_navy.stock == 1

        # Cart must now be empty
        assert (await get_cart_summary(session, buyer.id)).lines == []

        # Duplicate submission with SAME idempotency_key -> returns SAME order, stock NOT deducted again!
        res2 = await create_order_idempotent(
            session,
            user_id=buyer.id,
            idempotency_key=idem_key,
            customer_name="Алексей Петров",
            customer_phone="+7 999 111-22-33",
            city_id=city.id,
            delivery_address="ул. Тверская, д. 10, кв. 5",
            delivery_method_id=deliv.id,
            payment_method_id=pay.id,
            promo_code="UMA10",
        )
        assert res2.already_existed is True
        assert res2.order.id == order.id
        await session.refresh(v_l_navy)
        assert v_l_navy.stock == 1

        # 9. Order Status Transitions & Cancellation Stock Restoration (once only!)
        _, changed = await update_order_status(session, order.id, OrderStatus.CONFIRMED.value)
        assert changed is True
        _, changed_same = await update_order_status(session, order.id, OrderStatus.CONFIRMED.value)
        assert changed_same is False

        assert len(await list_user_orders(session, buyer.id, active_only=True)) == 1
        assert len(await list_user_orders(session, buyer.id, active_only=False)) == 0

        # Cancel -> restores 2 units back to stock (1 + 2 = 3)
        cancelled_order, _ = await update_order_status(session, order.id, OrderStatus.CANCELLED.value)
        assert cancelled_order.stock_restored is True
        await session.refresh(v_l_navy)
        assert v_l_navy.stock == 3
        assert len(await list_user_orders(session, buyer.id, active_only=False)) == 1

        # Create a second delivered order for analytics verification
        await add_to_cart(session, buyer.id, v_m_navy.id, quantity=1)
        res_delivered = await create_order_idempotent(
            session,
            user_id=buyer.id,
            idempotency_key="checkout-token-unique-2",
            customer_name="Алексей Петров",
            customer_phone="+7 999 111-22-33",
            city_id=city.id,
            delivery_address="ул. Арбат, д. 1",
            delivery_method_id=deliv.id,
            payment_method_id=pay.id,
        )
        await update_order_status(session, res_delivered.order.id, OrderStatus.DELIVERED.value)

        # 10. Marketing broadcast respects consent strictly (buyer=True, buyer2=False -> recipients=1)
        bc_log = await send_marketing_broadcast(
            None,
            session,
            admin_telegram_id=900001,
            category="new_collection",
            message_text="Новая осенняя капсула UMA уже в каталоге.",
        )
        assert bc_log.recipients_count == 1

        # 11. Abandoned cart reminder marks stale cart items
        stale = await add_to_cart(session, buyer2.id, v_m_navy.id, quantity=1)
        stale.updated_at = utcnow() - timedelta(hours=5)
        await session.flush()
        await process_abandoned_cart_reminders(None, session, delay_hours=2)
        refreshed_stale = await session.scalar(select(CartItem).where(CartItem.id == stale.id))
        assert refreshed_stale is not None and refreshed_stale.reminder_sent_at is not None

        # 12. Support ticket creation, reply & close
        ticket = await create_ticket(
            session,
            user_id=buyer.id,
            sender_telegram_id=buyer.telegram_id,
            topic=SupportTopic.SIZE_HELP.value,
            text="Рост 182, грудь 102 — какой размер лучше взять?",
        )
        assert ticket.status == "open"
        ticket = await reply_to_ticket(
            session,
            ticket_id=ticket.id,
            sender_role="admin",
            sender_telegram_id=900001,
            text="Рекомендуем размер L для комфортной посадки.",
        )
        assert ticket.status == "answered" and len(ticket.messages) == 2
        closed = await close_ticket(session, ticket.id)
        assert closed is not None and closed.status == "closed"

        # 13. Analytics report
        report = await build_analytics_report(session)
        assert report.total_orders == 2
        assert report.total_revenue == Decimal("4500.00")  # excludes cancelled order!
        assert report.total_customers == 2
        assert report.marketing_opted_in == 1
        assert report.popular_products[0][1] == "UMA-TS-101"
        assert report.top_sizes[0][0] == "M"

    # 14. Backup & Brand Banner generation
    backup_path = await create_database_backup(test_settings)
    assert backup_path.exists() and backup_path.stat().st_size > 0
    assert len(list_backups(test_settings.backup_dir)) == 1

    banner = ensure_welcome_banner(test_settings.media_dir / "brand")
    assert banner.exists() and banner.stat().st_size > 1000

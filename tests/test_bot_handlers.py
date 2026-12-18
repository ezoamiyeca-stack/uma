"""Aiogram 3 Dispatcher integration test simulating real Telegram user & admin updates."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User as TgUser

from uma_bot.bot.handlers import register_all_routers
from uma_bot.bot.middlewares import DatabaseSessionMiddleware
from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.services.catalog_service import add_product_photo, create_product, get_category_by_slug, upsert_variant
from uma_bot.services.order_service import list_all_orders
from uma_bot.services.store_service import add_city, upsert_delivery_method, upsert_payment_method


class FakeBot(Bot):
    """Captures all outgoing Bot API calls without contacting Telegram servers."""

    def __init__(self) -> None:
        super().__init__(token="123456:FAKE_TOKEN_FOR_TESTS")
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, method: Any, request_timeout: int | None = None) -> Any:
        name = method.__class__.__name__
        payload = method.model_dump(exclude_none=True)
        self.calls.append((name, payload))
        if name in ("SendMessage", "SendPhoto", "EditMessageText"):
            return Message(
                message_id=len(self.calls),
                date=datetime.now(timezone.utc),
                chat=Chat(id=int(payload.get("chat_id", 1)), type="private"),
                text=payload.get("text") or payload.get("caption") or "",
            )
        return True


def _make_msg_update(update_id: int, user_id: int, text: str) -> Update:
    user = TgUser(id=user_id, is_bot=False, first_name="Test", last_name="Buyer", username="testbuyer")
    chat = Chat(id=user_id, type="private")
    msg = Message(
        message_id=update_id,
        date=datetime.now(timezone.utc),
        chat=chat,
        from_user=user,
        text=text,
    )
    return Update(update_id=update_id, message=msg)


def _make_cb_update(update_id: int, user_id: int, data: str) -> Update:
    user = TgUser(id=user_id, is_bot=False, first_name="Test", last_name="Buyer", username="testbuyer")
    chat = Chat(id=user_id, type="private")
    msg = Message(
        message_id=100,
        date=datetime.now(timezone.utc),
        chat=chat,
        from_user=user,
        text="placeholder",
    )
    cb = CallbackQuery(
        id=f"cb_{update_id}",
        from_user=user,
        chat_instance="inst",
        message=msg,
        data=data,
    )
    return Update(update_id=update_id, callback_query=cb)


@pytest.mark.asyncio
async def test_telegram_bot_full_user_journey(
    db_manager: DatabaseManager,
    test_settings: Settings,
):
    """Simulate real Telegram user walking from /start -> Catalog -> Product -> Cart -> 8-step Checkout -> Order."""
    # Seed admin-configured product, city, delivery & payment
    async with db_manager.session() as session:
        cat = await get_category_by_slug(session, "hoodies")
        assert cat is not None
        prod = await create_product(
            session,
            category_id=cat.id,
            sku="UMA-HD-01",
            name="UMA Essential Hoodie",
            description="Худи из плотного футера.",
            price=Decimal("8900.00"),
            fabric="100% хлопок",
            care_instructions="Стирка 30°C",
            is_new=True,
        )
        await upsert_variant(session, prod.id, "L", "Тёмно-синий", stock=5)
        await add_product_photo(session, prod.id, image_data=b"\xff\xd8\xff\xe0FAKEJPEG", content_type="image/jpeg")
        city = await add_city(session, "Санкт-Петербург")
        deliv = await upsert_delivery_method(session, name="СДЭК", price=Decimal("400"), estimated_days="2–3 дня")
        pay = await upsert_payment_method(session, name="Картой при получении")

    bot = FakeBot()
    dp = Dispatcher(storage=MemoryStorage())
    dp.update.middleware(DatabaseSessionMiddleware(db_manager, test_settings))
    register_all_routers(dp)

    buyer_id = 777001
    uid = 1

    # 1. /start -> Welcome message with exact slogan & START SHOPPING button
    await dp.feed_update(bot, _make_msg_update(uid, buyer_id, "/start"))
    uid += 1
    assert any(
        "WELCOME TO UMA." in (p.get("caption", "") + p.get("text", ""))
        and "STYLE IS A STATEMENT." in (p.get("caption", "") + p.get("text", ""))
        for _, p in bot.calls
    )

    # 2. START SHOPPING -> Main Menu (10 sections)
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "menu:main"))
    uid += 1

    # 3. Open Catalog -> Category (immediately sends Product Photo Card via SendPhoto!)
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "menu:catalog"))
    uid += 1
    photo_calls_before = sum(1 for name, _ in bot.calls if name == "SendPhoto")
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"cat:view:{cat.id}:0"))
    uid += 1
    photo_calls_after = sum(1 for name, _ in bot.calls if name == "SendPhoto")
    assert photo_calls_after > photo_calls_before, "Expected Telegram SendPhoto when opening category with DB photo!"
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:view:{prod.id}:0:cat_{cat.id}"))
    uid += 1

    # 4. Add to cart (single size/color auto-selected) -> open cart
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:addcart:{prod.id}"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "menu:cart"))
    uid += 1

    # 5. Full 8-step Checkout
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "chk:start:cart"))  # Step 1
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "chk:step2"))  # Step 2 prompt
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, buyer_id, "Иван Соколов"))  # Step 2 -> 3
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, buyer_id, "+7 911 222-33-44"))  # Step 3 -> 4
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"chk:city:{city.id}"))  # Step 4 -> 5
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, buyer_id, "Невский пр., д. 25, кв. 12"))  # Step 5 -> 6
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"chk:deliv:{deliv.id}"))  # Step 6 -> 7
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"chk:pay:{pay.id}"))  # Step 7 -> 8
    uid += 1

    # Extract checkout confirmation token from the Step 8 inline keyboard
    confirm_cb = None
    for _, payload in reversed(bot.calls):
        rm = payload.get("reply_markup")
        if rm and isinstance(rm, dict):
            for row in rm.get("inline_keyboard", []):
                for btn in row:
                    cb_val = btn.get("callback_data", "")
                    if cb_val.startswith("chk:confirm:"):
                        confirm_cb = cb_val
                        break
        if confirm_cb:
            break

    assert confirm_cb is not None, "Expected chk:confirm:<token> button on Step 8"

    # Step 8 Confirm (plus duplicate click right after to test double-click guard!)
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, confirm_cb))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, confirm_cb))
    uid += 1

    async with db_manager.session() as session:
        orders = await list_all_orders(session)
        assert len(orders) == 1
        assert orders[0].total_amount == Decimal("9300.00")
        assert orders[0].customer_name == "Иван Соколов"

    # 6. Admin /admin login + Analytics + Order Status update
    owner_id = 900001
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, "/admin"))
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, test_settings.admin_passphrase))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, owner_id, "adm:analytics"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, owner_id, f"adm:ord:set:{orders[0].id}:confirmed"))
    uid += 1

    # Verify customer received status update notification
    assert any(
        int(p.get("chat_id", 0)) == buyer_id and "Подтверждён" in p.get("text", "")
        for name, p in bot.calls
        if name == "SendMessage"
    )

    await bot.session.close()


@pytest.mark.asyncio
async def test_telegram_bot_secondary_flows_and_support_relay(
    db_manager: DatabaseManager,
    test_settings: Settings,
):
    """Verify New/Bestsellers/Sale, Size/Color picker, Favorites, Back-in-Stock alert, Size Guide, Delivery Info, Support relay & Notifications."""
    async with db_manager.session() as session:
        cat = await get_category_by_slug(session, "shirts")
        assert cat is not None
        prod = await create_product(
            session,
            category_id=cat.id,
            sku="UMA-SH-09",
            name="UMA Oxford Shirt",
            description="Классическая рубашка из плотного оксфорда.",
            price=Decimal("7500.00"),
            discount_price=Decimal("6000.00"),
            fabric="100% хлопок",
            care_instructions="Деликатная стирка 30°C",
            is_new=True,
            is_bestseller=True,
            is_sale=True,
        )
        v_m_white, _ = await upsert_variant(session, prod.id, "M", "Белый", stock=3)
        v_xl_navy, _ = await upsert_variant(session, prod.id, "XL", "Тёмно-синий", stock=0)
        await add_city(session, "Москва")
        await upsert_delivery_method(session, name="Курьер", price=Decimal("500"), estimated_days="1 день")
        await upsert_payment_method(session, name="Онлайн-оплата")

        from uma_bot.services.size_guide_service import upsert_size_guide_entry
        from uma_bot.services.store_service import SETTING_RETURN_POLICY, set_setting

        await upsert_size_guide_entry(session, category_id=cat.id, size="M", chest="98-102", garment_length="74")
        await set_setting(session, SETTING_RETURN_POLICY, "Обмен и возврат в течение 14 дней.")

    bot = FakeBot()
    dp = Dispatcher(storage=MemoryStorage())
    dp.update.middleware(DatabaseSessionMiddleware(db_manager, test_settings))
    register_all_routers(dp)

    buyer_id = 777002
    owner_id = 900001
    uid = 100

    # Browse New, Bestsellers, Sale, Size Guide, Delivery & Payment Info, Notifications opt-in/out
    for cb in (
        "menu:new",
        "menu:bestsellers",
        "menu:sale",
        "menu:size_guide",
        f"sg:cat:{cat.id}",
        "menu:delivery",
        "menu:orders",
        "notif:toggle",
    ):
        await dp.feed_update(bot, _make_cb_update(uid, buyer_id, cb))
        uid += 1

    # Verify Size Guide & Delivery Info rendered real DB values
    assert any("98-102" in p.get("text", "") for _, p in bot.calls)
    assert any("Обмен и возврат в течение 14 дней." in p.get("text", "") for _, p in bot.calls)

    # Size & Color selection + Favorites + Back-in-stock subscribe
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:sizes:{prod.id}:new"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:setsize:{prod.id}:M:new"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:colors:{prod.id}:new"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:setcolor:{prod.id}:{v_m_white.id}:new"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:fav:{prod.id}:new"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "menu:favorites"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, f"prod:notify:{v_xl_navy.id}:{prod.id}"))
    uid += 1

    # Support flow: buyer asks for size help -> admin logs in & replies -> buyer receives reply
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "menu:support"))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "sup:topic:size_help"))
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, buyer_id, "Помогите подобрать размер рубашки, грудь 100 см"))
    uid += 1

    # Admin authenticates, restocks XL Navy (triggers back-in-stock alert), and replies to support ticket
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, "/admin"))
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, test_settings.admin_passphrase))
    uid += 1
    await dp.feed_update(bot, _make_cb_update(uid, owner_id, f"adm:var:stock:{v_xl_navy.id}"))
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, "5"))
    uid += 1

    assert any(
        int(p.get("chat_id", 0)) == buyer_id and "ТОВАР СНОВА В НАЛИЧИИ" in p.get("text", "")
        for name, p in bot.calls
        if name == "SendMessage"
    )

    from uma_bot.services.support_service import list_tickets

    async with db_manager.session() as session:
        tickets = await list_tickets(session)
        assert len(tickets) == 1
        ticket_id = tickets[0].id

    await dp.feed_update(bot, _make_cb_update(uid, owner_id, f"adm:sup:reply:{ticket_id}"))
    uid += 1
    await dp.feed_update(bot, _make_msg_update(uid, owner_id, "Для груди 100 см идеально подойдёт размер M."))
    uid += 1

    assert any(
        int(p.get("chat_id", 0)) == buyer_id and "идеально подойдёт размер M" in p.get("text", "")
        for name, p in bot.calls
        if name == "SendMessage"
    )

    # One-click unsubscribe
    await dp.feed_update(bot, _make_cb_update(uid, buyer_id, "notif:unsub"))
    await bot.session.close()

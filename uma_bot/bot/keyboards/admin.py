"""Admin panel inline keyboards for UMA Men's Fashion."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from uma_bot.db.models import (
    ORDER_STATUS_EMOJI,
    ORDER_STATUS_LABELS,
    STANDARD_SIZES,
    Category,
    DeliveryCity,
    DeliveryMethod,
    Order,
    PaymentMethod,
    Product,
    PromoCode,
    SupportTicket,
    User,
)
from uma_bot.services.store_service import SETTING_LABELS


def admin_main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👕 Товары и остатки", callback_data="adm:products"),
                InlineKeyboardButton(text="📦 Заказы", callback_data="adm:orders"),
            ],
            [
                InlineKeyboardButton(text="👥 Клиенты и рассылки", callback_data="adm:customers"),
                InlineKeyboardButton(text="📊 Аналитика", callback_data="adm:analytics"),
            ],
            [
                InlineKeyboardButton(text="🎟 Промокоды", callback_data="adm:promos"),
                InlineKeyboardButton(text="📏 Размерные таблицы", callback_data="adm:size_guides"),
            ],
            [
                InlineKeyboardButton(text="⚙️ Доставка, оплата, контакты", callback_data="adm:store"),
                InlineKeyboardButton(text="💬 Обращения поддержки", callback_data="adm:support"),
            ],
            [
                InlineKeyboardButton(text="🛡 Сотрудники", callback_data="adm:staff"),
                InlineKeyboardButton(text="💾 Бэкап БД", callback_data="adm:backup"),
            ],
            [
                InlineKeyboardButton(text="🔒 Выйти из админки", callback_data="adm:logout"),
                InlineKeyboardButton(text="🏠 В магазин", callback_data="menu:main"),
            ],
        ]
    )


def admin_products_menu_kb(products: list[Product]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Добавить товар", callback_data="adm:prod:new"))
    for p in products[:15]:
        vis = "👁" if p.is_visible else "🙈"
        stock = sum(v.stock for v in p.variants if v.is_active)
        builder.row(
            InlineKeyboardButton(
                text=f"{vis} {p.name} [{p.sku}] · ост: {stock}",
                callback_data=f"adm:prod:view:{p.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_product_detail_kb(product: Product) -> InlineKeyboardMarkup:
    vis_label = "🙈 Скрыть из каталога" if product.is_visible else "👁 Показать в каталоге"
    new_label = "✅ Новинка" if product.is_new else "⬜ Новинка"
    best_label = "✅ Бестселлер" if product.is_bestseller else "⬜ Бестселлер"
    sale_label = "✅ Распродажа" if product.is_sale else "⬜ Распродажа"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Название", callback_data=f"adm:prod:edit:{product.id}:name"),
                InlineKeyboardButton(text="📝 Описание", callback_data=f"adm:prod:edit:{product.id}:description"),
            ],
            [
                InlineKeyboardButton(text="💰 Цена", callback_data=f"adm:prod:edit:{product.id}:price"),
                InlineKeyboardButton(text="🏷 Скидочная цена", callback_data=f"adm:prod:edit:{product.id}:discount_price"),
            ],
            [
                InlineKeyboardButton(text="🧵 Ткань", callback_data=f"adm:prod:edit:{product.id}:fabric"),
                InlineKeyboardButton(text="🧼 Уход", callback_data=f"adm:prod:edit:{product.id}:care_instructions"),
            ],
            [
                InlineKeyboardButton(text="📷 Добавить фото", callback_data=f"adm:prod:photo:{product.id}"),
                InlineKeyboardButton(text="📐 Размеры и остатки", callback_data=f"adm:prod:vars:{product.id}"),
            ],
            [
                InlineKeyboardButton(text=new_label, callback_data=f"adm:prod:flag:{product.id}:is_new"),
                InlineKeyboardButton(text=best_label, callback_data=f"adm:prod:flag:{product.id}:is_bestseller"),
                InlineKeyboardButton(text=sale_label, callback_data=f"adm:prod:flag:{product.id}:is_sale"),
            ],
            [
                InlineKeyboardButton(text=vis_label, callback_data=f"adm:prod:flag:{product.id}:is_visible"),
                InlineKeyboardButton(text="🗑 Удалить товар", callback_data=f"adm:prod:del:{product.id}"),
            ],
            [
                InlineKeyboardButton(text="◀️ К списку товаров", callback_data="adm:products"),
                InlineKeyboardButton(text="🛡 Админ-панель", callback_data="adm:main"),
            ],
        ]
    )


def admin_product_variants_kb(product: Product) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="➕ Добавить размер/цвет", callback_data=f"adm:var:add:{product.id}")
    )
    for v in product.variants:
        builder.row(
            InlineKeyboardButton(
                text=f"📦 {v.size} / {v.color} — ост: {v.stock} шт. (изменить)",
                callback_data=f"adm:var:stock:{v.id}",
            ),
            InlineKeyboardButton(text="🗑", callback_data=f"adm:var:del:{v.id}:{product.id}"),
        )
    builder.row(InlineKeyboardButton(text="◀️ К товару", callback_data=f"adm:prod:view:{product.id}"))
    return builder.as_markup()


def admin_categories_select_kb(categories: list[Category], prefix: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for c in categories:
        builder.button(text=f"{c.name_ru} ({c.name_en})", callback_data=f"{prefix}:{c.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="❌ Отмена", callback_data="adm:main"))
    return builder.as_markup()


def admin_orders_menu_kb(orders: list[Order], currency: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔍 Найти заказ по номеру", callback_data="adm:ord:search"))
    builder.row(
        InlineKeyboardButton(text="Все", callback_data="adm:ord:filter:all"),
        InlineKeyboardButton(text="Принят", callback_data="adm:ord:filter:accepted"),
        InlineKeyboardButton(text="В работе", callback_data="adm:ord:filter:confirmed"),
        InlineKeyboardButton(text="Доставка", callback_data="adm:ord:filter:shipped"),
    )
    for o in orders[:15]:
        emoji = ORDER_STATUS_EMOJI.get(o.status, "📦")
        total = f"{int(o.total_amount):,} {currency}".replace(",", " ")
        builder.row(
            InlineKeyboardButton(
                text=f"{emoji} #{o.order_number} · {o.customer_name} · {total}",
                callback_data=f"adm:ord:view:{o.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_order_detail_kb(order: Order) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for status_key, label in ORDER_STATUS_LABELS.items():
        mark = "● " if order.status == status_key else ""
        builder.button(
            text=f"{mark}{label}",
            callback_data=f"adm:ord:set:{order.id}:{status_key}",
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="◀️ К заказам", callback_data="adm:orders"),
        InlineKeyboardButton(text="🛡 Админ-панель", callback_data="adm:main"),
    )
    return builder.as_markup()


def admin_store_menu_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🏙 Города доставки", callback_data="adm:store:cities"),
        InlineKeyboardButton(text="🚚 Способы доставки", callback_data="adm:store:delivery"),
    )
    builder.row(
        InlineKeyboardButton(text="💳 Способы оплаты", callback_data="adm:store:payment"),
    )
    for key, label in SETTING_LABELS.items():
        builder.row(InlineKeyboardButton(text=f"✏️ {label}", callback_data=f"adm:store:set:{key}"))
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_cities_kb(cities: list[DeliveryCity]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Добавить город", callback_data="adm:city:add"))
    for c in cities:
        builder.row(
            InlineKeyboardButton(text=f"🏙 {c.name}", callback_data="noop"),
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"adm:city:del:{c.id}"),
        )
    builder.row(InlineKeyboardButton(text="◀️ К настройкам", callback_data="adm:store"))
    return builder.as_markup()


def admin_delivery_methods_kb(methods: list[DeliveryMethod], currency: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Добавить способ доставки", callback_data="adm:deliv:add"))
    for m in methods:
        price = f"{int(m.price):,} {currency}".replace(",", " ")
        builder.row(
            InlineKeyboardButton(text=f"🚚 {m.name} ({price})", callback_data="noop"),
            InlineKeyboardButton(text="🗑", callback_data=f"adm:deliv:del:{m.id}"),
        )
    builder.row(InlineKeyboardButton(text="◀️ К настройкам", callback_data="adm:store"))
    return builder.as_markup()


def admin_payment_methods_kb(methods: list[PaymentMethod]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Добавить способ оплаты", callback_data="adm:pay:add"))
    for m in methods:
        builder.row(
            InlineKeyboardButton(text=f"💳 {m.name}", callback_data="noop"),
            InlineKeyboardButton(text="🗑", callback_data=f"adm:pay:del:{m.id}"),
        )
    builder.row(InlineKeyboardButton(text="◀️ К настройкам", callback_data="adm:store"))
    return builder.as_markup()


def admin_promos_kb(promos: list[PromoCode]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Создать промокод", callback_data="adm:promo:new"))
    for p in promos[:15]:
        state = "✅" if p.is_active else "⏸"
        val = f"{int(p.discount_value)}%" if p.discount_type == "percent" else f"{int(p.discount_value)}"
        builder.row(
            InlineKeyboardButton(
                text=f"{state} {p.code} (-{val}) · исп: {p.current_uses}",
                callback_data=f"adm:promo:toggle:{p.id}",
            ),
            InlineKeyboardButton(text="🗑", callback_data=f"adm:promo:del:{p.id}"),
        )
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_size_guide_sizes_kb(category_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for sz in STANDARD_SIZES:
        builder.button(text=f"✏️ {sz}", callback_data=f"adm:sg:edit:{category_id}:{sz}")
    builder.adjust(3)
    builder.row(InlineKeyboardButton(text="◀️ Категории размеров", callback_data="adm:size_guides"))
    builder.row(InlineKeyboardButton(text="🛡 Админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_customers_kb(customers: list[User]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📢 Создать рассылку (с учётом согласий)", callback_data="adm:broadcast"))
    for u in customers[:15]:
        consent = "🔔" if u.marketing_consent else "🔕"
        builder.row(
            InlineKeyboardButton(
                text=f"{consent} {u.display_name} (ID {u.telegram_id})",
                callback_data=f"adm:cust:view:{u.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_support_list_kb(tickets: list[SupportTicket]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for t in tickets[:15]:
        icon = "🟢" if t.status == "open" else ("🟡" if t.status == "answered" else "⚪")
        builder.row(
            InlineKeyboardButton(
                text=f"{icon} #{t.ticket_number} · {t.user.display_name if t.user else t.user_id}",
                callback_data=f"adm:sup:view:{t.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="◀️ В админ-панель", callback_data="adm:main"))
    return builder.as_markup()


def admin_support_ticket_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Ответить клиенту", callback_data=f"adm:sup:reply:{ticket_id}")],
            [InlineKeyboardButton(text="✅ Закрыть обращение", callback_data=f"adm:sup:close:{ticket_id}")],
            [InlineKeyboardButton(text="◀️ Все обращения", callback_data="adm:support")],
            [InlineKeyboardButton(text="🛡 Админ-панель", callback_data="adm:main")],
        ]
    )

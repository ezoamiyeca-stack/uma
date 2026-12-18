"""Customer inline & reply keyboards for UMA Men's Fashion Telegram Store."""

from __future__ import annotations

from typing import Optional

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from uma_bot.db.models import (
    ORDER_STATUS_EMOJI,
    ORDER_STATUS_LABELS,
    Category,
    DeliveryCity,
    DeliveryMethod,
    Order,
    PaymentMethod,
    Product,
    ProductVariant,
    SupportTicket,
)
from uma_bot.services.cart_service import CartLineView, CartSummary


def welcome_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="START SHOPPING", callback_data="menu:main")],
        ]
    )


def main_menu_kb(cart_count: int = 0, marketing_consent: bool = False) -> InlineKeyboardMarkup:
    cart_label = f"🛒 Корзина ({cart_count})" if cart_count > 0 else "🛒 Корзина"
    notif_label = "🔔 Уведомления: ВКЛ" if marketing_consent else "🔕 Уведомления: ВЫКЛ"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🛍 Каталог", callback_data="menu:catalog"),
                InlineKeyboardButton(text="🆕 Новинки", callback_data="menu:new"),
            ],
            [
                InlineKeyboardButton(text="🔥 Бестселлеры", callback_data="menu:bestsellers"),
                InlineKeyboardButton(text="🏷 Распродажа", callback_data="menu:sale"),
            ],
            [
                InlineKeyboardButton(text="❤️ Избранное", callback_data="menu:favorites"),
                InlineKeyboardButton(text=cart_label, callback_data="menu:cart"),
            ],
            [
                InlineKeyboardButton(text="📏 Размерная таблица", callback_data="menu:size_guide"),
                InlineKeyboardButton(text="📦 Мои заказы", callback_data="menu:orders"),
            ],
            [
                InlineKeyboardButton(text="🚚 Доставка и оплата", callback_data="menu:delivery"),
                InlineKeyboardButton(text="💬 Поддержка", callback_data="menu:support"),
            ],
            [
                InlineKeyboardButton(text=notif_label, callback_data="notif:toggle"),
            ],
        ]
    )


def back_to_main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")]]
    )


def categories_kb(categories: list[Category], counts: dict[int, int]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for cat in categories:
        cnt = counts.get(cat.id, 0)
        suffix = f" ({cnt})" if cnt > 0 else ""
        builder.button(
            text=f"{cat.name_ru} · {cat.name_en}{suffix}",
            callback_data=f"cat:view:{cat.id}:0",
        )
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def product_list_kb(
    products: list[Product],
    *,
    source: str,
    page: int,
    has_next: bool,
    currency: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in products:
        price_str = f"{int(p.effective_price):,}".replace(",", " ")
        badge = "🏷 " if p.has_discount else ("🆕 " if p.is_new else "")
        builder.row(
            InlineKeyboardButton(
                text=f"{badge}{p.name} — {price_str} {currency}",
                callback_data=f"prod:view:{p.id}:0:{source}",
            )
        )

    nav_row: list[InlineKeyboardButton] = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"list:{source}:{page - 1}"))
    if has_next:
        nav_row.append(InlineKeyboardButton(text="Далее ▶️", callback_data=f"list:{source}:{page + 1}"))
    if nav_row:
        builder.row(*nav_row)

    if source.startswith("cat_"):
        builder.row(InlineKeyboardButton(text="📂 Все категории", callback_data="menu:catalog"))
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def product_card_kb(
    product: Product,
    *,
    is_fav: bool,
    selected_size: Optional[str] = None,
    selected_color: Optional[str] = None,
    photo_idx: int = 0,
    source: str = "catalog",
    carousel_idx: Optional[int] = None,
    carousel_total: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    # Carousel navigation across products in category / New / Bestsellers / Sale
    if carousel_idx is not None and carousel_total > 1:
        prev_item = (carousel_idx - 1) % carousel_total
        next_item = (carousel_idx + 1) % carousel_total
        builder.row(
            InlineKeyboardButton(text="⬅️ Пред. модель", callback_data=f"browse:{source}:{prev_item}"),
            InlineKeyboardButton(text=f"{carousel_idx + 1} / {carousel_total}", callback_data="noop"),
            InlineKeyboardButton(text="След. модель ➡️", callback_data=f"browse:{source}:{next_item}"),
        )

    # Gallery navigation if multiple photos
    if len(product.photos) > 1:
        prev_idx = (photo_idx - 1) % len(product.photos)
        next_idx = (photo_idx + 1) % len(product.photos)
        builder.row(
            InlineKeyboardButton(text="◀️ Фото", callback_data=f"prod:photo:{product.id}:{prev_idx}:{source}"),
            InlineKeyboardButton(text=f"📷 {photo_idx + 1}/{len(product.photos)}", callback_data="noop"),
            InlineKeyboardButton(text="Фото ▶️", callback_data=f"prod:photo:{product.id}:{next_idx}:{source}"),
        )

    size_btn_text = f"📏 Размер: {selected_size}" if selected_size else "📏 Выбрать размер"
    color_btn_text = f"🎨 Цвет: {selected_color}" if selected_color else "🎨 Выбрать цвет"
    builder.row(
        InlineKeyboardButton(text=size_btn_text, callback_data=f"prod:sizes:{product.id}:{source}"),
        InlineKeyboardButton(text=color_btn_text, callback_data=f"prod:colors:{product.id}:{source}"),
    )

    fav_text = "💔 Убрать из избранного" if is_fav else "❤️ Добавить в избранное"
    builder.row(
        InlineKeyboardButton(text=fav_text, callback_data=f"prod:fav:{product.id}:{source}")
    )

    # Check if selected variant is out of stock -> offer Back-in-stock notification
    active_variants = [v for v in product.variants if v.is_active]
    matched_variant: Optional[ProductVariant] = None
    if selected_size and selected_color:
        matched_variant = next(
            (v for v in active_variants if v.size == selected_size and v.color == selected_color),
            None,
        )

    if matched_variant is not None and matched_variant.stock <= 0:
        builder.row(
            InlineKeyboardButton(
                text="🔔 Уведомить о поступлении размера",
                callback_data=f"prod:notify:{matched_variant.id}:{product.id}",
            )
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text="🛒 Добавить в корзину",
                callback_data=f"prod:addcart:{product.id}",
            ),
            InlineKeyboardButton(
                text="⚡ Купить сейчас",
                callback_data=f"prod:buynow:{product.id}",
            ),
        )

    # If any variant is out of stock and no specific variant chosen yet, show notify hint
    out_of_stock_variants = [v for v in active_variants if v.stock == 0]
    if out_of_stock_variants and matched_variant is None:
        builder.row(
            InlineKeyboardButton(
                text="🔔 Уведомить о поступлении отсутствующего размера",
                callback_data=f"prod:oos:{product.id}:{source}",
            )
        )

    builder.row(
        InlineKeyboardButton(
            text="📏 Размерная таблица",
            callback_data=f"sg:cat:{product.category_id}",
        ),
        InlineKeyboardButton(
            text="💬 Вопрос о товаре",
            callback_data=f"sup:product:{product.id}",
        ),
    )

    back_cb = "menu:catalog"
    if source.startswith("cat_"):
        back_cb = "menu:catalog"
    elif source in ("new", "bestsellers", "sale", "favorites"):
        back_cb = f"menu:{source}"

    if carousel_total > 1:
        builder.row(
            InlineKeyboardButton(text="📋 Все модели списком", callback_data=f"list:{source}:0")
        )

    builder.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data=back_cb),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def size_picker_kb(
    product: Product,
    selected_color: Optional[str],
    source: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    active_variants = [v for v in product.variants if v.is_active]
    if selected_color:
        filtered = [v for v in active_variants if v.color == selected_color]
    else:
        filtered = active_variants

    # Aggregate stock by size
    size_stock: dict[str, int] = {}
    for v in filtered:
        size_stock[v.size] = size_stock.get(v.size, 0) + v.stock

    order = ["XS", "S", "M", "L", "XL", "XXL", "ONE SIZE"]
    sorted_sizes = sorted(size_stock.keys(), key=lambda s: order.index(s) if s in order else 99)

    for sz in sorted_sizes:
        qty = size_stock[sz]
        label = f"{sz} ✅" if qty > 0 else f"{sz} (нет)"
        builder.button(text=label, callback_data=f"prod:setsize:{product.id}:{sz}:{source}")
    builder.adjust(3)
    builder.row(
        InlineKeyboardButton(text="◀️ К товару", callback_data=f"prod:view:{product.id}:0:{source}"),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def color_picker_kb(
    product: Product,
    selected_size: Optional[str],
    source: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    active_variants = [v for v in product.variants if v.is_active]
    if selected_size:
        filtered = [v for v in active_variants if v.size == selected_size]
    else:
        filtered = active_variants

    color_stock: dict[str, int] = {}
    for v in filtered:
        color_stock[v.color] = color_stock.get(v.color, 0) + v.stock

    for idx, color in enumerate(sorted(color_stock.keys())):
        qty = color_stock[color]
        label = f"{color} ✅" if qty > 0 else f"{color} (нет)"
        # Use variant id matching color to keep callback_data compact & UTF-8 safe
        sample_variant = next(v for v in filtered if v.color == color)
        builder.button(text=label, callback_data=f"prod:setcolor:{product.id}:{sample_variant.id}:{source}")
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="◀️ К товару", callback_data=f"prod:view:{product.id}:0:{source}"),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def oos_variants_kb(product: Product, source: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for v in product.variants:
        if v.is_active and v.stock == 0:
            builder.row(
                InlineKeyboardButton(
                    text=f"🔔 {v.size} / {v.color}",
                    callback_data=f"prod:notify:{v.id}:{product.id}",
                )
            )
    builder.row(
        InlineKeyboardButton(text="◀️ К товару", callback_data=f"prod:view:{product.id}:0:{source}"),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def favorites_kb(products: list[Product], currency: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in products:
        price_str = f"{int(p.effective_price):,}".replace(",", " ")
        builder.row(
            InlineKeyboardButton(
                text=f"{p.name} — {price_str} {currency}",
                callback_data=f"prod:view:{p.id}:0:favorites",
            )
        )
        builder.row(
            InlineKeyboardButton(text="🛒 В корзину", callback_data=f"fav:tocart:{p.id}"),
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"fav:del:{p.id}"),
        )
    builder.row(
        InlineKeyboardButton(text="🛍 В каталог", callback_data="menu:catalog"),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def cart_overview_kb(summary: CartSummary) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if not summary.lines:
        builder.row(InlineKeyboardButton(text="🛍 Перейти в каталог", callback_data="menu:catalog"))
        builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
        return builder.as_markup()

    builder.row(
        InlineKeyboardButton(
            text=f"🖼 Позиции с фото и редактирование ({len(summary.lines)})",
            callback_data="cart:item:0",
        )
    )
    if summary.promo_code:
        builder.row(
            InlineKeyboardButton(
                text=f"❌ Убрать промокод ({summary.promo_code})",
                callback_data="cart:promo:clear",
            )
        )
    else:
        builder.row(
            InlineKeyboardButton(text="🎟 Ввести промокод", callback_data="cart:promo:enter")
        )

    if not summary.has_unavailable_items:
        builder.row(
            InlineKeyboardButton(text="✅ Оформить заказ", callback_data="chk:start:cart")
        )
    builder.row(
        InlineKeyboardButton(text="🛍 Продолжить покупки", callback_data="menu:catalog"),
        InlineKeyboardButton(text="🗑 Очистить корзину", callback_data="cart:clear"),
    )
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def cart_item_detail_kb(item: CartLineView, idx: int, total: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="➖", callback_data=f"cart:qty:{item.cart_item_id}:-1:{idx}"),
        InlineKeyboardButton(text=f"{item.quantity} шт.", callback_data="noop"),
        InlineKeyboardButton(text="➕", callback_data=f"cart:qty:{item.cart_item_id}:1:{idx}"),
    )
    builder.row(
        InlineKeyboardButton(text="📏 Сменить размер", callback_data=f"cart:chsize:{item.cart_item_id}:{idx}"),
        InlineKeyboardButton(text="🎨 Сменить цвет", callback_data=f"cart:chcolor:{item.cart_item_id}:{idx}"),
    )
    builder.row(
        InlineKeyboardButton(text="🗑 Удалить позицию", callback_data=f"cart:del:{item.cart_item_id}:{idx}")
    )
    if total > 1:
        prev_idx = (idx - 1) % total
        next_idx = (idx + 1) % total
        builder.row(
            InlineKeyboardButton(text="◀️ Пред.", callback_data=f"cart:item:{prev_idx}"),
            InlineKeyboardButton(text=f"{idx + 1}/{total}", callback_data="noop"),
            InlineKeyboardButton(text="След. ▶️", callback_data=f"cart:item:{next_idx}"),
        )
    builder.row(
        InlineKeyboardButton(text="📋 Итого корзины", callback_data="menu:cart"),
        InlineKeyboardButton(text="✅ Оформить заказ", callback_data="chk:start:cart"),
    )
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def cart_variant_switch_kb(
    cart_item_id: int,
    variants: list[ProductVariant],
    mode: str,
    idx: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for v in variants:
        if v.is_active and v.stock > 0:
            label = f"{v.size} ({v.stock} шт.)" if mode == "size" else f"{v.color} ({v.stock} шт.)"
            builder.button(text=label, callback_data=f"cart:setvar:{cart_item_id}:{v.id}:{idx}")
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="◀️ Назад к позиции", callback_data=f"cart:item:{idx}"),
        InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"),
    )
    return builder.as_markup()


def size_guide_categories_kb(categories: list[Category]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for cat in categories:
        builder.button(text=f"{cat.name_ru} ({cat.name_en})", callback_data=f"sg:cat:{cat.id}")
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="💬 Помогите выбрать размер", callback_data="sup:topic:size_help")
    )
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def size_guide_detail_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Помогите выбрать размер", callback_data="sup:topic:size_help")],
            [InlineKeyboardButton(text="📏 Все категории размеров", callback_data="menu:size_guide")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def checkout_step1_kb(has_promo: bool) -> InlineKeyboardMarkup:
    promo_btn = (
        InlineKeyboardButton(text="❌ Убрать промокод", callback_data="chk:promo:clear")
        if has_promo
        else InlineKeyboardButton(text="🎟 Ввести промокод", callback_data="chk:promo:enter")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Далее: Имя и фамилия ▶️", callback_data="chk:step2")],
            [promo_btn],
            [InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def checkout_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def phone_share_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить мой номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def checkout_cities_kb(cities: list[DeliveryCity]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for city in cities:
        builder.button(text=city.name, callback_data=f"chk:city:{city.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel"))
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def checkout_delivery_kb(methods: list[DeliveryMethod], currency: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for m in methods:
        price_str = "Бесплатно" if m.price == 0 else f"{int(m.price):,} {currency}".replace(",", " ")
        days = f" · {m.estimated_days}" if m.estimated_days else ""
        builder.row(
            InlineKeyboardButton(
                text=f"{m.name} — {price_str}{days}",
                callback_data=f"chk:deliv:{m.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel"))
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def checkout_payment_kb(methods: list[PaymentMethod]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for m in methods:
        builder.row(
            InlineKeyboardButton(text=f"💳 {m.name}", callback_data=f"chk:pay:{m.id}")
        )
    builder.row(InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel"))
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def checkout_confirm_kb(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Подтвердить заказ", callback_data=f"chk:confirm:{token}")],
            [InlineKeyboardButton(text="❌ Отменить оформление", callback_data="chk:cancel")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def orders_tabs_kb(active_count: int, history_count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"📦 Текущие ({active_count})", callback_data="ord:list:active"),
                InlineKeyboardButton(text=f"🕘 Предыдущие ({history_count})", callback_data="ord:list:history"),
            ],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def orders_list_kb(orders: list[Order], tab: str, currency: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for o in orders:
        emoji = ORDER_STATUS_EMOJI.get(o.status, "📦")
        label = ORDER_STATUS_LABELS.get(o.status, o.status)
        total = f"{int(o.total_amount):,} {currency}".replace(",", " ")
        builder.row(
            InlineKeyboardButton(
                text=f"{emoji} #{o.order_number} · {label} · {total}",
                callback_data=f"ord:view:{o.id}",
            )
        )
    other_tab = "history" if tab == "active" else "active"
    other_label = "🕘 Предыдущие заказы" if tab == "active" else "📦 Текущие заказы"
    builder.row(InlineKeyboardButton(text=other_label, callback_data=f"ord:list:{other_tab}"))
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def order_detail_kb(order_number: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💬 Вопрос по этому заказу",
                    callback_data=f"sup:order:{order_number}",
                )
            ],
            [InlineKeyboardButton(text="📦 К моим заказам", callback_data="menu:orders")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )


def support_menu_kb(tickets: list[SupportTicket]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="❓ Задать вопрос", callback_data="sup:topic:question"))
    builder.row(InlineKeyboardButton(text="👕 Информация о товаре", callback_data="sup:topic:product"))
    builder.row(InlineKeyboardButton(text="📏 Помощь с размером", callback_data="sup:topic:size_help"))
    builder.row(InlineKeyboardButton(text="📦 Уточнить статус заказа", callback_data="sup:topic:order_status"))
    builder.row(InlineKeyboardButton(text="👤 Связаться с менеджером", callback_data="sup:topic:manager"))
    for t in tickets[:3]:
        builder.row(
            InlineKeyboardButton(
                text=f"💬 Обращение #{t.ticket_number} ({t.status})",
                callback_data=f"sup:view:{t.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main"))
    return builder.as_markup()


def customer_ticket_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Написать ещё сообщение", callback_data=f"sup:reply:{ticket_id}")],
            [InlineKeyboardButton(text="💬 Раздел поддержки", callback_data="menu:support")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:main")],
        ]
    )

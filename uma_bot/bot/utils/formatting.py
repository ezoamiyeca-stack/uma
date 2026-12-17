"""Premium minimalist UMA Men's Fashion message formatting & typography."""

from __future__ import annotations

from decimal import Decimal
from html import escape
from typing import Optional

from uma_bot.db.models import (
    ORDER_STATUS_EMOJI,
    ORDER_STATUS_LABELS,
    SUPPORT_TOPIC_LABELS,
    Category,
    DeliveryCity,
    DeliveryMethod,
    Order,
    PaymentMethod,
    Product,
    SizeGuideEntry,
    SupportTicket,
)
from uma_bot.services.analytics_service import AnalyticsReport
from uma_bot.services.cart_service import CartLineView, CartSummary
from uma_bot.services.size_guide_service import get_fields_for_category
from uma_bot.services.store_service import (
    SETTING_RETURN_POLICY,
    SETTING_SOCIAL_LINKS,
    SETTING_SPECIAL_OFFER,
    SETTING_STORE_CONTACTS,
    SETTING_WORKING_HOURS,
)

# Exact Welcome Message from Specification (Section 2)
WELCOME_TEXT = (
    "<b>WELCOME TO UMA.</b>\n\n"
    "Добро пожаловать в мир мужского стиля.\n\n"
    "Открой для себя коллекцию UMA — одежду для тех, кто ценит качество, комфорт и индивидуальность.\n\n"
    "Выбирай свой стиль. Создавай свои правила.\n\n"
    "<b>UMA — STYLE IS A STATEMENT.</b>"
)

MAIN_MENU_HEADER = (
    "<b>UMA — MEN'S FASHION</b>\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "Выберите раздел магазина:"
)


def fmt_price(amount: Decimal | int | float, currency: str) -> str:
    val = Decimal(str(amount))
    if val == val.to_integral():
        formatted = f"{int(val):,}".replace(",", " ")
    else:
        formatted = f"{val:,.2f}".replace(",", " ")
    return f"{formatted} {escape(currency)}"


def format_product_card(
    product: Product,
    currency: str,
    *,
    selected_size: Optional[str] = None,
    selected_color: Optional[str] = None,
    photo_index: int = 0,
) -> str:
    tags: list[str] = []
    if product.is_new:
        tags.append("NEW")
    if product.is_bestseller:
        tags.append("BESTSELLER")
    if product.has_discount or product.is_sale:
        tags.append(f"SALE -{product.discount_percent}%" if product.has_discount else "SALE")

    tag_line = f"<i>{' · '.join(tags)}</i>\n" if tags else ""
    cat_name = product.category.name_ru if product.category else ""

    if product.has_discount and product.discount_price is not None:
        price_line = (
            f"<b>Цена:</b> <b>{fmt_price(product.discount_price, currency)}</b> "
            f"<s>{fmt_price(product.price, currency)}</s> "
            f"<i>(-{product.discount_percent}%)</i>"
        )
    else:
        price_line = f"<b>Цена:</b> <b>{fmt_price(product.price, currency)}</b>"

    active_variants = [v for v in product.variants if v.is_active]
    in_stock_sizes = sorted(
        {v.size for v in active_variants if v.stock > 0},
        key=lambda s: ["XS", "S", "M", "L", "XL", "XXL", "ONE SIZE"].index(s)
        if s in ["XS", "S", "M", "L", "XL", "XXL", "ONE SIZE"]
        else 99,
    )
    out_of_stock_sizes = sorted(
        {v.size for v in active_variants if v.stock == 0 and v.size not in in_stock_sizes}
    )
    colors = sorted({v.color for v in active_variants})

    sizes_str = ", ".join(in_stock_sizes) if in_stock_sizes else "Нет в наличии"
    if out_of_stock_sizes:
        sizes_str += f" <i>(нет: {', '.join(out_of_stock_sizes)})</i>"
    colors_str = ", ".join(escape(c) for c in colors) if colors else "Уточняются"

    # Specific variant availability
    total_stock = sum(v.stock for v in active_variants)
    if selected_size and selected_color:
        match = next(
            (v for v in active_variants if v.size == selected_size and v.color == selected_color),
            None,
        )
        if match and match.stock > 0:
            avail_str = f"✅ В наличии ({match.stock} шт.) — {escape(selected_size)} / {escape(selected_color)}"
        else:
            avail_str = f"❌ Нет в наличии — {escape(selected_size)} / {escape(selected_color)}"
    elif total_stock > 0:
        avail_str = f"✅ В наличии (всего {total_stock} шт.)"
    else:
        avail_str = "❌ Временно нет в наличии"

    photo_count = len(product.photos)
    photo_badge = f"  [{photo_index + 1}/{photo_count}]" if photo_count > 1 else ""

    lines = [
        f"{tag_line}<b>{escape(product.name)}</b>{photo_badge}",
        f"Артикул: <code>{escape(product.sku)}</code>" + (f" · {escape(cat_name)}" if cat_name else ""),
        "━━━━━━━━━━━━━━━━━━",
        price_line,
        "",
    ]

    if product.description:
        lines.append(escape(product.description))
        lines.append("")

    lines.append(f"<b>Размеры:</b> {sizes_str}")
    lines.append(f"<b>Цвета:</b> {colors_str}")
    lines.append(f"<b>Наличие:</b> {avail_str}")

    if product.fabric:
        lines.append(f"<b>Состав ткани:</b> {escape(product.fabric)}")
    if product.care_instructions:
        lines.append(f"<b>Уход:</b> {escape(product.care_instructions)}")

    if selected_size or selected_color:
        sel_parts = []
        if selected_size:
            sel_parts.append(f"Размер: <b>{escape(selected_size)}</b>")
        if selected_color:
            sel_parts.append(f"Цвет: <b>{escape(selected_color)}</b>")
        lines.append("")
        lines.append("▸ Выбрано: " + " | ".join(sel_parts))

    return "\n".join(lines)


def format_cart_summary(summary: CartSummary, currency: str) -> str:
    if not summary.lines:
        return (
            "🛒 <b>КОРЗИНА UMA</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Ваша корзина пока пуста.\n\n"
            "Перейдите в каталог, чтобы выбрать модели из коллекции UMA."
        )

    lines = ["🛒 <b>КОРЗИНА UMA</b>", "━━━━━━━━━━━━━━━━━━"]
    for idx, item in enumerate(summary.lines, start=1):
        status_note = f" ⚠️ <i>{escape(item.availability_issue)}</i>" if not item.is_available and item.availability_issue else ""
        lines.append(
            f"{idx}. <b>{escape(item.product_name)}</b> (<code>{escape(item.sku)}</code>)\n"
            f"   Размер: {escape(item.size)} · Цвет: {escape(item.color)} · Кол-во: {item.quantity}\n"
            f"   Сумма: <b>{fmt_price(item.line_total, currency)}</b>{status_note}"
        )

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"Товаров: <b>{summary.total_quantity} шт.</b>")
    lines.append(f"Сумма товаров: <b>{fmt_price(summary.subtotal, currency)}</b>")
    if summary.product_discount_savings > 0:
        lines.append(f"Экономия по акциям: <b>-{fmt_price(summary.product_discount_savings, currency)}</b>")
    if summary.promo_code and summary.promo_discount > 0:
        lines.append(
            f"Промокод <code>{escape(summary.promo_code)}</code>: "
            f"<b>-{fmt_price(summary.promo_discount, currency)}</b>"
        )
    elif summary.promo_error:
        lines.append(f"⚠️ Промокод: <i>{escape(summary.promo_error)}</i>")

    lines.append(f"\n<b>ИТОГО: {fmt_price(summary.total_after_discount, currency)}</b>")
    if summary.has_unavailable_items:
        lines.append("\n⚠️ <i>В корзине есть недоступные позиции. Удалите или замените их перед оформлением.</i>")
    return "\n".join(lines)


def format_cart_item_detail(item: CartLineView, idx: int, total: int, currency: str) -> str:
    status_note = f"\n⚠️ <b>{escape(item.availability_issue)}</b>" if not item.is_available and item.availability_issue else ""
    return (
        f"🛒 <b>ПОЗИЦИЯ {idx} ИЗ {total}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>{escape(item.product_name)}</b>\n"
        f"Артикул: <code>{escape(item.sku)}</code>\n"
        f"Размер: <b>{escape(item.size)}</b>\n"
        f"Цвет: <b>{escape(item.color)}</b>\n"
        f"Цена за шт.: {fmt_price(item.unit_price, currency)}\n"
        f"Количество: <b>{item.quantity} шт.</b> (в наличии: {item.available_stock})\n"
        f"Сумма позиции: <b>{fmt_price(item.line_total, currency)}</b>"
        f"{status_note}"
    )


def format_order_details(order: Order, currency: str, *, include_customer: bool = False) -> str:
    label = ORDER_STATUS_LABELS.get(order.status, order.status)
    emoji = ORDER_STATUS_EMOJI.get(order.status, "📦")
    created_str = order.created_at.strftime("%d.%m.%Y %H:%M")

    lines = [
        f"{emoji} <b>ЗАКАЗ #{escape(order.order_number)}</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"Статус: <b>{escape(label)}</b>",
        f"Дата: {created_str}",
        "",
    ]

    if include_customer:
        lines.extend(
            [
                f"👤 Покупатель: {escape(order.customer_name)}",
                f"📞 Телефон: {escape(order.customer_phone)}",
                f"🏙 Город: {escape(order.city_name)}",
                f"📍 Адрес: {escape(order.delivery_address)}",
                f"🚚 Доставка: {escape(order.delivery_method_name)}",
                f"💳 Оплата: {escape(order.payment_method_name)}",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"📍 Доставка: {escape(order.city_name)}, {escape(order.delivery_address)}",
                f"🚚 Способ доставки: {escape(order.delivery_method_name)}",
                f"💳 Способ оплаты: {escape(order.payment_method_name)}",
                "",
            ]
        )

    lines.append("<b>Состав заказа:</b>")
    for idx, item in enumerate(order.items, start=1):
        lines.append(
            f"{idx}. {escape(item.product_name)} (<code>{escape(item.product_sku)}</code>)\n"
            f"   {escape(item.size)} · {escape(item.color)} × {item.quantity} = "
            f"<b>{fmt_price(item.line_total, currency)}</b>"
        )

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"Товары: {fmt_price(order.subtotal, currency)}")
    if order.discount_amount > 0:
        promo_note = f" ({escape(order.promo_code_used)})" if order.promo_code_used else ""
        lines.append(f"Скидка{promo_note}: -{fmt_price(order.discount_amount, currency)}")
    lines.append(
        f"Доставка: {'Бесплатно' if order.delivery_fee == 0 else fmt_price(order.delivery_fee, currency)}"
    )
    lines.append(f"<b>ИТОГО: {fmt_price(order.total_amount, currency)}</b>")
    return "\n".join(lines)


def format_size_guide(category: Category, entries: list[SizeGuideEntry]) -> str:
    fields = get_fields_for_category(category.slug)
    lines = [
        f"📏 <b>SIZE GUIDE — {escape(category.name_ru.upper())} ({escape(category.name_en)})</b>",
        "━━━━━━━━━━━━━━━━━━",
    ]
    if not entries:
        lines.append(
            "Размерная таблица для этой категории ещё заполняется администратором магазина.\n\n"
            "Нажмите <b>«Помогите выбрать размер»</b> — наш консультант подберёт идеальную посадку по вашим параметрам."
        )
        return "\n".join(lines)

    for entry in entries:
        measurements: list[str] = []
        for field_name, label in fields:
            val = getattr(entry, field_name, None)
            if val:
                measurements.append(f"  • {label}: <b>{escape(val)}</b>")
        if measurements:
            lines.append(f"<b>Размер {escape(entry.size)}</b>")
            lines.extend(measurements)
            lines.append("")

    lines.append("<i>Замеры указаны для коллекции UMA. Сомневаетесь между двумя размерами? Напишите консультанту.</i>")
    return "\n".join(lines)


def format_delivery_and_payment_info(
    cities: list[DeliveryCity],
    delivery_methods: list[DeliveryMethod],
    payment_methods: list[PaymentMethod],
    settings_map: dict[str, str],
    currency: str,
) -> str:
    lines = [
        "🚚 <b>ДОСТАВКА И ОПЛАТА — UMA</b>",
        "━━━━━━━━━━━━━━━━━━",
    ]

    # Cities
    if cities:
        lines.append("<b>Доступные города:</b>")
        lines.append(", ".join(escape(c.name) for c in cities))
    else:
        lines.append("<b>Доступные города:</b> <i>настраиваются администратором</i>")
    lines.append("")

    # Delivery methods
    lines.append("<b>Способы и стоимость доставки:</b>")
    if delivery_methods:
        for dm in delivery_methods:
            cost = "Бесплатно" if dm.price == 0 else fmt_price(dm.price, currency)
            free_note = (
                f" (бесплатно от {fmt_price(dm.free_from_amount, currency)})"
                if dm.free_from_amount is not None and dm.price > 0
                else ""
            )
            days_note = f" · Срок: {escape(dm.estimated_days)}" if dm.estimated_days else ""
            lines.append(f"• <b>{escape(dm.name)}</b> — {cost}{free_note}{days_note}")
            if dm.description:
                lines.append(f"  <i>{escape(dm.description)}</i>")
    else:
        lines.append("<i>Тарифы и способы доставки ещё не добавлены владельцем магазина.</i>")
    lines.append("")

    # Payment methods
    lines.append("<b>Способы оплаты:</b>")
    if payment_methods:
        for pm in payment_methods:
            lines.append(f"• <b>{escape(pm.name)}</b>")
            if pm.description:
                lines.append(f"  <i>{escape(pm.description)}</i>")
    else:
        lines.append("<i>Способы оплаты ещё не настроены владельцем магазина.</i>")
    lines.append("")

    # Return policy
    return_policy = settings_map.get(SETTING_RETURN_POLICY, "").strip()
    lines.append("<b>Возврат и обмен:</b>")
    lines.append(escape(return_policy) if return_policy else "<i>Условия уточняются администратором магазина.</i>")
    lines.append("")

    # Contacts & Socials
    contacts = settings_map.get(SETTING_STORE_CONTACTS, "").strip()
    socials = settings_map.get(SETTING_SOCIAL_LINKS, "").strip()
    hours = settings_map.get(SETTING_WORKING_HOURS, "").strip()
    if contacts or socials or hours:
        lines.append("<b>Контакты магазина:</b>")
        if contacts:
            lines.append(escape(contacts))
        if hours:
            lines.append(f"Режим работы: {escape(hours)}")
        if socials:
            lines.append(escape(socials))

    offer = settings_map.get(SETTING_SPECIAL_OFFER, "").strip()
    if offer:
        lines.append("")
        lines.append(f"✨ <b>Специальное предложение:</b>\n{escape(offer)}")

    return "\n".join(lines)


def format_analytics_report(report: AnalyticsReport, currency: str) -> str:
    lines = [
        "📊 <b>АНАЛИТИКА UMA</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"📦 Всего заказов: <b>{report.total_orders}</b>",
        f"💰 Общая сумма продаж: <b>{fmt_price(report.total_revenue, currency)}</b>",
        f"🧾 Средний чек: <b>{fmt_price(report.average_order_value, currency)}</b>",
        "",
        "<b>Статусы заказов:</b>",
    ]
    for status_key, label in ORDER_STATUS_LABELS.items():
        cnt = report.orders_by_status.get(status_key, 0)
        lines.append(f"  • {label}: <b>{cnt}</b>")

    lines.extend(
        [
            "",
            "<b>Клиенты:</b>",
            f"  • Всего: <b>{report.total_customers}</b>",
            f"  • Новых за 7 дней: <b>{report.new_customers_7d}</b>",
            f"  • Новых за 30 дней: <b>{report.new_customers_30d}</b>",
            f"  • Подписаны на рассылку: <b>{report.marketing_opted_in}</b>",
            "",
        ]
    )

    lines.append("<b>Популярные товары:</b>")
    if report.popular_products:
        for idx, (name, sku, qty, rev) in enumerate(report.popular_products[:5], start=1):
            lines.append(f"  {idx}. {escape(name)} ({escape(sku)}) — {qty} шт. ({fmt_price(rev, currency)})")
    else:
        lines.append("  <i>Нет данных о продажах</i>")

    lines.append("")
    lines.append("<b>Востребованные размеры:</b>")
    if report.top_sizes:
        lines.append("  " + ", ".join(f"<b>{escape(sz)}</b> ({qty})" for sz, qty in report.top_sizes[:6]))
    else:
        lines.append("  <i>Нет данных</i>")

    lines.extend(
        [
            "",
            "<b>Остатки на складе:</b>",
            f"  • Всего единиц в наличии: <b>{report.total_stock_units}</b>",
            f"  • Позиций с нулевым остатком: <b>{report.out_of_stock_count}</b>",
        ]
    )
    if report.low_stock_variants:
        lines.append("  • Требуют пополнения (≤ 3 шт.):")
        for name, sku, size, color, stock in report.low_stock_variants[:8]:
            lines.append(f"    - {escape(name)} [{escape(size)}/{escape(color)}]: <b>{stock} шт.</b>")

    return "\n".join(lines)


def format_ticket_summary(ticket: SupportTicket) -> str:
    topic_label = SUPPORT_TOPIC_LABELS.get(ticket.topic, ticket.topic)
    user_label = ticket.user.display_name if ticket.user else f"User #{ticket.user_id}"
    lines = [
        f"💬 <b>ОБРАЩЕНИЕ #{escape(ticket.ticket_number)}</b> [{escape(ticket.status.upper())}]",
        "━━━━━━━━━━━━━━━━━━",
        f"Тема: <b>{escape(topic_label)}</b>",
        f"Клиент: {escape(user_label)}",
    ]
    if ticket.related_order_number:
        lines.append(f"Заказ: <code>{escape(ticket.related_order_number)}</code>")
    lines.append("")
    for m in ticket.messages[-8:]:
        role_tag = "👤 Клиент" if m.sender_role == "customer" else "🛡 Менеджер UMA"
        ts = m.created_at.strftime("%d.%m %H:%M")
        lines.append(f"<b>{role_tag}</b> <i>({ts})</i>:\n{escape(m.text)}\n")
    return "\n".join(lines)

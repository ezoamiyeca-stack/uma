"""FastAPI Web Admin Panel for UMA Men's Fashion (shares DB & services with the Telegram Bot)."""

from __future__ import annotations

import io
import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Optional

from aiogram import Bot
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps
from sqlalchemy import func, select

from uma_bot.bot.keyboards.customer import customer_ticket_kb
from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.db.models import ORDER_STATUS_LABELS, AdminRole, AdminUser, ProductPhoto, User
from uma_bot.services.analytics_service import build_analytics_report
from uma_bot.services.backup_service import create_database_backup, list_backups
from uma_bot.services.catalog_service import (
    add_product_photo,
    create_product,
    delete_product_photo,
    delete_variant,
    get_product,
    list_categories,
    list_products,
    soft_delete_product,
    update_product,
    update_variant_stock,
    upsert_variant,
)
from uma_bot.services.notification_service import (
    notify_back_in_stock,
    notify_customer_order_status,
    send_marketing_broadcast,
)
from uma_bot.services.order_service import (
    get_order_by_number,
    list_all_orders,
    update_order_status,
)
from uma_bot.services.promo_service import (
    create_promo_code,
    delete_promo_code,
    list_promo_codes,
    toggle_promo_active,
)
from uma_bot.services.security import (
    add_or_update_staff,
    create_web_session_token,
    list_active_admins,
    verify_admin_passphrase,
    verify_web_session_token,
)
from uma_bot.services.size_guide_service import get_category_size_guide, upsert_size_guide_entry
from uma_bot.services.store_service import (
    SETTING_CURRENCY_SYMBOL,
    SETTING_LABELS,
    add_city,
    delete_city,
    delete_delivery_method,
    delete_payment_method,
    get_all_settings,
    get_setting,
    list_cities,
    list_delivery_methods,
    list_payment_methods,
    set_setting,
    upsert_delivery_method,
    upsert_payment_method,
)
from uma_bot.services.support_service import list_tickets, reply_to_ticket

WEB_DIR = Path(__file__).parent
SESSION_COOKIE = "uma_admin_session"
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def create_web_app(
    db_manager: DatabaseManager,
    settings: Settings,
    bot: Optional[Bot] = None,
) -> FastAPI:
    app = FastAPI(title="UMA Men's Fashion Admin", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
    templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

    def _is_authenticated(request: Request) -> bool:
        token = request.cookies.get(SESSION_COOKIE, "")
        return verify_web_session_token(settings, token) is not None

    def _redirect_login() -> RedirectResponse:
        return RedirectResponse(url="/login", status_code=303)

    async def _get_currency(session) -> str:
        return (await get_setting(session, SETTING_CURRENCY_SYMBOL, default=settings.currency_symbol)) or settings.currency_symbol

    bot_username_cache: dict[str, str] = {"username": ""}

    async def _get_bot_username() -> str:
        if bot_username_cache["username"]:
            return bot_username_cache["username"]
        if bot is not None:
            try:
                me = await bot.get_me()
                if me.username:
                    bot_username_cache["username"] = me.username
                    return me.username
            except Exception:
                pass
        return ""

    async def _prepare_uploaded_photo(photo: Optional[UploadFile]) -> Optional[tuple[bytes, str, str]]:
        """Validate, optimize & persist uploaded photo bytes (for DB + local fallback)."""
        if photo is None or not photo.filename:
            return None
        ext = Path(photo.filename).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTS:
            raise ValueError("Поддерживаются только изображения JPG, PNG и WEBP.")
        raw_bytes = await photo.read()
        if not raw_bytes:
            return None
        if len(raw_bytes) > 12 * 1024 * 1024:
            raise ValueError("Размер фото не должен превышать 12 МБ.")

        # Normalize orientation & resize oversized images so web & Telegram stay fast
        content_type = "image/jpeg"
        optimized = raw_bytes
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                img.thumbnail((1600, 1600))
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=88, optimize=True)
                optimized = buf.getvalue()
                ext = ".jpg"
                content_type = "image/jpeg"
        except Exception:
            if ext == ".png":
                content_type = "image/png"
            elif ext == ".webp":
                content_type = "image/webp"

        dest_dir = settings.media_dir / "products"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{secrets.token_hex(12)}{ext}"
        dest.write_bytes(optimized)
        return optimized, content_type, str(dest)

    # ─── Healthcheck & Public Media ──────────────────────────────────────────

    @app.get("/health")
    async def healthcheck():
        return {"status": "ok", "service": "uma-mens-fashion"}

    @app.get("/photos/{photo_id}")
    async def serve_product_photo(photo_id: int):
        async with db_manager.session() as session:
            photo = await session.get(ProductPhoto, photo_id)
            if photo is None:
                return Response(status_code=404)

            if photo.image_data:
                return Response(
                    content=photo.image_data,
                    media_type=photo.content_type or "image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"},
                )

            if photo.local_path and Path(photo.local_path).exists():
                data = Path(photo.local_path).read_bytes()
                photo.image_data = data
                photo.content_type = photo.content_type or "image/jpeg"
                await session.flush()
                return Response(
                    content=data,
                    media_type=photo.content_type,
                    headers={"Cache-Control": "public, max-age=86400"},
                )

            if photo.telegram_file_id and bot is not None:
                try:
                    tg_file = await bot.get_file(photo.telegram_file_id)
                    if tg_file.file_path:
                        buf = io.BytesIO()
                        await bot.download_file(tg_file.file_path, destination=buf)
                        data = buf.getvalue()
                        photo.image_data = data
                        photo.content_type = "image/jpeg"
                        await session.flush()
                        return Response(
                            content=data,
                            media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400"},
                        )
                except Exception:
                    pass

        return Response(status_code=404)

    # ─── Public Customer Storefront (/shop) ──────────────────────────────────

    @app.get("/shop", response_class=HTMLResponse)
    async def public_shop(
        request: Request,
        category: Optional[int] = None,
        filter: Optional[str] = None,
    ):
        async with db_manager.session() as session:
            cats = await list_categories(session, only_active=True)
            prods = await list_products(
                session,
                category_id=category,
                only_visible=True,
                only_new=(filter == "new"),
                only_bestsellers=(filter == "bestsellers"),
                only_sale=(filter == "sale"),
                limit=100,
            )
            currency = await _get_currency(session)
        bot_username = await _get_bot_username()
        return templates.TemplateResponse(
            request,
            "shop.html",
            {
                "categories": cats,
                "products": prods,
                "active_cat": category,
                "active_filter": filter,
                "currency": currency,
                "bot_username": bot_username,
            },
        )

    @app.get("/shop/product/{product_id}", response_class=HTMLResponse)
    async def public_shop_product(request: Request, product_id: int):
        async with db_manager.session() as session:
            prod = await get_product(session, product_id, include_hidden=False)
            currency = await _get_currency(session)
        if prod is None:
            return RedirectResponse(url="/shop", status_code=303)

        active_vars = [v for v in prod.variants if v.is_active]
        size_order = ["XS", "S", "M", "L", "XL", "XXL", "ONE SIZE"]
        colors = sorted({v.color for v in active_vars})
        sizes = sorted(
            {v.size for v in active_vars},
            key=lambda s: size_order.index(s) if s in size_order else 99,
        )
        variants_payload = [
            {"id": v.id, "size": v.size, "color": v.color, "stock": v.stock}
            for v in active_vars
        ]
        bot_username = await _get_bot_username()
        return templates.TemplateResponse(
            request,
            "shop_product.html",
            {
                "product": prod,
                "colors": colors,
                "sizes": sizes,
                "variants_json": json.dumps(variants_payload, ensure_ascii=False),
                "currency": currency,
                "bot_username": bot_username,
            },
        )

    # ─── Auth ────────────────────────────────────────────────────────────────

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"error": None})

    @app.post("/login")
    async def login_submit(request: Request, passphrase: str = Form(...)):
        if not settings.admin_passphrase:
            return templates.TemplateResponse(
                request,
                "login.html",
                {"error": "Задайте ADMIN_PASSPHRASE в файле .env для входа в веб-панель."},
                status_code=403,
            )
        if not verify_admin_passphrase(passphrase, settings):
            return templates.TemplateResponse(
                request,
                "login.html",
                {"error": "Неверный пароль администратора."},
                status_code=401,
            )
        resp = RedirectResponse(url="/", status_code=303)
        token = create_web_session_token(settings)
        resp.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            max_age=86400,
        )
        return resp

    @app.post("/logout")
    async def logout():
        resp = RedirectResponse(url="/login", status_code=303)
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    # ─── Dashboard & Backups ─────────────────────────────────────────────────

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            report = await build_analytics_report(session)
            currency = await _get_currency(session)
        backups = list_backups(settings.backup_dir)
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {
                "title": "Аналитика",
                "active": "dashboard",
                "report": report,
                "currency": currency,
                "backups": backups,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/backup")
    async def trigger_backup(request: Request):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            path = await create_database_backup(settings)
            return RedirectResponse(url=f"/?flash=Бэкап+создан:+{path.name}", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/?error={exc}", status_code=303)

    # ─── Products ────────────────────────────────────────────────────────────

    @app.get("/products", response_class=HTMLResponse)
    async def products_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            cats = await list_categories(session, only_active=True)
            prods = await list_products(session, only_visible=False, limit=100)
            currency = await _get_currency(session)
        return templates.TemplateResponse(
            request,
            "products.html",
            {
                "title": "Товары",
                "active": "products",
                "categories": cats,
                "products": prods,
                "currency": currency,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/products/create")
    async def products_create(
        request: Request,
        category_id: int = Form(...),
        sku: str = Form(...),
        name: str = Form(...),
        price: str = Form(...),
        discount_price: str = Form(""),
        colors: str = Form(""),
        sizes: list[str] = Form(default=[]),
        initial_stock: int = Form(0),
        fabric: str = Form(""),
        care_instructions: str = Form(""),
        description: str = Form(""),
        is_new: Optional[str] = Form(None),
        is_bestseller: Optional[str] = Form(None),
        is_sale: Optional[str] = Form(None),
        photo: Optional[UploadFile] = File(None),
        photos: list[UploadFile] = File(default=[]),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            uploads: list[UploadFile] = []
            if photo is not None and photo.filename:
                uploads.append(photo)
            uploads.extend([p for p in photos if p is not None and p.filename])

            prepared_photos = []
            for up in uploads:
                prep = await _prepare_uploaded_photo(up)
                if prep is not None:
                    prepared_photos.append(prep)

            color_list = [c.strip() for c in colors.split(",") if c.strip()]
            size_list = [s.strip().upper() for s in sizes if s.strip()]
            if color_list and not size_list:
                size_list = ["ONE SIZE"]
            if size_list and not color_list:
                color_list = ["Базовый"]

            async with db_manager.session() as session:
                prod = await create_product(
                    session,
                    category_id=category_id,
                    sku=sku,
                    name=name,
                    price=Decimal(price),
                    discount_price=Decimal(discount_price) if discount_price.strip() else None,
                    fabric=fabric,
                    care_instructions=care_instructions,
                    description=description,
                    is_new=bool(is_new),
                    is_bestseller=bool(is_bestseller),
                    is_sale=bool(is_sale),
                )
                for img_bytes, ctype, local_p in prepared_photos:
                    await add_product_photo(
                        session,
                        prod.id,
                        local_path=local_p,
                        image_data=img_bytes,
                        content_type=ctype,
                    )
                for c_name in color_list:
                    for sz in size_list:
                        await upsert_variant(session, prod.id, sz, c_name, max(0, initial_stock))
            return RedirectResponse(url=f"/products/{prod.id}?flash=Товар+создан", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/products?error={exc}", status_code=303)

    @app.get("/products/{product_id}", response_class=HTMLResponse)
    async def product_detail(request: Request, product_id: int, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            prod = await get_product(session, product_id, include_hidden=True)
            currency = await _get_currency(session)
        if prod is None:
            return RedirectResponse(url="/products?error=Товар+не+найден", status_code=303)
        return templates.TemplateResponse(
            request,
            "product_detail.html",
            {
                "title": prod.name,
                "active": "products",
                "product": prod,
                "currency": currency,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/products/{product_id}/update")
    async def product_update(
        request: Request,
        product_id: int,
        name: str = Form(...),
        price: str = Form(...),
        discount_price: str = Form(""),
        fabric: str = Form(""),
        care_instructions: str = Form(""),
        description: str = Form(""),
        is_visible: Optional[str] = Form(None),
        is_new: Optional[str] = Form(None),
        is_bestseller: Optional[str] = Form(None),
        is_sale: Optional[str] = Form(None),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            async with db_manager.session() as session:
                await update_product(
                    session,
                    product_id,
                    name=name,
                    price=Decimal(price),
                    discount_price=Decimal(discount_price) if discount_price.strip() else None,
                    fabric=fabric,
                    care_instructions=care_instructions,
                    description=description,
                    is_visible=bool(is_visible),
                    is_new=bool(is_new),
                    is_bestseller=bool(is_bestseller),
                    is_sale=bool(is_sale),
                )
            return RedirectResponse(url=f"/products/{product_id}?flash=Изменения+сохранены", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/products/{product_id}?error={exc}", status_code=303)

    @app.post("/products/{product_id}/delete")
    async def product_delete(request: Request, product_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await soft_delete_product(session, product_id)
        return RedirectResponse(url="/products?flash=Товар+удалён", status_code=303)

    @app.post("/products/{product_id}/variants")
    async def product_add_variant(
        request: Request,
        product_id: int,
        size: Optional[str] = Form(None),
        sizes: list[str] = Form(default=[]),
        color: str = Form(...),
        stock: int = Form(...),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            color_list = [c.strip() for c in color.split(",") if c.strip()]
            size_list = [s.strip().upper() for s in sizes if s.strip()]
            if not size_list and size and size.strip():
                size_list = [size.strip().upper()]
            if not size_list:
                size_list = ["ONE SIZE"]
            if not color_list:
                raise ValueError("Укажите хотя бы один цвет.")

            async with db_manager.session() as session:
                product = await get_product(session, product_id, include_hidden=True)
                currency = await _get_currency(session)
                for c_name in color_list:
                    for sz in size_list:
                        variant, notify_ids = await upsert_variant(session, product_id, sz, c_name, stock)
                        if notify_ids and product:
                            await notify_back_in_stock(bot, notify_ids, product, variant, currency)
            return RedirectResponse(url=f"/products/{product_id}?flash=Цвета+и+размеры+сохранены", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/products/{product_id}?error={exc}", status_code=303)

    @app.post("/products/{product_id}/variants/{variant_id}/stock")
    async def product_variant_stock(
        request: Request,
        product_id: int,
        variant_id: int,
        stock: int = Form(...),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            variant, notify_ids = await update_variant_stock(session, variant_id, stock)
            product = await get_product(session, product_id, include_hidden=True)
            currency = await _get_currency(session)
            if notify_ids and product:
                await notify_back_in_stock(bot, notify_ids, product, variant, currency)
        return RedirectResponse(url=f"/products/{product_id}?flash=Остаток+обновлён", status_code=303)

    @app.post("/products/{product_id}/variants/{variant_id}/delete")
    async def product_variant_delete(request: Request, product_id: int, variant_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_variant(session, variant_id)
        return RedirectResponse(url=f"/products/{product_id}?flash=Вариант+удалён", status_code=303)

    @app.post("/products/{product_id}/photos")
    async def product_upload_photo(
        request: Request,
        product_id: int,
        photo: Optional[UploadFile] = File(None),
        photos: list[UploadFile] = File(default=[]),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            uploads: list[UploadFile] = []
            if photo is not None and photo.filename:
                uploads.append(photo)
            uploads.extend([p for p in photos if p is not None and p.filename])

            prepared = []
            for up in uploads:
                prep = await _prepare_uploaded_photo(up)
                if prep is not None:
                    prepared.append(prep)

            async with db_manager.session() as session:
                for img_bytes, ctype, local_p in prepared:
                    await add_product_photo(
                        session,
                        product_id,
                        local_path=local_p,
                        image_data=img_bytes,
                        content_type=ctype,
                    )
            return RedirectResponse(url=f"/products/{product_id}?flash=Фото+загружено", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/products/{product_id}?error={exc}", status_code=303)

    @app.post("/products/{product_id}/photos/{photo_id}/delete")
    async def product_delete_photo_route(request: Request, product_id: int, photo_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_product_photo(session, photo_id)
        return RedirectResponse(url=f"/products/{product_id}?flash=Фото+удалено", status_code=303)

    # ─── Orders ──────────────────────────────────────────────────────────────

    @app.get("/orders", response_class=HTMLResponse)
    async def orders_page(request: Request, q: str = "", flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            if q.strip():
                found = await get_order_by_number(session, q.strip().lstrip("#"))
                orders = [found] if found else []
            else:
                orders = await list_all_orders(session, limit=50)
            currency = await _get_currency(session)
        return templates.TemplateResponse(
            request,
            "orders.html",
            {
                "title": "Заказы",
                "active": "orders",
                "orders": orders,
                "q": q,
                "status_labels": ORDER_STATUS_LABELS,
                "currency": currency,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/orders/{order_id}/status")
    async def order_status_update(request: Request, order_id: int, status: str = Form(...)):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            async with db_manager.session() as session:
                order, changed = await update_order_status(session, order_id, status)
                if changed:
                    await notify_customer_order_status(bot, order)
            return RedirectResponse(url="/orders?flash=Статус+обновлён", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/orders?error={exc}", status_code=303)

    # ─── Promos ──────────────────────────────────────────────────────────────

    @app.get("/promos", response_class=HTMLResponse)
    async def promos_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            promos = await list_promo_codes(session)
            currency = await _get_currency(session)
        return templates.TemplateResponse(
            request,
            "promos.html",
            {
                "title": "Промокоды",
                "active": "promos",
                "promos": promos,
                "currency": currency,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/promos/create")
    async def promos_create(
        request: Request,
        code: str = Form(...),
        discount_type: str = Form(...),
        discount_value: str = Form(...),
        min_order_amount: str = Form("0"),
        valid_until: str = Form(""),
        max_uses: str = Form(""),
        description: str = Form(""),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            dt = (
                datetime.strptime(valid_until.strip(), "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, tzinfo=timezone.utc
                )
                if valid_until.strip()
                else None
            )
            async with db_manager.session() as session:
                await create_promo_code(
                    session,
                    code=code,
                    discount_type=discount_type,
                    discount_value=Decimal(discount_value),
                    min_order_amount=Decimal(min_order_amount or "0"),
                    valid_until=dt,
                    max_uses=int(max_uses) if max_uses.strip() else None,
                    description=description,
                )
            return RedirectResponse(url="/promos?flash=Промокод+создан", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/promos?error={exc}", status_code=303)

    @app.post("/promos/{promo_id}/toggle")
    async def promos_toggle(request: Request, promo_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await toggle_promo_active(session, promo_id)
        return RedirectResponse(url="/promos?flash=Статус+изменён", status_code=303)

    @app.post("/promos/{promo_id}/delete")
    async def promos_delete(request: Request, promo_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_promo_code(session, promo_id)
        return RedirectResponse(url="/promos?flash=Промокод+удалён", status_code=303)

    # ─── Size Guides ─────────────────────────────────────────────────────────

    @app.get("/size-guides", response_class=HTMLResponse)
    async def size_guides_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            cats = await list_categories(session, only_active=True)
            grouped = []
            for c in cats:
                entries = await get_category_size_guide(session, c.id)
                grouped.append((c, entries))
        return templates.TemplateResponse(
            request,
            "size_guides.html",
            {
                "title": "Размерные таблицы",
                "active": "size_guides",
                "categories": cats,
                "grouped": grouped,
                "selected_category_id": cats[0].id if cats else None,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/size-guides/upsert")
    async def size_guides_upsert(
        request: Request,
        category_id: int = Form(...),
        size: str = Form(...),
        chest: str = Form(""),
        waist: str = Form(""),
        hips: str = Form(""),
        garment_length: str = Form(""),
        sleeve_length: str = Form(""),
        shoulder_width: str = Form(""),
        inseam: str = Form(""),
        extra_notes: str = Form(""),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            async with db_manager.session() as session:
                await upsert_size_guide_entry(
                    session,
                    category_id=category_id,
                    size=size,
                    chest=chest,
                    waist=waist,
                    hips=hips,
                    garment_length=garment_length,
                    sleeve_length=sleeve_length,
                    shoulder_width=shoulder_width,
                    inseam=inseam,
                    extra_notes=extra_notes,
                )
            return RedirectResponse(url="/size-guides?flash=Размер+сохранён", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/size-guides?error={exc}", status_code=303)

    # ─── Store Settings ──────────────────────────────────────────────────────

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            cities = await list_cities(session, only_active=False)
            deliv = await list_delivery_methods(session, only_active=False)
            pay = await list_payment_methods(session, only_active=False)
            smap = await get_all_settings(session)
            currency = await _get_currency(session)
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                "title": "Настройки магазина",
                "active": "settings",
                "cities": cities,
                "delivery_methods": deliv,
                "payment_methods": pay,
                "settings_map": smap,
                "setting_labels": SETTING_LABELS,
                "currency": currency,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/settings/cities/add")
    async def settings_city_add(request: Request, name: str = Form(...)):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await add_city(session, name)
        return RedirectResponse(url="/settings?flash=Город+добавлен", status_code=303)

    @app.post("/settings/cities/{city_id}/delete")
    async def settings_city_del(request: Request, city_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_city(session, city_id)
        return RedirectResponse(url="/settings?flash=Город+удалён", status_code=303)

    @app.post("/settings/delivery/add")
    async def settings_deliv_add(
        request: Request,
        name: str = Form(...),
        price: str = Form(...),
        estimated_days: str = Form(""),
        free_from_amount: str = Form(""),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await upsert_delivery_method(
                session,
                name=name,
                price=Decimal(price),
                estimated_days=estimated_days,
                free_from_amount=Decimal(free_from_amount) if free_from_amount.strip() else None,
            )
        return RedirectResponse(url="/settings?flash=Способ+доставки+сохранён", status_code=303)

    @app.post("/settings/delivery/{method_id}/delete")
    async def settings_deliv_del(request: Request, method_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_delivery_method(session, method_id)
        return RedirectResponse(url="/settings?flash=Способ+доставки+удалён", status_code=303)

    @app.post("/settings/payment/add")
    async def settings_pay_add(
        request: Request,
        name: str = Form(...),
        description: str = Form(""),
        instructions: str = Form(""),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await upsert_payment_method(session, name=name, description=description, instructions=instructions)
        return RedirectResponse(url="/settings?flash=Способ+оплаты+сохранён", status_code=303)

    @app.post("/settings/payment/{method_id}/delete")
    async def settings_pay_del(request: Request, method_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            await delete_payment_method(session, method_id)
        return RedirectResponse(url="/settings?flash=Способ+оплаты+удалён", status_code=303)

    @app.post("/settings/texts")
    async def settings_texts_save(request: Request):
        if not _is_authenticated(request):
            return _redirect_login()
        form = await request.form()
        async with db_manager.session() as session:
            for key in SETTING_LABELS.keys():
                if key in form:
                    await set_setting(session, key, str(form[key]))
        return RedirectResponse(url="/settings?flash=Тексты+сохранены", status_code=303)

    # ─── Support & Broadcasts ────────────────────────────────────────────────

    @app.get("/support", response_class=HTMLResponse)
    async def support_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            tickets = await list_tickets(session, limit=30)
            opted_in = int(
                (
                    await session.scalar(
                        select(func.count(User.id)).where(
                            User.marketing_consent.is_(True), User.is_blocked.is_(False)
                        )
                    )
                )
                or 0
            )
        return templates.TemplateResponse(
            request,
            "support.html",
            {
                "title": "Поддержка и рассылки",
                "active": "support",
                "tickets": tickets,
                "opted_in": opted_in,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/support/{ticket_id}/reply")
    async def support_reply(request: Request, ticket_id: int, text: str = Form(...)):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            ticket = await reply_to_ticket(
                session,
                ticket_id=ticket_id,
                sender_role="admin",
                sender_telegram_id=settings.owner_ids[0] if settings.owner_ids else 0,
                text=text,
            )
            if bot and ticket.user:
                try:
                    await bot.send_message(
                        ticket.user.telegram_id,
                        f"💬 <b>ОТВЕТ МЕНЕДЖЕРА UMA (#{escape(ticket.ticket_number)})</b>\n"
                        f"━━━━━━━━━━━━━━━━━━\n{escape(text)}",
                        parse_mode="HTML",
                        reply_markup=customer_ticket_kb(ticket.id),
                    )
                except Exception:
                    pass
        return RedirectResponse(url="/support?flash=Ответ+отправлен", status_code=303)

    @app.post("/broadcast")
    async def web_broadcast(
        request: Request,
        category: str = Form(...),
        message_text: str = Form(...),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            log = await send_marketing_broadcast(
                bot,
                session,
                admin_telegram_id=settings.owner_ids[0] if settings.owner_ids else 0,
                category=category,
                message_text=message_text,
            )
        return RedirectResponse(
            url=f"/support?flash=Рассылка+выполнена+(получателей:+{log.recipients_count})",
            status_code=303,
        )

    # ─── Admins Management ───────────────────────────────────────────────────

    @app.get("/admins", response_class=HTMLResponse)
    async def admins_page(request: Request, flash: str = "", error: str = ""):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            admins = await list_active_admins(session)
        return templates.TemplateResponse(
            request,
            "admins.html",
            {
                "title": "Администраторы",
                "active": "admins",
                "admins": admins,
                "flash": flash,
                "error": error,
            },
        )

    @app.post("/admins/add")
    async def admins_add(
        request: Request,
        telegram_id: int = Form(...),
        full_name: str = Form(...),
        role: str = Form(AdminRole.OWNER.value),
    ):
        if not _is_authenticated(request):
            return _redirect_login()
        try:
            async with db_manager.session() as session:
                await add_or_update_staff(session, telegram_id, full_name, role=role)
            return RedirectResponse(url="/admins?flash=Администратор+добавлен", status_code=303)
        except Exception as exc:
            return RedirectResponse(url=f"/admins?error={exc}", status_code=303)

    @app.post("/admins/{telegram_id}/delete")
    async def admins_delete(request: Request, telegram_id: int):
        if not _is_authenticated(request):
            return _redirect_login()
        async with db_manager.session() as session:
            admin = await session.scalar(
                select(AdminUser).where(AdminUser.telegram_id == telegram_id)
            )
            if admin is not None:
                admin.is_active = False
                admin.last_auth_at = None
                await session.flush()
        return RedirectResponse(url="/admins?flash=Администратор+удалён", status_code=303)

    return app

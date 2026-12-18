"""Integration tests for the UMA Web Admin Panel (FastAPI)."""

from __future__ import annotations

import httpx
import pytest

from uma_bot.config import Settings
from uma_bot.db.base import DatabaseManager
from uma_bot.services.catalog_service import list_categories, list_products
from uma_bot.web.app import create_web_app


@pytest.mark.asyncio
async def test_web_admin_auth_and_crud(db_manager: DatabaseManager, test_settings: Settings):
    app = create_web_app(db_manager, test_settings, bot=None)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Unauthenticated request redirects to /login
        resp = await client.get("/", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

        # 2. Wrong passphrase rejected
        bad = await client.post("/login", data={"passphrase": "wrong"}, follow_redirects=False)
        assert bad.status_code == 401

        # 3. Valid passphrase sets HttpOnly cookie and grants access
        good = await client.post(
            "/login",
            data={"passphrase": test_settings.admin_passphrase},
            follow_redirects=False,
        )
        assert good.status_code == 303
        assert "uma_admin_session" in client.cookies

        # 4. Dashboard loads with UMA brand aesthetic
        dash = await client.get("/")
        assert dash.status_code == 200
        assert "STYLE IS A STATEMENT." in dash.text

        # 5. Create a product via Web Admin
        async with db_manager.session() as session:
            cats = await list_categories(session)
            cat_id = cats[0].id

        create_resp = await client.post(
            "/products/create",
            data={
                "category_id": str(cat_id),
                "sku": "UMA-WEB-01",
                "name": "UMA Tailored Polo",
                "price": "250000",
                "colors": "Чёрный, Белый",
                "sizes": ["M", "L"],
                "initial_stock": "4",
                "fabric": "100% мерсеризованный хлопок",
                "care_instructions": "Стирка при 30°C",
                "description": "Минималистичное поло.",
                "is_new": "1",
            },
            follow_redirects=False,
        )
        assert create_resp.status_code == 303

        async with db_manager.session() as session:
            prods = await list_products(session, only_visible=False)
            assert len(prods) == 1
            assert prods[0].sku == "UMA-WEB-01"
            assert len(prods[0].variants) == 4  # 2 colors x 2 sizes
            prod_id = prods[0].id

        # 6. Add multiple colors & sizes at once via Web Admin
        var_resp = await client.post(
            f"/products/{prod_id}/variants",
            data={"sizes": ["XL"], "color": "Тёмно-синий, Графитовый", "stock": "10"},
            follow_redirects=False,
        )
        assert var_resp.status_code == 303

        # 6b. Admins management page: list, add & remove Telegram admin
        admins_resp = await client.get("/admins")
        assert admins_resp.status_code == 200
        add_adm = await client.post(
            "/admins/add",
            data={"telegram_id": "555777999", "full_name": "Ezoza Owner", "role": "owner"},
            follow_redirects=False,
        )
        assert add_adm.status_code == 303
        admins_after = await client.get("/admins")
        assert "555777999" in admins_after.text
        del_adm = await client.post("/admins/555777999/delete", follow_redirects=False)
        assert del_adm.status_code == 303

        # 6c. Upload a real image, verify DB-backed photo serving & public /shop storefront!
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (200, 260), "#142C50").save(buf, format="PNG")
        img_bytes = buf.getvalue()

        upload_resp = await client.post(
            f"/products/{prod_id}/photos",
            files={"photos": ("shirt.png", img_bytes, "image/png")},
            follow_redirects=False,
        )
        assert upload_resp.status_code == 303

        async with db_manager.session() as session:
            prods_with_photo = await list_products(session, only_visible=False)
            assert len(prods_with_photo[0].photos) == 1
            photo_id = prods_with_photo[0].photos[0].id
            assert prods_with_photo[0].photos[0].image_data is not None

        # Public photo endpoint & public storefront require NO admin login
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as pub_client:
            photo_res = await pub_client.get(f"/photos/{photo_id}")
            assert photo_res.status_code == 200
            assert photo_res.headers["content-type"].startswith("image/")
            assert len(photo_res.content) > 100

            shop_res = await pub_client.get("/shop")
            assert shop_res.status_code == 200
            assert "UMA Tailored Polo" in shop_res.text
            assert f"/photos/{photo_id}" in shop_res.text

            detail_res = await pub_client.get(f"/shop/product/{prod_id}")
            assert detail_res.status_code == 200
            assert f"/photos/{photo_id}" in detail_res.text
            assert "Тёмно-синий" in detail_res.text

        # 7. Create promo code, city, delivery method, payment method & size guide
        assert (
            await client.post(
                "/promos/create",
                data={"code": "WEB15", "discount_type": "percent", "discount_value": "15"},
                follow_redirects=False,
            )
        ).status_code == 303

        assert (
            await client.post(
                "/settings/cities/add",
                data={"name": "Казань"},
                follow_redirects=False,
            )
        ).status_code == 303

        assert (
            await client.post(
                "/size-guides/upsert",
                data={"category_id": str(cat_id), "size": "M", "chest": "98-102", "garment_length": "70"},
                follow_redirects=False,
            )
        ).status_code == 303

        # 8. Trigger database backup
        bkp = await client.post("/backup", follow_redirects=False)
        assert bkp.status_code == 303
        assert "Бэкап" in bkp.headers["location"] or "%D0%91%D1%8D%D0%BA%D0%B0%D0%BF" in bkp.headers["location"]

"""Router registration for UMA Men's Fashion Telegram Bot."""

from __future__ import annotations

from aiogram import Dispatcher

from uma_bot.bot.handlers import (
    admin_auth,
    admin_customers,
    admin_orders,
    admin_products,
    admin_store,
    cart,
    catalog,
    checkout,
    errors,
    favorites,
    info,
    orders,
    size_guide,
    start,
    support,
)


ALL_ROUTERS = [
    errors.router,
    start.router,
    admin_auth.router,
    admin_products.router,
    admin_orders.router,
    admin_store.router,
    admin_customers.router,
    checkout.router,
    catalog.router,
    favorites.router,
    cart.router,
    orders.router,
    size_guide.router,
    info.router,
    support.router,
]


def register_all_routers(dp: Dispatcher) -> None:
    for router in ALL_ROUTERS:
        router._parent_router = None
        dp.include_router(router)

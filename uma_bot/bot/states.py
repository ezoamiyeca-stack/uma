"""FSM States for customer checkout, cart promo, support & admin workflows."""

from aiogram.fsm.state import State, StatesGroup


class CartPromoStates(StatesGroup):
    waiting_for_code = State()


class CheckoutStates(StatesGroup):
    step1_review = State()
    step2_full_name = State()
    step3_phone = State()
    step4_city = State()
    step5_address = State()
    step6_delivery = State()
    step7_payment = State()
    step8_confirm = State()
    entering_promo = State()


class SupportStates(StatesGroup):
    waiting_for_message = State()
    waiting_for_order_number = State()
    waiting_for_reply = State()


class AdminAuthStates(StatesGroup):
    waiting_for_passphrase = State()


class AdminProductCreateStates(StatesGroup):
    category = State()
    sku = State()
    name = State()
    description = State()
    price = State()
    discount_price = State()
    fabric = State()
    care = State()
    photos = State()
    variant_size = State()
    variant_color = State()
    variant_stock = State()


class AdminProductEditStates(StatesGroup):
    waiting_for_value = State()
    waiting_for_photo = State()
    adding_variant_size = State()
    adding_variant_color = State()
    adding_variant_stock = State()
    editing_variant_stock = State()


class AdminOrderStates(StatesGroup):
    searching_by_number = State()


class AdminPromoCreateStates(StatesGroup):
    code = State()
    discount_type = State()
    discount_value = State()
    min_order = State()
    valid_until = State()
    max_uses = State()
    description = State()


class AdminStoreSettingsStates(StatesGroup):
    adding_city = State()
    adding_delivery_name = State()
    adding_delivery_price = State()
    adding_delivery_days = State()
    adding_delivery_free_from = State()
    adding_payment_name = State()
    adding_payment_desc = State()
    adding_payment_instructions = State()
    editing_setting_value = State()
    adding_staff_id = State()
    adding_staff_name = State()
    editing_size_guide = State()


class AdminBroadcastStates(StatesGroup):
    choosing_category = State()
    entering_text = State()
    confirming = State()


class AdminSupportReplyStates(StatesGroup):
    waiting_for_reply = State()

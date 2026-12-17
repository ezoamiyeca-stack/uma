"""Input validation helpers for customer checkout & admin forms."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

PHONE_RE = re.compile(r"^\+?[\d\s\-\(\)]{7,20}$")
PROMO_RE = re.compile(r"^[A-Za-z0-9_\-]{3,32}$")
SKU_RE = re.compile(r"^[A-Za-z0-9_\-\.]{2,32}$")


def validate_full_name(text: str) -> tuple[bool, str]:
    clean = " ".join(text.strip().split())
    if len(clean) < 3 or len(clean) > 120:
        return False, "Пожалуйста, введите корректные имя и фамилию (от 3 до 120 символов)."
    if len(clean.split()) < 2:
        return False, "Пожалуйста, укажите и имя, и фамилию через пробел."
    return True, clean


def validate_phone(text: str) -> tuple[bool, str]:
    clean = text.strip()
    digits = re.sub(r"\D", "", clean)
    if not PHONE_RE.match(clean) or len(digits) < 7 or len(digits) > 15:
        return False, "Введите корректный номер телефона (например, +7 999 123-45-67)."
    return True, clean


def validate_address(text: str) -> tuple[bool, str]:
    clean = " ".join(text.strip().split())
    if len(clean) < 5 or len(clean) > 300:
        return False, "Укажите подробный адрес доставки (улица, дом, квартира/офис)."
    return True, clean


def parse_decimal(text: str, *, allow_zero: bool = True) -> Optional[Decimal]:
    clean = text.strip().replace(" ", "").replace(",", ".")
    try:
        val = Decimal(clean)
    except InvalidOperation:
        return None
    if val < 0 or (not allow_zero and val == 0):
        return None
    return val.quantize(Decimal("0.01"))


def parse_non_negative_int(text: str) -> Optional[int]:
    clean = text.strip()
    if not clean.isdigit():
        return None
    return int(clean)


def parse_date_yyyy_mm_dd(text: str) -> Optional[datetime]:
    clean = text.strip()
    try:
        dt = datetime.strptime(clean, "%Y-%m-%d")
        return dt.replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)
    except ValueError:
        return None


def validate_sku(text: str) -> tuple[bool, str]:
    clean = text.strip().upper()
    if not SKU_RE.match(clean):
        return False, "Артикул должен содержать 2–32 символа (латиница, цифры, '-', '_', '.')."
    return True, clean


def validate_promo_code_format(text: str) -> tuple[bool, str]:
    clean = text.strip().upper()
    if not PROMO_RE.match(clean):
        return False, "Промокод должен содержать 3–32 символа (латиница, цифры, '-' или '_')."
    return True, clean

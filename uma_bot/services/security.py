"""Security utilities: PBKDF2 hashing, admin RBAC, Telegram session unlock & signed Web tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from uma_bot.config import Settings
from uma_bot.db.models import AdminRole, AdminUser, utcnow

PBKDF2_ITERATIONS = 200_000


def hash_secret(plain: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_secret(plain: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        dk = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def verify_admin_passphrase(candidate: str, settings: Settings, admin: Optional[AdminUser] = None) -> bool:
    """Verify passphrase against per-admin hash (if set) or environment ADMIN_PASSPHRASE."""
    if not candidate:
        return False
    if admin is not None and admin.passphrase_hash:
        return verify_secret(candidate, admin.passphrase_hash)
    if not settings.admin_passphrase:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), settings.admin_passphrase.encode("utf-8"))


async def get_active_admin(session: AsyncSession, telegram_id: int) -> Optional[AdminUser]:
    return await session.scalar(
        select(AdminUser).where(
            AdminUser.telegram_id == telegram_id,
            AdminUser.is_active.is_(True),
        )
    )


async def is_admin_session_valid(
    session: AsyncSession,
    telegram_id: int,
    settings: Settings,
) -> tuple[bool, Optional[AdminUser]]:
    """Return (is_authenticated, admin_record).

    If ADMIN_PASSPHRASE is configured, admin must authenticate within session timeout.
    If ADMIN_PASSPHRASE is empty (only allowed if owner explicitly left it blank),
    Telegram ID allow-list still strictly restricts access.
    """
    admin = await get_active_admin(session, telegram_id)
    if admin is None:
        return False, None

    if not settings.admin_passphrase and not admin.passphrase_hash:
        return True, admin

    if admin.last_auth_at is None:
        return False, admin

    last_auth = admin.last_auth_at
    if last_auth.tzinfo is None:
        last_auth = last_auth.replace(tzinfo=timezone.utc)
    expires_at = last_auth + timedelta(minutes=settings.admin_session_timeout_minutes)
    if utcnow() > expires_at:
        return False, admin

    return True, admin


async def authenticate_admin(
    session: AsyncSession,
    telegram_id: int,
    passphrase: str,
    settings: Settings,
) -> tuple[bool, Optional[AdminUser]]:
    admin = await get_active_admin(session, telegram_id)
    if admin is None:
        return False, None
    if not verify_admin_passphrase(passphrase, settings, admin):
        return False, admin
    admin.last_auth_at = utcnow()
    await session.flush()
    return True, admin


async def logout_admin(session: AsyncSession, telegram_id: int) -> None:
    admin = await get_active_admin(session, telegram_id)
    if admin is not None:
        admin.last_auth_at = None
        await session.flush()


async def add_or_update_staff(
    session: AsyncSession,
    telegram_id: int,
    full_name: str,
    role: str = AdminRole.MANAGER.value,
) -> AdminUser:
    if role not in (AdminRole.OWNER.value, AdminRole.MANAGER.value):
        raise ValueError("Invalid admin role")
    existing = await session.scalar(select(AdminUser).where(AdminUser.telegram_id == telegram_id))
    if existing:
        existing.full_name = full_name.strip()
        existing.role = role
        existing.is_active = True
        await session.flush()
        return existing
    admin = AdminUser(
        telegram_id=telegram_id,
        full_name=full_name.strip(),
        role=role,
        is_active=True,
    )
    session.add(admin)
    await session.flush()
    return admin


async def remove_staff(session: AsyncSession, telegram_id: int) -> bool:
    admin = await session.scalar(select(AdminUser).where(AdminUser.telegram_id == telegram_id))
    if admin is None or admin.role == AdminRole.OWNER.value:
        return False
    admin.is_active = False
    admin.last_auth_at = None
    await session.flush()
    return True


async def list_active_admins(session: AsyncSession) -> list[AdminUser]:
    return list(
        (
            await session.scalars(
                select(AdminUser).where(AdminUser.is_active.is_(True)).order_by(AdminUser.id)
            )
        ).all()
    )


def create_web_session_token(settings: Settings, identifier: str = "owner") -> str:
    s = URLSafeTimedSerializer(settings.effective_web_secret_key, salt="uma-web-admin")
    return s.dumps({"sub": identifier, "iat": int(datetime.now(timezone.utc).timestamp())})


def verify_web_session_token(settings: Settings, token: str, max_age_seconds: int = 86400) -> Optional[dict]:
    if not token:
        return None
    s = URLSafeTimedSerializer(settings.effective_web_secret_key, salt="uma-web-admin")
    try:
        return s.loads(token, max_age=max_age_seconds)
    except (BadSignature, SignatureExpired):
        return None

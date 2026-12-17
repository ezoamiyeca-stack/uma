"""Customer support tickets & bidirectional buyer <-> manager messaging."""

from __future__ import annotations

import secrets
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from uma_bot.db.models import SupportMessage, SupportTicket, SupportTopic, utcnow


async def _generate_ticket_number(session: AsyncSession) -> str:
    for _ in range(10):
        candidate = f"SUP-{secrets.token_hex(3).upper()}"
        exists = await session.scalar(
            select(SupportTicket.id).where(SupportTicket.ticket_number == candidate)
        )
        if exists is None:
            return candidate
    return f"SUP-{secrets.token_hex(4).upper()}"


async def create_ticket(
    session: AsyncSession,
    *,
    user_id: int,
    sender_telegram_id: int,
    topic: str,
    text: str,
    related_product_id: Optional[int] = None,
    related_order_number: Optional[str] = None,
) -> SupportTicket:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Сообщение не может быть пустым.")
    valid_topics = {t.value for t in SupportTopic}
    if topic not in valid_topics:
        topic = SupportTopic.QUESTION.value

    ticket = SupportTicket(
        ticket_number=await _generate_ticket_number(session),
        user_id=user_id,
        topic=topic,
        related_product_id=related_product_id,
        related_order_number=related_order_number,
        status="open",
        messages=[
            SupportMessage(
                sender_role="customer",
                sender_telegram_id=sender_telegram_id,
                text=clean_text,
            )
        ],
    )
    session.add(ticket)
    await session.flush()
    return await get_ticket(session, ticket.id)  # type: ignore[return-value]


async def get_ticket(session: AsyncSession, ticket_id: int) -> Optional[SupportTicket]:
    return await session.scalar(
        select(SupportTicket)
        .options(selectinload(SupportTicket.messages), selectinload(SupportTicket.user))
        .where(SupportTicket.id == ticket_id)
    )


async def reply_to_ticket(
    session: AsyncSession,
    *,
    ticket_id: int,
    sender_role: str,
    sender_telegram_id: int,
    text: str,
) -> SupportTicket:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Текст ответа не может быть пустым.")

    ticket = await get_ticket(session, ticket_id)
    if ticket is None:
        raise ValueError("Обращение не найдено.")

    msg = SupportMessage(
        ticket_id=ticket.id,
        sender_role=sender_role,
        sender_telegram_id=sender_telegram_id,
        text=clean_text,
    )
    ticket.messages.append(msg)
    ticket.status = "answered" if sender_role == "admin" else "open"
    ticket.updated_at = utcnow()
    await session.flush()
    return ticket


async def close_ticket(session: AsyncSession, ticket_id: int) -> Optional[SupportTicket]:
    ticket = await get_ticket(session, ticket_id)
    if ticket is None:
        return None
    ticket.status = "closed"
    ticket.updated_at = utcnow()
    await session.flush()
    return ticket


async def list_tickets(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    user_id: Optional[int] = None,
    limit: int = 30,
) -> list[SupportTicket]:
    stmt = (
        select(SupportTicket)
        .options(selectinload(SupportTicket.messages), selectinload(SupportTicket.user))
        .order_by(SupportTicket.updated_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    if user_id is not None:
        stmt = stmt.where(SupportTicket.user_id == user_id)
    return list((await session.scalars(stmt)).unique().all())

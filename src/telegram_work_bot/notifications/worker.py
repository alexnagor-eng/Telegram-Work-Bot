"""PostgreSQL-coordinated at-least-once Telegram notification worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.database import session_scope
from telegram_work_bot.db.models import Notification, User
from telegram_work_bot.materials import telegram_notices as materials_notices
from telegram_work_bot.notifications.service import NotificationService

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
LEASE_SECONDS = 60


class TelegramSender(Protocol):
    async def send_message(
        self, *, chat_id: int, text: str, message_thread_id: int | None = None
    ) -> object: ...


class NotificationWorker:
    """Claim, validate and deliver one notification without holding DB locks over I/O."""

    def __init__(
        self, *, sender: TelegramSender | None = None, worker_id: str | None = None
    ) -> None:
        self.worker_id = worker_id or str(uuid4())
        self.sender = sender
        self._claim_tokens: dict[UUID, str] = {}

    async def claim_next(self, session: AsyncSession) -> UUID | None:
        now = datetime.now(UTC)
        notification = await session.scalar(
            select(Notification)
            .where(
                or_(
                    (Notification.channel == "TELEGRAM")
                    & Notification.status.in_(["PENDING", "RETRY_WAIT"])
                    & or_(
                        Notification.next_attempt_at.is_(None),
                        Notification.next_attempt_at <= now,
                    ),
                    (Notification.channel == "TELEGRAM")
                    & (Notification.status == "CLAIMED")
                    & (Notification.lease_until <= now),
                )
            )
            .order_by(Notification.next_attempt_at, Notification.created_at, Notification.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if notification is None:
            return None
        claim_token = f"{self.worker_id}:{uuid4()}"
        notification.status = "CLAIMED"
        notification.claimed_by = claim_token
        notification.lease_until = now + timedelta(seconds=LEASE_SECONDS)
        await session.flush()
        self._claim_tokens[notification.id] = claim_token
        return notification.id

    async def process_one(self) -> bool:
        async with session_scope() as session:
            notification_id = await self.claim_next(session)
        if notification_id is None:
            return False
        if self.sender is None:
            raise RuntimeError("NotificationWorker.sender is required")
        claim_token = self._claim_tokens.get(notification_id)
        if claim_token is None:
            return True
        async with session_scope() as session:
            candidate = await session.get(Notification, notification_id)
            materials = candidate is not None and candidate.event_type in materials_notices.NOTICES
            binding = (
                materials_notices.binding_id(candidate)
                if materials and candidate is not None
                else None
            )
        if materials:
            try:
                await self._process_materials(notification_id, claim_token, binding)
            finally:
                self._claim_tokens.pop(notification_id, None)
            return True
        async with session_scope() as session:
            notification = await session.scalar(
                select(Notification).where(
                    Notification.id == notification_id,
                    Notification.status == "CLAIMED",
                    Notification.claimed_by == claim_token,
                    Notification.lease_until > func.now(),
                )
            )
            if notification is None:
                return True
            if not await NotificationService.delivery_allowed(session, notification):
                await self._mark_obsolete(session, notification_id, claim_token)
                return True
            user = await session.scalar(
                select(User).where(User.id == notification.recipient_user_id)
            )
            if user is None or user.telegram_id is None:
                await self._mark_obsolete(session, notification_id, claim_token)
                return True
            body = notification.body
            telegram_id = user.telegram_id
        async with session_scope() as session:
            if not await self._claim_is_current(session, notification_id, claim_token):
                return True
        try:
            await self.sender.send_message(chat_id=telegram_id, text=body)
        except Exception as error:
            await self._record_failure(notification_id, self._is_transient(error))
        else:
            await self._record_delivered(notification_id)
        return True

    async def _process_materials(self, identifier: UUID, token: str, binding: UUID | None) -> None:
        sender = self.sender
        assert sender is not None
        async with materials_notices.publication_lock(binding):
            async with session_scope() as session:
                row = await session.scalar(
                    select(Notification).where(
                        Notification.id == identifier,
                        Notification.status == "CLAIMED",
                        Notification.claimed_by == token,
                        Notification.lease_until > func.now(),
                    )
                )
                if row is None:
                    return
                target = await materials_notices.destination(session, row)
                if target is None:
                    await self._mark_obsolete(session, identifier, token)
                    return
                if row.attempts >= MAX_ATTEMPTS:
                    self._apply_failure(row, False, counted=True)
                    return
                if row.lease_until is None or row.lease_until <= datetime.now(UTC) + timedelta(
                    seconds=15
                ):
                    return
                defer_until = await materials_notices.throttle(session, row)
                if defer_until is not None:
                    row.status = "RETRY_WAIT"
                    row.claimed_by = None
                    row.lease_until = None
                    row.next_attempt_at = defer_until
                    return
                # Charge the attempt before I/O, including a process crash after Telegram accepts.
                row.attempts += 1
            async with session_scope() as session:
                if not await self._claim_is_current(session, identifier, token):
                    return
            try:
                async with asyncio.timeout(12):
                    if target[2] is None:
                        sent = await sender.send_message(chat_id=target[0], text=target[1])
                    else:
                        sent = await sender.send_message(
                            chat_id=target[0], text=target[1], message_thread_id=target[2]
                        )
            except Exception as error:
                await self._record_failure(identifier, self._is_transient(error), counted=True)
            else:
                message_id = getattr(sent, "message_id", None)
                await self._record_delivered(
                    identifier, message_id=message_id if isinstance(message_id, int) else None
                )

    @staticmethod
    async def _claim_is_current(
        session: AsyncSession, notification_id: UUID, claim_token: str
    ) -> bool:
        return bool(
            await session.scalar(
                select(Notification.id).where(
                    Notification.id == notification_id,
                    Notification.status == "CLAIMED",
                    Notification.claimed_by == claim_token,
                    Notification.lease_until > func.now(),
                )
            )
        )

    @staticmethod
    async def _mark_obsolete(
        session: AsyncSession, notification_id: UUID, claim_token: str
    ) -> None:
        await session.execute(
            update(Notification)
            .where(
                Notification.id == notification_id,
                Notification.status == "CLAIMED",
                Notification.claimed_by == claim_token,
                Notification.lease_until > func.now(),
            )
            .values(
                status="OBSOLETE",
                claimed_by=None,
                lease_until=None,
            )
        )

    async def _record_delivered(
        self, notification_id: UUID, *, message_id: int | None = None
    ) -> None:
        claim_token = self._claim_tokens.get(notification_id)
        if claim_token is None:
            return
        async with session_scope() as session:
            notification = await session.scalar(
                select(Notification)
                .where(
                    Notification.id == notification_id,
                    Notification.status == "CLAIMED",
                    Notification.claimed_by == claim_token,
                    Notification.lease_until > func.now(),
                )
                .with_for_update()
            )
            if notification is None:
                return
            now = datetime.now(UTC)
            notification.status = "DELIVERED"
            notification.sent_at = now
            notification.claimed_by = None
            notification.lease_until = None
            notification.failure_category = None
            notification.failure_message = None
            if message_id is not None and notification.event_type in materials_notices.NOTICES:
                await materials_notices.link_card(session, notification, message_id)

    async def _record_failure(
        self, notification_id: UUID, transient: bool, *, counted: bool = False
    ) -> None:
        claim_token = self._claim_tokens.get(notification_id)
        if claim_token is None:
            return
        async with session_scope() as session:
            notification = await session.scalar(
                select(Notification)
                .where(
                    Notification.id == notification_id,
                    Notification.status == "CLAIMED",
                    Notification.claimed_by == claim_token,
                    Notification.lease_until > func.now(),
                )
                .with_for_update()
            )
            if notification is None:
                return
            self._apply_failure(notification, transient, counted=counted)

    @staticmethod
    def _apply_failure(
        notification: Notification, transient: bool, *, counted: bool = False
    ) -> None:
        if not counted:
            notification.attempts += 1
        notification.claimed_by = None
        notification.lease_until = None
        notification.failure_category = "TRANSIENT" if transient else "PERMANENT"
        notification.failure_message = "Telegram delivery failed"
        if transient and notification.attempts < MAX_ATTEMPTS:
            notification.status = "RETRY_WAIT"
            notification.next_attempt_at = datetime.now(UTC) + timedelta(
                seconds=min(3600, 30 * (2 ** (notification.attempts - 1)))
            )
        else:
            notification.status = "FAILED_TERMINAL"
            notification.failed_at = datetime.now(UTC)

    @staticmethod
    def _is_transient(error: Exception) -> bool:
        name = type(error).__name__.casefold()
        return any(
            token in name for token in ("network", "timeout", "retry", "server", "unavailable")
        )

"""Expiration processing for time-bound delegated role assignments."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import UserAccessScope, UserRole
from telegram_work_bot.security.audit import AuditService


async def expire_due_delegations(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    """Atomically revoke expired delegations and append one audit event per assignment."""

    current_time = now or datetime.now(UTC)
    assignments = tuple(
        (
            await session.execute(
                select(UserRole)
                .where(
                    UserRole.delegated_from_user_id.is_not(None),
                    UserRole.revoked_at.is_(None),
                    UserRole.valid_until.is_not(None),
                    UserRole.valid_until <= current_time,
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for assignment in assignments:
        assignment.revoked_at = current_time
        scopes = (
            await session.execute(
                select(UserAccessScope).where(
                    UserAccessScope.user_role_id == assignment.id,
                    UserAccessScope.revoked_at.is_(None),
                )
            )
        ).scalars()
        for scope in scopes:
            scope.revoked_at = current_time
        AuditService.record(
            session,
            action="DELEGATION_EXPIRE",
            entity_type="USER_ROLE",
            entity_id=assignment.id,
            actor_user_id=assignment.delegated_from_user_id,
        )
    if assignments:
        await session.flush()
    return len(assignments)

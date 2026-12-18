"""Scoped CP4 notification history, retry and preference services."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ApprovalRoute,
    Correction,
    Notification,
    NotificationSetting,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
)
from telegram_work_bot.notifications.service import NotificationService
from telegram_work_bot.security.access import AccessDeniedError, Principal, ResourceContext
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode


class NotificationAdminError(RuntimeError):
    """Safe domain error for CP4 notification administration."""


class NotificationAdminService:
    def __init__(self) -> None:
        self.access = NotificationService.access

    async def _context(
        self, session: AsyncSession, notification: Notification
    ) -> ResourceContext | None:
        if notification.project_id is None:
            return None
        if notification.related_entity_type == "APPROVAL_ROUTE":
            route = await session.scalar(
                select(ApprovalRoute).where(ApprovalRoute.id == notification.related_entity_id)
            )
            if route is not None:
                correction = (
                    await session.scalar(
                        select(Correction).where(Correction.id == route.correction_id)
                    )
                    if route.correction_id
                    else None
                )
                report_id = route.work_report_id or (
                    correction.work_report_id if correction else None
                )
                report = await session.scalar(select(WorkReport).where(WorkReport.id == report_id))
                if report is not None:
                    allocation = await session.scalar(
                        select(WorkItemAllocation).where(
                            WorkItemAllocation.id == report.allocation_id
                        )
                    )
                    if allocation is not None:
                        item = await session.scalar(
                            select(WorkItem).where(WorkItem.id == allocation.work_item_id)
                        )
                        if item is not None:
                            return NotificationService._context(item, report)
        return ResourceContext(project_id=notification.project_id)

    async def _authorized(
        self,
        session: AsyncSession,
        principal: Principal,
        notification: Notification,
        permission: PermissionCode,
    ) -> bool:
        context = await self._context(session, notification)
        return context is not None and self.access.allows(principal, permission, context)

    @staticmethod
    def _payload(notification: Notification) -> dict[str, object]:
        return {
            "id": str(notification.id),
            "event_type": notification.event_type,
            "category": notification.category,
            "channel": notification.channel,
            "status": notification.status,
            "recipient_user_id": str(notification.recipient_user_id),
            "project_id": str(notification.project_id) if notification.project_id else None,
            "related_entity_type": notification.related_entity_type,
            "related_entity_id": (
                str(notification.related_entity_id) if notification.related_entity_id else None
            ),
            "title": notification.title,
            "body": notification.body,
            "created_at": notification.created_at.isoformat(),
            "attempts": notification.attempts,
            "scheduled_at": notification.scheduled_at.isoformat()
            if notification.scheduled_at
            else None,
            "next_attempt_at": notification.next_attempt_at.isoformat()
            if notification.next_attempt_at
            else None,
            "sent_at": notification.sent_at.isoformat() if notification.sent_at else None,
            "failed_at": notification.failed_at.isoformat() if notification.failed_at else None,
            "failure_category": notification.failure_category,
            "failure_message": notification.failure_message,
        }

    async def list_history(
        self,
        session: AsyncSession,
        principal: Principal,
        *,
        limit: int = 100,
        offset: int = 0,
        project_id: UUID | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        if (
            not principal.is_system_admin
            and PermissionCode.NOTIFICATION_VIEW not in principal.permission_codes
        ):
            raise AccessDeniedError("Access denied")
        predicates = []
        if principal.is_system_admin or project_id is not None:
            if project_id is not None:
                predicates.append(Notification.project_id == project_id)
        else:
            predicates.append(Notification.recipient_user_id == principal.user_id)
        if status is not None:
            predicates.append(Notification.status == status)
        cursor: tuple[datetime, UUID] | None = None
        visible_skipped = 0
        page: list[Notification] = []
        has_more = False
        batch_size = 100
        while len(page) < limit:
            query = select(Notification).where(*predicates)
            if cursor is not None:
                cursor_time, cursor_id = cursor
                query = query.where(
                    or_(
                        Notification.created_at < cursor_time,
                        and_(
                            Notification.created_at == cursor_time,
                            Notification.id < cursor_id,
                        ),
                    )
                )
            rows = list(
                (
                    await session.scalars(
                        query.order_by(
                            Notification.created_at.desc(), Notification.id.desc()
                        ).limit(batch_size)
                    )
                ).all()
            )
            if not rows:
                break
            for row in rows:
                cursor = (row.created_at, row.id)
                if not await self._authorized(
                    session, principal, row, PermissionCode.NOTIFICATION_VIEW
                ):
                    continue
                if visible_skipped < offset:
                    visible_skipped += 1
                    continue
                page.append(row)
                if len(page) == limit:
                    break
            if len(rows) < batch_size:
                has_more = False
                break
            if len(page) == limit:
                has_more = True
        return {
            "items": [self._payload(row) for row in page],
            "total": None,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
        }

    async def retry(
        self,
        session: AsyncSession,
        principal: Principal,
        notification_id: UUID,
    ) -> dict[str, object]:
        notification = await session.scalar(
            select(Notification).where(Notification.id == notification_id).with_for_update()
        )
        if notification is None:
            raise NotificationAdminError("Notification not found")
        if not await self._authorized(
            session, principal, notification, PermissionCode.NOTIFICATION_RETRY
        ):
            raise AccessDeniedError("Access denied")
        if notification.status != "FAILED_TERMINAL":
            raise NotificationAdminError("Only terminal failures can be retried")
        from telegram_work_bot.materials.telegram_notices import NOTICES
        from telegram_work_bot.notifications.worker import MAX_ATTEMPTS

        if notification.event_type in NOTICES and notification.attempts >= MAX_ATTEMPTS:
            raise NotificationAdminError("Materials delivery attempt limit exhausted")
        previous = notification.status
        if not await NotificationService.delivery_allowed(session, notification):
            notification.status = "OBSOLETE"
            notification.failed_at = datetime.now(UTC)
            AuditService.record(
                session,
                action="NOTIFICATION_RETRY_OBSOLETE",
                entity_type="NOTIFICATION",
                entity_id=notification.id,
                actor_user_id=principal.user_id,
                project_id=notification.project_id,
                details={"previous_status": previous},
            )
            return self._payload(notification)
        notification.status = "PENDING"
        notification.next_attempt_at = datetime.now(UTC)
        notification.claimed_by = None
        notification.lease_until = None
        AuditService.record(
            session,
            action="NOTIFICATION_MANUAL_RETRY",
            entity_type="NOTIFICATION",
            entity_id=notification.id,
            actor_user_id=principal.user_id,
            project_id=notification.project_id,
            details={"previous_status": previous, "attempts": notification.attempts},
        )
        return self._payload(notification)

    async def get_preference(
        self, session: AsyncSession, principal: Principal, project_id: UUID, event_type: str
    ) -> dict[str, object]:
        self._validate_event(event_type)
        self._require_project_view(principal, project_id)
        row = await session.scalar(
            select(NotificationSetting).where(
                NotificationSetting.user_id == principal.user_id,
                NotificationSetting.project_id == project_id,
                NotificationSetting.category == "MANAGEMENT",
                NotificationSetting.event_type == event_type,
                NotificationSetting.channel == "TELEGRAM",
            )
        )
        return {
            "project_id": str(project_id),
            "event_type": event_type,
            "enabled": row.enabled if row is not None else True,
            "lock_version": row.lock_version if row is not None else 1,
        }

    async def set_preference(
        self,
        session: AsyncSession,
        principal: Principal,
        project_id: UUID,
        event_type: str,
        enabled: bool,
        lock_version: int = 1,
    ) -> dict[str, object]:
        self._validate_event(event_type)
        self._require_project_view(principal, project_id)
        row = await session.scalar(
            select(NotificationSetting)
            .where(
                NotificationSetting.user_id == principal.user_id,
                NotificationSetting.project_id == project_id,
                NotificationSetting.category == "MANAGEMENT",
                NotificationSetting.event_type == event_type,
                NotificationSetting.channel == "TELEGRAM",
            )
            .with_for_update()
        )
        if row is None:
            row = NotificationSetting(
                user_id=principal.user_id,
                project_id=project_id,
                category="MANAGEMENT",
                event_type=event_type,
                channel="TELEGRAM",
                enabled=enabled,
                digest_mode="DAILY" if event_type == "DAILY_DIGEST" else "WEEKLY",
                timezone="Europe/Moscow",
            )
            session.add(row)
        else:
            if row.lock_version != lock_version:
                raise NotificationAdminError("Preference changed")
            row.enabled = enabled
            row.lock_version += 1
        await session.flush()
        return await self.get_preference(session, principal, project_id, event_type)

    @staticmethod
    def _validate_event(event_type: str) -> None:
        if event_type not in {"DAILY_DIGEST", "WEEKLY_DIGEST"}:
            raise ValueError("Only optional digest preferences can be changed")

    def _require_project_view(self, principal: Principal, project_id: UUID) -> None:
        if not self.access.allows(
            principal, PermissionCode.REPORT_VIEW, ResourceContext(project_id=project_id)
        ):
            raise AccessDeniedError("Access denied")

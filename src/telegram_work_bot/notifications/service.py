"""Transactional notification intent creation and delivery revalidation."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.db.models import (
    AccessRequest,
    ApprovalRoute,
    ApprovalStep,
    Correction,
    Notification,
    NotificationSetting,
    User,
    UserRole,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
)
from telegram_work_bot.security.access import AccessService, Principal, ResourceContext
from telegram_work_bot.security.constants import PermissionCode

APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
OVERPLAN_REVIEW_REQUIRED = "OVERPLAN_REVIEW_REQUIRED"
CORRECTION_SUBMITTED = "CORRECTION_SUBMITTED"
APPROVAL_REASSIGNED = "APPROVAL_REASSIGNED"
REVISION_REQUIRED = "REVISION_REQUIRED"
REJECTION_AWARENESS = "REJECTION_AWARENESS"
APPROVAL_REMINDER_YELLOW = "APPROVAL_REMINDER_YELLOW"
APPROVAL_REMINDER_RED = "APPROVAL_REMINDER_RED"
APPROVAL_ESCALATION = "APPROVAL_ESCALATION"
DAILY_DIGEST = "DAILY_DIGEST"
WEEKLY_DIGEST = "WEEKLY_DIGEST"


class NotificationService:
    """Create durable intents in the caller's transaction and revalidate delivery."""

    access = AccessService()

    @staticmethod
    async def enqueue(
        session: AsyncSession,
        *,
        recipient_user_id: UUID,
        project_id: UUID,
        event_type: str,
        source_event_key: UUID,
        related_entity_type: str,
        related_entity_id: UUID,
        payload: dict[str, object],
        title: str,
        body: str,
    ) -> None:
        now = datetime.now(UTC)
        dedupe_key = f"{event_type}:{source_event_key}:{recipient_user_id}"
        values = {
            "recipient_user_id": recipient_user_id,
            "project_id": project_id,
            "category": (
                "OPERATIONAL"
                if event_type in {APPROVAL_REQUIRED, CORRECTION_SUBMITTED}
                else "MANAGEMENT"
                if event_type in {DAILY_DIGEST, WEEKLY_DIGEST}
                else "CONTROL"
            ),
            "event_type": event_type,
            "channel": "TELEGRAM",
            "status": "PENDING",
            "title": title[:500],
            "body": body[:4000],
            "payload": payload,
            "related_entity_type": related_entity_type,
            "related_entity_id": related_entity_id,
            "dedupe_key": dedupe_key,
            "source_event_key": source_event_key,
            "scheduled_at": now,
            "next_attempt_at": now,
        }
        statement = (
            insert(Notification)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["source_event_key", "recipient_user_id"],
                index_where=text("source_event_key IS NOT NULL"),
            )
        )
        await session.execute(statement)

    @classmethod
    async def enqueue_route_current_step(
        cls,
        session: AsyncSession,
        *,
        route: ApprovalRoute,
        report: WorkReport,
        item: WorkItem,
        source_event_key: UUID,
        event_type: str | None = None,
    ) -> None:
        step = await session.scalar(
            select(ApprovalStep).where(
                ApprovalStep.route_id == route.id,
                ApprovalStep.step_order == route.current_step,
            )
        )
        if step is None or step.required_role_id is None:
            return
        event = event_type or (
            OVERPLAN_REVIEW_REQUIRED if step.step_kind == "OVERPLAN" else APPROVAL_REQUIRED
        )
        for user_id in await cls.route_step_recipients(session, route, report, item, step):
            await cls.enqueue(
                session,
                recipient_user_id=user_id,
                project_id=item.project_id,
                event_type=event,
                source_event_key=source_event_key,
                related_entity_type="APPROVAL_ROUTE",
                related_entity_id=route.id,
                payload={
                    "route_id": str(route.id),
                    "step_id": str(step.id),
                    "report_id": str(report.id),
                    "object_id": str(item.object_id),
                },
                title="Требуется действие по согласованию",
                body=(
                    "Требуется проверка производственного факта. "
                    f"Идентификатор отчета: {report.id}."
                ),
            )

    @classmethod
    async def route_step_recipients(
        cls,
        session: AsyncSession,
        route: ApprovalRoute,
        report: WorkReport,
        item: WorkItem,
        step: ApprovalStep | None = None,
    ) -> list[UUID]:
        current_step = step or await session.scalar(
            select(ApprovalStep).where(
                ApprovalStep.route_id == route.id,
                ApprovalStep.step_order == route.current_step,
            )
        )
        if current_step is None or current_step.required_role_id is None:
            return []
        now = datetime.now(UTC)
        candidates = (
            await session.scalars(
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .where(
                    UserRole.role_id == current_step.required_role_id,
                    User.status == "ACTIVE",
                    User.archived_at.is_(None),
                    UserRole.revoked_at.is_(None),
                    UserRole.valid_from <= now,
                    or_(UserRole.valid_until.is_(None), UserRole.valid_until > now),
                )
            )
        ).all()
        context = cls._context(item, report)
        recipients: list[UUID] = []
        for user_id in candidates:
            principal = await cls.access.load_principal(session, user_id)
            if principal is not None and cls._step_authorized(principal, current_step, context):
                recipients.append(user_id)
        return recipients

    @classmethod
    async def enqueue_author_outcome(
        cls,
        session: AsyncSession,
        *,
        report: WorkReport,
        item: WorkItem,
        route: ApprovalRoute,
        source_event_key: UUID,
        event_type: str,
        recipient_user_id: UUID | None = None,
        correction: Correction | None = None,
    ) -> None:
        recipient = recipient_user_id or report.author_id
        await cls.enqueue(
            session,
            recipient_user_id=recipient,
            project_id=item.project_id,
            event_type=event_type,
            source_event_key=source_event_key,
            related_entity_type="WORK_REPORT",
            related_entity_id=report.id,
            payload={
                "route_id": str(route.id),
                "report_id": str(report.id),
                "status": report.status,
                "correction_id": str(correction.id) if correction else None,
                "correction_status": correction.status if correction else None,
            },
            title="Изменился статус производственного факта",
            body=f"Статус отчета {report.id}: {report.status}.",
        )

    @staticmethod
    def _context(item: WorkItem, report: WorkReport) -> ResourceContext:
        return ResourceContext(
            project_id=item.project_id,
            object_id=item.object_id,
            location_id=item.location_id,
            section_id=item.section_id,
            system_id=item.system_id,
            contractor_organization_id=report.contractor_organization_id,
        )

    @classmethod
    def _step_authorized(
        cls, principal: Principal, step: ApprovalStep, context: ResourceContext
    ) -> bool:
        if step.required_role_id is None or not any(
            grant.role_id == step.required_role_id for grant in principal.grants
        ):
            return False
        if not (
            cls.access.allows(principal, PermissionCode.APPROVAL_APPROVE, context)
            or cls.access.allows(principal, PermissionCode.APPROVAL_REJECT, context)
        ):
            return False
        return step.step_kind != "OVERPLAN" or cls.access.allows(
            principal, PermissionCode.OVERPLAN_APPROVE, context
        )

    @classmethod
    async def delivery_allowed(cls, session: AsyncSession, notification: Notification) -> bool:
        from telegram_work_bot.materials.telegram_notices import NOTICES, destination

        if notification.event_type in NOTICES:
            return await destination(session, notification) is not None
        user = await session.scalar(
            select(User).where(
                User.id == notification.recipient_user_id,
                User.status == "ACTIVE",
                User.archived_at.is_(None),
            )
        )
        if user is None or user.telegram_id is None:
            return False
        payload = notification.payload
        principal = await cls.access.load_principal(session, user.id)
        if principal is None:
            return False
        if notification.event_type == "ACCESS_REQUEST_APPROVED":
            if not get_settings().access_requests_enabled or notification.related_entity_id is None:
                return False
            row = await session.get(AccessRequest, notification.related_entity_id)
            return bool(
                row and row.status == "APPROVED" and row.approved_user_id == user.id
                and row.telegram_id == user.telegram_id and row.activated_at is None
                and notification.project_id is not None
                and cls.access.allows(principal, PermissionCode.DATA_VIEW,
                                      ResourceContext(project_id=notification.project_id))
            )
        if notification.event_type in {DAILY_DIGEST, WEEKLY_DIGEST}:
            if notification.project_id is None:
                return False
            if payload.get("project_id") != str(notification.project_id):
                return False
            setting = await session.scalar(
                select(NotificationSetting).where(
                    NotificationSetting.user_id == user.id,
                    NotificationSetting.project_id == notification.project_id,
                    NotificationSetting.category == "MANAGEMENT",
                    NotificationSetting.event_type == notification.event_type,
                    NotificationSetting.channel == "TELEGRAM",
                )
            )
            if setting is not None and not setting.enabled:
                return False
            if not cls.access.allows(
                principal,
                PermissionCode.REPORT_VIEW,
                ResourceContext(project_id=notification.project_id),
            ):
                return False
            return bool(principal.role_codes & {"PROJECT_ADMIN", "PROJECT_MANAGER", "MANAGEMENT"})
        route_id = payload.get("route_id")
        if not isinstance(route_id, str):
            return False
        try:
            route_uuid = UUID(route_id)
        except ValueError:
            return False
        route = await session.scalar(select(ApprovalRoute).where(ApprovalRoute.id == route_uuid))
        if route is None:
            return False
        report_id = route.work_report_id
        if report_id is None and route.correction_id is not None:
            correction = await session.scalar(
                select(Correction).where(Correction.id == route.correction_id)
            )
            report_id = correction.work_report_id if correction is not None else None
        report = (
            await session.scalar(select(WorkReport).where(WorkReport.id == report_id))
            if report_id is not None
            else None
        )
        if report is None:
            return False
        item = await session.scalar(
            select(WorkItem)
            .join(WorkItemAllocation, WorkItemAllocation.work_item_id == WorkItem.id)
            .where(WorkItemAllocation.id == report.allocation_id)
        )
        if item is None:
            return False
        if notification.project_id != item.project_id:
            return False
        if notification.event_type in {
            APPROVAL_REQUIRED,
            OVERPLAN_REVIEW_REQUIRED,
            CORRECTION_SUBMITTED,
            APPROVAL_REASSIGNED,
            APPROVAL_REMINDER_YELLOW,
            APPROVAL_REMINDER_RED,
        }:
            step_id = payload.get("step_id")
            if not isinstance(step_id, str):
                return False
            try:
                step_uuid = UUID(step_id)
            except ValueError:
                return False
            step = await session.scalar(select(ApprovalStep).where(ApprovalStep.id == step_uuid))
            if step is None or route.status != "ACTIVE":
                return False
            if notification.event_type == APPROVAL_REASSIGNED:
                if step.status != "ACTIVE" or step.claimed_by_id != user.id:
                    return False
            elif step.status != "PENDING" or step.step_order != route.current_step:
                return False
            return cls._step_authorized(principal, step, cls._context(item, report))
        if notification.event_type == APPROVAL_ESCALATION:
            step_id = payload.get("step_id")
            if not isinstance(step_id, str):
                return False
            try:
                step_uuid = UUID(step_id)
            except ValueError:
                return False
            step = await session.scalar(select(ApprovalStep).where(ApprovalStep.id == step_uuid))
            if step is None or step.status != "PENDING" or route.status != "ACTIVE":
                return False
            return "PROJECT_MANAGER" in principal.role_codes and cls.access.allows(
                principal, PermissionCode.REPORT_VIEW, cls._context(item, report)
            )
        if notification.event_type in {REVISION_REQUIRED, REJECTION_AWARENESS}:
            correction_id = payload.get("correction_id")
            if isinstance(correction_id, str):
                try:
                    correction_uuid = UUID(correction_id)
                except ValueError:
                    return False
                correction = await session.scalar(
                    select(Correction).where(Correction.id == correction_uuid)
                )
                if correction is None or correction.requested_by_id != user.id:
                    return False
                expected = (
                    {"REVISION_REQUIRED"}
                    if notification.event_type == REVISION_REQUIRED
                    else {"CORRECTION_REJECTED"}
                )
                if correction.status not in expected:
                    return False
                correction_context = ResourceContext(
                    project_id=item.project_id,
                    object_id=item.object_id,
                    location_id=item.location_id,
                    section_id=item.section_id,
                    system_id=item.system_id,
                    contractor_organization_id=(
                        correction.effective_contractor_organization_id
                        or report.contractor_organization_id
                    ),
                )
                permission = (
                    PermissionCode.WORK_REPORT_SUBMIT
                    if correction.kind == "REVISION"
                    else PermissionCode.CORRECTION_MANAGE
                )
                return cls.access.allows(principal, permission, correction_context)
            if not cls.access.allows(
                principal,
                PermissionCode.WORK_REPORT_SUBMIT,
                cls._context(item, report),
            ):
                return False
            return report.author_id == user.id and report.status in {
                "REVISION_REQUIRED",
                "REJECTED",
            }
        return False

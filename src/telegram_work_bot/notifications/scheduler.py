"""CP3 fixed-time scheduler for reminders, escalation and management digests."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ApprovalRoute,
    ApprovalStep,
    Correction,
    NotificationSetting,
    Project,
    Role,
    User,
    UserAccessScope,
    UserRole,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
)
from telegram_work_bot.notifications.service import (
    APPROVAL_ESCALATION,
    APPROVAL_REMINDER_RED,
    APPROVAL_REMINDER_YELLOW,
    DAILY_DIGEST,
    WEEKLY_DIGEST,
    NotificationService,
)
from telegram_work_bot.reporting.reports import (
    ReportFilters,
    ReportingService,
    business_days_elapsed,
)
from telegram_work_bot.security.access import ResourceContext
from telegram_work_bot.security.constants import PermissionCode

MOSCOW = ZoneInfo("Europe/Moscow")
DAILY_TIME = time(9, 0)
WEEKLY_TIME = time(9, 0)
QUIET_START = time(22, 0)
QUIET_END = time(8, 0)
BATCH_SIZE = 100


def local_now(value: datetime) -> datetime:
    return value.astimezone(MOSCOW)


def in_quiet_hours(value: datetime) -> bool:
    current = local_now(value).time()
    return current >= QUIET_START or current < QUIET_END


def _window_key(event_type: str, value: datetime, scope: UUID) -> UUID:
    local = local_now(value)
    period = (
        local.date() - timedelta(days=local.weekday())
        if event_type == WEEKLY_DIGEST
        else local.date()
    )
    return uuid5(NAMESPACE_URL, f"m10:{event_type}:{scope}:{period.isoformat()}")


class NotificationScheduler:
    """Generate fixed CP3 windows; PostgreSQL uniqueness makes reruns idempotent."""

    def __init__(self) -> None:
        self.reporting = ReportingService()

    async def run_once(self, session: AsyncSession, now: datetime | None = None) -> int:
        current = (now or datetime.now(UTC)).astimezone(UTC)
        local = local_now(current)
        if in_quiet_hours(current):
            return 0
        from telegram_work_bot.materials.telegram_notices import enqueue_ocr

        created = await self._approval_jobs(session, current)
        created += await enqueue_ocr(session)
        if time(9, 0) <= local.time() < time(10, 0):
            created += await self._digest_jobs(session, current, weekly=False)
            if local.weekday() == 0:
                created += await self._digest_jobs(session, current, weekly=True)
        return created

    async def _approval_jobs(self, session: AsyncSession, now: datetime) -> int:
        created = 0
        last_route_id: UUID | None = None
        while True:
            query = (
                select(ApprovalRoute)
                .where(ApprovalRoute.status == "ACTIVE")
                .order_by(ApprovalRoute.id)
                .limit(BATCH_SIZE)
            )
            if last_route_id is not None:
                query = query.where(ApprovalRoute.id > last_route_id)
            routes = list((await session.scalars(query)).all())
            if not routes:
                break
            last_route_id = routes[-1].id
            for route in routes:
                step = await session.scalar(
                    select(ApprovalStep).where(
                        ApprovalStep.route_id == route.id,
                        ApprovalStep.step_order == route.current_step,
                    )
                )
                if step is None or step.status != "PENDING":
                    continue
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
                if report is None:
                    continue
                allocation = await session.scalar(
                    select(WorkItemAllocation).where(WorkItemAllocation.id == report.allocation_id)
                )
                item = (
                    await session.scalar(
                        select(WorkItem).where(WorkItem.id == allocation.work_item_id)
                    )
                    if allocation
                    else None
                )
                submitted = correction.submitted_at if correction else report.submitted_at
                if item is None or submitted is None:
                    continue
                thresholds = await self.reporting.resolve_thresholds(session, item.project_id)
                age = business_days_elapsed(
                    submitted.astimezone(MOSCOW).date(), local_now(now).date()
                )
                if age <= thresholds.approval_sla_yellow_business_days:
                    continue
                red = age > thresholds.approval_sla_red_business_days
                event_type = APPROVAL_REMINDER_RED if red else APPROVAL_REMINDER_YELLOW
                source = uuid5(
                    NAMESPACE_URL,
                    f"m10:{event_type}:{route.id}:{'RED' if red else 'YELLOW'}",
                )
                recipients = await NotificationService.route_step_recipients(
                    session, route, report, item, step
                )
                for recipient in recipients:
                    await NotificationService.enqueue(
                        session,
                        recipient_user_id=recipient,
                        project_id=item.project_id,
                        event_type=event_type,
                        source_event_key=source,
                        related_entity_type="APPROVAL_ROUTE",
                        related_entity_id=route.id,
                        payload={
                            "route_id": str(route.id),
                            "step_id": str(step.id),
                            "report_id": str(report.id),
                            "threshold": "RED" if red else "YELLOW",
                        },
                        title="Просрочено согласование",
                        body=f"Согласование отчета {report.id} требует внимания.",
                    )
                    created += 1
                if red:
                    created += await self._escalate(session, now, route, step, report, item)
            if len(routes) < BATCH_SIZE:
                break
        return created

    async def _escalate(
        self,
        session: AsyncSession,
        now: datetime,
        route: ApprovalRoute,
        step: ApprovalStep,
        report: WorkReport,
        item: WorkItem,
    ) -> int:
        managers = (
            await session.scalars(
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(UserAccessScope, UserAccessScope.user_role_id == UserRole.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    Role.code == "PROJECT_MANAGER",
                    User.status == "ACTIVE",
                    User.archived_at.is_(None),
                    UserRole.revoked_at.is_(None),
                    UserAccessScope.scope_type == "PROJECT",
                    UserAccessScope.project_id == item.project_id,
                    UserAccessScope.revoked_at.is_(None),
                )
                .distinct()
            )
        ).all()
        source = uuid5(NAMESPACE_URL, f"m10:{APPROVAL_ESCALATION}:{route.id}:RED")
        context = NotificationService._context(item, report)
        created = 0
        for manager_id in managers:
            principal = await NotificationService.access.load_principal(session, manager_id)
            if principal is None or not NotificationService.access.allows(
                principal, PermissionCode.REPORT_VIEW, context
            ):
                continue
            await NotificationService.enqueue(
                session,
                recipient_user_id=manager_id,
                project_id=item.project_id,
                event_type=APPROVAL_ESCALATION,
                source_event_key=source,
                related_entity_type="APPROVAL_ROUTE",
                related_entity_id=route.id,
                payload={
                    "route_id": str(route.id),
                    "step_id": str(step.id),
                    "report_id": str(report.id),
                },
                title="Просрочено согласование проекта",
                body=f"Согласование отчета {report.id} просрочено.",
            )
            created += 1
        return created

    async def _digest_jobs(self, session: AsyncSession, now: datetime, *, weekly: bool) -> int:
        event_type = WEEKLY_DIGEST if weekly else DAILY_DIGEST
        local = local_now(now)
        start = local.date() - timedelta(days=local.weekday()) if weekly else local.date()
        end = start + timedelta(days=6) if weekly else start
        created = 0
        last_project_id: UUID | None = None
        while True:
            project_query = (
                select(Project)
                .where(Project.status == "ACTIVE", Project.archived_at.is_(None))
                .order_by(Project.id)
                .limit(BATCH_SIZE)
            )
            if last_project_id is not None:
                project_query = project_query.where(Project.id > last_project_id)
            projects = list((await session.scalars(project_query)).all())
            if not projects:
                break
            last_project_id = projects[-1].id
            for project in projects:
                users = list(
                    (
                        await session.scalars(
                            select(User)
                            .join(UserRole, UserRole.user_id == User.id)
                            .join(UserAccessScope, UserAccessScope.user_role_id == UserRole.id)
                            .where(
                                User.status == "ACTIVE",
                                User.archived_at.is_(None),
                                UserAccessScope.scope_type == "PROJECT",
                                UserAccessScope.project_id == project.id,
                                UserAccessScope.revoked_at.is_(None),
                            )
                            .distinct()
                        )
                    ).all()
                )
                source = _window_key(event_type, now, project.id)
                for user in users:
                    principal = await NotificationService.access.load_principal(session, user.id)
                    if principal is None or not (
                        principal.role_codes & {"PROJECT_ADMIN", "PROJECT_MANAGER", "MANAGEMENT"}
                    ):
                        continue
                    if not NotificationService.access.allows(
                        principal,
                        PermissionCode.REPORT_VIEW,
                        ResourceContext(project_id=project.id),
                    ):
                        continue
                    setting = await session.scalar(
                        select(NotificationSetting).where(
                            NotificationSetting.user_id == user.id,
                            NotificationSetting.project_id == project.id,
                            NotificationSetting.category == "MANAGEMENT",
                            NotificationSetting.event_type == event_type,
                            NotificationSetting.channel == "TELEGRAM",
                        )
                    )
                    if setting is not None and not setting.enabled:
                        continue
                    summary = await self.reporting.dashboard_summary(
                        session,
                        principal,
                        ReportFilters(project_id=project.id, period_start=start, period_end=end),
                        report_as_of=now,
                    )
                    label = "недельная" if weekly else "дневная"
                    body = (
                        f"{label.capitalize()} сводка проекта {project.name}: "
                        f"план {summary.plan}, факт {summary.confirmed_fact}, "
                        f"выполнение {summary.completion_pct}%, "
                        f"на согласовании {summary.pending_approvals}, "
                        f"просрочено {summary.overdue_approvals}."
                    )
                    await NotificationService.enqueue(
                        session,
                        recipient_user_id=user.id,
                        project_id=project.id,
                        event_type=event_type,
                        source_event_key=source,
                        related_entity_type="PROJECT",
                        related_entity_id=project.id,
                        payload={
                            "project_id": str(project.id),
                            "period_start": start.isoformat(),
                            "period_end": end.isoformat(),
                        },
                        title=f"{label.capitalize()} сводка проекта",
                        body=body,
                    )
                    created += 1
            if len(projects) < BATCH_SIZE:
                break
        return created

"""Canonical, scope-safe M09 reporting projection."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.approvals.effective import approved_quantity
from telegram_work_bot.db.models import Correction, WorkItem, WorkItemAllocation, WorkReport
from telegram_work_bot.reporting.calendar import reporting_instant, work_item_calendar_date
from telegram_work_bot.reporting.pending import build_pending_targets
from telegram_work_bot.security.access import AccessDeniedError, AccessService, Principal
from telegram_work_bot.security.constants import PermissionCode

DEFAULT_TIMEZONE = "Europe/Moscow"


class PaceState(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class ReportingRow:
    work_item_id: UUID
    project_id: UUID
    object_id: UUID
    location_id: UUID
    section_id: UUID
    system_id: UUID
    status: str
    planned_quantity: Decimal | None
    current_allocated_quantity: Decimal
    confirmed_quantity: Decimal
    remaining_quantity: Decimal | None
    completion_pct: Decimal | None
    submitted_pending_quantity: Decimal
    plan_resolution_status: str
    planned_start_date: date | None
    planned_end_date: date | None
    responsible_user_id: UUID | None
    expected_progress_pct: Decimal | None
    pace_gap_pp: Decimal | None
    pace_state: PaceState
    overplan: bool
    has_activity: bool
    activity_anchor: date | None
    contractor_organization_id: UUID | None = None


def local_report_date(as_of: datetime | None = None, timezone: str = DEFAULT_TIMEZONE) -> date:
    """Return the local calendar date used by reporting boundaries."""

    value = as_of or datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(ZoneInfo(timezone)).date()


def expected_progress(
    planned_start: date | None, planned_end: date | None, report_date: date
) -> Decimal | None:
    """Compute inclusive linear calendar progress, without using activity."""

    if planned_start is None or planned_end is None or planned_end < planned_start:
        return None
    if report_date < planned_start:
        return Decimal("0")
    duration = Decimal((planned_end - planned_start).days + 1)
    elapsed = Decimal(min((report_date - planned_start).days + 1, int(duration)))
    return (Decimal("100") * elapsed / duration).quantize(Decimal("0.01"))


def pace_state(gap_pp: Decimal | None) -> PaceState:
    if gap_pp is None:
        return PaceState.UNAVAILABLE
    if gap_pp >= Decimal("25"):
        return PaceState.RED
    if gap_pp >= Decimal("10"):
        return PaceState.YELLOW
    return PaceState.GREEN


@asynccontextmanager
async def reporting_snapshot(
    session: AsyncSession, *, report_as_of: datetime | None = None
) -> AsyncIterator[None]:
    """Run a later multi-read report request in one read-only repeatable snapshot."""

    async with session.begin():
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        await session.execute(text("SET TRANSACTION READ ONLY"))
        session.info["reporting_generated_at"] = reporting_instant(session, report_as_of)
        try:
            yield
        finally:
            session.info.pop("reporting_generated_at", None)


class ReportingProjectionService:
    """Read the canonical plan/fact projection with SQL-side scope filtering."""

    def __init__(self, access: AccessService | None = None) -> None:
        self.access = access or AccessService()

    async def list_visible(
        self,
        session: AsyncSession,
        principal: Principal,
        *,
        limit: int = 200,
        offset: int = 0,
        report_as_of: datetime | None = None,
        additional_filter: ColumnElement[bool] | None = None,
    ) -> list[ReportingRow]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        if not self.access.has_permission(principal, PermissionCode.REPORT_VIEW):
            raise AccessDeniedError("Access denied")
        as_of = reporting_instant(session, report_as_of)

        current_allocated = (
            select(
                WorkItemAllocation.work_item_id.label("work_item_id"),
                func.sum(WorkItemAllocation.allocated_quantity).label("allocated_quantity"),
            )
            .where(
                WorkItemAllocation.superseded_at.is_(None),
                WorkItemAllocation.valid_from <= as_of,
            )
            .group_by(WorkItemAllocation.work_item_id)
            .subquery()
        )
        report_fact = func.sum(approved_quantity())
        pending_targets = build_pending_targets()
        pending_quantity = func.coalesce(
            select(func.sum(pending_targets.c.quantity))
            .where(pending_targets.c.work_item_id == WorkItem.id)
            .correlate(WorkItem)
            .scalar_subquery(),
            0,
        )
        predicates = [
            WorkItem.archived_at.is_(None),
            self.access.work_item_filter(principal, PermissionCode.REPORT_VIEW),
        ]
        if additional_filter is not None:
            predicates.append(additional_filter)
        activity_exists = (
            select(WorkReport.id)
            .where(
                WorkReport.allocation_id == WorkItemAllocation.id,
                WorkItemAllocation.work_item_id == WorkItem.id,
                WorkReport.status.not_in(["DRAFT", "CANCELLED"]),
            )
            .correlate(WorkItem)
        )
        correction_exists = (
            select(Correction.id)
            .where(
                Correction.work_report_id == WorkReport.id,
                WorkReport.allocation_id == WorkItemAllocation.id,
                WorkItemAllocation.work_item_id == WorkItem.id,
                Correction.status.not_in(["CANCELLED"]),
            )
            .correlate(WorkItem)
        )
        activity_anchor = func.coalesce(
            WorkItem.planned_start_date,
            select(func.min(WorkReport.performed_on))
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .where(
                WorkItemAllocation.work_item_id == WorkItem.id,
                WorkReport.status.not_in(["DRAFT", "CANCELLED"]),
            )
            .correlate(WorkItem)
            .scalar_subquery(),
            work_item_calendar_date(WorkItem.created_at),
        )
        statement = (
            select(
                WorkItem,
                func.coalesce(current_allocated.c.allocated_quantity, 0).label(
                    "current_allocated_quantity"
                ),
                func.coalesce(report_fact, 0).label("confirmed_quantity"),
                pending_quantity.label("pending_quantity"),
                (activity_exists.exists() | correction_exists.exists()).label("has_activity"),
                activity_anchor.label("activity_anchor"),
                work_item_calendar_date(as_of).label("report_date"),
            )
            .outerjoin(current_allocated, current_allocated.c.work_item_id == WorkItem.id)
            .outerjoin(WorkItemAllocation, WorkItemAllocation.work_item_id == WorkItem.id)
            .outerjoin(WorkReport, WorkReport.allocation_id == WorkItemAllocation.id)
            .where(*predicates)
            .group_by(WorkItem.id, current_allocated.c.allocated_quantity)
            .order_by(WorkItem.id)
            .limit(limit)
            .offset(offset)
        )
        rows = (await session.execute(statement)).all()
        result: list[ReportingRow] = []
        for (
            item,
            allocated,
            confirmed,
            pending_quantity_value,
            has_activity,
            activity_anchor_value,
            as_of_date,
        ) in rows:
            plan = item.planned_quantity
            confirmed = confirmed or Decimal("0")
            pending = pending_quantity_value or Decimal("0")
            completion = (
                (Decimal("100") * confirmed / plan).quantize(Decimal("0.01"))
                if plan and plan > 0
                else (Decimal("0") if plan == 0 and confirmed == 0 else None)
            )
            expected = expected_progress(item.planned_start_date, item.planned_end_date, as_of_date)
            gap = expected - completion if expected is not None and completion is not None else None
            result.append(
                ReportingRow(
                    work_item_id=item.id,
                    project_id=item.project_id,
                    object_id=item.object_id,
                    location_id=item.location_id,
                    section_id=item.section_id,
                    system_id=item.system_id,
                    status=item.status,
                    planned_quantity=plan,
                    current_allocated_quantity=allocated or Decimal("0"),
                    confirmed_quantity=confirmed,
                    remaining_quantity=(
                        max(plan - confirmed, Decimal("0")) if plan is not None else None
                    ),
                    completion_pct=completion,
                    submitted_pending_quantity=pending,
                    plan_resolution_status=item.plan_resolution_status,
                    planned_start_date=item.planned_start_date,
                    planned_end_date=item.planned_end_date,
                    responsible_user_id=item.responsible_user_id,
                    expected_progress_pct=expected,
                    pace_gap_pp=gap,
                    pace_state=pace_state(gap),
                    overplan=(plan == 0 and confirmed > 0)
                    or (plan is not None and plan > 0 and confirmed > plan),
                    has_activity=bool(has_activity) or confirmed > 0,
                    activity_anchor=activity_anchor_value,
                    contractor_organization_id=(
                        item.contractor_organization_id
                        if self.access.allows(
                            principal,
                            PermissionCode.CONTRACTOR_DATA_VIEW,
                            self.access.context_for_work_item(item),
                        )
                        else None
                    ),
                )
            )
        return result

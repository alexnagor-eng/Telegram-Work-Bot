"""Bounded dashboard and analytical reports built on the CP3 projection."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, case, extract, func, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.approvals.effective import (
    approved_quantity,
    effective_production_field,
)
from telegram_work_bot.db.models import (
    Correction,
    Location,
    Project,
    ReportingThreshold,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
)
from telegram_work_bot.reporting.calendar import (
    project_calendar_date,
    reporting_instant,
    work_item_calendar_date,
)
from telegram_work_bot.reporting.pending import build_pending_targets
from telegram_work_bot.reporting.projection import (
    ReportingProjectionService,
    reporting_snapshot,
)
from telegram_work_bot.security.access import AccessDeniedError, AccessService, Principal
from telegram_work_bot.security.constants import PermissionCode, ScopeType


class RiskState(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class ReportFilters:
    project_id: UUID | None = None
    object_id: UUID | None = None
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    contractor_id: UUID | None = None
    responsible_user_id: UUID | None = None
    work_item_id: UUID | None = None
    period_start: date | None = None
    period_end: date | None = None

    def __post_init__(self) -> None:
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("period_start and period_end must be supplied together")
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValueError("period_end must not precede period_start")


DEFAULT_FILTERS = ReportFilters()


@dataclass(frozen=True)
class ReportPage:
    rows: tuple[dict[str, Any], ...]
    total: int
    limit: int
    offset: int
    generated_at: datetime


@dataclass(frozen=True)
class DashboardSummary:
    plan: Decimal
    confirmed_fact: Decimal
    completion_pct: Decimal
    remaining_quantity: Decimal
    submitted_pending_quantity: Decimal
    completed_positions: int
    active_positions: int
    without_movement_positions: int
    overplan_positions: int
    pending_approvals: int
    overdue_approvals: int
    corrections: int


@dataclass(frozen=True)
class Thresholds:
    no_movement_yellow_days: int
    no_movement_red_days: int
    approval_sla_yellow_business_days: int
    approval_sla_red_business_days: int
    pace_gap_yellow_pp: Decimal
    pace_gap_red_pp: Decimal
    delay_yellow_days: int
    delay_red_days: int


def classify_band(
    value: int | Decimal | None, yellow: int | Decimal, red: int | Decimal
) -> RiskState:
    if value is None:
        return RiskState.UNAVAILABLE
    if value >= red:
        return RiskState.RED
    if value >= yellow:
        return RiskState.YELLOW
    return RiskState.GREEN


def classify_delay(overdue_days: int | None, thresholds: Thresholds) -> RiskState:
    if overdue_days is None:
        return RiskState.UNAVAILABLE
    if overdue_days < thresholds.delay_yellow_days:
        return RiskState.GREEN
    if overdue_days <= thresholds.delay_red_days:
        return RiskState.YELLOW
    return RiskState.RED


def classify_no_movement(age_days: int | None, thresholds: Thresholds) -> RiskState:
    return classify_band(
        age_days, thresholds.no_movement_yellow_days, thresholds.no_movement_red_days
    )


def classify_approval_sla(age_business_days: int | None, thresholds: Thresholds) -> RiskState:
    if age_business_days is None:
        return RiskState.UNAVAILABLE
    if age_business_days <= thresholds.approval_sla_yellow_business_days:
        return RiskState.GREEN
    if age_business_days <= thresholds.approval_sla_red_business_days:
        return RiskState.YELLOW
    return RiskState.RED


def classify_pace(gap_pp: Decimal | None, thresholds: Thresholds) -> RiskState:
    return classify_band(gap_pp, thresholds.pace_gap_yellow_pp, thresholds.pace_gap_red_pp)


def business_days_elapsed(start: date, end: date) -> int:
    """Business days after submission, excluding the submission calendar day."""

    if end <= start:
        return 0
    return sum((start + timedelta(days=i)).weekday() < 5 for i in range(1, (end - start).days + 1))


def _period_clause(column: Any, filters: ReportFilters) -> Any:
    if filters.period_start is None:
        return True
    return column.between(filters.period_start, filters.period_end)


def _timestamp_period_clause(column: Any, filters: ReportFilters, timezone: Any) -> Any:
    if filters.period_start is None:
        return True
    local_date = project_calendar_date(column, timezone)
    return local_date.between(filters.period_start, filters.period_end)


def _bounded_page(limit: int, offset: int) -> None:
    if not 1 <= limit <= 200 or offset < 0:
        raise ValueError("Invalid pagination")


class ReportingService:
    """Reusable CP4 reporting boundary; all rows pass the CP3 scope predicate first."""

    def __init__(self, access: AccessService | None = None) -> None:
        self.access = access or AccessService()
        self.projection = ReportingProjectionService(self.access)

    @staticmethod
    def snapshot(
        session: AsyncSession, *, report_as_of: datetime | None = None
    ) -> AbstractAsyncContextManager[None]:
        """Return the caller-owned transaction for one consistent request."""

        return reporting_snapshot(session, report_as_of=report_as_of)

    async def resolve_thresholds(
        self, session: AsyncSession, project_id: UUID | None
    ) -> Thresholds:
        if project_id is None:
            query = select(ReportingThreshold).where(ReportingThreshold.scope_type == "SYSTEM")
        else:
            query = (
                select(ReportingThreshold)
                .where(
                    or_(
                        and_(
                            ReportingThreshold.scope_type == "PROJECT",
                            ReportingThreshold.project_id == project_id,
                        ),
                        ReportingThreshold.scope_type == "SYSTEM",
                    )
                )
                .order_by(ReportingThreshold.project_id.is_(None))
            )
        row = (await session.execute(query)).scalars().first()
        if row is None:
            raise LookupError("Reporting threshold defaults are not configured")
        return Thresholds(
            row.no_movement_yellow_days,
            row.no_movement_red_days,
            row.approval_sla_yellow_business_days,
            row.approval_sla_red_business_days,
            row.pace_gap_yellow_pp,
            row.pace_gap_red_pp,
            row.delay_yellow_days,
            row.delay_red_days,
        )

    async def _scope_ids(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> Any:
        if not self.access.has_permission(principal, PermissionCode.REPORT_VIEW):
            raise AccessDeniedError("Access denied")
        if filters.contractor_id is not None and not self.access.has_permission(
            principal, PermissionCode.CONTRACTOR_DATA_VIEW
        ):
            raise AccessDeniedError("Access denied")
        predicate = and_(
            WorkItem.archived_at.is_(None),
            self.access.work_item_filter(principal, PermissionCode.REPORT_VIEW),
        )
        values = {
            WorkItem.project_id: filters.project_id,
            WorkItem.object_id: filters.object_id,
            WorkItem.section_id: filters.section_id,
            WorkItem.system_id: filters.system_id,
            WorkItem.contractor_organization_id: filters.contractor_id,
            WorkItem.responsible_user_id: filters.responsible_user_id,
            WorkItem.id: filters.work_item_id,
        }
        for column, value in values.items():
            if value is not None:
                predicate = and_(predicate, column == value)
        if filters.location_id is not None:
            descendants = (
                select(Location.id)
                .where(Location.id == filters.location_id)
                .cte("report_location_tree", recursive=True)
            )
            descendants = descendants.union_all(
                select(Location.id).join(descendants, Location.parent_id == descendants.c.id)
            )
            predicate = and_(predicate, WorkItem.location_id.in_(select(descendants.c.id)))
        return select(WorkItem.id).where(predicate).subquery()

    async def _pending_targets(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> Any:
        """Return the single SQL target set shared by dashboard/API/XLSX."""

        ids = await self._scope_ids(session, principal, filters)
        return build_pending_targets(
            work_item_ids=ids,
            period_start=filters.period_start,
            period_end=filters.period_end,
        )

    async def rows(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        report_as_of: datetime | None = None,
        limit: int = 200,
        offset: int = 0,
        additional_filter: Any | None = None,
    ) -> ReportPage:
        _bounded_page(limit, offset)
        generated_at = reporting_instant(session, report_as_of)
        ids = await self._scope_ids(session, principal, filters)
        count_predicate: Any = WorkItem.id.in_(select(ids.c.id))
        if additional_filter is not None:
            count_predicate = and_(count_predicate, additional_filter)
        total = int(
            await session.scalar(select(func.count()).select_from(WorkItem).where(count_predicate))
            or 0
        )
        projection_rows = await self.projection.list_visible(
            session,
            principal,
            limit=limit,
            offset=offset,
            report_as_of=generated_at,
            additional_filter=count_predicate,
        )
        thresholds = await self.resolve_thresholds(session, filters.project_id)
        result = tuple(
            {
                "work_item_id": row.work_item_id,
                "project_id": row.project_id,
                "object_id": row.object_id,
                "location_id": row.location_id,
                "section_id": row.section_id,
                "system_id": row.system_id,
                "plan": row.planned_quantity,
                "confirmed_fact": row.confirmed_quantity,
                "remaining": row.remaining_quantity,
                "completion_pct": row.completion_pct,
                "pending_quantity": row.submitted_pending_quantity,
                "pace_state": row.pace_state,
                "pace_risk": classify_pace(row.pace_gap_pp, thresholds),
                "overplan": row.overplan,
                "responsible_user_id": row.responsible_user_id,
                "contractor_organization_id": row.contractor_organization_id,
                "planned_start_date": row.planned_start_date,
                "planned_end_date": row.planned_end_date,
                "has_activity": row.has_activity,
                "activity_anchor": row.activity_anchor,
                "status": row.status,
            }
            for row in projection_rows
        )
        return ReportPage(result, total, limit, offset, generated_at)

    async def _all_rows(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        report_as_of: datetime | None = None,
        additional_filter: Any | None = None,
        maximum: int = 10_000,
    ) -> ReportPage:
        """Consume every SQL-filtered page for an aggregate request."""

        offset = 0
        all_rows: list[dict[str, Any]] = []
        total = 0
        generated_at = reporting_instant(session, report_as_of)
        while True:
            page = await self.rows(
                session,
                principal,
                filters,
                report_as_of=generated_at,
                limit=200,
                offset=offset,
                additional_filter=additional_filter,
            )
            if page.total > maximum:
                raise ValueError("Maximum reporting row limit exceeded")
            all_rows.extend(page.rows)
            total = page.total
            offset += len(page.rows)
            if offset >= total or not page.rows:
                break
        return ReportPage(tuple(all_rows), total, total, 0, generated_at)

    async def dashboard_summary(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        report_as_of: datetime | None = None,
    ) -> DashboardSummary:
        page = await self._all_rows(session, principal, filters, report_as_of=report_as_of)
        rows = page.rows
        project_dates = {
            project_id: local_date
            for project_id, local_date in await session.execute(
                select(
                    Project.id, project_calendar_date(page.generated_at, Project.timezone)
                ).where(Project.id.in_({row["project_id"] for row in rows}))
            )
        }
        thresholds = await self.resolve_thresholds(session, filters.project_id)
        plan: Decimal = sum((_decimal(row["plan"]) for row in rows), Decimal("0"))
        fact: Decimal = sum((_decimal(row["confirmed_fact"]) for row in rows), Decimal("0"))
        pending_targets = await self._pending_targets(session, principal, filters)
        # Both calendar boundaries belong to each target's project, not UTC or the session.
        submitted_date = project_calendar_date(pending_targets.c.submitted_at, Project.timezone)
        reference_date = project_calendar_date(page.generated_at, Project.timezone)
        business_days = func.generate_series(
            submitted_date + text("INTERVAL '1 day'"),
            reference_date,
            text("INTERVAL '1 day'"),
        ).alias("pending_business_days")
        age_days = (
            select(func.count())
            .select_from(business_days)
            .where(extract("isodow", business_days.column) < 6)
            .correlate(pending_targets, Project)
            .scalar_subquery()
        )
        pending_with_age = (
            select(pending_targets.c.quantity, age_days.label("age_days"))
            .select_from(pending_targets)
            .join(WorkItem, WorkItem.id == pending_targets.c.work_item_id)
            .join(Project, Project.id == WorkItem.project_id)
            .subquery()
        )
        pending_stats = (
            await session.execute(
                select(
                    func.count().label("target_count"),
                    func.coalesce(func.sum(pending_with_age.c.quantity), 0).label(
                        "pending_quantity"
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    pending_with_age.c.age_days
                                    > thresholds.approval_sla_yellow_business_days,
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ).label("overdue_count"),
                ).select_from(pending_with_age)
            )
        ).one()
        pending: Decimal = pending_stats.pending_quantity or Decimal("0")
        completed = sum(
            row["plan"] is not None and row["plan"] > 0 and row["confirmed_fact"] >= row["plan"]
            for row in rows
        )
        without_movement = sum(
            row["status"] not in {"CLOSED", "CANCELLED"}
            and row.get("has_activity", False)
            and row["plan"] is not None
            and row["confirmed_fact"] == 0
            and row.get("activity_anchor") is not None
            and (project_dates[row["project_id"]] - row["activity_anchor"]).days
            >= thresholds.no_movement_yellow_days
            for row in rows
        )
        ids = await self._scope_ids(session, principal, filters)
        correction_count = int(
            await session.scalar(
                select(func.count(Correction.id))
                .join(WorkReport, WorkReport.id == Correction.work_report_id)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .where(WorkItemAllocation.work_item_id.in_(select(ids.c.id)))
            )
            or 0
        )
        return DashboardSummary(
            plan=plan,
            confirmed_fact=fact,
            completion_pct=(100 * fact / plan).quantize(Decimal("0.01")) if plan else Decimal("0"),
            remaining_quantity=sum((_decimal(row["remaining"]) for row in rows), Decimal("0")),
            submitted_pending_quantity=pending,
            completed_positions=completed,
            active_positions=sum(
                not completed_flag
                and (row.get("has_activity", False) or (row["confirmed_fact"] or 0) > 0)
                for row, completed_flag in zip(
                    rows,
                    (
                        row["plan"] is not None
                        and row["plan"] > 0
                        and row["confirmed_fact"] >= row["plan"]
                        for row in rows
                    ),
                    strict=True,
                )
            ),
            without_movement_positions=without_movement,
            overplan_positions=sum(bool(row["overplan"]) for row in rows),
            pending_approvals=int(pending_stats.target_count),
            overdue_approvals=int(pending_stats.overdue_count),
            corrections=correction_count,
        )

    async def plan_fact(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> ReportPage:
        return await self.rows(session, principal, filters, limit=limit, offset=offset)

    async def aggregate(
        self,
        session: AsyncSession,
        principal: Principal,
        dimension: str,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        page = await self._all_rows(session, principal, filters)
        groups: dict[Any, dict[str, Any]] = {}
        for row in page.rows:
            key = row.get(dimension)
            group = groups.setdefault(
                key,
                {
                    "key": key,
                    "plan": Decimal("0"),
                    "confirmed_fact": Decimal("0"),
                    "work_item_count": 0,
                },
            )
            group["plan"] += row["plan"] or 0
            group["confirmed_fact"] += row["confirmed_fact"] or 0
            group["work_item_count"] += 1
        ordered = tuple(groups[key] for key in sorted(groups, key=lambda value: str(value)))
        return ReportPage(ordered, len(ordered), 200, 0, page.generated_at)

    async def systems(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        return await self.aggregate(session, principal, "system_id", filters)

    async def contractors(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        if not self.access.has_permission(principal, PermissionCode.CONTRACTOR_DATA_VIEW):
            raise AccessDeniedError("Access denied")
        return await self.aggregate(session, principal, "contractor_organization_id", filters)

    async def responsible_persons(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        return await self.aggregate(session, principal, "responsible_user_id", filters)

    async def zones(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        return await self.aggregate(session, principal, "location_id", filters)

    async def daily_fact(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> ReportPage:
        page = await self.rows(session, principal, filters)
        if filters.period_start is None:
            return ReportPage((), 0, 200, 0, page.generated_at)
        ids = await self._scope_ids(session, principal, filters)
        effective_day = effective_production_field(
            "effective_performed_on", WorkReport.performed_on
        )
        fact_rows = (
            select(
                effective_day.label("fact_day"),
                approved_quantity().label("fact_quantity"),
            )
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .where(
                WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                effective_day.between(filters.period_start, filters.period_end),
            )
            .subquery()
        )
        facts = (
            await session.execute(
                select(fact_rows.c.fact_day, func.sum(fact_rows.c.fact_quantity)).group_by(
                    fact_rows.c.fact_day
                )
            )
        ).all()
        fact_by_day: dict[date, Decimal] = {day: fact or Decimal("0") for day, fact in facts}
        # performed_on is a date-only authoritative field and is already local.
        result = tuple(
            {"date": day, "confirmed_fact": fact_by_day.get(day, Decimal("0"))}
            for day in _dates(filters.period_start, filters.period_end)
        )
        return ReportPage(result, len(result), 200, 0, page.generated_at)

    async def weekly_fact(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> ReportPage:
        if filters.period_start is None:
            return ReportPage((), 0, 200, 0, reporting_instant(session))
        daily = await self.daily_fact(session, principal, filters)
        buckets: dict[date, Decimal] = {}
        for row in daily.rows:
            start = row["date"] - timedelta(days=row["date"].weekday())
            buckets[start] = buckets.get(start, Decimal("0")) + row["confirmed_fact"]
        rows = tuple(
            {
                "week_start": start,
                "week_end": start + timedelta(days=6),
                "confirmed_fact": buckets[start],
            }
            for start in sorted(buckets)
        )
        return ReportPage(rows, len(rows), 200, 0, daily.generated_at)

    @staticmethod
    def _confirmed_quantity_expression() -> Any:
        return (
            select(func.coalesce(func.sum(approved_quantity()), 0))
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .where(WorkItemAllocation.work_item_id == WorkItem.id)
            .correlate(WorkItem)
            .scalar_subquery()
        )

    async def delays(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        report_as_of: datetime | None = None,
    ) -> ReportPage:
        generated_at = reporting_instant(session, report_as_of)
        as_of = work_item_calendar_date(generated_at)
        confirmed = self._confirmed_quantity_expression()
        delay_filter = and_(
            WorkItem.planned_quantity.is_not(None),
            confirmed < WorkItem.planned_quantity,
            WorkItem.planned_end_date.is_not(None),
            as_of > WorkItem.planned_end_date,
        )
        return await self._all_rows(
            session,
            principal,
            filters,
            report_as_of=generated_at,
            additional_filter=delay_filter,
        )

    async def overplan(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
    ) -> ReportPage:
        confirmed = self._confirmed_quantity_expression()
        overplan_filter = or_(
            and_(WorkItem.planned_quantity == 0, confirmed > 0),
            and_(WorkItem.planned_quantity > 0, confirmed > WorkItem.planned_quantity),
        )
        return await self._all_rows(session, principal, filters, additional_filter=overplan_filter)

    async def labor(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> ReportPage:
        _bounded_page(limit, offset)
        if not self.access.has_permission(principal, PermissionCode.LABOR_VIEW):
            raise AccessDeniedError("Access denied")
        ids = await self._scope_ids(session, principal, filters)
        labor_scope = self.access.context_filter(
            principal,
            PermissionCode.LABOR_VIEW,
            cast(
                Any,
                {
                    ScopeType.PROJECT: WorkItem.project_id,
                    ScopeType.OBJECT: WorkItem.object_id,
                    ScopeType.LOCATION: WorkItem.location_id,
                    ScopeType.SECTION: WorkItem.section_id,
                    ScopeType.SYSTEM: WorkItem.system_id,
                    ScopeType.CONTRACTOR: WorkItem.contractor_organization_id,
                },
            ),
        )
        total = int(
            await session.scalar(
                select(func.count(WorkReport.id))
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .where(
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    labor_scope,
                    effective_production_field(
                        "effective_performed_on", WorkReport.performed_on
                    ).between(filters.period_start, filters.period_end)
                    if filters.period_start
                    else true(),
                )
            )
            or 0
        )
        result = (
            await session.execute(
                select(
                    WorkReport.id,
                    WorkReport.allocation_id,
                    effective_production_field("effective_labor_hours", WorkReport.labor_hours),
                    effective_production_field("effective_crew_size", WorkReport.crew_size),
                    effective_production_field("effective_performed_on", WorkReport.performed_on),
                )
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .where(
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    labor_scope,
                    effective_production_field(
                        "effective_performed_on", WorkReport.performed_on
                    ).between(filters.period_start, filters.period_end)
                    if filters.period_start
                    else true(),
                )
                .order_by(
                    effective_production_field("effective_performed_on", WorkReport.performed_on),
                    WorkReport.id,
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
        rows = tuple(
            {
                "work_report_id": item[0],
                "allocation_id": item[1],
                "labor_hours": item[2],
                "crew_size": item[3],
                "performed_on": item[4],
            }
            for item in result
        )
        return ReportPage(rows, total, limit, offset, reporting_instant(session))

    async def corrections(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> ReportPage:
        _bounded_page(limit, offset)
        ids = await self._scope_ids(session, principal, filters)
        total = int(
            await session.scalar(
                select(func.count(Correction.id))
                .join(WorkReport, WorkReport.id == Correction.work_report_id)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(Project, Project.id == WorkItemAllocation.project_id)
                .where(
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    _timestamp_period_clause(Correction.submitted_at, filters, Project.timezone),
                )
            )
            or 0
        )
        result = (
            await session.execute(
                select(
                    Correction.id,
                    Correction.work_report_id,
                    Correction.status,
                    Correction.submitted_at,
                )
                .join(WorkReport, WorkReport.id == Correction.work_report_id)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(Project, Project.id == WorkItemAllocation.project_id)
                .where(
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    _timestamp_period_clause(Correction.submitted_at, filters, Project.timezone),
                )
                .order_by(Correction.submitted_at, Correction.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        rows = tuple(
            {
                "correction_id": item[0],
                "work_report_id": item[1],
                "status": item[2],
                "submitted_at": item[3],
            }
            for item in result
        )
        return ReportPage(rows, total, limit, offset, reporting_instant(session))

    async def approvals(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters = DEFAULT_FILTERS,
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> ReportPage:
        _bounded_page(limit, offset)
        targets = await self._pending_targets(session, principal, filters)
        total = int(await session.scalar(select(func.count()).select_from(targets)) or 0)
        result = (
            (
                await session.execute(
                    select(targets)
                    .order_by(
                        targets.c.submitted_at, targets.c.target_type, targets.c.work_report_id
                    )
                    .limit(limit)
                    .offset(offset)
                )
            )
            .mappings()
            .all()
        )
        rows = tuple(
            {
                "target_type": row["target_type"],
                "work_report_id": row["work_report_id"],
                "correction_id": row["correction_id"],
                "status": row["status"],
                "submitted_at": row["submitted_at"],
                "quantity": row["quantity"],
            }
            for row in result
        )
        return ReportPage(rows, total, limit, offset, reporting_instant(session))

    # Explicit aliases keep the later CP5/CP6 callers presentation-independent.
    by_systems = systems
    by_zones = zones
    by_contractors = contractors
    by_responsible_persons = responsible_persons


def _dates(start: date, end: date | None, step: int = 1) -> list[date]:
    if end is None:
        return []
    return [start + timedelta(days=i) for i in range(0, (end - start).days + 1, step)]


def _decimal(value: object) -> Decimal:
    return cast(Decimal, value or Decimal("0"))


__all__ = [
    "DashboardSummary",
    "ReportFilters",
    "ReportPage",
    "ReportingService",
    "RiskState",
    "Thresholds",
    "business_days_elapsed",
    "classify_approval_sla",
    "classify_delay",
    "classify_no_movement",
    "classify_pace",
]

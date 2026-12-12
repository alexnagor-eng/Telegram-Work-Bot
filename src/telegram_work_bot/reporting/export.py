"""Bounded, snapshot-consistent XLSX reporting export for M09 CP5."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any
from uuid import UUID

from openpyxl import Workbook
from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.approvals.effective import approved_quantity, effective_production_field
from telegram_work_bot.db.models import (
    Project,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
    WorkReportPhoto,
)
from telegram_work_bot.reporting.labels import ReportingLabelService
from telegram_work_bot.reporting.reports import ReportFilters, ReportingService
from telegram_work_bot.security.access import AccessDeniedError, Principal, ResourceContext
from telegram_work_bot.security.constants import PermissionCode

SHEET_NAMES = (
    "Summary",
    "Plan-Fact",
    "Systems",
    "Zones",
    "Contractors",
    "Daily Fact",
    "Pending Approval",
    "Overplan",
    "Corrections",
    "Photo Registry",
    "Raw_Data",
)

BASE_SCHEMAS: dict[str, tuple[str, ...]] = {
    "Summary": (
        "project_id",
        "object_id",
        "location_id",
        "section_id",
        "system_id",
        "period_start",
        "period_end",
        "generated_at",
        "timezone",
        "plan",
        "confirmed_fact",
        "remaining",
        "completion_pct",
        "pending_quantity",
        "pending_approvals",
        "worst_risk",
        "status",
    ),
    "Plan-Fact": (
        "work_item_id",
        "project_id",
        "object_id",
        "location_id",
        "section_id",
        "system_id",
        "plan",
        "confirmed_fact",
        "remaining",
        "completion_pct",
        "pending_quantity",
        "pace_state",
        "pace_risk",
        "overplan",
        "responsible_user_id",
        "planned_start_date",
        "planned_end_date",
        "status",
    ),
    "Systems": ("key", "plan", "confirmed_fact", "work_item_count"),
    "Zones": ("key", "plan", "confirmed_fact", "work_item_count"),
    "Contractors": ("key", "plan", "confirmed_fact", "work_item_count"),
    "Daily Fact": ("date", "confirmed_fact"),
    "Pending Approval": (
        "target_type",
        "work_report_id",
        "correction_id",
        "status",
        "submitted_at",
        "quantity",
    ),
    "Overplan": ("work_item_id", "plan", "confirmed_fact", "overplan", "status"),
    "Corrections": ("correction_id", "work_report_id", "status", "submitted_at"),
    "Photo Registry": (
        "work_item_id",
        "work_report_id",
        "performed_on",
        "created_at",
        "captured_at",
        "sha256",
        "reference",
    ),
    "Raw_Data": (
        "work_report_id",
        "allocation_id",
        "performed_on",
        "quantity",
        "confirmed_fact",
        "status",
    ),
}
CONTRACTOR_FIELD = "contractor_organization_id"


@dataclass(frozen=True)
class ExportLimits:
    max_period_days: int = 366
    max_work_items: int = 10_000
    max_report_rows: int = 50_000
    max_photos: int = 50_000
    max_bytes: int = 25 * 1024 * 1024


@dataclass(frozen=True)
class XlsxExport:
    content: bytes
    filename: str = "report.xlsx"


class ExportLimitError(ValueError):
    """The requested synchronous export exceeds an approved bounded limit."""


class ReportingExportService:
    """Build one ephemeral workbook from one PostgreSQL repeatable-read snapshot."""

    def __init__(
        self, reporting: ReportingService | None = None, limits: ExportLimits | None = None
    ) -> None:
        self.reporting = reporting or ReportingService()
        self.limits = limits or ExportLimits()
        self.labels = ReportingLabelService(self.reporting.access)

    async def _load_entity_labels(
        self,
        session: AsyncSession,
        principal: Principal,
        row_sources: tuple[Any, ...],
        filters: ReportFilters,
    ) -> dict[str, dict[UUID, str]]:
        """Resolve labels using the same effective scope as reporting."""

        return await self.labels.resolve(
            session, principal, row_sources, filters, require_export=True
        )

    async def export(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters | None = None,
        *,
        base_url: str = "",
        report_as_of: datetime | None = None,
    ) -> XlsxExport:
        filters = filters or ReportFilters()
        self._require_export(principal, filters)
        self._validate_period(filters)
        async with self.reporting.snapshot(session, report_as_of=report_as_of):
            await self._assert_export_scope(session, principal, filters)
            visible_ids = await self.reporting._scope_ids(session, principal, filters)
            visible_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(WorkItem)
                    .where(WorkItem.id.in_(select(visible_ids.c.id)))
                )
                or 0
            )
            self._check_limit(visible_count, self.limits.max_work_items, "Maximum WorkItems")
            # Reuse the authorized, filtered WorkItem context in this same snapshot.
            project_timezones = [
                dict(row)
                for row in (
                    await session.execute(
                        select(
                            Project.id.label("Project ID"),
                            Project.code.label("Project Code"),
                            Project.name.label("Project Name"),
                            Project.timezone.label("Timezone"),
                        )
                        .where(
                            Project.id.in_(
                                select(WorkItem.project_id).where(
                                    WorkItem.id.in_(select(visible_ids.c.id))
                                )
                            )
                        )
                        .order_by(Project.code, Project.id)
                    )
                ).mappings()
            ]
            page = await self.reporting._all_rows(
                session,
                principal,
                filters,
                maximum=self.limits.max_work_items,
            )
            rows = list(page.rows)
            if not self.reporting.access.has_permission(
                principal, PermissionCode.CONTRACTOR_DATA_VIEW
            ):
                rows = [
                    {key: value for key, value in row.items() if key != CONTRACTOR_FIELD}
                    for row in rows
                ]
            raw_count = await self._raw_count(session, principal, filters)
            self._check_limit(raw_count, self.limits.max_report_rows, "Maximum report rows")
            raw = await self._raw_rows(session, principal, filters)
            photos_count = await self._photo_count(session, principal, filters)
            self._check_limit(photos_count, self.limits.max_photos, "Maximum photo rows")
            photos = await self._photo_rows(session, principal, filters, base_url)
            summary = await self.reporting.dashboard_summary(
                session, principal, filters, report_as_of=page.generated_at
            )
            daily = await self.reporting.daily_fact(session, principal, filters)
            systems = await self.reporting.systems(session, principal, filters)
            zones = await self.reporting.zones(session, principal, filters)
            contractors = await self._safe_contractors(session, principal, filters)
            approvals = await self._all_pages(
                lambda limit, offset: self.reporting.approvals(
                    session, principal, filters, limit=limit, offset=offset
                ),
                maximum=self.limits.max_report_rows,
                label="Maximum pending approval rows",
            )
            overplan = await self.reporting.overplan(session, principal, filters)
            corrections = await self._all_pages(
                lambda limit, offset: self.reporting.corrections(
                    session, principal, filters, limit=limit, offset=offset
                ),
                maximum=self.limits.max_report_rows,
                label="Maximum correction rows",
            )
            labels = await self._load_entity_labels(
                session, principal, (rows, overplan.rows, photos), filters
            )
            workbook = self._workbook(
                summary,
                rows,
                systems.rows,
                zones.rows,
                contractors,
                daily.rows,
                approvals.rows,
                overplan.rows,
                corrections.rows,
                photos,
                raw,
                principal,
                filters,
                page.generated_at,
                project_timezones=project_timezones,
                labels=labels,
            )
            stream = BytesIO()
            workbook.save(stream)
            content = stream.getvalue()
            self._check_limit(len(content), self.limits.max_bytes, "Maximum XLSX size")
            return XlsxExport(content)

    @staticmethod
    def _check_limit(actual: int, maximum: int, label: str) -> None:
        if actual > maximum:
            raise ExportLimitError(f"{label} limit exceeded")

    def _require_export(self, principal: Principal, filters: ReportFilters | None = None) -> None:
        if not self.reporting.access.has_permission(principal, PermissionCode.REPORT_VIEW):
            raise AccessDeniedError("Access denied")
        if not self.reporting.access.has_permission(principal, PermissionCode.REPORT_EXPORT):
            raise AccessDeniedError("Access denied")
        if filters is not None and any(
            value is not None
            for value in (filters.project_id, filters.object_id, filters.contractor_id)
        ):
            if not self.reporting.access.allows(
                principal,
                PermissionCode.REPORT_EXPORT,
                ResourceContext(
                    project_id=filters.project_id,
                    object_id=filters.object_id,
                    contractor_organization_id=filters.contractor_id,
                ),
            ):
                raise AccessDeniedError("Access denied")

    async def _assert_export_scope(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> None:
        """Require export scope for every WorkItem selected by report.view."""

        ids = await self.reporting._scope_ids(session, principal, filters)
        export_scope = self.reporting.access.work_item_filter(
            principal, PermissionCode.REPORT_EXPORT
        )
        outside = await session.scalar(
            select(WorkItem.id)
            .where(
                WorkItem.id.in_(select(ids.c.id)),
                export_scope.is_not(True),
            )
            .limit(1)
        )
        if outside is not None:
            raise AccessDeniedError("Access denied")

    @staticmethod
    async def _all_pages(loader: Any, *, maximum: int, label: str) -> Any:
        rows: list[dict[str, Any]] = []
        offset = 0
        total = 0
        generated_at = None
        while True:
            page = await loader(200, offset)
            rows.extend(page.rows)
            if len(rows) > maximum:
                raise ExportLimitError(f"{label} limit exceeded")
            total = page.total
            generated_at = page.generated_at
            offset += len(page.rows)
            if offset >= total or not page.rows:
                break
        return type(page)(tuple(rows), total, total, 0, generated_at)

    def _validate_period(self, filters: ReportFilters) -> None:
        if filters.period_start and filters.period_end:
            days = (filters.period_end - filters.period_start).days + 1
            if days > self.limits.max_period_days:
                raise ExportLimitError("Maximum reporting period is 366 days")

    async def _safe_contractors(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> Any:
        if not self.reporting.access.has_permission(principal, PermissionCode.CONTRACTOR_DATA_VIEW):
            return ()
        return (await self.reporting.contractors(session, principal, filters)).rows

    async def _raw_rows(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> list[dict[str, Any]]:
        ids = await self.reporting._scope_ids(session, principal, filters)
        statement = (
            select(
                WorkReport.id,
                WorkReport.allocation_id,
                WorkItem.project_id,
                WorkItem.object_id,
                WorkItem.location_id,
                WorkItem.section_id,
                WorkItem.system_id,
                effective_production_field("effective_performed_on", WorkReport.performed_on).label(
                    "performed_on"
                ),
                effective_production_field("effective_quantity", WorkReport.quantity).label(
                    "quantity"
                ),
                WorkReport.status,
                effective_production_field("effective_labor_hours", WorkReport.labor_hours).label(
                    "labor_hours"
                ),
                effective_production_field("effective_crew_size", WorkReport.crew_size).label(
                    "crew_size"
                ),
                effective_production_field("effective_crew_name", WorkReport.crew_name).label(
                    "crew_name"
                ),
                effective_production_field(
                    "effective_contractor_organization_id", WorkReport.contractor_organization_id
                ).label("contractor_organization_id"),
                WorkItem.contractor_organization_id.label("item_contractor_id"),
                WorkItemAllocation.unit_price,
                WorkItemAllocation.amount,
                func.coalesce(approved_quantity(), 0).label("confirmed_fact"),
            )
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
            .where(
                WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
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
        )
        result = (await session.execute(statement)).all()
        rows: list[dict[str, Any]] = []
        for item in result:
            context = ResourceContext(
                project_id=item.project_id,
                object_id=item.object_id,
                location_id=item.location_id,
                section_id=item.section_id,
                system_id=item.system_id,
                contractor_organization_id=item.item_contractor_id,
            )
            labor = self.reporting.access.allows(principal, PermissionCode.LABOR_VIEW, context)
            finance = self.reporting.access.allows(principal, PermissionCode.FINANCE_VIEW, context)
            contractor = self.reporting.access.allows(
                principal, PermissionCode.CONTRACTOR_DATA_VIEW, context
            )
            row: dict[str, Any] = {
                "work_report_id": item.id,
                "allocation_id": item.allocation_id,
                "performed_on": item.performed_on,
                "quantity": item.quantity,
                "confirmed_fact": item.confirmed_fact,
                "status": item.status,
            }
            if labor:
                row.update(
                    labor_hours=item.labor_hours,
                    crew_size=item.crew_size,
                    crew_name=item.crew_name,
                )
            if contractor:
                row["contractor_organization_id"] = item.contractor_organization_id
            if finance:
                row.update(unit_price=item.unit_price, amount=item.amount)
            rows.append(row)
        return rows

    async def _raw_count(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> int:
        ids = await self.reporting._scope_ids(session, principal, filters)
        return int(
            await session.scalar(
                select(func.count(WorkReport.id))
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .where(
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    effective_production_field(
                        "effective_performed_on", WorkReport.performed_on
                    ).between(filters.period_start, filters.period_end)
                    if filters.period_start
                    else true(),
                )
            )
            or 0
        )

    async def _photo_count(
        self, session: AsyncSession, principal: Principal, filters: ReportFilters
    ) -> int:
        ids = await self.reporting._scope_ids(session, principal, filters)
        return int(
            await session.scalar(
                select(func.count(WorkReportPhoto.id))
                .join(WorkReport, WorkReport.id == WorkReportPhoto.work_report_id)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .where(
                    WorkReportPhoto.removed_at.is_(None),
                    WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                    WorkReport.performed_on.between(filters.period_start, filters.period_end)
                    if filters.period_start
                    else true(),
                )
            )
            or 0
        )

    async def _photo_rows(
        self,
        session: AsyncSession,
        principal: Principal,
        filters: ReportFilters,
        base_url: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        ids = await self.reporting._scope_ids(session, principal, filters)
        statement = (
            select(
                WorkReportPhoto.id,
                WorkReportPhoto.work_report_id,
                WorkReportPhoto.created_at,
                WorkReportPhoto.captured_at,
                WorkReportPhoto.sha256,
                WorkReport.performed_on,
                WorkItemAllocation.work_item_id,
            )
            .join(WorkReport, WorkReport.id == WorkReportPhoto.work_report_id)
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .where(
                WorkReportPhoto.removed_at.is_(None),
                WorkItemAllocation.work_item_id.in_(select(ids.c.id)),
                WorkReport.performed_on.between(filters.period_start, filters.period_end)
                if filters.period_start
                else true(),
            )
            .order_by(WorkReport.performed_on, WorkReportPhoto.created_at, WorkReportPhoto.id)
        )
        if limit is not None:
            if not 1 <= limit <= 200 or offset < 0:
                raise ValueError("Invalid pagination")
            statement = statement.limit(limit).offset(offset)
        rows = (await session.execute(statement)).all()
        prefix = base_url.rstrip("/")
        return [
            {
                "work_item_id": row.work_item_id,
                "work_report_id": row.work_report_id,
                "performed_on": row.performed_on,
                "created_at": row.created_at,
                "captured_at": row.captured_at,
                "sha256": row.sha256,
                "reference": (
                    f"{prefix}/api/production/work-reports/{row.work_report_id}/photos/{row.id}"
                ),
            }
            for row in rows
        ]

    def _workbook(
        self,
        summary: Any,
        plan_fact: list[dict[str, Any]],
        *args: Any,
        project_timezones: list[dict[str, Any]] | None = None,
        labels: dict[str, dict[UUID, str]] | None = None,
    ) -> Workbook:
        (
            systems,
            zones,
            contractors,
            daily,
            approvals,
            overplan,
            corrections,
            photos,
            raw,
            principal,
            filters,
            generated_at,
        ) = args
        workbook = Workbook()
        active = workbook.active
        if active is not None:
            workbook.remove(active)
        sheets = {name: workbook.create_sheet(name) for name in SHEET_NAMES}
        schemas = dict(BASE_SCHEMAS)
        can_view_contractor = self.reporting.access.has_permission(
            principal, PermissionCode.CONTRACTOR_DATA_VIEW
        )
        if can_view_contractor:
            schemas["Plan-Fact"] += (CONTRACTOR_FIELD,)
            schemas["Contractors"] += (CONTRACTOR_FIELD,)
            schemas["Raw_Data"] += (CONTRACTOR_FIELD,)
            contractors = [{**row, CONTRACTOR_FIELD: row.get("key")} for row in contractors]
        if self.reporting.access.has_permission(principal, PermissionCode.LABOR_VIEW):
            schemas["Raw_Data"] += ("labor_hours", "crew_size", "crew_name")
        if self.reporting.access.has_permission(principal, PermissionCode.FINANCE_VIEW):
            schemas["Raw_Data"] += ("unit_price", "amount")
        timezones = {row["Timezone"] for row in project_timezones or ()}
        summary_row = {
            "project_id": filters.project_id,
            "object_id": filters.object_id,
            "location_id": filters.location_id,
            "section_id": filters.section_id,
            "system_id": filters.system_id,
            "period_start": filters.period_start,
            "period_end": filters.period_end,
            "generated_at": generated_at,
            "timezone": "MULTIPLE" if len(timezones) > 1 else next(iter(timezones), None),
            "plan": summary.plan,
            "confirmed_fact": summary.confirmed_fact,
            "remaining": summary.remaining_quantity,
            "completion_pct": summary.completion_pct,
            "pending_quantity": summary.submitted_pending_quantity,
            "pending_approvals": summary.pending_approvals,
            "worst_risk": self._worst_risk(plan_fact),
            "status": self._worst_risk(plan_fact),
        }
        self._write(sheets["Summary"], [summary_row], schemas["Summary"], labels=labels)
        self._write(sheets["Plan-Fact"], plan_fact, schemas["Plan-Fact"], labels=labels)
        self._write(sheets["Systems"], systems, schemas["Systems"], aggregate=True)
        self._write(sheets["Zones"], zones, schemas["Zones"], aggregate=True)
        self._write(sheets["Contractors"], contractors, schemas["Contractors"], aggregate=True)
        self._write(sheets["Daily Fact"], daily, schemas["Daily Fact"], aggregate=True)
        self._write(sheets["Pending Approval"], approvals, schemas["Pending Approval"])
        self._write(sheets["Overplan"], overplan, schemas["Overplan"], labels=labels)
        self._write(sheets["Corrections"], corrections, schemas["Corrections"])
        self._write(sheets["Photo Registry"], photos, schemas["Photo Registry"], labels=labels)
        self._write(sheets["Raw_Data"], raw, schemas["Raw_Data"])
        if len(timezones) > 1:
            self._write(
                workbook.create_sheet("Project Timezones"),
                project_timezones,
                ("Project ID", "Project Code", "Project Name", "Timezone"),
            )
        return workbook

    @staticmethod
    def _worst_risk(rows: list[dict[str, Any]]) -> str:
        order = {"RED": 3, "YELLOW": 2, "GREEN": 1, "UNAVAILABLE": 0}
        risks = [str(row.get("pace_risk", "UNAVAILABLE")) for row in rows]
        return max(risks, key=lambda risk: order.get(risk, 0), default="UNAVAILABLE")

    def _write(
        self,
        sheet: Any,
        rows: Any,
        schema: tuple[str, ...],
        *,
        aggregate: bool = False,
        labels: dict[str, dict[UUID, str]] | None = None,
    ) -> None:
        materialized = list(rows)
        sheet.append(schema)
        for row in materialized:
            values = row if isinstance(row, dict) else dict(zip(schema, row, strict=False))
            sheet.append([self._resolved_cell(values, key, labels) for key in schema])
        if aggregate:
            total: dict[str, Any] = {key: None for key in schema}
            if schema:
                total[schema[0]] = "TOTAL"
            for key in ("plan", "confirmed_fact", "work_item_count"):
                if key in schema:
                    total[key] = sum((row.get(key) or 0 for row in materialized), Decimal("0"))
            sheet.append([self._cell_value(total.get(key)) for key in schema])
        for cell in sheet[1]:
            font = copy(cell.font)
            font.bold = True
            cell.font = font

    @classmethod
    def _resolved_cell(
        cls,
        values: dict[str, Any],
        key: str,
        labels: dict[str, dict[UUID, str]] | None,
    ) -> Any:
        raw = values.get(key)
        if labels is not None and isinstance(raw, UUID):
            resolved = labels.get(key, {}).get(raw)
            if resolved is not None:
                return cls._cell_value(resolved)
        return cls._cell_value(raw)

    @staticmethod
    def _cell_value(value: Any) -> Any:
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        if isinstance(value, date | datetime | Decimal | int | float | bool) or value is None:
            return value
        text = str(value)
        return "'" + text if text[:1] in "=+-@" else text


__all__ = [
    "SHEET_NAMES",
    "ExportLimitError",
    "ExportLimits",
    "ReportingExportService",
    "XlsxExport",
]

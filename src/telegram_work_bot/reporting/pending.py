"""Canonical pending/actionable reporting targets."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import literal, select, union_all

from telegram_work_bot.approvals.effective import effective_quantity
from telegram_work_bot.db.models import Correction, Project, WorkItemAllocation, WorkReport
from telegram_work_bot.reporting.calendar import project_calendar_date

DIRECT_PENDING_STATUSES = ("SUBMITTED", "UNDER_REVIEW", "OVERPLAN_REVIEW")
CORRECTION_PENDING_STATUSES = ("CORRECTION_PENDING", "REVISION_REQUIRED")


def _period_clause(column: Any, period_start: date | None, period_end: date | None) -> Any:
    if period_start is None:
        return True
    return project_calendar_date(column, Project.timezone).between(period_start, period_end)


def build_pending_targets(
    *,
    work_item_ids: Any | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
) -> Any:
    """Build the authoritative report/correction pending target CTE."""

    item_predicate: tuple[Any, ...] = ()
    if work_item_ids is not None:
        item_predicate = (WorkItemAllocation.work_item_id.in_(select(work_item_ids.c.id)),)
    direct = (
        select(
            literal("WORK_REPORT").label("target_type"),
            WorkItemAllocation.work_item_id.label("work_item_id"),
            WorkReport.id.label("work_report_id"),
            literal(None, type_=Correction.id.type).label("correction_id"),
            WorkReport.status.label("status"),
            WorkReport.submitted_at.label("submitted_at"),
            effective_quantity().label("quantity"),
        )
        .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
        .join(Project, Project.id == WorkItemAllocation.project_id)
        .where(
            *item_predicate,
            WorkReport.status.in_(DIRECT_PENDING_STATUSES),
            _period_clause(WorkReport.submitted_at, period_start, period_end),
        )
    )
    corrections = (
        select(
            literal("CORRECTION").label("target_type"),
            WorkItemAllocation.work_item_id.label("work_item_id"),
            Correction.work_report_id.label("work_report_id"),
            Correction.id.label("correction_id"),
            Correction.status.label("status"),
            Correction.submitted_at.label("submitted_at"),
            Correction.effective_quantity.label("quantity"),
        )
        .join(WorkReport, WorkReport.id == Correction.work_report_id)
        .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
        .join(Project, Project.id == WorkItemAllocation.project_id)
        .where(
            *item_predicate,
            WorkReport.status.not_in(DIRECT_PENDING_STATUSES),
            Correction.status.in_(CORRECTION_PENDING_STATUSES),
            Correction.snapshot_version == 1,
            _period_clause(Correction.submitted_at, period_start, period_end),
        )
    )
    return union_all(direct, corrections).cte("pending_targets")

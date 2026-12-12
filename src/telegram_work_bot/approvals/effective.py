"""Single SQL quantity projection for M06 reservations and M07 decisions."""

from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, SQLColumnExpression, case, func, select

from telegram_work_bot.db.models import Correction, WorkReport


def effective_quantity() -> ColumnElement[Decimal]:
    accepted = (
        select(Correction.confirmed_quantity)
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.status == "CORRECTION_APPROVED",
            Correction.snapshot_version == 1,
        )
        .order_by(Correction.version_number.desc())
        .limit(1)
        .correlate(WorkReport)
        .scalar_subquery()
    )
    submitted = (
        select(Correction.effective_quantity)
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.kind == "REVISION",
            Correction.status.in_(["CORRECTION_PENDING", "CORRECTION_APPROVED"]),
            Correction.snapshot_version == 1,
        )
        .order_by(Correction.version_number.desc())
        .limit(1)
        .correlate(WorkReport)
        .scalar_subquery()
    )
    pending_correction = (
        select(Correction.effective_quantity)
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.status == "CORRECTION_PENDING",
            Correction.kind == "CORRECTION",
            Correction.snapshot_version == 1,
        )
        .correlate(WorkReport)
        .scalar_subquery()
    )
    return case(
        (
            WorkReport.status == "APPROVED",
            func.greatest(
                func.coalesce(accepted, WorkReport.confirmed_quantity, WorkReport.quantity),
                func.coalesce(pending_correction, 0),
            ),
        ),
        (
            WorkReport.status.in_(["SUBMITTED", "OVERPLAN_REVIEW", "UNDER_REVIEW"]),
            func.coalesce(submitted, WorkReport.quantity),
        ),
        else_=Decimal("0"),
    )


def approved_quantity() -> ColumnElement[Decimal]:
    """Return the M07 confirmed quantity for one report.

    This is the reporting form of the canonical effective projection: only an
    approved report contributes, and the latest accepted correction replaces
    the report's original confirmed quantity.  Pending corrections are not
    part of this expression.
    """

    accepted = (
        select(Correction.confirmed_quantity)
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.status == "CORRECTION_APPROVED",
            Correction.snapshot_version == 1,
        )
        .order_by(Correction.version_number.desc())
        .limit(1)
        .correlate(WorkReport)
        .scalar_subquery()
    )
    return case(
        (
            WorkReport.status == "APPROVED",
            func.coalesce(accepted, WorkReport.confirmed_quantity, 0),
        ),
        else_=Decimal("0"),
    )


def _accepted_snapshot(field: str) -> tuple[ColumnElement[object], ColumnElement[bool]]:
    accepted = (
        select(getattr(Correction, field))
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.status == "CORRECTION_APPROVED",
            Correction.snapshot_version == 1,
        )
        .order_by(Correction.version_number.desc())
        .limit(1)
        .correlate(WorkReport)
        .scalar_subquery()
    )
    exists = (
        select(Correction.id)
        .where(
            Correction.work_report_id == WorkReport.id,
            Correction.status == "CORRECTION_APPROVED",
            Correction.snapshot_version == 1,
        )
        .order_by(Correction.version_number.desc())
        .limit(1)
        .correlate(WorkReport)
        .exists()
    )
    return accepted, exists


def effective_production_field(
    field: str, original: SQLColumnExpression[Any]
) -> ColumnElement[Any]:
    """Use the accepted snapshot exactly, including intentional NULL values."""

    accepted, exists = _accepted_snapshot(field)
    return case((exists, accepted), else_=original)

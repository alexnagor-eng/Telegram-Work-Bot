"""One reporting instant, interpreted separately in every project's calendar."""

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import ColumnElement, Date, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import ScalarSelect

from telegram_work_bot.db.models import Project, WorkItem


def reporting_instant(session: AsyncSession, reference: datetime | None = None) -> datetime:
    value = reference or session.info.get("reporting_generated_at")
    if not isinstance(value, datetime):
        value = datetime.now(UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def project_calendar_date(timestamp: Any, timezone: Any) -> ColumnElement[date]:
    """Convert a timestamp in PostgreSQL, independently of the connection timezone."""

    return func.timezone(timezone, timestamp).cast(Date)


def work_item_calendar_date(timestamp: Any) -> ScalarSelect[date]:
    """Correlate a date with its WorkItem without changing query cardinality/pagination."""

    return (
        select(project_calendar_date(timestamp, Project.timezone))
        .where(Project.id == WorkItem.project_id)
        .correlate(WorkItem)
        .scalar_subquery()
    )

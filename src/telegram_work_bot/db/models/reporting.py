"""M09 reporting configuration persistence."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import (
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class ReportingThreshold(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    """System defaults or one project override for reporting risk thresholds."""

    __tablename__ = "reporting_thresholds"
    __table_args__ = (
        CheckConstraint(
            "(scope_type = 'SYSTEM' AND project_id IS NULL) OR "
            "(scope_type = 'PROJECT' AND project_id IS NOT NULL)",
            name="scope_consistent",
        ),
        CheckConstraint(
            "no_movement_yellow_days >= 0 AND no_movement_red_days > no_movement_yellow_days",
            name="no_movement_ordered",
        ),
        CheckConstraint(
            "approval_sla_yellow_business_days >= 0 AND "
            "approval_sla_red_business_days > approval_sla_yellow_business_days",
            name="approval_sla_ordered",
        ),
        CheckConstraint(
            "pace_gap_yellow_pp >= 0 AND pace_gap_red_pp > pace_gap_yellow_pp",
            name="pace_gap_ordered",
        ),
        CheckConstraint(
            "delay_yellow_days >= 0 AND delay_red_days >= delay_yellow_days",
            name="delay_ordered",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    scope_type: Mapped[str] = mapped_column(String(16))
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    no_movement_yellow_days: Mapped[int] = mapped_column(Integer, default=7, server_default="7")
    no_movement_red_days: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    approval_sla_yellow_business_days: Mapped[int] = mapped_column(
        Integer, default=2, server_default="2"
    )
    approval_sla_red_business_days: Mapped[int] = mapped_column(
        Integer, default=5, server_default="5"
    )
    pace_gap_yellow_pp: Mapped[Decimal] = mapped_column(
        Numeric(5, 2, asdecimal=True), default=Decimal("10.00"), server_default="10.00"
    )
    pace_gap_red_pp: Mapped[Decimal] = mapped_column(
        Numeric(5, 2, asdecimal=True), default=Decimal("25.00"), server_default="25.00"
    )
    delay_yellow_days: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    delay_red_days: Mapped[int] = mapped_column(Integer, default=5, server_default="5")


Index(
    "uq_reporting_thresholds_system",
    ReportingThreshold.scope_type,
    unique=True,
    postgresql_where=text("scope_type = 'SYSTEM'"),
)
Index(
    "uq_reporting_thresholds_project",
    ReportingThreshold.project_id,
    unique=True,
    postgresql_where=text("scope_type = 'PROJECT'"),
)

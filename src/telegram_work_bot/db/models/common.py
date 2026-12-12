"""Common SQLAlchemy column mixins and PostgreSQL data types."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Integer, Numeric, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

QUANTITY = Numeric(20, 6, asdecimal=True)
UNIT_PRICE = Numeric(20, 4, asdecimal=True)
MONEY = Numeric(20, 2, asdecimal=True)
LABOR_HOURS = Numeric(14, 2, asdecimal=True)


class UUIDPrimaryKeyMixin:
    """UUIDv4 identity with both database and application generation paths."""

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )


class TimestampMixin:
    """Timezone-aware creation and modification timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


class ArchiveMixin:
    """Soft-archive marker used instead of business-level DELETE."""

    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LockVersionMixin:
    """Optimistic concurrency token for mutable aggregate roots."""

    lock_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )

    @staticmethod
    def lock_version_constraint(name: str) -> CheckConstraint:
        return CheckConstraint("lock_version >= 1", name=name)


DecimalValue = Decimal

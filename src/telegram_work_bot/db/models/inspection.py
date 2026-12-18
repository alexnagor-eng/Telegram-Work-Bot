"""Immutable inspection requirements and action journal."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope, object_scope


class InspectionProfile(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "inspection_profiles"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "project_id", "object_id"),
        UniqueConstraint("lot_id", "version"),
        UniqueConstraint("object_id", "command_key"),
        CheckConstraint("version > 0", name="version_positive"),
    )
    lot_id: Mapped[UUID] = mapped_column()
    version: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    requirements: Mapped[dict[str, object]] = mapped_column(JSONB)


class InspectionRecord(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "inspection_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["profile_id", "project_id", "object_id"],
            [
                "inspection_profiles.id",
                "inspection_profiles.project_id",
                "inspection_profiles.object_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["subject_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_slice_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["predecessor_id", "lot_id"],
            ["inspection_records.id", "inspection_records.lot_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "lot_id"),
        UniqueConstraint("result_event_id"),
        UniqueConstraint("object_id", "kind", "command_key"),
        CheckConstraint(
            "kind IN ('assign', 'documents', 'customer', 'decide', 'resolve')",
            name="kind_allowed",
        ),
        CheckConstraint(
            "(kind = 'decide') = (result_event_id IS NOT NULL AND result_slice_id IS NOT NULL) "
            "AND (result_event_id IS NULL) = (result_slice_id IS NULL)",
            name="decision_result",
        ),
    )
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    lot_id: Mapped[UUID] = mapped_column(index=True)
    profile_id: Mapped[UUID | None] = mapped_column()
    subject_id: Mapped[UUID | None] = mapped_column()
    predecessor_id: Mapped[UUID | None] = mapped_column()
    result_slice_id: Mapped[UUID | None] = mapped_column()
    result_event_id: Mapped[UUID | None] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    command_key: Mapped[UUID] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)

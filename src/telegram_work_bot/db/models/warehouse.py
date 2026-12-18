"""Immutable warehouse custody commands and handover history."""

from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope


class WarehouseRecord(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "warehouse_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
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
            ["event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["related_id", "lot_id"],
            ["warehouse_records.id", "warehouse_records.lot_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "lot_id"),
        UniqueConstraint("event_id"),
        UniqueConstraint("object_id", "kind", "command_key"),
        CheckConstraint(
            "kind IN ('move','issue','return','supplier_return','ack','dispute','resolve',"
            "'propose_correction','approve_correction')",
            name="kind_allowed",
        ),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="digest_sha256"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
    )
    lot_id: Mapped[UUID] = mapped_column(index=True)
    subject_id: Mapped[UUID] = mapped_column()
    event_id: Mapped[UUID | None] = mapped_column()
    result_slice_id: Mapped[UUID | None] = mapped_column()
    related_id: Mapped[UUID | None] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(32))
    command_key: Mapped[UUID] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)


Index(
    "uq_warehouse_record_single_followup",
    WarehouseRecord.kind,
    WarehouseRecord.related_id,
    unique=True,
    postgresql_where=text("kind IN ('ack','dispute','resolve','approve_correction')"),
)

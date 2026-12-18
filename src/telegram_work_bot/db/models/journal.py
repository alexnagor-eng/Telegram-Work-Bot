"""Append-only inspection journal versions and reproducible export artifacts."""

from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope, object_scope


class JournalRevision(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "inspection_journal_revisions"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["inspection_id", "lot_id"],
            ["inspection_records.id", "inspection_records.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("entry_id", "version"),
        UniqueConstraint("object_id", "sequence"),
        UniqueConstraint("object_id", "operation", "command_key"),
        CheckConstraint(
            "version > 0 AND sequence > 0 AND (number IS NULL OR number > 0)", name="version_number"
        ),
        CheckConstraint(
            "status IN ('DRAFT','PENDING_APPROVAL','APPROVED','REJECTED','CANCELLED','ANNULLED')",
            name="status_allowed",
        ),
        CheckConstraint("jsonb_typeof(document) = 'object'", name="document_object"),
    )
    entry_id: Mapped[UUID] = mapped_column(index=True)
    inspection_id: Mapped[UUID] = mapped_column(index=True)
    lot_id: Mapped[UUID] = mapped_column()
    version: Mapped[int] = mapped_column(Integer)
    sequence: Mapped[int] = mapped_column(BigInteger)
    number: Mapped[int | None] = mapped_column(Integer)
    profile: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))
    operation: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    document: Mapped[dict[str, object]] = mapped_column(JSONB)


class JournalExport(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "inspection_journal_exports"
    __table_args__ = (
        object_scope(),
        CheckConstraint("format IN ('xlsx', 'pdf')", name="format_allowed"),
    )
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    profile: Mapped[str] = mapped_column(String(32))
    format: Mapped[str] = mapped_column(String(4))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    manifest: Mapped[dict[str, object]] = mapped_column(JSONB)

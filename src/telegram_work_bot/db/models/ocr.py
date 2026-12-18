"""Scoped document queue, immutable original bytes and documentary revisions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope, object_scope


class OcrDocument(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_ocr_documents"
    __table_args__ = (
        object_scope(),
        UniqueConstraint("id", "sha256"),
        UniqueConstraint(
            "object_id",
            "contractor_id",
            "sha256",
            name="uq_material_ocr_scoped_content",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="content_hash"),
        CheckConstraint("format IN ('pdf','xlsx','xls','jpg','png')", name="format"),
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','REVIEW_REQUIRED','FAILED','CANCELLED','COMPLETED')",
            name="status",
        ),
        CheckConstraint(
            "(status = 'PROCESSING' AND claim_token IS NOT NULL AND lease_until IS NOT NULL) "
            "OR (status <> 'PROCESSING' AND claim_token IS NULL AND lease_until IS NULL)",
            name="lease",
        ),
        CheckConstraint("attempts BETWEEN 0 AND 3 AND version >= 0", name="counters"),
        Index("ix_material_ocr_queue", "status", "available_at", "lease_until"),
    )

    contractor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    sha256: Mapped[str] = mapped_column(String(64))
    format: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(20), server_default="PENDING")
    attempts: Mapped[int] = mapped_column(server_default="0")
    version: Mapped[int] = mapped_column(server_default="0")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(String(32))


class OcrOriginal(Base):
    __tablename__ = "material_ocr_originals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "sha256"],
            ["material_ocr_documents.id", "material_ocr_documents.sha256"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("octet_length(content) BETWEEN 1 AND 25165824", name="size"),
        CheckConstraint("encode(sha256(content), 'hex') = sha256", name="integrity"),
    )

    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class OcrSubmission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_ocr_submissions"
    __table_args__ = (UniqueConstraint("actor_id", "command_key"),)

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("material_ocr_documents.id", ondelete="RESTRICT"), index=True
    )
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()


class OcrRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_ocr_revisions"
    __table_args__ = (
        UniqueConstraint("document_id", "version"),
        UniqueConstraint("document_id", "command_key"),
        CheckConstraint(
            "(kind = 'EXTRACTED' AND version = 1 AND actor_id IS NULL AND command_key IS NULL) "
            "OR (kind IN ('CORRECTED','CONFIRMED') AND version > 1 "
            "AND actor_id IS NOT NULL AND command_key IS NOT NULL)",
            name="kind_version",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload"),
    )

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("material_ocr_documents.id", ondelete="RESTRICT")
    )
    version: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(12))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID | None] = mapped_column()
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, deferred=True)

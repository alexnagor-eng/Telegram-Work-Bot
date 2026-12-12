"""Durable Excel fact-import batches."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import LockVersionMixin, TimestampMixin, UUIDPrimaryKeyMixin


class FactImportBatch(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "fact_import_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'VALIDATED', 'IMPORTED', 'CANCELLED', 'FAILED')",
            name="status_allowed",
        ),
        CheckConstraint("row_count >= 0", name="row_count_nonnegative"),
        CheckConstraint("jsonb_typeof(commands) = 'array'", name="commands_array"),
        CheckConstraint("jsonb_typeof(summary) = 'object'", name="summary_object"),
        UniqueConstraint("author_id", "file_sha256", name="uq_fact_import_author_file"),
        UniqueConstraint("id", "author_id", name="uq_fact_import_id_author"),
        CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="file_sha256_hex"),
    )

    author_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    file_sha256: Mapped[str] = mapped_column(String(64))
    template_version: Mapped[str] = mapped_column(String(64))
    original_filename: Mapped[str] = mapped_column(String(500))
    file_content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    commands: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    summary: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    confirmation_nonce: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, unique=True
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(128))

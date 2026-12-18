"""Append-only physical custody of document originals."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class DocumentHandover(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_document_handovers"
    __table_args__ = (
        UniqueConstraint("document_id", "version"),
        UniqueConstraint("document_id", "command_key"),
        CheckConstraint("version > 0 AND kind IN ('OFFERED','ACKNOWLEDGED')", name="kind_version"),
    )
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("material_ocr_documents.id", ondelete="RESTRICT")
    )
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recipient_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID]
    version: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(String(1000))

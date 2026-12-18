"""Private confirmations and scoped Telegram intake."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope, object_scope


class MaterialsChat(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "materials_telegram_chats"
    __table_args__ = (
        object_scope(),
        UniqueConstraint("chat_id"),
        CheckConstraint(
            "chat_id < 0 AND version > 0 AND (thread_id IS NULL OR thread_id > 0)",
            name="group_binding",
        ),
        CheckConstraint(
            "NOT active OR (approved_by_id IS NOT NULL AND length(trim(approval_reference)) > 0 "
            "AND approval_reference IS NOT NULL)",
            name="explicit_approval",
        ),
        CheckConstraint("NOT publish OR minimum_interval BETWEEN 60 AND 86400", name="rate_limit"),
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    thread_id: Mapped[int | None] = mapped_column(BigInteger)
    approved_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approval_reference: Mapped[str | None] = mapped_column(String(160))
    active: Mapped[bool] = mapped_column(Boolean, server_default="false")
    stage: Mapped[bool] = mapped_column(Boolean, server_default="false")
    publish: Mapped[bool] = mapped_column(Boolean, server_default="false")
    version: Mapped[int] = mapped_column(server_default="1")
    minimum_interval: Mapped[int] = mapped_column(server_default="60")


class MaterialsTelegramAction(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "materials_telegram_actions"
    __table_args__ = (object_scope(), UniqueConstraint("chat_id", "message_id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(BigInteger)
    contractor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    location_id: Mapped[UUID | None]
    section_id: Mapped[UUID | None]
    system_id: Mapped[UUID | None]
    target_id: Mapped[UUID | None]
    operation: Mapped[str] = mapped_column(String(32))
    version_stamp: Mapped[str | None] = mapped_column(String(96))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed: Mapped[bool] = mapped_column(Boolean, server_default="false")
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MaterialsTelegramEvidence(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "materials_telegram_evidence"
    __table_args__ = (object_scope(), UniqueConstraint("chat_id", "message_id"))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    binding_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("materials_telegram_chats.id", ondelete="RESTRICT")
    )
    document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("material_ocr_documents.id", ondelete="RESTRICT")
    )
    shipment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("material_shipments.id", ondelete="RESTRICT")
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[dict[str, object]] = mapped_column(JSONB)

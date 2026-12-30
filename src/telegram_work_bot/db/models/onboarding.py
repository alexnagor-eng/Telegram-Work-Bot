"""Application requests use a distinct identity boundary from active users."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class AccessRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "access_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('UNVERIFIED','PENDING','APPROVED','REJECTED')",
            name="status_allowed",
        ),
        CheckConstraint(
            "(status = 'UNVERIFIED' AND telegram_id IS NULL AND claim_hash IS NOT NULL)"
            " OR (status <> 'UNVERIFIED' AND telegram_id IS NOT NULL AND claim_hash IS NULL)",
            name="claim_state",
        ),
        CheckConstraint(
            "(status = 'APPROVED') = (approved_user_id IS NOT NULL)",
            name="approval_state",
        ),
        CheckConstraint(
            "(activation_hash IS NULL) = (activation_expires_at IS NULL)",
            name="activation_state",
        ),
        CheckConstraint("telegram_id IS NULL OR telegram_id > 0", name="telegram_positive"),
    )

    full_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(320))
    organization: Mapped[str] = mapped_column(String(255))
    project_requested: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    ip_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="UNVERIFIED")
    claim_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    claim_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    telegram_id: Mapped[int | None] = mapped_column(BigInteger)
    approved_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), unique=True
    )
    decided_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activation_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    activation_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_access_requests_telegram_active",
    AccessRequest.telegram_id,
    unique=True,
    postgresql_where=AccessRequest.status.in_(["PENDING", "APPROVED"]),
)

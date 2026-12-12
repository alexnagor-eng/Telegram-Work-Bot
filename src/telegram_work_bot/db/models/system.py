"""Notifications, user delivery settings, audit records, and backup jobs."""

from __future__ import annotations

from datetime import datetime, time
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import (
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "category IN ('OPERATIONAL', 'CONTROL', 'MANAGEMENT', 'SYSTEM')",
            name="category_allowed",
        ),
        CheckConstraint("channel IN ('TELEGRAM', 'WEB', 'EMAIL')", name="channel_allowed"),
        CheckConstraint(
            "status IN ('PENDING', 'CLAIMED', 'DELIVERED', 'RETRY_WAIT', 'FAILED_TERMINAL', "
            "'OBSOLETE', 'SENT', 'FAILED', 'READ', 'ACKNOWLEDGED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    recipient_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    category: Mapped[str] = mapped_column(String(32))
    event_type: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(16), default="TELEGRAM", server_default="TELEGRAM")
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    related_entity_type: Mapped[str | None] = mapped_column(String(64))
    related_entity_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    dedupe_key: Mapped[str | None] = mapped_column(String(255))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[str | None] = mapped_column(String(128))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_category: Mapped[str | None] = mapped_column(String(32))
    failure_message: Mapped[str | None] = mapped_column(String(500))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_event_key: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_notifications_dedupe_key_not_null",
    Notification.dedupe_key,
    unique=True,
    postgresql_where=Notification.dedupe_key.is_not(None),
)
Index(
    "ix_notifications_delivery_due",
    Notification.status,
    Notification.next_attempt_at,
    Notification.lease_until,
)
Index(
    "uq_notifications_source_event_recipient",
    Notification.source_event_key,
    Notification.recipient_user_id,
    unique=True,
    postgresql_where=Notification.source_event_key.is_not(None),
)
Index(
    "ix_notifications_recipient_status_scheduled",
    Notification.recipient_user_id,
    Notification.status,
    Notification.scheduled_at,
)


class NotificationSetting(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "notification_settings"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "project_id",
            "category",
            "event_type",
            "channel",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "category IN ('OPERATIONAL', 'CONTROL', 'MANAGEMENT', 'SYSTEM')",
            name="category_allowed",
        ),
        CheckConstraint("channel IN ('TELEGRAM', 'WEB', 'EMAIL')", name="channel_allowed"),
        CheckConstraint(
            "digest_mode IN ('IMMEDIATE', 'DAILY', 'WEEKLY', 'DISABLED')",
            name="digest_mode_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    category: Mapped[str] = mapped_column(String(32))
    event_type: Mapped[str] = mapped_column(String(64), default="*", server_default="*")
    channel: Mapped[str] = mapped_column(String(16), default="TELEGRAM", server_default="TELEGRAM")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    digest_mode: Mapped[str] = mapped_column(
        String(16), default="IMMEDIATE", server_default="IMMEDIATE"
    )
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    quiet_from: Mapped[time | None] = mapped_column(Time(timezone=False))
    quiet_until: Mapped[time | None] = mapped_column(Time(timezone=False))
    config: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )


class AuditLog(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "audit_log"

    actor_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(128))
    entity_type: Mapped[str] = mapped_column(String(128))
    entity_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    request_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, server_default=text("gen_random_uuid()")
    )
    correlation_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    before_data: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    after_data: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    details: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(1000))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


Index("ix_audit_log_entity_time", AuditLog.entity_type, AuditLog.entity_id, AuditLog.occurred_at)
Index("ix_audit_log_actor_time", AuditLog.actor_user_id, AuditLog.occurred_at)
Index(
    "ix_audit_log_login_subject_time",
    text("(details ->> 'subject_hash')"),
    AuditLog.occurred_at,
    postgresql_where=AuditLog.action == "LOGIN_FAILURE",
)
Index(
    "ix_audit_log_login_ip_time",
    AuditLog.ip_address,
    AuditLog.occurred_at,
    postgresql_where=AuditLog.action == "LOGIN_FAILURE",
)


class Backup(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "backups"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('FULL', 'DATABASE', 'FILES', 'PRE_RESTORE')", name="kind_allowed"
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'RESTORE_TESTED', 'EXPIRED')",
            name="status_allowed",
        ),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="size_nonnegative"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    requested_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    storage_key: Mapped[str | None] = mapped_column(String(1000), unique=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    alembic_revision: Mapped[str | None] = mapped_column(String(64))
    manifest: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restore_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retain_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_summary: Mapped[str | None] = mapped_column(Text)

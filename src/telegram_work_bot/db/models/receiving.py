"""Canonical count identities, immutable receipt revisions and verified conversions."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import ObjectScope, object_scope


class ReceiptIntakeIdentity(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "receipt_intake_identities"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["id", "object_id"],
            ["material_intakes.id", "material_intakes.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "project_id", "object_id"),
        UniqueConstraint("project_id", "object_id", "supplier_id", "handover_key"),
        UniqueConstraint(
            "project_id",
            "object_id",
            "supplier_id",
            "evidence_key",
            name="uq_receipt_intake_evidence",
        ),
        CheckConstraint("btrim(handover_key) <> ''", name="handover_key_nonempty"),
    )
    supplier_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"))
    handover_key: Mapped[str] = mapped_column(Text)
    evidence_key: Mapped[str] = mapped_column(String(500))
    handover_reference: Mapped[str] = mapped_column(String(255))
    handover_evidence: Mapped[str] = mapped_column(String(500))


class ReceiptDraftVersion(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "receipt_draft_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["intake_id", "project_id", "object_id"],
            [
                "receipt_intake_identities.id",
                "receipt_intake_identities.project_id",
                "receipt_intake_identities.object_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "intake_id", "project_id", "object_id"),
        UniqueConstraint("id", "project_id", "object_id"),
        UniqueConstraint("intake_id", "version"),
        UniqueConstraint("project_id", "object_id", "operation", "command_key"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("operation IN ('RESERVE', 'REVISE')", name="operation_allowed"),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="digest_sha256"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
    )
    intake_id: Mapped[UUID] = mapped_column()
    version: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    operation: Mapped[str] = mapped_column(String(16))
    command_key: Mapped[UUID] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    document_keys: Mapped[list[str]] = mapped_column(ARRAY(Text))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)


class ReceiptExceptionApproval(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "receipt_exception_approvals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["draft_version_id", "project_id", "object_id"],
            [
                "receipt_draft_versions.id",
                "receipt_draft_versions.project_id",
                "receipt_draft_versions.object_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("draft_version_id"),
        UniqueConstraint("project_id", "object_id", "command_key"),
        CheckConstraint("coverage_digest ~ '^[0-9a-f]{64}$'", name="coverage_sha256"),
        CheckConstraint("btrim(reason) <> '' AND btrim(evidence) <> ''", name="provenance_present"),
    )
    draft_version_id: Mapped[UUID] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()
    requires_object_scope: Mapped[bool] = mapped_column(Boolean)
    coverage_digest: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(1000))
    evidence: Mapped[str] = mapped_column(String(500))


class MaterialConversionVersion(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_conversion_versions"
    __table_args__ = (
        object_scope(),
        UniqueConstraint("object_id", "material_id", "source_unit_id", "version"),
        UniqueConstraint("project_id", "object_id", "command_key"),
        CheckConstraint("version > 0 AND numerator > 0 AND denominator > 0", name="ratio_positive"),
        CheckConstraint("btrim(evidence) <> ''", name="evidence_present"),
    )
    material_id: Mapped[UUID] = mapped_column(ForeignKey("materials.id", ondelete="RESTRICT"))
    source_unit_id: Mapped[UUID] = mapped_column(ForeignKey("units.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer)
    numerator: Mapped[int] = mapped_column(BigInteger)
    denominator: Mapped[int] = mapped_column(BigInteger)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()
    evidence: Mapped[str] = mapped_column(String(500))

"""Source documents, immutable versions, rows, mappings, and import jobs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import (
    MONEY,
    QUANTITY,
    UNIT_PRICE,
    ArchiveMixin,
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class SourceDocument(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "source_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("object_id", "document_code"),
        UniqueConstraint("id", "project_id", "object_id"),
        CheckConstraint("kind IN ('VOR', 'ESTIMATE', 'OTHER')", name="kind_allowed"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    document_code: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(32))
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


class DocumentVersion(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["based_on_version_id", "source_document_id"],
            ["document_versions.id", "document_versions.source_document_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("source_document_id", "version_number"),
        UniqueConstraint("source_document_id", "sha256"),
        UniqueConstraint("id", "source_document_id"),
        CheckConstraint("version_number > 0", name="version_number_positive"),
        CheckConstraint("file_size >= 0", name="file_size_nonnegative"),
        CheckConstraint("char_length(sha256) = 64", name="sha256_length"),
        CheckConstraint(
            "status IN ('UPLOADED', 'VALIDATED', 'IMPORTED', 'FAILED')",
            name="status_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    source_document_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_documents.id", ondelete="RESTRICT")
    )
    based_on_version_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    version_number: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str] = mapped_column(String(500))
    storage_key: Mapped[str] = mapped_column(String(1000), unique=True)
    sha256: Mapped[str] = mapped_column(String(64))
    file_size: Mapped[int] = mapped_column(Integer)
    uploaded_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(32), default="UPLOADED", server_default="UPLOADED")
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_document_versions_current",
    DocumentVersion.source_document_id,
    unique=True,
    postgresql_where=DocumentVersion.is_current.is_(True),
)


class SourceRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "source_rows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["system_id", "section_id"],
            ["systems.id", "systems.section_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("document_version_id", "sheet_name", "excel_row_number"),
        UniqueConstraint("id", "document_version_id"),
        CheckConstraint("excel_row_number > 0", name="excel_row_number_positive"),
        CheckConstraint("planned_quantity >= 0", name="planned_quantity_nonnegative"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_nonnegative"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount_nonnegative"),
        CheckConstraint(
            "system_id IS NULL OR section_id IS NOT NULL", name="system_requires_section"
        ),
        CheckConstraint(
            "change_type IN ('NEW', 'UNCHANGED', 'REMOVED', 'NAME_CHANGED', "
            "'VOLUME_CHANGED', 'UNIT_CHANGED', 'PRICE_CHANGED', 'COST_CHANGED', "
            "'MANUAL_MATCH_REQUIRED')",
            name="change_type_allowed",
        ),
        CheckConstraint("match_method IN ('NONE', 'AUTO', 'MANUAL')", name="match_method_allowed"),
        CheckConstraint("jsonb_typeof(raw_payload) = 'object'", name="raw_payload_object"),
    )

    document_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="RESTRICT"), index=True
    )
    previous_source_row_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_rows.id", ondelete="RESTRICT"), index=True
    )
    sheet_name: Mapped[str] = mapped_column(String(255))
    excel_row_number: Mapped[int] = mapped_column(Integer)
    external_code: Mapped[str | None] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(1000))
    characteristic: Mapped[str | None] = mapped_column(Text)
    raw_section: Mapped[str | None] = mapped_column(String(500))
    raw_system: Mapped[str | None] = mapped_column(String(500))
    raw_location: Mapped[str | None] = mapped_column(String(500))
    raw_unit: Mapped[str | None] = mapped_column(String(128))
    section_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sections.id", ondelete="RESTRICT")
    )
    system_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    unit_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT")
    )
    planned_quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal | None] = mapped_column(UNIT_PRICE)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    raw_payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    row_hash: Mapped[str] = mapped_column(String(64))
    change_type: Mapped[str] = mapped_column(String(32), default="NEW", server_default="NEW")
    match_method: Mapped[str] = mapped_column(String(16), default="NONE", server_default="NONE")
    is_excluded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


Index(
    "ix_source_rows_version_external_code", SourceRow.document_version_id, SourceRow.external_code
)


class ImportMapping(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "import_mappings"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        CheckConstraint("document_kind IN ('VOR', 'ESTIMATE', 'OTHER')", name="kind_allowed"),
        CheckConstraint("header_row > 0", name="header_row_positive"),
        CheckConstraint("jsonb_typeof(column_mapping) = 'object'", name="column_mapping_object"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    document_kind: Mapped[str] = mapped_column(String(32))
    sheet_name: Mapped[str | None] = mapped_column(String(255))
    header_row: Mapped[int] = mapped_column(Integer)
    column_mapping: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


class ImportJob(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'PREVIEW_READY', 'AWAITING_CONFIRMATION', "
            "'COMPLETED', 'FAILED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint(
            "total_rows >= 0 AND processed_rows >= 0 AND imported_rows >= 0 AND "
            "error_rows >= 0 AND excluded_rows >= 0",
            name="counters_nonnegative",
        ),
        CheckConstraint("processed_rows <= total_rows", name="processed_not_over_total"),
        CheckConstraint(
            "imported_rows + error_rows + excluded_rows <= processed_rows",
            name="outcomes_not_over_processed",
        ),
        CheckConstraint(
            "jsonb_typeof(mapping_snapshot) = 'object'", name="mapping_snapshot_object"
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    document_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="RESTRICT"), index=True
    )
    mapping_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("import_mappings.id", ondelete="RESTRICT")
    )
    initiated_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    confirmed_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    idempotency_key: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, server_default=text("gen_random_uuid()"), unique=True
    )
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    mapping_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    total_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    processed_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    imported_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    excluded_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_summary: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error_report_storage_key: Mapped[str | None] = mapped_column(String(1000))


Index(
    "uq_import_jobs_completed_version",
    ImportJob.document_version_id,
    unique=True,
    postgresql_where=ImportJob.status == "COMPLETED",
)

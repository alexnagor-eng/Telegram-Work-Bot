"""Production registry, work reports, corrections, and approval records."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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
    LABOR_HOURS,
    MONEY,
    QUANTITY,
    UNIT_PRICE,
    ArchiveMixin,
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class WorkItem(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "work_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["section_id", "project_id"],
            ["sections.id", "sections.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["system_id", "section_id"],
            ["systems.id", "systems.section_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("project_id", "registry_code"),
        UniqueConstraint("id", "project_id", "object_id"),
        CheckConstraint("kind IN ('IMPORTED', 'MANUAL')", name="kind_allowed"),
        CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'CLOSED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint(
            "(status IN ('CLOSED', 'CANCELLED')) = (archived_at IS NOT NULL)",
            name="terminal_archive_consistent",
        ),
        CheckConstraint(
            "planned_end_date IS NULL OR planned_start_date IS NULL OR "
            "planned_end_date >= planned_start_date",
            name="planned_date_interval",
        ),
        CheckConstraint(
            "(plan_resolution_status = 'PLAN_RESOLVED' AND planned_quantity IS NOT NULL "
            "AND planned_quantity >= 0) OR "
            "(plan_resolution_status = 'PLAN_REVIEW_REQUIRED' AND planned_quantity IS NULL)",
            name="plan_resolution_consistent",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    location_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    section_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    system_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    unit_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT")
    )
    contractor_organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    registry_code: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(1000))
    characteristic: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="IMPORTED", server_default="IMPORTED")
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", server_default="DRAFT")
    planned_start_date: Mapped[date | None] = mapped_column(Date)
    planned_end_date: Mapped[date | None] = mapped_column(Date)
    planned_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    plan_resolution_status: Mapped[str] = mapped_column(
        String(32), default="PLAN_REVIEW_REQUIRED", server_default="PLAN_REVIEW_REQUIRED"
    )
    responsible_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    photo_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


Index("ix_work_items_location_status", WorkItem.location_id, WorkItem.status)
Index("ix_work_items_object_location", WorkItem.object_id, WorkItem.location_id)
Index("ix_work_items_section_system", WorkItem.section_id, WorkItem.system_id)


class WorkItemAllocation(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "work_item_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["work_item_id", "project_id", "object_id"],
            ["work_items.id", "work_items.project_id", "work_items.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_document_id", "project_id", "object_id"],
            ["source_documents.id", "source_documents.project_id", "source_documents.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "source_document_id"],
            ["document_versions.id", "document_versions.source_document_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_row_id", "document_version_id"],
            ["source_rows.id", "source_rows.document_version_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("allocated_quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_nonnegative"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount_nonnegative"),
        CheckConstraint(
            "superseded_at IS NULL OR superseded_at > valid_from", name="valid_interval"
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint(
            "(source_row_id IS NULL AND document_version_id IS NULL AND "
            "source_document_id IS NULL) OR (source_row_id IS NOT NULL AND "
            "document_version_id IS NOT NULL AND source_document_id IS NOT NULL)",
            name="source_version_consistent",
        ),
        CheckConstraint(
            "NOT (creation_line_id IS NOT NULL AND reconciliation_line_id IS NOT NULL)",
            name="single_operation_line",
        ),
        UniqueConstraint("id", "work_item_id", "source_row_id"),
        UniqueConstraint("supersedes_allocation_id"),
    )

    work_item_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_items.id", ondelete="RESTRICT"), index=True
    )
    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    source_document_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    document_version_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    source_row_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_rows.id", ondelete="RESTRICT"), index=True
    )
    supersedes_allocation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_item_allocations.id", ondelete="RESTRICT")
    )
    allocated_quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    unit_price: Mapped[Decimal | None] = mapped_column(UNIT_PRICE)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    creation_line_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "work_item_creation_lines.id",
            name="fk_wia_creation_line",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        index=True,
    )
    reconciliation_line_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "work_item_reconciliation_lines.id",
            name="fk_wia_reconciliation_line",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        index=True,
    )


Index(
    "uq_work_item_allocations_active_source_item",
    WorkItemAllocation.source_row_id,
    WorkItemAllocation.work_item_id,
    unique=True,
    postgresql_where=(WorkItemAllocation.source_row_id.is_not(None))
    & (WorkItemAllocation.superseded_at.is_(None)),
)
Index(
    "uq_work_item_allocations_active_manual_item",
    WorkItemAllocation.work_item_id,
    unique=True,
    postgresql_where=(WorkItemAllocation.source_row_id.is_(None))
    & (WorkItemAllocation.superseded_at.is_(None)),
)


class WorkReport(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "work_reports"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "confirmed_quantity IS NULL OR confirmed_quantity > 0",
            name="confirmed_quantity_positive",
        ),
        CheckConstraint("crew_size IS NULL OR crew_size > 0", name="crew_size_positive"),
        CheckConstraint("labor_hours IS NULL OR labor_hours >= 0", name="labor_hours_nonnegative"),
        CheckConstraint("overplan_quantity >= 0", name="overplan_quantity_nonnegative"),
        CheckConstraint(
            "crew_name IS NULL OR (btrim(crew_name) <> '' AND char_length(crew_name) <= 200)",
            name="crew_name_valid",
        ),
        CheckConstraint(
            "request_fingerprint IS NULL OR request_fingerprint ~ '^[0-9a-f]{64}$'",
            name="request_fingerprint_valid",
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'UNDER_REVIEW', 'REVISION_REQUIRED', "
            "'OVERPLAN_REVIEW', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint("source IN ('UNKNOWN', 'TELEGRAM', 'WEB', 'EXCEL')", name="source_allowed"),
        CheckConstraint(
            "((source <> 'EXCEL' AND import_batch_id IS NULL AND import_row_number IS NULL) OR "
            "(source = 'EXCEL' AND import_batch_id IS NOT NULL AND "
            "import_row_number IS NOT NULL AND import_row_number >= 2))",
            name="import_source_consistent",
        ),
        UniqueConstraint("import_batch_id", "import_row_number", name="uq_work_report_import_row"),
        ForeignKeyConstraint(
            ["import_batch_id", "author_id"],
            ["fact_import_batches.id", "fact_import_batches.author_id"],
            name="fk_work_report_import_author",
            ondelete="RESTRICT",
        ),
    )

    allocation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_item_allocations.id", ondelete="RESTRICT")
    )
    performed_on: Mapped[date] = mapped_column(Date)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    confirmed_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    crew_size: Mapped[int | None] = mapped_column(Integer)
    crew_name: Mapped[str | None] = mapped_column(String(200))
    labor_hours: Mapped[Decimal | None] = mapped_column(LABOR_HOURS)
    contractor_organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    author_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", server_default="DRAFT")
    source: Mapped[str] = mapped_column(String(16), default="UNKNOWN", server_default="UNKNOWN")
    import_batch_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    import_row_number: Mapped[int | None] = mapped_column(Integer)
    idempotency_key: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, server_default=text("gen_random_uuid()"), unique=True
    )
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(Text)
    control_flags: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    is_overplan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    overplan_quantity: Mapped[Decimal] = mapped_column(
        QUANTITY, default=Decimal("0"), server_default="0"
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index("ix_work_reports_allocation_date", WorkReport.allocation_id, WorkReport.performed_on)
Index("ix_work_reports_status_date", WorkReport.status, WorkReport.performed_on)
Index(
    "ix_work_reports_author_status_updated",
    WorkReport.author_id,
    WorkReport.status,
    WorkReport.updated_at,
)


class WorkReportPhoto(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "work_report_photos"
    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_valid"),
        CheckConstraint("size_bytes IS NULL OR size_bytes > 0", name="size_positive"),
        CheckConstraint("width IS NULL OR width > 0", name="width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="height_positive"),
        CheckConstraint(
            "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="content_type_allowed",
        ),
        CheckConstraint(
            "(content_type IS NULL AND size_bytes IS NULL AND width IS NULL AND height IS NULL) OR "
            "(content_type IS NOT NULL AND size_bytes IS NOT NULL "
            "AND width IS NOT NULL AND height IS NOT NULL)",
            name="metadata_complete",
        ),
        CheckConstraint(
            "(removed_at IS NULL) = (removed_by_id IS NULL)", name="removal_consistent"
        ),
        UniqueConstraint("idempotency_key"),
    )

    work_report_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_reports.id", ondelete="RESTRICT"), index=True
    )
    uploaded_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    storage_key: Mapped[str] = mapped_column(String(1000), unique=True)
    telegram_file_id: Mapped[str | None] = mapped_column(String(512))
    telegram_file_unique_id: Mapped[str | None] = mapped_column(String(512))
    idempotency_key: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    content_type: Mapped[str | None] = mapped_column(String(32))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    caption: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


Index(
    "ix_work_report_photos_active",
    WorkReportPhoto.work_report_id,
    WorkReportPhoto.created_at,
    postgresql_where=WorkReportPhoto.removed_at.is_(None),
)


class WorkReportComment(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "work_report_comments"
    __table_args__ = (
        CheckConstraint("btrim(body) <> ''", name="body_not_blank"),
        CheckConstraint(
            "kind IN ('GENERAL', 'REVISION', 'REJECTION', 'PARTIAL', 'OVERPLAN', 'CORRECTION')",
            name="kind_allowed",
        ),
    )

    work_report_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_reports.id", ondelete="RESTRICT"), index=True
    )
    author_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(32), default="GENERAL", server_default="GENERAL")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


class WorkReportStatusHistory(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "work_report_status_history"
    __table_args__ = (
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('DRAFT', 'SUBMITTED', 'UNDER_REVIEW', "
            "'REVISION_REQUIRED', 'OVERPLAN_REVIEW', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="from_status_allowed",
        ),
        CheckConstraint(
            "to_status IN ('DRAFT', 'SUBMITTED', 'UNDER_REVIEW', 'REVISION_REQUIRED', "
            "'OVERPLAN_REVIEW', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="to_status_allowed",
        ),
        CheckConstraint(
            "request_fingerprint IS NULL OR request_fingerprint ~ '^[0-9a-f]{64}$'",
            name="request_fingerprint_valid",
        ),
    )

    work_report_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_reports.id", ondelete="RESTRICT")
    )
    actor_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    comment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_report_comments.id", ondelete="RESTRICT")
    )
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    event_key: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, server_default=text("gen_random_uuid()"), unique=True
    )
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


Index(
    "ix_work_report_status_history_report_time",
    WorkReportStatusHistory.work_report_id,
    WorkReportStatusHistory.occurred_at,
)


class ApprovalRouteTemplate(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "approval_route_templates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "version_number"),
        CheckConstraint("route_kind IN ('NORMAL', 'OVERPLAN', 'CORRECTION')", name="kind_allowed"),
        CheckConstraint("version_number > 0", name="version_positive"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    object_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    route_kind: Mapped[str] = mapped_column(String(32))
    version_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


Index(
    "uq_approval_route_templates_active_project",
    ApprovalRouteTemplate.project_id,
    ApprovalRouteTemplate.route_kind,
    unique=True,
    postgresql_where=(ApprovalRouteTemplate.object_id.is_(None))
    & ApprovalRouteTemplate.is_active.is_(True),
)
Index(
    "uq_approval_route_templates_active_object",
    ApprovalRouteTemplate.project_id,
    ApprovalRouteTemplate.object_id,
    ApprovalRouteTemplate.route_kind,
    unique=True,
    postgresql_where=(ApprovalRouteTemplate.object_id.is_not(None))
    & ApprovalRouteTemplate.is_active.is_(True),
)
Index(
    "uq_approval_route_templates_project_version",
    ApprovalRouteTemplate.project_id,
    ApprovalRouteTemplate.route_kind,
    ApprovalRouteTemplate.version_number,
    unique=True,
    postgresql_where=ApprovalRouteTemplate.object_id.is_(None),
)
Index(
    "uq_approval_route_templates_object_version",
    ApprovalRouteTemplate.project_id,
    ApprovalRouteTemplate.object_id,
    ApprovalRouteTemplate.route_kind,
    ApprovalRouteTemplate.version_number,
    unique=True,
    postgresql_where=ApprovalRouteTemplate.object_id.is_not(None),
)


class ApprovalRouteTemplateStep(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "approval_route_template_steps"
    __table_args__ = (
        UniqueConstraint("template_id", "step_order"),
        CheckConstraint("step_order > 0", name="step_order_positive"),
        CheckConstraint("step_kind IN ('NORMAL', 'OVERPLAN')", name="kind_allowed"),
    )

    template_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("approval_route_templates.id", ondelete="RESTRICT"),
        index=True,
    )
    step_order: Mapped[int] = mapped_column(Integer)
    required_role_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT")
    )
    step_kind: Mapped[str] = mapped_column(String(32), default="NORMAL", server_default="NORMAL")


class Correction(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "corrections"
    __table_args__ = (
        CheckConstraint(
            "status IN ('REVISION_DRAFT', 'CORRECTION_PENDING', 'REVISION_REQUIRED', "
            "'CORRECTION_APPROVED', 'CORRECTION_REJECTED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint("kind IN ('REVISION', 'CORRECTION')", name="kind_allowed"),
        CheckConstraint("version_number > 0", name="version_positive"),
        CheckConstraint("btrim(reason) <> ''", name="reason_not_blank"),
        CheckConstraint(
            "snapshot_version IS NOT NULL OR quantity_delta <> 0 OR labor_hours_delta <> 0 OR "
            "crew_size_delta <> 0 OR "
            "changes <> '{}'::jsonb",
            name="has_changes",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint(
            "effective_quantity IS NULL OR effective_quantity > 0",
            name="effective_quantity_positive",
        ),
        CheckConstraint(
            "confirmed_quantity IS NULL OR "
            "(confirmed_quantity > 0 AND effective_quantity IS NOT NULL "
            "AND confirmed_quantity <= effective_quantity)",
            name="confirmed_quantity_range",
        ),
        CheckConstraint("overplan_quantity >= 0", name="overplan_quantity_nonnegative"),
        CheckConstraint(
            "(is_overplan AND overplan_quantity > 0) OR "
            "(NOT is_overplan AND overplan_quantity = 0)",
            name="overplan_consistent",
        ),
        CheckConstraint(
            "effective_labor_hours IS NULL OR effective_labor_hours >= 0",
            name="effective_labor_nonnegative",
        ),
        CheckConstraint(
            "effective_crew_size IS NULL OR effective_crew_size > 0",
            name="effective_crew_positive",
        ),
        CheckConstraint(
            "effective_crew_name IS NULL OR "
            "(btrim(effective_crew_name) <> '' AND char_length(effective_crew_name) <= 200)",
            name="effective_crew_name_valid",
        ),
        CheckConstraint(
            "submission_fingerprint IS NULL OR submission_fingerprint ~ '^[0-9a-f]{64}$'",
            name="submission_fingerprint_valid",
        ),
        CheckConstraint(
            "snapshot_version IS NULL OR "
            "(snapshot_version = 1 AND effective_quantity IS NOT NULL "
            "AND effective_performed_on IS NOT NULL)",
            name="snapshot_complete",
        ),
        CheckConstraint(
            "(submission_idempotency_key IS NULL) = (submission_fingerprint IS NULL) AND "
            "(submission_fingerprint IS NULL) = (submitted_at IS NULL)",
            name="submission_consistent",
        ),
        CheckConstraint(
            "snapshot_version IS NULL OR "
            "(status = 'REVISION_DRAFT' AND submitted_at IS NULL) OR "
            "(status <> 'REVISION_DRAFT' AND submitted_at IS NOT NULL)",
            name="snapshot_lifecycle_consistent",
        ),
        UniqueConstraint("work_report_id", "version_number"),
        UniqueConstraint("predecessor_id"),
    )

    work_report_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_reports.id", ondelete="RESTRICT"), index=True
    )
    requested_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    resolved_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(
        String(32), default="CORRECTION_PENDING", server_default="CORRECTION_PENDING"
    )
    kind: Mapped[str] = mapped_column(String(16), default="CORRECTION", server_default="CORRECTION")
    version_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    predecessor_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("corrections.id", ondelete="RESTRICT")
    )
    quantity_delta: Mapped[Decimal] = mapped_column(
        QUANTITY, default=Decimal("0"), server_default="0"
    )
    labor_hours_delta: Mapped[Decimal] = mapped_column(
        LABOR_HOURS, default=Decimal("0"), server_default="0"
    )
    crew_size_delta: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    changes: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    reason: Mapped[str] = mapped_column(Text)
    snapshot_version: Mapped[int | None] = mapped_column(Integer)
    effective_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    confirmed_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    effective_performed_on: Mapped[date | None] = mapped_column(Date)
    effective_labor_hours: Mapped[Decimal | None] = mapped_column(LABOR_HOURS)
    effective_crew_size: Mapped[int | None] = mapped_column(Integer)
    effective_crew_name: Mapped[str | None] = mapped_column(String(200))
    effective_contractor_organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    effective_comment: Mapped[str | None] = mapped_column(Text)
    control_flags: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    is_overplan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    overplan_quantity: Mapped[Decimal] = mapped_column(
        QUANTITY, default=Decimal("0"), server_default="0"
    )
    submission_idempotency_key: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), unique=True
    )
    submission_fingerprint: Mapped[str | None] = mapped_column(String(64))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_comment: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_corrections_active_report",
    Correction.work_report_id,
    unique=True,
    postgresql_where=Correction.status.in_(["REVISION_DRAFT", "CORRECTION_PENDING"]),
)


class CorrectionEvidence(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "correction_evidence"
    __table_args__ = (
        UniqueConstraint("correction_id", "position"),
        UniqueConstraint("correction_id", "source_photo_id"),
        UniqueConstraint("correction_id", "source_evidence_id"),
        CheckConstraint("position > 0", name="position_positive"),
        CheckConstraint("action IN ('KEEP', 'ADD', 'REMOVE')", name="action_allowed"),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_valid"),
        CheckConstraint("size_bytes IS NULL OR size_bytes > 0", name="size_positive"),
        CheckConstraint("width IS NULL OR width > 0", name="width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="height_positive"),
        CheckConstraint(
            "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="content_type_allowed",
        ),
        CheckConstraint(
            "(content_type IS NULL AND size_bytes IS NULL AND width IS NULL AND height IS NULL) OR "
            "(content_type IS NOT NULL AND size_bytes IS NOT NULL "
            "AND width IS NOT NULL AND height IS NOT NULL)",
            name="metadata_complete",
        ),
        CheckConstraint(
            "(action IN ('KEEP', 'REMOVE') "
            "AND num_nonnulls(source_photo_id, source_evidence_id) = 1 "
            "AND storage_key IS NULL AND uploaded_by_id IS NULL AND sha256 IS NULL) OR "
            "(action = 'ADD' AND source_photo_id IS NULL AND source_evidence_id IS NULL "
            "AND storage_key IS NOT NULL "
            "AND uploaded_by_id IS NOT NULL AND sha256 IS NOT NULL)",
            name="action_payload_consistent",
        ),
    )

    correction_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("corrections.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    source_photo_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_report_photos.id", ondelete="RESTRICT")
    )
    source_evidence_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("correction_evidence.id", ondelete="RESTRICT")
    )
    storage_key: Mapped[str | None] = mapped_column(String(1000), unique=True)
    uploaded_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    content_type: Mapped[str | None] = mapped_column(String(32))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64))
    caption: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApprovalRoute(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "approval_routes"
    __table_args__ = (
        UniqueConstraint("work_report_id", "attempt_number"),
        UniqueConstraint("correction_id", "attempt_number"),
        CheckConstraint(
            "num_nonnulls(work_report_id, correction_id) = 1", name="exactly_one_target"
        ),
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint("current_step >= 0", name="current_step_nonnegative"),
        CheckConstraint("route_kind IN ('NORMAL', 'OVERPLAN', 'CORRECTION')", name="kind_allowed"),
        CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'APPROVED', 'REVISION_REQUIRED', "
            "'REJECTED', 'CANCELLED')",
            name="status_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint(
            "(template_id IS NULL AND template_version IS NULL "
            "AND project_id IS NULL AND object_id IS NULL) OR "
            "(template_id IS NOT NULL AND template_version IS NOT NULL AND project_id IS NOT NULL)",
            name="template_snapshot_consistent",
        ),
        ForeignKeyConstraint(
            ["template_id", "template_version"],
            ["approval_route_templates.id", "approval_route_templates.version_number"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
    )

    work_report_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_reports.id", ondelete="RESTRICT")
    )
    correction_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("corrections.id", ondelete="RESTRICT")
    )
    template_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    template_version: Mapped[int | None] = mapped_column(Integer)
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    object_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    route_kind: Mapped[str] = mapped_column(String(32))
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    current_step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_approval_routes_active_report",
    ApprovalRoute.work_report_id,
    unique=True,
    postgresql_where=(ApprovalRoute.work_report_id.is_not(None))
    & (ApprovalRoute.status.in_(["PENDING", "ACTIVE"])),
)
Index(
    "uq_approval_routes_active_correction",
    ApprovalRoute.correction_id,
    unique=True,
    postgresql_where=(ApprovalRoute.correction_id.is_not(None))
    & (ApprovalRoute.status.in_(["PENDING", "ACTIVE"])),
)
Index("ix_approval_routes_status_created", ApprovalRoute.status, ApprovalRoute.created_at)


class ApprovalStep(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "approval_steps"
    __table_args__ = (
        UniqueConstraint("route_id", "step_order"),
        UniqueConstraint("id", "route_id"),
        CheckConstraint("step_order > 0", name="step_order_positive"),
        CheckConstraint(
            "num_nonnulls(assignee_user_id, assignee_role_id) = 1",
            name="exactly_one_assignee",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'APPROVED', 'PARTIALLY_APPROVED', "
            "'REVISION_REQUIRED', 'REJECTED', 'SKIPPED')",
            name="status_allowed",
        ),
        CheckConstraint(
            "approved_quantity IS NULL OR approved_quantity > 0",
            name="approved_quantity_positive",
        ),
        CheckConstraint(
            "status <> 'PARTIALLY_APPROVED' OR approved_quantity IS NOT NULL",
            name="partial_requires_quantity",
        ),
        CheckConstraint(
            "status NOT IN ('PARTIALLY_APPROVED', 'REVISION_REQUIRED', 'REJECTED') OR "
            "(comment IS NOT NULL AND btrim(comment) <> '')",
            name="decision_requires_comment",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint(
            "required_role_id IS NULL OR "
            "(assignee_role_id = required_role_id AND assignee_user_id IS NULL)",
            name="role_snapshot_consistent",
        ),
        CheckConstraint(
            "step_kind IS NULL OR step_kind IN ('NORMAL', 'OVERPLAN')",
            name="kind_allowed",
        ),
        CheckConstraint(
            "required_role_id IS NULL OR "
            "(status = 'PENDING' AND claimed_by_id IS NULL AND acted_by_id IS NULL "
            "AND acted_at IS NULL) OR "
            "(status = 'ACTIVE' AND claimed_by_id IS NOT NULL AND acted_by_id IS NULL "
            "AND acted_at IS NULL) OR "
            "(status IN ('APPROVED', 'PARTIALLY_APPROVED', 'REVISION_REQUIRED', 'REJECTED') "
            "AND claimed_by_id IS NOT NULL AND acted_by_id = claimed_by_id "
            "AND acted_at IS NOT NULL) "
            "OR (status = 'SKIPPED' AND acted_by_id IS NULL AND acted_at IS NULL)",
            name="claim_decision_consistent",
        ),
    )

    route_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("approval_routes.id", ondelete="RESTRICT"), index=True
    )
    step_order: Mapped[int] = mapped_column(Integer)
    assignee_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    assignee_role_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT")
    )
    required_role_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT")
    )
    step_kind: Mapped[str | None] = mapped_column(String(32))
    claimed_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    comment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_report_comments.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    approved_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    acted_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str | None] = mapped_column(Text)


Index(
    "ix_approval_steps_claimable_role",
    ApprovalStep.required_role_id,
    ApprovalStep.route_id,
    postgresql_where=(ApprovalStep.status == "PENDING") & (ApprovalStep.claimed_by_id.is_(None)),
)
Index(
    "ix_approval_steps_claimed_user",
    ApprovalStep.claimed_by_id,
    ApprovalStep.route_id,
    postgresql_where=ApprovalStep.status == "ACTIVE",
)
Index(
    "uq_approval_steps_one_active_route",
    ApprovalStep.route_id,
    unique=True,
    postgresql_where=ApprovalStep.status == "ACTIVE",
)


class ApprovalEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "approval_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["step_id", "route_id"],
            ["approval_steps.id", "approval_steps.route_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(action) <> '' AND char_length(action) <= 64", name="action_valid"),
        CheckConstraint("request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fingerprint_valid"),
        CheckConstraint("jsonb_typeof(before_state) = 'object'", name="before_state_object"),
        CheckConstraint("jsonb_typeof(after_state) = 'object'", name="after_state_object"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        UniqueConstraint("event_key"),
    )

    route_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("approval_routes.id", ondelete="RESTRICT"), index=True
    )
    step_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    actor_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    comment_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_report_comments.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(64))
    before_state: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    after_state: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    event_key: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), default=uuid4, server_default=text("gen_random_uuid()")
    )
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


Index("ix_approval_events_route_time", ApprovalEvent.route_id, ApprovalEvent.occurred_at)


class ApprovalCommandResult(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "approval_command_results"
    __table_args__ = (
        CheckConstraint(
            "btrim(command_type) <> '' AND char_length(command_type) <= 64",
            name="command_type_valid",
        ),
        CheckConstraint("request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fingerprint_valid"),
        CheckConstraint("jsonb_typeof(result) = 'object'", name="result_object"),
        UniqueConstraint("idempotency_key"),
    )

    actor_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    idempotency_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    command_type: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    result: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )

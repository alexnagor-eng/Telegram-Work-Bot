"""Persisted M05 creation and source-reconciliation operations."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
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
    MONEY,
    QUANTITY,
    UNIT_PRICE,
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class WorkItemCreationOperation(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "work_item_creation_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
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
        CheckConstraint("mode IN ('IMPORTED', 'MANUAL')", name="mode_allowed"),
        CheckConstraint("status IN ('PREVIEW', 'CONFIRMED')", name="status_allowed"),
        CheckConstraint(
            "(mode = 'IMPORTED' AND document_version_id IS NOT NULL AND "
            "source_document_id IS NOT NULL) OR (mode = 'MANUAL' AND "
            "document_version_id IS NULL AND source_document_id IS NULL)",
            name="mode_version_consistent",
        ),
        CheckConstraint("char_length(request_fingerprint) = 64", name="fingerprint_length"),
        CheckConstraint("jsonb_typeof(request_snapshot) = 'object'", name="snapshot_object"),
        CheckConstraint(
            "(status = 'PREVIEW' AND confirmation_idempotency_key IS NULL AND "
            "confirmation_fingerprint IS NULL AND confirmed_by_id IS NULL AND "
            "confirmed_at IS NULL AND audit_log_id IS NULL) OR "
            "(status = 'CONFIRMED' AND confirmation_idempotency_key IS NOT NULL AND "
            "confirmation_fingerprint IS NOT NULL AND confirmed_by_id IS NOT NULL AND "
            "confirmed_at IS NOT NULL AND audit_log_id IS NOT NULL)",
            name="confirmation_consistent",
        ),
        CheckConstraint(
            "confirmation_fingerprint IS NULL OR char_length(confirmation_fingerprint) = 64",
            name="confirmation_fingerprint_length",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        UniqueConstraint("preview_token"),
        UniqueConstraint(
            "id", "project_id", "object_id", "source_document_id", "document_version_id", "mode"
        ),
    )

    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    source_document_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    document_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="RESTRICT"), index=True
    )
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="PREVIEW", server_default="PREVIEW")
    preview_token: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    request_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    confirmation_idempotency_key: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    confirmation_fingerprint: Mapped[str | None] = mapped_column(String(64))
    confirmed_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_log_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("audit_log.id", ondelete="RESTRICT"), unique=True
    )


Index(
    "uq_work_item_creation_operations_project_idempotency",
    WorkItemCreationOperation.project_id,
    WorkItemCreationOperation.confirmation_idempotency_key,
    unique=True,
    postgresql_where=WorkItemCreationOperation.confirmation_idempotency_key.is_not(None),
)


class WorkItemCreationLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "work_item_creation_lines"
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
        ForeignKeyConstraint(
            [
                "operation_id",
                "project_id",
                "object_id",
                "source_document_id",
                "document_version_id",
                "mode",
            ],
            [
                "work_item_creation_operations.id",
                "work_item_creation_operations.project_id",
                "work_item_creation_operations.object_id",
                "work_item_creation_operations.source_document_id",
                "work_item_creation_operations.document_version_id",
                "work_item_creation_operations.mode",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_row_id", "document_version_id"],
            ["source_rows.id", "source_rows.document_version_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_work_item_id", "project_id", "object_id"],
            ["work_items.id", "work_items.project_id", "work_items.object_id"],
            name="fk_wicl_result_work_item_context",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_allocation_id", "result_work_item_id", "source_row_id"],
            [
                "work_item_allocations.id",
                "work_item_allocations.work_item_id",
                "work_item_allocations.source_row_id",
            ],
            name="fk_wicl_result_allocation",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("operation_id", "line_order"),
        UniqueConstraint("operation_id", "line_token"),
        UniqueConstraint("project_id", "intent_fingerprint"),
        UniqueConstraint("result_work_item_id"),
        UniqueConstraint("result_allocation_id"),
        CheckConstraint("line_order > 0", name="line_order_positive"),
        CheckConstraint("split_ordinal > 0", name="split_ordinal_positive"),
        CheckConstraint("char_length(intent_fingerprint) = 64", name="intent_fingerprint_length"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "source_quantity IS NULL OR source_quantity >= 0", name="source_quantity_nonnegative"
        ),
        CheckConstraint(
            "source_unit_price IS NULL OR source_unit_price >= 0",
            name="source_unit_price_nonnegative",
        ),
        CheckConstraint(
            "source_amount IS NULL OR source_amount >= 0", name="source_amount_nonnegative"
        ),
        CheckConstraint(
            "allocated_source_amount IS NULL OR allocated_source_amount >= 0",
            name="allocated_source_amount_nonnegative",
        ),
        CheckConstraint(
            "(mode = 'MANUAL' AND source_document_id IS NULL AND document_version_id IS NULL AND "
            "source_row_id IS NULL AND source_quantity IS NULL AND source_unit_price IS NULL AND "
            "source_amount IS NULL AND allocated_source_amount IS NULL) OR "
            "(mode = 'IMPORTED' AND source_document_id IS NOT NULL AND "
            "document_version_id IS NOT NULL AND source_row_id IS NOT NULL AND "
            "source_quantity IS NOT NULL)",
            name="mode_source_consistent",
        ),
        CheckConstraint(
            "(over_allocation = false AND over_allocation_reason IS NULL AND "
            "over_allocation_comment IS NULL) OR (over_allocation = true AND "
            "btrim(over_allocation_reason) <> '' AND btrim(over_allocation_comment) <> '')",
            name="over_allocation_evidence",
        ),
        CheckConstraint(
            "(result_work_item_id IS NULL) = (result_allocation_id IS NULL)",
            name="results_consistent",
        ),
    )

    operation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("work_item_creation_operations.id", ondelete="RESTRICT"),
        index=True,
    )
    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    source_document_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    document_version_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    mode: Mapped[str] = mapped_column(String(16))
    line_token: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), default=uuid4)
    line_order: Mapped[int] = mapped_column(Integer)
    split_ordinal: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    intent_fingerprint: Mapped[str] = mapped_column(String(64))
    source_row_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_rows.id", ondelete="RESTRICT"), index=True
    )
    location_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    section_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    system_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    unit_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT")
    )
    contractor_organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(String(1000))
    characteristic: Mapped[str | None] = mapped_column(Text)
    planned_start_date: Mapped[date | None] = mapped_column(Date)
    planned_end_date: Mapped[date | None] = mapped_column(Date)
    photo_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    source_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    source_unit_price: Mapped[Decimal | None] = mapped_column(UNIT_PRICE)
    source_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    allocated_source_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    resulting_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    variance_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY)
    variance_percent: Mapped[Decimal | None] = mapped_column(QUANTITY)
    over_allocation: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    over_allocation_reason: Mapped[str | None] = mapped_column(String(128))
    over_allocation_comment: Mapped[str | None] = mapped_column(Text)
    similar_acknowledged: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    result_work_item_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_items.id", ondelete="RESTRICT")
    )
    result_allocation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_item_allocations.id", ondelete="RESTRICT")
    )


class WorkItemReconciliationOperation(UUIDPrimaryKeyMixin, TimestampMixin, LockVersionMixin, Base):
    __tablename__ = "work_item_reconciliation_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_document_id", "project_id", "object_id"],
            ["source_documents.id", "source_documents.project_id", "source_documents.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["old_document_version_id", "source_document_id"],
            ["document_versions.id", "document_versions.source_document_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["new_document_version_id", "source_document_id"],
            ["document_versions.id", "document_versions.source_document_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("status IN ('PREVIEW', 'CONFIRMED')", name="status_allowed"),
        CheckConstraint(
            "old_document_version_id <> new_document_version_id", name="versions_different"
        ),
        CheckConstraint("char_length(request_fingerprint) = 64", name="fingerprint_length"),
        CheckConstraint("jsonb_typeof(request_snapshot) = 'object'", name="snapshot_object"),
        CheckConstraint(
            "(status = 'PREVIEW' AND confirmation_idempotency_key IS NULL AND "
            "confirmation_fingerprint IS NULL AND confirmed_by_id IS NULL AND "
            "confirmed_at IS NULL AND audit_log_id IS NULL) OR "
            "(status = 'CONFIRMED' AND confirmation_idempotency_key IS NOT NULL AND "
            "confirmation_fingerprint IS NOT NULL AND confirmed_by_id IS NOT NULL AND "
            "confirmed_at IS NOT NULL AND audit_log_id IS NOT NULL)",
            name="confirmation_consistent",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        UniqueConstraint("preview_token"),
        UniqueConstraint(
            "id",
            "project_id",
            "object_id",
            "source_document_id",
            "old_document_version_id",
            "new_document_version_id",
        ),
    )

    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    source_document_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    old_document_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="RESTRICT")
    )
    new_document_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="RESTRICT")
    )
    created_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(16), default="PREVIEW", server_default="PREVIEW")
    preview_token: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    request_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    confirmation_idempotency_key: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    confirmation_fingerprint: Mapped[str | None] = mapped_column(String(64))
    confirmed_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_log_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("audit_log.id", ondelete="RESTRICT"), unique=True
    )


Index(
    "uq_work_item_reconciliation_operations_project_idempotency",
    WorkItemReconciliationOperation.project_id,
    WorkItemReconciliationOperation.confirmation_idempotency_key,
    unique=True,
    postgresql_where=WorkItemReconciliationOperation.confirmation_idempotency_key.is_not(None),
)


class WorkItemReconciliationLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "work_item_reconciliation_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            [
                "operation_id",
                "project_id",
                "object_id",
                "source_document_id",
                "old_document_version_id",
                "new_document_version_id",
            ],
            [
                "work_item_reconciliation_operations.id",
                "work_item_reconciliation_operations.project_id",
                "work_item_reconciliation_operations.object_id",
                "work_item_reconciliation_operations.source_document_id",
                "work_item_reconciliation_operations.old_document_version_id",
                "work_item_reconciliation_operations.new_document_version_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["old_source_row_id", "old_document_version_id"],
            ["source_rows.id", "source_rows.document_version_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["new_source_row_id", "new_document_version_id"],
            ["source_rows.id", "source_rows.document_version_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["work_item_id", "project_id", "object_id"],
            ["work_items.id", "work_items.project_id", "work_items.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["old_allocation_id", "work_item_id", "old_source_row_id"],
            [
                "work_item_allocations.id",
                "work_item_allocations.work_item_id",
                "work_item_allocations.source_row_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["new_allocation_id", "work_item_id", "new_source_row_id"],
            [
                "work_item_allocations.id",
                "work_item_allocations.work_item_id",
                "work_item_allocations.source_row_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("operation_id", "line_order"),
        UniqueConstraint("operation_id", "line_token"),
        UniqueConstraint("new_allocation_id"),
        CheckConstraint("line_order > 0", name="line_order_positive"),
        CheckConstraint(
            "decision IN ('ACKNOWLEDGE_NO_CHANGE', 'UPDATE_WORKITEM_FIELDS', "
            "'CREATE_ADDITIONAL_WORKITEMS', 'CLOSE_WORKITEM', 'CANCEL_WORKITEM', "
            "'REPLACE_ALLOCATION')",
            name="decision_allowed",
        ),
        CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot_object"),
        CheckConstraint(
            "new_allocation_id IS NULL OR decision IN "
            "('CREATE_ADDITIONAL_WORKITEMS', 'REPLACE_ALLOCATION')",
            name="result_allocation_decision",
        ),
        CheckConstraint(
            "decision <> 'REPLACE_ALLOCATION' OR (old_allocation_id IS NOT NULL AND "
            "old_source_row_id IS NOT NULL AND "
            "new_source_row_id IS NOT NULL AND work_item_id IS NOT NULL)",
            name="replacement_links_required",
        ),
        CheckConstraint(
            "decision NOT IN ('CLOSE_WORKITEM', 'CANCEL_WORKITEM', 'REPLACE_ALLOCATION') OR "
            "btrim(reason) <> ''",
            name="reason_required",
        ),
        CheckConstraint(
            "(over_allocation = false AND over_allocation_reason IS NULL AND "
            "over_allocation_comment IS NULL) OR (over_allocation = true AND "
            "btrim(over_allocation_reason) <> '' AND btrim(over_allocation_comment) <> '')",
            name="over_allocation_evidence",
        ),
    )

    operation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("work_item_reconciliation_operations.id", ondelete="RESTRICT"),
        index=True,
    )
    project_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    object_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    source_document_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    old_document_version_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    new_document_version_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    line_token: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), default=uuid4)
    line_order: Mapped[int] = mapped_column(Integer)
    old_source_row_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_rows.id", ondelete="RESTRICT")
    )
    new_source_row_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_rows.id", ondelete="RESTRICT")
    )
    work_item_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_items.id", ondelete="RESTRICT")
    )
    decision: Mapped[str] = mapped_column(String(48))
    old_allocation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_item_allocations.id", ondelete="RESTRICT")
    )
    new_allocation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("work_item_allocations.id", ondelete="RESTRICT")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    over_allocation: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    over_allocation_reason: Mapped[str | None] = mapped_column(String(128))
    over_allocation_comment: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )

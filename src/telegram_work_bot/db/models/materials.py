"""M13 manual-core persistence. Quantity checks apply before any rounding."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin


def exact_quantity(column: str, *, name: str | None = None) -> CheckConstraint:
    # A numeric typmod rounds before CHECK evaluation. Enforce the same envelope
    # on an uncoerced numeric value, including for direct persistence callers.
    return CheckConstraint(
        f"{column} > 0 AND {column} < 100000000000000 AND scale({column}) <= 6",
        name=name or f"{column}_exact",
    )


def object_scope() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["object_id", "project_id"], ["objects.id", "objects.project_id"], ondelete="RESTRICT"
    )


def placement_constraints() -> tuple[CheckConstraint | ForeignKeyConstraint, ...]:
    return (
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
            ["system_id", "section_id"], ["systems.id", "systems.section_id"], ondelete="RESTRICT"
        ),
        CheckConstraint("system_id IS NULL OR section_id IS NOT NULL", name="system_needs_section"),
    )


class ObjectScope:
    project_id: Mapped[UUID] = mapped_column()
    object_id: Mapped[UUID] = mapped_column()


class ScopedPlacement:
    location_id: Mapped[UUID | None] = mapped_column()
    section_id: Mapped[UUID | None] = mapped_column()
    system_id: Mapped[UUID | None] = mapped_column()
    contractor_organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )


class MaterialUnitRule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_unit_rules"
    __table_args__ = (
        exact_quantity("increment"),
        CheckConstraint(
            "NOT indivisible OR trunc(increment) = increment", name="integer_increment"
        ),
        UniqueConstraint("unit_id", "increment", "indivisible"),
    )
    unit_id: Mapped[UUID] = mapped_column(ForeignKey("units.id", ondelete="RESTRICT"), unique=True)
    increment: Mapped[Decimal] = mapped_column(Numeric())
    indivisible: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class Material(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "materials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["base_unit_id", "unit_increment", "indivisible"],
            [
                "material_unit_rules.unit_id",
                "material_unit_rules.increment",
                "material_unit_rules.indivisible",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(identity_key) <> ''", name="identity_nonblank"),
        CheckConstraint(
            "NOT serial_required OR (indivisible AND unit_increment = 1)", name="serialized_unit"
        ),
    )
    identity_key: Mapped[str] = mapped_column(String(255), unique=True)
    manufacturer: Mapped[str | None] = mapped_column(String(255))
    model: Mapped[str | None] = mapped_column(String(255))
    base_unit_id: Mapped[UUID] = mapped_column()
    unit_increment: Mapped[Decimal] = mapped_column(Numeric())
    indivisible: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    batch_required: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    serial_required: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    verified_by_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


class MaterialOrder(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_orders"
    __table_args__ = (
        object_scope(),
        UniqueConstraint("id", "object_id"),
        CheckConstraint("btrim(reference) <> ''", name="reference_nonblank"),
    )
    supplier_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"))
    reference: Mapped[str] = mapped_column(String(255))


class MaterialShipment(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_shipments"
    __table_args__ = (
        object_scope(),
        UniqueConstraint("id", "object_id"),
    )


class MaterialShipmentLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_shipment_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["order_id", "object_id"],
            ["material_orders.id", "material_orders.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "shipment_id", "material_id"),
        exact_quantity("quantity"),
    )
    shipment_id: Mapped[UUID] = mapped_column()
    order_id: Mapped[UUID] = mapped_column()
    object_id: Mapped[UUID] = mapped_column()
    material_id: Mapped[UUID] = mapped_column(ForeignKey("materials.id", ondelete="RESTRICT"))
    quantity: Mapped[Decimal] = mapped_column(Numeric())


class MaterialIntake(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_intakes"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "object_id"),
    )
    shipment_id: Mapped[UUID | None] = mapped_column()
    counted_by_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    counted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MaterialReceipt(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_receipts"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["intake_id", "object_id"],
            ["material_intakes.id", "material_intakes.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["draft_version_id", "intake_id", "project_id", "object_id"],
            [
                "receipt_draft_versions.id",
                "receipt_draft_versions.intake_id",
                "receipt_draft_versions.project_id",
                "receipt_draft_versions.object_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("draft_version_id"),
        CheckConstraint(
            "(draft_version_id IS NULL) = (confirmation IS NULL)", name="confirmation_provenance"
        ),
        CheckConstraint(
            "stock_accepted OR draft_version_id IS NOT NULL", name="rejected_provenance"
        ),
        UniqueConstraint("id", "object_id"),
        UniqueConstraint("id", "project_id", "object_id"),
        UniqueConstraint("intake_id"),
    )
    intake_id: Mapped[UUID] = mapped_column()
    draft_version_id: Mapped[UUID | None] = mapped_column()
    confirmation: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    stock_accepted: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    confirmed_by_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    posting_transaction: Mapped[str] = mapped_column(
        Text, server_default=text("pg_current_xact_id()::text")
    )


class MaterialReceiptLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_receipt_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["receipt_id", "object_id"],
            ["material_receipts.id", "material_receipts.object_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["shipment_line_id", "shipment_id", "material_id"],
            [
                "material_shipment_lines.id",
                "material_shipment_lines.shipment_id",
                "material_shipment_lines.material_id",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(shipment_line_id IS NULL) = (shipment_id IS NULL)", name="shipment_link_complete"
        ),
        UniqueConstraint("id", "object_id", "material_id"),
        exact_quantity("quantity"),
        CheckConstraint("btrim(source_quantity) <> ''", name="source_quantity_nonblank"),
    )
    receipt_id: Mapped[UUID] = mapped_column()
    object_id: Mapped[UUID] = mapped_column()
    shipment_line_id: Mapped[UUID | None] = mapped_column()
    shipment_id: Mapped[UUID | None] = mapped_column()
    material_id: Mapped[UUID] = mapped_column(ForeignKey("materials.id", ondelete="RESTRICT"))
    quantity: Mapped[Decimal] = mapped_column(Numeric())
    # This phase posts only canonical base-unit facts. Conversion approval and
    # its complete versioned snapshot are added with the receipt command.
    source_quantity: Mapped[str] = mapped_column(String(128))


class MaterialLot(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_lots"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["receipt_line_id", "object_id", "material_id"],
            [
                "material_receipt_lines.id",
                "material_receipt_lines.object_id",
                "material_receipt_lines.material_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["receiving_location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "object_id", "project_id"),
        UniqueConstraint("material_id", "serial_key"),
        exact_quantity("quantity"),
        CheckConstraint(
            "serial_original IS NULL OR btrim(serial_original) <> ''", name="serial_nonblank"
        ),
    )
    receipt_line_id: Mapped[UUID] = mapped_column()
    material_id: Mapped[UUID] = mapped_column()
    owner_organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    receiving_location_id: Mapped[UUID] = mapped_column()
    quantity: Mapped[Decimal] = mapped_column(Numeric())
    damaged: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    batch_original: Mapped[str | None] = mapped_column(String(255))
    serial_original: Mapped[str | None] = mapped_column(String(255))
    serial_key: Mapped[str | None] = mapped_column(String(255))


class MaterialLotPurpose(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_lot_purposes"
    __table_args__ = (
        UniqueConstraint("lot_id"),
        CheckConstraint(
            "purpose IN ('installation_material','installation_equipment','tool')",
            name="purpose_allowed",
        ),
        CheckConstraint(
            "origin IN ('receipt','historical_issue','resolution') AND btrim(evidence) <> ''",
            name="evidence_required",
        ),
    )
    lot_id: Mapped[UUID] = mapped_column(ForeignKey("material_lots.id", ondelete="RESTRICT"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    purpose: Mapped[str] = mapped_column(String(32))
    origin: Mapped[str] = mapped_column(String(24))
    evidence: Mapped[str] = mapped_column(Text)


class MaterialEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_slice_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_material_events_source_slice_lot",
        ),
        UniqueConstraint("id", "lot_id"),
        UniqueConstraint("source_slice_id"),
        CheckConstraint("(kind = 'ADD') = (quantity_added IS NOT NULL)", name="addition_shape"),
        exact_quantity("quantity_added"),
        CheckConstraint(
            "(kind = 'RECEIVE' AND source_slice_id IS NULL) OR "
            "(kind IN ('ALLOCATE','INSPECT','MOVE','ISSUE','RETURN','SUPPLIER_RETURN','REMOVE') "
            "AND source_slice_id IS NOT NULL) OR (kind = 'ADD' AND source_slice_id IS NULL)",
            name="source_for_kind",
        ),
    )
    lot_id: Mapped[UUID] = mapped_column(ForeignKey("material_lots.id", ondelete="RESTRICT"))
    source_slice_id: Mapped[UUID | None] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    quantity_added: Mapped[Decimal | None] = mapped_column(Numeric())
    kind: Mapped[str] = mapped_column(String(16))


Index(
    "uq_material_events_receiving_lot",
    MaterialEvent.lot_id,
    unique=True,
    postgresql_where=MaterialEvent.kind == "RECEIVE",
)


class MaterialSlice(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, ScopedPlacement, Base):
    __tablename__ = "material_slices"
    __table_args__ = (
        ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["storage_location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            ondelete="RESTRICT",
        ),
        *placement_constraints(),
        ForeignKeyConstraint(
            ["issue_event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            ondelete="RESTRICT",
            name="fk_material_slice_origin_issue",
        ),
        UniqueConstraint("id", "lot_id"),
        UniqueConstraint("id", "project_id", "object_id"),
        exact_quantity("quantity"),
        CheckConstraint(
            "inspection IN ('PENDING','APPROVED','HOLD','REJECTED')", name="inspection_allowed"
        ),
        CheckConstraint(
            "custody IN ('ON_SITE','WITH_CONTRACTOR','RETURNED_SUPPLIER','RETIRED')",
            name="warehouse_custody",
        ),
        CheckConstraint(
            "(custody = 'WITH_CONTRACTOR') = (issue_event_id IS NOT NULL)",
            name="issue_origin_for_custody",
        ),
        CheckConstraint(
            "contractor_organization_id IS NOT NULL OR num_nonnulls(location_id, section_id, "
            "system_id) = 0",
            name="reserve_without_destination",
        ),
    )
    lot_id: Mapped[UUID] = mapped_column()
    event_id: Mapped[UUID] = mapped_column(index=True)
    issue_event_id: Mapped[UUID | None] = mapped_column()
    quantity: Mapped[Decimal] = mapped_column(Numeric())
    # location_id is intended installation. The physical storage field is separate.
    storage_location_id: Mapped[UUID] = mapped_column()
    inspection: Mapped[str] = mapped_column(String(16), server_default="PENDING")
    custody: Mapped[str] = mapped_column(String(24), server_default="ON_SITE")


class MaterialCommand(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_commands"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["result_slice_id", "project_id", "object_id"],
            ["material_slices.id", "material_slices.project_id", "material_slices.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("project_id", "object_id", "operation", "command_key"),
        CheckConstraint("input_digest ~ '^[0-9a-f]{64}$'", name="digest_sha256"),
        ForeignKeyConstraint(
            ["result_receipt_id", "project_id", "object_id"],
            ["material_receipts.id", "material_receipts.project_id", "material_receipts.object_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(operation = 'ALLOCATE' AND result_slice_id IS NOT NULL "
            "AND result_receipt_id IS NULL) "
            "OR (operation = 'RECEIPT_CONFIRM' AND result_receipt_id IS NOT NULL "
            "AND result_slice_id IS NULL)",
            name="foundation_operation",
        ),
    )
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    operation: Mapped[str] = mapped_column(String(32))
    command_key: Mapped[UUID] = mapped_column()
    input_digest: Mapped[str] = mapped_column(String(64))
    result_slice_id: Mapped[UUID | None] = mapped_column()
    result_receipt_id: Mapped[UUID | None] = mapped_column()


class MaterialGrant(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, ScopedPlacement, Base):
    __tablename__ = "material_grants"
    __table_args__ = (
        object_scope(),
        *placement_constraints(),
        CheckConstraint(
            "permission_code IN ('materials.access.manage', 'materials.view', 'materials.plan', "
            "'materials.export', 'materials.chat.manage', 'materials.document.upload', "
            "'materials.document.view', 'materials.document.review', "
            "'materials.document.handover', "
            "'materials.receipt.confirm', 'materials.allocation.manage', "
            "'materials.conversion.approve', 'materials.logistics.manage', "
            "'materials.readiness.confirm', 'materials.exception.approve', "
            "'materials.logistics.policy.manage', 'materials.receipt.exception.approve', "
            "'materials.inspection.assign', 'materials.inspection.decide', "
            "'materials.inspection.documents', 'materials.inspection.customer', "
            "'materials.inspection.export', 'materials.stock.move', 'materials.stock.issue', "
            "'materials.stock.return', 'materials.transfer.acknowledge', "
            "'materials.stock.correct', 'materials.stock.correct.approve', "
            "'materials.journal.edit', 'materials.journal.approve', 'materials.journal.export')",
            name="materials_permission",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_by_id IS NULL)", name="revocation_complete"
        ),
    )
    assignment_id: Mapped[UUID] = mapped_column(ForeignKey("user_roles.id", ondelete="RESTRICT"))
    permission_code: Mapped[str] = mapped_column(
        ForeignKey("permissions.code", ondelete="RESTRICT"), index=True
    )
    granted_by_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


Index(
    "uq_material_grants_active_context",
    MaterialGrant.assignment_id,
    MaterialGrant.permission_code,
    MaterialGrant.project_id,
    MaterialGrant.object_id,
    MaterialGrant.location_id,
    MaterialGrant.section_id,
    MaterialGrant.system_id,
    MaterialGrant.contractor_organization_id,
    unique=True,
    postgresql_nulls_not_distinct=True,
    postgresql_where=MaterialGrant.revoked_at.is_(None),
)

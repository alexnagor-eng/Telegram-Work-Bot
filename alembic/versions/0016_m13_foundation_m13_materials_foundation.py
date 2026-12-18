"""M13 materials foundation

Revision ID: 0016_m13_foundation
Revises: 0015_excel_fact_import
Create Date: 2026-12-13 09:44:37.798319
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0016_m13_foundation"
down_revision: str | Sequence[str] | None = "0015_excel_fact_import"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "material_unit_rules",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("unit_id", sa.UUID(), nullable=False),
        sa.Column("increment", sa.Numeric(), nullable=False),
        sa.Column("indivisible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_unit_rules")),
        sa.UniqueConstraint("unit_id", name=op.f("uq_material_unit_rules_unit_id")),
        sa.UniqueConstraint(
            "unit_id",
            "increment",
            "indivisible",
            name=op.f("uq_material_unit_rules_unit_id_increment_indivisible"),
        ),
        sa.ForeignKeyConstraint(
            ["unit_id"],
            ["units.id"],
            ondelete="RESTRICT",
            name=op.f("fk_material_unit_rules_unit_id_units"),
        ),
        sa.CheckConstraint(
            "increment > 0 AND increment < 100000000000000 AND scale(increment) <= 6",
            name=op.f("ck_material_unit_rules_increment_exact"),
        ),
        sa.CheckConstraint(
            "NOT indivisible OR trunc(increment) = increment",
            name=op.f("ck_material_unit_rules_integer_increment"),
        ),
    )
    op.create_table(
        "materials",
        sa.Column("identity_key", sa.String(length=255), nullable=False),
        sa.Column("manufacturer", sa.String(length=255), nullable=True),
        sa.Column("model", sa.String(length=255), nullable=True),
        sa.Column("base_unit_id", sa.UUID(), nullable=False),
        sa.Column("unit_increment", sa.Numeric(), nullable=False),
        sa.Column("indivisible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("batch_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("serial_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("verified_by_id", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(identity_key) <> ''", name=op.f("ck_materials_identity_nonblank")
        ),
        sa.CheckConstraint(
            "NOT serial_required OR (indivisible AND unit_increment = 1)",
            name=op.f("ck_materials_serialized_unit"),
        ),
        sa.ForeignKeyConstraint(
            ["base_unit_id", "unit_increment", "indivisible"],
            [
                "material_unit_rules.unit_id",
                "material_unit_rules.increment",
                "material_unit_rules.indivisible",
            ],
            name=op.f("fk_materials_base_unit_id_unit_increment_indivisible_material_unit_rules"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_id"],
            ["users.id"],
            name=op.f("fk_materials_verified_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_materials")),
        sa.UniqueConstraint("identity_key", name=op.f("uq_materials_identity_key")),
    )
    op.create_table(
        "material_orders",
        sa.Column("supplier_id", sa.UUID(), nullable=False),
        sa.Column("reference", sa.String(length=255), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "btrim(reference) <> ''", name=op.f("ck_material_orders_reference_nonblank")
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_orders_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["organizations.id"],
            name=op.f("fk_material_orders_supplier_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_orders")),
        sa.UniqueConstraint("id", "object_id", name=op.f("uq_material_orders_id_object_id")),
    )
    op.create_table(
        "material_shipments",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_shipments_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_shipments")),
        sa.UniqueConstraint("id", "object_id", name=op.f("uq_material_shipments_id_object_id")),
    )
    op.create_table(
        "material_grants",
        sa.Column("assignment_id", sa.UUID(), nullable=False),
        sa.Column("permission_code", sa.String(length=128), nullable=False),
        sa.Column("granted_by_id", sa.UUID(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("section_id", sa.Uuid(), nullable=True),
        sa.Column("system_id", sa.Uuid(), nullable=True),
        sa.Column("contractor_organization_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            f"permission_code IN ({PERMISSION_CODES})",
            name=op.f("ck_material_grants_materials_permission"),
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_by_id IS NULL)",
            name=op.f("ck_material_grants_revocation_complete"),
        ),
        sa.CheckConstraint(
            "system_id IS NULL OR section_id IS NOT NULL",
            name=op.f("ck_material_grants_system_needs_section"),
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["user_roles.id"],
            name=op.f("fk_material_grants_assignment_id_user_roles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["contractor_organization_id"],
            ["organizations.id"],
            name=op.f("fk_material_grants_contractor_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by_id"],
            ["users.id"],
            name=op.f("fk_material_grants_granted_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            name=op.f("fk_material_grants_location_id_object_id_locations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_grants_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["permission_code"],
            ["permissions.code"],
            name=op.f("fk_material_grants_permission_code_permissions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_id"],
            ["users.id"],
            name=op.f("fk_material_grants_revoked_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["section_id", "project_id"],
            ["sections.id", "sections.project_id"],
            name=op.f("fk_material_grants_section_id_project_id_sections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["system_id", "section_id"],
            ["systems.id", "systems.section_id"],
            name=op.f("fk_material_grants_system_id_section_id_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_grants")),
    )
    op.create_index(
        op.f("ix_material_grants_permission_code"),
        "material_grants",
        ["permission_code"],
        unique=False,
    )
    op.create_index(
        "uq_material_grants_active_context",
        "material_grants",
        [
            "assignment_id",
            "permission_code",
            "project_id",
            "object_id",
            "location_id",
            "section_id",
            "system_id",
            "contractor_organization_id",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "material_intakes",
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("counted_by_id", sa.UUID(), nullable=False),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["counted_by_id"],
            ["users.id"],
            name=op.f("fk_material_intakes_counted_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_intakes_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            name=op.f("fk_material_intakes_shipment_id_object_id_material_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_intakes")),
        sa.UniqueConstraint("id", "object_id", name=op.f("uq_material_intakes_id_object_id")),
    )
    op.create_table(
        "material_shipment_lines",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.UUID(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "quantity > 0 AND quantity < 100000000000000 AND scale(quantity) <= 6",
            name=op.f("ck_material_shipment_lines_quantity_exact"),
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name=op.f("fk_material_shipment_lines_material_id_materials"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "object_id"],
            ["material_orders.id", "material_orders.object_id"],
            name=op.f("fk_material_shipment_lines_order_id_object_id_material_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            name=op.f("fk_material_shipment_lines_shipment_id_object_id_material_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_shipment_lines")),
        sa.UniqueConstraint(
            "id",
            "shipment_id",
            "material_id",
            name=op.f("uq_material_shipment_lines_id_shipment_id_material_id"),
        ),
    )
    op.create_table(
        "material_receipts",
        sa.Column("intake_id", sa.Uuid(), nullable=False),
        sa.Column("confirmed_by_id", sa.UUID(), nullable=False),
        sa.Column(
            "posting_transaction",
            sa.Text(),
            server_default=sa.text("pg_current_xact_id()::text"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["confirmed_by_id"],
            ["users.id"],
            name=op.f("fk_material_receipts_confirmed_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["intake_id", "object_id"],
            ["material_intakes.id", "material_intakes.object_id"],
            name=op.f("fk_material_receipts_intake_id_object_id_material_intakes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_receipts_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_receipts")),
        sa.UniqueConstraint("id", "object_id", name=op.f("uq_material_receipts_id_object_id")),
        sa.UniqueConstraint("intake_id", name=op.f("uq_material_receipts_intake_id")),
        sa.UniqueConstraint(
            "id",
            "project_id",
            "object_id",
            name=op.f("uq_material_receipts_id_project_id_object_id"),
        ),
    )
    op.create_table(
        "material_receipt_lines",
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("material_id", sa.UUID(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("source_quantity", sa.String(length=128), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(source_quantity) <> ''",
            name=op.f("ck_material_receipt_lines_source_quantity_nonblank"),
        ),
        sa.CheckConstraint(
            "(shipment_line_id IS NULL) = (shipment_id IS NULL)",
            name=op.f("ck_material_receipt_lines_shipment_link_complete"),
        ),
        sa.CheckConstraint(
            "quantity > 0 AND quantity < 100000000000000 AND scale(quantity) <= 6",
            name=op.f("ck_material_receipt_lines_quantity_exact"),
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name=op.f("fk_material_receipt_lines_material_id_materials"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "object_id"],
            ["material_receipts.id", "material_receipts.object_id"],
            name=op.f("fk_material_receipt_lines_receipt_id_object_id_material_receipts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id", "shipment_id", "material_id"],
            [
                "material_shipment_lines.id",
                "material_shipment_lines.shipment_id",
                "material_shipment_lines.material_id",
            ],
            name=op.f(
                "fk_material_receipt_lines_shipment_line_id_shipment_id_material_id_material_shipment_lines"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_receipt_lines")),
        sa.UniqueConstraint(
            "id",
            "object_id",
            "material_id",
            name=op.f("uq_material_receipt_lines_id_object_id_material_id"),
        ),
    )
    op.create_table(
        "material_lots",
        sa.Column("receipt_line_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("owner_organization_id", sa.UUID(), nullable=False),
        sa.Column("receiving_location_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("batch_original", sa.String(length=255), nullable=True),
        sa.Column("serial_original", sa.String(length=255), nullable=True),
        sa.Column("serial_key", sa.String(length=255), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "serial_original IS NULL OR btrim(serial_original) <> ''",
            name=op.f("ck_material_lots_serial_nonblank"),
        ),
        sa.CheckConstraint(
            "quantity > 0 AND quantity < 100000000000000 AND scale(quantity) <= 6",
            name=op.f("ck_material_lots_quantity_exact"),
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_lots_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_organization_id"],
            ["organizations.id"],
            name=op.f("fk_material_lots_owner_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_line_id", "object_id", "material_id"],
            [
                "material_receipt_lines.id",
                "material_receipt_lines.object_id",
                "material_receipt_lines.material_id",
            ],
            name=op.f(
                "fk_material_lots_receipt_line_id_object_id_material_id_material_receipt_lines"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["receiving_location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            name=op.f("fk_material_lots_receiving_location_id_object_id_locations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_lots")),
        sa.UniqueConstraint(
            "id", "object_id", "project_id", name=op.f("uq_material_lots_id_object_id_project_id")
        ),
        sa.UniqueConstraint(
            "material_id", "serial_key", name=op.f("uq_material_lots_material_id_serial_key")
        ),
    )
    op.create_table(
        "material_events",
        sa.Column("lot_id", sa.UUID(), nullable=False),
        sa.Column("source_slice_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(kind = 'RECEIVE' AND source_slice_id IS NULL) OR "
            "(kind = 'ALLOCATE' AND source_slice_id IS NOT NULL)",
            name=op.f("ck_material_events_source_for_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_material_events_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id"],
            ["material_lots.id"],
            name=op.f("fk_material_events_lot_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_events")),
        sa.UniqueConstraint("id", "lot_id", name=op.f("uq_material_events_id_lot_id")),
        sa.UniqueConstraint("source_slice_id", name=op.f("uq_material_events_source_slice_id")),
    )
    op.create_index(
        "uq_material_events_receiving_lot",
        "material_events",
        ["lot_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'RECEIVE'"),
    )
    op.create_table(
        "material_slices",
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("storage_location_id", sa.Uuid(), nullable=False),
        sa.Column("inspection", sa.String(length=16), server_default="PENDING", nullable=False),
        sa.Column("custody", sa.String(length=16), server_default="ON_SITE", nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("section_id", sa.Uuid(), nullable=True),
        sa.Column("system_id", sa.Uuid(), nullable=True),
        sa.Column("contractor_organization_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "custody = 'ON_SITE'", name=op.f("ck_material_slices_foundation_custody")
        ),
        sa.CheckConstraint(
            "inspection = 'PENDING'", name=op.f("ck_material_slices_foundation_inspection")
        ),
        sa.CheckConstraint(
            "contractor_organization_id IS NOT NULL OR "
            "num_nonnulls(location_id, section_id, system_id) = 0",
            name=op.f("ck_material_slices_reserve_without_destination"),
        ),
        sa.CheckConstraint(
            "quantity > 0 AND quantity < 100000000000000 AND scale(quantity) <= 6",
            name=op.f("ck_material_slices_quantity_exact"),
        ),
        sa.CheckConstraint(
            "system_id IS NULL OR section_id IS NOT NULL",
            name=op.f("ck_material_slices_system_needs_section"),
        ),
        sa.ForeignKeyConstraint(
            ["contractor_organization_id"],
            ["organizations.id"],
            name=op.f("fk_material_slices_contractor_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            name=op.f("fk_material_slices_event_id_lot_id_material_events"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            name=op.f("fk_material_slices_location_id_object_id_locations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            name=op.f("fk_material_slices_lot_id_object_id_project_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["section_id", "project_id"],
            ["sections.id", "sections.project_id"],
            name=op.f("fk_material_slices_section_id_project_id_sections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["storage_location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            name=op.f("fk_material_slices_storage_location_id_object_id_locations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["system_id", "section_id"],
            ["systems.id", "systems.section_id"],
            name=op.f("fk_material_slices_system_id_section_id_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_slices")),
        sa.UniqueConstraint("id", "lot_id", name=op.f("uq_material_slices_id_lot_id")),
        sa.UniqueConstraint(
            "id", "project_id", "object_id", name=op.f("uq_material_slices_id_project_id_object_id")
        ),
    )
    op.create_index(
        op.f("ix_material_slices_event_id"), "material_slices", ["event_id"], unique=False
    )
    op.create_table(
        "material_commands",
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("result_slice_id", sa.Uuid(), nullable=True),
        sa.Column("result_receipt_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_material_commands_digest_sha256")
        ),
        sa.CheckConstraint(
            "(operation = 'ALLOCATE' AND result_slice_id IS NOT NULL "
            "AND result_receipt_id IS NULL) "
            "OR (operation = 'RECEIPT_CONFIRM' AND result_receipt_id IS NOT NULL "
            "AND result_slice_id IS NULL)",
            name=op.f("ck_material_commands_foundation_operation"),
        ),
        sa.ForeignKeyConstraint(
            ["result_receipt_id", "project_id", "object_id"],
            ["material_receipts.id", "material_receipts.project_id", "material_receipts.object_id"],
            name=op.f(
                "fk_material_commands_result_receipt_id_project_id_object_id_material_receipts"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_material_commands_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_commands_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_slice_id", "project_id", "object_id"],
            ["material_slices.id", "material_slices.project_id", "material_slices.object_id"],
            name=op.f("fk_material_commands_result_slice_id_project_id_object_id_material_slices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_commands")),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "operation",
            "command_key",
            name=op.f("uq_material_commands_project_id_object_id_operation_command_key"),
        ),
    )
    op.create_foreign_key(
        "fk_material_events_source_slice_lot",
        "material_events",
        "material_slices",
        ["source_slice_id", "lot_id"],
        ["id", "lot_id"],
        ondelete="RESTRICT",
    )
    _install_guards()


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(
        "LOCK TABLE material_unit_rules, materials, material_orders, material_shipments, "
        "material_shipment_lines, material_intakes, material_receipts, material_receipt_lines, "
        "material_lots, material_events, material_slices, material_grants, material_commands "
        "IN ACCESS EXCLUSIVE MODE"
    )
    for table in (
        "materials",
        "material_unit_rules",
        "material_grants",
        "material_orders",
        "material_shipments",
        "material_intakes",
    ):
        if bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")):
            raise RuntimeError("Cannot downgrade while M13 materials data or grant history exists")
    op.drop_constraint("fk_material_events_source_slice_lot", "material_events", type_="foreignkey")
    op.drop_table("material_commands")
    op.drop_index(op.f("ix_material_slices_event_id"), table_name="material_slices")
    op.drop_table("material_slices")
    op.drop_index(
        "uq_material_events_receiving_lot",
        table_name="material_events",
        postgresql_where=sa.text("kind = 'RECEIVE'"),
    )
    op.drop_table("material_events")
    op.drop_table("material_lots")
    op.drop_table("material_receipt_lines")
    op.drop_table("material_receipts")
    op.drop_table("material_shipment_lines")
    op.drop_table("material_intakes")
    op.drop_index(
        "uq_material_grants_active_context",
        table_name="material_grants",
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_index(op.f("ix_material_grants_permission_code"), table_name="material_grants")
    op.drop_table("material_grants")
    op.drop_table("material_shipments")
    op.drop_table("material_orders")
    op.drop_table("materials")
    op.drop_table("material_unit_rules")
    op.execute(f"DELETE FROM permissions WHERE code IN ({PERMISSION_CODES})")
    for guard in ("validate_totals", "validate_row", "prevent_edit"):
        op.execute(f"DROP FUNCTION m13_{guard}()")


PERMISSION_CODES = (
    "'materials.access.manage', 'materials.view', 'materials.plan', 'materials.receipt.confirm', "
    "'materials.allocation.manage', 'materials.conversion.approve'"
)


def _install_guards() -> None:
    op.execute(
        f"INSERT INTO permissions (code, name) "
        f"SELECT code, code FROM unnest(ARRAY[{PERMISSION_CODES}]) AS code"
    )
    op.execute("""
        CREATE FUNCTION m13_prevent_edit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'material_grants' AND TG_OP = 'UPDATE' THEN
                IF OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND (
                    to_jsonb(OLD) - ARRAY['revoked_at', 'revoked_by_id', 'updated_at'] =
                    to_jsonb(NEW) - ARRAY['revoked_at', 'revoked_by_id', 'updated_at']
                ) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'M13 confirmed history is immutable'
                USING ERRCODE = '23514', CONSTRAINT = 'ck_material_history_immutable';
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION m13_validate_row() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            material_row materials%ROWTYPE;
            receipt_row material_receipts%ROWTYPE;
            lot_row material_lots%ROWTYPE;
            event_row material_events%ROWTYPE;
        BEGIN
            IF TG_TABLE_NAME = 'material_unit_rules' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM units WHERE id = NEW.unit_id AND archived_at IS NULL
                    AND scale(trim_scale(NEW.increment)) <= quantity_scale
                ) THEN
                    RAISE EXCEPTION 'Material rule exceeds the base unit precision'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_base_unit_precision';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_TABLE_NAME = 'material_grants' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM user_roles AS assignment
                    JOIN users AS grantee ON grantee.id = assignment.user_id
                    LEFT JOIN organizations AS org ON org.id = grantee.organization_id
                    WHERE assignment.id = NEW.assignment_id
                        AND assignment.delegated_from_user_id IS NULL
                        AND assignment.revoked_at IS NULL
                        AND assignment.valid_from <= clock_timestamp()
                        AND (assignment.valid_until IS NULL
                            OR assignment.valid_until > clock_timestamp())
                        AND grantee.status = 'ACTIVE' AND grantee.archived_at IS NULL
                        AND grantee.id <> NEW.granted_by_id
                        AND (org.kind IS NULL OR org.kind NOT IN ('CONTRACTOR', 'SUBCONTRACTOR')
                            OR (NEW.permission_code = 'materials.view'
                                AND NEW.contractor_organization_id = org.id))
                ) OR NEW.revoked_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Invalid Materials grant'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_grant_assignment';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_TABLE_NAME = 'material_receipts' THEN
                NEW.posting_transaction := pg_current_xact_id()::text;
                RETURN NEW;
            END IF;

            IF TG_TABLE_NAME = 'material_receipt_lines' THEN
                SELECT * INTO receipt_row FROM material_receipts WHERE id = NEW.receipt_id;
                IF receipt_row.posting_transaction IS DISTINCT FROM pg_current_xact_id()::text THEN
                    RAISE EXCEPTION 'Receipt is sealed'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_receipt_sealed';
                END IF;
                IF NEW.shipment_id IS NOT NULL AND NEW.shipment_id IS DISTINCT FROM (
                    SELECT shipment_id FROM material_intakes WHERE id = receipt_row.intake_id
                ) THEN
                    RAISE EXCEPTION 'Receipt line shipment differs from the intake'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_receipt_line_intake';
                END IF;
            ELSIF TG_TABLE_NAME = 'material_lots' THEN
                SELECT r.* INTO receipt_row FROM material_receipt_lines AS l
                JOIN material_receipts AS r ON r.id = l.receipt_id
                WHERE l.id = NEW.receipt_line_id;
                IF receipt_row.posting_transaction IS DISTINCT FROM pg_current_xact_id()::text THEN
                    RAISE EXCEPTION 'Receipt is sealed'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_receipt_sealed';
                END IF;
            ELSIF TG_TABLE_NAME IN ('material_events', 'material_slices') THEN
                -- A lot is the shared serialization root, including for direct writes.
                SELECT * INTO lot_row FROM material_lots WHERE id = NEW.lot_id FOR UPDATE;
                IF TG_TABLE_NAME = 'material_events' THEN
                    IF NEW.kind = 'ALLOCATE' AND NOT EXISTS (
                        SELECT 1 FROM material_slices
                        WHERE id = NEW.source_slice_id AND lot_id = NEW.lot_id
                    ) THEN
                        RAISE EXCEPTION 'Allocation requires an existing parent slice'
                            USING ERRCODE = '23514', CONSTRAINT = 'ck_material_slice_parent';
                    END IF;
                    RETURN NEW;
                END IF;
                SELECT * INTO event_row FROM material_events WHERE id = NEW.event_id;
                IF NOT FOUND OR event_row.lot_id IS DISTINCT FROM NEW.lot_id
                    OR NEW.storage_location_id IS DISTINCT FROM lot_row.receiving_location_id
                    OR (event_row.kind = 'RECEIVE' AND NEW.contractor_organization_id IS NOT NULL)
                THEN
                    RAISE EXCEPTION 'Invalid initial custody or slice provenance'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_slice_custody';
                END IF;
                IF NEW.contractor_organization_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM organizations WHERE id = NEW.contractor_organization_id
                        AND kind IN ('CONTRACTOR', 'SUBCONTRACTOR') AND archived_at IS NULL
                ) THEN
                    RAISE EXCEPTION 'Invalid contractor'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_slice_contractor';
                END IF;
                SELECT * INTO material_row FROM materials WHERE id = lot_row.material_id;
            END IF;

            IF TG_TABLE_NAME <> 'material_slices' THEN
                SELECT * INTO material_row FROM materials WHERE id = NEW.material_id;
            END IF;
            IF mod(NEW.quantity, material_row.unit_increment) <> 0 THEN
                RAISE EXCEPTION 'Quantity does not match the permitted unit increment'
                    USING ERRCODE = '23514', CONSTRAINT = 'ck_material_unit_increment';
            END IF;
            IF TG_TABLE_NAME = 'material_lots' THEN
                IF (material_row.batch_required AND nullif(btrim(NEW.batch_original), '') IS NULL)
                    OR (material_row.serial_required AND NEW.serial_original IS NULL)
                    OR (NEW.serial_original IS NOT NULL AND (
                        NEW.quantity <> 1 OR NOT material_row.indivisible
                        OR material_row.unit_increment <> 1
                    ))
                THEN
                    RAISE EXCEPTION 'Invalid batch or serial provenance'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_lot_traceability';
                END IF;
                NEW.serial_key := lower(btrim(NEW.serial_original));
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION m13_validate_totals() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            target_event material_events%ROWTYPE;
            expected numeric;
            actual numeric;
        BEGIN
            IF TG_TABLE_NAME = 'material_receipts' THEN
                IF NOT EXISTS (SELECT 1 FROM material_receipt_lines WHERE receipt_id = NEW.id) THEN
                    RAISE EXCEPTION 'A confirmed receipt requires lines'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_receipt_lines';
                END IF;
                RETURN NULL;
            END IF;
            IF TG_TABLE_NAME = 'material_receipt_lines' THEN
                SELECT coalesce(sum(quantity), 0) INTO actual
                FROM material_lots WHERE receipt_line_id = NEW.id;
                expected := NEW.quantity;
            ELSIF TG_TABLE_NAME = 'material_lots' THEN
                IF NOT EXISTS (
                    SELECT 1 FROM material_events WHERE lot_id = NEW.id AND kind = 'RECEIVE'
                ) THEN
                    RAISE EXCEPTION 'Lot requires initial custody'
                        USING ERRCODE = '23514', CONSTRAINT = 'ck_material_lot_initial';
                END IF;
                RETURN NULL;
            ELSE
                IF TG_TABLE_NAME = 'material_events' THEN
                    target_event := NEW;
                ELSE
                    SELECT * INTO target_event FROM material_events WHERE id = NEW.event_id;
                END IF;
                IF target_event.kind = 'RECEIVE' THEN
                    SELECT quantity INTO expected FROM material_lots WHERE id = target_event.lot_id;
                ELSE
                    SELECT quantity INTO expected FROM material_slices
                    WHERE id = target_event.source_slice_id;
                END IF;
                SELECT coalesce(sum(quantity), 0) INTO actual FROM material_slices
                WHERE event_id = target_event.id;
            END IF;
            IF actual IS DISTINCT FROM expected THEN
                RAISE EXCEPTION 'Material portions must conserve quantity'
                    USING ERRCODE = '23514', CONSTRAINT = 'ck_material_quantity_conservation';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    for table in (
        "material_shipments",
        "material_shipment_lines",
        "material_grants",
        "material_orders",
        "materials",
        "material_unit_rules",
        "material_intakes",
        "material_receipts",
        "material_receipt_lines",
        "material_lots",
        "material_events",
        "material_slices",
        "material_commands",
    ):
        op.execute(
            f"CREATE TRIGGER m13_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
        )
        op.execute(
            f"CREATE TRIGGER m13_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
        )
    for table in (
        "material_shipment_lines",
        "material_unit_rules",
        "material_grants",
        "material_receipts",
        "material_receipt_lines",
        "material_lots",
        "material_events",
        "material_slices",
    ):
        op.execute(
            f"CREATE TRIGGER m13_validate_row BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_validate_row()"
        )
    for table in (
        "material_receipts",
        "material_receipt_lines",
        "material_lots",
        "material_events",
        "material_slices",
    ):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER m13_validate_totals AFTER INSERT ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION m13_validate_totals()"
        )

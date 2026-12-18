"""M13 incoming inspection

Revision ID: 0019_m13_inspection
Revises: 0018_m13_receiving
Create Date: 2026-12-13 19:45:24.196339
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0019_m13_inspection"
down_revision: str | Sequence[str] | None = "0018_m13_receiving"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inspection_profiles",
        sa.Column("lot_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("requirements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint("version > 0", name=op.f("ck_inspection_profiles_version_positive")),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_inspection_profiles_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            name=op.f("fk_inspection_profiles_lot_id_object_id_project_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_inspection_profiles_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspection_profiles")),
        sa.UniqueConstraint(
            "id",
            "project_id",
            "object_id",
            name=op.f("uq_inspection_profiles_id_project_id_object_id"),
        ),
        sa.UniqueConstraint(
            "object_id", "command_key", name=op.f("uq_inspection_profiles_object_id_command_key")
        ),
        sa.UniqueConstraint(
            "lot_id",
            "version",
            name=op.f("uq_inspection_profiles_lot_id_version"),
        ),
    )
    op.create_table(
        "inspection_records",
        sa.Column("sequence", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("predecessor_id", sa.Uuid(), nullable=True),
        sa.Column("result_slice_id", sa.Uuid(), nullable=True),
        sa.Column("result_event_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "(kind = 'decide') = (result_event_id IS NOT NULL AND result_slice_id IS NOT NULL) "
            "AND (result_event_id IS NULL) = (result_slice_id IS NULL)",
            name=op.f("ck_inspection_records_decision_result"),
        ),
        sa.CheckConstraint(
            "kind IN ('assign', 'documents', 'customer', 'decide', 'resolve')",
            name=op.f("ck_inspection_records_kind_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_inspection_records_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            name=op.f("fk_inspection_records_lot_id_object_id_project_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_id", "lot_id"],
            ["inspection_records.id", "inspection_records.lot_id"],
            name=op.f("fk_inspection_records_predecessor_id_lot_id_inspection_records"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id", "project_id", "object_id"],
            [
                "inspection_profiles.id",
                "inspection_profiles.project_id",
                "inspection_profiles.object_id",
            ],
            name=op.f("fk_inspection_records_profile_id_project_id_object_id_inspection_profiles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            name=op.f("fk_inspection_records_result_event_id_lot_id_material_events"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_slice_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            name=op.f("fk_inspection_records_result_slice_id_lot_id_material_slices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["subject_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            name=op.f("fk_inspection_records_subject_id_lot_id_material_slices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspection_records")),
        sa.UniqueConstraint("id", "lot_id", name=op.f("uq_inspection_records_id_lot_id")),
        sa.UniqueConstraint(
            "object_id",
            "kind",
            "command_key",
            name=op.f("uq_inspection_records_object_id_kind_command_key"),
        ),
        sa.UniqueConstraint("result_event_id", name=op.f("uq_inspection_records_result_event_id")),
        sa.UniqueConstraint("sequence", name=op.f("uq_inspection_records_sequence")),
    )
    op.create_index(
        op.f("ix_inspection_records_lot_id"), "inspection_records", ["lot_id"], unique=False
    )
    _constraints(True)
    op.execute(
        f"INSERT INTO permissions (code, name) SELECT code, code "
        f"FROM unnest(ARRAY[{INSPECTION_CODES}]) AS code"
    )
    _guards()


def downgrade() -> None:
    op.execute(
        "LOCK TABLE material_events, material_slices, inspection_profiles, "
        "inspection_records, material_grants IN ACCESS EXCLUSIVE MODE"
    )
    connection = op.get_bind()
    if connection.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM inspection_profiles) "
            "OR EXISTS(SELECT 1 FROM inspection_records) "
            f"OR EXISTS(SELECT 1 FROM material_grants "
            f"WHERE permission_code IN ({INSPECTION_CODES}))"
        )
    ):
        raise RuntimeError("Cannot downgrade while inspection data or grants exist")
    op.execute("DROP TRIGGER m13_receipt_line_requires_stock ON material_receipt_lines")
    op.execute("DROP TRIGGER m13_inspection_slice_scope ON material_slices")
    op.execute("DROP TRIGGER m13_inspection_event_proof ON material_events")
    op.execute("DROP TRIGGER m13_inspection_event_proof ON inspection_records")
    for guard in (
        "receipt_line_requires_stock",
        "inspection_slice_scope",
        "inspection_event_proof",
    ):
        op.execute(f"DROP FUNCTION m13_{guard}()")
    op.execute(f"DELETE FROM permissions WHERE code IN ({INSPECTION_CODES})")
    _constraints(False)

    op.drop_index(op.f("ix_inspection_records_lot_id"), table_name="inspection_records")
    op.drop_table("inspection_records")
    op.drop_table("inspection_profiles")


OLD_CODES = (
    "'materials.access.manage', 'materials.view', 'materials.plan', 'materials.receipt.confirm', "
    "'materials.allocation.manage', 'materials.conversion.approve', 'materials.logistics.manage', "
    "'materials.readiness.confirm', 'materials.exception.approve', "
    "'materials.logistics.policy.manage', 'materials.receipt.exception.approve'"
)
INSPECTION_CODES = (
    "'materials.inspection.assign', 'materials.inspection.decide', "
    "'materials.inspection.documents', 'materials.inspection.customer', "
    "'materials.inspection.export'"
)


def _constraints(upgrade: bool) -> None:
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    codes = f"{OLD_CODES}, {INSPECTION_CODES}" if upgrade else OLD_CODES
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({codes})"
    )
    op.drop_constraint(op.f("ck_material_events_source_for_kind"), "material_events", type_="check")
    changed = "kind IN ('ALLOCATE', 'INSPECT')" if upgrade else "kind = 'ALLOCATE'"
    op.create_check_constraint(
        "source_for_kind",
        "material_events",
        f"(kind = 'RECEIVE' AND source_slice_id IS NULL) "
        f"OR ({changed} AND source_slice_id IS NOT NULL)",
    )
    old = "foundation_inspection" if upgrade else "inspection_allowed"
    new = "inspection_allowed" if upgrade else "foundation_inspection"
    op.drop_constraint(op.f(f"ck_material_slices_{old}"), "material_slices", type_="check")
    op.create_check_constraint(
        new,
        "material_slices",
        "inspection IN ('PENDING','APPROVED','HOLD','REJECTED')"
        if upgrade
        else "inspection = 'PENDING'",
    )


def _guards() -> None:
    for table in ("inspection_profiles", "inspection_records"):
        op.execute(
            f"CREATE TRIGGER m13_inspection_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
        )
        op.execute(
            f"CREATE TRIGGER m13_inspection_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
        )
    op.execute("""
        CREATE FUNCTION m13_receipt_line_requires_stock() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM material_receipts WHERE id = NEW.receipt_id AND stock_accepted
            ) THEN
                RAISE EXCEPTION 'A non-stock receipt cannot acquire stock lines'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION m13_inspection_slice_scope() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            e material_events%ROWTYPE;
            parent material_slices%ROWTYPE;
        BEGIN
            SELECT * INTO e FROM material_events WHERE id = NEW.event_id;
            IF e.kind = 'RECEIVE' AND NEW.inspection <> 'PENDING' THEN
                RAISE EXCEPTION 'Receiving portions must start pending' USING ERRCODE = '23514';
            END IF;
            IF e.kind IN ('ALLOCATE', 'INSPECT') THEN
                SELECT * INTO parent FROM material_slices WHERE id = e.source_slice_id;
                IF NOT FOUND OR NEW.storage_location_id <> parent.storage_location_id
                    OR NEW.custody <> parent.custody
                THEN
                    RAISE EXCEPTION 'Portion custody or provenance changed' USING ERRCODE = '23514';
                END IF;
                IF e.kind = 'ALLOCATE' AND NEW.inspection <> parent.inspection THEN
                    RAISE EXCEPTION 'Allocation cannot change inspection' USING ERRCODE = '23514';
                END IF;
                IF e.kind = 'INSPECT' AND (
                    ROW(NEW.location_id, NEW.section_id, NEW.system_id,
                        NEW.contractor_organization_id)
                    IS DISTINCT FROM
                    ROW(parent.location_id, parent.section_id, parent.system_id,
                        parent.contractor_organization_id)
                ) THEN
                    RAISE EXCEPTION 'Inspection cannot change allocation' USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION m13_inspection_event_proof() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            e material_events%ROWTYPE;
            record_row inspection_records%ROWTYPE;
        BEGIN
            IF TG_TABLE_NAME = 'material_events' THEN
                e := NEW;
                IF e.kind <> 'INSPECT' THEN RETURN NULL; END IF;
                SELECT * INTO record_row FROM inspection_records WHERE result_event_id = e.id;
            ELSE
                IF NEW.kind <> 'decide' THEN RETURN NULL; END IF;
                record_row := NEW;
                SELECT * INTO e FROM material_events WHERE id = NEW.result_event_id;
            END IF;
            IF record_row.id IS NULL OR e.kind IS DISTINCT FROM 'INSPECT'
                OR record_row.subject_id IS DISTINCT FROM e.source_slice_id
                OR record_row.actor_id IS DISTINCT FROM e.actor_id
                OR NOT EXISTS (
                    SELECT 1 FROM inspection_profiles p
                    WHERE p.id = record_row.profile_id AND p.lot_id = e.lot_id
                )
                OR NOT EXISTS (
                    SELECT 1 FROM material_slices s
                    WHERE s.event_id = e.id AND s.id = record_row.result_slice_id
                    AND s.inspection = record_row.payload->>'disposition'
                    AND s.quantity = (record_row.payload->>'quantity')::numeric
                ) OR EXISTS (
                    SELECT 1 FROM material_slices s
                    JOIN material_slices p ON p.id = e.source_slice_id
                    WHERE s.event_id = e.id AND s.id <> record_row.result_slice_id
                    AND s.inspection <> p.inspection
                )
            THEN
                RAISE EXCEPTION 'Inspection portion requires exact decision provenance'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_receipt_line_requires_stock BEFORE INSERT ON material_receipt_lines "
        "FOR EACH ROW EXECUTE FUNCTION m13_receipt_line_requires_stock()"
    )
    op.execute(
        "CREATE TRIGGER m13_inspection_slice_scope BEFORE INSERT ON material_slices "
        "FOR EACH ROW EXECUTE FUNCTION m13_inspection_slice_scope()"
    )
    for table in ("material_events", "inspection_records"):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER m13_inspection_event_proof AFTER INSERT ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION m13_inspection_event_proof()"
        )

"""M13 planning logistics

Revision ID: 0017_m13_planning
Revises: 0016_m13_foundation
Create Date: 2026-12-13 10:12:00.534324
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0017_m13_planning"
down_revision: str | Sequence[str] | None = "0016_m13_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "material_order_lines",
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
            name=op.f("ck_material_order_lines_quantity_exact"),
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name=op.f("fk_material_order_lines_material_id_materials"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "object_id"],
            ["material_orders.id", "material_orders.object_id"],
            name=op.f("fk_material_order_lines_order_id_object_id_material_orders"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_order_lines")),
        sa.UniqueConstraint(
            "id",
            "order_id",
            "object_id",
            "material_id",
            name=op.f("uq_material_order_lines_id_order_id_object_id_material_id"),
        ),
    )
    op.create_index(
        op.f("ix_material_order_lines_order_id"), "material_order_lines", ["order_id"], unique=False
    )
    op.create_table(
        "material_planning_events",
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("policy_version", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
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
            "(kind = 'policy') = (policy_version IS NOT NULL) AND "
            "((kind IN ('policy', 'order')) = (shipment_id IS NULL))",
            name=op.f("ck_material_planning_events_event_shape"),
        ),
        sa.CheckConstraint(
            "digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_material_planning_events_digest_sha256")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name=op.f("ck_material_planning_events_payload_object"),
        ),
        sa.CheckConstraint(
            "(shipment_id IS NULL) = (version IS NULL) AND "
            "(version IS NULL OR version > 0) AND (policy_version IS NULL OR policy_version > 0)",
            name=op.f("ck_material_planning_events_version_shape"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_material_planning_events_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_planning_events_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            name=op.f("fk_material_planning_events_shipment_id_object_id_material_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_planning_events")),
        sa.UniqueConstraint(
            "object_id",
            "policy_version",
            name=op.f("uq_material_planning_events_object_id_policy_version"),
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "kind",
            "command_key",
            name=op.f("uq_material_planning_events_project_id_object_id_kind_command_key"),
        ),
        sa.UniqueConstraint(
            "shipment_id", "version", name=op.f("uq_material_planning_events_shipment_id_version")
        ),
    )
    op.create_table(
        "material_planned_lines",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=False),
        sa.Column("order_line_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("material_id", sa.Uuid(), nullable=False),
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
            "system_id IS NULL OR section_id IS NOT NULL",
            name=op.f("ck_material_planned_lines_system_needs_section"),
        ),
        sa.ForeignKeyConstraint(
            ["contractor_organization_id"],
            ["organizations.id"],
            name=op.f("fk_material_planned_lines_contractor_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["location_id", "object_id"],
            ["locations.id", "locations.object_id"],
            name=op.f("fk_material_planned_lines_location_id_object_id_locations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_planned_lines_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_line_id", "order_id", "object_id", "material_id"],
            [
                "material_order_lines.id",
                "material_order_lines.order_id",
                "material_order_lines.object_id",
                "material_order_lines.material_id",
            ],
            name=op.f(
                "fk_material_planned_lines_order_line_id_order_id_object_id_material_id_material_order_lines"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["section_id", "project_id"],
            ["sections.id", "sections.project_id"],
            name=op.f("fk_material_planned_lines_section_id_project_id_sections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            name=op.f("fk_material_planned_lines_shipment_id_object_id_material_shipments"),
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
                "fk_material_planned_lines_shipment_line_id_shipment_id_material_id_material_shipment_lines"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["system_id", "section_id"],
            ["systems.id", "systems.section_id"],
            name=op.f("fk_material_planned_lines_system_id_section_id_systems"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_planned_lines")),
        sa.UniqueConstraint(
            "shipment_line_id", name=op.f("uq_material_planned_lines_shipment_line_id")
        ),
    )
    op.create_index(
        op.f("ix_material_planned_lines_order_line_id"),
        "material_planned_lines",
        ["order_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_material_planned_lines_shipment_id"),
        "material_planned_lines",
        ["shipment_id"],
        unique=False,
    )
    _set_permissions(NEW_CODES)
    op.execute(
        f"INSERT INTO permissions (code, name) SELECT code, code "
        f"FROM unnest(ARRAY[{NEW_CODES}]) AS code"
    )
    _guards()


def downgrade() -> None:
    op.execute(
        "LOCK TABLE material_order_lines, material_planning_events, material_planned_lines, "
        "material_grants IN ACCESS EXCLUSIVE MODE"
    )
    connection = op.get_bind()
    for table in ("material_order_lines", "material_planning_events", "material_planned_lines"):
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")):
            raise RuntimeError("Cannot downgrade while M13 planning history exists")
    if connection.scalar(
        sa.text(
            f"SELECT EXISTS (SELECT 1 FROM material_grants WHERE permission_code IN ({NEW_CODES}))"
        )
    ):
        raise RuntimeError("Cannot downgrade while M13 planning grant history exists")
    op.execute(f"DELETE FROM permissions WHERE code IN ({NEW_CODES})")
    _set_permissions("")

    op.drop_index(
        op.f("ix_material_planned_lines_shipment_id"), table_name="material_planned_lines"
    )
    op.drop_index(
        op.f("ix_material_planned_lines_order_line_id"), table_name="material_planned_lines"
    )
    op.drop_table("material_planned_lines")
    op.drop_table("material_planning_events")
    op.drop_index(op.f("ix_material_order_lines_order_id"), table_name="material_order_lines")
    op.drop_table("material_order_lines")
    op.execute("DROP FUNCTION m13_validate_planned_line()")


OLD_CODES = (
    "'materials.access.manage', 'materials.view', 'materials.plan', 'materials.receipt.confirm', "
    "'materials.allocation.manage', 'materials.conversion.approve'"
)
NEW_CODES = (
    "'materials.logistics.manage', 'materials.readiness.confirm', 'materials.exception.approve', "
    "'materials.logistics.policy.manage'"
)


def _set_permissions(extra: str) -> None:
    codes = f"{OLD_CODES}, {extra}" if extra else OLD_CODES
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({codes})"
    )


def _guards() -> None:
    for table in ("material_order_lines", "material_planning_events", "material_planned_lines"):
        op.execute(
            f"CREATE TRIGGER m13_planning_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
        )
        op.execute(
            f"CREATE TRIGGER m13_planning_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
        )
    op.execute("""
        CREATE FUNCTION m13_validate_planned_line() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            ordered numeric;
            shipment_quantity numeric;
            reserved numeric;
        BEGIN
            IF TG_TABLE_NAME = 'material_order_lines' THEN
                IF mod(NEW.quantity, (SELECT unit_increment FROM materials
                                     WHERE id = NEW.material_id)) <> 0 THEN
                    RAISE EXCEPTION 'Invalid order unit increment' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            SELECT quantity INTO ordered FROM material_order_lines
                WHERE id = NEW.order_line_id FOR UPDATE;
            SELECT quantity INTO shipment_quantity FROM material_shipment_lines
                WHERE id = NEW.shipment_line_id AND shipment_id = NEW.shipment_id
                AND order_id = NEW.order_id AND object_id = NEW.object_id
                AND material_id = NEW.material_id;
            IF shipment_quantity IS NULL THEN
                RAISE EXCEPTION 'Invalid shipment source line' USING ERRCODE = '23514';
            END IF;
            IF NEW.contractor_organization_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM organizations WHERE id = NEW.contractor_organization_id
                AND kind IN ('CONTRACTOR', 'SUBCONTRACTOR') AND archived_at IS NULL
            ) THEN
                RAISE EXCEPTION 'Invalid planned contractor' USING ERRCODE = '23514';
            END IF;
            SELECT coalesce(sum(sl.quantity), 0) INTO reserved
            FROM material_planned_lines p
            JOIN material_shipment_lines sl ON sl.id = p.shipment_line_id
            WHERE p.order_line_id = NEW.order_line_id AND NOT EXISTS (
                SELECT 1 FROM material_planning_events e WHERE e.shipment_id = p.shipment_id
                AND e.kind = 'cancel' AND e.payload->'release_planned' = 'true'::jsonb
            );
            IF reserved + shipment_quantity > ordered THEN
                RAISE EXCEPTION 'Planned quantity exceeds the order line' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    for table in ("material_order_lines", "material_planned_lines"):
        op.execute(
            f"CREATE TRIGGER m13_validate_planned_line BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_validate_planned_line()"
        )

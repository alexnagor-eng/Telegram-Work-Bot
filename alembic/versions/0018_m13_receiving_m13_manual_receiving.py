"""M13 manual receiving

Revision ID: 0018_m13_receiving
Revises: 0017_m13_planning
Create Date: 2026-12-13 10:34:50.583959
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0018_m13_receiving"
down_revision: str | Sequence[str] | None = "0017_m13_planning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "material_conversion_versions",
        sa.Column("material_id", sa.UUID(), nullable=False),
        sa.Column("source_unit_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("numerator", sa.BigInteger(), nullable=False),
        sa.Column("denominator", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("evidence", sa.String(length=500), nullable=False),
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
            "btrim(evidence) <> ''", name=op.f("ck_material_conversion_versions_evidence_present")
        ),
        sa.CheckConstraint(
            "version > 0 AND numerator > 0 AND denominator > 0",
            name=op.f("ck_material_conversion_versions_ratio_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_material_conversion_versions_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            name=op.f("fk_material_conversion_versions_material_id_materials"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_material_conversion_versions_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_unit_id"],
            ["units.id"],
            name=op.f("fk_material_conversion_versions_source_unit_id_units"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_conversion_versions")),
        sa.UniqueConstraint(
            "object_id",
            "material_id",
            "source_unit_id",
            "version",
            name=op.f(
                "uq_material_conversion_versions_object_id_material_id_source_unit_id_version"
            ),
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "command_key",
            name=op.f("uq_material_conversion_versions_project_id_object_id_command_key"),
        ),
    )
    op.create_table(
        "receipt_intake_identities",
        sa.Column("supplier_id", sa.UUID(), nullable=False),
        sa.Column("handover_key", sa.Text(), nullable=False),
        sa.Column("evidence_key", sa.String(500), nullable=False),
        sa.Column("handover_reference", sa.String(length=255), nullable=False),
        sa.Column("handover_evidence", sa.String(length=500), nullable=False),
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
            "btrim(handover_key) <> ''",
            name=op.f("ck_receipt_intake_identities_handover_key_nonempty"),
        ),
        sa.ForeignKeyConstraint(
            ["id", "object_id"],
            ["material_intakes.id", "material_intakes.object_id"],
            name=op.f("fk_receipt_intake_identities_id_object_id_material_intakes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_receipt_intake_identities_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["organizations.id"],
            name=op.f("fk_receipt_intake_identities_supplier_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_receipt_intake_identities")),
        sa.UniqueConstraint(
            "id",
            "project_id",
            "object_id",
            name=op.f("uq_receipt_intake_identities_id_project_id_object_id"),
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "supplier_id",
            "evidence_key",
            name="uq_receipt_intake_evidence",
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "supplier_id",
            "handover_key",
            name=op.f("uq_receipt_intake_identities_project_id_object_id_supplier_id_handover_key"),
        ),
    )
    op.create_table(
        "receipt_draft_versions",
        sa.Column("intake_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("document_keys", postgresql.ARRAY(sa.Text()), nullable=False),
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
            "digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_receipt_draft_versions_digest_sha256")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name=op.f("ck_receipt_draft_versions_payload_object"),
        ),
        sa.CheckConstraint(
            "operation IN ('RESERVE', 'REVISE')",
            name=op.f("ck_receipt_draft_versions_operation_allowed"),
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_receipt_draft_versions_version_positive")),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_receipt_draft_versions_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["intake_id", "project_id", "object_id"],
            [
                "receipt_intake_identities.id",
                "receipt_intake_identities.project_id",
                "receipt_intake_identities.object_id",
            ],
            name=op.f(
                "fk_receipt_draft_versions_intake_id_project_id_object_id_receipt_intake_identities"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_receipt_draft_versions")),
        sa.UniqueConstraint(
            "id",
            "intake_id",
            "project_id",
            "object_id",
            name=op.f("uq_receipt_draft_versions_id_intake_id_project_id_object_id"),
        ),
        sa.UniqueConstraint(
            "id",
            "project_id",
            "object_id",
            name=op.f("uq_receipt_draft_versions_id_project_id_object_id"),
        ),
        sa.UniqueConstraint(
            "intake_id", "version", name=op.f("uq_receipt_draft_versions_intake_id_version")
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "operation",
            "command_key",
            name=op.f("uq_receipt_draft_versions_project_id_object_id_operation_command_key"),
        ),
    )
    op.create_table(
        "receipt_exception_approvals",
        sa.Column("draft_version_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("requires_object_scope", sa.Boolean(), nullable=False),
        sa.Column("coverage_digest", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("evidence", sa.String(length=500), nullable=False),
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
            "btrim(reason) <> '' AND btrim(evidence) <> ''",
            name=op.f("ck_receipt_exception_approvals_provenance_present"),
        ),
        sa.CheckConstraint(
            "coverage_digest ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_receipt_exception_approvals_coverage_sha256"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_receipt_exception_approvals_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["draft_version_id", "project_id", "object_id"],
            [
                "receipt_draft_versions.id",
                "receipt_draft_versions.project_id",
                "receipt_draft_versions.object_id",
            ],
            name=op.f(
                "fk_receipt_exception_approvals_draft_version_id_project_id_object_id_receipt_draft_versions"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_receipt_exception_approvals")),
        sa.UniqueConstraint(
            "draft_version_id", name=op.f("uq_receipt_exception_approvals_draft_version_id")
        ),
        sa.UniqueConstraint(
            "project_id",
            "object_id",
            "command_key",
            name=op.f("uq_receipt_exception_approvals_project_id_object_id_command_key"),
        ),
    )
    op.add_column(
        "material_lots",
        sa.Column("damaged", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("material_receipts", sa.Column("draft_version_id", sa.Uuid(), nullable=True))
    op.add_column(
        "material_receipts",
        sa.Column("stock_accepted", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.create_unique_constraint(
        op.f("uq_material_receipts_draft_version_id"), "material_receipts", ["draft_version_id"]
    )
    op.create_foreign_key(
        op.f(
            "fk_material_receipts_draft_version_id_intake_id_project_id_object_id_receipt_draft_versions"
        ),
        "material_receipts",
        "receipt_draft_versions",
        ["draft_version_id", "intake_id", "project_id", "object_id"],
        ["id", "intake_id", "project_id", "object_id"],
        ondelete="RESTRICT",
    )
    op.add_column("material_receipts", sa.Column("confirmation", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "rejected_provenance", "material_receipts", "stock_accepted OR draft_version_id IS NOT NULL"
    )
    op.create_check_constraint(
        "confirmation_provenance",
        "material_receipts",
        "(draft_version_id IS NULL) = (confirmation IS NULL)",
    )
    _permission(True)
    _guards()


def downgrade() -> None:
    op.execute(
        "LOCK TABLE receipt_intake_identities, receipt_draft_versions, "
        "receipt_exception_approvals, "
        "material_conversion_versions, material_receipts, material_lots, material_grants "
        "IN ACCESS EXCLUSIVE MODE"
    )
    bind = op.get_bind()
    for table in NEW_TABLES:
        if bind.scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
            raise RuntimeError("Cannot downgrade while manual receipt history exists")
    if bind.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM material_lots WHERE damaged) OR "
            f"EXISTS(SELECT 1 FROM material_grants WHERE permission_code = '{NEW_PERMISSION}')"
        )
    ):
        raise RuntimeError("Cannot downgrade while receipt damage or grant history exists")
    _permission(False)
    op.execute("DROP TRIGGER m13_manual_receipt_parent ON material_receipts")
    op.execute("DROP TRIGGER m13_validate_totals ON material_receipts")
    op.execute("DROP TRIGGER m13_manual_draft_parent ON receipt_draft_versions")
    op.execute("DROP TRIGGER m13_manual_approval_parent ON receipt_exception_approvals")
    op.execute("DROP FUNCTION m13_validate_receiving_parent()")
    op.execute("DROP FUNCTION m13_validate_receipt_posting()")
    op.execute(
        "CREATE CONSTRAINT TRIGGER m13_validate_totals AFTER INSERT ON material_receipts "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION m13_validate_totals()"
    )
    op.drop_constraint(
        op.f("ck_material_receipts_confirmation_provenance"), "material_receipts", type_="check"
    )
    op.drop_constraint(
        op.f("ck_material_receipts_rejected_provenance"), "material_receipts", type_="check"
    )
    op.drop_column("material_receipts", "confirmation")

    op.drop_constraint(
        op.f(
            "fk_material_receipts_draft_version_id_intake_id_project_id_object_id_receipt_draft_versions"
        ),
        "material_receipts",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("uq_material_receipts_draft_version_id"), "material_receipts", type_="unique"
    )
    op.drop_column("material_receipts", "stock_accepted")
    op.drop_column("material_receipts", "draft_version_id")
    op.drop_column("material_lots", "damaged")
    op.drop_table("receipt_exception_approvals")
    op.drop_table("receipt_draft_versions")
    op.drop_table("receipt_intake_identities")
    op.drop_table("material_conversion_versions")


NEW_TABLES = (
    "material_conversion_versions",
    "receipt_intake_identities",
    "receipt_draft_versions",
    "receipt_exception_approvals",
)
OLD_PERMISSIONS = (
    "'materials.access.manage', 'materials.view', 'materials.plan', 'materials.receipt.confirm', "
    "'materials.allocation.manage', 'materials.conversion.approve', 'materials.logistics.manage', "
    "'materials.readiness.confirm', 'materials.exception.approve', "
    "'materials.logistics.policy.manage'"
)
NEW_PERMISSION = "materials.receipt.exception.approve"


def _permission(upgrade: bool) -> None:
    if upgrade:
        op.execute(
            f"INSERT INTO permissions (code, name) VALUES ('{NEW_PERMISSION}', '{NEW_PERMISSION}')"
        )
    else:
        op.execute(f"DELETE FROM permissions WHERE code = '{NEW_PERMISSION}'")
    codes = f"{OLD_PERMISSIONS}, '{NEW_PERMISSION}'" if upgrade else OLD_PERMISSIONS
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({codes})"
    )


def _guards() -> None:
    for table in NEW_TABLES:
        op.execute(
            f"CREATE TRIGGER m13_receiving_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
        )
        op.execute(
            f"CREATE TRIGGER m13_receiving_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
        )
    op.execute("""
        CREATE FUNCTION m13_validate_receiving_parent() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            approved_intake uuid;
            count_actor uuid;
            latest_id uuid;
            latest_version integer;
        BEGIN
            IF TG_TABLE_NAME = 'receipt_exception_approvals' THEN
                SELECT d.intake_id, i.counted_by_id INTO approved_intake, count_actor
                FROM receipt_draft_versions d JOIN material_intakes i ON i.id = d.intake_id
                WHERE d.id = NEW.draft_version_id;
                IF NEW.actor_id = count_actor OR EXISTS (
                    SELECT 1 FROM receipt_draft_versions
                    WHERE intake_id = approved_intake AND actor_id = NEW.actor_id
                ) THEN
                    RAISE EXCEPTION 'Receipt approval requires independence'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            PERFORM 1 FROM material_intakes WHERE id = NEW.intake_id FOR UPDATE;
            SELECT id, version INTO latest_id, latest_version FROM receipt_draft_versions
                WHERE intake_id = NEW.intake_id ORDER BY version DESC LIMIT 1;
            IF TG_TABLE_NAME = 'receipt_draft_versions' THEN
                IF NEW.version <> coalesce(latest_version, 0) + 1
                   OR (NEW.version = 1) <> (NEW.operation = 'RESERVE')
                   OR EXISTS (SELECT 1 FROM material_receipts WHERE intake_id = NEW.intake_id)
                THEN
                    RAISE EXCEPTION 'Invalid or sealed receipt revision' USING ERRCODE = '23514';
                END IF;
            ELSIF EXISTS (SELECT 1 FROM receipt_intake_identities WHERE id = NEW.intake_id)
                  AND (NEW.draft_version_id IS NULL
                       OR NEW.draft_version_id IS DISTINCT FROM latest_id)
            THEN
                RAISE EXCEPTION 'Receipt requires the current count revision'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION m13_validate_receipt_posting() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.stock_accepted <> EXISTS (
                SELECT 1 FROM material_receipt_lines WHERE receipt_id = NEW.id
            ) THEN
                RAISE EXCEPTION 'Receipt stock outcome does not match its inventory lines'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.draft_version_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM material_commands WHERE result_receipt_id = NEW.id
                    AND operation = 'RECEIPT_CONFIRM' AND actor_id = NEW.confirmed_by_id
            ) THEN
                RAISE EXCEPTION 'Manual receipt requires its scoped command result'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_manual_receipt_parent BEFORE INSERT ON material_receipts "
        "FOR EACH ROW EXECUTE FUNCTION m13_validate_receiving_parent()"
    )
    op.execute(
        "CREATE TRIGGER m13_manual_draft_parent BEFORE INSERT ON receipt_draft_versions "
        "FOR EACH ROW EXECUTE FUNCTION m13_validate_receiving_parent()"
    )
    op.execute(
        "CREATE TRIGGER m13_manual_approval_parent BEFORE INSERT ON receipt_exception_approvals "
        "FOR EACH ROW EXECUTE FUNCTION m13_validate_receiving_parent()"
    )
    op.execute("DROP TRIGGER m13_validate_totals ON material_receipts")
    op.execute(
        "CREATE CONSTRAINT TRIGGER m13_validate_totals AFTER INSERT ON material_receipts "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION m13_validate_receipt_posting()"
    )

"""Protect lot purpose before issue and require explicit Materials exports."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0025_m13_purpose_export"
down_revision: str | Sequence[str] | None = "0024_m13_web"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "material_lot_purposes"
CORE = (
    "access.manage",
    "view",
    "plan",
    "receipt.confirm",
    "allocation.manage",
    "conversion.approve",
    "logistics.manage",
    "readiness.confirm",
    "exception.approve",
    "logistics.policy.manage",
    "receipt.exception.approve",
    "inspection.assign",
    "inspection.decide",
    "inspection.documents",
    "inspection.customer",
    "inspection.export",
    "stock.move",
    "stock.issue",
    "stock.return",
    "transfer.acknowledge",
    "stock.correct",
    "stock.correct.approve",
    "journal.edit",
    "journal.approve",
    "journal.export",
)
DOCUMENT = ("document.upload", "document.view", "document.review")


def confirmed(alias: str) -> str:
    return f"""EXISTS (
        SELECT 1 FROM material_events e JOIN material_slices s ON s.id={alias}.result_slice_id
        WHERE e.id={alias}.event_id AND e.lot_id={alias}.lot_id AND e.kind='ISSUE'
          AND e.source_slice_id={alias}.subject_id AND s.lot_id={alias}.lot_id
          AND s.event_id=e.id AND s.custody='WITH_CONTRACTOR'
    )"""


def grant_guard(*, export: bool) -> None:
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    codes = CORE + DOCUMENT + ("chat.manage", "document.handover") + (("export",) if export else ())
    values = ", ".join("'materials." + code + "'" for code in codes)
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({values})"
    )


def contractor_export_guard(*, export: bool) -> None:
    old = (
        "NEW.permission_code IN ('materials.view', 'materials.transfer.acknowledge', "
        "'materials.document.view')"
    )
    new = old[:-1] + ", 'materials.export')"
    before, after = (old, new) if export else (new, old)
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('m13_validate_row()'::regprocedure)")
    )
    if not isinstance(definition, str) or definition.count(before) != 1:
        raise RuntimeError("Unexpected Materials grant guard")
    op.execute(definition.replace(before, after, 1))


def mixed_history_guard(*, upgrade: bool) -> None:
    old = """AND coalesce(w.payload->>'purpose','installation') <> purpose"""
    new = (
        old
        + f" AND {confirmed('w')}"
        + """
                        AND NOT (
                            purpose = 'tool_custody' AND EXISTS (
                                SELECT 1 FROM material_lot_purposes c
                                WHERE c.lot_id=NEW.lot_id AND c.purpose='tool'
                                  AND c.origin='resolution'
                            )
                        )"""
    )
    before, after = (old, new) if upgrade else (new, old)
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('m13_handover_record_guard()'::regprocedure)")
    )
    if not isinstance(definition, str) or definition.count(before) != 1:
        raise RuntimeError("Unexpected issue history guard")
    op.execute(definition.replace(before, after, 1))


def upgrade() -> None:
    grant_guard(export=True)
    contractor_export_guard(export=True)
    op.execute("INSERT INTO permissions(code,name) VALUES ('materials.export','materials.export')")
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "lot_id",
            sa.Uuid(),
            sa.ForeignKey("material_lots.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("origin", sa.String(24), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.UniqueConstraint("lot_id"),
        sa.CheckConstraint(
            "purpose IN ('installation_material','installation_equipment','tool')",
            name="purpose_allowed",
        ),
        sa.CheckConstraint(
            "origin IN ('receipt','historical_issue','resolution') AND btrim(evidence) <> ''",
            name="evidence_required",
        ),
    )
    # A recorded tool issue is positive evidence. Installation issues do not
    # distinguish materials from equipment and remain unresolved.
    op.execute(f"""
        INSERT INTO material_lot_purposes(lot_id, actor_id, purpose, origin, evidence)
        SELECT DISTINCT ON (w.lot_id) w.lot_id,w.actor_id,'tool','historical_issue',w.id::text
        FROM warehouse_records w
        WHERE w.kind='issue' AND w.payload->>'purpose'='tool_custody' AND {confirmed("w")}
          AND NOT EXISTS (
            SELECT 1 FROM warehouse_records other WHERE other.lot_id=w.lot_id
              AND other.kind='issue' AND {confirmed("other")}
              AND other.payload->>'purpose' IS DISTINCT FROM 'tool_custody'
          )
        ORDER BY w.lot_id,w.created_at,w.id
    """)
    op.execute(f"""
        CREATE FUNCTION m13_validate_lot_purpose() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM id FROM material_lots WHERE id=NEW.lot_id FOR UPDATE;
            IF EXISTS (
                SELECT 1 FROM warehouse_records w
                WHERE w.lot_id=NEW.lot_id AND w.kind='issue' AND {confirmed("w")}
                  AND coalesce(w.payload->>'purpose','installation') <>
                      CASE WHEN NEW.purpose='tool' THEN 'tool_custody' ELSE 'installation' END
            ) AND NOT (
                NEW.purpose='tool' AND NEW.origin='resolution'
                AND EXISTS (SELECT 1 FROM warehouse_records w
                    WHERE w.lot_id=NEW.lot_id AND w.kind='issue' AND {confirmed("w")}
                    AND w.payload->>'purpose'='tool_custody')
            ) THEN
                RAISE EXCEPTION 'Lot classification conflicts with historical issue'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(f"""
        CREATE TRIGGER m13_lot_purpose_history_guard BEFORE INSERT ON {TABLE}
        FOR EACH ROW EXECUTE FUNCTION m13_validate_lot_purpose()
    """)
    op.execute(f"""
        CREATE TRIGGER m13_lot_purpose_immutable BEFORE UPDATE OR DELETE ON {TABLE}
        FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()
    """)
    op.execute(f"""
        CREATE TRIGGER m13_lot_purpose_no_truncate BEFORE TRUNCATE ON {TABLE}
        FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()
    """)
    mixed_history_guard(upgrade=True)
    op.execute("""
        CREATE FUNCTION m13_issue_requires_purpose() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE classified text;
        BEGIN
            IF NEW.kind <> 'issue' THEN
                RETURN NEW;
            END IF;
            PERFORM id FROM material_lots WHERE id=NEW.lot_id FOR UPDATE;
            SELECT purpose INTO classified FROM material_lot_purposes WHERE lot_id=NEW.lot_id;
            IF classified IS NULL
                OR (coalesce(NEW.payload->>'purpose','installation') = 'installation'
                    AND classified NOT IN ('installation_material','installation_equipment'))
                OR (NEW.payload->>'purpose' = 'tool_custody' AND classified <> 'tool')
            THEN
                RAISE EXCEPTION 'Warehouse issue requires compatible lot classification'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER m13_issue_requires_purpose BEFORE INSERT ON warehouse_records
        FOR EACH ROW EXECUTE FUNCTION m13_issue_requires_purpose()
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE material_grants, material_lot_purposes IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM material_lot_purposes WHERE origin <> 'historical_issue')
            OR EXISTS (SELECT 1 FROM material_grants WHERE permission_code='materials.export')
    """)
    ):
        raise RuntimeError(
            "Cannot downgrade while new lot classification or export grant history exists"
        )
    op.execute("DROP TRIGGER m13_issue_requires_purpose ON warehouse_records")
    op.execute("DROP FUNCTION m13_issue_requires_purpose()")
    mixed_history_guard(upgrade=False)
    op.drop_table(TABLE)
    op.execute("DROP FUNCTION m13_validate_lot_purpose()")
    contractor_export_guard(export=False)
    grant_guard(export=False)
    op.execute("DELETE FROM permissions WHERE code='materials.export'")

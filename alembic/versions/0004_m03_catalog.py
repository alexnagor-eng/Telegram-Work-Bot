"""M03 catalog integrity and concurrent hierarchy writes.

Revision ID: 0004_m03_catalog
Revises: 0003_m02_security
"""

import sqlalchemy as sa

from alembic import op

revision = "0004_m03_catalog"
down_revision = "0003_m02_security"
branch_labels = None
depends_on = None

TABLES = ("organizations", "projects", "objects", "locations", "sections", "systems", "units")


def upgrade() -> None:
    for table in TABLES:
        for column in ("code", "name"):
            op.create_check_constraint(
                op.f(f"ck_{table}_{column}_nonblank"), table, f"btrim({column}) <> ''"
            )
    for table in ("sections", "systems", "units"):
        op.add_column(
            table, sa.Column("lock_version", sa.Integer(), nullable=False, server_default="1")
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_lock_version_positive"), table, "lock_version >= 1"
        )
    op.create_check_constraint(op.f("ck_units_symbol_nonblank"), "units", "btrim(symbol) <> ''")
    op.create_check_constraint(
        op.f("ck_organizations_not_own_parent"),
        "organizations",
        "parent_id IS NULL OR parent_id <> id",
    )
    op.create_index("ix_organizations_parent_id", "organizations", ["parent_id"])

    # A real tuple update serializes writers even under REPEATABLE READ (the loser
    # must retry on serialization failure). Advisory locks alone cannot refresh an
    # old transaction snapshot. The function's subsequent volatile SQL query sees
    # committed predecessors under READ COMMITTED, preventing concurrent A<->B moves.
    op.execute("""
        CREATE OR REPLACE FUNCTION twb_reject_location_cycle()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.object_id IS DISTINCT FROM OLD.object_id THEN
                RAISE EXCEPTION 'location object is immutable' USING ERRCODE = '23514';
            END IF;
            UPDATE objects SET lock_version = lock_version WHERE id = NEW.object_id;
            IF NEW.parent_id IS NOT NULL AND EXISTS (
                WITH RECURSIVE ancestors(id, parent_id) AS (
                    SELECT id, parent_id FROM locations WHERE id = NEW.parent_id
                    UNION
                    SELECT l.id, l.parent_id FROM locations l
                    JOIN ancestors a ON l.id = a.parent_id
                ) SELECT 1 FROM ancestors WHERE id = NEW.id
            ) THEN
                RAISE EXCEPTION 'location hierarchy cycle is not allowed'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)


def downgrade() -> None:
    # Restore the exact M01 behavior; no completed revision is changed.
    op.execute("""
        CREATE OR REPLACE FUNCTION twb_reject_location_cycle()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.parent_id IS NULL THEN RETURN NEW; END IF;
            IF EXISTS (
                WITH RECURSIVE ancestors(id, parent_id) AS (
                    SELECT id, parent_id FROM locations WHERE id = NEW.parent_id
                    UNION ALL
                    SELECT l.id, l.parent_id FROM locations l
                    JOIN ancestors a ON l.id = a.parent_id
                ) SELECT 1 FROM ancestors WHERE id = NEW.id
            ) THEN
                RAISE EXCEPTION 'location hierarchy cycle is not allowed'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.drop_index("ix_organizations_parent_id", table_name="organizations")
    op.drop_constraint(op.f("ck_organizations_not_own_parent"), "organizations", type_="check")
    op.drop_constraint(op.f("ck_units_symbol_nonblank"), "units", type_="check")
    for table in ("sections", "systems", "units"):
        op.drop_constraint(op.f(f"ck_{table}_lock_version_positive"), table, type_="check")
        op.drop_column(table, "lock_version")
    for table in reversed(TABLES):
        for column in ("code", "name"):
            op.drop_constraint(op.f(f"ck_{table}_{column}_nonblank"), table, type_="check")

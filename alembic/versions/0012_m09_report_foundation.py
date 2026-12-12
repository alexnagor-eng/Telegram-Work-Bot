"""M09 reporting schema, configuration, permissions and plan integrity.

Revision ID: 0012_m09_report_foundation
Revises: 0011_m07_route_lock_order
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_m09_report_foundation"
down_revision: str | Sequence[str] | None = "0011_m07_route_lock_order"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _seed_permissions() -> None:
    bind = op.get_bind()
    definitions = (
        ("report.view", "View reports", "View scoped reports and analytics"),
        (
            "report.threshold.manage",
            "Manage report thresholds",
            "Manage system or scoped project reporting thresholds",
        ),
    )
    role_map = {
        "report.view": (
            "SYSTEM_ADMIN",
            "PROJECT_ADMIN",
            "PROJECT_MANAGER",
            "SITE_MANAGER",
            "FOREMAN",
            "CONTRACTOR",
            "CONTROLLER",
            "VIEWER",
            "MANAGEMENT",
        ),
        "report.threshold.manage": (
            "SYSTEM_ADMIN",
            "PROJECT_ADMIN",
            "PROJECT_MANAGER",
        ),
    }
    for code, name, description in definitions:
        bind.execute(
            sa.text(
                """
                INSERT INTO permissions (code, name, description)
                VALUES (:code, :name, :description)
                ON CONFLICT (code) DO NOTHING
                """
            ),
            {"code": code, "name": name, "description": description},
        )
        for role_code in role_map[code]:
            bind.execute(
                sa.text(
                    """
                    INSERT INTO role_permissions (role_id, permission_id, granted_by_id)
                    SELECT roles.id, permissions.id, NULL
                    FROM roles, permissions
                    WHERE roles.code = :role_code AND permissions.code = :permission_code
                    ON CONFLICT (role_id, permission_id) DO NOTHING
                    """
                ),
                {"role_code": role_code, "permission_code": code},
            )


def _backfill_plans() -> None:
    op.execute(
        """
        UPDATE work_items
        SET planned_quantity = NULL,
            plan_resolution_status = 'PLAN_REVIEW_REQUIRED'
        """
    )
    op.execute(
        """
        WITH active_manual AS (
          SELECT work_item_id, sum(allocated_quantity) AS planned_quantity, count(*) AS row_count
          FROM work_item_allocations
          WHERE superseded_at IS NULL AND source_row_id IS NULL
          GROUP BY work_item_id
        )
        UPDATE work_items AS w
        SET planned_quantity = m.planned_quantity,
            plan_resolution_status = 'PLAN_RESOLVED'
        FROM active_manual AS m
        WHERE w.id = m.work_item_id
          AND w.kind = 'MANUAL'
          AND m.row_count = 1
          AND NOT EXISTS (
            SELECT 1 FROM work_item_allocations AS a
            WHERE a.work_item_id = w.id
              AND a.superseded_at IS NULL
              AND a.source_row_id IS NOT NULL
          )
        """
    )
    op.execute(
        """
        WITH source_owners AS (
          SELECT source_row_id, count(DISTINCT work_item_id) AS owner_count
          FROM work_item_allocations
          WHERE superseded_at IS NULL AND source_row_id IS NOT NULL
          GROUP BY source_row_id
        ), imported_candidates AS (
          SELECT a.work_item_id,
                 sum(r.planned_quantity) AS planned_quantity,
                 bool_and(o.owner_count = 1) AS all_sources_unique,
                 count(*) AS source_count
          FROM work_item_allocations AS a
          JOIN source_rows AS r ON r.id = a.source_row_id
          JOIN source_owners AS o ON o.source_row_id = a.source_row_id
          WHERE a.superseded_at IS NULL AND a.source_row_id IS NOT NULL
          GROUP BY a.work_item_id
        )
        UPDATE work_items AS w
        SET planned_quantity = c.planned_quantity,
            plan_resolution_status = 'PLAN_RESOLVED'
        FROM imported_candidates AS c
        WHERE w.id = c.work_item_id
          AND w.kind = 'IMPORTED'
          AND c.source_count > 0
          AND c.all_sources_unique
          AND NOT EXISTS (
            SELECT 1 FROM work_item_allocations AS a
            WHERE a.work_item_id = w.id
              AND a.superseded_at IS NULL
              AND a.source_row_id IS NULL
          )
        """
    )


def _install_plan_guards() -> None:
    # Cleans the superseded development-only helper when 0012 is downgraded/re-applied.
    op.execute("DROP FUNCTION IF EXISTS twb_m09_workitem_overallocation_allowed(uuid)")
    op.execute(
        """
        CREATE FUNCTION twb_guard_workitem_allocation_plan_m09() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE target_item_id uuid;
        DECLARE plan_value numeric;
        DECLARE resolution text;
        DECLARE allocation_total numeric;
        DECLARE delta numeric;
        DECLARE mutation_allocation_id uuid;
        DECLARE exception_ok boolean;
        BEGIN
          FOR target_item_id IN
            SELECT DISTINCT value
            FROM unnest(ARRAY[
              CASE WHEN TG_OP <> 'INSERT' THEN OLD.work_item_id END,
              CASE WHEN TG_OP <> 'DELETE' THEN NEW.work_item_id END
            ]) AS value
            WHERE value IS NOT NULL
            ORDER BY value
          LOOP
            SELECT planned_quantity, plan_resolution_status
              INTO plan_value, resolution
            FROM work_items WHERE id = target_item_id FOR UPDATE;
            IF resolution = 'PLAN_REVIEW_REQUIRED' THEN
              RAISE EXCEPTION 'WorkItem plan requires review before allocation change';
            END IF;
            SELECT COALESCE(sum(allocated_quantity), 0) INTO allocation_total
            FROM work_item_allocations
            WHERE work_item_id = target_item_id AND superseded_at IS NULL;
            delta :=
              CASE WHEN TG_OP <> 'DELETE' AND NEW.work_item_id = target_item_id
                         AND NEW.superseded_at IS NULL THEN NEW.allocated_quantity ELSE 0 END
              - CASE WHEN TG_OP <> 'INSERT' AND OLD.work_item_id = target_item_id
                         AND OLD.superseded_at IS NULL THEN OLD.allocated_quantity ELSE 0 END;
            mutation_allocation_id :=
              CASE WHEN TG_OP <> 'DELETE' AND NEW.work_item_id = target_item_id
                         AND NEW.superseded_at IS NULL THEN NEW.id END;
            IF allocation_total > plan_value AND delta > 0 THEN
              SELECT EXISTS (
                SELECT 1
                FROM work_item_allocations AS a
                JOIN work_item_creation_lines AS l
                  ON l.id = a.creation_line_id AND l.result_allocation_id = a.id
                JOIN work_item_creation_operations AS o ON o.id = l.operation_id
                WHERE a.id = mutation_allocation_id
                  AND a.work_item_id = target_item_id
                  AND l.over_allocation
                  AND btrim(l.over_allocation_reason) <> ''
                  AND btrim(l.over_allocation_comment) <> ''
                  AND o.status = 'CONFIRMED'
                  AND o.confirmed_by_id IS NOT NULL
                  AND o.audit_log_id IS NOT NULL
                UNION ALL
                SELECT 1
                FROM work_item_allocations AS a
                JOIN work_item_reconciliation_lines AS l
                  ON l.id = a.reconciliation_line_id AND l.new_allocation_id = a.id
                JOIN work_item_reconciliation_operations AS o ON o.id = l.operation_id
                WHERE a.id = mutation_allocation_id
                  AND a.work_item_id = target_item_id
                  AND l.over_allocation
                  AND btrim(l.over_allocation_reason) <> ''
                  AND btrim(l.over_allocation_comment) <> ''
                  AND o.status = 'CONFIRMED'
                  AND o.confirmed_by_id IS NOT NULL
                  AND o.audit_log_id IS NOT NULL
              ) INTO exception_ok;
              IF NOT exception_ok THEN
                RAISE EXCEPTION 'WorkItem allocation exceeds planned quantity';
              END IF;
            END IF;
          END LOOP;
          RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_work_item_allocations_zz_plan_m09
        AFTER INSERT OR UPDATE OR DELETE ON work_item_allocations
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION twb_guard_workitem_allocation_plan_m09()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_workitem_plan_m09() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE allocation_total numeric;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            RETURN NULL;
          END IF;
          IF TG_OP = 'UPDATE'
             AND NEW.planned_quantity IS NOT DISTINCT FROM OLD.planned_quantity
             AND NEW.plan_resolution_status IS NOT DISTINCT FROM OLD.plan_resolution_status THEN
            RETURN NULL;
          END IF;
          IF NEW.plan_resolution_status = 'PLAN_RESOLVED' THEN
            SELECT COALESCE(sum(allocated_quantity), 0) INTO allocation_total
            FROM work_item_allocations
            WHERE work_item_id = NEW.id AND superseded_at IS NULL;
            IF allocation_total > NEW.planned_quantity THEN
              RAISE EXCEPTION 'WorkItem allocation exceeds planned quantity';
            END IF;
          END IF;
          RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_work_items_plan_m09
        AFTER INSERT OR UPDATE ON work_items
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION twb_guard_workitem_plan_m09()
        """
    )


def upgrade() -> None:
    op.add_column("work_items", sa.Column("planned_quantity", sa.Numeric(20, 6), nullable=True))
    op.add_column(
        "work_items",
        sa.Column(
            "plan_resolution_status",
            sa.String(length=32),
            server_default="PLAN_REVIEW_REQUIRED",
            nullable=False,
        ),
    )
    op.add_column("work_items", sa.Column("responsible_user_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_work_items_responsible_user_id_users"),
        "work_items",
        "users",
        ["responsible_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_work_items_responsible_user_id"),
        "work_items",
        ["responsible_user_id"],
    )
    _backfill_plans()
    op.create_check_constraint(
        op.f("ck_work_items_plan_resolution_consistent"),
        "work_items",
        "(plan_resolution_status = 'PLAN_RESOLVED' AND planned_quantity IS NOT NULL "
        "AND planned_quantity >= 0) OR "
        "(plan_resolution_status = 'PLAN_REVIEW_REQUIRED' AND planned_quantity IS NULL)",
    )

    op.create_table(
        "reporting_thresholds",
        sa.Column(
            "scope_type",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("no_movement_yellow_days", sa.Integer(), server_default="7", nullable=False),
        sa.Column("no_movement_red_days", sa.Integer(), server_default="14", nullable=False),
        sa.Column(
            "approval_sla_yellow_business_days",
            sa.Integer(),
            server_default="2",
            nullable=False,
        ),
        sa.Column(
            "approval_sla_red_business_days",
            sa.Integer(),
            server_default="5",
            nullable=False,
        ),
        sa.Column("pace_gap_yellow_pp", sa.Numeric(5, 2), server_default="10.00", nullable=False),
        sa.Column("pace_gap_red_pp", sa.Numeric(5, 2), server_default="25.00", nullable=False),
        sa.Column("delay_yellow_days", sa.Integer(), server_default="1", nullable=False),
        sa.Column("delay_red_days", sa.Integer(), server_default="5", nullable=False),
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
        sa.Column("lock_version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "(scope_type = 'SYSTEM' AND project_id IS NULL) OR "
            "(scope_type = 'PROJECT' AND project_id IS NOT NULL)",
            name=op.f("ck_reporting_thresholds_scope_consistent"),
        ),
        sa.CheckConstraint(
            "no_movement_yellow_days >= 0 AND no_movement_red_days > no_movement_yellow_days",
            name=op.f("ck_reporting_thresholds_no_movement_ordered"),
        ),
        sa.CheckConstraint(
            "approval_sla_yellow_business_days >= 0 AND "
            "approval_sla_red_business_days > approval_sla_yellow_business_days",
            name=op.f("ck_reporting_thresholds_approval_sla_ordered"),
        ),
        sa.CheckConstraint(
            "pace_gap_yellow_pp >= 0 AND pace_gap_red_pp > pace_gap_yellow_pp",
            name=op.f("ck_reporting_thresholds_pace_gap_ordered"),
        ),
        sa.CheckConstraint(
            "delay_yellow_days >= 0 AND delay_red_days >= delay_yellow_days",
            name=op.f("ck_reporting_thresholds_delay_ordered"),
        ),
        sa.CheckConstraint(
            "lock_version >= 1", name=op.f("ck_reporting_thresholds_lock_version_positive")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_reporting_thresholds_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reporting_thresholds")),
    )
    op.create_index(
        "uq_reporting_thresholds_system",
        "reporting_thresholds",
        ["scope_type"],
        unique=True,
        postgresql_where=sa.text("scope_type = 'SYSTEM'"),
    )
    op.create_index(
        "uq_reporting_thresholds_project",
        "reporting_thresholds",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("scope_type = 'PROJECT'"),
    )
    op.execute("INSERT INTO reporting_thresholds (scope_type) VALUES ('SYSTEM')")
    _seed_permissions()
    _install_plan_guards()


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM work_items)")).scalar_one():
        raise RuntimeError(
            "M09 downgrade refused: populated WorkItem plans cannot be safely discarded"
        )
    unexpected_grant = bind.execute(
        sa.text(
            """
            SELECT EXISTS (
              SELECT 1
              FROM role_permissions AS rp
              JOIN permissions AS p ON p.id = rp.permission_id
              JOIN roles AS r ON r.id = rp.role_id
              WHERE p.code IN ('report.view', 'report.threshold.manage')
                AND (
                  rp.granted_by_id IS NOT NULL OR
                  (p.code = 'report.threshold.manage'
                   AND r.code NOT IN ('SYSTEM_ADMIN', 'PROJECT_ADMIN', 'PROJECT_MANAGER')) OR
                  (p.code = 'report.view'
                   AND r.code NOT IN ('SYSTEM_ADMIN', 'PROJECT_ADMIN', 'PROJECT_MANAGER',
                                      'SITE_MANAGER', 'FOREMAN', 'CONTRACTOR', 'CONTROLLER',
                                      'VIEWER', 'MANAGEMENT'))
                )
            )
            """
        )
    ).scalar_one()
    if unexpected_grant:
        raise RuntimeError("M09 downgrade refused: reporting permissions have custom grants")

    op.execute("DROP TRIGGER trg_work_items_plan_m09 ON work_items")
    op.execute("DROP TRIGGER trg_work_item_allocations_zz_plan_m09 ON work_item_allocations")
    op.execute("DROP FUNCTION twb_guard_workitem_plan_m09()")
    op.execute("DROP FUNCTION twb_guard_workitem_allocation_plan_m09()")
    op.execute("DROP FUNCTION IF EXISTS twb_m09_workitem_overallocation_allowed(uuid)")

    codes = ["report.view", "report.threshold.manage"]
    bind.execute(
        sa.text(
            """
            DELETE FROM role_permissions
            WHERE permission_id IN (SELECT id FROM permissions WHERE code = ANY(:codes))
            """
        ),
        {"codes": codes},
    )
    bind.execute(
        sa.text("DELETE FROM permissions WHERE code = ANY(:codes)"),
        {"codes": codes},
    )

    op.drop_index("uq_reporting_thresholds_project", table_name="reporting_thresholds")
    op.drop_index("uq_reporting_thresholds_system", table_name="reporting_thresholds")
    op.drop_table("reporting_thresholds")
    op.drop_constraint(
        op.f("ck_work_items_plan_resolution_consistent"), "work_items", type_="check"
    )
    op.drop_index(op.f("ix_work_items_responsible_user_id"), table_name="work_items")
    op.drop_constraint(
        op.f("fk_work_items_responsible_user_id_users"), "work_items", type_="foreignkey"
    )
    op.drop_column("work_items", "responsible_user_id")
    op.drop_column("work_items", "plan_resolution_status")
    op.drop_column("work_items", "planned_quantity")

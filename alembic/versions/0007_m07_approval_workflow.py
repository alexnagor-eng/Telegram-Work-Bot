"""M07 approval workflow model foundation.

Revision ID: 0007_m07_approval_workflow
Revises: 0006_m06_work_reports
Create Date: 2026-09-10 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_m07_approval_workflow"
down_revision: str | Sequence[str] | None = "0006_m06_work_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_template_tables() -> None:
    op.create_table(
        "approval_route_templates",
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=True),
        sa.Column("route_kind", sa.String(length=32), nullable=False),
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=False),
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
            "route_kind IN ('NORMAL', 'OVERPLAN', 'CORRECTION')",
            name=op.f("ck_approval_route_templates_kind_allowed"),
        ),
        sa.CheckConstraint(
            "version_number > 0", name=op.f("ck_approval_route_templates_version_positive")
        ),
        sa.CheckConstraint(
            "lock_version >= 1", name=op.f("ck_approval_route_templates_lock_version_positive")
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_route_templates")),
        sa.UniqueConstraint(
            "id", "version_number", name=op.f("uq_approval_route_templates_id_version_number")
        ),
    )
    op.create_index(
        op.f("ix_approval_route_templates_project_id"),
        "approval_route_templates",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "uq_approval_route_templates_active_project",
        "approval_route_templates",
        ["project_id", "route_kind"],
        unique=True,
        postgresql_where=sa.text("object_id IS NULL AND is_active IS true"),
    )
    op.create_index(
        "uq_approval_route_templates_active_object",
        "approval_route_templates",
        ["project_id", "object_id", "route_kind"],
        unique=True,
        postgresql_where=sa.text("object_id IS NOT NULL AND is_active IS true"),
    )
    op.create_index(
        "uq_approval_route_templates_project_version",
        "approval_route_templates",
        ["project_id", "route_kind", "version_number"],
        unique=True,
        postgresql_where=sa.text("object_id IS NULL"),
    )
    op.create_index(
        "uq_approval_route_templates_object_version",
        "approval_route_templates",
        ["project_id", "object_id", "route_kind", "version_number"],
        unique=True,
        postgresql_where=sa.text("object_id IS NOT NULL"),
    )
    op.create_table(
        "approval_route_template_steps",
        sa.Column("template_id", sa.UUID(), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("required_role_id", sa.UUID(), nullable=False),
        sa.Column("step_kind", sa.String(length=32), server_default="NORMAL", nullable=False),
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
            "step_order > 0",
            name=op.f("ck_approval_route_template_steps_step_order_positive"),
        ),
        sa.CheckConstraint(
            "step_kind IN ('NORMAL', 'OVERPLAN')",
            name=op.f("ck_approval_route_template_steps_kind_allowed"),
        ),
        sa.ForeignKeyConstraint(["required_role_id"], ["roles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["template_id"], ["approval_route_templates.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_route_template_steps")),
        sa.UniqueConstraint(
            "template_id",
            "step_order",
            name=op.f("uq_approval_route_template_steps_template_id_step_order"),
        ),
    )
    op.create_index(
        op.f("ix_approval_route_template_steps_template_id"),
        "approval_route_template_steps",
        ["template_id"],
        unique=False,
    )


def _extend_corrections() -> None:
    bind = op.get_bind()
    duplicate = bind.execute(
        sa.text(
            """
            SELECT work_report_id
            FROM corrections
            WHERE status = 'CORRECTION_PENDING'
            GROUP BY work_report_id
            HAVING count(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "M07 upgrade refused: multiple active legacy corrections exist for one WorkReport"
        )

    op.drop_constraint(op.f("ck_corrections_status_allowed"), "corrections", type_="check")
    op.drop_constraint(op.f("ck_corrections_has_changes"), "corrections", type_="check")
    op.add_column(
        "corrections",
        sa.Column("kind", sa.String(length=16), server_default="CORRECTION", nullable=False),
    )
    op.add_column(
        "corrections",
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column("corrections", sa.Column("predecessor_id", sa.UUID(), nullable=True))
    op.add_column("corrections", sa.Column("snapshot_version", sa.Integer(), nullable=True))
    op.add_column("corrections", sa.Column("effective_quantity", sa.Numeric(20, 6), nullable=True))
    op.add_column("corrections", sa.Column("confirmed_quantity", sa.Numeric(20, 6), nullable=True))
    op.add_column("corrections", sa.Column("effective_performed_on", sa.Date(), nullable=True))
    op.add_column(
        "corrections", sa.Column("effective_labor_hours", sa.Numeric(14, 2), nullable=True)
    )
    op.add_column("corrections", sa.Column("effective_crew_size", sa.Integer(), nullable=True))
    op.add_column(
        "corrections", sa.Column("effective_crew_name", sa.String(length=200), nullable=True)
    )
    op.add_column(
        "corrections",
        sa.Column("effective_contractor_organization_id", sa.UUID(), nullable=True),
    )
    op.add_column("corrections", sa.Column("effective_comment", sa.Text(), nullable=True))
    op.add_column(
        "corrections",
        sa.Column(
            "control_flags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "corrections",
        sa.Column("is_overplan", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "corrections",
        sa.Column("overplan_quantity", sa.Numeric(20, 6), server_default="0", nullable=False),
    )
    op.add_column("corrections", sa.Column("submission_idempotency_key", sa.UUID(), nullable=True))
    op.add_column(
        "corrections", sa.Column("submission_fingerprint", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "corrections", sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        """
        WITH numbered AS (
          SELECT id,
                 row_number() OVER (
                   PARTITION BY work_report_id ORDER BY created_at, id
                 )::integer AS version_number
          FROM corrections
        )
        UPDATE corrections AS correction
        SET version_number = numbered.version_number
        FROM numbered
        WHERE correction.id = numbered.id
        """
    )
    op.create_foreign_key(
        op.f("fk_corrections_predecessor_id_corrections"),
        "corrections",
        "corrections",
        ["predecessor_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_corrections_effective_contractor_organization_id_organizations"),
        "corrections",
        "organizations",
        ["effective_contractor_organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        op.f("uq_corrections_work_report_id_version_number"),
        "corrections",
        ["work_report_id", "version_number"],
    )
    op.create_unique_constraint(
        op.f("uq_corrections_predecessor_id"), "corrections", ["predecessor_id"]
    )
    op.create_unique_constraint(
        op.f("uq_corrections_submission_idempotency_key"),
        "corrections",
        ["submission_idempotency_key"],
    )
    constraints = {
        "status_allowed": "status IN ('REVISION_DRAFT', 'CORRECTION_PENDING', "
        "'REVISION_REQUIRED', 'CORRECTION_APPROVED', 'CORRECTION_REJECTED', 'CANCELLED')",
        "kind_allowed": "kind IN ('REVISION', 'CORRECTION')",
        "version_positive": "version_number > 0",
        "has_changes": "snapshot_version IS NOT NULL OR quantity_delta <> 0 "
        "OR labor_hours_delta <> 0 "
        "OR crew_size_delta <> 0 OR changes <> '{}'::jsonb",
        "effective_quantity_positive": "effective_quantity IS NULL OR effective_quantity > 0",
        "confirmed_quantity_range": "confirmed_quantity IS NULL OR "
        "(confirmed_quantity > 0 AND effective_quantity IS NOT NULL "
        "AND confirmed_quantity <= effective_quantity)",
        "overplan_quantity_nonnegative": "overplan_quantity >= 0",
        "overplan_consistent": "(is_overplan AND overplan_quantity > 0) OR "
        "(NOT is_overplan AND overplan_quantity = 0)",
        "effective_labor_nonnegative": "effective_labor_hours IS NULL OR "
        "effective_labor_hours >= 0",
        "effective_crew_positive": "effective_crew_size IS NULL OR effective_crew_size > 0",
        "effective_crew_name_valid": "effective_crew_name IS NULL OR "
        "(btrim(effective_crew_name) <> '' AND char_length(effective_crew_name) <= 200)",
        "submission_fingerprint_valid": "submission_fingerprint IS NULL OR "
        "submission_fingerprint ~ '^[0-9a-f]{64}$'",
        "snapshot_complete": "snapshot_version IS NULL OR (snapshot_version = 1 AND "
        "effective_quantity IS NOT NULL AND effective_performed_on IS NOT NULL)",
        "submission_consistent": "(submission_idempotency_key IS NULL) = "
        "(submission_fingerprint IS NULL) AND (submission_fingerprint IS NULL) = "
        "(submitted_at IS NULL)",
        "snapshot_lifecycle_consistent": "snapshot_version IS NULL OR "
        "(status = 'REVISION_DRAFT' AND submitted_at IS NULL) OR "
        "(status <> 'REVISION_DRAFT' AND submitted_at IS NOT NULL)",
    }
    for name, expression in constraints.items():
        op.create_check_constraint(op.f(f"ck_corrections_{name}"), "corrections", expression)
    op.create_index(
        "uq_corrections_active_report",
        "corrections",
        ["work_report_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('REVISION_DRAFT', 'CORRECTION_PENDING')"),
    )


def _create_correction_evidence() -> None:
    op.create_table(
        "correction_evidence",
        sa.Column("correction_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("source_photo_id", sa.UUID(), nullable=True),
        sa.Column("source_evidence_id", sa.UUID(), nullable=True),
        sa.Column("storage_key", sa.String(length=1000), nullable=True),
        sa.Column("uploaded_by_id", sa.UUID(), nullable=True),
        sa.Column("content_type", sa.String(length=32), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("position > 0", name=op.f("ck_correction_evidence_position_positive")),
        sa.CheckConstraint(
            "action IN ('KEEP', 'ADD', 'REMOVE')",
            name=op.f("ck_correction_evidence_action_allowed"),
        ),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_correction_evidence_sha256_valid"),
        ),
        sa.CheckConstraint(
            "size_bytes IS NULL OR size_bytes > 0",
            name=op.f("ck_correction_evidence_size_positive"),
        ),
        sa.CheckConstraint(
            "width IS NULL OR width > 0",
            name=op.f("ck_correction_evidence_width_positive"),
        ),
        sa.CheckConstraint(
            "height IS NULL OR height > 0",
            name=op.f("ck_correction_evidence_height_positive"),
        ),
        sa.CheckConstraint(
            "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name=op.f("ck_correction_evidence_content_type_allowed"),
        ),
        sa.CheckConstraint(
            "(content_type IS NULL AND size_bytes IS NULL AND width IS NULL AND height IS NULL) OR "
            "(content_type IS NOT NULL AND size_bytes IS NOT NULL "
            "AND width IS NOT NULL AND height IS NOT NULL)",
            name=op.f("ck_correction_evidence_metadata_complete"),
        ),
        sa.CheckConstraint(
            "(action IN ('KEEP', 'REMOVE') "
            "AND num_nonnulls(source_photo_id, source_evidence_id) = 1 "
            "AND storage_key IS NULL AND uploaded_by_id IS NULL AND sha256 IS NULL) OR "
            "(action = 'ADD' AND source_photo_id IS NULL AND source_evidence_id IS NULL "
            "AND storage_key IS NOT NULL "
            "AND uploaded_by_id IS NOT NULL AND sha256 IS NOT NULL)",
            name=op.f("ck_correction_evidence_action_payload_consistent"),
        ),
        sa.ForeignKeyConstraint(["correction_id"], ["corrections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_photo_id"], ["work_report_photos.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_evidence_id"], ["correction_evidence.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_correction_evidence")),
        sa.UniqueConstraint(
            "correction_id",
            "position",
            name=op.f("uq_correction_evidence_correction_id_position"),
        ),
        sa.UniqueConstraint(
            "correction_id",
            "source_photo_id",
            name=op.f("uq_correction_evidence_correction_id_source_photo_id"),
        ),
        sa.UniqueConstraint(
            "correction_id",
            "source_evidence_id",
            name=op.f("uq_correction_evidence_correction_id_source_evidence_id"),
        ),
        sa.UniqueConstraint("storage_key", name=op.f("uq_correction_evidence_storage_key")),
    )
    op.create_index(
        op.f("ix_correction_evidence_correction_id"),
        "correction_evidence",
        ["correction_id"],
        unique=False,
    )


def _extend_routes_and_steps() -> None:
    for column in (
        sa.Column("template_id", sa.UUID(), nullable=True),
        sa.Column("template_version", sa.Integer(), nullable=True),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("object_id", sa.UUID(), nullable=True),
    ):
        op.add_column("approval_routes", column)
    op.create_foreign_key(
        op.f("fk_approval_routes_project_id_projects"),
        "approval_routes",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_approval_routes_template_id_template_version_approval_route_templates"),
        "approval_routes",
        "approval_route_templates",
        ["template_id", "template_version"],
        ["id", "version_number"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_approval_routes_object_id_project_id_objects"),
        "approval_routes",
        "objects",
        ["object_id", "project_id"],
        ["id", "project_id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        op.f("ck_approval_routes_template_snapshot_consistent"),
        "approval_routes",
        "(template_id IS NULL AND template_version IS NULL "
        "AND project_id IS NULL AND object_id IS NULL) OR "
        "(template_id IS NOT NULL AND template_version IS NOT NULL AND project_id IS NOT NULL)",
    )

    op.add_column("approval_steps", sa.Column("required_role_id", sa.UUID(), nullable=True))
    op.add_column("approval_steps", sa.Column("step_kind", sa.String(length=32), nullable=True))
    op.add_column("approval_steps", sa.Column("claimed_by_id", sa.UUID(), nullable=True))
    op.add_column("approval_steps", sa.Column("comment_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_approval_steps_required_role_id_roles"),
        "approval_steps",
        "roles",
        ["required_role_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_approval_steps_claimed_by_id_users"),
        "approval_steps",
        "users",
        ["claimed_by_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_approval_steps_comment_id_work_report_comments"),
        "approval_steps",
        "work_report_comments",
        ["comment_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        op.f("uq_approval_steps_id_route_id"), "approval_steps", ["id", "route_id"]
    )
    op.create_check_constraint(
        op.f("ck_approval_steps_role_snapshot_consistent"),
        "approval_steps",
        "required_role_id IS NULL OR "
        "(assignee_role_id = required_role_id AND assignee_user_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_approval_steps_kind_allowed"),
        "approval_steps",
        "step_kind IS NULL OR step_kind IN ('NORMAL', 'OVERPLAN')",
    )
    op.create_check_constraint(
        op.f("ck_approval_steps_claim_decision_consistent"),
        "approval_steps",
        "required_role_id IS NULL OR "
        "(status = 'PENDING' AND claimed_by_id IS NULL AND acted_by_id IS NULL "
        "AND acted_at IS NULL) OR "
        "(status = 'ACTIVE' AND claimed_by_id IS NOT NULL AND acted_by_id IS NULL "
        "AND acted_at IS NULL) OR "
        "(status IN ('APPROVED', 'PARTIALLY_APPROVED', 'REVISION_REQUIRED', 'REJECTED') "
        "AND claimed_by_id IS NOT NULL AND acted_by_id = claimed_by_id AND acted_at IS NOT NULL) "
        "OR (status = 'SKIPPED' AND acted_by_id IS NULL AND acted_at IS NULL)",
    )
    op.create_index(
        "ix_approval_steps_claimable_role",
        "approval_steps",
        ["required_role_id", "route_id"],
        unique=False,
        postgresql_where=sa.text("status = 'PENDING' AND claimed_by_id IS NULL"),
    )
    op.create_index(
        "ix_approval_steps_claimed_user",
        "approval_steps",
        ["claimed_by_id", "route_id"],
        unique=False,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_approval_steps_one_active_route",
        "approval_steps",
        ["route_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def _create_event_tables() -> None:
    op.create_table(
        "approval_events",
        sa.Column("route_id", sa.UUID(), nullable=False),
        sa.Column("step_id", sa.UUID(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("comment_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column(
            "before_state",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "after_state",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "event_key", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.CheckConstraint(
            "btrim(action) <> '' AND char_length(action) <= 64",
            name=op.f("ck_approval_events_action_valid"),
        ),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_approval_events_request_fingerprint_valid"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(before_state) = 'object'",
            name=op.f("ck_approval_events_before_state_object"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(after_state) = 'object'",
            name=op.f("ck_approval_events_after_state_object"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name=op.f("ck_approval_events_details_object"),
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["comment_id"], ["work_report_comments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["route_id"], ["approval_routes.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["step_id", "route_id"],
            ["approval_steps.id", "approval_steps.route_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_events")),
        sa.UniqueConstraint("event_key", name=op.f("uq_approval_events_event_key")),
    )
    op.create_index(
        op.f("ix_approval_events_route_id"),
        "approval_events",
        ["route_id"],
        unique=False,
    )
    op.create_index(
        "ix_approval_events_route_time",
        "approval_events",
        ["route_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "approval_command_results",
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.UUID(), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("command_type", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=True),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(command_type) <> '' AND char_length(command_type) <= 64",
            name=op.f("ck_approval_command_results_command_type_valid"),
        ),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_approval_command_results_request_fingerprint_valid"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(result) = 'object'",
            name=op.f("ck_approval_command_results_result_object"),
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_command_results")),
        sa.UniqueConstraint(
            "idempotency_key", name=op.f("uq_approval_command_results_idempotency_key")
        ),
    )
    op.create_index(
        op.f("ix_approval_command_results_actor_id"),
        "approval_command_results",
        ["actor_id"],
        unique=False,
    )


def _replace_work_report_guard() -> None:
    op.drop_constraint(
        op.f("ck_work_reports_confirmed_quantity_range"), "work_reports", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_work_reports_confirmed_quantity_positive"),
        "work_reports",
        "confirmed_quantity IS NULL OR confirmed_quantity > 0",
    )
    op.execute("DROP TRIGGER trg_work_reports_m06 ON work_reports")
    op.execute("DROP FUNCTION twb_guard_work_report_m06()")
    op.execute(
        """
        CREATE FUNCTION twb_guard_work_report_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
          target_quantity numeric;
          has_route boolean;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.request_fingerprint IS NULL THEN RETURN NEW; END IF;
            IF NEW.status <> 'DRAFT' OR NEW.submitted_at IS NOT NULL OR NEW.is_overplan
               OR NEW.overplan_quantity <> 0 OR NEW.control_flags <> '{}'::jsonb THEN
              RAISE EXCEPTION 'new M06 work report must be a clean fingerprinted draft'
                USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
          END IF;
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'work report deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF NEW.lock_version <> OLD.lock_version + 1 THEN
            RAISE EXCEPTION 'work report lock version must advance exactly once'
              USING ERRCODE = '23514';
          END IF;
          IF OLD.status = 'DRAFT' THEN
            IF NEW.allocation_id IS DISTINCT FROM OLD.allocation_id
               OR NEW.author_id IS DISTINCT FROM OLD.author_id
               OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
               OR NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint
               OR NEW.created_at IS DISTINCT FROM OLD.created_at
               OR NEW.confirmed_quantity IS DISTINCT FROM OLD.confirmed_quantity
               OR NEW.approved_at IS DISTINCT FROM OLD.approved_at
               OR NEW.rejected_at IS DISTINCT FROM OLD.rejected_at THEN
              RAISE EXCEPTION 'work report identity and M07 fields are immutable'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status NOT IN ('DRAFT', 'CANCELLED', 'SUBMITTED', 'OVERPLAN_REVIEW') THEN
              RAISE EXCEPTION 'invalid M06 work report transition' USING ERRCODE = '23514';
            END IF;
            IF NEW.status = OLD.status AND (
               NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
               OR NEW.is_overplan IS DISTINCT FROM OLD.is_overplan
               OR NEW.overplan_quantity IS DISTINCT FROM OLD.overplan_quantity
               OR NEW.control_flags IS DISTINCT FROM OLD.control_flags) THEN
              RAISE EXCEPTION 'draft submission controls cannot change without transition'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status THEN
              IF NEW.performed_on IS DISTINCT FROM OLD.performed_on
                 OR NEW.quantity IS DISTINCT FROM OLD.quantity
                 OR NEW.crew_size IS DISTINCT FROM OLD.crew_size
                 OR NEW.crew_name IS DISTINCT FROM OLD.crew_name
                 OR NEW.labor_hours IS DISTINCT FROM OLD.labor_hours
                 OR NEW.contractor_organization_id IS DISTINCT FROM OLD.contractor_organization_id
                 OR NEW.comment IS DISTINCT FROM OLD.comment THEN
                RAISE EXCEPTION 'draft fields and status cannot change together'
                  USING ERRCODE = '23514';
              END IF;
              IF NEW.status = 'SUBMITTED' AND (
                NEW.submitted_at IS NULL OR NEW.is_overplan OR NEW.overplan_quantity <> 0
              ) THEN
                RAISE EXCEPTION 'submitted report has inconsistent controls'
                  USING ERRCODE = '23514';
              END IF;
              IF NEW.status = 'OVERPLAN_REVIEW' AND (
                NEW.submitted_at IS NULL OR NOT NEW.is_overplan OR NEW.overplan_quantity <= 0
              ) THEN
                RAISE EXCEPTION 'overplan report has inconsistent controls'
                  USING ERRCODE = '23514';
              END IF;
              IF NEW.status = 'CANCELLED' AND (
                NEW.submitted_at IS NOT NULL OR NEW.is_overplan OR NEW.overplan_quantity <> 0
                OR NEW.control_flags IS DISTINCT FROM OLD.control_flags
              ) THEN
                RAISE EXCEPTION 'cancelled draft cannot be submitted'
                  USING ERRCODE = '23514';
              END IF;
            END IF;
            RETURN NEW;
          END IF;
          IF OLD.status IN ('APPROVED', 'REJECTED', 'CANCELLED') THEN
            RAISE EXCEPTION 'terminal work report is immutable' USING ERRCODE = '23514';
          END IF;
          IF NEW.allocation_id IS DISTINCT FROM OLD.allocation_id
             OR NEW.performed_on IS DISTINCT FROM OLD.performed_on
             OR NEW.quantity IS DISTINCT FROM OLD.quantity
             OR NEW.crew_size IS DISTINCT FROM OLD.crew_size
             OR NEW.crew_name IS DISTINCT FROM OLD.crew_name
             OR NEW.labor_hours IS DISTINCT FROM OLD.labor_hours
             OR NEW.contractor_organization_id IS DISTINCT FROM OLD.contractor_organization_id
             OR NEW.author_id IS DISTINCT FROM OLD.author_id
             OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
             OR NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint
             OR NEW.comment IS DISTINCT FROM OLD.comment
             OR NEW.control_flags IS DISTINCT FROM OLD.control_flags
             OR NEW.is_overplan IS DISTINCT FROM OLD.is_overplan
             OR NEW.overplan_quantity IS DISTINCT FROM OLD.overplan_quantity
             OR NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'submitted work report evidence is immutable'
              USING ERRCODE = '23514';
          END IF;
          IF (OLD.status = 'SUBMITTED' AND NEW.status NOT IN
                ('UNDER_REVIEW', 'REVISION_REQUIRED', 'REJECTED'))
             OR (OLD.status = 'OVERPLAN_REVIEW' AND NEW.status NOT IN
                ('UNDER_REVIEW', 'REVISION_REQUIRED', 'REJECTED'))
             OR (OLD.status = 'UNDER_REVIEW' AND NEW.status NOT IN
                ('UNDER_REVIEW', 'APPROVED', 'REVISION_REQUIRED', 'REJECTED'))
             OR (OLD.status = 'REVISION_REQUIRED' AND NEW.status NOT IN
                ('SUBMITTED', 'OVERPLAN_REVIEW')) THEN
            RAISE EXCEPTION 'invalid M07 work report transition' USING ERRCODE = '23514';
          END IF;
          SELECT EXISTS (
            SELECT 1 FROM approval_routes ar
            LEFT JOIN corrections c ON c.id = ar.correction_id
            WHERE (ar.work_report_id = OLD.id OR c.work_report_id = OLD.id)
              AND (
                (NEW.status IN ('SUBMITTED', 'OVERPLAN_REVIEW', 'UNDER_REVIEW')
                  AND ar.status = 'ACTIVE')
                OR (NEW.status = 'APPROVED' AND ar.status IN ('ACTIVE', 'APPROVED'))
                OR (NEW.status = 'REVISION_REQUIRED'
                  AND ar.status IN ('ACTIVE', 'REVISION_REQUIRED'))
                OR (NEW.status = 'REJECTED' AND ar.status IN ('ACTIVE', 'REJECTED'))
              )
          ) INTO has_route;
          IF NOT has_route THEN
            RAISE EXCEPTION 'M07 work report transition requires an approval route'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.status = 'APPROVED' THEN
            SELECT COALESCE(c.effective_quantity, OLD.quantity)
              INTO target_quantity
            FROM approval_routes ar
            LEFT JOIN corrections c ON c.id = ar.correction_id
            WHERE (ar.work_report_id = OLD.id OR c.work_report_id = OLD.id)
              AND ar.status IN ('ACTIVE', 'APPROVED')
            ORDER BY ar.created_at DESC LIMIT 1;
            IF NEW.confirmed_quantity IS NULL OR NEW.confirmed_quantity <= 0
               OR NEW.confirmed_quantity > target_quantity OR NEW.approved_at IS NULL
               OR NEW.rejected_at IS NOT NULL THEN
              RAISE EXCEPTION 'approved report has inconsistent quantity or timestamps'
                USING ERRCODE = '23514';
            END IF;
          ELSIF NEW.status = 'REJECTED' THEN
            IF NEW.confirmed_quantity IS NOT NULL OR NEW.approved_at IS NOT NULL
               OR NEW.rejected_at IS NULL THEN
              RAISE EXCEPTION 'rejected report has inconsistent result'
                USING ERRCODE = '23514';
            END IF;
          ELSIF NEW.status = 'REVISION_REQUIRED' THEN
            IF NEW.confirmed_quantity IS NOT NULL OR NEW.approved_at IS NOT NULL
               OR NEW.rejected_at IS NOT NULL THEN
              RAISE EXCEPTION 'returned report has inconsistent result'
                USING ERRCODE = '23514';
            END IF;
          ELSE
            IF NEW.confirmed_quantity IS NOT NULL OR NEW.approved_at IS NOT NULL
               OR NEW.rejected_at IS NOT NULL THEN
              RAISE EXCEPTION 'nonterminal report cannot store approval result'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_work_reports_m07
        BEFORE INSERT OR UPDATE OR DELETE ON work_reports
        FOR EACH ROW EXECUTE FUNCTION twb_guard_work_report_m07()
        """
    )


def _create_guards() -> None:
    op.execute(
        """
        CREATE FUNCTION twb_m07_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '23514';
        END;
        $$
        """
    )
    for table in (
        "approval_events",
        "approval_command_results",
        "correction_evidence",
        "work_report_comments",
    ):
        op.execute(
            f"CREATE TRIGGER trg_{table}_m07_append_only "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION twb_m07_append_only()"
        )
    op.execute(
        """
        CREATE FUNCTION twb_guard_correction_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE predecessor_report uuid;
        DECLARE predecessor_version integer;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'correction deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'INSERT' THEN
            IF NEW.predecessor_id IS NULL THEN
              IF NEW.version_number <> 1 THEN
                RAISE EXCEPTION 'first correction version must be 1' USING ERRCODE = '23514';
              END IF;
            ELSE
              SELECT work_report_id, version_number INTO predecessor_report, predecessor_version
              FROM corrections WHERE id = NEW.predecessor_id;
              IF predecessor_report IS DISTINCT FROM NEW.work_report_id
                 OR NEW.version_number <> predecessor_version + 1 THEN
                RAISE EXCEPTION 'correction predecessor must be previous version of same report'
                  USING ERRCODE = '23514';
              END IF;
            END IF;
            RETURN NEW;
          END IF;
          IF OLD.status IN
             ('REVISION_REQUIRED', 'CORRECTION_APPROVED', 'CORRECTION_REJECTED', 'CANCELLED') THEN
            RAISE EXCEPTION 'terminal correction version is immutable' USING ERRCODE = '23514';
          END IF;
          IF NEW.lock_version <> OLD.lock_version + 1 THEN
            RAISE EXCEPTION 'correction lock version must advance exactly once'
              USING ERRCODE = '23514';
          END IF;
          IF OLD.submitted_at IS NOT NULL AND (
             NEW.work_report_id IS DISTINCT FROM OLD.work_report_id
             OR NEW.requested_by_id IS DISTINCT FROM OLD.requested_by_id
             OR NEW.kind IS DISTINCT FROM OLD.kind
             OR NEW.version_number IS DISTINCT FROM OLD.version_number
             OR NEW.predecessor_id IS DISTINCT FROM OLD.predecessor_id
             OR NEW.snapshot_version IS DISTINCT FROM OLD.snapshot_version
             OR NEW.effective_quantity IS DISTINCT FROM OLD.effective_quantity
             OR NEW.effective_performed_on IS DISTINCT FROM OLD.effective_performed_on
             OR NEW.effective_labor_hours IS DISTINCT FROM OLD.effective_labor_hours
             OR NEW.effective_crew_size IS DISTINCT FROM OLD.effective_crew_size
             OR NEW.effective_crew_name IS DISTINCT FROM OLD.effective_crew_name
             OR NEW.effective_contractor_organization_id IS DISTINCT FROM
                OLD.effective_contractor_organization_id
             OR NEW.effective_comment IS DISTINCT FROM OLD.effective_comment
             OR NEW.control_flags IS DISTINCT FROM OLD.control_flags
             OR NEW.is_overplan IS DISTINCT FROM OLD.is_overplan
             OR NEW.overplan_quantity IS DISTINCT FROM OLD.overplan_quantity
             OR NEW.submission_idempotency_key IS DISTINCT FROM OLD.submission_idempotency_key
             OR NEW.submission_fingerprint IS DISTINCT FROM OLD.submission_fingerprint
             OR NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
             OR NEW.reason IS DISTINCT FROM OLD.reason
             OR NEW.created_at IS DISTINCT FROM OLD.created_at) THEN
            RAISE EXCEPTION 'submitted correction evidence is immutable'
              USING ERRCODE = '23514';
          END IF;
          IF OLD.snapshot_version IS NOT NULL AND (
             (OLD.status = 'REVISION_DRAFT'
               AND NEW.status NOT IN ('REVISION_DRAFT', 'CORRECTION_PENDING'))
             OR (OLD.status = 'CORRECTION_PENDING'
               AND NEW.status NOT IN ('CORRECTION_APPROVED', 'REVISION_REQUIRED',
                 'CORRECTION_REJECTED', 'CANCELLED'))
          ) THEN
            RAISE EXCEPTION 'invalid M07 correction transition' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_corrections_m07
        BEFORE INSERT OR UPDATE OR DELETE ON corrections
        FOR EACH ROW EXECUTE FUNCTION twb_guard_correction_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_correction_evidence_insert_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE parent_submitted_at timestamptz;
        BEGIN
          SELECT submitted_at INTO parent_submitted_at
          FROM corrections WHERE id = NEW.correction_id;
          IF parent_submitted_at IS NOT NULL THEN
            RAISE EXCEPTION 'evidence cannot be added after correction submission'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.source_photo_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM work_report_photos p
            JOIN corrections c ON c.id = NEW.correction_id
            WHERE p.id = NEW.source_photo_id AND p.work_report_id = c.work_report_id
          ) THEN
            RAISE EXCEPTION 'correction evidence must belong to its WorkReport'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.source_evidence_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM correction_evidence ce
            JOIN corrections source_correction ON source_correction.id = ce.correction_id
            JOIN corrections target_correction ON target_correction.id = NEW.correction_id
            WHERE ce.id = NEW.source_evidence_id
              AND ce.action IN ('KEEP', 'ADD')
              AND source_correction.work_report_id = target_correction.work_report_id
              AND source_correction.version_number < target_correction.version_number
          ) THEN
            RAISE EXCEPTION 'source correction evidence must be an earlier included version'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_correction_evidence_insert_m07
        BEFORE INSERT ON correction_evidence
        FOR EACH ROW EXECUTE FUNCTION twb_guard_correction_evidence_insert_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_approval_step_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE route_step integer;
        DECLARE route_status varchar;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'approval step deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF NEW.required_role_id IS NOT NULL THEN
            SELECT current_step, status INTO route_step, route_status
            FROM approval_routes WHERE id = NEW.route_id;
            IF route_status <> 'ACTIVE' THEN
              RAISE EXCEPTION 'M07 approval steps require an active route'
                USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'INSERT' AND NEW.status <> 'PENDING' THEN
              RAISE EXCEPTION 'M07 approval step must start pending'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'ACTIVE' AND NEW.step_order <> route_step THEN
              RAISE EXCEPTION 'active approval step must match route current step'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'SKIPPED' AND NEW.step_order < route_step THEN
              RAISE EXCEPTION 'completed approval steps cannot be skipped'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.status IN
             ('APPROVED', 'PARTIALLY_APPROVED', 'REVISION_REQUIRED', 'REJECTED', 'SKIPPED') THEN
            RAISE EXCEPTION 'terminal approval step is immutable' USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'UPDATE' AND NEW.required_role_id IS NOT NULL THEN
            IF NEW.lock_version <> OLD.lock_version + 1 THEN
              RAISE EXCEPTION 'approval step lock version must advance exactly once'
                USING ERRCODE = '23514';
            END IF;
            IF (OLD.status = 'PENDING' AND NEW.status NOT IN ('ACTIVE', 'SKIPPED'))
               OR (OLD.status = 'ACTIVE' AND NEW.status NOT IN
                  ('ACTIVE', 'APPROVED', 'PARTIALLY_APPROVED',
                   'REVISION_REQUIRED', 'REJECTED', 'SKIPPED')) THEN
              RAISE EXCEPTION 'invalid M07 approval step transition'
                USING ERRCODE = '23514';
            END IF;
            IF OLD.status = 'ACTIVE' AND NEW.status <> 'ACTIVE'
               AND OLD.step_order <> route_step THEN
              RAISE EXCEPTION 'only the current approval step may be decided'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          IF TG_OP = 'UPDATE' AND (
             NEW.route_id IS DISTINCT FROM OLD.route_id
             OR NEW.step_order IS DISTINCT FROM OLD.step_order
             OR NEW.assignee_role_id IS DISTINCT FROM OLD.assignee_role_id
             OR NEW.required_role_id IS DISTINCT FROM OLD.required_role_id
             OR NEW.step_kind IS DISTINCT FROM OLD.step_kind
             OR NEW.created_at IS DISTINCT FROM OLD.created_at) THEN
            RAISE EXCEPTION 'approval step snapshot is immutable' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_approval_steps_m07
        BEFORE INSERT OR UPDATE OR DELETE ON approval_steps
        FOR EACH ROW EXECUTE FUNCTION twb_guard_approval_step_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_approval_route_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE template_project uuid;
        DECLARE template_object uuid;
        DECLARE template_kind varchar;
        DECLARE target_project uuid;
        DECLARE target_object uuid;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'approval route deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF NEW.template_id IS NOT NULL THEN
            SELECT project_id, object_id, route_kind
              INTO template_project, template_object, template_kind
            FROM approval_route_templates
            WHERE id = NEW.template_id AND version_number = NEW.template_version;
            IF template_project IS DISTINCT FROM NEW.project_id
               OR template_kind IS DISTINCT FROM NEW.route_kind
               OR (template_object IS NOT NULL
                 AND template_object IS DISTINCT FROM NEW.object_id) THEN
              RAISE EXCEPTION 'route snapshot must match its template scope and kind'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.work_report_id IS NOT NULL THEN
              SELECT a.project_id, a.object_id INTO target_project, target_object
              FROM work_reports wr
              JOIN work_item_allocations a ON a.id = wr.allocation_id
              WHERE wr.id = NEW.work_report_id;
            ELSE
              SELECT a.project_id, a.object_id INTO target_project, target_object
              FROM corrections c
              JOIN work_reports wr ON wr.id = c.work_report_id
              JOIN work_item_allocations a ON a.id = wr.allocation_id
              WHERE c.id = NEW.correction_id;
            END IF;
            IF target_project IS DISTINCT FROM NEW.project_id
               OR target_object IS DISTINCT FROM NEW.object_id THEN
              RAISE EXCEPTION 'route scope must match its target WorkReport'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          IF TG_OP = 'INSERT' AND NEW.template_id IS NOT NULL AND (
             NEW.status <> 'ACTIVE' OR NEW.current_step <> 1 OR NEW.completed_at IS NOT NULL
          ) THEN
            RAISE EXCEPTION 'M07 approval route must start active at step 1'
              USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.status IN
             ('APPROVED', 'REVISION_REQUIRED', 'REJECTED', 'CANCELLED') THEN
            RAISE EXCEPTION 'terminal approval route is immutable' USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'UPDATE' AND NEW.template_id IS NOT NULL THEN
            IF NEW.lock_version <> OLD.lock_version + 1 THEN
              RAISE EXCEPTION 'approval route lock version must advance exactly once'
                USING ERRCODE = '23514';
            END IF;
            IF OLD.status <> 'ACTIVE' OR NEW.status NOT IN
               ('ACTIVE', 'APPROVED', 'REVISION_REQUIRED', 'REJECTED', 'CANCELLED') THEN
              RAISE EXCEPTION 'invalid M07 approval route transition'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'ACTIVE' AND (
               NEW.completed_at IS NOT NULL
               OR NEW.current_step NOT IN (OLD.current_step, OLD.current_step + 1)
            ) THEN
              RAISE EXCEPTION 'active route may advance by at most one step'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status <> 'ACTIVE' AND NEW.completed_at IS NULL THEN
              RAISE EXCEPTION 'terminal route requires completion timestamp'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'ACTIVE' AND NEW.current_step = OLD.current_step + 1
               AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = OLD.current_step
                   AND s.status IN ('APPROVED', 'PARTIALLY_APPROVED')
               ) THEN
              RAISE EXCEPTION 'route cannot advance before current step decision'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'APPROVED' AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = OLD.current_step
                   AND s.status IN ('APPROVED', 'PARTIALLY_APPROVED')
               ) THEN
              RAISE EXCEPTION 'approved route requires a positive current-step decision'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'REVISION_REQUIRED' AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = OLD.current_step
                   AND s.status = 'REVISION_REQUIRED'
               ) THEN
              RAISE EXCEPTION 'returned route requires a returned current-step decision'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'REJECTED' AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = OLD.current_step
                   AND s.status = 'REJECTED'
               ) THEN
              RAISE EXCEPTION 'rejected route requires a rejected current-step decision'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'CANCELLED' AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = OLD.current_step
                   AND s.status = 'SKIPPED'
               ) THEN
              RAISE EXCEPTION 'cancelled route requires a skipped current step'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'ACTIVE' AND NEW.current_step = OLD.current_step + 1
               AND NOT EXISTS (
                 SELECT 1 FROM approval_steps s
                 WHERE s.route_id = OLD.id AND s.step_order = NEW.current_step
                   AND s.status = 'PENDING'
               ) THEN
              RAISE EXCEPTION 'route next step must exist and be pending'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          IF TG_OP = 'UPDATE' AND (
             NEW.work_report_id IS DISTINCT FROM OLD.work_report_id
             OR NEW.correction_id IS DISTINCT FROM OLD.correction_id
             OR NEW.template_id IS DISTINCT FROM OLD.template_id
             OR NEW.template_version IS DISTINCT FROM OLD.template_version
             OR NEW.project_id IS DISTINCT FROM OLD.project_id
             OR NEW.object_id IS DISTINCT FROM OLD.object_id
             OR NEW.route_kind IS DISTINCT FROM OLD.route_kind
             OR NEW.attempt_number IS DISTINCT FROM OLD.attempt_number
             OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
             OR NEW.created_at IS DISTINCT FROM OLD.created_at) THEN
            RAISE EXCEPTION 'approval route snapshot is immutable' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_approval_routes_m07
        BEFORE INSERT OR UPDATE OR DELETE ON approval_routes
        FOR EACH ROW EXECUTE FUNCTION twb_guard_approval_route_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_template_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME = 'approval_route_template_steps' THEN
            IF EXISTS (SELECT 1 FROM approval_routes WHERE template_id = OLD.template_id) THEN
              RAISE EXCEPTION 'used approval template steps are immutable'
                USING ERRCODE = '23514';
            END IF;
          ELSIF TG_OP = 'DELETE' THEN
            IF EXISTS (SELECT 1 FROM approval_routes WHERE template_id = OLD.id) THEN
              RAISE EXCEPTION 'used approval template is immutable' USING ERRCODE = '23514';
            END IF;
          ELSIF EXISTS (SELECT 1 FROM approval_routes WHERE template_id = OLD.id) AND (
             NEW.project_id IS DISTINCT FROM OLD.project_id
             OR NEW.object_id IS DISTINCT FROM OLD.object_id
             OR NEW.route_kind IS DISTINCT FROM OLD.route_kind
             OR NEW.version_number IS DISTINCT FROM OLD.version_number
             OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
             OR NEW.created_at IS DISTINCT FROM OLD.created_at) THEN
            RAISE EXCEPTION 'used approval template version is immutable'
              USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_approval_route_templates_m07
        BEFORE UPDATE OR DELETE ON approval_route_templates
        FOR EACH ROW EXECUTE FUNCTION twb_guard_template_m07()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_approval_route_template_steps_m07
        BEFORE UPDATE OR DELETE ON approval_route_template_steps
        FOR EACH ROW EXECUTE FUNCTION twb_guard_template_m07()
        """
    )


def upgrade() -> None:
    _create_template_tables()
    _extend_corrections()
    _create_correction_evidence()
    _extend_routes_and_steps()
    _create_event_tables()
    _replace_work_report_guard()
    _create_guards()


def downgrade() -> None:
    bind = op.get_bind()
    populated = bind.execute(
        sa.text(
            """
            SELECT EXISTS (SELECT 1 FROM approval_route_templates)
                OR EXISTS (SELECT 1 FROM approval_route_template_steps)
                OR EXISTS (SELECT 1 FROM correction_evidence)
                OR EXISTS (SELECT 1 FROM approval_events)
                OR EXISTS (SELECT 1 FROM approval_command_results)
                OR EXISTS (
                  SELECT 1 FROM approval_routes
                  WHERE template_id IS NOT NULL OR template_version IS NOT NULL
                     OR project_id IS NOT NULL OR object_id IS NOT NULL
                )
                OR EXISTS (
                  SELECT 1 FROM approval_steps
                  WHERE required_role_id IS NOT NULL OR step_kind IS NOT NULL
                     OR claimed_by_id IS NOT NULL OR comment_id IS NOT NULL
                )
                OR EXISTS (
                  SELECT 1 FROM corrections
                  WHERE snapshot_version IS NOT NULL OR predecessor_id IS NOT NULL
                     OR submission_idempotency_key IS NOT NULL
                     OR submission_fingerprint IS NOT NULL OR submitted_at IS NOT NULL
                     OR effective_quantity IS NOT NULL OR confirmed_quantity IS NOT NULL
                     OR effective_performed_on IS NOT NULL
                     OR effective_labor_hours IS NOT NULL OR effective_crew_size IS NOT NULL
                     OR effective_crew_name IS NOT NULL
                     OR effective_contractor_organization_id IS NOT NULL
                     OR effective_comment IS NOT NULL OR control_flags <> '{}'::jsonb
                     OR is_overplan OR overplan_quantity <> 0
                     OR status IN ('REVISION_DRAFT', 'REVISION_REQUIRED')
                     OR kind <> 'CORRECTION' OR version_number <> 1
                )
            """
        )
    ).scalar_one()
    if populated:
        raise RuntimeError(
            "M07 downgrade refused: populated M07 workflow state cannot be discarded"
        )

    for trigger, table in (
        ("trg_approval_route_template_steps_m07", "approval_route_template_steps"),
        ("trg_approval_route_templates_m07", "approval_route_templates"),
        ("trg_approval_routes_m07", "approval_routes"),
        ("trg_approval_steps_m07", "approval_steps"),
        ("trg_correction_evidence_insert_m07", "correction_evidence"),
        ("trg_corrections_m07", "corrections"),
        ("trg_work_report_comments_m07_append_only", "work_report_comments"),
        ("trg_correction_evidence_m07_append_only", "correction_evidence"),
        ("trg_approval_command_results_m07_append_only", "approval_command_results"),
        ("trg_approval_events_m07_append_only", "approval_events"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for function in (
        "twb_guard_template_m07()",
        "twb_guard_approval_route_m07()",
        "twb_guard_approval_step_m07()",
        "twb_guard_correction_evidence_insert_m07()",
        "twb_guard_correction_m07()",
        "twb_m07_append_only()",
    ):
        op.execute(f"DROP FUNCTION {function}")

    op.execute("DROP TRIGGER trg_work_reports_m07 ON work_reports")
    op.execute("DROP FUNCTION twb_guard_work_report_m07()")
    # Restore the exact M06 work-report guard before removing M07 schema.
    op.execute(
        """
        CREATE FUNCTION twb_guard_work_report_m06() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.request_fingerprint IS NULL THEN RETURN NEW; END IF;
            IF NEW.status <> 'DRAFT' OR NEW.submitted_at IS NOT NULL OR NEW.is_overplan
               OR NEW.overplan_quantity <> 0 OR NEW.control_flags <> '{}'::jsonb THEN
              RAISE EXCEPTION 'new M06 work report must be a clean fingerprinted draft'
                USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
          END IF;
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'work report deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'non-draft work report is immutable' USING ERRCODE = '23514';
          END IF;
          IF NEW.lock_version <> OLD.lock_version + 1 THEN
            RAISE EXCEPTION 'work report lock version must advance exactly once'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.allocation_id IS DISTINCT FROM OLD.allocation_id
             OR NEW.author_id IS DISTINCT FROM OLD.author_id
             OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
             OR NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint
             OR NEW.created_at IS DISTINCT FROM OLD.created_at
             OR NEW.confirmed_quantity IS DISTINCT FROM OLD.confirmed_quantity
             OR NEW.approved_at IS DISTINCT FROM OLD.approved_at
             OR NEW.rejected_at IS DISTINCT FROM OLD.rejected_at THEN
            RAISE EXCEPTION 'work report identity and M07 fields are immutable'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.status NOT IN ('DRAFT', 'CANCELLED', 'SUBMITTED', 'OVERPLAN_REVIEW') THEN
            RAISE EXCEPTION 'invalid M06 work report transition' USING ERRCODE = '23514';
          END IF;
          IF NEW.status = OLD.status AND (
             NEW.submitted_at IS DISTINCT FROM OLD.submitted_at
             OR NEW.is_overplan IS DISTINCT FROM OLD.is_overplan
             OR NEW.overplan_quantity IS DISTINCT FROM OLD.overplan_quantity
             OR NEW.control_flags IS DISTINCT FROM OLD.control_flags) THEN
            RAISE EXCEPTION 'draft submission controls cannot change without transition'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.status IS DISTINCT FROM OLD.status THEN
            IF NEW.performed_on IS DISTINCT FROM OLD.performed_on
               OR NEW.quantity IS DISTINCT FROM OLD.quantity
               OR NEW.crew_size IS DISTINCT FROM OLD.crew_size
               OR NEW.crew_name IS DISTINCT FROM OLD.crew_name
               OR NEW.labor_hours IS DISTINCT FROM OLD.labor_hours
               OR NEW.contractor_organization_id IS DISTINCT FROM OLD.contractor_organization_id
               OR NEW.comment IS DISTINCT FROM OLD.comment THEN
              RAISE EXCEPTION 'draft fields and status cannot change together'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'SUBMITTED' AND (
              NEW.submitted_at IS NULL OR NEW.is_overplan OR NEW.overplan_quantity <> 0
            ) THEN
              RAISE EXCEPTION 'submitted report has inconsistent controls'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'OVERPLAN_REVIEW' AND (
              NEW.submitted_at IS NULL OR NOT NEW.is_overplan OR NEW.overplan_quantity <= 0
            ) THEN
              RAISE EXCEPTION 'overplan report has inconsistent controls'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'CANCELLED' AND (
              NEW.submitted_at IS NOT NULL OR NEW.is_overplan OR NEW.overplan_quantity <> 0
              OR NEW.control_flags IS DISTINCT FROM OLD.control_flags
            ) THEN
              RAISE EXCEPTION 'cancelled draft cannot be submitted'
                USING ERRCODE = '23514';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_work_reports_m06
        BEFORE INSERT OR UPDATE OR DELETE ON work_reports
        FOR EACH ROW EXECUTE FUNCTION twb_guard_work_report_m06()
        """
    )
    op.drop_constraint(
        op.f("ck_work_reports_confirmed_quantity_positive"), "work_reports", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_work_reports_confirmed_quantity_range"),
        "work_reports",
        "confirmed_quantity IS NULL OR "
        "(confirmed_quantity >= 0 AND confirmed_quantity <= quantity)",
    )

    op.drop_table("approval_command_results")
    op.drop_table("approval_events")
    op.drop_index("uq_approval_steps_one_active_route", table_name="approval_steps")
    op.drop_index("ix_approval_steps_claimed_user", table_name="approval_steps")
    op.drop_index("ix_approval_steps_claimable_role", table_name="approval_steps")
    for name in (
        "claim_decision_consistent",
        "kind_allowed",
        "role_snapshot_consistent",
    ):
        op.drop_constraint(op.f(f"ck_approval_steps_{name}"), "approval_steps", type_="check")
    op.drop_constraint(op.f("uq_approval_steps_id_route_id"), "approval_steps", type_="unique")
    for column, target in (
        ("comment_id", "work_report_comments"),
        ("claimed_by_id", "users"),
        ("required_role_id", "roles"),
    ):
        op.drop_constraint(
            op.f(f"fk_approval_steps_{column}_{target}"),
            "approval_steps",
            type_="foreignkey",
        )
    for column in ("comment_id", "claimed_by_id", "step_kind", "required_role_id"):
        op.drop_column("approval_steps", column)

    op.drop_constraint(
        op.f("ck_approval_routes_template_snapshot_consistent"),
        "approval_routes",
        type_="check",
    )
    for name in (
        "fk_approval_routes_object_id_project_id_objects",
        "fk_approval_routes_template_id_template_version_approval_route_templates",
        "fk_approval_routes_project_id_projects",
    ):
        op.drop_constraint(op.f(name), "approval_routes", type_="foreignkey")
    for column in ("object_id", "project_id", "template_version", "template_id"):
        op.drop_column("approval_routes", column)

    op.drop_table("correction_evidence")
    op.drop_index("uq_corrections_active_report", table_name="corrections")
    for name in (
        "snapshot_lifecycle_consistent",
        "submission_consistent",
        "snapshot_complete",
        "submission_fingerprint_valid",
        "effective_crew_name_valid",
        "effective_crew_positive",
        "effective_labor_nonnegative",
        "overplan_consistent",
        "overplan_quantity_nonnegative",
        "confirmed_quantity_range",
        "effective_quantity_positive",
        "has_changes",
        "version_positive",
        "kind_allowed",
        "status_allowed",
    ):
        op.drop_constraint(op.f(f"ck_corrections_{name}"), "corrections", type_="check")
    op.drop_constraint(
        op.f("uq_corrections_submission_idempotency_key"), "corrections", type_="unique"
    )
    op.drop_constraint(op.f("uq_corrections_predecessor_id"), "corrections", type_="unique")
    op.drop_constraint(
        op.f("uq_corrections_work_report_id_version_number"), "corrections", type_="unique"
    )
    op.drop_constraint(
        op.f("fk_corrections_effective_contractor_organization_id_organizations"),
        "corrections",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_corrections_predecessor_id_corrections"),
        "corrections",
        type_="foreignkey",
    )
    for column in (
        "submitted_at",
        "submission_fingerprint",
        "submission_idempotency_key",
        "overplan_quantity",
        "is_overplan",
        "control_flags",
        "effective_comment",
        "effective_contractor_organization_id",
        "effective_crew_name",
        "effective_crew_size",
        "effective_labor_hours",
        "effective_performed_on",
        "confirmed_quantity",
        "effective_quantity",
        "snapshot_version",
        "predecessor_id",
        "version_number",
        "kind",
    ):
        op.drop_column("corrections", column)
    op.create_check_constraint(
        op.f("ck_corrections_status_allowed"),
        "corrections",
        "status IN ('CORRECTION_PENDING', 'CORRECTION_APPROVED', "
        "'CORRECTION_REJECTED', 'CANCELLED')",
    )
    op.create_check_constraint(
        op.f("ck_corrections_has_changes"),
        "corrections",
        "quantity_delta <> 0 OR labor_hours_delta <> 0 OR crew_size_delta <> 0 OR "
        "changes <> '{}'::jsonb",
    )
    op.drop_table("approval_route_template_steps")
    op.drop_table("approval_route_templates")

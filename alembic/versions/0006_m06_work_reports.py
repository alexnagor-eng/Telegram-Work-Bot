"""M06 Telegram work reports

Revision ID: 0006_m06_work_reports
Revises: 0005_m05_work_items
Create Date: 2026-09-10 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_m06_work_reports"
down_revision: str | Sequence[str] | None = "0005_m05_work_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("work_reports", sa.Column("crew_name", sa.String(length=200), nullable=True))
    op.add_column(
        "work_reports", sa.Column("request_fingerprint", sa.String(length=64), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_work_reports_crew_name_valid"),
        "work_reports",
        "crew_name IS NULL OR (btrim(crew_name) <> '' AND char_length(crew_name) <= 200)",
    )
    op.create_check_constraint(
        op.f("ck_work_reports_request_fingerprint_valid"),
        "work_reports",
        "request_fingerprint IS NULL OR request_fingerprint ~ '^[0-9a-f]{64}$'",
    )
    op.create_index(
        "ix_work_reports_author_status_updated",
        "work_reports",
        ["author_id", "status", "updated_at"],
        unique=False,
    )

    op.add_column(
        "work_report_photos", sa.Column("telegram_file_unique_id", sa.String(512), nullable=True)
    )
    op.add_column("work_report_photos", sa.Column("idempotency_key", sa.UUID(), nullable=True))
    op.add_column(
        "work_report_photos", sa.Column("content_type", sa.String(length=32), nullable=True)
    )
    op.add_column("work_report_photos", sa.Column("size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("work_report_photos", sa.Column("width", sa.Integer(), nullable=True))
    op.add_column("work_report_photos", sa.Column("height", sa.Integer(), nullable=True))
    op.add_column(
        "work_report_photos", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("work_report_photos", sa.Column("removed_by_id", sa.UUID(), nullable=True))
    op.create_check_constraint(
        op.f("ck_work_report_photos_sha256_valid"),
        "work_report_photos",
        "sha256 ~ '^[0-9a-f]{64}$'",
    )
    op.drop_constraint(
        op.f("ck_work_report_photos_sha256_length"), "work_report_photos", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_size_positive"),
        "work_report_photos",
        "size_bytes IS NULL OR size_bytes > 0",
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_width_positive"),
        "work_report_photos",
        "width IS NULL OR width > 0",
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_height_positive"),
        "work_report_photos",
        "height IS NULL OR height > 0",
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_content_type_allowed"),
        "work_report_photos",
        "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png', 'image/webp')",
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_metadata_complete"),
        "work_report_photos",
        "(content_type IS NULL AND size_bytes IS NULL AND width IS NULL AND height IS NULL) OR "
        "(content_type IS NOT NULL AND size_bytes IS NOT NULL "
        "AND width IS NOT NULL AND height IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_work_report_photos_removal_consistent"),
        "work_report_photos",
        "(removed_at IS NULL) = (removed_by_id IS NULL)",
    )
    op.create_foreign_key(
        op.f("fk_work_report_photos_removed_by_id_users"),
        "work_report_photos",
        "users",
        ["removed_by_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        op.f("uq_work_report_photos_idempotency_key"),
        "work_report_photos",
        ["idempotency_key"],
    )
    op.create_index(
        "ix_work_report_photos_active",
        "work_report_photos",
        ["work_report_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("removed_at IS NULL"),
    )

    op.add_column(
        "work_report_status_history",
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_work_report_status_history_request_fingerprint_valid"),
        "work_report_status_history",
        "request_fingerprint IS NULL OR request_fingerprint ~ '^[0-9a-f]{64}$'",
    )

    op.execute("DROP TRIGGER trg_work_reports_protect_approved ON work_reports")
    op.execute("DROP FUNCTION twb_protect_approved_work_report()")
    op.execute(
        """
        CREATE FUNCTION twb_guard_work_report_m06() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.request_fingerprint IS NULL THEN
              RETURN NEW;
            END IF;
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
    op.execute(
        """
        CREATE FUNCTION twb_guard_work_report_photo_m06() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE parent_status varchar;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            SELECT status INTO parent_status FROM work_reports WHERE id = NEW.work_report_id;
            IF parent_status IS DISTINCT FROM 'DRAFT' THEN
              RAISE EXCEPTION 'photos can only be added to a draft'
                USING ERRCODE = '23514';
            END IF;
            IF NEW.idempotency_key IS NULL AND NEW.content_type IS NULL
               AND NEW.size_bytes IS NULL AND NEW.width IS NULL AND NEW.height IS NULL THEN
              RETURN NEW;
            END IF;
            IF NEW.idempotency_key IS NULL OR NEW.content_type IS NULL OR NEW.size_bytes IS NULL
               OR NEW.width IS NULL OR NEW.height IS NULL THEN
              RAISE EXCEPTION 'new M06 photo requires draft parent and complete evidence'
                USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
          END IF;
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'work report photo deletion is forbidden' USING ERRCODE = '23514';
          END IF;
          IF OLD.removed_at IS NOT NULL THEN
            RAISE EXCEPTION 'removed work report photo is immutable' USING ERRCODE = '23514';
          END IF;
          IF NEW.work_report_id IS DISTINCT FROM OLD.work_report_id
             OR NEW.uploaded_by_id IS DISTINCT FROM OLD.uploaded_by_id
             OR NEW.storage_key IS DISTINCT FROM OLD.storage_key
             OR NEW.telegram_file_id IS DISTINCT FROM OLD.telegram_file_id
             OR NEW.telegram_file_unique_id IS DISTINCT FROM OLD.telegram_file_unique_id
             OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
             OR NEW.content_type IS DISTINCT FROM OLD.content_type
             OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
             OR NEW.width IS DISTINCT FROM OLD.width
             OR NEW.height IS DISTINCT FROM OLD.height
             OR NEW.sha256 IS DISTINCT FROM OLD.sha256
             OR NEW.caption IS DISTINCT FROM OLD.caption
             OR NEW.captured_at IS DISTINCT FROM OLD.captured_at
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'work report photo evidence is immutable'
              USING ERRCODE = '23514';
          END IF;
          IF NEW.removed_at IS NULL OR NEW.removed_by_id IS NULL THEN
            RAISE EXCEPTION 'photo update must be logical removal' USING ERRCODE = '23514';
          END IF;
          SELECT status INTO parent_status FROM work_reports WHERE id = OLD.work_report_id;
          IF parent_status IS DISTINCT FROM 'DRAFT' THEN
            RAISE EXCEPTION 'photos can only be removed from a draft'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_work_report_photos_m06
        BEFORE INSERT OR UPDATE OR DELETE ON work_report_photos
        FOR EACH ROW EXECUTE FUNCTION twb_guard_work_report_photo_m06()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_work_report_history_m06() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'work report status history is append-only' USING ERRCODE = '23514';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_work_report_history_m06
        BEFORE UPDATE OR DELETE ON work_report_status_history
        FOR EACH ROW EXECUTE FUNCTION twb_guard_work_report_history_m06()
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    populated = bind.execute(
        sa.text(
            """
            SELECT EXISTS (
              SELECT 1 FROM work_reports
              WHERE crew_name IS NOT NULL OR request_fingerprint IS NOT NULL
            ) OR EXISTS (
              SELECT 1 FROM work_report_photos
              WHERE telegram_file_unique_id IS NOT NULL OR idempotency_key IS NOT NULL
                 OR content_type IS NOT NULL OR size_bytes IS NOT NULL
                 OR width IS NOT NULL OR height IS NOT NULL
                 OR removed_at IS NOT NULL OR removed_by_id IS NOT NULL
            ) OR EXISTS (
              SELECT 1 FROM work_report_status_history WHERE request_fingerprint IS NOT NULL
            )
            """
        )
    ).scalar_one()
    if populated:
        raise RuntimeError("M06 downgrade refused: populated M06 evidence cannot be discarded")

    op.execute("DROP TRIGGER trg_work_report_history_m06 ON work_report_status_history")
    op.execute("DROP FUNCTION twb_guard_work_report_history_m06()")
    op.execute("DROP TRIGGER trg_work_report_photos_m06 ON work_report_photos")
    op.execute("DROP FUNCTION twb_guard_work_report_photo_m06()")
    op.execute("DROP TRIGGER trg_work_reports_m06 ON work_reports")
    op.execute("DROP FUNCTION twb_guard_work_report_m06()")
    op.execute(
        """
        CREATE FUNCTION twb_protect_approved_work_report() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status = 'APPROVED' THEN
            RAISE EXCEPTION 'approved work report is immutable; create a correction'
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
        CREATE TRIGGER trg_work_reports_protect_approved
        BEFORE UPDATE OR DELETE ON work_reports
        FOR EACH ROW EXECUTE FUNCTION twb_protect_approved_work_report()
        """
    )

    op.drop_constraint(
        op.f("ck_work_report_status_history_request_fingerprint_valid"),
        "work_report_status_history",
        type_="check",
    )
    op.drop_column("work_report_status_history", "request_fingerprint")

    op.drop_index("ix_work_report_photos_active", table_name="work_report_photos")
    op.drop_constraint(
        op.f("uq_work_report_photos_idempotency_key"), "work_report_photos", type_="unique"
    )
    op.drop_constraint(
        op.f("fk_work_report_photos_removed_by_id_users"),
        "work_report_photos",
        type_="foreignkey",
    )
    for name in (
        "removal_consistent",
        "metadata_complete",
        "content_type_allowed",
        "height_positive",
        "width_positive",
        "size_positive",
        "sha256_valid",
    ):
        op.drop_constraint(
            op.f(f"ck_work_report_photos_{name}"), "work_report_photos", type_="check"
        )
    op.create_check_constraint(
        op.f("ck_work_report_photos_sha256_length"),
        "work_report_photos",
        "char_length(sha256) = 64",
    )
    for column in (
        "removed_by_id",
        "removed_at",
        "height",
        "width",
        "size_bytes",
        "content_type",
        "idempotency_key",
        "telegram_file_unique_id",
    ):
        op.drop_column("work_report_photos", column)

    op.drop_index("ix_work_reports_author_status_updated", table_name="work_reports")
    op.drop_constraint(
        op.f("ck_work_reports_request_fingerprint_valid"), "work_reports", type_="check"
    )
    op.drop_constraint(op.f("ck_work_reports_crew_name_valid"), "work_reports", type_="check")
    op.drop_column("work_reports", "request_fingerprint")
    op.drop_column("work_reports", "crew_name")

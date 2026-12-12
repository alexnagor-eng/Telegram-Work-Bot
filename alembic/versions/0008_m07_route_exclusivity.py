"""Enforce one active approval route per WorkReport aggregate.

Revision ID: 0008_m07_route_exclusivity
Revises: 0007_m07_approval_workflow
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_m07_route_exclusivity"
down_revision: str | Sequence[str] | None = "0007_m07_approval_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Block invariant-changing DML until preflight and both guards are installed.
    op.execute("LOCK TABLE approval_routes, corrections IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    duplicate = bind.execute(
        sa.text(
            """
            SELECT COALESCE(ar.work_report_id, c.work_report_id) AS report_id
            FROM approval_routes ar
            LEFT JOIN corrections c ON c.id = ar.correction_id
            WHERE ar.status IN ('PENDING', 'ACTIVE')
            GROUP BY COALESCE(ar.work_report_id, c.work_report_id)
            HAVING count(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "M07 route-exclusivity upgrade refused: multiple active routes exist "
            "for one WorkReport aggregate"
        )

    op.execute(
        """
        CREATE FUNCTION twb_guard_correction_provenance_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.work_report_id IS DISTINCT FROM OLD.work_report_id THEN
            RAISE EXCEPTION 'correction WorkReport provenance is immutable'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_correction_provenance_m07
        BEFORE UPDATE OF work_report_id ON corrections
        FOR EACH ROW EXECUTE FUNCTION twb_guard_correction_provenance_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_guard_route_exclusivity_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
          target_report_id uuid;
        BEGIN
          IF NEW.status NOT IN ('PENDING', 'ACTIVE') THEN
            RETURN NEW;
          END IF;

          IF NEW.work_report_id IS NOT NULL THEN
            target_report_id := NEW.work_report_id;
          ELSE
            SELECT work_report_id INTO target_report_id
            FROM corrections
            WHERE id = NEW.correction_id;
          END IF;

          IF target_report_id IS NULL THEN
            RAISE EXCEPTION 'active approval route requires a WorkReport aggregate'
              USING ERRCODE = '23514';
          END IF;

          PERFORM id FROM work_reports WHERE id = target_report_id FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'active approval route target is unavailable'
              USING ERRCODE = '23514';
          END IF;

          IF EXISTS (
            SELECT 1
            FROM approval_routes existing
            LEFT JOIN corrections existing_correction
              ON existing_correction.id = existing.correction_id
            WHERE existing.id <> NEW.id
              AND existing.status IN ('PENDING', 'ACTIVE')
              AND COALESCE(existing.work_report_id, existing_correction.work_report_id)
                    = target_report_id
          ) THEN
            RAISE EXCEPTION 'only one active approval route is allowed per WorkReport aggregate'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_route_exclusivity_m07
        BEFORE INSERT OR UPDATE OF status, work_report_id, correction_id ON approval_routes
        FOR EACH ROW EXECUTE FUNCTION twb_guard_route_exclusivity_m07()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_route_exclusivity_m07 ON approval_routes")
    op.execute("DROP FUNCTION twb_guard_route_exclusivity_m07()")
    op.execute("DROP TRIGGER trg_correction_provenance_m07 ON corrections")
    op.execute("DROP FUNCTION twb_guard_correction_provenance_m07()")

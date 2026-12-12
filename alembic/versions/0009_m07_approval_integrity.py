"""Enforce deferred approval aggregate integrity and evidence serialization.

Revision ID: 0009_m07_approval_integrity
Revises: 0008_m07_route_exclusivity
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_m07_approval_integrity"
down_revision: str | Sequence[str] | None = "0008_m07_route_exclusivity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "LOCK TABLE work_reports, corrections, approval_routes, approval_steps, "
        "correction_evidence IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute(
        """
        CREATE FUNCTION twb_validate_approval_aggregate_m07(target_report_id uuid) RETURNS void
        LANGUAGE plpgsql AS $$
        DECLARE
          report_status varchar;
          latest_route_status varchar;
        BEGIN
          IF target_report_id IS NULL THEN RETURN; END IF;

          SELECT status INTO report_status FROM work_reports WHERE id = target_report_id;
          IF NOT FOUND THEN RETURN; END IF;

          IF EXISTS (
            SELECT 1
            FROM approval_routes ar
            LEFT JOIN corrections c ON c.id = ar.correction_id
            WHERE COALESCE(ar.work_report_id, c.work_report_id) = target_report_id
              AND (ar.template_id IS NOT NULL OR ar.status NOT IN ('PENDING', 'ACTIVE'))
              AND (
                (ar.status IN ('PENDING', 'ACTIVE') AND NOT EXISTS (
                  SELECT 1 FROM approval_steps current_step
                  WHERE current_step.route_id = ar.id
                    AND current_step.step_order = ar.current_step
                    AND current_step.status IN ('PENDING', 'ACTIVE')
                ))
                OR (ar.status NOT IN ('PENDING', 'ACTIVE') AND (
                  ar.completed_at IS NULL
                  OR EXISTS (
                    SELECT 1 FROM approval_steps unfinished
                    WHERE unfinished.route_id = ar.id
                      AND unfinished.status IN ('PENDING', 'ACTIVE')
                  )
                  OR NOT EXISTS (
                    SELECT 1 FROM approval_steps decided
                    WHERE decided.route_id = ar.id
                      AND decided.step_order = ar.current_step
                      AND (
                        (ar.status = 'APPROVED'
                          AND decided.status IN ('APPROVED', 'PARTIALLY_APPROVED'))
                        OR (ar.status = 'REVISION_REQUIRED'
                          AND decided.status = 'REVISION_REQUIRED')
                        OR (ar.status = 'REJECTED' AND decided.status = 'REJECTED')
                        OR (ar.status = 'CANCELLED' AND decided.status = 'SKIPPED')
                      )
                  )
                  OR (ar.status = 'APPROVED' AND ar.current_step IS DISTINCT FROM (
                    SELECT max(final_step.step_order)
                    FROM approval_steps final_step WHERE final_step.route_id = ar.id
                  ))
                  OR EXISTS (
                    SELECT 1 FROM approval_steps prior_step
                    WHERE prior_step.route_id = ar.id
                      AND prior_step.step_order < ar.current_step
                      AND prior_step.status <> 'APPROVED'
                  )
                  OR EXISTS (
                    SELECT 1 FROM approval_steps later_step
                    WHERE later_step.route_id = ar.id
                      AND later_step.step_order > ar.current_step
                      AND later_step.status <> 'SKIPPED'
                  )
                ))
              )
          ) THEN
            RAISE EXCEPTION 'approval route and step aggregate is inconsistent'
              USING ERRCODE = '23514';
          END IF;

          IF EXISTS (
            SELECT 1
            FROM corrections c
            WHERE c.work_report_id = target_report_id
              AND (c.snapshot_version = 1 OR EXISTS (
                SELECT 1 FROM approval_routes routed WHERE routed.correction_id = c.id
              ))
              AND (
                (c.status = 'REVISION_DRAFT' AND EXISTS (
                  SELECT 1 FROM approval_routes ar WHERE ar.correction_id = c.id
                ))
                OR (c.status = 'CORRECTION_PENDING' AND (
                  NOT EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id)
                  OR EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id
                      AND ar.status NOT IN ('PENDING', 'ACTIVE'))
                ))
                OR (c.status = 'CORRECTION_APPROVED' AND (
                  NOT EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id)
                  OR EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id AND ar.status <> 'APPROVED')
                ))
                OR (c.status = 'REVISION_REQUIRED' AND (
                  NOT EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id)
                  OR EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id AND ar.status <> 'REVISION_REQUIRED')
                ))
                OR (c.status = 'CORRECTION_REJECTED' AND (
                  NOT EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id)
                  OR EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id AND ar.status <> 'REJECTED')
                ))
                OR (c.status = 'CANCELLED' AND (
                  NOT EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id)
                  OR EXISTS (SELECT 1 FROM approval_routes ar
                    WHERE ar.correction_id = c.id AND ar.status <> 'CANCELLED')
                ))
              )
          ) THEN
            RAISE EXCEPTION 'correction and approval route aggregate is inconsistent'
              USING ERRCODE = '23514';
          END IF;

          SELECT ar.status INTO latest_route_status
          FROM approval_routes ar
          LEFT JOIN corrections c ON c.id = ar.correction_id
          WHERE (ar.work_report_id = target_report_id
              OR (c.work_report_id = target_report_id AND c.kind = 'REVISION'))
          ORDER BY COALESCE(c.version_number, 0) DESC, ar.attempt_number DESC,
            ar.created_at DESC, ar.id DESC
          LIMIT 1;

          IF latest_route_status IS NOT NULL AND NOT (
            (latest_route_status IN ('PENDING', 'ACTIVE')
              AND report_status IN ('SUBMITTED', 'OVERPLAN_REVIEW', 'UNDER_REVIEW'))
            OR (latest_route_status = 'APPROVED' AND report_status = 'APPROVED')
            OR (latest_route_status = 'REVISION_REQUIRED'
              AND report_status = 'REVISION_REQUIRED')
            OR (latest_route_status = 'REJECTED' AND report_status = 'REJECTED')
            OR (latest_route_status = 'CANCELLED' AND report_status = 'CANCELLED')
          ) THEN
            RAISE EXCEPTION 'WorkReport and latest approval route are inconsistent'
              USING ERRCODE = '23514';
          END IF;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_check_approval_aggregate_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE target_report_id uuid;
        BEGIN
          IF TG_TABLE_NAME = 'work_reports' THEN
            target_report_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
          ELSIF TG_TABLE_NAME = 'corrections' THEN
            target_report_id := CASE
              WHEN TG_OP = 'DELETE' THEN OLD.work_report_id ELSE NEW.work_report_id END;
          ELSIF TG_TABLE_NAME = 'approval_routes' THEN
            IF TG_OP = 'DELETE' THEN
              target_report_id := OLD.work_report_id;
              IF target_report_id IS NULL THEN
                SELECT work_report_id INTO target_report_id
                FROM corrections WHERE id = OLD.correction_id;
              END IF;
            ELSE
              target_report_id := NEW.work_report_id;
              IF target_report_id IS NULL THEN
                SELECT work_report_id INTO target_report_id
                FROM corrections WHERE id = NEW.correction_id;
              END IF;
            END IF;
          ELSE
            SELECT COALESCE(ar.work_report_id, c.work_report_id) INTO target_report_id
            FROM approval_routes ar
            LEFT JOIN corrections c ON c.id = ar.correction_id
            WHERE ar.id = CASE WHEN TG_OP = 'DELETE' THEN OLD.route_id ELSE NEW.route_id END;
          END IF;
          PERFORM twb_validate_approval_aggregate_m07(target_report_id);
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    for table in ("work_reports", "corrections", "approval_routes", "approval_steps"):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER trg_{table}_aggregate_m07 "
            f"AFTER INSERT OR UPDATE OR DELETE ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION twb_check_approval_aggregate_m07()"
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION twb_guard_correction_evidence_insert_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE parent_submitted_at timestamptz;
        DECLARE parent_status varchar;
        BEGIN
          SELECT submitted_at, status INTO parent_submitted_at, parent_status
          FROM corrections WHERE id = NEW.correction_id FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'correction evidence requires a parent correction'
              USING ERRCODE = '23514';
          END IF;
          IF parent_submitted_at IS NOT NULL OR parent_status IN
             ('REVISION_REQUIRED', 'CORRECTION_APPROVED', 'CORRECTION_REJECTED', 'CANCELLED') THEN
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
        DO $$
        DECLARE candidate record;
        BEGIN
          FOR candidate IN
            SELECT DISTINCT report_id
            FROM (
              SELECT COALESCE(ar.work_report_id, c.work_report_id) AS report_id
              FROM approval_routes ar
              LEFT JOIN corrections c ON c.id = ar.correction_id
              UNION
              SELECT work_report_id FROM corrections WHERE snapshot_version = 1
            ) reports
          LOOP
            PERFORM twb_validate_approval_aggregate_m07(candidate.report_id);
          END LOOP;
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE work_reports, corrections, approval_routes, approval_steps, "
        "correction_evidence IN SHARE ROW EXCLUSIVE MODE"
    )
    for table in ("approval_steps", "approval_routes", "corrections", "work_reports"):
        op.execute(f"DROP TRIGGER trg_{table}_aggregate_m07 ON {table}")
    op.execute("DROP FUNCTION twb_check_approval_aggregate_m07()")
    op.execute("DROP FUNCTION twb_validate_approval_aggregate_m07(uuid)")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION twb_guard_correction_evidence_insert_m07() RETURNS trigger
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

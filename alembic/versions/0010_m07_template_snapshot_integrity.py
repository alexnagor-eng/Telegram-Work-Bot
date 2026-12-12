"""Serialize template-step mutation with route snapshot materialization.

Revision ID: 0010_m07_template_integrity
Revises: 0009_m07_approval_integrity
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_m07_template_integrity"
down_revision: str | Sequence[str] | None = "0009_m07_approval_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _guard_function(*, synchronize_steps: bool) -> str:
    step_guard = (
        """
          IF TG_OP = 'INSERT' THEN
            PERFORM id FROM approval_route_templates
            WHERE id = NEW.template_id FOR UPDATE;
            IF EXISTS (
              SELECT 1 FROM approval_routes WHERE template_id = NEW.template_id
            ) THEN
              RAISE EXCEPTION 'used approval template steps are immutable'
                USING ERRCODE = '23514';
            END IF;
          ELSIF TG_OP = 'UPDATE' THEN
            PERFORM id FROM approval_route_templates
            WHERE id IN (OLD.template_id, NEW.template_id)
            ORDER BY id FOR UPDATE;
            IF EXISTS (
              SELECT 1 FROM approval_routes
              WHERE template_id IN (OLD.template_id, NEW.template_id)
            ) THEN
              RAISE EXCEPTION 'used approval template steps are immutable'
                USING ERRCODE = '23514';
            END IF;
          ELSE
            PERFORM id FROM approval_route_templates
            WHERE id = OLD.template_id FOR UPDATE;
            IF EXISTS (
              SELECT 1 FROM approval_routes WHERE template_id = OLD.template_id
            ) THEN
              RAISE EXCEPTION 'used approval template steps are immutable'
                USING ERRCODE = '23514';
            END IF;
          END IF;
        """
        if synchronize_steps
        else """
          IF EXISTS (SELECT 1 FROM approval_routes WHERE template_id = OLD.template_id) THEN
            RAISE EXCEPTION 'used approval template steps are immutable'
              USING ERRCODE = '23514';
          END IF;
        """
    )
    return f"""
        CREATE OR REPLACE FUNCTION twb_guard_template_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME = 'approval_route_template_steps' THEN
            {step_guard}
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


def _replace_step_trigger(*, include_insert: bool) -> None:
    op.execute(
        "DROP TRIGGER trg_approval_route_template_steps_m07 ON approval_route_template_steps"
    )
    events = "INSERT OR UPDATE OR DELETE" if include_insert else "UPDATE OR DELETE"
    op.execute(
        "CREATE TRIGGER trg_approval_route_template_steps_m07 "
        f"BEFORE {events} ON approval_route_template_steps "
        "FOR EACH ROW EXECUTE FUNCTION twb_guard_template_m07()"
    )


def upgrade() -> None:
    op.execute(
        "LOCK TABLE approval_route_templates, approval_route_template_steps, "
        "approval_routes, approval_steps IN SHARE ROW EXCLUSIVE MODE"
    )
    bind = op.get_bind()
    inconsistent = bind.execute(
        sa.text(
            """
            SELECT ar.id
            FROM approval_routes ar
            WHERE ar.template_id IS NOT NULL
              AND (
                (SELECT count(*) FROM approval_steps route_step
                 WHERE route_step.route_id = ar.id)
                <>
                (SELECT count(*) FROM approval_route_template_steps template_step
                 WHERE template_step.template_id = ar.template_id)
                OR EXISTS (
                  SELECT 1
                  FROM approval_steps route_step
                  WHERE route_step.route_id = ar.id
                    AND NOT EXISTS (
                      SELECT 1
                      FROM approval_route_template_steps template_step
                      WHERE template_step.template_id = ar.template_id
                        AND template_step.step_order = route_step.step_order
                        AND template_step.required_role_id = route_step.required_role_id
                        AND template_step.step_kind = route_step.step_kind
                    )
                )
              )
            LIMIT 1
            """
        )
    ).first()
    if inconsistent is not None:
        raise RuntimeError(
            "M07 template-snapshot upgrade refused: a route snapshot differs "
            "from its template version"
        )
    op.execute(_guard_function(synchronize_steps=True))
    _replace_step_trigger(include_insert=True)
    op.execute(
        """
        CREATE FUNCTION twb_lock_route_template_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.template_id IS NOT NULL THEN
            PERFORM id FROM approval_route_templates
            WHERE id = NEW.template_id FOR UPDATE;
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_approval_routes_00_template_lock_m07
        BEFORE INSERT ON approval_routes
        FOR EACH ROW EXECUTE FUNCTION twb_lock_route_template_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_validate_route_template_snapshot_m07(target_route_id uuid)
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE target_template_id uuid;
        BEGIN
          SELECT template_id INTO target_template_id
          FROM approval_routes WHERE id = target_route_id;
          IF NOT FOUND OR target_template_id IS NULL THEN RETURN; END IF;

          IF (SELECT count(*) FROM approval_steps route_step
              WHERE route_step.route_id = target_route_id)
             <>
             (SELECT count(*) FROM approval_route_template_steps template_step
              WHERE template_step.template_id = target_template_id)
             OR EXISTS (
               SELECT 1
               FROM approval_steps route_step
               WHERE route_step.route_id = target_route_id
                 AND NOT EXISTS (
                   SELECT 1
                   FROM approval_route_template_steps template_step
                   WHERE template_step.template_id = target_template_id
                     AND template_step.step_order = route_step.step_order
                     AND template_step.required_role_id = route_step.required_role_id
                     AND template_step.step_kind = route_step.step_kind
                 )
             ) THEN
            RAISE EXCEPTION 'route snapshot must match its template version'
              USING ERRCODE = '23514';
          END IF;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_check_route_template_snapshot_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM twb_validate_route_template_snapshot_m07(
            CASE WHEN TG_OP = 'DELETE' THEN OLD.route_id ELSE NEW.route_id END
          );
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_approval_steps_template_snapshot_m07
        AFTER INSERT OR UPDATE OR DELETE ON approval_steps
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION twb_check_route_template_snapshot_m07()
        """
    )
    op.execute(
        """
        CREATE FUNCTION twb_check_route_template_route_m07() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM twb_validate_route_template_snapshot_m07(
            CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END
          );
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_approval_routes_template_snapshot_m07
        AFTER INSERT OR UPDATE OR DELETE ON approval_routes
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION twb_check_route_template_route_m07()
        """
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE approval_route_templates, approval_route_template_steps, "
        "approval_routes, approval_steps IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute("DROP TRIGGER trg_approval_steps_template_snapshot_m07 ON approval_steps")
    op.execute("DROP TRIGGER trg_approval_routes_template_snapshot_m07 ON approval_routes")
    op.execute("DROP FUNCTION twb_check_route_template_snapshot_m07()")
    op.execute("DROP FUNCTION twb_check_route_template_route_m07()")
    op.execute("DROP FUNCTION twb_validate_route_template_snapshot_m07(uuid)")
    op.execute("DROP TRIGGER trg_approval_routes_00_template_lock_m07 ON approval_routes")
    op.execute("DROP FUNCTION twb_lock_route_template_m07()")
    op.execute(_guard_function(synchronize_steps=False))
    _replace_step_trigger(include_insert=False)

"""Order route creation locks as WorkReport then template.

Revision ID: 0011_m07_route_lock_order
Revises: 0010_m07_template_integrity
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_m07_route_lock_order"
down_revision: str | Sequence[str] | None = "0010_m07_template_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_template_lock_trigger(*, old_name: str, new_name: str) -> None:
    op.execute("LOCK TABLE approval_routes IN SHARE ROW EXCLUSIVE MODE")
    op.execute(f"DROP TRIGGER {old_name} ON approval_routes")
    op.execute(
        f"CREATE TRIGGER {new_name} "
        "BEFORE INSERT ON approval_routes "
        "FOR EACH ROW EXECUTE FUNCTION twb_lock_route_template_m07()"
    )


def upgrade() -> None:
    _replace_template_lock_trigger(
        old_name="trg_approval_routes_00_template_lock_m07",
        new_name="trg_route_template_lock_m07",
    )


def downgrade() -> None:
    _replace_template_lock_trigger(
        old_name="trg_route_template_lock_m07",
        new_name="trg_approval_routes_00_template_lock_m07",
    )

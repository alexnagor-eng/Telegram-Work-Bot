"""M10 CP4 notification administration permissions.

Revision ID: 0014_m10_cp4_permissions
Revises: 0013_m10_notification_core
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_m10_cp4_permissions"
down_revision: str | Sequence[str] | None = "0013_m10_notification_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    definitions = (
        ("notification.view", "View notifications", "View scoped delivery history"),
        ("notification.retry", "Retry notifications", "Retry scoped terminal failures"),
    )
    role_map = {
        "notification.view": ("SYSTEM_ADMIN", "PROJECT_ADMIN", "PROJECT_MANAGER"),
        "notification.retry": ("SYSTEM_ADMIN", "PROJECT_ADMIN", "PROJECT_MANAGER"),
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


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            DELETE FROM role_permissions
            WHERE permission_id IN (
                SELECT id FROM permissions
                WHERE code IN ('notification.view', 'notification.retry')
            )
            """
        )
    )
    bind.execute(
        sa.text("DELETE FROM permissions WHERE code IN ('notification.view', 'notification.retry')")
    )

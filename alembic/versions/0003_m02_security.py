"""M02 authentication, RBAC seed data, sessions, and audit protection.

Revision ID: 0003_m02_security
Revises: 0002_m01_core
Create Date: 2026-09-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_m02_security"
down_revision: str | Sequence[str] | None = "0002_m01_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES: tuple[tuple[str, str, str], ...] = (
    ("SYSTEM_ADMIN", "System administrator", "Unrestricted system administration"),
    ("PROJECT_ADMIN", "Project administrator", "Administration within assigned scopes"),
    ("PROJECT_MANAGER", "Project manager", "Project delivery and approval management"),
    ("SITE_MANAGER", "Site manager", "Site execution and approval management"),
    ("FOREMAN", "Foreman", "Field work reporting"),
    ("CONTRACTOR", "Contractor", "Isolated contractor work reporting"),
    ("CONTROLLER", "Controller", "Independent work verification"),
    ("VIEWER", "Viewer", "Read-only operational access"),
    ("MANAGEMENT", "Management", "Management reporting and analytics"),
)

PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("data.view", "View data", "View operational data within access scope"),
    ("work_report.create", "Create work report", "Create a work report"),
    ("work_report.edit_draft", "Edit draft", "Edit a draft work report"),
    ("work_report.submit", "Submit report", "Submit a work report"),
    ("approval.approve", "Approve", "Approve work reports"),
    ("approval.reject", "Reject", "Reject or return work reports"),
    ("correction.manage", "Manage corrections", "Create and decide corrections"),
    ("overplan.approve", "Approve overplan", "Approve work above plan"),
    ("vor.import", "Import VOR", "Import source VOR/estimate documents"),
    ("dictionary.manage", "Manage dictionaries", "Manage reference dictionaries"),
    ("user.manage", "Manage users", "Create, block and unblock users"),
    ("access.manage", "Manage access", "Assign roles, permissions and scopes"),
    ("report.export", "Export reports", "Export operational reports"),
    ("finance.view", "View financial data", "View prices, costs and financial totals"),
    ("labor.view", "View labor data", "View crew and labor-hour data"),
    (
        "contractor_data.view",
        "View contractor data",
        "View contractor-related management data",
    ),
    ("audit.view", "View audit", "View immutable security and business audit events"),
)

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "SYSTEM_ADMIN": tuple(code for code, _, _ in PERMISSIONS),
    "PROJECT_ADMIN": tuple(code for code, _, _ in PERMISSIONS),
    "PROJECT_MANAGER": (
        "data.view",
        "work_report.create",
        "work_report.edit_draft",
        "work_report.submit",
        "approval.approve",
        "approval.reject",
        "correction.manage",
        "overplan.approve",
        "report.export",
        "finance.view",
        "labor.view",
        "contractor_data.view",
    ),
    "SITE_MANAGER": (
        "data.view",
        "work_report.create",
        "work_report.edit_draft",
        "work_report.submit",
        "approval.approve",
        "approval.reject",
        "correction.manage",
        "labor.view",
        "contractor_data.view",
    ),
    "FOREMAN": (
        "data.view",
        "work_report.create",
        "work_report.edit_draft",
        "work_report.submit",
        "labor.view",
        "contractor_data.view",
    ),
    "CONTRACTOR": (
        "data.view",
        "work_report.create",
        "work_report.edit_draft",
        "work_report.submit",
        "labor.view",
    ),
    "CONTROLLER": (
        "data.view",
        "approval.approve",
        "approval.reject",
        "correction.manage",
        "overplan.approve",
        "report.export",
        "labor.view",
        "contractor_data.view",
    ),
    "VIEWER": ("data.view",),
    "MANAGEMENT": (
        "data.view",
        "report.export",
        "finance.view",
        "labor.view",
        "contractor_data.view",
        "audit.view",
    ),
}


def upgrade() -> None:
    op.alter_column(
        "role_permissions",
        "granted_by_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )
    op.create_table(
        "web_sessions",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=1000), nullable=True),
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(csrf_token_hash) = 64",
            name=op.f("ck_web_sessions_csrf_token_hash_length"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f("ck_web_sessions_expiry_after_creation"),
        ),
        sa.CheckConstraint(
            "char_length(token_hash) = 64",
            name=op.f("ck_web_sessions_token_hash_length"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_web_sessions_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_web_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_web_sessions_token_hash")),
    )
    op.create_index(op.f("ix_web_sessions_user_id"), "web_sessions", ["user_id"], unique=False)
    op.create_index(
        "ix_web_sessions_user_active_expiry",
        "web_sessions",
        ["user_id", "expires_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_user_roles_delegator_active",
        "user_roles",
        ["delegated_from_user_id", "valid_until"],
        unique=False,
        postgresql_where=sa.text("delegated_from_user_id IS NOT NULL AND revoked_at IS NULL"),
    )
    op.create_index(
        "ix_user_access_scopes_assignment_validity",
        "user_access_scopes",
        ["user_role_id", "valid_from", "valid_until"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.execute(
        """
        CREATE INDEX ix_audit_log_login_subject_time
        ON audit_log ((details ->> 'subject_hash'), occurred_at)
        WHERE action = 'LOGIN_FAILURE'
        """
    )
    op.create_index(
        "ix_audit_log_login_ip_time",
        "audit_log",
        ["ip_address", "occurred_at"],
        unique=False,
        postgresql_where=sa.text("action = 'LOGIN_FAILURE'"),
    )
    op.execute(
        """
        CREATE FUNCTION twb_protect_audit_log()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only'
                USING ERRCODE = '23514', CONSTRAINT = 'audit_log_append_only';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_log_append_only
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION twb_protect_audit_log()
        """
    )

    bind = op.get_bind()
    for code, name, description in ROLES:
        bind.execute(
            sa.text(
                """
                INSERT INTO roles (code, name, description, is_system)
                VALUES (:code, :name, :description, true)
                ON CONFLICT (code) DO NOTHING
                """
            ),
            {"code": code, "name": name, "description": description},
        )
    for code, name, description in PERMISSIONS:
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
    for role_code, permission_codes in ROLE_PERMISSIONS.items():
        for permission_code in permission_codes:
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
                {"role_code": role_code, "permission_code": permission_code},
            )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS twb_protect_audit_log()")
    op.drop_index("ix_audit_log_login_ip_time", table_name="audit_log")
    op.execute("DROP INDEX IF EXISTS ix_audit_log_login_subject_time")
    op.drop_index("ix_user_access_scopes_assignment_validity", table_name="user_access_scopes")
    op.drop_index("ix_user_roles_delegator_active", table_name="user_roles")
    op.drop_index("ix_web_sessions_user_active_expiry", table_name="web_sessions")
    op.drop_index(op.f("ix_web_sessions_user_id"), table_name="web_sessions")
    op.drop_table("web_sessions")

    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM role_permissions WHERE granted_by_id IS NULL"))
    op.alter_column(
        "role_permissions",
        "granted_by_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    permission_codes = tuple(code for code, _, _ in PERMISSIONS)
    role_codes = tuple(code for code, _, _ in ROLES)
    bind.execute(
        sa.text(
            """
            DELETE FROM permissions
            WHERE code = ANY(:codes)
              AND NOT EXISTS (
                  SELECT 1 FROM role_permissions WHERE permission_id = permissions.id
              )
            """
        ),
        {"codes": list(permission_codes)},
    )
    bind.execute(
        sa.text(
            """
            DELETE FROM roles
            WHERE code = ANY(:codes)
              AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_id = roles.id)
              AND NOT EXISTS (SELECT 1 FROM role_permissions WHERE role_id = roles.id)
            """
        ),
        {"codes": list(role_codes)},
    )

"""Add invitation requests without changing existing user identities."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0026_access_requests"
down_revision: str | Sequence[str] | None = "0025_m13_purpose_export"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "access_requests",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("full_name", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("organization", sa.String(255), nullable=False),
        sa.Column("project_requested", sa.String(255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("ip_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("claim_hash", sa.String(64), unique=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("telegram_id", sa.BigInteger()),
        sa.Column(
            "approved_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            unique=True,
        ),
        sa.Column("decided_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("activation_hash", sa.String(64), unique=True),
        sa.Column("activation_expires_at", sa.DateTime(timezone=True)),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('UNVERIFIED','PENDING','APPROVED','REJECTED')", name="status_allowed"
        ),
        sa.CheckConstraint(
            "(status = 'UNVERIFIED' AND telegram_id IS NULL AND claim_hash IS NOT NULL)"
            " OR (status <> 'UNVERIFIED' AND telegram_id IS NOT NULL AND claim_hash IS NULL)",
            name="claim_state",
        ),
        sa.CheckConstraint(
            "(status = 'APPROVED') = (approved_user_id IS NOT NULL)", name="approval_state"
        ),
        sa.CheckConstraint(
            "(activation_hash IS NULL) = (activation_expires_at IS NULL)", name="activation_state"
        ),
        sa.CheckConstraint("telegram_id IS NULL OR telegram_id > 0", name="telegram_positive"),
    )
    op.create_index("ix_access_requests_ip_hash", "access_requests", ["ip_hash"])
    op.create_index(
        "uq_access_requests_telegram_active",
        "access_requests",
        ["telegram_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING','APPROVED')"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM access_requests")):
        raise RuntimeError("Cannot downgrade while access request history exists")
    op.drop_table("access_requests")

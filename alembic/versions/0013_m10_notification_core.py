"""M10 notification core persistence and delivery leases.

Revision ID: 0013_m10_notification_core
Revises: 0012_m09_report_foundation
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_m10_notification_core"
down_revision: str | Sequence[str] | None = "0012_m09_report_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_status_allowed"
    )
    with op.batch_alter_table("notifications") as batch:
        batch.add_column(sa.Column("next_attempt_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("claimed_by", sa.String(length=128)))
        batch.add_column(sa.Column("lease_until", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("failure_category", sa.String(length=32)))
        batch.add_column(sa.Column("failure_message", sa.String(length=500)))
        batch.add_column(sa.Column("failed_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("source_event_key", sa.UUID()))
    op.execute(
        """
        ALTER TABLE notifications ADD CONSTRAINT ck_notifications_status_allowed
        CHECK (status IN ('PENDING', 'CLAIMED', 'DELIVERED', 'RETRY_WAIT',
        'FAILED_TERMINAL', 'OBSOLETE', 'SENT', 'FAILED', 'READ',
        'ACKNOWLEDGED', 'CANCELLED'))
        """
    )

    op.create_index(
        "ix_notifications_delivery_due",
        "notifications",
        ["status", "next_attempt_at", "lease_until"],
    )
    op.create_index(
        "uq_notifications_source_event_recipient",
        "notifications",
        ["source_event_key", "recipient_user_id"],
        unique=True,
        postgresql_where=sa.text("source_event_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_notifications_source_event_recipient", table_name="notifications")
    op.drop_index("ix_notifications_delivery_due", table_name="notifications")
    op.execute(
        "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_status_allowed"
    )
    with op.batch_alter_table("notifications") as batch:
        batch.drop_column("source_event_key")
        batch.drop_column("failed_at")
        batch.drop_column("failure_message")
        batch.drop_column("failure_category")
        batch.drop_column("lease_until")
        batch.drop_column("claimed_by")
        batch.drop_column("next_attempt_at")
    op.execute(
        """
        ALTER TABLE notifications ADD CONSTRAINT ck_notifications_status_allowed
        CHECK (status IN ('PENDING', 'SENT', 'FAILED', 'READ', 'ACKNOWLEDGED', 'CANCELLED'))
        """
    )

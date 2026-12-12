"""Add durable Excel fact-import batches and report provenance."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0015_excel_fact_import"
down_revision: str | Sequence[str] | None = "0014_m10_cp4_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fact_import_batches",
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
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("template_version", sa.String(length=64), nullable=False),
        sa.Column("original_filename", sa.String(length=500), nullable=False),
        sa.Column("file_content", sa.LargeBinary(), nullable=False),
        sa.Column("row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="PENDING", nullable=False),
        sa.Column(
            "commands", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column(
            "summary", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("confirmation_nonce", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=128), nullable=True),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("author_id", "file_sha256", name="uq_fact_import_author_file"),
        sa.UniqueConstraint("id", "author_id", name="uq_fact_import_id_author"),
        sa.UniqueConstraint("confirmation_nonce"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'VALIDATED', 'IMPORTED', 'CANCELLED', 'FAILED')",
            name="status_allowed",
        ),
        sa.CheckConstraint("row_count >= 0", name="row_count_nonnegative"),
        sa.CheckConstraint("jsonb_typeof(commands) = 'array'", name="commands_array"),
        sa.CheckConstraint("jsonb_typeof(summary) = 'object'", name="summary_object"),
        sa.CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="file_sha256_hex"),
    )
    op.create_index("ix_fact_import_batches_author_id", "fact_import_batches", ["author_id"])
    op.add_column(
        "work_reports",
        sa.Column("source", sa.String(length=16), server_default="UNKNOWN", nullable=False),
    )
    op.add_column("work_reports", sa.Column("import_batch_id", sa.UUID(), nullable=True))
    op.add_column("work_reports", sa.Column("import_row_number", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_work_report_import_author",
        "work_reports",
        "fact_import_batches",
        ["import_batch_id", "author_id"],
        ["id", "author_id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "source_allowed", "work_reports", "source IN ('UNKNOWN', 'TELEGRAM', 'WEB', 'EXCEL')"
    )
    op.create_check_constraint(
        "import_source_consistent",
        "work_reports",
        "((source <> 'EXCEL' AND import_batch_id IS NULL AND import_row_number IS NULL) OR "
        "(source = 'EXCEL' AND import_batch_id IS NOT NULL "
        "AND import_row_number IS NOT NULL AND import_row_number >= 2))",
    )
    op.create_unique_constraint(
        "uq_work_report_import_row", "work_reports", ["import_batch_id", "import_row_number"]
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM fact_import_batches)")):
        raise RuntimeError("Cannot downgrade while Excel import history exists")
    op.drop_constraint("uq_work_report_import_row", "work_reports", type_="unique")
    op.drop_constraint("import_source_consistent", "work_reports", type_="check")
    op.drop_constraint("source_allowed", "work_reports", type_="check")
    op.drop_constraint("fk_work_report_import_author", "work_reports", type_="foreignkey")
    op.drop_column("work_reports", "import_row_number")
    op.drop_column("work_reports", "import_batch_id")
    op.drop_column("work_reports", "source")
    op.drop_index("ix_fact_import_batches_author_id", table_name="fact_import_batches")
    op.drop_table("fact_import_batches")

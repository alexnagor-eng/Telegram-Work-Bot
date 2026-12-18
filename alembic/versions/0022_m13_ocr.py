"""M13.08 immutable document evidence and durable OCR leases."""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0022_m13_ocr"
down_revision: str | Sequence[str] | None = "0021_m13_handover_safeguards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENTS = "material_ocr_documents"
ORIGINALS = "material_ocr_originals"
SUBMISSIONS = "material_ocr_submissions"
REVISIONS = "material_ocr_revisions"
OLD = (
    "access.manage",
    "view",
    "plan",
    "receipt.confirm",
    "allocation.manage",
    "conversion.approve",
    "logistics.manage",
    "readiness.confirm",
    "exception.approve",
    "logistics.policy.manage",
    "receipt.exception.approve",
    "inspection.assign",
    "inspection.decide",
    "inspection.documents",
    "inspection.customer",
    "inspection.export",
    "stock.move",
    "stock.issue",
    "stock.return",
    "transfer.acknowledge",
    "stock.correct",
    "stock.correct.approve",
    "journal.edit",
    "journal.approve",
    "journal.export",
)
NEW = ("document.upload", "document.view", "document.review")
NEW_SQL = ", ".join(f"'materials.{item}'" for item in NEW)


def _identity() -> tuple[sa.Column[Any], ...]:
    return (
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )


def _permissions(upgrade: bool) -> None:
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    codes = ", ".join(f"'materials.{item}'" for item in OLD + (NEW if upgrade else ()))
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({codes})"
    )


def _contractor_document_grant(upgrading: bool) -> None:
    old = "NEW.permission_code IN ('materials.view', 'materials.transfer.acknowledge')"
    new = (
        "NEW.permission_code IN ('materials.view', 'materials.transfer.acknowledge', "
        "'materials.document.view')"
    )
    before, after = (old, new) if upgrading else (new, old)
    bind = op.get_bind()
    definition = bind.scalar(
        sa.text("SELECT pg_get_functiondef('m13_validate_row()'::regprocedure)")
    )
    if not isinstance(definition, str) or definition.count(before) != 1:
        raise RuntimeError("Unexpected Materials grant guard")
    op.execute(definition.replace(before, after, 1))


def upgrade() -> None:
    op.create_table(
        DOCUMENTS,
        *_identity(),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column(
            "contractor_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="RESTRICT")
        ),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("format", sa.String(4), nullable=False),
        sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("error", sa.String(32)),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"], ["objects.id", "objects.project_id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("id", "sha256"),
        sa.UniqueConstraint(
            "object_id",
            "contractor_id",
            "sha256",
            name="uq_material_ocr_scoped_content",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="content_hash"),
        sa.CheckConstraint("format IN ('pdf','xlsx','xls','jpg','png')", name="format"),
        sa.CheckConstraint(
            "status IN ('PENDING','PROCESSING','REVIEW_REQUIRED','FAILED','CANCELLED','COMPLETED')",
            name="status",
        ),
        sa.CheckConstraint(
            "(status = 'PROCESSING' AND claim_token IS NOT NULL AND lease_until IS NOT NULL) "
            "OR (status <> 'PROCESSING' AND claim_token IS NULL AND lease_until IS NULL)",
            name="lease",
        ),
        sa.CheckConstraint("attempts BETWEEN 0 AND 3 AND version >= 0", name="counters"),
    )
    op.create_index("ix_material_ocr_queue", DOCUMENTS, ["status", "available_at", "lease_until"])
    op.create_table(
        ORIGINALS,
        sa.Column("document_id", sa.Uuid(), primary_key=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id", "sha256"],
            [f"{DOCUMENTS}.id", f"{DOCUMENTS}.sha256"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("octet_length(content) BETWEEN 1 AND 25165824", name="size"),
        sa.CheckConstraint("encode(sha256(content), 'hex') = sha256", name="integrity"),
    )
    op.create_table(
        SUBMISSIONS,
        *_identity(),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey(f"{DOCUMENTS}.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("actor_id", "command_key"),
    )
    op.create_index(op.f("ix_material_ocr_submissions_document_id"), SUBMISSIONS, ["document_id"])
    op.create_table(
        REVISIONS,
        *_identity(),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey(f"{DOCUMENTS}.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("command_key", sa.Uuid()),
        sa.Column("payload", JSONB(), nullable=False),
        sa.UniqueConstraint("document_id", "version"),
        sa.UniqueConstraint("document_id", "command_key"),
        sa.CheckConstraint(
            "(kind = 'EXTRACTED' AND version = 1 AND actor_id IS NULL AND command_key IS NULL) "
            "OR (kind IN ('CORRECTED','CONFIRMED') AND version > 1 "
            "AND actor_id IS NOT NULL AND command_key IS NOT NULL)",
            name="kind_version",
        ),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload"),
    )
    op.execute("""
        CREATE FUNCTION m13_ocr_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Immutable OCR evidence' USING ERRCODE = '23514';
        END
        $$
    """)
    for table in (ORIGINALS, SUBMISSIONS, REVISIONS):
        op.execute(
            f"CREATE TRIGGER m13_ocr_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_ocr_immutable()"
        )
    op.execute("""
        CREATE TRIGGER m13_ocr_identity
        BEFORE UPDATE OF id, sha256, object_id, project_id, contractor_id, format
        ON material_ocr_documents FOR EACH ROW EXECUTE FUNCTION m13_ocr_immutable()
    """)
    for table in (DOCUMENTS, ORIGINALS, SUBMISSIONS, REVISIONS):
        op.execute(
            f"CREATE TRIGGER m13_ocr_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_ocr_immutable()"
        )
    _permissions(True)
    _contractor_document_grant(True)
    op.execute(
        f"INSERT INTO permissions (code, name) SELECT code, code "
        f"FROM unnest(ARRAY[{NEW_SQL}]) AS code"
    )


def downgrade() -> None:
    op.execute(
        f"LOCK TABLE material_grants, {DOCUMENTS}, {ORIGINALS}, {SUBMISSIONS}, {REVISIONS}"
        " IN ACCESS EXCLUSIVE MODE"
    )
    bind = op.get_bind()
    if bind.scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {DOCUMENTS})")) or bind.scalar(
        sa.text(
            f"SELECT EXISTS(SELECT 1 FROM material_grants WHERE permission_code IN ({NEW_SQL}))"
        )
    ):
        raise RuntimeError("Cannot downgrade while OCR evidence or grants exist")
    op.execute(f"DELETE FROM permissions WHERE code IN ({NEW_SQL})")
    _permissions(False)
    _contractor_document_grant(False)
    for table in (REVISIONS, SUBMISSIONS, ORIGINALS, DOCUMENTS):
        op.drop_table(table)
    op.execute("DROP FUNCTION m13_ocr_immutable()")

"""M13.10 audited physical document handover, separate from stock."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0024_m13_web"
down_revision: str | Sequence[str] | None = "0023_m13_telegram"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "material_document_handovers"
CORE = (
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
DOCUMENT = ("document.upload", "document.view", "document.review")


def grant_guard(upgrading: bool) -> None:
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    codes = CORE + DOCUMENT + ("chat.manage",) + (("document.handover",) if upgrading else ())
    values = ", ".join("'materials." + code + "'" for code in codes)
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({values})"
    )
    if upgrading:
        op.execute(
            "INSERT INTO permissions(code, name) "
            "VALUES ('materials.document.handover','materials.document.handover')"
        )
    else:
        op.execute("DELETE FROM permissions WHERE code='materials.document.handover'")


def upgrade() -> None:
    grant_guard(True)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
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
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("material_ocr_documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "recipient_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("note", sa.String(1000), nullable=False),
        sa.UniqueConstraint("document_id", "version"),
        sa.UniqueConstraint("document_id", "command_key"),
        sa.CheckConstraint(
            "version > 0 AND kind IN ('OFFERED','ACKNOWLEDGED')", name="kind_version"
        ),
    )
    op.execute(
        f"CREATE TRIGGER m13_web_handover_immutable BEFORE UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
    )
    op.execute(
        f"CREATE TRIGGER m13_web_handover_no_truncate BEFORE TRUNCATE ON {TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
    )


def downgrade() -> None:
    op.execute(f"LOCK TABLE material_grants, {TABLE} IN ACCESS EXCLUSIVE MODE")
    connection = op.get_bind()
    if connection.scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {TABLE})")) or connection.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM material_grants "
            "WHERE permission_code='materials.document.handover')"
        )
    ):
        raise RuntimeError(
            "Cannot downgrade while physical document handover history or grants exist"
        )
    op.drop_table(TABLE)
    grant_guard(False)

"""M13.09 Telegram confirmations, chat bindings and evidence provenance."""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0023_m13_telegram"
down_revision: str | Sequence[str] | None = "0022_m13_ocr"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHAT = "materials_telegram_chats"
ACTION = "materials_telegram_actions"
EVIDENCE = "materials_telegram_evidence"


def scoped() -> tuple[sa.Column[Any] | sa.ForeignKeyConstraint, ...]:
    return (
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
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"], ["objects.id", "objects.project_id"], ondelete="RESTRICT"
        ),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
    )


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
    codes = CORE + DOCUMENT + (("chat.manage",) if upgrading else ())
    values = ", ".join("'materials." + code + "'" for code in codes)
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({values})"
    )
    if upgrading:
        op.execute(
            "INSERT INTO permissions(code, name) "
            "VALUES ('materials.chat.manage','materials.chat.manage')"
        )
    else:
        op.execute("DELETE FROM permissions WHERE code='materials.chat.manage'")


def upgrade() -> None:
    grant_guard(True)
    op.create_table(
        CHAT,
        *scoped(),
        sa.UniqueConstraint("chat_id"),
        sa.Column("thread_id", sa.BigInteger()),
        sa.Column("approved_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("approval_reference", sa.String(160)),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("stage", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("publish", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("minimum_interval", sa.Integer(), nullable=False, server_default="60"),
        sa.CheckConstraint(
            "chat_id < 0 AND version > 0 AND (thread_id IS NULL OR thread_id > 0)",
            name="group_binding",
        ),
        sa.CheckConstraint(
            "NOT active OR (approved_by_id IS NOT NULL AND length(trim(approval_reference)) > 0 "
            "AND approval_reference IS NOT NULL)",
            name="explicit_approval",
        ),
        sa.CheckConstraint(
            "NOT publish OR minimum_interval BETWEEN 60 AND 86400", name="rate_limit"
        ),
    )
    op.create_table(
        ACTION,
        *scoped(),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "contractor_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="RESTRICT")
        ),
        sa.Column("location_id", sa.Uuid()),
        sa.Column("section_id", sa.Uuid()),
        sa.Column("system_id", sa.Uuid()),
        sa.Column("target_id", sa.Uuid()),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("version_stamp", sa.String(96)),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("executed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("chat_id", "message_id"),
    )
    op.create_table(
        EVIDENCE,
        *scoped(),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("binding_id", sa.Uuid(), sa.ForeignKey(f"{CHAT}.id", ondelete="RESTRICT")),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("material_ocr_documents.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "shipment_id", sa.Uuid(), sa.ForeignKey("material_shipments.id", ondelete="RESTRICT")
        ),
        sa.Column("source", JSONB(), nullable=False),
        sa.UniqueConstraint("chat_id", "message_id"),
    )
    op.execute("""
        CREATE FUNCTION m13_telegram_binding_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Revoke the binding instead of deleting it' USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.id, NEW.project_id, NEW.object_id, NEW.chat_id) IS DISTINCT FROM
               ROW(OLD.id, OLD.project_id, OLD.object_id, OLD.chat_id) THEN
                RAISE EXCEPTION 'Immutable Telegram chat binding scope' USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.active, NEW.stage, NEW.publish, NEW.minimum_interval, NEW.version,
                   NEW.approved_by_id, NEW.approval_reference, NEW.thread_id) IS DISTINCT FROM
                ROW(OLD.active, OLD.stage, OLD.publish, OLD.minimum_interval, OLD.version,
                    OLD.approved_by_id, OLD.approval_reference, OLD.thread_id) THEN
                PERFORM pg_advisory_xact_lock(hashtextextended('materials-chat:' || OLD.id, 0));
                NEW.version := OLD.version + 1;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER m13_telegram_binding_change BEFORE UPDATE OR DELETE
        ON materials_telegram_chats FOR EACH ROW EXECUTE FUNCTION m13_telegram_binding_change()
    """)
    op.execute("""
        CREATE TRIGGER m13_telegram_evidence_immutable BEFORE UPDATE OR DELETE
        ON materials_telegram_evidence FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()
    """)


def downgrade() -> None:
    op.execute(f"LOCK TABLE material_grants, {CHAT}, {ACTION}, {EVIDENCE} IN ACCESS EXCLUSIVE MODE")
    for name in (EVIDENCE, ACTION, CHAT):
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {name})")):
            raise RuntimeError("Cannot downgrade while Telegram Materials history exists")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM material_grants "
            "WHERE permission_code='materials.chat.manage')"
        )
    ):
        raise RuntimeError("Cannot downgrade while Telegram Materials grants exist")
    grant_guard(False)
    for name in (EVIDENCE, ACTION, CHAT):
        op.drop_table(name)
    op.execute("DROP FUNCTION m13_telegram_binding_change()")

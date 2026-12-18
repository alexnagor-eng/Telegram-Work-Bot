"""Protect contractor tool identity and open-dispute custody.

Revision ID: 0021_m13_handover_safeguards
Revises: 0020_m13_warehouse
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0021_m13_handover_safeguards"
down_revision: str | Sequence[str] | None = "0020_m13_warehouse"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPROVED_ONLY = "source.custody <> 'ON_SITE' OR source.inspection <> 'APPROVED'"
TOOL_OR_APPROVED = (
    "source.custody <> 'ON_SITE' OR ("
    "(coalesce(command.payload->>'purpose','installation') = 'installation' "
    "AND source.inspection <> 'APPROVED') OR "
    "(command.payload->>'purpose' = 'tool_custody' "
    "AND source.inspection IN ('HOLD','REJECTED')))"
)


def _update_issue_proof(before: str, after: str) -> None:
    original = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('m13_warehouse_event_guard()'::regprocedure)")
    )
    if not isinstance(original, str) or original.count(before) != 1:
        raise RuntimeError("Unexpected warehouse issue proof definition")
    op.execute(original.replace(before, after, 1))


def upgrade() -> None:
    _update_issue_proof(APPROVED_ONLY, TOOL_OR_APPROVED)
    op.execute("""
        CREATE FUNCTION m13_handover_record_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            lot material_lots%ROWTYPE;
            source material_slices%ROWTYPE;
            origin warehouse_records%ROWTYPE;
            purpose text;
        BEGIN
            IF NEW.kind NOT IN ('issue','return','ack','dispute','resolve') THEN
                RETURN NEW;
            END IF;
            SELECT * INTO lot FROM material_lots WHERE id = NEW.lot_id FOR UPDATE;
            IF NEW.kind = 'issue' THEN
                SELECT * INTO source FROM material_slices WHERE id = NEW.subject_id;
                purpose := coalesce(NEW.payload->>'purpose', 'installation');
                IF purpose NOT IN ('installation', 'tool_custody')
                    OR (purpose = 'tool_custody' AND
                        lot.owner_organization_id IS DISTINCT FROM
                            source.contractor_organization_id)
                    OR EXISTS (
                        SELECT 1 FROM warehouse_records w WHERE w.lot_id = NEW.lot_id
                        AND w.kind = 'issue'
                        AND coalesce(w.payload->>'purpose','installation') <> purpose
                    )
                THEN
                    RAISE EXCEPTION 'Lot handover purpose must preserve tool and material identity'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            SELECT * INTO origin FROM warehouse_records WHERE id = NEW.related_id;
            IF NEW.kind = 'resolve' THEN
                IF origin.kind IS DISTINCT FROM 'dispute' OR origin.actor_id = NEW.actor_id
                    OR origin.subject_id IS DISTINCT FROM NEW.subject_id THEN
                    RAISE EXCEPTION 'Dispute resolution requires an independent decision'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF origin.kind IS DISTINCT FROM 'issue'
                OR origin.lot_id IS DISTINCT FROM NEW.lot_id THEN
                RAISE EXCEPTION 'Handover action requires its originating issue'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.kind IN ('ack','dispute') AND (
                origin.payload->>'recipient_id' IS DISTINCT FROM NEW.actor_id::text
                OR origin.subject_id IS DISTINCT FROM NEW.subject_id
            ) THEN
                RAISE EXCEPTION 'Handover action requires the designated recipient'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.kind = 'dispute' AND NOT EXISTS (
                SELECT 1 FROM material_slices s WHERE s.issue_event_id = origin.event_id
                AND s.custody = 'WITH_CONTRACTOR'
                AND NOT EXISTS (SELECT 1 FROM material_events e WHERE e.source_slice_id = s.id)
            ) THEN
                RAISE EXCEPTION 'Dispute requires outstanding issue custody'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.kind IN ('ack','return') AND EXISTS (
                SELECT 1 FROM warehouse_records d WHERE d.kind = 'dispute'
                AND d.related_id = origin.id
                AND NOT EXISTS (SELECT 1 FROM warehouse_records r
                                WHERE r.kind = 'resolve' AND r.related_id = d.id)
            ) THEN
                RAISE EXCEPTION 'Unresolved handover dispute blocks this issue portion'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_handover_record_guard BEFORE INSERT ON warehouse_records "
        "FOR EACH ROW EXECUTE FUNCTION m13_handover_record_guard()"
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE material_events, material_slices, warehouse_records IN ACCESS EXCLUSIVE MODE"
    )
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM warehouse_records w JOIN material_slices s ON s.id = w.subject_id
            WHERE w.kind = 'issue' AND w.payload->>'purpose' = 'tool_custody'
            AND s.inspection <> 'APPROVED'
        )
    """)
    ):
        raise RuntimeError("Cannot downgrade with tool handovers valid only under revision 0021")
    op.execute("DROP TRIGGER m13_handover_record_guard ON warehouse_records")
    op.execute("DROP FUNCTION m13_handover_record_guard()")
    _update_issue_proof(TOOL_OR_APPROVED, APPROVED_ONLY)

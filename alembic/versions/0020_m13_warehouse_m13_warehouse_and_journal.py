"""M13 warehouse and journal

Revision ID: 0020_m13_warehouse
Revises: 0019_m13_inspection
Create Date: 2026-12-14 07:39:19.259157
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0020_m13_warehouse"
down_revision: str | Sequence[str] | None = "0019_m13_inspection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inspection_journal_exports",
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("profile", sa.String(length=32), nullable=False),
        sa.Column("format", sa.String(length=4), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "format IN ('xlsx', 'pdf')", name=op.f("ck_inspection_journal_exports_format_allowed")
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_inspection_journal_exports_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_inspection_journal_exports_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspection_journal_exports")),
    )
    op.create_table(
        "warehouse_records",
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("result_slice_id", sa.Uuid(), nullable=True),
        sa.Column("related_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_warehouse_records_digest_sha256")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name=op.f("ck_warehouse_records_payload_object")
        ),
        sa.CheckConstraint(
            "kind IN ('move','issue','return','supplier_return','ack','dispute','resolve',"
            "'propose_correction','approve_correction')",
            name=op.f("ck_warehouse_records_kind_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_warehouse_records_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["event_id", "lot_id"],
            ["material_events.id", "material_events.lot_id"],
            name=op.f("fk_warehouse_records_event_id_lot_id_material_events"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            name=op.f("fk_warehouse_records_lot_id_object_id_project_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["related_id", "lot_id"],
            ["warehouse_records.id", "warehouse_records.lot_id"],
            name=op.f("fk_warehouse_records_related_id_lot_id_warehouse_records"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_slice_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            name=op.f("fk_warehouse_records_result_slice_id_lot_id_material_slices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["subject_id", "lot_id"],
            ["material_slices.id", "material_slices.lot_id"],
            name=op.f("fk_warehouse_records_subject_id_lot_id_material_slices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouse_records")),
        sa.UniqueConstraint("event_id", name=op.f("uq_warehouse_records_event_id")),
        sa.UniqueConstraint("id", "lot_id", name=op.f("uq_warehouse_records_id_lot_id")),
        sa.UniqueConstraint(
            "object_id",
            "kind",
            "command_key",
            name=op.f("uq_warehouse_records_object_id_kind_command_key"),
        ),
    )
    op.create_index(
        op.f("ix_warehouse_records_lot_id"), "warehouse_records", ["lot_id"], unique=False
    )
    op.create_table(
        "inspection_journal_revisions",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("inspection_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column("profile", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("operation", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("document", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(document) = 'object'",
            name=op.f("ck_inspection_journal_revisions_document_object"),
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT','PENDING_APPROVAL','APPROVED','REJECTED','CANCELLED','ANNULLED')",
            name=op.f("ck_inspection_journal_revisions_status_allowed"),
        ),
        sa.CheckConstraint(
            "version > 0 AND sequence > 0 AND (number IS NULL OR number > 0)",
            name=op.f("ck_inspection_journal_revisions_version_number"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_inspection_journal_revisions_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["inspection_id", "lot_id"],
            ["inspection_records.id", "inspection_records.lot_id"],
            name=op.f("fk_inspection_journal_revisions_inspection_id_lot_id_inspection_records"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id", "object_id", "project_id"],
            ["material_lots.id", "material_lots.object_id", "material_lots.project_id"],
            name=op.f("fk_inspection_journal_revisions_lot_id_object_id_project_id_material_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_id", "project_id"],
            ["objects.id", "objects.project_id"],
            name=op.f("fk_inspection_journal_revisions_object_id_project_id_objects"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspection_journal_revisions")),
        sa.UniqueConstraint(
            "entry_id", "version", name=op.f("uq_inspection_journal_revisions_entry_id_version")
        ),
        sa.UniqueConstraint(
            "object_id",
            "operation",
            "command_key",
            name=op.f("uq_inspection_journal_revisions_object_id_operation_command_key"),
        ),
        sa.UniqueConstraint(
            "object_id", "sequence", name=op.f("uq_inspection_journal_revisions_object_id_sequence")
        ),
    )
    op.create_index(
        op.f("ix_inspection_journal_revisions_entry_id"),
        "inspection_journal_revisions",
        ["entry_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_inspection_journal_revisions_inspection_id"),
        "inspection_journal_revisions",
        ["inspection_id"],
        unique=False,
    )
    op.add_column("material_events", sa.Column("quantity_added", sa.Numeric(), nullable=True))
    op.add_column("material_slices", sa.Column("issue_event_id", sa.Uuid(), nullable=True))
    op.alter_column(
        "material_slices",
        "custody",
        existing_type=sa.VARCHAR(length=16),
        type_=sa.String(length=24),
        existing_nullable=False,
        existing_server_default=sa.text("'ON_SITE'::character varying"),
    )
    op.create_foreign_key(
        "fk_material_slice_origin_issue",
        "material_slices",
        "material_events",
        ["issue_event_id", "lot_id"],
        ["id", "lot_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_warehouse_record_single_followup",
        "warehouse_records",
        ["kind", "related_id"],
        unique=True,
        postgresql_where=sa.text("kind IN ('ack','dispute','resolve','approve_correction')"),
    )
    _constraints(True)
    _adapt_foundation(True)
    _triggers()
    op.execute(
        f"INSERT INTO permissions (code, name) SELECT code, code "
        f"FROM unnest(ARRAY[{NEW_CODES}]) AS code"
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE material_events, material_slices, material_grants, warehouse_records, "
        "inspection_journal_revisions, inspection_journal_exports IN ACCESS EXCLUSIVE MODE"
    )
    for table in NEW_TABLES:
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table})")):
            raise RuntimeError("Cannot downgrade while warehouse or documentary history exists")
    if op.get_bind().scalar(
        sa.text(
            f"SELECT EXISTS(SELECT 1 FROM material_grants WHERE permission_code IN ({NEW_CODES}))"
        )
    ):
        raise RuntimeError("Cannot downgrade while warehouse or documentary grants exist")
    op.execute("DROP TRIGGER m13_journal_append_guard ON inspection_journal_revisions")
    op.execute("DROP FUNCTION m13_journal_append_guard()")
    op.execute("DROP TRIGGER m13_initial_on_site_custody ON material_slices")
    op.execute("DROP FUNCTION m13_initial_on_site_custody()")
    op.execute("DROP TRIGGER m13_prevent_occupied_location_archive ON locations")
    op.execute("DROP FUNCTION m13_prevent_occupied_location_archive()")
    op.execute("DROP TRIGGER m13_warehouse_event_guard ON material_events")
    op.execute("DROP FUNCTION m13_warehouse_event_guard()")
    op.execute(f"DELETE FROM permissions WHERE code IN ({NEW_CODES})")
    _adapt_foundation(False)
    _constraints(False)

    op.drop_constraint("fk_material_slice_origin_issue", "material_slices", type_="foreignkey")
    op.alter_column(
        "material_slices",
        "custody",
        existing_type=sa.String(length=24),
        type_=sa.VARCHAR(length=16),
        existing_nullable=False,
        existing_server_default=sa.text("'ON_SITE'::character varying"),
    )
    op.drop_column("material_slices", "issue_event_id")
    op.drop_column("material_events", "quantity_added")
    op.drop_index(
        op.f("ix_inspection_journal_revisions_inspection_id"),
        table_name="inspection_journal_revisions",
    )
    op.drop_index(
        op.f("ix_inspection_journal_revisions_entry_id"), table_name="inspection_journal_revisions"
    )
    op.drop_table("inspection_journal_revisions")
    op.drop_index(op.f("ix_warehouse_records_lot_id"), table_name="warehouse_records")
    op.drop_table("warehouse_records")
    op.drop_table("inspection_journal_exports")


NEW_TABLES = ("warehouse_records", "inspection_journal_revisions", "inspection_journal_exports")
OLD_CODES = (
    "'materials.access.manage', 'materials.view', 'materials.plan', 'materials.receipt.confirm', "
    "'materials.allocation.manage', 'materials.conversion.approve', 'materials.logistics.manage', "
    "'materials.readiness.confirm', 'materials.exception.approve', "
    "'materials.logistics.policy.manage', 'materials.receipt.exception.approve', "
    "'materials.inspection.assign', 'materials.inspection.decide', "
    "'materials.inspection.documents', 'materials.inspection.customer', "
    "'materials.inspection.export'"
)
NEW_CODES = (
    "'materials.stock.move', 'materials.stock.issue', 'materials.stock.return', "
    "'materials.transfer.acknowledge', 'materials.stock.correct', "
    "'materials.stock.correct.approve', "
    "'materials.journal.edit', 'materials.journal.approve', 'materials.journal.export'"
)


def _constraints(upgrade: bool) -> None:
    op.drop_constraint(
        op.f("ck_material_grants_materials_permission"), "material_grants", type_="check"
    )
    codes = f"{OLD_CODES}, {NEW_CODES}" if upgrade else OLD_CODES
    op.create_check_constraint(
        "materials_permission", "material_grants", f"permission_code IN ({codes})"
    )
    op.drop_constraint(op.f("ck_material_events_source_for_kind"), "material_events", type_="check")
    kinds = (
        "'ALLOCATE','INSPECT','MOVE','ISSUE','RETURN','SUPPLIER_RETURN','REMOVE'"
        if upgrade
        else "'ALLOCATE','INSPECT'"
    )
    addition = " OR (kind = 'ADD' AND source_slice_id IS NULL)" if upgrade else ""
    op.create_check_constraint(
        "source_for_kind",
        "material_events",
        f"(kind = 'RECEIVE' AND source_slice_id IS NULL) OR "
        f"(kind IN ({kinds}) AND source_slice_id IS NOT NULL){addition}",
    )
    op.drop_constraint(
        op.f(
            "ck_material_slices_foundation_custody"
            if upgrade
            else "ck_material_slices_warehouse_custody"
        ),
        "material_slices",
        type_="check",
    )
    if upgrade:
        op.create_check_constraint(
            "warehouse_custody",
            "material_slices",
            "custody IN ('ON_SITE','WITH_CONTRACTOR','RETURNED_SUPPLIER','RETIRED')",
        )
        op.create_check_constraint(
            "issue_origin_for_custody",
            "material_slices",
            "(custody = 'WITH_CONTRACTOR') = (issue_event_id IS NOT NULL)",
        )
        op.create_check_constraint(
            "addition_shape",
            "material_events",
            "(kind = 'ADD') = (quantity_added IS NOT NULL)",
        )
        op.create_check_constraint(
            "quantity_added_exact",
            "material_events",
            "quantity_added > 0 AND quantity_added < 100000000000000 "
            "AND scale(quantity_added) <= 6",
        )
    else:
        op.create_check_constraint("foundation_custody", "material_slices", "custody = 'ON_SITE'")
        for table, names in (
            ("material_slices", ("issue_origin_for_custody",)),
            ("material_events", ("addition_shape", "quantity_added_exact")),
        ):
            for name in names:
                op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")


def _adapt_foundation(upgrade: bool) -> None:
    """Preserve the accepted guard bodies and change only their exact phase boundaries."""
    change = {
        "m13_validate_row": (
            (
                "OR NEW.storage_location_id IS DISTINCT FROM lot_row.receiving_location_id",
                "OR (event_row.kind = 'RECEIVE' AND NEW.storage_location_id "
                "IS DISTINCT FROM lot_row.receiving_location_id)",
            ),
            (
                "(NEW.permission_code = 'materials.view'",
                "(NEW.permission_code IN ('materials.view', 'materials.transfer.acknowledge')",
            ),
        ),
        "m13_validate_totals": (
            (
                "ELSE\n                    SELECT quantity INTO expected FROM material_slices",
                "ELSIF target_event.kind = 'ADD' THEN\n"
                "                    expected := target_event.quantity_added;\n"
                "                ELSE\n"
                "                    SELECT quantity INTO expected FROM material_slices",
            ),
        ),
    }
    bind = op.get_bind()
    for function, replacements in change.items():
        old = bind.scalar(sa.text(f"SELECT pg_get_functiondef('{function}()'::regprocedure)"))
        for left, right in replacements:
            before, after = (left, right) if upgrade else (right, left)
            if old.count(before) != 1:
                raise RuntimeError(f"Unexpected definition: {function}")
            old = old.replace(before, after, 1)
        op.execute(old)


def _triggers() -> None:
    for table in NEW_TABLES:
        op.execute(
            f"CREATE TRIGGER m13_warehouse_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION m13_prevent_edit()"
        )
        op.execute(
            f"CREATE TRIGGER m13_warehouse_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION m13_prevent_edit()"
        )
    op.execute("""
        CREATE FUNCTION m13_warehouse_event_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            command warehouse_records%ROWTYPE;
            prior warehouse_records%ROWTYPE;
            source material_slices%ROWTYPE;
            successor material_slices%ROWTYPE;
            expected numeric;
        BEGIN
            IF NEW.kind = 'RECEIVE' THEN
                IF EXISTS (SELECT 1 FROM material_slices WHERE event_id = NEW.id
                           AND custody <> 'ON_SITE') THEN
                    RAISE EXCEPTION 'Initial receipt custody must be on site'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NULL;
            END IF;
            IF NEW.kind IN ('INSPECT', 'ALLOCATE') THEN
                IF NOT EXISTS (SELECT 1 FROM material_slices WHERE id = NEW.source_slice_id
                               AND custody = 'ON_SITE') THEN
                    RAISE EXCEPTION 'This operation requires on-site stock' USING ERRCODE = '23514';
                END IF;
                RETURN NULL;
            END IF;
            SELECT * INTO command FROM warehouse_records WHERE event_id = NEW.id;
            SELECT * INTO source FROM material_slices WHERE id = command.subject_id;
            SELECT * INTO successor FROM material_slices WHERE id = command.result_slice_id;
            SELECT * INTO prior FROM warehouse_records WHERE id = command.related_id;
            expected := (command.payload->>'quantity')::numeric;
            IF NEW.kind IN ('ADD', 'REMOVE') THEN
                IF command.kind IS DISTINCT FROM 'approve_correction'
                   OR prior.kind IS DISTINCT FROM 'propose_correction'
                   OR prior.actor_id IS NOT DISTINCT FROM command.actor_id
                   OR prior.subject_id IS DISTINCT FROM source.id
                   OR prior.payload->>'direction' IS DISTINCT FROM NEW.kind THEN
                    RAISE EXCEPTION 'A correction requires independent approval'
                        USING ERRCODE = '23514';
                END IF;
                expected := (prior.payload->>'quantity')::numeric;
            ELSIF lower(NEW.kind) IS DISTINCT FROM command.kind THEN
                RAISE EXCEPTION 'Warehouse action does not match the stock event'
                    USING ERRCODE = '23514';
            END IF;
            IF command.id IS NULL OR source.id IS NULL OR successor.id IS NULL
                OR command.actor_id IS DISTINCT FROM NEW.actor_id
                OR successor.event_id IS DISTINCT FROM NEW.id
                OR successor.quantity IS DISTINCT FROM expected
                OR (NEW.kind <> 'ADD' AND NEW.source_slice_id IS DISTINCT FROM source.id)
                OR (NEW.kind = 'ADD' AND successor.inspection <> 'PENDING')
            THEN
                RAISE EXCEPTION 'Warehouse event requires exact posting provenance'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.kind = 'ISSUE' AND (
                source.custody <> 'ON_SITE' OR source.inspection <> 'APPROVED'
                OR source.contractor_organization_id IS NULL
                OR successor.custody <> 'WITH_CONTRACTOR' OR successor.issue_event_id <> NEW.id
            ) OR NEW.kind = 'RETURN' AND (
                source.custody <> 'WITH_CONTRACTOR' OR successor.custody <> 'ON_SITE'
                OR prior.kind IS DISTINCT FROM 'issue'
                OR prior.event_id IS DISTINCT FROM source.issue_event_id
                OR successor.inspection <> 'HOLD'
            ) OR NEW.kind = 'MOVE' AND (
                source.custody <> 'ON_SITE' OR successor.custody <> 'ON_SITE')
            OR NEW.kind = 'SUPPLIER_RETURN' AND (
                source.custody <> 'ON_SITE' OR source.inspection NOT IN ('HOLD','REJECTED')
                OR successor.custody <> 'RETURNED_SUPPLIER'
            ) OR NEW.kind = 'REMOVE' AND (
                source.custody <> 'ON_SITE' OR successor.custody <> 'RETIRED')
            OR NEW.kind = 'ADD' AND (source.custody <> 'ON_SITE' OR successor.custody <> 'ON_SITE')
            THEN
                RAISE EXCEPTION 'Invalid physical custody transition' USING ERRCODE = '23514';
            END IF;
            IF NEW.kind = 'MOVE' THEN
                IF successor.inspection IS DISTINCT FROM (
                    CASE WHEN (command.payload->>'quarantine')::boolean
                         AND source.inspection <> 'REJECTED' THEN 'HOLD' ELSE source.inspection END
                ) THEN
                    RAISE EXCEPTION 'A movement cannot approve a portion' USING ERRCODE = '23514';
                END IF;
            ELSIF NEW.kind = 'ADD' THEN
                IF EXISTS (SELECT 1 FROM material_lots WHERE id = NEW.lot_id
                           AND serial_key IS NOT NULL) THEN
                    RAISE EXCEPTION 'Cannot add to an existing serial' USING ERRCODE = '23514';
                END IF;
            ELSIF NEW.kind <> 'RETURN' AND successor.inspection <> source.inspection THEN
                RAISE EXCEPTION 'Warehouse posting cannot alter inspection' USING ERRCODE = '23514';
            END IF;
            IF successor.storage_location_id IS DISTINCT FROM (
                CASE WHEN NEW.kind IN ('MOVE','RETURN')
                     THEN (command.payload->>'destination_id')::uuid
                     ELSE source.storage_location_id END
            ) THEN
                RAISE EXCEPTION 'Posting destination does not match command'
                        USING ERRCODE = '23514';
            END IF;
            IF successor.custody = 'ON_SITE' THEN
                PERFORM 1 FROM locations
                WHERE id = successor.storage_location_id AND archived_at IS NULL FOR SHARE;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Active storage location required' USING ERRCODE = '23514';
                END IF;
            END IF;
            IF EXISTS (
                SELECT 1 FROM material_slices s
                WHERE s.event_id = NEW.id AND (
                    (s.id <> successor.id AND (
                        s.storage_location_id IS DISTINCT FROM source.storage_location_id
                        OR s.custody IS DISTINCT FROM source.custody
                        OR s.inspection IS DISTINCT FROM source.inspection
                        OR s.issue_event_id IS DISTINCT FROM source.issue_event_id
                    )) OR ((s.id <> successor.id OR NEW.kind NOT IN ('ADD','REMOVE')) AND
                        ROW(s.contractor_organization_id, s.location_id, s.section_id, s.system_id)
                        IS DISTINCT FROM ROW(source.contractor_organization_id, source.location_id,
                                              source.section_id, source.system_id))
                )
            ) THEN
                RAISE EXCEPTION 'Warehouse posting cannot modify unrelated portion data'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute(
        "CREATE CONSTRAINT TRIGGER m13_warehouse_event_guard AFTER INSERT ON material_events "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION m13_warehouse_event_guard()"
    )

    op.execute("""
        CREATE FUNCTION m13_prevent_occupied_location_archive() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM material_slices s
                WHERE s.storage_location_id = OLD.id AND s.custody = 'ON_SITE'
                  AND NOT EXISTS (SELECT 1 FROM material_events e WHERE e.source_slice_id = s.id)
            ) THEN
                RAISE EXCEPTION 'Cannot archive a location with physical stock'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_prevent_occupied_location_archive BEFORE UPDATE OF archived_at "
        "ON locations FOR EACH ROW WHEN (OLD.archived_at IS NULL AND NEW.archived_at IS NOT NULL) "
        "EXECUTE FUNCTION m13_prevent_occupied_location_archive()"
    )

    op.execute("""
        CREATE FUNCTION m13_initial_on_site_custody() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.custody <> 'ON_SITE'
                AND EXISTS (SELECT 1 FROM material_events
                            WHERE id = NEW.event_id AND kind='RECEIVE')
            THEN
                RAISE EXCEPTION 'Initial receipt custody must be on site'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_initial_on_site_custody BEFORE INSERT ON material_slices "
        "FOR EACH ROW EXECUTE FUNCTION m13_initial_on_site_custody()"
    )

    op.execute("""
        CREATE FUNCTION m13_journal_append_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            prior inspection_journal_revisions%ROWTYPE;
            prior_number integer;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended(
                'm13:documentary-journal:' || NEW.object_id::text, 0
            ));
            SELECT * INTO prior FROM inspection_journal_revisions
                WHERE entry_id = NEW.entry_id ORDER BY version DESC LIMIT 1;
            IF NOT FOUND THEN
                IF NEW.version <> 1 OR NEW.status <> 'DRAFT' OR NEW.number IS NOT NULL
                    OR EXISTS (
                        SELECT 1 FROM inspection_journal_revisions
                        WHERE inspection_id = NEW.inspection_id AND profile = NEW.profile
                    )
                THEN
                    RAISE EXCEPTION 'Invalid initial journal entry' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.version <> prior.version + 1 OR NEW.sequence <= prior.sequence
                OR ROW(NEW.project_id, NEW.object_id, NEW.profile, NEW.inspection_id, NEW.lot_id)
                   IS DISTINCT FROM
                   ROW(prior.project_id, prior.object_id, prior.profile,
                       prior.inspection_id, prior.lot_id)
                OR NEW.document->'facts' IS DISTINCT FROM prior.document->'facts'
                OR (prior.number IS NOT NULL AND NEW.number IS DISTINCT FROM prior.number)
                OR prior.status = 'ANNULLED'
            THEN
                RAISE EXCEPTION 'Journal source facts and confirmed number are immutable'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.status IN ('APPROVED','REJECTED','ANNULLED') AND (
                prior.status <> 'PENDING_APPROVAL' OR NEW.actor_id = prior.actor_id
                OR coalesce(prior.document->'authors', '[]'::jsonb) ? NEW.actor_id::text
            ) THEN
                RAISE EXCEPTION 'Journal review requires an independent approver'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.status = 'APPROVED' AND prior.number IS NULL THEN
                SELECT coalesce(max(number), 0) INTO prior_number FROM inspection_journal_revisions
                    WHERE object_id = NEW.object_id AND profile = NEW.profile;
                IF NEW.number IS DISTINCT FROM prior_number + 1 THEN
                    RAISE EXCEPTION 'Invalid journal entry sequence' USING ERRCODE = '23514';
                END IF;
            ELSIF prior.number IS NULL AND NEW.number IS NOT NULL THEN
                RAISE EXCEPTION 'Only approval can assign an entry number' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER m13_journal_append_guard BEFORE INSERT ON inspection_journal_revisions "
        "FOR EACH ROW EXECUTE FUNCTION m13_journal_append_guard()"
    )

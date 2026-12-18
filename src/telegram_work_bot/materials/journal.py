"""Versioned documentary journal; all physical and inspection facts stay authoritative."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ConstructionObject,
    InspectionRecord,
    JournalExport,
    JournalRevision,
    MaterialLot,
    MaterialSlice,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.inspection import MaterialInspection
from telegram_work_bot.materials.journal_schemas import (
    CreateEntry,
    JournalProfile,
    ReviewEntry,
    ReviseEntry,
)
from telegram_work_bot.materials.receiving import digest
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService


class JournalConflict(ValueError):
    """The journal state or version differs from the submitted operation."""


@dataclass(frozen=True)
class Snapshot:
    scope: MaterialScope
    profile: JournalProfile
    as_of: int
    rows: list[dict[str, object]]
    revision_ids: list[UUID]
    first_number: int | None = None
    last_number: int | None = None
    cover_documents: list[dict[str, object]] | None = None


class InspectionJournal:
    def __init__(self) -> None:
        self.access = MaterialAccess()
        self.inspection = MaterialInspection()

    async def _begin(
        self, session: AsyncSession, scope: MaterialScope, actor_id: UUID, *, write: bool = True
    ) -> Principal:
        if write:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"m13:documentary-journal:{scope.object_id}"},
            )
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        return await self.access.principal(session, actor_id)

    async def _authorize(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        record: InspectionRecord,
    ) -> MaterialLot:
        lot = await session.get(MaterialLot, record.lot_id)
        subject = await session.get(MaterialSlice, record.subject_id) if record.subject_id else None
        if lot is None or subject is None or subject.lot_id != lot.id or record.kind != "decide":
            raise AccessDeniedError("Access denied")
        await self.inspection._require(session, actor, permission, lot, subject, historical=True)
        if permission == MaterialPermission.JOURNAL_EXPORT:
            for required in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
                await self.inspection._require(
                    session, actor, required, lot, subject, historical=True
                )
        return lot

    @staticmethod
    async def _inspection(session: AsyncSession, identifier: UUID) -> InspectionRecord:
        result = await session.get(InspectionRecord, identifier)
        if result is None or result.kind != "decide":
            raise AccessDeniedError("Access denied")
        return result

    @staticmethod
    async def _latest(session: AsyncSession, identifier: UUID) -> JournalRevision:
        result = (
            await session.scalars(
                select(JournalRevision)
                .where(
                    JournalRevision.entry_id == identifier,
                )
                .order_by(JournalRevision.version.desc())
                .limit(1)
            )
        ).first()
        if result is None:
            raise AccessDeniedError("Access denied")
        return result

    @staticmethod
    async def _previous(
        session: AsyncSession,
        scope: MaterialScope,
        actor: Principal,
        operation: str,
        key: UUID,
        fingerprint: str,
    ) -> JournalRevision | None:
        row = await session.scalar(
            select(JournalRevision).where(
                JournalRevision.object_id == scope.object_id,
                JournalRevision.operation == operation,
                JournalRevision.command_key == key,
            )
        )
        if row is not None and (row.actor_id != actor.user_id or row.digest != fingerprint):
            raise JournalConflict("Command conflict")
        return row

    async def create(
        self, session: AsyncSession, actor_id: UUID, key: UUID, request: CreateEntry
    ) -> dict[str, object]:
        record = await self._inspection(session, request.inspection_id)
        scope = MaterialScope(record.project_id, record.object_id)
        actor = await self._begin(session, scope, actor_id)
        lot = await self._authorize(session, actor, MaterialPermission.JOURNAL_EDIT, record)
        fingerprint = digest(request)
        if prior := await self._previous(session, scope, actor, "create", key, fingerprint):
            return self._result(prior)
        if await session.scalar(
            select(JournalRevision.id).where(
                JournalRevision.inspection_id == record.id,
                JournalRevision.profile == request.profile,
                JournalRevision.version == 1,
            )
        ):
            raise JournalConflict("A journal entry already exists for this decision and profile")
        construction = await session.get(ConstructionObject, scope.object_id)
        payload = record.payload
        snapshot = payload.get("journal_snapshot")
        if not isinstance(snapshot, dict):
            raise JournalConflict("Verified inspection facts required")
        facts = {
            "inspection_id": str(record.id),
            "lot_id": str(lot.id),
            "receipt_id": snapshot.get("receipt_id"),
            "delivery_date": snapshot.get("delivery_date"),
            "material": snapshot.get("material"),
            "quantity": payload.get("quantity"),
            "unit": snapshot.get("unit"),
            "supplier": snapshot.get("supplier"),
            "batch": snapshot.get("batch"),
            "serial": snapshot.get("serial"),
            "document_checks": payload.get("document_checks") or {},
            "checks": payload.get("checks") or {},
            "instrumental": payload.get("instrumental"),
            "instrumental_required": payload.get("instrumental_required"),
            "inspector": payload.get("actor_name"),
            "customer": payload.get("customer_actor_name"),
            "disposition": payload.get("disposition"),
            "inspected_at": record.occurred_at.isoformat(),
            "evidence": payload.get("evidence") or [],
            "photographs": payload.get("photographs") or [],
            "nonconformity": payload.get("nonconformity"),
            "inspection_reason": payload.get("reason"),
            "object_name": construction.name if construction else None,
            "object_address": construction.address if construction else None,
        }
        row = await self._append(
            session,
            record,
            actor,
            request.profile,
            uuid4(),
            1,
            None,
            "DRAFT",
            "create",
            key,
            fingerprint,
            {
                "facts": facts,
                "fields": request.fields.model_dump(mode="json", exclude_none=True),
                "authors": [str(actor.user_id)],
            },
        )
        return self._result(row)

    async def change(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
        key: UUID,
        request: ReviseEntry | ReviewEntry,
    ) -> dict[str, object]:
        latest = await self._latest(session, identifier)
        record = await self._inspection(session, latest.inspection_id)
        scope = MaterialScope(record.project_id, record.object_id)
        actor = await self._begin(session, scope, actor_id)
        permission = (
            MaterialPermission.JOURNAL_APPROVE
            if isinstance(request, ReviewEntry) and request.operation != "cancel"
            else MaterialPermission.JOURNAL_EDIT
        )
        await self._authorize(session, actor, permission, record)
        fingerprint = digest(identifier, request)
        if prior := await self._previous(
            session, scope, actor, request.operation, key, fingerprint
        ):
            return self._result(prior)
        latest = await self._latest(session, identifier)
        if latest.version != request.version:
            raise JournalConflict("Stale journal revision")
        document = dict(latest.document)
        number = latest.number
        if isinstance(request, ReviseEntry):
            status, document = await self._propose(session, latest, request)
            existing_authors = latest.document.get("authors") if latest.number is None else []
            authors = list(existing_authors) if isinstance(existing_authors, list) else []
            document["authors"] = list(dict.fromkeys([*authors, str(actor.user_id)]))
        else:
            if latest.status != "PENDING_APPROVAL":
                raise JournalConflict("A submitted revision is required")
            if request.operation == "cancel":
                if latest.actor_id != actor.user_id:
                    raise AccessDeniedError("Access denied")
                status = "CANCELLED"
            else:
                revision_authors = document.get("authors")
                if latest.actor_id == actor.user_id or (
                    isinstance(revision_authors, list) and str(actor.user_id) in revision_authors
                ):
                    raise AccessDeniedError("Independent approval is required")
                if request.operation == "reject":
                    status = "REJECTED"
                else:
                    status = "ANNULLED" if document.get("annulment") else "APPROVED"
                    if number is None:
                        max_number = await session.scalar(
                            select(func.max(JournalRevision.number)).where(
                                JournalRevision.object_id == latest.object_id,
                                JournalRevision.profile == latest.profile,
                            )
                        )
                        number = (max_number or 0) + 1
            document["review"] = {
                "reason": request.reason,
                "evidence": request.evidence,
                "actor_id": str(actor.user_id),
                "decision": status,
            }
        row = await self._append(
            session,
            record,
            actor,
            latest.profile,
            identifier,
            latest.version + 1,
            number,
            status,
            request.operation,
            key,
            fingerprint,
            document,
        )
        return self._result(row)

    @staticmethod
    async def _propose(
        session: AsyncSession, latest: JournalRevision, request: ReviseEntry
    ) -> tuple[str, dict[str, object]]:
        status = latest.status
        initial = latest.number is None
        if status in {"PENDING_APPROVAL", "ANNULLED"}:
            raise JournalConflict("Current revision cannot be edited")
        if request.operation in {"edit", "submit"} and not initial:
            raise JournalConflict("Confirmed entries require a correction request")
        if request.operation in {"request_correction", "request_annulment"} and initial:
            raise JournalConflict("Only confirmed entries can be corrected or annulled")
        base = latest
        if not initial:
            approved = (
                await session.scalars(
                    select(JournalRevision)
                    .where(
                        JournalRevision.entry_id == latest.entry_id,
                        JournalRevision.status == "APPROVED",
                    )
                    .order_by(JournalRevision.version.desc())
                    .limit(1)
                )
            ).first()
            assert approved is not None
            base = approved
        facts = base.document["facts"]
        previous = base.document["fields"]
        assert isinstance(previous, dict)
        edits = request.fields.model_dump(mode="json", exclude_none=True)
        if request.operation == "request_annulment" and edits:
            raise ValueError("Annulment takes no documentary edits")
        changed = sorted(name for name, value in edits.items() if previous.get(name) != value)
        if request.operation == "request_correction" and not changed:
            raise ValueError("A documentary change is required")
        return (
            "DRAFT" if request.operation == "edit" else "PENDING_APPROVAL",
            {
                "facts": facts,
                "fields": {**previous, **edits},
                "previous_values": previous,
                "changed_fields": changed,
                "reason": request.reason,
                "evidence": request.evidence,
                "previous_revision_id": str(base.id),
                "annulment": request.operation == "request_annulment",
            },
        )

    @staticmethod
    async def _append(
        session: AsyncSession,
        record: InspectionRecord,
        actor: Principal,
        profile: str,
        identifier: UUID,
        version: int,
        number: int | None,
        status: str,
        operation: str,
        key: UUID,
        fingerprint: str,
        document: dict[str, object],
    ) -> JournalRevision:
        previous = await session.scalar(
            select(func.max(JournalRevision.sequence)).where(
                JournalRevision.object_id == record.object_id,
            )
        )
        row = JournalRevision(
            project_id=record.project_id,
            object_id=record.object_id,
            lot_id=record.lot_id,
            entry_id=identifier,
            inspection_id=record.id,
            profile=profile,
            version=version,
            sequence=(previous or 0) + 1,
            number=number,
            status=status,
            operation=operation,
            actor_id=actor.user_id,
            command_key=key,
            digest=fingerprint,
            document=document,
        )
        session.add(row)
        await session.flush()
        AuditService.record(
            session,
            action=f"MATERIAL_INSPECTION_JOURNAL_{operation.upper()}",
            entity_type="MATERIAL_INSPECTION_JOURNAL",
            entity_id=row.id,
            actor_user_id=actor.user_id,
            project_id=row.project_id,
        )
        await session.flush()
        return row

    @staticmethod
    def _result(row: JournalRevision) -> dict[str, object]:
        return {
            "id": row.id,
            "entry_id": row.entry_id,
            "version": row.version,
            "number": row.number,
            "status": row.status,
            "sequence": row.sequence,
            "profile": row.profile,
            "actor_id": row.actor_id,
            "recorded_at": row.created_at,
            "document": row.document,
        }

    async def history(
        self, session: AsyncSession, actor_id: UUID, identifier: UUID
    ) -> list[dict[str, object]]:
        latest = await self._latest(session, identifier)
        record = await self._inspection(session, latest.inspection_id)
        scope = MaterialScope(record.project_id, record.object_id)
        actor = await self._begin(session, scope, actor_id, write=False)
        if actor.is_contractor:
            raise AccessDeniedError("Access denied")
        for permission in (
            MaterialPermission.JOURNAL_EDIT,
            MaterialPermission.JOURNAL_APPROVE,
            MaterialPermission.JOURNAL_EXPORT,
        ):
            try:
                await self._authorize(session, actor, permission, record)
            except AccessDeniedError:
                continue
            break
        else:
            raise AccessDeniedError("Access denied")
        rows = (
            await session.scalars(
                select(JournalRevision)
                .where(
                    JournalRevision.entry_id == identifier,
                )
                .order_by(JournalRevision.version)
            )
        ).all()
        return [self._result(row) for row in rows]

    async def snapshot(
        self,
        session: AsyncSession,
        actor_id: UUID,
        scope: MaterialScope,
        profile: JournalProfile,
        as_of: int | None,
        *,
        first_number: int | None = None,
        last_number: int | None = None,
    ) -> Snapshot:
        if first_number is not None and last_number is not None and first_number > last_number:
            raise ValueError("Invalid journal number range")
        actor = await self._begin(session, scope, actor_id, write=False)
        upper = await session.scalar(
            select(func.max(JournalRevision.sequence)).where(
                JournalRevision.object_id == scope.object_id,
            )
        )
        position = min(as_of if as_of is not None else (upper or 0), upper or 0)
        rows = (
            await session.scalars(
                select(JournalRevision)
                .where(
                    JournalRevision.object_id == scope.object_id,
                    JournalRevision.project_id == scope.project_id,
                    JournalRevision.profile == profile,
                    JournalRevision.sequence <= position,
                    JournalRevision.status.in_(("APPROVED", "ANNULLED")),
                )
                .order_by(JournalRevision.sequence.desc())
            )
        ).all()
        seen: set[UUID] = set()
        authorized = []
        cover = []
        for row in rows:
            if row.entry_id in seen:
                continue
            seen.add(row.entry_id)
            if row.status == "ANNULLED" or row.number is None:
                continue
            selected = (first_number is None or row.number >= first_number) and (
                last_number is None or row.number <= last_number
            )
            if not selected and profile != "SP_543_2024_APPENDIX_G":
                continue
            record = await self._inspection(session, row.inspection_id)
            try:
                await self._authorize(session, actor, MaterialPermission.JOURNAL_EXPORT, record)
            except AccessDeniedError:
                continue
            if profile == "SP_543_2024_APPENDIX_G":
                cover.append(row)
            if selected:
                authorized.append(row)
        if not authorized and not cover:
            await self.access.require_export(session, actor, scope)
            await self.access.require(session, actor, MaterialPermission.JOURNAL_EXPORT, scope)
        authorized.sort(key=lambda row: row.number or 0)
        if len(authorized) > 250:
            raise JournalConflict("Journal export exceeds the configured entry limit")
        return Snapshot(
            scope,
            profile,
            position,
            [self._result(row) for row in authorized],
            list(dict.fromkeys(row.id for row in [*authorized, *cover])),
            first_number,
            last_number,
            [row.document for row in cover] if profile == "SP_543_2024_APPENDIX_G" else None,
        )

    async def archive(
        self,
        session: AsyncSession,
        actor_id: UUID,
        snapshot: Snapshot,
        format: str,
        content: bytes,
        metadata: dict[str, object],
    ) -> UUID:
        actor = await self._begin(session, snapshot.scope, actor_id, write=False)
        # Reauthorize the exact historical sources after rendering outside the transaction.
        if not snapshot.revision_ids:
            await self.access.require_export(session, actor, snapshot.scope)
            await self.access.require(
                session, actor, MaterialPermission.JOURNAL_EXPORT, snapshot.scope
            )
        for identifier in snapshot.revision_ids:
            revision = await session.get(JournalRevision, identifier)
            if revision is None:
                raise AccessDeniedError("Access denied")
            await self._authorize(
                session,
                actor,
                MaterialPermission.JOURNAL_EXPORT,
                await self._inspection(session, revision.inspection_id),
            )
        row = JournalExport(
            project_id=snapshot.scope.project_id,
            object_id=snapshot.scope.object_id,
            actor_id=actor_id,
            profile=snapshot.profile,
            format=format,
            content=content,
            manifest={
                **metadata,
                "as_of": snapshot.as_of,
                "first_number": snapshot.first_number,
                "last_number": snapshot.last_number,
                "revision_ids": [str(identifier) for identifier in snapshot.revision_ids],
            },
        )
        session.add(row)
        await session.flush()
        return row.id

    async def download(
        self, session: AsyncSession, actor_id: UUID, identifier: UUID
    ) -> JournalExport:
        artifact = await session.get(JournalExport, identifier)
        if artifact is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(artifact.project_id, artifact.object_id)
        actor = await self._begin(session, scope, actor_id, write=False)
        references = artifact.manifest.get("revision_ids")
        if not isinstance(references, list):
            raise AccessDeniedError("Access denied")
        if not references:
            await self.access.require_export(session, actor, scope)
            await self.access.require(session, actor, MaterialPermission.JOURNAL_EXPORT, scope)
        for reference in references:
            row = await session.get(JournalRevision, UUID(str(reference)))
            if row is None or (row.project_id, row.object_id) != (
                scope.project_id,
                scope.object_id,
            ):
                raise AccessDeniedError("Access denied")
            await self._authorize(
                session,
                actor,
                MaterialPermission.JOURNAL_EXPORT,
                await self._inspection(session, row.inspection_id),
            )
        return artifact

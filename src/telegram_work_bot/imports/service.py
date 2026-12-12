"""Transactional source import workflow; adapters never implement business rules."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import Settings
from telegram_work_bot.db.models import (
    ConstructionObject,
    DocumentVersion,
    ImportJob,
    ImportMapping,
    Project,
    Section,
    SourceDocument,
    SourceRow,
    Unit,
    WorkSystem,
)
from telegram_work_bot.imports.comparison import compare
from telegram_work_bot.imports.schemas import (
    Candidate,
    ConfirmCommand,
    DocumentCommand,
    Issue,
    MappingCommand,
    PreviewCommand,
    ReviewCommand,
)
from telegram_work_bot.imports.storage import ImportStorage
from telegram_work_bot.imports.workbook import (
    NUMERIC,
    error_report,
    inspect,
    normalize,
    parse,
    row_hash,
    validate_file,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode


class ImportConflictError(ValueError):
    pass


class ImportNotFoundError(LookupError):
    pass


class ImportService:
    def __init__(self, settings: Settings) -> None:
        self.storage = ImportStorage(settings.import_storage_root)
        self.access = AccessService()

    async def authorize(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID | None,
        *,
        finance: bool = False,
    ) -> Principal:
        refreshed = await self.access.load_principal(session, actor.user_id)
        context = ResourceContext(project_id=project_id, object_id=object_id)
        if refreshed is None or not self.access.allows(
            refreshed, PermissionCode.VOR_IMPORT, context
        ):
            raise AccessDeniedError("Import permission required for the entire resource")
        if finance and not self.access.allows(refreshed, PermissionCode.FINANCE_VIEW, context):
            raise AccessDeniedError("Finance permission required for original workbook access")
        return refreshed

    async def _parents(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID | None,
    ) -> Principal:
        await self.authorize(session, actor, project_id, object_id)
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None or project.archived_at is not None:
            raise ImportNotFoundError("Active project not found")
        if object_id is not None:
            obj = await session.scalar(
                select(ConstructionObject)
                .where(
                    ConstructionObject.id == object_id,
                    ConstructionObject.project_id == project_id,
                )
                .with_for_update()
            )
            if obj is None or obj.archived_at is not None:
                raise ImportNotFoundError("Active object not found")
        return await self.authorize(session, actor, project_id, object_id)

    async def document(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        *,
        lock: bool = False,
    ) -> SourceDocument:
        doc = await session.get(SourceDocument, identifier)
        if doc is None:
            raise ImportNotFoundError("Source document not found")
        await self.authorize(session, actor, doc.project_id, doc.object_id)
        if lock:
            await self._parents(session, actor, doc.project_id, doc.object_id)
            doc = await session.scalar(
                select(SourceDocument)
                .where(SourceDocument.id == identifier)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if doc is None:
                raise ImportNotFoundError("Source document not found")
        if lock and doc.archived_at is not None:
            raise ImportConflictError("Source document is archived")
        return doc

    async def create_document(
        self,
        session: AsyncSession,
        actor: Principal,
        command: DocumentCommand,
    ) -> SourceDocument:
        await self._parents(session, actor, command.project_id, command.object_id)
        if await session.scalar(
            select(SourceDocument.id).where(
                SourceDocument.object_id == command.object_id,
                SourceDocument.document_code == command.document_code,
            )
        ):
            raise ImportConflictError("Document code already exists")
        doc = SourceDocument(id=uuid4(), **command.model_dump(), created_by_id=actor.user_id)
        session.add(doc)
        await session.flush()
        self._audit(session, actor, doc, "DOCUMENT_CREATED", doc.id)
        return doc

    async def create_mapping(
        self,
        session: AsyncSession,
        actor: Principal,
        command: MappingCommand,
    ) -> ImportMapping:
        await self._parents(session, actor, command.project_id, None)
        if await session.scalar(
            select(ImportMapping.id).where(
                ImportMapping.project_id == command.project_id,
                ImportMapping.name == command.name,
            )
        ):
            raise ImportConflictError("Mapping name already exists")
        template = ImportMapping(id=uuid4(), **command.model_dump(), created_by_id=actor.user_id)
        session.add(template)
        await session.flush()
        AuditService.record(
            session,
            action="IMPORT_MAPPING_CREATED",
            entity_type="import_mapping",
            entity_id=template.id,
            actor_user_id=actor.user_id,
            project_id=template.project_id,
        )
        return template

    async def archive_mapping(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
    ) -> None:
        template = await session.get(ImportMapping, identifier)
        if template is None:
            raise ImportNotFoundError("Mapping not found")
        await self._parents(session, actor, template.project_id, None)
        template = await session.scalar(
            select(ImportMapping)
            .where(ImportMapping.id == identifier)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert template is not None
        if template.archived_at is None:
            template.archived_at = datetime.now(UTC)
            template.lock_version += 1
            AuditService.record(
                session,
                action="IMPORT_MAPPING_ARCHIVED",
                entity_type="import_mapping",
                entity_id=template.id,
                actor_user_id=actor.user_id,
                project_id=template.project_id,
            )
            await session.flush()

    async def upload(
        self,
        session: AsyncSession,
        actor: Principal,
        document_id: UUID,
        filename: str,
        data: bytes,
    ) -> DocumentVersion:
        doc = await self.document(session, actor, document_id, lock=True)
        await self.authorize(session, actor, doc.project_id, doc.object_id, finance=True)
        await asyncio.to_thread(validate_file, data, filename)
        await asyncio.to_thread(inspect, data)
        digest = hashlib.sha256(data).hexdigest()
        if await session.scalar(
            select(DocumentVersion.id).where(
                DocumentVersion.source_document_id == doc.id,
                DocumentVersion.sha256 == digest,
            )
        ):
            raise ImportConflictError("Identical source bytes already uploaded to this document")
        current = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.source_document_id == doc.id, DocumentVersion.is_current.is_(True)
            )
        )
        maximum = await session.scalar(
            select(func.max(DocumentVersion.version_number)).where(
                DocumentVersion.source_document_id == doc.id
            )
        )
        key = self.storage.write(data)
        version = DocumentVersion(
            id=uuid4(),
            source_document_id=doc.id,
            based_on_version_id=current.id if current else None,
            version_number=(maximum or 0) + 1,
            original_filename=filename,
            storage_key=key,
            sha256=digest,
            file_size=len(data),
            uploaded_by_id=actor.user_id,
        )
        session.add(version)
        await session.flush()
        self._audit(session, actor, doc, "VERSION_UPLOADED", version.id)
        return version

    async def version(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        *,
        lock: bool = False,
    ) -> tuple[SourceDocument, DocumentVersion]:
        version = await session.get(DocumentVersion, identifier)
        if version is None:
            raise ImportNotFoundError("Version not found")
        doc = await self.document(session, actor, version.source_document_id, lock=lock)
        if lock:
            await session.refresh(version)
        return doc, version

    async def rebase(
        self, session: AsyncSession, actor: Principal, identifier: UUID
    ) -> DocumentVersion:
        doc, version = await self.version(session, actor, identifier, lock=True)
        await self.authorize(session, actor, doc.project_id, doc.object_id, finance=True)
        if version.sealed_at is not None:
            raise ImportConflictError("A sealed version cannot be rebased")
        current = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.source_document_id == doc.id, DocumentVersion.is_current.is_(True)
            )
        )
        base = current.id if current else None
        if base != version.based_on_version_id:
            previous_base = version.based_on_version_id
            jobs = (
                await session.scalars(
                    select(ImportJob).where(ImportJob.document_version_id == version.id)
                )
            ).all()
            for job in jobs:
                if job.status != "COMPLETED":
                    job.status = "CANCELLED"
                    job.lock_version += 1
            version.based_on_version_id = base
            version.status = "UPLOADED"
            version.lock_version += 1
            self._audit(
                session,
                actor,
                doc,
                "VERSION_REBASED",
                version.id,
                {"previous_base": str(previous_base), "based_on_version_id": str(base)},
            )
            await session.flush()
        return version

    async def archive_document(
        self, session: AsyncSession, actor: Principal, identifier: UUID
    ) -> None:
        doc = await self.document(session, actor, identifier, lock=True)
        doc.archived_at = datetime.now(UTC)
        doc.lock_version += 1
        self._audit(session, actor, doc, "DOCUMENT_ARCHIVED", doc.id)
        await session.flush()

    async def _normalize_references(
        self,
        session: AsyncSession,
        doc: SourceDocument,
        rows: list[Candidate],
    ) -> None:
        units = list((await session.scalars(select(Unit).where(Unit.archived_at.is_(None)))).all())
        sections = list(
            (
                await session.scalars(
                    select(Section).where(
                        Section.project_id == doc.project_id, Section.archived_at.is_(None)
                    )
                )
            ).all()
        )
        systems = list(
            (
                await session.scalars(
                    select(WorkSystem)
                    .join(Section, WorkSystem.section_id == Section.id)
                    .where(
                        Section.project_id == doc.project_id,
                        Section.archived_at.is_(None),
                        WorkSystem.archived_at.is_(None),
                    )
                )
            ).all()
        )
        for row in rows:
            for raw, target, records in (
                ("raw_unit", "unit_id", units),
                ("raw_section", "section_id", sections),
                ("raw_system", "system_id", systems),
            ):
                value = row.values.get(raw)
                if not value:
                    row.values[target] = None
                    continue
                matches = [
                    record
                    for record in records
                    if normalize(value).casefold()
                    in {
                        normalize(record.code).casefold(),
                        normalize(record.name).casefold(),
                        normalize(getattr(record, "symbol", "")).casefold(),
                    }
                    and (
                        target != "system_id"
                        or str(getattr(record, "section_id", "")) == row.values.get("section_id")
                    )
                ]
                if len(matches) == 1:
                    row.values[target] = str(matches[0].id)
                else:
                    row.values[target] = None
                    row.errors.append(
                        Issue(
                            field=raw,
                            code="UNRESOLVED_REFERENCE",
                            message="Resolve catalog reference or correct source/mapping",
                        )
                    )
            row.row_hash = row_hash(row.values)

    async def _previous(
        self,
        session: AsyncSession,
        base_version_id: UUID | None,
    ) -> dict[UUID, Candidate]:
        if base_version_id is None:
            return {}
        previous = (
            await session.scalars(
                select(SourceRow).where(
                    SourceRow.document_version_id == base_version_id,
                    SourceRow.is_excluded.is_(False),
                )
            )
        ).all()
        result: dict[UUID, Candidate] = {}
        for row in previous:
            values = row.raw_payload.get("normalized")
            if not isinstance(values, dict):
                raise ImportConflictError("Based-on rows lack normalized comparison evidence")
            result[row.id] = Candidate(
                excel_row_number=row.excel_row_number,
                values=values,
                original={},
                row_hash=row.row_hash,
            )
        return result

    def _save_preview(
        self,
        job: ImportJob,
        version: DocumentVersion,
        rows: list[Candidate],
        removed: list[UUID],
        sheet: str,
    ) -> None:
        payload = json.dumps(
            [row.model_dump(mode="json") for row in rows], ensure_ascii=False
        ).encode()
        key = self.storage.write(payload, "json")
        job.error_report_storage_key = self.storage.write(
            error_report(version.original_filename, sheet, rows)
        )
        job.error_summary = {
            "preview_key": key,
            "removed_row_ids": [str(item) for item in removed],
            "based_on_version_id": str(version.based_on_version_id)
            if version.based_on_version_id is not None
            else None,
        }
        job.total_rows = len(rows)
        job.processed_rows = len(rows)
        job.excluded_rows = sum(row.excluded for row in rows)
        job.error_rows = sum(bool(row.errors) and not row.excluded for row in rows)
        job.imported_rows = 0

    def _rows(self, job: ImportJob) -> list[Candidate]:
        key = (job.error_summary or {}).get("preview_key")
        if not isinstance(key, str):
            raise ImportConflictError("Preview is unavailable")
        payload = json.loads(self.storage.read(key))
        return [Candidate.model_validate(row) for row in payload]

    async def preview(
        self,
        session: AsyncSession,
        actor: Principal,
        version_id: UUID,
        command: PreviewCommand,
    ) -> ImportJob:
        doc, version = await self.version(session, actor, version_id, lock=True)
        await self.authorize(session, actor, doc.project_id, doc.object_id, finance=True)
        existing = await session.scalar(
            select(ImportJob).where(ImportJob.idempotency_key == command.idempotency_key)
        )
        if existing:
            if (
                existing.document_version_id != version.id
                or existing.mapping_id != command.mapping_id
            ):
                raise ImportConflictError("Idempotency key already used for another request")
            return existing
        if version.sealed_at is not None:
            raise ImportConflictError("Version is sealed")
        template = await session.get(ImportMapping, command.mapping_id)
        if (
            template is None
            or template.project_id != doc.project_id
            or template.archived_at is not None
        ):
            raise ImportNotFoundError("Active project mapping not found")
        if template.document_kind != doc.kind:
            raise ValueError("Mapping document kind does not match")
        mapping = MappingCommand(
            project_id=doc.project_id,
            name=template.name,
            document_kind=template.document_kind,
            sheet_name=template.sheet_name,
            header_row=template.header_row,
            column_mapping=template.column_mapping,
        )
        data = self.storage.read(version.storage_key, version.sha256)
        await asyncio.to_thread(validate_file, data, version.original_filename)
        rows = await asyncio.to_thread(parse, data, mapping)
        await self._normalize_references(session, doc, rows)
        previous = await self._previous(session, version.based_on_version_id)
        removed = compare(rows, previous, {})
        job = ImportJob(
            id=uuid4(),
            document_version_id=version.id,
            mapping_id=template.id,
            initiated_by_id=actor.user_id,
            idempotency_key=command.idempotency_key,
            status="PREVIEW_READY",
            mapping_snapshot=mapping.model_dump(mode="json"),
            started_at=datetime.now(UTC),
        )
        self._save_preview(job, version, rows, removed, mapping.sheet_name)
        try:
            async with session.begin_nested():
                session.add(job)
                version.status = "VALIDATED"
                await session.flush()
                self._audit(session, actor, doc, "IMPORT_PREVIEW", job.id)
        except IntegrityError as error:
            raise ImportConflictError(
                "Concurrent import request conflicts with an existing job"
            ) from error
        return job

    async def job(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        *,
        lock: bool = False,
    ) -> tuple[SourceDocument, DocumentVersion, ImportJob]:
        job = await session.get(ImportJob, identifier)
        if job is None:
            raise ImportNotFoundError("Import job not found")
        doc, version = await self.version(session, actor, job.document_version_id, lock=lock)
        if lock:
            await session.refresh(job)
        return doc, version, job

    async def review(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: ReviewCommand,
    ) -> ImportJob:
        doc, version, job = await self.job(session, actor, identifier, lock=True)
        if (
            job.status not in {"PREVIEW_READY", "AWAITING_CONFIRMATION"}
            or version.sealed_at is not None
        ):
            raise ImportConflictError("Import is not editable")
        if job.lock_version != command.lock_version:
            raise ImportConflictError("Stale preview revision")
        rows = self._rows(job)
        excluded = set(command.excluded_rows)
        if not excluded <= {row.excel_row_number for row in rows}:
            raise ValueError("Excluded row does not exist")
        for row in rows:
            row.excluded = row.excel_row_number in excluded
        previous = await self._previous(session, version.based_on_version_id)
        removed = compare(rows, previous, command.manual_matches, set(command.new_rows))
        mapping = MappingCommand.model_validate(job.mapping_snapshot)
        self._save_preview(job, version, rows, removed, mapping.sheet_name)
        job.lock_version += 1
        job.status = "AWAITING_CONFIRMATION"
        self._audit(
            session,
            actor,
            doc,
            "IMPORT_REVIEWED",
            job.id,
            {
                "excluded": sorted(excluded),
                "new_rows": command.new_rows,
                "manual_matches": command.model_dump(mode="json")["manual_matches"],
            },
        )
        await session.flush()
        return job

    async def result(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        offset: int = 0,
        limit: int = 100,
        removed_offset: int | None = None,
    ) -> dict[str, object]:
        if removed_offset is None:
            removed_offset = offset
        if offset < 0 or removed_offset < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid preview pagination")
        doc, _, job = await self.job(session, actor, identifier)
        actor = await self.authorize(session, actor, doc.project_id, doc.object_id)
        finance = self.access.allows(
            actor,
            PermissionCode.FINANCE_VIEW,
            ResourceContext(project_id=doc.project_id, object_id=doc.object_id),
        )
        rows = self._rows(job)
        base_id = (job.error_summary or {}).get("based_on_version_id")
        previous = await self._previous(session, UUID(str(base_id)) if base_id else None)
        removed_ids = (job.error_summary or {}).get("removed_row_ids", [])
        if not isinstance(removed_ids, list):
            raise ImportConflictError("Invalid comparison evidence")
        removed = [previous[UUID(str(identifier))] for identifier in removed_ids]
        return {
            **self.job_payload(job),
            "rows": [self.project_row(row, finance) for row in rows[offset : offset + limit]],
            "rows_offset": offset,
            "rows_limit": limit,
            "rows_total": len(rows),
            "rows_has_more": offset + min(limit, max(0, len(rows) - offset)) < len(rows),
            "duplicates": sum(row.duplicate for row in rows),
            "valid_rows": sum(not row.errors for row in rows),
            "removed_count": len(removed),
            "removed_rows": [
                dict(self.project_row(row, finance), change_type="REMOVED")
                for row in removed[removed_offset : removed_offset + limit]
            ],
            "removed_row_ids": removed_ids[removed_offset : removed_offset + limit],
            "removed_offset": removed_offset,
            "removed_limit": limit,
            "removed_has_more": (
                removed_offset + min(limit, max(0, len(removed) - removed_offset)) < len(removed)
            ),
        }

    @staticmethod
    def job_payload(job: ImportJob) -> dict[str, object]:
        return {
            "id": str(job.id),
            "status": job.status,
            "lock_version": job.lock_version,
            "version_id": str(job.document_version_id),
            "total_rows": job.total_rows,
            "processed_rows": job.processed_rows,
            "imported_rows": job.imported_rows,
            "error_rows": job.error_rows,
            "excluded_rows": job.excluded_rows,
        }

    @staticmethod
    def project_row(row: Candidate, finance: bool) -> dict[str, object]:
        payload = row.model_dump(mode="json", exclude={"original", "row_hash"})
        if not finance:
            payload["values"] = {
                key: value
                for key, value in row.values.items()
                if key not in {"unit_price", "amount"}
            }
            payload["errors"] = [
                issue.model_dump()
                for issue in row.errors
                if issue.field not in {"unit_price", "amount"}
            ]
            payload["changed_fields"] = [
                key for key in row.changed_fields if key not in {"unit_price", "amount"}
            ]
            if row.change_type in {"PRICE_CHANGED", "COST_CHANGED"}:
                payload["change_type"] = "RESTRICTED_CHANGE"
        return payload

    async def _check_references(
        self, session: AsyncSession, doc: SourceDocument, rows: list[Candidate]
    ) -> None:
        # Serialize catalog archive with confirmation using the M03 lock order.
        for model, field in ((Section, "section_id"), (WorkSystem, "system_id"), (Unit, "unit_id")):
            identifiers = {UUID(value) for row in rows if (value := row.values.get(field))}
            records = list(
                (
                    await session.scalars(
                        select(model)
                        .where(model.id.in_(identifiers))
                        .order_by(model.id)
                        .with_for_update()
                    )
                ).all()
            )
            typed_records = cast(list[Section | WorkSystem | Unit], records)
            if len(typed_records) != len(identifiers) or any(
                record.archived_at for record in typed_records
            ):
                raise ImportConflictError("A referenced catalog entry is no longer active")
            if model is Section and any(
                isinstance(record, Section) and record.project_id != doc.project_id
                for record in typed_records
            ):
                raise ImportConflictError("Invalid section project")

    async def confirm(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: ConfirmCommand,
    ) -> ImportJob:
        doc, version, job = await self.job(session, actor, identifier, lock=True)
        if job.idempotency_key != command.idempotency_key:
            raise ImportConflictError("Idempotency key mismatch")
        if job.status == "COMPLETED":
            return job
        if (
            job.status not in {"PREVIEW_READY", "AWAITING_CONFIRMATION"}
            or version.sealed_at is not None
        ):
            raise ImportConflictError("Version is not available for confirmation")
        if job.lock_version != command.lock_version:
            raise ImportConflictError("Stale preview revision")
        current = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.source_document_id == doc.id, DocumentVersion.is_current.is_(True)
            )
        )
        if (current.id if current else None) != version.based_on_version_id:
            raise ImportConflictError(
                "Current version changed; rebase this unsealed version and create a new preview"
            )
        self.storage.read(version.storage_key, version.sha256)
        rows = self._rows(job)
        active = [row for row in rows if not row.excluded]
        if not active or any(
            row.errors
            or (row.change_type == "MANUAL_MATCH_REQUIRED" and row.match_method != "MANUAL")
            for row in active
        ):
            raise ValueError("Resolve or exclude invalid/ambiguous rows before confirmation")
        codes = [row.values["external_code"] for row in active if row.values.get("external_code")]
        hashes = [row.row_hash for row in active]
        if len(set(codes)) != len(codes) or len(set(hashes)) != len(hashes):
            raise ValueError("Exclude duplicate rows before confirmation")
        await self._check_references(session, doc, active)
        mapping = MappingCommand.model_validate(job.mapping_snapshot)
        try:
            async with session.begin_nested():
                for row in active:
                    values: dict[str, object] = dict(row.values)
                    for field in NUMERIC:
                        value = row.values.get(field)
                        values[field] = Decimal(value) if value is not None else None
                    for field in ("unit_id", "section_id", "system_id"):
                        value = row.values.get(field)
                        values[field] = UUID(value) if value else None
                    session.add(
                        SourceRow(
                            document_version_id=version.id,
                            sheet_name=mapping.sheet_name,
                            excel_row_number=row.excel_row_number,
                            previous_source_row_id=row.previous_source_row_id,
                            **values,
                            raw_payload={
                                "original": row.original,
                                "normalized": row.values,
                                "changed_fields": row.changed_fields,
                            },
                            row_hash=row.row_hash,
                            change_type=row.change_type,
                            match_method=row.match_method,
                        )
                    )
                if current:
                    current.is_current = False
                    await session.flush()
                now = datetime.now(UTC)
                version.is_current = True
                version.status = "IMPORTED"
                version.imported_at = now
                version.sealed_at = now
                job.status = "COMPLETED"
                job.confirmed_by_id = actor.user_id
                job.completed_at = now
                job.imported_rows = len(active)
                job.error_rows = 0
                job.lock_version += 1
                self._audit(
                    session,
                    actor,
                    doc,
                    "IMPORT_CONFIRMED",
                    job.id,
                    {"imported": len(active), "excluded": job.excluded_rows},
                )
                await session.flush()
        except Exception:
            # Return a durable failed state so the outer transaction can commit diagnostics.
            await session.refresh(job)
            await session.refresh(version)
            job.status = "FAILED"
            version.status = "FAILED"
            job.error_summary = {**(job.error_summary or {}), "failure": "ATOMIC_IMPORT_FAILED"}
            self._audit(session, actor, doc, "IMPORT_FAILED", job.id)
            await session.flush()
        return job

    @staticmethod
    def _audit(
        session: AsyncSession,
        actor: Principal,
        doc: SourceDocument,
        action: str,
        identifier: UUID,
        details: dict[str, object] | None = None,
    ) -> None:
        AuditService.record(
            session,
            action=action,
            entity_type="source_import",
            entity_id=identifier,
            actor_user_id=actor.user_id,
            project_id=doc.project_id,
            details=details,
        )

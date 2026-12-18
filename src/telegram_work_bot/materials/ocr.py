"""Authenticated document intake and manual review. OCR never posts inventory."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models.ocr import OcrDocument, OcrOriginal, OcrRevision, OcrSubmission
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.ocr_contract import (
    CATEGORIES,
    MAX_RESULT,
    DocumentReview,
    document_format,
    redacted,
    safe_row_values,
)
from telegram_work_bot.materials.ocr_queue import OcrConflict, original
from telegram_work_bot.materials.receipt_schemas import DraftInput, Evidence
from telegram_work_bot.materials.receiving import MaterialReceiving
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode


class MaterialOcr:
    def __init__(self) -> None:
        self.access = MaterialAccess()

    def finance_allowed(self, principal: Principal, scope: MaterialScope) -> bool:
        if principal.is_contractor:
            return False
        return principal.is_system_admin or any(
            grant.delegated_from_user_id is None
            and PermissionCode.FINANCE_VIEW in grant.permissions
            and self.access.access.grant_allows(grant, scope.resource())
            for grant in principal.grants
        )

    async def authorize(
        self,
        session: AsyncSession,
        actor: UUID,
        scope: MaterialScope,
        permission: MaterialPermission,
        *,
        finance: bool = False,
    ) -> None:
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor)
        principal = await self.access.principal(session, actor)
        await self.access.require(session, principal, permission, scope)
        if finance and not self.finance_allowed(principal, scope):
            raise AccessDeniedError("Access denied")

    @staticmethod
    def scope(doc: OcrDocument) -> MaterialScope:
        return MaterialScope(
            doc.project_id, doc.object_id, contractor_organization_id=doc.contractor_id
        )

    @staticmethod
    def status(doc: OcrDocument) -> dict[str, object]:
        return {
            "id": doc.id,
            "status": doc.status,
            "attempts": doc.attempts,
            "version": doc.version,
            "error": doc.error,
            "operational_review_required": True,
        }

    @staticmethod
    def audit(session: AsyncSession, actor: UUID, doc: OcrDocument, event: str) -> None:
        AuditService.record(
            session,
            action=f"MATERIAL_OCR_{event}",
            entity_type="material_ocr_document",
            entity_id=doc.id,
            actor_user_id=actor,
            project_id=doc.project_id,
            details={"object_id": str(doc.object_id), "version": doc.version},
        )

    async def document(
        self,
        session: AsyncSession,
        actor: UUID,
        identifier: UUID,
        permission: MaterialPermission = MaterialPermission.DOCUMENT_VIEW,
        *,
        finance: bool = False,
        lock: bool = False,
    ) -> OcrDocument:
        doc = await session.get(OcrDocument, identifier)
        if doc is None:
            raise AccessDeniedError("Access denied")
        await self.authorize(session, actor, self.scope(doc), permission, finance=finance)
        if lock:
            doc = (
                await session.execute(
                    select(OcrDocument)
                    .where(OcrDocument.id == identifier)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one()
        return doc

    async def submit(
        self,
        session: AsyncSession,
        actor: UUID,
        scope: MaterialScope,
        key: UUID,
        content: bytes,
    ) -> dict[str, object]:
        if scope.location_id or scope.section_id or scope.system_id:
            raise ValueError("OCR uses an object or contractor scope")
        fmt = document_format(content)
        digest = hashlib.sha256(content).hexdigest()
        await self.authorize(session, actor, scope, MaterialPermission.DOCUMENT_UPLOAD)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"m13:ocr-intake:{actor}:{key}"},
        )
        prior = await session.scalar(
            select(OcrSubmission).where(
                OcrSubmission.actor_id == actor,
                OcrSubmission.command_key == key,
            )
        )
        if prior is not None:
            existing = await session.get(OcrDocument, prior.document_id)
            if existing is None or self.scope(existing) != scope or existing.sha256 != digest:
                raise OcrConflict("Submission command conflict")
            return self.status(existing) | {"submission_id": prior.id}
        created = await session.scalar(
            insert(OcrDocument)
            .values(
                project_id=scope.project_id,
                object_id=scope.object_id,
                contractor_id=scope.contractor_organization_id,
                sha256=digest,
                format=fmt,
            )
            .on_conflict_do_nothing(constraint="uq_material_ocr_scoped_content")
            .returning(OcrDocument.id)
        )
        if created is not None:
            session.add(OcrOriginal(document_id=created, sha256=digest, content=content))
        doc = (
            await session.execute(
                select(OcrDocument).where(
                    OcrDocument.project_id == scope.project_id,
                    OcrDocument.object_id == scope.object_id,
                    OcrDocument.contractor_id == scope.contractor_organization_id,
                    OcrDocument.sha256 == digest,
                )
            )
        ).scalar_one()
        appearance = OcrSubmission(document_id=doc.id, actor_id=actor, command_key=key)
        session.add(appearance)
        await session.flush()
        self.audit(session, actor, doc, "SUBMIT")
        return self.status(doc) | {"submission_id": appearance.id}

    async def cancel(
        self, session: AsyncSession, actor: UUID, identifier: UUID
    ) -> dict[str, object]:
        doc = await self.document(
            session, actor, identifier, MaterialPermission.DOCUMENT_UPLOAD, lock=True
        )
        if doc.status == "CANCELLED":
            return self.status(doc)
        if doc.status not in {"PENDING", "PROCESSING", "REVIEW_REQUIRED"}:
            raise OcrConflict("Document cannot be cancelled")
        doc.status, doc.error = "CANCELLED", None
        doc.claim_token = doc.lease_until = None
        self.audit(session, actor, doc, "CANCEL")
        await session.flush()
        return self.status(doc)

    async def download(
        self, session: AsyncSession, actor: UUID, identifier: UUID
    ) -> tuple[str, bytes]:
        doc = await self.document(session, actor, identifier, finance=True)
        return doc.format, await original(session, doc.id, doc.sha256)

    @staticmethod
    async def revision(session: AsyncSession, identifier: UUID, version: int) -> OcrRevision:
        row = await session.scalar(
            select(OcrRevision).where(
                OcrRevision.document_id == identifier, OcrRevision.version == version
            )
        )
        if row is None:
            raise AccessDeniedError("Access denied")
        return row

    async def history(
        self, session: AsyncSession, actor: UUID, identifier: UUID, *, after: int
    ) -> list[dict[str, object]]:
        doc = await self.document(session, actor, identifier)
        rows = (
            await session.scalars(
                select(OcrRevision)
                .where(OcrRevision.document_id == doc.id, OcrRevision.version > after)
                .order_by(OcrRevision.version)
                .limit(100)
            )
        ).all()
        return [
            {
                "version": r.version,
                "kind": r.kind,
                "actor_id": r.actor_id,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    async def payload(
        self, session: AsyncSession, actor: UUID, identifier: UUID, version: int
    ) -> dict[str, object]:
        doc = await self.document(session, actor, identifier)
        row = await self.revision(session, doc.id, version)
        raw = await session.scalar(select(OcrRevision.payload).where(OcrRevision.id == row.id))
        principal = await self.access.principal(session, actor)
        finance = self.finance_allowed(principal, self.scope(doc))
        return {
            "version": row.version,
            "kind": row.kind,
            "actor_id": row.actor_id,
            "created_at": row.created_at,
            "document_sha256": doc.sha256 if finance else None,
            "data": raw
            if finance
            else ({"redacted": True} if principal.is_contractor else redacted(raw or {})),
            "base_extraction_version": 1,
            "finance_visible": finance,
            "operational_review_required": True,
        }

    async def review(
        self,
        session: AsyncSession,
        actor: UUID,
        identifier: UUID,
        key: UUID,
        command: DocumentReview,
    ) -> dict[str, object]:
        doc = await self.document(
            session, actor, identifier, MaterialPermission.DOCUMENT_REVIEW, lock=True
        )
        principal = await self.access.principal(session, actor)
        finance = self.finance_allowed(principal, self.scope(doc))
        if not finance:
            if command.fields.keys() - {"category"} or any(
                safe_row_values(dict(item.values)) != item.values for item in command.rows
            ):
                raise AccessDeniedError("Access denied")
        incoming = command.model_dump(mode="json")
        prior = await session.scalar(
            select(OcrRevision).where(
                OcrRevision.document_id == doc.id,
                OcrRevision.command_key == key,
            )
        )
        if prior is not None:
            saved = await session.scalar(
                select(OcrRevision.payload).where(OcrRevision.id == prior.id)
            )
            if prior.actor_id != actor or saved is None or saved.get("command") != incoming:
                raise OcrConflict("Review command conflict")
            return {"id": doc.id, "version": prior.version, "kind": prior.kind}
        if doc.status != "REVIEW_REQUIRED" or command.version != doc.version:
            raise OcrConflict("Stale review revision")
        references = [row.source_row for row in command.rows if row.source_row is not None]
        if len(references) != len(set(references)):
            raise ValueError("Repeated source row")
        raw = await session.scalar(
            select(OcrRevision.payload).where(
                OcrRevision.document_id == doc.id,
                OcrRevision.version == 1,
            )
        )
        rows = raw.get("rows") if raw else None
        if references and (not isinstance(rows, list) or max(references) > len(rows)):
            raise ValueError("Unknown source row")
        previous = await session.scalar(
            select(OcrRevision.payload).where(
                OcrRevision.document_id == doc.id,
                OcrRevision.version == doc.version,
            )
        )
        previous_fields = previous.get("fields", {}) if previous else {}
        prior_category = (
            previous_fields.get("category") if isinstance(previous_fields, dict) else None
        )
        if isinstance(prior_category, dict):
            prior_category = (
                prior_category.get("value") if prior_category.get("state") == "candidate" else None
            )
        category = command.fields.get("category", prior_category)
        if category is not None and category not in CATEGORIES:
            raise ValueError("Invalid document category")
        if command.confirm and category is None:
            raise OcrConflict("Resolve the document category before confirmation")
        effective_fields = (
            dict(previous_fields) if isinstance(previous_fields, dict) and doc.version > 1 else {}
        )
        effective_fields.update(command.fields)
        effective_fields["category"] = category
        previous_rows = previous.get("rows", []) if previous is not None and doc.version > 1 else []
        evidence = incoming | {
            "command": incoming,
            "fields": effective_fields,
            "rows": incoming["rows"] if command.rows else previous_rows,
        }
        if len(json.dumps(evidence, ensure_ascii=False).encode()) > MAX_RESULT:
            raise ValueError("Review exceeds the durable evidence limit")
        kind = "CONFIRMED" if command.confirm else "CORRECTED"
        doc.version += 1
        if command.confirm:
            doc.status = "COMPLETED"
        session.add(
            OcrRevision(
                document_id=doc.id,
                version=doc.version,
                kind=kind,
                actor_id=actor,
                command_key=key,
                payload=evidence,
            )
        )
        self.audit(session, actor, doc, kind)
        await session.flush()
        return {"id": doc.id, "version": doc.version, "kind": kind}

    async def prepare_receipt(
        self,
        session: AsyncSession,
        actor: UUID,
        identifier: UUID,
        key: UUID,
        draft: DraftInput,
    ) -> dict[str, object]:
        saved = await session.get(OcrDocument, identifier)
        if saved is None:
            raise AccessDeniedError("Access denied")
        receiving = MaterialReceiving()
        # Align the lock order with the manual RESERVE entry point before OCR auth.
        await receiving._begin(session, self.scope(saved), actor, "RESERVE", key, reserve=True)
        doc = await self.document(session, actor, identifier, MaterialPermission.DOCUMENT_REVIEW)
        if doc.status != "COMPLETED":
            raise OcrConflict("Explicit documentary confirmation required")
        # Managed receipt service accepts only manually supplied counts and existing catalog IDs.
        candidate = draft.model_dump(mode="python")
        candidate["evidence"] = [
            *draft.evidence,
            Evidence(
                kind="OTHER",
                reference=f"OCR {doc.id}",
                provenance="COPY",
                source=f"ocr:{doc.id}:{doc.version}",
            ),
        ]
        return await receiving.reserve(
            session, self.scope(doc), actor, key, DraftInput.model_validate(candidate)
        )

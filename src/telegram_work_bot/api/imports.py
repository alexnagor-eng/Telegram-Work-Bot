"""Authenticated M04 adapters. Original bytes are uploaded as a bounded request body."""

from __future__ import annotations

import asyncio
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import select

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.db.models import DocumentVersion, ImportMapping, SourceDocument
from telegram_work_bot.imports.schemas import (
    ConfirmCommand,
    DocumentCommand,
    MappingCommand,
    PreviewCommand,
    ReviewCommand,
)
from telegram_work_bot.imports.service import (
    ImportConflictError,
    ImportNotFoundError,
    ImportService,
)
from telegram_work_bot.imports.workbook import MAX_BYTES, inspect, sample
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession

ERRORS = (AccessDeniedError, ImportNotFoundError, ValueError)


def raise_http(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(403, "Access denied") from error
    if isinstance(error, ImportNotFoundError):
        raise HTTPException(404, "Import resource not found") from error
    if isinstance(error, ImportConflictError):
        raise HTTPException(409, str(error)) from error
    raise HTTPException(422, str(error)) from error


def build_import_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/imports", tags=["imports"])

    def service() -> ImportService:
        return ImportService(get_settings())

    @router.post("/documents", status_code=201)
    async def create_document(
        command: DocumentCommand, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, str]:
        try:
            doc = await service().create_document(session, identity.principal, command)
            return {"id": str(doc.id)}
        except ERRORS as error:
            raise_http(error)

    @router.get("/documents")
    async def documents(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            await service().authorize(session, identity.principal, project_id, object_id)
            docs = (
                await session.scalars(
                    select(SourceDocument)
                    .where(
                        SourceDocument.project_id == project_id,
                        SourceDocument.object_id == object_id,
                        SourceDocument.archived_at.is_(None),
                    )
                    .order_by(SourceDocument.document_code, SourceDocument.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                {
                    "id": str(doc.id),
                    "document_code": doc.document_code,
                    "title": doc.title,
                    "kind": doc.kind,
                }
                for doc in docs
            ]
        except ERRORS as error:
            raise_http(error)

    @router.get("/documents/{identifier}/versions")
    async def versions(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            await service().document(session, identity.principal, identifier)
            items = (
                await session.scalars(
                    select(DocumentVersion)
                    .where(DocumentVersion.source_document_id == identifier)
                    .order_by(DocumentVersion.version_number.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                {
                    "id": str(item.id),
                    "version_number": item.version_number,
                    "status": item.status,
                    "is_current": item.is_current,
                    "based_on_version_id": str(item.based_on_version_id)
                    if item.based_on_version_id
                    else None,
                    "uploaded_by_id": str(item.uploaded_by_id),
                    "uploaded_at": item.created_at.isoformat(),
                    "imported_at": item.imported_at.isoformat() if item.imported_at else None,
                }
                for item in items
            ]
        except ERRORS as error:
            raise_http(error)

    @router.post("/mappings", status_code=201)
    async def create_mapping(
        command: MappingCommand, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, str]:
        try:
            mapping = await service().create_mapping(session, identity.principal, command)
            return {"id": str(mapping.id)}
        except ERRORS as error:
            raise_http(error)

    @router.get("/mappings")
    async def mappings(
        project_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            await service().authorize(session, identity.principal, project_id, None)
            templates = (
                await session.scalars(
                    select(ImportMapping)
                    .where(
                        ImportMapping.project_id == project_id, ImportMapping.archived_at.is_(None)
                    )
                    .order_by(ImportMapping.name, ImportMapping.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                {
                    "id": str(item.id),
                    "name": item.name,
                    "sheet_name": item.sheet_name,
                    "header_row": item.header_row,
                    "column_mapping": item.column_mapping,
                    "document_kind": item.document_kind,
                }
                for item in templates
            ]
        except ERRORS as error:
            raise_http(error)

    @router.post("/mappings/{identifier}/archive", status_code=204)
    async def archive_mapping(
        identifier: UUID, identity: CsrfIdentity, session: DbSession
    ) -> Response:
        try:
            await service().archive_mapping(session, identity.principal, identifier)
            return Response(status_code=204)
        except ERRORS as error:
            raise_http(error)

    @router.post("/documents/{identifier}/versions", status_code=201)
    async def upload(
        identifier: UUID,
        filename: str,
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            importer = service()
            doc = await importer.document(session, identity.principal, identifier)
            await importer.authorize(
                session, identity.principal, doc.project_id, doc.object_id, finance=True
            )
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise HTTPException(413, "XLSX upload exceeds 20 MiB")
                data.extend(chunk)
            version = await importer.upload(
                session, identity.principal, identifier, filename, bytes(data)
            )
            return {
                "id": str(version.id),
                "version_number": version.version_number,
                "sha256": version.sha256,
                "status": version.status,
            }
        except ERRORS as error:
            raise_http(error)

    @router.get("/versions/{identifier}/sheets")
    async def sheets(
        identifier: UUID, identity: CurrentIdentity, session: DbSession
    ) -> list[dict[str, object]]:
        try:
            importer = service()
            doc, version = await importer.version(session, identity.principal, identifier)
            await importer.authorize(
                session, identity.principal, doc.project_id, doc.object_id, finance=True
            )
            return await asyncio.to_thread(
                inspect, importer.storage.read(version.storage_key, version.sha256)
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/versions/{identifier}/sample")
    async def sheet_sample(
        identifier: UUID,
        sheet_name: str,
        identity: CurrentIdentity,
        session: DbSession,
        start_row: int = Query(1, ge=1, le=100000),
        limit: int = Query(20, ge=1, le=50),
    ) -> list[dict[str, object]]:
        try:
            importer = service()
            doc, version = await importer.version(session, identity.principal, identifier)
            await importer.authorize(
                session, identity.principal, doc.project_id, doc.object_id, finance=True
            )
            return await asyncio.to_thread(
                sample,
                importer.storage.read(version.storage_key, version.sha256),
                sheet_name,
                start_row,
                limit,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/versions/{identifier}/rebase")
    async def rebase(
        identifier: UUID, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            version = await service().rebase(session, identity.principal, identifier)
            return {
                "id": str(version.id),
                "based_on_version_id": str(version.based_on_version_id)
                if version.based_on_version_id is not None
                else None,
                "status": version.status,
                "lock_version": version.lock_version,
            }
        except ERRORS as error:
            raise_http(error)

    @router.post("/documents/{identifier}/archive", status_code=204)
    async def archive_document(
        identifier: UUID, identity: CsrfIdentity, session: DbSession
    ) -> Response:
        try:
            await service().archive_document(session, identity.principal, identifier)
            return Response(status_code=204)
        except ERRORS as error:
            raise_http(error)

    @router.get("/versions/{identifier}/original.xlsx")
    async def original(identifier: UUID, identity: CurrentIdentity, session: DbSession) -> Response:
        try:
            importer = service()
            doc, version = await importer.version(session, identity.principal, identifier)
            await importer.authorize(
                session, identity.principal, doc.project_id, doc.object_id, finance=True
            )
            return Response(
                importer.storage.read(version.storage_key, version.sha256),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="source.xlsx"'},
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/versions/{identifier}/preview")
    async def preview(
        identifier: UUID, command: PreviewCommand, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return ImportService.job_payload(
                await service().preview(session, identity.principal, identifier, command)
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/jobs/{identifier}")
    async def get_job(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        removed_offset: int | None = Query(None, ge=0),
    ) -> dict[str, object]:
        try:
            return await service().result(
                session,
                identity.principal,
                identifier,
                offset,
                limit,
                removed_offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/jobs/{identifier}/review")
    async def review(
        identifier: UUID, command: ReviewCommand, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return ImportService.job_payload(
                await service().review(session, identity.principal, identifier, command)
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/jobs/{identifier}/confirm")
    async def confirm(
        identifier: UUID, command: ConfirmCommand, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return ImportService.job_payload(
                await service().confirm(session, identity.principal, identifier, command)
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/jobs/{identifier}/errors.xlsx")
    async def report(identifier: UUID, identity: CurrentIdentity, session: DbSession) -> Response:
        try:
            importer = service()
            doc, _, job = await importer.job(session, identity.principal, identifier)
            await importer.authorize(
                session, identity.principal, doc.project_id, doc.object_id, finance=True
            )
            if job.error_report_storage_key is None:
                raise ImportNotFoundError("Error report not found")
            return Response(
                importer.storage.read(job.error_report_storage_key),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="import-errors.xlsx"'},
            )
        except ERRORS as error:
            raise_http(error)

    return router

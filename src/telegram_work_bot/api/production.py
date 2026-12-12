"""Thin authenticated HTTP adapters for the M05 production workflow."""

from __future__ import annotations

from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Response, status

from telegram_work_bot.production.schemas import (
    CreationConfirmCommand,
    CreationPreviewCommand,
    ReconciliationConfirmCommand,
    ReconciliationPreviewCommand,
    TerminalCommand,
    WorkItemUpdateCommand,
)
from telegram_work_bot.production.service import (
    ProductionConflictError,
    ProductionNotFoundError,
    ProductionService,
)
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession

ERRORS = (AccessDeniedError, ProductionNotFoundError, ProductionConflictError, ValueError)
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def _raise_http(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, ProductionNotFoundError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Production resource not found") from error
    if isinstance(error, ProductionConflictError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Production state conflict") from error
    if isinstance(error, ValueError):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid production request"
        ) from error
    raise error


def build_production_router() -> APIRouter:
    router = APIRouter(prefix="/api/production", tags=["production"])

    def service() -> ProductionService:
        return ProductionService()

    @router.get("/contexts")
    async def contexts(
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, object]:
        try:
            return await service().contexts(session, identity.principal, limit=limit, offset=offset)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/source-rows")
    async def source_rows(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        document_version_id: UUID | None = None,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await service().source_rows(
                session,
                identity.principal,
                project_id,
                object_id,
                document_version_id=document_version_id,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/references")
    async def references(
        project_id: UUID,
        object_id: UUID,
        purpose: Literal["create", "update"],
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().references(
                session,
                identity.principal,
                project_id,
                object_id,
                purpose=purpose,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-item-previews", status_code=status.HTTP_201_CREATED)
    async def preview_creation(
        command: CreationPreviewCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            production = service()
            operation = await production.preview_creation(session, identity.principal, command)
            return await production.get_creation_payload(session, identity.principal, operation.id)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-item-previews/{identifier}")
    @router.get("/work-item-operations/{identifier}")
    async def creation_operation(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().get_creation_payload(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-item-previews/{identifier}/confirm")
    async def confirm_creation(
        identifier: UUID,
        command: CreationConfirmCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            production = service()
            operation, replay = await production.confirm_creation(
                session,
                identity.principal,
                identifier,
                command,
                idempotency_key,
            )
            response.status_code = status.HTTP_200_OK if replay else status.HTTP_201_CREATED
            return await production.get_creation_payload(session, identity.principal, operation.id)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-items")
    async def work_items(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await service().work_items(
                session,
                identity.principal,
                project_id,
                object_id,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-items/{identifier}")
    async def work_item(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().get_work_item_payload(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.patch("/work-items/{identifier}")
    async def update_work_item(
        identifier: UUID,
        command: WorkItemUpdateCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            production = service()
            item = await production.update_work_item(
                session, identity.principal, identifier, command
            )
            return {"id": str(item.id), "status": item.status, "lock_version": item.lock_version}
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-items/{identifier}/close")
    async def close_work_item(
        identifier: UUID,
        command: TerminalCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            production = service()
            item = await production.terminate_work_item(
                session, identity.principal, identifier, command, "CLOSED"
            )
            return {"id": str(item.id), "status": item.status, "lock_version": item.lock_version}
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-items/{identifier}/cancel")
    async def cancel_work_item(
        identifier: UUID,
        command: TerminalCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            production = service()
            item = await production.terminate_work_item(
                session, identity.principal, identifier, command, "CANCELLED"
            )
            return {"id": str(item.id), "status": item.status, "lock_version": item.lock_version}
        except ERRORS as error:
            _raise_http(error)

    @router.get("/reconciliation-context")
    async def reconciliation_context(
        project_id: UUID,
        object_id: UUID,
        old_document_version_id: UUID,
        new_document_version_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, object]:
        try:
            return await service().reconciliation_context(
                session,
                identity.principal,
                project_id,
                object_id,
                old_document_version_id,
                new_document_version_id,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/reconciliation-previews", status_code=status.HTTP_201_CREATED)
    async def preview_reconciliation(
        command: ReconciliationPreviewCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            production = service()
            operation = await production.preview_reconciliation(
                session, identity.principal, command
            )
            return await production.reconciliation_payload(
                session, identity.principal, operation.id
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/reconciliations/{identifier}")
    async def reconciliation(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().reconciliation_payload(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/reconciliation-previews/{identifier}/confirm")
    async def confirm_reconciliation(
        identifier: UUID,
        command: ReconciliationConfirmCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            production = service()
            operation, replay = await production.confirm_reconciliation(
                session,
                identity.principal,
                identifier,
                command,
                idempotency_key,
            )
            response.status_code = status.HTTP_200_OK if replay else status.HTTP_201_CREATED
            return await production.reconciliation_payload(
                session, identity.principal, operation.id
            )
        except ERRORS as error:
            _raise_http(error)

    return router

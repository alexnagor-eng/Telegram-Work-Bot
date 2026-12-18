"""Authenticated warehouse endpoints."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.warehouse import Warehouse, WarehouseConflict
from telegram_work_bot.materials.warehouse_schemas import LotClassification, WarehouseAction
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


def build_warehouse_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-warehouse"])
    service = Warehouse()

    @router.post("/warehouse/actions")
    async def action(
        command: WarehouseAction, identity: CsrfIdentity, session: DbSession, key: IdempotencyKey
    ) -> dict[str, object]:
        try:
            return await service.action(session, identity.principal.user_id, key, command)
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error
        except WarehouseConflict as error:
            raise HTTPException(409, str(error)) from error
        except IntegrityError as error:
            raise HTTPException(409, "Warehouse state conflict") from error
        except ValueError as error:
            raise HTTPException(422, "Invalid warehouse facts") from error

    @router.post("/lots/{lot_id}/classification")
    async def classify(
        lot_id: UUID, command: LotClassification, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return await service.classify_lot(session, identity.principal.user_id, lot_id, command)
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error
        except WarehouseConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/projects/{project_id}/objects/{object_id}/warehouse")
    async def balances(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        search: str | None = Query(None, max_length=255),
    ) -> dict[str, object]:
        try:
            return await service.balances(
                session,
                identity.principal.user_id,
                project_id,
                object_id,
                search,
            )
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error

    @router.get("/lots/{lot_id}/warehouse-history")
    async def history(
        lot_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> list[dict[str, object]]:
        try:
            return await service.history(session, identity.principal.user_id, lot_id)
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error

    @router.get("/lots/{lot_id}/warehouse-reconciliation")
    async def reconciliation(
        lot_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return await service.reconciliation(session, identity.principal.user_id, lot_id)
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error

    return router

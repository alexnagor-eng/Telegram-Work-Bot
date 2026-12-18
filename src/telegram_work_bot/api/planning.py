"""Authenticated operator entry points for delivery planning and logistics."""

from __future__ import annotations

from collections.abc import Awaitable
from uuid import UUID

from fastapi import APIRouter, HTTPException
from sqlalchemy.exc import IntegrityError

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.planning import DeliveryPlanning, PlanningConflict
from telegram_work_bot.materials.planning_schemas import (
    OrderInput,
    Policy,
    ShipmentChange,
    ShipmentInput,
)
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


async def response(call: Awaitable[dict[str, object]]) -> dict[str, object]:
    try:
        return await call
    except AccessDeniedError as error:
        raise HTTPException(403, "Access denied") from error
    except (PlanningConflict, IntegrityError) as error:
        raise HTTPException(409, "Planning state conflict") from error
    except ValueError as error:
        raise HTTPException(422, "Invalid planning request") from error


def build_planning_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-planning"])
    service = DeliveryPlanning()

    @router.post("/projects/{project_id}/objects/{object_id}/orders")
    async def order(
        project_id: UUID,
        object_id: UUID,
        command: OrderInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.order(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/projects/{project_id}/objects/{object_id}/shipments")
    async def shipment(
        project_id: UUID,
        object_id: UUID,
        command: ShipmentInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.shipment(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/projects/{project_id}/objects/{object_id}/logistics-policies")
    async def policy(
        project_id: UUID,
        object_id: UUID,
        command: Policy,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.policy(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/shipments/{shipment_id}/events")
    async def change(
        shipment_id: UUID,
        command: ShipmentChange,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.change(session, identity.principal.user_id, shipment_id, key, command)
        )

    @router.get("/shipments/{shipment_id}")
    async def history(
        shipment_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        return await response(service.history(session, identity.principal.user_id, shipment_id))

    return router

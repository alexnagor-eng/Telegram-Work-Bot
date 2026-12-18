"""Authenticated operator receipt, approval, conversion and allocation routes."""

from __future__ import annotations

from collections.abc import Awaitable
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.allocation import (
    Allocate,
    AllocationConflictError,
    MaterialAllocation,
)
from telegram_work_bot.materials.receipt_schemas import (
    ApprovalInput,
    ConfirmInput,
    ConversionInput,
    DraftInput,
    ReallocationInput,
    RevisionInput,
)
from telegram_work_bot.materials.receiving import MaterialReceiving, ReceiptConflict
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


async def response(call: Awaitable[dict[str, object]]) -> dict[str, object]:
    try:
        return await call
    except AccessDeniedError as error:
        raise HTTPException(403, "Access denied") from error
    except (ReceiptConflict, AllocationConflictError, IntegrityError) as error:
        detail = "Receipt state conflict" if isinstance(error, IntegrityError) else str(error)
        raise HTTPException(409, detail) from error
    except ValueError as error:
        raise HTTPException(422, "Invalid receipt facts") from error


def build_receiving_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-receiving"])
    service = MaterialReceiving()

    @router.post("/projects/{project_id}/objects/{object_id}/receipt-intakes")
    async def draft(
        project_id: UUID,
        object_id: UUID,
        command: DraftInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.reserve(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/projects/{project_id}/objects/{object_id}/receipt-intake-candidates")
    async def candidates(
        project_id: UUID,
        object_id: UUID,
        command: DraftInput,
        identity: CsrfIdentity,
        session: DbSession,
        offset: int = Query(0, ge=0),
        limit: int = Query(128, ge=1, le=128),
        intake_id: UUID | None = None,
    ) -> dict[str, object]:
        return await response(
            service.candidates(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                command,
                offset=offset,
                limit=limit,
                own_id=intake_id,
            )
        )

    @router.get("/receipt-intakes/{intake_id}/review")
    async def review(
        intake_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        return await response(service.review(session, identity.principal.user_id, intake_id))

    @router.get("/shipments/{shipment_id}/receipt-coverage")
    async def coverage(
        shipment_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        return await response(
            service.shipment_coverage(session, identity.principal.user_id, shipment_id)
        )

    @router.post("/projects/{project_id}/objects/{object_id}/conversion-versions")
    async def conversion(
        project_id: UUID,
        object_id: UUID,
        command: ConversionInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.conversion(
                session,
                MaterialScope(project_id, object_id),
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/receipt-intakes/{intake_id}/revisions")
    async def revise(
        intake_id: UUID,
        command: RevisionInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.revise(
                session,
                identity.principal.user_id,
                intake_id,
                key,
                command,
            )
        )

    @router.post("/receipt-intakes/{intake_id}/approve")
    async def approve(
        intake_id: UUID,
        command: ApprovalInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.approve(
                session,
                identity.principal.user_id,
                intake_id,
                key,
                command,
            )
        )

    @router.post("/receipt-intakes/{intake_id}/confirm")
    async def confirm(
        intake_id: UUID,
        command: ConfirmInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.confirm(
                session,
                identity.principal.user_id,
                intake_id,
                key,
                command,
            )
        )

    @router.get("/receipts/{receipt_id}")
    async def receipt(
        receipt_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        return await response(service.receipt(session, identity.principal.user_id, receipt_id))

    @router.get("/receipts/{receipt_id}/allocations")
    async def allocations(
        receipt_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        return await response(service.allocations(session, identity.principal.user_id, receipt_id))

    @router.post("/allocations/{slice_id}/reallocate")
    async def reallocate(
        slice_id: UUID,
        command: ReallocationInput,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        async def change() -> dict[str, object]:
            identifier = await MaterialAllocation().allocate(
                session,
                identity.principal.user_id,
                Allocate(
                    slice_id,
                    key,
                    command.quantity,
                    command.contractor_id,
                    command.destination_id,
                    command.section_id,
                    command.system_id,
                ),
            )
            return {"id": str(identifier)}

        return await response(change())

    return router

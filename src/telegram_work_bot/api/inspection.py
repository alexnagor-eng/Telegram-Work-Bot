"""Scoped operator API for incoming inspection and internal exports."""

from collections.abc import Awaitable
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.inspection import InspectionConflict, MaterialInspection
from telegram_work_bot.materials.inspection_export import pdf, workbook
from telegram_work_bot.materials.inspection_schemas import Action, Profile
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


async def response[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except AccessDeniedError as error:
        raise HTTPException(403, "Access denied") from error
    except InspectionConflict as error:
        raise HTTPException(409, str(error)) from error
    except IntegrityError as error:
        raise HTTPException(409, "Inspection state conflict") from error
    except ValueError as error:
        raise HTTPException(422, "Invalid inspection facts") from error


def build_inspection_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-inspection"])
    service = MaterialInspection()

    @router.post("/projects/{project_id}/objects/{object_id}/inspection-profiles/{lot_id}")
    async def profile(
        project_id: UUID,
        object_id: UUID,
        lot_id: UUID,
        command: Profile,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.profile(
                session,
                MaterialScope(project_id, object_id),
                lot_id,
                identity.principal.user_id,
                key,
                command,
            )
        )

    @router.post("/lots/{lot_id}/inspection")
    async def action(
        lot_id: UUID,
        command: Action,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.action(session, identity.principal.user_id, lot_id, key, command)
        )

    @router.get("/projects/{project_id}/objects/{object_id}/inspection-lots")
    async def lots(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        lot_id: UUID | None = None,
    ) -> list[dict[str, object]]:
        return await response(
            service.lots(
                session,
                identity.principal.user_id,
                MaterialScope(project_id, object_id),
                wanted=lot_id,
            )
        )

    @router.get("/projects/{project_id}/objects/{object_id}/inspection-journal")
    async def journal(
        project_id: UUID,
        object_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        lot_id: UUID | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
    ) -> list[dict[str, object]]:
        return await response(
            service.journal(
                session,
                identity.principal.user_id,
                MaterialScope(project_id, object_id),
                lot_id=lot_id,
                offset=offset,
                limit=limit,
            )
        )

    @router.get("/projects/{project_id}/objects/{object_id}/inspection-journal/{format}")
    async def export(
        project_id: UUID,
        object_id: UUID,
        format: Literal["xlsx", "pdf"],
        identity: CurrentIdentity,
        session: DbSession,
        lot_id: UUID | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=50),
    ) -> Response:
        rows = await response(
            service.journal(
                session,
                identity.principal.user_id,
                MaterialScope(project_id, object_id),
                lot_id=lot_id,
                export=True,
                offset=offset,
                limit=limit,
            )
        )
        try:
            content = await run_in_threadpool(pdf if format == "pdf" else workbook, rows, offset)
        except OSError as error:
            raise HTTPException(503, "Journal renderer unavailable") from error
        return Response(
            content,
            media_type="application/pdf"
            if format == "pdf"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="inspection.{format}"',
                "Cache-Control": "no-store",
            },
        )

    return router

"""Authenticated documentary journal workflow."""

from collections.abc import Awaitable
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from starlette.concurrency import run_in_threadpool

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.journal import InspectionJournal, JournalConflict
from telegram_work_bot.materials.journal_export import (
    JournalExportLimit,
    render,
)
from telegram_work_bot.materials.journal_schemas import (
    CreateEntry,
    JournalProfile,
    ReviewEntry,
    ReviseEntry,
)
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


async def response[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except AccessDeniedError as error:
        raise HTTPException(403, "Access denied") from error
    except JournalConflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, "Invalid documentary correction") from error


def build_journal_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-journal"])
    service = InspectionJournal()

    @router.post("/journal-entries")
    async def create(
        command: CreateEntry, identity: CsrfIdentity, session: DbSession, key: IdempotencyKey
    ) -> dict[str, object]:
        return await response(service.create(session, identity.principal.user_id, key, command))

    @router.post("/journal-entries/{entry_id}/revisions")
    async def revise(
        entry_id: UUID,
        command: ReviseEntry | ReviewEntry,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        return await response(
            service.change(session, identity.principal.user_id, entry_id, key, command)
        )

    @router.get("/journal-entries/{entry_id}/revisions")
    async def history(
        entry_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> list[dict[str, object]]:
        return await response(service.history(session, identity.principal.user_id, entry_id))

    @router.post("/projects/{project_id}/objects/{object_id}/journal-exports/{format}")
    async def export(
        project_id: UUID,
        object_id: UUID,
        format: Literal["xlsx", "pdf"],
        identity: CsrfIdentity,
        session: DbSession,
        profile: JournalProfile = "SP_543_2024_APPENDIX_G",
        as_of: int | None = Query(None, ge=0),
        first_number: int | None = Query(None, ge=1),
        last_number: int | None = Query(None, ge=1),
        page_from: int = Query(1, ge=1),
        page_count: int = Query(12, ge=1, le=24),
    ) -> Response:
        actor = identity.principal.user_id
        snapshot = await response(
            service.snapshot(
                session,
                actor,
                MaterialScope(project_id, object_id),
                profile,
                as_of,
                first_number=first_number,
                last_number=last_number,
            )
        )
        await session.commit()
        try:
            content, metadata = await run_in_threadpool(
                render, snapshot, format, page_from=page_from, page_count=page_count
            )
        except JournalExportLimit as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            raise HTTPException(503, "Journal renderer unavailable") from error
        identifier = await response(
            service.archive(session, actor, snapshot, format, content, metadata)
        )
        return Response(
            content,
            media_type="application/pdf"
            if format == "pdf"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="inspection.{format}"',
                "Cache-Control": "no-store",
                "X-Journal-Export-ID": str(identifier),
                "X-Journal-As-Of": str(snapshot.as_of),
                **(
                    {
                        "X-Journal-Page-From": str(metadata["page_from"]),
                        "X-Journal-Page-To": str(metadata["page_to"]),
                        "X-Journal-Page-Total": str(metadata["page_total"]),
                    }
                    if format == "pdf"
                    else {}
                ),
            },
        )

    @router.get("/journal-exports/{export_id}")
    async def download(export_id: UUID, identity: CurrentIdentity, session: DbSession) -> Response:
        artifact = await response(service.download(session, identity.principal.user_id, export_id))
        return Response(
            artifact.content,
            media_type="application/pdf"
            if artifact.format == "pdf"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="inspection.{artifact.format}"',
            },
        )

    return router

"""Backend routes for OCR intake and reviewed documentary evidence."""

from asyncio import timeout
from collections.abc import Awaitable
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.materials.access import MaterialPermission, MaterialScope
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.materials.ocr_contract import MAX_BYTES, DocumentReview
from telegram_work_bot.materials.ocr_export import render_xlsx
from telegram_work_bot.materials.ocr_queue import OcrConflict
from telegram_work_bot.materials.receipt_schemas import DraftInput
from telegram_work_bot.materials.receiving import ReceiptConflict
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


async def checked[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except AccessDeniedError as error:
        raise HTTPException(403, "Access denied") from error
    except (OcrConflict, ReceiptConflict) as error:
        raise HTTPException(409, "Document or command conflict") from error
    except ValueError as error:
        raise HTTPException(422, "Invalid OCR document or input") from error


async def bounded_body(request: Request, maximum: int) -> bytes:
    data = bytearray()
    try:
        async with timeout(30):
            async for chunk in request.stream():
                if len(chunk) > maximum - len(data):
                    raise HTTPException(413, "Request too large")
                data.extend(chunk)
    except TimeoutError as error:
        raise HTTPException(408, "Request timed out") from error
    return bytes(data)


async def json_input[T: BaseModel](request: Request, schema: type[T]) -> T:
    data = await bounded_body(request, 1024**2)
    try:
        return schema.model_validate_json(data)
    except ValidationError as error:
        raise HTTPException(422, "Invalid OCR input") from error


def attachment(content: bytes, filename: str, media_type: str) -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def build_ocr_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials", tags=["materials-ocr"])
    service = MaterialOcr()

    @router.post("/projects/{project_id}/objects/{object_id}/ocr-documents", status_code=202)
    async def upload(
        project_id: UUID,
        object_id: UUID,
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
        contractor_id: UUID | None = None,
    ) -> dict[str, object]:
        actor = identity.principal.user_id
        scope = MaterialScope(project_id, object_id, contractor_organization_id=contractor_id)
        await checked(service.authorize(session, actor, scope, MaterialPermission.DOCUMENT_UPLOAD))
        await session.commit()
        data = await bounded_body(request, MAX_BYTES)
        return await checked(service.submit(session, actor, scope, key, data))

    @router.get("/ocr-documents/{identifier}")
    async def status(
        identifier: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        doc = await checked(service.document(session, identity.principal.user_id, identifier))
        return service.status(doc)

    @router.post("/ocr-documents/{identifier}/cancel")
    async def cancel(
        identifier: UUID, identity: CsrfIdentity, session: DbSession
    ) -> dict[str, object]:
        return await checked(service.cancel(session, identity.principal.user_id, identifier))

    @router.get("/ocr-documents/{identifier}/original")
    async def original(identifier: UUID, identity: CurrentIdentity, session: DbSession) -> Response:
        fmt, content = await checked(
            service.download(session, identity.principal.user_id, identifier)
        )
        return attachment(content, f"original.{fmt}", "application/octet-stream")

    @router.get("/ocr-documents/{identifier}/revisions")
    async def revisions(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        after: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        return await checked(
            service.history(session, identity.principal.user_id, identifier, after=after)
        )

    @router.get("/ocr-documents/{identifier}/revisions/{version}")
    async def revision(
        identifier: UUID,
        version: int,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        return await checked(
            service.payload(session, identity.principal.user_id, identifier, version)
        )

    @router.get("/ocr-documents/{identifier}/revisions/{version}/xlsx")
    async def xlsx(
        identifier: UUID,
        version: int,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> Response:
        actor = identity.principal.user_id
        doc = await checked(service.document(session, actor, identifier))
        scope = service.scope(doc)
        for permission in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
            await checked(service.authorize(session, actor, scope, permission))
        data = await checked(
            service.payload(session, identity.principal.user_id, identifier, version)
        )
        await session.commit()
        content = await checked(run_in_threadpool(render_xlsx, data))
        # Revalidate grants after rendering before publishing the response.
        await checked(
            service.document(
                session,
                identity.principal.user_id,
                identifier,
                finance=data["finance_visible"] is True,
            )
        )
        for permission in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
            await checked(service.authorize(session, actor, scope, permission))
        return attachment(
            content,
            "extraction.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    @router.post("/ocr-documents/{identifier}/revisions")
    async def review(
        identifier: UUID,
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        await checked(
            service.document(
                session, identity.principal.user_id, identifier, MaterialPermission.DOCUMENT_REVIEW
            )
        )
        await session.commit()
        command = await json_input(request, DocumentReview)
        return await checked(
            service.review(session, identity.principal.user_id, identifier, key, command)
        )

    @router.post("/ocr-documents/{identifier}/receipt-draft")
    async def draft(
        identifier: UUID,
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        await checked(
            service.document(
                session, identity.principal.user_id, identifier, MaterialPermission.DOCUMENT_REVIEW
            )
        )
        await session.commit()
        command = await json_input(request, DraftInput)
        return await checked(
            service.prepare_receipt(session, identity.principal.user_id, identifier, key, command)
        )

    return router

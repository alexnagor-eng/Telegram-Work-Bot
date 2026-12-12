"""Thin authenticated HTTP adapters for the M06 WorkReport workflow."""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status

from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession
from telegram_work_bot.work_reports.schemas import (
    CancelDraftCommand,
    CreateDraftCommand,
    EligibleWorkItemsQuery,
    SubmitCommand,
    UpdateDraftCommand,
)
from telegram_work_bot.work_reports.service import (
    WorkReportConflictError,
    WorkReportNotFoundError,
    WorkReportService,
)
from telegram_work_bot.work_reports.storage import PhotoValidationError

ERRORS = (AccessDeniedError, WorkReportNotFoundError, WorkReportConflictError, ValueError)
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


async def _read_limited(request: Request, limit: int) -> bytes:
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > limit:
            raise PhotoValidationError("Photo exceeds configured size limit")
    return bytes(content)


def _raise_http(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, WorkReportNotFoundError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Work report not found") from error
    if isinstance(error, WorkReportConflictError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Work report state conflict") from error
    if isinstance(error, PhotoValidationError | ValueError):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid work report request"
        ) from error
    raise error


def build_work_report_router() -> APIRouter:
    router = APIRouter(prefix="/api/production", tags=["work-reports"])

    def service() -> WorkReportService:
        return WorkReportService()

    @router.get("/work-reports/eligible-work-items")
    async def eligible_work_items(
        identity: CurrentIdentity,
        session: DbSession,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            query = EligibleWorkItemsQuery(
                object_id=object_id,
                location_id=location_id,
                section_id=section_id,
                system_id=system_id,
                limit=limit,
                offset=offset,
            )
            return await service().list_eligible_work_items(session, identity.principal, query)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports", status_code=status.HTTP_201_CREATED)
    async def create_work_report(
        command: CreateDraftCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            work_reports = service()
            report, replay = await work_reports.create_draft(
                session, identity.principal, command, idempotency_key, source="WEB"
            )
            response.status_code = status.HTTP_200_OK if replay else status.HTTP_201_CREATED
            return await work_reports.get_report(session, identity.principal, report.id)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-reports")
    async def list_work_reports(
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await service().list_reports(
                session, identity.principal, limit=limit, offset=offset
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-reports/{identifier}")
    async def get_work_report(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().get_report(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.patch("/work-reports/{identifier}")
    async def update_work_report(
        identifier: UUID,
        command: UpdateDraftCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            work_reports = service()
            await work_reports.update_draft(session, identity.principal, identifier, command)
            return await work_reports.get_report(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports/{identifier}/photos", status_code=status.HTTP_201_CREATED)
    async def attach_photo(
        identifier: UUID,
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
        telegram_file_id: Annotated[str | None, Header(alias="Telegram-File-Id")] = None,
        telegram_file_unique_id: Annotated[
            str | None, Header(alias="Telegram-File-Unique-Id")
        ] = None,
        caption: str | None = Query(default=None, max_length=10_000),
    ) -> dict[str, object]:
        try:
            work_reports = service()
            limit = work_reports.settings.work_report_photo_max_bytes
            declared = request.headers.get("content-length")
            if declared is not None and int(declared) > limit:
                raise PhotoValidationError("Photo exceeds configured size limit")
            await work_reports.attach_photo(
                session,
                identity.principal,
                identifier,
                await _read_limited(request, limit),
                idempotency_key,
                telegram_file_id=telegram_file_id,
                telegram_file_unique_id=telegram_file_unique_id,
                caption=caption,
            )
            return await work_reports.get_report(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.delete("/work-reports/{identifier}/photos/{photo_id}")
    async def remove_photo(
        identifier: UUID,
        photo_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
        expected_lock_version: int = Query(ge=1),
    ) -> dict[str, object]:
        try:
            work_reports = service()
            await work_reports.remove_draft_photo(
                session,
                identity.principal,
                identifier,
                photo_id,
                expected_lock_version=expected_lock_version,
            )
            return await work_reports.get_report(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/work-reports/{identifier}/photos/{photo_id}")
    async def download_photo(
        identifier: UUID,
        photo_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> Response:
        try:
            content, content_type = await service().read_photo(
                session, identity.principal, identifier, photo_id
            )
            return Response(
                content,
                media_type=content_type,
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports/{identifier}/submit-preview")
    async def preview_submit(
        identifier: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service().preview_controls(session, identity.principal, identifier)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports/{identifier}/submit")
    async def submit_work_report(
        identifier: UUID,
        command: SubmitCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            work_reports = service()
            report, replay = await work_reports.submit(
                session, identity.principal, identifier, command, idempotency_key
            )
            response.status_code = status.HTTP_200_OK if replay else status.HTTP_201_CREATED
            return await work_reports.get_report(session, identity.principal, report.id)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports/{identifier}/cancel")
    async def cancel_work_report(
        identifier: UUID,
        command: CancelDraftCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            work_reports = service()
            report, replay = await work_reports.cancel_draft(
                session, identity.principal, identifier, command, idempotency_key
            )
            response.status_code = status.HTTP_200_OK if replay else status.HTTP_201_CREATED
            return {
                "id": str(report.id),
                "status": report.status,
                "lock_version": report.lock_version,
            }
        except ERRORS as error:
            _raise_http(error)

    return router

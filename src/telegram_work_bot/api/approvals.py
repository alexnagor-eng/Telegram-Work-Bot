"""Thin authenticated HTTP adapters for the M07 approval workflow."""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Response, status

from telegram_work_bot.approvals.schemas import (
    CorrectionCommand,
    CorrectionSubmitCommand,
    DecisionCommand,
    ReassignCommand,
    StepCommand,
    TemplateActivateCommand,
    TemplateCreateCommand,
    TemplateVersionCommand,
)
from telegram_work_bot.approvals.service import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalService,
)
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession

ERRORS = (AccessDeniedError, ApprovalNotFoundError, ApprovalConflictError, ValueError)
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def _raise_http(error: Exception) -> NoReturn:
    if isinstance(error, ApprovalNotFoundError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval resource not found") from error
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, ApprovalConflictError):
        raise HTTPException(status.HTTP_409_CONFLICT, "Approval state conflict") from error
    if isinstance(error, ValueError):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid approval request"
        ) from error
    raise error


def build_approval_router() -> APIRouter:
    router = APIRouter(prefix="/api/production", tags=["approvals"])

    def service() -> ApprovalService:
        return ApprovalService()

    @router.get("/approval-tasks")
    async def approval_tasks(
        identity: CurrentIdentity,
        session: DbSession,
        project_id: UUID | None = None,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        route_kind: str | None = Query(default=None, pattern="^(NORMAL|OVERPLAN|CORRECTION)$"),
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await service().list_tasks(
                session,
                identity.principal,
                project_id=project_id,
                object_id=object_id,
                location_id=location_id,
                section_id=section_id,
                system_id=system_id,
                route_kind=route_kind,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/approval-routes/{route_id}")
    async def approval_route(
        route_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return await service().get_task(session, identity.principal, route_id)
        except ERRORS as error:
            _raise_http(error)

    @router.post("/approval-steps/{step_id}/claim")
    async def claim_step(
        step_id: UUID,
        command: StepCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().claim_step(
                session, identity.principal, step_id, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/approval-steps/{step_id}/reassign")
    async def reassign_step(
        step_id: UUID,
        command: ReassignCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().reassign_step(
                session, identity.principal, step_id, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/approval-steps/{step_id}/decision")
    async def decide_step(
        step_id: UUID,
        command: DecisionCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().decide_step(
                session, identity.principal, step_id, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    async def _create_version(
        report_id: UUID,
        command: CorrectionCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: UUID,
        *,
        revision: bool,
    ) -> dict[str, object]:
        approvals = service()
        method = approvals.create_revision if revision else approvals.create_correction
        return await method(session, identity.principal, report_id, command, idempotency_key)

    @router.post("/work-reports/{report_id}/revisions", status_code=status.HTTP_201_CREATED)
    async def create_revision(
        report_id: UUID,
        command: CorrectionCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            result = await _create_version(
                report_id, command, identity, session, idempotency_key, revision=True
            )
            if result.get("replay") is True:
                response.status_code = status.HTTP_200_OK
            return result
        except ERRORS as error:
            _raise_http(error)

    @router.post("/work-reports/{report_id}/corrections", status_code=status.HTTP_201_CREATED)
    async def create_correction(
        report_id: UUID,
        command: CorrectionCommand,
        response: Response,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            result = await _create_version(
                report_id, command, identity, session, idempotency_key, revision=False
            )
            if result.get("replay") is True:
                response.status_code = status.HTTP_200_OK
            return result
        except ERRORS as error:
            _raise_http(error)

    @router.post("/corrections/{correction_id}/submit", status_code=status.HTTP_201_CREATED)
    async def submit_correction(
        correction_id: UUID,
        command: CorrectionSubmitCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().submit_correction(
                session,
                identity.principal,
                correction_id,
                command.expected_version,
                idempotency_key,
                command.duplicate_acknowledgement,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.get("/corrections/{correction_id}")
    async def correction_detail(
        correction_id: UUID, identity: CurrentIdentity, session: DbSession
    ) -> dict[str, object]:
        try:
            return await service().get_correction(session, identity.principal, correction_id)
        except ERRORS as error:
            _raise_http(error)

    @router.get("/approval-route-templates")
    async def route_templates(
        project_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        object_id: UUID | None = None,
        route_kind: str | None = Query(default=None, pattern="^(NORMAL|OVERPLAN|CORRECTION)$"),
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await service().list_templates(
                session,
                identity.principal,
                project_id=project_id,
                object_id=object_id,
                route_kind=route_kind,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/approval-route-templates", status_code=status.HTTP_201_CREATED)
    async def create_template(
        command: TemplateCreateCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().create_template(
                session, identity.principal, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post(
        "/approval-route-templates/{template_id}/versions",
        status_code=status.HTTP_201_CREATED,
    )
    async def create_template_version(
        template_id: UUID,
        command: TemplateVersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().create_template_version(
                session, identity.principal, template_id, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    @router.post("/approval-route-templates/{template_id}/activate")
    async def activate_template(
        template_id: UUID,
        command: TemplateActivateCommand,
        identity: CsrfIdentity,
        session: DbSession,
        idempotency_key: IdempotencyKey,
    ) -> dict[str, object]:
        try:
            return await service().activate_template(
                session, identity.principal, template_id, command, idempotency_key
            )
        except ERRORS as error:
            _raise_http(error)

    return router

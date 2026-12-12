"""CP4 notification history, retry and optional digest preference API."""

from __future__ import annotations

from typing import Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from telegram_work_bot.notifications.admin import NotificationAdminError, NotificationAdminService
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession


class PreferencePayload(BaseModel):
    project_id: UUID
    event_type: Literal["DAILY_DIGEST", "WEEKLY_DIGEST"]
    enabled: bool
    lock_version: int = Field(default=1, ge=1)


def _raise(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, NotificationAdminError):
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    if isinstance(error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    raise error


def build_notification_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])
    service = NotificationAdminService()

    @router.get("")
    async def history(
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(default=100, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        project_id: UUID | None = None,
        status_filter: str | None = Query(default=None, alias="status"),
    ) -> dict[str, object]:
        try:
            return await service.list_history(
                session,
                identity.principal,
                limit=limit,
                offset=offset,
                project_id=project_id,
                status=status_filter,
            )
        except Exception as error:
            _raise(error)

    @router.get("/preferences")
    async def get_preference(
        project_id: UUID,
        event_type: Literal["DAILY_DIGEST", "WEEKLY_DIGEST"],
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.get_preference(session, identity.principal, project_id, event_type)
        except Exception as error:
            _raise(error)

    @router.put("/preferences")
    async def set_preference(
        payload: PreferencePayload,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.set_preference(
                session,
                identity.principal,
                payload.project_id,
                payload.event_type,
                payload.enabled,
                payload.lock_version,
            )
        except Exception as error:
            _raise(error)

    @router.post("/{notification_id}/retry")
    async def retry(
        notification_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.retry(session, identity.principal, notification_id)
        except Exception as error:
            _raise(error)

    return router

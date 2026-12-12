"""M02 authenticated API routes for access-safe reads and security administration."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import select

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.db.models import User
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.constants import PermissionCode, RoleCode, ScopeType
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession
from telegram_work_bot.security.user_management import (
    ScopeSpec,
    SecurityConflictError,
    SecurityNotFoundError,
    UserManagementService,
)
from telegram_work_bot.security.work_items import WorkItemReadService


class ScopeRequest(BaseModel):
    scope_type: ScopeType
    target_id: UUID
    include_descendants: bool = False

    def to_spec(self) -> ScopeSpec:
        return ScopeSpec(self.scope_type, self.target_id, self.include_descendants)


class UserCreateRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    password: SecretStr | None = None
    telegram_id: int | None = Field(default=None, gt=0)
    organization_id: UUID | None = None
    status: Literal["PENDING", "ACTIVE", "BLOCKED"] = "PENDING"


class RoleAssignmentRequest(BaseModel):
    role_code: RoleCode
    scopes: tuple[ScopeRequest, ...] = Field(default=(), max_length=100)
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    @field_validator("valid_from", "valid_until")
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Timezone-aware datetime is required")
        return value


class DelegationRequest(BaseModel):
    delegate_user_id: UUID
    source_assignment_id: UUID
    scopes: tuple[ScopeRequest, ...] = Field(min_length=1)
    valid_from: datetime
    valid_until: datetime

    @field_validator("valid_from", "valid_until")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Timezone-aware datetime is required")
        return value


def _user_payload(user: User) -> dict[str, object]:
    return {
        "id": str(user.id),
        "telegram_id": user.telegram_id,
        "full_name": user.full_name,
        "position": user.position,
        "organization_id": str(user.organization_id) if user.organization_id else None,
        "phone": user.phone,
        "email": user.email,
        "status": user.status,
        "registered_at": user.registered_at.isoformat(),
        "last_activity_at": user.last_activity_at.isoformat() if user.last_activity_at else None,
    }


def _raise_http(error: Exception) -> None:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, SecurityNotFoundError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    if isinstance(error, SecurityConflictError):
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    if isinstance(error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    raise error


def build_api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    management = UserManagementService(get_settings().password_min_length)
    work_items = WorkItemReadService()

    @router.get("/work-items", tags=["work-items"])
    async def list_work_items(
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        return await work_items.list_visible(
            session,
            identity.principal,
            limit=limit,
            offset=offset,
        )

    @router.get("/work-items/{item_id}", tags=["work-items"])
    async def get_work_item(
        item_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        payload = await work_items.get_visible(session, identity.principal, item_id)
        if payload is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Work item not found")
        return payload

    @router.get("/admin/users", tags=["user-management"])
    async def list_users(
        identity: CurrentIdentity,
        session: DbSession,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        if not identity.principal.is_system_admin:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied")
        users = (
            await session.execute(
                select(User)
                .where(User.archived_at.is_(None))
                .order_by(User.id)
                .limit(limit)
                .offset(offset)
            )
        ).scalars()
        return [_user_payload(user) for user in users]

    @router.post("/admin/users", tags=["user-management"], status_code=status.HTTP_201_CREATED)
    async def create_user(
        payload: UserCreateRequest,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            user = await management.create_user(
                session,
                identity.principal,
                full_name=payload.full_name,
                email=payload.email,
                password=(
                    payload.password.get_secret_value() if payload.password is not None else None
                ),
                telegram_id=payload.telegram_id,
                organization_id=payload.organization_id,
                status=payload.status,
            )
        except (
            AccessDeniedError,
            SecurityNotFoundError,
            SecurityConflictError,
            ValueError,
        ) as error:
            _raise_http(error)
        return _user_payload(user)

    @router.post("/admin/users/{user_id}/block", tags=["user-management"])
    async def block_user(
        user_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            user = await management.set_user_blocked(
                session,
                identity.principal,
                user_id,
                blocked=True,
            )
        except (AccessDeniedError, SecurityNotFoundError, SecurityConflictError) as error:
            _raise_http(error)
        return _user_payload(user)

    @router.post("/admin/users/{user_id}/unblock", tags=["user-management"])
    async def unblock_user(
        user_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            user = await management.set_user_blocked(
                session,
                identity.principal,
                user_id,
                blocked=False,
            )
        except (AccessDeniedError, SecurityNotFoundError, SecurityConflictError) as error:
            _raise_http(error)
        return _user_payload(user)

    @router.post(
        "/admin/users/{user_id}/roles",
        tags=["access-management"],
        status_code=status.HTTP_201_CREATED,
    )
    async def assign_role(
        user_id: UUID,
        payload: RoleAssignmentRequest,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            assignment = await management.assign_role(
                session,
                identity.principal,
                user_id=user_id,
                role_code=payload.role_code,
                scopes=tuple(scope.to_spec() for scope in payload.scopes),
                valid_from=payload.valid_from,
                valid_until=payload.valid_until,
            )
        except (
            AccessDeniedError,
            SecurityNotFoundError,
            SecurityConflictError,
            ValueError,
        ) as error:
            _raise_http(error)
        return {"assignment_id": str(assignment.id)}

    @router.delete("/admin/role-assignments/{assignment_id}", tags=["access-management"])
    async def revoke_role(
        assignment_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            await management.revoke_role(session, identity.principal, assignment_id)
        except (AccessDeniedError, SecurityNotFoundError) as error:
            _raise_http(error)
        return {"status": "revoked"}

    @router.post(
        "/admin/role-assignments/{assignment_id}/scopes",
        tags=["access-management"],
        status_code=status.HTTP_201_CREATED,
    )
    async def add_scope(
        assignment_id: UUID,
        payload: ScopeRequest,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            scope = await management.add_scope(
                session,
                identity.principal,
                assignment_id=assignment_id,
                spec=payload.to_spec(),
            )
        except (
            AccessDeniedError,
            SecurityNotFoundError,
            SecurityConflictError,
            ValueError,
        ) as error:
            _raise_http(error)
        return {"scope_id": str(scope.id)}

    @router.delete("/admin/scopes/{scope_id}", tags=["access-management"])
    async def revoke_scope(
        scope_id: UUID,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            await management.revoke_scope(session, identity.principal, scope_id)
        except (AccessDeniedError, SecurityNotFoundError, SecurityConflictError) as error:
            _raise_http(error)
        return {"status": "revoked"}

    @router.put(
        "/admin/roles/{role_code}/permissions/{permission_code}",
        tags=["access-management"],
    )
    async def grant_permission(
        role_code: RoleCode,
        permission_code: PermissionCode,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            await management.change_role_permission(
                session,
                identity.principal,
                role_code=role_code,
                permission_code=permission_code,
                grant=True,
            )
        except (AccessDeniedError, SecurityNotFoundError) as error:
            _raise_http(error)
        return {"status": "granted"}

    @router.delete(
        "/admin/roles/{role_code}/permissions/{permission_code}",
        tags=["access-management"],
    )
    async def revoke_permission(
        role_code: RoleCode,
        permission_code: PermissionCode,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            await management.change_role_permission(
                session,
                identity.principal,
                role_code=role_code,
                permission_code=permission_code,
                grant=False,
            )
        except (AccessDeniedError, SecurityNotFoundError) as error:
            _raise_http(error)
        return {"status": "revoked"}

    @router.post(
        "/delegations",
        tags=["delegation"],
        status_code=status.HTTP_201_CREATED,
    )
    async def create_delegation(
        payload: DelegationRequest,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, str]:
        try:
            delegation = await management.create_delegation(
                session,
                identity.principal,
                delegate_user_id=payload.delegate_user_id,
                source_assignment_id=payload.source_assignment_id,
                scopes=tuple(scope.to_spec() for scope in payload.scopes),
                valid_from=payload.valid_from,
                valid_until=payload.valid_until,
            )
        except (
            AccessDeniedError,
            SecurityNotFoundError,
            SecurityConflictError,
            ValueError,
        ) as error:
            _raise_http(error)
        return {"delegation_id": str(delegation.id)}

    return router

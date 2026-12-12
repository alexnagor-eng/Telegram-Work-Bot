"""M03 HTTP adapters; session, CSRF and service boundaries are inherited from M02."""

from __future__ import annotations

from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import ValidationError

from telegram_work_bot.catalog.repository import CatalogRepository
from telegram_work_bot.catalog.schemas import (
    LOCATION_TYPES,
    EntityKind,
    LocationCreate,
    LocationUpdate,
    ObjectCreate,
    ObjectUpdate,
    OrganizationCreate,
    OrganizationUpdate,
    ProjectCreate,
    ProjectUpdate,
    SectionCreate,
    SectionUpdate,
    SystemCreate,
    SystemUpdate,
    UnitCreate,
    UnitUpdate,
    VersionCommand,
)
from telegram_work_bot.catalog.service import (
    CatalogConflictError,
    CatalogNotFoundError,
    CatalogService,
)
from telegram_work_bot.security.access import AccessDeniedError, AccessService
from telegram_work_bot.security.constants import PermissionCode
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession

ERRORS = (AccessDeniedError, CatalogNotFoundError, CatalogConflictError, ValueError)


def raise_http(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(403, "Access denied") from error
    if isinstance(error, CatalogNotFoundError):
        raise HTTPException(404, "Record not found") from error
    if isinstance(error, CatalogConflictError):
        raise HTTPException(409, str(error)) from error
    if isinstance(error, ValidationError):
        raise HTTPException(422, "Invalid catalog fields or inconsistent values") from error
    if isinstance(error, ValueError):
        raise HTTPException(422, str(error)) from error
    raise error


def build_catalog_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["catalog"])
    service = CatalogService()
    repository = CatalogRepository()

    @router.get("/location-types")
    async def location_types(identity: CurrentIdentity) -> list[dict[str, str]]:
        if not AccessService().has_permission(identity.principal, PermissionCode.DATA_VIEW):
            raise HTTPException(403, "Access denied")
        return [{"code": code, "name": name} for code, name in LOCATION_TYPES]

    @router.get("/projects")
    async def list_projects(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.PROJECT,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/projects/{entity_id}")
    async def get_project(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.PROJECT,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/projects", status_code=201)
    async def create_project(
        payload: ProjectCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.PROJECT, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/projects/{entity_id}")
    async def update_project(
        entity_id: UUID,
        payload: ProjectUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.PROJECT,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/projects/{entity_id}/archive")
    async def archive_project(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.PROJECT, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/projects/{entity_id}/restore")
    async def restore_project(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.PROJECT,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/objects")
    async def list_objects(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.OBJECT,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/objects/{entity_id}")
    async def get_object(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.OBJECT,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/objects", status_code=201)
    async def create_object(
        payload: ObjectCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.OBJECT, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/objects/{entity_id}")
    async def update_object(
        entity_id: UUID,
        payload: ObjectUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.OBJECT,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/objects/{entity_id}/archive")
    async def archive_object(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.OBJECT, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/objects/{entity_id}/restore")
    async def restore_object(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.OBJECT,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/locations")
    async def list_locations(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.LOCATION,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/locations/{entity_id}")
    async def get_location(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.LOCATION,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/locations", status_code=201)
    async def create_location(
        payload: LocationCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.LOCATION, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/locations/{entity_id}")
    async def update_location(
        entity_id: UUID,
        payload: LocationUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.LOCATION,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/locations/{entity_id}/archive")
    async def archive_location(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.LOCATION, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/locations/{entity_id}/restore")
    async def restore_location(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.LOCATION,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/sections")
    async def list_sections(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.SECTION,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/sections/{entity_id}")
    async def get_section(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.SECTION,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/sections", status_code=201)
    async def create_section(
        payload: SectionCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.SECTION, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/sections/{entity_id}")
    async def update_section(
        entity_id: UUID,
        payload: SectionUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.SECTION,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/sections/{entity_id}/archive")
    async def archive_section(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.SECTION, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/sections/{entity_id}/restore")
    async def restore_section(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.SECTION,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/systems")
    async def list_systems(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.SYSTEM,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/systems/{entity_id}")
    async def get_system(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.SYSTEM,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/systems", status_code=201)
    async def create_system(
        payload: SystemCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.SYSTEM, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/systems/{entity_id}")
    async def update_system(
        entity_id: UUID,
        payload: SystemUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.SYSTEM,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/systems/{entity_id}/archive")
    async def archive_system(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.SYSTEM, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/systems/{entity_id}/restore")
    async def restore_system(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.SYSTEM,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/units")
    async def list_units(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.UNIT,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/units/{entity_id}")
    async def get_unit(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.UNIT,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/units", status_code=201)
    async def create_unit(
        payload: UnitCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.UNIT, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/units/{entity_id}")
    async def update_unit(
        entity_id: UUID,
        payload: UnitUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.UNIT,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/units/{entity_id}/archive")
    async def archive_unit(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session, identity.principal, EntityKind.UNIT, entity_id, payload.lock_version
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/units/{entity_id}/restore")
    async def restore_unit(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.UNIT,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/organizations")
    async def list_organizations(
        identity: CurrentIdentity,
        session: DbSession,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        try:
            return await repository.list_visible(
                session,
                identity.principal,
                EntityKind.ORGANIZATION,
                parent_id=parent_id,
                roots_only=roots_only,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )
        except ERRORS as error:
            raise_http(error)

    @router.get("/organizations/{entity_id}")
    async def get_organization(
        entity_id: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        include_archived: bool = False,
    ) -> dict[str, object]:
        try:
            return await service.get(
                session,
                identity.principal,
                EntityKind.ORGANIZATION,
                entity_id,
                include_archived=include_archived,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/organizations", status_code=201)
    async def create_organization(
        payload: OrganizationCreate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.create(
                session, identity.principal, EntityKind.ORGANIZATION, payload.model_dump()
            )
        except ERRORS as error:
            raise_http(error)

    @router.patch("/organizations/{entity_id}")
    async def update_organization(
        entity_id: UUID,
        payload: OrganizationUpdate,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.update(
                session,
                identity.principal,
                EntityKind.ORGANIZATION,
                entity_id,
                payload.model_dump(exclude_unset=True),
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/organizations/{entity_id}/archive")
    async def archive_organization(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.ORGANIZATION,
                entity_id,
                payload.lock_version,
            )
        except ERRORS as error:
            raise_http(error)

    @router.post("/organizations/{entity_id}/restore")
    async def restore_organization(
        entity_id: UUID,
        payload: VersionCommand,
        identity: CsrfIdentity,
        session: DbSession,
    ) -> dict[str, object]:
        try:
            return await service.archive(
                session,
                identity.principal,
                EntityKind.ORGANIZATION,
                entity_id,
                payload.lock_version,
                restore=True,
            )
        except ERRORS as error:
            raise_http(error)

    return router

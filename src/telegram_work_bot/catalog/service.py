"""Transactional catalog operations; no HTTP or UI business rules."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.catalog.repository import MODELS, CatalogRepository, Entity
from telegram_work_bot.catalog.schemas import CREATE_SCHEMAS, UPDATE_SCHEMAS, EntityKind
from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Organization,
    Project,
    Section,
    User,
    WorkSystem,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
    ScopeGrant,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode

SelectChildren = tuple[type[Entity | User], ColumnElement[bool]]


class CatalogNotFoundError(LookupError):
    pass


class CatalogConflictError(RuntimeError):
    pass


class CatalogService:
    def __init__(self) -> None:
        self.repository = CatalogRepository()
        self.access = AccessService()

    async def get(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity_id: UUID,
        *,
        include_archived: bool = False,
    ) -> dict[str, object]:
        entity = await session.scalar(
            self.repository.statement(kind, actor, include_archived=include_archived).where(
                MODELS[kind].id == entity_id
            )
        )
        if entity is None:
            raise CatalogNotFoundError("Record not found")
        return self.repository.serialize(kind, entity)

    async def create(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        values: dict[str, object],
    ) -> dict[str, object]:
        self._require_mutation_permission(actor, kind, creating=True)
        command = CREATE_SCHEMAS[kind].model_validate(values)
        entity = MODELS[kind](id=uuid4(), **command.model_dump())
        context = await self.repository.context(session, entity)
        if kind not in {EntityKind.PROJECT, EntityKind.ORGANIZATION, EntityKind.UNIT}:
            await self._require_create_context(session, actor, entity, context)
        try:
            async with session.begin_nested():
                await self._lock_parents(session, entity)
                actor = await self._refresh_actor(session, actor)
                context = await self.repository.context(session, entity)
                if kind not in {EntityKind.PROJECT, EntityKind.ORGANIZATION, EntityKind.UNIT}:
                    self._require_mutation_permission(actor, kind)
                    await self._require_create_context(session, actor, entity, context)
                else:
                    self._require_mutation_permission(actor, kind, creating=True)
                session.add(entity)
                await session.flush()
                result = self.repository.serialize(kind, entity)
                self._audit(session, actor, kind, entity, context, "CREATE", None, result)
                await session.flush()
            return result
        except DBAPIError as error:
            self._database_error(error)
            raise

    async def update(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity_id: UUID,
        values: dict[str, object],
    ) -> dict[str, object]:
        command = UPDATE_SCHEMAS[kind].model_validate(values)
        changes = command.model_dump(exclude_unset=True, exclude={"lock_version"})
        if not changes:
            raise ValueError("At least one field must be changed")
        return await self._change(
            session,
            actor,
            kind,
            entity_id,
            command.lock_version,
            changes=changes,
        )

    async def archive(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity_id: UUID,
        lock_version: int,
        *,
        restore: bool = False,
    ) -> dict[str, object]:
        if lock_version < 1:
            raise ValueError("A positive lock_version is required")
        return await self._change(
            session,
            actor,
            kind,
            entity_id,
            lock_version,
            lifecycle="RESTORE" if restore else "ARCHIVE",
        )

    async def _change(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity_id: UUID,
        lock_version: int,
        *,
        changes: dict[str, object] | None = None,
        lifecycle: str | None = None,
    ) -> dict[str, object]:
        self._require_mutation_permission(actor, kind)
        try:
            async with session.begin_nested():
                entity = cast(Entity | None, await session.get(MODELS[kind], entity_id))
                if entity is None:
                    raise CatalogNotFoundError("Record not found")
                context = await self.repository.context(session, entity)
                if not self.access.allows(actor, PermissionCode.DICTIONARY_MANAGE, context):
                    raise CatalogNotFoundError("Record not found")
                # Root-to-leaf row locks synchronize child creation with parent archive.
                await self._lock_parents(session, entity, require_active=lifecycle != "ARCHIVE")
                await session.refresh(entity, with_for_update=True)
                actor = await self._refresh_actor(session, actor)
                self._require_mutation_permission(actor, kind)
                context = await self.repository.context(session, entity)
                if kind not in {EntityKind.ORGANIZATION, EntityKind.UNIT}:
                    if not self.access.allows(actor, PermissionCode.DICTIONARY_MANAGE, context):
                        raise CatalogNotFoundError("Record not found")
                if entity.lock_version != lock_version:
                    raise CatalogConflictError("Stale lock_version; reload and retry")
                before = self.repository.serialize(kind, entity)
                if lifecycle is not None:
                    await self._lifecycle(session, entity, lifecycle)
                else:
                    if entity.archived_at is not None:
                        raise CatalogConflictError("Restore the record before editing")
                    await self._apply_changes(session, actor, kind, entity, context, changes or {})
                entity.lock_version += 1
                await session.flush()
                await session.refresh(entity)
                after = self.repository.serialize(kind, entity)
                self._audit(
                    session, actor, kind, entity, context, lifecycle or "UPDATE", before, after
                )
                await session.flush()
            return after
        except DBAPIError as error:
            self._database_error(error)
            raise

    async def _apply_changes(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity: Entity,
        context: ResourceContext,
        changes: dict[str, object],
    ) -> None:
        original = {field: getattr(entity, field) for field in CREATE_SCHEMAS[kind].model_fields}
        # Validate merged state: explicit nulls cannot erase required fields, and
        # partial date/type updates must satisfy the full record's invariants.
        merged = CREATE_SCHEMAS[kind].model_validate(original | changes).model_dump()
        if isinstance(entity, Location) and merged["parent_id"] != entity.parent_id:
            self.access.require(
                actor,
                PermissionCode.DICTIONARY_MANAGE,
                ResourceContext(project_id=context.project_id, object_id=entity.object_id),
            )
            parent_id = merged["parent_id"]
            if parent_id is not None:
                if not isinstance(parent_id, UUID):
                    raise ValueError("Invalid parent identifier")
                parent = await self._active(session, Location, parent_id)
                if parent.object_id != entity.object_id:
                    raise ValueError("Parent must belong to the same object")
                descendants = await self.access.location_descendants(session, entity.id)
                if parent_id in descendants:
                    raise ValueError("Location hierarchy cycle is not allowed")
        for field in changes:
            setattr(entity, field, merged[field])

    async def _require_create_context(
        self,
        session: AsyncSession,
        actor: Principal,
        entity: Entity,
        context: ResourceContext,
    ) -> None:
        if self.access.allows(actor, PermissionCode.DICTIONARY_MANAGE, context):
            return
        # A descendant-enabled location grant permits a new child below an allowed
        # parent. An exact-node grant must not grow to cover an unassigned new child.
        if isinstance(entity, Location) and entity.parent_id is not None:
            parent = await session.get(Location, entity.parent_id)
            if parent is not None:
                for grant in actor.grants:
                    grant_scopes = self._child_scopes(grant.scopes)
                    source_scopes = self._child_scopes(grant.delegator_scopes)
                    if grant_scopes is None or source_scopes is None:
                        continue
                    child_grant = replace(
                        grant, scopes=grant_scopes, delegator_scopes=source_scopes
                    )
                    scoped_actor = replace(actor, grants=(child_grant,))
                    parent_context = await self.repository.context(session, parent)
                    if self.access.allows(
                        scoped_actor, PermissionCode.DICTIONARY_MANAGE, parent_context
                    ):
                        return
        raise AccessDeniedError("Access denied")

    @staticmethod
    def _child_scopes(scopes: tuple[ScopeGrant, ...]) -> tuple[ScopeGrant, ...] | None:
        location_scopes = [s for s in scopes if s.scope_type == "LOCATION"]
        if location_scopes and not any(s.include_descendants for s in location_scopes):
            return None
        return tuple(s for s in scopes if s.scope_type != "LOCATION" or s.include_descendants)

    @staticmethod
    def _require_mutation_permission(
        actor: Principal,
        kind: EntityKind,
        *,
        creating: bool = False,
    ) -> None:
        if kind in {EntityKind.ORGANIZATION, EntityKind.UNIT} or (
            kind == EntityKind.PROJECT and creating
        ):
            if not actor.is_system_admin:
                raise AccessDeniedError("Direct system administrator required")
        elif not AccessService().has_permission(actor, PermissionCode.DICTIONARY_MANAGE):
            raise AccessDeniedError("Access denied")

    async def _lock_parents(
        self,
        session: AsyncSession,
        entity: Entity,
        *,
        require_active: bool = True,
    ) -> None:
        # Resolve immutable ownership links, then lock root-to-leaf. Organization
        # nesting is iterative too; corrupt legacy ancestry fails safely.
        parents: list[Entity] = []
        current = entity
        seen = {entity.id}
        while True:
            parent: Entity | None
            if isinstance(current, Project):
                parent = await session.get(Organization, current.owner_organization_id)
            elif isinstance(current, ConstructionObject | Section):
                parent = await session.get(Project, current.project_id)
            elif isinstance(current, Location):
                parent = await session.get(ConstructionObject, current.object_id)
            elif isinstance(current, WorkSystem):
                parent = await session.get(Section, current.section_id)
            elif isinstance(current, Organization) and current.parent_id:
                parent = await session.get(Organization, current.parent_id)
            else:
                break
            if parent is None:
                raise CatalogNotFoundError("Parent record not found")
            if parent.id in seen:
                raise CatalogConflictError("Invalid parent hierarchy")
            seen.add(parent.id)
            parents.append(parent)
            current = parent
        for parent in reversed(parents):
            await session.refresh(parent, with_for_update=True)
            if require_active and parent.archived_at is not None:
                raise CatalogConflictError("Parent record is archived")
        if isinstance(entity, Location) and entity.parent_id is not None:
            location = await session.get(Location, entity.parent_id)
            if location is None:
                raise CatalogNotFoundError("Parent location not found")
            if location.object_id != entity.object_id:
                raise ValueError("Parent must belong to the same object")
            if require_active and location.archived_at is not None:
                raise CatalogConflictError("Parent location is archived")

    @staticmethod
    async def _active(
        session: AsyncSession,
        model: type[Location],
        entity_id: UUID,
    ) -> Location:
        entity = await session.get(model, entity_id)
        if entity is None:
            raise CatalogNotFoundError("Parent location not found")
        if entity.archived_at is not None:
            raise CatalogConflictError("Parent location is archived")
        return entity

    @staticmethod
    async def _refresh_actor(session: AsyncSession, actor: Principal) -> Principal:
        fresh = await AccessService().load_principal(session, actor.user_id)
        if fresh is None:
            raise AccessDeniedError("Access denied")
        return fresh

    @staticmethod
    async def _lifecycle(session: AsyncSession, entity: Entity, action: str) -> None:
        restoring = action == "RESTORE"
        if restoring != (entity.archived_at is not None):
            raise CatalogConflictError("Record is already in the requested lifecycle state")
        if not restoring:
            children: list[SelectChildren] = []
            if isinstance(entity, Organization):
                children = [
                    (Organization, Organization.parent_id == entity.id),
                    (Project, Project.owner_organization_id == entity.id),
                    (User, User.organization_id == entity.id),
                ]
            elif isinstance(entity, Project):
                children = [
                    (ConstructionObject, ConstructionObject.project_id == entity.id),
                    (Section, Section.project_id == entity.id),
                ]
            elif isinstance(entity, ConstructionObject):
                children = [(Location, Location.object_id == entity.id)]
            elif isinstance(entity, Location):
                children = [(Location, Location.parent_id == entity.id)]
            elif isinstance(entity, Section):
                children = [(WorkSystem, WorkSystem.section_id == entity.id)]
            for model, condition in children:
                if (
                    await session.scalar(
                        select(model.id).where(condition, model.archived_at.is_(None)).limit(1)
                    )
                    is not None
                ):
                    raise CatalogConflictError("Archive active children first")
        entity.archived_at = None if restoring else datetime.now(UTC)
        if isinstance(entity, Project):
            entity.status = "DRAFT" if restoring else "ARCHIVED"

    @staticmethod
    def _audit(
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        entity: Entity,
        context: ResourceContext,
        action: str,
        before: dict[str, object] | None,
        after: dict[str, object],
    ) -> None:
        AuditService.record(
            session,
            action=f"CATALOG_{action}",
            entity_type=kind.value,
            entity_id=entity.id,
            actor_user_id=actor.user_id,
            project_id=context.project_id,
            details={"before": before, "after": after},
        )

    @staticmethod
    def _database_error(error: DBAPIError) -> None:
        sqlstate = getattr(error.orig, "sqlstate", None)
        if sqlstate in {"23505", "23514", "40001", "40P01"}:
            raise CatalogConflictError(
                "Record conflicts with current data; reload and retry"
            ) from error
        if sqlstate == "23503":
            raise ValueError("Invalid or referenced record") from error

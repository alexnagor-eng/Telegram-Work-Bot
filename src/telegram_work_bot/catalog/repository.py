"""Fixed M03 persistence/query surface; authorization precedes SQL pagination."""

from __future__ import annotations

from datetime import date, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import ColumnElement, Select, false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.catalog.schemas import CREATE_SCHEMAS, EntityKind
from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Organization,
    Project,
    Section,
    Unit,
    WorkItem,
    WorkSystem,
)
from telegram_work_bot.security.access import AccessService, Principal, ResourceContext
from telegram_work_bot.security.constants import PermissionCode, ScopeType

Entity = Project | ConstructionObject | Location | Section | WorkSystem | Unit | Organization
MODELS: dict[EntityKind, type[Entity]] = {
    EntityKind.PROJECT: Project,
    EntityKind.OBJECT: ConstructionObject,
    EntityKind.LOCATION: Location,
    EntityKind.SECTION: Section,
    EntityKind.SYSTEM: WorkSystem,
    EntityKind.UNIT: Unit,
    EntityKind.ORGANIZATION: Organization,
}


class CatalogRepository:
    def __init__(self) -> None:
        self.access = AccessService()

    def visible_condition(self, kind: EntityKind, actor: Principal) -> ColumnElement[bool]:
        model = MODELS[kind]
        if actor.is_system_admin:
            return true()
        if not self.access.has_permission(actor, PermissionCode.DATA_VIEW):
            return false()
        if kind == EntityKind.UNIT:
            # Global, non-sensitive vocabulary; no organization/project business data.
            return true() if actor.grants else false()
        if kind == EntityKind.ORGANIZATION:
            # Master records are not an implicit directory of other contractors.
            return Organization.id == actor.organization_id if actor.organization_id else false()
        columns = {
            ScopeType.PROJECT: Project.id,
            ScopeType.OBJECT: ConstructionObject.id,
            ScopeType.LOCATION: Location.id,
            ScopeType.SECTION: Section.id,
            ScopeType.SYSTEM: WorkSystem.id,
        }
        conditions: list[ColumnElement[bool]] = []
        target_dimension = {
            EntityKind.PROJECT: ScopeType.PROJECT,
            EntityKind.OBJECT: ScopeType.OBJECT,
            EntityKind.LOCATION: ScopeType.LOCATION,
            EntityKind.SECTION: ScopeType.SECTION,
            EntityKind.SYSTEM: ScopeType.SYSTEM,
        }[kind]
        for grant in actor.grants:
            if PermissionCode.DATA_VIEW not in grant.permissions:
                continue
            needed = {
                target_dimension,
                *(s.scope_type for s in (*grant.scopes, *grant.delegator_scopes)),
            }
            if ScopeType.CONTRACTOR in needed or actor.is_contractor:
                continue  # Handled by the actual work-item contexts below.
            if ScopeType.LOCATION in needed:
                needed.add(ScopeType.OBJECT)
            if ScopeType.SYSTEM in needed:
                needed.add(ScopeType.SECTION)
            # Only join dimensions used by this grant or the requested resource.
            # In particular, a project grant never expands all object/location and
            # section/system combinations just to return a list of projects.
            contexts = select(model.id).select_from(Project)
            if ScopeType.OBJECT in needed:
                contexts = contexts.outerjoin(
                    ConstructionObject, ConstructionObject.project_id == Project.id
                )
            if ScopeType.LOCATION in needed:
                contexts = contexts.outerjoin(Location, Location.object_id == ConstructionObject.id)
            if ScopeType.SECTION in needed:
                contexts = contexts.outerjoin(Section, Section.project_id == Project.id)
            if ScopeType.SYSTEM in needed:
                contexts = contexts.outerjoin(WorkSystem, WorkSystem.section_id == Section.id)
            scoped_actor = Principal(
                actor.user_id,
                actor.full_name,
                actor.organization_id,
                actor.organization_kind,
                (grant,),
            )
            contexts = contexts.where(
                self.access.context_filter(scoped_actor, PermissionCode.DATA_VIEW, columns)
            ).correlate(None)
            conditions.append(model.id.in_(contexts))
        # Contractor scopes require an actual assigned work item. Reuse the existing
        # M02 SQL ceiling, without introducing any work-item mutation/workflow.
        item_column = {
            EntityKind.PROJECT: WorkItem.project_id,
            EntityKind.OBJECT: WorkItem.object_id,
            EntityKind.LOCATION: WorkItem.location_id,
            EntityKind.SECTION: WorkItem.section_id,
            EntityKind.SYSTEM: WorkItem.system_id,
        }[kind]
        item_ids = (
            select(item_column)
            .where(
                self.access.work_item_filter(actor, PermissionCode.DATA_VIEW),
                WorkItem.archived_at.is_(None),
            )
            .correlate(None)
        )
        return or_(*conditions, model.id.in_(item_ids))

    def statement(
        self, kind: EntityKind, actor: Principal, *, include_archived: bool = False
    ) -> Select[tuple[Entity]]:
        model = MODELS[kind]
        query = select(model).where(self.visible_condition(kind, actor))
        if not include_archived:
            query = query.where(model.archived_at.is_(None))
            # Active reads must not expose descendants of an archived aggregate.
            if kind in {EntityKind.OBJECT, EntityKind.SECTION}:
                project_column = (
                    ConstructionObject.project_id
                    if kind == EntityKind.OBJECT
                    else Section.project_id
                )
                query = query.where(
                    project_column.in_(select(Project.id).where(Project.archived_at.is_(None)))
                )
            elif kind == EntityKind.SYSTEM:
                query = query.where(
                    WorkSystem.section_id.in_(
                        select(Section.id)
                        .join(Project, Project.id == Section.project_id)
                        .where(Section.archived_at.is_(None), Project.archived_at.is_(None))
                    )
                )
            elif kind == EntityKind.LOCATION:
                query = query.where(
                    Location.object_id.in_(
                        select(ConstructionObject.id)
                        .join(Project)
                        .where(
                            ConstructionObject.archived_at.is_(None), Project.archived_at.is_(None)
                        )
                    )
                )
        return cast(Select[tuple[Entity]], query)

    async def list_visible(
        self,
        session: AsyncSession,
        actor: Principal,
        kind: EntityKind,
        *,
        parent_id: UUID | None = None,
        roots_only: bool = False,
        include_archived: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        model = MODELS[kind]
        query = self.statement(kind, actor, include_archived=include_archived)
        parent_columns = {
            EntityKind.PROJECT: Project.owner_organization_id,
            EntityKind.OBJECT: ConstructionObject.project_id,
            EntityKind.LOCATION: Location.object_id,
            EntityKind.SECTION: Section.project_id,
            EntityKind.SYSTEM: WorkSystem.section_id,
            EntityKind.ORGANIZATION: Organization.parent_id,
        }
        if parent_id is not None:
            if kind not in parent_columns:
                raise ValueError("This resource has no parent filter")
            query = query.where(parent_columns[kind] == parent_id)
        if roots_only:
            if kind != EntityKind.LOCATION:
                raise ValueError("roots_only is supported only for locations")
            query = query.where(Location.parent_id.is_(None))
        order = (
            (
                Location.parent_id.asc().nulls_first(),
                Location.sort_order,
                Location.code,
                Location.id,
            )
            if kind == EntityKind.LOCATION
            else (model.code, model.id)
        )
        rows = (await session.scalars(query.order_by(*order).limit(limit).offset(offset))).all()
        return [self.serialize(kind, row) for row in rows]

    async def context(self, session: AsyncSession, entity: Entity) -> ResourceContext:
        if isinstance(entity, Project):
            return ResourceContext(project_id=entity.id)
        if isinstance(entity, ConstructionObject):
            return ResourceContext(project_id=entity.project_id, object_id=entity.id)
        if isinstance(entity, Location):
            obj = await session.get(ConstructionObject, entity.object_id)
            return ResourceContext(
                project_id=obj.project_id if obj else None,
                object_id=entity.object_id,
                location_id=entity.id,
            )
        if isinstance(entity, Section):
            return ResourceContext(project_id=entity.project_id, section_id=entity.id)
        if isinstance(entity, WorkSystem):
            section = await session.get(Section, entity.section_id)
            return ResourceContext(
                project_id=section.project_id if section else None,
                section_id=entity.section_id,
                system_id=entity.id,
            )
        return ResourceContext()

    @staticmethod
    def serialize(kind: EntityKind, entity: Entity) -> dict[str, object]:
        fields = (
            *CREATE_SCHEMAS[kind].model_fields,
            "id",
            "lock_version",
            "created_at",
            "updated_at",
            "archived_at",
        )
        result: dict[str, object] = {}
        for field in fields:
            value = getattr(entity, field)
            result[field] = (
                str(value)
                if isinstance(value, UUID)
                else value.isoformat()
                if isinstance(value, date | datetime)
                else value
            )
        return result

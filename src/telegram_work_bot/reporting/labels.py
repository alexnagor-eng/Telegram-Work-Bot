"""Authorized batch labels shared by reporting HTTP and XLSX output."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Organization,
    Project,
    Section,
    WorkItem,
    WorkSystem,
)
from telegram_work_bot.reporting.reports import ReportFilters, ReportingService
from telegram_work_bot.security.access import AccessService, Principal, ResourceContext
from telegram_work_bot.security.constants import PermissionCode


class ReportingLabelService:
    """Resolve row references and independently authorize persisted filter context."""

    _FIELDS: ClassVar[dict[str, tuple[Any, str, str]]] = {
        "project_id": (Project, "project_id", "code"),
        "object_id": (ConstructionObject, "object_id", "code"),
        "location_id": (Location, "location_id", "code"),
        "section_id": (Section, "section_id", "code"),
        "system_id": (WorkSystem, "system_id", "code"),
        "work_item_id": (WorkItem, "id", "registry_code"),
        "contractor_organization_id": (Organization, "contractor_organization_id", "code"),
    }

    def __init__(self, access: AccessService | None = None) -> None:
        self.access = access or AccessService()
        self.reporting = ReportingService(self.access)

    async def resolve(
        self,
        session: AsyncSession,
        principal: Principal,
        row_sources: tuple[Any, ...],
        filters: ReportFilters,
        *,
        require_export: bool = False,
    ) -> dict[str, dict[UUID, str]]:
        # Reuse the exact reporting predicate, including location descendants,
        # delegation and contractor intersections. Never authorize via client rows.
        scope = await self.reporting._scope_ids(session, principal, filters)
        permissions = [PermissionCode.REPORT_VIEW]
        if require_export:
            permissions.append(PermissionCode.REPORT_EXPORT)
        wanted: dict[str, set[UUID]] = {field: set() for field in self._FIELDS}
        for source in row_sources:
            for row in source:
                for field in wanted:
                    value = row.get(field)
                    if isinstance(value, UUID):
                        wanted[field].add(value)
        filter_ids = {
            "project_id": filters.project_id,
            "object_id": filters.object_id,
            "location_id": filters.location_id,
            "section_id": filters.section_id,
            "system_id": filters.system_id,
            "work_item_id": filters.work_item_id,
            "contractor_organization_id": filters.contractor_id,
        }
        for field, value in filter_ids.items():
            if value is not None:
                wanted[field].add(value)
        if not self.access.has_permission(principal, PermissionCode.CONTRACTOR_DATA_VIEW):
            wanted["contractor_organization_id"].clear()

        columns = {field: getattr(WorkItem, spec[1]) for field, spec in self._FIELDS.items()}
        requested = [columns[field].in_(ids) for field, ids in wanted.items() if ids]
        authorized: dict[str, set[UUID]] = {field: set() for field in wanted}
        if requested:
            statement = select(*(column.label(field) for field, column in columns.items())).where(
                WorkItem.id.in_(select(scope.c.id)), or_(*requested)
            )
            if require_export:
                statement = statement.where(
                    self.access.work_item_filter(principal, PermissionCode.REPORT_EXPORT)
                )
            for row in (await session.execute(statement)).mappings():
                for field, ids in wanted.items():
                    if row[field] in ids:
                        authorized[field].add(row[field])

        labels: dict[str, dict[UUID, str]] = {field: {} for field in wanted}
        for field, ids in wanted.items():
            if not ids:
                continue
            model, _, code_attr = self._FIELDS[field]
            # Only requested filters may resolve without a WorkItem. Arbitrary row
            # UUIDs must have a persisted, authorized WorkItem association above.
            candidates = authorized[field].copy()
            filter_id = filter_ids[field]
            if filter_id is not None and field not in {
                "work_item_id",
                "contractor_organization_id",
            }:
                candidates.add(filter_id)
            if not candidates:
                continue
            statement = select(model.id, getattr(model, code_attr), model.name)
            context_columns: dict[str, Any] = {}
            if field == "project_id":
                context_columns = {"project_id": Project.id}
            elif field in {"object_id", "section_id"}:
                context_columns = {"project_id": model.project_id, field: model.id}
            elif field == "location_id":
                statement = statement.join(
                    ConstructionObject, ConstructionObject.id == Location.object_id
                )
                context_columns = {
                    "project_id": ConstructionObject.project_id,
                    "object_id": Location.object_id,
                    "location_id": Location.id,
                }
            elif field == "system_id":
                statement = statement.join(Section, Section.id == WorkSystem.section_id)
                context_columns = {
                    "project_id": Section.project_id,
                    "section_id": Section.id,
                    "system_id": WorkSystem.id,
                }
            statement = statement.add_columns(*context_columns.values()).where(
                model.id.in_(candidates)
            )
            for row in (await session.execute(statement)).all():
                entity_id, code, name = row[:3]
                if entity_id not in authorized[field]:
                    context = ResourceContext(**dict(zip(context_columns, row[3:], strict=True)))
                    # Check actual persisted parentage, independently of report
                    # emptiness. Client-supplied project/object are constraints,
                    # never evidence of an entity's parent or authorization.
                    if filters.project_id is not None and context.project_id != filters.project_id:
                        continue
                    if (
                        context.object_id is not None
                        and filters.object_id is not None
                        and context.object_id != filters.object_id
                    ):
                        continue
                    if not all(
                        self.access.allows(principal, permission, context)
                        for permission in permissions
                    ):
                        continue
                labels[field][entity_id] = (
                    f"{code} — {name}" if code and name else str(name or code or entity_id)
                )
        return labels

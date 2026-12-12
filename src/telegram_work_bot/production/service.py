"""Transactional shared service for M05 production WorkItems."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    AuditLog,
    ConstructionObject,
    DocumentVersion,
    Location,
    Organization,
    Project,
    Section,
    SourceDocument,
    SourceRow,
    Unit,
    WorkItem,
    WorkItemAllocation,
    WorkItemCreationLine,
    WorkItemCreationOperation,
    WorkItemReconciliationLine,
    WorkItemReconciliationOperation,
    WorkSystem,
)
from telegram_work_bot.production.schemas import (
    CreationConfirmCommand,
    CreationLineCommand,
    CreationPreviewCommand,
    ReconciliationConfirmCommand,
    ReconciliationLineCommand,
    ReconciliationPreviewCommand,
    TerminalCommand,
    WorkItemUpdateCommand,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode

MONEY_QUANTUM = Decimal("0.01")
QUANTITY_QUANTUM = Decimal("0.000001")
UNIT_PRICE_QUANTUM = Decimal("0.0001")
FINANCIAL_BLOCKERS = frozenset({"SOURCE_FINANCE_MISMATCH", "ZERO_SOURCE_COST_DIVISOR"})


class ProductionNotFoundError(LookupError):
    pass


class ProductionConflictError(RuntimeError):
    pass


def _decimal(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


def _scaled(value: Decimal | None, quantum: Decimal) -> str | None:
    return format(value.quantize(quantum), "f") if value is not None else None


def _json_value(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    return value


def _fingerprint(value: object) -> str:
    payload = json.dumps(_json_value(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _classify_reconciliation_change(old_row: SourceRow, new_row: SourceRow) -> str:
    """Reclassify old-vs-new field differences the same way imports/comparison.py does.

    ``SourceRow.change_type`` only reflects the single hop a row was compared
    against at import time; reconciliation may be asked to compare two
    non-adjacent versions, so this recomputes the classification directly
    from the two rows actually being compared, using the same field priority
    order as ``imports.comparison.compare``.
    """
    if (
        old_row.name == new_row.name
        and old_row.planned_quantity == new_row.planned_quantity
        and old_row.unit_id == new_row.unit_id
        and old_row.unit_price == new_row.unit_price
        and old_row.amount == new_row.amount
    ):
        return "UNCHANGED"
    if old_row.name != new_row.name:
        return "NAME_CHANGED"
    if old_row.planned_quantity != new_row.planned_quantity:
        return "VOLUME_CHANGED"
    if old_row.unit_id != new_row.unit_id:
        return "UNIT_CHANGED"
    if old_row.unit_price != new_row.unit_price:
        return "PRICE_CHANGED"
    return "COST_CHANGED"


def _source_assumption(row: SourceRow) -> dict[str, object]:
    return {
        "id": str(row.id),
        "version_id": str(row.document_version_id),
        "row_hash": row.row_hash,
        "name": row.name,
        "characteristic": row.characteristic,
        "unit_id": str(row.unit_id) if row.unit_id else None,
        "quantity": _scaled(row.planned_quantity, QUANTITY_QUANTUM),
        "unit_price": _scaled(row.unit_price, UNIT_PRICE_QUANTUM),
        "amount": _scaled(row.amount, MONEY_QUANTUM),
        "is_excluded": row.is_excluded,
    }


class ProductionService:
    def __init__(self) -> None:
        self.access = AccessService()

    async def _principal(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: PermissionCode,
        context: ResourceContext,
    ) -> Principal:
        fresh = await self.access.load_principal(session, actor.user_id)
        if fresh is None or not self.access.allows(fresh, permission, context):
            raise AccessDeniedError("Access denied")
        return fresh

    async def _parents(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: PermissionCode,
        project_id: UUID,
        object_id: UUID,
        *,
        lock: bool = False,
    ) -> Principal:
        context = ResourceContext(project_id=project_id, object_id=object_id)
        actor = await self._principal(session, actor, permission, context)
        statement = select(Project).where(Project.id == project_id)
        if lock:
            statement = statement.with_for_update()
        project = await session.scalar(statement)
        if project is None or project.archived_at is not None:
            raise ProductionNotFoundError("Active production context not found")
        object_statement = select(ConstructionObject).where(
            ConstructionObject.id == object_id,
            ConstructionObject.project_id == project_id,
        )
        if lock:
            object_statement = object_statement.with_for_update()
        obj = await session.scalar(object_statement)
        if obj is None or obj.archived_at is not None:
            raise ProductionNotFoundError("Active production context not found")
        return await self._principal(session, actor, permission, context)

    async def _document_version(
        self,
        session: AsyncSession,
        version_id: UUID,
        project_id: UUID,
        object_id: UUID,
        *,
        current: bool,
        lock: bool,
    ) -> tuple[SourceDocument, DocumentVersion]:
        statement = (
            select(SourceDocument, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.source_document_id == SourceDocument.id)
            .where(
                DocumentVersion.id == version_id,
                SourceDocument.project_id == project_id,
                SourceDocument.object_id == object_id,
                SourceDocument.archived_at.is_(None),
            )
        )
        if lock:
            statement = statement.with_for_update()
        result = (await session.execute(statement)).one_or_none()
        if result is None:
            raise ProductionNotFoundError("Imported source version not found")
        document, version = result
        if (
            version.status != "IMPORTED"
            or version.sealed_at is None
            or version.imported_at is None
            or (current and not version.is_current)
        ):
            raise ProductionConflictError("Source version is not a current confirmed import")
        return document, version

    async def _catalogs(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: PermissionCode,
        project_id: UUID,
        object_id: UUID,
        lines: list[CreationLineCommand],
        *,
        lock: bool,
    ) -> Principal:
        model_ids: tuple[tuple[type[Any], set[UUID]], ...] = (
            (Location, {line.location_id for line in lines}),
            (Section, {line.section_id for line in lines}),
            (WorkSystem, {line.system_id for line in lines}),
            (Unit, {line.unit_id for line in lines}),
        )
        loaded: dict[type[Any], dict[UUID, Any]] = {}
        for model, identifiers in model_ids:
            statement = select(model).where(model.id.in_(sorted(identifiers)))
            if lock:
                statement = statement.with_for_update()
            records = (await session.scalars(statement)).all()
            if len(records) != len(identifiers) or any(record.archived_at for record in records):
                raise ProductionNotFoundError("Active target catalog context not found")
            loaded[model] = {record.id: record for record in records}
        contractor_ids = {
            line.contractor_organization_id
            for line in lines
            if line.contractor_organization_id is not None
        }
        contractors: dict[UUID, Organization] = {}
        if contractor_ids:
            statement = select(Organization).where(Organization.id.in_(sorted(contractor_ids)))
            if lock:
                statement = statement.with_for_update()
            records = (await session.scalars(statement)).all()
            if len(records) != len(contractor_ids) or any(record.archived_at for record in records):
                raise ProductionNotFoundError("Active contractor not found")
            contractors = {record.id: record for record in records}
        for line in lines:
            location = cast(Location, loaded[Location][line.location_id])
            section = cast(Section, loaded[Section][line.section_id])
            system = cast(WorkSystem, loaded[WorkSystem][line.system_id])
            if (
                location.object_id != object_id
                or section.project_id != project_id
                or system.section_id != section.id
            ):
                raise ValueError("Target catalog context is inconsistent")
            if line.contractor_organization_id is not None:
                contractor = contractors[line.contractor_organization_id]
                if contractor.kind not in {"CONTRACTOR", "SUBCONTRACTOR"}:
                    raise ValueError("Target organization is not a contractor")
            context = ResourceContext(
                project_id=project_id,
                object_id=object_id,
                location_id=line.location_id,
                section_id=line.section_id,
                system_id=line.system_id,
                contractor_organization_id=line.contractor_organization_id,
            )
            actor = await self._principal(session, actor, permission, context)
        return actor

    async def contexts(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, object]:
        """List active project/object pairs authorized by ``workitem.view``."""
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        fresh = await self.access.load_principal(session, actor.user_id)
        if fresh is None or not self.access.has_permission(fresh, PermissionCode.WORKITEM_VIEW):
            raise AccessDeniedError("Access denied")
        candidates = (
            await session.execute(
                select(ConstructionObject, Project)
                .join(Project, Project.id == ConstructionObject.project_id)
                .where(
                    ConstructionObject.archived_at.is_(None),
                    Project.archived_at.is_(None),
                )
                .order_by(Project.code, Project.id, ConstructionObject.code, ConstructionObject.id)
            )
        ).all()
        visible = [
            (obj, project)
            for obj, project in candidates
            if self.access.allows(
                fresh,
                PermissionCode.WORKITEM_VIEW,
                ResourceContext(project_id=project.id, object_id=obj.id),
            )
        ]
        page = visible[offset : offset + limit]
        return {
            "items": [
                {
                    "project_id": str(project.id),
                    "project_code": project.code,
                    "project_name": project.name,
                    "object_id": str(obj.id),
                    "object_code": obj.code,
                    "object_name": obj.name,
                }
                for obj, project in page
            ],
            "offset": offset,
            "limit": limit,
            "total": len(visible),
            "has_more": offset + len(page) < len(visible),
        }

    async def references(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID,
        *,
        purpose: str,
    ) -> dict[str, object]:
        """Return finance-free catalog references under the mutation capability in use."""
        permissions = {
            "create": PermissionCode.WORKITEM_CREATE,
            "update": PermissionCode.WORKITEM_UPDATE,
        }
        permission = permissions.get(purpose)
        if permission is None:
            raise ValueError("Invalid reference purpose")
        actor = await self._parents(session, actor, permission, project_id, object_id)
        return await self._reference_payload(
            session, actor, permission, project_id=project_id, object_id=object_id
        )

    async def _reference_payload(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: PermissionCode,
        *,
        project_id: UUID,
        object_id: UUID,
    ) -> dict[str, object]:
        sections = list(
            (
                await session.scalars(
                    select(Section)
                    .where(Section.project_id == project_id, Section.archived_at.is_(None))
                    .order_by(Section.code, Section.id)
                )
            ).all()
        )
        systems = list(
            (
                await session.scalars(
                    select(WorkSystem)
                    .join(Section, Section.id == WorkSystem.section_id)
                    .where(
                        Section.project_id == project_id,
                        Section.archived_at.is_(None),
                        WorkSystem.archived_at.is_(None),
                    )
                    .order_by(WorkSystem.code, WorkSystem.id)
                )
            ).all()
        )
        locations = list(
            (
                await session.scalars(
                    select(Location)
                    .where(Location.object_id == object_id, Location.archived_at.is_(None))
                    .order_by(Location.sort_order, Location.code, Location.id)
                )
            ).all()
        )
        units = list(
            (
                await session.scalars(
                    select(Unit).where(Unit.archived_at.is_(None)).order_by(Unit.code, Unit.id)
                )
            ).all()
        )
        contractor_candidates = list(
            (
                await session.scalars(
                    select(Organization)
                    .where(
                        Organization.kind.in_(["CONTRACTOR", "SUBCONTRACTOR"]),
                        Organization.archived_at.is_(None),
                    )
                    .order_by(Organization.code, Organization.id)
                )
            ).all()
        )
        contractors = [
            organization
            for organization in contractor_candidates
            if self.access.allows(
                actor,
                permission,
                ResourceContext(
                    project_id=project_id,
                    object_id=object_id,
                    contractor_organization_id=organization.id,
                ),
            )
        ]

        def item(record: Location | Section | WorkSystem | Unit | Organization) -> dict[str, str]:
            return {"id": str(record.id), "code": record.code, "name": record.name}

        return {
            "sections": [item(section) for section in sections],
            "systems": [
                {**item(system), "section_id": str(system.section_id)} for system in systems
            ],
            "locations": [item(location) for location in locations],
            "units": [item(unit) for unit in units],
            "organizations": [item(organization) for organization in contractors],
        }

    async def _source_rows(
        self,
        session: AsyncSession,
        version_id: UUID,
        identifiers: list[UUID],
        *,
        lock: bool,
    ) -> dict[UUID, SourceRow]:
        statement = select(SourceRow).where(
            SourceRow.id.in_(sorted(identifiers)),
            SourceRow.document_version_id == version_id,
            SourceRow.is_excluded.is_(False),
        )
        if lock:
            statement = (
                statement.order_by(SourceRow.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        rows = (await session.scalars(statement)).all()
        if len(rows) != len(set(identifiers)):
            raise ProductionNotFoundError("Eligible SourceRow not found")
        return {row.id: row for row in rows}

    async def source_rows(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID,
        *,
        document_version_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        actor = await self._parents(
            session, actor, PermissionCode.WORKITEM_VIEW, project_id, object_id
        )
        version_filter = (
            DocumentVersion.id == document_version_id
            if document_version_id is not None
            else DocumentVersion.is_current.is_(True)
        )
        rows = (
            await session.execute(
                select(SourceRow, DocumentVersion, SourceDocument)
                .join(DocumentVersion, DocumentVersion.id == SourceRow.document_version_id)
                .join(SourceDocument, SourceDocument.id == DocumentVersion.source_document_id)
                .where(
                    SourceDocument.project_id == project_id,
                    SourceDocument.object_id == object_id,
                    DocumentVersion.status == "IMPORTED",
                    version_filter,
                    DocumentVersion.sealed_at.is_not(None),
                    DocumentVersion.imported_at.is_not(None),
                    SourceRow.is_excluded.is_(False),
                )
                .order_by(SourceRow.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        if document_version_id is not None and not rows:
            # Distinguish "version exists but has no rows" from "version is not a
            # sealed/imported version of this project/object" (BOLA / bad id) by
            # re-checking existence under the same project/object scope.
            exists = await session.scalar(
                select(DocumentVersion.id)
                .join(SourceDocument, SourceDocument.id == DocumentVersion.source_document_id)
                .where(
                    DocumentVersion.id == document_version_id,
                    SourceDocument.project_id == project_id,
                    SourceDocument.object_id == object_id,
                    DocumentVersion.status == "IMPORTED",
                    DocumentVersion.sealed_at.is_not(None),
                    DocumentVersion.imported_at.is_not(None),
                )
            )
            if exists is None:
                raise ProductionNotFoundError("Imported source version not found")
        source_ids = [row.id for row, _, _ in rows]
        allocated: dict[UUID, Decimal] = {}
        allocated_rows = (
            await session.execute(
                select(
                    WorkItemAllocation.source_row_id,
                    func.coalesce(func.sum(WorkItemAllocation.allocated_quantity), 0),
                )
                .where(
                    WorkItemAllocation.source_row_id.in_(source_ids),
                    WorkItemAllocation.superseded_at.is_(None),
                )
                .group_by(WorkItemAllocation.source_row_id)
            )
        ).all()
        for source_row_id, allocated_quantity in allocated_rows:
            if source_row_id is not None:
                allocated[source_row_id] = Decimal(allocated_quantity)
        finance = self.access.allows(
            actor,
            PermissionCode.FINANCE_VIEW,
            ResourceContext(project_id=project_id, object_id=object_id),
        )
        payload = []
        for row, version, document in rows:
            quantity = Decimal(allocated.get(row.id, 0))
            item: dict[str, object] = {
                "id": str(row.id),
                "document_id": str(document.id),
                "document_version_id": str(version.id),
                "external_code": row.external_code,
                "name": row.name,
                "characteristic": row.characteristic,
                "section_id": str(row.section_id) if row.section_id else None,
                "system_id": str(row.system_id) if row.system_id else None,
                "unit_id": str(row.unit_id) if row.unit_id else None,
                "source_quantity": _decimal(row.planned_quantity),
                "allocated_quantity": _decimal(quantity),
                "remaining_quantity": _decimal(row.planned_quantity - quantity),
                "change_type": row.change_type,
            }
            if finance:
                item["unit_price"] = _decimal(row.unit_price)
                item["amount"] = _decimal(row.amount)
            payload.append(item)
        return payload

    async def reconciliation_context(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID,
        old_document_version_id: UUID,
        new_document_version_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, object]:
        """Read-only diff between two sealed versions of one source document.

        Additive discovery API for the CP5 Task 5 reconciliation screen
        (OWNER-M08-01): composes an already-persisted picture of what changed
        between ``old_document_version_id`` and ``new_document_version_id`` so
        the frontend never has to match rows or compute a diff itself. Reuses
        the same version resolution and BOLA/RBAC checks as
        ``preview_reconciliation`` without altering that method or any
        reconciliation/allocation rule.
        """
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid reconciliation pagination")
        actor = await self._parents(
            session, actor, PermissionCode.WORKITEM_RECONCILE, project_id, object_id
        )
        old_doc, old_version = await self._document_version(
            session, old_document_version_id, project_id, object_id, current=False, lock=False
        )
        new_doc, new_version = await self._document_version(
            session, new_document_version_id, project_id, object_id, current=True, lock=False
        )
        if old_doc.id != new_doc.id or old_version.id == new_version.id:
            raise ValueError("Reconciliation versions must be different versions of one source")

        references = await self._reference_payload(
            session,
            actor,
            PermissionCode.WORKITEM_RECONCILE,
            project_id=project_id,
            object_id=object_id,
        )

        new_rows = list(
            (
                await session.scalars(
                    select(SourceRow)
                    .where(
                        SourceRow.document_version_id == new_version.id,
                        SourceRow.is_excluded.is_(False),
                    )
                    .order_by(SourceRow.id)
                )
            ).all()
        )

        # Resolve each new row back to its matching row in old_version (if any)
        # by walking the previous_source_row_id chain persisted at import time.
        # Adjacent versions resolve in a single hop; skipped versions take more.
        matched_old_id: dict[UUID, UUID | None] = {
            row.id: None for row in new_rows if row.previous_source_row_id is None
        }
        frontier: dict[UUID, UUID] = {
            row.id: row.previous_source_row_id
            for row in new_rows
            if row.previous_source_row_id is not None
        }
        hops = 0
        while frontier and hops < 50:
            hops += 1
            ancestor_ids = sorted(set(frontier.values()))
            ancestors = {
                record.id: record
                for record in (
                    await session.scalars(select(SourceRow).where(SourceRow.id.in_(ancestor_ids)))
                ).all()
            }
            next_frontier: dict[UUID, UUID] = {}
            for new_id, ancestor_id in frontier.items():
                ancestor = ancestors.get(ancestor_id)
                if ancestor is None:
                    matched_old_id[new_id] = None
                elif ancestor.document_version_id == old_version.id:
                    matched_old_id[new_id] = ancestor.id
                elif ancestor.previous_source_row_id is not None:
                    next_frontier[new_id] = ancestor.previous_source_row_id
                else:
                    matched_old_id[new_id] = None
            frontier = next_frontier
        for new_id in frontier:
            matched_old_id[new_id] = None

        old_row_ids = sorted({row_id for row_id in matched_old_id.values() if row_id is not None})
        old_rows_by_id: dict[UUID, SourceRow] = {}
        if old_row_ids:
            old_rows_by_id = {
                record.id: record
                for record in (
                    await session.scalars(select(SourceRow).where(SourceRow.id.in_(old_row_ids)))
                ).all()
            }

        all_old_rows = list(
            (
                await session.scalars(
                    select(SourceRow)
                    .where(
                        SourceRow.document_version_id == old_version.id,
                        SourceRow.is_excluded.is_(False),
                    )
                    .order_by(SourceRow.id)
                )
            ).all()
        )
        matched_old_ids = {row_id for row_id in matched_old_id.values() if row_id is not None}
        removed_rows = [row for row in all_old_rows if row.id not in matched_old_ids]

        relevant_old_ids = sorted(
            {row.id for row in old_rows_by_id.values()} | {row.id for row in removed_rows}
        )
        allocations: list[WorkItemAllocation] = []
        if relevant_old_ids:
            allocations = list(
                (
                    await session.scalars(
                        select(WorkItemAllocation).where(
                            WorkItemAllocation.source_row_id.in_(relevant_old_ids),
                            WorkItemAllocation.superseded_at.is_(None),
                        )
                    )
                ).all()
            )
        work_item_ids = sorted({allocation.work_item_id for allocation in allocations})
        work_items_by_id: dict[UUID, WorkItem] = {}
        if work_item_ids:
            work_items_by_id = {
                item.id: item
                for item in (
                    await session.scalars(select(WorkItem).where(WorkItem.id.in_(work_item_ids)))
                ).all()
            }
        allocations_by_old_row: dict[UUID, list[WorkItemAllocation]] = defaultdict(list)
        for allocation in allocations:
            if allocation.source_row_id is not None:
                allocations_by_old_row[allocation.source_row_id].append(allocation)

        finance = self.access.allows(
            actor,
            PermissionCode.FINANCE_VIEW,
            ResourceContext(project_id=project_id, object_id=object_id),
        )

        def row_payload(row: SourceRow) -> dict[str, object]:
            item: dict[str, object] = {
                "id": str(row.id),
                "document_version_id": str(row.document_version_id),
                "external_code": row.external_code,
                "name": row.name,
                "characteristic": row.characteristic,
                "section_id": str(row.section_id) if row.section_id else None,
                "system_id": str(row.system_id) if row.system_id else None,
                "unit_id": str(row.unit_id) if row.unit_id else None,
                "quantity": _decimal(row.planned_quantity),
                "change_type": row.change_type,
            }
            if finance:
                item["unit_price"] = _decimal(row.unit_price)
                item["amount"] = _decimal(row.amount)
            return item

        def work_items_payload(old_row_id: UUID) -> list[dict[str, object]]:
            result: list[dict[str, object]] = []
            for allocation in allocations_by_old_row.get(old_row_id, []):
                item = work_items_by_id.get(allocation.work_item_id)
                if item is None:
                    continue
                entry: dict[str, object] = {
                    "work_item_id": str(item.id),
                    "registry_code": item.registry_code,
                    "name": item.name,
                    "status": item.status,
                    "lock_version": item.lock_version,
                    "allocation_id": str(allocation.id),
                    "allocated_quantity": _decimal(allocation.allocated_quantity),
                }
                if finance:
                    entry["unit_price"] = _decimal(allocation.unit_price)
                    entry["amount"] = _decimal(allocation.amount)
                result.append(entry)
            return result

        lines: list[dict[str, object]] = []
        for row in new_rows:
            old_id = matched_old_id.get(row.id)
            old_row = old_rows_by_id.get(old_id) if old_id is not None else None
            change_type = (
                _classify_reconciliation_change(old_row, row) if old_row is not None else "NEW"
            )
            lines.append(
                {
                    "old_source_row_id": str(old_id) if old_id is not None else None,
                    "new_source_row_id": str(row.id),
                    "change_type": change_type,
                    "old_row": row_payload(old_row) if old_row is not None else None,
                    "new_row": row_payload(row),
                    "work_items": work_items_payload(old_id) if old_id is not None else [],
                }
            )
        for row in removed_rows:
            lines.append(
                {
                    "old_source_row_id": str(row.id),
                    "new_source_row_id": None,
                    "change_type": "REMOVED",
                    "old_row": row_payload(row),
                    "new_row": None,
                    "work_items": work_items_payload(row.id),
                }
            )

        existing_operation = await session.scalar(
            select(WorkItemReconciliationOperation)
            .where(
                WorkItemReconciliationOperation.project_id == project_id,
                WorkItemReconciliationOperation.object_id == object_id,
                WorkItemReconciliationOperation.old_document_version_id == old_version.id,
                WorkItemReconciliationOperation.new_document_version_id == new_version.id,
            )
            .order_by(WorkItemReconciliationOperation.created_at.desc())
            .limit(1)
        )

        total_lines = len(lines)
        page_lines = lines[offset : offset + limit]
        return {
            "project_id": str(project_id),
            "object_id": str(object_id),
            "old_document_version_id": str(old_version.id),
            "new_document_version_id": str(new_version.id),
            "old_version_number": old_version.version_number,
            "new_version_number": new_version.version_number,
            "references": references,
            "existing_reconciliation": (
                {"id": str(existing_operation.id), "status": existing_operation.status}
                if existing_operation is not None
                else None
            ),
            "lines": page_lines,
            "offset": offset,
            "limit": limit,
            "total": total_lines,
            "has_more": offset + len(page_lines) < total_lines,
        }

    async def preview_creation(
        self,
        session: AsyncSession,
        actor: Principal,
        command: CreationPreviewCommand,
    ) -> WorkItemCreationOperation:
        actor = await self._parents(
            session,
            actor,
            PermissionCode.WORKITEM_CREATE,
            command.project_id,
            command.object_id,
        )
        input_lines = list(command.lines)
        actor = await self._catalogs(
            session,
            actor,
            PermissionCode.WORKITEM_CREATE,
            command.project_id,
            command.object_id,
            input_lines,
            lock=False,
        )
        document: SourceDocument | None = None
        version: DocumentVersion | None = None
        sources: dict[UUID, SourceRow] = {}
        if command.mode == "IMPORTED":
            if command.document_version_id is None:
                raise ValueError("Imported preview requires a source version")
            document, version = await self._document_version(
                session,
                command.document_version_id,
                command.project_id,
                command.object_id,
                current=True,
                lock=False,
            )
            sources = await self._source_rows(
                session,
                version.id,
                [cast(UUID, line.source_row_id) for line in input_lines],
                lock=False,
            )
        line_payloads = [line.model_dump(mode="json") for line in input_lines]
        request_payload = {
            "project_id": str(command.project_id),
            "object_id": str(command.object_id),
            "mode": command.mode,
            "document_version_id": str(command.document_version_id)
            if command.document_version_id
            else None,
            "lines": line_payloads,
        }
        request_fingerprint = _fingerprint(request_payload)
        existing = await session.scalar(
            select(WorkItemCreationOperation).where(
                WorkItemCreationOperation.project_id == command.project_id,
                WorkItemCreationOperation.request_fingerprint == request_fingerprint,
            )
        )
        if existing is not None:
            return existing

        operation = WorkItemCreationOperation(
            id=uuid4(),
            project_id=command.project_id,
            object_id=command.object_id,
            source_document_id=document.id if document else None,
            document_version_id=version.id if version else None,
            created_by_id=actor.user_id,
            mode=command.mode,
            status="PREVIEW",
            preview_token=uuid4(),
            request_fingerprint=request_fingerprint,
            request_snapshot={"lines": line_payloads, "sources": {}, "blockers": []},
        )
        blockers: list[dict[str, object]] = []
        created_lines: list[WorkItemCreationLine] = []
        for line_order, command_line in enumerate(input_lines, start=1):
            source = sources.get(command_line.source_row_id) if command_line.source_row_id else None
            name = (
                source.name
                if source is not None and command_line.name is None
                else command_line.name
            )
            characteristic = (
                source.characteristic
                if source is not None and command_line.characteristic is None
                else command_line.characteristic
            )
            if name is None:
                raise ValueError("Production item name is required")
            if source is not None and source.unit_id != command_line.unit_id:
                blockers.append({"line": line_order, "code": "UNIT_MISMATCH"})
            intent_payload = {
                "project_id": str(command.project_id),
                "object_id": str(command.object_id),
                "source_row_id": str(command_line.source_row_id)
                if command_line.source_row_id
                else None,
                "split_ordinal": command_line.split_ordinal,
                "target": command_line.model_dump(mode="json", exclude={"source_row_id"}),
            }
            created_lines.append(
                WorkItemCreationLine(
                    operation_id=operation.id,
                    project_id=operation.project_id,
                    object_id=operation.object_id,
                    source_document_id=operation.source_document_id,
                    document_version_id=operation.document_version_id,
                    mode=operation.mode,
                    line_token=uuid4(),
                    line_order=line_order,
                    split_ordinal=command_line.split_ordinal,
                    intent_fingerprint=_fingerprint(intent_payload),
                    source_row_id=command_line.source_row_id,
                    location_id=command_line.location_id,
                    section_id=command_line.section_id,
                    system_id=command_line.system_id,
                    unit_id=command_line.unit_id,
                    contractor_organization_id=command_line.contractor_organization_id,
                    name=name,
                    characteristic=characteristic,
                    planned_start_date=command_line.planned_start_date,
                    planned_end_date=command_line.planned_end_date,
                    photo_required=command_line.photo_required,
                    quantity=command_line.quantity,
                    source_quantity=source.planned_quantity if source else None,
                    source_unit_price=source.unit_price if source else None,
                    source_amount=source.amount if source else None,
                    over_allocation=command_line.over_allocation,
                    over_allocation_reason=command_line.over_allocation_reason,
                    over_allocation_comment=command_line.over_allocation_comment,
                    similar_acknowledged=command_line.similar_acknowledged,
                )
            )
        await self._calculate_creation(session, created_lines, blockers)
        operation.request_snapshot = {
            "lines": line_payloads,
            "sources": {
                str(source_id): _source_assumption(source) for source_id, source in sources.items()
            },
            "blockers": blockers,
        }
        session.add(operation)
        await session.flush()
        session.add_all(created_lines)
        try:
            await session.flush()
        except IntegrityError as error:
            raise ProductionConflictError("Creation intent already exists") from error
        self._audit(
            session,
            actor,
            action="WORKITEM_PREVIEW_CREATED",
            entity_type="work_item_creation_operation",
            entity_id=operation.id,
            project_id=operation.project_id,
            details={"operation_id": str(operation.id), "line_count": len(created_lines)},
        )
        await session.flush()
        return operation

    async def _calculate_creation(
        self,
        session: AsyncSession,
        lines: list[WorkItemCreationLine],
        blockers: list[dict[str, object]],
    ) -> None:
        groups: dict[UUID, list[WorkItemCreationLine]] = defaultdict(list)
        for line in lines:
            if line.source_row_id is not None:
                groups[line.source_row_id].append(line)
        for source_id, source_lines in groups.items():
            existing = (
                await session.scalars(
                    select(WorkItemAllocation).where(
                        WorkItemAllocation.source_row_id == source_id,
                        WorkItemAllocation.superseded_at.is_(None),
                    )
                )
            ).all()
            existing_quantity = sum(
                (item.allocated_quantity for item in existing), start=Decimal("0")
            )
            existing_amount = sum(
                (item.amount for item in existing if item.amount is not None),
                start=Decimal("0"),
            )
            source_quantity = cast(Decimal, source_lines[0].source_quantity)
            source_price = source_lines[0].source_unit_price
            source_amount = source_lines[0].source_amount
            if source_price is not None and source_amount is not None:
                expected = (source_quantity * source_price).quantize(
                    MONEY_QUANTUM, rounding=ROUND_HALF_UP
                )
                if expected != source_amount:
                    blockers.append(
                        {"line": source_lines[0].line_order, "code": "SOURCE_FINANCE_MISMATCH"}
                    )
            if source_amount is not None and source_price is None and source_quantity == 0:
                blockers.append(
                    {"line": source_lines[0].line_order, "code": "ZERO_SOURCE_COST_DIVISOR"}
                )
            running = existing_quantity
            calculated: list[Decimal | None] = []
            for line in sorted(source_lines, key=lambda item: item.line_order):
                running += line.quantity
                line.resulting_quantity = running
                line.variance_quantity = running - source_quantity
                line.variance_percent = (
                    None
                    if source_quantity == 0
                    else ((running - source_quantity) / source_quantity * Decimal("100"))
                )
                if running > source_quantity and not line.over_allocation:
                    blockers.append({"line": line.line_order, "code": "OVER_ALLOCATION"})
                amount: Decimal | None = None
                if source_price is not None:
                    amount = (line.quantity * source_price).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                elif source_amount is not None and source_quantity != 0:
                    amount = (source_amount * line.quantity / source_quantity).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                calculated.append(amount)
            if source_amount is not None and running == source_quantity and calculated:
                previous = sum(
                    (value for value in calculated[:-1] if value is not None),
                    start=Decimal("0"),
                )
                calculated[-1] = source_amount - existing_amount - previous
            for line, amount in zip(
                sorted(source_lines, key=lambda item: item.line_order), calculated, strict=True
            ):
                line.allocated_source_amount = amount

    async def creation_operation(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        *,
        lock: bool = False,
    ) -> tuple[Principal, WorkItemCreationOperation, list[WorkItemCreationLine]]:
        statement = select(WorkItemCreationOperation).where(
            WorkItemCreationOperation.id == identifier
        )
        if lock:
            statement = statement.with_for_update()
        operation = await session.scalar(statement)
        if operation is None:
            raise ProductionNotFoundError("Creation operation not found")
        permission = PermissionCode.WORKITEM_CONFIRM if lock else PermissionCode.WORKITEM_CREATE
        context = ResourceContext(project_id=operation.project_id, object_id=operation.object_id)
        try:
            actor = await self._principal(session, actor, permission, context)
        except AccessDeniedError as error:
            raise ProductionNotFoundError("Creation operation not found") from error
        lines = list(
            (
                await session.scalars(
                    select(WorkItemCreationLine)
                    .where(WorkItemCreationLine.operation_id == operation.id)
                    .order_by(WorkItemCreationLine.line_order)
                    .with_for_update()
                    if lock
                    else select(WorkItemCreationLine)
                    .where(WorkItemCreationLine.operation_id == operation.id)
                    .order_by(WorkItemCreationLine.line_order)
                )
            ).all()
        )
        return actor, operation, lines

    async def confirm_creation(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: CreationConfirmCommand,
        idempotency_key: UUID,
    ) -> tuple[WorkItemCreationOperation, bool]:
        actor, operation, lines = await self.creation_operation(
            session, actor, identifier, lock=True
        )
        context = ResourceContext(project_id=operation.project_id, object_id=operation.object_id)
        actor = await self._principal(session, actor, PermissionCode.WORKITEM_CREATE, context)
        if tuple(line.line_token for line in lines) != command.line_tokens:
            raise ProductionConflictError("Persisted preview lines changed")
        confirmation_fingerprint = _fingerprint(
            {
                "operation_id": str(operation.id),
                "preview_token": str(command.preview_token),
                "project_id": str(operation.project_id),
                "object_id": str(operation.object_id),
                "document_version_id": str(operation.document_version_id)
                if operation.document_version_id
                else None,
                "lines": [
                    {
                        "token": str(line.line_token),
                        "order": line.line_order,
                        "intent": line.intent_fingerprint,
                        "quantity": _decimal(line.quantity),
                        "over_allocation": line.over_allocation,
                        "reason": line.over_allocation_reason,
                        "comment": line.over_allocation_comment,
                        "acknowledged": line.similar_acknowledged,
                    }
                    for line in lines
                ],
                "confirm": True,
            }
        )
        if operation.status == "CONFIRMED":
            if (
                operation.confirmation_idempotency_key != idempotency_key
                or operation.confirmation_fingerprint != confirmation_fingerprint
            ):
                raise ProductionConflictError("Creation operation is already confirmed")
            return operation, True
        if (
            operation.preview_token != command.preview_token
            or operation.lock_version != command.expected_lock_version
        ):
            raise ProductionConflictError("Stale creation preview")
        other = await session.scalar(
            select(WorkItemCreationOperation).where(
                WorkItemCreationOperation.project_id == operation.project_id,
                WorkItemCreationOperation.confirmation_idempotency_key == idempotency_key,
                WorkItemCreationOperation.id != operation.id,
            )
        )
        if other is not None:
            raise ProductionConflictError("Idempotency key already used for another operation")
        blockers = operation.request_snapshot.get("blockers", [])
        if blockers:
            raise ValueError("Creation preview contains blockers")
        input_lines = [self._creation_command(line) for line in lines]
        await self._parents(
            session,
            actor,
            PermissionCode.WORKITEM_CONFIRM,
            operation.project_id,
            operation.object_id,
            lock=True,
        )
        actor = await self._catalogs(
            session,
            actor,
            PermissionCode.WORKITEM_CONFIRM,
            operation.project_id,
            operation.object_id,
            input_lines,
            lock=True,
        )
        if operation.document_version_id is not None:
            await self._document_version(
                session,
                operation.document_version_id,
                operation.project_id,
                operation.object_id,
                current=True,
                lock=True,
            )
            current_sources = await self._source_rows(
                session,
                operation.document_version_id,
                [cast(UUID, line.source_row_id) for line in lines],
                lock=True,
            )
            stored_sources = cast(dict[str, object], operation.request_snapshot.get("sources", {}))
            for line in lines:
                source = current_sources[cast(UUID, line.source_row_id)]
                if stored_sources.get(str(source.id)) != _source_assumption(source):
                    raise ProductionConflictError("Creation preview source snapshot is stale")
        original_calculations = [
            (
                line.resulting_quantity,
                line.variance_quantity,
                line.variance_percent,
                line.allocated_source_amount,
            )
            for line in lines
        ]
        recalculated_blockers: list[dict[str, object]] = []
        await self._calculate_creation(session, lines, recalculated_blockers)
        recalculated = [
            (
                line.resulting_quantity,
                line.variance_quantity,
                line.variance_percent,
                line.allocated_source_amount,
            )
            for line in lines
        ]
        for line, values in zip(lines, original_calculations, strict=True):
            (
                line.resulting_quantity,
                line.variance_quantity,
                line.variance_percent,
                line.allocated_source_amount,
            ) = values
        if recalculated_blockers or recalculated != original_calculations:
            raise ProductionConflictError("Creation preview is stale or blocked")
        replay = False
        try:
            async with session.begin_nested():
                for line in lines:
                    item = WorkItem(
                        project_id=line.project_id,
                        object_id=line.object_id,
                        location_id=line.location_id,
                        section_id=line.section_id,
                        system_id=line.system_id,
                        unit_id=line.unit_id,
                        contractor_organization_id=line.contractor_organization_id,
                        registry_code=f"WI-{line.intent_fingerprint[:20].upper()}",
                        name=line.name,
                        characteristic=line.characteristic,
                        kind=line.mode,
                        status="DRAFT",
                        planned_start_date=line.planned_start_date,
                        planned_end_date=line.planned_end_date,
                        planned_quantity=line.quantity,
                        plan_resolution_status="PLAN_RESOLVED",
                        photo_required=line.photo_required,
                        created_by_id=actor.user_id,
                    )
                    session.add(item)
                    await session.flush()
                    allocation = WorkItemAllocation(
                        work_item_id=item.id,
                        project_id=item.project_id,
                        object_id=item.object_id,
                        source_document_id=line.source_document_id,
                        document_version_id=line.document_version_id,
                        source_row_id=line.source_row_id,
                        allocated_quantity=line.quantity,
                        unit_price=line.source_unit_price,
                        amount=line.allocated_source_amount,
                        created_by_id=actor.user_id,
                        creation_line_id=line.id,
                    )
                    session.add(allocation)
                    await session.flush()
                    line.result_work_item_id = item.id
                    line.result_allocation_id = allocation.id
                audit = self._audit(
                    session,
                    actor,
                    action="WORKITEM_CREATION_CONFIRMED",
                    entity_type="work_item_creation_operation",
                    entity_id=operation.id,
                    project_id=operation.project_id,
                    details={
                        "operation_id": str(operation.id),
                        "result_work_item_ids": [str(line.result_work_item_id) for line in lines],
                        "controlled_over_allocation_lines": [
                            line.line_order for line in lines if line.over_allocation
                        ],
                    },
                )
                await session.flush()
                now = datetime.now(UTC)
                operation.status = "CONFIRMED"
                operation.confirmation_idempotency_key = idempotency_key
                operation.confirmation_fingerprint = confirmation_fingerprint
                operation.confirmed_by_id = actor.user_id
                operation.confirmed_at = now
                operation.audit_log_id = audit.id
                operation.lock_version += 1
                await session.flush()
                items = (
                    await session.scalars(
                        select(WorkItem).where(
                            WorkItem.id.in_(
                                [cast(UUID, line.result_work_item_id) for line in lines]
                            )
                        )
                    )
                ).all()
                for item in items:
                    item.status = "ACTIVE"
                    item.lock_version += 1
                await session.flush()
                await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                await session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        except IntegrityError as error:
            raise ProductionConflictError("Concurrent creation conflict") from error
        except DBAPIError as error:
            raise ProductionConflictError("Creation integrity conflict") from error
        return operation, replay

    @staticmethod
    def _creation_command(line: WorkItemCreationLine) -> CreationLineCommand:
        return CreationLineCommand(
            source_row_id=line.source_row_id,
            split_ordinal=line.split_ordinal,
            location_id=line.location_id,
            section_id=line.section_id,
            system_id=line.system_id,
            unit_id=line.unit_id,
            contractor_organization_id=line.contractor_organization_id,
            name=line.name,
            characteristic=line.characteristic,
            planned_start_date=line.planned_start_date,
            planned_end_date=line.planned_end_date,
            photo_required=line.photo_required,
            quantity=line.quantity,
            over_allocation=line.over_allocation,
            over_allocation_reason=line.over_allocation_reason,
            over_allocation_comment=line.over_allocation_comment,
            similar_acknowledged=line.similar_acknowledged,
        )

    async def creation_payload(
        self,
        session: AsyncSession,
        actor: Principal,
        operation: WorkItemCreationOperation,
    ) -> dict[str, object]:
        context = ResourceContext(project_id=operation.project_id, object_id=operation.object_id)
        finance = self.access.allows(actor, PermissionCode.FINANCE_VIEW, context)
        lines = (
            await session.scalars(
                select(WorkItemCreationLine)
                .where(WorkItemCreationLine.operation_id == operation.id)
                .order_by(WorkItemCreationLine.line_order)
            )
        ).all()
        payload_lines = []
        for line in lines:
            value: dict[str, object] = {
                "line_token": str(line.line_token),
                "line_order": line.line_order,
                "split_ordinal": line.split_ordinal,
                "source_row_id": str(line.source_row_id) if line.source_row_id else None,
                "name": line.name,
                "quantity": _decimal(line.quantity),
                "source_quantity": _decimal(line.source_quantity),
                "resulting_quantity": _decimal(line.resulting_quantity),
                "variance_quantity": _decimal(line.variance_quantity),
                "variance_percent": _decimal(line.variance_percent),
                "over_allocation": line.over_allocation,
                "over_allocation_reason": line.over_allocation_reason,
                "over_allocation_comment": line.over_allocation_comment,
                "result_work_item_id": str(line.result_work_item_id)
                if line.result_work_item_id
                else None,
                "result_allocation_id": str(line.result_allocation_id)
                if line.result_allocation_id
                else None,
            }
            if finance:
                value["source_unit_price"] = _decimal(line.source_unit_price)
                value["source_amount"] = _decimal(line.source_amount)
                value["allocated_source_cost"] = _decimal(line.allocated_source_amount)
            payload_lines.append(value)
        stored_blockers = cast(
            list[dict[str, object]], operation.request_snapshot.get("blockers", [])
        )
        blockers = (
            stored_blockers
            if finance
            else [
                {**blocker, "code": "RESTRICTED_VALIDATION"}
                if blocker.get("code") in FINANCIAL_BLOCKERS
                else blocker
                for blocker in stored_blockers
            ]
        )
        return {
            "id": str(operation.id),
            "project_id": str(operation.project_id),
            "object_id": str(operation.object_id),
            "document_version_id": str(operation.document_version_id)
            if operation.document_version_id
            else None,
            "mode": operation.mode,
            "status": operation.status,
            "preview_token": str(operation.preview_token),
            "lock_version": operation.lock_version,
            "blockers": blockers,
            "lines": payload_lines,
        }

    async def get_creation_payload(
        self, session: AsyncSession, actor: Principal, identifier: UUID
    ) -> dict[str, object]:
        actor, operation, _ = await self.creation_operation(session, actor, identifier)
        return await self.creation_payload(session, actor, operation)

    async def work_item(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        permission: PermissionCode,
        *,
        lock: bool,
    ) -> tuple[Principal, WorkItem]:
        statement = select(WorkItem).where(WorkItem.id == identifier)
        if lock:
            statement = statement.with_for_update()
        item = await session.scalar(statement)
        if item is None:
            raise ProductionNotFoundError("WorkItem not found")
        try:
            actor = await self._principal(
                session, actor, permission, self.access.context_for_work_item(item)
            )
        except AccessDeniedError as error:
            raise ProductionNotFoundError("WorkItem not found") from error
        return actor, item

    async def work_items(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        actor = await self._parents(
            session,
            actor,
            PermissionCode.WORKITEM_VIEW,
            project_id,
            object_id,
        )
        items = tuple(
            (
                await session.scalars(
                    select(WorkItem)
                    .where(
                        WorkItem.project_id == project_id,
                        WorkItem.object_id == object_id,
                    )
                    .order_by(WorkItem.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        return await self._work_item_payloads(session, actor, items)

    async def get_work_item_payload(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
    ) -> dict[str, object]:
        actor, item = await self.work_item(
            session,
            actor,
            identifier,
            PermissionCode.WORKITEM_VIEW,
            lock=False,
        )
        return (await self._work_item_payloads(session, actor, (item,)))[0]

    async def _work_item_payloads(
        self,
        session: AsyncSession,
        actor: Principal,
        items: tuple[WorkItem, ...],
    ) -> list[dict[str, object]]:
        if not items:
            return []
        allocations = list(
            (
                await session.scalars(
                    select(WorkItemAllocation)
                    .where(WorkItemAllocation.work_item_id.in_([item.id for item in items]))
                    .order_by(
                        WorkItemAllocation.work_item_id,
                        WorkItemAllocation.valid_from,
                        WorkItemAllocation.id,
                    )
                )
            ).all()
        )
        by_item: dict[UUID, list[WorkItemAllocation]] = defaultdict(list)
        for allocation in allocations:
            by_item[allocation.work_item_id].append(allocation)
        payloads: list[dict[str, object]] = []
        for item in items:
            context = self.access.context_for_work_item(item)
            finance = self.access.allows(actor, PermissionCode.FINANCE_VIEW, context)
            allocation_payloads: list[dict[str, object]] = []
            for allocation in by_item[item.id]:
                allocation_payload: dict[str, object] = {
                    "id": str(allocation.id),
                    "source_row_id": str(allocation.source_row_id)
                    if allocation.source_row_id
                    else None,
                    "document_version_id": str(allocation.document_version_id)
                    if allocation.document_version_id
                    else None,
                    "allocated_quantity": _decimal(allocation.allocated_quantity),
                    "supersedes_allocation_id": str(allocation.supersedes_allocation_id)
                    if allocation.supersedes_allocation_id
                    else None,
                    "superseded_at": allocation.superseded_at.isoformat()
                    if allocation.superseded_at
                    else None,
                }
                if finance:
                    allocation_payload.update(
                        {
                            "unit_price": _decimal(allocation.unit_price),
                            "amount": _decimal(allocation.amount),
                        }
                    )
                allocation_payloads.append(allocation_payload)
            payloads.append(
                {
                    "id": str(item.id),
                    "registry_code": item.registry_code,
                    "name": item.name,
                    "characteristic": item.characteristic,
                    "status": item.status,
                    "lock_version": item.lock_version,
                    "project_id": str(item.project_id),
                    "object_id": str(item.object_id),
                    "location_id": str(item.location_id),
                    "section_id": str(item.section_id),
                    "system_id": str(item.system_id),
                    "unit_id": str(item.unit_id),
                    "contractor_organization_id": str(item.contractor_organization_id)
                    if item.contractor_organization_id
                    else None,
                    "planned_start_date": item.planned_start_date.isoformat()
                    if item.planned_start_date
                    else None,
                    "planned_end_date": item.planned_end_date.isoformat()
                    if item.planned_end_date
                    else None,
                    "photo_required": item.photo_required,
                    "allocations": allocation_payloads,
                }
            )
        return payloads

    async def update_work_item(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: WorkItemUpdateCommand,
    ) -> WorkItem:
        actor, item = await self.work_item(
            session, actor, identifier, PermissionCode.WORKITEM_UPDATE, lock=True
        )
        if item.status != "ACTIVE":
            raise ProductionConflictError("Only ACTIVE WorkItems can be updated")
        if item.lock_version != command.expected_lock_version:
            raise ProductionConflictError("Stale WorkItem lock_version")
        changes = command.model_dump(exclude_unset=True, exclude={"expected_lock_version"})
        start = cast(Any, changes.get("planned_start_date", item.planned_start_date))
        end = cast(Any, changes.get("planned_end_date", item.planned_end_date))
        if start and end and end < start:
            raise ValueError("planned_end_date must not precede planned_start_date")
        if "contractor_organization_id" in changes:
            candidate = CreationLineCommand(
                location_id=item.location_id,
                section_id=item.section_id,
                system_id=item.system_id,
                unit_id=item.unit_id,
                contractor_organization_id=cast(UUID | None, changes["contractor_organization_id"]),
                name=item.name,
                quantity=Decimal("1"),
            )
            actor = await self._catalogs(
                session,
                actor,
                PermissionCode.WORKITEM_UPDATE,
                item.project_id,
                item.object_id,
                [candidate],
                lock=True,
            )
        for field, value in changes.items():
            setattr(item, field, value)
        item.lock_version += 1
        self._audit(
            session,
            actor,
            action="WORKITEM_UPDATED",
            entity_type="work_item",
            entity_id=item.id,
            project_id=item.project_id,
            details={"work_item_id": str(item.id), "fields": sorted(changes)},
        )
        await session.flush()
        return item

    async def terminate_work_item(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: TerminalCommand,
        target: str,
    ) -> WorkItem:
        if target not in {"CLOSED", "CANCELLED"}:
            raise ValueError("Invalid terminal status")
        actor, item = await self.work_item(
            session, actor, identifier, PermissionCode.WORKITEM_UPDATE, lock=True
        )
        if item.lock_version != command.expected_lock_version:
            raise ProductionConflictError("Stale WorkItem lock_version")
        if target == "CLOSED" and item.status != "ACTIVE":
            raise ProductionConflictError("Only ACTIVE WorkItems can be closed")
        if target == "CANCELLED" and item.status not in {"DRAFT", "ACTIVE"}:
            raise ProductionConflictError("WorkItem cannot be cancelled from its current state")
        item.status = target
        item.archived_at = datetime.now(UTC)
        item.lock_version += 1
        self._audit(
            session,
            actor,
            action=f"WORKITEM_{target}",
            entity_type="work_item",
            entity_id=item.id,
            project_id=item.project_id,
            details={"work_item_id": str(item.id), "reason": command.reason},
        )
        await session.flush()
        return item

    async def preview_reconciliation(
        self,
        session: AsyncSession,
        actor: Principal,
        command: ReconciliationPreviewCommand,
    ) -> WorkItemReconciliationOperation:
        actor = await self._parents(
            session,
            actor,
            PermissionCode.WORKITEM_RECONCILE,
            command.project_id,
            command.object_id,
        )
        old_doc, old_version = await self._document_version(
            session,
            command.old_document_version_id,
            command.project_id,
            command.object_id,
            current=False,
            lock=False,
        )
        new_doc, new_version = await self._document_version(
            session,
            command.new_document_version_id,
            command.project_id,
            command.object_id,
            current=True,
            lock=False,
        )
        if old_doc.id != new_doc.id or old_version.id == new_version.id:
            raise ValueError("Reconciliation versions must be different versions of one source")
        request_payload = command.model_dump(mode="json")
        request_fingerprint = _fingerprint(request_payload)
        existing = await session.scalar(
            select(WorkItemReconciliationOperation).where(
                WorkItemReconciliationOperation.project_id == command.project_id,
                WorkItemReconciliationOperation.request_fingerprint == request_fingerprint,
            )
        )
        if existing is not None:
            return existing
        input_lines = list(command.lines)
        creation_targets = [
            CreationLineCommand(
                source_row_id=line.new_source_row_id,
                location_id=cast(UUID, line.location_id),
                section_id=cast(UUID, line.section_id),
                system_id=cast(UUID, line.system_id),
                unit_id=cast(UUID, line.unit_id),
                contractor_organization_id=line.contractor_organization_id,
                name=line.name,
                quantity=cast(Decimal, line.quantity),
                over_allocation=line.over_allocation,
                over_allocation_reason=line.over_allocation_reason,
                over_allocation_comment=line.over_allocation_comment,
            )
            for line in input_lines
            if line.decision == "CREATE_ADDITIONAL_WORKITEMS"
        ]
        if creation_targets:
            actor = await self._catalogs(
                session,
                actor,
                PermissionCode.WORKITEM_RECONCILE,
                command.project_id,
                command.object_id,
                creation_targets,
                lock=False,
            )
        assumptions, calculations = await self._reconciliation_state(
            session,
            project_id=command.project_id,
            object_id=command.object_id,
            old_version_id=old_version.id,
            new_version_id=new_version.id,
            commands=input_lines,
            line_orders=list(range(1, len(input_lines) + 1)),
            lock=False,
        )
        operation = WorkItemReconciliationOperation(
            project_id=command.project_id,
            object_id=command.object_id,
            source_document_id=old_doc.id,
            old_document_version_id=old_version.id,
            new_document_version_id=new_version.id,
            created_by_id=actor.user_id,
            status="PREVIEW",
            preview_token=uuid4(),
            request_fingerprint=request_fingerprint,
            request_snapshot={"lines": request_payload["lines"]},
            reason=command.reason,
        )
        session.add(operation)
        await session.flush()
        lines: list[WorkItemReconciliationLine] = []
        for order, (command_line, assumption, calculation) in enumerate(
            zip(input_lines, assumptions, calculations, strict=True), start=1
        ):
            lines.append(
                WorkItemReconciliationLine(
                    operation_id=operation.id,
                    project_id=operation.project_id,
                    object_id=operation.object_id,
                    source_document_id=operation.source_document_id,
                    old_document_version_id=operation.old_document_version_id,
                    new_document_version_id=operation.new_document_version_id,
                    line_token=uuid4(),
                    line_order=order,
                    old_source_row_id=command_line.old_source_row_id,
                    new_source_row_id=command_line.new_source_row_id,
                    work_item_id=command_line.work_item_id,
                    decision=command_line.decision,
                    old_allocation_id=command_line.old_allocation_id,
                    reason=command_line.reason,
                    over_allocation=command_line.over_allocation,
                    over_allocation_reason=command_line.over_allocation_reason,
                    over_allocation_comment=command_line.over_allocation_comment,
                    snapshot={
                        **{
                            key: value
                            for key, value in command_line.model_dump(mode="json").items()
                            if key
                            not in {
                                "over_allocation_reason",
                                "over_allocation_comment",
                            }
                        },
                        "_assumptions": assumption,
                        "_calculation": calculation,
                    },
                )
            )
        session.add_all(lines)
        await session.flush()
        self._audit(
            session,
            actor,
            action="WORKITEM_RECONCILIATION_PREVIEW_CREATED",
            entity_type="work_item_reconciliation_operation",
            entity_id=operation.id,
            project_id=operation.project_id,
            details={"operation_id": str(operation.id), "line_count": len(lines)},
        )
        await session.flush()
        return operation

    async def _validate_reconciliation_line(
        self,
        project_id: UUID,
        object_id: UUID,
        command: ReconciliationLineCommand,
        old_rows: dict[UUID, SourceRow],
        new_rows: dict[UUID, SourceRow],
        work_items: dict[UUID, WorkItem],
        allocations: dict[UUID, WorkItemAllocation],
    ) -> None:
        if command.old_source_row_id and command.old_source_row_id not in old_rows:
            raise ProductionNotFoundError("Old SourceRow not found")
        if command.new_source_row_id and command.new_source_row_id not in new_rows:
            raise ProductionNotFoundError("New SourceRow not found")
        item = None
        if command.work_item_id:
            item = work_items.get(command.work_item_id)
            if item is None or item.project_id != project_id or item.object_id != object_id:
                raise ProductionNotFoundError("Affected WorkItem not found")
        allocation = None
        if command.old_allocation_id:
            allocation = allocations.get(command.old_allocation_id)
            if (
                allocation is None
                or allocation.work_item_id != command.work_item_id
                or allocation.source_row_id != command.old_source_row_id
                or allocation.project_id != project_id
                or allocation.object_id != object_id
                or allocation.superseded_at is not None
            ):
                raise ProductionNotFoundError("Affected allocation not found")
        if command.decision == "CREATE_ADDITIONAL_WORKITEMS" and (
            command.work_item_id is not None or command.old_allocation_id is not None
        ):
            raise ValueError("Additional creation cannot claim an existing result")
        allocation_decisions = {"CREATE_ADDITIONAL_WORKITEMS", "REPLACE_ALLOCATION"}
        if command.decision not in allocation_decisions and (
            command.quantity is not None or command.over_allocation
        ):
            raise ValueError("Decision cannot carry allocation intent")
        catalog_values = (
            command.location_id,
            command.section_id,
            command.system_id,
            command.unit_id,
            command.contractor_organization_id,
            command.name,
        )
        if command.decision != "CREATE_ADDITIONAL_WORKITEMS" and any(
            value is not None for value in catalog_values
        ):
            raise ValueError("Decision cannot carry creation target fields")
        active_allocations = [
            candidate for candidate in allocations.values() if candidate.superseded_at is None
        ]
        if command.decision == "UPDATE_WORKITEM_FIELDS" and item:
            if not any(
                candidate.work_item_id == item.id
                and candidate.source_row_id == command.old_source_row_id
                for candidate in active_allocations
            ):
                raise ProductionNotFoundError("Affected WorkItem has no source provenance")
        linked_sources = {command.old_source_row_id, command.new_source_row_id} - {None}
        if command.decision == "ACKNOWLEDGE_NO_CHANGE" and item:
            if not any(
                candidate.work_item_id == item.id and candidate.source_row_id in linked_sources
                for candidate in active_allocations
            ):
                raise ProductionNotFoundError("Affected WorkItem has no source provenance")
        if command.decision in {"UPDATE_WORKITEM_FIELDS", "REPLACE_ALLOCATION"} and item:
            if item.status != "ACTIVE":
                raise ProductionConflictError("Terminal WorkItem cannot be reconciled")
        if command.decision == "CLOSE_WORKITEM" and item and item.status != "ACTIVE":
            raise ProductionConflictError("Only ACTIVE WorkItems can be closed")
        if (
            command.decision == "CANCEL_WORKITEM"
            and item
            and item.status
            not in {
                "DRAFT",
                "ACTIVE",
            }
        ):
            raise ProductionConflictError("WorkItem cannot be cancelled")

    async def _reconciliation_state(
        self,
        session: AsyncSession,
        *,
        project_id: UUID,
        object_id: UUID,
        old_version_id: UUID,
        new_version_id: UUID,
        commands: list[ReconciliationLineCommand],
        line_orders: list[int],
        lock: bool,
    ) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        old_ids = sorted(
            {command.old_source_row_id for command in commands if command.old_source_row_id}
        )
        new_ids = sorted(
            {command.new_source_row_id for command in commands if command.new_source_row_id}
        )
        old_rows = await self._source_rows(session, old_version_id, old_ids, lock=lock)
        new_rows = await self._source_rows(session, new_version_id, new_ids, lock=lock)

        item_ids = sorted({command.work_item_id for command in commands if command.work_item_id})
        source_ids = sorted(set(old_ids) | set(new_ids))
        old_allocation_ids = sorted(
            {
                command.old_allocation_id
                for command in commands
                if command.old_allocation_id is not None
            }
        )
        allocation_filters = []
        if source_ids:
            allocation_filters.append(WorkItemAllocation.source_row_id.in_(source_ids))
        if item_ids:
            allocation_filters.append(WorkItemAllocation.work_item_id.in_(item_ids))
        if old_allocation_ids:
            allocation_filters.append(WorkItemAllocation.id.in_(old_allocation_ids))
        allocations: dict[UUID, WorkItemAllocation] = {}
        if allocation_filters:
            allocation_statement = (
                select(WorkItemAllocation)
                .where(or_(*allocation_filters))
                .order_by(WorkItemAllocation.id)
            )
            if lock:
                allocation_statement = allocation_statement.with_for_update().execution_options(
                    populate_existing=True
                )
            allocations = {
                allocation.id: allocation
                for allocation in (await session.scalars(allocation_statement)).all()
            }
        item_statement = select(WorkItem).where(WorkItem.id.in_(item_ids)).order_by(WorkItem.id)
        if lock:
            item_statement = item_statement.with_for_update().execution_options(
                populate_existing=True
            )
        work_items = (
            {item.id: item for item in (await session.scalars(item_statement)).all()}
            if item_ids
            else {}
        )

        for command in commands:
            await self._validate_reconciliation_line(
                project_id,
                object_id,
                command,
                old_rows,
                new_rows,
                work_items,
                allocations,
            )
        calculations = self._calculate_reconciliation(commands, line_orders, new_rows, allocations)
        assumptions = [
            self._reconciliation_assumptions(command, old_rows, new_rows, work_items, allocations)
            for command in commands
        ]
        return assumptions, calculations

    @staticmethod
    def _reconciliation_assumptions(
        command: ReconciliationLineCommand,
        old_rows: dict[UUID, SourceRow],
        new_rows: dict[UUID, SourceRow],
        work_items: dict[UUID, WorkItem],
        allocations: dict[UUID, WorkItemAllocation],
    ) -> dict[str, object]:
        def source_value(row: SourceRow | None) -> object:
            if row is None:
                return None
            return _source_assumption(row)

        item = work_items.get(command.work_item_id) if command.work_item_id else None
        allocation = (
            allocations.get(command.old_allocation_id) if command.old_allocation_id else None
        )
        old_source = (
            old_rows.get(command.old_source_row_id)
            if command.old_source_row_id is not None
            else None
        )
        new_source = (
            new_rows.get(command.new_source_row_id)
            if command.new_source_row_id is not None
            else None
        )
        return {
            "old_source": source_value(old_source),
            "new_source": source_value(new_source),
            "work_item": None
            if item is None
            else {
                "id": str(item.id),
                "project_id": str(item.project_id),
                "object_id": str(item.object_id),
                "status": item.status,
                "lock_version": item.lock_version,
            },
            "old_allocation": None
            if allocation is None
            else {
                "id": str(allocation.id),
                "work_item_id": str(allocation.work_item_id),
                "source_row_id": str(allocation.source_row_id),
                "quantity": _scaled(allocation.allocated_quantity, QUANTITY_QUANTUM),
                "superseded_at": allocation.superseded_at.isoformat()
                if allocation.superseded_at
                else None,
                "lock_version": allocation.lock_version,
            },
        }

    @staticmethod
    def _calculate_reconciliation(
        commands: list[ReconciliationLineCommand],
        line_orders: list[int],
        new_rows: dict[UUID, SourceRow],
        allocations: dict[UUID, WorkItemAllocation],
    ) -> list[dict[str, object]]:
        calculations: list[dict[str, object]] = [{} for _ in commands]
        groups: dict[UUID, list[tuple[int, int, ReconciliationLineCommand]]] = defaultdict(list)
        for index, (line_order, command) in enumerate(zip(line_orders, commands, strict=True)):
            if command.decision in {"CREATE_ADDITIONAL_WORKITEMS", "REPLACE_ALLOCATION"}:
                groups[cast(UUID, command.new_source_row_id)].append((line_order, index, command))
        for source_id, entries in groups.items():
            source = new_rows[source_id]
            if source.unit_price is not None and source.amount is not None:
                expected = (source.planned_quantity * source.unit_price).quantize(
                    MONEY_QUANTUM, rounding=ROUND_HALF_UP
                )
                if expected != source.amount:
                    raise ProductionConflictError("Source financial snapshot is inconsistent")
            effective = [
                allocation
                for allocation in allocations.values()
                if allocation.source_row_id == source_id and allocation.superseded_at is None
            ]
            running = sum((allocation.allocated_quantity for allocation in effective), Decimal("0"))
            existing_amount = sum(
                (allocation.amount for allocation in effective if allocation.amount is not None),
                Decimal("0"),
            )
            calculated_amounts: list[Decimal | None] = []
            ordered = sorted(entries, key=lambda value: value[0])
            for _, index, command in ordered:
                quantity = cast(Decimal, command.quantity)
                running += quantity
                variance = running - source.planned_quantity
                over_allocated = running > source.planned_quantity
                if over_allocated and not command.over_allocation:
                    raise ProductionConflictError("Controlled over-allocation approval is required")
                amount: Decimal | None = None
                if source.unit_price is not None:
                    amount = (quantity * source.unit_price).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                elif source.amount is not None:
                    if source.planned_quantity == 0:
                        raise ProductionConflictError("Source cost has zero quantity divisor")
                    amount = (source.amount * quantity / source.planned_quantity).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                calculated_amounts.append(amount)
                calculations[index] = {
                    "source_quantity": _scaled(source.planned_quantity, QUANTITY_QUANTUM),
                    "requested_quantity": _scaled(quantity, QUANTITY_QUANTUM),
                    "resulting_quantity": _scaled(running, QUANTITY_QUANTUM),
                    "variance_quantity": _scaled(variance, QUANTITY_QUANTUM),
                    "variance_percent": None
                    if source.planned_quantity == 0
                    else _decimal(variance / source.planned_quantity * Decimal("100")),
                    "is_over_allocated": over_allocated,
                    "source_unit_price": _scaled(source.unit_price, UNIT_PRICE_QUANTUM),
                    "source_amount": _scaled(source.amount, MONEY_QUANTUM),
                    "allocated_source_amount": _scaled(amount, MONEY_QUANTUM),
                }
            if source.amount is not None and running == source.planned_quantity and ordered:
                prior = sum(
                    (amount for amount in calculated_amounts[:-1] if amount is not None),
                    Decimal("0"),
                )
                remainder = source.amount - existing_amount - prior
                _, last_index, _ = ordered[-1]
                calculations[last_index]["allocated_source_amount"] = _scaled(
                    remainder, MONEY_QUANTUM
                )
        return calculations

    @staticmethod
    def _reconciliation_command(line: WorkItemReconciliationLine) -> ReconciliationLineCommand:
        payload = {
            key: value
            for key, value in line.snapshot.items()
            if key in ReconciliationLineCommand.model_fields
        }
        payload.update(
            {
                "over_allocation": line.over_allocation,
                "over_allocation_reason": line.over_allocation_reason,
                "over_allocation_comment": line.over_allocation_comment,
            }
        )
        return ReconciliationLineCommand.model_validate(payload)

    async def reconciliation_operation(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        *,
        lock: bool,
    ) -> tuple[Principal, WorkItemReconciliationOperation, list[WorkItemReconciliationLine]]:
        statement = select(WorkItemReconciliationOperation).where(
            WorkItemReconciliationOperation.id == identifier
        )
        if lock:
            statement = statement.with_for_update()
        operation = await session.scalar(statement)
        if operation is None:
            raise ProductionNotFoundError("Reconciliation not found")
        context = ResourceContext(project_id=operation.project_id, object_id=operation.object_id)
        try:
            actor = await self._principal(
                session, actor, PermissionCode.WORKITEM_RECONCILE, context
            )
        except AccessDeniedError as error:
            raise ProductionNotFoundError("Reconciliation not found") from error
        line_statement = (
            select(WorkItemReconciliationLine)
            .where(WorkItemReconciliationLine.operation_id == operation.id)
            .order_by(WorkItemReconciliationLine.line_order)
        )
        if lock:
            line_statement = line_statement.with_for_update()
        lines = list((await session.scalars(line_statement)).all())
        return actor, operation, lines

    async def confirm_reconciliation(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
        command: ReconciliationConfirmCommand,
        idempotency_key: UUID,
    ) -> tuple[WorkItemReconciliationOperation, bool]:
        actor, operation, lines = await self.reconciliation_operation(
            session, actor, identifier, lock=True
        )
        fingerprint = _fingerprint(
            {
                "operation_id": str(operation.id),
                "preview_token": str(command.preview_token),
                "line_tokens": [str(value) for value in command.line_tokens],
                "confirm": True,
            }
        )
        if operation.status == "CONFIRMED":
            if (
                operation.confirmation_idempotency_key != idempotency_key
                or operation.confirmation_fingerprint != fingerprint
            ):
                raise ProductionConflictError("Reconciliation is already confirmed")
            return operation, True
        if (
            operation.preview_token != command.preview_token
            or operation.lock_version != command.expected_lock_version
            or tuple(line.line_token for line in lines) != command.line_tokens
        ):
            raise ProductionConflictError("Stale reconciliation preview")
        await self._parents(
            session,
            actor,
            PermissionCode.WORKITEM_RECONCILE,
            operation.project_id,
            operation.object_id,
            lock=True,
        )
        await self._document_version(
            session,
            operation.old_document_version_id,
            operation.project_id,
            operation.object_id,
            current=False,
            lock=True,
        )
        await self._document_version(
            session,
            operation.new_document_version_id,
            operation.project_id,
            operation.object_id,
            current=True,
            lock=True,
        )
        commands = [self._reconciliation_command(line) for line in lines]
        try:
            assumptions, calculations = await self._reconciliation_state(
                session,
                project_id=operation.project_id,
                object_id=operation.object_id,
                old_version_id=operation.old_document_version_id,
                new_version_id=operation.new_document_version_id,
                commands=commands,
                line_orders=[line.line_order for line in lines],
                lock=True,
            )
        except ProductionConflictError as error:
            raise ProductionConflictError("Reconciliation preview assumptions are stale") from error
        for line, assumption, calculation in zip(lines, assumptions, calculations, strict=True):
            if (
                line.snapshot.get("_assumptions") != assumption
                or line.snapshot.get("_calculation") != calculation
            ):
                raise ProductionConflictError("Reconciliation preview assumptions are stale")
        creation_targets = [
            CreationLineCommand(
                source_row_id=command_line.new_source_row_id,
                location_id=cast(UUID, command_line.location_id),
                section_id=cast(UUID, command_line.section_id),
                system_id=cast(UUID, command_line.system_id),
                unit_id=cast(UUID, command_line.unit_id),
                contractor_organization_id=command_line.contractor_organization_id,
                name=command_line.name,
                quantity=cast(Decimal, command_line.quantity),
                over_allocation=command_line.over_allocation,
                over_allocation_reason=command_line.over_allocation_reason,
                over_allocation_comment=command_line.over_allocation_comment,
            )
            for command_line in commands
            if command_line.decision == "CREATE_ADDITIONAL_WORKITEMS"
        ]
        if creation_targets:
            actor = await self._catalogs(
                session,
                actor,
                PermissionCode.WORKITEM_CREATE,
                operation.project_id,
                operation.object_id,
                creation_targets,
                lock=True,
            )
        try:
            async with session.begin_nested():
                for line, effect in zip(lines, commands, strict=True):
                    actor = await self._apply_reconciliation(session, actor, line, effect)
                audit = self._audit(
                    session,
                    actor,
                    action="WORKITEM_RECONCILIATION_CONFIRMED",
                    entity_type="work_item_reconciliation_operation",
                    entity_id=operation.id,
                    project_id=operation.project_id,
                    details={
                        "operation_id": str(operation.id),
                        "decisions": [line.decision for line in lines],
                        "work_item_ids": [
                            str(line.work_item_id) for line in lines if line.work_item_id
                        ],
                    },
                )
                await session.flush()
                operation.status = "CONFIRMED"
                operation.confirmation_idempotency_key = idempotency_key
                operation.confirmation_fingerprint = fingerprint
                operation.confirmed_by_id = actor.user_id
                operation.confirmed_at = datetime.now(UTC)
                operation.audit_log_id = audit.id
                operation.lock_version += 1
                await session.flush()
                for line in lines:
                    if line.decision == "CREATE_ADDITIONAL_WORKITEMS" and line.work_item_id:
                        item = await session.get(WorkItem, line.work_item_id)
                        if item is not None:
                            item.status = "ACTIVE"
                            item.lock_version += 1
                await session.flush()
                await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                await session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        except (IntegrityError, DBAPIError) as error:
            raise ProductionConflictError("Reconciliation integrity conflict") from error
        return operation, False

    async def _apply_reconciliation(
        self,
        session: AsyncSession,
        actor: Principal,
        line: WorkItemReconciliationLine,
        command: ReconciliationLineCommand,
    ) -> Principal:
        context = ResourceContext(project_id=line.project_id, object_id=line.object_id)
        if line.decision == "ACKNOWLEDGE_NO_CHANGE":
            return actor
        if line.decision in {"UPDATE_WORKITEM_FIELDS", "CLOSE_WORKITEM", "CANCEL_WORKITEM"}:
            actor = await self._principal(session, actor, PermissionCode.WORKITEM_UPDATE, context)
        if line.decision in {"CREATE_ADDITIONAL_WORKITEMS", "REPLACE_ALLOCATION"}:
            actor = await self._principal(session, actor, PermissionCode.WORKITEM_CONFIRM, context)
        if line.decision == "CREATE_ADDITIONAL_WORKITEMS":
            actor = await self._principal(session, actor, PermissionCode.WORKITEM_CREATE, context)
            source = cast(SourceRow, await session.get(SourceRow, line.new_source_row_id))
            item = WorkItem(
                project_id=line.project_id,
                object_id=line.object_id,
                location_id=cast(UUID, command.location_id),
                section_id=cast(UUID, command.section_id),
                system_id=cast(UUID, command.system_id),
                unit_id=cast(UUID, command.unit_id),
                contractor_organization_id=command.contractor_organization_id,
                registry_code=f"WI-R-{line.id.hex[:18].upper()}",
                name=command.name or source.name,
                characteristic=source.characteristic,
                kind="IMPORTED",
                status="DRAFT",
                planned_quantity=cast(Decimal, command.quantity),
                plan_resolution_status="PLAN_RESOLVED",
                created_by_id=actor.user_id,
            )
            session.add(item)
            await session.flush()
            allocation = await self._replacement_allocation(
                session, actor, line, command, item, source, None
            )
            line.work_item_id = item.id
            line.new_allocation_id = allocation.id
        elif line.decision == "UPDATE_WORKITEM_FIELDS":
            item = cast(WorkItem, await session.get(WorkItem, line.work_item_id))
            if item.status != "ACTIVE":
                raise ProductionConflictError("Terminal WorkItem cannot be updated")
            source = cast(SourceRow, await session.get(SourceRow, line.new_source_row_id))
            item.name = source.name
            item.characteristic = source.characteristic
            item.lock_version += 1
        elif line.decision in {"CLOSE_WORKITEM", "CANCEL_WORKITEM"}:
            item = cast(WorkItem, await session.get(WorkItem, line.work_item_id))
            target = "CLOSED" if line.decision == "CLOSE_WORKITEM" else "CANCELLED"
            if target == "CLOSED" and item.status != "ACTIVE":
                raise ProductionConflictError("Only ACTIVE WorkItems can be closed")
            if target == "CANCELLED" and item.status not in {"DRAFT", "ACTIVE"}:
                raise ProductionConflictError("WorkItem cannot be cancelled")
            item.status = target
            item.archived_at = datetime.now(UTC)
            item.lock_version += 1
        elif line.decision == "REPLACE_ALLOCATION":
            item = cast(WorkItem, await session.get(WorkItem, line.work_item_id))
            if item.status != "ACTIVE":
                raise ProductionConflictError("Terminal WorkItem cannot replace allocation")
            source = cast(SourceRow, await session.get(SourceRow, line.new_source_row_id))
            old = cast(
                WorkItemAllocation,
                await session.get(WorkItemAllocation, line.old_allocation_id),
            )
            old.superseded_at = datetime.now(UTC)
            allocation = await self._replacement_allocation(
                session, actor, line, command, item, source, old
            )
            line.new_allocation_id = allocation.id
        return actor

    async def _replacement_allocation(
        self,
        session: AsyncSession,
        actor: Principal,
        line: WorkItemReconciliationLine,
        command: ReconciliationLineCommand,
        item: WorkItem,
        source: SourceRow,
        old: WorkItemAllocation | None,
    ) -> WorkItemAllocation:
        quantity = cast(Decimal, command.quantity)
        calculation = cast(dict[str, object], line.snapshot["_calculation"])
        amount_value = calculation.get("allocated_source_amount")
        amount = Decimal(cast(str, amount_value)) if amount_value is not None else None
        document_version = cast(
            DocumentVersion, await session.get(DocumentVersion, source.document_version_id)
        )
        allocation = WorkItemAllocation(
            work_item_id=item.id,
            project_id=item.project_id,
            object_id=item.object_id,
            source_document_id=document_version.source_document_id,
            document_version_id=source.document_version_id,
            source_row_id=source.id,
            supersedes_allocation_id=old.id if old else None,
            allocated_quantity=quantity,
            unit_price=source.unit_price,
            amount=amount,
            created_by_id=actor.user_id,
            reconciliation_line_id=line.id,
        )
        session.add(allocation)
        await session.flush()
        return allocation

    async def reconciliation_payload(
        self,
        session: AsyncSession,
        actor: Principal,
        identifier: UUID,
    ) -> dict[str, object]:
        actor, operation, lines = await self.reconciliation_operation(
            session, actor, identifier, lock=False
        )
        finance = self.access.allows(
            actor,
            PermissionCode.FINANCE_VIEW,
            ResourceContext(project_id=operation.project_id, object_id=operation.object_id),
        )
        payload_lines = []
        for line in lines:
            calculation = cast(dict[str, object], line.snapshot.get("_calculation", {}))
            item: dict[str, object] = {
                "line_token": str(line.line_token),
                "line_order": line.line_order,
                "old_source_row_id": str(line.old_source_row_id)
                if line.old_source_row_id
                else None,
                "new_source_row_id": str(line.new_source_row_id)
                if line.new_source_row_id
                else None,
                "work_item_id": str(line.work_item_id) if line.work_item_id else None,
                "decision": line.decision,
                "old_allocation_id": str(line.old_allocation_id)
                if line.old_allocation_id
                else None,
                "new_allocation_id": str(line.new_allocation_id)
                if line.new_allocation_id
                else None,
                "reason": line.reason,
                "source_quantity": calculation.get("source_quantity"),
                "requested_quantity": calculation.get("requested_quantity"),
                "resulting_quantity": calculation.get("resulting_quantity"),
                "variance_quantity": calculation.get("variance_quantity"),
                "variance_percent": calculation.get("variance_percent"),
                "is_over_allocated": calculation.get("is_over_allocated"),
            }
            if finance:
                item["allocated_source_cost"] = calculation.get("allocated_source_amount")
                for prefix, source_id in (
                    ("old", line.old_source_row_id),
                    ("new", line.new_source_row_id),
                ):
                    source = await session.get(SourceRow, source_id) if source_id else None
                    if source:
                        item[f"{prefix}_unit_price"] = _decimal(source.unit_price)
                        item[f"{prefix}_amount"] = _decimal(source.amount)
            payload_lines.append(item)
        return {
            "id": str(operation.id),
            "status": operation.status,
            "project_id": str(operation.project_id),
            "object_id": str(operation.object_id),
            "old_document_version_id": str(operation.old_document_version_id),
            "new_document_version_id": str(operation.new_document_version_id),
            "preview_token": str(operation.preview_token),
            "lock_version": operation.lock_version,
            "lines": payload_lines,
        }

    @staticmethod
    def _audit(
        session: AsyncSession,
        actor: Principal,
        *,
        action: str,
        entity_type: str,
        entity_id: UUID,
        project_id: UUID,
        details: dict[str, object],
    ) -> AuditLog:
        # Deliberately no price, cost, amount, financial variance or mismatch value.
        forbidden = {"price", "cost", "amount", "financial", "unit_price"}
        if any(any(word in key.casefold() for word in forbidden) for key in details):
            raise ValueError("Financial values are forbidden in generic production audit")
        return AuditService.record(
            session,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_user_id=actor.user_id,
            project_id=project_id,
            details=details,
        )

"""Bounded read projections of authorized Materials facts for Web Admin."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    DateTime,
    RowMapping,
    Select,
    String,
    and_,
    case,
    cast,
    exists,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from telegram_work_bot.db.models import (
    ConstructionObject,
    InspectionRecord,
    Location,
    Material,
    MaterialEvent,
    MaterialGrant,
    MaterialIntake,
    MaterialLot,
    MaterialLotPurpose,
    MaterialOrder,
    MaterialPlannedLine,
    MaterialPlanningEvent,
    MaterialReceipt,
    MaterialReceiptLine,
    MaterialsChat,
    MaterialShipment,
    MaterialShipmentLine,
    MaterialSlice,
    MaterialsTelegramAction,
    MaterialsTelegramEvidence,
    Notification,
    OcrDocument,
    Organization,
    Project,
    ReceiptDraftVersion,
    Unit,
    WarehouseRecord,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.inspection import MaterialInspection
from telegram_work_bot.materials.planning import DeliveryPlanning
from telegram_work_bot.materials.purpose import INSTALLATION_PURPOSES, purpose_status
from telegram_work_bot.security.access import AccessDeniedError, Principal

PERMISSIONS = {
    "deliveries": MaterialPermission.VIEW,
    "supply": MaterialPermission.VIEW,
    "receipts": MaterialPermission.VIEW,
    "stock": MaterialPermission.VIEW,
    "balances": MaterialPermission.VIEW,
    "inspection": MaterialPermission.VIEW,
    "custody": MaterialPermission.VIEW,
    "documents": MaterialPermission.DOCUMENT_VIEW,
    "evidence": MaterialPermission.CHAT_MANAGE,
    "bindings": MaterialPermission.CHAT_MANAGE,
    "notices": MaterialPermission.CHAT_MANAGE,
}


async def principal_for(
    session: AsyncSession, actor: UUID, scope: MaterialScope, permission: MaterialPermission
) -> Principal:
    access = MaterialAccess()
    await access.lock_scope(session, scope.project_id, scope.object_id)
    await access.lock_principals(session, actor)
    principal = await access.principal(session, actor)
    await access.require(session, principal, permission, scope)
    return principal


async def available_scopes(session: AsyncSession, principal: Principal) -> list[dict[str, object]]:
    access = MaterialAccess()
    direct_ids = [
        grant.assignment_id for grant in principal.grants if grant.delegated_from_user_id is None
    ]
    rows = (
        await session.execute(
            select(MaterialGrant, Project.name, ConstructionObject.name, Location.name)
            .join(Project, Project.id == MaterialGrant.project_id)
            .join(ConstructionObject, ConstructionObject.id == MaterialGrant.object_id)
            .outerjoin(Location, Location.id == MaterialGrant.location_id)
            .where(
                MaterialGrant.assignment_id.in_(direct_ids),
                MaterialGrant.revoked_at.is_(None),
                MaterialGrant.permission_code.in_(
                    {*PERMISSIONS.values(), MaterialPermission.DOCUMENT_UPLOAD}
                ),
                Project.archived_at.is_(None),
                ConstructionObject.archived_at.is_(None),
            )
            .order_by(Project.name, ConstructionObject.name, MaterialGrant.id)
            .limit(500)
        )
    ).all()
    result: dict[MaterialScope, dict[str, object]] = {}
    for grant, project_name, object_name, location in rows:
        scope = MaterialScope.from_grant(grant)
        if grant.assignment_id not in access.assignments(
            principal, scope, MaterialPermission(grant.permission_code)
        ):
            continue
        result.setdefault(
            scope,
            {
                "project_id": scope.project_id,
                "object_id": scope.object_id,
                "location_id": scope.location_id,
                "section_id": scope.section_id,
                "system_id": scope.system_id,
                "contractor_id": scope.contractor_organization_id,
                "label": " / ".join(part for part in (project_name, object_name, location) if part),
            },
        )
    return list(result.values())


def narrow_statements(
    query: Select[Any], scope: MaterialScope, row: Any, *, storage: bool = False
) -> Select[Any]:
    for column, value in (
        ("storage_location_id" if storage else "location_id", scope.location_id),
        ("section_id", scope.section_id),
        ("system_id", scope.system_id),
        ("contractor_organization_id", scope.contractor_organization_id),
    ):
        if value is not None:
            query = query.where(getattr(row, column) == value)
    return query


def visible_portions(query: Select[Any], scope: MaterialScope) -> Select[Any]:
    query = narrow_statements(query, scope, MaterialSlice, storage=True)
    if scope.location_id is not None:
        query = query.where(
            or_(MaterialSlice.location_id.is_(None), MaterialSlice.location_id == scope.location_id)
        )
    return query


def shipments(scope: MaterialScope, *, include_state: bool = False) -> Select[Any]:
    last = (
        select(MaterialPlanningEvent.shipment_id, MaterialPlanningEvent.payload)
        .where(
            MaterialPlanningEvent.project_id == scope.project_id,
            MaterialPlanningEvent.object_id == scope.object_id,
            MaterialPlanningEvent.shipment_id.is_not(None),
        )
        .distinct(MaterialPlanningEvent.shipment_id)
        .order_by(
            MaterialPlanningEvent.shipment_id, MaterialPlanningEvent.version.desc().nulls_last()
        )
        .subquery()
    )
    plan = MaterialPlannedLine
    placements = [
        getattr(plan, name).is_distinct_from(value)
        for name, value in (
            ("location_id", scope.location_id),
            ("section_id", scope.section_id),
            ("system_id", scope.system_id),
            ("contractor_organization_id", scope.contractor_organization_id),
        )
        if value is not None
    ]
    state = last.c.payload
    policy = (
        select(func.max(MaterialPlanningEvent.policy_version))
        .where(
            MaterialPlanningEvent.project_id == scope.project_id,
            MaterialPlanningEvent.object_id == scope.object_id,
            MaterialPlanningEvent.kind == "policy",
        )
        .scalar_subquery()
    )
    current_readiness = state["readiness"]["policy_version"].as_integer() == policy
    query = (
        select(
            MaterialShipment.id,
            MaterialShipment.created_at,
            state["status"].as_string().label("status"),
            state["start"].as_string().label("start"),
            state["end"].as_string().label("end"),
            state["version"].as_integer().label("version"),
            case((current_readiness, state["readiness"]["ready"].as_boolean())).label("ready"),
            case((current_readiness, state["readiness"]["reasons"])).label("restrictions"),
            state["logistics"]["permit_approved"].as_boolean().label("permit"),
            state["logistics"]["authorization_approved"].as_boolean().label("authorization"),
            state["logistics"]["receiving_user_id"].as_string().label("receiving_user"),
            state["logistics"]["delivery_user_id"].as_string().label("delivery_user"),
            state["logistics"]["vehicle_type"].as_string().label("vehicle"),
            state["actual"]["arrived"].as_string().label("arrived"),
            state["actual"]["unloading_started"].as_string().label("unloading_started"),
            state["actual"]["unloading_completed"].as_string().label("unloading_completed"),
        )
        .join(last, last.c.shipment_id == MaterialShipment.id)
        .where(
            MaterialShipment.project_id == scope.project_id,
            MaterialShipment.object_id == scope.object_id,
        )
    )
    if include_state:
        query = query.add_columns(state.label("shipment_state"))
    if placements:
        query = query.where(
            exists().where(plan.shipment_id == MaterialShipment.id),
            ~exists().where(plan.shipment_id == MaterialShipment.id, or_(*placements)),
        )
    if scope.location_id is not None:
        storage = state["logistics"]["storage_location_id"].as_string()
        query = query.where(or_(storage.is_(None), storage == str(scope.location_id)))
    return query


def supply(scope: MaterialScope) -> Select[Any]:
    line = MaterialShipmentLine
    actual = (
        select(func.coalesce(func.sum(MaterialReceiptLine.quantity), 0))
        .join(MaterialReceipt, MaterialReceipt.id == MaterialReceiptLine.receipt_id)
        .where(
            MaterialReceiptLine.shipment_line_id == line.id,
            MaterialReceipt.stock_accepted.is_(True),
        )
        .correlate(line)
        .scalar_subquery()
    )
    visible = shipments(scope).subquery()
    return (
        select(
            line.id,
            line.shipment_id,
            visible.c.created_at,
            visible.c.status,
            Material.identity_key.label("material"),
            Unit.symbol.label("unit"),
            Unit.id.label("unit_id"),
            MaterialOrder.reference.label("order_reference"),
            Organization.name.label("supplier"),
            line.quantity.label("planned"),
            actual.label("actual"),
            func.greatest(line.quantity - actual, Decimal(0)).label("outstanding"),
        )
        .join(visible, visible.c.id == line.shipment_id)
        .join(MaterialOrder, MaterialOrder.id == line.order_id)
        .join(Organization, Organization.id == MaterialOrder.supplier_id)
        .join(Material, Material.id == line.material_id)
        .join(Unit, Unit.id == Material.base_unit_id)
    )


async def supply_totals(
    session: AsyncSession, actor: UUID, scope: MaterialScope
) -> list[dict[str, object]]:
    principal = await principal_for(session, actor, scope, MaterialPermission.VIEW)
    if principal.is_contractor:
        raise AccessDeniedError("Access denied")
    facts = supply(scope).subquery()
    rows = await session.execute(
        select(
            facts.c.unit,
            func.sum(facts.c.planned).label("planned"),
            func.sum(facts.c.actual).label("actual"),
            func.sum(facts.c.outstanding).label("outstanding"),
        )
        .where(facts.c.status != "cancelled")
        .group_by(facts.c.unit, facts.c.unit_id)
        .order_by(facts.c.unit, facts.c.unit_id)
    )
    return [decimal_strings(dict(row._mapping)) for row in rows]


def receipts(scope: MaterialScope) -> Select[Any]:
    if any((scope.contractor_organization_id, scope.section_id, scope.system_id)):
        raise AccessDeniedError("Access denied")
    latest = (
        select(
            ReceiptDraftVersion.intake_id, ReceiptDraftVersion.payload, ReceiptDraftVersion.version
        )
        .where(ReceiptDraftVersion.object_id == scope.object_id)
        .distinct(ReceiptDraftVersion.intake_id)
        .order_by(ReceiptDraftVersion.intake_id, ReceiptDraftVersion.version.desc())
        .subquery()
    )
    query = (
        select(
            MaterialIntake.id,
            MaterialIntake.counted_at.label("created_at"),
            MaterialIntake.shipment_id,
            MaterialReceipt.id.label("receipt_id"),
            latest.c.version,
            latest.c.payload["missing_documents"].as_boolean().label("missing_documents"),
        )
        .join(latest, latest.c.intake_id == MaterialIntake.id)
        .outerjoin(MaterialReceipt, MaterialReceipt.intake_id == MaterialIntake.id)
        .where(
            MaterialIntake.project_id == scope.project_id,
            MaterialIntake.object_id == scope.object_id,
        )
    )
    if scope.location_id:
        permitted_shipments = shipments(scope).with_only_columns(MaterialShipment.id)
        query = query.where(
            latest.c.payload["receiving_location_id"].as_string() == str(scope.location_id),
            or_(
                MaterialIntake.shipment_id.is_(None),
                MaterialIntake.shipment_id.in_(permitted_shipments),
            ),
        )
    return query


def stock(scope: MaterialScope) -> Select[Any]:
    item = MaterialSlice
    location = Location.__table__.alias("actual_place")
    query = (
        select(
            item.id,
            item.created_at,
            item.lot_id,
            Material.identity_key.label("material"),
            Material.id.label("material_id"),
            item.storage_location_id,
            location.c.name.label("storage"),
            item.location_id.label("intended_location_id"),
            item.section_id,
            item.system_id,
            MaterialLot.owner_organization_id,
            item.contractor_organization_id,
            item.quantity,
            Unit.symbol.label("unit"),
            Unit.id.label("unit_id"),
            item.custody,
            item.inspection,
            func.coalesce(MaterialLotPurpose.purpose == "tool", False).label("tool"),
            purpose_status().label("purpose"),
            MaterialLot.batch_original.label("batch"),
            MaterialLot.serial_original.label("serial"),
            item,
        )
        .join(MaterialLot, MaterialLot.id == item.lot_id)
        .join(Material, Material.id == MaterialLot.material_id)
        .outerjoin(MaterialLotPurpose, MaterialLotPurpose.lot_id == MaterialLot.id)
        .join(Unit, Unit.id == Material.base_unit_id)
        .join(location, location.c.id == item.storage_location_id)
        .where(
            item.project_id == scope.project_id,
            item.object_id == scope.object_id,
            ~exists().where(MaterialEvent.source_slice_id == item.id),
        )
    )
    return visible_portions(query, scope)


def balances(scope: MaterialScope) -> Select[Any]:
    visible = stock(scope).subquery()
    return (
        select(
            func.min(cast(visible.c.id, String)).label("id"),
            func.min(visible.c.created_at).label("created_at"),
            visible.c.material,
            visible.c.unit,
            visible.c.storage,
            visible.c.storage_location_id,
            visible.c.owner_organization_id,
            visible.c.contractor_organization_id,
            visible.c.custody,
            visible.c.inspection,
            func.sum(visible.c.quantity).label("quantity"),
        )
        .where(visible.c.custody == "ON_SITE")
        .group_by(
            visible.c.material,
            visible.c.material_id,
            visible.c.unit,
            visible.c.unit_id,
            visible.c.storage,
            visible.c.storage_location_id,
            visible.c.owner_organization_id,
            visible.c.contractor_organization_id,
            visible.c.custody,
            visible.c.inspection,
        )
    )


def custody(scope: MaterialScope) -> Select[Any]:
    row = WarehouseRecord
    later = row.__table__.alias("later_warehouse")
    successor = aliased(MaterialSlice)
    ack = exists().where(later.c.related_id == row.id, later.c.kind == "ack")
    resolved = exists().where(later.c.related_id == row.id, later.c.kind == "resolve")
    query = (
        select(
            row.id,
            row.created_at,
            row.lot_id,
            row.subject_id,
            row.result_slice_id,
            row.related_id,
            row.kind,
            MaterialSlice.storage_location_id,
            successor.storage_location_id.label("destination_location_id"),
            successor.quantity.label("quantity"),
            and_(row.kind == "issue", ~ack).label("pending_ack"),
            and_(row.kind == "dispute", ~resolved).label("open_dispute"),
        )
        .join(MaterialSlice, MaterialSlice.id == row.subject_id)
        .outerjoin(successor, successor.id == row.result_slice_id)
        .where(row.project_id == scope.project_id, row.object_id == scope.object_id)
    )
    for column, value in (
        (successor.storage_location_id, scope.location_id),
        (successor.section_id, scope.section_id),
        (successor.system_id, scope.system_id),
        (successor.contractor_organization_id, scope.contractor_organization_id),
    ):
        if value is not None:
            query = query.where(or_(row.result_slice_id.is_(None), column == value))
    if scope.location_id is not None:
        query = query.where(
            or_(successor.location_id.is_(None), successor.location_id == scope.location_id)
        )
    return visible_portions(query, scope)


def inspection(scope: MaterialScope) -> Select[Any]:
    # The current portions register and immutable inspection history are separate.
    row = InspectionRecord
    query = (
        select(
            row.id,
            row.created_at,
            row.lot_id,
            row.kind,
            row.actor_id,
            row.occurred_at,
            row.profile_id,
            row.subject_id,
            row.result_slice_id,
            row.payload["disposition"].as_string().label("inspection"),
            row.payload["nonconformity"]["deadline"].as_string().label("deadline"),
        )
        .outerjoin(MaterialSlice, MaterialSlice.id == row.subject_id)
        .where(row.project_id == scope.project_id, row.object_id == scope.object_id)
    )
    return visible_portions(query, scope)


def documents(scope: MaterialScope, principal: Principal) -> Select[Any]:
    if any((scope.location_id, scope.section_id, scope.system_id)):
        raise AccessDeniedError("Access denied")
    query = OcrDocument
    result = select(
        query.id,
        query.created_at,
        query.status,
        query.version,
        query.error,
        *(() if principal.is_contractor else (query.format, query.attempts)),
    ).where(query.project_id == scope.project_id, query.object_id == scope.object_id)
    if scope.contractor_organization_id or principal.is_contractor:
        result = result.where(query.contractor_id == scope.contractor_organization_id)
    return result


def group_data(scope: MaterialScope, kind: str) -> Select[Any]:
    if scope != MaterialScope(scope.project_id, scope.object_id):
        raise AccessDeniedError("Access denied")
    if kind == "bindings":
        return select(
            MaterialsChat.id,
            MaterialsChat.created_at,
            MaterialsChat.chat_id,
            MaterialsChat.thread_id,
            MaterialsChat.active,
            MaterialsChat.stage,
            MaterialsChat.publish,
            MaterialsChat.version,
        ).where(
            MaterialsChat.project_id == scope.project_id, MaterialsChat.object_id == scope.object_id
        )
    if kind == "notices":
        return select(
            Notification.id,
            Notification.created_at,
            Notification.event_type,
            Notification.status,
            Notification.attempts,
            Notification.sent_at,
        ).where(
            Notification.project_id == scope.project_id,
            Notification.payload["object"].as_string() == str(scope.object_id),
            Notification.payload["binding"].as_string().is_not(None),
            Notification.event_type.startswith("MATERIALS_"),
        )
    item = MaterialsTelegramEvidence
    edits = (
        select(MaterialsTelegramAction.payload["shipment_id"].as_string())
        .where(
            MaterialsTelegramAction.target_id == item.id,
            MaterialsTelegramAction.operation == "link_evidence",
            MaterialsTelegramAction.executed_at.is_not(None),
        )
        .order_by(MaterialsTelegramAction.executed_at.desc(), MaterialsTelegramAction.id.desc())
        .limit(1)
    )
    return select(
        item.id,
        item.created_at,
        item.chat_id,
        item.message_id,
        item.shipment_id,
        item.source["reply_to"].label("reply_to"),
        item.source["thread_id"].label("thread"),
        item.source["media_group_id"].label("album"),
        item.source["kind"].label("kind"),
        item.source["forwarded"].label("forwarded"),
        edits.scalar_subquery().label("linked_shipment"),
        select(MaterialsTelegramAction.id)
        .where(
            MaterialsTelegramAction.target_id == item.id,
            MaterialsTelegramAction.operation == "link_evidence",
            MaterialsTelegramAction.executed_at.is_not(None),
        )
        .order_by(MaterialsTelegramAction.executed_at.desc(), MaterialsTelegramAction.id.desc())
        .limit(1)
        .scalar_subquery()
        .label("link_stamp"),
    ).where(
        item.project_id == scope.project_id,
        item.object_id == scope.object_id,
        item.source["staged"].as_boolean().is_(True),
    )


def projection(scope: MaterialScope, principal: Principal, kind: str) -> Select[Any]:
    builders = {
        "supply": supply,
        "receipts": receipts,
        "stock": stock,
        "balances": balances,
        "inspection": inspection,
        "custody": custody,
    }
    if principal.is_contractor and kind not in {
        "stock",
        "balances",
        "documents",
        "custody",
        "inspection",
    }:
        raise AccessDeniedError("Access denied")
    if kind == "deliveries":
        return shipments(scope, include_state=True)
    if kind == "documents":
        return documents(scope, principal)
    if kind in builders:
        return builders[kind](scope)
    return group_data(scope, kind)


def stock_eligibility(portion: Any, purpose: Any) -> Any:
    return and_(
        portion.inspection == "APPROVED",
        portion.custody == "ON_SITE",
        portion.contractor_organization_id.is_not(None),
        purpose.in_(INSTALLATION_PURPOSES),
    )


def status_predicate(kind: str, visible: Any, status: str | None) -> Any:
    row = visible.c
    if not status:
        return true()
    if kind == "stock":
        if status == "eligible":
            return stock_eligibility(row, row.purpose)
        return or_(row.custody == status, row.inspection == status)
    if kind == "supply" and status == "outstanding":
        return and_(row.outstanding > 0, row.status != "cancelled")
    if kind == "custody" and status in {"pending_ack", "open_dispute"}:
        return row[status].is_(True)
    if kind == "deliveries":
        if status == "overdue":
            return and_(
                cast(row.end, DateTime(timezone=True)) < datetime.now(UTC),
                row.arrived.is_(None),
                row.status == "scheduled",
            )
        if status in {"permit", "authorization"}:
            reason = "permit" if status == "permit" else "power_of_attorney"
            return row.restrictions.contains([reason])
        if status == "ready":
            return row.status == "scheduled"
        if status == "missing_personnel":
            return or_(row.receiving_user.is_(None), row.delivery_user.is_(None))
        if status == "arrived":
            return row.arrived.is_not(None)
    if kind == "receipts" and status == "missing":
        return row.missing_documents.is_(True)
    for field in ("status", "kind", "inspection"):
        if field in row:
            return row[field] == status
    return true()


async def dashboard_counts(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    metrics: Sequence[tuple[str, str, str]],
) -> dict[tuple[str, str], int]:
    access = MaterialAccess()
    await access.lock_scope(session, scope.project_id, scope.object_id)
    await access.lock_principals(session, actor)
    principal = await access.principal(session, actor)
    counts: dict[tuple[str, str], int] = {}
    groups: dict[str, list[str]] = {}
    for _, kind, status in metrics:
        groups.setdefault(kind, []).append(status)
    allowed: dict[MaterialPermission, bool] = {}
    for kind, statuses in groups.items():
        permission = PERMISSIONS[kind]
        if permission not in allowed:
            try:
                await access.require(session, principal, permission, scope)
            except AccessDeniedError:
                allowed[permission] = False
            else:
                allowed[permission] = True
        if not allowed[permission]:
            continue
        try:
            visible = projection(scope, principal, kind).subquery()
        except AccessDeniedError:
            continue
        values = (
            await session.execute(
                select(
                    *[
                        func.count().filter(status_predicate(kind, visible, status))
                        for status in statuses
                    ]
                ).select_from(visible)
            )
        ).one()
        counts.update(
            {(kind, status): count for status, count in zip(statuses, values, strict=True)}
        )
        if kind == "deliveries" and "ready" in statuses:
            planning = DeliveryPlanning()
            object_scope = MaterialScope(scope.project_id, scope.object_id)
            policy = await planning.latest_policy(session, object_scope)
            # Use one cursor snapshot for both the scheduled population and
            # its evaluated subset. Separate statements can double-count a
            # concurrent change to the set of scheduled deliveries.
            scheduled = await session.stream(
                select(visible.c.id, visible.c.shipment_state, visible.c.ready)
                .where(visible.c.status == "scheduled")
                .execution_options(yield_per=128)
            )
            problems = 0
            try:
                async for batch in scheduled.mappings().partitions(128):
                    ready = await planning.readiness_batch(
                        session,
                        object_scope,
                        [
                            (row["id"], row["shipment_state"])
                            for row in batch
                            if row["ready"] is True
                        ],
                        policy,
                    )
                    problems += len(batch) - len(ready)
            finally:
                await scheduled.close()
            counts[(kind, "ready")] = problems
    return counts


async def register(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    kind: str,
    *,
    search: str = "",
    status: str | None = None,
    offset: int = 0,
    limit: int = 25,
    start: date | None = None,
    days: int = 7,
    descending: bool = True,
) -> dict[str, object]:
    principal = await principal_for(session, actor, scope, PERMISSIONS[kind])
    project = await session.get(Project, scope.project_id)
    timezone = project.timezone if project is not None and project.timezone else "UTC"
    query = projection(scope, principal, kind)
    if kind == "stock":
        # Keep the canonical per-portion eligibility calculation in the projection.
        if search:
            value = f"%{search}%"
            query = query.where(
                or_(
                    Material.identity_key.ilike(value),
                    MaterialLot.batch_original.ilike(value),
                    MaterialLot.serial_original.ilike(value),
                )
            )
        if status == "eligible":
            query = query.where(
                stock_eligibility(MaterialSlice, MaterialLotPurpose.purpose),
            )
        elif status:
            query = query.where(
                or_(MaterialSlice.custody == status, MaterialSlice.inspection == status)
            )
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        order = MaterialSlice.created_at.desc() if descending else MaterialSlice.created_at
        rows = (
            await session.execute(
                query.order_by(order, MaterialSlice.id).offset(offset).limit(limit + 1)
            )
        ).all()
        items = []
        for record in rows[:limit]:
            item: MaterialSlice = record[-1]
            purpose: str = record.purpose
            data = {key: value for key, value in record._mapping.items() if key != "MaterialSlice"}
            data["eligible"] = (
                MaterialInspection.installation_eligible(
                    item, item.contractor_organization_id, item.storage_location_id, purpose
                )
                if item.contractor_organization_id
                else Decimal(0)
            )
            items.append(decimal_strings(data))
        return {"items": items, "has_more": len(rows) > limit, "timezone": timezone, "total": total}
    visible = query.subquery()
    result = select(visible).where(status_predicate(kind, visible, status))
    if start and kind == "deliveries":
        zone = ZoneInfo(timezone)
        left = datetime.combine(start, time.min, tzinfo=zone)
        right = left + timedelta(days=days)
        arrival = cast(visible.c.arrived, DateTime(timezone=True))
        result = result.where(
            or_(
                and_(
                    cast(visible.c.start, DateTime(timezone=True)) < right,
                    cast(visible.c.end, DateTime(timezone=True)) >= left,
                ),
                and_(arrival >= left, arrival < right),
            )
        )
    if search:
        columns = [cast(visible.c.id, String()).ilike(f"%{search}%")]
        for field in ("material", "supplier", "order_reference"):
            if field in visible.c:
                columns.append(visible.c[field].ilike(f"%{search}%"))
        result = result.where(or_(*columns))
    planning = DeliveryPlanning()
    object_scope = MaterialScope(scope.project_id, scope.object_id)
    policy = await planning.latest_policy(session, object_scope) if kind == "deliveries" else None
    register_order = visible.c.created_at.desc() if descending else visible.c.created_at
    ordered = result.order_by(register_order, visible.c.id)
    ready_ids: set[UUID] = set()
    register_rows: Sequence[RowMapping]
    if kind == "deliveries" and status == "ready":
        total = 0
        matching: list[RowMapping] = []
        stream = await session.stream(ordered.execution_options(yield_per=128))
        try:
            async for batch in stream.mappings().partitions(128):
                ready = await planning.readiness_batch(
                    session,
                    object_scope,
                    [(row["id"], row["shipment_state"]) for row in batch if row["ready"] is True],
                    policy,
                )
                for row in batch:
                    if row["id"] not in ready:
                        if offset <= total < offset + limit + 1:
                            matching.append(row)
                        total += 1
        finally:
            await stream.close()
        register_rows = matching
    else:
        total_value = await session.scalar(select(func.count()).select_from(result.subquery()))
        total = total_value or 0
        register_rows = (
            (await session.execute(ordered.offset(offset).limit(limit + 1))).mappings().all()
        )
        if kind == "deliveries":
            ready_ids = await planning.readiness_batch(
                session,
                object_scope,
                [
                    (row["id"], row["shipment_state"])
                    for row in register_rows[:limit]
                    if row["ready"] is True
                ],
                policy,
            )
    items = [decimal_strings(dict(row)) for row in register_rows[:limit]]
    if kind == "deliveries":
        zone = ZoneInfo(timezone)
        for delivery in items:
            delivery.pop("shipment_state")
            delivery["ready"] = delivery["id"] in ready_ids
            for field in ("arrived", "unloading_started", "unloading_completed"):
                timestamp = delivery.get(field)
                if isinstance(timestamp, str):
                    delivery[field] = datetime.fromisoformat(timestamp).astimezone(zone).isoformat()
    return {
        "items": items,
        "has_more": len(register_rows) > limit,
        "timezone": timezone,
        "total": total,
    }


def decimal_strings(value: dict[str, Any]) -> dict[str, object]:
    return {
        name: format(cell, "f") if isinstance(cell, Decimal) else cell
        for name, cell in value.items()
    }

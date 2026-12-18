"""Private Telegram operations over canonical Materials services."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    InspectionProfile,
    InspectionRecord,
    MaterialIntake,
    MaterialLot,
    MaterialReceipt,
    MaterialsChat,
    MaterialShipment,
    MaterialSlice,
    MaterialsTelegramAction,
    MaterialsTelegramEvidence,
    OcrDocument,
    ReceiptDraftVersion,
    WarehouseRecord,
)
from telegram_work_bot.db.models.materials import ObjectScope
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.allocation import Allocate, MaterialAllocation
from telegram_work_bot.materials.inspection import MaterialInspection
from telegram_work_bot.materials.inspection_schemas import Action, Assign
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.materials.planning import DeliveryPlanning
from telegram_work_bot.materials.planning_schemas import (
    Input,
    Note,
    OrderInput,
    Quantity,
    ShipmentChange,
    ShipmentInput,
)
from telegram_work_bot.materials.receipt_schemas import ConfirmInput, DraftInput, RevisionInput
from telegram_work_bot.materials.receiving import MaterialReceiving
from telegram_work_bot.materials.warehouse import Warehouse
from telegram_work_bot.materials.warehouse_schemas import (
    ApproveCorrection,
    Handover,
    WarehouseAction,
)
from telegram_work_bot.security.access import AccessDeniedError


class SplitCommand(Input):
    quantity: Quantity
    contractor_id: UUID | None
    destination_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None


class LinkEvidence(Input):
    shipment_id: UUID
    reason: Note


COMMANDS: dict[str, TypeAdapter[object]] = {
    "order": TypeAdapter(OrderInput),
    "link_evidence": TypeAdapter(LinkEvidence),
    "shipment": TypeAdapter(ShipmentInput),
    "schedule": TypeAdapter(ShipmentChange),
    "reserve": TypeAdapter(DraftInput),
    "revise": TypeAdapter(RevisionInput),
    "confirm": TypeAdapter(ConfirmInput),
    "allocate": TypeAdapter(SplitCommand),
    "inspect": TypeAdapter(Action),
    "custody": TypeAdapter(WarehouseAction),
    "draft_ocr": TypeAdapter(DraftInput),
}

TARGETS: dict[str, type[ObjectScope]] = {
    "schedule": MaterialShipment,
    "link_evidence": MaterialsTelegramEvidence,
    "shipment_status": MaterialShipment,
    "coverage": MaterialShipment,
    "revise": MaterialIntake,
    "confirm": MaterialIntake,
    "receipt_review": MaterialIntake,
    "receipt": MaterialReceipt,
    "allocations": MaterialReceipt,
    "allocate": MaterialSlice,
    "inspect": MaterialLot,
    "warehouse_history": MaterialLot,
    "ocr_status": OcrDocument,
    "draft_ocr": OcrDocument,
}


def stored_scope(row: MaterialsTelegramAction) -> MaterialScope:
    return MaterialScope(
        row.project_id,
        row.object_id,
        row.location_id,
        row.section_id,
        row.system_id,
        row.contractor_id,
    )


async def ensure_scope(session: AsyncSession, actor: UUID, scope: MaterialScope) -> None:
    access = MaterialAccess()
    principal = await access.principal(session, actor)
    await access.require(session, principal, MaterialPermission.VIEW, scope)


async def target_scope(
    session: AsyncSession,
    op: str,
    target: UUID | None,
    scope: MaterialScope,
    payload: dict[str, object] | None = None,
) -> None:
    model = TARGETS.get(op)
    if op == "custody":
        if payload is None:
            raise ValueError("Missing command")
        command = TypeAdapter[WarehouseAction](WarehouseAction).validate_python(payload)
        if isinstance(command, Handover | ApproveCorrection):
            model, target = WarehouseRecord, command.record_id
        else:
            model, target = MaterialSlice, command.source_id
    current: MaterialScope | None = None
    if model is None:
        if target is not None:
            raise ValueError("Unexpected target")
        if op == "shipment" and payload is not None:
            shipment = ShipmentInput.model_validate(payload)
            if any(
                not scope.contains(
                    MaterialScope(
                        scope.project_id,
                        scope.object_id,
                        line.location_id,
                        line.section_id,
                        line.system_id,
                        line.contractor_id,
                    )
                )
                for line in shipment.lines
            ):
                raise AccessDeniedError("Operation target is outside the selected scope")
            return
        if op == "reserve" and payload is not None:
            current = MaterialScope(
                scope.project_id,
                scope.object_id,
                location_id=UUID(str(payload["receiving_location_id"])),
            )
    else:
        row = await session.get(model, target) if target is not None else None
        if row is None or (row.project_id, row.object_id) != (scope.project_id, scope.object_id):
            raise AccessDeniedError("Access denied")
        if isinstance(row, OcrDocument):
            current = MaterialOcr.scope(row)
            if row.contractor_id != scope.contractor_organization_id:
                raise AccessDeniedError("Access denied")
        elif isinstance(row, WarehouseRecord):
            item = await session.get(MaterialSlice, row.subject_id)
            if item is None:
                raise AccessDeniedError("Access denied")
            current = Warehouse.scope(item)
        elif isinstance(row, MaterialSlice):
            current = Warehouse.scope(row)
        elif isinstance(row, MaterialShipment) and op == "schedule":
            placements = await DeliveryPlanning()._shipment_scopes(session, row.id)
            if any(not scope.contains(placement) for placement in placements):
                raise AccessDeniedError("Operation target is outside the selected scope")
            return
        elif isinstance(row, MaterialLot):
            subject_id = payload.get("subject_id") if payload is not None else None
            if isinstance(subject_id, str):
                subject = await session.get(MaterialSlice, UUID(subject_id))
                if subject is None or subject.lot_id != row.id:
                    raise AccessDeniedError("Access denied")
                current = Warehouse.scope(subject)
            elif payload is not None and payload.get("kind") == "resolve":
                finding = await session.get(
                    InspectionRecord, UUID(str(payload["nonconformity_id"]))
                )
                if finding is None or finding.lot_id != row.id or finding.result_slice_id is None:
                    raise AccessDeniedError("Access denied")
                origin = await MaterialInspection._subject(session, row, finding.result_slice_id)
                portions = await MaterialInspection._descendants(session, origin)
                if not portions or any(
                    not scope.contains(Warehouse.scope(part)) for part in portions
                ):
                    raise AccessDeniedError("Operation target is outside the selected scope")
                return
            else:
                current = MaterialScope(row.project_id, row.object_id, row.receiving_location_id)
        elif isinstance(row, MaterialIntake) and op in COMMANDS:
            draft = await session.scalar(
                select(ReceiptDraftVersion)
                .where(ReceiptDraftVersion.intake_id == row.id)
                .order_by(ReceiptDraftVersion.version.desc())
                .limit(1)
            )
            if draft is None:
                raise AccessDeniedError("Access denied")
            reviewed = payload.get("draft") if op == "revise" and payload is not None else None
            values = reviewed if isinstance(reviewed, dict) else draft.payload
            current = MaterialScope(
                row.project_id,
                row.object_id,
                UUID(str(values["receiving_location_id"])),
            )
    if op in COMMANDS and not scope.contains(
        current or MaterialScope(scope.project_id, scope.object_id)
    ):
        raise AccessDeniedError("Operation target is outside the selected scope")


async def current_stamp(session: AsyncSession, operation: str, target: UUID | None) -> str | None:
    if operation == "link_evidence":
        latest = await session.scalar(
            select(MaterialsTelegramAction.id)
            .where(
                MaterialsTelegramAction.target_id == target,
                MaterialsTelegramAction.operation == operation,
                MaterialsTelegramAction.executed_at.is_not(None),
            )
            .order_by(MaterialsTelegramAction.executed_at.desc(), MaterialsTelegramAction.id.desc())
            .limit(1)
        )
        return str(latest) if latest is not None else "unlinked"
    if operation == "draft_ocr":
        doc = await session.get(OcrDocument, target) if target else None
        if doc is None or doc.status != "COMPLETED":
            raise ValueError("Confirm the OCR document first")
        return str(doc.version)
    if operation == "inspect":
        evidence = await session.scalar(
            select(func.max(InspectionRecord.sequence)).where(InspectionRecord.lot_id == target)
        )
        profile = await session.scalar(
            select(func.max(InspectionProfile.version)).where(InspectionProfile.lot_id == target)
        )
        return f"{evidence or 0}:{profile or 0}"
    return None


async def prepare(
    session: AsyncSession,
    actor: UUID,
    chat: int,
    message: int,
    scope: MaterialScope,
    op: str,
    target: UUID | None,
    payload: str,
) -> UUID:
    if chat <= 0 or op not in COMMANDS:
        raise AccessDeniedError("Private operation required")
    command = COMMANDS[op].validate_json(payload)
    if not isinstance(command, Input):
        raise ValueError("Invalid command")
    values = command.model_dump(mode="json")
    await ensure_scope(session, actor, scope)
    await target_scope(session, op, target, scope, values)
    identifier = uuid4()
    await session.execute(
        insert(MaterialsTelegramAction)
        .values(
            id=identifier,
            actor_id=actor,
            chat_id=chat,
            message_id=message,
            project_id=scope.project_id,
            object_id=scope.object_id,
            contractor_id=scope.contractor_organization_id,
            location_id=scope.location_id,
            section_id=scope.section_id,
            system_id=scope.system_id,
            operation=op,
            version_stamp=await current_stamp(session, op, target),
            target_id=target,
            payload=values,
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        .on_conflict_do_nothing(index_elements=["chat_id", "message_id"])
    )
    row = await session.scalar(
        select(MaterialsTelegramAction).where(
            MaterialsTelegramAction.chat_id == chat,
            MaterialsTelegramAction.message_id == message,
        )
    )
    if row is None or row.actor_id != actor or row.consumed or row.expires_at <= datetime.now(UTC):
        raise AccessDeniedError("Stale command")
    if (
        row.operation != op
        or row.target_id != target
        or row.payload != values
        or stored_scope(row) != scope
    ):
        raise AccessDeniedError("Stale command")
    return row.id


async def execute(
    session: AsyncSession,
    actor: UUID,
    chat: int,
    token: UUID,
    *,
    cancel: bool = False,
) -> dict[str, object]:
    record = await session.scalar(
        select(MaterialsTelegramAction)
        .where(
            MaterialsTelegramAction.id == token,
            MaterialsTelegramAction.actor_id == actor,
            MaterialsTelegramAction.chat_id == chat,
        )
        .with_for_update()
    )
    if chat <= 0 or record is None or record.consumed or record.expires_at <= datetime.now(UTC):
        raise AccessDeniedError("Stale command")
    scope = stored_scope(record)
    # Revalidate the selected scope without holding role locks before entering
    # a canonical command's advisory-lock stack.
    # Canonical mutations re-lock and revalidate their own grants and target versions.
    await target_scope(session, record.operation, record.target_id, scope, record.payload)
    if cancel:
        await ensure_scope(session, actor, scope)
        record.consumed = True
        return {"cancelled": True}
    await MaterialAccess().validate_scope(session, scope)
    result = await dispatch(session, actor, record, scope)
    record.consumed = True
    record.executed_at = await session.scalar(select(func.clock_timestamp()))
    from telegram_work_bot.materials.telegram_notices import after_action

    await after_action(session, record, result)
    return result


async def dispatch(
    session: AsyncSession,
    actor: UUID,
    record: MaterialsTelegramAction,
    scope: MaterialScope,
) -> dict[str, object]:
    command = COMMANDS[record.operation].validate_python(record.payload)
    key, op, target = record.id, record.operation, record.target_id
    planning = DeliveryPlanning()
    receiving = MaterialReceiving()
    match op, command:
        case "order", OrderInput():
            return await planning.order(session, scope, actor, key, command)
        case "shipment", ShipmentInput():
            return await planning.shipment(session, scope, actor, key, command)
        case "reserve", DraftInput():
            return await receiving.reserve(session, scope, actor, key, command)
        case "custody", _:
            return await Warehouse().action(
                session, actor, key, TypeAdapter(WarehouseAction).validate_python(record.payload)
            )
    if target is None:
        raise ValueError("Expected target")
    match op, command:
        case "link_evidence", LinkEvidence():
            return await link_evidence(session, actor, scope, target, command, record.version_stamp)
        case "revise", RevisionInput():
            return await receiving.revise(session, actor, target, key, command)
        case "confirm", ConfirmInput():
            return await receiving.confirm(session, actor, target, key, command)
        case "allocate", SplitCommand():
            identifier = await MaterialAllocation().allocate(
                session,
                actor,
                Allocate(
                    target,
                    key,
                    command.quantity,
                    command.contractor_id,
                    command.destination_id,
                    command.section_id,
                    command.system_id,
                ),
            )
            return {"slice_id": identifier}
        case "draft_ocr", DraftInput():
            if record.version_stamp != await current_stamp(session, op, target):
                raise ValueError("Stale OCR review")
            return await MaterialOcr().prepare_receipt(session, actor, target, key, command)
        case "schedule", _:
            return await planning.change(
                session,
                actor,
                target,
                key,
                TypeAdapter(ShipmentChange).validate_python(record.payload),
            )
        case "inspect", _:
            inspection = MaterialInspection()
            change = TypeAdapter[Action](Action).validate_python(record.payload)
            related = (change.assignee_id,) if isinstance(change, Assign) else ()
            await inspection._begin(
                session,
                scope,
                f"m13:inspection:{scope.object_id}:{change.kind}:{key}",
                actor,
                *related,
                profile_read=True,
            )
            await session.get(MaterialLot, target, with_for_update=True)
            await target_scope(session, op, target, scope, record.payload)
            if record.version_stamp != await current_stamp(session, op, target):
                raise ValueError("Stale inspection version")
            return await inspection.action(session, actor, target, key, change)
    raise ValueError("Unknown operation")


async def link_evidence(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    target: UUID,
    command: LinkEvidence,
    stamp: str | None,
) -> dict[str, object]:
    from sqlalchemy import text

    from telegram_work_bot.materials.telegram_evidence import binding_key

    item = await session.get(MaterialsTelegramEvidence, target)
    if item is None or item.binding_id is None or item.source.get("staged") is not True:
        raise AccessDeniedError("Access denied")
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": binding_key(item.binding_id)},
    )
    chat = await session.get(MaterialsChat, item.binding_id, populate_existing=True)
    if (
        chat is None
        or not chat.active
        or not chat.stage
        or item.source.get("binding_version") != chat.version
    ):
        raise AccessDeniedError("Access denied")
    await target_scope(session, "shipment_status", command.shipment_id, scope)
    await DeliveryPlanning().history(session, actor, command.shipment_id)
    await MaterialOcr().authorize(session, actor, scope, MaterialPermission.CHAT_MANAGE)
    if await current_stamp(session, "link_evidence", target) != stamp:
        raise ValueError("Stale evidence link")
    return {"evidence_id": target, "shipment_id": command.shipment_id, "staged": True}


async def staged_projection(
    session: AsyncSession, actor: UUID, scope: MaterialScope
) -> list[dict[str, object]]:
    await MaterialOcr().authorize(session, actor, scope, MaterialPermission.CHAT_MANAGE)
    entries = (
        await session.scalars(
            select(MaterialsTelegramEvidence)
            .where(
                MaterialsTelegramEvidence.project_id == scope.project_id,
                MaterialsTelegramEvidence.object_id == scope.object_id,
                MaterialsTelegramEvidence.source["staged"].as_boolean().is_(True),
            )
            .order_by(
                MaterialsTelegramEvidence.created_at.desc(), MaterialsTelegramEvidence.id.desc()
            )
            .limit(100)
        )
    ).all()
    links = (
        await session.scalars(
            select(MaterialsTelegramAction)
            .where(
                MaterialsTelegramAction.target_id.in_(entry.id for entry in entries),
                MaterialsTelegramAction.operation == "link_evidence",
                MaterialsTelegramAction.executed_at.is_not(None),
            )
            .order_by(MaterialsTelegramAction.executed_at.desc(), MaterialsTelegramAction.id.desc())
            .limit(200)
        )
    ).all()
    latest: dict[UUID | None, object] = {}
    for link in links:
        latest.setdefault(link.target_id, link.payload["shipment_id"])
    grouped: dict[tuple[int, str], list[dict[str, object]]] = {}
    for entry in entries:
        album = entry.source.get("media_group_id")
        key = (entry.chat_id, str(album) if album else str(entry.id))
        grouped.setdefault(key, []).append(
            {
                "evidence_id": entry.id,
                "message_id": entry.message_id,
                "thread_id": entry.source.get("thread_id"),
                "reply_to": entry.source.get("reply_to"),
                "forwarded": entry.source.get("forwarded"),
                "shipment_id": latest.get(entry.id, entry.shipment_id),
            }
        )
    return [
        {"album_or_evidence": album, "messages": items} for (_, album), items in grouped.items()
    ]


READS = {
    "staged",
    "shipment_status",
    "coverage",
    "receipt_review",
    "receipt",
    "allocations",
    "warehouse_history",
    "balances",
    "inspection",
    "ocr_status",
}


async def projection(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    op: str,
    target: UUID | None,
) -> object:
    await target_scope(session, op, target, scope)
    receiving = MaterialReceiving()
    if target is None:
        if op == "staged":
            return await staged_projection(session, actor, scope)
        if op == "balances":
            return await Warehouse().balances(session, actor, scope.project_id, scope.object_id)
        if op == "inspection":
            return await MaterialInspection().lots(session, actor, scope)
    else:
        match op:
            case "shipment_status":
                return await DeliveryPlanning().history(session, actor, target)
            case "coverage":
                return await receiving.shipment_coverage(session, actor, target)
            case "receipt_review":
                return await receiving.review(session, actor, target)
            case "receipt":
                return await receiving.receipt(session, actor, target)
            case "allocations":
                return await receiving.allocations(session, actor, target)
            case "warehouse_history":
                return await Warehouse().history(session, actor, target)
            case "ocr_status":
                service = MaterialOcr()
                return service.status(await service.document(session, actor, target))
    raise ValueError("Unknown projection")

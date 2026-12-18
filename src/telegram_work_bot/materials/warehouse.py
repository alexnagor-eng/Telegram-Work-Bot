"""Physical warehouse custody expressed as immutable successors of lot portions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    Material,
    MaterialEvent,
    MaterialIntake,
    MaterialLot,
    MaterialLotPurpose,
    MaterialReceipt,
    MaterialReceiptLine,
    MaterialSlice,
    WarehouseRecord,
)
from telegram_work_bot.db.models.receiving import ReceiptIntakeIdentity
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.inspection import MaterialInspection
from telegram_work_bot.materials.purpose import (
    INSTALLATION_PURPOSES,
    confirmed_issue,
    purpose_status,
)
from telegram_work_bot.materials.receiving import digest
from telegram_work_bot.materials.warehouse_schemas import (
    ApproveCorrection,
    Correction,
    Handover,
    Issue,
    LotClassification,
    Movement,
    Return,
    SupplierReturn,
    WarehouseAction,
)
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService


class WarehouseConflict(ValueError):
    """Warehouse input is inconsistent with current custody."""


PERMISSION = {
    "move": MaterialPermission.STOCK_MOVE,
    "issue": MaterialPermission.STOCK_ISSUE,
    "return": MaterialPermission.STOCK_RETURN,
    "supplier_return": MaterialPermission.STOCK_RETURN,
    "ack": MaterialPermission.TRANSFER_ACKNOWLEDGE,
    "dispute": MaterialPermission.TRANSFER_ACKNOWLEDGE,
    "resolve": MaterialPermission.STOCK_CORRECT_APPROVE,
    "propose_correction": MaterialPermission.STOCK_CORRECT,
    "approve_correction": MaterialPermission.STOCK_CORRECT_APPROVE,
}


@dataclass(frozen=True)
class Posting:
    kind: str
    quantity: Decimal
    custody: str
    inspection: str
    location: UUID


class Warehouse:
    def __init__(self) -> None:
        self.access = MaterialAccess()

    @staticmethod
    def scope(source: MaterialSlice, location: UUID | None = None) -> MaterialScope:
        return MaterialScope(
            source.project_id,
            source.object_id,
            location if location is not None else source.storage_location_id,
            source.section_id,
            source.system_id,
            source.contractor_organization_id,
        )

    async def action(
        self, session: AsyncSession, actor_id: UUID, key: UUID, request: WarehouseAction
    ) -> dict[str, object]:
        linked = (
            await session.get(WarehouseRecord, request.record_id)
            if isinstance(request, Handover | ApproveCorrection)
            else None
        )
        if isinstance(request, Handover | ApproveCorrection):
            if linked is None:
                raise AccessDeniedError("Access denied")
            source_id = linked.subject_id
        else:
            source_id = request.source_id
        source = await session.get(MaterialSlice, source_id)
        if source is None:
            raise AccessDeniedError("Access denied")
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"m13:warehouse:{source.object_id}:{request.kind}:{key}"},
        )
        await self.access.lock_scope(session, source.project_id, source.object_id)
        related = (request.recipient_id,) if isinstance(request, Issue) else ()
        await self.access.lock_principals(session, actor_id, *related)
        lot = await session.get(MaterialLot, source.lot_id, with_for_update=True)
        if lot is None:
            raise AccessDeniedError("Access denied")
        actor = await self.access.principal(session, actor_id)
        permission = PERMISSION[request.kind]
        scope = self.scope(source)
        historical = isinstance(request, Handover | Return)
        await self.access.require(session, actor, permission, scope, historical=historical)
        if isinstance(request, Movement | Return):
            await self.access.require(
                session, actor, permission, replace(scope, location_id=request.destination_id)
            )
        fingerprint = digest(request)
        previous = await session.scalar(
            select(WarehouseRecord).where(
                WarehouseRecord.object_id == source.object_id,
                WarehouseRecord.kind == request.kind,
                WarehouseRecord.command_key == key,
            )
        )
        if previous is not None:
            if (
                previous.actor_id != actor_id
                or previous.subject_id != source.id
                or previous.digest != fingerprint
            ):
                raise WarehouseConflict("Command conflict")
            return self._result(previous)
        if not isinstance(request, Handover) and await session.scalar(
            select(
                exists().where(
                    MaterialEvent.source_slice_id == source.id,
                )
            )
        ):
            raise WarehouseConflict("Current stock portion required")
        posting: Posting | None = None
        relation = linked.id if linked else None
        if isinstance(request, Handover):
            assert linked is not None
            await self._handover(session, actor, linked, request)
        elif isinstance(request, ApproveCorrection):
            assert linked is not None
            if linked.kind != "propose_correction" or linked.actor_id == actor_id:
                raise AccessDeniedError("Access denied")
            if await self._recorded(session, "approve_correction", linked.id):
                raise WarehouseConflict("Correction was already applied")
            proposed = Correction.model_validate(linked.payload)
            self._on_site(source)
            if proposed.direction == "ADD" and lot.serial_key:
                raise WarehouseConflict("A serial cannot gain units through a count adjustment")
            posting = Posting(
                proposed.direction,
                proposed.quantity,
                "ON_SITE" if proposed.direction == "ADD" else "RETIRED",
                "PENDING" if proposed.direction == "ADD" else source.inspection,
                source.storage_location_id,
            )
        elif isinstance(request, Return):
            origin = await session.get(WarehouseRecord, request.issue_id)
            if (
                origin is None
                or origin.kind != "issue"
                or origin.lot_id != lot.id
                or source.custody != "WITH_CONTRACTOR"
                or source.issue_event_id != origin.event_id
            ):
                raise AccessDeniedError("Access denied")
            await self._require_undisputed(session, origin.id)
            relation = origin.id
            posting = Posting("RETURN", request.quantity, "ON_SITE", "HOLD", request.destination_id)
        else:
            self._on_site(source)
            if isinstance(request, Correction):
                await self._quantity(session, lot, source, request.quantity, request.direction)
            elif isinstance(request, Movement):
                if request.destination_id == source.storage_location_id:
                    raise ValueError("Movement requires a different location")
                if source.inspection in {"HOLD", "REJECTED"} and not request.quarantine:
                    raise WarehouseConflict("Blocked material requires a quarantine movement")
                inspection = (
                    "HOLD"
                    if request.quarantine and source.inspection != "REJECTED"
                    else source.inspection
                )
                posting = Posting(
                    "MOVE", request.quantity, "ON_SITE", inspection, request.destination_id
                )
            elif isinstance(request, Issue):
                await self._issue(session, lot, source, actor, request)
                posting = Posting(
                    "ISSUE",
                    request.quantity,
                    "WITH_CONTRACTOR",
                    source.inspection,
                    source.storage_location_id,
                )
            else:
                assert isinstance(request, SupplierReturn)
                await self._supplier_return(session, lot, source, request)
                posting = Posting(
                    "SUPPLIER_RETURN",
                    request.quantity,
                    "RETURNED_SUPPLIER",
                    source.inspection,
                    source.storage_location_id,
                )
        record = WarehouseRecord(
            lot_id=lot.id,
            project_id=lot.project_id,
            object_id=lot.object_id,
            subject_id=source.id,
            related_id=relation,
            actor_id=actor_id,
            kind=request.kind,
            command_key=key,
            digest=fingerprint,
            payload=request.model_dump(mode="json"),
        )
        async with session.begin_nested():
            if posting is not None:
                await self._quantity(session, lot, source, posting.quantity, posting.kind)
                record.event_id, record.result_slice_id = await self._post(
                    session, actor_id, lot, source, posting
                )
            session.add(record)
            await session.flush()
            AuditService.record(
                session,
                action=f"MATERIAL_WAREHOUSE_{request.kind.upper()}",
                entity_type="MATERIAL_WAREHOUSE",
                entity_id=record.id,
                project_id=lot.project_id,
                actor_user_id=actor_id,
            )
            await session.flush()
            if posting is not None:
                await session.execute(
                    text("SET CONSTRAINTS m13_validate_totals, m13_warehouse_event_guard IMMEDIATE")
                )
                await session.execute(
                    text("SET CONSTRAINTS m13_validate_totals, m13_warehouse_event_guard DEFERRED")
                )
        return self._result(record)

    @staticmethod
    def _on_site(source: MaterialSlice) -> None:
        if source.custody != "ON_SITE":
            raise WarehouseConflict("On-site stock required")

    @staticmethod
    async def _quantity(
        session: AsyncSession, lot: MaterialLot, row: MaterialSlice, amount: Decimal, kind: str
    ) -> None:
        material = await session.get(Material, lot.material_id)
        exponent = amount.as_tuple().exponent
        if (
            not isinstance(exponent, int)
            or exponent < -6
            or material is None
            or amount % material.unit_increment
        ):
            raise ValueError("Invalid unit increment or scale")
        if kind != "ADD" and amount > row.quantity:
            raise WarehouseConflict("Amount exceeds current portion")

    async def classify_lot(
        self, session: AsyncSession, actor_id: UUID, lot_id: UUID, command: LotClassification
    ) -> dict[str, object]:
        lot = await session.get(MaterialLot, lot_id)
        if lot is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(lot.project_id, lot.object_id)
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        await session.get(MaterialLot, lot_id, with_for_update=True)
        actor = await self.access.principal(session, actor_id)
        await self.access.require(session, actor, MaterialPermission.STOCK_CORRECT_APPROVE, scope)
        previous = await session.scalar(
            select(MaterialLotPurpose).where(MaterialLotPurpose.lot_id == lot_id)
        )
        if previous is not None:
            if (
                previous.origin == "resolution"
                and previous.actor_id == actor_id
                and previous.purpose == command.purpose
                and previous.evidence == command.evidence
            ):
                return {"id": lot_id, "purpose": previous.purpose}
            raise WarehouseConflict("Lot classification is already recorded")
        incompatible = "installation" if command.purpose == "tool" else "tool_custody"
        if await self._issued_for(session, lot_id, incompatible) and not (
            command.purpose == "tool" and await self._issued_for(session, lot_id, "tool_custody")
        ):
            raise WarehouseConflict("Classification conflicts with recorded issues")
        session.add(
            MaterialLotPurpose(
                lot_id=lot_id,
                actor_id=actor_id,
                purpose=command.purpose,
                origin="resolution",
                evidence=command.evidence,
            )
        )
        await session.flush()
        return {"id": lot_id, "purpose": command.purpose}

    async def _issue(
        self,
        session: AsyncSession,
        lot: MaterialLot,
        source: MaterialSlice,
        actor: Principal,
        request: Issue,
    ) -> None:
        contractor = source.contractor_organization_id
        if contractor is None or actor.user_id == request.recipient_id:
            raise WarehouseConflict("Separate recipient and exact allocated portion required")
        purpose = await session.scalar(
            select(MaterialLotPurpose.purpose).where(MaterialLotPurpose.lot_id == lot.id)
        )
        if purpose is None:
            raise WarehouseConflict("Lot purpose is unresolved")
        if request.purpose == "tool_custody":
            if purpose != "tool":
                raise WarehouseConflict("Tool custody requires a classified tool")
            if lot.owner_organization_id != contractor:
                raise WarehouseConflict(
                    "Contractor-owned custody requires matching owner and recipient"
                )
            if source.inspection in {"HOLD", "REJECTED"}:
                raise WarehouseConflict("A blocked tool cannot be handed over")
        elif purpose not in INSTALLATION_PURPOSES:
            raise WarehouseConflict("Contractor-owned tools are ineligible for installation")
        elif (
            MaterialInspection.installation_eligible(
                source, contractor, source.storage_location_id, purpose
            )
            < request.quantity
        ):
            raise WarehouseConflict("Exact approved and allocated on-site quantity required")
        recipient = await self.access.principal(session, request.recipient_id)
        if recipient.organization_id != contractor:
            raise AccessDeniedError("Access denied")
        await self.access.require(
            session,
            recipient,
            MaterialPermission.TRANSFER_ACKNOWLEDGE,
            self.scope(source),
        )

    @staticmethod
    async def _issued_for(session: AsyncSession, lot_id: UUID, purpose: str) -> bool:
        return bool(await session.scalar(select(confirmed_issue(lot_id, purpose))))

    async def _require_undisputed(self, session: AsyncSession, issue_id: UUID) -> None:
        dispute = await session.scalar(
            select(WarehouseRecord.id).where(
                WarehouseRecord.kind == "dispute",
                WarehouseRecord.related_id == issue_id,
            )
        )
        if dispute is not None and not await self._recorded(session, "resolve", dispute):
            raise WarehouseConflict("Unresolved handover dispute blocks this issue portion")

    @staticmethod
    async def _supplier_return(
        session: AsyncSession, lot: MaterialLot, source: MaterialSlice, request: SupplierReturn
    ) -> None:
        supplier = await session.scalar(
            select(ReceiptIntakeIdentity.supplier_id)
            .join(MaterialIntake, MaterialIntake.id == ReceiptIntakeIdentity.id)
            .join(MaterialReceipt, MaterialReceipt.intake_id == MaterialIntake.id)
            .join(MaterialReceiptLine, MaterialReceiptLine.receipt_id == MaterialReceipt.id)
            .where(MaterialReceiptLine.id == lot.receipt_line_id)
        )
        if supplier != request.supplier_id:
            raise AccessDeniedError("Access denied")
        if source.inspection not in {"HOLD", "REJECTED"}:
            raise WarehouseConflict("Supplier return requires blocked material")

    @staticmethod
    async def _recorded(session: AsyncSession, kind: str, record_id: UUID) -> bool:
        return bool(
            await session.scalar(
                select(
                    exists().where(
                        WarehouseRecord.kind == kind,
                        WarehouseRecord.related_id == record_id,
                    )
                )
            )
        )

    async def _handover(
        self, session: AsyncSession, actor: Principal, record: WarehouseRecord, request: Handover
    ) -> None:
        if request.kind == "resolve":
            if record.kind != "dispute" or record.actor_id == actor.user_id:
                raise AccessDeniedError("Access denied")
        elif record.kind != "issue" or str(actor.user_id) != record.payload.get("recipient_id"):
            raise AccessDeniedError("Access denied")
        if request.kind == "ack":
            await self._require_undisputed(session, record.id)
        if request.kind == "dispute" and not await session.scalar(
            select(
                exists().where(
                    MaterialSlice.issue_event_id == record.event_id,
                    MaterialSlice.custody == "WITH_CONTRACTOR",
                    ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
                )
            )
        ):
            raise WarehouseConflict("A dispute requires an outstanding issue portion")
        if await self._recorded(session, request.kind, record.id):
            raise WarehouseConflict("Handover action already recorded")

    @staticmethod
    async def _post(
        session: AsyncSession,
        actor_id: UUID,
        lot: MaterialLot,
        source: MaterialSlice,
        posting: Posting,
    ) -> tuple[UUID, UUID]:
        addition = posting.kind == "ADD"
        event = MaterialEvent(
            lot_id=lot.id,
            actor_id=actor_id,
            kind=posting.kind,
            source_slice_id=None if addition else source.id,
            quantity_added=posting.quantity if addition else None,
        )
        session.add(event)
        await session.flush()
        origin = event.id if posting.kind == "ISSUE" else None

        def portion(
            quantity: Decimal,
            storage: UUID,
            inspection: str,
            custody: str,
            issue: UUID | None,
            reserve: bool = False,
        ) -> MaterialSlice:
            return MaterialSlice(
                event_id=event.id,
                lot_id=lot.id,
                project_id=lot.project_id,
                object_id=lot.object_id,
                storage_location_id=storage,
                quantity=quantity,
                inspection=inspection,
                custody=custody,
                issue_event_id=issue,
                contractor_organization_id=None if reserve else source.contractor_organization_id,
                location_id=None if reserve else source.location_id,
                section_id=None if reserve else source.section_id,
                system_id=None if reserve else source.system_id,
            )

        successor = portion(
            posting.quantity,
            posting.location,
            posting.inspection,
            posting.custody,
            origin,
            reserve=addition or posting.kind == "REMOVE",
        )
        session.add(successor)
        if not addition and posting.quantity < source.quantity:
            session.add(
                portion(
                    source.quantity - posting.quantity,
                    source.storage_location_id,
                    source.inspection,
                    source.custody,
                    source.issue_event_id,
                )
            )
        await session.flush()
        return event.id, successor.id

    @staticmethod
    def _result(record: WarehouseRecord) -> dict[str, object]:
        return {
            "id": record.id,
            "kind": record.kind,
            "event_id": record.event_id,
            "result_slice_id": record.result_slice_id,
        }

    async def history(
        self,
        session: AsyncSession,
        actor_id: UUID,
        lot_id: UUID,
    ) -> list[dict[str, object]]:
        lot = await session.get(MaterialLot, lot_id)
        if lot is None:
            raise AccessDeniedError("Access denied")
        await self.access.lock_scope(session, lot.project_id, lot.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        records = (
            await session.scalars(
                select(WarehouseRecord)
                .where(
                    WarehouseRecord.lot_id == lot_id,
                )
                .order_by(WarehouseRecord.created_at, WarehouseRecord.id)
            )
        ).all()
        output = []
        for record in records:
            source = await session.get(MaterialSlice, record.subject_id)
            assert source is not None
            try:
                await self.access.require(
                    session, actor, MaterialPermission.VIEW, self.scope(source), historical=True
                )
                if record.result_slice_id is not None:
                    successor = await session.get(MaterialSlice, record.result_slice_id)
                    assert successor is not None
                    await self.access.require(
                        session,
                        actor,
                        MaterialPermission.VIEW,
                        self.scope(successor),
                        historical=True,
                    )
            except AccessDeniedError:
                continue
            output.append(
                {
                    **self._result(record),
                    "recorded_at": record.created_at,
                    "actor_id": record.actor_id,
                    "facts": record.payload,
                }
            )
        if not output:
            await self.access.require(
                session,
                actor,
                MaterialPermission.VIEW,
                MaterialScope(lot.project_id, lot.object_id),
            )
        return output

    async def reconciliation(
        self, session: AsyncSession, actor_id: UUID, lot_id: UUID
    ) -> dict[str, object]:
        lot = await session.get(MaterialLot, lot_id)
        if lot is None:
            raise AccessDeniedError("Access denied")
        await self.access.lock_scope(session, lot.project_id, lot.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        await session.get(MaterialLot, lot_id, with_for_update=True)
        await self.access.require(
            session, actor, MaterialPermission.VIEW, MaterialScope(lot.project_id, lot.object_id)
        )
        receipt_line = await session.get(MaterialReceiptLine, lot.receipt_line_id)
        receipt_event = await session.scalar(
            select(MaterialEvent).where(
                MaterialEvent.lot_id == lot_id,
                MaterialEvent.kind == "RECEIVE",
            )
        )
        assert receipt_line is not None and receipt_event is not None
        rows = (
            await session.scalars(
                select(MaterialSlice).where(
                    MaterialSlice.lot_id == lot_id,
                    ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
                )
            )
        ).all()
        totals = dict.fromkeys(
            ("ON_SITE", "WITH_CONTRACTOR", "RETURNED_SUPPLIER", "RETIRED"), Decimal(0)
        )
        for row in rows:
            await self.access.require(
                session, actor, MaterialPermission.VIEW, self.scope(row), historical=True
            )
            totals[row.custody] += row.quantity
        return {
            "receipt_id": receipt_line.receipt_id,
            "receiving_event_id": receipt_event.id,
            "original_count": lot.quantity,
            "net_count": sum(totals.values()) - totals["RETIRED"],
            "physical_stock": totals["ON_SITE"],
            "contractor_outstanding": totals["WITH_CONTRACTOR"],
            "supplier_returned": totals["RETURNED_SUPPLIER"],
            "retired": totals["RETIRED"],
        }

    async def balances(
        self,
        session: AsyncSession,
        actor_id: UUID,
        project_id: UUID,
        object_id: UUID,
        search: str | None = None,
    ) -> dict[str, object]:
        await self.access.lock_scope(session, project_id, object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        query = (
            select(MaterialSlice, MaterialLot, Material, purpose_status())
            .join(MaterialLot, MaterialLot.id == MaterialSlice.lot_id)
            .join(Material, Material.id == MaterialLot.material_id)
            .outerjoin(MaterialLotPurpose, MaterialLotPurpose.lot_id == MaterialLot.id)
            .where(
                MaterialSlice.project_id == project_id,
                MaterialSlice.object_id == object_id,
                ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
            )
            .order_by(MaterialSlice.id)
        )
        if actor.is_contractor:
            query = query.where(MaterialSlice.contractor_organization_id == actor.organization_id)
        rows = (await session.execute(query)).tuples()
        output = []
        totals: dict[tuple[UUID, UUID, UUID], Decimal] = {}
        for source, lot, material, purpose in rows:
            if search and not any(
                search.casefold() in entry.casefold()
                for entry in (
                    material.identity_key,
                    lot.batch_original or "",
                    lot.serial_original or "",
                )
            ):
                continue
            try:
                await self.access.require(
                    session, actor, MaterialPermission.VIEW, self.scope(source), historical=True
                )
            except AccessDeniedError:
                continue
            if source.custody == "ON_SITE":
                key = source.storage_location_id, material.id, material.base_unit_id
                totals[key] = totals.get(key, Decimal(0)) + source.quantity
            output.append(
                {
                    "slice_id": source.id,
                    "material": material.identity_key,
                    "lot_id": lot.id,
                    "quantity": source.quantity,
                    "unit_id": material.base_unit_id,
                    "storage_location_id": source.storage_location_id
                    if source.custody == "ON_SITE"
                    else None,
                    "custody": source.custody,
                    "inspection": source.inspection,
                    "tool_custody_only": purpose == "tool",
                    "purpose": purpose or "unresolved",
                    "installation_eligible_quantity": (
                        MaterialInspection.installation_eligible(
                            source,
                            source.contractor_organization_id,
                            source.storage_location_id,
                            purpose,
                        )
                        if source.contractor_organization_id is not None
                        else Decimal(0)
                    ),
                    "batch": lot.batch_original,
                    "serial": lot.serial_original,
                }
            )
        if not output:
            await self.access.require(
                session, actor, MaterialPermission.VIEW, MaterialScope(project_id, object_id)
            )
        return {
            "portions": output,
            "balances": [
                {
                    "location_id": location,
                    "material_id": material_id,
                    "unit_id": unit,
                    "quantity": qty,
                }
                for (location, material_id, unit), qty in totals.items()
            ],
        }

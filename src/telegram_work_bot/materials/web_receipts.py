"""Receipt reports from immutable confirmation and current scoped lot portions."""

from collections import defaultdict
from decimal import Decimal
from io import BytesIO
from typing import Any
from uuid import UUID

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import String, cast, exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from starlette.concurrency import run_in_threadpool

from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Material,
    MaterialEvent,
    MaterialIntake,
    MaterialLot,
    MaterialLotPurpose,
    MaterialPlannedLine,
    MaterialReceipt,
    MaterialReceiptLine,
    MaterialSlice,
    Organization,
    Project,
    ReceiptDraftVersion,
    Unit,
    User,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.purpose import purpose_status
from telegram_work_bot.materials.receipt_schemas import DraftInput
from telegram_work_bot.materials.web_register import principal_for, receipts, visible_portions
from telegram_work_bot.security.access import AccessDeniedError

RECEIPT = (
    "Проект",
    "Объект",
    "Поставщик",
    "Приемка",
    "Дата приемки",
    "Ответственный",
    "Ссылка на передачу",
    "Документы",
    "Материал",
    "Производитель",
    "Модель",
    "Ед. учета",
    "Ед. источника",
    "По документу в ед. источника",
    "Пересчет и версия",
    "План",
    "По документу",
    "Принято",
    "Недопоставка",
    "Излишек по поставке",
    "Отклонено",
    "Место приемки",
    "Пересчитано в ед. источника",
    "Заказано по строке заказа",
    "Дата пересчета",
    "Пересчитал",
)
ALLOCATION = (
    "Проект",
    "Объект",
    "Приемка",
    "Строка",
    "Партия",
    "Материал",
    "Модель",
    "Ед. учета",
    "Подрядчик",
    "Распределено",
    "Резерв",
    "Место хранения",
    "Входной контроль",
    "Состояние хранения",
    "Выбыло",
    "Назначение партии",
)
SUMMARY = (
    "Ед. учета",
    "Код единицы",
    "Принято",
    "Распределено",
    "Резерв",
    "Отклонено",
    "План по поставкам",
    "Недопоставка по поставкам",
    "Выбыло",
)


def render_receipts(
    sheets: tuple[list[list[object]], list[list[object]], list[list[object]]],
) -> bytes:
    stream = BytesIO()
    workbook = Workbook(write_only=True)
    for name, columns, rows in zip(
        ("Приемка", "Распределение", "Сводная"), (RECEIPT, ALLOCATION, SUMMARY), sheets, strict=True
    ):
        sheet: Worksheet = workbook.create_sheet(name)
        sheet.freeze_panes = "A2"
        sheet.append(columns)
        for row in rows:
            cells = []
            for value in row:
                # Exact quantities can exceed Excel's 15 significant digit limit.
                literal = format(value, "f") if isinstance(value, Decimal) else value
                cell = WriteOnlyCell(sheet, value=str(literal) if literal is not None else None)
                cell.data_type = "s"
                cells.append(cell)
            sheet.append(cells)
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def decimal_or_none(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


async def receipt_export(
    session: AsyncSession, actor: UUID, scope: MaterialScope, *, search: str, status: str | None
) -> bytes:
    principal = await principal_for(session, actor, scope, MaterialPermission.VIEW)
    await MaterialAccess().require(session, principal, MaterialPermission.EXPORT, scope)
    restricted = scope.contractor_organization_id is not None
    if status not in {None, "", "missing"} or (restricted and status == "missing"):
        raise AccessDeniedError("Access denied")
    if principal.is_contractor and not restricted:
        raise AccessDeniedError("Access denied")
    project_name = await session.scalar(select(Project.name).where(Project.id == scope.project_id))
    object_name = await session.scalar(
        select(ConstructionObject.name).where(ConstructionObject.id == scope.object_id)
    )
    intake_rows: list[list[object]] = []
    allocation_rows: list[list[object]] = []
    summary: dict[UUID, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    unit_names: dict[UUID, tuple[str, str]] = {}
    last_coverage: dict[UUID, tuple[UUID, Decimal, Decimal]] = {}
    identifiers: set[UUID] = set()
    if not restricted:
        # A posted receipt export includes the same facts as the canonical receipt
        # detail. The requested scope must authorize confirming all selected rows.
        await MaterialAccess().require(
            session, principal, MaterialPermission.RECEIPT_CONFIRM, scope, historical=True
        )
        candidate = receipts(scope).subquery()
        counter = aliased(User)
        query = (
            select(
                MaterialReceipt,
                MaterialIntake,
                ReceiptDraftVersion,
                User.full_name,
                counter.full_name,
            )
            .join(candidate, candidate.c.receipt_id == MaterialReceipt.id)
            .join(MaterialIntake, MaterialIntake.id == MaterialReceipt.intake_id)
            .join(ReceiptDraftVersion, ReceiptDraftVersion.id == MaterialReceipt.draft_version_id)
            .join(User, User.id == MaterialReceipt.confirmed_by_id)
            .join(counter, counter.id == MaterialIntake.counted_by_id)
            .order_by(MaterialReceipt.created_at, MaterialReceipt.id)
            .limit(251)
        )
        if search:
            query = query.where(cast(MaterialIntake.id, String()).ilike(f"%{search}%"))
        if status == "missing":
            query = query.where(candidate.c.missing_documents.is_(True))
        posted = (await session.execute(query)).tuples().all()
        if len(posted) > 250:
            raise ValueError("Narrow the receipt export filter")
        drafts = [DraftInput.model_validate(version.payload) for _, _, version, _, _ in posted]
        material_ids = {line.material_id for draft in drafts for line in draft.lines}
        materials = {
            material.id: material
            for material in await session.scalars(
                select(Material).where(Material.id.in_(material_ids))
            )
        }
        unit_ids = {material.base_unit_id for material in materials.values()}
        unit_ids.update(line.source_unit_id for draft in drafts for line in draft.lines)
        units = {
            unit.id: unit
            for unit in await session.scalars(select(Unit).where(Unit.id.in_(unit_ids)))
        }
        suppliers = {
            org.id: org.name
            for org in await session.scalars(
                select(Organization).where(
                    Organization.id.in_({draft.supplier_id for draft in drafts})
                )
            )
        }
        locations = {
            location.id: location.name
            for location in await session.scalars(
                select(Location).where(
                    Location.id.in_({draft.receiving_location_id for draft in drafts})
                )
            )
        }
        order_lines: dict[UUID, UUID] = {}
        if scope.location_id is None:
            order_lines = {
                shipment_line: order_line
                for shipment_line, order_line in (
                    await session.execute(
                        select(
                            MaterialPlannedLine.shipment_line_id, MaterialPlannedLine.order_line_id
                        ).where(
                            MaterialPlannedLine.shipment_id.in_(
                                {
                                    intake.shipment_id
                                    for _, intake, _, _, _ in posted
                                    if intake.shipment_id
                                }
                            )
                        )
                    )
                ).tuples()
            }
        for (receipt, intake, _, receiver, counted_by), draft in zip(posted, drafts, strict=True):
            order_coverage = (receipt.confirmation or {}).get("order_coverage")
            confirmed = (receipt.confirmation or {}).get("lines")
            if not isinstance(confirmed, list):
                raise ValueError("Receipt confirmation is missing its quantities")
            identifiers.add(receipt.id)
            for fact, line in zip(confirmed, draft.lines, strict=True):
                material = materials.get(line.material_id)
                unit_id = UUID(fact["base_unit_id"])
                unit = units.get(unit_id)
                source_unit = units.get(line.source_unit_id)
                if material is None or unit is None or source_unit is None:
                    raise ValueError("Receipt catalog reference is missing")
                unit_names[unit_id] = (unit.symbol, unit.code)
                counts = summary[unit_id]
                accepted = Decimal(fact["accepted"])
                rejected = Decimal(fact["rejected"])
                counts["accepted"] += accepted
                counts["rejected"] += rejected
                planned = decimal_or_none(fact.get("planned"))
                received = decimal_or_none(fact.get("received"))
                shortage = decimal_or_none(fact.get("outstanding"))
                excess = (
                    max(received - planned, Decimal(0))
                    if (received is not None and planned is not None)
                    else None
                )
                if (
                    line.shipment_line_id is not None
                    and planned is not None
                    and shortage is not None
                ):
                    # Receipt coverage grows monotonically. created_at is a
                    # transaction timestamp and does not order concurrent postings.
                    previous = last_coverage.get(line.shipment_line_id)
                    if previous is None or shortage < previous[2]:
                        last_coverage[line.shipment_line_id] = (unit_id, planned, shortage)
                order = None
                if isinstance(order_coverage, dict) and line.shipment_line_id is not None:
                    order = order_coverage.get(str(order_lines.get(line.shipment_line_id)))
                conversion = fact.get("conversion")
                provenance = None
                if isinstance(conversion, dict):
                    provenance = (
                        f"{conversion['numerator']}/{conversion['denominator']}, "
                        f"v{conversion['version']}, {line.conversion_id}"
                    )
                intake_rows.append(
                    [
                        project_name,
                        object_name,
                        suppliers.get(draft.supplier_id),
                        receipt.id,
                        receipt.created_at.isoformat(),
                        receiver,
                        draft.handover_reference,
                        "; ".join(f"{item.kind} {item.reference}" for item in draft.evidence),
                        material.identity_key,
                        material.manufacturer,
                        material.model,
                        unit.symbol,
                        source_unit.symbol,
                        line.document_count,
                        provenance,
                        planned,
                        fact.get("documented"),
                        accepted,
                        shortage,
                        excess,
                        rejected,
                        locations.get(draft.receiving_location_id),
                        line.physical_count,
                        order.get("planned") if isinstance(order, dict) else None,
                        intake.counted_at.isoformat(),
                        counted_by,
                    ]
                )
        for unit_id, planned, shortage in last_coverage.values():
            summary[unit_id]["planned"] += planned
            summary[unit_id]["shortage"] += shortage
    item = MaterialSlice
    allocations = (
        select(
            item,
            MaterialLot,
            MaterialReceiptLine,
            Material,
            Unit,
            Location,
            Organization.name,
            purpose_status(),
        )
        .join(MaterialLot, MaterialLot.id == item.lot_id)
        .outerjoin(MaterialLotPurpose, MaterialLotPurpose.lot_id == MaterialLot.id)
        .join(MaterialReceiptLine, MaterialReceiptLine.id == MaterialLot.receipt_line_id)
        .join(Material, Material.id == MaterialReceiptLine.material_id)
        .join(Unit, Unit.id == Material.base_unit_id)
        .join(Location, Location.id == item.storage_location_id)
        .outerjoin(Organization, Organization.id == item.contractor_organization_id)
        .where(
            item.project_id == scope.project_id,
            item.object_id == scope.object_id,
            ~exists().where(MaterialEvent.source_slice_id == item.id),
        )
        .order_by(MaterialReceiptLine.receipt_id, MaterialReceiptLine.id, item.id)
        .limit(5001)
    )
    if restricted:
        if search:
            allocations = allocations.where(
                cast(MaterialReceiptLine.receipt_id, String()).ilike(f"%{search}%")
            )
    else:
        allocations = allocations.where(MaterialReceiptLine.receipt_id.in_(identifiers))
    portions = (await session.execute(visible_portions(allocations, scope))).tuples().all()
    if len(portions) > 5000:
        raise ValueError("Narrow the allocation export filter")
    for portion, lot, line_record, material, unit, storage, contractor, purpose in portions:
        unit_names[unit.id] = (unit.symbol, unit.code)
        if portion.custody in {"RETURNED_SUPPLIER", "RETIRED"}:
            quantity_kind = "departed"
        elif portion.contractor_organization_id is not None:
            quantity_kind = "allocated"
        else:
            quantity_kind = "reserve"
        summary[unit.id][quantity_kind] += portion.quantity
        allocation_rows.append(
            [
                project_name,
                object_name,
                line_record.receipt_id,
                line_record.id,
                lot.id,
                material.identity_key,
                material.model,
                unit.symbol,
                contractor,
                portion.quantity if quantity_kind == "allocated" else None,
                portion.quantity if quantity_kind == "reserve" else None,
                storage.name if portion.custody == "ON_SITE" else None,
                portion.inspection,
                portion.custody,
                portion.quantity if quantity_kind == "departed" else None,
                purpose,
            ]
        )
    summary_rows: list[list[object]] = [
        [
            *unit_names[unit_id],
            None if restricted else amounts["accepted"],
            amounts["allocated"],
            None if restricted else amounts["reserve"],
            None if restricted else amounts["rejected"],
            amounts.get("planned"),
            amounts.get("shortage"),
            amounts["departed"],
        ]
        for unit_id, amounts in sorted(summary.items(), key=lambda row: unit_names[row[0]][1])
    ]
    return await run_in_threadpool(render_receipts, (intake_rows, allocation_rows, summary_rows))

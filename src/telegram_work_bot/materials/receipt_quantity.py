"""Exact conversion and independent planned shipment/order coverage."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    Material,
    MaterialConversionVersion,
    MaterialOrder,
    MaterialOrderLine,
    MaterialPlannedLine,
    MaterialReceiptLine,
    MaterialShipmentLine,
    Unit,
)
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.receipt_schemas import (
    DraftInput,
    LotInput,
    ReceiptLineInput,
    RejectedPortion,
)
from telegram_work_bot.security.access import AccessDeniedError


@dataclass(frozen=True)
class PlannedContext:
    shipment_line: MaterialShipmentLine
    order_line: MaterialOrderLine
    placement: MaterialPlannedLine


@dataclass(frozen=True)
class LineQuantities:
    line: ReceiptLineInput
    counted: Decimal
    documented: Decimal | None
    rejected: Decimal
    accepted: Decimal
    base_unit_id: UUID
    conversion: MaterialConversionVersion | None


async def planned_contexts(
    session: AsyncSession,
    scope: MaterialScope,
    draft: DraftInput,
    *,
    lock_orders: bool = False,
) -> dict[UUID, PlannedContext]:
    ids = {line.shipment_line_id for line in draft.lines if line.shipment_line_id is not None}
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(MaterialShipmentLine, MaterialOrderLine, MaterialPlannedLine)
            .join(
                MaterialPlannedLine, MaterialPlannedLine.shipment_line_id == MaterialShipmentLine.id
            )
            .join(MaterialOrderLine, MaterialOrderLine.id == MaterialPlannedLine.order_line_id)
            .join(MaterialOrder, MaterialOrder.id == MaterialOrderLine.order_id)
            .where(
                MaterialShipmentLine.id.in_(ids),
                MaterialShipmentLine.shipment_id == draft.shipment_id,
                MaterialPlannedLine.project_id == scope.project_id,
                MaterialPlannedLine.object_id == scope.object_id,
                MaterialOrder.supplier_id == draft.supplier_id,
            )
            .order_by(MaterialOrderLine.id)
        )
    ).all()
    result = {
        row.MaterialShipmentLine.id: PlannedContext(
            row.MaterialShipmentLine,
            row.MaterialOrderLine,
            row.MaterialPlannedLine,
        )
        for row in rows
    }
    if set(result) != ids or any(
        item.shipment_line_id is not None
        and result[item.shipment_line_id].shipment_line.material_id != item.material_id
        for item in draft.lines
    ):
        raise AccessDeniedError("Access denied")
    if lock_orders:
        await session.execute(
            select(MaterialOrderLine.id)
            .where(MaterialOrderLine.id.in_({entry.order_line.id for entry in result.values()}))
            .order_by(MaterialOrderLine.id)
            .with_for_update()
        )
    return result


def normalized(raw: str, ratio: Fraction, increment: Decimal) -> Decimal:
    decimal = Decimal(raw)
    exponent = decimal.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -6:
        raise ValueError("Count exceeds the supported scale")
    exact = Fraction(decimal) * ratio
    scaled = exact * 10**6
    if scaled.denominator != 1 or exact >= 10**14 or exact % Fraction(increment):
        raise ValueError("Count cannot be expressed as an exact permitted base quantity")
    return Decimal(scaled.numerator).scaleb(-6)


async def quantities(
    session: AsyncSession, scope: MaterialScope, line: ReceiptLineInput
) -> LineQuantities:
    material = await session.get(Material, line.material_id)
    unit = await session.get(Unit, line.source_unit_id)
    if material is None or unit is None or unit.archived_at is not None:
        raise ValueError("Unknown material or source unit")
    for raw in (line.physical_count, line.document_count):
        if raw is not None and Fraction(Decimal(raw)) * 10**unit.quantity_scale % 1:
            raise ValueError("Count exceeds source unit precision")
    conversion = None
    ratio = Fraction(1)
    if line.source_unit_id != material.base_unit_id:
        conversion = (
            await session.get(MaterialConversionVersion, line.conversion_id)
            if line.conversion_id is not None
            else None
        )
        if (
            conversion is None
            or conversion.material_id != material.id
            or conversion.source_unit_id != unit.id
            or conversion.project_id != scope.project_id
            or conversion.object_id != scope.object_id
        ):
            raise ValueError("A verified conversion for this material and source unit is required")
        ratio = Fraction(conversion.numerator, conversion.denominator)
    elif line.conversion_id is not None:
        raise ValueError("Base units do not require a conversion")
    counted = normalized(line.physical_count, ratio, material.unit_increment)
    documented = (
        normalized(line.document_count, ratio, material.unit_increment)
        if line.document_count is not None
        else None
    )
    rejected = normalized(line.rejected_quantity, Fraction(1), material.unit_increment)
    if line.rejected_portions or (
        rejected and (material.batch_required or material.serial_required)
    ):
        if sum((part.quantity for part in line.rejected_portions), Decimal(0)) != rejected:
            raise ValueError("Rejected batch and serial portions must match the rejected count")
    portions: list[LotInput | RejectedPortion] = [*line.lots, *line.rejected_portions]
    for portion in portions:
        normalized(str(portion.quantity), Fraction(1), material.unit_increment)
        if (
            (material.batch_required and not portion.batch)
            or (material.serial_required and not portion.serial)
            or (
                portion.serial
                and (
                    portion.quantity != 1
                    or not material.indivisible
                    or material.unit_increment != 1
                )
            )
        ):
            raise ValueError("Invalid batch or serial provenance")
    accepted = sum((lot.quantity for lot in line.lots), Decimal(0))
    for lot in line.lots:
        for allocation in lot.allocations:
            normalized(str(allocation.quantity), Fraction(1), material.unit_increment)
    if accepted + rejected != counted:
        raise ValueError("Accepted plus rejected must equal the physical count")
    return LineQuantities(
        line, counted, documented, rejected, accepted, material.base_unit_id, conversion
    )


@dataclass(frozen=True)
class Coverage:
    before_lines: dict[UUID, Decimal]
    before_orders: dict[UUID, Decimal]
    after_lines: dict[UUID, Decimal]
    after_orders: dict[UUID, Decimal]
    excess: bool


async def coverage(
    session: AsyncSession,
    plans: dict[UUID, PlannedContext],
    checked: list[LineQuantities],
) -> Coverage:
    if not plans:
        return Coverage({}, {}, {}, {}, False)
    order_ids = {context.order_line.id for context in plans.values()}
    order_before = dict(
        (
            await session.execute(
                select(MaterialPlannedLine.order_line_id, func.sum(MaterialReceiptLine.quantity))
                .join(
                    MaterialReceiptLine,
                    MaterialReceiptLine.shipment_line_id == MaterialPlannedLine.shipment_line_id,
                )
                .where(MaterialPlannedLine.order_line_id.in_(order_ids))
                .group_by(MaterialPlannedLine.order_line_id)
            )
        )
        .tuples()
        .all()
    )
    line_before = dict(
        (
            await session.execute(
                select(MaterialReceiptLine.shipment_line_id, func.sum(MaterialReceiptLine.quantity))
                .where(MaterialReceiptLine.shipment_line_id.in_(plans))
                .group_by(MaterialReceiptLine.shipment_line_id)
            )
        )
        .tuples()
        .all()
    )
    line_add: dict[UUID, Decimal] = defaultdict(Decimal)
    order_add: dict[UUID, Decimal] = defaultdict(Decimal)
    for values in checked:
        if (line_id := values.line.shipment_line_id) is not None:
            line_add[line_id] += values.accepted
            order_add[plans[line_id].order_line.id] += values.accepted
    before_lines = {key: line_before.get(key, Decimal(0)) for key in plans}
    before_orders = {key: order_before.get(key, Decimal(0)) for key in order_ids}
    after_lines = {key: value + line_add[key] for key, value in before_lines.items()}
    after_orders = {key: value + order_add[key] for key, value in before_orders.items()}
    excess = any(
        (line_add[key] > 0 and after_lines[key] > context.shipment_line.quantity)
        or (
            order_add[context.order_line.id] > 0
            and after_orders[context.order_line.id] > context.order_line.quantity
        )
        for key, context in plans.items()
    )
    return Coverage(before_lines, before_orders, after_lines, after_orders, excess)

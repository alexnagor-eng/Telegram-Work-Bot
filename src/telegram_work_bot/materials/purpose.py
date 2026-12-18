"""Authoritative, append-only material lot classification."""

from typing import Literal

from sqlalchemy import String, case, func, select, type_coerce
from sqlalchemy.orm import aliased
from sqlalchemy.sql import ColumnElement

from telegram_work_bot.db.models import (
    MaterialEvent,
    MaterialLot,
    MaterialLotPurpose,
    MaterialSlice,
    WarehouseRecord,
)

LotPurpose = Literal["installation_material", "installation_equipment", "tool"]
INSTALLATION_PURPOSES = ("installation_material", "installation_equipment")


def confirmed_issue(lot_id: object, kind: str) -> ColumnElement[bool]:
    event = aliased(MaterialEvent)
    portion = aliased(MaterialSlice)
    return (
        select(WarehouseRecord.id)
        .join(event, event.id == WarehouseRecord.event_id)
        .join(portion, portion.id == WarehouseRecord.result_slice_id)
        .where(
            WarehouseRecord.lot_id == lot_id,
            WarehouseRecord.kind == "issue",
            event.lot_id == WarehouseRecord.lot_id,
            event.kind == "ISSUE",
            event.source_slice_id == WarehouseRecord.subject_id,
            portion.lot_id == WarehouseRecord.lot_id,
            portion.event_id == event.id,
            portion.custody == "WITH_CONTRACTOR",
            func.coalesce(WarehouseRecord.payload["purpose"].as_string(), "installation") == kind,
        )
        .correlate(MaterialLot)
        .exists()
    )


def purpose_status() -> ColumnElement[str]:
    """Flag conflicting historical issues without assigning unknown inventory."""
    return type_coerce(
        func.coalesce(
            MaterialLotPurpose.purpose,
            case(
                (
                    confirmed_issue(MaterialLot.id, "tool_custody")
                    & confirmed_issue(MaterialLot.id, "installation"),
                    "conflicting_history",
                ),
                else_="unresolved",
            ),
        ),
        String,
    )

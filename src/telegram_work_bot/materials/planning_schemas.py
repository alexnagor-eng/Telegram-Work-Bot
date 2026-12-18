"""Validated commands and immutable logistics snapshots."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field


def exact_input(value: object) -> Decimal | str | int:
    if isinstance(value, bool) or not isinstance(value, Decimal | str | int):
        raise ValueError("Provide exact decimals as strings or integers")
    return value


Quantity = Annotated[
    Decimal, BeforeValidator(exact_input), Field(gt=0, lt=10**14, decimal_places=6)
]
Label = Annotated[str, Field(min_length=1, max_length=255)]
Note = Annotated[str, Field(min_length=1, max_length=1000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class OrderLineInput(Input):
    material_id: UUID
    quantity: Quantity


class OrderInput(Input):
    supplier_id: UUID
    reference: Label
    lines: list[OrderLineInput] = Field(min_length=1, max_length=100)


class PlannedLineInput(Input):
    order_line_id: UUID
    quantity: Quantity
    contractor_id: UUID | None = None
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None


class ShipmentInput(Input):
    lines: list[PlannedLineInput] = Field(min_length=1, max_length=100)


class Dimensions(Input):
    length: Quantity
    width: Quantity
    height: Quantity


class Logistics(Input):
    delivery_user_id: UUID | None = None
    receiving_user_id: UUID | None = None
    storage_location_id: UUID | None = None
    storage_ready: bool | None = None
    vehicle_type: Label | None = None
    vehicle_contact: Label | None = None
    vehicle: Dimensions | None = None
    cargo: Dimensions | None = None
    cargo_weight: Quantity | None = Field(default=None, description="Total shipment weight")
    maximum_handling_unit_weight: Quantity | None = None
    elevator_load_weight: Quantity | None = None
    elevator_load_dimensions: Dimensions | None = None
    cargo_volume: Quantity | None = None
    pallets: int | None = Field(default=None, ge=0, le=100000)
    packages: int | None = Field(default=None, ge=0, le=100000)
    dock_required: bool | None = None
    elevator_required: bool | None = None
    unloading_personnel: int | None = Field(default=None, ge=0, le=10000)
    unloading_equipment: list[Label] | None = Field(default=None, max_length=32)
    unloading_resources_ready: bool | None = None
    permit_reference: Label | None = None
    permit_approved: bool | None = None
    authorization_reference: Label | None = None
    authorization_approved: bool | None = None


class Policy(Input):
    permit_required: bool
    authorization_required: bool
    dock_mandatory: bool = True
    elevator_mandatory: bool = True
    dock: Dimensions | None = None
    elevator: Dimensions | None = None
    elevator_capacity: Quantity | None = None
    preferred_vehicle_height: Quantity | None = None


class Versioned(Input):
    version: int = Field(ge=1)


class ChangeLogistics(Versioned):
    kind: Literal["logistics"]
    logistics: Logistics


class Schedule(Versioned):
    kind: Literal["schedule"]
    start: AwareDatetime
    end: AwareDatetime
    reason: Note


class Cancel(Versioned):
    kind: Literal["cancel"]
    reason: Note


class Evaluate(Versioned):
    kind: Literal["evaluate"]


class ExceptionApproval(Versioned):
    kind: Literal["approve_exception"]
    reason: Note
    evidence_reference: Label


class ActualEvent(Versioned):
    kind: Literal["arrived", "unloading_started", "unloading_completed"]
    occurred_at: AwareDatetime


ShipmentChange = Annotated[
    ChangeLogistics | Schedule | Cancel | Evaluate | ExceptionApproval | ActualEvent,
    Field(discriminator="kind"),
]

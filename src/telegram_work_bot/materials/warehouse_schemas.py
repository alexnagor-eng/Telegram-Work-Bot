"""Warehouse commands separate physical custody from acceptance and disputes."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from telegram_work_bot.materials.planning_schemas import Input, Label, Note, Quantity
from telegram_work_bot.materials.purpose import LotPurpose


class Movement(Input):
    kind: Literal["move"]
    source_id: UUID
    quantity: Quantity
    destination_id: UUID
    quarantine: bool = False
    reason: Note


class Issue(Input):
    kind: Literal["issue"]
    source_id: UUID
    quantity: Quantity
    recipient_id: UUID
    purpose: Literal["installation", "tool_custody"] = "installation"
    reason: Note
    evidence: Label


class Return(Input):
    kind: Literal["return"]
    source_id: UUID
    quantity: Quantity
    issue_id: UUID
    destination_id: UUID
    reason: Note
    evidence: Label


class SupplierReturn(Input):
    kind: Literal["supplier_return"]
    source_id: UUID
    quantity: Quantity
    supplier_id: UUID
    reason: Note
    evidence: Label


class Handover(Input):
    kind: Literal["ack", "dispute", "resolve"]
    record_id: UUID
    reason: Note
    evidence: Label


class Correction(Input):
    kind: Literal["propose_correction"]
    source_id: UUID
    direction: Literal["ADD", "REMOVE"]
    quantity: Quantity
    reason: Note
    evidence: Label


class ApproveCorrection(Input):
    kind: Literal["approve_correction"]
    record_id: UUID
    reason: Note
    evidence: Label


WarehouseAction = Annotated[
    Movement | Issue | Return | SupplierReturn | Handover | Correction | ApproveCorrection,
    Field(discriminator="kind"),
]


class LotClassification(Input):
    purpose: LotPurpose
    evidence: Note

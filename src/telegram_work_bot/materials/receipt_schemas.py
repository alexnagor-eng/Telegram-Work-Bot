"""Manual receipt input and immutable evidence references."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from telegram_work_bot.materials.planning_schemas import Input, Label, Note, Quantity
from telegram_work_bot.materials.purpose import LotPurpose

EvidenceText = Annotated[str, Field(min_length=1, max_length=500)]


def count_text(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int | Decimal):
        raise ValueError("Provide count as exact decimal text or integer")
    raw = str(value).strip()
    if len(raw) > 128:
        raise ValueError("Quantity representation is too long")
    try:
        count = Decimal(raw)
    except InvalidOperation as error:
        raise ValueError("Invalid source count") from error
    if not count.is_finite() or count < 0 or count >= Decimal(10**14):
        raise ValueError("Invalid source count")
    exponent = count.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -6:
        raise ValueError("Invalid source scale")
    return raw


Count = Annotated[str, BeforeValidator(count_text)]


class Evidence(Input):
    kind: Literal["UPD", "TTN", "TN", "TORG-12", "INVOICE", "PACKING_LIST", "OTHER"]
    reference: Label
    provenance: Literal["ORIGINAL", "COPY", "EXTERNAL_ORIGINAL"]
    source: EvidenceText

    def key(self) -> str:
        return f"{self.kind}:{self.reference.casefold()}"


class Recipient(Input):
    contractor_id: UUID
    destination_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None


class Split(Recipient):
    quantity: Quantity


class RejectedPortion(Input):
    quantity: Quantity
    batch: Label | None = None
    serial: Label | None = None


class MeasuredCount(Input):
    material_id: UUID
    base_quantity: Count


class LotInput(Input):
    quantity: Quantity
    purpose: LotPurpose | None = None
    purpose_evidence: Note | None = None
    damaged: bool = False
    batch: Label | None = None
    serial: Label | None = None
    allocations: list[Split] = Field(default_factory=list, max_length=32)

    @model_serializer(mode="wrap")
    def persisted(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data: dict[str, object] = handler(self)
        # Keep the canonical digest and draft shape of pre-classification requests.
        if self.purpose is None:
            data.pop("purpose", None)
            data.pop("purpose_evidence", None)
        return data

    @model_validator(mode="after")
    def conserved(self) -> Self:
        if (self.purpose is None) != (self.purpose_evidence is None):
            raise ValueError("Lot classification requires evidence")
        if sum((portion.quantity for portion in self.allocations), Decimal(0)) > self.quantity:
            raise ValueError("Allocation exceeds the accepted lot")
        return self


class ReceiptLineInput(Input):
    material_id: UUID
    shipment_line_id: UUID | None = None
    source_unit_id: UUID
    physical_count: Count
    document_count: Count | None = None
    conversion_id: UUID | None = None
    rejected_quantity: Count = "0"
    rejected_portions: list[RejectedPortion] = Field(default_factory=list, max_length=100)
    discrepancy_reason: Note | None = None
    lots: list[LotInput] = Field(default_factory=list, max_length=100)


class DraftInput(Input):
    supplier_id: UUID
    shipment_id: UUID | None = None
    handover_reference: Label
    handover_evidence: EvidenceText
    counted_at: AwareDatetime
    receiving_location_id: UUID
    owner_organization_id: UUID
    evidence: list[Evidence] = Field(default_factory=list, max_length=32)
    missing_documents: bool
    distinct_count_reason: Note | None = None
    reviewed_intake_ids: list[UUID] = Field(default_factory=list, max_length=128)
    reviewed_counts_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    unplanned_reason: Note | None = None
    default_allocation: Recipient | None = None
    measurements: list[MeasuredCount] = Field(min_length=1, max_length=100)
    lines: list[ReceiptLineInput] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.reviewed_intake_ids and self.reviewed_counts_digest is not None:
            raise ValueError("Provide either reviewed IDs or a review digest")
        planned_ids = [line.shipment_line_id for line in self.lines if line.shipment_line_id]
        if len(planned_ids) != len(set(planned_ids)) or (planned_ids and self.shipment_id is None):
            raise ValueError("Supply each planned shipment line once")
        if len(planned_ids) != len(self.lines) and self.unplanned_reason is None:
            raise ValueError("Unplanned lines require a reason")
        keys = [document.key() for document in self.evidence]
        if len(keys) != len(set(keys)) or (not keys and not self.missing_documents):
            raise ValueError("Declare documentary references or their absence")
        lots = [lot for line in self.lines for lot in line.lots]
        if len({item.material_id for item in self.measurements}) != len(self.measurements):
            raise ValueError("A measured count is required once per material")
        if (
            len(lots) + sum(len(line.rejected_portions) for line in self.lines) > 200
            or sum(len(lot.allocations) for lot in lots) > 512
        ):
            raise ValueError("Receipt exceeds lot or allocation limits")
        return self


class RevisionInput(Input):
    version: int = Field(ge=1)
    draft: DraftInput


class ConfirmInput(Input):
    version: int = Field(ge=1)


class ApprovalInput(ConfirmInput):
    coverage_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: Note
    evidence: EvidenceText


class ConversionInput(Input):
    material_id: UUID
    source_unit_id: UUID
    numerator: int = Field(strict=True, gt=0, le=10**12)
    denominator: int = Field(strict=True, gt=0, le=10**12)
    evidence: EvidenceText


class ReallocationInput(Input):
    contractor_id: UUID | None = None
    destination_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    quantity: Quantity

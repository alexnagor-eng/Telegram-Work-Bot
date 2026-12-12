"""Strict M05 production commands."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Quantity = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=6)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreationLineCommand(Command):
    source_row_id: UUID | None = None
    split_ordinal: int = Field(default=1, ge=1, le=10000)
    location_id: UUID
    section_id: UUID
    system_id: UUID
    unit_id: UUID
    contractor_organization_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=1000)
    characteristic: str | None = Field(default=None, max_length=10000)
    planned_start_date: date | None = None
    planned_end_date: date | None = None
    photo_required: bool = False
    quantity: Quantity
    over_allocation: bool = False
    over_allocation_reason: str | None = Field(default=None, min_length=1, max_length=128)
    over_allocation_comment: str | None = Field(default=None, min_length=1, max_length=4000)
    similar_acknowledged: bool = False

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.planned_start_date and self.planned_end_date:
            if self.planned_end_date < self.planned_start_date:
                raise ValueError("planned_end_date must not precede planned_start_date")
        evidence = (
            self.over_allocation_reason is not None or self.over_allocation_comment is not None
        )
        if self.over_allocation != evidence:
            raise ValueError("Over-allocation flag, reason and comment must be supplied together")
        if self.over_allocation and not (
            self.over_allocation_reason and self.over_allocation_comment
        ):
            raise ValueError("Over-allocation reason and comment are required")
        return self


class CreationPreviewCommand(Command):
    project_id: UUID
    object_id: UUID
    mode: Literal["IMPORTED", "MANUAL"]
    document_version_id: UUID | None = None
    lines: tuple[CreationLineCommand, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def provenance(self) -> Self:
        if self.mode == "IMPORTED":
            if self.document_version_id is None or any(
                line.source_row_id is None for line in self.lines
            ):
                raise ValueError("Imported preview requires a version and SourceRow on every line")
        elif self.document_version_id is not None or any(
            line.source_row_id is not None for line in self.lines
        ):
            raise ValueError("Manual preview cannot reference source provenance")
        if self.mode == "MANUAL" and any(line.name is None for line in self.lines):
            raise ValueError("Manual preview requires a name on every line")
        return self


class CreationConfirmCommand(Command):
    preview_token: UUID
    expected_lock_version: int = Field(ge=1)
    line_tokens: tuple[UUID, ...] = Field(min_length=1, max_length=200)
    confirm: Literal[True]


class WorkItemUpdateCommand(Command):
    expected_lock_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=1000)
    characteristic: str | None = Field(default=None, max_length=10000)
    planned_start_date: date | None = None
    planned_end_date: date | None = None
    photo_required: bool | None = None
    contractor_organization_id: UUID | None = None

    @model_validator(mode="after")
    def has_change(self) -> Self:
        if not self.model_fields_set - {"expected_lock_version"}:
            raise ValueError("At least one mutable field is required")
        if self.planned_start_date and self.planned_end_date:
            if self.planned_end_date < self.planned_start_date:
                raise ValueError("planned_end_date must not precede planned_start_date")
        return self


class TerminalCommand(Command):
    expected_lock_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=4000)


ReconciliationDecision = Literal[
    "ACKNOWLEDGE_NO_CHANGE",
    "UPDATE_WORKITEM_FIELDS",
    "CREATE_ADDITIONAL_WORKITEMS",
    "CLOSE_WORKITEM",
    "CANCEL_WORKITEM",
    "REPLACE_ALLOCATION",
]


class ReconciliationLineCommand(Command):
    old_source_row_id: UUID | None = None
    new_source_row_id: UUID | None = None
    work_item_id: UUID | None = None
    decision: ReconciliationDecision
    old_allocation_id: UUID | None = None
    quantity: Quantity | None = None
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    unit_id: UUID | None = None
    contractor_organization_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=1000)
    reason: str | None = Field(default=None, min_length=1, max_length=4000)
    over_allocation: bool = False
    over_allocation_reason: str | None = Field(default=None, min_length=1, max_length=128)
    over_allocation_comment: str | None = Field(default=None, min_length=1, max_length=4000)

    @model_validator(mode="after")
    def decision_links(self) -> Self:
        if self.decision == "ACKNOWLEDGE_NO_CHANGE" and not (
            self.old_source_row_id or self.new_source_row_id
        ):
            raise ValueError("Acknowledgement requires source provenance")
        if self.decision == "CREATE_ADDITIONAL_WORKITEMS" and (
            self.new_source_row_id is None
            or self.quantity is None
            or self.location_id is None
            or self.section_id is None
            or self.system_id is None
            or self.unit_id is None
        ):
            raise ValueError("Additional creation requires SourceRow, target context and quantity")
        if self.decision == "UPDATE_WORKITEM_FIELDS" and not (
            self.old_source_row_id and self.new_source_row_id and self.work_item_id
        ):
            raise ValueError("Field update requires old/new SourceRows and WorkItem")
        if self.decision in {"CLOSE_WORKITEM", "CANCEL_WORKITEM", "REPLACE_ALLOCATION"}:
            if not (self.old_source_row_id and self.work_item_id and self.old_allocation_id):
                raise ValueError("Decision requires old allocation provenance")
            if not self.reason:
                raise ValueError("Decision reason is required")
        if self.decision == "REPLACE_ALLOCATION" and not (self.new_source_row_id and self.quantity):
            raise ValueError("Replacement requires new SourceRow and quantity")
        evidence = (
            self.over_allocation_reason is not None or self.over_allocation_comment is not None
        )
        if self.over_allocation != evidence:
            raise ValueError("Over-allocation flag, reason and comment must be supplied together")
        if self.over_allocation and not (
            self.over_allocation_reason and self.over_allocation_comment
        ):
            raise ValueError("Over-allocation reason and comment are required")
        return self


class ReconciliationPreviewCommand(Command):
    project_id: UUID
    object_id: UUID
    old_document_version_id: UUID
    new_document_version_id: UUID
    reason: str | None = Field(default=None, max_length=4000)
    lines: tuple[ReconciliationLineCommand, ...] = Field(min_length=1, max_length=200)


class ReconciliationConfirmCommand(Command):
    preview_token: UUID
    expected_lock_version: int = Field(ge=1)
    line_tokens: tuple[UUID, ...] = Field(min_length=1, max_length=200)
    confirm: Literal[True]

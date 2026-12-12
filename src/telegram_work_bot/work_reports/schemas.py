"""Strict M06 work-report commands."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Quantity = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=6)]
LaborHours = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DraftValues(Command):
    performed_on: date
    quantity: Quantity
    crew_size: int | None = Field(default=None, gt=0)
    labor_hours: LaborHours | None = None
    contractor_organization_id: UUID | None = None
    crew_name: str | None = Field(default=None, min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=10_000)

    @field_validator("crew_name", "comment", mode="before")
    @classmethod
    def normalize_blank_values(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value


class CreateDraftCommand(DraftValues):
    allocation_id: UUID


class UpdateDraftCommand(Command):
    expected_lock_version: int = Field(ge=1)
    performed_on: date | None = None
    quantity: Quantity | None = None
    crew_size: int | None = Field(default=None, gt=0)
    labor_hours: LaborHours | None = None
    contractor_organization_id: UUID | None = None
    crew_name: str | None = Field(default=None, min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=10_000)

    @field_validator("performed_on", "quantity", mode="before")
    @classmethod
    def reject_null_required_fields(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("Field cannot be null")
        return value

    @field_validator("crew_name", "comment", mode="before")
    @classmethod
    def normalize_blank_values(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if not self.model_fields_set - {"expected_lock_version"}:
            raise ValueError("At least one draft field is required")
        return self


class SubmitCommand(Command):
    expected_lock_version: int = Field(ge=1)
    duplicate_acknowledgement: str | None = Field(default=None, min_length=64, max_length=64)
    confirm: Literal[True]


class CancelDraftCommand(Command):
    expected_lock_version: int = Field(ge=1)
    confirm: Literal[True]


class EligibleWorkItemsQuery(Command):
    object_id: UUID | None = None
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    limit: int = Field(default=100, ge=1, le=200)
    offset: int = Field(default=0, ge=0)

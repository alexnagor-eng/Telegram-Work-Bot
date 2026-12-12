"""Strict commands and durable preview representation."""

from __future__ import annotations

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIELDS = frozenset(
    {
        "external_code",
        "name",
        "characteristic",
        "raw_section",
        "raw_system",
        "raw_location",
        "raw_unit",
        "planned_quantity",
        "unit_price",
        "amount",
    }
)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DocumentCommand(Command):
    project_id: UUID
    object_id: UUID
    document_code: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=500)
    kind: Literal["VOR", "ESTIMATE", "OTHER"] = "VOR"


class MappingCommand(Command):
    project_id: UUID
    name: str = Field(min_length=1, max_length=255)
    document_kind: Literal["VOR", "ESTIMATE", "OTHER"] = "VOR"
    sheet_name: str = Field(min_length=1, max_length=255)
    header_row: int = Field(ge=1, le=100000)
    column_mapping: dict[str, Annotated[int, Field(strict=True, ge=1, le=256)]]

    @model_validator(mode="after")
    def valid_mapping(self) -> Self:
        mapping = self.column_mapping
        if not {"name", "raw_unit", "planned_quantity"} <= mapping.keys():
            raise ValueError("Map name, raw_unit and planned_quantity")
        if not mapping.keys() <= FIELDS:
            raise ValueError("Unknown mapping field")
        if any(type(column) is not int or not 1 <= column <= 256 for column in mapping.values()):
            raise ValueError("Columns must be integers between 1 and 256")
        if len(set(mapping.values())) != len(mapping):
            raise ValueError("Each source column may be mapped only once")
        return self


class PreviewCommand(Command):
    mapping_id: UUID
    idempotency_key: UUID


class ReviewCommand(Command):
    lock_version: int = Field(ge=1)
    excluded_rows: list[int] = Field(default_factory=list, max_length=100000)
    manual_matches: dict[int, UUID] = Field(default_factory=dict)
    new_rows: list[int] = Field(default_factory=list, max_length=100000)


class ConfirmCommand(Command):
    lock_version: int = Field(ge=1)
    idempotency_key: UUID
    confirmed: Literal[True]


class Issue(BaseModel):
    field: str
    code: str
    message: str


class Candidate(BaseModel):
    excel_row_number: int
    values: dict[str, str | None]
    original: dict[str, str | None]
    row_hash: str
    errors: list[Issue] = Field(default_factory=list)
    duplicate: bool = False
    excluded: bool = False
    previous_source_row_id: UUID | None = None
    change_type: str = "NEW"
    match_method: str = "NONE"
    changed_fields: list[str] = Field(default_factory=list)

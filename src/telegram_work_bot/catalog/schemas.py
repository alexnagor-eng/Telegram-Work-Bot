"""Strict, transport-independent M03 command validation."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Code = Annotated[str, Field(min_length=1, max_length=64)]
Name = Annotated[str, Field(min_length=1, max_length=255)]
LocationType = Literal[
    "BUILDING",
    "STRUCTURE",
    "SECTION",
    "FLOOR",
    "LEVEL",
    "ROOM",
    "ZONE",
    "AXES",
    "TECHNICAL_ZONE",
    "OUTDOOR",
    "CUSTOM",
]
ProjectStatus = Literal["DRAFT", "ACTIVE", "PAUSED", "COMPLETED"]
OrganizationKind = Literal[
    "OWNER", "GENERAL_CONTRACTOR", "CONTRACTOR", "SUBCONTRACTOR", "DESIGNER", "SUPPLIER", "OTHER"
]
LOCATION_TYPES = (
    ("BUILDING", "корпус"),
    ("STRUCTURE", "строение"),
    ("SECTION", "секция"),
    ("FLOOR", "этаж"),
    ("LEVEL", "уровень"),
    ("ROOM", "помещение"),
    ("ZONE", "зона"),
    ("AXES", "оси"),
    ("TECHNICAL_ZONE", "техническая зона"),
    ("OUTDOOR", "наружная территория"),
    ("CUSTOM", "пользовательский тип"),
)


class EntityKind(StrEnum):
    PROJECT = "projects"
    OBJECT = "objects"
    LOCATION = "locations"
    SECTION = "sections"
    SYSTEM = "systems"
    UNIT = "units"
    ORGANIZATION = "organizations"


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NamedCreate(Command):
    code: Code
    name: Name


class VersionCommand(Command):
    lock_version: int = Field(ge=1, le=2_147_483_647, strict=True)


class NamedUpdate(VersionCommand):
    code: Code | None = None
    name: Name | None = None


class ProjectCreate(NamedCreate):
    owner_organization_id: UUID
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    status: ProjectStatus = "DRAFT"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("Unknown IANA timezone") from error
        return value

    @model_validator(mode="after")
    def valid_dates(self) -> Self:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must not precede start date")
        return self


class ProjectUpdate(NamedUpdate):
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    start_date: date | None = None
    end_date: date | None = None
    status: ProjectStatus | None = None


class ObjectCreate(NamedCreate):
    project_id: UUID
    address: str | None = Field(default=None, max_length=500)


class ObjectUpdate(NamedUpdate):
    address: str | None = Field(default=None, max_length=500)


class LocationCreate(NamedCreate):
    object_id: UUID
    parent_id: UUID | None = None
    location_type: LocationType
    custom_type: str | None = Field(default=None, min_length=1, max_length=128)
    sort_order: int = Field(default=0, ge=-2_147_483_648, le=2_147_483_647, strict=True)

    @model_validator(mode="after")
    def valid_custom_type(self) -> Self:
        if (self.location_type == "CUSTOM") != (self.custom_type is not None):
            raise ValueError("CUSTOM requires a label; other location types forbid it")
        return self


class LocationUpdate(NamedUpdate):
    parent_id: UUID | None = None
    location_type: LocationType | None = None
    custom_type: str | None = Field(default=None, min_length=1, max_length=128)
    sort_order: int | None = Field(default=None, ge=-2_147_483_648, le=2_147_483_647, strict=True)


class SectionCreate(NamedCreate):
    project_id: UUID


class SectionUpdate(NamedUpdate):
    pass


class SystemCreate(NamedCreate):
    section_id: UUID


class SystemUpdate(NamedUpdate):
    pass


class UnitCreate(NamedCreate):
    symbol: str = Field(min_length=1, max_length=32)
    quantity_scale: int = Field(default=3, ge=0, le=6, strict=True)


class UnitUpdate(NamedUpdate):
    symbol: str | None = Field(default=None, min_length=1, max_length=32)
    quantity_scale: int | None = Field(default=None, ge=0, le=6, strict=True)


class OrganizationCreate(NamedCreate):
    parent_id: UUID | None = None
    legal_name: str | None = Field(default=None, max_length=500)
    kind: OrganizationKind = "OTHER"
    tax_id: str | None = Field(default=None, min_length=1, max_length=32)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)


class OrganizationUpdate(NamedUpdate):
    legal_name: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    tax_id: str | None = Field(default=None, min_length=1, max_length=32)


CREATE_SCHEMAS: dict[EntityKind, type[NamedCreate]] = {
    EntityKind.PROJECT: ProjectCreate,
    EntityKind.OBJECT: ObjectCreate,
    EntityKind.LOCATION: LocationCreate,
    EntityKind.SECTION: SectionCreate,
    EntityKind.SYSTEM: SystemCreate,
    EntityKind.UNIT: UnitCreate,
    EntityKind.ORGANIZATION: OrganizationCreate,
}
UPDATE_SCHEMAS: dict[EntityKind, type[NamedUpdate]] = {
    EntityKind.PROJECT: ProjectUpdate,
    EntityKind.OBJECT: ObjectUpdate,
    EntityKind.LOCATION: LocationUpdate,
    EntityKind.SECTION: SectionUpdate,
    EntityKind.SYSTEM: SystemUpdate,
    EntityKind.UNIT: UnitUpdate,
    EntityKind.ORGANIZATION: OrganizationUpdate,
}

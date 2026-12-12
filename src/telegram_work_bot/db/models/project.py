"""Project hierarchy and reference dictionaries."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import (
    ArchiveMixin,
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Project(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        UniqueConstraint("owner_organization_id", "code"),
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date", name="date_interval"
        ),
        CheckConstraint(
            "status IN ('DRAFT', 'ACTIVE', 'PAUSED', 'COMPLETED', 'ARCHIVED')",
            name="status_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    owner_organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", server_default="DRAFT")


class ConstructionObject(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "objects"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        UniqueConstraint("project_id", "code"),
        UniqueConstraint("id", "project_id"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    address: Mapped[str | None] = mapped_column(String(500))


class Location(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "locations"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        ForeignKeyConstraint(
            ["parent_id", "object_id"],
            ["locations.id", "locations.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "object_id"),
        UniqueConstraint("object_id", "parent_id", "code", postgresql_nulls_not_distinct=True),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        CheckConstraint(
            "location_type IN ('BUILDING', 'STRUCTURE', 'SECTION', 'FLOOR', 'LEVEL', "
            "'ROOM', 'ZONE', 'AXES', 'TECHNICAL_ZONE', 'OUTDOOR', 'CUSTOM')",
            name="type_allowed",
        ),
        CheckConstraint(
            "(location_type = 'CUSTOM' AND custom_type IS NOT NULL AND "
            "btrim(custom_type) <> '') OR (location_type <> 'CUSTOM' AND custom_type IS NULL)",
            name="custom_type_consistent",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    object_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("objects.id", ondelete="RESTRICT")
    )
    parent_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    location_type: Mapped[str] = mapped_column(String(32))
    custom_type: Mapped[str | None] = mapped_column(String(128))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


Index("ix_locations_object_parent", Location.object_id, Location.parent_id)


class Section(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "sections"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        UniqueConstraint("project_id", "code"),
        UniqueConstraint("id", "project_id"),
    )

    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))


class WorkSystem(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "systems"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        UniqueConstraint("section_id", "code"),
        UniqueConstraint("id", "section_id"),
    )

    section_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sections.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))


class Unit(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "units"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
        CheckConstraint("btrim(symbol) <> ''", name="symbol_nonblank"),
        CheckConstraint("quantity_scale BETWEEN 0 AND 6", name="quantity_scale_range"),
    )

    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    symbol: Mapped[str] = mapped_column(String(32))
    quantity_scale: Mapped[int] = mapped_column(SmallInteger, default=3, server_default="3")

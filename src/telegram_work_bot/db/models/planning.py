"""Additive planning records alongside the immutable M13 receipt foundation."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from telegram_work_bot.db.models.materials import (
    ObjectScope,
    ScopedPlacement,
    exact_quantity,
    object_scope,
    placement_constraints,
)


class MaterialOrderLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_order_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id", "object_id"],
            ["material_orders.id", "material_orders.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "order_id", "object_id", "material_id"),
        exact_quantity("quantity"),
    )
    order_id: Mapped[UUID] = mapped_column(index=True)
    object_id: Mapped[UUID] = mapped_column()
    material_id: Mapped[UUID] = mapped_column(ForeignKey("materials.id", ondelete="RESTRICT"))
    quantity: Mapped[Decimal] = mapped_column(Numeric())


class MaterialPlannedLine(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, ScopedPlacement, Base):
    __tablename__ = "material_planned_lines"
    __table_args__ = (
        object_scope(),
        *placement_constraints(),
        ForeignKeyConstraint(
            ["order_line_id", "order_id", "object_id", "material_id"],
            [
                "material_order_lines.id",
                "material_order_lines.order_id",
                "material_order_lines.object_id",
                "material_order_lines.material_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["shipment_line_id", "shipment_id", "material_id"],
            [
                "material_shipment_lines.id",
                "material_shipment_lines.shipment_id",
                "material_shipment_lines.material_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("shipment_line_id"),
    )
    shipment_id: Mapped[UUID] = mapped_column(index=True)
    shipment_line_id: Mapped[UUID] = mapped_column()
    order_line_id: Mapped[UUID] = mapped_column(index=True)
    order_id: Mapped[UUID] = mapped_column()
    material_id: Mapped[UUID] = mapped_column()


class MaterialPlanningEvent(UUIDPrimaryKeyMixin, TimestampMixin, ObjectScope, Base):
    __tablename__ = "material_planning_events"
    __table_args__ = (
        object_scope(),
        ForeignKeyConstraint(
            ["shipment_id", "object_id"],
            ["material_shipments.id", "material_shipments.object_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("project_id", "object_id", "kind", "command_key"),
        UniqueConstraint("shipment_id", "version"),
        UniqueConstraint("object_id", "policy_version"),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="digest_sha256"),
        CheckConstraint(
            "(shipment_id IS NULL) = (version IS NULL) AND "
            "(version IS NULL OR version > 0) AND (policy_version IS NULL OR policy_version > 0)",
            name="version_shape",
        ),
        CheckConstraint(
            "(kind = 'policy') = (policy_version IS NOT NULL) AND "
            "((kind IN ('policy', 'order')) = (shipment_id IS NULL))",
            name="event_shape",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
    )
    shipment_id: Mapped[UUID | None] = mapped_column()
    version: Mapped[int | None] = mapped_column(Integer)
    policy_version: Mapped[int | None] = mapped_column(Integer)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    command_key: Mapped[UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(String(32))
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)

"""Authorized persistence primitives for current lot portions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    Material,
    MaterialCommand,
    MaterialEvent,
    MaterialLot,
    MaterialSlice,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService


class AllocationConflictError(ValueError):
    """The source or command no longer permits the requested split."""


@dataclass(frozen=True)
class Allocate:
    source_slice_id: UUID
    command_key: UUID
    quantity: Decimal
    contractor_id: UUID | None
    destination_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None

    def digest(self) -> str:
        value = format(self.quantity, "f")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        fields = (
            self.source_slice_id,
            value,
            self.contractor_id,
            self.destination_id,
            self.section_id,
            self.system_id,
        )
        return hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()


class MaterialAllocation:
    def __init__(self) -> None:
        self.access = MaterialAccess()

    async def get_current(
        self, session: AsyncSession, actor_id: UUID, slice_id: UUID
    ) -> MaterialSlice:
        source = await self._source(session, slice_id)
        await self.access.lock_scope(session, source.project_id, source.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        await self.require_slice(session, actor, MaterialPermission.VIEW, source)
        if await self._superseded(session, source.id):
            raise AccessDeniedError("Access denied")
        return source

    async def allocate(self, session: AsyncSession, actor_id: UUID, command: Allocate) -> UUID:
        if command.contractor_id is None and any(
            (command.destination_id, command.section_id, command.system_id)
        ):
            raise ValueError("Reserve cannot have an installation destination")
        quantity = command.quantity
        if (
            not isinstance(quantity, Decimal)
            or not quantity.is_finite()
            or quantity <= 0
            or quantity >= Decimal("100000000000000")
            or (isinstance(exponent := quantity.as_tuple().exponent, int) and exponent < -6)
        ):
            raise ValueError("Invalid material quantity")
        source = await self._source(session, command.source_slice_id)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"m13:{source.project_id}:{source.object_id}:ALLOCATE:{command.command_key}"},
        )
        await self.access.lock_scope(session, source.project_id, source.object_id)
        await self.access.lock_principals(session, actor_id)
        lot = await session.get(MaterialLot, source.lot_id, with_for_update=True)
        if lot is None:
            raise AccessDeniedError("Access denied")
        actor = await self.access.principal(session, actor_id)
        await self.require_slice(session, actor, MaterialPermission.ALLOCATION_MANAGE, source)
        requested = MaterialSlice(
            lot_id=lot.id,
            project_id=lot.project_id,
            object_id=lot.object_id,
            quantity=quantity,
            contractor_organization_id=command.contractor_id,
            location_id=command.destination_id,
            section_id=command.section_id,
            system_id=command.system_id,
            storage_location_id=source.storage_location_id,
        )
        await self.require_slice(session, actor, MaterialPermission.ALLOCATION_MANAGE, requested)
        previous = await session.scalar(
            select(MaterialCommand).where(
                MaterialCommand.project_id == source.project_id,
                MaterialCommand.object_id == source.object_id,
                MaterialCommand.operation == "ALLOCATE",
                MaterialCommand.command_key == command.command_key,
            )
        )
        digest = command.digest()
        if previous is not None:
            if (
                previous.actor_id != actor_id
                or previous.input_digest != digest
                or previous.result_slice_id is None
            ):
                raise AllocationConflictError("Command conflict")
            result = await self._source(session, previous.result_slice_id)
            event = await session.get(MaterialEvent, result.event_id)
            if event is None or event.actor_id != actor_id or event.source_slice_id != source.id:
                raise AllocationConflictError("Command conflict")
            await self.require_slice(session, actor, MaterialPermission.ALLOCATION_MANAGE, result)
            if (
                result.quantity != quantity
                or result.contractor_organization_id != command.contractor_id
                or result.location_id != command.destination_id
                or result.section_id != command.section_id
                or result.system_id != command.system_id
            ):
                raise AllocationConflictError("Command conflict")
            return result.id
        if (
            source.custody != "ON_SITE"
            or await self._superseded(session, source.id)
            or quantity > source.quantity
        ):
            raise AllocationConflictError("Source quantity is unavailable")
        increment = await session.scalar(
            select(Material.unit_increment).where(Material.id == lot.material_id)
        )
        if increment is None or quantity % increment != 0:
            raise ValueError("Quantity does not match the permitted unit increment")

        event = await self.split_current(session, actor_id, source, [requested])
        session.add(
            MaterialCommand(
                project_id=source.project_id,
                object_id=source.object_id,
                actor_id=actor_id,
                operation="ALLOCATE",
                command_key=command.command_key,
                input_digest=digest,
                result_slice_id=requested.id,
            )
        )
        AuditService.record(
            session,
            action="MATERIAL_ALLOCATE",
            entity_type="MATERIAL_SLICE",
            actor_user_id=actor_id,
            entity_id=requested.id,
            project_id=source.project_id,
            details={"source_slice_id": source.id, "event_id": event.id},
        )
        await session.flush()
        return requested.id

    @staticmethod
    async def split_current(
        session: AsyncSession,
        actor_id: UUID,
        source: MaterialSlice,
        requested: Sequence[MaterialSlice],
    ) -> MaterialEvent:
        """Persist a split of a locked, authorized source and preserve its remainder."""
        allocated = sum((portion.quantity for portion in requested), Decimal(0))
        if (
            not requested
            or allocated > source.quantity
            or any(
                portion.quantity <= 0 or portion.lot_id != source.lot_id for portion in requested
            )
        ):
            raise AllocationConflictError("Invalid source partition")
        event = MaterialEvent(
            lot_id=source.lot_id, source_slice_id=source.id, actor_id=actor_id, kind="ALLOCATE"
        )
        session.add(event)
        await session.flush()
        for portion in requested:
            portion.event_id = event.id
            portion.inspection = source.inspection
            session.add(portion)
        if allocated < source.quantity:
            session.add(
                MaterialSlice(
                    event_id=event.id,
                    lot_id=source.lot_id,
                    project_id=source.project_id,
                    object_id=source.object_id,
                    quantity=source.quantity - allocated,
                    contractor_organization_id=source.contractor_organization_id,
                    inspection=source.inspection,
                    storage_location_id=source.storage_location_id,
                    location_id=source.location_id,
                    section_id=source.section_id,
                    system_id=source.system_id,
                )
            )
        await session.flush()
        return event

    async def require_slice(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        portion: MaterialSlice,
    ) -> None:
        scope = MaterialScope(
            portion.project_id,
            portion.object_id,
            portion.storage_location_id,
            portion.section_id,
            portion.system_id,
            portion.contractor_organization_id,
        )
        await self.access.require(session, actor, permission, scope)
        if portion.location_id is not None and portion.location_id != portion.storage_location_id:
            await self.access.require(
                session,
                actor,
                permission,
                MaterialScope(
                    scope.project_id,
                    scope.object_id,
                    portion.location_id,
                    scope.section_id,
                    scope.system_id,
                    scope.contractor_organization_id,
                ),
            )

    @staticmethod
    async def _source(session: AsyncSession, slice_id: UUID) -> MaterialSlice:
        source = await session.get(MaterialSlice, slice_id)
        if source is None:
            raise AccessDeniedError("Access denied")
        return source

    @staticmethod
    async def _superseded(session: AsyncSession, slice_id: UUID) -> bool:
        return bool(
            await session.scalar(select(exists().where(MaterialEvent.source_slice_id == slice_id)))
        )

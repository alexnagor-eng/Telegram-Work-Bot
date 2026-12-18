"""Transactional delivery planning. No command in this module posts stock."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models.identity import Organization
from telegram_work_bot.db.models.materials import (
    Material,
    MaterialIntake,
    MaterialOrder,
    MaterialReceipt,
    MaterialShipment,
    MaterialShipmentLine,
)
from telegram_work_bot.db.models.planning import (
    MaterialOrderLine,
    MaterialPlannedLine,
    MaterialPlanningEvent,
)
from telegram_work_bot.db.models.project import Project
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.planning_schemas import (
    ActualEvent,
    Cancel,
    ChangeLogistics,
    Dimensions,
    Evaluate,
    ExceptionApproval,
    Logistics,
    OrderInput,
    Policy,
    Schedule,
    ShipmentChange,
    ShipmentInput,
)
from telegram_work_bot.security.access import AccessDeniedError, Principal


class PlanningConflict(ValueError):
    """The command conflicts with a recorded operation or current shipment state."""


def exceeds(actual: Dimensions | None, limit: Dimensions | None) -> bool:
    return (
        actual is None
        or limit is None
        or (
            actual.height > limit.height
            or actual.width > limit.width
            or actual.length > limit.length
        )
    )


def findings(logistics: Logistics, policy: Policy) -> list[str]:
    dock_required = True if policy.dock_mandatory else logistics.dock_required
    elevator_required = True if policy.elevator_mandatory else logistics.elevator_required
    conditions = {
        "receiving_personnel": logistics.receiving_user_id is not None,
        "permit": not policy.permit_required
        or bool(logistics.permit_reference and logistics.permit_approved is True),
        "power_of_attorney": not policy.authorization_required
        or bool(logistics.authorization_reference and logistics.authorization_approved is True),
        "dock": dock_required is False
        or (dock_required is True and not exceeds(logistics.vehicle, policy.dock)),
        "elevator": elevator_required is False
        or (
            elevator_required is True
            and not exceeds(logistics.elevator_load_dimensions, policy.elevator)
            and logistics.cargo_weight is not None
            and logistics.maximum_handling_unit_weight is not None
            and logistics.elevator_load_weight is not None
            and policy.elevator_capacity is not None
            and logistics.maximum_handling_unit_weight
            <= logistics.elevator_load_weight
            <= min(logistics.cargo_weight, policy.elevator_capacity)
        ),
        "unloading_resources": logistics.unloading_personnel is not None
        and logistics.unloading_equipment is not None
        and logistics.unloading_resources_ready is True,
        "storage": logistics.storage_location_id is not None and logistics.storage_ready is True,
        "vehicle": logistics.vehicle_type is not None and logistics.vehicle is not None,
        "cargo": logistics.cargo is not None
        and logistics.cargo_weight is not None
        and logistics.cargo_volume is not None
        and logistics.pallets is not None
        and logistics.packages is not None,
        "preferred_vehicle_height": policy.preferred_vehicle_height is None
        or (
            logistics.vehicle is not None
            and logistics.vehicle.height <= policy.preferred_vehicle_height
        ),
    }
    if logistics.dock_required is None:
        conditions["dock"] = False
    if logistics.elevator_required is None:
        conditions["elevator"] = False
    return [reason for reason, passed in conditions.items() if not passed]


class DeliveryPlanning:
    def __init__(self) -> None:
        self.access = MaterialAccess()

    async def _lock(self, session: AsyncSession, key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )

    async def _begin(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        kind: str,
        *,
        policy_lock: bool = False,
        personnel: tuple[UUID, ...] = (),
    ) -> Principal:
        await self._lock(session, f"m13:plan:{scope.project_id}:{scope.object_id}:{kind}:{key}")
        if policy_lock:
            await self._lock(session, f"m13:policy:{scope.object_id}")
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id, *personnel)
        return await self.access.principal(session, actor_id)

    async def _replay(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        digest: str,
        kind: str,
    ) -> dict[str, object] | None:
        previous = await session.scalar(
            select(MaterialPlanningEvent).where(
                MaterialPlanningEvent.project_id == scope.project_id,
                MaterialPlanningEvent.object_id == scope.object_id,
                MaterialPlanningEvent.command_key == key,
                MaterialPlanningEvent.kind == kind,
            )
        )
        if previous is None:
            return None
        if previous.actor_id != actor_id or previous.digest != digest or previous.kind != kind:
            raise PlanningConflict("Command conflict")
        return previous.payload

    @staticmethod
    def _digest(command: BaseModel, target: UUID | None = None) -> str:
        def encode(value: object) -> str:
            if isinstance(value, Decimal):
                return format(value.normalize(), "f")
            if isinstance(value, datetime):
                return value.astimezone(UTC).isoformat()
            return str(value)

        payload = json.dumps(command.model_dump(), default=encode, sort_keys=True)
        return hashlib.sha256(f"{target}:{payload}".encode()).hexdigest()

    @staticmethod
    async def _save(
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        digest: str,
        kind: str,
        payload: dict[str, object],
        *,
        shipment_id: UUID | None = None,
        version: int | None = None,
        policy_version: int | None = None,
    ) -> dict[str, object]:
        session.add(
            MaterialPlanningEvent(
                project_id=scope.project_id,
                object_id=scope.object_id,
                actor_id=actor_id,
                command_key=key,
                digest=digest,
                kind=kind,
                payload=payload,
                shipment_id=shipment_id,
                version=version,
                policy_version=policy_version,
            )
        )
        await session.flush()
        return payload

    @staticmethod
    async def _quantity(session: AsyncSession, material_id: UUID, quantity: Decimal) -> None:
        increment = await session.scalar(
            select(Material.unit_increment).where(
                Material.id == material_id,
            )
        )
        exponent = quantity.as_tuple().exponent
        if (
            increment is None
            or not isinstance(exponent, int)
            or exponent < -6
            or quantity % increment
        ):
            raise ValueError("Invalid base-unit quantity")

    async def order(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        command: OrderInput,
    ) -> dict[str, object]:
        actor = await self._begin(session, scope, actor_id, key, "order")
        await self.access.require(session, actor, MaterialPermission.PLAN, scope)
        digest = self._digest(command)
        if (
            previous := await self._replay(session, scope, actor_id, key, digest, "order")
        ) is not None:
            return previous
        supplier = await session.scalar(
            select(Organization.id).where(
                Organization.id == command.supplier_id,
                Organization.kind == "SUPPLIER",
                Organization.archived_at.is_(None),
            )
        )
        if supplier is None:
            raise ValueError("Supplier is unavailable")
        for requested in command.lines:
            await self._quantity(session, requested.material_id, requested.quantity)
        order = MaterialOrder(
            project_id=scope.project_id,
            object_id=scope.object_id,
            supplier_id=supplier,
            reference=command.reference,
        )
        session.add(order)
        await session.flush()
        lines: list[dict[str, str]] = []
        for requested in command.lines:
            row = MaterialOrderLine(
                order_id=order.id,
                object_id=scope.object_id,
                material_id=requested.material_id,
                quantity=requested.quantity,
            )
            session.add(row)
            await session.flush()
            lines.append(
                {
                    "id": str(row.id),
                    "quantity": str(row.quantity),
                    "material_id": str(row.material_id),
                }
            )
        return await self._save(
            session,
            scope,
            actor_id,
            key,
            digest,
            "order",
            {"id": str(order.id), "lines": lines},
        )

    async def shipment(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        command: ShipmentInput,
    ) -> dict[str, object]:
        actor = await self._begin(session, scope, actor_id, key, "draft")
        lines = (
            await session.scalars(
                select(MaterialOrderLine)
                .where(
                    MaterialOrderLine.id.in_({line.order_line_id for line in command.lines}),
                    MaterialOrderLine.object_id == scope.object_id,
                )
                .order_by(MaterialOrderLine.id)
                .with_for_update()
            )
        ).all()
        source = {line.id: line for line in lines}
        requested_totals: dict[UUID, Decimal] = defaultdict(Decimal)
        for line in command.lines:
            await self.access.require(
                session,
                actor,
                MaterialPermission.PLAN,
                MaterialScope(
                    scope.project_id,
                    scope.object_id,
                    line.location_id,
                    line.section_id,
                    line.system_id,
                    line.contractor_id,
                ),
            )
            if line.order_line_id not in source:
                raise AccessDeniedError("Access denied")
            await self._quantity(session, source[line.order_line_id].material_id, line.quantity)
            requested_totals[line.order_line_id] += line.quantity
        digest = self._digest(command)
        if (
            previous := await self._replay(
                session,
                scope,
                actor_id,
                key,
                digest,
                "draft",
            )
        ) is not None:
            return previous
        for line_id, total in requested_totals.items():
            cancelled = select(MaterialPlanningEvent.shipment_id).where(
                MaterialPlanningEvent.object_id == scope.object_id,
                MaterialPlanningEvent.kind == "cancel",
                MaterialPlanningEvent.payload["release_planned"].as_boolean().is_(True),
                MaterialPlanningEvent.shipment_id.is_not(None),
            )
            planned = await session.scalar(
                select(func.sum(MaterialShipmentLine.quantity))
                .join(
                    MaterialPlannedLine,
                    MaterialPlannedLine.shipment_line_id == MaterialShipmentLine.id,
                )
                .where(
                    MaterialPlannedLine.order_line_id == line_id,
                    MaterialPlannedLine.shipment_id.not_in(cancelled),
                )
            )
            if (planned or Decimal(0)) + total > source[line_id].quantity:
                raise PlanningConflict("Planned quantity exceeds the order line")
        shipment = MaterialShipment(project_id=scope.project_id, object_id=scope.object_id)
        session.add(shipment)
        await session.flush()
        output: list[dict[str, object]] = []
        for line in command.lines:
            parent = source[line.order_line_id]
            row = MaterialShipmentLine(
                shipment_id=shipment.id,
                order_id=parent.order_id,
                object_id=scope.object_id,
                material_id=parent.material_id,
                quantity=line.quantity,
            )
            session.add(row)
            await session.flush()
            session.add(
                MaterialPlannedLine(
                    project_id=scope.project_id,
                    object_id=scope.object_id,
                    shipment_id=shipment.id,
                    shipment_line_id=row.id,
                    order_line_id=parent.id,
                    order_id=parent.order_id,
                    material_id=parent.material_id,
                    contractor_organization_id=line.contractor_id,
                    location_id=line.location_id,
                    section_id=line.section_id,
                    system_id=line.system_id,
                )
            )
            output.append({"id": str(row.id), **line.model_dump(mode="json")})
        return await self._save(
            session,
            scope,
            actor_id,
            key,
            digest,
            "draft",
            {"id": str(shipment.id), "version": 1, "status": "draft", "lines": output},
            shipment_id=shipment.id,
            version=1,
        )

    async def latest_policy(
        self,
        session: AsyncSession,
        scope: MaterialScope,
    ) -> MaterialPlanningEvent | None:
        return (
            await session.scalars(
                select(MaterialPlanningEvent)
                .where(
                    MaterialPlanningEvent.object_id == scope.object_id,
                    MaterialPlanningEvent.kind == "policy",
                )
                .order_by(MaterialPlanningEvent.policy_version.desc())
                .limit(1)
            )
        ).first()

    async def policy(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        command: Policy,
    ) -> dict[str, object]:
        actor = await self._begin(session, scope, actor_id, key, "policy", policy_lock=True)
        await self.access.require(session, actor, MaterialPermission.POLICY_MANAGE, scope)
        digest = self._digest(command)
        if (
            previous := await self._replay(
                session,
                scope,
                actor_id,
                key,
                digest,
                "policy",
            )
        ) is not None:
            return previous
        latest = await self.latest_policy(session, scope)
        version = ((latest.policy_version if latest else None) or 0) + 1
        return await self._save(
            session,
            scope,
            actor_id,
            key,
            digest,
            "policy",
            {"version": version, "limits": command.model_dump(mode="json")},
            policy_version=version,
        )

    @staticmethod
    async def _placement_scopes(
        session: AsyncSession, shipment_ids: list[UUID]
    ) -> dict[UUID, list[MaterialScope]]:
        result: dict[UUID, list[MaterialScope]] = {identifier: [] for identifier in shipment_ids}
        lines = await session.scalars(
            select(MaterialPlannedLine).where(MaterialPlannedLine.shipment_id.in_(shipment_ids))
        )
        for line in lines:
            placement = MaterialScope(
                line.project_id,
                line.object_id,
                line.location_id,
                line.section_id,
                line.system_id,
                line.contractor_organization_id,
            )
            if placement not in result[line.shipment_id]:
                result[line.shipment_id].append(placement)
        return result

    async def _shipment_scopes(
        self, session: AsyncSession, shipment_id: UUID
    ) -> list[MaterialScope]:
        placements = (await self._placement_scopes(session, [shipment_id]))[shipment_id]
        if not placements:
            raise AccessDeniedError("Access denied")
        return placements

    async def _storage_scope(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        scopes: list[MaterialScope],
        logistics_data: object,
        *,
        historical: bool,
    ) -> None:
        if logistics_data is None:
            return
        logistics = Logistics.model_validate(logistics_data)
        if logistics.storage_location_id is None:
            return
        for scope in scopes:
            await self.access.require(
                session,
                actor,
                permission,
                replace(scope, location_id=logistics.storage_location_id),
                historical=historical,
            )

    @staticmethod
    def _personnel(logistics_data: object) -> tuple[UUID, ...]:
        if logistics_data is None:
            return ()
        data = Logistics.model_validate(logistics_data)
        return tuple(user for user in (data.delivery_user_id, data.receiving_user_id) if user)

    @staticmethod
    async def latest_shipment(
        session: AsyncSession, shipment_id: UUID
    ) -> MaterialPlanningEvent | None:
        return (
            await session.scalars(
                select(MaterialPlanningEvent)
                .where(MaterialPlanningEvent.shipment_id == shipment_id)
                .order_by(MaterialPlanningEvent.version.desc())
                .limit(1)
            )
        ).first()

    async def history(
        self,
        session: AsyncSession,
        actor_id: UUID,
        shipment_id: UUID,
    ) -> dict[str, object]:
        shipment = await session.get(MaterialShipment, shipment_id)
        if shipment is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(shipment.project_id, shipment.object_id)
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        rows = (
            await session.scalars(
                select(MaterialPlanningEvent)
                .where(
                    MaterialPlanningEvent.shipment_id == shipment_id,
                )
                .order_by(MaterialPlanningEvent.version)
            )
        ).all()
        if not rows:
            raise AccessDeniedError("Access denied")
        await self.access.lock_principals(
            session,
            actor_id,
            *self._personnel(rows[-1].payload.get("logistics")),
        )
        actor = await self.access.principal(session, actor_id)
        scopes = await self._shipment_scopes(session, shipment_id)
        for placement in scopes:
            await self.access.require(
                session, actor, MaterialPermission.PLAN, placement, historical=True
            )
        for location in {
            Logistics.model_validate(row.payload["logistics"]).storage_location_id
            for row in rows
            if isinstance(row.payload.get("logistics"), dict)
        } - {None}:
            for placement in scopes:
                await self.access.require(
                    session,
                    actor,
                    MaterialPermission.PLAN,
                    replace(placement, location_id=location),
                    historical=True,
                )
        latest = await self.latest_policy(session, scope)
        ready = await self.current_readiness(
            session, scope, shipment_id, rows[-1].payload, latest, placements=scopes
        )
        return {
            "events": [
                {
                    "kind": row.kind,
                    "actor": str(row.actor_id),
                    "recorded_at": row.created_at,
                    "state": row.payload,
                }
                for row in rows
            ],
            "current_policy_version": latest.policy_version if latest else None,
            "ready": ready,
        }

    async def current_readiness(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        shipment_id: UUID,
        state: dict[str, object],
        policy: MaterialPlanningEvent | None,
        *,
        placements: list[MaterialScope] | None = None,
    ) -> bool:
        if not self._is_ready(state, policy):
            return False
        ready = await self._current_readiness_batch(
            session,
            scope,
            [(shipment_id, state)],
            {shipment_id: placements} if placements is not None else None,
        )
        return shipment_id in ready

    async def readiness_batch(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        states: list[tuple[UUID, dict[str, object]]],
        policy: MaterialPlanningEvent | None,
    ) -> set[UUID]:
        candidates = [
            (shipment, state) for shipment, state in states if self._is_ready(state, policy)
        ]
        return await self._current_readiness_batch(session, scope, candidates)

    async def _current_readiness_batch(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        candidates: list[tuple[UUID, dict[str, object]]],
        placements: dict[UUID, list[MaterialScope]] | None = None,
    ) -> set[UUID]:
        if not candidates:
            return set()
        if placements is None:
            placements = await self._placement_scopes(
                session, [shipment for shipment, _ in candidates]
            )
        receivers: dict[tuple[UUID | None, UUID | None], bool] = {}
        active_placements: dict[MaterialScope, bool] = {}
        ready = set()
        for shipment, state in candidates:
            logistics = Logistics.model_validate(state.get("logistics") or {})
            receiver = (logistics.receiving_user_id, logistics.storage_location_id)
            if receiver not in receivers:
                receivers[receiver] = await self.receiver_authorized(session, scope, logistics)
            if not receivers[receiver] or not placements[shipment]:
                continue
            for placement in placements[shipment]:
                if placement not in active_placements:
                    try:
                        await self.access.validate_scope(session, placement)
                    except AccessDeniedError:
                        active_placements[placement] = False
                    else:
                        active_placements[placement] = True
                if not active_placements[placement]:
                    break
            else:
                ready.add(shipment)
        return ready

    @staticmethod
    def _is_ready(state: dict[str, object], policy: MaterialPlanningEvent | None) -> bool:
        readiness = state.get("readiness")
        if (
            state.get("status") != "scheduled"
            or not isinstance(readiness, dict)
            or policy is None
            or readiness.get("policy_version") != policy.policy_version
            or readiness.get("ready") is not True
        ):
            return False
        reasons = findings(
            Logistics.model_validate(state.get("logistics") or {}),
            Policy.model_validate(policy.payload["limits"]),
        )
        return not reasons or (
            reasons == ["preferred_vehicle_height"] and bool(readiness.get("evidence_reference"))
        )

    async def change(
        self,
        session: AsyncSession,
        actor_id: UUID,
        shipment_id: UUID,
        key: UUID,
        command: ShipmentChange,
    ) -> dict[str, object]:
        shipment = await session.get(MaterialShipment, shipment_id)
        if shipment is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(shipment.project_id, shipment.object_id)
        prior = await self.latest_shipment(session, shipment_id)
        personnel = self._personnel(prior.payload.get("logistics") if prior else None)
        if isinstance(command, ChangeLogistics):
            personnel += self._personnel(command.logistics)
        actor = await self._begin(
            session,
            scope,
            actor_id,
            key,
            command.kind,
            policy_lock=True,
            personnel=personnel,
        )
        await session.get(MaterialShipment, shipment_id, with_for_update=True)
        permission = MaterialPermission.PLAN
        if isinstance(command, ChangeLogistics | ActualEvent):
            permission = MaterialPermission.LOGISTICS_MANAGE
        elif isinstance(command, Evaluate):
            permission = MaterialPermission.READINESS_CONFIRM
        elif isinstance(command, ExceptionApproval):
            permission = MaterialPermission.EXCEPTION_APPROVE
        scopes = await self._shipment_scopes(session, shipment_id)
        for placement in scopes:
            await self.access.require(session, actor, permission, placement, historical=True)
        current = await self.latest_shipment(session, shipment_id)
        if current is None or current.version is None:
            raise AccessDeniedError("Access denied")
        digest = self._digest(command, shipment_id)
        if (
            previous := await self._replay(
                session,
                scope,
                actor_id,
                key,
                digest,
                command.kind,
            )
        ) is not None:
            await self._storage_scope(
                session,
                actor,
                permission,
                scopes,
                previous.get("logistics"),
                historical=True,
            )
            return previous
        if current.version != command.version or current.payload["status"] == "cancelled":
            raise PlanningConflict("Shipment state conflict")
        if not set(self._personnel(current.payload.get("logistics"))).issubset(personnel):
            raise PlanningConflict("Shipment personnel changed")
        record_history = isinstance(command, Cancel) or command.kind == "unloading_completed"
        if not record_history:
            for placement in scopes:
                await self.access.validate_scope(session, placement)
        await self._storage_scope(
            session,
            actor,
            permission,
            scopes,
            current.payload.get("logistics"),
            historical=isinstance(command, ChangeLogistics) or record_history,
        )
        if isinstance(command, ChangeLogistics):
            await self._storage_scope(
                session,
                actor,
                permission,
                scopes,
                command.logistics,
                historical=False,
            )
        state = dict(current.payload)
        policy = await self.latest_policy(session, scope)
        await self._apply(session, actor_id, scope, shipment_id, state, policy, command)
        state["version"] = current.version + 1
        return await self._save(
            session,
            scope,
            actor_id,
            key,
            digest,
            command.kind,
            state,
            shipment_id=shipment_id,
            version=current.version + 1,
        )

    async def _apply(
        self,
        session: AsyncSession,
        actor_id: UUID,
        scope: MaterialScope,
        shipment_id: UUID,
        state: dict[str, object],
        policy: MaterialPlanningEvent | None,
        command: ShipmentChange,
    ) -> None:
        if isinstance(command, Schedule):
            if command.start.astimezone(UTC) >= command.end.astimezone(UTC) or state.get("actual"):
                raise PlanningConflict("Invalid delivery interval or shipment already arrived")
            timezone = ZoneInfo(
                await session.scalar(
                    select(Project.timezone).where(
                        Project.id == scope.project_id,
                    )
                )
                or "UTC"
            )
            state.update(
                status="scheduled",
                start=command.start.astimezone(timezone).isoformat(),
                end=command.end.astimezone(timezone).isoformat(),
                timezone=timezone.key,
                reason=command.reason,
                readiness=None,
            )
        elif isinstance(command, Cancel):
            actual = state.get("actual")
            if (
                isinstance(actual, dict)
                and "unloading_started" in actual
                and "unloading_completed" not in actual
            ):
                raise PlanningConflict("Cannot cancel while unloading is in progress")
            posted = await session.scalar(
                select(MaterialReceipt.id)
                .join(MaterialIntake, MaterialIntake.id == MaterialReceipt.intake_id)
                .where(MaterialIntake.shipment_id == shipment_id)
                .limit(1)
            )
            state.update(
                status="cancelled",
                reason=command.reason,
                readiness=None,
                release_planned=posted is None and not state.get("actual"),
            )
        elif isinstance(command, ChangeLogistics):
            if command.logistics.delivery_user_id is not None and not await self._eligible(
                session,
                command.logistics.delivery_user_id,
                MaterialPermission.LOGISTICS_MANAGE,
                scope,
            ):
                raise ValueError("Delivery user is unavailable in this object")
            if (
                command.logistics.receiving_user_id is not None
                and not await self.receiver_authorized(
                    session,
                    scope,
                    command.logistics,
                )
            ):
                raise ValueError("Receiving user is unavailable in this object")
            state.update(
                logistics=command.logistics.model_dump(mode="json"),
                readiness=None,
                logistics_actor=str(actor_id),
            )
        elif isinstance(command, Evaluate | ExceptionApproval):
            if state.get("status") != "scheduled":
                raise PlanningConflict("Readiness requires a scheduled shipment")
            logistics = Logistics.model_validate(state.get("logistics") or {})
            if policy is None:
                reasons = ["policy_missing"]
            else:
                reasons = findings(logistics, Policy.model_validate(policy.payload["limits"]))
            if logistics.receiving_user_id is not None and not await self.receiver_authorized(
                session,
                scope,
                logistics,
            ):
                reasons.append("receiving_personnel_inactive")
            evaluation: dict[str, object] = {
                "policy_version": policy.policy_version if policy else None,
                "reasons": reasons,
                "ready": not reasons,
                "evaluator": str(actor_id),
            }
            if isinstance(command, ExceptionApproval):
                prior = state.get("readiness")
                if (
                    not isinstance(prior, dict)
                    or prior.get("policy_version") != evaluation["policy_version"]
                    or reasons != ["preferred_vehicle_height"]
                    or prior.get("evaluator") == str(actor_id)
                    or state.get("logistics_actor") == str(actor_id)
                ):
                    raise PlanningConflict("Exception cannot be approved")
                evaluation.update(
                    ready=True,
                    approval_reason=command.reason,
                    evidence_reference=command.evidence_reference,
                )
            state["readiness"] = evaluation
        else:
            assert isinstance(command, ActualEvent)
            if command.kind == "unloading_started" and not await self.receiver_authorized(
                session,
                scope,
                Logistics.model_validate(state.get("logistics") or {}),
            ):
                raise PlanningConflict("Receiving user is unavailable")
            self._actual(state, policy, command)

    async def _eligible(
        self,
        session: AsyncSession,
        user_id: UUID,
        permission: MaterialPermission,
        scope: MaterialScope,
    ) -> bool:
        try:
            principal = await self.access.principal(session, user_id)
            await self.access.require(session, principal, permission, scope)
        except AccessDeniedError:
            return False
        return True

    async def receiver_authorized(
        self, session: AsyncSession, scope: MaterialScope, logistics: Logistics
    ) -> bool:
        return logistics.receiving_user_id is not None and await self._eligible(
            session,
            logistics.receiving_user_id,
            MaterialPermission.RECEIPT_CONFIRM,
            MaterialScope(scope.project_id, scope.object_id, logistics.storage_location_id),
        )

    def _actual(
        self,
        state: dict[str, object],
        policy: MaterialPlanningEvent | None,
        command: ActualEvent,
    ) -> None:
        actual = state.get("actual")
        entries = dict(actual) if isinstance(actual, dict) else {}
        kinds = ["arrived", "unloading_started", "unloading_completed"]
        index = kinds.index(command.kind)
        occurred = command.occurred_at.astimezone(UTC)
        previous = entries.get(kinds[index - 1]) if index else None
        if (
            state.get("status") != "scheduled"
            or command.kind in entries
            or (
                index
                and (not isinstance(previous, str) or occurred < datetime.fromisoformat(previous))
            )
            or (command.kind == "unloading_started" and not self._is_ready(state, policy))
        ):
            raise PlanningConflict("Invalid logistics transition")
        entries[command.kind] = occurred.isoformat()
        state["actual"] = entries

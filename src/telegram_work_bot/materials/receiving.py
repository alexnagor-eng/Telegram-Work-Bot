"""Manual physical receipt with exact count provenance and atomic entitlement."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import exists, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from telegram_work_bot.db.models import (
    Material,
    MaterialCommand,
    MaterialConversionVersion,
    MaterialEvent,
    MaterialIntake,
    MaterialLot,
    MaterialLotPurpose,
    MaterialOrderLine,
    MaterialPlannedLine,
    MaterialPlanningEvent,
    MaterialReceipt,
    MaterialReceiptLine,
    MaterialShipment,
    MaterialShipmentLine,
    MaterialSlice,
    Organization,
    ReceiptDraftVersion,
    ReceiptExceptionApproval,
    ReceiptIntakeIdentity,
    Unit,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.allocation import MaterialAllocation
from telegram_work_bot.materials.planning import DeliveryPlanning
from telegram_work_bot.materials.planning_schemas import Logistics
from telegram_work_bot.materials.receipt_quantity import (
    Coverage,
    LineQuantities,
    PlannedContext,
    coverage,
    normalized,
    planned_contexts,
    quantities,
)
from telegram_work_bot.materials.receipt_schemas import (
    ApprovalInput,
    ConfirmInput,
    ConversionInput,
    DraftInput,
    LotInput,
    Recipient,
    RejectedPortion,
    RevisionInput,
)
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService


class ReceiptConflict(ValueError):
    """The operation conflicts with the current physical or approved facts."""


def digest(*values: object) -> str:
    def encode(value: object) -> object:
        if isinstance(value, Decimal):
            return format(value.normalize(), "f")
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat()
        if isinstance(value, BaseModel):
            return value.model_dump()
        return str(value)

    return hashlib.sha256(json.dumps(values, default=encode, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Posting:
    intake: MaterialIntake
    draft: ReceiptDraftVersion
    command: DraftInput
    scope: MaterialScope
    actor: Principal
    plans: dict[UUID, PlannedContext]
    approval: ReceiptExceptionApproval | None


class MaterialReceiving:
    def __init__(self) -> None:
        self.access = MaterialAccess()
        self.allocation = MaterialAllocation()

    @staticmethod
    async def _lock(session: AsyncSession, key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )

    async def _begin(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        operation: str,
        key: UUID,
        *,
        reserve: bool = False,
        related: tuple[UUID, ...] = (),
    ) -> Principal:
        await self._lock(
            session, f"m13:receiving:{scope.project_id}:{scope.object_id}:{operation}:{key}"
        )
        if reserve:
            await self._lock(session, f"m13:intake:{scope.project_id}:{scope.object_id}")
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id, *related)
        return await self.access.principal(session, actor_id)

    async def _require(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        scope: MaterialScope,
        draft: DraftInput,
        plans: dict[UUID, PlannedContext],
        *,
        historical: bool = False,
    ) -> None:
        await self.access.require(
            session,
            actor,
            permission,
            MaterialScope(scope.project_id, scope.object_id, draft.receiving_location_id),
            historical=historical,
        )
        for plan in plans.values():
            placement = plan.placement
            await self.access.require(
                session,
                actor,
                permission,
                MaterialScope(
                    scope.project_id,
                    scope.object_id,
                    placement.location_id,
                    placement.section_id,
                    placement.system_id,
                    placement.contractor_organization_id,
                ),
                historical=historical,
            )

    async def _shipment(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        draft: DraftInput,
        *,
        lock: bool = False,
    ) -> None:
        if draft.shipment_id is None:
            return
        stmt = select(MaterialShipment.id).where(
            MaterialShipment.id == draft.shipment_id,
            MaterialShipment.project_id == scope.project_id,
            MaterialShipment.object_id == scope.object_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        if not await session.scalar(stmt):
            raise AccessDeniedError("Access denied")

    @staticmethod
    async def _not_cancelled(session: AsyncSession, shipment_id: UUID | None) -> None:
        if shipment_id is not None and await session.scalar(
            select(
                exists().where(
                    MaterialPlanningEvent.shipment_id == shipment_id,
                    MaterialPlanningEvent.kind == "cancel",
                )
            )
        ):
            raise ReceiptConflict("Shipment is cancelled")

    @staticmethod
    async def _intake(session: AsyncSession, identifier: UUID) -> MaterialIntake:
        row = await session.get(MaterialIntake, identifier)
        if row is None:
            raise AccessDeniedError("Access denied")
        return row

    @staticmethod
    async def _latest(session: AsyncSession, intake_id: UUID) -> ReceiptDraftVersion:
        row = (
            await session.scalars(
                select(ReceiptDraftVersion)
                .where(
                    ReceiptDraftVersion.intake_id == intake_id,
                )
                .order_by(ReceiptDraftVersion.version.desc())
                .limit(1)
            )
        ).first()
        if row is None:
            raise AccessDeniedError("Access denied")
        return row

    async def conversion(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        request: ConversionInput,
    ) -> dict[str, object]:
        actor = await self._begin(session, scope, actor_id, "CONVERSION", key, reserve=True)
        await self.access.require(session, actor, MaterialPermission.CONVERSION_APPROVE, scope)
        previous = await session.scalar(
            select(MaterialConversionVersion).where(
                MaterialConversionVersion.object_id == scope.object_id,
                MaterialConversionVersion.command_key == key,
            )
        )
        if previous is not None:
            if (
                previous.actor_id != actor_id
                or previous.material_id != request.material_id
                or previous.source_unit_id != request.source_unit_id
                or previous.numerator != request.numerator
                or previous.denominator != request.denominator
                or previous.evidence != request.evidence
            ):
                raise ReceiptConflict("Command conflict")
            return {"id": str(previous.id), "version": previous.version}
        material = await session.get(Material, request.material_id)
        unit = await session.get(Unit, request.source_unit_id)
        if (
            material is None
            or unit is None
            or unit.archived_at is not None
            or unit.id == material.base_unit_id
        ):
            raise ValueError("Invalid source unit or material")
        last = await session.scalar(
            select(MaterialConversionVersion.version)
            .where(
                MaterialConversionVersion.object_id == scope.object_id,
                MaterialConversionVersion.material_id == material.id,
                MaterialConversionVersion.source_unit_id == unit.id,
            )
            .order_by(MaterialConversionVersion.version.desc())
            .limit(1)
        )
        row = MaterialConversionVersion(
            project_id=scope.project_id,
            object_id=scope.object_id,
            command_key=key,
            material_id=material.id,
            source_unit_id=unit.id,
            version=(last or 0) + 1,
            numerator=request.numerator,
            denominator=request.denominator,
            evidence=request.evidence,
            actor_id=actor_id,
        )
        session.add(row)
        await session.flush()
        self._audit(session, scope, actor_id, "MATERIAL_CONVERSION_APPROVE", row.id)
        return {"id": str(row.id), "version": row.version}

    async def reserve(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        request: DraftInput,
    ) -> dict[str, object]:
        actor = await self._begin(session, scope, actor_id, "RESERVE", key, reserve=True)
        await self._shipment(session, scope, request)
        plans = await planned_contexts(session, scope, request)
        await self._require(
            session,
            actor,
            MaterialPermission.RECEIPT_CONFIRM,
            scope,
            request,
            plans,
            historical=True,
        )
        if (
            previous := await self._draft_replay(
                session, scope, actor_id, key, "RESERVE", digest(request)
            )
        ) is not None:
            return self._draft_result(previous)
        await self._require(
            session, actor, MaterialPermission.RECEIPT_CONFIRM, scope, request, plans
        )
        supplier = await session.get(Organization, request.supplier_id)
        if supplier is None or supplier.kind != "SUPPLIER" or supplier.archived_at is not None:
            raise ValueError("Unknown supplier")
        handover_key = request.handover_reference.casefold()
        identity = await session.scalar(
            select(ReceiptIntakeIdentity.id).where(
                ReceiptIntakeIdentity.object_id == scope.object_id,
                ReceiptIntakeIdentity.supplier_id == supplier.id,
                or_(
                    ReceiptIntakeIdentity.handover_key == handover_key,
                    ReceiptIntakeIdentity.evidence_key == request.handover_evidence.casefold(),
                ),
            )
        )
        if identity is not None:
            raise ReceiptConflict("Physical count could not be reserved")
        await self._verify_distinct(session, actor, scope, request)
        await self._check(session, scope, request)
        async with session.begin_nested():
            intake = MaterialIntake(
                project_id=scope.project_id,
                object_id=scope.object_id,
                shipment_id=request.shipment_id,
                counted_by_id=actor_id,
                counted_at=request.counted_at,
            )
            session.add(intake)
            await session.flush()
            session.add(
                ReceiptIntakeIdentity(
                    id=intake.id,
                    project_id=scope.project_id,
                    object_id=scope.object_id,
                    supplier_id=supplier.id,
                    handover_key=handover_key,
                    evidence_key=request.handover_evidence.casefold(),
                    handover_reference=request.handover_reference,
                    handover_evidence=request.handover_evidence,
                )
            )
            await session.flush()
            return await self._new_draft(
                session,
                scope,
                intake.id,
                1,
                actor_id,
                key,
                "RESERVE",
                digest(request),
                request,
            )

    @staticmethod
    async def _candidates(
        session: AsyncSession,
        scope: MaterialScope,
        request: DraftInput,
        own_id: UUID | None = None,
    ) -> list[tuple[UUID, bool, str, datetime]]:
        keys = [document.key() for document in request.evidence]
        same_shipment = MaterialIntake.shipment_id.is_not_distinct_from(request.shipment_id)
        same_count = (same_shipment & (MaterialIntake.counted_at == request.counted_at)).label(
            "same_count"
        )
        related: list[ColumnElement[bool]] = [same_count]
        if request.shipment_id is not None:
            # Counts from multiple source documents can report different dates.
            # Existing same-shipment material remains a review signal.
            materials = {line.material_id for line in request.lines}
            related.append(
                same_shipment
                & or_(
                    *(
                        ReceiptDraftVersion.payload["lines"].contains([{"material_id": str(item)}])
                        for item in materials
                    )
                )
            )
        if keys:
            related.append(ReceiptDraftVersion.document_keys.overlap(keys))
        query = (
            select(
                ReceiptIntakeIdentity.id,
                same_count,
                ReceiptIntakeIdentity.handover_reference,
                MaterialIntake.counted_at,
            )
            .join(
                MaterialIntake,
                MaterialIntake.id == ReceiptIntakeIdentity.id,
            )
            .join(ReceiptDraftVersion, ReceiptDraftVersion.intake_id == MaterialIntake.id)
            .where(
                ReceiptIntakeIdentity.object_id == scope.object_id,
                ReceiptIntakeIdentity.supplier_id == request.supplier_id,
                or_(*related),
            )
            .distinct()
        )
        if own_id is not None:
            query = query.where(ReceiptIntakeIdentity.id != own_id)
        return [
            (identifier, bool(matching), reference, counted_at)
            for identifier, matching, reference, counted_at in (
                await session.execute(query)
            ).tuples()
        ]

    async def _verify_distinct(
        self,
        session: AsyncSession,
        actor: Principal,
        scope: MaterialScope,
        request: DraftInput,
        own_id: UUID | None = None,
    ) -> None:
        candidates = await self._candidates(session, scope, request, own_id)
        if any(same_count for _, same_count, _, _ in candidates):
            raise ReceiptConflict("Physical count could not be reserved")
        matching = {identifier for identifier, _, _, _ in candidates}
        reviewed = set(request.reviewed_intake_ids)
        review_digest = request.reviewed_counts_digest
        if candidates:
            # Only a full-object receiver can inspect the complete set.
            if not request.distinct_count_reason or (
                reviewed != matching and review_digest != self._candidate_digest(matching)
            ):
                raise ReceiptConflict("Physical count could not be reserved")
            await self.access.require(session, actor, MaterialPermission.RECEIPT_CONFIRM, scope)
        elif reviewed or review_digest is not None:
            raise ReceiptConflict("Physical count could not be reserved")

    @staticmethod
    def _candidate_digest(ids: set[UUID]) -> str:
        return digest(sorted(str(identifier) for identifier in ids))

    async def candidates(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        request: DraftInput,
        *,
        offset: int = 0,
        limit: int = 128,
        own_id: UUID | None = None,
    ) -> dict[str, object]:
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        await self.access.require(session, actor, MaterialPermission.RECEIPT_CONFIRM, scope)
        if own_id is not None:
            intake = await self._intake(session, own_id)
            if (intake.project_id, intake.object_id) != (scope.project_id, scope.object_id):
                raise AccessDeniedError("Access denied")
        candidates = sorted(await self._candidates(session, scope, request, own_id))
        matching = {identifier for identifier, _, _, _ in candidates}
        return {
            "count": len(candidates),
            "review_digest": self._candidate_digest(matching) if matching else None,
            "candidates": [
                {
                    "intake_id": str(identifier),
                    "same_count": same_count,
                    "handover_reference": reference,
                    "counted_at": counted_at,
                }
                for identifier, same_count, reference, counted_at in candidates[
                    offset : offset + limit
                ]
            ],
        }

    @staticmethod
    async def _draft_replay(
        session: AsyncSession,
        scope: MaterialScope,
        actor_id: UUID,
        key: UUID,
        operation: str,
        fingerprint: str,
    ) -> ReceiptDraftVersion | None:
        row = await session.scalar(
            select(ReceiptDraftVersion).where(
                ReceiptDraftVersion.object_id == scope.object_id,
                ReceiptDraftVersion.operation == operation,
                ReceiptDraftVersion.command_key == key,
            )
        )
        if row is not None and (row.actor_id != actor_id or row.digest != fingerprint):
            raise ReceiptConflict("Command conflict")
        return row

    @staticmethod
    def _draft_result(row: ReceiptDraftVersion) -> dict[str, object]:
        return {"intake_id": str(row.intake_id), "version": row.version, "draft_id": str(row.id)}

    async def _new_draft(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        intake_id: UUID,
        version: int,
        actor_id: UUID,
        key: UUID,
        operation: str,
        fingerprint: str,
        request: DraftInput,
    ) -> dict[str, object]:
        row = ReceiptDraftVersion(
            project_id=scope.project_id,
            object_id=scope.object_id,
            intake_id=intake_id,
            actor_id=actor_id,
            version=version,
            operation=operation,
            command_key=key,
            digest=fingerprint,
            document_keys=[document.key() for document in request.evidence],
            payload=request.model_dump(mode="json"),
        )
        session.add(row)
        await session.flush()
        self._audit(session, scope, actor_id, f"MATERIAL_INTAKE_{operation}", row.id)
        return self._draft_result(row)

    async def revise(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
        key: UUID,
        request: RevisionInput,
    ) -> dict[str, object]:
        intake = await self._intake(session, identifier)
        scope = MaterialScope(intake.project_id, intake.object_id)
        actor = await self._begin(session, scope, actor_id, "REVISE", key, reserve=True)
        await session.get(MaterialIntake, identifier, with_for_update=True)
        latest = await self._latest(session, identifier)
        old = DraftInput.model_validate(latest.payload)
        new = request.draft
        await self._require(
            session,
            actor,
            MaterialPermission.RECEIPT_CONFIRM,
            scope,
            new,
            await planned_contexts(session, scope, new),
            historical=True,
        )
        fingerprint = digest(identifier, request)
        if (
            previous := await self._draft_replay(
                session, scope, actor_id, key, "REVISE", fingerprint
            )
        ) is not None:
            return self._draft_result(previous)
        await self._require(
            session,
            actor,
            MaterialPermission.RECEIPT_CONFIRM,
            scope,
            old,
            await planned_contexts(session, scope, old),
            historical=True,
        )
        if (
            new.shipment_id != old.shipment_id
            or new.supplier_id != old.supplier_id
            or new.counted_at.astimezone(UTC) != old.counted_at.astimezone(UTC)
            or new.handover_reference != old.handover_reference
            or new.handover_evidence != old.handover_evidence
        ):
            raise ReceiptConflict("Verified physical count identity cannot change")
        await self._require(
            session,
            actor,
            MaterialPermission.RECEIPT_CONFIRM,
            scope,
            new,
            await planned_contexts(session, scope, new),
        )
        if request.version != latest.version or await self._receipt_id(session, identifier):
            raise ReceiptConflict("Draft version is no longer editable")
        await self._verify_distinct(session, actor, scope, new, own_id=identifier)
        await self._check(session, scope, new)
        return await self._new_draft(
            session,
            scope,
            identifier,
            latest.version + 1,
            actor_id,
            key,
            "REVISE",
            fingerprint,
            new,
        )

    async def _posting(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
        key: UUID,
        operation: str,
        permission: MaterialPermission,
        *,
        prelocked: Principal | None = None,
        reauthorize_receiver: bool = False,
    ) -> Posting:
        intake = await self._intake(session, identifier)
        scope = MaterialScope(intake.project_id, intake.object_id)
        initial = await self._latest(session, identifier)
        approval = await session.scalar(
            select(ReceiptExceptionApproval).where(
                ReceiptExceptionApproval.draft_version_id == initial.id,
            )
        )
        related: tuple[UUID, ...] = (approval.actor_id,) if approval is not None else ()
        planning = DeliveryPlanning()
        shipment = intake.shipment_id if reauthorize_receiver else None
        prior = await planning.latest_shipment(session, shipment) if shipment is not None else None
        if prior is not None:
            assigned = Logistics.model_validate(
                prior.payload.get("logistics") or {}
            ).receiving_user_id
            if assigned is not None:
                related += (assigned,)
        actor = prelocked or await self._begin(
            session, scope, actor_id, operation, key, related=related
        )
        draft = DraftInput.model_validate(initial.payload)
        plans = await planned_contexts(session, scope, draft, lock_orders=True)
        await self._shipment(session, scope, draft, lock=True)
        if shipment is not None:
            current_plan = await planning.latest_shipment(session, shipment)
            if current_plan is not None:
                logistics = Logistics.model_validate(current_plan.payload.get("logistics") or {})
                if logistics.receiving_user_id is not None and (
                    logistics.receiving_user_id not in related
                    or not await planning.receiver_authorized(session, scope, logistics)
                ):
                    raise AccessDeniedError("Receiving user is unavailable")
        await session.get(MaterialIntake, intake.id, with_for_update=True)
        current = await self._latest(session, identifier)
        if initial.id != current.id:
            raise ReceiptConflict("Draft changed; retry with the current version")
        await self._require(session, actor, permission, scope, draft, plans, historical=True)
        current_approval = await session.scalar(
            select(ReceiptExceptionApproval).where(
                ReceiptExceptionApproval.draft_version_id == current.id,
            )
        )
        if (
            prelocked is None
            and current_approval is not None
            and current_approval.actor_id not in related
        ):
            raise ReceiptConflict("Approval changed; retry")
        return Posting(intake, current, draft, scope, actor, plans, current_approval)

    async def approve(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
        key: UUID,
        request: ApprovalInput,
    ) -> dict[str, object]:
        intake = await self._intake(session, identifier)
        scope = MaterialScope(intake.project_id, intake.object_id)
        actor = await self._begin(session, scope, actor_id, "APPROVE", key)
        permission = MaterialPermission.RECEIPT_EXCEPTION_APPROVE
        previous = await session.scalar(
            select(ReceiptExceptionApproval).where(
                ReceiptExceptionApproval.object_id == scope.object_id,
                ReceiptExceptionApproval.command_key == key,
            )
        )
        if previous is not None:
            original = await session.get(ReceiptDraftVersion, previous.draft_version_id)
            if (
                original is None
                or original.intake_id != identifier
                or previous.actor_id != actor_id
            ):
                raise AccessDeniedError("Access denied")
            draft = DraftInput.model_validate(original.payload)
            await self._require(
                session,
                actor,
                permission,
                scope,
                draft,
                await planned_contexts(session, scope, draft),
                historical=True,
            )
            if previous.requires_object_scope:
                await self.access.require(session, actor, permission, scope)
            if (
                request.version != original.version
                or previous.reason != request.reason
                or previous.evidence != request.evidence
                or previous.coverage_digest != request.coverage_digest
            ):
                raise ReceiptConflict("Command conflict")
            return {"approval_id": str(previous.id), "version": original.version}
        work = await self._posting(
            session,
            actor_id,
            identifier,
            key,
            "APPROVE",
            permission,
            prelocked=actor,
        )
        if (
            request.version != work.draft.version
            or work.approval is not None
            or await self._receipt_id(session, identifier)
        ):
            raise ReceiptConflict("Draft version cannot be approved")
        draft_authored = await session.scalar(
            select(
                exists().where(
                    ReceiptDraftVersion.intake_id == identifier,
                    ReceiptDraftVersion.actor_id == actor_id,
                )
            )
        )
        if draft_authored or actor_id == work.intake.counted_by_id:
            raise AccessDeniedError("Access denied")
        await self._not_cancelled(session, work.intake.shipment_id)
        await self._require(
            session,
            work.actor,
            MaterialPermission.RECEIPT_EXCEPTION_APPROVE,
            work.scope,
            work.command,
            work.plans,
        )
        checked = await self._check(session, work.scope, work.command)
        levels = await coverage(session, work.plans, checked)
        object_scope_allowed = await self._may_view_orders(
            session, work.actor, permission, work.scope
        )
        if self._order_excess(work, levels) and not object_scope_allowed:
            raise AccessDeniedError("Access denied")
        if not self._needs_approval(work, levels, checked):
            raise ReceiptConflict("This draft has no receipt exception to approve")
        reviewed = self._coverage_digest(levels, include_orders=object_scope_allowed)
        if request.coverage_digest != reviewed:
            raise ReceiptConflict("Coverage changed; review the current receipt quantities")
        row = ReceiptExceptionApproval(
            project_id=work.scope.project_id,
            object_id=work.scope.object_id,
            actor_id=actor_id,
            command_key=key,
            draft_version_id=work.draft.id,
            coverage_digest=reviewed,
            requires_object_scope=object_scope_allowed,
            reason=request.reason,
            evidence=request.evidence,
        )
        session.add(row)
        await session.flush()
        self._audit(session, work.scope, actor_id, "MATERIAL_RECEIPT_EXCEPTION_APPROVE", row.id)
        return {"approval_id": str(row.id), "version": work.draft.version}

    async def confirm(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
        key: UUID,
        request: ConfirmInput,
    ) -> dict[str, object]:
        work = await self._posting(
            session,
            actor_id,
            identifier,
            key,
            "RECEIPT_CONFIRM",
            MaterialPermission.RECEIPT_CONFIRM,
            reauthorize_receiver=True,
        )
        fingerprint = digest(identifier, request)
        previous = await session.scalar(
            select(MaterialCommand).where(
                MaterialCommand.object_id == work.scope.object_id,
                MaterialCommand.operation == "RECEIPT_CONFIRM",
                MaterialCommand.command_key == key,
            )
        )
        if previous is not None:
            if previous.actor_id != actor_id or previous.input_digest != fingerprint:
                raise ReceiptConflict("Command conflict")
            result = (
                await session.get(MaterialReceipt, previous.result_receipt_id)
                if previous.result_receipt_id is not None
                else None
            )
            if (
                result is None
                or result.intake_id != identifier
                or result.draft_version_id != work.draft.id
                or result.confirmed_by_id != actor_id
                or result.confirmation is None
                or request.version != work.draft.version
            ):
                raise ReceiptConflict("Command conflict")
            await self._allocation_access(session, work, historical=True)
            return await self._project_result(session, work, result.confirmation)
        if request.version != work.draft.version or await self._receipt_id(session, identifier):
            raise ReceiptConflict("Draft version cannot be confirmed")
        await self._not_cancelled(session, work.intake.shipment_id)
        await self._require(
            session,
            work.actor,
            MaterialPermission.RECEIPT_CONFIRM,
            work.scope,
            work.command,
            work.plans,
        )
        checked = await self._check(session, work.scope, work.command)
        levels = await coverage(session, work.plans, checked)
        needs_approval = self._needs_approval(work, levels, checked)
        approval = work.approval
        if needs_approval:
            if (
                approval is None
                or approval.actor_id == actor_id
                or (self._order_excess(work, levels) and not approval.requires_object_scope)
                or approval.coverage_digest
                != self._coverage_digest(
                    levels,
                    include_orders=approval.requires_object_scope,
                )
            ):
                raise ReceiptConflict("Independent approval is required for these quantities")
            approver = await self.access.principal(session, approval.actor_id)
            await self._require(
                session,
                approver,
                MaterialPermission.RECEIPT_EXCEPTION_APPROVE,
                work.scope,
                work.command,
                work.plans,
            )
            if approval.requires_object_scope:
                await self.access.require(
                    session,
                    approver,
                    MaterialPermission.RECEIPT_EXCEPTION_APPROVE,
                    work.scope,
                )
        await self._allocation_access(session, work)
        receipt_id = uuid4()
        summary = self._summary(work, receipt_id, checked, levels)
        if levels.excess and any(
            item.accepted and item.line.discrepancy_reason is None for item in checked
        ):
            raise ValueError("Excess requires a discrepancy reason")
        async with session.begin_nested():
            receipt = MaterialReceipt(
                id=receipt_id,
                project_id=work.scope.project_id,
                object_id=work.scope.object_id,
                intake_id=identifier,
                draft_version_id=work.draft.id,
                confirmed_by_id=actor_id,
                stock_accepted=any(line.accepted for line in checked),
                confirmation=summary,
            )
            session.add(receipt)
            await session.flush()
            for item in checked:
                if item.accepted:
                    await self._post_line(session, work, receipt, item)
            session.add(
                MaterialCommand(
                    project_id=work.scope.project_id,
                    object_id=work.scope.object_id,
                    actor_id=actor_id,
                    operation="RECEIPT_CONFIRM",
                    command_key=key,
                    input_digest=fingerprint,
                    result_receipt_id=receipt.id,
                )
            )
            self._audit(session, work.scope, actor_id, "MATERIAL_RECEIPT_CONFIRM", receipt.id)
            await session.flush()
            # Surface deferred quantity and posting guards before a success response.
            await session.execute(text("SET CONSTRAINTS m13_validate_totals IMMEDIATE"))
            await session.execute(text("SET CONSTRAINTS m13_validate_totals DEFERRED"))
        return await self._project_result(session, work, summary)

    @staticmethod
    async def _receipt_id(session: AsyncSession, intake_id: UUID) -> UUID | None:
        return (
            await session.scalars(
                select(MaterialReceipt.id).where(
                    MaterialReceipt.intake_id == intake_id,
                )
            )
        ).first()

    @staticmethod
    async def _check(
        session: AsyncSession,
        scope: MaterialScope,
        draft: DraftInput,
    ) -> list[LineQuantities]:
        owner = await session.get(Organization, draft.owner_organization_id)
        if owner is None or owner.archived_at is not None:
            raise ValueError("Unknown material owner")
        checked = [await quantities(session, scope, line) for line in draft.lines]
        declared: dict[UUID, Decimal] = {}
        for measurement in draft.measurements:
            material = await session.get(Material, measurement.material_id)
            if material is None or measurement.material_id in declared:
                raise ValueError("Invalid measured material group")
            declared[measurement.material_id] = normalized(
                measurement.base_quantity,
                Fraction(1),
                material.unit_increment,
            )
        attributed: dict[UUID, Decimal] = {}
        for item in checked:
            material_id = item.line.material_id
            attributed[material_id] = attributed.get(material_id, Decimal(0)) + item.counted
        if declared != attributed:
            raise ValueError("Attributed lines must equal the verified measured quantities")
        serials: list[tuple[UUID, str]] = []
        for item in checked:
            parts: list[LotInput | RejectedPortion] = [
                *item.line.lots,
                *item.line.rejected_portions,
            ]
            serials.extend(
                (item.line.material_id, part.serial.lower()) for part in parts if part.serial
            )
        if len(set(serials)) != len(serials):
            raise ValueError("A physical serial can occur only once in the count")
        return checked

    @staticmethod
    def _coverage_digest(levels: Coverage, *, include_orders: bool) -> str:
        def values(counts: dict[UUID, Decimal]) -> list[tuple[str, str]]:
            return sorted((str(key), str(value.normalize())) for key, value in counts.items())

        disclosed = [values(levels.before_lines), values(levels.after_lines)]
        if include_orders:
            disclosed.extend([values(levels.before_orders), values(levels.after_orders)])
        return digest(disclosed)

    @staticmethod
    def _order_excess(work: Posting, levels: Coverage) -> bool:
        return any(
            levels.after_orders[plan.order_line.id] > plan.order_line.quantity
            and levels.after_orders[plan.order_line.id] > levels.before_orders[plan.order_line.id]
            for plan in work.plans.values()
        )

    async def _may_view_orders(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        scope: MaterialScope,
    ) -> bool:
        try:
            await self.access.require(session, actor, permission, scope)
        except AccessDeniedError:
            return False
        return True

    @staticmethod
    def _needs_approval(work: Posting, levels: Coverage, checked: list[LineQuantities]) -> bool:
        return levels.excess or any(
            item.line.shipment_line_id not in work.plans for item in checked
        )

    @staticmethod
    def _requests(command: DraftInput, lot: LotInput) -> list[tuple[Recipient, Decimal]]:
        if lot.allocations:
            return [(recipient, recipient.quantity) for recipient in lot.allocations]
        if command.default_allocation is not None:
            return [(command.default_allocation, lot.quantity)]
        return []

    async def _allocation_access(
        self,
        session: AsyncSession,
        work: Posting,
        *,
        historical: bool = False,
    ) -> None:
        for item in work.command.lines:
            for lot in item.lots:
                for recipient, _ in self._requests(work.command, lot):
                    for location in dict.fromkeys(
                        (
                            work.command.receiving_location_id,
                            recipient.destination_id or work.command.receiving_location_id,
                        )
                    ):
                        await self.access.require(
                            session,
                            work.actor,
                            MaterialPermission.ALLOCATION_MANAGE,
                            MaterialScope(
                                work.scope.project_id,
                                work.scope.object_id,
                                location,
                                recipient.section_id,
                                recipient.system_id,
                                recipient.contractor_id,
                            ),
                            historical=historical,
                        )

    async def _post_line(
        self,
        session: AsyncSession,
        work: Posting,
        receipt: MaterialReceipt,
        item: LineQuantities,
    ) -> None:
        line = MaterialReceiptLine(
            receipt_id=receipt.id,
            object_id=work.scope.object_id,
            material_id=item.line.material_id,
            shipment_line_id=item.line.shipment_line_id,
            shipment_id=work.intake.shipment_id if item.line.shipment_line_id is not None else None,
            quantity=item.accepted,
            source_quantity=item.line.physical_count,
        )
        session.add(line)
        await session.flush()
        for counted_lot in item.line.lots:
            lot = MaterialLot(
                project_id=work.scope.project_id,
                object_id=work.scope.object_id,
                material_id=line.material_id,
                receipt_line_id=line.id,
                owner_organization_id=work.command.owner_organization_id,
                receiving_location_id=work.command.receiving_location_id,
                quantity=counted_lot.quantity,
                damaged=counted_lot.damaged,
                batch_original=counted_lot.batch,
                serial_original=counted_lot.serial,
            )
            session.add(lot)
            await session.flush()
            if counted_lot.purpose is not None and counted_lot.purpose_evidence is not None:
                session.add(
                    MaterialLotPurpose(
                        lot_id=lot.id,
                        actor_id=work.actor.user_id,
                        purpose=counted_lot.purpose,
                        evidence=counted_lot.purpose_evidence,
                        origin="receipt",
                    )
                )
            event = MaterialEvent(lot_id=lot.id, actor_id=work.actor.user_id, kind="RECEIVE")
            session.add(event)
            await session.flush()
            place = dict(
                project_id=work.scope.project_id,
                object_id=work.scope.object_id,
                lot_id=lot.id,
                storage_location_id=lot.receiving_location_id,
            )
            initial = MaterialSlice(**place, event_id=event.id, quantity=counted_lot.quantity)
            session.add(initial)
            await session.flush()
            portions = [
                MaterialSlice(
                    **place,
                    quantity=count,
                    contractor_organization_id=target.contractor_id,
                    location_id=target.destination_id,
                    section_id=target.section_id,
                    system_id=target.system_id,
                )
                for target, count in self._requests(work.command, counted_lot)
            ]
            if portions:
                await self.allocation.split_current(session, work.actor.user_id, initial, portions)

    @staticmethod
    def _summary(
        work: Posting,
        receipt_id: UUID,
        checked: list[LineQuantities],
        levels: Coverage,
    ) -> dict[str, object]:
        output: list[dict[str, object]] = []
        order_totals: dict[str, dict[str, object]] = {}
        for item in checked:
            planned_id = item.line.shipment_line_id
            line: dict[str, object] = {
                "shipment_line_id": str(planned_id) if planned_id else None,
                "material_id": str(item.line.material_id),
                "accepted": str(item.accepted),
                "physical": str(item.counted),
                "documented": str(item.documented) if item.documented is not None else None,
                "rejected": str(item.rejected),
                "reason": item.line.discrepancy_reason,
                "base_unit_id": str(item.base_unit_id),
            }
            if item.conversion is not None:
                line["conversion"] = {
                    "source_unit_id": str(item.conversion.source_unit_id),
                    "version": item.conversion.version,
                    "numerator": item.conversion.numerator,
                    "denominator": item.conversion.denominator,
                    "approved_by": str(item.conversion.actor_id),
                }
            discrepancies = []
            if item.rejected:
                discrepancies.append("rejected")
            if any(lot.damaged for lot in item.line.lots):
                discrepancies.append("damaged")
            if item.documented is not None and item.documented != item.counted:
                discrepancies.append("document_count_mismatch")
            if planned_id is not None:
                context = work.plans[planned_id]
                line.update(
                    MaterialReceiving._fulfillment(
                        context.shipment_line.quantity,
                        levels.after_lines[planned_id],
                    )
                )
                if levels.after_lines[planned_id] < context.shipment_line.quantity:
                    discrepancies.append("shortage")
                elif (
                    levels.after_lines[planned_id] > context.shipment_line.quantity
                    and item.accepted
                ):
                    discrepancies.append("excess")
                order = context.order_line
                order_totals[str(order.id)] = MaterialReceiving._fulfillment(
                    order.quantity,
                    levels.after_orders[order.id],
                )
            if discrepancies and item.line.discrepancy_reason is None:
                raise ValueError("A discrepancy reason is required")
            line["discrepancies"] = discrepancies
            output.append(line)
        proposed: dict[str, object] = {
            "id": str(receipt_id),
            "intake_id": str(work.intake.id),
            "version": work.draft.version,
            "lines": output,
            "order_coverage": order_totals,
            "missing_documents": work.command.missing_documents,
            "approval_id": str(work.approval.id)
            if work.approval is not None
            and MaterialReceiving._needs_approval(work, levels, checked)
            else None,
        }
        return proposed

    @staticmethod
    def _fulfillment(planned: Decimal, received: Decimal) -> dict[str, object]:
        if received == 0:
            status = "none"
        elif received < planned:
            status = "partial"
        elif received == planned:
            status = "exact"
        else:
            status = "authorized_excess"
        return {
            "planned": str(planned),
            "received": str(received),
            "outstanding": str(max(Decimal(0), planned - received)),
            "coverage": status,
        }

    async def _project_result(
        self,
        session: AsyncSession,
        work: Posting,
        summary: dict[str, object],
    ) -> dict[str, object]:
        # Order coverage may span other receiving locations. Expose it only to
        # an operator with full-object or broader receipt permission.
        try:
            await self.access.require(
                session, work.actor, MaterialPermission.RECEIPT_CONFIRM, work.scope
            )
        except AccessDeniedError:
            return {key: value for key, value in summary.items() if key != "order_coverage"}
        return summary

    async def review(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
    ) -> dict[str, object]:
        intake = await self._intake(session, identifier)
        scope = MaterialScope(intake.project_id, intake.object_id)
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        version = await self._latest(session, identifier)
        request = DraftInput.model_validate(version.payload)
        plans = await planned_contexts(session, scope, request, lock_orders=True)
        permission = MaterialPermission.RECEIPT_EXCEPTION_APPROVE
        await self._require(session, actor, permission, scope, request, plans, historical=True)
        checked = await self._check(session, scope, request)
        levels = await coverage(session, plans, checked)
        object_scope_allowed = await self._may_view_orders(session, actor, permission, scope)
        projection: dict[str, object] = {
            **self._draft_result(version),
            "coverage_digest": self._coverage_digest(levels, include_orders=object_scope_allowed),
            "measured_counts": [item.model_dump(mode="json") for item in request.measurements],
            "evidence": [item.model_dump(mode="json") for item in request.evidence],
            "handover_evidence": request.handover_evidence,
            "unplanned_reason": request.unplanned_reason,
            "lines": [
                {
                    "shipment_line_id": item.line.shipment_line_id,
                    "material_id": item.line.material_id,
                    "accepted": str(item.accepted),
                    "physical": str(item.counted),
                    "rejected": str(item.rejected),
                    "documented": str(item.documented) if item.documented is not None else None,
                    "reason": item.line.discrepancy_reason,
                }
                for item in checked
            ],
            "shipment_coverage": {
                str(identifier): self._fulfillment(
                    plan.shipment_line.quantity, levels.after_lines[identifier]
                )
                for identifier, plan in plans.items()
            },
        }
        if not object_scope_allowed:
            return projection
        projection["order_coverage"] = {
            str(plan.order_line.id): self._fulfillment(
                plan.order_line.quantity,
                levels.after_orders[plan.order_line.id],
            )
            for plan in plans.values()
        }
        return projection

    async def shipment_coverage(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
    ) -> dict[str, object]:
        shipment = await session.get(MaterialShipment, identifier)
        if shipment is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(shipment.project_id, shipment.object_id)
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        permission = MaterialPermission.RECEIPT_CONFIRM
        rows = (
            (
                await session.execute(
                    select(MaterialShipmentLine, MaterialOrderLine, MaterialPlannedLine)
                    .join(
                        MaterialPlannedLine,
                        MaterialPlannedLine.shipment_line_id == MaterialShipmentLine.id,
                    )
                    .join(
                        MaterialOrderLine, MaterialOrderLine.id == MaterialPlannedLine.order_line_id
                    )
                    .where(MaterialPlannedLine.shipment_id == identifier)
                )
            )
            .tuples()
            .all()
        )
        await session.execute(
            select(MaterialOrderLine.id)
            .where(MaterialOrderLine.id.in_({order.id for _, order, _ in rows}))
            .order_by(MaterialOrderLine.id)
            .with_for_update(read=True)
        )
        plans: dict[UUID, PlannedContext] = {}
        for line, order, placement in rows:
            await self.access.require(
                session,
                actor,
                permission,
                MaterialScope(
                    scope.project_id,
                    scope.object_id,
                    placement.location_id,
                    placement.section_id,
                    placement.system_id,
                    placement.contractor_organization_id,
                ),
                historical=True,
            )
            plans[line.id] = PlannedContext(line, order, placement)
        if not plans:
            raise AccessDeniedError("Access denied")
        levels = await coverage(session, plans, [])
        result: dict[str, object] = {
            "lines": {
                str(key): self._fulfillment(plan.shipment_line.quantity, levels.before_lines[key])
                for key, plan in plans.items()
            }
        }
        try:
            await self.access.require(session, actor, permission, scope)
        except AccessDeniedError:
            return result
        result["order_coverage"] = {
            str(plan.order_line.id): self._fulfillment(
                plan.order_line.quantity,
                levels.before_orders[plan.order_line.id],
            )
            for plan in plans.values()
        }
        return result

    async def receipt(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
    ) -> dict[str, object]:
        row = await session.get(MaterialReceipt, identifier)
        if row is None or row.draft_version_id is None or row.confirmation is None:
            raise AccessDeniedError("Access denied")
        intake = await self._intake(session, row.intake_id)
        scope = MaterialScope(row.project_id, row.object_id)
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        version = await session.get(ReceiptDraftVersion, row.draft_version_id)
        if version is None:
            raise AccessDeniedError("Access denied")
        request = DraftInput.model_validate(version.payload)
        plans = await planned_contexts(session, scope, request)
        await self._require(
            session,
            actor,
            MaterialPermission.RECEIPT_CONFIRM,
            scope,
            request,
            plans,
            historical=True,
        )
        work = Posting(intake, version, request, scope, actor, plans, None)
        result = await self._project_result(session, work, row.confirmation)
        return {
            **result,
            "handover_reference": request.handover_reference,
            "handover_evidence": request.handover_evidence,
            "counted_at": request.counted_at,
            "evidence_actor_id": str(version.actor_id),
            "evidence_recorded_at": version.created_at,
            "evidence": [item.model_dump(mode="json") for item in request.evidence],
            "measured_counts": [item.model_dump(mode="json") for item in request.measurements],
            "source_counts": [
                {
                    "material_id": str(item.material_id),
                    "physical": item.physical_count,
                    "documented": item.document_count,
                    "source_unit_id": str(item.source_unit_id),
                    "rejected_portions": [
                        part.model_dump(mode="json") for part in item.rejected_portions
                    ],
                }
                for item in request.lines
            ],
        }

    async def allocations(
        self,
        session: AsyncSession,
        actor_id: UUID,
        identifier: UUID,
    ) -> dict[str, object]:
        receipt = await session.get(MaterialReceipt, identifier)
        if receipt is None:
            raise AccessDeniedError("Access denied")
        await self.access.lock_scope(session, receipt.project_id, receipt.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        stmt = (
            select(MaterialSlice, MaterialLot)
            .join(MaterialLot, MaterialLot.id == MaterialSlice.lot_id)
            .join(MaterialReceiptLine, MaterialReceiptLine.id == MaterialLot.receipt_line_id)
            .where(
                MaterialReceiptLine.receipt_id == identifier,
                ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
            )
            .order_by(MaterialSlice.id)
        )
        if actor.is_contractor:
            stmt = stmt.where(MaterialSlice.contractor_organization_id == actor.organization_id)
        items: list[dict[str, object]] = []
        for portion, lot in (await session.execute(stmt)).tuples():
            try:
                await self.allocation.require_slice(
                    session, actor, MaterialPermission.VIEW, portion
                )
            except AccessDeniedError:
                continue
            items.append(
                {
                    "id": str(portion.id),
                    "material_id": str(lot.material_id),
                    "quantity": str(portion.quantity),
                    "contractor_id": portion.contractor_organization_id,
                    "destination_id": portion.location_id,
                    "damaged": lot.damaged,
                    "inspection": portion.inspection,
                }
            )
        if not items:
            raise AccessDeniedError("Access denied")
        return {"allocations": items}

    @staticmethod
    def _audit(
        session: AsyncSession, scope: MaterialScope, actor_id: UUID, action: str, identifier: UUID
    ) -> None:
        AuditService.record(
            session,
            action=action,
            entity_type="MATERIAL_RECEIVING",
            entity_id=identifier,
            actor_user_id=actor_id,
            project_id=scope.project_id,
        )

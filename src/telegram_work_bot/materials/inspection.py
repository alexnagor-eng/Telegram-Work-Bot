"""Versioned inspections against exact current portions; stock custody is unchanged."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models.identity import Organization
from telegram_work_bot.db.models.inspection import InspectionProfile, InspectionRecord
from telegram_work_bot.db.models.materials import (
    Material,
    MaterialEvent,
    MaterialIntake,
    MaterialLot,
    MaterialReceipt,
    MaterialReceiptLine,
    MaterialSlice,
)
from telegram_work_bot.db.models.project import Project, Unit
from telegram_work_bot.db.models.receiving import ReceiptDraftVersion, ReceiptIntakeIdentity
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.inspection_schemas import (
    Action,
    Assign,
    Customer,
    Decide,
    Documents,
    EvidenceLink,
    Party,
    Profile,
    Resolve,
)
from telegram_work_bot.materials.purpose import INSTALLATION_PURPOSES
from telegram_work_bot.materials.receiving import digest
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService


class InspectionConflict(ValueError):
    """The operation no longer matches an authorized inspection state."""


PERMISSIONS = {
    "assign": MaterialPermission.INSPECTION_ASSIGN,
    "documents": MaterialPermission.INSPECTION_DOCUMENTS,
    "customer": MaterialPermission.INSPECTION_CUSTOMER,
    "decide": MaterialPermission.INSPECTION_DECIDE,
    "resolve": MaterialPermission.INSPECTION_DECIDE,
}


class MaterialInspection:
    def __init__(self) -> None:
        self.access = MaterialAccess()

    async def _begin(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        key: str,
        *actors: UUID,
        profile_read: bool = False,
    ) -> Principal:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )
        if profile_read:
            await session.execute(
                text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:key, 0))"),
                {"key": f"m13:inspection:profiles:{scope.object_id}"},
            )
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, *actors)
        return await self.access.principal(session, actors[0])

    async def profile(
        self,
        session: AsyncSession,
        scope: MaterialScope,
        lot_id: UUID,
        actor_id: UUID,
        key: UUID,
        request: Profile,
    ) -> dict[str, object]:
        # A distinct object-wide advisory lock orders profile versions across editors.
        actor = await self._begin(
            session, scope, f"m13:inspection:profiles:{scope.object_id}", actor_id
        )
        lot = await session.get(MaterialLot, lot_id, with_for_update=True)
        if lot is None or (lot.project_id, lot.object_id) != (scope.project_id, scope.object_id):
            raise AccessDeniedError("Access denied")
        await self._require(session, actor, MaterialPermission.INSPECTION_ASSIGN, lot, None)
        fingerprint = digest(lot_id, self._profile_payload(request))
        previous = await session.scalar(
            select(InspectionProfile).where(
                InspectionProfile.object_id == scope.object_id,
                InspectionProfile.command_key == key,
            )
        )
        if previous is not None:
            if previous.actor_id != actor_id or previous.digest != fingerprint:
                raise InspectionConflict("Command conflict")
            return {"id": previous.id, "version": previous.version}
        last = await self._profile(session, scope, lot.id)
        row = InspectionProfile(
            project_id=scope.project_id,
            object_id=scope.object_id,
            lot_id=lot.id,
            actor_id=actor_id,
            command_key=key,
            digest=fingerprint,
            version=last.version + 1 if last else 1,
            requirements=self._profile_payload(request),
        )
        session.add(row)
        await session.flush()
        self._audit(session, scope, actor_id, "PROFILE", row.id)
        return {"id": row.id, "version": row.version}

    @staticmethod
    def _profile_payload(request: Profile) -> dict[str, object]:
        payload = request.model_dump(mode="json")
        for field in ("required_documents", "required_checks"):
            value = payload[field]
            if isinstance(value, list):
                payload[field] = sorted(value)
        return payload

    @staticmethod
    async def _profile(
        session: AsyncSession,
        scope: MaterialScope,
        lot_id: UUID,
    ) -> InspectionProfile | None:
        return (
            await session.scalars(
                select(InspectionProfile)
                .where(
                    InspectionProfile.object_id == scope.object_id,
                    InspectionProfile.project_id == scope.project_id,
                    InspectionProfile.lot_id == lot_id,
                )
                .order_by(InspectionProfile.version.desc())
                .limit(1)
            )
        ).first()

    @staticmethod
    async def _assignment(
        session: AsyncSession,
        lot_id: UUID,
        party: Party,
    ) -> InspectionRecord | None:
        return (
            await session.scalars(
                select(InspectionRecord)
                .where(
                    InspectionRecord.lot_id == lot_id,
                    InspectionRecord.kind == "assign",
                    InspectionRecord.payload["party"].as_string() == party,
                )
                .order_by(InspectionRecord.sequence.desc())
                .limit(1)
            )
        ).first()

    @staticmethod
    def _assignee(record: InspectionRecord | None) -> UUID | None:
        return UUID(str(record.payload["assignee_id"])) if record else None

    async def _require(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        lot: MaterialLot,
        subject: MaterialSlice | None,
        *,
        historical: bool = False,
    ) -> None:
        if subject is None and not historical:
            portions = (
                await session.scalars(
                    select(MaterialSlice)
                    .where(
                        MaterialSlice.lot_id == lot.id,
                        MaterialSlice.custody == "ON_SITE",
                        ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
                    )
                    .order_by(MaterialSlice.id)
                )
            ).all()
            if not portions:
                raise AccessDeniedError("Access denied")
            for portion in portions:
                await self._require(session, actor, permission, lot, portion)
            return
        places = [subject.storage_location_id if subject is not None else lot.receiving_location_id]
        if (
            subject is not None
            and subject.location_id is not None
            and subject.location_id not in places
        ):
            places.append(subject.location_id)
        for location in places:
            await self.access.require(
                session,
                actor,
                permission,
                MaterialScope(
                    lot.project_id,
                    lot.object_id,
                    location,
                    subject.section_id if subject else None,
                    subject.system_id if subject else None,
                    subject.contractor_organization_id if subject else None,
                ),
                historical=historical,
            )

    @staticmethod
    async def _subject(
        session: AsyncSession,
        lot: MaterialLot,
        identifier: UUID,
    ) -> MaterialSlice:
        subject = await session.get(MaterialSlice, identifier)
        if subject is None or subject.lot_id != lot.id:
            raise AccessDeniedError("Access denied")
        return subject

    async def action(
        self,
        session: AsyncSession,
        actor_id: UUID,
        lot_id: UUID,
        key: UUID,
        request: Action,
    ) -> dict[str, object]:
        lot = await session.get(MaterialLot, lot_id)
        if lot is None:
            raise AccessDeniedError("Access denied")
        scope = MaterialScope(lot.project_id, lot.object_id)
        extra = (request.assignee_id,) if isinstance(request, Assign) else ()
        actor = await self._begin(
            session,
            scope,
            f"m13:inspection:{scope.object_id}:{request.kind}:{key}",
            actor_id,
            *extra,
            profile_read=True,
        )
        # Profile and lot operations share owner/catalog and principal locks.
        await session.get(MaterialLot, lot_id, with_for_update=True)
        permission = PERMISSIONS[request.kind]
        target: MaterialSlice | None = None
        if isinstance(request, Documents | Customer | Decide):
            target = await self._subject(session, lot, request.subject_id)
        if isinstance(request, Resolve):
            finding = await session.get(InspectionRecord, request.nonconformity_id)
            if finding is None or finding.lot_id != lot.id or finding.result_slice_id is None:
                raise AccessDeniedError("Access denied")
            target = await self._subject(session, lot, finding.result_slice_id)
        if isinstance(request, Resolve):
            assert target is not None
            affected_portions = await self._descendants(session, target)
            if not affected_portions:
                raise AccessDeniedError("Access denied")
            for affected in affected_portions:
                await self._require(session, actor, permission, lot, affected, historical=True)
        else:
            await self._require(
                session, actor, permission, lot, target, historical=not isinstance(request, Assign)
            )
        fingerprint = digest(lot_id, request)
        previous = await session.scalar(
            select(InspectionRecord).where(
                InspectionRecord.object_id == scope.object_id,
                InspectionRecord.kind == request.kind,
                InspectionRecord.command_key == key,
            )
        )
        if previous is not None:
            if (
                previous.actor_id != actor_id
                or previous.digest != fingerprint
                or previous.lot_id != lot_id
            ):
                raise InspectionConflict("Command conflict")
            original = (
                await self._subject(session, lot, previous.subject_id)
                if previous.subject_id
                else None
            )
            if not isinstance(request, Resolve):
                await self._require(
                    session,
                    actor,
                    permission,
                    lot,
                    original,
                    historical=not isinstance(request, Assign),
                )
            return self._result(previous)

        subject: MaterialSlice | None = None
        predecessor: UUID | None = None
        profile: InspectionProfile | None = None
        payload = request.model_dump(mode="json")
        payload["actor_name"] = actor.full_name
        if isinstance(request, Assign):
            await self._require(session, actor, permission, lot, None)
            assignee = await self.access.principal(session, request.assignee_id)
            await self._require(
                session,
                assignee,
                PERMISSIONS["customer" if request.party == "customer" else "decide"],
                lot,
                None,
            )
            other = await self._assignment(
                session, lot_id, "customer" if request.party == "contractor" else "contractor"
            )
            if self._assignee(other) == assignee.user_id:
                raise InspectionConflict("Inspection parties must have different representatives")
        elif isinstance(request, Resolve):
            recorded = await session.get(InspectionRecord, request.nonconformity_id)
            if (
                recorded is None
                or recorded.lot_id != lot_id
                or recorded.result_slice_id is None
                or not recorded.payload.get("nonconformity")
            ):
                raise AccessDeniedError("Access denied")
            subject = target
            await self._assigned(session, lot, actor_id, "contractor")
            await self._validate_evidence(session, lot, [request.evidence])
            if await session.scalar(
                select(
                    exists().where(
                        InspectionRecord.kind == "resolve",
                        InspectionRecord.predecessor_id == recorded.id,
                    )
                )
            ):
                raise InspectionConflict("Finding already resolved")
            predecessor = recorded.id
        else:
            subject = await self._subject(session, lot, request.subject_id)
            await self._require(session, actor, permission, lot, subject)
            if subject.custody != "ON_SITE" or await session.scalar(
                select(
                    exists().where(
                        MaterialEvent.source_slice_id == subject.id,
                    )
                )
            ):
                raise InspectionConflict("Current on-site portion required")
            profile = await self._profile(session, scope, lot.id)
            if profile is None or request.profile_id != profile.id:
                raise InspectionConflict("Current inspection profile required")
            if isinstance(request, Customer | Decide):
                material = await session.get(Material, lot.material_id)
                if (
                    material is None
                    or request.quantity > subject.quantity
                    or request.quantity % material.unit_increment
                ):
                    raise ValueError("Invalid inspected quantity")
                authority = await self._assigned(
                    session,
                    lot,
                    actor_id,
                    "customer" if isinstance(request, Customer) else "contractor",
                )
                payload["authority_record_id"] = str(authority.id)
            if isinstance(request, Customer):
                await self._validate_evidence(session, lot, [request.verification.evidence])
            if isinstance(request, Documents):
                await self._validate_evidence(
                    session,
                    lot,
                    [document.evidence for document in request.documents.values()],
                )
            if isinstance(request, Decide):
                links = [*request.evidence, *request.photographs]
                if request.nonconformity is not None:
                    links.append(request.nonconformity.evidence)
                await self._validate_evidence(session, lot, links)
                history = await self._lineage(session, subject.id)
                await self._validate_time(session, lot, history, request)
                payload["journal_snapshot"] = await self._journal_receipt(session, lot)
                predecessor = history[0].id if history else None
                payload.update(
                    await self._decision(session, lot, subject, profile, history, request, actor_id)
                )
                payload["inspector_id"] = str(actor_id)

        row = InspectionRecord(
            project_id=scope.project_id,
            object_id=scope.object_id,
            lot_id=lot_id,
            subject_id=subject.id if subject else None,
            profile_id=profile.id if profile else None,
            predecessor_id=predecessor,
            actor_id=actor_id,
            kind=request.kind,
            command_key=key,
            digest=fingerprint,
            occurred_at=request.occurred_at if isinstance(request, Decide) else datetime.now(UTC),
            payload=payload,
        )
        async with session.begin_nested():
            if isinstance(request, Decide):
                assert subject is not None
                await self._partition(session, row, subject, request)
            session.add(row)
            await session.flush()
            self._audit(session, scope, actor_id, request.kind, row.id)
            await session.flush()
            if isinstance(request, Decide):
                await session.execute(
                    text(
                        "SET CONSTRAINTS m13_validate_totals, m13_inspection_event_proof IMMEDIATE"
                    )
                )
                await session.execute(
                    text("SET CONSTRAINTS m13_validate_totals, m13_inspection_event_proof DEFERRED")
                )
        return self._result(row)

    async def _assigned(
        self,
        session: AsyncSession,
        lot: MaterialLot,
        actor_id: UUID,
        party: Party,
    ) -> InspectionRecord:
        assignment = await self._assignment(session, lot.id, party)
        other = await self._assignment(
            session, lot.id, "customer" if party == "contractor" else "contractor"
        )
        if (
            assignment is None
            or self._assignee(assignment) != actor_id
            or self._assignee(other) == actor_id
        ):
            raise AccessDeniedError("Access denied")

        return assignment

    @staticmethod
    async def _descendants(session: AsyncSession, portion: MaterialSlice) -> list[MaterialSlice]:
        descendants = (
            select(MaterialSlice.id).where(MaterialSlice.id == portion.id).cte(recursive=True)
        )
        descendants = descendants.union_all(
            select(MaterialSlice.id)
            .join(MaterialEvent, MaterialEvent.id == MaterialSlice.event_id)
            .join(descendants, descendants.c.id == MaterialEvent.source_slice_id)
        )
        return list(
            (
                await session.scalars(
                    select(MaterialSlice)
                    .join(descendants, descendants.c.id == MaterialSlice.id)
                    .where(~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id))
                )
            ).all()
        )

    @staticmethod
    async def _lineage(session: AsyncSession, subject_id: UUID) -> list[InspectionRecord]:
        ancestry = (
            select(MaterialSlice.id, MaterialSlice.event_id)
            .where(
                MaterialSlice.id == subject_id,
            )
            .cte(recursive=True)
        )
        ancestry = ancestry.union_all(
            select(MaterialSlice.id, MaterialSlice.event_id)
            .join(MaterialEvent, MaterialEvent.source_slice_id == MaterialSlice.id)
            .join(ancestry, ancestry.c.event_id == MaterialEvent.id)
        )
        return list(
            (
                await session.scalars(
                    select(InspectionRecord)
                    .join(
                        ancestry,
                        ancestry.c.id == InspectionRecord.result_slice_id,
                    )
                    .order_by(InspectionRecord.sequence.desc())
                )
            ).all()
        )

    @staticmethod
    async def _validate_evidence(
        session: AsyncSession,
        lot: MaterialLot,
        links: list[EvidenceLink],
    ) -> None:
        if not any(link.receipt_index is not None for link in links):
            return  # The applicable scoped operator attests the external provenance.
        payload = await session.scalar(
            select(ReceiptDraftVersion.payload)
            .join(MaterialReceipt, MaterialReceipt.draft_version_id == ReceiptDraftVersion.id)
            .join(MaterialReceiptLine, MaterialReceiptLine.receipt_id == MaterialReceipt.id)
            .where(MaterialReceiptLine.id == lot.receipt_line_id)
        )
        refs = payload.get("evidence", []) if isinstance(payload, dict) else []
        for link in links:
            if link.receipt_index is None:
                continue
            index = link.receipt_index
            if (
                not isinstance(refs, list)
                or index >= len(refs)
                or any(
                    refs[index].get(field) != getattr(link, field)
                    for field in ("reference", "source", "provenance")
                )
            ):
                raise AccessDeniedError("Access denied")

    @staticmethod
    async def _validate_time(
        session: AsyncSession,
        lot: MaterialLot,
        history: list[InspectionRecord],
        request: Decide,
    ) -> None:
        arrival = await session.scalar(
            select(MaterialIntake.counted_at)
            .join(MaterialReceipt, MaterialReceipt.intake_id == MaterialIntake.id)
            .join(MaterialReceiptLine, MaterialReceiptLine.receipt_id == MaterialReceipt.id)
            .where(MaterialReceiptLine.id == lot.receipt_line_id)
        )
        resolution = await session.scalar(
            select(func.max(InspectionRecord.occurred_at)).where(
                InspectionRecord.kind == "resolve",
                InspectionRecord.predecessor_id.in_([item.id for item in history]),
            )
        )
        floors = [
            value
            for value in (arrival, resolution, *(row.occurred_at for row in history))
            if value is not None
        ]
        if request.occurred_at > datetime.now(UTC) or any(
            request.occurred_at < value for value in floors
        ):
            raise InspectionConflict(
                "Inspection time precedes count or precedent, or is in the future"
            )

    async def _decision(
        self,
        session: AsyncSession,
        lot: MaterialLot,
        source: MaterialSlice,
        profile: InspectionProfile,
        history: list[InspectionRecord],
        request: Decide,
        actor_id: UUID,
    ) -> dict[str, object]:
        previous_evidence = (
            await session.scalars(
                select(InspectionRecord)
                .where(
                    InspectionRecord.subject_id == source.id,
                    InspectionRecord.profile_id == profile.id,
                    InspectionRecord.kind.in_(("documents", "customer")),
                )
                .order_by(InspectionRecord.sequence.desc())
            )
        ).all()
        doc = next((entry for entry in previous_evidence if entry.kind == "documents"), None)
        customer = next(
            (
                entry
                for entry in previous_evidence
                if entry.kind == "customer"
                and Decimal(str(entry.payload["quantity"])) == request.quantity
            ),
            None,
        )
        current_customer = await self._assignment(session, lot.id, "customer")
        if customer is not None and (
            current_customer is None
            or customer.actor_id == actor_id
            or customer.actor_id != self._assignee(current_customer)
            or customer.payload.get("authority_record_id") != str(current_customer.id)
        ):
            customer = None
        evidence: dict[str, object] = {
            "profile_version": profile.version,
            "profile_source": profile.requirements["source"],
            "document_checks": doc.payload["documents"] if doc else {},
            "documents_actor_id": str(doc.actor_id) if doc else None,
            "customer_actor_id": str(customer.actor_id) if customer else None,
            "customer_actor_name": customer.payload.get("actor_name") if customer else None,
            "customer_verification": customer.payload["verification"] if customer else None,
            "instrumental_required": profile.requirements.get("instrumental_required"),
        }
        if request.disposition != "APPROVED":
            if (
                request.nonconformity is None
                or request.nonconformity.deadline < request.occurred_at
            ):
                raise ValueError("A finding and valid corrective deadline are required")
            return evidence
        if request.nonconformity is not None:
            raise InspectionConflict("An unresolved finding blocks approval")
        resolved = []
        for previous in history:
            if not previous.payload.get("nonconformity"):
                continue
            closure = await session.scalar(
                select(InspectionRecord).where(
                    InspectionRecord.kind == "resolve",
                    InspectionRecord.predecessor_id == previous.id,
                )
            )
            if closure is None:
                raise InspectionConflict("A corrective finding remains open")
            resolved.append(
                {
                    "decision_id": str(previous.id),
                    "resolution_id": str(closure.id),
                    "actor": closure.payload.get("actor_name"),
                    "reason": closure.payload.get("reason"),
                    "evidence": closure.payload.get("evidence"),
                    "time": closure.occurred_at.isoformat(),
                }
            )
        evidence["resolved_findings"] = resolved
        rules = Profile.model_validate(profile.requirements)
        if (
            rules.required_checks is None
            or rules.required_documents is None
            or rules.instrumental_required is None
            or rules.customer_required is None
        ):
            raise InspectionConflict("Mandatory inspection requirements are unknown")
        if any(
            name not in request.checks or not request.checks[name].passed
            for name in rules.required_checks
        ) or any(not item.passed for item in request.checks.values()):
            raise InspectionConflict("Required technical checks have not passed")
        if lot.damaged and ("visual" not in request.checks or not request.checks["visual"].passed):
            raise InspectionConflict("Damaged goods require a recorded visual pass")
        if (rules.instrumental_required and request.instrumental is None) or (
            request.instrumental is not None and not request.instrumental.passed
        ):
            raise InspectionConflict("Instrumental evidence does not support approval")
        if rules.required_documents:
            documents = (
                Documents.model_validate(
                    {
                        key: value
                        for key, value in doc.payload.items()
                        if key in Documents.model_fields
                    }
                ).documents
                if doc
                else {}
            )
            if any(
                name not in documents or not documents[name].passed
                for name in rules.required_documents
            ):
                raise InspectionConflict("Required documents have not passed verification")
        valid_customer = (
            customer is not None
            and isinstance(verification := customer.payload.get("verification"), dict)
            and verification.get("passed") is True
        )
        if (rules.customer_required or customer is not None) and not valid_customer:
            raise InspectionConflict("Independent customer verification is required")
        return evidence

    @staticmethod
    async def _partition(
        session: AsyncSession,
        row: InspectionRecord,
        source: MaterialSlice,
        request: Decide,
    ) -> None:
        event = MaterialEvent(
            lot_id=source.lot_id, source_slice_id=source.id, actor_id=row.actor_id, kind="INSPECT"
        )
        session.add(event)
        await session.flush()
        values = {
            "event_id": event.id,
            "lot_id": source.lot_id,
            "project_id": source.project_id,
            "object_id": source.object_id,
            "location_id": source.location_id,
            "section_id": source.section_id,
            "system_id": source.system_id,
            "contractor_organization_id": source.contractor_organization_id,
            "storage_location_id": source.storage_location_id,
            "custody": source.custody,
        }
        inspected = MaterialSlice(
            **values, quantity=request.quantity, inspection=request.disposition
        )
        session.add(inspected)
        if request.quantity < source.quantity:
            session.add(
                MaterialSlice(
                    **values,
                    quantity=source.quantity - request.quantity,
                    inspection=source.inspection,
                )
            )
        await session.flush()
        row.result_slice_id = inspected.id
        row.result_event_id = event.id

    @staticmethod
    def _result(row: InspectionRecord) -> dict[str, object]:
        return {
            "id": row.id,
            "lot_id": row.lot_id,
            "kind": row.kind,
            "result_slice_id": row.result_slice_id,
        }

    @staticmethod
    def _audit(
        session: AsyncSession, scope: MaterialScope, actor_id: UUID, action: str, identifier: UUID
    ) -> None:
        AuditService.record(
            session,
            action=f"MATERIAL_INSPECTION_{action.upper()}",
            entity_type="MATERIAL_INSPECTION",
            entity_id=identifier,
            actor_user_id=actor_id,
            project_id=scope.project_id,
        )

    async def lots(
        self,
        session: AsyncSession,
        actor_id: UUID,
        scope: MaterialScope,
        *,
        wanted: UUID | None = None,
    ) -> list[dict[str, object]]:
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        if actor.is_contractor:
            raise AccessDeniedError("Access denied")
        stmt = select(MaterialLot).where(
            MaterialLot.project_id == scope.project_id,
            MaterialLot.object_id == scope.object_id,
        )
        if wanted is not None:
            stmt = stmt.where(MaterialLot.id == wanted)
        lots = (await session.scalars(stmt.order_by(MaterialLot.created_at.desc()))).all()
        output = []
        for lot in lots:
            subjects = (
                await session.scalars(
                    select(MaterialSlice).where(
                        MaterialSlice.lot_id == lot.id,
                        ~exists().where(MaterialEvent.source_slice_id == MaterialSlice.id),
                    )
                )
            ).all()
            visible = []
            for subject in subjects:
                for permission in (
                    MaterialPermission.INSPECTION_ASSIGN,
                    MaterialPermission.INSPECTION_DECIDE,
                    MaterialPermission.INSPECTION_CUSTOMER,
                    MaterialPermission.INSPECTION_DOCUMENTS,
                    MaterialPermission.VIEW,
                ):
                    try:
                        await self._require(session, actor, permission, lot, subject)
                    except AccessDeniedError:
                        continue
                    visible.append(
                        {
                            "id": subject.id,
                            "quantity": subject.quantity,
                            "inspection": subject.inspection,
                        }
                    )
                    break
            if not visible:
                continue
            profile = await self._profile(session, scope, lot.id)
            output.append(
                {
                    "id": lot.id,
                    "receipt_line_id": lot.receipt_line_id,
                    "material_id": lot.material_id,
                    "damaged": lot.damaged,
                    "portions": visible,
                    "profile": {
                        "id": profile.id,
                        "version": profile.version,
                        "requirements": profile.requirements,
                    }
                    if profile
                    else None,
                }
            )
            if len(output) >= 100:
                break
        if not output:
            raise AccessDeniedError("Access denied")
        return output

    async def _visible_predecessor(
        self,
        session: AsyncSession,
        actor: Principal,
        permission: MaterialPermission,
        lot: MaterialLot,
        identifier: UUID,
    ) -> bool:
        origin = await session.get(InspectionRecord, identifier)
        if origin is None or origin.lot_id != lot.id or origin.subject_id is None:
            return False
        subject = await self._subject(session, lot, origin.subject_id)
        try:
            await self._require(session, actor, permission, lot, subject, historical=True)
            if permission == MaterialPermission.INSPECTION_EXPORT:
                for required in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
                    await self._require(session, actor, required, lot, subject, historical=True)
        except AccessDeniedError:
            return False
        return True

    async def journal(
        self,
        session: AsyncSession,
        actor_id: UUID,
        scope: MaterialScope,
        *,
        lot_id: UUID | None = None,
        export: bool = False,
        offset: int = 0,
        limit: int = 100,
    ) -> list[dict[str, object]]:
        await self.access.lock_scope(session, scope.project_id, scope.object_id)
        await self.access.lock_principals(session, actor_id)
        actor = await self.access.principal(session, actor_id)
        permission = MaterialPermission.INSPECTION_EXPORT if export else MaterialPermission.VIEW
        if actor.is_contractor:
            raise AccessDeniedError("Access denied")
        stmt = select(InspectionRecord).where(
            InspectionRecord.object_id == scope.object_id,
            InspectionRecord.project_id == scope.project_id,
        )
        if lot_id is not None:
            stmt = stmt.where(InspectionRecord.lot_id == lot_id)
        if export:
            stmt = stmt.where(InspectionRecord.kind == "decide")
        rows = (await session.scalars(stmt.order_by(InspectionRecord.sequence))).all()
        output = []
        authorized = 0
        for record in rows:
            lot = await session.get(MaterialLot, record.lot_id)
            assert lot is not None
            portion = (
                await self._subject(session, lot, record.subject_id) if record.subject_id else None
            )
            try:
                await self._require(session, actor, permission, lot, portion, historical=True)
                if export:
                    for required in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
                        await self._require(session, actor, required, lot, portion, historical=True)
            except AccessDeniedError:
                continue
            authorized += 1
            if authorized <= offset:
                continue
            predecessor = record.predecessor_id
            if predecessor is not None and not await self._visible_predecessor(
                session,
                actor,
                permission,
                lot,
                predecessor,
            ):
                predecessor = None
            payload = dict(record.payload)
            finding_records = payload.get("resolved_findings")
            if isinstance(finding_records, list):
                payload["resolved_findings"] = [
                    finding
                    for finding in finding_records
                    if await self._visible_predecessor(
                        session,
                        actor,
                        permission,
                        lot,
                        UUID(str(finding["decision_id"])),
                    )
                ]
            item = {
                **self._result(record),
                "actor_id": record.actor_id,
                "occurred_at": record.occurred_at,
                "profile_id": record.profile_id,
                "predecessor_id": predecessor,
                "payload": payload,
            }
            if record.kind == "decide":
                snapshot = record.payload.get("journal_snapshot")
                if isinstance(snapshot, dict):
                    item.update(snapshot)
                item["recorded_at"] = record.created_at
                result = (
                    await self._subject(session, lot, record.result_slice_id)
                    if record.result_slice_id
                    else None
                )
                item["quantity"] = result.quantity if result else None
            output.append(item)
            if len(output) >= limit:
                break
        if not authorized:
            await self.access.require(session, actor, permission, scope)
            if export:
                await self.access.require_export(session, actor, scope)
        return output

    @staticmethod
    async def _journal_receipt(session: AsyncSession, lot: MaterialLot) -> dict[str, object]:
        record = (
            (
                await session.execute(
                    select(Material, MaterialReceipt, MaterialIntake, Organization, Unit)
                    .join(MaterialReceiptLine, MaterialReceiptLine.material_id == Material.id)
                    .join(MaterialReceipt, MaterialReceipt.id == MaterialReceiptLine.receipt_id)
                    .join(MaterialIntake, MaterialIntake.id == MaterialReceipt.intake_id)
                    .outerjoin(ReceiptIntakeIdentity, ReceiptIntakeIdentity.id == MaterialIntake.id)
                    .outerjoin(Organization, Organization.id == ReceiptIntakeIdentity.supplier_id)
                    .join(Unit, Unit.id == Material.base_unit_id)
                    .where(MaterialReceiptLine.id == lot.receipt_line_id)
                )
            )
            .tuples()
            .one()
        )
        material, receipt, intake, supplier, unit = record
        zone = await session.scalar(select(Project.timezone).where(Project.id == lot.project_id))
        return {
            "receipt_id": str(receipt.id),
            "delivery_date": intake.counted_at.astimezone(ZoneInfo(zone or "UTC")).isoformat(),
            "material": " / ".join(
                part
                for part in (material.identity_key, material.manufacturer, material.model)
                if part
            ),
            "supplier": supplier.name if supplier else None,
            "unit": unit.symbol,
            "batch": lot.batch_original,
            "serial": lot.serial_original,
        }

    @staticmethod
    def installation_eligible(
        portion: MaterialSlice, contractor_id: UUID, location_id: UUID, purpose: str | None
    ) -> Decimal:
        """Caller supplies a current slice under the warehouse transaction lock."""
        if (
            purpose in INSTALLATION_PURPOSES
            and portion.inspection == "APPROVED"
            and portion.custody == "ON_SITE"
            and portion.contractor_organization_id == contractor_id
            and portion.storage_location_id == location_id
        ):
            return portion.quantity
        return Decimal(0)

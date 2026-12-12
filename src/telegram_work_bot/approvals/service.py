"""Caller-owned transactional approval commands.

No command commits. Each mutation uses a savepoint so caught domain failures leave
no command effects. Lock order: allocation UUIDs, WorkItem, report, corrections,
route, ordered steps, then advisory command/replay lock. No network or file I/O.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import ColumnElement, SQLColumnExpression, and_, case, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.approvals.effective import effective_quantity
from telegram_work_bot.approvals.schemas import (
    CorrectionCommand,
    DecisionCommand,
    ReassignCommand,
    StepCommand,
    TemplateActivateCommand,
    TemplateCreateCommand,
    TemplateStepCommand,
    TemplateVersionCommand,
)
from telegram_work_bot.db.models import (
    ApprovalCommandResult,
    ApprovalEvent,
    ApprovalRoute,
    ApprovalRouteTemplate,
    ApprovalRouteTemplateStep,
    ApprovalStep,
    ConstructionObject,
    Correction,
    CorrectionEvidence,
    Location,
    Project,
    Role,
    Section,
    Unit,
    User,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
    WorkReportComment,
    WorkReportPhoto,
    WorkReportStatusHistory,
    WorkSystem,
)
from telegram_work_bot.notifications.service import (
    APPROVAL_REASSIGNED,
    CORRECTION_SUBMITTED,
    REJECTION_AWARENESS,
    REVISION_REQUIRED,
    NotificationService,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
    ScopeGrant,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode, ScopeType
from telegram_work_bot.work_reports.service import (
    WorkReportNotFoundError,
    WorkReportService,
    _decimal,
    _fingerprint,
)


class ApprovalConflictError(RuntimeError):
    """A stale, invalid or conflicting approval command."""


class ApprovalNotFoundError(LookupError):
    """Indistinguishable missing/inaccessible approval target."""


class ApprovalService:
    def __init__(self, reports: WorkReportService | None = None) -> None:
        self.access = AccessService()
        self.reports = reports or WorkReportService()

    async def _context(
        self, session: AsyncSession, actor: Principal, report_id: UUID, *, lock: bool
    ) -> tuple[Principal, WorkReport, WorkItem]:
        await session.execute(
            select(User).where(User.id == actor.user_id).execution_options(populate_existing=True)
        )
        try:
            actor, report, allocation, item, unit, project = await self.reports._report_context(
                session, actor, report_id, PermissionCode.DATA_VIEW
            )
        except WorkReportNotFoundError as error:
            raise ApprovalNotFoundError("Approval target not found") from error
        if lock:
            await session.execute(
                select(WorkItemAllocation.id)
                .where(WorkItemAllocation.work_item_id == item.id)
                .order_by(WorkItemAllocation.id)
                .with_for_update()
            )
            await session.execute(
                select(WorkItem.id).where(WorkItem.id == item.id).with_for_update()
            )
            await session.execute(
                select(WorkReport.id).where(WorkReport.id == report.id).with_for_update()
            )
            await session.refresh(report)
            await session.refresh(item)
            await session.refresh(allocation)
            await session.execute(
                select(User)
                .where(User.id == actor.user_id)
                .execution_options(populate_existing=True)
            )
            try:
                actor, _, _, _, _, _ = await self.reports._report_context(
                    session, actor, report_id, PermissionCode.DATA_VIEW
                )
            except WorkReportNotFoundError as error:
                raise ApprovalNotFoundError("Approval target not found") from error
            await session.refresh(project)
            await session.refresh(unit)
        if item.status != "ACTIVE" or item.archived_at or project.archived_at or unit.archived_at:
            raise ApprovalNotFoundError("Approval target not found")
        context = self.reports._report_context_value(item, report)
        if not self.access.allows(actor, "data.view", context):
            raise ApprovalNotFoundError("Approval target not found")
        return actor, report, item

    def _eligible(
        self, actor: Principal, step: ApprovalStep, context: ResourceContext, permission: str
    ) -> bool:
        if not self.access.allows(actor, permission, context):
            return False
        required = {permission}
        if step.step_kind == "OVERPLAN":
            required.add("overplan.approve")
        return any(
            grant.role_id == step.required_role_id
            and required <= grant.permissions
            and self.access.grant_allows(grant, context)
            for grant in actor.grants
        )

    async def _aggregate(
        self, session: AsyncSession, actor: Principal, route_id: UUID, *, lock: bool
    ) -> tuple[
        Principal, WorkReport, WorkItem, Correction | None, ApprovalRoute, list[ApprovalStep]
    ]:
        route = await session.get(ApprovalRoute, route_id)
        if route is None:
            raise ApprovalNotFoundError("Approval target not found")
        correction = (
            await session.get(Correction, route.correction_id) if route.correction_id else None
        )
        report_id = correction.work_report_id if correction else route.work_report_id
        if report_id is None:
            raise ApprovalNotFoundError("Approval target not found")
        actor, report, item = await self._context(session, actor, report_id, lock=lock)
        if lock:
            if correction:
                await session.execute(
                    select(Correction.id).where(Correction.id == correction.id).with_for_update()
                )
                await session.refresh(correction)
            await session.execute(
                select(ApprovalRoute.id).where(ApprovalRoute.id == route.id).with_for_update()
            )
            await session.refresh(route)
        statement = (
            select(ApprovalStep)
            .where(ApprovalStep.route_id == route.id)
            .order_by(ApprovalStep.step_order)
            .execution_options(populate_existing=True)
        )
        if lock:
            statement = statement.with_for_update()
        steps = list((await session.scalars(statement)).all())
        if correction and not self.access.allows(
            actor,
            "data.view",
            ResourceContext(
                project_id=item.project_id,
                object_id=item.object_id,
                location_id=item.location_id,
                section_id=item.section_id,
                system_id=item.system_id,
                contractor_organization_id=correction.effective_contractor_organization_id,
            ),
        ):
            raise ApprovalNotFoundError("Approval target not found")
        return actor, report, item, correction, route, steps

    @staticmethod
    def _current(route: ApprovalRoute, steps: list[ApprovalStep]) -> ApprovalStep:
        for step in steps:
            if step.step_order == route.current_step:
                return step
        raise ApprovalConflictError("Invalid route configuration")

    @staticmethod
    def _result(
        report: WorkReport, correction: Correction | None, route: ApprovalRoute, step: ApprovalStep
    ) -> dict[str, object]:
        return {
            "route_id": str(route.id),
            "step_id": str(step.id),
            "report_id": str(report.id),
            "current_step": route.current_step,
            "route_status": route.status,
            "step_status": step.status,
            "report_status": report.status,
            "expected_target_version": correction.lock_version
            if correction
            else report.lock_version,
            "expected_route_version": route.lock_version,
            "expected_step_version": step.lock_version,
        }

    async def _replay(
        self, session: AsyncSession, actor: Principal, key: UUID, fingerprint: str
    ) -> dict[str, object] | None:
        await self.reports._advisory_lock(session, "m07-command:" + str(key))
        row = await session.scalar(
            select(ApprovalCommandResult).where(ApprovalCommandResult.idempotency_key == key)
        )
        if row:
            if row.actor_id != actor.user_id or row.request_fingerprint != fingerprint:
                raise ApprovalConflictError("IDEMPOTENCY_FINGERPRINT_CONFLICT")
            return dict(row.result)
        return None

    async def _record(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        route: ApprovalRoute,
        step: ApprovalStep | None,
        key: UUID,
        fingerprint: str,
        action: str,
        result: dict[str, object],
        before: dict[str, object],
        details: dict[str, object] | None = None,
        comment_id: UUID | None = None,
    ) -> None:
        session.add(
            ApprovalEvent(
                route_id=route.id,
                step_id=step.id if step else None,
                actor_id=actor.user_id,
                action=action,
                event_key=key,
                request_fingerprint=fingerprint,
                before_state=before,
                after_state=result,
                details=details or {},
                comment_id=comment_id,
            )
        )
        session.add(
            ApprovalCommandResult(
                actor_id=actor.user_id,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                command_type=action,
                target_type="WORK_REPORT",
                target_id=report.id,
                result=result,
            )
        )
        AuditService.record(
            session,
            action="APPROVAL_" + action,
            entity_type="APPROVAL_ROUTE",
            entity_id=route.id,
            actor_user_id=actor.user_id,
            project_id=item.project_id,
            details={"report_id": str(report.id), "route_id": str(route.id)},
        )
        await session.flush()

    async def lock_report_templates(self, session: AsyncSession, item_ids: set[UUID]) -> None:
        """Freeze candidate scopes, then lock the package's templates by UUID.

        The same scope keys as template administration prevent a new object
        override/version from appearing after the canonical candidate lock pass.
        Callers that create reports must lock creation contexts first.
        """
        if not item_ids:
            return
        contexts = (
            await session.execute(
                select(WorkItem.project_id, WorkItem.object_id).where(WorkItem.id.in_(item_ids))
            )
        ).all()
        scopes = {
            (str(project_id), str(object_id) if object_id is not None else "None", kind)
            for project_id, item_object_id in contexts
            for object_id in (None, item_object_id)
            for kind in ("NORMAL", "OVERPLAN")
        }
        for project_id, object_id, kind in sorted(scopes):
            await self.reports._advisory_lock(
                session, f"m07-template:{project_id}:{object_id}:{kind}"
            )
        await session.scalars(
            select(ApprovalRouteTemplate)
            .where(
                ApprovalRouteTemplate.route_kind.in_(("NORMAL", "OVERPLAN")),
                ApprovalRouteTemplate.is_active.is_(True),
                select(WorkItem.id)
                .where(
                    WorkItem.id.in_(item_ids),
                    WorkItem.project_id == ApprovalRouteTemplate.project_id,
                    (ApprovalRouteTemplate.object_id.is_(None))
                    | (ApprovalRouteTemplate.object_id == WorkItem.object_id),
                )
                .exists(),
            )
            .order_by(ApprovalRouteTemplate.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def validate_report_route(
        self,
        session: AsyncSession,
        item: WorkItem,
        kind: str,
    ) -> None:
        # Preview takes no locks; confirmation freezes the complete package first.
        await self._report_route_policy(session, item, kind, lock=False)

    async def _report_route_policy(
        self,
        session: AsyncSession,
        item: WorkItem,
        kind: str,
        *,
        lock: bool = True,
    ) -> tuple[ApprovalRouteTemplate, list[ApprovalRouteTemplateStep]]:
        statement = (
            select(ApprovalRouteTemplate)
            .where(
                ApprovalRouteTemplate.project_id == item.project_id,
                ApprovalRouteTemplate.route_kind == kind,
                ApprovalRouteTemplate.is_active.is_(True),
                (ApprovalRouteTemplate.object_id == item.object_id)
                | ApprovalRouteTemplate.object_id.is_(None),
            )
            .order_by(ApprovalRouteTemplate.id)
            .execution_options(populate_existing=True)
        )
        if lock:
            statement = statement.with_for_update()
        templates = list((await session.scalars(statement)).all())
        specific = [t for t in templates if t.object_id == item.object_id]
        candidates = specific or [t for t in templates if t.object_id is None]
        if len(candidates) != 1:
            raise ApprovalConflictError("ROUTE_CONFIGURATION_REQUIRED")
        template = candidates[0]
        policy = list(
            (
                await session.scalars(
                    select(ApprovalRouteTemplateStep)
                    .where(ApprovalRouteTemplateStep.template_id == template.id)
                    .order_by(ApprovalRouteTemplateStep.step_order)
                )
            ).all()
        )
        kinds = [s.step_kind for s in policy]
        if (
            not policy
            or [s.step_order for s in policy] != list(range(1, len(policy) + 1))
            or (
                kind == "OVERPLAN"
                and (len(policy) < 2 or kinds != ["OVERPLAN"] + ["NORMAL"] * (len(policy) - 1))
            )
            or (kind != "OVERPLAN" and any(k != "NORMAL" for k in kinds))
        ):
            raise ApprovalConflictError("INVALID_ROUTE_CONFIGURATION")
        return template, policy

    async def _materialize(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        kind: str,
        correction: Correction | None = None,
    ) -> ApprovalRoute:
        template, policy = await self._report_route_policy(session, item, kind)
        target = (
            ApprovalRoute.correction_id == correction.id
            if correction
            else ApprovalRoute.work_report_id == report.id
        )
        attempt = (
            int(
                await session.scalar(
                    select(func.coalesce(func.max(ApprovalRoute.attempt_number), 0)).where(target)
                )
                or 0
            )
            + 1
        )
        route = ApprovalRoute(
            work_report_id=None if correction else report.id,
            correction_id=correction.id if correction else None,
            template_id=template.id,
            template_version=template.version_number,
            project_id=item.project_id,
            object_id=item.object_id,
            route_kind=kind,
            status="ACTIVE",
            current_step=1,
            attempt_number=attempt,
            created_by_id=actor.user_id,
        )
        session.add(route)
        await session.flush()
        session.add_all(
            [
                ApprovalStep(
                    route_id=route.id,
                    step_order=s.step_order,
                    assignee_role_id=s.required_role_id,
                    required_role_id=s.required_role_id,
                    step_kind=s.step_kind,
                )
                for s in policy
            ]
        )
        await session.flush()
        return route

    async def _initialize_submitted_report_route(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        idempotency_key: UUID,
        request_fingerprint: str,
    ) -> dict[str, object]:
        """Materialize the immutable route inside the caller's M06 submit transaction."""
        if report.status not in ("SUBMITTED", "OVERPLAN_REVIEW"):
            raise ApprovalConflictError("REPORT_NOT_INITIALIZABLE")
        route = await self._materialize(
            session,
            actor,
            report,
            item,
            "OVERPLAN" if report.status == "OVERPLAN_REVIEW" else "NORMAL",
        )
        result: dict[str, object] = {"route_id": str(route.id)}
        await self._record(
            session,
            actor,
            report,
            item,
            route,
            None,
            idempotency_key,
            request_fingerprint,
            "INITIALIZE",
            result,
            {},
            {"source": "M06_SUBMIT"},
        )
        await NotificationService.enqueue_route_current_step(
            session,
            route=route,
            report=report,
            item=item,
            source_event_key=idempotency_key,
        )
        return result

    async def initialize_report_route(
        self, session: AsyncSession, actor: Principal, report_id: UUID, idempotency_key: UUID
    ) -> dict[str, object]:
        async with session.begin_nested():
            actor, report, item = await self._context(session, actor, report_id, lock=True)
            fingerprint = _fingerprint(
                {"action": "INITIALIZE", "actor": actor.user_id, "report": report_id}
            )
            correction = await session.scalar(
                select(Correction)
                .where(
                    Correction.work_report_id == report.id,
                    Correction.status.in_(["REVISION_DRAFT", "CORRECTION_PENDING"]),
                )
                .with_for_update()
            )
            targets = ApprovalRoute.work_report_id == report.id
            if correction is not None:
                targets = or_(targets, ApprovalRoute.correction_id == correction.id)
                await self.reports._validate_contractor(
                    session,
                    actor,
                    item,
                    correction.effective_contractor_organization_id,
                    PermissionCode.DATA_VIEW,
                )
            routes = list(
                (
                    await session.scalars(
                        select(ApprovalRoute)
                        .where(targets, ApprovalRoute.status == "ACTIVE")
                        .order_by(ApprovalRoute.id)
                        .with_for_update()
                    )
                ).all()
            )
            if len(routes) > 1:
                raise ApprovalConflictError("MULTIPLE_ACTIVE_ROUTES")
            route = routes[0] if routes else None
            if route is not None:
                await session.execute(
                    select(ApprovalStep.id)
                    .where(ApprovalStep.route_id == route.id)
                    .order_by(ApprovalStep.step_order)
                    .with_for_update()
                )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            if route is None:
                if correction is not None:
                    raise ApprovalConflictError("CORRECTION_ROUTE_NOT_READY")
                if report.status not in ("SUBMITTED", "OVERPLAN_REVIEW"):
                    raise ApprovalConflictError("REPORT_NOT_INITIALIZABLE")
                route = await self._materialize(
                    session,
                    actor,
                    report,
                    item,
                    "OVERPLAN" if report.status == "OVERPLAN_REVIEW" else "NORMAL",
                )
            result: dict[str, object] = {"route_id": str(route.id)}
            await self._record(
                session,
                actor,
                report,
                item,
                route,
                None,
                idempotency_key,
                fingerprint,
                "INITIALIZE",
                result,
                {},
            )
            return result

    async def get_task(
        self, session: AsyncSession, actor: Principal, route_id: UUID | str
    ) -> dict[str, object]:
        actor, report, item, correction, route, steps = await self._aggregate(
            session, actor, UUID(str(route_id)), lock=False
        )
        step = self._current(route, steps)
        context = self._decision_context(item, report, correction)
        if not (
            self._eligible(actor, step, context, "approval.approve")
            or self._eligible(actor, step, context, "approval.reject")
        ) or (step.claimed_by_id and step.claimed_by_id != actor.user_id):
            raise ApprovalNotFoundError("Approval target not found")
        result = self._result(report, correction, route, step)
        result.update(
            await self._task_detail(
                session, actor, report, item, correction, route, steps, step, context
            )
        )
        return result

    async def _task_detail(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        correction: Correction | None,
        route: ApprovalRoute,
        steps: list[ApprovalStep],
        step: ApprovalStep,
        context: ResourceContext,
    ) -> dict[str, object]:
        allocation = await session.get(WorkItemAllocation, report.allocation_id)
        if allocation is None:
            raise ApprovalNotFoundError("Approval target not found")
        report_payload = await self.reports._serialize_report(session, actor, report, item)
        work_item: dict[str, object] = {
            "id": str(item.id),
            "allocation_id": str(allocation.id),
            "registry_code": item.registry_code,
            "name": item.name,
            "characteristic": item.characteristic,
            "project_id": str(item.project_id),
            "object_id": str(item.object_id),
            "location_id": str(item.location_id),
            "section_id": str(item.section_id),
            "system_id": str(item.system_id),
            "unit_id": str(item.unit_id),
            "allocated_quantity": _decimal(allocation.allocated_quantity),
            "photo_required": item.photo_required,
        }
        if self.access.allows(actor, PermissionCode.FINANCE_VIEW, context):
            work_item.update(
                unit_price=_decimal(allocation.unit_price),
                amount=_decimal(allocation.amount),
            )
        events = list(
            (
                await session.scalars(
                    select(ApprovalEvent)
                    .where(ApprovalEvent.route_id == route.id)
                    .order_by(ApprovalEvent.occurred_at, ApprovalEvent.id)
                )
            ).all()
        )
        allowed: list[str] = []
        can_approve = self._eligible(actor, step, context, "approval.approve")
        can_reject = self._eligible(actor, step, context, "approval.reject")
        if step.status == "PENDING":
            allowed.append("CLAIM")
        elif step.status == "ACTIVE" and step.claimed_by_id == actor.user_id:
            if can_approve:
                allowed.append("APPROVE")
                if step.step_kind == "NORMAL" and step.step_order == len(steps):
                    allowed.append("PARTIAL_APPROVE")
            if can_reject:
                allowed.extend(["REVISION_REQUIRED", "REJECT"])
        detail: dict[str, object] = {
            "target_type": "CORRECTION" if correction else "WORK_REPORT",
            "correction_id": str(correction.id) if correction else None,
            "report": report_payload,
            "work_item": work_item,
            "steps": [
                {
                    "id": str(candidate.id),
                    "step_order": candidate.step_order,
                    "step_kind": candidate.step_kind,
                    "status": candidate.status,
                    "claimed_by_id": str(candidate.claimed_by_id)
                    if candidate.claimed_by_id
                    else None,
                    "acted_by_id": str(candidate.acted_by_id) if candidate.acted_by_id else None,
                    "acted_at": candidate.acted_at.isoformat() if candidate.acted_at else None,
                }
                for candidate in steps
            ],
            "history": [
                {
                    "id": str(event.id),
                    "step_id": str(event.step_id) if event.step_id else None,
                    "actor_id": str(event.actor_id),
                    "action": event.action,
                    "occurred_at": event.occurred_at.isoformat(),
                }
                for event in events
            ],
            "allowed_actions": allowed,
        }
        if correction is not None:
            all_evidence = list(
                (
                    await session.scalars(
                        select(CorrectionEvidence)
                        .join(Correction, Correction.id == CorrectionEvidence.correction_id)
                        .where(Correction.work_report_id == report.id)
                        .order_by(Correction.version_number, CorrectionEvidence.position)
                    )
                ).all()
            )
            evidence_by_id = {row.id: row for row in all_evidence}
            photo_rows = list(
                (
                    await session.scalars(
                        select(WorkReportPhoto).where(WorkReportPhoto.work_report_id == report.id)
                    )
                ).all()
            )
            photos_by_id = {photo.id: photo for photo in photo_rows}

            def evidence_payload(row: CorrectionEvidence) -> dict[str, object]:
                source = row
                while source.source_evidence_id is not None:
                    source = evidence_by_id[source.source_evidence_id]
                photo = photos_by_id.get(source.source_photo_id) if source.source_photo_id else None
                metadata = source if source.action == "ADD" else photo
                return {
                    "id": str(row.id),
                    "position": row.position,
                    "action": row.action,
                    "source_photo_id": str(row.source_photo_id) if row.source_photo_id else None,
                    "source_evidence_id": str(row.source_evidence_id)
                    if row.source_evidence_id
                    else None,
                    "content_type": metadata.content_type if metadata else None,
                    "size_bytes": metadata.size_bytes if metadata else None,
                    "width": metadata.width if metadata else None,
                    "height": metadata.height if metadata else None,
                    "sha256": metadata.sha256 if metadata else None,
                    "caption": metadata.caption if metadata else None,
                    "captured_at": metadata.captured_at.isoformat()
                    if metadata and metadata.captured_at
                    else None,
                }

            evidence = [row for row in all_evidence if row.correction_id == correction.id]
            effective: dict[str, object] = {
                "kind": correction.kind,
                "status": correction.status,
                "version_number": correction.version_number,
                "quantity": _decimal(correction.effective_quantity),
                "performed_on": str(correction.effective_performed_on),
                "comment": correction.effective_comment,
                "evidence": [evidence_payload(row) for row in evidence],
            }
            if self.access.allows(actor, PermissionCode.LABOR_VIEW, context):
                effective.update(
                    labor_hours=_decimal(correction.effective_labor_hours),
                    crew_size=correction.effective_crew_size,
                    crew_name=correction.effective_crew_name,
                )
            if self.access.allows(actor, PermissionCode.CONTRACTOR_DATA_VIEW, context):
                identifier = correction.effective_contractor_organization_id
                effective["contractor_organization_id"] = str(identifier) if identifier else None
            detail["correction"] = effective
        return detail

    @staticmethod
    def _versions(
        report: WorkReport,
        correction: Correction | None,
        route: ApprovalRoute,
        step: ApprovalStep,
        command: StepCommand,
    ) -> None:
        if (
            command.expected_target_version,
            command.expected_route_version,
            command.expected_step_version,
        ) != (
            correction.lock_version if correction else report.lock_version,
            route.lock_version,
            step.lock_version,
        ):
            raise ApprovalConflictError("STALE_APPROVAL_VERSION")
        if route.status != "ACTIVE" or step.step_order != route.current_step:
            raise ApprovalConflictError("STEP_NOT_CURRENT")

    async def _step_route(self, session: AsyncSession, step_id: UUID | str) -> UUID:
        route_id = await session.scalar(
            select(ApprovalStep.route_id).where(ApprovalStep.id == UUID(str(step_id)))
        )
        if route_id is None:
            raise ApprovalNotFoundError("Approval target not found")
        return route_id

    async def claim_step(
        self,
        session: AsyncSession,
        actor: Principal,
        step_id: UUID | str,
        command: StepCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        return await self._claim(session, actor, step_id, command, idempotency_key)

    async def reassign_step(
        self,
        session: AsyncSession,
        actor: Principal,
        step_id: UUID | str,
        command: ReassignCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        return await self._claim(session, actor, step_id, command, idempotency_key)

    async def _claim(
        self,
        session: AsyncSession,
        actor: Principal,
        step_id: UUID | str,
        command: StepCommand,
        key: UUID,
    ) -> dict[str, object]:
        async with session.begin_nested():
            route_id = await self._step_route(session, step_id)
            actor, report, item, correction, route, steps = await self._aggregate(
                session, actor, route_id, lock=True
            )
            step = next(s for s in steps if str(s.id) == str(step_id))
            context = self._decision_context(item, report, correction)
            reassign = isinstance(command, ReassignCommand)
            claimant = actor
            if isinstance(command, ReassignCommand):
                if not actor.is_system_admin and not any(
                    g.role_code == "PROJECT_ADMIN" and self.access.grant_allows(g, context)
                    for g in actor.grants
                ):
                    raise AccessDeniedError("Reassignment denied")
                claimant = await self.access.load_principal(session, command.assignee_id) or actor
                if claimant.user_id != command.assignee_id:
                    raise AccessDeniedError("Assignee unavailable")
            if not (
                self._eligible(claimant, step, context, "approval.approve")
                or self._eligible(claimant, step, context, "approval.reject")
            ):
                raise ApprovalNotFoundError("Approval target not found")
            action = "REASSIGN" if reassign else "CLAIM"
            fingerprint = _fingerprint(
                {
                    "action": action,
                    "actor": actor.user_id,
                    "step": str(step_id),
                    "command": command.model_dump(),
                }
            )
            replay = await self._replay(session, actor, key, fingerprint)
            if replay is not None:
                return replay
            self._versions(report, correction, route, step, command)
            if step.status != ("ACTIVE" if reassign else "PENDING"):
                raise ApprovalConflictError("STEP_ALREADY_CLAIMED_OR_CLOSED")
            before = self._result(report, correction, route, step)
            previous = step.claimed_by_id
            step.claimed_by_id = claimant.user_id
            step.status = "ACTIVE"
            step.lock_version += 1
            route.lock_version += 1
            if report.status == "SUBMITTED" and (not correction or correction.kind == "REVISION"):
                self._transition(session, report, actor, "UNDER_REVIEW", action)
            await session.flush()
            comment_id = None
            if isinstance(command, ReassignCommand):
                comment = WorkReportComment(
                    work_report_id=report.id,
                    author_id=actor.user_id,
                    kind="GENERAL",
                    body=command.comment,
                )
                session.add(comment)
                await session.flush()
                comment_id = comment.id
            result = self._result(report, correction, route, step)
            await self._record(
                session,
                actor,
                report,
                item,
                route,
                step,
                key,
                fingerprint,
                action,
                result,
                before,
                {
                    "previous_assignee": str(previous) if previous else None,
                    "assignee": str(claimant.user_id),
                },
                comment_id=comment_id,
            )
            if reassign:
                await NotificationService.enqueue(
                    session,
                    recipient_user_id=claimant.user_id,
                    project_id=item.project_id,
                    event_type=APPROVAL_REASSIGNED,
                    source_event_key=key,
                    related_entity_type="APPROVAL_ROUTE",
                    related_entity_id=route.id,
                    payload={
                        "route_id": str(route.id),
                        "step_id": str(step.id),
                        "report_id": str(report.id),
                    },
                    title="Вам переназначено согласование",
                    body=f"Вам переназначено согласование отчета {report.id}.",
                )
            return result

    @staticmethod
    def _transition(
        session: AsyncSession,
        report: WorkReport,
        actor: Principal,
        status: str,
        action: str,
        comment_id: UUID | None = None,
    ) -> None:
        previous = report.status
        report.status = status
        report.lock_version += 1
        session.add(
            WorkReportStatusHistory(
                work_report_id=report.id,
                actor_id=actor.user_id,
                from_status=previous,
                to_status=status,
                action=action,
                comment_id=comment_id,
            )
        )

    async def _quantity_state(
        self, session: AsyncSession, report: WorkReport, item: WorkItem, quantity: Decimal
    ) -> tuple[Decimal, str]:
        plan = cast(
            Decimal,
            await session.scalar(
                select(func.coalesce(func.sum(WorkItemAllocation.allocated_quantity), 0)).where(
                    WorkItemAllocation.work_item_id == item.id,
                    WorkItemAllocation.superseded_at.is_(None),
                    WorkItemAllocation.valid_from <= datetime.now(UTC),
                )
            ),
        )
        rows = (
            await session.execute(
                select(WorkReport.id, effective_quantity())
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .where(WorkItemAllocation.work_item_id == item.id, WorkReport.id != report.id)
                .order_by(WorkReport.id)
            )
        ).all()
        reserved = sum((cast(Decimal, r[1]) for r in rows), Decimal("0"))
        state = _fingerprint(
            {"plan": plan, "reservations": [(str(r[0]), r[1]) for r in rows if r[1] != 0]}
        )
        return max(Decimal("0"), reserved + quantity - plan), state

    async def decide_step(
        self,
        session: AsyncSession,
        actor: Principal,
        step_id: UUID | str,
        command: DecisionCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        async with session.begin_nested():
            route_id = await self._step_route(session, step_id)
            actor, report, item, correction, route, steps = await self._aggregate(
                session, actor, route_id, lock=True
            )
            step = next(s for s in steps if str(s.id) == str(step_id))
            positive = command.action in ("APPROVE", "PARTIAL_APPROVE")
            permission = "approval.approve" if positive else "approval.reject"
            if not self._eligible(
                actor, step, self._decision_context(item, report, correction), permission
            ):
                raise ApprovalNotFoundError("Approval target not found")
            if step.claimed_by_id != actor.user_id:
                raise AccessDeniedError("Only current claimant may decide")
            if positive and (
                report.author_id == actor.user_id
                or (correction and correction.requested_by_id == actor.user_id)
            ):
                raise AccessDeniedError("Self approval forbidden")
            final = step.step_order == len(steps)
            if positive and final and actor.is_contractor:
                raise AccessDeniedError("Contractor final approval forbidden")
            fingerprint = _fingerprint(
                {
                    "action": "DECIDE",
                    "actor": actor.user_id,
                    "step": str(step_id),
                    "command": command.model_dump(),
                }
            )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            self._versions(report, correction, route, step, command)
            if step.status != "ACTIVE":
                raise ApprovalConflictError("STEP_NOT_CLAIMED")
            quantity = correction.effective_quantity if correction else report.quantity
            if quantity is None:
                raise ApprovalConflictError("Missing effective snapshot")
            approved = (
                command.approved_quantity if command.action == "PARTIAL_APPROVE" else quantity
            )
            if approved is None:
                raise ApprovalConflictError("APPROVED_QUANTITY_REQUIRED")
            if command.action == "PARTIAL_APPROVE" and (
                not final or step.step_kind != "NORMAL" or not Decimal("0") < approved < quantity
            ):
                raise ApprovalConflictError("INVALID_PARTIAL_APPROVAL")
            if command.action != "PARTIAL_APPROVE" and command.approved_quantity is not None:
                raise ApprovalConflictError("UNEXPECTED_APPROVED_QUANTITY")
            if (
                not positive
                or command.action == "PARTIAL_APPROVE"
                or step.step_kind == "OVERPLAN"
                or (correction is not None and correction.kind == "CORRECTION")
            ) and not command.comment:
                raise ApprovalConflictError("COMMENT_REQUIRED")
            details: dict[str, object] = {}
            if positive and (final or step.step_kind == "OVERPLAN"):
                excess, state = await self._quantity_state(session, report, item, approved)
                if step.step_kind == "OVERPLAN":
                    if excess > 0 and not command.accept_overplan:
                        raise ApprovalConflictError("EXPLICIT_OVERPLAN_ACCEPTANCE_REQUIRED")
                    details = {"quantity_state": state, "overplan_quantity": str(excess)}
                elif excess > 0:
                    gate = next(
                        (s for s in steps if s.step_kind == "OVERPLAN" and s.status == "APPROVED"),
                        None,
                    )
                    event = (
                        await session.scalar(
                            select(ApprovalEvent).where(
                                ApprovalEvent.step_id == gate.id, ApprovalEvent.action == "APPROVE"
                            )
                        )
                        if gate
                        else None
                    )
                    if event is None or event.details.get("quantity_state") != state:
                        raise ApprovalConflictError("OVERPLAN_REVALIDATION_REQUIRED")
            before = self._result(report, correction, route, step)
            comment_id = None
            if command.comment:
                comment = WorkReportComment(
                    work_report_id=report.id,
                    author_id=actor.user_id,
                    kind={
                        "REJECT": "REJECTION",
                        "REVISION_REQUIRED": "REVISION",
                        "PARTIAL_APPROVE": "PARTIAL",
                        "APPROVE": "GENERAL",
                    }[command.action],
                    body=command.comment,
                )
                session.add(comment)
                await session.flush()
                comment_id = comment.id
            now = datetime.now(UTC)
            step.status = {
                "APPROVE": "APPROVED",
                "PARTIAL_APPROVE": "PARTIALLY_APPROVED",
                "REJECT": "REJECTED",
                "REVISION_REQUIRED": "REVISION_REQUIRED",
            }[command.action]
            step.acted_by_id = actor.user_id
            step.acted_at = now
            step.comment = command.comment
            step.comment_id = comment_id
            step.approved_quantity = approved if positive and final else None
            step.lock_version += 1
            await session.flush()
            if positive and not final:
                route.current_step += 1
                if step.step_kind == "OVERPLAN" and report.status == "OVERPLAN_REVIEW":
                    self._transition(
                        session, report, actor, "UNDER_REVIEW", command.action, comment_id
                    )
            else:
                for later in steps:
                    if later.step_order > step.step_order:
                        later.status = "SKIPPED"
                        later.lock_version += 1
                await session.flush()
                route.status = "APPROVED" if positive else step.status
                route.completed_at = now
                if correction:
                    correction.status = (
                        "CORRECTION_APPROVED"
                        if positive
                        else (
                            "CORRECTION_REJECTED"
                            if command.action == "REJECT"
                            else "REVISION_REQUIRED"
                        )
                    )
                    correction.confirmed_quantity = approved if positive else None
                    correction.resolved_by_id = actor.user_id
                    correction.resolved_at = now
                    correction.resolution_comment = command.comment
                    correction.lock_version += 1
                if not correction or correction.kind == "REVISION":
                    if positive:
                        report.confirmed_quantity = approved
                        report.approved_at = now
                    elif command.action == "REJECT":
                        report.rejected_at = now
                    self._transition(
                        session,
                        report,
                        actor,
                        "APPROVED" if positive else step.status,
                        command.action,
                        comment_id,
                    )
            route.lock_version += 1
            await session.flush()
            result = self._result(report, correction, route, self._current(route, steps))
            await self._record(
                session,
                actor,
                report,
                item,
                route,
                step,
                idempotency_key,
                fingerprint,
                command.action,
                result,
                before,
                details,
                comment_id,
            )
            if command.action in {"REVISION_REQUIRED", "REJECT"}:
                await NotificationService.enqueue_author_outcome(
                    session,
                    report=report,
                    item=item,
                    route=route,
                    source_event_key=idempotency_key,
                    event_type=(
                        REVISION_REQUIRED
                        if command.action == "REVISION_REQUIRED"
                        else REJECTION_AWARENESS
                    ),
                    recipient_user_id=correction.requested_by_id if correction else None,
                    correction=correction,
                )
            return result

    async def create_revision(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: CorrectionCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        return await self._create_correction(
            session, actor, report_id, command, idempotency_key, "REVISION"
        )

    async def create_correction(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: CorrectionCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        return await self._create_correction(
            session, actor, report_id, command, idempotency_key, "CORRECTION"
        )

    async def prepare_correction_entry(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        kind: Literal["REVISION", "CORRECTION"],
        *,
        reason: str,
        quantity: Decimal | None = None,
    ) -> CorrectionCommand:
        """Build a current correction command without exposing protected snapshot fields."""
        actor, report, item = await self._context(session, actor, report_id, lock=False)
        permission = (
            PermissionCode.WORK_REPORT_EDIT_DRAFT
            if kind == "REVISION"
            else PermissionCode.CORRECTION_MANAGE
        )
        self.access.require(actor, permission, self.reports._report_context_value(item, report))
        if kind == "REVISION" and actor.user_id != report.author_id:
            raise ApprovalNotFoundError("Approval target not found")
        if report.status != ("REVISION_REQUIRED" if kind == "REVISION" else "APPROVED"):
            raise ApprovalNotFoundError("Approval target not found")
        accepted = (
            await self._accepted_correction(session, report.id) if kind == "CORRECTION" else None
        )
        source = accepted or report
        source_quantity = (
            source.effective_quantity if isinstance(source, Correction) else source.quantity
        )
        source_performed_on = (
            source.effective_performed_on if isinstance(source, Correction) else source.performed_on
        )
        if source_quantity is None or source_performed_on is None:
            raise ApprovalConflictError("Missing effective snapshot")
        return CorrectionCommand(
            expected_target_version=report.lock_version,
            expected_effective_state=(
                self._effective_state_token(report, accepted) if kind == "CORRECTION" else None
            ),
            performed_on=source_performed_on,
            quantity=quantity if quantity is not None else source_quantity,
            crew_size=(
                source.effective_crew_size if isinstance(source, Correction) else source.crew_size
            ),
            labor_hours=(
                source.effective_labor_hours
                if isinstance(source, Correction)
                else source.labor_hours
            ),
            contractor_organization_id=(
                source.effective_contractor_organization_id
                if isinstance(source, Correction)
                else source.contractor_organization_id
            ),
            crew_name=(
                source.effective_crew_name if isinstance(source, Correction) else source.crew_name
            ),
            comment=(
                source.effective_comment if isinstance(source, Correction) else source.comment
            ),
            reason=reason,
        )

    async def read_correction_evidence(
        self,
        session: AsyncSession,
        actor: Principal,
        route_id: UUID,
        evidence_id: UUID,
    ) -> tuple[bytes, str]:
        """Read evidence only through the currently visible correction review target."""
        detail = await self.get_task(session, actor, route_id)
        correction_id = detail.get("correction_id")
        correction = detail.get("correction")
        if not isinstance(correction_id, str) or not isinstance(correction, dict):
            raise ApprovalNotFoundError("Approval target not found")
        visible = {
            row.get("id")
            for row in cast(list[dict[str, object]], correction.get("evidence", []))
            if row.get("action") != "REMOVE"
        }
        if str(evidence_id) not in visible:
            raise ApprovalNotFoundError("Approval target not found")
        evidence = await session.get(CorrectionEvidence, evidence_id)
        if (
            evidence is None
            or str(evidence.correction_id) != correction_id
            or evidence.action == "REMOVE"
        ):
            raise ApprovalNotFoundError("Approval target not found")

        source = evidence
        visited: set[UUID] = set()
        while source.source_evidence_id is not None:
            if source.id in visited:
                raise ApprovalNotFoundError("Approval target not found")
            visited.add(source.id)
            candidate = await session.get(CorrectionEvidence, source.source_evidence_id)
            if candidate is None:
                raise ApprovalNotFoundError("Approval target not found")
            candidate_correction = await session.get(Correction, candidate.correction_id)
            current_correction = await session.get(Correction, UUID(correction_id))
            if (
                candidate_correction is None
                or current_correction is None
                or candidate_correction.work_report_id != current_correction.work_report_id
            ):
                raise ApprovalNotFoundError("Approval target not found")
            source = candidate

        if source.action == "ADD":
            if source.storage_key is None or source.sha256 is None or source.content_type is None:
                raise ApprovalNotFoundError("Approval target not found")
            return self.reports.storage.read(source.storage_key, source.sha256), source.content_type
        if source.source_photo_id is None:
            raise ApprovalNotFoundError("Approval target not found")
        photo = await session.get(WorkReportPhoto, source.source_photo_id)
        current_correction = await session.get(Correction, UUID(correction_id))
        if (
            photo is None
            or current_correction is None
            or photo.work_report_id != current_correction.work_report_id
            or photo.content_type is None
        ):
            raise ApprovalNotFoundError("Approval target not found")
        return self.reports.storage.read(photo.storage_key, photo.sha256), photo.content_type

    async def _create_correction(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: CorrectionCommand,
        key: UUID,
        kind: str,
    ) -> dict[str, object]:
        async with session.begin_nested():
            actor, report, item = await self._context(session, actor, report_id, lock=True)
            permission = (
                PermissionCode.WORK_REPORT_EDIT_DRAFT
                if kind == "REVISION"
                else PermissionCode.CORRECTION_MANAGE
            )
            self.access.require(
                actor,
                permission,
                self.reports._report_context_value(item, report),
            )
            if kind == "REVISION" and actor.user_id != report.author_id:
                raise AccessDeniedError("Only original author may revise")
            fingerprint = _fingerprint(
                {
                    "action": "CREATE_" + kind,
                    "actor": actor.user_id,
                    "report": report_id,
                    "command": command.model_dump(),
                }
            )
            await self.reports._validate_contractor(
                session,
                actor,
                item,
                command.contractor_organization_id,
                permission,
            )
            replay = await self._replay(session, actor, key, fingerprint)
            if replay is not None:
                return replay
            if report.status != ("REVISION_REQUIRED" if kind == "REVISION" else "APPROVED"):
                raise ApprovalConflictError("REPORT_NOT_CORRECTABLE")
            if report.lock_version != command.expected_target_version:
                raise ApprovalConflictError("STALE_APPROVAL_VERSION")
            if kind == "CORRECTION":
                accepted = await self._accepted_correction(session, report.id)
                current_state = self._effective_state_token(report, accepted)
                if command.expected_effective_state != current_state:
                    raise ApprovalConflictError("STALE_EFFECTIVE_STATE")
            previous = await session.scalar(
                select(Correction)
                .where(Correction.work_report_id == report.id)
                .order_by(Correction.version_number.desc())
                .limit(1)
                .with_for_update()
            )
            if previous and previous.status in ("REVISION_DRAFT", "CORRECTION_PENDING"):
                raise ApprovalConflictError("ACTIVE_CORRECTION_EXISTS")
            _, _, allocation, _, unit, project = await self.reports._report_context(
                session, actor, report.id, permission
            )
            self.reports._require_current(allocation, item)
            self.reports._validate_date(command.performed_on, project)
            self.reports._validate_quantity(command.quantity, unit)
            correction = Correction(
                work_report_id=report.id,
                requested_by_id=actor.user_id,
                kind=kind,
                status="REVISION_DRAFT",
                snapshot_version=1,
                version_number=previous.version_number + 1 if previous else 1,
                predecessor_id=previous.id if previous else None,
                reason=command.reason,
                effective_quantity=command.quantity,
                effective_performed_on=command.performed_on,
                effective_crew_size=command.crew_size,
                effective_crew_name=command.crew_name,
                effective_labor_hours=command.labor_hours,
                effective_contractor_organization_id=command.contractor_organization_id,
                effective_comment=command.comment,
            )
            session.add(correction)
            await session.flush()
            # Full evidence snapshot references immutable existing evidence; no byte mutation.
            photos = list(
                (
                    await session.scalars(
                        select(WorkReportPhoto)
                        .where(
                            WorkReportPhoto.work_report_id == report.id,
                            WorkReportPhoto.removed_at.is_(None),
                        )
                        .order_by(WorkReportPhoto.id)
                    )
                ).all()
            )
            accepted = await session.scalar(
                select(Correction)
                .where(
                    Correction.work_report_id == report.id,
                    Correction.status == "CORRECTION_APPROVED",
                    Correction.snapshot_version == 1,
                )
                .order_by(Correction.version_number.desc())
                .limit(1)
            )
            if accepted:
                evidence = list(
                    (
                        await session.scalars(
                            select(CorrectionEvidence)
                            .where(
                                CorrectionEvidence.correction_id == accepted.id,
                                CorrectionEvidence.action != "REMOVE",
                            )
                            .order_by(CorrectionEvidence.position)
                        )
                    ).all()
                )
                for position, source in enumerate(evidence, 1):
                    session.add(
                        CorrectionEvidence(
                            correction_id=correction.id,
                            position=position,
                            action="KEEP",
                            source_photo_id=source.source_photo_id,
                            source_evidence_id=(
                                source.id if source.action == "ADD" else source.source_evidence_id
                            ),
                        )
                    )
            else:
                session.add_all(
                    [
                        CorrectionEvidence(
                            correction_id=correction.id,
                            position=position,
                            action="KEEP",
                            source_photo_id=photo.id,
                        )
                        for position, photo in enumerate(photos, 1)
                    ]
                )
            result: dict[str, object] = {
                "correction_id": str(correction.id),
                "expected_target_version": correction.lock_version,
            }
            await self._record_correction_command(
                session, actor, report, item, correction, key, fingerprint, "CREATE_" + kind, result
            )
            return result

    @staticmethod
    async def _record_correction_command(
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        correction: Correction,
        key: UUID,
        fingerprint: str,
        action: str,
        result: dict[str, object],
    ) -> None:
        session.add(
            ApprovalCommandResult(
                actor_id=actor.user_id,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                command_type=action,
                target_type="CORRECTION",
                target_id=correction.id,
                result=result,
            )
        )
        AuditService.record(
            session,
            action=action,
            entity_type="CORRECTION",
            entity_id=correction.id,
            actor_user_id=actor.user_id,
            project_id=item.project_id,
            details={"report_id": str(report.id)},
        )
        await session.flush()

    async def submit_revision(
        self,
        session: AsyncSession,
        actor: Principal,
        correction_id: UUID | str,
        expected_version: int,
        idempotency_key: UUID,
        duplicate_acknowledgement: str | None = None,
    ) -> dict[str, object]:
        return await self.submit_correction(
            session,
            actor,
            correction_id,
            expected_version,
            idempotency_key,
            duplicate_acknowledgement,
        )

    async def submit_correction(
        self,
        session: AsyncSession,
        actor: Principal,
        correction_id: UUID | str,
        expected_version: int,
        idempotency_key: UUID,
        duplicate_acknowledgement: str | None = None,
    ) -> dict[str, object]:
        async with session.begin_nested():
            correction = await session.get(Correction, UUID(str(correction_id)))
            if correction is None:
                raise ApprovalNotFoundError("Approval target not found")
            actor, report, item = await self._context(
                session, actor, correction.work_report_id, lock=True
            )
            await session.execute(
                select(Correction.id).where(Correction.id == correction.id).with_for_update()
            )
            await session.refresh(correction)
            permission = (
                PermissionCode.WORK_REPORT_SUBMIT
                if correction.kind == "REVISION"
                else PermissionCode.CORRECTION_MANAGE
            )
            self.access.require(
                actor,
                permission,
                self.reports._report_context_value(item, report),
            )
            if correction.requested_by_id != actor.user_id or (
                correction.kind == "REVISION" and report.author_id != actor.user_id
            ):
                raise AccessDeniedError("Only requester may submit")
            await self.reports._validate_contractor(
                session,
                actor,
                item,
                correction.effective_contractor_organization_id,
                permission,
            )
            fingerprint = _fingerprint(
                {
                    "action": "SUBMIT_CORRECTION",
                    "actor": actor.user_id,
                    "correction": str(correction.id),
                    "version": expected_version,
                    "duplicate_acknowledgement": duplicate_acknowledgement,
                }
            )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            if correction.status != "REVISION_DRAFT" or correction.lock_version != expected_version:
                raise ApprovalConflictError("STALE_CORRECTION_VERSION")
            if report.status != (
                "REVISION_REQUIRED" if correction.kind == "REVISION" else "APPROVED"
            ):
                raise ApprovalConflictError("REPORT_NOT_CORRECTABLE")
            _, _, allocation, _, unit, project = await self.reports._report_context(
                session, actor, report.id, permission
            )
            self.reports._require_current(allocation, item)
            if correction.effective_quantity is None or correction.effective_performed_on is None:
                raise ApprovalConflictError("Missing effective snapshot")
            self.reports._validate_date(correction.effective_performed_on, project)
            self.reports._validate_quantity(correction.effective_quantity, unit)
            effective = WorkReport(
                id=report.id,
                allocation_id=report.allocation_id,
                quantity=correction.effective_quantity,
                performed_on=correction.effective_performed_on,
                contractor_organization_id=correction.effective_contractor_organization_id,
                lock_version=correction.lock_version,
            )
            controls = await self.reports._controls(session, effective, allocation, item)
            if (
                controls["duplicate_report_ids"]
                and duplicate_acknowledgement != controls["duplicate_acknowledgement"]
            ):
                raise ApprovalConflictError("DUPLICATE_ACKNOWLEDGEMENT_REQUIRED")
            photos = int(
                await session.scalar(
                    select(func.count(CorrectionEvidence.id)).where(
                        CorrectionEvidence.correction_id == correction.id,
                        CorrectionEvidence.action != "REMOVE",
                    )
                )
                or 0
            )
            if (item.photo_required and photos == 0) or photos > 10:
                raise ApprovalConflictError("INVALID_EVIDENCE_COUNT")
            excess, _ = await self._quantity_state(
                session, report, item, correction.effective_quantity
            )
            correction.is_overplan = excess > 0
            correction.overplan_quantity = excess
            correction.status = "CORRECTION_PENDING"
            correction.submitted_at = datetime.now(UTC)
            correction.submission_idempotency_key = idempotency_key
            correction.submission_fingerprint = fingerprint
            correction.control_flags = {
                "duplicate_acknowledged": bool(controls["duplicate_report_ids"])
            }
            correction.lock_version += 1
            await session.flush()
            kind = (
                "OVERPLAN"
                if excess > 0
                else ("NORMAL" if correction.kind == "REVISION" else "CORRECTION")
            )
            route = await self._materialize(session, actor, report, item, kind, correction)
            if correction.kind == "REVISION":
                self._transition(
                    session,
                    report,
                    actor,
                    "OVERPLAN_REVIEW" if excess > 0 else "SUBMITTED",
                    "SUBMIT_REVISION",
                )
            await session.flush()
            result: dict[str, object] = {
                "route_id": str(route.id),
                "correction_id": str(correction.id),
            }
            await self._record(
                session,
                actor,
                report,
                item,
                route,
                None,
                idempotency_key,
                fingerprint,
                "SUBMIT_CORRECTION",
                result,
                {},
            )
            await NotificationService.enqueue_route_current_step(
                session,
                route=route,
                report=report,
                item=item,
                source_event_key=idempotency_key,
                event_type=(None if route.route_kind == "OVERPLAN" else CORRECTION_SUBMITTED),
            )
            return result

    async def effective_fact(
        self, session: AsyncSession, actor: Principal, report_id: UUID
    ) -> dict[str, object]:
        actor, report, item = await self._context(session, actor, report_id, lock=False)
        accepted_id = (
            select(Correction.id)
            .where(
                Correction.work_report_id == WorkReport.id,
                Correction.status == "CORRECTION_APPROVED",
                Correction.snapshot_version == 1,
            )
            .order_by(Correction.version_number.desc())
            .limit(1)
            .correlate(WorkReport)
            .scalar_subquery()
        )
        snapshot = (
            await session.execute(
                select(WorkReport, Correction)
                .outerjoin(Correction, Correction.id == accepted_id)
                .where(WorkReport.id == report.id)
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if snapshot is None:
            raise ApprovalNotFoundError("Approval target not found")
        report, correction = snapshot
        context = self.reports._report_context_value(item, report)
        if correction:
            context = ResourceContext(
                project_id=item.project_id,
                object_id=item.object_id,
                location_id=item.location_id,
                section_id=item.section_id,
                system_id=item.system_id,
                contractor_organization_id=correction.effective_contractor_organization_id,
            )
            self.access.require(actor, PermissionCode.DATA_VIEW, context)
        accepted = (
            (correction.confirmed_quantity if correction else report.confirmed_quantity)
            if report.status == "APPROVED"
            else Decimal("0")
        )
        payload: dict[str, object] = {
            "report_id": str(report.id),
            "effective_state_token": self._effective_state_token(report, correction),
            "approved_quantity": _decimal(accepted),
            "quantity": _decimal(correction.effective_quantity if correction else report.quantity),
            "performed_on": str(
                correction.effective_performed_on if correction else report.performed_on
            ),
            "comment": correction.effective_comment if correction else report.comment,
        }
        if self.access.allows(actor, PermissionCode.LABOR_VIEW, context):
            payload.update(
                labor_hours=_decimal(
                    correction.effective_labor_hours if correction else report.labor_hours
                ),
                crew_size=correction.effective_crew_size if correction else report.crew_size,
                crew_name=correction.effective_crew_name if correction else report.crew_name,
            )
        if self.access.allows(actor, PermissionCode.CONTRACTOR_DATA_VIEW, context):
            identifier = (
                correction.effective_contractor_organization_id
                if correction
                else report.contractor_organization_id
            )
            payload["contractor_organization_id"] = str(identifier) if identifier else None
        return payload

    @staticmethod
    async def _accepted_correction(session: AsyncSession, report_id: UUID) -> Correction | None:
        return cast(
            Correction | None,
            await session.scalar(
                select(Correction)
                .where(
                    Correction.work_report_id == report_id,
                    Correction.status == "CORRECTION_APPROVED",
                    Correction.snapshot_version == 1,
                )
                .order_by(Correction.version_number.desc())
                .limit(1)
            ),
        )

    @staticmethod
    def _effective_state_token(report: WorkReport, accepted: Correction | None) -> str:
        return _fingerprint(
            {
                "report_id": str(report.id),
                "report_lock_version": report.lock_version,
                "accepted_correction_id": str(accepted.id) if accepted else None,
                "accepted_correction_version": accepted.lock_version if accepted else None,
            }
        )

    @staticmethod
    def _decision_context(
        item: WorkItem, report: WorkReport, correction: Correction | None
    ) -> ResourceContext:
        return ResourceContext(
            project_id=item.project_id,
            object_id=item.object_id,
            location_id=item.location_id,
            section_id=item.section_id,
            system_id=item.system_id,
            contractor_organization_id=correction.effective_contractor_organization_id
            if correction
            else report.contractor_organization_id,
        )

    async def list_tasks(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        project_id: UUID | None = None,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        route_kind: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        if route_kind is not None and route_kind not in {"NORMAL", "OVERPLAN", "CORRECTION"}:
            raise ValueError("Invalid route kind")
        await session.execute(
            select(User).where(User.id == actor.user_id).execution_options(populate_existing=True)
        )
        actor = await self.reports._fresh_principal(session, actor)
        contractor = case(
            (Correction.id.is_not(None), Correction.effective_contractor_organization_id),
            else_=WorkReport.contractor_organization_id,
        )
        columns: dict[ScopeType, SQLColumnExpression[UUID]] = {
            ScopeType.PROJECT: WorkItem.project_id,
            ScopeType.OBJECT: WorkItem.object_id,
            ScopeType.LOCATION: WorkItem.location_id,
            ScopeType.SECTION: WorkItem.section_id,
            ScopeType.SYSTEM: WorkItem.system_id,
            ScopeType.CONTRACTOR: contractor,
        }

        def scoped(scopes: tuple[ScopeGrant, ...]) -> ColumnElement[bool]:
            if not scopes:
                return false()
            grouped: dict[ScopeType, set[UUID]] = {}
            for scope in scopes:
                grouped.setdefault(scope.scope_type, set()).update(
                    scope.effective_location_ids
                    if scope.scope_type == ScopeType.LOCATION
                    else {scope.target_id}
                )
            return and_(*(columns[kind].in_(ids) for kind, ids in grouped.items()))

        eligible = []
        for grant in actor.grants:
            if not {"approval.approve", "approval.reject"} & grant.permissions:
                continue
            condition = and_(ApprovalStep.required_role_id == grant.role_id, scoped(grant.scopes))
            if grant.delegated_from_user_id:
                condition = and_(condition, scoped(grant.delegator_scopes))
            if "overplan.approve" not in grant.permissions:
                condition = and_(condition, ApprovalStep.step_kind == "NORMAL")
            eligible.append(condition)
        if not eligible:
            return []
        original_columns: dict[ScopeType, SQLColumnExpression[UUID]] = {
            **columns,
            ScopeType.CONTRACTOR: cast(
                SQLColumnExpression[UUID], WorkReport.contractor_organization_id
            ),
        }
        visibility = and_(
            self.access.context_filter(actor, PermissionCode.DATA_VIEW, original_columns),
            self.access.context_filter(actor, PermissionCode.DATA_VIEW, columns),
        )
        filters = [
            column == value
            for column, value in (
                (WorkItem.project_id, project_id),
                (WorkItem.object_id, object_id),
                (WorkItem.location_id, location_id),
                (WorkItem.section_id, section_id),
                (WorkItem.system_id, system_id),
                (ApprovalRoute.route_kind, route_kind),
            )
            if value is not None
        ]
        statement = (
            select(WorkReport, Correction, ApprovalRoute, ApprovalStep)
            .select_from(ApprovalRoute)
            .outerjoin(Correction, Correction.id == ApprovalRoute.correction_id)
            .join(
                WorkReport,
                or_(
                    WorkReport.id == ApprovalRoute.work_report_id,
                    WorkReport.id == Correction.work_report_id,
                ),
            )
            .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
            .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
            .join(Project, Project.id == WorkItem.project_id)
            .join(Unit, Unit.id == WorkItem.unit_id)
            .join(ConstructionObject, ConstructionObject.id == WorkItem.object_id)
            .join(Location, Location.id == WorkItem.location_id)
            .join(Section, Section.id == WorkItem.section_id)
            .join(WorkSystem, WorkSystem.id == WorkItem.system_id)
            .join(
                ApprovalStep,
                and_(
                    ApprovalStep.route_id == ApprovalRoute.id,
                    ApprovalStep.step_order == ApprovalRoute.current_step,
                ),
            )
            .where(
                ApprovalRoute.status == "ACTIVE",
                ApprovalStep.status.in_(["PENDING", "ACTIVE"]),
                or_(
                    ApprovalStep.claimed_by_id.is_(None),
                    ApprovalStep.claimed_by_id == actor.user_id,
                ),
                or_(*eligible),
                visibility,
                *filters,
                WorkItem.status == "ACTIVE",
                WorkItem.archived_at.is_(None),
                Project.archived_at.is_(None),
                Unit.archived_at.is_(None),
                ConstructionObject.archived_at.is_(None),
                Location.archived_at.is_(None),
                Section.archived_at.is_(None),
                WorkSystem.archived_at.is_(None),
            )
            .order_by(ApprovalRoute.created_at, ApprovalRoute.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [
            self._result(report, correction, route, step)
            for report, correction, route, step in (await session.execute(statement)).all()
        ]

    async def get_correction(
        self, session: AsyncSession, actor: Principal, correction_id: UUID | str
    ) -> dict[str, object]:
        correction = await session.get(Correction, UUID(str(correction_id)))
        if correction is None:
            raise ApprovalNotFoundError("Approval target not found")
        actor, report, item = await self._context(
            session, actor, correction.work_report_id, lock=False
        )
        context = self._decision_context(item, report, correction)
        if not self.access.allows(actor, PermissionCode.DATA_VIEW, context):
            raise ApprovalNotFoundError("Approval target not found")
        payload: dict[str, object] = {
            "correction_id": str(correction.id),
            "report_id": str(report.id),
            "kind": correction.kind,
            "status": correction.status,
            "version_number": correction.version_number,
            "requested_by_id": str(correction.requested_by_id),
            "reason": correction.reason,
            "quantity": _decimal(correction.effective_quantity),
            "performed_on": str(correction.effective_performed_on),
            "comment": correction.effective_comment,
            "confirmed_quantity": _decimal(correction.confirmed_quantity),
            "expected_target_version": correction.lock_version,
        }
        if self.access.allows(actor, PermissionCode.LABOR_VIEW, context):
            payload.update(
                labor_hours=_decimal(correction.effective_labor_hours),
                crew_size=correction.effective_crew_size,
                crew_name=correction.effective_crew_name,
            )
        if self.access.allows(actor, PermissionCode.CONTRACTOR_DATA_VIEW, context):
            identifier = correction.effective_contractor_organization_id
            payload["contractor_organization_id"] = str(identifier) if identifier else None
        all_evidence = list(
            (
                await session.scalars(
                    select(CorrectionEvidence)
                    .join(Correction, Correction.id == CorrectionEvidence.correction_id)
                    .where(Correction.work_report_id == report.id)
                    .order_by(Correction.version_number, CorrectionEvidence.position)
                )
            ).all()
        )
        evidence_by_id = {row.id: row for row in all_evidence}
        photos = list(
            (
                await session.scalars(
                    select(WorkReportPhoto).where(WorkReportPhoto.work_report_id == report.id)
                )
            ).all()
        )
        photos_by_id = {photo.id: photo for photo in photos}

        def evidence_metadata(row: CorrectionEvidence) -> CorrectionEvidence | WorkReportPhoto:
            source = row
            while source.source_evidence_id is not None:
                source = evidence_by_id[source.source_evidence_id]
            if source.action == "ADD":
                return source
            if source.source_photo_id is None:
                raise ApprovalConflictError("Invalid correction evidence snapshot")
            photo = photos_by_id.get(source.source_photo_id)
            if photo is None:
                raise ApprovalConflictError("Invalid correction evidence snapshot")
            return photo

        def evidence_payload(row: CorrectionEvidence) -> dict[str, object]:
            metadata = evidence_metadata(row)
            return {
                "id": str(row.id),
                "position": row.position,
                "action": row.action,
                "source_photo_id": str(row.source_photo_id) if row.source_photo_id else None,
                "source_evidence_id": str(row.source_evidence_id)
                if row.source_evidence_id
                else None,
                "content_type": metadata.content_type,
                "size_bytes": metadata.size_bytes,
                "width": metadata.width,
                "height": metadata.height,
                "sha256": metadata.sha256,
                "caption": metadata.caption,
                "captured_at": metadata.captured_at.isoformat() if metadata.captured_at else None,
            }

        payload["evidence"] = [
            evidence_payload(row) for row in all_evidence if row.correction_id == correction.id
        ]
        return payload

    async def _template_context(
        self,
        session: AsyncSession,
        actor: Principal,
        project_id: UUID,
        object_id: UUID | None,
    ) -> tuple[Principal, ResourceContext]:
        actor = await self.reports._fresh_principal(session, actor)
        project = await session.get(Project, project_id)
        if project is None or project.archived_at is not None:
            raise ApprovalNotFoundError("Approval template scope not found")
        if object_id is not None:
            target_object = await session.get(ConstructionObject, object_id)
            if (
                target_object is None
                or target_object.project_id != project_id
                or target_object.archived_at is not None
            ):
                raise ApprovalNotFoundError("Approval template scope not found")
        context = ResourceContext(project_id=project_id, object_id=object_id)
        if not self.access.allows(actor, PermissionCode.DATA_VIEW, context):
            raise ApprovalNotFoundError("Approval template scope not found")
        if not actor.is_system_admin and not any(
            grant.role_code == "PROJECT_ADMIN" and self.access.grant_allows(grant, context)
            for grant in actor.grants
        ):
            raise AccessDeniedError("Approval template administration denied")
        return actor, context

    @staticmethod
    def _validate_template_steps(route_kind: str, steps: list[TemplateStepCommand]) -> None:
        kinds = [step.step_kind for step in steps]
        if route_kind == "OVERPLAN":
            valid = kinds[0] == "OVERPLAN" and all(kind == "NORMAL" for kind in kinds[1:])
        else:
            valid = all(kind == "NORMAL" for kind in kinds)
        if not valid:
            raise ValueError("Invalid approval template step kinds")

    async def _validate_template_roles(
        self, session: AsyncSession, steps: list[TemplateStepCommand]
    ) -> None:
        role_ids = {step.required_role_id for step in steps}
        found = set(
            (
                await session.scalars(
                    select(Role.id).where(Role.id.in_(role_ids), Role.archived_at.is_(None))
                )
            ).all()
        )
        if found != role_ids:
            raise ApprovalNotFoundError("Approval template role not found")

    @staticmethod
    def _template_scope_conditions(
        project_id: UUID, object_id: UUID | None, route_kind: str
    ) -> tuple[ColumnElement[bool], ...]:
        return (
            ApprovalRouteTemplate.project_id == project_id,
            ApprovalRouteTemplate.object_id == object_id
            if object_id is not None
            else ApprovalRouteTemplate.object_id.is_(None),
            ApprovalRouteTemplate.route_kind == route_kind,
        )

    async def _lock_template_scope(
        self,
        session: AsyncSession,
        project_id: UUID,
        object_id: UUID | None,
        route_kind: str,
    ) -> list[ApprovalRouteTemplate]:
        await self.reports._advisory_lock(
            session, f"m07-template:{project_id}:{object_id}:{route_kind}"
        )
        return list(
            (
                await session.scalars(
                    select(ApprovalRouteTemplate)
                    .where(*self._template_scope_conditions(project_id, object_id, route_kind))
                    .order_by(ApprovalRouteTemplate.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )

    async def _template_payload(
        self, session: AsyncSession, template: ApprovalRouteTemplate
    ) -> dict[str, object]:
        steps = list(
            (
                await session.scalars(
                    select(ApprovalRouteTemplateStep)
                    .where(ApprovalRouteTemplateStep.template_id == template.id)
                    .order_by(ApprovalRouteTemplateStep.step_order)
                )
            ).all()
        )
        return {
            "id": str(template.id),
            "project_id": str(template.project_id),
            "object_id": str(template.object_id) if template.object_id else None,
            "route_kind": template.route_kind,
            "version_number": template.version_number,
            "is_active": template.is_active,
            "expected_lock_version": template.lock_version,
            "steps": [
                {
                    "step_order": step.step_order,
                    "required_role_id": str(step.required_role_id),
                    "step_kind": step.step_kind,
                }
                for step in steps
            ],
        }

    async def list_templates(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        project_id: UUID,
        object_id: UUID | None = None,
        route_kind: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid pagination")
        await self._template_context(session, actor, project_id, object_id)
        conditions = [ApprovalRouteTemplate.project_id == project_id]
        conditions.append(
            ApprovalRouteTemplate.object_id == object_id
            if object_id is not None
            else ApprovalRouteTemplate.object_id.is_(None)
        )
        if route_kind is not None:
            if route_kind not in {"NORMAL", "OVERPLAN", "CORRECTION"}:
                raise ValueError("Invalid route kind")
            conditions.append(ApprovalRouteTemplate.route_kind == route_kind)
        templates = list(
            (
                await session.scalars(
                    select(ApprovalRouteTemplate)
                    .where(*conditions)
                    .order_by(
                        ApprovalRouteTemplate.route_kind,
                        ApprovalRouteTemplate.version_number.desc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        return [await self._template_payload(session, template) for template in templates]

    async def _record_template_command(
        self,
        session: AsyncSession,
        actor: Principal,
        template: ApprovalRouteTemplate,
        key: UUID,
        fingerprint: str,
        action: str,
        result: dict[str, object],
    ) -> None:
        session.add(
            ApprovalCommandResult(
                actor_id=actor.user_id,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                command_type=action,
                target_type="APPROVAL_ROUTE_TEMPLATE",
                target_id=template.id,
                result=result,
            )
        )
        AuditService.record(
            session,
            action=action,
            entity_type="APPROVAL_ROUTE_TEMPLATE",
            entity_id=template.id,
            actor_user_id=actor.user_id,
            project_id=template.project_id,
            details={
                "object_id": str(template.object_id) if template.object_id else None,
                "route_kind": template.route_kind,
                "version_number": template.version_number,
            },
        )
        await session.flush()

    async def create_template(
        self,
        session: AsyncSession,
        actor: Principal,
        command: TemplateCreateCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        async with session.begin_nested():
            actor, _ = await self._template_context(
                session, actor, command.project_id, command.object_id
            )
            self._validate_template_steps(command.route_kind, command.steps)
            await self._validate_template_roles(session, command.steps)
            fingerprint = _fingerprint(
                {
                    "action": "CREATE_APPROVAL_TEMPLATE",
                    "actor": actor.user_id,
                    "command": command.model_dump(),
                }
            )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            versions = await self._lock_template_scope(
                session, command.project_id, command.object_id, command.route_kind
            )
            if versions:
                raise ApprovalConflictError("APPROVAL_TEMPLATE_ALREADY_EXISTS")
            template = ApprovalRouteTemplate(
                project_id=command.project_id,
                object_id=command.object_id,
                route_kind=command.route_kind,
                version_number=1,
                is_active=True,
                created_by_id=actor.user_id,
            )
            session.add(template)
            await session.flush()
            session.add_all(
                [
                    ApprovalRouteTemplateStep(
                        template_id=template.id,
                        step_order=position,
                        required_role_id=step.required_role_id,
                        step_kind=step.step_kind,
                    )
                    for position, step in enumerate(command.steps, 1)
                ]
            )
            await session.flush()
            result = await self._template_payload(session, template)
            await self._record_template_command(
                session,
                actor,
                template,
                idempotency_key,
                fingerprint,
                "CREATE_APPROVAL_TEMPLATE",
                result,
            )
            return result

    async def create_template_version(
        self,
        session: AsyncSession,
        actor: Principal,
        template_id: UUID | str,
        command: TemplateVersionCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        async with session.begin_nested():
            requested_id = UUID(str(template_id))
            source = await session.get(ApprovalRouteTemplate, requested_id)
            if source is None:
                raise ApprovalNotFoundError("Approval template not found")
            actor, _ = await self._template_context(
                session, actor, source.project_id, source.object_id
            )
            steps = list(command.steps)
            self._validate_template_steps(source.route_kind, steps)
            await self._validate_template_roles(session, steps)
            fingerprint = _fingerprint(
                {
                    "action": "VERSION_APPROVAL_TEMPLATE",
                    "actor": actor.user_id,
                    "template": str(source.id),
                    "command": command.model_dump(),
                }
            )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            versions = await self._lock_template_scope(
                session, source.project_id, source.object_id, source.route_kind
            )
            source = next((version for version in versions if version.id == requested_id), None)
            if source is None:
                raise ApprovalNotFoundError("Approval template not found")
            if source.lock_version != command.expected_lock_version:
                raise ApprovalConflictError("STALE_APPROVAL_TEMPLATE_VERSION")
            latest = max(versions, key=lambda version: version.version_number)
            if latest.id != source.id:
                raise ApprovalConflictError("APPROVAL_TEMPLATE_VERSION_NOT_LATEST")
            template = ApprovalRouteTemplate(
                project_id=source.project_id,
                object_id=source.object_id,
                route_kind=source.route_kind,
                version_number=source.version_number + 1,
                is_active=False,
                created_by_id=actor.user_id,
            )
            session.add(template)
            await session.flush()
            session.add_all(
                [
                    ApprovalRouteTemplateStep(
                        template_id=template.id,
                        step_order=position,
                        required_role_id=step.required_role_id,
                        step_kind=step.step_kind,
                    )
                    for position, step in enumerate(steps, 1)
                ]
            )
            await session.flush()
            result = await self._template_payload(session, template)
            await self._record_template_command(
                session,
                actor,
                template,
                idempotency_key,
                fingerprint,
                "VERSION_APPROVAL_TEMPLATE",
                result,
            )
            return result

    async def activate_template(
        self,
        session: AsyncSession,
        actor: Principal,
        template_id: UUID | str,
        command: TemplateActivateCommand,
        idempotency_key: UUID,
    ) -> dict[str, object]:
        async with session.begin_nested():
            requested_id = UUID(str(template_id))
            template = await session.get(ApprovalRouteTemplate, requested_id)
            if template is None:
                raise ApprovalNotFoundError("Approval template not found")
            actor, _ = await self._template_context(
                session, actor, template.project_id, template.object_id
            )
            fingerprint = _fingerprint(
                {
                    "action": "ACTIVATE_APPROVAL_TEMPLATE",
                    "actor": actor.user_id,
                    "template": str(template.id),
                    "command": command.model_dump(),
                }
            )
            replay = await self._replay(session, actor, idempotency_key, fingerprint)
            if replay is not None:
                return replay
            versions = await self._lock_template_scope(
                session, template.project_id, template.object_id, template.route_kind
            )
            template = next((version for version in versions if version.id == requested_id), None)
            if template is None:
                raise ApprovalNotFoundError("Approval template not found")
            if template.lock_version != command.expected_lock_version:
                raise ApprovalConflictError("STALE_APPROVAL_TEMPLATE_VERSION")
            for version in versions:
                if version.id != template.id and version.is_active:
                    version.is_active = False
                    version.lock_version += 1
            await session.flush()
            if not template.is_active:
                template.is_active = True
                template.lock_version += 1
                await session.flush()
            result = await self._template_payload(session, template)
            await self._record_template_command(
                session,
                actor,
                template,
                idempotency_key,
                fingerprint,
                "ACTIVATE_APPROVAL_TEMPLATE",
                result,
            )
            return result

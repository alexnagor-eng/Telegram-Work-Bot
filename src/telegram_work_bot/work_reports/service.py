"""Shared transactional M06 WorkReport business workflow."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, false, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from telegram_work_bot.approvals.effective import effective_quantity
from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Organization,
    Project,
    Section,
    Unit,
    WorkItem,
    WorkItemAllocation,
    WorkReport,
    WorkReportPhoto,
    WorkReportStatusHistory,
    WorkSystem,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode
from telegram_work_bot.work_reports.schemas import (
    CancelDraftCommand,
    CreateDraftCommand,
    EligibleWorkItemsQuery,
    SubmitCommand,
    UpdateDraftCommand,
)
from telegram_work_bot.work_reports.storage import PhotoStorage, StoredPhoto

RESERVED_STATUSES = frozenset({"SUBMITTED", "UNDER_REVIEW", "OVERPLAN_REVIEW", "APPROVED"})
MAX_ACTIVE_PHOTOS = 10


class WorkReportNotFoundError(LookupError):
    """The report does not exist or is deliberately hidden by BOLA."""


class WorkReportConflictError(RuntimeError):
    """The requested mutation conflicts with current persisted state."""


def _decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return "0" if value == 0 else format(value.normalize(), "f")


def _canonical(value: object) -> object:
    if isinstance(value, Decimal):
        return _decimal(value)
    if isinstance(value, UUID | date | datetime):
        return value.isoformat() if not isinstance(value, UUID) else str(value)
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in value]
    return value


def _fingerprint(value: object) -> str:
    encoded = json.dumps(
        _canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _draft_payload(command: CreateDraftCommand) -> dict[str, object]:
    return cast(dict[str, object], command.model_dump(mode="python"))


class WorkReportService:
    def __init__(
        self,
        settings: Settings | None = None,
        storage: PhotoStorage | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.access = AccessService()
        self.storage = storage or PhotoStorage(
            self.settings.photo_storage_root,
            self.settings.work_report_photo_max_bytes,
            self.settings.work_report_photo_max_pixels,
        )

    async def list_eligible_work_items(
        self,
        session: AsyncSession,
        actor: Principal,
        query: EligibleWorkItemsQuery,
    ) -> list[dict[str, object]]:
        actor = await self._fresh_principal(session, actor)
        now = datetime.now(UTC)
        conditions = [
            WorkItem.status == "ACTIVE",
            WorkItem.archived_at.is_(None),
            WorkItemAllocation.superseded_at.is_(None),
            WorkItemAllocation.valid_from <= now,
            self.access.work_item_filter(actor, PermissionCode.WORK_REPORT_CREATE),
            ConstructionObject.archived_at.is_(None),
            Location.archived_at.is_(None),
            Section.archived_at.is_(None),
            WorkSystem.archived_at.is_(None),
            Project.archived_at.is_(None),
        ]
        for column, value in (
            (WorkItem.object_id, query.object_id),
            (WorkItem.location_id, query.location_id),
            (WorkItem.section_id, query.section_id),
            (WorkItem.system_id, query.system_id),
        ):
            if value is not None:
                conditions.append(column == value)
        rows = (
            await session.execute(
                select(
                    WorkItem,
                    WorkItemAllocation,
                    Unit,
                    ConstructionObject.name,
                    Location.name,
                    Section.name,
                    WorkSystem.name,
                )
                .join(WorkItemAllocation, WorkItemAllocation.work_item_id == WorkItem.id)
                .join(Unit, Unit.id == WorkItem.unit_id)
                .join(Project, Project.id == WorkItem.project_id)
                .join(ConstructionObject, ConstructionObject.id == WorkItem.object_id)
                .join(Location, Location.id == WorkItem.location_id)
                .join(Section, Section.id == WorkItem.section_id)
                .join(WorkSystem, WorkSystem.id == WorkItem.system_id)
                .where(*conditions, Unit.archived_at.is_(None))
                .order_by(WorkItem.registry_code, WorkItemAllocation.id)
                .limit(query.limit)
                .offset(query.offset)
            )
        ).all()
        return [
            {
                "work_item_id": str(item.id),
                "allocation_id": str(allocation.id),
                "registry_code": item.registry_code,
                "name": item.name,
                "project_id": str(item.project_id),
                "object_id": str(item.object_id),
                "object_name": object_name,
                "location_id": str(item.location_id),
                "location_name": location_name,
                "section_id": str(item.section_id),
                "section_name": section_name,
                "system_id": str(item.system_id),
                "system_name": system_name,
                "unit_id": str(item.unit_id),
                "unit_symbol": unit.symbol,
                "quantity_scale": unit.quantity_scale,
                "allocated_quantity": _decimal(allocation.allocated_quantity),
                "photo_required": item.photo_required,
                "contractor_organization_id": (
                    str(item.contractor_organization_id)
                    if item.contractor_organization_id is not None
                    else None
                ),
            }
            for (
                item,
                allocation,
                unit,
                object_name,
                location_name,
                section_name,
                system_name,
            ) in rows
        ]

    async def create_draft(
        self,
        session: AsyncSession,
        actor: Principal,
        command: CreateDraftCommand,
        idempotency_key: UUID,
        *,
        source: str = "TELEGRAM",
        import_batch_id: UUID | None = None,
        import_row_number: int | None = None,
    ) -> tuple[WorkReport, bool]:
        fingerprint = _fingerprint(_draft_payload(command))
        await self._advisory_lock(session, f"work-report-create:{idempotency_key}")
        existing = await session.scalar(
            select(WorkReport).where(WorkReport.idempotency_key == idempotency_key)
        )
        if existing is not None:
            await self._require_report_access(
                session, actor, existing, PermissionCode.WORK_REPORT_EDIT_DRAFT, author_only=True
            )
            if existing.request_fingerprint != fingerprint:
                raise WorkReportConflictError("Idempotency-Key was reused with different content")
            return existing, True

        actor, allocation, item, unit, project = await self._allocation_context(
            session,
            actor,
            command.allocation_id,
            PermissionCode.WORK_REPORT_CREATE,
            lock=True,
            require_current=True,
        )
        self._validate_date(command.performed_on, project)
        self._validate_quantity(command.quantity, unit)
        await self._validate_contractor(
            session,
            actor,
            item,
            command.contractor_organization_id,
            PermissionCode.WORK_REPORT_CREATE,
        )
        report = WorkReport(
            source=source,
            import_batch_id=import_batch_id,
            import_row_number=import_row_number,
            allocation_id=allocation.id,
            performed_on=command.performed_on,
            quantity=command.quantity,
            crew_size=command.crew_size,
            crew_name=command.crew_name,
            labor_hours=command.labor_hours,
            contractor_organization_id=command.contractor_organization_id,
            author_id=actor.user_id,
            status="DRAFT",
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            comment=command.comment,
            control_flags={},
        )
        session.add(report)
        await session.flush()
        session.add(
            WorkReportStatusHistory(
                work_report_id=report.id,
                actor_id=actor.user_id,
                from_status=None,
                to_status="DRAFT",
                action="CREATE",
                event_key=idempotency_key,
                request_fingerprint=fingerprint,
                details={"work_item_id": str(item.id), "allocation_id": str(allocation.id)},
            )
        )
        self._audit(session, actor, report, item, "WORK_REPORT_DRAFT_CREATED")
        await session.flush()
        return report, False

    async def validate_import_draft(
        self,
        session: AsyncSession,
        actor: Principal,
        command: CreateDraftCommand,
    ) -> dict[str, object]:
        """Validate a photo-free submission without adding any report to the session."""
        actor, allocation, item, unit, project = await self._allocation_context(
            session,
            actor,
            command.allocation_id,
            PermissionCode.WORK_REPORT_CREATE,
            lock=False,
            require_current=True,
        )
        self._validate_date(command.performed_on, project)
        self._validate_quantity(command.quantity, unit)
        for permission in (PermissionCode.WORK_REPORT_CREATE, PermissionCode.WORK_REPORT_SUBMIT):
            await self._validate_contractor(
                session, actor, item, command.contractor_organization_id, permission
            )
        if item.photo_required:
            raise ValueError("Для работы обязательно фото. Используйте ручной ввод /fact.")
        report = WorkReport(
            id=uuid4(),
            author_id=actor.user_id,
            lock_version=1,
            status="DRAFT",
            **command.model_dump(),
        )
        controls = await self._controls(session, report, allocation, item)
        if controls["duplicate_report_ids"]:
            raise ValueError("Возможный дубль. Проверьте факт и используйте ручной ввод /fact.")
        return {**controls, "work_item_id": str(item.id), "unit_symbol": unit.symbol}

    async def get_report(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
    ) -> dict[str, object]:
        actor = await self._fresh_principal(session, actor)
        report, item = await self._visible_report(session, actor, report_id)
        if report is None or item is None:
            raise WorkReportNotFoundError("Work report not found")
        return await self._serialize_report(session, actor, report, item)

    async def list_reports(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        actor = await self._fresh_principal(session, actor)
        visible = self._visible_reports_filter(actor)
        rows = (
            await session.execute(
                select(WorkReport, WorkItem)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .where(visible)
                .order_by(WorkReport.updated_at.desc(), WorkReport.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [await self._serialize_report(session, actor, report, item) for report, item in rows]

    async def latest_own_draft(
        self,
        session: AsyncSession,
        actor: Principal,
    ) -> dict[str, object] | None:
        actor = await self._fresh_principal(session, actor)
        row = (
            await session.execute(
                select(WorkReport, WorkItem)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .where(
                    self._visible_reports_filter(actor),
                    WorkReport.author_id == actor.user_id,
                    WorkReport.status == "DRAFT",
                )
                .order_by(WorkReport.updated_at.desc(), WorkReport.id)
                .limit(1)
            )
        ).one_or_none()
        if row is None:
            return None
        report, item = row
        return await self._serialize_report(session, actor, report, item)

    def _visible_reports_filter(self, actor: Principal) -> ColumnElement[bool]:
        visible = or_(
            self.access.work_item_filter(actor, PermissionCode.DATA_VIEW),
            and_(
                WorkReport.author_id == actor.user_id,
                WorkReport.status == "DRAFT",
                self.access.work_item_filter(actor, PermissionCode.WORK_REPORT_EDIT_DRAFT),
            ),
        )
        if actor.is_contractor:
            if actor.organization_id is None:
                return false()
            visible = and_(
                visible,
                WorkReport.contractor_organization_id == actor.organization_id,
            )
        return visible

    async def update_draft(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: UpdateDraftCommand,
    ) -> WorkReport:
        actor, report, allocation, item, unit, project = await self._locked_report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_EDIT_DRAFT
        )
        self._require_owned_draft(actor, report)
        self._require_lock_version(report, command.expected_lock_version)
        changes = command.model_dump(exclude_unset=True, exclude={"expected_lock_version"})
        performed_on = cast(date, changes.get("performed_on", report.performed_on))
        quantity = cast(Decimal, changes.get("quantity", report.quantity))
        self._validate_date(performed_on, project)
        self._validate_quantity(quantity, unit)
        contractor_id = cast(
            UUID | None,
            changes.get("contractor_organization_id", report.contractor_organization_id),
        )
        await self._validate_contractor(
            session,
            actor,
            item,
            contractor_id,
            PermissionCode.WORK_REPORT_EDIT_DRAFT,
        )
        for field, value in changes.items():
            setattr(report, field, value)
        report.lock_version += 1
        self._audit(
            session,
            actor,
            report,
            item,
            "WORK_REPORT_DRAFT_UPDATED",
            {"fields": sorted(changes)},
        )
        await session.flush()
        return report

    async def attach_photo(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        content: bytes,
        idempotency_key: UUID,
        *,
        telegram_file_id: str | None = None,
        telegram_file_unique_id: str | None = None,
        caption: str | None = None,
    ) -> tuple[WorkReportPhoto, bool]:
        await self._advisory_lock(session, f"work-report-photo:{idempotency_key}")
        existing = await session.scalar(
            select(WorkReportPhoto).where(WorkReportPhoto.idempotency_key == idempotency_key)
        )
        if existing is not None:
            actor, report, _, _, _, _ = await self._locked_report_context(
                session, actor, existing.work_report_id, PermissionCode.WORK_REPORT_EDIT_DRAFT
            )
            self._require_owned_draft(actor, report)
            expected_sha = hashlib.sha256(content).hexdigest()
            if (
                existing.work_report_id != report_id
                or existing.sha256 != expected_sha
                or existing.telegram_file_id != telegram_file_id
                or existing.telegram_file_unique_id != telegram_file_unique_id
                or existing.caption != caption
            ):
                raise WorkReportConflictError("Photo Idempotency-Key has different content")
            return existing, True

        actor, report, _, item, _, _ = await self._locked_report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_EDIT_DRAFT
        )
        self._require_owned_draft(actor, report)
        count = await session.scalar(
            select(func.count(WorkReportPhoto.id)).where(
                WorkReportPhoto.work_report_id == report.id,
                WorkReportPhoto.removed_at.is_(None),
            )
        )
        if cast(int, count) >= MAX_ACTIVE_PHOTOS:
            raise WorkReportConflictError("A work report supports at most 10 active photos")
        stored: StoredPhoto | None = None
        try:
            stored = self.storage.store(content)
            photo = WorkReportPhoto(
                work_report_id=report.id,
                uploaded_by_id=actor.user_id,
                storage_key=stored.storage_key,
                telegram_file_id=telegram_file_id,
                telegram_file_unique_id=telegram_file_unique_id,
                idempotency_key=idempotency_key,
                content_type=stored.content_type,
                size_bytes=stored.size_bytes,
                width=stored.width,
                height=stored.height,
                sha256=stored.sha256,
                caption=caption,
            )
            session.add(photo)
            report.lock_version += 1
            self._audit(session, actor, report, item, "WORK_REPORT_PHOTO_ADDED")
            await session.flush()
            return photo, False
        except BaseException:
            if stored is not None:
                self.storage.discard_uncommitted(stored.storage_key)
            raise

    async def remove_draft_photo(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        photo_id: UUID,
        *,
        expected_lock_version: int,
    ) -> WorkReportPhoto:
        actor, report, _, item, _, _ = await self._locked_report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_EDIT_DRAFT
        )
        self._require_owned_draft(actor, report)
        self._require_lock_version(report, expected_lock_version)
        photo = await session.scalar(
            select(WorkReportPhoto)
            .where(
                WorkReportPhoto.id == photo_id,
                WorkReportPhoto.work_report_id == report.id,
                WorkReportPhoto.removed_at.is_(None),
            )
            .with_for_update()
        )
        if photo is None:
            raise WorkReportNotFoundError("Work report photo not found")
        photo.removed_at = datetime.now(UTC)
        photo.removed_by_id = actor.user_id
        report.lock_version += 1
        self._audit(session, actor, report, item, "WORK_REPORT_PHOTO_REMOVED")
        await session.flush()
        return photo

    async def preview_controls(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
    ) -> dict[str, object]:
        actor, report, allocation, item, unit, project = await self._report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_SUBMIT
        )
        self._require_owned_draft(actor, report)
        self._validate_date(report.performed_on, project)
        self._validate_quantity(report.quantity, unit)
        self._require_current(allocation, item)
        await self._validate_contractor(
            session,
            actor,
            item,
            report.contractor_organization_id,
            PermissionCode.WORK_REPORT_SUBMIT,
        )
        return await self._controls(session, report, allocation, item)

    async def submit(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: SubmitCommand,
        idempotency_key: UUID,
    ) -> tuple[WorkReport, bool]:
        fingerprint = _fingerprint(
            {
                "report_id": str(report_id),
                **cast(dict[str, object], command.model_dump(mode="json")),
            }
        )
        replay = await self._transition_replay(
            session, actor, report_id, idempotency_key, fingerprint, "SUBMIT"
        )
        if replay is not None:
            return replay, True
        async with session.begin_nested():
            return await self._submit_new(
                session, actor, report_id, command, idempotency_key, fingerprint
            )

    async def _submit_new(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: SubmitCommand,
        idempotency_key: UUID,
        fingerprint: str,
    ) -> tuple[WorkReport, bool]:
        actor, report, allocation, item, unit, project = await self._locked_submit_context(
            session, actor, report_id
        )
        self._require_owned_draft(actor, report)
        self._require_lock_version(report, command.expected_lock_version)
        self._require_current(allocation, item)
        self._validate_date(report.performed_on, project)
        self._validate_quantity(report.quantity, unit)
        await self._validate_contractor(
            session,
            actor,
            item,
            report.contractor_organization_id,
            PermissionCode.WORK_REPORT_SUBMIT,
        )
        photo_count = cast(
            int,
            await session.scalar(
                select(func.count(WorkReportPhoto.id)).where(
                    WorkReportPhoto.work_report_id == report.id,
                    WorkReportPhoto.removed_at.is_(None),
                )
            ),
        )
        if item.photo_required and photo_count < 1:
            raise WorkReportConflictError("At least one photo is required before submit")
        if photo_count > MAX_ACTIVE_PHOTOS:
            raise WorkReportConflictError("Work report photo limit exceeded")
        controls = await self._controls(session, report, allocation, item)
        acknowledgement = cast(str | None, controls["duplicate_acknowledgement"])
        duplicate_ids = cast(list[str], controls["duplicate_report_ids"])
        if duplicate_ids and command.duplicate_acknowledgement != acknowledgement:
            raise WorkReportConflictError("Possible duplicate requires current acknowledgement")
        target_status = cast(str, controls["target_status"])
        now = datetime.now(UTC)
        report.status = target_status
        report.submitted_at = now
        report.is_overplan = target_status == "OVERPLAN_REVIEW"
        report.overplan_quantity = Decimal(cast(str, controls["overplan_quantity"]))
        report.control_flags = {
            "duplicate_acknowledged": bool(duplicate_ids),
            "duplicate_acknowledgement": acknowledgement if duplicate_ids else None,
            "duplicate_report_ids": duplicate_ids,
        }
        report.lock_version += 1
        session.add(
            WorkReportStatusHistory(
                work_report_id=report.id,
                actor_id=actor.user_id,
                from_status="DRAFT",
                to_status=target_status,
                action="SUBMIT",
                event_key=idempotency_key,
                request_fingerprint=fingerprint,
                details={
                    "work_item_id": str(item.id),
                    "duplicate_acknowledged": bool(duplicate_ids),
                    "target_status": target_status,
                },
            )
        )
        self._audit(
            session,
            actor,
            report,
            item,
            "WORK_REPORT_SUBMITTED",
            {"target_status": target_status, "duplicate_acknowledged": bool(duplicate_ids)},
        )
        await session.flush()
        from telegram_work_bot.approvals.service import ApprovalConflictError, ApprovalService

        try:
            await ApprovalService(self)._initialize_submitted_report_route(
                session,
                actor,
                report,
                item,
                idempotency_key,
                fingerprint,
            )
        except ApprovalConflictError as error:
            raise WorkReportConflictError(str(error)) from error
        return report, False

    async def cancel_draft(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        command: CancelDraftCommand,
        idempotency_key: UUID,
    ) -> tuple[WorkReport, bool]:
        fingerprint = _fingerprint(
            {
                "report_id": str(report_id),
                **cast(dict[str, object], command.model_dump(mode="json")),
            }
        )
        replay = await self._transition_replay(
            session, actor, report_id, idempotency_key, fingerprint, "CANCEL"
        )
        if replay is not None:
            return replay, True
        actor, report, _, item, _, _ = await self._locked_report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_EDIT_DRAFT
        )
        self._require_owned_draft(actor, report)
        self._require_lock_version(report, command.expected_lock_version)
        report.status = "CANCELLED"
        report.lock_version += 1
        session.add(
            WorkReportStatusHistory(
                work_report_id=report.id,
                actor_id=actor.user_id,
                from_status="DRAFT",
                to_status="CANCELLED",
                action="CANCEL",
                event_key=idempotency_key,
                request_fingerprint=fingerprint,
                details={"work_item_id": str(item.id)},
            )
        )
        self._audit(session, actor, report, item, "WORK_REPORT_DRAFT_CANCELLED")
        await session.flush()
        return report, False

    async def read_photo(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        photo_id: UUID,
    ) -> tuple[bytes, str]:
        await self.get_report(session, actor, report_id)
        photo = await session.scalar(
            select(WorkReportPhoto).where(
                WorkReportPhoto.id == photo_id,
                WorkReportPhoto.work_report_id == report_id,
                WorkReportPhoto.removed_at.is_(None),
            )
        )
        if photo is None or photo.content_type is None:
            raise WorkReportNotFoundError("Work report photo not found")
        return self.storage.read(photo.storage_key, photo.sha256), photo.content_type

    async def _fresh_principal(self, session: AsyncSession, actor: Principal) -> Principal:
        fresh = await self.access.load_principal(session, actor.user_id)
        if fresh is None:
            raise AccessDeniedError("Access denied")
        return fresh

    async def lock_creation_contexts(
        self, session: AsyncSession, allocation_ids: list[UUID]
    ) -> None:
        """Lock writable facts first, then their read-only catalog dependencies.

        SHARE protects catalog validity against updates/archive without making
        independent report creators upgrade one another's dictionary locks.
        All families use UUID order; parent catalog rows precede their children.
        """
        item_ids = select(WorkItemAllocation.work_item_id).where(
            WorkItemAllocation.id.in_(allocation_ids)
        )
        ids = list(await session.scalars(item_ids))
        await session.execute(
            select(WorkItemAllocation.id)
            .where(WorkItemAllocation.work_item_id.in_(ids))
            .order_by(WorkItemAllocation.id)
            .with_for_update()
        )
        await session.execute(
            select(WorkItem.id).where(WorkItem.id.in_(ids)).order_by(WorkItem.id).with_for_update()
        )
        for model, column in (
            (Unit, WorkItem.unit_id),
            (Project, WorkItem.project_id),
            (ConstructionObject, WorkItem.object_id),
            (Location, WorkItem.location_id),
            (Section, WorkItem.section_id),
            (WorkSystem, WorkItem.system_id),
        ):
            await session.execute(
                select(model.id)
                .where(model.id.in_(select(column).where(WorkItem.id.in_(ids))))
                .order_by(model.id)
                .with_for_update(read=True)
            )

    async def _allocation_context(
        self,
        session: AsyncSession,
        actor: Principal,
        allocation_id: UUID,
        permission: PermissionCode,
        *,
        lock: bool,
        require_current: bool,
    ) -> tuple[Principal, WorkItemAllocation, WorkItem, Unit, Project]:
        statement = (
            select(WorkItemAllocation, WorkItem, Unit, Project)
            .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
            .join(Unit, Unit.id == WorkItem.unit_id)
            .join(Project, Project.id == WorkItem.project_id)
            .join(ConstructionObject, ConstructionObject.id == WorkItem.object_id)
            .join(Location, Location.id == WorkItem.location_id)
            .join(Section, Section.id == WorkItem.section_id)
            .join(WorkSystem, WorkSystem.id == WorkItem.system_id)
            .where(WorkItemAllocation.id == allocation_id)
        )
        if lock:
            await self.lock_creation_contexts(session, [allocation_id])
        row = (
            await session.execute(statement.execution_options(populate_existing=True))
        ).one_or_none()
        if row is None:
            raise WorkReportNotFoundError("Eligible allocation not found")
        allocation, item, unit, project = row
        actor = await self._fresh_principal(session, actor)
        if not self.access.allows(actor, permission, self.access.context_for_work_item(item)):
            raise WorkReportNotFoundError("Eligible allocation not found")
        if require_current:
            self._require_current(allocation, item)
        if unit.archived_at is not None or project.archived_at is not None:
            raise WorkReportConflictError("Production context is not active")
        return actor, allocation, item, unit, project

    async def _report_context(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        permission: PermissionCode,
    ) -> tuple[Principal, WorkReport, WorkItemAllocation, WorkItem, Unit, Project]:
        row = (
            await session.execute(
                select(WorkReport, WorkItemAllocation, WorkItem, Unit, Project)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .join(Unit, Unit.id == WorkItem.unit_id)
                .join(Project, Project.id == WorkItem.project_id)
                .join(ConstructionObject, ConstructionObject.id == WorkItem.object_id)
                .join(Location, Location.id == WorkItem.location_id)
                .join(Section, Section.id == WorkItem.section_id)
                .join(WorkSystem, WorkSystem.id == WorkItem.system_id)
                .where(
                    WorkReport.id == report_id,
                    ConstructionObject.archived_at.is_(None),
                    Location.archived_at.is_(None),
                    Section.archived_at.is_(None),
                    WorkSystem.archived_at.is_(None),
                )
            )
        ).one_or_none()
        if row is None:
            raise WorkReportNotFoundError("Work report not found")
        report, allocation, item, unit, project = row
        actor = await self._fresh_principal(session, actor)
        if not self.access.allows(actor, permission, self._report_context_value(item, report)):
            raise WorkReportNotFoundError("Work report not found")
        return actor, report, allocation, item, unit, project

    async def _locked_report_context(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        permission: PermissionCode,
    ) -> tuple[Principal, WorkReport, WorkItemAllocation, WorkItem, Unit, Project]:
        values = await self._report_context(session, actor, report_id, permission)
        report = values[1]
        await session.execute(
            select(WorkReport.id).where(WorkReport.id == report.id).with_for_update()
        )
        await session.refresh(report)
        return values

    async def _locked_submit_context(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
    ) -> tuple[Principal, WorkReport, WorkItemAllocation, WorkItem, Unit, Project]:
        values = await self._report_context(
            session, actor, report_id, PermissionCode.WORK_REPORT_SUBMIT
        )
        _, report, allocation, item, _, _ = values
        await session.execute(
            select(WorkItemAllocation.id)
            .where(WorkItemAllocation.work_item_id == item.id)
            .order_by(WorkItemAllocation.id)
            .with_for_update()
        )
        await session.execute(select(WorkItem.id).where(WorkItem.id == item.id).with_for_update())
        await session.execute(
            select(WorkReport.id).where(WorkReport.id == report.id).with_for_update()
        )
        await session.refresh(report)
        await session.refresh(allocation)
        await session.refresh(item)
        return values

    async def _require_report_access(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        permission: PermissionCode,
        *,
        author_only: bool,
    ) -> None:
        actor, fresh_report, _, _, _, _ = await self._report_context(
            session, actor, report.id, permission
        )
        if author_only and fresh_report.author_id != actor.user_id:
            raise WorkReportNotFoundError("Work report not found")

    async def _visible_report(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
    ) -> tuple[WorkReport | None, WorkItem | None]:
        visible = or_(
            self.access.work_item_filter(actor, PermissionCode.DATA_VIEW),
            and_(
                WorkReport.author_id == actor.user_id,
                WorkReport.status == "DRAFT",
                self.access.work_item_filter(actor, PermissionCode.WORK_REPORT_EDIT_DRAFT),
            ),
        )
        if actor.is_contractor:
            if actor.organization_id is None:
                return None, None
            visible = and_(
                visible,
                WorkReport.contractor_organization_id == actor.organization_id,
            )
        row = (
            await session.execute(
                select(WorkReport, WorkItem)
                .join(WorkItemAllocation, WorkItemAllocation.id == WorkReport.allocation_id)
                .join(WorkItem, WorkItem.id == WorkItemAllocation.work_item_id)
                .where(WorkReport.id == report_id, visible)
            )
        ).one_or_none()
        return (None, None) if row is None else (row[0], row[1])

    async def _serialize_report(
        self,
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
    ) -> dict[str, object]:
        context = self._report_context_value(item, report)
        own_draft = report.author_id == actor.user_id and report.status == "DRAFT"
        labor = own_draft or self.access.allows(actor, PermissionCode.LABOR_VIEW, context)
        contractor = own_draft or self.access.allows(
            actor, PermissionCode.CONTRACTOR_DATA_VIEW, context
        )
        photos = (
            await session.scalars(
                select(WorkReportPhoto)
                .where(
                    WorkReportPhoto.work_report_id == report.id,
                    WorkReportPhoto.removed_at.is_(None),
                )
                .order_by(WorkReportPhoto.created_at, WorkReportPhoto.id)
            )
        ).all()
        payload: dict[str, object] = {
            "id": str(report.id),
            "allocation_id": str(report.allocation_id),
            "work_item_id": str(item.id),
            "performed_on": report.performed_on.isoformat(),
            "quantity": _decimal(report.quantity),
            "status": report.status,
            "comment": report.comment,
            "author_id": str(report.author_id),
            "created_at": report.created_at.isoformat(),
            "updated_at": report.updated_at.isoformat(),
            "lock_version": report.lock_version,
            "is_overplan": report.is_overplan,
            "overplan_quantity": _decimal(report.overplan_quantity),
            "photos": [
                {
                    "id": str(photo.id),
                    "content_type": photo.content_type,
                    "size_bytes": photo.size_bytes,
                    "sha256": photo.sha256,
                    "width": photo.width,
                    "height": photo.height,
                }
                for photo in photos
            ],
        }
        if labor:
            payload.update(
                crew_size=report.crew_size,
                crew_name=report.crew_name,
                labor_hours=_decimal(report.labor_hours),
            )
        if contractor:
            payload["contractor_organization_id"] = (
                str(report.contractor_organization_id)
                if report.contractor_organization_id is not None
                else None
            )
        return payload

    async def _controls(
        self,
        session: AsyncSession,
        report: WorkReport,
        allocation: WorkItemAllocation,
        item: WorkItem,
    ) -> dict[str, object]:
        allocations = WorkItemAllocation.__table__.alias("report_allocations")
        duplicate_rows = (
            await session.execute(
                select(WorkReport.id, WorkReport.allocation_id)
                .join(allocations, allocations.c.id == WorkReport.allocation_id)
                .where(
                    allocations.c.work_item_id == item.id,
                    WorkReport.id != report.id,
                    WorkReport.allocation_id == allocation.id,
                    WorkReport.status != "CANCELLED",
                    WorkReport.performed_on == report.performed_on,
                    WorkReport.contractor_organization_id.is_not_distinct_from(
                        report.contractor_organization_id
                    ),
                    WorkReport.quantity == report.quantity,
                )
                .order_by(WorkReport.id)
            )
        ).all()
        duplicate_ids = [str(identifier) for identifier, _ in duplicate_rows]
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
        reserved = cast(
            Decimal,
            await session.scalar(
                select(func.coalesce(func.sum(effective_quantity()), 0))
                .join(allocations, allocations.c.id == WorkReport.allocation_id)
                .where(
                    allocations.c.work_item_id == item.id,
                    WorkReport.id != report.id,
                    WorkReport.status.in_(RESERVED_STATUSES),
                )
            ),
        )
        projected = reserved + report.quantity
        excess = max(projected - plan, Decimal("0"))
        acknowledgement = _fingerprint(
            {
                "report_id": str(report.id),
                "allocation_id": str(allocation.id),
                "lock_version": report.lock_version,
                "performed_on": report.performed_on.isoformat(),
                "quantity": _decimal(report.quantity),
                "contractor_organization_id": str(report.contractor_organization_id)
                if report.contractor_organization_id
                else None,
                "duplicates": duplicate_ids,
            }
        )
        return {
            "effective_plan": _decimal(plan),
            "reserved_quantity": _decimal(reserved),
            "projected_quantity": _decimal(projected),
            "overplan_quantity": _decimal(excess),
            "target_status": "OVERPLAN_REVIEW" if excess > 0 else "SUBMITTED",
            "duplicate_report_ids": duplicate_ids,
            "duplicate_acknowledgement": acknowledgement if duplicate_ids else None,
        }

    async def _transition_replay(
        self,
        session: AsyncSession,
        actor: Principal,
        report_id: UUID,
        event_key: UUID,
        fingerprint: str,
        action: str,
    ) -> WorkReport | None:
        await self._advisory_lock(session, f"work-report-transition:{event_key}")
        history = await session.scalar(
            select(WorkReportStatusHistory).where(WorkReportStatusHistory.event_key == event_key)
        )
        if history is None:
            return None
        if (
            history.work_report_id != report_id
            or history.request_fingerprint != fingerprint
            or history.action != action
        ):
            raise WorkReportConflictError("Idempotency-Key was reused with different content")
        report = await session.get(WorkReport, report_id)
        if report is None:
            raise WorkReportNotFoundError("Work report not found")
        permission = (
            PermissionCode.WORK_REPORT_SUBMIT
            if action == "SUBMIT"
            else PermissionCode.WORK_REPORT_EDIT_DRAFT
        )
        await self._require_report_access(session, actor, report, permission, author_only=True)
        return report

    async def _validate_contractor(
        self,
        session: AsyncSession,
        actor: Principal,
        item: WorkItem,
        contractor_id: UUID | None,
        permission: PermissionCode,
    ) -> None:
        if actor.is_contractor and contractor_id != actor.organization_id:
            raise AccessDeniedError("Contractor organization ceiling denied access")
        context = ResourceContext(
            project_id=item.project_id,
            object_id=item.object_id,
            location_id=item.location_id,
            section_id=item.section_id,
            system_id=item.system_id,
            contractor_organization_id=contractor_id,
        )
        if not self.access.allows(actor, permission, context):
            raise AccessDeniedError("Access denied")
        if contractor_id is not None:
            active = await session.scalar(
                select(Organization.id).where(
                    Organization.id == contractor_id,
                    Organization.archived_at.is_(None),
                )
            )
            if active is None:
                raise WorkReportConflictError("Contractor organization is not active")

    @staticmethod
    def _report_context_value(item: WorkItem, report: WorkReport) -> ResourceContext:
        return ResourceContext(
            project_id=item.project_id,
            object_id=item.object_id,
            location_id=item.location_id,
            section_id=item.section_id,
            system_id=item.system_id,
            contractor_organization_id=report.contractor_organization_id,
        )

    def _validate_date(self, performed_on: date, project: Project) -> None:
        try:
            today = datetime.now(ZoneInfo(project.timezone)).date()
        except ZoneInfoNotFoundError as error:
            raise WorkReportConflictError("Project timezone is invalid") from error
        age = (today - performed_on).days
        if age < 0:
            raise ValueError("Future execution date is forbidden")
        if age > self.settings.work_report_backdate_days:
            raise ValueError("Execution date exceeds configured backdating limit")

    @staticmethod
    def _validate_quantity(quantity: Decimal, unit: Unit) -> None:
        quantum = Decimal(1).scaleb(-unit.quantity_scale)
        if quantity.quantize(quantum) != quantity:
            raise ValueError("Quantity exceeds unit precision")

    @staticmethod
    def _require_current(allocation: WorkItemAllocation, item: WorkItem) -> None:
        if (
            item.status != "ACTIVE"
            or item.archived_at is not None
            or allocation.superseded_at is not None
            or allocation.valid_from > datetime.now(UTC)
        ):
            raise WorkReportConflictError("WorkItem allocation is not currently effective")

    @staticmethod
    def _require_owned_draft(actor: Principal, report: WorkReport) -> None:
        if report.author_id != actor.user_id:
            raise WorkReportNotFoundError("Work report not found")
        if report.status != "DRAFT":
            raise WorkReportConflictError("Only an owned DRAFT can be changed")

    @staticmethod
    def _require_lock_version(report: WorkReport, expected: int) -> None:
        if report.lock_version != expected:
            raise WorkReportConflictError("Stale WorkReport lock_version")

    @staticmethod
    async def _advisory_lock(session: AsyncSession, key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )

    @staticmethod
    def _audit(
        session: AsyncSession,
        actor: Principal,
        report: WorkReport,
        item: WorkItem,
        action: str,
        details: dict[str, object] | None = None,
    ) -> None:
        AuditService.record(
            session,
            action=action,
            entity_type="WORK_REPORT",
            entity_id=report.id,
            actor_user_id=actor.user_id,
            project_id=item.project_id,
            details={
                "work_item_id": str(item.id),
                "allocation_id": str(report.allocation_id),
                "source": report.source,
                "import_batch_id": str(report.import_batch_id) if report.import_batch_id else None,
                **(details or {}),
            },
        )

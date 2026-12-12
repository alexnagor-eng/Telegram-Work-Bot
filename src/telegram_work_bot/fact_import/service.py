"""Durable preview and atomic import through the shared WorkReport lifecycle."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import cast
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.approvals.service import ApprovalService
from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.db.models import FactImportBatch, WorkItem, WorkItemAllocation, WorkReport
from telegram_work_bot.fact_import.workbook import (
    VERSION,
    ParsedWorkbook,
    generate_template,
    parse_workbook,
)
from telegram_work_bot.security.access import Principal
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.work_reports.schemas import (
    CreateDraftCommand,
    EligibleWorkItemsQuery,
    SubmitCommand,
)
from telegram_work_bot.work_reports.service import WorkReportService

REFERENCE_FIELDS = (
    "object_name",
    "location_name",
    "section_name",
    "system_name",
    "registry_code",
    "name",
)
VALUE_FIELDS = ("performed_on", "quantity", "crew_size", "labor_hours", "crew_name", "comment")


@dataclass
class ValidationResult:
    workbook: ParsedWorkbook
    commands: list[dict[str, object]]
    summary: dict[str, object]

    @property
    def valid(self) -> bool:
        return (
            bool(self.workbook.rows)
            and not self.workbook.errors
            and not any(row.errors for row in self.workbook.rows)
        )


class FactImportService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.reports = WorkReportService(self.settings)

    async def references(self, session: AsyncSession, actor: Principal) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        while True:
            page = await self.reports.list_eligible_work_items(
                session, actor, EligibleWorkItemsQuery(limit=200, offset=len(rows))
            )
            rows.extend(page)
            if len(rows) > self.settings.fact_import_max_references:
                raise ValueError(
                    "Слишком много доступных позиций для шаблона. Уточните область доступа."
                )
            if len(page) < 200:
                return rows

    async def template(self, session: AsyncSession, actor: Principal) -> bytes:
        return await asyncio.to_thread(
            generate_template,
            await self.references(session, actor),
            max_rows=self.settings.fact_import_max_rows,
        )

    async def validate(
        self,
        session: AsyncSession,
        actor: Principal,
        data: bytes,
        filename: str,
    ) -> ValidationResult:
        parsed = await asyncio.to_thread(
            parse_workbook,
            data,
            filename,
            max_bytes=self.settings.fact_import_max_bytes,
            max_rows=self.settings.fact_import_max_rows,
        )
        refs = await self.references(session, actor)
        index: dict[tuple[str, ...], list[dict[str, object]]] = {}
        for ref in refs:
            index.setdefault(tuple(str(ref[key]).strip() for key in REFERENCE_FIELDS), []).append(
                ref
            )
        commands: list[dict[str, object]] = []
        seen: set[tuple[str, ...]] = set()
        totals: dict[str, Decimal] = {}
        item_increments: dict[UUID, Decimal] = {}
        dates: list[str] = []
        objects: set[str] = set()
        workers, hours = 0, Decimal(0)
        for row in parsed.rows:
            matches = index.get(
                tuple(str(row.values.get(key) or "").strip() for key in REFERENCE_FIELDS), []
            )
            if row.values.get("allocation_id"):
                matches = [
                    ref for ref in matches if ref["allocation_id"] == row.values["allocation_id"]
                ]
            if len(matches) != 1:
                row.errors.append(
                    "Комбинация объекта, локации, раздела, системы и работы недоступна "
                    "или неоднозначна. Скопируйте строку справочника."
                )
                continue
            ref = matches[0]
            try:
                command = CreateDraftCommand.model_validate(
                    {
                        **{key: row.values.get(key) for key in VALUE_FIELDS},
                        "allocation_id": ref["allocation_id"],
                        "contractor_organization_id": ref["contractor_organization_id"],
                    }
                )
            except ValidationError as error:
                row.errors.extend(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                    for e in error.errors(include_input=False)
                )
                continue
            if row.errors:
                continue
            signature = (
                str(command.allocation_id),
                command.performed_on.isoformat(),
                str(command.quantity.normalize()),
                str(command.contractor_organization_id),
            )
            if signature in seen:
                row.errors.append(
                    "Повтор факта в файле. Удалите дубль или используйте ручной ввод."
                )
                continue
            seen.add(signature)
            try:
                controls = await self.reports.validate_import_draft(session, actor, command)
                item_id = UUID(str(controls["work_item_id"]))
                item = await session.get(WorkItem, item_id)
                assert item is not None
                increment = item_increments.get(item_id, Decimal(0))
                overplan = Decimal(str(controls["projected_quantity"])) + increment > Decimal(
                    str(controls["effective_plan"])
                )
                await ApprovalService(self.reports).validate_report_route(
                    session, item, "OVERPLAN" if overplan else "NORMAL"
                )
                item_increments[item_id] = increment + command.quantity
            except (
                ValueError,
                PermissionError,
                LookupError,
                RuntimeError,
                InvalidOperation,
            ) as error:
                row.errors.append(self._row_error(error))
                continue
            commands.append(
                {"row_number": row.row_number, "command": command.model_dump(mode="json")}
            )
            unit = str(controls["unit_symbol"])
            totals[unit] = totals.get(unit, Decimal(0)) + command.quantity
            dates.append(command.performed_on.isoformat())
            objects.add(str(ref["object_name"]))
            workers += command.crew_size or 0
            hours += command.labor_hours or Decimal(0)
        if not parsed.rows and not parsed.errors:
            parsed.errors.append("Лист «Факты» не содержит заполненных строк.")
        summary: dict[str, object] = {
            "total_rows": len(parsed.rows),
            "valid_rows": len(commands),
            "invalid_rows": sum(bool(row.errors) for row in parsed.rows),
            "objects": sorted(objects),
            "date_from": min(dates) if dates else None,
            "date_to": max(dates) if dates else None,
            "quantity_by_unit": {unit: str(value) for unit, value in sorted(totals.items())},
            "workers_sum": workers,
            "labor_hours": str(hours),
        }
        return ValidationResult(parsed, commands, summary)

    @staticmethod
    def _row_error(error: Exception) -> str:
        if isinstance(error, PermissionError | LookupError):
            return "Работа или подрядчик недоступны. Скачайте актуальный шаблон."
        messages = {
            "Future execution date is forbidden": "Дата выполнения не может быть будущей.",
            "Execution date exceeds configured backdating limit": (
                "Дата выходит за допустимый период ввода."
            ),
            "Quantity exceeds unit precision": "Количество превышает точность единицы измерения.",
            "ROUTE_CONFIGURATION_REQUIRED": (
                "Маршрут согласования отсутствует. Обратитесь к администратору."
            ),
            "INVALID_ROUTE_CONFIGURATION": (
                "Маршрут согласования некорректен. Обратитесь к администратору."
            ),
        }
        value = str(error)
        if value in messages:
            return messages[value]
        if value.startswith(("Для работы обязательно фото", "Возможный дубль")):
            return value
        return "Контекст работы изменился или данные недопустимы. Скачайте актуальный шаблон."

    async def prepare(
        self,
        session: AsyncSession,
        actor: Principal,
        data: bytes,
        filename: str,
        chat_id: int,
    ) -> tuple[FactImportBatch | None, ValidationResult | None]:
        # Parse even a replay so declared extension, size and archive restrictions always apply.
        await asyncio.to_thread(
            parse_workbook,
            data,
            filename,
            max_bytes=self.settings.fact_import_max_bytes,
            max_rows=self.settings.fact_import_max_rows,
        )
        digest = hashlib.sha256(data).hexdigest()
        await self.reports._advisory_lock(session, f"fact-upload:{actor.user_id}:{digest}")
        actor = await self.reports._fresh_principal(session, actor)
        batch = await session.scalar(
            select(FactImportBatch)
            .where(
                FactImportBatch.author_id == actor.user_id, FactImportBatch.file_sha256 == digest
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if batch is not None and batch.status == "IMPORTED":
            await self._require_reports_visible(session, actor, batch)
            return batch, None
        result = await self.validate(session, actor, data, filename)
        if not result.valid:
            if batch is not None:
                batch.status, batch.failure_code, batch.message_id = (
                    "FAILED",
                    "VALIDATION_FAILED",
                    None,
                )
            AuditService.record(
                session,
                action="FACT_IMPORT_VALIDATION_FAILED",
                entity_type="FACT_IMPORT_BATCH",
                actor_user_id=actor.user_id,
                details={"file_sha256": digest, "rows": len(result.workbook.rows)},
            )
            return None, result
        if batch is None:
            batch = FactImportBatch(
                author_id=actor.user_id,
                file_sha256=digest,
                file_content=data,
                original_filename=filename,
                template_version=VERSION,
                chat_id=chat_id,
            )
            session.add(batch)
        batch.status, batch.commands, batch.summary = "VALIDATED", result.commands, result.summary
        batch.row_count = len(result.commands)
        batch.chat_id, batch.confirmation_nonce, batch.message_id = chat_id, uuid4(), None
        batch.failure_code = None
        await session.flush()
        self._audit(session, actor, batch, "FACT_IMPORT_VALIDATED")
        return batch, result

    async def _batch(
        self,
        session: AsyncSession,
        actor: Principal,
        batch_id: UUID,
    ) -> FactImportBatch:
        await self.reports._fresh_principal(session, actor)
        batch = await session.scalar(
            select(FactImportBatch)
            .where(FactImportBatch.id == batch_id, FactImportBatch.author_id == actor.user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if batch is None:
            raise LookupError("Import unavailable")
        return batch

    async def bind_message(
        self,
        session: AsyncSession,
        actor: Principal,
        batch_id: UUID,
        nonce: UUID,
        chat_id: int,
        message_id: int,
    ) -> None:
        batch = await self._batch(session, actor, batch_id)
        if (
            batch.status != "VALIDATED"
            or batch.confirmation_nonce != nonce
            or batch.chat_id != chat_id
        ):
            raise ValueError("Stale import")
        batch.message_id = message_id

    @staticmethod
    def _require_confirmation(
        batch: FactImportBatch, nonce: UUID, chat_id: int, message_id: int
    ) -> None:
        if (
            batch.confirmation_nonce != nonce
            or batch.chat_id != chat_id
            or batch.message_id != message_id
        ):
            raise ValueError("Stale import confirmation")

    async def cancel(
        self,
        session: AsyncSession,
        actor: Principal,
        batch_id: UUID,
        nonce: UUID,
        chat_id: int,
        message_id: int,
    ) -> None:
        batch = await self._batch(session, actor, batch_id)
        self._require_confirmation(batch, nonce, chat_id, message_id)
        if batch.status == "IMPORTED":
            raise ValueError("Completed import cannot be cancelled")
        if batch.status == "VALIDATED":
            batch.status = "CANCELLED"
            self._audit(session, actor, batch, "FACT_IMPORT_CANCELLED")

    async def confirm(
        self,
        session: AsyncSession,
        actor: Principal,
        batch_id: UUID,
        nonce: UUID,
        chat_id: int,
        message_id: int,
    ) -> tuple[FactImportBatch, bool]:
        batch = await self._batch(session, actor, batch_id)
        self._require_confirmation(batch, nonce, chat_id, message_id)
        if batch.status == "IMPORTED":
            await self._require_reports_visible(session, actor, batch)
            return batch, True
        if batch.status != "VALIDATED":
            raise ValueError("Import must be validated again")
        try:
            async with session.begin_nested():
                if (
                    hashlib.sha256(batch.file_content).hexdigest() != batch.file_sha256
                    or batch.template_version != VERSION
                ):
                    raise ValueError("Stored import identity mismatch")
                # Lock all allocations before any WorkItem, matching normal submit/reconciliation.
                ids = [
                    CreateDraftCommand.model_validate(row["command"]).allocation_id
                    for row in batch.commands
                ]
                await self.reports.lock_creation_contexts(session, ids)
                item_ids = set(
                    await session.scalars(
                        select(WorkItemAllocation.work_item_id).where(
                            WorkItemAllocation.id.in_(ids)
                        )
                    )
                )
                await ApprovalService(self.reports).lock_report_templates(session, item_ids)
                result = await self.validate(
                    session, actor, batch.file_content, batch.original_filename
                )
                if not result.valid or result.commands != batch.commands:
                    raise ValueError("Import context changed; upload again")
                for row in batch.commands:
                    number = cast(int, row["row_number"])
                    command = CreateDraftCommand.model_validate(row["command"])
                    report, _ = await self.reports.create_draft(
                        session,
                        actor,
                        command,
                        uuid5(batch.id, f"create:{number}"),
                        source="EXCEL",
                        import_batch_id=batch.id,
                        import_row_number=number,
                    )
                    await self.reports.submit(
                        session,
                        actor,
                        report.id,
                        SubmitCommand(expected_lock_version=report.lock_version, confirm=True),
                        uuid5(batch.id, f"submit:{number}"),
                    )
                batch.status, batch.imported_at = "IMPORTED", datetime.now(UTC)
                batch.failure_code = None
                self._audit(session, actor, batch, "FACT_IMPORT_IMPORTED")
                await session.flush()
        except (ValueError, PermissionError, LookupError, RuntimeError, DBAPIError):
            # The savepoint rolls every report/route/history back. The caller commits this outcome.
            await session.refresh(batch)
            batch.status, batch.failure_code = "FAILED", "IMPORT_REVALIDATION_OR_WRITE_FAILED"
            self._audit(session, actor, batch, "FACT_IMPORT_FAILED")
            await session.flush()
            return batch, False
        return batch, False

    async def _require_reports_visible(
        self, session: AsyncSession, actor: Principal, batch: FactImportBatch
    ) -> None:
        ids = list(
            await session.scalars(
                select(WorkReport.id).where(WorkReport.import_batch_id == batch.id)
            )
        )
        for report_id in ids:
            await self.reports.get_report(session, actor, report_id)

    @staticmethod
    def _audit(
        session: AsyncSession, actor: Principal, batch: FactImportBatch, action: str
    ) -> None:
        AuditService.record(
            session,
            action=action,
            entity_type="FACT_IMPORT_BATCH",
            entity_id=batch.id,
            actor_user_id=actor.user_id,
            details={
                "source": "EXCEL",
                "file_sha256": batch.file_sha256,
                "template_version": batch.template_version,
                "row_count": batch.row_count,
            },
        )

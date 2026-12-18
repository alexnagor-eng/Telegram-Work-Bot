# ruff: noqa: RUF001 — embedded assets or Russian operator wording.
"""Materials Web projections, safe exports and an explicit per-row bulk adapter."""

from datetime import date
from io import BytesIO
from typing import Annotated, Any, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import Field, TypeAdapter
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from telegram_work_bot.api.ocr import checked, json_input
from telegram_work_bot.api.production import IdempotencyKey
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.db.models import (
    MaterialSlice,
    MaterialsTelegramAction,
    MaterialsTelegramEvidence,
)
from telegram_work_bot.materials.access import MaterialPermission, MaterialScope
from telegram_work_bot.materials.allocation import (
    Allocate,
    AllocationConflictError,
    MaterialAllocation,
)
from telegram_work_bot.materials.inspection_schemas import Action, Profile
from telegram_work_bot.materials.journal_schemas import CreateEntry, ReviewEntry, ReviseEntry
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.materials.planning_schemas import (
    Input,
    OrderInput,
    ShipmentChange,
    ShipmentInput,
)
from telegram_work_bot.materials.receipt_schemas import (
    ApprovalInput,
    ConfirmInput,
    ConversionInput,
    DraftInput,
    ReallocationInput,
    RevisionInput,
)
from telegram_work_bot.materials.telegram_actions import LinkEvidence, link_evidence
from telegram_work_bot.materials.warehouse import Warehouse
from telegram_work_bot.materials.warehouse_schemas import LotClassification, WarehouseAction
from telegram_work_bot.materials.web_handover import HandoverInput, change, history
from telegram_work_bot.materials.web_receipts import receipt_export
from telegram_work_bot.materials.web_register import (
    available_scopes,
    dashboard_counts,
    principal_for,
    register,
    supply_totals,
)
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession

Kind = Literal[
    "deliveries",
    "supply",
    "receipts",
    "stock",
    "balances",
    "inspection",
    "custody",
    "documents",
    "evidence",
    "bindings",
    "notices",
]

METRICS = (
    ("Поставки", "deliveries", ""),
    ("Прибыли", "deliveries", "arrived"),
    ("Просрочены", "deliveries", "overdue"),
    ("Строки с остатком", "supply", "outstanding"),
    ("Проблемы готовности", "deliveries", "ready"),
    ("Нет разрешения", "deliveries", "permit"),
    ("Нет доверенности", "deliveries", "authorization"),
    ("Нет ответственного", "deliveries", "missing_personnel"),
    ("Не хватает документов", "receipts", "missing"),
    ("Ожидают контроля", "stock", "PENDING"),
    ("Карантин", "stock", "HOLD"),
    ("Отклонены", "stock", "REJECTED"),
    ("Доступны к монтажной выдаче", "stock", "eligible"),
    ("Ожидают подтверждения выдачи", "custody", "pending_ack"),
    ("Открытые споры", "custody", "open_dispute"),
    ("Очередь OCR", "documents", "PENDING"),
    ("Обрабатываются", "documents", "PROCESSING"),
    ("Требуют сверки", "documents", "REVIEW_REQUIRED"),
)


def bindings(
    project_id: UUID,
    object_id: UUID,
    location_id: UUID | None = None,
    section_id: UUID | None = None,
    system_id: UUID | None = None,
    contractor_id: UUID | None = None,
) -> MaterialScope:
    return MaterialScope(project_id, object_id, location_id, section_id, system_id, contractor_id)


Scope = Annotated[MaterialScope, Depends(bindings)]


class BulkItem(Input):
    source: UUID
    key: UUID
    allocation: ReallocationInput


class Bulk(Input):
    rows: list[BulkItem] = Field(min_length=1, max_length=20)


class Relink(LinkEvidence):
    stamp: str = Field(max_length=96)


FORMS: dict[str, Any] = {
    "classification": LotClassification,
    "order": OrderInput,
    "shipment": ShipmentInput,
    "schedule": ShipmentChange,
    "logistics": ShipmentChange,
    "evaluate": ShipmentChange,
    "cancel": ShipmentChange,
    "arrival": ShipmentChange,
    "receive": DraftInput,
    "revise": RevisionInput,
    "receiptApprove": ApprovalInput,
    "confirm": ConfirmInput,
    "conversion": ConversionInput,
    "inspectionProfile": Profile,
    "inspection": Action,
    "journal": CreateEntry,
    "journalReview": ReviseEntry | ReviewEntry,
    "warehouse": WarehouseAction,
    "ocrDraft": DraftInput,
    "relink": Relink,
}


def workbook(rows: list[dict[str, object]]) -> bytes:
    stream = BytesIO()
    book = Workbook(write_only=True)
    sheet: Worksheet = book.create_sheet("Реестр")
    columns = list(rows[0]) if rows else []

    def append(values: list[object]) -> None:
        cells = [
            WriteOnlyCell(sheet, value=str(value) if value is not None else "") for value in values
        ]
        for cell in cells:
            cell.data_type = "s"
        sheet.append(cells)

    append(list(columns) if columns else ["Нет записей"])
    for row in rows:
        append([row.get(column) for column in columns])
    book.save(stream)
    book.close()
    return stream.getvalue()


def build_materials_web_router() -> APIRouter:
    router = APIRouter(prefix="/api/materials/web", tags=["materials-web"])

    @router.get("/forms/{operation}")
    async def form(operation: str, identity: CurrentIdentity) -> dict[str, object]:
        schema = FORMS.get(operation)
        if schema is None:
            raise HTTPException(404, "Unknown form")
        adapter: TypeAdapter[object] = TypeAdapter(schema)
        return adapter.json_schema()

    @router.get("/scopes")
    async def scopes(identity: CurrentIdentity, session: DbSession) -> list[dict[str, object]]:
        return await available_scopes(session, identity.principal)

    @router.get("/dashboard")
    async def dashboard(
        identity: CurrentIdentity, session: DbSession, scope: Scope
    ) -> dict[str, object]:
        counts = await checked(
            dashboard_counts(session, identity.principal.user_id, scope, METRICS)
        )
        cards = [
            {"label": label, "register": kind, "status": status, "count": counts[(kind, status)]}
            for label, kind, status in METRICS
            if (kind, status) in counts
        ]
        if not cards:
            raise HTTPException(403, "Access denied")
        try:
            units = await supply_totals(session, identity.principal.user_id, scope)
        except AccessDeniedError:
            units = []
        return {"cards": cards, "units": units}

    @router.get("/registers/{kind}")
    async def rows(
        kind: Kind,
        identity: CurrentIdentity,
        session: DbSession,
        scope: Scope,
        search: str = Query("", max_length=100),
        status: str | None = Query(None, max_length=32),
        offset: int = Query(0, ge=0, le=10000),
        limit: int = Query(25, ge=1, le=100),
        start: date | None = None,
        days: int = Query(7, ge=1, le=7),
        descending: bool = True,
    ) -> dict[str, object]:
        return await checked(
            register(
                session,
                identity.principal.user_id,
                scope,
                kind,
                search=search,
                status=status,
                offset=offset,
                limit=limit,
                start=start,
                days=days,
                descending=descending,
            )
        )

    @router.get("/registers/{kind}/xlsx")
    async def export(
        kind: Kind,
        identity: CurrentIdentity,
        session: DbSession,
        scope: Scope,
        search: str = Query("", max_length=100),
        status: str | None = Query(None, max_length=32),
        start: date | None = None,
        days: int = Query(7, ge=1, le=7),
    ) -> Response:
        if kind == "receipts":
            try:
                content = await receipt_export(
                    session, identity.principal.user_id, scope, search=search, status=status
                )
            except AccessDeniedError as error:
                raise HTTPException(403, "Access denied") from error
            except ValueError as error:
                raise HTTPException(
                    422, "Receipt export unavailable for the selected filter"
                ) from error
            return Response(
                content,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="receipts.xlsx"'},
            )
        for permission in (MaterialPermission.VIEW, MaterialPermission.EXPORT):
            await checked(principal_for(session, identity.principal.user_id, scope, permission))
        result = await checked(
            register(
                session,
                identity.principal.user_id,
                scope,
                kind,
                search=search,
                status=status,
                start=start,
                days=days,
                limit=250,
            )
        )
        if result["has_more"]:
            raise HTTPException(422, "Narrow the export filter")
        items = result["items"]
        assert isinstance(items, list)
        return Response(
            await run_in_threadpool(workbook, items),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="materials.xlsx"'},
        )

    @router.post("/allocate")
    async def bulk(
        request: Request, actor: CsrfIdentity, session: DbSession, scope: Scope
    ) -> dict[str, object]:
        body = await json_input(request, Bulk)
        if len({item.key for item in body.rows}) != len(body.rows):
            raise HTTPException(422, "Duplicate command keys")
        await session.commit()
        results = []
        for item in body.rows:
            try:
                async with session_scope() as line_session:
                    source = await line_session.get(MaterialSlice, item.source)
                    if source is None or not scope.contains(Warehouse.scope(source)):
                        raise AccessDeniedError("Access denied")
                    value = item.allocation
                    identifier = await MaterialAllocation().allocate(
                        line_session,
                        actor.principal.user_id,
                        Allocate(
                            item.source,
                            item.key,
                            value.quantity,
                            value.contractor_id,
                            value.destination_id,
                            value.section_id,
                            value.system_id,
                        ),
                    )
                results.append({"key": item.key, "status": "accepted", "id": identifier})
            except AccessDeniedError:
                results.append({"key": item.key, "status": "denied"})
            except (AllocationConflictError, IntegrityError):
                results.append({"key": item.key, "status": "conflict"})
            except ValueError:
                results.append({"key": item.key, "status": "invalid"})
        return {"atomicity": "per_item", "results": results}

    @router.get("/evidence/{target}/history")
    async def evidence_history(
        target: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        scope: Scope,
        offset: int = Query(0, ge=0, le=10000),
    ) -> list[dict[str, object]]:
        await checked(
            MaterialOcr().authorize(
                session, identity.principal.user_id, scope, MaterialPermission.CHAT_MANAGE
            )
        )
        if scope != MaterialScope(scope.project_id, scope.object_id):
            raise HTTPException(403, "Access denied")
        source = await session.get(MaterialsTelegramEvidence, target)
        if (
            source is None
            or source.project_id != scope.project_id
            or source.object_id != scope.object_id
            or source.source.get("staged") is not True
        ):
            raise HTTPException(403, "Access denied")
        actions = await session.scalars(
            select(MaterialsTelegramAction)
            .where(
                MaterialsTelegramAction.project_id == scope.project_id,
                MaterialsTelegramAction.object_id == scope.object_id,
                MaterialsTelegramAction.target_id == target,
                MaterialsTelegramAction.operation == "link_evidence",
                MaterialsTelegramAction.executed_at.is_not(None),
            )
            .order_by(MaterialsTelegramAction.executed_at.desc(), MaterialsTelegramAction.id.desc())
            .offset(offset)
            .limit(100)
        )
        return [
            {
                "actor_id": action.actor_id,
                "linked_at": action.executed_at,
                "shipment_id": action.payload.get("shipment_id"),
                "reason": action.payload.get("reason"),
                "channel": "web" if action.chat_id == 0 else "telegram",
            }
            for action in actions
        ]

    @router.post("/evidence/{target}/link")
    async def relink(
        target: UUID,
        request: Request,
        actor: CsrfIdentity,
        session: DbSession,
        scope: Scope,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        if scope != MaterialScope(scope.project_id, scope.object_id):
            raise HTTPException(403, "Access denied")
        body = await json_input(request, Relink)
        user = actor.principal.user_id
        effective = uuid5(key, f"materials-web-link:{user}")
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"materials-web-link:{effective}"},
        )
        source = await session.get(MaterialsTelegramEvidence, target)
        if source is None or (source.project_id, source.object_id) != (
            scope.project_id,
            scope.object_id,
        ):
            raise HTTPException(403, "Access denied")
        previous = await session.get(MaterialsTelegramAction, effective)
        payload = body.model_dump(mode="json", exclude={"stamp"})
        from telegram_work_bot.materials.telegram_actions import current_stamp

        if previous is not None:
            current = await current_stamp(session, "link_evidence", target)
            try:
                eligible = await link_evidence(session, user, scope, target, body, current)
            except AccessDeniedError as error:
                raise HTTPException(403, "Access denied") from error
            except ValueError as error:
                raise HTTPException(409, "Stale evidence link") from error
            if (
                previous.target_id != target
                or previous.payload != payload
                or previous.actor_id != user
                or previous.operation != "link_evidence"
                or previous.version_stamp != body.stamp
            ):
                raise HTTPException(409, "Command conflict")
            if current != str(previous.id):
                raise HTTPException(409, "Stale evidence link")
            return eligible

        try:
            result = await link_evidence(session, user, scope, target, body, body.stamp)
        except AccessDeniedError as error:
            raise HTTPException(403, "Access denied") from error
        except ValueError as error:
            raise HTTPException(409, "Stale evidence link") from error
        timestamp = await session.scalar(func.clock_timestamp())
        if await current_stamp(session, "link_evidence", target) != body.stamp:
            raise HTTPException(409, "Stale evidence link")
        session.add(
            MaterialsTelegramAction(
                id=effective,
                project_id=scope.project_id,
                object_id=scope.object_id,
                actor_id=user,
                chat_id=0,
                message_id=effective.int & (2**63 - 1),
                operation="link_evidence",
                target_id=target,
                payload=payload,
                version_stamp=body.stamp,
                expires_at=timestamp,
                executed_at=timestamp,
                consumed=True,
            )
        )
        await session.flush()
        return result

    @router.get("/documents/{identifier}/handovers")
    async def handovers(
        identifier: UUID,
        identity: CurrentIdentity,
        session: DbSession,
        after: int = Query(0, ge=0),
        recent: bool = False,
    ) -> list[dict[str, object]]:
        return await checked(
            history(session, identity.principal.user_id, identifier, after, recent=recent)
        )

    @router.post("/documents/{identifier}/handovers")
    async def handover(
        identifier: UUID,
        request: Request,
        actor: CsrfIdentity,
        session: DbSession,
        key: IdempotencyKey,
    ) -> dict[str, object]:
        command = await json_input(request, HandoverInput)
        return await checked(change(session, actor.principal.user_id, identifier, key, command))

    @router.get("/documents/{identifier}/preview")
    async def preview(identifier: UUID, identity: CurrentIdentity, session: DbSession) -> Response:
        fmt, data = await checked(
            MaterialOcr().download(session, identity.principal.user_id, identifier)
        )
        media = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}.get(fmt)
        if media is None:
            raise HTTPException(422, "Document preview unavailable")
        return Response(
            data,
            media_type=media,
            headers={
                "Content-Disposition": "inline",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router

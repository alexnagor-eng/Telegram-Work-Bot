"""Materials intents on the existing notification outbox."""
# ruff: noqa: RUF001 — Russian operator wording.

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import and_, exists, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.database import get_engine
from telegram_work_bot.db.models import (
    MaterialsChat,
    MaterialShipment,
    MaterialSlice,
    MaterialsTelegramAction,
    MaterialsTelegramEvidence,
    Notification,
    OcrDocument,
    User,
    WarehouseRecord,
)
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.materials.planning import DeliveryPlanning
from telegram_work_bot.materials.telegram_actions import stored_scope
from telegram_work_bot.materials.telegram_evidence import binding_key
from telegram_work_bot.materials.warehouse import Warehouse
from telegram_work_bot.security.access import AccessDeniedError

NOTICES = {
    "MATERIALS_PLANNED": "Поставка запланирована.",
    "MATERIALS_SCHEDULE": "Обновлён график поставки.",
    "MATERIALS_LOGISTICS": "Проверьте ограничения и готовность поставки.",
    "MATERIALS_ARRIVAL": "Поставка прибыла.",
    "MATERIALS_DISCREPANCY": "Проверьте расхождение поставки.",
    "MATERIALS_MISSING": "Отмечено отсутствие документов поставки.",
    "MATERIALS_INSPECTION": "Требуется внимание к результату входного контроля.",
    "MATERIALS_CUSTODY": "Выдача ожидает подтверждения.",
    "MATERIALS_DISPUTE": "Зарегистрировано разногласие по складской операции.",
    "MATERIALS_OCR_REVIEW": "Распознавание завершено. Документ ожидает проверки.",
    "MATERIALS_OCR_FAILED": "Документ не распознан. Проверьте статус в личном чате.",
    "MATERIALS_OCR_DONE": "Проверка документа завершена.",
}
GROUP = {"MATERIALS_PLANNED", "MATERIALS_SCHEDULE", "MATERIALS_LOGISTICS"}
OCR_EVENTS = {
    "REVIEW_REQUIRED": "MATERIALS_OCR_REVIEW",
    "FAILED": "MATERIALS_OCR_FAILED",
    "COMPLETED": "MATERIALS_OCR_DONE",
}


async def queue(
    session: AsyncSession,
    recipient: UUID,
    scope: MaterialScope,
    event: str,
    source: str,
    target: UUID,
    *,
    binding: MaterialsChat | None = None,
) -> None:
    from telegram_work_bot.notifications.service import NotificationService

    payload: dict[str, object] = {
        "project": str(scope.project_id),
        "object": str(scope.object_id),
        "location": str(scope.location_id) if scope.location_id else None,
        "section": str(scope.section_id) if scope.section_id else None,
        "system": str(scope.system_id) if scope.system_id else None,
        "contractor": str(scope.contractor_organization_id)
        if scope.contractor_organization_id
        else None,
    }
    if binding is not None:
        payload.update(binding=str(binding.id), binding_version=binding.version)
    await NotificationService.enqueue(
        session,
        recipient_user_id=recipient,
        project_id=scope.project_id,
        event_type=event,
        source_event_key=uuid5(
            NAMESPACE_URL, f"materials:{event}:{source}:{binding.id if binding else '-'}"
        ),
        related_entity_type="MATERIALS_TELEGRAM",
        related_entity_id=target,
        payload=payload,
        title="Материалы",
        body=NOTICES[event],
    )


async def after_action(
    session: AsyncSession, row: MaterialsTelegramAction, result: dict[str, object]
) -> None:
    scope = stored_scope(row)
    event = None
    kind = row.payload.get("kind")
    if row.operation == "shipment":
        event = "MATERIALS_PLANNED"
    elif row.operation == "schedule":
        if kind == "schedule":
            event = "MATERIALS_SCHEDULE"
        elif kind == "arrived":
            event = "MATERIALS_ARRIVAL"
        elif kind in {"evaluate", "approve_exception"} and (
            isinstance(state := result.get("readiness"), dict) and state.get("ready") is False
        ):
            event = "MATERIALS_LOGISTICS"
    elif row.operation in {"reserve", "draft_ocr"} and row.payload.get("missing_documents") is True:
        event = "MATERIALS_MISSING"
    elif row.operation == "confirm":
        lines = result.get("lines")
        if isinstance(lines, list) and any(
            isinstance(value, dict) and bool(value.get("discrepancies")) for value in lines
        ):
            event = "MATERIALS_DISCREPANCY"
        elif result.get("missing_documents") is True:
            event = "MATERIALS_MISSING"
    elif row.operation == "inspect" and kind in {"decide", "resolve"}:
        event = "MATERIALS_INSPECTION"
    elif row.operation == "custody" and kind in {"issue", "dispute"}:
        event = "MATERIALS_CUSTODY" if kind == "issue" else "MATERIALS_DISPUTE"
    if event is None:
        return
    target = row.target_id or UUID(str(result.get("shipment_id", result.get("id", row.id))))
    if event == "MATERIALS_CUSTODY":
        recipient = row.payload.get("recipient_id")
        issue_id = result.get("id")
        if isinstance(recipient, str) and issue_id is not None:
            issue = await session.get(WarehouseRecord, UUID(str(issue_id)))
            portion = await session.get(MaterialSlice, issue.subject_id) if issue else None
            if portion:
                await queue(
                    session,
                    UUID(recipient),
                    Warehouse.scope(portion),
                    event,
                    str(row.id),
                    UUID(str(issue_id)),
                )
        return
    await queue(session, row.actor_id, scope, event, str(row.id), target)
    if event not in GROUP or scope != MaterialScope(row.project_id, row.object_id):
        return
    access = MaterialAccess()
    try:
        principal = await access.principal(session, row.actor_id)
        await access.require(session, principal, MaterialPermission.CHAT_MANAGE, scope)
    except AccessDeniedError:
        return
    bindings = (
        await session.scalars(
            select(MaterialsChat)
            .where(
                MaterialsChat.project_id == row.project_id,
                MaterialsChat.object_id == row.object_id,
                MaterialsChat.active.is_(True),
                MaterialsChat.publish.is_(True),
            )
            .order_by(MaterialsChat.id)
            .limit(20)
        )
    ).all()
    for binding in bindings:
        await queue(session, row.actor_id, scope, event, str(row.id), target, binding=binding)


async def enqueue_ocr(session: AsyncSession) -> int:
    joined = tuple(OCR_EVENTS.items())
    # Choose document/recipient pairs with a terminal state that has no intent yet.
    seen = exists(
        select(Notification.id).where(
            Notification.related_entity_id == OcrDocument.id,
            Notification.recipient_user_id == MaterialsTelegramEvidence.actor_id,
            or_(
                *(
                    and_(OcrDocument.status == state, Notification.event_type == event)
                    for state, event in joined
                )
            ),
        )
    ).correlate(OcrDocument, MaterialsTelegramEvidence)
    rows = (
        await session.execute(
            select(OcrDocument, MaterialsTelegramEvidence.actor_id)
            .join(
                MaterialsTelegramEvidence, MaterialsTelegramEvidence.document_id == OcrDocument.id
            )
            .where(
                OcrDocument.status.in_(OCR_EVENTS),
                MaterialsTelegramEvidence.actor_id.is_not(None),
                ~seen,
            )
            .distinct()
            .order_by(OcrDocument.id)
            .limit(50)
        )
    ).all()
    for doc, actor in rows:
        if actor is not None:
            await queue(
                session,
                actor,
                MaterialOcr.scope(doc),
                OCR_EVENTS[doc.status],
                f"{doc.id}:{doc.status}",
                doc.id,
            )
    return len(rows)


def binding_id(notification: Notification) -> UUID | None:
    value = notification.payload.get("binding")
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


@asynccontextmanager
async def publication_lock(identifier: UUID | None) -> AsyncIterator[None]:
    if identifier is None:
        yield
        return
    # Session-level advisory lock spans the bounded send without holding a
    # transaction or row locks. Binding revocation uses the same lock.
    async with get_engine().connect() as connection:
        args = {"key": binding_key(identifier)}
        await connection.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), args)
        await connection.commit()
        try:
            yield
        finally:
            await connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), args
            )
            await connection.commit()


def optional_id(value: object) -> UUID | None:
    return UUID(value) if isinstance(value, str) else None


async def still_awaits_ack(
    session: AsyncSession, notification: Notification, scope: MaterialScope
) -> bool:
    issue = await session.get(WarehouseRecord, notification.related_entity_id)
    if (
        issue is None
        or issue.kind != "issue"
        or issue.payload.get("recipient_id") != str(notification.recipient_user_id)
    ):
        return False
    source = await session.get(MaterialSlice, issue.subject_id)
    return bool(
        source is not None
        and Warehouse.scope(source) == scope
        and not await session.scalar(
            select(
                exists().where(
                    WarehouseRecord.related_id == issue.id, WarehouseRecord.kind == "ack"
                )
            )
        )
    )


async def destination(
    session: AsyncSession, notification: Notification
) -> tuple[int, str, int | None] | None:
    actor = notification.recipient_user_id
    values = notification.payload
    try:
        contractor = values.get("contractor")
        scope = MaterialScope(
            UUID(str(values["project"])),
            UUID(str(values["object"])),
            optional_id(values.get("location")),
            optional_id(values.get("section")),
            optional_id(values.get("system")),
            optional_id(contractor),
        )
        if notification.project_id != scope.project_id or notification.event_type not in NOTICES:
            return None
        shipment = None
        latest: dict[str, object] = {}
        if notification.event_type in GROUP:
            shipment = await session.get(MaterialShipment, notification.related_entity_id)
            if shipment is None or (shipment.project_id, shipment.object_id) != (
                scope.project_id,
                scope.object_id,
            ):
                return None
            # Canonical history locks all involved principals in canonical order.
            view = await DeliveryPlanning().history(session, actor, shipment.id)
            events = view.get("events")
            if isinstance(events, list) and events:
                state = events[-1].get("state")
                if isinstance(state, dict):
                    latest = state
            if latest.get("status") == "cancelled" or (
                notification.event_type == "MATERIALS_LOGISTICS" and view.get("ready") is True
            ):
                return None
        access = MaterialAccess()
        await access.lock_scope(session, scope.project_id, scope.object_id)
        await access.lock_principals(session, actor)
        principal = await access.principal(session, actor)
        if notification.event_type in OCR_EVENTS.values():
            if notification.related_entity_id is None:
                return None
            doc = await MaterialOcr().document(session, actor, notification.related_entity_id)
            if (
                MaterialOcr.scope(doc) != scope
                or OCR_EVENTS.get(doc.status) != notification.event_type
            ):
                return None
        elif notification.event_type == "MATERIALS_CUSTODY":
            if not await still_awaits_ack(session, notification, scope):
                return None
            await access.require(
                session, principal, MaterialPermission.TRANSFER_ACKNOWLEDGE, scope, historical=True
            )
        else:
            await access.require(session, principal, MaterialPermission.VIEW, scope)
        identifier = binding_id(notification)
        body = NOTICES[notification.event_type]
        if "binding" not in values:
            user = await session.get(User, actor)
            if user and user.telegram_id:
                if notification.event_type in OCR_EVENTS.values():
                    body += f"\nСтатус: /mat_read ocr_status {notification.related_entity_id}"
                return user.telegram_id, body, None
            return None
        if identifier is None or notification.event_type not in GROUP or principal.is_contractor:
            return None
        await access.require(session, principal, MaterialPermission.CHAT_MANAGE, scope)
        chat = await session.get(MaterialsChat, identifier)
        if (
            chat
            and chat.active
            and chat.publish
            and chat.version == values.get("binding_version")
            and (chat.project_id, chat.object_id) == (scope.project_id, scope.object_id)
        ):
            if shipment is None:
                return None
            if notification.event_type == "MATERIALS_SCHEDULE":
                start, end = latest.get("start"), latest.get("end")
                if isinstance(start, str) and isinstance(end, str):
                    left, right = datetime.fromisoformat(start), datetime.fromisoformat(end)
                    if left.tzinfo is not None and right.tzinfo is not None:
                        body += f" Окно: {left:%d.%m %H:%M %z} — {right:%d.%m %H:%M %z}."
            return chat.chat_id, f"Поставка {str(shipment.id)[:8]}. {body}", chat.thread_id
    except (AccessDeniedError, ValueError, KeyError):
        return None
    return None


async def throttle(session: AsyncSession, notification: Notification) -> datetime | None:
    identifier = binding_id(notification)
    if identifier is None:
        return None
    chat = await session.get(MaterialsChat, identifier)
    if chat is None:
        return None
    latest = await session.scalar(
        select(Notification.payload["group_attempt_at"].as_string())
        .where(
            Notification.payload["binding"].as_string() == str(identifier),
            Notification.payload["group_attempt_at"].as_string().is_not(None),
        )
        .order_by(Notification.payload["group_attempt_at"].as_string().desc())
        .limit(1)
    )
    now = datetime.now(UTC)
    if latest:
        allowed = datetime.fromisoformat(latest) + timedelta(seconds=chat.minimum_interval)
        if allowed > now:
            return allowed
    notification.payload = notification.payload | {"group_attempt_at": now.isoformat()}
    return None


async def link_card(session: AsyncSession, notification: Notification, message_id: int) -> None:
    identifier = binding_id(notification)
    if identifier is None or notification.related_entity_id is None:
        return
    chat = await session.get(MaterialsChat, identifier)
    if chat is None:
        return
    await session.execute(
        insert(MaterialsTelegramEvidence)
        .values(
            project_id=chat.project_id,
            object_id=chat.object_id,
            binding_id=identifier,
            shipment_id=notification.related_entity_id,
            chat_id=chat.chat_id,
            message_id=message_id,
            source={
                "published": True,
                "binding_version": chat.version,
                "thread_id": chat.thread_id,
            },
        )
        .on_conflict_do_nothing(index_elements=["chat_id", "message_id"])
    )

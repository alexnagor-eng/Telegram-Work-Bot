"""Telegram source attribution with no physical posting path."""

from __future__ import annotations

from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import MaterialsChat, MaterialsTelegramEvidence
from telegram_work_bot.materials.access import MaterialPermission, MaterialScope
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.security.access import AccessDeniedError


def binding_key(binding: UUID) -> str:
    return f"materials-chat:{binding}"


async def stage(
    session: AsyncSession,
    chat_id: int,
    message_id: int,
    source: dict[str, object],
    reply_id: int | None,
) -> bool:
    chat = await session.scalar(
        select(MaterialsChat).where(
            MaterialsChat.chat_id == chat_id,
            MaterialsChat.active.is_(True),
            MaterialsChat.stage.is_(True),
        )
    )
    if chat is None:
        return False
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": binding_key(chat.id)},
    )
    await session.refresh(chat)
    if (
        not chat.active
        or not chat.stage
        or (chat.thread_id is not None and chat.thread_id != source.get("thread_id"))
    ):
        return False
    shipment = None
    if reply_id is not None:
        parent = await session.scalar(
            select(MaterialsTelegramEvidence).where(
                MaterialsTelegramEvidence.binding_id == chat.id,
                MaterialsTelegramEvidence.chat_id == chat_id,
                MaterialsTelegramEvidence.message_id == reply_id,
            )
        )
        if (
            parent
            and parent.source.get("published") is True
            and parent.source.get("binding_version") == chat.version
            and parent.source.get("thread_id") == source.get("thread_id")
        ):
            shipment = parent.shipment_id
    await session.execute(
        insert(MaterialsTelegramEvidence)
        .values(
            project_id=chat.project_id,
            object_id=chat.object_id,
            binding_id=chat.id,
            chat_id=chat_id,
            message_id=message_id,
            shipment_id=shipment,
            source=source | {"binding_version": chat.version, "reply_to": reply_id, "staged": True},
        )
        .on_conflict_do_nothing(index_elements=["chat_id", "message_id"])
    )
    return True


async def private_replay(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    chat: int,
    message: int,
) -> dict[str, object] | None:
    if scope.location_id or scope.section_id or scope.system_id:
        raise AccessDeniedError("OCR requires a separately approved object or contractor grant")
    service = MaterialOcr()
    await service.authorize(session, actor, scope, MaterialPermission.DOCUMENT_UPLOAD)
    existing = await session.scalar(
        select(MaterialsTelegramEvidence).where(
            MaterialsTelegramEvidence.chat_id == chat,
            MaterialsTelegramEvidence.message_id == message,
        )
    )
    if existing is None:
        return None
    if existing.actor_id != actor or (existing.project_id, existing.object_id) != (
        scope.project_id,
        scope.object_id,
    ):
        raise AccessDeniedError("Access denied")
    if existing.document_id is None:
        raise AccessDeniedError("Access denied")
    doc = await service.document(
        session, actor, existing.document_id, MaterialPermission.DOCUMENT_UPLOAD
    )
    if service.scope(doc) != scope:
        raise AccessDeniedError("Access denied")
    return service.status(doc)


async def private_submit(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    chat: int,
    message: int,
    source: dict[str, object],
    data: bytes,
) -> dict[str, object]:
    if chat <= 0:
        raise AccessDeniedError("Private operation required")
    result = await MaterialOcr().submit(
        session,
        actor,
        scope,
        uuid5(NAMESPACE_URL, f"materials-telegram-file:{chat}:{message}"),
        data,
    )
    document = UUID(str(result["id"]))
    await session.execute(
        insert(MaterialsTelegramEvidence)
        .values(
            project_id=scope.project_id,
            object_id=scope.object_id,
            actor_id=actor,
            document_id=document,
            chat_id=chat,
            message_id=message,
            source=source,
        )
        .on_conflict_do_nothing(index_elements=["chat_id", "message_id"])
    )
    return result


async def configure_binding(
    session: AsyncSession,
    actor: UUID,
    scope: MaterialScope,
    chat_id: int,
    *,
    active: bool,
    stage_evidence: bool,
    publish: bool,
    owner_reference: str | None,
    thread_id: int | None = None,
) -> UUID:
    """Trusted configuration entry point. Production bindings are provisioned separately."""
    if (
        chat_id >= 0
        or scope != MaterialScope(scope.project_id, scope.object_id)
        or (active and (not owner_reference or not owner_reference.strip()))
        or (owner_reference is not None and len(owner_reference) > 160)
    ):
        raise ValueError("Invalid group approval")
    service = MaterialOcr()
    chat = await session.scalar(select(MaterialsChat).where(MaterialsChat.chat_id == chat_id))
    # Acquire the publication lock before role/scope locks, just as delivery does.
    if chat is not None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": binding_key(chat.id)},
        )
        await session.refresh(chat)
    await service.authorize(session, actor, scope, MaterialPermission.CHAT_MANAGE)
    if chat is None:
        chat = MaterialsChat(
            project_id=scope.project_id, object_id=scope.object_id, chat_id=chat_id
        )
        session.add(chat)
    elif (chat.project_id, chat.object_id) != (scope.project_id, scope.object_id):
        raise AccessDeniedError("Access denied")
    chat.active, chat.stage, chat.publish = active, stage_evidence, publish
    chat.thread_id = thread_id
    chat.approved_by_id, chat.approval_reference = actor, owner_reference
    await session.flush()
    return chat.id

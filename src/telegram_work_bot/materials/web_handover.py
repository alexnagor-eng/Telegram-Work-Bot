"""Explicit documentary custody handover and recipient acknowledgement."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import DocumentHandover, OcrDocument
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission
from telegram_work_bot.materials.ocr import MaterialOcr
from telegram_work_bot.materials.ocr_queue import OcrConflict
from telegram_work_bot.materials.planning_schemas import Input, Note
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.audit import AuditService


class HandoverInput(Input):
    kind: Literal["OFFERED", "ACKNOWLEDGED"]
    version: int = Field(ge=0)
    recipient_id: UUID
    note: Note


def item(row: DocumentHandover) -> dict[str, object]:
    return {
        "id": row.id,
        "kind": row.kind,
        "version": row.version,
        "actor_id": row.actor_id,
        "recipient_id": row.recipient_id,
        "created_at": row.created_at,
        "note": row.note,
    }


async def history(
    session: AsyncSession, actor: UUID, document: UUID, after: int, *, recent: bool = False
) -> list[dict[str, object]]:
    await MaterialOcr().document(session, actor, document, MaterialPermission.DOCUMENT_HANDOVER)
    order = DocumentHandover.version.desc() if recent else DocumentHandover.version.asc()
    rows = (
        await session.scalars(
            select(DocumentHandover)
            .where(
                DocumentHandover.document_id == document,
                DocumentHandover.version > after,
            )
            .order_by(order)
            .limit(100)
        )
    ).all()
    return [item(row) for row in (reversed(rows) if recent else rows)]


async def change(
    session: AsyncSession,
    actor: UUID,
    document: UUID,
    key: UUID,
    command: HandoverInput,
) -> dict[str, object]:
    doc = await session.get(OcrDocument, document)
    if doc is None:
        raise AccessDeniedError("Access denied")
    scope = MaterialOcr.scope(doc)
    access = MaterialAccess()
    await access.lock_scope(session, scope.project_id, scope.object_id)
    await access.lock_principals(session, actor, command.recipient_id)
    for person in {actor, command.recipient_id}:
        await access.require(
            session,
            await access.principal(session, person),
            MaterialPermission.DOCUMENT_HANDOVER,
            scope,
        )
    await session.get(OcrDocument, document, with_for_update=True)
    prior = await session.scalar(
        select(DocumentHandover).where(
            DocumentHandover.document_id == document,
            DocumentHandover.command_key == key,
        )
    )
    if prior is not None:
        if (prior.actor_id, prior.recipient_id, prior.kind, prior.version, prior.note) != (
            actor,
            command.recipient_id,
            command.kind,
            command.version + 1,
            command.note,
        ):
            raise OcrConflict("Physical handover command conflict")
        return item(prior)
    latest = await session.scalar(
        select(DocumentHandover)
        .where(
            DocumentHandover.document_id == document,
        )
        .order_by(DocumentHandover.version.desc())
        .limit(1)
    )
    if (latest.version if latest else 0) != command.version:
        raise OcrConflict("Physical handover version changed")
    if command.kind == "OFFERED":
        if actor == command.recipient_id or (
            latest is not None and (latest.kind != "ACKNOWLEDGED" or latest.recipient_id != actor)
        ):
            raise OcrConflict("Physical custody unavailable for transfer")
    elif (
        latest is None
        or latest.kind != "OFFERED"
        or actor != latest.recipient_id
        or actor != command.recipient_id
    ):
        raise OcrConflict("Only the named recipient can acknowledge")
    row = DocumentHandover(
        document_id=document,
        actor_id=actor,
        recipient_id=command.recipient_id,
        command_key=key,
        version=command.version + 1,
        kind=command.kind,
        note=command.note,
    )
    session.add(row)
    await session.flush()
    AuditService.record(
        session,
        action=f"MATERIAL_DOCUMENT_{command.kind}",
        entity_type="MATERIAL_DOCUMENT",
        entity_id=document,
        actor_user_id=actor,
        project_id=scope.project_id,
        details={"version": row.version, "recipient_id": str(command.recipient_id)},
    )
    return item(row)

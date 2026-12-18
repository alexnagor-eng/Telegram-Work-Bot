"""Database-clock leases and fenced publication for local OCR workers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models.ocr import OcrDocument, OcrOriginal, OcrRevision
from telegram_work_bot.materials.ocr_contract import MAX_RESULT

MAX_ATTEMPTS = 3
LEASE_TIME = timedelta(seconds=180)


class OcrConflict(ValueError):
    """The document or lease is no longer in the requested state."""


@dataclass(frozen=True)
class Claim:
    document_id: UUID
    token: UUID
    format: str
    sha256: str


async def now(session: AsyncSession) -> datetime:
    return (await session.execute(select(func.clock_timestamp()))).scalar_one()  # type: ignore[no-any-return]


async def claim(session: AsyncSession) -> Claim | None:
    for _ in range(16):
        doc = await session.scalar(
            select(OcrDocument)
            .where(
                or_(
                    and_(
                        OcrDocument.status == "PENDING",
                        OcrDocument.available_at <= func.clock_timestamp(),
                    ),
                    and_(
                        OcrDocument.status == "PROCESSING",
                        OcrDocument.lease_until <= func.clock_timestamp(),
                    ),
                )
            )
            .order_by(OcrDocument.available_at, OcrDocument.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if doc is None:
            return None
        if doc.attempts >= MAX_ATTEMPTS:
            doc.status, doc.error = "FAILED", "lease_exhausted"
            doc.claim_token = doc.lease_until = None
            await session.flush()
            continue
        token = uuid4()
        doc.status, doc.error = "PROCESSING", None
        doc.attempts += 1
        doc.claim_token = token
        doc.lease_until = await now(session) + LEASE_TIME
        await session.flush()
        return Claim(doc.id, token, doc.format, doc.sha256)
    return None


async def original(session: AsyncSession, document_id: UUID, digest: str) -> bytes:
    content = await session.scalar(
        select(OcrOriginal.content).where(OcrOriginal.document_id == document_id)
    )
    if content is None or hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("Original integrity check failed")
    return content


async def publish(
    session: AsyncSession, work: Claim, payload: dict[str, object] | None, *, retry: bool = False
) -> None:
    doc = await session.scalar(
        select(OcrDocument)
        .where(OcrDocument.id == work.document_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    current = await now(session)
    if (
        doc is None
        or doc.status != "PROCESSING"
        or doc.claim_token != work.token
        or doc.sha256 != work.sha256
        or doc.lease_until is None
        or doc.lease_until <= current
    ):
        raise OcrConflict("Stale extraction lease")
    if payload is not None:
        if (
            retry
            or payload.get("source_sha256") != doc.sha256
            or payload.get("review_required") is not True
            or not isinstance(payload.get("fields"), dict)
            or not isinstance(payload.get("rows"), list)
            or len(json.dumps(payload, allow_nan=False).encode()) > MAX_RESULT
        ):
            raise ValueError("Invalid extraction evidence")
        session.add(
            OcrRevision(
                document_id=doc.id,
                version=1,
                kind="EXTRACTED",
                payload=payload,
            )
        )
        doc.status, doc.version = "REVIEW_REQUIRED", 1
    elif retry and doc.attempts < MAX_ATTEMPTS:
        doc.status, doc.error = "PENDING", "processing_retry"
        doc.available_at = current + timedelta(seconds=5 * doc.attempts)
    else:
        doc.status, doc.error = "FAILED", "processing_failed"
    doc.claim_token = doc.lease_until = None
    await session.flush()

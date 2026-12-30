"""Transactional onboarding; unknown Telegram accounts never obtain an active role directly."""

import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.db.models import AccessRequest, Notification, Project, User
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import RoleCode, ScopeType
from telegram_work_bot.security.passwords import PasswordService, hash_secret, normalize_email
from telegram_work_bot.security.user_management import (
    ScopeSpec,
    SecurityConflictError,
    UserManagementService,
)

# No administrative or contractor grant through the self-registration channel.
ROLES = frozenset({RoleCode.VIEWER, RoleCode.FOREMAN, RoleCode.CONTROLLER})
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
CLAIM_TTL = timedelta(minutes=30)
ACTIVATION_TTL = timedelta(minutes=15)


class RequestLimit(Exception):
    pass


class RequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    full_name: str = Field(min_length=3, max_length=255)
    email: str = Field(min_length=3, max_length=320)
    organization: str = Field(min_length=2, max_length=255)
    project_requested: str = Field(min_length=2, max_length=255)
    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("email")
    @classmethod
    def email_format(cls, value: str) -> str:
        value = normalize_email(value)
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Invalid email")
        return value


class ApproveInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: RoleCode
    project_id: UUID
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def email_format(cls, value: str) -> str:
        return RequestInput.email_format(value)


async def _lock(session: AsyncSession, key: str) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def require_admin(actor: Principal) -> None:
    if not actor.is_system_admin:
        raise AccessDeniedError("SYSTEM_ADMIN permission is required")


async def submit(session: AsyncSession, payload: RequestInput, remote_ip: str) -> str:
    now = datetime.now(UTC)
    ip_hash = hash_secret("access:" + remote_ip)
    # Serialize the bounded public queue across processes; no public account is created.
    await _lock(session, "onboarding-public-queue")
    since = now - timedelta(days=1)
    count = await session.scalar(
        select(func.count()).select_from(AccessRequest).where(AccessRequest.created_at >= since)
    )
    per_ip = await session.scalar(
        select(func.count())
        .select_from(AccessRequest)
        .where(
            AccessRequest.ip_hash == ip_hash, AccessRequest.created_at >= now - timedelta(hours=1)
        )
    )
    if (count or 0) >= 100 or (per_ip or 0) >= 5:
        raise RequestLimit
    # Retain 24h for the rate limiter, then remove unauthenticated abandoned submissions.
    await session.execute(
        delete(AccessRequest).where(
            AccessRequest.status == "UNVERIFIED", AccessRequest.created_at < since
        )
    )
    token = _new_token()
    session.add(
        AccessRequest(
            **payload.model_dump(),
            status="UNVERIFIED",
            ip_hash=ip_hash,
            claim_hash=hash_secret(token),
            claim_expires_at=now + CLAIM_TTL,
        )
    )
    await session.flush()
    return token


async def bind(session: AsyncSession, token: str, telegram_id: int) -> bool:
    if not TOKEN_RE.fullmatch(token) or telegram_id <= 0:
        return False
    await _lock(session, f"onboarding-telegram:{telegram_id}")
    if await session.scalar(select(User.id).where(User.telegram_id == telegram_id)):
        return False
    existing = await session.scalar(
        select(AccessRequest.id).where(
            AccessRequest.telegram_id == telegram_id,
            AccessRequest.status.in_(["PENDING", "APPROVED"]),
        )
    )
    if existing is not None:
        return False
    row = await session.scalar(
        select(AccessRequest)
        .where(
            AccessRequest.claim_hash == hash_secret(token),
            AccessRequest.status == "UNVERIFIED",
            AccessRequest.claim_expires_at > datetime.now(UTC),
        )
        .with_for_update()
    )
    if row is None:
        return False
    row.telegram_id = telegram_id
    row.claim_hash = None
    row.status = "PENDING"
    AuditService.record(
        session, action="ACCESS_REQUEST_CONFIRMED", entity_type="ACCESS_REQUEST", entity_id=row.id
    )
    await session.flush()
    return True


async def decide(
    session: AsyncSession, actor: Principal, identifier: UUID, payload: ApproveInput | None
) -> None:
    require_admin(actor)
    row = await session.get(AccessRequest, identifier, with_for_update=True)
    if row is None or row.status != "PENDING" or row.telegram_id is None:
        raise SecurityConflictError("Request is no longer pending")
    if payload is not None:
        if payload.role not in ROLES:
            raise ValueError("Only scoped pilot roles are allowed")
        project = await session.get(Project, payload.project_id, with_for_update=True)
        if project is None or project.archived_at is not None or project.status != "ACTIVE":
            raise ValueError("Select an active project")
        # Existing audited service enforces identity uniqueness and scope constraints.
        management = UserManagementService(get_settings().password_min_length)
        user = await management.create_user(
            session,
            actor,
            full_name=row.full_name,
            email=payload.email,
            telegram_id=row.telegram_id,
            status="ACTIVE",
        )
        await management.assign_role(
            session,
            actor,
            user_id=user.id,
            role_code=payload.role,
            scopes=(ScopeSpec(ScopeType.PROJECT, project.id),),
        )
        row.approved_user_id = user.id
        row.status = "APPROVED"
        # No secret in the outbox; user pulls their short-lived setup link through Telegram.
        session.add(
            Notification(
                recipient_user_id=user.id,
                project_id=project.id,
                category="SYSTEM",
                event_type="ACCESS_REQUEST_APPROVED",
                channel="TELEGRAM",
                status="PENDING",
                title="Доступ согласован",
                body="Заявка согласована. Отправьте /access_status для установки пароля веб-панели.",
                payload={"request_id": str(row.id)},
                related_entity_type="ACCESS_REQUEST",
                related_entity_id=row.id,
                source_event_key=row.id,
                dedupe_key=f"access-request-approved:{row.id}",
                next_attempt_at=datetime.now(UTC),
            )
        )
    else:
        row.status = "REJECTED"
    row.decided_by_id = actor.user_id
    row.decided_at = datetime.now(UTC)
    AuditService.record(
        session,
        action=f"ACCESS_REQUEST_{row.status}",
        entity_type="ACCESS_REQUEST",
        entity_id=row.id,
        actor_user_id=actor.user_id,
    )
    await session.flush()


async def status_and_invite(session: AsyncSession, telegram_id: int) -> tuple[str, str | None]:
    row = await session.scalar(
        select(AccessRequest)
        .where(AccessRequest.telegram_id == telegram_id)
        .order_by(AccessRequest.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if row is None:
        return "NONE", None
    if row.status != "APPROVED" or row.approved_user_id is None:
        return row.status, None
    user = await session.get(User, row.approved_user_id, with_for_update=True)
    if (
        user is None
        or user.archived_at is not None
        or user.status != "ACTIVE"
        or user.telegram_id != telegram_id
    ):
        return "NONE", None
    if user.password_hash is not None or row.activated_at is not None:
        return "ACTIVATED", None
    token = _new_token()
    row.activation_hash = hash_secret(token)
    row.activation_expires_at = datetime.now(UTC) + ACTIVATION_TTL
    await session.flush()
    return "APPROVED", token


async def activate(session: AsyncSession, token: str, password: str) -> bool:
    if not TOKEN_RE.fullmatch(token):
        return False
    row = await session.scalar(
        select(AccessRequest)
        .where(
            AccessRequest.activation_hash == hash_secret(token),
            AccessRequest.status == "APPROVED",
            AccessRequest.activation_expires_at > datetime.now(UTC),
            AccessRequest.activated_at.is_(None),
        )
        .with_for_update()
    )
    if row is None or row.approved_user_id is None:
        return False
    user = await session.get(User, row.approved_user_id, with_for_update=True)
    if (
        user is None
        or user.status != "ACTIVE"
        or user.archived_at is not None
        or user.telegram_id != row.telegram_id
        or user.password_hash is not None
    ):
        return False
    user.password_hash = PasswordService(get_settings().password_min_length).hash(password)
    row.activation_hash = None
    row.activation_expires_at = None
    row.activated_at = datetime.now(UTC)
    AuditService.record(
        session,
        action="ACCESS_REQUEST_ACTIVATED",
        entity_type="USER",
        entity_id=user.id,
        actor_user_id=user.id,
    )
    await session.flush()
    return True

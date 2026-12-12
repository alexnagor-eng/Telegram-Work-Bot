"""Web/API session lifecycle and Telegram identity authentication."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import Settings
from telegram_work_bot.db.models import AuditLog, User, WebSession
from telegram_work_bot.security.access import AccessService, Principal
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.delegation import expire_due_delegations
from telegram_work_bot.security.passwords import (
    PasswordService,
    hash_secret,
    new_opaque_secret,
    normalize_email,
)


@dataclass(frozen=True)
class LoginResult:
    authenticated: bool
    rate_limited: bool = False
    principal: Principal | None = None
    session_token: str | None = None
    csrf_token: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class SessionIdentity:
    session: WebSession
    principal: Principal


class AuthenticationService:
    """Authenticate credentials and issue revocable opaque server-side sessions."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.passwords = PasswordService(settings.password_min_length)
        self.access = AccessService()

    async def login(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        ip_address: str | None,
        user_agent: str | None,
        now: datetime | None = None,
    ) -> LoginResult:
        current_time = now or datetime.now(UTC)
        try:
            normalized_email = normalize_email(email)
        except ValueError:
            normalized_email = email.strip().casefold()[:320]
        subject_hash = hash_secret(normalized_email)
        await self._lock_rate_limit_keys(session, subject_hash, ip_address)
        if await self._is_rate_limited(session, subject_hash, ip_address, current_time):
            AuditService.record(
                session,
                action="LOGIN_FAILURE",
                entity_type="AUTHENTICATION",
                details={"subject_hash": subject_hash, "reason": "rate_limited"},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            await session.flush()
            return LoginResult(authenticated=False, rate_limited=True)

        user = (
            await session.execute(
                select(User).where(
                    func.lower(User.email) == normalized_email,
                    User.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        valid_password, replacement_hash = self.passwords.verify(
            user.password_hash if user is not None else None,
            password,
        )
        if user is None or not valid_password or user.status != "ACTIVE":
            AuditService.record(
                session,
                action="LOGIN_FAILURE",
                entity_type="AUTHENTICATION",
                entity_id=user.id if user is not None else None,
                details={"subject_hash": subject_hash, "reason": "invalid_credentials"},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            await session.flush()
            return LoginResult(authenticated=False)

        if replacement_hash is not None:
            user.password_hash = replacement_hash
        session_token = new_opaque_secret()
        csrf_token = new_opaque_secret()
        expires_at = current_time + timedelta(seconds=self.settings.session_ttl_seconds)
        web_session = WebSession(
            user_id=user.id,
            token_hash=hash_secret(session_token),
            csrf_token_hash=hash_secret(csrf_token),
            created_at=current_time,
            last_seen_at=current_time,
            expires_at=expires_at,
            ip_address=ip_address,
            user_agent=user_agent[:1000] if user_agent is not None else None,
        )
        session.add(web_session)
        user.last_activity_at = current_time
        AuditService.record(
            session,
            action="LOGIN_SUCCESS",
            entity_type="USER",
            entity_id=user.id,
            actor_user_id=user.id,
            details={"transport": "web_session"},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await session.flush()
        await expire_due_delegations(session, now=current_time)
        principal = await self.access.load_principal(session, user.id)
        if principal is None:
            raise RuntimeError("Active user disappeared during login")
        return LoginResult(
            authenticated=True,
            principal=principal,
            session_token=session_token,
            csrf_token=csrf_token,
            expires_at=expires_at,
        )

    async def authenticate_session(
        self,
        session: AsyncSession,
        token: str | None,
        *,
        now: datetime | None = None,
    ) -> SessionIdentity | None:
        if not token or len(token) > 512:
            return None
        current_time = now or datetime.now(UTC)
        web_session = (
            await session.execute(
                select(WebSession).where(
                    WebSession.token_hash == hash_secret(token),
                    WebSession.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if web_session is None:
            return None
        if web_session.expires_at <= current_time:
            web_session.revoked_at = current_time
            AuditService.record(
                session,
                action="SESSION_EXPIRED",
                entity_type="WEB_SESSION",
                entity_id=web_session.id,
                actor_user_id=web_session.user_id,
            )
            await session.flush()
            return None
        await expire_due_delegations(session, now=current_time)
        principal = await self.access.load_principal(session, web_session.user_id)
        if principal is None:
            web_session.revoked_at = current_time
            await session.flush()
            return None
        touch_before = current_time - timedelta(
            seconds=self.settings.session_touch_interval_seconds
        )
        if web_session.last_seen_at <= touch_before:
            web_session.last_seen_at = current_time
        return SessionIdentity(session=web_session, principal=principal)

    async def logout(
        self,
        session: AsyncSession,
        *,
        token: str | None,
        csrf_token: str | None,
        ip_address: str | None,
        user_agent: str | None,
        now: datetime | None = None,
    ) -> bool:
        if not token or not csrf_token:
            return False
        current_time = now or datetime.now(UTC)
        web_session = (
            await session.execute(
                select(WebSession).where(
                    WebSession.token_hash == hash_secret(token),
                    WebSession.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if web_session is None or not hmac.compare_digest(
            web_session.csrf_token_hash,
            hash_secret(csrf_token),
        ):
            return False
        web_session.revoked_at = current_time
        AuditService.record(
            session,
            action="LOGOUT",
            entity_type="WEB_SESSION",
            entity_id=web_session.id,
            actor_user_id=web_session.user_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await session.flush()
        return True

    async def authenticate_telegram(
        self,
        session: AsyncSession,
        telegram_id: int,
    ) -> Principal | None:
        if telegram_id <= 0:
            return None
        await expire_due_delegations(session)
        return await self.access.load_telegram_principal(session, telegram_id)

    @staticmethod
    def csrf_matches(identity: SessionIdentity, csrf_token: str | None) -> bool:
        return csrf_token is not None and hmac.compare_digest(
            identity.session.csrf_token_hash,
            hash_secret(csrf_token),
        )

    async def _lock_rate_limit_keys(
        self,
        session: AsyncSession,
        subject_hash: str,
        ip_address: str | None,
    ) -> None:
        keys = sorted({subject_hash, ip_address or "unknown-ip"})
        for key in keys:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": key},
            )

    async def _is_rate_limited(
        self,
        session: AsyncSession,
        subject_hash: str,
        ip_address: str | None,
        now: datetime,
    ) -> bool:
        cutoff = now - timedelta(seconds=self.settings.login_rate_limit_window_seconds)
        subject_count = await session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "LOGIN_FAILURE",
                AuditLog.occurred_at >= cutoff,
                AuditLog.details["subject_hash"].as_string() == subject_hash,
            )
        )
        ip_count = 0
        if ip_address is not None:
            ip_count = (
                await session.scalar(
                    select(func.count(AuditLog.id)).where(
                        AuditLog.action == "LOGIN_FAILURE",
                        AuditLog.occurred_at >= cutoff,
                        AuditLog.ip_address == ip_address,
                    )
                )
                or 0
            )
        limit = self.settings.login_rate_limit_attempts
        return (subject_count or 0) >= limit or ip_count >= limit


@lru_cache(maxsize=1)
def get_authentication_service() -> AuthenticationService:
    from telegram_work_bot.core.config import get_settings

    return AuthenticationService(get_settings())

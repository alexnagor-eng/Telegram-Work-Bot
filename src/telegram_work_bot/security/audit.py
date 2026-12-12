"""Append-only security audit writer with defensive secret redaction."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import AuditLog

SENSITIVE_KEY_FRAGMENTS = ("password", "secret", "token", "authorization", "cookie")


def _sanitize(value: object) -> object:
    if isinstance(value, Mapping):
        sanitized: dict[str, object] = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            if any(fragment in key.casefold() for fragment in SENSITIVE_KEY_FRAGMENTS):
                sanitized[key] = "[REDACTED]"
            else:
                sanitized[key] = _sanitize(item)
        return sanitized
    if isinstance(value, list | tuple):
        return [_sanitize(item) for item in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def _sanitize_mapping(value: Mapping[str, Any]) -> dict[str, object]:
    sanitized = _sanitize(value)
    if not isinstance(sanitized, dict):
        raise TypeError("Audit details must be a mapping")
    return sanitized


class AuditService:
    """Create audit records; mutation is blocked by the database."""

    @staticmethod
    def record(
        session: AsyncSession,
        *,
        action: str,
        entity_type: str,
        actor_user_id: UUID | None = None,
        entity_id: UUID | None = None,
        project_id: UUID | None = None,
        details: Mapping[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> AuditLog:
        event = AuditLog(
            actor_user_id=actor_user_id,
            project_id=project_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=_sanitize_mapping(details or {}),
            ip_address=ip_address,
            user_agent=user_agent[:1000] if user_agent is not None else None,
        )
        session.add(event)
        return event

"""Telegram authorization middleware backed by the shared security core."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from telegram_work_bot.core.database import session_scope
from telegram_work_bot.security.access import Principal
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.authentication import get_authentication_service
from telegram_work_bot.security.passwords import hash_secret

ACCESS_DENIED_MESSAGE = "Доступ к системе не предоставлен. Обратитесь к администратору."


class TelegramAuthorizationMiddleware(BaseMiddleware):
    """Deny unknown, blocked, inactive, or archived Telegram identities before handlers."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Message | CallbackQuery):
            return await handler(event, data)
        if event.from_user is None:
            return None
        telegram_id = event.from_user.id
        command = (
            event.text.split(maxsplit=1)[0] if isinstance(event, Message) and event.text else ""
        )
        is_start = command.split("@", maxsplit=1)[0] == "/start"
        async with session_scope() as session:
            principal = await get_authentication_service().authenticate_telegram(
                session,
                telegram_id,
            )
            if principal is None:
                if is_start:
                    AuditService.record(
                        session,
                        action="TELEGRAM_AUTH_FAILURE",
                        entity_type="AUTHENTICATION",
                        details={"subject_hash": hash_secret(str(telegram_id))},
                    )
                if isinstance(event, CallbackQuery):
                    await event.answer(ACCESS_DENIED_MESSAGE, show_alert=True)
                else:
                    await event.answer(ACCESS_DENIED_MESSAGE)
                return None
            if is_start:
                AuditService.record(
                    session,
                    action="TELEGRAM_AUTH_SUCCESS",
                    entity_type="USER",
                    entity_id=principal.user_id,
                    actor_user_id=principal.user_id,
                )
            data["principal"] = principal
            return await handler(event, data)


async def authorized_start(message: Message, principal: Principal) -> None:
    """Confirm successful authorization without exposing production data."""

    await message.answer(f"Доступ подтвержден, {principal.full_name}.")

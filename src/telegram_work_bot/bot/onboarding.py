"""Private Telegram commands for requests, before ordinary authorization middleware."""

from aiogram import F, Router
from aiogram.types import LinkPreviewOptions, Message

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.onboarding.service import bind, status_and_invite


def build_onboarding_router() -> Router:
    router = Router(name="access-requests")
    router.message.filter(F.chat.type == "private")

    @router.message(F.text.regexp(r"^/start(?:@\w+)? access_[A-Za-z0-9_-]{43}$"))
    async def confirm(message: Message) -> None:
        settings = get_settings()
        if not settings.access_requests_enabled or message.from_user is None or not message.text:
            await message.answer("Приём заявок отключён.")
            return
        token = message.text.split(maxsplit=1)[1][len("access_") :]
        async with session_scope() as session:
            confirmed = await bind(session, token, message.from_user.id)
        if confirmed:
            await message.answer(
                "Заявка подтверждена и передана администратору. Проверка статуса: /access_status."
            )
        else:
            await message.answer(
                "Ссылка недействительна, истекла или заявка уже создана. "
                f"Проверьте /access_status или откройте {settings.access_public_url}/access-request."
            )

    @router.message(F.text.regexp(r"^/access_status(?:@\w+)?\s*$"))
    async def check_status(message: Message) -> None:
        settings = get_settings()
        if not settings.access_requests_enabled or message.from_user is None:
            await message.answer("Приём заявок отключён.")
            return
        async with session_scope() as session:
            state, token = await status_and_invite(session, message.from_user.id)
        if state == "APPROVED" and token:
            await message.answer(
                "Доступ согласован. Установите пароль по одноразовой ссылке (15 минут):\n"
                f"{settings.access_public_url}/activate-account#token={token}",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        elif state == "ACTIVATED":
            await message.answer(f"Аккаунт активирован: {settings.access_public_url}/login")
        elif state == "PENDING":
            await message.answer("Заявка на согласовании.")
        elif state == "REJECTED":
            await message.answer("Заявка отклонена. Обратитесь к администратору.")
        else:
            await message.answer(f"Подать заявку: {settings.access_public_url}/access-request")

    return router

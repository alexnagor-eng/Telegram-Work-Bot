from __future__ import annotations

import asyncio
import logging
import signal
from contextlib import suppress
from dataclasses import dataclass

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import CommandStart
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiohttp import web

from telegram_work_bot import __version__
from telegram_work_bot.bot.approvals import build_approval_router
from telegram_work_bot.bot.auth import TelegramAuthorizationMiddleware, authorized_start
from telegram_work_bot.bot.materials import build_materials_router
from telegram_work_bot.bot.onboarding import build_onboarding_router
from telegram_work_bot.bot.work_reports import build_work_report_router
from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.core.logging import configure_logging

logger = logging.getLogger(__name__)


def build_dispatcher() -> Dispatcher:
    # Serialize each USER_IN_CHAT dialogue before reading its in-memory FSM state.
    dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
    router = Router()
    router.message.outer_middleware(TelegramAuthorizationMiddleware())
    router.message.register(authorized_start, CommandStart())
    if get_settings().access_requests_enabled:
        dispatcher.include_router(build_onboarding_router())
    dispatcher.include_router(build_materials_router())
    dispatcher.include_router(router)
    dispatcher.include_router(build_approval_router())
    dispatcher.include_router(build_work_report_router())
    return dispatcher


@dataclass
class BotRuntime:
    enabled: bool
    polling_task: asyncio.Task[None] | None = None

    @property
    def ready(self) -> bool:
        return not self.enabled or (self.polling_task is not None and not self.polling_task.done())


RUNTIME_KEY = web.AppKey("bot_runtime", BotRuntime)


def build_health_application(runtime: BotRuntime) -> web.Application:
    app = web.Application()
    app[RUNTIME_KEY] = runtime

    async def liveness(_: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "bot", "version": __version__})

    async def readiness(request: web.Request) -> web.Response:
        current_runtime = request.app[RUNTIME_KEY]
        ready = current_runtime.ready
        return web.json_response(
            {"status": "ok" if ready else "unavailable", "service": "bot", "version": __version__},
            status=200 if ready else 503,
        )

    app.router.add_get("/health/live", liveness)
    app.router.add_get("/health/ready", readiness)
    return app


async def run(settings: Settings) -> None:
    configure_logging(settings, "bot")
    runtime = BotRuntime(enabled=settings.bot_enabled)
    health_runner = web.AppRunner(build_health_application(runtime))
    await health_runner.setup()
    site = web.TCPSite(health_runner, settings.bot_health_host, settings.bot_health_port)
    await site.start()
    logger.info("Bot health server started on port %s", settings.bot_health_port)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for stop_signal in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(stop_signal, stop_event.set)

    bot: Bot | None = None
    if settings.bot_enabled:
        if settings.bot_token is None:
            raise RuntimeError("BOT_TOKEN is required when BOT_ENABLED=true")
        bot = Bot(token=settings.bot_token.get_secret_value())
        dispatcher = build_dispatcher()
        runtime.polling_task = asyncio.create_task(
            dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False)
        )
        logger.info("Telegram polling started")
    else:
        logger.info("Telegram polling is disabled; skeleton health service is ready")

    try:
        await stop_event.wait()
    finally:
        if runtime.polling_task is not None:
            runtime.polling_task.cancel()
            with suppress(asyncio.CancelledError):
                await runtime.polling_task
        if bot is not None:
            await bot.session.close()
        await health_runner.cleanup()


def main() -> None:
    asyncio.run(run(get_settings()))

"""Run the M10 notification delivery worker."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from aiogram import Bot

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import dispose_database, session_scope
from telegram_work_bot.notifications.scheduler import NotificationScheduler
from telegram_work_bot.notifications.worker import NotificationWorker


async def run() -> None:
    settings = get_settings()
    if settings.bot_token is None:
        raise RuntimeError("BOT_TOKEN is required for the notification worker")
    bot = Bot(token=settings.bot_token.get_secret_value())
    worker = NotificationWorker(sender=bot)
    scheduler = NotificationScheduler()
    try:
        while True:
            async with session_scope() as session:
                await scheduler.run_once(session)
            processed = await worker.process_one()
            if not processed:
                await asyncio.sleep(1)
    finally:
        await bot.session.close()
        await dispose_database()


def main() -> None:
    with suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()

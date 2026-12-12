"""Private-chat Excel branch with exact menu and confirmation context."""

from __future__ import annotations

import asyncio
from typing import cast
from uuid import UUID, uuid4

from aiogram import Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy.exc import DBAPIError

from telegram_work_bot.bot.work_reports import FAILED, PRIVATE_ONLY, _LimitedBuffer, fact_start
from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.fact_import.service import FactImportService
from telegram_work_bot.fact_import.workbook import error_workbook
from telegram_work_bot.security.access import Principal


class ExcelFactStates(StatesGroup):
    menu = State()
    upload = State()
    confirm = State()


def _buttons(actions: list[tuple[str, str]], nonce: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"excel:{action}:{nonce}")]
            for action, label in actions
        ]
    )


async def fact_menu(message: Message, state: FSMContext, principal: Principal) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    await state.clear()
    nonce = uuid4().hex
    sent = await message.answer(
        "Выберите способ ввода факта:",
        reply_markup=_buttons(
            [
                ("manual", "Внести факт через Telegram"),
                ("upload", "Загрузить заполненный Excel"),
                ("template", "Скачать шаблон Excel"),
                ("back", "Назад / Отмена"),
            ],
            nonce,
        ),
    )
    await state.set_state(ExcelFactStates.menu)
    await state.update_data(
        excel_nonce=nonce,
        excel_message_id=sent.message_id,
        excel_user_id=str(principal.user_id),
        excel_chat_id=message.chat.id,
    )


def _summary(filename: str, summary: dict[str, object]) -> str:
    quantities = cast(dict[str, str], summary["quantity_by_unit"])
    return (
        f"Файл: {filename}\n"
        f"Число фактов: {summary['total_rows']}\n"
        f"Период: {summary['date_from']} — {summary['date_to']}\n"
        f"Объекты: {', '.join(cast(list[str], summary['objects']))[:500]}\n"
        f"Количество по единицам: {', '.join(f'{v} {k}' for k, v in quantities.items())[:500]}\n"
        f"Сумма численности по строкам: {summary['workers_sum']}\n"
        f"Чел.-часы: {summary['labor_hours']}\n"
        "Каждая строка будет отправлена на согласование общей операцией. Подтвердите импорт."
    )


async def excel_callback(callback: CallbackQuery, state: FSMContext, principal: Principal) -> None:
    message = callback.message
    if not isinstance(message, Message) or message.chat.type != "private":
        await callback.answer(PRIVATE_ONLY, show_alert=True)
        return
    data = await state.get_data()
    parts = (callback.data or "").split(":")
    current = await state.get_state()
    try:
        if (
            len(parts) != 3
            or parts[0] != "excel"
            or parts[2] != data.get("excel_nonce")
            or data.get("excel_user_id") != str(principal.user_id)
            or data.get("excel_chat_id") != message.chat.id
            or data.get("excel_message_id") != message.message_id
        ):
            raise ValueError("Stale dialogue")
        action = parts[1]
        if current == ExcelFactStates.menu.state:
            if action == "manual":
                await fact_start(message, state, principal)
            elif action == "upload":
                await state.set_state(ExcelFactStates.upload)
                await message.answer(
                    f"Загрузите .xlsx: до {get_settings().fact_import_max_rows} строк, "
                    f"до {get_settings().fact_import_max_bytes // (1024 * 1024)} МБ. "
                    "Отмена: /cancel."
                )
            elif action == "template":
                async with session_scope() as session:
                    content = await FactImportService().template(session, principal)
                await message.answer_document(
                    BufferedInputFile(content, filename="fact_template.xlsx")
                )
            elif action == "back":
                await state.clear()
                await message.answer("Ввод отменён.")
            else:
                raise ValueError
        elif current == ExcelFactStates.confirm.state and action in {"confirm", "cancel"}:
            identifier, nonce = UUID(cast(str, data["excel_batch_id"])), UUID(parts[2])
            async with session_scope() as session:
                service = FactImportService()
                if action == "cancel":
                    await service.cancel(
                        session, principal, identifier, nonce, message.chat.id, message.message_id
                    )
                    text = "Импорт отменён. Факты не созданы."
                else:
                    batch, replay = await service.confirm(
                        session, principal, identifier, nonce, message.chat.id, message.message_id
                    )
                    if batch.status == "IMPORTED":
                        text = (
                            f"{'Ранее импортировано' if replay else 'Импортировано'} "
                            f"фактов: {batch.row_count}. Факты направлены на согласование."
                        )
                    else:
                        text = (
                            "Импорт не выполнен. Ни одной строки пакета не записано. "
                            "Данные изменились или операция не прошла проверку. "
                            "Загрузите файл повторно."
                        )
            await state.clear()
            await message.answer(text)
        else:
            raise ValueError
    except (
        ValueError,
        TypeError,
        KeyError,
        PermissionError,
        LookupError,
        RuntimeError,
        DBAPIError,
    ):
        await callback.answer(FAILED, show_alert=True)
        return
    await callback.answer()


async def excel_upload(message: Message, state: FSMContext, principal: Principal, bot: Bot) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    if await state.get_state() != ExcelFactStates.upload.state:
        return
    document = message.document
    if document is None:
        await message.answer("Ожидается заполненный файл .xlsx. Отмена: /cancel.")
        return
    settings = get_settings()
    filename = document.file_name or ""
    if not filename.lower().endswith(".xlsx") or (
        document.file_size is not None and document.file_size > settings.fact_import_max_bytes
    ):
        await message.answer("Нужен файл .xlsx допустимого размера.")
        return
    try:
        with _LimitedBuffer(settings.fact_import_max_bytes) as buffer:
            await bot.download(document.file_id, destination=buffer)
            content = buffer.getvalue()
        async with session_scope() as session:
            batch, result = await FactImportService(settings).prepare(
                session, principal, content, filename, message.chat.id
            )
        if batch is None:
            assert result is not None
            summary = result.summary
            await message.answer(
                f"Строк: {summary['total_rows']}; корректных: {summary['valid_rows']}; "
                f"ошибочных: {summary['invalid_rows']}. Импорт не выполнен."
            )
            error_file = await asyncio.to_thread(error_workbook, result.workbook)
            await message.answer_document(
                BufferedInputFile(error_file, filename="fact_errors.xlsx")
            )
            return
        if batch.status == "IMPORTED":
            await state.clear()
            await message.answer(
                f"Этот файл уже импортирован: {batch.row_count} фактов. Повторных записей нет."
            )
            return
        nonce = batch.confirmation_nonce.hex
        sent = await message.answer(
            _summary(batch.original_filename, batch.summary),
            reply_markup=_buttons(
                [
                    ("confirm", "Подтвердить импорт"),
                    ("cancel", "Отмена"),
                ],
                nonce,
            ),
        )
        async with session_scope() as session:
            await FactImportService(settings).bind_message(
                session,
                principal,
                batch.id,
                batch.confirmation_nonce,
                message.chat.id,
                sent.message_id,
            )
        await state.clear()
        await state.set_state(ExcelFactStates.confirm)
        await state.update_data(
            excel_nonce=nonce,
            excel_message_id=sent.message_id,
            excel_batch_id=str(batch.id),
            excel_user_id=str(principal.user_id),
            excel_chat_id=message.chat.id,
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        PermissionError,
        LookupError,
        RuntimeError,
        DBAPIError,
    ):
        await message.answer(
            "Файл не удалось проверить. Используйте актуальный шаблон .xlsx "
            "и проверьте ограничения."
        )


async def excel_cancel(message: Message, state: FSMContext, principal: Principal) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    data = await state.get_data()
    if await state.get_state() == ExcelFactStates.confirm.state:
        try:
            async with session_scope() as session:
                await FactImportService().cancel(
                    session,
                    principal,
                    UUID(cast(str, data["excel_batch_id"])),
                    UUID(cast(str, data["excel_nonce"])),
                    message.chat.id,
                    cast(int, data["excel_message_id"]),
                )
        except (ValueError, KeyError, PermissionError, LookupError):
            pass
    await state.clear()
    await message.answer("Диалог импорта остановлен.")

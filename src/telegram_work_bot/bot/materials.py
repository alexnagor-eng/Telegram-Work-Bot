"""Russian private Materials navigation and safe group intake."""
# ruff: noqa: RUF001 — Russian operator wording.

from __future__ import annotations

import json
from uuid import UUID

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.exc import DBAPIError

from telegram_work_bot.bot.auth import TelegramAuthorizationMiddleware
from telegram_work_bot.bot.work_reports import _LimitedBuffer
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.materials.access import MaterialScope
from telegram_work_bot.materials.ocr_contract import MAX_BYTES
from telegram_work_bot.materials.telegram_actions import (
    READS,
    TARGETS,
    ensure_scope,
    execute,
    prepare,
    projection,
)
from telegram_work_bot.materials.telegram_evidence import private_replay, private_submit, stage
from telegram_work_bot.security.access import AccessDeniedError, Principal

FAILED = "Операция недоступна, просрочена или данные изменились. Проверьте раздел /materials."
TELEGRAM_LIMIT = min(MAX_BYTES, 20 * 1024**2)
STATUS = {
    "PENDING": "В очереди",
    "PROCESSING": "Обрабатывается",
    "REVIEW_REQUIRED": "Ожидает ручной проверки",
    "FAILED": "Ошибка обработки",
    "COMPLETED": "Ручная проверка завершена",
    "CANCELLED": "Отменено",
}


class MaterialsNavigation(StatesGroup):
    upload = State()


def private_direct(message: Message) -> bool:
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and not message.from_user.is_bot
        and message.sender_chat is None
        and message.forward_origin is None
    )


def args(message: Message) -> list[str]:
    return (message.text or "").split(maxsplit=1)[-1].split() if " " in (message.text or "") else []


async def scope_from(state: FSMContext) -> MaterialScope:
    context = (await state.get_data()).get("materials_scope")
    if not isinstance(context, list) or len(context) not in {3, 6}:
        raise ValueError("Choose scope")
    padded = context + [None] * (6 - len(context))
    project, obj, contractor, location, section, system = padded
    if not isinstance(project, str) or not isinstance(obj, str):
        raise ValueError("Choose scope")
    return MaterialScope(
        UUID(project),
        UUID(obj),
        UUID(location) if location else None,
        UUID(section) if section else None,
        UUID(system) if system else None,
        UUID(contractor) if contractor else None,
    )


async def menu(message: Message) -> None:
    await message.answer(
        "Материалы\n"
        "Область: /mat_scope <проект UUID> <объект UUID> "
        "[подрядчик|-] [место|-] [раздел|-] [система|-]\n"
        "Поставка и готовность: /mat_read shipment_status <UUID>\n"
        "Приёмка: /mat_read coverage <поставка UUID> или receipt_review <черновик UUID>\n"
        "Распределение: /mat_read allocations <приёмка UUID>\n"
        "Контроль и склад: /mat_read inspection или balances\n"
        "История хранения: /mat_read warehouse_history <партия UUID>\n"
        "Документ: /mat_upload или /mat_read ocr_status <UUID>\n"
        "Действия с подтверждением: /mat_commands\n"
        "Групповые материалы: /mat_read staged (по отдельному гранту).\n"
        "Отмена загрузки: /mat_cancel"
    )


async def forms(message: Message) -> None:
    await message.answer(
        "Формат: /mat_do <действие> [UUID цели] <JSON действующей команды Materials>.\n"
        "order — заказ, shipment — план поставки; цель не нужна.\n"
        "schedule <поставка> — расписание, логистика, прибытие или готовность.\n"
        "reserve — черновик фактического ручного пересчёта; цель не нужна.\n"
        "revise <черновик> — исправление пересчёта. confirm <черновик> — проведение по версии.\n"
        "allocate <часть партии> — точное quantity и contractor_id (null — резерв).\n"
        "inspect <партия> — назначение, решение, карантин или устранение отклонений.\n"
        "custody — выдача, acknowledgement (kind ack), возврат или спор. Цель в JSON.\n"
        "draft_ocr <документ> — ручной черновик с подтверждённым документом.\n"
        "link_evidence <материал из группы> — связать с shipment_id и указать reason.\n"
        'Пример: /mat_do confirm <UUID черновика> {"version":1}\n'
        "OCR и документы не заменяют независимо внесённый фактический пересчёт."
    )


async def select_scope(message: Message, state: FSMContext, principal: Principal) -> None:
    pieces = args(message)
    try:
        if not private_direct(message) or not 2 <= len(pieces) <= 6:
            raise ValueError("Invalid scope")
        project, obj = (UUID(value) for value in pieces[:2])
        contractor, location, section, system = [
            UUID(value) if value != "-" else None for value in (pieces[2:] + ["-"] * 4)[:4]
        ]
        scope = MaterialScope(project, obj, location, section, system, contractor)
        async with session_scope() as session:
            await ensure_scope(session, principal.user_id, scope)
        await state.set_state(None)
        await state.update_data(
            materials_scope=[
                str(value) if value else None
                for value in (project, obj, contractor, location, section, system)
            ]
        )
    except (ValueError, AccessDeniedError, DBAPIError):
        await message.answer(FAILED)
        return
    await message.answer("Объект выбран. Откройте /materials.")


async def show(message: Message, state: FSMContext, principal: Principal) -> None:
    pieces = args(message)
    try:
        if not private_direct(message) or not pieces or pieces[0] not in READS:
            raise ValueError("Invalid query")
        op = pieces.pop(0)
        target = UUID(pieces.pop(0)) if op in TARGETS and pieces else None
        page = int(pieces.pop(0)) if pieces else 1
        if pieces or not 1 <= page <= 100:
            raise ValueError("Invalid page")
        scope = await scope_from(state)
        async with session_scope() as session:
            data = await projection(session, principal.user_id, scope, op, target)
        if op == "ocr_status" and isinstance(data, dict):
            status = STATUS.get(str(data["status"]), "Неизвестный статус")
            text = f"Документ {data['id']}\n{status}"
            if data["status"] in {"REVIEW_REQUIRED", "COMPLETED"}:
                text += (
                    "\nПередайте ID ответственному по документам. "
                    "Проверка выполняется по действующим правам."
                )
            await message.answer(text)
            return
        text = json.dumps(data, ensure_ascii=False, default=str, indent=1)
        size = 2700
        start = (page - 1) * size
        if start >= len(text):
            await message.answer("Эта страница пуста.")
            return
        hint = ""
        if len(text) > page * size:
            hint = f"\nСледующая: /mat_read {op}{f' {target}' if target else ''} {page + 1}"
        await message.answer(text[start : start + size] + hint)
    except (ValueError, AccessDeniedError, DBAPIError):
        await message.answer(FAILED)


async def propose(message: Message, state: FSMContext, principal: Principal) -> None:
    try:
        if not private_direct(message):
            raise ValueError("Untrusted message")
        _, op, payload = (message.text or "").split(maxsplit=2)
        target = None
        if op in TARGETS:
            identifier, payload = payload.split(maxsplit=1)
            target = UUID(identifier)
        scope = await scope_from(state)
        async with session_scope() as session:
            token = await prepare(
                session,
                principal.user_id,
                message.chat.id,
                message.message_id,
                scope,
                op,
                target,
                payload,
            )
    except (ValueError, AccessDeniedError, DBAPIError):
        await message.answer(FAILED)
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Подтвердить", callback_data=f"mat:y:{token.hex}"),
                InlineKeyboardButton(text="Отменить", callback_data=f"mat:n:{token.hex}"),
            ]
        ]
    )
    await message.answer(
        "Проверьте введённую команду и фактические количества. "
        f"Действие {op}, объект {scope.object_id}. "
        "Подтверждение действует 10 минут.",
        reply_markup=keyboard,
    )


async def decide(callback: CallbackQuery, principal: Principal) -> None:
    message = callback.message
    try:
        if not isinstance(message, Message) or message.chat.type != "private":
            raise ValueError("Private operation")
        prefix, decision, raw = (callback.data or "").split(":")
        if prefix != "mat" or decision not in {"y", "n"} or len(raw) != 32:
            raise ValueError("Invalid token")
        token = UUID(hex=raw)
        async with session_scope() as session:
            result = await execute(
                session, principal.user_id, message.chat.id, token, cancel=decision == "n"
            )
        await callback.answer("Отменено." if decision == "n" else "Выполнено.")
        await message.answer(json.dumps(result, ensure_ascii=False, default=str)[:2700])
    except (ValueError, AccessDeniedError, DBAPIError):
        await callback.answer(FAILED, show_alert=True)


async def upload_start(message: Message, state: FSMContext) -> None:
    if not private_direct(message):
        return
    await state.set_state(MaterialsNavigation.upload)
    await message.answer(
        "Отправьте PDF, Excel или изображение до 20 МБ. "
        "Для оригинала отправляйте файл. Отмена: /mat_cancel."
    )


async def cancel_upload(message: Message, state: FSMContext) -> None:
    await state.set_state(None)
    await message.answer("Загрузка отменена.")


def attribution(message: Message) -> dict[str, object]:
    attachment = message.document or (message.photo[-1] if message.photo else None)
    return {
        "telegram_sender_id": message.from_user.id if message.from_user else None,
        "sender_chat_id": message.sender_chat.id if message.sender_chat else None,
        "forwarded": message.forward_origin is not None,
        "kind": "original_file"
        if message.document
        else "compressed_photo"
        if message.photo
        else "message",
        "file_id": attachment.file_id if attachment else None,
        "file_unique_id": attachment.file_unique_id if attachment else None,
        "media_group_id": message.media_group_id,
        "thread_id": message.message_thread_id,
        "received_at": message.date.isoformat(),
        "caption": (message.caption or message.text or "")[:1000],
        "reply_to": message.reply_to_message.message_id if message.reply_to_message else None,
    }


async def upload(message: Message, state: FSMContext, principal: Principal, bot: Bot) -> None:
    try:
        attachment = message.document or (message.photo[-1] if message.photo else None)
        if not private_direct(message) or attachment is None:
            raise ValueError("Untrusted document")
        if attachment.file_size is not None and not 0 < attachment.file_size <= TELEGRAM_LIMIT:
            raise ValueError("Attachment size")
        scope = await scope_from(state)
        actor, chat, identity = principal.user_id, message.chat.id, message.message_id
        async with session_scope() as session:
            result = await private_replay(session, actor, scope, chat, identity)
        if result is None:
            with _LimitedBuffer(TELEGRAM_LIMIT) as buffer:
                await bot.download(attachment.file_id, destination=buffer, timeout=30)
                data = buffer.getvalue()
            async with session_scope() as session:
                result = await private_submit(
                    session, actor, scope, chat, identity, attribution(message), data
                )
        await message.answer(
            f"Документ {result['id']}\n{STATUS.get(str(result['status']), 'Статус недоступен')}"
        )
    except (ValueError, AccessDeniedError, DBAPIError, TelegramAPIError, TimeoutError, OSError):
        await message.answer(FAILED)


async def group_message(message: Message) -> None:
    if message.chat.type not in {"group", "supergroup"}:
        return
    if message.text and message.text.startswith("/"):
        return
    source = attribution(message)
    reply = message.reply_to_message.message_id if message.reply_to_message else None
    try:
        async with session_scope() as session:
            await stage(session, message.chat.id, message.message_id, source, reply)
    except DBAPIError:
        # Never publish group intake errors.
        return


def build_materials_router() -> Router:
    main = Router(name="materials")
    private = Router(name="materials_private")
    private.message.filter(F.chat.type == "private")
    private.message.middleware(TelegramAuthorizationMiddleware())
    private.callback_query.middleware(TelegramAuthorizationMiddleware())
    for name, handler in (
        ("materials", menu),
        ("mat_commands", forms),
        ("mat_scope", select_scope),
        ("mat_read", show),
        ("mat_do", propose),
        ("mat_upload", upload_start),
        ("mat_cancel", cancel_upload),
    ):
        private.message.register(handler, Command(name))
    private.message.register(upload, MaterialsNavigation.upload, F.document | F.photo)
    private.callback_query.register(decide, F.data.startswith("mat:"))
    main.include_router(private)
    main.message.register(
        group_message,
        F.chat.type.in_({"group", "supergroup"}),
        lambda message: not message.text or not message.text.startswith("/"),
    )
    return main

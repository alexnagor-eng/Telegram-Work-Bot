"""Private-chat aiogram FSM for M06 production fact input."""

from __future__ import annotations

from collections.abc import Buffer
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from telegram_work_bot.bot.auth import TelegramAuthorizationMiddleware
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.security.access import Principal
from telegram_work_bot.work_reports.schemas import (
    CancelDraftCommand,
    CreateDraftCommand,
    EligibleWorkItemsQuery,
    SubmitCommand,
    UpdateDraftCommand,
)
from telegram_work_bot.work_reports.service import WorkReportService

PRIVATE_ONLY = "Ввод производственного факта доступен только в личном чате с ботом."  # noqa: RUF001
FAILED = "Операция недоступна или данные устарели. Запустите /fact повторно."


class _LimitedBuffer(BytesIO):
    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit

    def write(self, data: Buffer, /) -> int:
        if self.tell() + memoryview(data).nbytes > self.limit:
            raise ValueError("Photo exceeds configured size limit")
        return super().write(data)


class FactStates(StatesGroup):
    cancel_draft = State()
    select_object = State()
    select_location = State()
    select_section = State()
    select_system = State()
    select_item = State()
    performed_on = State()
    quantity = State()
    crew_size = State()
    labor_hours = State()
    crew_name = State()
    comment = State()
    photos = State()
    duplicate = State()
    submit = State()


def _keyboard(rows: list[tuple[str, str]], prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label[:64], callback_data=f"fact:{prefix}:{identifier}")]
            for identifier, label in rows
        ]
    )


def _action_key(message: Message, action: str) -> UUID:
    sender = message.from_user.id if message.from_user is not None else 0
    return uuid5(
        NAMESPACE_URL, f"telegram:{sender}:{message.chat.id}:{message.message_id}:{action}"
    )


def _callback_message(callback: CallbackQuery) -> Message | None:
    return callback.message if isinstance(callback.message, Message) else None


async def _eligible(principal: Principal, data: dict[str, Any]) -> list[dict[str, object]]:
    async with session_scope() as session:
        service = WorkReportService()
        rows: list[dict[str, object]] = []
        offset = 0
        while offset < 10_000:
            query = EligibleWorkItemsQuery(
                object_id=data.get("object_id"),
                location_id=data.get("location_id"),
                section_id=data.get("section_id"),
                system_id=data.get("system_id"),
                limit=200,
                offset=offset,
            )
            page = await service.list_eligible_work_items(session, principal, query)
            rows.extend(page)
            if len(page) < 200:
                break
            offset += len(page)
        return rows


async def _show_dimension(
    message: Message,
    state: FSMContext,
    principal: Principal,
    dimension: str,
    prompt: str,
) -> None:
    data = await state.get_data()
    rows = await _eligible(principal, data)
    values = {
        cast(str, row[f"{dimension}_id"]): cast(str, row[f"{dimension}_name"]) for row in rows
    }
    if not values:
        await message.answer("Нет доступных активных производственных позиций.")
        await state.clear()
        return
    await message.answer(prompt, reply_markup=_keyboard(sorted(values.items()), dimension))


async def fact_start(message: Message, state: FSMContext, principal: Principal) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    async with session_scope() as session:
        draft = await WorkReportService().latest_own_draft(session, principal)
    await state.clear()
    if draft is not None:
        await state.update_data(pending_draft_id=draft["id"])
        await message.answer(
            "Найден сохраненный черновик. Продолжить его или начать новый?",  # noqa: RUF001
            reply_markup=_keyboard(
                [
                    ("resume", "Продолжить черновик"),
                    ("new", "Начать новый"),
                    ("cancel", "Отменить сохраненный черновик"),
                ],
                "start",
            ),
        )
        return
    await state.set_state(FactStates.select_object)
    await _show_dimension(message, state, principal, "object", "Выберите объект:")


async def fact_cancel(message: Message, state: FSMContext) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    await state.clear()
    await message.answer("Диалог остановлен. Сохраненный черновик не отменен.")


async def fact_callback(
    callback: CallbackQuery,
    state: FSMContext,
    principal: Principal,
) -> None:
    message = _callback_message(callback)
    if message is None or message.chat.type != "private":
        await callback.answer(PRIVATE_ONLY, show_alert=True)
        return
    parts = (callback.data or "").split(":", maxsplit=2)
    if len(parts) != 3 or parts[0] != "fact":
        await callback.answer(FAILED, show_alert=True)
        return
    action, value = parts[1], parts[2]
    try:
        selection_states = {
            "object": FactStates.select_object,
            "location": FactStates.select_location,
            "section": FactStates.select_section,
            "system": FactStates.select_system,
            "item": FactStates.select_item,
        }
        if action in selection_states:
            data = await state.get_data()
            if (
                await state.get_state() != selection_states[action].state
                or data.get("report_id") is not None
            ):
                raise ValueError
        if action == "start":
            if value == "resume":
                data = await state.get_data()
                identifier = UUID(cast(str, data["pending_draft_id"]))
                async with session_scope() as session:
                    report = await WorkReportService().get_report(session, principal, identifier)
                await state.set_state(FactStates.photos)
                await state.update_data(
                    report_id=report["id"],
                    lock_version=report["lock_version"],
                    duplicate_acknowledgement=None,
                )
                await message.answer(
                    "Черновик открыт. Выберите действие.",
                    reply_markup=_keyboard(
                        [("start", "Редактировать поля"), ("show", "Проверить")], "resume"
                    ),
                )
            elif value == "new":
                await state.clear()
                await state.set_state(FactStates.select_object)
                await _show_dimension(message, state, principal, "object", "Выберите объект:")
            elif value == "cancel":
                data = await state.get_data()
                if (
                    await state.get_state() not in {None, FactStates.cancel_draft.state}
                    or data.get("report_id") is not None
                ):
                    raise ValueError
                identifier = UUID(cast(str, data["pending_draft_id"]))
                confirmation = await message.answer(
                    "Подтвердите отмену сохраненного черновика.",
                    reply_markup=_keyboard([(str(identifier), "Отменить черновик")], "cancel"),
                )
                await state.update_data(cancel_message_id=confirmation.message_id)
                await state.set_state(FactStates.cancel_draft)
            else:
                raise ValueError
        elif action in {"object", "location", "section", "system"}:
            identifier = UUID(value)
            data = await state.get_data()
            rows = await _eligible(principal, data)
            if not any(row[f"{action}_id"] == str(identifier) for row in rows):
                raise ValueError
            await state.update_data({f"{action}_id": identifier})
            sequence = {
                "object": (FactStates.select_location, "location", "Выберите локацию:"),
                "location": (FactStates.select_section, "section", "Выберите раздел:"),
                "section": (FactStates.select_system, "system", "Выберите систему:"),
            }
            if action in sequence:
                target, dimension, prompt = sequence[action]
                await state.set_state(target)
                await _show_dimension(message, state, principal, dimension, prompt)
            else:
                rows = await _eligible(principal, await state.get_data())
                choices = [
                    (
                        cast(str, row["allocation_id"]),
                        f"{row['registry_code']}: {row['name']}",
                    )
                    for row in rows
                ]
                await state.set_state(FactStates.select_item)
                await message.answer(
                    "Выберите производственную позицию:",
                    reply_markup=_keyboard(choices, "item"),
                )
        elif action == "item":
            allocation_id = UUID(value)
            rows = await _eligible(principal, await state.get_data())
            row = next((item for item in rows if item["allocation_id"] == str(allocation_id)), None)
            if row is None:
                raise ValueError
            await state.update_data(
                allocation_id=allocation_id,
                contractor_organization_id=row["contractor_organization_id"],
                unit_symbol=row["unit_symbol"],
            )
            await state.set_state(FactStates.performed_on)
            await message.answer("Введите дату выполнения в формате ГГГГ-ММ-ДД:")  # noqa: RUF001
        elif action == "resume" and value == "start":
            await state.set_state(FactStates.performed_on)
            await message.answer("Введите дату выполнения в формате ГГГГ-ММ-ДД:")  # noqa: RUF001
        elif action == "resume" and value == "show":
            await _preview(message, state, principal)
        elif action == "review":
            await _preview(message, state, principal)
        elif action == "remove":
            data = await state.get_data()
            identifier = UUID(cast(str, data["report_id"]))
            async with session_scope() as session:
                await WorkReportService().remove_draft_photo(
                    session,
                    principal,
                    identifier,
                    UUID(value),
                    expected_lock_version=cast(int, data["lock_version"]),
                )
                payload = await WorkReportService().get_report(session, principal, identifier)
            await state.update_data(
                lock_version=payload["lock_version"], duplicate_acknowledgement=None
            )
            await _preview(message, state, principal)
        elif action == "duplicate":
            identifier = UUID(value)
            data = await state.get_data()
            warning_token = data.get("duplicate_warning_token")
            if (
                await state.get_state() != FactStates.duplicate.state
                or str(identifier) != data.get("report_id")
                or str(identifier) != data.get("duplicate_warning_report_id")
                or message.message_id != data.get("duplicate_message_id")
                or not isinstance(warning_token, str)
                or not warning_token
            ):
                raise ValueError
            await state.update_data(duplicate_acknowledgement=warning_token)
            await _preview(message, state, principal)
        elif action == "submit":
            data = await state.get_data()
            identifier = UUID(cast(str, data["report_id"]))
            if await state.get_state() != FactStates.submit.state or value != str(identifier):
                raise ValueError
            async with session_scope() as session:
                submitted, _ = await WorkReportService().submit(
                    session,
                    principal,
                    identifier,
                    SubmitCommand(
                        expected_lock_version=cast(int, data["lock_version"]),
                        duplicate_acknowledgement=cast(
                            str | None, data.get("duplicate_acknowledgement")
                        ),
                        confirm=True,
                    ),
                    uuid5(NAMESPACE_URL, f"telegram-submit:{callback.id}:{identifier}"),
                )
            await state.clear()
            await message.answer(f"Факт отправлен. Статус: {submitted.status}.")
        elif action == "cancel":
            identifier = UUID(value)
            data = await state.get_data()
            if (
                await state.get_state() != FactStates.cancel_draft.state
                or str(identifier) != data.get("pending_draft_id")
                or message.message_id != data.get("cancel_message_id")
                or data.get("report_id") is not None
            ):
                raise ValueError
            async with session_scope() as session:
                payload = await WorkReportService().get_report(session, principal, identifier)
                await WorkReportService().cancel_draft(
                    session,
                    principal,
                    identifier,
                    CancelDraftCommand(
                        expected_lock_version=cast(int, payload["lock_version"]), confirm=True
                    ),
                    uuid5(NAMESPACE_URL, f"telegram-cancel:{callback.id}:{identifier}"),
                )
            await state.clear()
            await message.answer("Сохраненный черновик отменен.")
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError, PermissionError, LookupError, RuntimeError):
        await callback.answer(FAILED, show_alert=True)
        return
    await callback.answer()


async def _preview(message: Message, state: FSMContext, principal: Principal) -> None:
    data = await state.get_data()
    identifier = UUID(cast(str, data["report_id"]))
    async with session_scope() as session:
        work_reports = WorkReportService()
        controls = await work_reports.preview_controls(session, principal, identifier)
        report = await work_reports.get_report(session, principal, identifier)
    duplicates = cast(list[str], controls["duplicate_report_ids"])
    acknowledgement = cast(str | None, controls["duplicate_acknowledgement"])
    if duplicates and (
        acknowledgement is None or data.get("duplicate_acknowledgement") != acknowledgement
    ):
        await state.set_state(FactStates.duplicate)
        await state.update_data(
            duplicate_acknowledgement=None,
            duplicate_warning_report_id=str(identifier),
            duplicate_warning_token=acknowledgement,
            duplicate_message_id=None,
        )
        confirmation = await message.answer(
            f"Возможный дубль ({len(duplicates)}). Требуется подтверждение.",
            reply_markup=_keyboard([(str(identifier), "Подтверждаю возможный дубль")], "duplicate"),
        )
        await state.update_data(duplicate_message_id=confirmation.message_id)
        return
    await state.set_state(FactStates.submit)
    await state.update_data(
        duplicate_acknowledgement=acknowledgement if duplicates else None,
        duplicate_warning_report_id=None,
        duplicate_warning_token=None,
        duplicate_message_id=None,
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"Удалить фото {index}",
                    callback_data=f"fact:remove:{photo['id']}",
                )
            ]
            for index, photo in enumerate(cast(list[dict[str, object]], report["photos"]), start=1)
        ]
        + [
            [
                InlineKeyboardButton(
                    text="Отправить факт",
                    callback_data=f"fact:submit:{identifier}",
                )
            ]
        ]
    )
    await message.answer(
        "Расчет: план {effective_plan}, зарезервировано {reserved_quantity}, итоговый статус "
        "{target_status}. Подтвердите отправку.".format(**controls),
        reply_markup=markup,
    )


async def fact_text(
    message: Message,
    state: FSMContext,
    principal: Principal,
) -> None:
    if message.chat.type != "private" or message.text is None:
        if message.chat.type != "private":
            await message.answer(PRIVATE_ONLY)
        return
    current = await state.get_state()
    data = await state.get_data()
    try:
        if current == FactStates.performed_on.state:
            performed_on = date.fromisoformat(message.text.strip())
            await state.update_data(performed_on=performed_on.isoformat())
            await state.set_state(FactStates.quantity)
            unit_symbol = data.get("unit_symbol")
            quantity_prompt = (
                f"Введите количество ({unit_symbol}):"
                if unit_symbol is not None
                else "Введите количество:"
            )
            await message.answer(quantity_prompt)
            return
        if current == FactStates.quantity.state:
            quantity = Decimal(message.text.strip())
            async with session_scope() as session:
                work_reports = WorkReportService()
                if data.get("report_id"):
                    report = await work_reports.update_draft(
                        session,
                        principal,
                        UUID(cast(str, data["report_id"])),
                        UpdateDraftCommand(
                            expected_lock_version=cast(int, data["lock_version"]),
                            performed_on=date.fromisoformat(cast(str, data["performed_on"])),
                            quantity=quantity,
                        ),
                    )
                else:
                    command = CreateDraftCommand(
                        allocation_id=cast(UUID, data["allocation_id"]),
                        performed_on=date.fromisoformat(cast(str, data["performed_on"])),
                        quantity=quantity,
                        contractor_organization_id=(
                            UUID(cast(str, data["contractor_organization_id"]))
                            if data.get("contractor_organization_id")
                            else None
                        ),
                    )
                    report, _ = await work_reports.create_draft(
                        session, principal, command, _action_key(message, "create")
                    )
            await state.update_data(
                report_id=str(report.id),
                lock_version=report.lock_version,
                duplicate_acknowledgement=None,
            )
            await state.set_state(FactStates.crew_size)
            await message.answer("Введите число работников или '-' если не указано:")
            return
        updates: dict[str, object]
        next_state: State
        prompt: str
        if current == FactStates.crew_size.state:
            updates = {"crew_size": None if message.text.strip() == "-" else int(message.text)}
            next_state, prompt = FactStates.labor_hours, "Введите человеко-часы или '-':"
        elif current == FactStates.labor_hours.state:
            updates = {
                "labor_hours": None
                if message.text.strip() == "-"
                else Decimal(message.text.strip())
            }
            next_state, prompt = FactStates.crew_name, "Введите название бригады или '-':"
        elif current == FactStates.crew_name.state:
            updates = {"crew_name": None if message.text.strip() == "-" else message.text}
            next_state, prompt = FactStates.comment, "Введите комментарий или '-':"
        elif current == FactStates.comment.state:
            updates = {"comment": None if message.text.strip() == "-" else message.text}
            next_state, prompt = FactStates.photos, "Добавьте до 10 фото или нажмите «Проверить»."
        else:
            return
        identifier = UUID(cast(str, data["report_id"]))
        async with session_scope() as session:
            report = await WorkReportService().update_draft(
                session,
                principal,
                identifier,
                UpdateDraftCommand(
                    expected_lock_version=cast(int, data["lock_version"]), **updates
                ),
            )
        await state.update_data(lock_version=report.lock_version, duplicate_acknowledgement=None)
        await state.set_state(next_state)
        markup = (
            _keyboard([("show", "Проверить")], "review")
            if next_state == FactStates.photos
            else None
        )
        await message.answer(prompt, reply_markup=markup)
    except (
        InvalidOperation,
        KeyError,
        TypeError,
        ValueError,
        PermissionError,
        LookupError,
        RuntimeError,
    ):
        await message.answer(FAILED)


async def fact_photo(
    message: Message,
    state: FSMContext,
    principal: Principal,
    bot: Bot,
) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    data = await state.get_data()
    candidate = message.photo[-1] if message.photo else message.document
    if candidate is None:
        return
    if (
        candidate.file_size is not None
        and candidate.file_size > WorkReportService().settings.work_report_photo_max_bytes
    ):
        await message.answer("Файл превышает допустимый размер.")
        return
    try:
        buffer = _LimitedBuffer(WorkReportService().settings.work_report_photo_max_bytes)
        await bot.download(candidate.file_id, destination=buffer)
        identifier = UUID(cast(str, data["report_id"]))
        async with session_scope() as session:
            _, replay = await WorkReportService().attach_photo(
                session,
                principal,
                identifier,
                buffer.getvalue(),
                _action_key(message, f"photo:{candidate.file_unique_id}"),
                telegram_file_id=candidate.file_id,
                telegram_file_unique_id=candidate.file_unique_id,
                caption=message.caption,
            )
            report = await WorkReportService().get_report(session, principal, identifier)
        await state.update_data(lock_version=report["lock_version"], duplicate_acknowledgement=None)
        await message.answer(
            "Фото уже учтено." if replay else "Фото добавлено.",
            reply_markup=_keyboard([("show", "Проверить")], "review"),
        )
    except (KeyError, TypeError, ValueError, PermissionError, LookupError, RuntimeError):
        await message.answer(FAILED)


def build_work_report_router() -> Router:
    from telegram_work_bot.bot.fact_import import (
        ExcelFactStates,
        excel_callback,
        excel_cancel,
        excel_upload,
        fact_menu,
    )

    router = Router(name="m06-work-reports")
    middleware = TelegramAuthorizationMiddleware()
    router.message.outer_middleware(middleware)
    router.callback_query.outer_middleware(middleware)
    router.message.register(fact_menu, Command("fact"))
    router.message.register(
        excel_cancel,
        Command("cancel"),
        StateFilter(ExcelFactStates.menu, ExcelFactStates.upload, ExcelFactStates.confirm),
    )
    router.callback_query.register(excel_callback, F.data.startswith("excel:"))
    router.message.register(excel_upload, ExcelFactStates.upload)
    router.message.register(fact_cancel, Command("cancel"))
    router.callback_query.register(fact_callback, F.data.startswith("fact:"))
    router.message.register(fact_photo, FactStates.photos, F.photo | F.document)
    router.message.register(fact_text)
    return router

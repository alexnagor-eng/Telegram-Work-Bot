"""Private-chat aiogram FSM for M07 approval review."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from telegram_work_bot.approvals.schemas import CorrectionCommand, DecisionCommand, StepCommand
from telegram_work_bot.approvals.service import ApprovalService
from telegram_work_bot.bot.auth import TelegramAuthorizationMiddleware
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.security.access import Principal
from telegram_work_bot.work_reports.service import WorkReportService

PRIVATE_ONLY = "Согласование доступно только в личном чате с ботом."  # noqa: RUF001
FAILED = "Операция недоступна или данные устарели. Запустите /review повторно."
PAGE_SIZE = 10


class ReviewStates(StatesGroup):
    queue = State()
    detail = State()
    partial_quantity = State()
    decision_comment = State()
    confirm = State()
    entry_quantity = State()
    entry_reason = State()
    entry_confirm = State()
    entry_submit = State()


def _keyboard(rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label[:64], callback_data=callback)]
            for callback, label in rows
        ]
    )


def _callback_message(callback: CallbackQuery) -> Message | None:
    return callback.message if isinstance(callback.message, Message) else None


def _logical_key(callback: CallbackQuery) -> UUID:
    message = _callback_message(callback)
    message_id = message.message_id if message is not None else 0
    chat_id = message.chat.id if message is not None else 0
    sender = callback.from_user.id
    return uuid5(
        NAMESPACE_URL,
        f"telegram-review:{sender}:{chat_id}:{message_id}:{callback.data or ''}",
    )


def _identity_token(*values: object) -> str:
    return uuid5(NAMESPACE_URL, ":".join(str(value) for value in values)).hex[:16]


def _versions(detail: dict[str, object]) -> dict[str, object]:
    return {
        "expected_target_version": cast(int, detail["expected_target_version"]),
        "expected_route_version": cast(int, detail["expected_route_version"]),
        "expected_step_version": cast(int, detail["expected_step_version"]),
    }


def _snapshot(detail: dict[str, object]) -> dict[str, object]:
    return {
        "route_id": cast(str, detail["route_id"]),
        "step_id": cast(str, detail["step_id"]),
        **_versions(detail),
    }


def _snapshot_token(detail_or_snapshot: dict[str, object]) -> str:
    snapshot = (
        detail_or_snapshot
        if "expected_target_version" in detail_or_snapshot and "steps" not in detail_or_snapshot
        else _snapshot(detail_or_snapshot)
    )
    return _identity_token(
        snapshot["route_id"],
        snapshot["step_id"],
        snapshot["expected_target_version"],
        snapshot["expected_route_version"],
        snapshot["expected_step_version"],
    )


def _entry_token(report_id: UUID, kind: str, command: CorrectionCommand) -> str:
    return _identity_token(
        report_id,
        kind,
        command.expected_target_version,
        command.expected_effective_state or "revision",
    )


def _matches(detail: dict[str, object], snapshot: dict[str, object]) -> bool:
    return _snapshot(detail) == snapshot


def _current_step(detail: dict[str, object]) -> dict[str, object]:
    identifier = cast(str, detail["step_id"])
    for row in cast(list[dict[str, object]], detail["steps"]):
        if row["id"] == identifier:
            return row
    raise ValueError("Current approval step is absent")


def _detail_text(detail: dict[str, object]) -> str:
    report = cast(dict[str, object], detail["report"])
    item = cast(dict[str, object], detail["work_item"])
    target = "Корректировка" if detail["target_type"] == "CORRECTION" else "Производственный факт"
    lines = [
        target,
        f"Позиция: {item['registry_code']} — {item['name']}",
        f"Дата: {report['performed_on']}",
        f"Количество: {report['quantity']}",
        f"Статус: {report['status']}",
        f"Этап: {detail['current_step']} из {len(cast(list[object], detail['steps']))}",
    ]
    if item.get("characteristic"):
        lines.append(f"Характеристика: {item['characteristic']}")
    if report.get("comment"):
        lines.append(f"Комментарий: {report['comment']}")
    if "labor_hours" in report:
        lines.append(f"Человеко-часы: {report['labor_hours']}")
    if "contractor_organization_id" in report:
        lines.append(f"Подрядчик: {report['contractor_organization_id']}")
    if detail["target_type"] == "CORRECTION":
        correction = cast(dict[str, object], detail["correction"])
        lines.extend(
            [
                f"Версия корректировки: {correction['version_number']}",
                f"Исправленное количество: {correction['quantity']}",
            ]
        )
    photos = (
        [
            row
            for row in cast(
                list[dict[str, object]],
                cast(dict[str, object], detail["correction"]).get("evidence", []),
            )
            if row.get("action") != "REMOVE"
        ]
        if detail["target_type"] == "CORRECTION"
        else cast(list[dict[str, object]], report.get("photos", []))
    )
    lines.append(f"Фото: {len(photos)}")
    return "\n".join(lines)[:4000]


def _detail_buttons(detail: dict[str, object]) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    route_id = cast(str, detail["route_id"])
    if detail["target_type"] == "CORRECTION":
        correction = cast(dict[str, object], detail["correction"])
        evidence = [
            row
            for row in cast(list[dict[str, object]], correction.get("evidence", []))
            if row.get("action") != "REMOVE"
        ]
        for index, row in enumerate(evidence, 1):
            token = _identity_token(route_id, detail["correction_id"], row["id"])
            rows.append((f"review:e:{UUID(route_id).hex}:{token}", f"Фото {index}"))
    else:
        report = cast(dict[str, object], detail["report"])
        photos = cast(list[dict[str, object]], report.get("photos", []))
        for index, photo in enumerate(photos, 1):
            token = _identity_token(route_id, detail["report_id"], photo["id"])
            rows.append((f"review:p:{UUID(route_id).hex}:{token}", f"Фото {index}"))
    labels = {
        "CLAIM": "Взять в работу",
        "APPROVE": "Согласовать полностью",
        "PARTIAL_APPROVE": "Согласовать частично",
        "REVISION_REQUIRED": "Вернуть на доработку",
        "REJECT": "Отклонить",
    }
    token = _snapshot_token(detail)
    route_hex = UUID(route_id).hex
    callbacks = {
        "CLAIM": f"review:claim:{route_hex}:{token}",
        "APPROVE": f"review:a:{route_hex}:{token}:a",
        "PARTIAL_APPROVE": f"review:a:{route_hex}:{token}:p",
        "REVISION_REQUIRED": f"review:a:{route_hex}:{token}:v",
        "REJECT": f"review:a:{route_hex}:{token}:r",
    }
    rows.extend(
        (callbacks[action], labels[action]) for action in cast(list[str], detail["allowed_actions"])
    )
    rows.append(("review:page:0", "К списку"))  # noqa: RUF001
    return rows


async def _show_queue(
    message: Message,
    state: FSMContext,
    principal: Principal,
    offset: int,
) -> None:
    async with session_scope() as session:
        tasks = await ApprovalService().list_tasks(
            session, principal, limit=PAGE_SIZE, offset=offset
        )
    route_ids = [cast(str, task["route_id"]) for task in tasks]
    await state.set_state(ReviewStates.queue)
    previous = await state.get_data()
    await state.update_data(
        queue_route_ids=route_ids,
        queue_offset=offset,
        selected=None,
        selected_token=None,
        pending=None,
        entry=None,
        command_cache=previous.get("command_cache", {}),
    )
    if not tasks:
        await message.answer("Доступных задач согласования нет.")
        return
    rows = [
        (
            f"review:open:{UUID(cast(str, task['route_id'])).hex}",
            f"{task['report_status']} · этап {task['current_step']}",
        )
        for task in tasks
    ]
    if offset:
        rows.append((f"review:page:{max(0, offset - PAGE_SIZE)}", "Предыдущая страница"))
    if len(tasks) == PAGE_SIZE:
        rows.append((f"review:page:{offset + PAGE_SIZE}", "Следующая страница"))
    await message.answer("Задачи согласования:", reply_markup=_keyboard(rows))


async def _show_detail(
    message: Message,
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
) -> dict[str, object]:
    async with session_scope() as session:
        detail = await ApprovalService().get_task(session, principal, route_id)
    await _render_detail(message, state, detail)
    return detail


async def _render_detail(
    message: Message,
    state: FSMContext,
    detail: dict[str, object],
) -> None:
    previous = await state.get_data()
    await state.set_state(ReviewStates.detail)
    await state.update_data(
        selected=_snapshot(detail),
        selected_token=_snapshot_token(detail),
        pending=None,
        entry=None,
        command_cache=previous.get("command_cache", {}),
    )
    await message.answer(_detail_text(detail), reply_markup=_keyboard(_detail_buttons(detail)))


async def review_start(message: Message, state: FSMContext, principal: Principal) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    await state.clear()
    try:
        await _show_queue(message, state, principal, 0)
    except (KeyError, TypeError, ValueError, PermissionError, LookupError, RuntimeError):
        await state.clear()
        await message.answer(FAILED)


async def review_cancel(message: Message, state: FSMContext) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    await state.clear()
    await message.answer("Согласование остановлено. Данные не изменены.")


async def _start_entry(
    message: Message,
    state: FSMContext,
    principal: Principal,
    kind: Literal["REVISION", "CORRECTION"],
) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    await state.clear()
    try:
        parts = (message.text or "").split()
        if len(parts) != 2:
            raise ValueError("Report id is required")
        report_id = UUID(parts[1])
        async with session_scope() as session:
            command = await ApprovalService().prepare_correction_entry(
                session,
                principal,
                report_id,
                kind,
                reason="Telegram entry",
            )
        await state.update_data(
            entry={
                "kind": kind,
                "report_id": str(report_id),
                "token": _entry_token(report_id, kind, command),
                "quantity": None,
                "reason": None,
            }
        )
        await state.set_state(ReviewStates.entry_quantity)
        await message.answer(
            f"Дата факта: {command.performed_on}. Текущее количество: {command.quantity}. "
            "Введите новое количество:"
        )
    except (KeyError, TypeError, ValueError, PermissionError, LookupError, RuntimeError):
        await state.clear()
        await message.answer(FAILED)


async def revision_start(message: Message, state: FSMContext, principal: Principal) -> None:
    await _start_entry(message, state, principal, "REVISION")


async def correction_start(message: Message, state: FSMContext, principal: Principal) -> None:
    await _start_entry(message, state, principal, "CORRECTION")


async def _prepare_entry_command(
    state: FSMContext,
    principal: Principal,
    *,
    reason: str,
    quantity: Decimal | None,
) -> tuple[dict[str, object], CorrectionCommand]:
    data = await state.get_data()
    entry = data.get("entry")
    if not isinstance(entry, dict):
        raise ValueError("No correction entry")
    report_id = UUID(cast(str, entry["report_id"]))
    kind = cast(Literal["REVISION", "CORRECTION"], entry["kind"])
    async with session_scope() as session:
        command = await ApprovalService().prepare_correction_entry(
            session,
            principal,
            report_id,
            kind,
            reason=reason,
            quantity=quantity,
        )
    if entry.get("token") != _entry_token(report_id, kind, command):
        raise ValueError("Stale correction entry")
    return cast(dict[str, object], entry), command


async def _create_entry(
    callback: CallbackQuery,
    message: Message,
    state: FSMContext,
    principal: Principal,
    report_id: UUID,
    token: str,
) -> None:
    data = await state.get_data()
    entry = data.get("entry")
    if (
        not isinstance(entry, dict)
        or entry.get("report_id") != str(report_id)
        or entry.get("token") != token
    ):
        raise ValueError("Stale correction entry")
    reason = cast(str, entry.get("reason"))
    quantity = Decimal(cast(str, entry.get("quantity")))
    entry, command = await _prepare_entry_command(
        state, principal, reason=reason, quantity=quantity
    )
    kind = cast(Literal["REVISION", "CORRECTION"], entry["kind"])
    async with session_scope() as session:
        approvals = ApprovalService()
        method = approvals.create_revision if kind == "REVISION" else approvals.create_correction
        created = await method(session, principal, report_id, command, _logical_key(callback))
    correction_id = UUID(cast(str, created["correction_id"]))
    version = cast(int, created["expected_target_version"])
    submit_token = _identity_token(report_id, correction_id, version, kind)
    await state.update_data(
        entry={
            **entry,
            "correction_id": str(correction_id),
            "correction_version": version,
            "submit_token": submit_token,
        }
    )
    await state.set_state(ReviewStates.entry_submit)
    await message.answer(
        "Черновик исправления создан. Подтвердите отправку.",
        reply_markup=_keyboard(
            [
                (
                    f"review:submit:{correction_id.hex}:{submit_token}",
                    "Отправить",
                ),
                ("review:page:0", "Отмена"),
            ]
        ),
    )


async def _submit_entry(
    callback: CallbackQuery,
    message: Message,
    state: FSMContext,
    principal: Principal,
    correction_id: UUID,
    token: str,
) -> None:
    data = await state.get_data()
    entry = data.get("entry")
    if (
        not isinstance(entry, dict)
        or entry.get("correction_id") != str(correction_id)
        or entry.get("submit_token") != token
    ):
        raise ValueError("Stale correction submit")
    async with session_scope() as session:
        await ApprovalService().submit_correction(
            session,
            principal,
            correction_id,
            cast(int, entry["correction_version"]),
            _logical_key(callback),
        )
    await state.set_state(ReviewStates.entry_submit)
    await message.answer("Исправление отправлено на согласование.")


async def _fail(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer(FAILED, show_alert=True)


async def _selected(state: FSMContext) -> dict[str, object]:
    data = await state.get_data()
    selected = data.get("selected")
    if not isinstance(selected, dict):
        raise ValueError("No selected approval")
    return cast(dict[str, object], selected)


async def _live_selected(
    state: FSMContext, principal: Principal
) -> tuple[dict[str, object], dict[str, object]]:
    selected = await _selected(state)
    async with session_scope() as session:
        detail = await ApprovalService().get_task(
            session, principal, UUID(cast(str, selected["route_id"]))
        )
    if not _matches(detail, selected):
        raise ValueError("Stale approval callback")
    return selected, detail


async def _live_bound(
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
    token: str,
) -> tuple[dict[str, object], dict[str, object]]:
    selected = await _selected(state)
    if selected["route_id"] != str(route_id) or _snapshot_token(selected) != token:
        raise ValueError("Stale approval callback")
    async with session_scope() as session:
        detail = await ApprovalService().get_task(session, principal, route_id)
    if not _matches(detail, selected) or _snapshot_token(detail) != token:
        raise ValueError("Stale approval callback")
    return selected, detail


async def _cached_request(
    state: FSMContext, callback: CallbackQuery, request: dict[str, object]
) -> dict[str, object]:
    data = await state.get_data()
    cache = cast(dict[str, dict[str, object]], data.get("command_cache", {}))
    cache_key = str(_logical_key(callback))
    if cache_key in cache:
        return cache[cache_key]
    cache = {**cache, cache_key: request}
    await state.update_data(command_cache=cache)
    return request


async def _claim(
    callback: CallbackQuery,
    message: Message,
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
    token: str,
) -> None:
    cache = cast(dict[str, dict[str, object]], (await state.get_data()).get("command_cache", {}))
    cached = cache.get(str(_logical_key(callback)))
    if cached is None:
        selected, _ = await _live_bound(state, principal, route_id, token)
        request = await _cached_request(
            state,
            callback,
            {
                "route_id": str(route_id),
                "step_id": selected["step_id"],
                "token": token,
                "command": _versions(selected),
            },
        )
    else:
        request = cached
        selected = await _selected(state)
        if (
            selected.get("route_id") != str(route_id)
            or request.get("route_id") != str(route_id)
            or request.get("token") != token
        ):
            raise ValueError("Stale approval callback")
    command = StepCommand(**cast(dict[str, object], request["command"]))
    async with session_scope() as session:
        approvals = ApprovalService()
        await approvals.claim_step(
            session,
            principal,
            UUID(cast(str, request["step_id"])),
            command,
            _logical_key(callback),
        )
        detail = await approvals.get_task(session, principal, route_id)
    await _render_detail(message, state, detail)


async def _select_action(
    callback: CallbackQuery,
    message: Message,
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
    token: str,
    action: str,
) -> None:
    selected, detail = await _live_bound(state, principal, route_id, token)
    mapped = {
        "a": "APPROVE",
        "p": "PARTIAL_APPROVE",
        "v": "REVISION_REQUIRED",
        "r": "REJECT",
    }
    decision = mapped.get(action)
    if decision is None or decision not in cast(list[str], detail["allowed_actions"]):
        raise ValueError("Unavailable decision")
    step = _current_step(detail)
    overplan = step["step_kind"] == "OVERPLAN" and decision == "APPROVE"
    correction = cast(dict[str, object] | None, detail.get("correction"))
    correction_comment = bool(
        correction and correction.get("kind") == "CORRECTION" and decision == "APPROVE"
    )
    await state.update_data(
        pending={
            "route_id": str(route_id),
            "step_id": selected["step_id"],
            "token": token,
            "snapshot": selected,
            "action": decision,
            "overplan": overplan,
            "approved_quantity": None,
            "comment": None,
        }
    )
    if decision == "PARTIAL_APPROVE":
        await state.set_state(ReviewStates.partial_quantity)
        await message.answer("Введите согласованное количество:")
    elif decision in {"REVISION_REQUIRED", "REJECT"} or overplan or correction_comment:
        await state.set_state(ReviewStates.decision_comment)
        if overplan:
            snapshot = cast(dict[str, object], detail["report"]).get("overplan_quantity")
            await message.answer(
                f"Превышение при подаче: {snapshot}. Текущее превышение будет повторно "
                "пересчитано сервисом под блокировкой. Введите обязательный комментарий:"
            )
        elif correction_comment:
            await message.answer("Введите обязательный комментарий к корректировке:")
        else:
            await message.answer("Введите обязательный комментарий:")
    else:
        await _ask_confirmation(message, state)


async def _ask_confirmation(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    pending = data.get("pending")
    if not isinstance(pending, dict):
        raise ValueError("No pending approval")
    await state.set_state(ReviewStates.confirm)
    await message.answer(
        "Подтвердите решение.",
        reply_markup=_keyboard(
            [
                (
                    f"review:confirm:{UUID(cast(str, pending['route_id'])).hex}:{pending['token']}",
                    "Подтвердить",
                ),
                ("review:page:0", "Отмена"),
            ]
        ),
    )


async def _confirm(
    callback: CallbackQuery,
    message: Message,
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
    token: str,
) -> None:
    data = await state.get_data()
    pending = data.get("pending")
    if not isinstance(pending, dict):
        raise ValueError("No pending approval")
    if pending.get("route_id") != str(route_id) or pending.get("token") != token:
        raise ValueError("Stale approval callback")
    cache = cast(dict[str, dict[str, object]], data.get("command_cache", {}))
    request = cache.get(str(_logical_key(callback)))
    if request is None:
        selected, _ = await _live_bound(state, principal, route_id, token)
        if pending.get("step_id") != selected["step_id"]:
            raise ValueError("Stale approval callback")
        request = await _cached_request(
            state,
            callback,
            {
                "route_id": str(route_id),
                "step_id": selected["step_id"],
                "token": token,
                "command": {
                    **_versions(selected),
                    "action": pending["action"],
                    "approved_quantity": pending.get("approved_quantity"),
                    "comment": pending.get("comment"),
                    "accept_overplan": bool(pending.get("overplan")),
                },
            },
        )
    elif request.get("route_id") != str(route_id) or request.get("token") != token:
        raise ValueError("Stale approval callback")
    command = DecisionCommand(**cast(dict[str, object], request["command"]))
    async with session_scope() as session:
        await ApprovalService().decide_step(
            session,
            principal,
            UUID(cast(str, request["step_id"])),
            command,
            _logical_key(callback),
        )
    await state.set_state(ReviewStates.confirm)
    await message.answer("Решение сохранено. Для обновления списка запустите /review.")


async def _photo(
    message: Message,
    state: FSMContext,
    principal: Principal,
    route_id: UUID,
    token: str,
    *,
    correction_evidence: bool,
) -> None:
    navigation = await _selected(state)
    selected, detail = await _live_bound(state, principal, route_id, _snapshot_token(navigation))
    if correction_evidence:
        if detail["target_type"] != "CORRECTION":
            raise ValueError("Forged evidence")
        correction = cast(dict[str, object], detail["correction"])
        evidence_id = next(
            (
                UUID(cast(str, row["id"]))
                for row in cast(list[dict[str, object]], correction.get("evidence", []))
                if row.get("action") != "REMOVE"
                and _identity_token(route_id, detail["correction_id"], row["id"]) == token
            ),
            None,
        )
        if evidence_id is None:
            raise ValueError("Forged evidence")
    else:
        if detail["target_type"] != "WORK_REPORT":
            raise ValueError("Forged photo")
        report = cast(dict[str, object], detail["report"])
        photo_id = next(
            (
                UUID(cast(str, photo["id"]))
                for photo in cast(list[dict[str, object]], report.get("photos", []))
                if _identity_token(route_id, detail["report_id"], photo["id"]) == token
            ),
            None,
        )
        if photo_id is None:
            raise ValueError("Forged photo")
    async with session_scope() as session:
        if correction_evidence:
            content, content_type = await ApprovalService().read_correction_evidence(
                session, principal, route_id, cast(UUID, evidence_id)
            )
        else:
            content, content_type = await WorkReportService().read_photo(
                session,
                principal,
                UUID(cast(str, detail["report_id"])),
                cast(UUID, photo_id),
            )
    suffix = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(
        content_type, "bin"
    )
    await message.answer_photo(BufferedInputFile(content, filename=f"evidence.{suffix}"))
    await state.update_data(selected=selected)


async def review_callback(
    callback: CallbackQuery,
    state: FSMContext,
    principal: Principal,
) -> None:
    message = _callback_message(callback)
    if message is None or message.chat.type != "private":
        await callback.answer(PRIVATE_ONLY, show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) < 3 or parts[0] != "review":
        await _fail(callback, state)
        return
    action = parts[1]
    try:
        if action == "page" and len(parts) == 3:
            value = parts[2]
            offset = int(value)
            if offset < 0 or offset % PAGE_SIZE:
                raise ValueError
            await _show_queue(message, state, principal, offset)
        elif action == "open" and len(parts) == 3:
            value = parts[2]
            route_id = UUID(hex=value)
            data = await state.get_data()
            if str(route_id) not in cast(list[str], data.get("queue_route_ids", [])):
                raise ValueError("Forged queue route")
            await _show_detail(message, state, principal, route_id)
        elif action == "claim" and len(parts) == 4:
            await _claim(callback, message, state, principal, UUID(hex=parts[2]), parts[3])
        elif action == "a" and len(parts) == 5:
            await _select_action(
                callback, message, state, principal, UUID(hex=parts[2]), parts[3], parts[4]
            )
        elif action == "confirm" and len(parts) == 4:
            await _confirm(callback, message, state, principal, UUID(hex=parts[2]), parts[3])
        elif action in {"p", "e"} and len(parts) == 4:
            await _photo(
                message,
                state,
                principal,
                UUID(hex=parts[2]),
                parts[3],
                correction_evidence=action == "e",
            )
        elif action == "create" and len(parts) == 4:
            await _create_entry(callback, message, state, principal, UUID(hex=parts[2]), parts[3])
        elif action == "submit" and len(parts) == 4:
            await _submit_entry(callback, message, state, principal, UUID(hex=parts[2]), parts[3])
        else:
            raise ValueError("Unknown review callback")
    except (KeyError, TypeError, ValueError, PermissionError, LookupError, RuntimeError):
        await _fail(callback, state)
        return
    await callback.answer()


async def review_text(message: Message, state: FSMContext, principal: Principal) -> None:
    if message.chat.type != "private":
        await message.answer(PRIVATE_ONLY)
        return
    if message.text is None:
        return
    try:
        current = await state.get_state()
        if current == ReviewStates.entry_quantity.state:
            quantity = Decimal(message.text.strip())
            if not quantity.is_finite() or quantity <= 0:
                raise ValueError
            entry, _ = await _prepare_entry_command(
                state,
                principal,
                reason="Telegram entry",
                quantity=quantity,
            )
            await state.update_data(entry={**entry, "quantity": str(quantity)})
            await state.set_state(ReviewStates.entry_reason)
            await message.answer("Введите обязательную причину исправления:")
        elif current == ReviewStates.entry_reason.state:
            reason = message.text.strip()
            if not reason or len(reason) > 10000:
                raise ValueError
            data = await state.get_data()
            entry_data = data.get("entry")
            if not isinstance(entry_data, dict):
                raise ValueError
            quantity = Decimal(cast(str, entry_data.get("quantity")))
            entry, _ = await _prepare_entry_command(
                state,
                principal,
                reason=reason,
                quantity=quantity,
            )
            await state.update_data(entry={**entry, "reason": reason})
            await state.set_state(ReviewStates.entry_confirm)
            await message.answer(
                "Подтвердите создание исправления.",
                reply_markup=_keyboard(
                    [
                        (
                            f"review:create:{UUID(cast(str, entry['report_id'])).hex}:"
                            f"{entry['token']}",
                            "Создать",
                        ),
                        ("review:page:0", "Отмена"),
                    ]
                ),
            )
        elif current == ReviewStates.partial_quantity.state:
            quantity = Decimal(message.text.strip())
            if not quantity.is_finite() or quantity <= 0:
                raise ValueError
            await _live_selected(state, principal)
            data = await state.get_data()
            pending = data.get("pending")
            if not isinstance(pending, dict):
                raise ValueError
            await state.update_data(pending={**pending, "approved_quantity": str(quantity)})
            await state.set_state(ReviewStates.decision_comment)
            await message.answer("Введите обязательный комментарий:")
        elif current == ReviewStates.decision_comment.state:
            comment = message.text.strip()
            if not comment or len(comment) > 10000:
                raise ValueError
            await _live_selected(state, principal)
            data = await state.get_data()
            pending = data.get("pending")
            if not isinstance(pending, dict):
                raise ValueError
            await state.update_data(pending={**pending, "comment": comment})
            await _ask_confirmation(message, state)
    except (
        InvalidOperation,
        KeyError,
        TypeError,
        ValueError,
        PermissionError,
        LookupError,
        RuntimeError,
    ):
        await state.clear()
        await message.answer(FAILED)


def build_approval_router() -> Router:
    router = Router(name="m07-approvals")
    middleware = TelegramAuthorizationMiddleware()
    router.message.outer_middleware(middleware)
    router.callback_query.outer_middleware(middleware)
    router.message.register(review_start, Command("review"))
    router.message.register(review_cancel, Command("review_cancel"))
    router.message.register(revision_start, Command("revision"))
    router.message.register(correction_start, Command("correction"))
    router.callback_query.register(review_callback, F.data.startswith("review:"))
    router.message.register(review_text, ReviewStates.partial_quantity)
    router.message.register(review_text, ReviewStates.decision_comment)
    router.message.register(review_text, ReviewStates.entry_quantity)
    router.message.register(review_text, ReviewStates.entry_reason)
    return router

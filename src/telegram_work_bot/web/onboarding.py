"""Public request and activation forms, plus explicitly authorized admin decisions."""

from html import escape
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy import select

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.db.models import AccessRequest, Project
from telegram_work_bot.onboarding import service
from telegram_work_bot.security.access import AccessDeniedError
from telegram_work_bot.security.http import CsrfIdentity, CurrentIdentity, DbSession
from telegram_work_bot.security.user_management import SecurityConflictError, SecurityNotFoundError
from telegram_work_bot.web.pages import PageIdentity
from telegram_work_bot.web.shell import Crumb, render_page

MAX_BODY = 8192


class ActivationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=43, max_length=43)
    password: SecretStr = Field(min_length=12, max_length=1024)


def enabled() -> None:
    if not get_settings().access_requests_enabled:
        raise HTTPException(404, "Not found")


def admin(identity: CurrentIdentity) -> None:
    if not identity.principal.is_system_admin:
        raise HTTPException(403, "Access denied")


async def payload[T: BaseModel](request: Request, schema: type[T], *, public: bool = False) -> T:
    if public and request.headers.get("origin") != get_settings().access_public_url:
        raise HTTPException(403, "Origin not allowed")
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Request too large")
        body.extend(chunk)
    try:
        return schema.model_validate_json(body)
    except ValidationError:
        # Do not echo applicant data or activation credentials in errors.
        raise HTTPException(422, "Invalid fields") from None


def card(title: str, body: str, script: str) -> HTMLResponse:
    return HTMLResponse(
        f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} — Telegram Work Bot</title><link rel="stylesheet" href="/assets/app.css">
</head><body class="login-body"><main class="login-card"><h1>{escape(title)}</h1>
{body}<p id="access-message" role="status"></p><p><a href="/login">Вход в систему</a></p>
</main><script type="module" src="/assets/{script}"></script></body></html>""",
        headers={"Cache-Control": "no-store"},
    )


def result(data: dict[str, object], status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def build_access_router() -> APIRouter:
    router = APIRouter(include_in_schema=False)

    @router.get("/access-request")
    async def request_page() -> HTMLResponse:
        enabled()
        return card(
            "Запросить доступ",
            """<p>Заявка поступит администратору после подтверждения
Telegram. Указывайте только рабочие контактные данные, без паролей и документов.</p>
<form id="access-form">
<label>ФИО<input name="full_name" required maxlength="255" minlength="3"></label>
<label>Электронная почта (логин)<input name="email" type="email" required maxlength="320"></label>
<label>Организация<input name="organization" required maxlength="255"></label>
<label>Проект<input name="project_requested" required maxlength="255"></label>
<label>Для каких задач нужен доступ<textarea name="reason" required maxlength="1000"></textarea></label>
<button class="btn btn-primary">Продолжить в Telegram</button></form>""",
            "access-request.js",
        )

    @router.post("/access-request/submit")
    async def submit_request(request: Request, session: DbSession) -> JSONResponse:
        enabled()
        fields = await payload(request, service.RequestInput, public=True)
        try:
            token = await service.submit(
                session, fields, request.client.host if request.client else "unknown"
            )
        except service.RequestLimit:
            raise HTTPException(429, "Try later") from None
        username = get_settings().access_bot_username
        return result({"telegram_url": f"https://t.me/{username}?start=access_{token}"}, 201)

    @router.get("/activate-account")
    async def activation_page() -> HTMLResponse:
        enabled()
        return card(
            "Установить пароль",
            """<p>Придумайте пароль не менее 12 символов.
Ссылка одноразовая; действует 15 минут.</p><form id="activate-form">
<label>Новый пароль<input name="password" type="password" required minlength="12"
maxlength="1024" autocomplete="new-password"></label>
<label>Повторите пароль<input name="repeat" type="password" required minlength="12"
maxlength="1024" autocomplete="new-password"></label>
<button class="btn btn-primary">Активировать аккаунт</button></form>""",
            "activate-account.js",
        )

    @router.post("/activate-account/submit")
    async def activate(request: Request, session: DbSession) -> JSONResponse:
        enabled()
        fields = await payload(request, ActivationInput, public=True)
        try:
            successful = await service.activate(
                session, fields.token.get_secret_value(), fields.password.get_secret_value()
            )
        except ValueError:
            raise HTTPException(422, "Invalid password") from None
        if not successful:
            raise HTTPException(409, "Invite unavailable") from None
        return result({"ok": True})

    @router.get("/access-requests", response_class=HTMLResponse)
    async def admin_page(identity: PageIdentity) -> HTMLResponse:
        enabled()
        admin(identity)
        return HTMLResponse(
            render_page(
                principal=identity.principal,
                active="access-requests",
                heading="Заявки на доступ",
                crumbs=(Crumb("Обзор", "/"), Crumb("Заявки на доступ")),
                body='<div id="access-list">Загрузка…</div>'
                '<script type="module" src="/assets/access-admin.js"></script>',
            ),
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/api/v1/access-requests")
    async def list_requests(identity: CurrentIdentity, session: DbSession) -> JSONResponse:
        enabled()
        admin(identity)
        rows = (
            await session.scalars(
                select(AccessRequest)
                .where(AccessRequest.status == "PENDING")
                .order_by(AccessRequest.created_at)
                .limit(100)
            )
        ).all()
        projects = (
            await session.scalars(
                select(Project)
                .where(Project.archived_at.is_(None), Project.status == "ACTIVE")
                .order_by(Project.code)
            )
        ).all()
        return result(
            {
                "requests": [
                    {
                        "id": str(row.id),
                        "full_name": row.full_name,
                        "email": row.email,
                        "organization": row.organization,
                        "project_requested": row.project_requested,
                        "reason": row.reason,
                        "telegram_id": str(row.telegram_id),
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ],
                "projects": [{"id": str(p.id), "label": f"{p.code} — {p.name}"} for p in projects],
            }
        )

    @router.post("/api/v1/access-requests/{identifier}/approve")
    async def approve(
        identifier: UUID, request: Request, identity: CsrfIdentity, session: DbSession
    ) -> JSONResponse:
        enabled()
        admin(identity)
        decision = await payload(request, service.ApproveInput)
        try:
            await service.decide(session, identity.principal, identifier, decision)
        except (SecurityConflictError, SecurityNotFoundError):
            raise HTTPException(409, "State conflict") from None
        except AccessDeniedError:
            raise HTTPException(403, "Access denied") from None
        except ValueError:
            raise HTTPException(422, "Invalid scope") from None
        return result({"ok": True})

    @router.post("/api/v1/access-requests/{identifier}/reject")
    async def reject(identifier: UUID, identity: CsrfIdentity, session: DbSession) -> JSONResponse:
        enabled()
        admin(identity)
        try:
            await service.decide(session, identity.principal, identifier, None)
        except SecurityConflictError:
            raise HTTPException(409, "State conflict") from None
        return result({"ok": True})

    return router

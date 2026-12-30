"""HTML page routes for the Web Admin shell.

Every route renders a trusted skeleton for the matching section. Data is loaded
by the page's JavaScript module from the existing ``/api/v1`` endpoints, so no
business logic lives here. Unauthenticated navigation redirects to ``/login``;
the JSON API keeps returning ``401``.

The section list is derived from :data:`telegram_work_bot.web.shell.NAV` so the
navigation and the routable pages cannot drift apart.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.security.authentication import (
    AuthenticationService,
    SessionIdentity,
    get_authentication_service,
)
from telegram_work_bot.security.http import DbSession
from telegram_work_bot.web.shell import NAV, Crumb, NavItem, render_page


class LoginRequired(Exception):
    """Raised by page routes when there is no valid web session."""


async def page_identity(
    request: Request,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    auth: Annotated[AuthenticationService, Depends(get_authentication_service)],
) -> SessionIdentity:
    token = request.cookies.get(settings.session_cookie_name)
    identity = await auth.authenticate_session(session, token)
    if identity is None:
        raise LoginRequired
    return identity


PageIdentity = Annotated[SessionIdentity, Depends(page_identity)]

_LOADING = (
    '<div class="state is-loading" data-empty>Загрузка раздела</div>'
    '<noscript><div class="state">Для работы веб-панели включите JavaScript в браузере.</div>'
    "</noscript>"
)
_RESERVED = (
    '<div class="state" data-empty>Раздел зарезервирован и станет доступен на '
    "следующем этапе. Бизнес-данные здесь пока не отображаются.</div>"
)


_DASHBOARD = '<div class="state is-loading" data-empty id="dashboard-summary">Загрузка сводки</div>'


def _body_for(item: NavItem) -> str:
    return _RESERVED if item.placeholder else _LOADING


def build_page_router() -> APIRouter:
    router = APIRouter(tags=["pages"], include_in_schema=False)

    @router.get("/", response_class=HTMLResponse)
    async def dashboard(identity: PageIdentity) -> str:
        return render_page(
            principal=identity.principal,
            active="dashboard",
            heading="Обзор",
            body=_DASHBOARD,
        )

    def _register(item: NavItem) -> None:
        @router.get(item.href, response_class=HTMLResponse, name=f"page_{item.key}")
        async def page(identity: PageIdentity) -> str:
            return render_page(
                principal=identity.principal,
                active=item.key,
                heading=item.label,
                crumbs=(Crumb("Обзор", "/"), Crumb(item.label)),
                body=_body_for(item),
            )

    for nav_item in NAV:
        if nav_item.key not in {"dashboard", "access-requests"}:
            _register(nav_item)

    return router

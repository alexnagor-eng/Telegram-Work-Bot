"""Web Admin service.

The Web Admin serves a small server-rendered shell plus most of the existing
``/api/v1`` routers on the same origin (catalog, imports, production,
reporting, notifications). Mounting the *existing* routers (rather than
adding an HTTP proxy or relaxing the CSP ``connect-src 'self'``) keeps a
single authoritative backend and reuses the session/CSRF mechanism
unchanged. No business logic is added in this layer.

Approval routes (``build_approval_router`` in ``api/approvals.py``) are
intentionally NOT mounted here: approval claim/decision is served only by
the separate API service (``api/app.py``) and driven from the Telegram bot
FSM; the Web Admin has no approvals screen. If a web approvals UI is ever
added, mount that router here too.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from telegram_work_bot import __version__
from telegram_work_bot.api.catalog import build_catalog_router
from telegram_work_bot.api.imports import build_import_router
from telegram_work_bot.api.inspection import build_inspection_router
from telegram_work_bot.api.journal import build_journal_router
from telegram_work_bot.api.materials_web import build_materials_web_router
from telegram_work_bot.api.notifications import build_notification_router
from telegram_work_bot.api.ocr import build_ocr_router
from telegram_work_bot.api.planning import build_planning_router
from telegram_work_bot.api.production import build_production_router
from telegram_work_bot.api.receiving import build_receiving_router
from telegram_work_bot.api.reporting import build_reporting_router
from telegram_work_bot.api.routes import build_api_router
from telegram_work_bot.api.warehouse import build_warehouse_router
from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import dispose_database
from telegram_work_bot.core.health import build_health_router
from telegram_work_bot.core.http_security import add_security_headers
from telegram_work_bot.core.logging import configure_logging
from telegram_work_bot.security.http import build_auth_router
from telegram_work_bot.web.assets import build_asset_router
from telegram_work_bot.web.onboarding import build_access_router
from telegram_work_bot.web.pages import LoginRequired, build_page_router
from telegram_work_bot.web.shell import LOGIN_HTML, render_error_page

settings = get_settings()
configure_logging(settings, "web")

_JSON_PREFIXES = ("/api/", "/auth/", "/assets/", "/health")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_database()


app = FastAPI(
    title=f"{settings.app_name} Web Admin",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
app.middleware("http")(add_security_headers)
app.include_router(build_health_router("web"))
app.include_router(build_auth_router("/auth"))
app.include_router(build_api_router())
app.include_router(build_catalog_router())
app.include_router(build_import_router())
app.include_router(build_production_router())
app.include_router(build_reporting_router())
app.include_router(build_notification_router())
for build_materials_router in (
    build_materials_web_router,
    build_planning_router,
    build_receiving_router,
    build_inspection_router,
    build_journal_router,
    build_warehouse_router,
    build_ocr_router,
):
    app.include_router(build_materials_router())

app.include_router(build_asset_router())
app.include_router(build_access_router())
app.include_router(build_page_router())


@app.exception_handler(LoginRequired)
async def _redirect_to_login(_: Request, __: Exception) -> RedirectResponse:
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(404)
async def _not_found(request: Request, _: Exception) -> HTMLResponse | JSONResponse:
    if request.url.path.startswith(_JSON_PREFIXES):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return HTMLResponse(render_error_page(404, "Страница не найдена."), status_code=404)


@app.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page() -> str:
    if get_settings().access_requests_enabled:
        return LOGIN_HTML.replace(
            "</main>", '<p><a href="/access-request">Запросить доступ</a></p></main>'
        )
    return LOGIN_HTML

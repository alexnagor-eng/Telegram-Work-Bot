from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from telegram_work_bot import __version__
from telegram_work_bot.api.approvals import build_approval_router
from telegram_work_bot.api.catalog import build_catalog_router
from telegram_work_bot.api.imports import build_import_router
from telegram_work_bot.api.inspection import build_inspection_router
from telegram_work_bot.api.journal import build_journal_router
from telegram_work_bot.api.notifications import build_notification_router
from telegram_work_bot.api.ocr import build_ocr_router
from telegram_work_bot.api.planning import build_planning_router
from telegram_work_bot.api.production import build_production_router
from telegram_work_bot.api.receiving import build_receiving_router
from telegram_work_bot.api.reporting import build_reporting_router
from telegram_work_bot.api.routes import build_api_router
from telegram_work_bot.api.warehouse import build_warehouse_router
from telegram_work_bot.api.work_reports import build_work_report_router
from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import dispose_database
from telegram_work_bot.core.health import build_health_router
from telegram_work_bot.core.http_security import add_security_headers
from telegram_work_bot.core.logging import configure_logging
from telegram_work_bot.security.http import build_auth_router

settings = get_settings()
configure_logging(settings, "api")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_database()


app = FastAPI(
    title=f"{settings.app_name} API",
    version=__version__,
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
app.middleware("http")(add_security_headers)
app.include_router(build_health_router("api"))
app.include_router(build_auth_router("/api/v1/auth"))
app.include_router(build_api_router())
app.include_router(build_catalog_router())
app.include_router(build_import_router())
app.include_router(build_production_router())
app.include_router(build_planning_router())
app.include_router(build_receiving_router())
app.include_router(build_inspection_router())
app.include_router(build_warehouse_router())
app.include_router(build_journal_router())
app.include_router(build_ocr_router())
app.include_router(build_work_report_router())
app.include_router(build_approval_router())
app.include_router(build_reporting_router())
app.include_router(build_notification_router())


@app.get("/", tags=["service"])
async def service_info() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "service": "api",
        "status": "foundation",
        "version": __version__,
    }

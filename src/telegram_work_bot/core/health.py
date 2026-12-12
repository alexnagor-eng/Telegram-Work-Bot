from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from telegram_work_bot import __version__
from telegram_work_bot.core.database import database_is_ready

logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


def build_health_router(service_name: str) -> APIRouter:
    router = APIRouter(prefix="/health", tags=["health"])

    @router.get("/live", response_model=HealthResponse)
    async def liveness() -> HealthResponse:
        return HealthResponse(status="ok", service=service_name, version=__version__)

    @router.get(
        "/ready",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse}},
    )
    async def readiness() -> HealthResponse | JSONResponse:
        try:
            ready = await database_is_ready()
        except Exception as exc:
            logger.warning("Database readiness check failed: %s", type(exc).__name__)
            ready = False

        response = HealthResponse(
            status="ok" if ready else "unavailable",
            service=service_name,
            version=__version__,
        )
        if ready:
            return response
        return JSONResponse(status_code=503, content=response.model_dump())

    return router

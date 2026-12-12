"""Shared HTTP authentication routes and dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.core.database import get_db_session, get_reporting_session
from telegram_work_bot.security.authentication import (
    AuthenticationService,
    SessionIdentity,
    get_authentication_service,
)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(min_length=1, max_length=1024)


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
ReportingDbSession = Annotated[AsyncSession, Depends(get_reporting_session)]
CurrentSettings = Annotated[Settings, Depends(get_settings)]
AuthService = Annotated[AuthenticationService, Depends(get_authentication_service)]


def _request_ip(request: Request) -> str | None:
    return request.client.host if request.client is not None else None


async def get_current_identity(
    request: Request,
    session: DbSession,
    settings: CurrentSettings,
    auth: AuthService,
) -> SessionIdentity:
    token = request.cookies.get(settings.session_cookie_name)
    identity = await auth.authenticate_session(session, token)
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Session"},
        )
    return identity


CurrentIdentity = Annotated[SessionIdentity, Depends(get_current_identity)]


async def require_csrf_identity(
    identity: CurrentIdentity,
    auth: AuthService,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> SessionIdentity:
    if not auth.csrf_matches(identity, csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF validation failed")
    return identity


CsrfIdentity = Annotated[SessionIdentity, Depends(require_csrf_identity)]


def _identity_payload(identity: SessionIdentity) -> dict[str, object]:
    principal = identity.principal
    scopes: list[dict[str, object]] = []
    for grant in principal.grants:
        for scope in grant.scopes:
            scopes.append(
                {
                    "role": grant.role_code,
                    "type": scope.scope_type,
                    "target_id": str(scope.target_id),
                    "include_descendants": scope.include_descendants,
                    "delegated": grant.delegated_from_user_id is not None,
                }
            )
    return {
        "user_id": str(principal.user_id),
        "full_name": principal.full_name,
        "organization_id": (
            str(principal.organization_id) if principal.organization_id is not None else None
        ),
        "roles": sorted(principal.role_codes),
        "permissions": sorted(principal.permission_codes),
        "scopes": scopes,
        "expires_at": identity.session.expires_at.isoformat(),
    }


def build_auth_router(prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["authentication"])

    @router.post("/login")
    async def login(
        payload: LoginRequest,
        request: Request,
        session: DbSession,
        settings: CurrentSettings,
        auth: AuthService,
    ) -> Response:
        result = await auth.login(
            session,
            email=payload.email,
            password=payload.password.get_secret_value(),
            ip_address=_request_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        if not result.authenticated:
            status_code = (
                status.HTTP_429_TOO_MANY_REQUESTS
                if result.rate_limited
                else status.HTTP_401_UNAUTHORIZED
            )
            headers = (
                {"Retry-After": str(settings.login_rate_limit_window_seconds)}
                if result.rate_limited
                else {}
            )
            return JSONResponse(
                {"detail": "Invalid credentials or unavailable account"},
                status_code=status_code,
                headers=headers,
            )
        if (
            result.principal is None
            or result.session_token is None
            or result.csrf_token is None
            or result.expires_at is None
        ):
            raise RuntimeError("Authenticated login result is incomplete")
        response = JSONResponse(
            {
                "user_id": str(result.principal.user_id),
                "full_name": result.principal.full_name,
                "csrf_token": result.csrf_token,
                "expires_at": result.expires_at.isoformat(),
            }
        )
        response.set_cookie(
            key=settings.session_cookie_name,
            value=result.session_token,
            max_age=settings.session_ttl_seconds,
            httponly=True,
            secure=settings.session_cookie_secure,
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
    async def logout(
        request: Request,
        identity: CsrfIdentity,
        session: DbSession,
        settings: CurrentSettings,
        auth: AuthService,
        csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> Response:
        token = request.cookies.get(settings.session_cookie_name)
        logged_out = await auth.logout(
            session,
            token=token,
            csrf_token=csrf_token,
            ip_address=_request_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        if not logged_out:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        response.delete_cookie(
            settings.session_cookie_name,
            path="/",
            secure=settings.session_cookie_secure,
            httponly=True,
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/me")
    async def me(identity: CurrentIdentity) -> dict[str, object]:
        return _identity_payload(identity)

    return router

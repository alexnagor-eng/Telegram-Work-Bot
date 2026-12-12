"""HTTP adapters for the shared M09 reporting and export services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from telegram_work_bot.db.models import ReportingThreshold
from telegram_work_bot.reporting.export import ExportLimitError, ReportingExportService
from telegram_work_bot.reporting.labels import ReportingLabelService
from telegram_work_bot.reporting.reports import ReportFilters, ReportingService
from telegram_work_bot.security.access import AccessDeniedError, ResourceContext
from telegram_work_bot.security.constants import PermissionCode
from telegram_work_bot.security.http import (
    CsrfIdentity,
    CurrentIdentity,
    DbSession,
    ReportingDbSession,
)


class ThresholdPayload(BaseModel):
    no_movement_yellow_days: int = Field(ge=0)
    no_movement_red_days: int = Field(gt=0)
    approval_sla_yellow_business_days: int = Field(ge=0)
    approval_sla_red_business_days: int = Field(gt=0)
    pace_gap_yellow_pp: Decimal = Field(ge=0, max_digits=5, decimal_places=2)
    pace_gap_red_pp: Decimal = Field(gt=0, max_digits=5, decimal_places=2)
    delay_yellow_days: int = Field(ge=0)
    delay_red_days: int = Field(ge=0)
    lock_version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_order(self) -> ThresholdPayload:
        pairs = (
            (self.no_movement_yellow_days, self.no_movement_red_days),
            (self.approval_sla_yellow_business_days, self.approval_sla_red_business_days),
            (self.pace_gap_yellow_pp, self.pace_gap_red_pp),
            (self.delay_yellow_days, self.delay_red_days),
        )
        if any(red <= yellow for yellow, red in pairs[:3]) or (
            self.delay_red_days < self.delay_yellow_days
        ):
            raise ValueError("Threshold red value must exceed the yellow value")
        return self


def _json(value: Any) -> Any:
    if isinstance(value, UUID | date | datetime):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_json(item) for item in value]
    return value


def _page_payload(
    page: Any, principal: Any, labels: dict[str, dict[UUID, str]] | None = None
) -> dict[str, Any]:
    rows = [dict(row) for row in page.rows]
    if not reporting_access_has_contractor_data(principal):
        for row in rows:
            row.pop("contractor_organization_id", None)
    return {
        "rows": _json(rows),
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
        "generated_at": page.generated_at.isoformat(),
        "labels": _json(labels or {}),
    }


def reporting_access_has_contractor_data(principal: Any) -> bool:
    return PermissionCode.CONTRACTOR_DATA_VIEW in principal.permission_codes


async def _update_threshold_row(
    session: Any, project_id: UUID | None, payload: ThresholdPayload
) -> dict[str, Any]:
    query = (
        select(ReportingThreshold)
        .where(
            ReportingThreshold.scope_type == ("PROJECT" if project_id else "SYSTEM"),
            ReportingThreshold.project_id == project_id,
        )
        .with_for_update()
    )
    threshold = (await session.execute(query)).scalars().one_or_none()
    if threshold is None:
        threshold = ReportingThreshold(
            scope_type="PROJECT" if project_id else "SYSTEM", project_id=project_id
        )
        session.add(threshold)
        await session.flush()
    elif threshold.lock_version != payload.lock_version:
        raise HTTPException(status.HTTP_409_CONFLICT, "Thresholds changed")
    for field in ThresholdPayload.model_fields:
        if field != "lock_version":
            setattr(threshold, field, getattr(payload, field))
    threshold.lock_version += 1
    await session.flush()
    return {
        "project_id": str(project_id) if project_id else None,
        **_json(payload.model_dump(exclude={"lock_version"})),
    }


def _filters(
    project_id: UUID | None = None,
    object_id: UUID | None = None,
    location_id: UUID | None = None,
    section_id: UUID | None = None,
    system_id: UUID | None = None,
    contractor_id: UUID | None = None,
    responsible_user_id: UUID | None = None,
    work_item_id: UUID | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
) -> ReportFilters:
    try:
        return ReportFilters(
            project_id,
            object_id,
            location_id,
            section_id,
            system_id,
            contractor_id,
            responsible_user_id,
            work_item_id,
            period_start,
            period_end,
        )
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error


def _raise_http(error: Exception) -> NoReturn:
    if isinstance(error, AccessDeniedError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied") from error
    if isinstance(error, ExportLimitError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    if isinstance(error, LookupError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    if isinstance(error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    raise error


def build_reporting_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/reports", tags=["reporting"])
    reporting = ReportingService()
    exporting = ReportingExportService(reporting)
    labeling = ReportingLabelService(reporting.access)

    async def run_page(
        operation: Callable[..., Awaitable[Any]],
        session: Any,
        identity: Any,
        filters: ReportFilters,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        try:
            async with reporting.snapshot(session):
                page = await operation(
                    session, identity.principal, filters, limit=limit, offset=offset
                )
                rows = getattr(page, "rows", page)
                labels = await labeling.resolve(
                    session, identity.principal, (tuple(rows),), filters
                )
            return _page_payload(page, identity.principal, labels)
        except Exception as error:
            _raise_http(error)

    @router.get("/dashboard")
    async def dashboard(
        identity: CurrentIdentity,
        session: ReportingDbSession,
        project_id: UUID | None = None,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        contractor_id: UUID | None = None,
        responsible_user_id: UUID | None = None,
        work_item_id: UUID | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
    ) -> dict[str, Any]:
        filters = _filters(
            project_id,
            object_id,
            location_id,
            section_id,
            system_id,
            contractor_id,
            responsible_user_id,
            work_item_id,
            period_start,
            period_end,
        )
        try:
            async with reporting.snapshot(session):
                summary = await reporting.dashboard_summary(session, identity.principal, filters)
                page = await reporting.rows(session, identity.principal, filters, limit=1, offset=0)
            return {
                "summary": _json(summary.__dict__),
                "generated_at": page.generated_at.isoformat(),
            }
        except Exception as error:
            _raise_http(error)

    def register_page(
        path: str, operation: Callable[..., Awaitable[Any]], paged: bool = True
    ) -> None:
        @router.get(path)
        async def page(
            identity: CurrentIdentity,
            session: ReportingDbSession,
            project_id: UUID | None = None,
            object_id: UUID | None = None,
            location_id: UUID | None = None,
            section_id: UUID | None = None,
            system_id: UUID | None = None,
            contractor_id: UUID | None = None,
            responsible_user_id: UUID | None = None,
            work_item_id: UUID | None = None,
            period_start: date | None = None,
            period_end: date | None = None,
            limit: int = Query(default=200, ge=1, le=200),
            offset: int = Query(default=0, ge=0),
        ) -> dict[str, Any]:
            filters = _filters(
                project_id,
                object_id,
                location_id,
                section_id,
                system_id,
                contractor_id,
                responsible_user_id,
                work_item_id,
                period_start,
                period_end,
            )
            if paged:
                return await run_page(operation, session, identity, filters, limit, offset)

            async def unpaged(*args: Any, **kwargs: Any) -> Any:
                return await operation(*args[:3])

            return await run_page(unpaged, session, identity, filters, limit, offset)

    register_page("/plan-fact", reporting.plan_fact)
    register_page("/labor", reporting.labor)
    register_page("/corrections", reporting.corrections)
    register_page("/approvals", reporting.approvals)
    register_page("/daily", reporting.daily_fact, paged=False)
    register_page("/weekly", reporting.weekly_fact, paged=False)
    register_page("/systems", reporting.systems, paged=False)
    register_page("/zones", reporting.zones, paged=False)
    register_page("/contractors", reporting.contractors, paged=False)
    register_page("/responsible-persons", reporting.responsible_persons, paged=False)
    register_page("/delays", reporting.delays, paged=False)
    register_page("/overplan", reporting.overplan, paged=False)

    @router.get("/photos")
    async def photos(
        identity: CurrentIdentity,
        session: ReportingDbSession,
        project_id: UUID | None = None,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        contractor_id: UUID | None = None,
        responsible_user_id: UUID | None = None,
        work_item_id: UUID | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        limit: int = Query(default=200, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        filters = _filters(
            project_id,
            object_id,
            location_id,
            section_id,
            system_id,
            contractor_id,
            responsible_user_id,
            work_item_id,
            period_start=period_start,
            period_end=period_end,
        )
        try:
            async with reporting.snapshot(session):
                total = await exporting._photo_count(session, identity.principal, filters)
                rows = await exporting._photo_rows(
                    session, identity.principal, filters, "", limit=limit, offset=offset
                )
                labels = await labeling.resolve(
                    session, identity.principal, (tuple(rows),), filters
                )
            return {
                "rows": _json(rows),
                "labels": _json(labels),
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
            }
        except Exception as error:
            _raise_http(error)

    @router.get("/export.xlsx")
    async def export_xlsx(
        request: Request,
        identity: CurrentIdentity,
        session: ReportingDbSession,
        project_id: UUID | None = None,
        object_id: UUID | None = None,
        location_id: UUID | None = None,
        section_id: UUID | None = None,
        system_id: UUID | None = None,
        contractor_id: UUID | None = None,
        responsible_user_id: UUID | None = None,
        work_item_id: UUID | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
    ) -> Response:
        filters = _filters(
            project_id,
            object_id,
            location_id,
            section_id,
            system_id,
            contractor_id,
            responsible_user_id,
            work_item_id,
            period_start,
            period_end,
        )
        try:
            result = await exporting.export(
                session,
                identity.principal,
                filters,
                base_url=str(request.base_url).rstrip("/"),
            )
        except Exception as error:
            _raise_http(error)
        filename = "reports.xlsx"
        return Response(
            result.content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.get("/thresholds")
    async def get_thresholds(
        identity: CurrentIdentity,
        session: ReportingDbSession,
        project_id: UUID | None = None,
    ) -> dict[str, Any]:
        try:
            if not reporting.access.has_permission(identity.principal, PermissionCode.REPORT_VIEW):
                raise AccessDeniedError("Access denied")
            if project_id is not None and not reporting.access.allows(
                identity.principal,
                PermissionCode.REPORT_VIEW,
                ResourceContext(project_id=project_id),
            ):
                raise AccessDeniedError("Access denied")
            threshold = await reporting.resolve_thresholds(session, project_id)
            query = select(ReportingThreshold).where(
                ReportingThreshold.scope_type == ("PROJECT" if project_id else "SYSTEM"),
                ReportingThreshold.project_id == project_id,
            )
            row = (await session.execute(query)).scalars().one_or_none()
            payload = cast(dict[str, Any], _json(threshold.__dict__))
            payload["project_id"] = str(project_id) if project_id else None
            payload["lock_version"] = row.lock_version if row is not None else 1
            return payload
        except Exception as error:
            _raise_http(error)

    @router.put("/thresholds")
    async def put_thresholds(
        payload: ThresholdPayload,
        identity: CsrfIdentity,
        session: DbSession,
        project_id: UUID | None = None,
    ) -> dict[str, Any]:
        try:
            if not reporting.access.has_permission(
                identity.principal, PermissionCode.REPORT_THRESHOLD_MANAGE
            ):
                raise AccessDeniedError("Access denied")
            if project_id is None and not identity.principal.is_system_admin:
                raise AccessDeniedError("Access denied")
            if project_id is not None and not reporting.access.allows(
                identity.principal,
                PermissionCode.REPORT_THRESHOLD_MANAGE,
                ResourceContext(project_id=project_id),
            ):
                raise AccessDeniedError("Access denied")
            return await _update_threshold_row(session, project_id, payload)
        except HTTPException:
            raise
        except Exception as error:
            _raise_http(error)

    return router

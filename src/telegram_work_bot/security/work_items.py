"""Read-only M02 security boundary for scoped production work items."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import WorkItem, WorkItemAllocation
from telegram_work_bot.security.access import AccessService, Principal
from telegram_work_bot.security.constants import PermissionCode


def _decimal(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


class WorkItemReadService:
    """Filter rows in SQL and omit protected fields from serialized API output."""

    def __init__(self) -> None:
        self.access = AccessService()

    async def list_visible(
        self,
        session: AsyncSession,
        principal: Principal,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        items = tuple(
            (
                await session.execute(
                    select(WorkItem)
                    .where(
                        WorkItem.archived_at.is_(None),
                        or_(
                            self.access.work_item_filter(principal, PermissionCode.DATA_VIEW),
                            self.access.work_item_filter(principal, PermissionCode.WORKITEM_VIEW),
                        ),
                    )
                    .order_by(WorkItem.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars()
        )
        return await self._serialize(session, principal, items)

    async def get_visible(
        self,
        session: AsyncSession,
        principal: Principal,
        item_id: UUID,
    ) -> dict[str, object] | None:
        item = await session.get(WorkItem, item_id)
        if item is None or item.archived_at is not None:
            return None
        context = self.access.context_for_work_item(item)
        if not (
            self.access.allows(principal, PermissionCode.DATA_VIEW, context)
            or self.access.allows(principal, PermissionCode.WORKITEM_VIEW, context)
        ):
            return None
        values = await self._serialize(session, principal, (item,))
        return values[0]

    async def _serialize(
        self,
        session: AsyncSession,
        principal: Principal,
        items: tuple[WorkItem, ...],
    ) -> list[dict[str, object]]:
        if not items:
            return []
        allocations = (
            await session.execute(
                select(WorkItemAllocation).where(
                    WorkItemAllocation.work_item_id.in_({item.id for item in items}),
                    WorkItemAllocation.superseded_at.is_(None),
                )
            )
        ).scalars()
        by_item: dict[UUID, list[WorkItemAllocation]] = defaultdict(list)
        for allocation in allocations:
            by_item[allocation.work_item_id].append(allocation)

        payload: list[dict[str, object]] = []
        for item in items:
            context = self.access.context_for_work_item(item)
            can_view_finance = self.access.allows(
                principal,
                PermissionCode.FINANCE_VIEW,
                context,
            )
            allocation_payload: list[dict[str, object]] = []
            for allocation in by_item[item.id]:
                serialized: dict[str, object] = {
                    "id": str(allocation.id),
                    "allocated_quantity": _decimal(allocation.allocated_quantity),
                }
                if can_view_finance:
                    serialized["unit_price"] = _decimal(allocation.unit_price)
                    serialized["amount"] = _decimal(allocation.amount)
                allocation_payload.append(serialized)
            payload.append(
                {
                    "id": str(item.id),
                    "registry_code": item.registry_code,
                    "name": item.name,
                    "characteristic": item.characteristic,
                    "status": item.status,
                    "project_id": str(item.project_id),
                    "object_id": str(item.object_id),
                    "location_id": str(item.location_id),
                    "section_id": str(item.section_id),
                    "system_id": str(item.system_id),
                    "contractor_organization_id": (
                        str(item.contractor_organization_id)
                        if item.contractor_organization_id is not None
                        else None
                    ),
                    "allocations": allocation_payload,
                }
            )
        return payload

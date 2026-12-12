"""Central permission and access-scope evaluation for Bot, Web, and API."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, SQLColumnExpression, and_, false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    Location,
    Organization,
    Permission,
    Role,
    RolePermission,
    User,
    UserAccessScope,
    UserRole,
    WorkItem,
)
from telegram_work_bot.security.constants import PermissionCode, RoleCode, ScopeType

CONTRACTOR_KINDS = frozenset({"CONTRACTOR", "SUBCONTRACTOR"})


@dataclass(frozen=True)
class ResourceContext:
    project_id: UUID | None = None
    object_id: UUID | None = None
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    contractor_organization_id: UUID | None = None


@dataclass(frozen=True)
class ScopeGrant:
    scope_type: ScopeType
    target_id: UUID
    include_descendants: bool
    effective_location_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True)
class RoleGrant:
    assignment_id: UUID
    role_id: UUID
    role_code: str
    permissions: frozenset[str]
    scopes: tuple[ScopeGrant, ...]
    delegated_from_user_id: UUID | None = None
    delegator_scopes: tuple[ScopeGrant, ...] = ()


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    full_name: str
    organization_id: UUID | None
    organization_kind: str | None
    grants: tuple[RoleGrant, ...]

    @property
    def is_system_admin(self) -> bool:
        return not self.is_contractor and any(
            grant.role_code == RoleCode.SYSTEM_ADMIN and grant.delegated_from_user_id is None
            for grant in self.grants
        )

    @property
    def is_contractor(self) -> bool:
        return self.organization_kind in CONTRACTOR_KINDS

    @property
    def role_codes(self) -> frozenset[str]:
        return frozenset(grant.role_code for grant in self.grants)

    @property
    def permission_codes(self) -> frozenset[str]:
        return frozenset(code for grant in self.grants for code in grant.permissions)


class AccessDeniedError(PermissionError):
    """The authenticated principal lacks permission within the requested scope."""


class AccessService:
    """Load active grants and apply permission plus scope intersection centrally."""

    async def load_principal(self, session: AsyncSession, user_id: UUID) -> Principal | None:
        user_row = (
            await session.execute(
                select(User, Organization.kind, Organization.archived_at)
                .outerjoin(Organization, Organization.id == User.organization_id)
                .where(User.id == user_id)
            )
        ).one_or_none()
        if user_row is None:
            return None
        user, organization_kind, organization_archived_at = user_row
        if user.status != "ACTIVE" or user.archived_at is not None:
            return None
        if user.organization_id is not None and organization_archived_at is not None:
            return None

        now = datetime.now(UTC)
        assignment_rows = (
            await session.execute(
                select(UserRole, Role)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    UserRole.user_id == user.id,
                    UserRole.revoked_at.is_(None),
                    UserRole.valid_from <= now,
                    or_(UserRole.valid_until.is_(None), UserRole.valid_until > now),
                    Role.archived_at.is_(None),
                )
            )
        ).all()
        if not assignment_rows:
            return Principal(user.id, user.full_name, user.organization_id, organization_kind, ())

        role_ids = {role.id for _, role in assignment_rows}
        permission_rows = (
            await session.execute(
                select(RolePermission.role_id, Permission.code)
                .join(Permission, Permission.id == RolePermission.permission_id)
                .where(
                    RolePermission.role_id.in_(role_ids),
                    Permission.archived_at.is_(None),
                )
            )
        ).all()
        permissions_by_role: dict[UUID, set[str]] = defaultdict(set)
        for role_id, code in permission_rows:
            permissions_by_role[role_id].add(code)

        assignment_ids = {assignment.id for assignment, _ in assignment_rows}
        scopes_by_assignment = await self._load_scopes(session, assignment_ids, now)
        grants: list[RoleGrant] = []
        for assignment, role in assignment_rows:
            delegator_scopes: tuple[ScopeGrant, ...] = ()
            if assignment.delegated_from_user_id is not None:
                if role.code == RoleCode.SYSTEM_ADMIN:
                    continue
                source_assignment = (
                    await session.execute(
                        select(UserRole)
                        .join(User, User.id == UserRole.user_id)
                        .where(
                            UserRole.user_id == assignment.delegated_from_user_id,
                            UserRole.role_id == assignment.role_id,
                            UserRole.delegated_from_user_id.is_(None),
                            UserRole.revoked_at.is_(None),
                            UserRole.valid_from <= now,
                            or_(UserRole.valid_until.is_(None), UserRole.valid_until > now),
                            User.status == "ACTIVE",
                            User.archived_at.is_(None),
                        )
                    )
                ).scalar_one_or_none()
                if source_assignment is None:
                    continue
                source_scopes = await self._load_scopes(session, {source_assignment.id}, now)
                delegator_scopes = source_scopes.get(source_assignment.id, ())
                if not delegator_scopes:
                    continue

            grants.append(
                RoleGrant(
                    assignment_id=assignment.id,
                    role_id=role.id,
                    role_code=role.code,
                    permissions=frozenset(permissions_by_role[role.id]),
                    scopes=scopes_by_assignment.get(assignment.id, ()),
                    delegated_from_user_id=assignment.delegated_from_user_id,
                    delegator_scopes=delegator_scopes,
                )
            )
        return Principal(
            user_id=user.id,
            full_name=user.full_name,
            organization_id=user.organization_id,
            organization_kind=organization_kind,
            grants=tuple(grants),
        )

    async def load_telegram_principal(
        self, session: AsyncSession, telegram_id: int
    ) -> Principal | None:
        user_id = (
            await session.execute(select(User.id).where(User.telegram_id == telegram_id))
        ).scalar_one_or_none()
        return None if user_id is None else await self.load_principal(session, user_id)

    def has_permission(self, principal: Principal, permission: PermissionCode | str) -> bool:
        return principal.is_system_admin or str(permission) in principal.permission_codes

    def allows(
        self,
        principal: Principal,
        permission: PermissionCode | str,
        context: ResourceContext,
    ) -> bool:
        if principal.is_contractor and (
            principal.organization_id is None
            or context.contractor_organization_id != principal.organization_id
        ):
            return False
        if principal.is_system_admin:
            return True
        permission_code = str(permission)
        for grant in principal.grants:
            if permission_code not in grant.permissions:
                continue
            if self.grant_allows(grant, context):
                return True
        return False

    def grant_allows(self, grant: RoleGrant, context: ResourceContext) -> bool:
        if not self._scopes_allow(grant.scopes, context):
            return False
        return grant.delegated_from_user_id is None or self._scopes_allow(
            grant.delegator_scopes,
            context,
        )

    def require(
        self,
        principal: Principal,
        permission: PermissionCode | str,
        context: ResourceContext,
    ) -> None:
        if not self.allows(principal, permission, context):
            raise AccessDeniedError("Access denied")

    def work_item_filter(
        self, principal: Principal, permission: PermissionCode | str
    ) -> ColumnElement[bool]:
        if principal.is_system_admin:
            return WorkItem.id.is_not(None)
        permission_code = str(permission)
        grant_conditions: list[ColumnElement[bool]] = []
        for grant in principal.grants:
            if permission_code not in grant.permissions:
                continue
            scope_condition = self._work_item_scope_condition(grant.scopes)
            if grant.delegated_from_user_id is not None:
                scope_condition = and_(
                    scope_condition,
                    self._work_item_scope_condition(grant.delegator_scopes),
                )
            grant_conditions.append(scope_condition)
        if not grant_conditions:
            return false()
        condition = or_(*grant_conditions)
        if principal.is_contractor:
            if principal.organization_id is None:
                return false()
            condition = and_(
                condition,
                WorkItem.contractor_organization_id == principal.organization_id,
            )
        return condition

    def context_filter(
        self,
        principal: Principal,
        permission: PermissionCode,
        columns: Mapping[ScopeType, SQLColumnExpression[UUID]],
    ) -> ColumnElement[bool]:
        """SQL equivalent of allows() for a supplied, coherent domain context.

        Missing dimensions fail closed. Callers may project matching contexts to
        ancestor metadata, but cannot use that projection to authorize mutations.
        """
        if principal.is_system_admin:
            return true()

        def scope_condition(scopes: tuple[ScopeGrant, ...]) -> ColumnElement[bool]:
            if not scopes:
                return false()
            grouped: dict[ScopeType, set[UUID]] = defaultdict(set)
            for scope in scopes:
                if scope.scope_type not in columns:
                    return false()
                grouped[scope.scope_type].update(
                    scope.effective_location_ids
                    if scope.scope_type == ScopeType.LOCATION
                    else {scope.target_id}
                )
            return and_(*(columns[kind].in_(ids) for kind, ids in grouped.items()))

        conditions = []
        for grant in principal.grants:
            if permission not in grant.permissions:
                continue
            condition = scope_condition(grant.scopes)
            if grant.delegated_from_user_id is not None:
                condition = and_(condition, scope_condition(grant.delegator_scopes))
            conditions.append(condition)
        if not conditions:
            return false()
        result = or_(*conditions)
        if principal.is_contractor:
            if principal.organization_id is None or ScopeType.CONTRACTOR not in columns:
                return false()
            result = and_(result, columns[ScopeType.CONTRACTOR] == principal.organization_id)
        return result

    @staticmethod
    def context_for_work_item(item: WorkItem) -> ResourceContext:
        return ResourceContext(
            project_id=item.project_id,
            object_id=item.object_id,
            location_id=item.location_id,
            section_id=item.section_id,
            system_id=item.system_id,
            contractor_organization_id=item.contractor_organization_id,
        )

    async def _load_scopes(
        self,
        session: AsyncSession,
        assignment_ids: set[UUID],
        now: datetime,
    ) -> dict[UUID, tuple[ScopeGrant, ...]]:
        if not assignment_ids:
            return {}
        rows = (
            await session.execute(
                select(UserAccessScope).where(
                    UserAccessScope.user_role_id.in_(assignment_ids),
                    UserAccessScope.revoked_at.is_(None),
                    UserAccessScope.valid_from <= now,
                    or_(UserAccessScope.valid_until.is_(None), UserAccessScope.valid_until > now),
                )
            )
        ).scalars()
        grouped: dict[UUID, list[ScopeGrant]] = defaultdict(list)
        for row in rows:
            scope_type = ScopeType(row.scope_type)
            target_id = self._target_id(row, scope_type)
            location_ids = frozenset({target_id})
            if scope_type == ScopeType.LOCATION and row.include_descendants:
                location_ids = await self.location_descendants(session, target_id)
            grouped[row.user_role_id].append(
                ScopeGrant(
                    scope_type=scope_type,
                    target_id=target_id,
                    include_descendants=row.include_descendants,
                    effective_location_ids=location_ids,
                )
            )
        return {key: tuple(value) for key, value in grouped.items()}

    @staticmethod
    def _target_id(scope: UserAccessScope, scope_type: ScopeType) -> UUID:
        target = {
            ScopeType.PROJECT: scope.project_id,
            ScopeType.OBJECT: scope.object_id,
            ScopeType.LOCATION: scope.location_id,
            ScopeType.SECTION: scope.section_id,
            ScopeType.SYSTEM: scope.system_id,
            ScopeType.CONTRACTOR: scope.contractor_organization_id,
        }[scope_type]
        if target is None:
            raise ValueError("Scope target is missing")
        return target

    @staticmethod
    async def location_descendants(session: AsyncSession, root_id: UUID) -> frozenset[UUID]:
        descendants = select(Location.id).where(Location.id == root_id).cte(recursive=True)
        descendants = descendants.union_all(
            select(Location.id).join(descendants, Location.parent_id == descendants.c.id)
        )
        values = (await session.execute(select(descendants.c.id))).scalars().all()
        return frozenset(values)

    @staticmethod
    def _scopes_allow(scopes: tuple[ScopeGrant, ...], context: ResourceContext) -> bool:
        if not scopes:
            return False
        grouped: dict[ScopeType, list[ScopeGrant]] = defaultdict(list)
        for scope in scopes:
            grouped[scope.scope_type].append(scope)
        context_targets = {
            ScopeType.PROJECT: context.project_id,
            ScopeType.OBJECT: context.object_id,
            ScopeType.LOCATION: context.location_id,
            ScopeType.SECTION: context.section_id,
            ScopeType.SYSTEM: context.system_id,
            ScopeType.CONTRACTOR: context.contractor_organization_id,
        }
        for scope_type, candidates in grouped.items():
            target = context_targets[scope_type]
            if target is None:
                return False
            if scope_type == ScopeType.LOCATION:
                if not any(target in candidate.effective_location_ids for candidate in candidates):
                    return False
            elif not any(target == candidate.target_id for candidate in candidates):
                return False
        return True

    @staticmethod
    def _work_item_scope_condition(scopes: tuple[ScopeGrant, ...]) -> ColumnElement[bool]:
        if not scopes:
            return false()
        grouped: dict[ScopeType, list[ScopeGrant]] = defaultdict(list)
        for scope in scopes:
            grouped[scope.scope_type].append(scope)
        columns = {
            ScopeType.PROJECT: WorkItem.project_id,
            ScopeType.OBJECT: WorkItem.object_id,
            ScopeType.LOCATION: WorkItem.location_id,
            ScopeType.SECTION: WorkItem.section_id,
            ScopeType.SYSTEM: WorkItem.system_id,
            ScopeType.CONTRACTOR: WorkItem.contractor_organization_id,
        }
        conditions: list[ColumnElement[bool]] = []
        for scope_type, candidates in grouped.items():
            if scope_type == ScopeType.LOCATION:
                ids = {
                    item for candidate in candidates for item in candidate.effective_location_ids
                }
            else:
                ids = {candidate.target_id for candidate in candidates}
            conditions.append(columns[scope_type].in_(ids))
        return and_(*conditions)

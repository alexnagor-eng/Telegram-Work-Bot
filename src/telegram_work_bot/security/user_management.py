"""Transactional user, role, scope, permission, and delegation management."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import UTC, datetime
from itertools import product
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    Organization,
    Permission,
    Project,
    Role,
    RolePermission,
    Section,
    User,
    UserAccessScope,
    UserRole,
    WebSession,
    WorkSystem,
)
from telegram_work_bot.security.access import (
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
    RoleGrant,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import PermissionCode, RoleCode, ScopeType
from telegram_work_bot.security.delegation import expire_due_delegations
from telegram_work_bot.security.passwords import PasswordService, normalize_email


class SecurityConflictError(RuntimeError):
    """The requested security state conflicts with an active record."""


class SecurityNotFoundError(LookupError):
    """A referenced security entity does not exist."""


@dataclass(frozen=True)
class ScopeSpec:
    scope_type: ScopeType
    target_id: UUID
    include_descendants: bool = False


class UserManagementService:
    """Apply all administrative security mutations through one audited service."""

    def __init__(self, minimum_password_length: int = 12) -> None:
        self.access = AccessService()
        self.passwords = PasswordService(minimum_password_length)

    async def create_user(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        full_name: str,
        email: str | None = None,
        password: str | None = None,
        telegram_id: int | None = None,
        organization_id: UUID | None = None,
        status: str = "PENDING",
    ) -> User:
        self._require_system_admin(actor)
        if not full_name.strip():
            raise ValueError("Full name is required")
        if status not in {"PENDING", "ACTIVE", "BLOCKED"}:
            raise ValueError("Unsupported user status")
        normalized_email = normalize_email(email) if email is not None else None
        if password is not None and normalized_email is None:
            raise ValueError("Email is required for password authentication")
        if telegram_id is not None and telegram_id <= 0:
            raise ValueError("Telegram ID must be positive")
        uniqueness_keys = []
        if normalized_email is not None:
            uniqueness_keys.append(f"user-email:{normalized_email}")
        if telegram_id is not None:
            uniqueness_keys.append(f"user-telegram:{telegram_id}")
        for key in sorted(uniqueness_keys):
            await self._lock_security_key(session, key)
        duplicate_email = (
            await session.scalar(select(User.id).where(func.lower(User.email) == normalized_email))
            if normalized_email is not None
            else None
        )
        duplicate_telegram = (
            await session.scalar(select(User.id).where(User.telegram_id == telegram_id))
            if telegram_id is not None
            else None
        )
        if duplicate_email is not None or duplicate_telegram is not None:
            raise SecurityConflictError("A user with this login identity already exists")
        if organization_id is not None:
            organization_exists = await session.scalar(
                select(Organization.id)
                .where(
                    Organization.id == organization_id,
                    Organization.archived_at.is_(None),
                )
                .with_for_update()
            )
            if organization_exists is None:
                raise SecurityNotFoundError("Organization not found")
        user = User(
            full_name=full_name.strip(),
            email=normalized_email,
            password_hash=self.passwords.hash(password) if password is not None else None,
            telegram_id=telegram_id,
            organization_id=organization_id,
            status=status,
        )
        session.add(user)
        await session.flush()
        AuditService.record(
            session,
            action="USER_CREATE",
            entity_type="USER",
            entity_id=user.id,
            actor_user_id=actor.user_id,
            details={"status": status, "has_web_login": password is not None},
        )
        await session.flush()
        return user

    async def set_user_blocked(
        self,
        session: AsyncSession,
        actor: Principal,
        user_id: UUID,
        *,
        blocked: bool,
    ) -> User:
        self._require_system_admin(actor)
        if actor.user_id == user_id and blocked:
            raise SecurityConflictError(
                "A system administrator cannot block the active session user"
            )
        user = await session.get(User, user_id, with_for_update=True)
        if user is None or user.archived_at is not None:
            raise SecurityNotFoundError("User not found")
        previous = user.status
        user.status = "BLOCKED" if blocked else "ACTIVE"
        revoked_sessions = 0
        if blocked:
            current_time = datetime.now(UTC)
            active_sessions = tuple(
                (
                    await session.execute(
                        select(WebSession).where(
                            WebSession.user_id == user.id,
                            WebSession.revoked_at.is_(None),
                        )
                    )
                ).scalars()
            )
            for web_session in active_sessions:
                web_session.revoked_at = current_time
            revoked_sessions = len(active_sessions)
        AuditService.record(
            session,
            action="USER_BLOCK" if blocked else "USER_UNBLOCK",
            entity_type="USER",
            entity_id=user.id,
            actor_user_id=actor.user_id,
            details={
                "from_status": previous,
                "to_status": user.status,
                "revoked_sessions": revoked_sessions,
            },
        )
        await session.flush()
        return user

    async def assign_role(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        user_id: UUID,
        role_code: RoleCode,
        scopes: tuple[ScopeSpec, ...],
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> UserRole:
        current_time = datetime.now(UTC)
        start = valid_from or current_time
        if len(scopes) > 100:
            raise ValueError("A role assignment supports at most 100 scopes")
        if valid_until is not None and valid_until <= start:
            raise ValueError("Role validity end must be after its start")
        role = await self._get_role(session, role_code)
        target_user = await self._get_active_user(session, user_id)
        await self._lock_security_key(session, f"user-role:{user_id}:{role.id}")
        await self._ensure_no_active_role(session, user_id, role.id)
        if role_code == RoleCode.SYSTEM_ADMIN:
            self._require_system_admin(actor)
            if scopes:
                raise ValueError("SYSTEM_ADMIN must not have a partial scope")
            if target_user.organization_id is not None:
                organization_kind = await session.scalar(
                    select(Organization.kind).where(Organization.id == target_user.organization_id)
                )
                if organization_kind in {"CONTRACTOR", "SUBCONTRACTOR"}:
                    raise SecurityConflictError(
                        "CONTRACTOR and SUBCONTRACTOR users cannot be assigned SYSTEM_ADMIN"
                    )
        else:
            if not scopes:
                raise ValueError("A non-system role requires at least one access scope")
            await self._validate_assignment_authority(session, actor, role.id, scopes)

        assignment = UserRole(
            user_id=user_id,
            role_id=role.id,
            assigned_by_id=actor.user_id,
            delegated_from_user_id=None,
            valid_from=start,
            valid_until=valid_until,
        )
        session.add(assignment)
        await session.flush()
        for spec in scopes:
            session.add(self._scope_model(assignment.id, spec, start, valid_until))
        AuditService.record(
            session,
            action="ROLE_ASSIGN",
            entity_type="USER_ROLE",
            entity_id=assignment.id,
            actor_user_id=actor.user_id,
            details={"user_id": user_id, "role": role_code, "scope_count": len(scopes)},
        )
        await session.flush()
        return assignment

    async def revoke_role(
        self,
        session: AsyncSession,
        actor: Principal,
        assignment_id: UUID,
        *,
        now: datetime | None = None,
    ) -> None:
        current_time = now or datetime.now(UTC)
        assignment = await session.get(
            UserRole, assignment_id, with_for_update=True, populate_existing=True
        )
        if assignment is None or assignment.revoked_at is not None:
            raise SecurityNotFoundError("Active role assignment not found")
        scopes = tuple(
            (
                await session.execute(
                    select(UserAccessScope).where(
                        UserAccessScope.user_role_id == assignment.id,
                        UserAccessScope.revoked_at.is_(None),
                    )
                )
            ).scalars()
        )
        if not actor.is_system_admin:
            if assignment.delegated_from_user_id != actor.user_id:
                contexts = [
                    await self._scope_context(session, self._scope_spec(row)) for row in scopes
                ]
                if not contexts or not all(
                    self.access.allows(actor, PermissionCode.ACCESS_MANAGE, context)
                    for context in contexts
                ):
                    raise AccessDeniedError("Access denied")
        assignment.revoked_at = current_time
        assignment.revoked_by_id = actor.user_id
        for scope in scopes:
            scope.revoked_at = current_time
        AuditService.record(
            session,
            action="DELEGATION_REVOKE"
            if assignment.delegated_from_user_id is not None
            else "ROLE_REVOKE",
            entity_type="USER_ROLE",
            entity_id=assignment.id,
            actor_user_id=actor.user_id,
        )
        await session.flush()

    async def add_scope(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        assignment_id: UUID,
        spec: ScopeSpec,
    ) -> UserAccessScope:
        assignment = await session.get(UserRole, assignment_id)
        if assignment is None or assignment.revoked_at is not None:
            raise SecurityNotFoundError("Active role assignment not found")
        if assignment.delegated_from_user_id is not None:
            raise SecurityConflictError(
                "Delegation scopes are immutable; revoke and recreate the delegation"
            )
        existing_specs = tuple(
            self._scope_spec(row)
            for row in (
                await session.execute(
                    select(UserAccessScope).where(
                        UserAccessScope.user_role_id == assignment.id,
                        UserAccessScope.revoked_at.is_(None),
                    )
                )
            ).scalars()
        )
        await self._validate_assignment_authority(
            session,
            actor,
            assignment.role_id,
            (*existing_specs, spec),
        )
        scope = self._scope_model(
            assignment.id,
            spec,
            assignment.valid_from,
            assignment.valid_until,
        )
        session.add(scope)
        await session.flush()
        AuditService.record(
            session,
            action="SCOPE_ADD",
            entity_type="USER_ACCESS_SCOPE",
            entity_id=scope.id,
            actor_user_id=actor.user_id,
            details={"scope_type": spec.scope_type, "target_id": spec.target_id},
        )
        await session.flush()
        return scope

    async def revoke_scope(
        self,
        session: AsyncSession,
        actor: Principal,
        scope_id: UUID,
        *,
        now: datetime | None = None,
    ) -> None:
        # Match role revocation/expiry: lock the parent before any child row.
        assignment_id = await session.scalar(
            select(UserAccessScope.user_role_id).where(UserAccessScope.id == scope_id)
        )
        if assignment_id is None:
            raise SecurityNotFoundError("Active access scope not found")
        assignment = await session.get(
            UserRole, assignment_id, with_for_update=True, populate_existing=True
        )
        scope = await session.get(
            UserAccessScope, scope_id, with_for_update=True, populate_existing=True
        )
        # Re-read after waiting, including objects already present in the identity map.
        if scope is None or scope.revoked_at is not None or scope.user_role_id != assignment_id:
            raise SecurityNotFoundError("Active access scope not found")
        if assignment is None or assignment.revoked_at is not None:
            raise SecurityNotFoundError("Active role assignment not found")
        if assignment.delegated_from_user_id is not None:
            raise SecurityConflictError(
                "Delegation scopes are immutable; revoke and recreate the delegation"
            )
        active_scopes = tuple(
            (
                await session.execute(
                    select(UserAccessScope).where(
                        UserAccessScope.user_role_id == assignment.id,
                        UserAccessScope.revoked_at.is_(None),
                    )
                )
            ).scalars()
        )
        same_dimension = sum(item.scope_type == scope.scope_type for item in active_scopes)
        if len(active_scopes) > 1 and same_dimension == 1:
            raise SecurityConflictError(
                "Removing the last scope in a dimension could broaden access; replace the role"
            )
        context = await self._scope_context(session, self._scope_spec(scope))
        if not actor.is_system_admin and not self.access.allows(
            actor, PermissionCode.ACCESS_MANAGE, context
        ):
            raise AccessDeniedError("Access denied")
        scope.revoked_at = now or datetime.now(UTC)
        AuditService.record(
            session,
            action="SCOPE_REVOKE",
            entity_type="USER_ACCESS_SCOPE",
            entity_id=scope.id,
            actor_user_id=actor.user_id,
        )
        await session.flush()

    async def change_role_permission(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        role_code: RoleCode,
        permission_code: PermissionCode,
        grant: bool,
    ) -> None:
        self._require_system_admin(actor)
        role = await self._get_role(session, role_code)
        permission = (
            await session.execute(select(Permission).where(Permission.code == permission_code))
        ).scalar_one_or_none()
        if permission is None or permission.archived_at is not None:
            raise SecurityNotFoundError("Permission not found")
        await self._lock_security_key(session, f"role-permission:{role.id}:{permission.id}")
        link = await session.get(RolePermission, (role.id, permission.id))
        if grant and link is None:
            session.add(
                RolePermission(
                    role_id=role.id,
                    permission_id=permission.id,
                    granted_by_id=actor.user_id,
                )
            )
        elif not grant and link is not None:
            await session.delete(link)
        else:
            return
        AuditService.record(
            session,
            action="PERMISSION_GRANT" if grant else "PERMISSION_REVOKE",
            entity_type="ROLE",
            entity_id=role.id,
            actor_user_id=actor.user_id,
            details={"role": role_code, "permission": permission_code},
        )
        await session.flush()

    async def create_delegation(
        self,
        session: AsyncSession,
        actor: Principal,
        *,
        delegate_user_id: UUID,
        source_assignment_id: UUID,
        scopes: tuple[ScopeSpec, ...],
        valid_from: datetime,
        valid_until: datetime,
    ) -> UserRole:
        now = datetime.now(UTC)
        if valid_from < now:
            valid_from = now
        if valid_until <= valid_from:
            raise ValueError("Delegation end must be after its start")
        if not scopes:
            raise ValueError("Delegation requires an explicit scope")
        if len({scope.scope_type for scope in scopes}) != len(scopes):
            raise ValueError("Delegation supports one target per scope dimension")
        source = await session.get(UserRole, source_assignment_id)
        if (
            source is None
            or source.user_id != actor.user_id
            or source.delegated_from_user_id is not None
            or source.revoked_at is not None
            or source.valid_from > now
            or (source.valid_until is not None and source.valid_until <= now)
        ):
            raise AccessDeniedError("Only an active direct role can be delegated")
        role = await session.get(Role, source.role_id)
        if role is None or role.archived_at is not None or role.code == RoleCode.SYSTEM_ADMIN:
            raise AccessDeniedError("This role cannot be delegated")
        if source.valid_until is not None and valid_until > source.valid_until:
            raise AccessDeniedError("Delegation cannot outlive the source assignment")
        delegate = await self._get_active_user(session, delegate_user_id)
        if actor.is_contractor and delegate.organization_id != actor.organization_id:
            raise AccessDeniedError(
                "A contractor delegation cannot cross the principal's organization"
            )
        await self._lock_security_key(session, f"user-role:{delegate_user_id}:{source.role_id}")
        await self._ensure_no_active_role(session, delegate_user_id, source.role_id)
        source_grant = next(
            (grant for grant in actor.grants if grant.assignment_id == source_assignment_id),
            None,
        )
        if source_grant is None:
            raise AccessDeniedError("Source role is not effective")
        requested_context = await self._combined_context(session, scopes)
        if not self.access.grant_allows(source_grant, requested_context):
            raise AccessDeniedError("Delegation scope exceeds the source role")
        self._validate_descendant_delegation(source_grant, scopes)

        delegated = UserRole(
            user_id=delegate_user_id,
            role_id=source.role_id,
            assigned_by_id=actor.user_id,
            delegated_from_user_id=actor.user_id,
            valid_from=valid_from,
            valid_until=valid_until,
        )
        session.add(delegated)
        await session.flush()
        for spec in scopes:
            session.add(self._scope_model(delegated.id, spec, valid_from, valid_until))
        AuditService.record(
            session,
            action="DELEGATION_CREATE",
            entity_type="USER_ROLE",
            entity_id=delegated.id,
            actor_user_id=actor.user_id,
            details={
                "delegate_user_id": delegate_user_id,
                "role": role.code,
                "scope_count": len(scopes),
                "valid_until": valid_until,
            },
        )
        await session.flush()
        return delegated

    async def expire_due_delegations(
        self,
        session: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> int:
        return await expire_due_delegations(session, now=now)

    async def _validate_assignment_authority(
        self,
        session: AsyncSession,
        actor: Principal,
        role_id: UUID,
        scopes: tuple[ScopeSpec, ...],
    ) -> None:
        if actor.is_system_admin:
            for spec in scopes:
                await self._scope_context(session, spec)
            return
        role_permission_codes = await self._role_permission_codes(session, role_id)
        required_permissions = role_permission_codes | {str(PermissionCode.ACCESS_MANAGE)}
        for context in await self._effective_contexts(session, scopes):
            if not all(
                self.access.allows(actor, permission, context)
                for permission in required_permissions
            ):
                raise AccessDeniedError(
                    "Role permissions or scope exceed the actor's contextual access"
                )

    async def _effective_contexts(
        self,
        session: AsyncSession,
        scopes: tuple[ScopeSpec, ...],
    ) -> tuple[ResourceContext, ...]:
        if not scopes:
            return ()
        grouped: dict[ScopeType, list[ResourceContext]] = {}
        for spec in scopes:
            contexts = [await self._scope_context(session, spec)]
            if spec.scope_type == ScopeType.LOCATION and spec.include_descendants:
                descendants = await self.access.location_descendants(session, spec.target_id)
                contexts = [
                    await self._scope_context(session, ScopeSpec(ScopeType.LOCATION, target_id))
                    for target_id in descendants
                ]
            grouped.setdefault(spec.scope_type, []).extend(contexts)

        effective: list[ResourceContext] = []
        for candidates in product(*grouped.values()):
            combined = ResourceContext()
            try:
                for context in candidates:
                    combined = self._merge_context(combined, context)
            except ValueError:
                continue
            effective.append(combined)
        if not effective:
            raise ValueError("Scope targets do not form a compatible resource context")
        return tuple(effective)

    @staticmethod
    async def _role_permission_codes(session: AsyncSession, role_id: UUID) -> set[str]:
        return set(
            (
                await session.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(
                        RolePermission.role_id == role_id,
                        Permission.archived_at.is_(None),
                    )
                )
            ).scalars()
        )

    async def _combined_context(
        self,
        session: AsyncSession,
        scopes: tuple[ScopeSpec, ...],
    ) -> ResourceContext:
        if len({scope.scope_type for scope in scopes}) != len(scopes):
            raise ValueError("Only one target per scope dimension is supported for this operation")
        combined = ResourceContext()
        for scope in scopes:
            combined = self._merge_context(combined, await self._scope_context(session, scope))
        return combined

    async def _scope_context(
        self,
        session: AsyncSession,
        spec: ScopeSpec,
    ) -> ResourceContext:
        if spec.scope_type == ScopeType.PROJECT:
            project_id = await session.scalar(
                select(Project.id).where(
                    Project.id == spec.target_id,
                    Project.archived_at.is_(None),
                )
            )
            if project_id is not None:
                return ResourceContext(project_id=project_id)
        elif spec.scope_type == ScopeType.OBJECT:
            object_row = (
                await session.execute(
                    select(ConstructionObject.id, ConstructionObject.project_id).where(
                        ConstructionObject.id == spec.target_id,
                        ConstructionObject.archived_at.is_(None),
                    )
                )
            ).one_or_none()
            if object_row is not None:
                return ResourceContext(
                    project_id=object_row.project_id,
                    object_id=object_row.id,
                )
        elif spec.scope_type == ScopeType.LOCATION:
            location_row = (
                await session.execute(
                    select(Location.id, Location.object_id, ConstructionObject.project_id)
                    .join(ConstructionObject, ConstructionObject.id == Location.object_id)
                    .where(Location.id == spec.target_id, Location.archived_at.is_(None))
                )
            ).one_or_none()
            if location_row is not None:
                return ResourceContext(
                    project_id=location_row.project_id,
                    object_id=location_row.object_id,
                    location_id=location_row.id,
                )
        elif spec.scope_type == ScopeType.SECTION:
            section_row = (
                await session.execute(
                    select(Section.id, Section.project_id).where(
                        Section.id == spec.target_id,
                        Section.archived_at.is_(None),
                    )
                )
            ).one_or_none()
            if section_row is not None:
                return ResourceContext(
                    project_id=section_row.project_id,
                    section_id=section_row.id,
                )
        elif spec.scope_type == ScopeType.SYSTEM:
            system_row = (
                await session.execute(
                    select(WorkSystem.id, WorkSystem.section_id, Section.project_id)
                    .join(Section, Section.id == WorkSystem.section_id)
                    .where(WorkSystem.id == spec.target_id, WorkSystem.archived_at.is_(None))
                )
            ).one_or_none()
            if system_row is not None:
                return ResourceContext(
                    project_id=system_row.project_id,
                    section_id=system_row.section_id,
                    system_id=system_row.id,
                )
        elif spec.scope_type == ScopeType.CONTRACTOR:
            organization_id = await session.scalar(
                select(Organization.id).where(
                    Organization.id == spec.target_id,
                    Organization.kind.in_(["CONTRACTOR", "SUBCONTRACTOR"]),
                    Organization.archived_at.is_(None),
                )
            )
            if organization_id is not None:
                return ResourceContext(contractor_organization_id=organization_id)
        raise SecurityNotFoundError("Scope target not found")

    @staticmethod
    def _merge_context(left: ResourceContext, right: ResourceContext) -> ResourceContext:
        values: dict[str, UUID | None] = {}
        for field in fields(ResourceContext):
            left_value = getattr(left, field.name)
            right_value = getattr(right, field.name)
            if left_value is not None and right_value is not None and left_value != right_value:
                raise ValueError("Scope targets belong to incompatible hierarchies")
            values[field.name] = left_value or right_value
        return ResourceContext(**values)

    @staticmethod
    def _validate_descendant_delegation(
        source_grant: RoleGrant,
        scopes: tuple[ScopeSpec, ...],
    ) -> None:
        requested_descendants = [
            scope
            for scope in scopes
            if scope.scope_type == ScopeType.LOCATION and scope.include_descendants
        ]
        if not requested_descendants:
            return
        source_locations = [
            scope for scope in source_grant.scopes if scope.scope_type == ScopeType.LOCATION
        ]
        if source_locations and not all(
            any(
                source.include_descendants and requested.target_id in source.effective_location_ids
                for source in source_locations
            )
            for requested in requested_descendants
        ):
            raise AccessDeniedError("Delegation cannot expand location descendants")

    @staticmethod
    def _scope_model(
        assignment_id: UUID,
        spec: ScopeSpec,
        valid_from: datetime,
        valid_until: datetime | None,
    ) -> UserAccessScope:
        return UserAccessScope(
            user_role_id=assignment_id,
            scope_type=spec.scope_type,
            project_id=spec.target_id if spec.scope_type == ScopeType.PROJECT else None,
            object_id=spec.target_id if spec.scope_type == ScopeType.OBJECT else None,
            location_id=spec.target_id if spec.scope_type == ScopeType.LOCATION else None,
            section_id=spec.target_id if spec.scope_type == ScopeType.SECTION else None,
            system_id=spec.target_id if spec.scope_type == ScopeType.SYSTEM else None,
            contractor_organization_id=(
                spec.target_id if spec.scope_type == ScopeType.CONTRACTOR else None
            ),
            include_descendants=spec.include_descendants,
            valid_from=valid_from,
            valid_until=valid_until,
        )

    @staticmethod
    def _scope_spec(scope: UserAccessScope) -> ScopeSpec:
        scope_type = ScopeType(scope.scope_type)
        target_id = AccessService._target_id(scope, scope_type)
        return ScopeSpec(scope_type, target_id, scope.include_descendants)

    @staticmethod
    async def _get_role(session: AsyncSession, role_code: RoleCode) -> Role:
        role = (
            await session.execute(
                select(Role).where(Role.code == role_code, Role.archived_at.is_(None))
            )
        ).scalar_one_or_none()
        if role is None:
            raise SecurityNotFoundError("Role not found")
        return role

    @staticmethod
    async def _get_active_user(session: AsyncSession, user_id: UUID) -> User:
        user = (
            await session.execute(
                select(User).where(
                    User.id == user_id,
                    User.status == "ACTIVE",
                    User.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if user is None:
            raise SecurityNotFoundError("Active user not found")
        return user

    @staticmethod
    async def _ensure_no_active_role(
        session: AsyncSession,
        user_id: UUID,
        role_id: UUID,
    ) -> None:
        now = datetime.now(UTC)
        # Direct assignments reserve the unique user/role pair until explicitly
        # revoked, even when their access has expired. Keep delegation expiry
        # handling in its existing lifecycle.
        existing = await session.scalar(
            select(UserRole.id).where(
                UserRole.user_id == user_id,
                UserRole.role_id == role_id,
                UserRole.revoked_at.is_(None),
                or_(
                    UserRole.delegated_from_user_id.is_(None),
                    and_(
                        UserRole.valid_from <= now,
                        or_(UserRole.valid_until.is_(None), UserRole.valid_until > now),
                    ),
                ),
            )
        )
        if existing is not None:
            raise SecurityConflictError(
                "User already has an unrevoked role assignment; revoke it before assigning again"
            )

    @staticmethod
    def _require_system_admin(actor: Principal) -> None:
        if not actor.is_system_admin:
            raise AccessDeniedError("SYSTEM_ADMIN permission is required")

    @staticmethod
    async def _lock_security_key(session: AsyncSession, key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": key},
        )

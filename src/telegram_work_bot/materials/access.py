"""Opt-in authorization for the Materials foundation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.db.models import (
    ConstructionObject,
    Location,
    MaterialGrant,
    Organization,
    Project,
    Section,
    User,
    UserRole,
    WorkSystem,
)
from telegram_work_bot.security.access import (
    CONTRACTOR_KINDS,
    AccessDeniedError,
    AccessService,
    Principal,
    ResourceContext,
)
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import RoleCode


class MaterialPermission(StrEnum):
    ACCESS_MANAGE = "materials.access.manage"
    VIEW = "materials.view"
    EXPORT = "materials.export"
    PLAN = "materials.plan"
    POLICY_MANAGE = "materials.logistics.policy.manage"
    LOGISTICS_MANAGE = "materials.logistics.manage"
    READINESS_CONFIRM = "materials.readiness.confirm"
    EXCEPTION_APPROVE = "materials.exception.approve"
    RECEIPT_CONFIRM = "materials.receipt.confirm"
    RECEIPT_EXCEPTION_APPROVE = "materials.receipt.exception.approve"
    ALLOCATION_MANAGE = "materials.allocation.manage"
    CONVERSION_APPROVE = "materials.conversion.approve"

    INSPECTION_ASSIGN = "materials.inspection.assign"
    INSPECTION_DECIDE = "materials.inspection.decide"
    INSPECTION_DOCUMENTS = "materials.inspection.documents"
    INSPECTION_CUSTOMER = "materials.inspection.customer"
    INSPECTION_EXPORT = "materials.inspection.export"

    STOCK_MOVE = "materials.stock.move"
    STOCK_ISSUE = "materials.stock.issue"
    STOCK_RETURN = "materials.stock.return"
    TRANSFER_ACKNOWLEDGE = "materials.transfer.acknowledge"
    STOCK_CORRECT = "materials.stock.correct"
    STOCK_CORRECT_APPROVE = "materials.stock.correct.approve"
    JOURNAL_EDIT = "materials.journal.edit"
    JOURNAL_APPROVE = "materials.journal.approve"
    JOURNAL_EXPORT = "materials.journal.export"
    CHAT_MANAGE = "materials.chat.manage"
    DOCUMENT_HANDOVER = "materials.document.handover"
    DOCUMENT_VIEW = "materials.document.view"
    DOCUMENT_UPLOAD = "materials.document.upload"
    DOCUMENT_REVIEW = "materials.document.review"


DOCUMENT_ROLES = {
    RoleCode.PROJECT_ADMIN,
    RoleCode.SITE_MANAGER,
    RoleCode.FOREMAN,
    RoleCode.CONTROLLER,
}

ELIGIBLE_ROLES = {
    MaterialPermission.DOCUMENT_HANDOVER: DOCUMENT_ROLES,
    MaterialPermission.CHAT_MANAGE: {RoleCode.PROJECT_ADMIN},
    MaterialPermission.DOCUMENT_VIEW: DOCUMENT_ROLES | {RoleCode.CONTRACTOR},
    MaterialPermission.DOCUMENT_UPLOAD: DOCUMENT_ROLES,
    MaterialPermission.DOCUMENT_REVIEW: DOCUMENT_ROLES,
    MaterialPermission.STOCK_MOVE: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.STOCK_ISSUE: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.STOCK_RETURN: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.TRANSFER_ACKNOWLEDGE: {
        RoleCode.CONTRACTOR,
        RoleCode.SITE_MANAGER,
        RoleCode.FOREMAN,
    },
    MaterialPermission.STOCK_CORRECT: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.STOCK_CORRECT_APPROVE: {RoleCode.PROJECT_ADMIN, RoleCode.PROJECT_MANAGER},
    MaterialPermission.JOURNAL_EDIT: {
        RoleCode.CONTROLLER,
        RoleCode.SITE_MANAGER,
        RoleCode.PROJECT_MANAGER,
    },
    MaterialPermission.JOURNAL_APPROVE: {RoleCode.CONTROLLER, RoleCode.PROJECT_MANAGER},
    MaterialPermission.JOURNAL_EXPORT: {
        RoleCode.MANAGEMENT,
        RoleCode.CONTROLLER,
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
    },
    MaterialPermission.INSPECTION_ASSIGN: {RoleCode.PROJECT_MANAGER, RoleCode.SITE_MANAGER},
    MaterialPermission.INSPECTION_DECIDE: {RoleCode.CONTROLLER},
    MaterialPermission.INSPECTION_CUSTOMER: {RoleCode.CONTROLLER},
    MaterialPermission.INSPECTION_DOCUMENTS: {RoleCode.PROJECT_MANAGER, RoleCode.CONTROLLER},
    MaterialPermission.INSPECTION_EXPORT: {
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
        RoleCode.CONTROLLER,
        RoleCode.MANAGEMENT,
    },
    MaterialPermission.ACCESS_MANAGE: {RoleCode.PROJECT_ADMIN},
    MaterialPermission.VIEW: set(RoleCode),
    MaterialPermission.EXPORT: {
        RoleCode.PROJECT_ADMIN,
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
        RoleCode.FOREMAN,
        RoleCode.CONTROLLER,
        RoleCode.MANAGEMENT,
        RoleCode.VIEWER,
        RoleCode.CONTRACTOR,
    },
    MaterialPermission.PLAN: {
        RoleCode.PROJECT_ADMIN,
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
    },
    MaterialPermission.POLICY_MANAGE: {RoleCode.PROJECT_ADMIN},
    MaterialPermission.LOGISTICS_MANAGE: {
        RoleCode.PROJECT_ADMIN,
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
    },
    MaterialPermission.READINESS_CONFIRM: {
        RoleCode.PROJECT_ADMIN,
        RoleCode.PROJECT_MANAGER,
        RoleCode.SITE_MANAGER,
    },
    MaterialPermission.EXCEPTION_APPROVE: {RoleCode.PROJECT_ADMIN, RoleCode.PROJECT_MANAGER},
    MaterialPermission.RECEIPT_EXCEPTION_APPROVE: {
        RoleCode.PROJECT_ADMIN,
        RoleCode.PROJECT_MANAGER,
    },
    MaterialPermission.RECEIPT_CONFIRM: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.ALLOCATION_MANAGE: {RoleCode.SITE_MANAGER, RoleCode.FOREMAN},
    MaterialPermission.CONVERSION_APPROVE: {RoleCode.PROJECT_MANAGER, RoleCode.CONTROLLER},
}


@dataclass(frozen=True)
class MaterialScope:
    project_id: UUID
    object_id: UUID
    location_id: UUID | None = None
    section_id: UUID | None = None
    system_id: UUID | None = None
    contractor_organization_id: UUID | None = None

    def resource(self) -> ResourceContext:
        return ResourceContext(
            self.project_id,
            self.object_id,
            self.location_id,
            self.section_id,
            self.system_id,
            self.contractor_organization_id,
        )

    @classmethod
    def from_grant(cls, grant: MaterialGrant) -> MaterialScope:
        return cls(
            grant.project_id,
            grant.object_id,
            grant.location_id,
            grant.section_id,
            grant.system_id,
            grant.contractor_organization_id,
        )

    def contains(self, other: MaterialScope) -> bool:
        return (
            self.project_id == other.project_id
            and self.object_id == other.object_id
            and all(
                bound is None or bound == target
                for bound, target in (
                    (self.location_id, other.location_id),
                    (self.section_id, other.section_id),
                    (self.system_id, other.system_id),
                    (self.contractor_organization_id, other.contractor_organization_id),
                )
            )
        )


class MaterialAccess:
    def __init__(self) -> None:
        self.access = AccessService()

    async def lock_scope(self, session: AsyncSession, project_id: UUID, object_id: UUID) -> None:
        # Match CatalogService's owner/project/object order for the shared
        # hierarchy. The reparent trigger also updates the object.
        owner_id = await session.scalar(
            select(Project.owner_organization_id).where(Project.id == project_id)
        )
        if owner_id is None:
            raise AccessDeniedError("Access denied")
        ancestors: dict[UUID, UUID | None] = {}
        parent_id: UUID | None = owner_id
        while parent_id is not None:
            if parent_id in ancestors:
                raise AccessDeniedError("Access denied")
            parent = (
                await session.execute(
                    select(Organization.parent_id).where(Organization.id == parent_id)
                )
            ).one_or_none()
            if parent is None:
                raise AccessDeniedError("Access denied")
            ancestors[parent_id] = parent.parent_id
            parent_id = parent.parent_id
        for ancestor_id, expected_parent in reversed(ancestors.items()):
            locked = (
                await session.execute(
                    select(Organization.parent_id)
                    .where(Organization.id == ancestor_id)
                    .with_for_update(read=True)
                )
            ).one_or_none()
            if locked is None or locked.parent_id != expected_parent:
                raise AccessDeniedError("Access denied")
        project = await session.scalar(
            select(Project.id)
            .where(Project.id == project_id, Project.owner_organization_id == owner_id)
            .with_for_update(read=True)
        )
        if project is None:
            raise AccessDeniedError("Access denied")
        await session.execute(
            select(ConstructionObject.id)
            .where(ConstructionObject.id == object_id, ConstructionObject.project_id == project_id)
            .with_for_update(read=True)
        )

    async def lock_principals(self, session: AsyncSession, *user_ids: UUID) -> None:
        """Serialize blocking and direct role/scope revocation with Materials posting."""
        await session.execute(
            select(User)
            .where(User.id.in_(user_ids))
            .order_by(User.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        await session.execute(
            select(UserRole)
            .where(UserRole.user_id.in_(user_ids))
            .order_by(UserRole.id)
            # Scope additions take a foreign-key KEY SHARE lock on the assignment.
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def principal(self, session: AsyncSession, user_id: UUID) -> Principal:
        principal = await self.access.load_principal(session, user_id)
        if principal is None:
            raise AccessDeniedError("Access denied")
        return principal

    async def validate_scope(
        self, session: AsyncSession, scope: MaterialScope, *, historical: bool = False
    ) -> None:
        object_id = await session.scalar(
            select(ConstructionObject.id)
            .join(Project, Project.id == ConstructionObject.project_id)
            .where(
                ConstructionObject.id == scope.object_id,
                Project.id == scope.project_id,
                ConstructionObject.archived_at.is_(None),
                Project.archived_at.is_(None),
            )
        )
        if object_id is None:
            raise AccessDeniedError("Access denied")
        if scope.location_id is not None and not await session.scalar(
            select(Location.id).where(
                Location.id == scope.location_id,
                Location.object_id == object_id,
                (true() if historical else Location.archived_at.is_(None)),
            )
        ):
            raise AccessDeniedError("Access denied")
        if scope.section_id is not None and not await session.scalar(
            select(Section.id).where(
                Section.id == scope.section_id,
                Section.project_id == scope.project_id,
                (true() if historical else Section.archived_at.is_(None)),
            )
        ):
            raise AccessDeniedError("Access denied")
        if scope.system_id is not None and (
            scope.section_id is None
            or not await session.scalar(
                select(WorkSystem.id).where(
                    WorkSystem.id == scope.system_id,
                    WorkSystem.section_id == scope.section_id,
                    (true() if historical else WorkSystem.archived_at.is_(None)),
                )
            )
        ):
            raise AccessDeniedError("Access denied")
        if scope.contractor_organization_id is not None and not await session.scalar(
            select(Organization.id).where(
                Organization.id == scope.contractor_organization_id,
                Organization.kind.in_(CONTRACTOR_KINDS),
                (true() if historical else Organization.archived_at.is_(None)),
            )
        ):
            raise AccessDeniedError("Access denied")

    def assignments(
        self, principal: Principal, scope: MaterialScope, permission: MaterialPermission
    ) -> set[UUID]:
        if not principal.is_contractor and any(
            grant.role_code == RoleCode.CONTRACTOR and grant.delegated_from_user_id is None
            for grant in principal.grants
        ):
            return set()
        if principal.is_contractor and (
            principal.organization_id != scope.contractor_organization_id
            or permission
            not in {
                MaterialPermission.VIEW,
                MaterialPermission.EXPORT,
                MaterialPermission.TRANSFER_ACKNOWLEDGE,
                MaterialPermission.DOCUMENT_VIEW,
            }
        ):
            return set()
        return {
            grant.assignment_id
            for grant in principal.grants
            if grant.delegated_from_user_id is None
            and (
                (
                    grant.role_code == RoleCode.SYSTEM_ADMIN
                    and principal.is_system_admin
                    and permission
                    not in {
                        MaterialPermission.INSPECTION_ASSIGN,
                        MaterialPermission.INSPECTION_DECIDE,
                        MaterialPermission.INSPECTION_CUSTOMER,
                        MaterialPermission.INSPECTION_DOCUMENTS,
                        MaterialPermission.INSPECTION_EXPORT,
                    }
                )
                or (
                    grant.role_code in ELIGIBLE_ROLES[permission]
                    and self.access.grant_allows(grant, scope.resource())
                )
            )
        }

    async def require_export(
        self, session: AsyncSession, principal: Principal, scope: MaterialScope
    ) -> None:
        await self.require(session, principal, MaterialPermission.VIEW, scope)
        await self.require(session, principal, MaterialPermission.EXPORT, scope)

    async def require(
        self,
        session: AsyncSession,
        principal: Principal,
        permission: MaterialPermission,
        scope: MaterialScope,
        *,
        historical: bool = False,
    ) -> None:
        """Call inside the transaction, after locking and loading the principal."""
        await self.validate_scope(session, scope, historical=historical)
        assignments = self.assignments(principal, scope, permission)
        grants = (
            await session.scalars(
                select(MaterialGrant)
                .where(
                    MaterialGrant.assignment_id.in_(assignments),
                    MaterialGrant.permission_code == permission,
                    MaterialGrant.project_id == scope.project_id,
                    MaterialGrant.object_id == scope.object_id,
                    MaterialGrant.revoked_at.is_(None),
                )
                .order_by(MaterialGrant.id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not any(MaterialScope.from_grant(grant).contains(scope) for grant in grants):
            raise AccessDeniedError("Access denied")

    async def provision(
        self,
        session: AsyncSession,
        actor_id: UUID,
        assignment_id: UUID,
        permission: MaterialPermission,
        scope: MaterialScope,
    ) -> UUID:
        """Normal provisioner needs management and the right it passes on."""
        await self.lock_scope(session, scope.project_id, scope.object_id)
        target_user = await self._target(session, actor_id, assignment_id)
        actor = await self.principal(session, actor_id)
        if actor.is_contractor or permission == MaterialPermission.ACCESS_MANAGE:
            raise AccessDeniedError("Access denied")
        await self.require(session, actor, MaterialPermission.ACCESS_MANAGE, scope)
        await self.require(session, actor, permission, scope)
        return await self._insert(session, actor_id, assignment_id, target_user, permission, scope)

    async def owner_provision(
        self,
        session: AsyncSession,
        actor_id: UUID,
        assignment_id: UUID,
        permission: MaterialPermission,
        scope: MaterialScope,
        owner_reference: str,
    ) -> UUID:
        """Trusted operator entry only. Never expose this primitive through an API."""
        if not owner_reference.strip():
            raise ValueError("An owner authorization reference is required")
        await self.lock_scope(session, scope.project_id, scope.object_id)
        target_user = await self._target(session, actor_id, assignment_id)
        if not (await self.principal(session, actor_id)).is_system_admin:
            raise AccessDeniedError("Access denied")
        return await self._insert(
            session, actor_id, assignment_id, target_user, permission, scope, owner_reference
        )

    async def _target(
        self, session: AsyncSession, actor_id: UUID, assignment_id: UUID
    ) -> Principal:
        target_id = await session.scalar(
            select(UserRole.user_id).where(UserRole.id == assignment_id)
        )
        if target_id is None or target_id == actor_id:
            raise AccessDeniedError("Access denied")
        await self.lock_principals(session, actor_id, target_id)
        return await self.principal(session, target_id)

    async def _insert(
        self,
        session: AsyncSession,
        actor_id: UUID,
        assignment_id: UUID,
        target: Principal,
        permission: MaterialPermission,
        scope: MaterialScope,
        owner_reference: str | None = None,
    ) -> UUID:
        await self.validate_scope(session, scope)
        if assignment_id not in self.assignments(target, scope, permission):
            raise AccessDeniedError("Access denied")
        grant = MaterialGrant(
            assignment_id=assignment_id,
            permission_code=permission,
            project_id=scope.project_id,
            object_id=scope.object_id,
            location_id=scope.location_id,
            section_id=scope.section_id,
            system_id=scope.system_id,
            contractor_organization_id=scope.contractor_organization_id,
            granted_by_id=actor_id,
        )
        session.add(grant)
        await session.flush()
        AuditService.record(
            session,
            action="MATERIAL_GRANT",
            entity_type="MATERIAL_GRANT",
            actor_user_id=actor_id,
            entity_id=grant.id,
            project_id=scope.project_id,
            details={"permission": permission, "owner_reference": owner_reference},
        )
        return grant.id

    async def revoke(
        self,
        session: AsyncSession,
        actor_id: UUID,
        grant_id: UUID,
        *,
        owner_reference: str | None = None,
    ) -> None:
        grant = await session.get(MaterialGrant, grant_id)
        if grant is None:
            raise AccessDeniedError("Access denied")
        await self.lock_scope(session, grant.project_id, grant.object_id)
        target_id = await session.scalar(
            select(UserRole.user_id).where(UserRole.id == grant.assignment_id)
        )
        if target_id is None or target_id == actor_id:
            raise AccessDeniedError("Access denied")
        await self.lock_principals(session, actor_id, target_id)
        actor = await self.principal(session, actor_id)
        scope = MaterialScope.from_grant(grant)
        if owner_reference is None:
            if actor.is_contractor or grant.permission_code == MaterialPermission.ACCESS_MANAGE:
                raise AccessDeniedError("Access denied")
            await self.require(session, actor, MaterialPermission.ACCESS_MANAGE, scope)
        elif not owner_reference.strip() or not actor.is_system_admin:
            raise AccessDeniedError("Access denied")
        grant = await session.get(
            MaterialGrant, grant_id, with_for_update=True, populate_existing=True
        )
        if grant is None or grant.revoked_at is not None:
            raise AccessDeniedError("Access denied")
        grant.revoked_at = datetime.now(UTC)
        grant.revoked_by_id = actor_id
        AuditService.record(
            session,
            action="MATERIAL_GRANT_REVOKE",
            entity_type="MATERIAL_GRANT",
            actor_user_id=actor_id,
            entity_id=grant.id,
            project_id=scope.project_id,
            details={"permission": grant.permission_code, "owner_reference": owner_reference},
        )
        await session.flush()

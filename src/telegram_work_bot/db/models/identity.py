"""Organizations, users, roles, permissions, and scoped assignments."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from telegram_work_bot.db.base import Base
from telegram_work_bot.db.models.common import (
    ArchiveMixin,
    LockVersionMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="name_nonblank"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        CheckConstraint(
            "kind IN ('OWNER', 'GENERAL_CONTRACTOR', 'CONTRACTOR', 'SUBCONTRACTOR', "
            "'DESIGNER', 'SUPPLIER', 'OTHER')",
            name="kind_allowed",
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    parent_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    legal_name: Mapped[str | None] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(32), default="OTHER", server_default="OTHER")
    tax_id: Mapped[str | None] = mapped_column(String(32))
    phone: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(320))


Index(
    "uq_organizations_tax_id_not_null",
    Organization.tax_id,
    unique=True,
    postgresql_where=Organization.tax_id.is_not(None),
)


class User(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, LockVersionMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("telegram_id IS NULL OR telegram_id > 0", name="telegram_id_positive"),
        CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'BLOCKED', 'ARCHIVED')", name="status_allowed"
        ),
        CheckConstraint("lock_version >= 1", name="lock_version_positive"),
    )

    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    full_name: Mapped[str] = mapped_column(String(255))
    position: Mapped[str | None] = mapped_column(String(255))
    organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    phone: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(320))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="PENDING", server_default="PENDING")
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_users_email_lower_not_null",
    text("lower(email)"),
    unique=True,
    postgresql_where=User.email.is_not(None),
)


class WebSession(UUIDPrimaryKeyMixin, Base):
    """Revocable server-side Web/API session with hashed bearer material."""

    __tablename__ = "web_sessions"
    __table_args__ = (
        CheckConstraint("char_length(token_hash) = 64", name="token_hash_length"),
        CheckConstraint("char_length(csrf_token_hash) = 64", name="csrf_token_hash_length"),
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(1000))


Index(
    "ix_web_sessions_user_active_expiry",
    WebSession.user_id,
    WebSession.expires_at,
    postgresql_where=WebSession.revoked_at.is_(None),
)


class Role(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, Base):
    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Permission(UUIDPrimaryKeyMixin, TimestampMixin, ArchiveMixin, Base):
    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(128), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)


class UserRole(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        CheckConstraint("valid_until IS NULL OR valid_until > valid_from", name="valid_interval"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    role_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), index=True
    )
    assigned_by_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    delegated_from_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


Index(
    "uq_user_roles_active_assignment",
    UserRole.user_id,
    UserRole.role_id,
    unique=True,
    postgresql_where=UserRole.revoked_at.is_(None),
)
Index(
    "ix_user_roles_delegator_active",
    UserRole.delegated_from_user_id,
    UserRole.valid_until,
    postgresql_where=UserRole.delegated_from_user_id.is_not(None) & UserRole.revoked_at.is_(None),
)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    permission_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    granted_by_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


class UserAccessScope(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "user_access_scopes"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('PROJECT', 'OBJECT', 'LOCATION', 'SECTION', 'SYSTEM', 'CONTRACTOR')",
            name="scope_type_allowed",
        ),
        CheckConstraint(
            "num_nonnulls(project_id, object_id, location_id, section_id, system_id, "
            "contractor_organization_id) = 1",
            name="exactly_one_target",
        ),
        CheckConstraint(
            "(scope_type = 'PROJECT' AND project_id IS NOT NULL) OR "
            "(scope_type = 'OBJECT' AND object_id IS NOT NULL) OR "
            "(scope_type = 'LOCATION' AND location_id IS NOT NULL) OR "
            "(scope_type = 'SECTION' AND section_id IS NOT NULL) OR "
            "(scope_type = 'SYSTEM' AND system_id IS NOT NULL) OR "
            "(scope_type = 'CONTRACTOR' AND contractor_organization_id IS NOT NULL)",
            name="type_matches_target",
        ),
        CheckConstraint("valid_until IS NULL OR valid_until > valid_from", name="valid_interval"),
    )

    user_role_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("user_roles.id", ondelete="RESTRICT"), index=True
    )
    scope_type: Mapped[str] = mapped_column(String(32))
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT")
    )
    object_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("objects.id", ondelete="RESTRICT")
    )
    location_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("locations.id", ondelete="RESTRICT")
    )
    section_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sections.id", ondelete="RESTRICT")
    )
    system_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("systems.id", ondelete="RESTRICT")
    )
    contractor_organization_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    include_descendants: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "uq_user_access_scopes_active_target",
    UserAccessScope.user_role_id,
    UserAccessScope.scope_type,
    UserAccessScope.project_id,
    UserAccessScope.object_id,
    UserAccessScope.location_id,
    UserAccessScope.section_id,
    UserAccessScope.system_id,
    UserAccessScope.contractor_organization_id,
    unique=True,
    postgresql_nulls_not_distinct=True,
    postgresql_where=UserAccessScope.revoked_at.is_(None),
)
Index(
    "ix_user_access_scopes_assignment_validity",
    UserAccessScope.user_role_id,
    UserAccessScope.valid_from,
    UserAccessScope.valid_until,
    postgresql_where=UserAccessScope.revoked_at.is_(None),
)

"""One-time interactive bootstrap for the first SYSTEM_ADMIN account."""

from __future__ import annotations

import argparse
import asyncio
import getpass
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import session_scope
from telegram_work_bot.db.models import Role, User, UserRole
from telegram_work_bot.security.audit import AuditService
from telegram_work_bot.security.constants import RoleCode
from telegram_work_bot.security.passwords import PasswordService, normalize_email


async def bootstrap_system_admin(
    session: AsyncSession,
    *,
    email: str,
    full_name: str,
    password: str,
    telegram_id: int | None = None,
) -> UUID:
    """Create the first administrator while holding a transaction-level bootstrap lock."""

    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('twb-bootstrap-admin'))"))
    existing_admin = await session.scalar(
        select(UserRole.id)
        .join(Role, Role.id == UserRole.role_id)
        .join(User, User.id == UserRole.user_id)
        .where(
            Role.code == RoleCode.SYSTEM_ADMIN,
            UserRole.revoked_at.is_(None),
            User.status == "ACTIVE",
            User.archived_at.is_(None),
        )
    )
    if existing_admin is not None:
        raise RuntimeError("An active SYSTEM_ADMIN already exists; use the audited Admin API")
    role = (
        await session.execute(select(Role).where(Role.code == RoleCode.SYSTEM_ADMIN))
    ).scalar_one_or_none()
    if role is None:
        raise RuntimeError("M02 migration has not seeded SYSTEM_ADMIN")
    normalized_email = normalize_email(email)
    if not full_name.strip():
        raise ValueError("Full name is required")
    if telegram_id is not None and telegram_id <= 0:
        raise ValueError("Telegram ID must be positive")
    password_hash = PasswordService(get_settings().password_min_length).hash(password)
    user = User(
        email=normalized_email,
        password_hash=password_hash,
        full_name=full_name.strip(),
        telegram_id=telegram_id,
        status="ACTIVE",
    )
    session.add(user)
    await session.flush()
    assignment = UserRole(
        user_id=user.id,
        role_id=role.id,
        assigned_by_id=user.id,
        delegated_from_user_id=None,
    )
    session.add(assignment)
    AuditService.record(
        session,
        action="BOOTSTRAP_ADMIN_CREATE",
        entity_type="USER",
        entity_id=user.id,
        actor_user_id=user.id,
        details={"role": RoleCode.SYSTEM_ADMIN},
    )
    await session.flush()
    return user.id


async def _run(arguments: argparse.Namespace) -> None:
    password = getpass.getpass("New administrator password: ")
    confirmation = getpass.getpass("Repeat password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    async with session_scope() as session:
        user_id = await bootstrap_system_admin(
            session,
            email=arguments.email,
            full_name=arguments.full_name,
            password=password,
            telegram_id=arguments.telegram_id,
        )
    print(f"SYSTEM_ADMIN created: {user_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--full-name", required=True)
    parser.add_argument("--telegram-id", type=int)
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()

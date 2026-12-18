"""Explicit, owner-authorized Materials grants for trusted local operators."""

from __future__ import annotations

import argparse
import asyncio
from uuid import UUID

from telegram_work_bot.core.database import session_scope
from telegram_work_bot.materials.access import MaterialAccess, MaterialPermission, MaterialScope


async def run(args: argparse.Namespace) -> None:
    access = MaterialAccess()
    async with session_scope() as session:
        if args.action == "grant":
            grant_id = await access.owner_provision(
                session,
                args.actor,
                args.assignment,
                MaterialPermission(args.permission),
                MaterialScope(
                    args.project,
                    args.object,
                    args.location,
                    args.section,
                    args.system,
                    args.contractor,
                ),
                args.owner_reference,
            )
        else:
            grant_id = args.grant_id
            await access.revoke(session, args.actor, grant_id, owner_reference=args.owner_reference)
    print(grant_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True, type=UUID, help="Operating system admin user ID")
    parser.add_argument("--owner-reference", required=True, help="Owner approval record identifier")
    commands = parser.add_subparsers(dest="action", required=True)
    grant = commands.add_parser("grant")
    grant.add_argument("--assignment", required=True, type=UUID)
    grant.add_argument("--permission", choices=list(MaterialPermission), required=True)
    grant.add_argument("--project", required=True, type=UUID)
    grant.add_argument("--object", required=True, type=UUID)
    for restriction in ("location", "section", "system", "contractor"):
        grant.add_argument(f"--{restriction}", type=UUID)
    commands.add_parser("revoke").add_argument("--grant-id", required=True, type=UUID)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()

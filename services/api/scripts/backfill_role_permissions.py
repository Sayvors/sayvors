"""Add missing permissions to existing system roles (safe re-run).

System roles are seeded once per workspace and then admin-editable, so
``ensure_system_roles`` deliberately never re-applies a template: that would
undo deliberate removals. When a new capability is added to the catalog, older
workspaces therefore keep the old permission set until someone edits the role.

This script closes that gap explicitly and narrowly: it only adds the
permissions you name (default: the benchmark permissions), only to system
roles whose template includes them, and only when they are missing. It never
removes anything.

Default is a dry-run report. Nothing is written unless ``--apply`` is passed.

Usage (from services/api, venv active):
    python scripts/backfill_role_permissions.py
    python scripts/backfill_role_permissions.py --apply
    python scripts/backfill_role_permissions.py --permission benchmark.view --apply
    python scripts/backfill_role_permissions.py --tenant-id <tenant> --apply
"""
import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import async_session  # noqa: E402
from app.modules.team.models import TeamRole  # noqa: E402
from app.modules.team.permissions import ROLE_TEMPLATES  # noqa: E402

DEFAULT_PERMISSIONS = ("benchmark.view", "benchmark.manage")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the missing permissions (without it this is a report only)",
    )
    parser.add_argument(
        "--permission",
        action="append",
        dest="permissions",
        default=None,
        help="permission to backfill (repeatable; default: benchmark.view, benchmark.manage)",
    )
    parser.add_argument(
        "--tenant-id",
        default="",
        help="limit to one workspace (default: every workspace)",
    )
    return parser.parse_args()


def missing_permissions(
    role_name: str, current: list[str] | None, wanted: list[str]
) -> list[str]:
    """Permissions from ``wanted`` that this role's template grants but the
    stored role lacks. A role outside the templates (custom) is never touched."""
    template = ROLE_TEMPLATES.get(role_name)
    if template is None:
        return []
    current_set = set(current or [])
    return [p for p in wanted if p in template and p not in current_set]


async def _run(args: argparse.Namespace) -> int:
    wanted = list(args.permissions or DEFAULT_PERMISSIONS)
    changed = 0
    scanned = 0
    async with async_session() as db:
        stmt = select(TeamRole).where(TeamRole.is_system.is_(True))
        if args.tenant_id:
            stmt = stmt.where(TeamRole.tenant_id == args.tenant_id)
        roles = (await db.execute(stmt.order_by(TeamRole.tenant_id, TeamRole.name))).scalars().all()
        for role in roles:
            scanned += 1
            missing = missing_permissions(role.name, role.permissions, wanted)
            if not missing:
                continue
            changed += 1
            print(f"{role.tenant_id}  {role.name}: + {', '.join(missing)}")
            if args.apply:
                # Deduplicate while keeping the catalog's stable order.
                role.permissions = list(dict.fromkeys([*(role.permissions or []), *missing]))
        if args.apply:
            await db.commit()
    mode = "applied" if args.apply else "dry-run (pass --apply to write)"
    print(f"\n{mode}: {changed} role(s) would change / changed, {scanned} scanned")
    return 0


def main() -> int:
    return asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())

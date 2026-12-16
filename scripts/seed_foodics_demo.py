"""Seed a demo Foodics connection so the integration UI can be seen locally.

Creates (for one tenant) a clearly-marked demo ``pos_connections`` row in the
``needs_reauth`` state - never ``active``: an active fake token would make the
sync worker call Foodics with it - plus two branch mappings to the tenant's
Google location channels. The branches card then shows the saved mappings and
the "reconnect" note, which is exactly the degraded state a real tenant sees
when their Foodics token is revoked.

Development only, idempotent, removable with --clear.

Usage (from the repo root):

    python scripts/seed_foodics_demo.py
    python scripts/seed_foodics_demo.py --tenant <tenant-uuid>
    python scripts/seed_foodics_demo.py --clear
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "services" / "api"))

# The clearly-marked local demo tenant used across the channel demos.
DEFAULT_TENANT = "c21cb58b-cf49-4901-b687-f331d1ff5365"
CONNECTION_ID = "00000000-0000-0000-0000-00000000f0d1"


async def _seed(tenant_id: str) -> None:
    import os

    os.chdir(REPO_ROOT / "services" / "api")

    from sqlalchemy import select

    from app.config import settings
    from app.database import async_session
    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token
    from app.modules.integrations.foodics.models import PosBranchLink, PosConnection

    if settings.ENVIRONMENT not in ("development", "test"):
        raise SystemExit(
            f"Refusing to seed demo data in ENVIRONMENT={settings.ENVIRONMENT!r}."
        )

    async with async_session() as db:
        locations = (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                )
                .order_by(Channel.created_at)
                .limit(2)
            )
        ).scalars().all()
        if not locations:
            raise SystemExit(
                "No Google locations for that tenant - connect Google first."
            )

        connection = await db.get(PosConnection, CONNECTION_ID)
        if connection is None:
            connection = PosConnection(
                id=CONNECTION_ID,
                tenant_id=tenant_id,
                provider="foodics",
                access_token=encrypt_token("demo-foodics-token"),
                business_name="MenteE (demo)",
                business_id="demo-business",
                status="needs_reauth",
                last_error="Demo connection - connect a real Foodics account to go live.",
                metadata_json={"business_reference": "154543", "demo": True},
            )
            db.add(connection)
        else:
            connection.tenant_id = tenant_id
            connection.status = "needs_reauth"
            connection.metadata_json = {"business_reference": "154543", "demo": True}

        existing = {
            link.foodics_branch_id
            for link in (
                await db.execute(
                    select(PosBranchLink).where(
                        PosBranchLink.connection_id == CONNECTION_ID
                    )
                )
            ).scalars().all()
        }
        for index, channel in enumerate(locations, start=1):
            branch_id = f"demo-branch-{index}"
            if branch_id in existing:
                continue
            db.add(
                PosBranchLink(
                    connection_id=CONNECTION_ID,
                    foodics_branch_id=branch_id,
                    foodics_branch_name=f"{channel.display_name or 'Branch'} (demo)",
                    channel_id=channel.id,
                )
            )
        await db.commit()
        print(f"Seeded demo Foodics connection for tenant {tenant_id}")
        print("  branches mapped:", ", ".join(c.display_name or c.id for c in locations))
        print("  open: /dashboard/channels/foodics and /dashboard/channels")


async def _clear() -> None:
    import os

    os.chdir(REPO_ROOT / "services" / "api")

    from app.database import async_session
    from app.modules.integrations.foodics.models import PosConnection

    async with async_session() as db:
        row = await db.get(PosConnection, CONNECTION_ID)
        if row is not None:
            await db.delete(row)
            await db.commit()
    print("Removed the demo Foodics connection (branch links cascade).")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", default=DEFAULT_TENANT, help="Tenant id to seed")
    parser.add_argument("--clear", action="store_true", help="Remove demo rows only")
    args = parser.parse_args()
    if args.clear:
        asyncio.run(_clear())
    else:
        asyncio.run(_seed(args.tenant))
    return 0


if __name__ == "__main__":
    sys.exit(main())

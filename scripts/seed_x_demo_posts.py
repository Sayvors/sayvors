"""Seed demo X publish jobs so the X hub shows Posts + their metrics locally.

The X API exposes per-Post ``public_metrics``: impression_count, like_count,
reply_count, retweet_count, quote_count and bookmark_count. This script writes
succeeded post.publish jobs carrying exactly those fields (nothing invented
beyond them) for one tenant, so the hub's "Posts performance" card and the
Publish feed render real UI states without a live X connection.

Development only, idempotent: demo rows use fixed ids and are replaced on each
run. Never touches non-demo jobs.

Usage (from the repo root):

    python scripts/seed_x_demo_posts.py
    python scripts/seed_x_demo_posts.py --tenant <tenant-uuid>
    python scripts/seed_x_demo_posts.py --clear
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "services" / "api"))

# The clearly-marked local demo X channel (see the X integration demo setup).
DEFAULT_TENANT = "c21cb58b-cf49-4901-b687-f331d1ff5365"
DEMO_PREFIX = "demo-x-"

# (caption, days ago, metrics) - metrics are X's own public_metrics fields.
_POSTS = [
    (
        "We are open today until 10pm - fresh coffee, warm welcome.",
        0,
        {"impression_count": 1240, "like_count": 37, "reply_count": 4,
         "retweet_count": 6, "quote_count": 1, "bookmark_count": 3},
    ),
    (
        "New this week: our signature iced cold brew, made in-house.",
        1,
        {"impression_count": 986, "like_count": 44, "reply_count": 2,
         "retweet_count": 9, "quote_count": 0, "bookmark_count": 7},
    ),
    (
        "Thank you Jubail! 200 five-star reviews and counting.",
        3,
        {"impression_count": 2310, "like_count": 88, "reply_count": 11,
         "retweet_count": 14, "quote_count": 2, "bookmark_count": 5},
    ),
    (
        "Weekend hours: Saturday 9am-11pm. See you soon.",
        5,
        {"impression_count": 640, "like_count": 12, "reply_count": 1,
         "retweet_count": 2, "quote_count": 0, "bookmark_count": 1},
    ),
    (
        "Behind the counter with our team - meet Ahmad, 8 years with us.",
        8,
        {"impression_count": 1587, "like_count": 61, "reply_count": 7,
         "retweet_count": 5, "quote_count": 1, "bookmark_count": 4},
    ),
    (
        "A small reminder: we deliver across Jubail and Dammam.",
        12,
        {"impression_count": 412, "like_count": 9, "reply_count": 0,
         "retweet_count": 1, "quote_count": 0, "bookmark_count": 0},
    ),
]


async def _seed(tenant_id: str) -> None:
    from sqlalchemy import delete

    from app.config import settings
    from app.database import async_session
    from app.modules.jobs.models import Job, JobStatus

    if settings.ENVIRONMENT not in ("development", "test"):
        raise SystemExit(
            f"Refusing to seed demo data in ENVIRONMENT={settings.ENVIRONMENT!r}."
        )

    now = datetime.now(timezone.utc)
    async with async_session() as db:
        await db.execute(delete(Job).where(Job.id.like(f"{DEMO_PREFIX}%")))
        for index, (caption, days_ago, metrics) in enumerate(_POSTS):
            when = now - timedelta(days=days_ago)
            post_id = f"18888888888888888{index:02d}"
            db.add(Job(
                id=f"{DEMO_PREFIX}{index:02d}"[:36],
                tenant_id=tenant_id,
                job_type="post.publish",
                lane="publishing",
                status=JobStatus.succeeded,
                priority=50,
                payload={
                    "platform": "x",
                    "method": "post",
                    "external_asset_id": "demo-x-account",
                    "caption": caption,
                },
                result={"id": post_id, "text": caption, "metrics": metrics},
                lane_key=f"{tenant_id}:x:demo-x-account:post",
                next_run_at=when,
                created_at=when,
                updated_at=when,
            ))
        await db.commit()
    print(f"Seeded {len(_POSTS)} demo X posts for tenant {tenant_id}.")


async def _clear() -> None:
    from sqlalchemy import delete

    from app.database import async_session
    from app.modules.jobs.models import Job

    async with async_session() as db:
        result = await db.execute(delete(Job).where(Job.id.like(f"{DEMO_PREFIX}%")))
        await db.commit()
    print(f"Removed demo X posts ({result.rowcount}).")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", default=DEFAULT_TENANT, help="Tenant id to seed")
    parser.add_argument("--clear", action="store_true", help="Remove demo rows only")
    args = parser.parse_args()
    # Settings reads ".env" relative to the working directory; the API's env
    # (database URL etc.) lives in services/api, so pin it regardless of where
    # this is launched from.
    import os

    os.chdir(REPO_ROOT / "services" / "api")
    if args.clear:
        asyncio.run(_clear())
    else:
        asyncio.run(_seed(args.tenant))
    return 0


if __name__ == "__main__":
    sys.exit(main())

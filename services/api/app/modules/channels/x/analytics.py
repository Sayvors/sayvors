"""X analytics import: account followers and per-Post public metrics.

Follower counts land in the existing ``channel_daily_metrics`` row (the same
table the Meta follower-snapshot worker writes), so the dashboard's growth
cards read X without a parallel store. Post metrics are written back onto the
publish job's ``result`` - the Posts page already renders those jobs, and a
second table would only duplicate their lifecycle and drift from what was
actually published.

Every X read is billable and rate-limited, so one pass is bounded: one
account read per channel, and at most ``METRICS_MAX_POSTS`` Posts in batches
of 100 ids (the endpoint's own batch limit). A boot-time/one-off pass, not a
per-request fan-out.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...analytics.models import ChannelDailyMetric
from ...jobs.models import Job, JobStatus
from . import budget
from .client import XClient
from .service import fresh_access_token

logger = logging.getLogger(__name__)

# Bounds one pass: each batch of ids is one billable request.
METRICS_MAX_POSTS = 200
POST_IDS_PER_REQUEST = 100
POST_FIELDS = "public_metrics,created_at"


async def sync_followers(db: AsyncSession, channel) -> int | None:
    """One account read -> today's follower count and a fresh profile.

    Also refreshes the stored profile snapshot: this is the only scheduled
    read the account gets, and the hub card renders from it.
    """
    meter = await budget.reserve(db, channel.user_id, "post_read")
    if not meter.allowed:
        return None
    token = await fresh_access_token(db, channel)
    me = await XClient(token).get_me()
    followers = (me.get("public_metrics") or {}).get("followers_count")
    if followers is None:
        return None

    today = datetime.now(timezone.utc).date()
    row = (
        await db.execute(
            select(ChannelDailyMetric).where(
                ChannelDailyMetric.channel_id == channel.id,
                ChannelDailyMetric.date == today,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = ChannelDailyMetric(
            id=str(uuid.uuid4()),
            channel_id=channel.id,
            user_id=channel.user_id,
            date=today,
        )
        db.add(row)
    row.followers_count = int(followers)
    row.computed_at = datetime.now(timezone.utc)

    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    meta["x_profile"] = me
    channel.metadata_json = json.dumps(meta)
    await db.commit()
    return int(followers)


async def sync_post_metrics(
    db: AsyncSession, tenant_id: str, channel
) -> dict:
    """Public metrics for this tenant's published X Posts.

    Post ids come from succeeded publish jobs, so the numbers always refer to
    what was actually posted, and the job result is updated in place.
    Returns ``{checked, synced, note}``.
    """
    peek = await budget.peek(db, tenant_id, "post_read")
    if not peek.allowed:
        return {"checked": 0, "synced": 0, "note": peek.reason}

    jobs = (
        await db.execute(
            select(Job).where(
                Job.tenant_id == tenant_id,
                Job.job_type == "post.publish",
                Job.status == JobStatus.succeeded,
            )
        )
    ).scalars().all()
    by_post = {
        str((job.result or {}).get("id")): job
        for job in jobs
        if (job.payload or {}).get("platform") == "x" and (job.result or {}).get("id")
    }
    if not by_post:
        return {"checked": 0, "synced": 0, "note": None}

    token = await fresh_access_token(db, channel)
    client = XClient(token)
    synced = 0
    ids = list(by_post)[:METRICS_MAX_POSTS]
    for start in range(0, len(ids), POST_IDS_PER_REQUEST):
        if not (await budget.peek(db, tenant_id, "post_read")).allowed:
            break
        batch = ids[start : start + POST_IDS_PER_REQUEST]
        page = await client.get(
            "/tweets", {"ids": ",".join(batch), "tweet.fields": POST_FIELDS}
        )
        # Each batch request is one billable read, counted as it lands; the
        # peek above stops the pass before the cap, this records the spend.
        await budget.record(db, tenant_id, "post_read", units=1)
        for post in page.get("data") or []:
            job = by_post.get(str(post.get("id")))
            if job is None:
                continue
            job.result = {
                **(job.result or {}),
                "metrics": post.get("public_metrics") or {},
            }
            synced += 1
    await db.commit()
    return {"checked": len(by_post), "synced": synced, "note": None}

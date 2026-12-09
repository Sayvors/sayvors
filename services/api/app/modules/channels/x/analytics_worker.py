"""Hourly X analytics pass: followers + published-Post metrics.

Hourly because X dedups read billing per resource per UTC day: the day's
first pass pays, later same-day passes return fresh numbers at no extra X
cost (see analytics.py metering). Each channel is isolated: one expired
token never stops the pass. Skipped entirely when the X integration is off.
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from ....config import settings
from ....database import async_session
from ..models import Channel
from .analytics import sync_followers, sync_post_metrics

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60 * 60
MAX_CHANNELS_PER_TICK = 50


async def analytics_once(session_factory=None) -> dict:
    """One pass over every active X channel."""
    factory = session_factory or async_session
    totals = {"channels": 0, "followers": 0, "posts": 0, "errors": 0}
    seen_tenants: set[str] = set()
    if not settings.X_CONNECT_ENABLED:
        return totals

    async with factory() as db:
        channel_ids = (
            await db.execute(
                select(Channel.id)
                .where(Channel.platform == "x", Channel.status == "active")
                .limit(MAX_CHANNELS_PER_TICK)
            )
        ).scalars().all()

    for channel_id in channel_ids:
        async with factory() as db:
            channel = await db.get(Channel, channel_id)
            if channel is None:
                continue
            totals["channels"] += 1
            try:
                followers = await sync_followers(db, channel)
                if followers is not None:
                    totals["followers"] += 1
                # Post metrics are tenant-wide (every X publish job of the
                # tenant), so one pass per tenant; a second account re-reading
                # the same Posts would only spend rate limit.
                if channel.user_id in seen_tenants:
                    continue
                seen_tenants.add(channel.user_id)
                posts = await sync_post_metrics(db, channel.user_id, channel)
                totals["posts"] += posts["synced"]
            except Exception as e:  # noqa: BLE001 - one channel must not stop the pass
                logger.warning("X analytics failed channel=%s: %s", channel_id, e)
                totals["errors"] += 1
                await db.rollback()
    return totals


async def run_x_analytics_worker() -> None:
    logger.info("X analytics worker started (interval=%ds)", INTERVAL_SECONDS)
    while True:
        try:
            totals = await analytics_once()
            logger.info("X analytics pass: %s", totals)
        except Exception as e:  # noqa: BLE001 - the loop must survive
            logger.error("X analytics worker error: %s", e)
        await asyncio.sleep(INTERVAL_SECONDS)

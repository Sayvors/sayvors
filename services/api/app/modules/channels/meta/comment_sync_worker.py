"""Periodic Graph reconciliation for Meta comments.

Webhooks are the primary path, but Meta can drop a comment delivery. This
loop reconciles recent own-media comments for active Instagram and Facebook
channels on a bounded cadence, so a dropped webhook cannot hide a comment or
prevent comment Autopilot from answering. Every insert is idempotent by
platform comment id and only fresh inbound rows reach Autopilot.
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from ....config import settings
from ....database import async_session
from ..models import Channel
from .comment_sync import sync_facebook_comments, sync_instagram_comments
from .models import MetaAsset

logger = logging.getLogger(__name__)

SYNC_INTERVAL_SECONDS = 10 * 60
MAX_CHANNELS_PER_TICK = 25


async def _lock(channel_id: str) -> bool:
    """One reconciliation per channel per interval across worker replicas.

    Without Redis (tests, single-process dev) there is nothing to coordinate
    with; overlapping runs still dedupe rows by platform comment id.
    """
    if settings.TESTING:
        return True
    try:
        from ...redis.client import get_redis

        redis = await get_redis()
        return bool(
            await redis.set(
                f"meta:comment-sync:{channel_id}",
                "1",
                nx=True,
                ex=SYNC_INTERVAL_SECONDS - 60,
            )
        )
    except Exception:  # noqa: BLE001 - reconciliation is best effort
        return True


async def sync_channel_comments(db, channel: Channel) -> int:
    """Reconcile one active Meta channel's recent comments; returns new rows."""
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == channel.user_id,
                MetaAsset.provider == channel.platform,
                MetaAsset.external_asset_id == channel.platform_user_id,
            )
        )
    ).scalars().first()
    if asset is None:
        return 0
    if channel.platform == "instagram":
        return await sync_instagram_comments(db, channel=channel, asset=asset)
    return await sync_facebook_comments(
        db,
        channel=channel,
        asset=asset,
        token=str((asset.asset_metadata or {}).get("page_access_token") or ""),
    )


async def sync_once(db) -> int:
    """Bounded sweep of active Meta channels; returns newly stored rows."""
    channels = (
        await db.execute(
            select(Channel)
            .where(
                Channel.platform.in_(("instagram", "facebook")),
                Channel.status == "active",
            )
            .order_by(Channel.created_at, Channel.id)
            .limit(MAX_CHANNELS_PER_TICK)
        )
    ).scalars().all()
    stored = 0
    for channel in channels:
        if not await _lock(channel.id):
            continue
        try:
            stored += await sync_channel_comments(db, channel)
        except Exception as e:  # noqa: BLE001 - one channel must not stop the rest
            await db.rollback()
            logger.warning(
                "Meta comment sync failed channel=%s: %s", channel.id, e
            )
    return stored


async def run_meta_comment_sync_worker() -> None:
    """Reconcile recent Meta comments every 10 minutes."""
    while True:
        try:
            async with async_session() as db:
                await sync_once(db)
        except Exception as e:  # noqa: BLE001 - the loop must survive
            logger.warning("Meta comment sync sweep failed: %s", e)
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)

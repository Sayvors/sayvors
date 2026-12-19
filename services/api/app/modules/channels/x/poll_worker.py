"""Bounded DM polling fallback for X.

DM lookup allows only 15 requests / 15 minutes per user, so this is a safety
net for accounts without healthy webhook delivery and a backfill path for the
30 days X retains. Webhooks stay the primary ingress.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from sqlalchemy import select

from ....config import settings
from ....database import async_session
from ..models import Channel
from . import budget
from .client import XClient
from .events_worker import ingest_dm
from .mentions import backfill_mentions
from .normalizer import normalize_dm_event
from .service import fresh_access_token

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 15 * 60
MAX_CHANNELS_PER_TICK = 50
# Even with XAA webhooks configured, reconcile mentions every 6 hours so a
# dropped webhook delivery cannot hide a mention forever. With no webhook this
# runs every tick (the 15-minute poll cadence).
MENTIONS_RECONCILE_SECONDS = 6 * 60 * 60


def _meta(channel: Channel) -> dict:
    try:
        data = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _newer(current: str, candidate: str) -> str:
    """The larger X id; ids are numeric strings, so compare as integers."""
    if not candidate:
        return current
    if not current:
        return candidate
    try:
        return candidate if int(candidate) > int(current) else current
    except ValueError:
        return candidate


async def _lock(channel_id: str) -> bool:
    """One poll per channel per interval across worker replicas.

    Without Redis (tests, single-process dev) there is nothing to coordinate
    with; duplicate polls are still idempotent thanks to the message dedupe.
    """
    if settings.TESTING:
        return True
    try:
        from ...redis.client import get_redis

        redis = await get_redis()
        return bool(
            await redis.set(
                f"x:poll:{channel_id}", "1", nx=True, ex=POLL_INTERVAL_SECONDS - 60
            )
        )
    except Exception:  # noqa: BLE001 - polling is best effort
        return True


async def poll_channel(db, channel: Channel) -> int:
    """Fetch new DM events since the last poll; returns how many were stored."""
    token = await fresh_access_token(db, channel)
    client = XClient(token)
    meta = _meta(channel)
    cursor = str(meta.get("x_dm_since_id") or "")
    params: dict = {
        "max_results": 100,
        "dm_event.fields": (
            "id,text,created_at,sender_id,dm_conversation_id,event_type,attachments"
        ),
        "expansions": "sender_id",
        "user.fields": "name,username,profile_image_url",
    }
    if cursor:
        params["since_id"] = cursor

    stored = 0
    newest = cursor
    fresh: list = []
    while True:
        # Each page is a billable DM read: peek stops the loop at the tenant's
        # monthly cap (webhook delivery continues, it is metered separately
        # and never blocked), record counts the page just fetched.
        if not (await budget.peek(db, channel.user_id, "dm_read")).allowed:
            break
        page = await client.get("/dm_events", params)
        events = page.get("data") or []
        if events:
            # X bills per DM event returned; an empty page is free there too.
            await budget.record(db, channel.user_id, "dm_read", units=len(events))
        users = (page.get("includes") or {}).get("users") or []
        for event in events:
            dm = normalize_dm_event(
                event, users, connected_user_id=channel.platform_user_id
            )
            if dm is not None and await ingest_dm(db, channel, dm):
                stored += 1
                fresh.append(dm)
            newest = _newer(newest, str(event.get("id") or ""))
        next_token = (page.get("meta") or {}).get("next_token")
        if not next_token:
            break
        params["pagination_token"] = next_token

    if newest != cursor:
        meta["x_dm_since_id"] = newest
        channel.metadata_json = json.dumps(meta)
    await db.commit()

    # Answer only what this poll newly recovered (webhook down or missing).
    # Already-stored DMs belong to the webhook path, which owns their reply
    # lifecycle; re-driving them here could double-answer a live delivery.
    if fresh:
        from .consumer import handle_inbound_dm

        for dm in fresh:
            await handle_inbound_dm(db, channel, dm)
    return stored


def mentions_reconcile_due(channel: Channel, *, now: float | None = None) -> bool:
    """Whether the bounded mention backfill should run for this channel.

    Without XAA webhooks there is no real-time mention delivery, so every
    poll tick backfills. With webhooks configured the backfill still runs
    every 6h so a dropped delivery cannot lose an @mention forever.
    """
    if not settings.X_WEBHOOK_ID:
        return True
    meta = _meta(channel)
    try:
        last = float(meta.get("x_mentions_reconciled_at") or 0)
    except (TypeError, ValueError):
        last = 0.0
    return (time.time() if now is None else now) - last >= MENTIONS_RECONCILE_SECONDS


async def reconcile_mentions(db, channel: Channel) -> int:
    """Run the bounded backfill and stamp the last reconciliation time."""
    found = await backfill_mentions(db, channel)
    meta = _meta(channel)
    meta["x_mentions_reconciled_at"] = time.time()
    channel.metadata_json = json.dumps(meta)
    await db.commit()
    if found:
        logger.info(
            "X mentions backfill stored=%d channel=%s", found, channel.id
        )
    return found


async def run_x_dm_poll_worker() -> None:
    """Poll every active X channel on a 15-minute cadence."""
    while True:
        try:
            async with async_session() as db:
                channels = (
                    await db.execute(
                        select(Channel)
                        .where(Channel.platform == "x", Channel.status == "active")
                        .limit(MAX_CHANNELS_PER_TICK)
                    )
                ).scalars().all()
                for channel in channels:
                    if not await _lock(channel.id):
                        continue
                    try:
                        count = await poll_channel(db, channel)
                        if count:
                            logger.info(
                                "X poll stored=%d channel=%s", count, channel.id
                            )
                        # Without a webhook there is no real-time mention
                        # delivery, so the bounded backfill runs every tick.
                        # With a webhook it still reconciles every 6h so a
                        # dropped delivery cannot lose an @mention forever.
                        if mentions_reconcile_due(channel):
                            await reconcile_mentions(db, channel)
                    except Exception as e:  # noqa: BLE001 - one channel must not stop the rest
                        logger.warning(
                            "X poll failed channel=%s: %s", channel.id, e
                        )
                # Webhook subscriptions can lapse (event shipped after the
                # account connected, or a one-off XAA failure). Bounded sweep
                # in its own session so a poll error cannot poison it.
                if settings.X_WEBHOOK_ID:
                    try:
                        from .activity import reconcile_subscriptions

                        async with async_session() as rdb:
                            healed = await reconcile_subscriptions(rdb, limit=10)
                        if healed:
                            logger.info("XAA reconciled %d channel(s)", healed)
                    except Exception as e:  # noqa: BLE001 - retried next tick
                        logger.warning("XAA reconcile sweep failed: %s", e)
        except Exception:  # noqa: BLE001 - the loop must survive
            logger.exception("X poll worker failed")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)

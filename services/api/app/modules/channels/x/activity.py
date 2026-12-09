"""X Activity API subscriptions: create on connect, remove on disconnect.

Subscriptions for private events (DMs, mentions, replies) must be created with
the connected user's OAuth 2.0 token, not the app bearer token. Failures never
break the connection: the polling fallback still covers DMs.
"""
from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ....config import settings
from ..models import Channel, XActivitySubscription
from .client import XClient

logger = logging.getLogger(__name__)

# What the assistant needs: inbound DMs and the two ways someone talks to a
# Post (an @mention or a reply in a thread).
EVENTS = ("dm.received", "post.mention.create", "post.reply.create")

# Profile changes the hub renders (avatar, name, handle, bio, banner). Each
# subtype is its own subscription — X has no wildcard — and the self-serve
# cap is 1,500 subscriptions app-wide, so these come AFTER the core events:
# at the cap, ensure_subscriptions fails them last (logged) and the daily
# profile read remains the heal path. Delivered as before/after scalars.
PROFILE_EVENTS = (
    "profile.update.profile_picture",
    "profile.update.banner_picture",
    "profile.update.screenname",
    "profile.update.handle",
    "profile.update.bio",
)


async def _create(user_token: str, user_id: str, event_type: str) -> str:
    data = await XClient(user_token).post("/activity/subscriptions", {
        "event_type": event_type,
        "filter": {"user_id": user_id},
        "webhook_id": settings.X_WEBHOOK_ID,
        "tag": f"sayvors:{event_type}",
    })
    return str(data["data"]["subscription_id"])


async def ensure_subscriptions(
    db: AsyncSession, *, channel: Channel, user_token: str
) -> None:
    """Create the missing subscriptions for one account (idempotent).

    No webhook id means no delivery target, so there is nothing to subscribe
    yet; that is normal before the webhook is registered.
    """
    if not settings.X_WEBHOOK_ID:
        logger.info(
            "X webhook id not configured; skipping subscriptions channel=%s",
            channel.id,
        )
        return
    existing = {
        row.event_type
        for row in (
            await db.execute(
                select(XActivitySubscription).where(
                    XActivitySubscription.channel_id == channel.id
                )
            )
        ).scalars().all()
    }
    for event_type in [*EVENTS, *PROFILE_EVENTS]:
        if event_type in existing:
            continue
        try:
            subscription_id = await _create(
                user_token, channel.platform_user_id, event_type
            )
        except Exception as e:  # noqa: BLE001 - polling still covers DMs
            logger.warning(
                "XAA subscribe failed channel=%s event=%s: %s",
                channel.id, event_type, e,
            )
            continue
        db.add(XActivitySubscription(
            channel_id=channel.id,
            subscription_id=subscription_id,
            event_type=event_type,
        ))
    await db.commit()


async def reconcile_subscriptions(db: AsyncSession, *, limit: int = 10) -> int:
    """Create missing core subscriptions for active channels (bounded).

    An account can lack a subscription because it connected before an event
    type shipped or because XAA failed once at connect; without this sweep it
    would silently lose that event until someone reconnects. Bounded per run
    so a large fleet never turns into an unbounded burst of X calls.
    """
    if not settings.X_WEBHOOK_ID:
        return 0
    from ..models import Channel
    from .service import fresh_access_token

    sub_count = (
        select(
            XActivitySubscription.channel_id,
            func.count().label("n"),
        )
        .group_by(XActivitySubscription.channel_id)
        .subquery()
    )
    channels = (
        await db.execute(
            select(Channel)
            .outerjoin(sub_count, sub_count.c.channel_id == Channel.id)
            .where(
                Channel.platform == "x",
                Channel.status == "active",
                func.coalesce(sub_count.c.n, 0) < len(EVENTS),
            )
            .order_by(Channel.created_at)
            .limit(limit)
        )
    ).scalars().all()
    healed = 0
    for channel in channels:
        try:
            token = await fresh_access_token(db, channel)
            await ensure_subscriptions(db, channel=channel, user_token=token)
            healed += 1
        except Exception as e:  # noqa: BLE001 - next tick retries
            logger.warning(
                "XAA reconcile failed channel=%s: %s", channel.id, e
            )
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001 - session already unusable
                pass
    return healed


async def delete_subscriptions(
    db: AsyncSession, *, channel: Channel, user_token: str
) -> None:
    """Remove XAA subscriptions for a channel; X-side failures are logged.

    The local rows are deleted either way: a stale subscription pointing at a
    disconnected channel is worse than a leftover on X.
    """
    rows = (
        await db.execute(
            select(XActivitySubscription).where(
                XActivitySubscription.channel_id == channel.id
            )
        )
    ).scalars().all()
    client = XClient(user_token)
    for row in rows:
        try:
            await client.delete(f"/activity/subscriptions/{row.subscription_id}")
        except Exception as e:  # noqa: BLE001 - the local cleanup must proceed
            logger.warning(
                "XAA unsubscribe failed channel=%s sub=%s: %s",
                channel.id, row.subscription_id, e,
            )
        await db.delete(row)
    await db.commit()

"""XAA subscriptions are created once per channel and event type."""
import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, XActivitySubscription
from app.modules.channels.x import activity


async def _channel(db) -> Channel:
    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


@pytest.mark.asyncio
async def test_subscriptions_are_created_once(db, monkeypatch):
    channel = await _channel(db)
    monkeypatch.setattr(activity.settings, "X_WEBHOOK_ID", "wh-1")
    created: list[str] = []

    async def _create(user_token, user_id, event_type):
        created.append(event_type)
        return f"sub-{event_type}"

    monkeypatch.setattr(activity, "_create", _create)

    await activity.ensure_subscriptions(db, channel=channel, user_token="ut")
    await activity.ensure_subscriptions(db, channel=channel, user_token="ut")

    assert created == list(activity.EVENTS)
    rows = (
        await db.execute(
            select(XActivitySubscription).where(
                XActivitySubscription.channel_id == channel.id
            )
        )
    ).scalars().all()
    assert len(rows) == len(activity.EVENTS)


@pytest.mark.asyncio
async def test_no_webhook_id_means_nothing_to_subscribe(db, monkeypatch):
    channel = await _channel(db)
    monkeypatch.setattr(activity.settings, "X_WEBHOOK_ID", "")
    called = False

    async def _create(*args):
        nonlocal called
        called = True
        return "sub"

    monkeypatch.setattr(activity, "_create", _create)

    await activity.ensure_subscriptions(db, channel=channel, user_token="ut")

    assert called is False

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

    # Core events first, then profile events: at the app subscription cap the
    # profile ones fail last and the daily profile read remains the heal.
    expected = [*activity.EVENTS, *activity.PROFILE_EVENTS]
    assert created == expected
    rows = (
        await db.execute(
            select(XActivitySubscription).where(
                XActivitySubscription.channel_id == channel.id
            )
        )
    ).scalars().all()
    assert len(rows) == len(expected)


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


@pytest.mark.asyncio
async def test_disconnecting_the_channel_removes_x_subscriptions(db, monkeypatch):
    """delete_channel must clean up X-side subscriptions + revoke the token.

    Leftover subscriptions keep delivering (and billing) events for an
    account Sayvors no longer holds.
    """
    from app.modules.channels import service as channel_service
    from app.modules.channels.service import encrypt_token
    from app.modules.users.models import User

    db.add(User(
        id="t1", email="t1@example.com", first_name="T", last_name="One",
        password_hash="x", email_verified=True,
    ))
    channel = await _channel(db)
    channel.access_token = encrypt_token("at-1")
    db.add(XActivitySubscription(
        channel_id=channel.id, subscription_id="sub-dm", event_type="dm.received",
    ))
    await db.commit()

    deleted_paths: list[str] = []

    class _FakeClient:
        def __init__(self, token):
            pass

        async def delete(self, path):
            deleted_paths.append(path)
            return {}

    revoked: list[str] = []

    async def _revoke(token):
        revoked.append(token)

    monkeypatch.setattr(activity, "XClient", _FakeClient)
    from app.modules.channels.x import oauth

    monkeypatch.setattr(oauth, "revoke_token", _revoke)

    user = await db.get(User, "t1")
    assert await channel_service.delete_channel(channel.id, user, db) is True

    assert deleted_paths == ["/activity/subscriptions/sub-dm"]
    assert revoked == ["at-1"]
    assert await db.get(Channel, channel.id) is None

"""Bounded verification reminders: no Google calls, no duplicate sends."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, VerificationRecord
from app.modules.locations import verification_reminders as reminders
from app.modules.notifications.models import Notification

TENANT = "test-user-0000-0000-0000-000000000001"


class _FakeRedis:
    def __init__(self):
        self.keys: set[str] = set()

    async def set(self, key, value, *, ex=None, nx=False):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True


async def _channel(db, channel_id: str, *, status="active") -> Channel:
    channel = Channel(
        id=channel_id, user_id=TENANT, platform="google_reviews",
        platform_user_id="acc-1", display_name="Riyadh Branch",
        status=status, listing_key=channel_id,
        metadata_json="{}",
    )
    db.add(channel)
    await db.flush()
    return channel


async def _record(db, channel: Channel, status: str) -> VerificationRecord:
    record = VerificationRecord(channel_id=channel.id, status=status)
    db.add(record)
    await db.commit()
    return record


@pytest.mark.asyncio
async def test_one_reminder_per_status_and_channel(db):
    channel = await _channel(db, "ch-reminder-1")
    await _record(db, channel, "pending")
    redis = _FakeRedis()

    first = await reminders.remind_due(db, redis_client=redis)
    second = await reminders.remind_due(db, redis_client=redis)

    assert first["sent"] == 1
    assert second["sent"] == 0
    assert second["skipped"] == 1
    rows = (await db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].type == "location_verification"
    assert "Riyadh Branch" in (rows[0].body or "")


@pytest.mark.asyncio
async def test_verified_and_inactive_channels_are_not_reminded(db):
    verified = await _channel(db, "ch-verified")
    await _record(db, verified, "verified")
    inactive = await _channel(db, "ch-inactive", status="expired")
    await _record(db, inactive, "pending")
    redis = _FakeRedis()

    result = await reminders.remind_due(db, redis_client=redis)

    assert result["sent"] == 0
    assert redis.keys == set()


@pytest.mark.asyncio
async def test_redis_failure_does_not_spam_or_raise(db):
    channel = await _channel(db, "ch-redis-fail")
    await _record(db, channel, "failed")

    class _Broken:
        async def set(self, *args, **kwargs):
            raise ConnectionError("redis down")

    result = await reminders.remind_due(db, redis_client=_Broken())

    assert result["failed"] == 1
    assert (await db.execute(select(Notification))).scalars().all() == []


@pytest.mark.asyncio
async def test_keyset_cursor_is_bounded(db):
    for index in range(3):
        channel = await _channel(db, f"ch-page-{index}")
        await _record(db, channel, "pending")

    result = await reminders.remind_due(db, limit=2, redis_client=_FakeRedis())

    assert result["sent"] == 2
    assert result["has_more"] is True
    assert result["next_cursor"] == "ch-page-1"

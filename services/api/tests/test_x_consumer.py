"""The X auto-reply consumer: one answer, never to history, never twice."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.service import encrypt_contact_phone
from app.modules.channels.x import consumer
from app.modules.channels.x.normalizer import InboundDm


async def _channel(db) -> Channel:
    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


async def _inbound(db, channel, *, event_id="m1", created_at=None) -> None:
    db.add(ChannelMessage(
        id=f"in-{event_id}",
        channel_id=channel.id,
        platform_message_id=event_id,
        direction="inbound",
        content="hello",
        content_type="text",
        status="delivered",
        contact_phone=encrypt_contact_phone("222"),
        contact_phone_hash=consumer.hash_contact_phone("222"),
        created_at=created_at or datetime.now(timezone.utc),
        ai_reply_status="pending",
        ai_reply_attempts=0,
    ))
    await db.commit()


def _dm(event_id="m1", created_at=None) -> InboundDm:
    return InboundDm(
        event_id=event_id, sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="hello",
        created_at=created_at or datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_one_reply_is_generated_sent_and_stored(db, monkeypatch):
    channel = await _channel(db)
    await _inbound(db, channel)

    async def _reply(*a, **k):
        return "Hi! How can we help?"

    sent: list[dict] = []

    async def _send(client, **kwargs):
        sent.append(kwargs)
        return {"dm_conversation_id": "c1", "dm_event_id": "out-1"}

    async def _token(db, channel):
        return "at"

    monkeypatch.setattr(consumer, "_generate_reply", _reply)
    monkeypatch.setattr(consumer, "send_dm", _send)
    monkeypatch.setattr(consumer, "fresh_access_token", _token)

    await consumer.handle_inbound_dm(db, channel, _dm())

    assert sent == [{"participant_id": "222", "text": "Hi! How can we help?"}]
    inbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert inbound.ai_reply_status == "sent"
    outbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "out-1")
        )
    ).scalar_one()
    assert outbound.is_ai is True


@pytest.mark.asyncio
async def test_backfilled_history_is_never_answered(db, monkeypatch):
    channel = await _channel(db)
    old = datetime.now(timezone.utc) - timedelta(days=2)
    await _inbound(db, channel, created_at=old)

    async def _reply(*a, **k):
        raise AssertionError("must not generate a reply for history")

    monkeypatch.setattr(consumer, "_generate_reply", _reply)

    await consumer.handle_inbound_dm(db, channel, _dm(created_at=old))

    inbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert inbound.ai_reply_status == "skipped"


@pytest.mark.asyncio
async def test_a_human_owned_thread_is_not_answered(db, monkeypatch):
    channel = await _channel(db)
    await _inbound(db, channel)

    async def _mode(db, channel_id, contact):
        return "human"

    async def _reply(*a, **k):
        raise AssertionError("must not answer a human-owned thread")

    monkeypatch.setattr(consumer, "get_mode", _mode)
    monkeypatch.setattr(consumer, "_generate_reply", _reply)

    await consumer.handle_inbound_dm(db, channel, _dm())

    inbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert inbound.ai_reply_status == "skipped"


@pytest.mark.asyncio
async def test_the_newest_message_in_a_burst_owns_the_reply(db, monkeypatch):
    channel = await _channel(db)
    now = datetime.now(timezone.utc)
    await _inbound(db, channel, event_id="m1", created_at=now)
    await _inbound(db, channel, event_id="m2", created_at=now + timedelta(seconds=1))

    async def _reply(*a, **k):
        raise AssertionError("the older message must not answer")

    monkeypatch.setattr(consumer, "_generate_reply", _reply)

    await consumer.handle_inbound_dm(db, channel, _dm(event_id="m1", created_at=now))

    inbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert inbound.ai_reply_status == "skipped"


@pytest.mark.asyncio
async def test_a_spent_budget_marks_the_row_instead_of_sending(db, monkeypatch):
    channel = await _channel(db)
    await _inbound(db, channel)

    async def _deny(tenant_id, action):
        return False

    monkeypatch.setattr(consumer.budget, "allow", _deny)

    await consumer.handle_inbound_dm(db, channel, _dm())

    inbound = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert inbound.ai_reply_status == "failed"
    assert "budget" in inbound.ai_reply_error

"""The X events worker: idempotent DM ingestion from the raw ledger."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, ChannelMessage, XWebhookEvent
from app.modules.channels.x.events_worker import ingest_dm, process_envelope
from app.modules.channels.x.normalizer import InboundDm


def _dm(event_id: str = "m1") -> InboundDm:
    return InboundDm(
        event_id=event_id, sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="hi",
        created_at=datetime.now(timezone.utc),
    )


async def _channel(db) -> Channel:
    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


@pytest.mark.asyncio
async def test_the_same_dm_twice_is_stored_once(db):
    channel = await _channel(db)

    assert await ingest_dm(db, channel, _dm()) is True
    assert await ingest_dm(db, channel, _dm()) is False

    rows = (
        await db.execute(select(ChannelMessage).where(ChannelMessage.channel_id == "x-ch"))
    ).scalars().all()
    assert len(rows) == 1
    from app.modules.channels.service import (
        decrypt_contact_phone,
        decrypt_message_content,
    )

    assert decrypt_contact_phone(rows[0].contact_phone) == "222"
    # Message bodies follow the same at-rest rule as every other platform.
    assert rows[0].content != "hi"
    assert decrypt_message_content(rows[0].content) == "hi"
    assert rows[0].direction == "inbound"


@pytest.mark.asyncio
async def test_an_envelope_is_processed_once(db):
    channel = await _channel(db)
    db.add(XWebhookEvent(
        event_uuid="evt-1",
        event_type="dm.received",
        payload={
            "event_type": "dm.received",
            "filter": {"user_id": channel.platform_user_id},
            "payload": {
                "direct_message_events": [{
                    "type": "message_create", "id": "m9",
                    "created_timestamp": "1784928224372",
                    "message_create": {
                        "target": {"recipient_id": "111"},
                        "sender_id": "222",
                        "message_data": {"text": "hello"},
                    },
                }],
                "users": {"222": {"data": {"id": "222", "name": "Other"}}},
            },
        },
    ))
    await db.commit()

    await process_envelope(db, {"payload": {"event_uuid": "evt-1"}})
    await process_envelope(db, {"payload": {"event_uuid": "evt-1"}})

    row = (
        await db.execute(
            select(XWebhookEvent).where(XWebhookEvent.event_uuid == "evt-1")
        )
    ).scalar_one()
    assert row.processed_at is not None
    messages = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m9")
        )
    ).scalars().all()
    assert len(messages) == 1

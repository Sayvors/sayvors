"""The X events worker: idempotent DM ingestion from the raw ledger."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, ChannelMessage, XWebhookEvent
from app.modules.channels.service import decrypt_message_content
from app.modules.channels.x.events_worker import (
    _with_transcript,
    ingest_dm,
    process_envelope,
)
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
async def test_dm_media_is_stored_privately(db, monkeypatch):
    """Photo DMs keep bytes in private storage and an honest placeholder."""
    channel = await _channel(db)
    stored: list[tuple] = []

    def _fetch(url, **kwargs):
        assert url == "https://pbs.twimg.com/media/a.jpg"
        return b"img-bytes", "image/jpeg"
    monkeypatch.setattr("app.core.pinned_http.fetch_pinned_media", _fetch)
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, blob: stored.append((bucket, key, blob)),
    )

    dm = InboundDm(
        event_id="m-media", sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="",
        created_at=datetime.now(timezone.utc),
        attachments=(
            {"media": {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/a.jpg"}},
        ),
    )
    assert await ingest_dm(db, channel, dm) is True

    row = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m-media")
        )
    ).scalar_one()
    assert row.media_key
    assert row.content_type == "image"
    assert decrypt_message_content(row.content) == "[image message]"
    # Private inbox bucket, never a public URL.
    assert stored[0][0] == "inbox-t1"
    assert stored[0][2] == b"img-bytes"


@pytest.mark.asyncio
async def test_audio_attachment_is_transcribed_before_ingest(monkeypatch):
    """Voice DMs reach the assistant as words, not as a placeholder."""

    def _fetch(url, **kwargs):
        return b"audio-bytes", "audio/mp4"

    async def _transcribe(audio, **kwargs):
        assert audio == b"audio-bytes"
        assert kwargs.get("allow_local_fallback") is False
        return {"text": "hello by voice", "language": "en"}

    monkeypatch.setattr("app.core.pinned_http.fetch_pinned_media", _fetch)
    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)

    dm = InboundDm(
        event_id="m-voice", sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="",
        created_at=datetime.now(timezone.utc),
        attachments=(
            {"media": {"type": "audio", "media_url_https": "https://x.com/a.m4a"}},
        ),
    )
    prepared = await _with_transcript(dm)

    assert prepared.text == "hello by voice"


@pytest.mark.asyncio
async def test_unreadable_audio_keeps_the_placeholder(monkeypatch):
    """A dead ASR must not invent what the customer said."""

    def _fetch(url, **kwargs):
        return b"audio-bytes", "audio/mp4"

    async def _transcribe(audio, **kwargs):
        raise RuntimeError("asr down")

    monkeypatch.setattr("app.core.pinned_http.fetch_pinned_media", _fetch)
    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)

    dm = InboundDm(
        event_id="m-voice2", sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="",
        created_at=datetime.now(timezone.utc),
        attachments=(
            {"media": {"type": "audio", "media_url_https": "https://x.com/a.m4a"}},
        ),
    )
    assert (await _with_transcript(dm)).text == ""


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

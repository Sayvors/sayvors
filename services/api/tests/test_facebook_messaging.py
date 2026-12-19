"""Facebook Messenger DMs: parse, store, AI reply through the Page, 24h window.

The Messenger loop mirrors Instagram: a DM to the connected Page is stored,
an AI reply is generated and sent with the Page token, and an echo of the
tenant's own send is history without a reply. Meta only allows a business
reply within 24 hours of the customer's last message, so older deliveries are
stored but never answered.
"""
import json
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from conftest import TEST_ENGINE

from app.modules.channels.meta import consumer as _consumer
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.meta.providers import facebook as _fb
from app.modules.channels.meta.providers.base import (
    META_PROVABLY_UNSENT_ATTEMPTS,
    MetaAPIError,
    MetaAmbiguousError,
    MetaTransportError,
)
from app.modules.channels.meta.webhooks.parser import parse
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.service import decrypt_contact_phone, decrypt_message_content

TENANT = "fb-tenant-0000-0000-0000-000000000001"
PAGE_ID = "page-222222"
PAGE_TOKEN = "page-token-fb"
PSID = "9876543210"
MID = "fb_mid_test_0001"
REPLY = "Yes, we deliver! Which area are you in?"


def _test_session_factory():
    return async_sessionmaker(TEST_ENGINE, class_=AsyncSession, expire_on_commit=False)


class _Mocks:
    pass


@pytest.fixture
def fb_mocks(monkeypatch):
    """The consumer runs for real; only Graph and the LLM are mocked."""
    monkeypatch.setattr(_consumer, "async_session", _test_session_factory())
    m = _Mocks()
    m.send = AsyncMock(return_value="FbMsgProvider-1")
    m.typing = AsyncMock(return_value=True)
    m.profile = AsyncMock(return_value={"name": "Sara", "profile_pic": "https://cdn.example/sara.jpg"})
    m.reply = AsyncMock(return_value=REPLY)
    monkeypatch.setattr(_fb.FacebookAdapter, "send_text_message", m.send)
    monkeypatch.setattr(_fb.FacebookAdapter, "send_typing_indicator", m.typing)
    monkeypatch.setattr(_fb.FacebookAdapter, "get_contact_profile", m.profile)
    monkeypatch.setattr(_consumer, "_generate_reply", m.reply)
    return m


async def _seed_stack(db):
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=TENANT, provider="facebook",
        access_token_encrypted="x", status="active", connection_type="oauth",
    )
    page = MetaAsset(
        id=str(uuid.uuid4()), tenant_id=TENANT, connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id=PAGE_ID,
        name="Test Page", username="testpage", active=True,
        asset_metadata={"page_access_token": PAGE_TOKEN},
    )
    db.add_all([conn, page])
    await db.commit()


async def _seed_channel(db):
    channel = Channel(
        id=str(uuid.uuid4()), user_id=TENANT, platform="facebook",
        platform_user_id=PAGE_ID, display_name="testpage", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


def _dm(ts=None, text="do you deliver?", mid=MID, echo=False, raw=None):
    message = {"mid": mid, "text": text}
    if echo:
        message["is_echo"] = True
    if raw is None:
        raw = {
            "sender": {"id": PSID},
            "recipient": {"id": PAGE_ID},
            "timestamp": ts or int(time.time() * 1000),
            "message": message,
        }
    envelope = {
        "provider": "facebook",
        "external_asset_id": PAGE_ID,
        "external_event_id": mid,
        "event_type": "message.received",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "payload": {"field": "messages", "raw": raw},
    }
    return json.dumps(envelope).encode("utf-8")


async def _messages(db):
    return (
        await db.execute(select(ChannelMessage).order_by(ChannelMessage.created_at))
    ).scalars().all()


def test_page_messaging_array_is_parsed():
    provider, events = parse({
        "object": "page",
        "entry": [{
            "id": PAGE_ID, "time": 1,
            "messaging": [{
                "sender": {"id": PSID},
                "recipient": {"id": PAGE_ID},
                "timestamp": 1784928224372,
                "message": {"mid": "m1", "text": "hi"},
            }],
        }],
    })

    assert provider == "facebook"
    [event] = events
    assert event["event_type"] == "message.received"
    assert event["external_event_id"] == "m1"
    assert event["data"]["raw"]["message"]["text"] == "hi"


@pytest.mark.asyncio
async def test_inbound_messenger_is_stored_and_answered(db, fb_mocks):
    await _seed_stack(db)
    await _seed_channel(db)

    await _consumer._process_message(_dm())

    rows = await _messages(db)
    inbound = [r for r in rows if r.direction == "inbound"]
    outbound = [r for r in rows if r.direction == "outbound"]
    assert len(inbound) == 1 and len(outbound) == 1
    assert decrypt_contact_phone(inbound[0].contact_phone) == PSID
    assert decrypt_message_content(inbound[0].content) == "do you deliver?"
    # The contact is named and pictured in the inbox, cached like Instagram's.
    assert inbound[0].contact_name == "Sara"
    from app.modules.channels.models import ContactProfile

    cached = (
        await db.execute(
            select(ContactProfile).where(ContactProfile.contact_id == PSID)
        )
    ).scalar_one()
    assert cached.name == "Sara"
    assert cached.avatar_url == "https://cdn.example/sara.jpg"
    fb_mocks.profile.assert_awaited_once_with(PAGE_TOKEN, PSID)
    assert outbound[0].status == "sent" and outbound[0].is_ai
    fb_mocks.send.assert_called_once_with(PAGE_ID, PAGE_TOKEN, PSID, REPLY)
    fb_mocks.typing.assert_called_once_with(PAGE_ID, PAGE_TOKEN, PSID)
    assert fb_mocks.reply.await_args.kwargs.get("platform") == "Facebook"


@pytest.mark.asyncio
async def test_pipeline_markers_never_reach_the_customer(db, fb_mocks):
    """The reply prompt asks the model to append silent LEAD / OPEN_TICKET
    lines. They are instructions, not text: split them, capture the lead and
    open the ticket before anything is sent."""
    await _seed_stack(db)
    channel = await _seed_channel(db)
    fb_mocks.reply.return_value = (
        "I can help with that.\n"
        "OPEN_TICKET\n"
        'LEAD: {"category": "retail", "intent": "buying", '
        '"request": "delivery to Riyadh", "summary": "wants delivery", '
        '"confidence": 0.9}'
    )

    await _consumer._process_message(_dm())

    rows = await _messages(db)
    outbound = [r for r in rows if r.direction == "outbound"][0]
    assert decrypt_message_content(outbound.content) == "I can help with that."
    fb_mocks.send.assert_called_once_with(
        PAGE_ID, PAGE_TOKEN, PSID, "I can help with that."
    )
    from app.modules.channels.models import Lead

    lead = (
        await db.execute(
            select(Lead).where(
                Lead.channel_id == channel.id, Lead.contact_id == PSID
            )
        )
    ).scalar_one()
    assert lead.ticket_status == "open"
    assert lead.request == "delivery to Riyadh"


@pytest.mark.asyncio
async def test_outside_the_24h_window_is_stored_but_not_answered(db, fb_mocks):
    await _seed_stack(db)
    await _seed_channel(db)
    two_days_ago = int((time.time() - 2 * 24 * 3600) * 1000)

    await _consumer._process_message(_dm(ts=two_days_ago))

    rows = await _messages(db)
    assert len([r for r in rows if r.direction == "inbound"]) == 1
    assert [r for r in rows if r.direction == "outbound"] == []
    fb_mocks.send.assert_not_called()


@pytest.mark.asyncio
async def test_echo_is_stored_without_a_reply(db, fb_mocks):
    await _seed_stack(db)
    await _seed_channel(db)

    await _consumer._process_message(_dm(text="our own reply", echo=True))

    rows = await _messages(db)
    assert [r.direction for r in rows] == ["outbound"]
    fb_mocks.send.assert_not_called()


@pytest.mark.asyncio
async def test_redelivery_is_idempotent(db, fb_mocks):
    await _seed_stack(db)
    await _seed_channel(db)
    payload = _dm()

    await _consumer._process_message(payload)
    await _consumer._process_message(payload)

    rows = await _messages(db)
    assert len([r for r in rows if r.direction == "inbound"]) == 1


@pytest.mark.asyncio
async def test_a_photo_dm_is_stored_with_private_media(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)
    stored: list[tuple] = []

    async def _fetch(url):
        assert url == "https://cdn.example.com/p.jpg"
        return b"img-bytes", "image/jpeg"

    monkeypatch.setattr(_consumer, "_download_instagram_media", _fetch)
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, blob: stored.append((bucket, key, blob)),
    )
    raw = {
        "sender": {"id": PSID},
        "message": {
            "mid": MID,
            "attachments": [
                {"type": "image", "payload": {"url": "https://cdn.example.com/p.jpg"}}
            ],
        },
    }

    await _consumer._process_message(_dm(raw=raw))

    rows = await _messages(db)
    inbound = [r for r in rows if r.direction == "inbound"][0]
    assert inbound.content_type == "image"
    assert inbound.media_key
    assert decrypt_message_content(inbound.content) == "[image message]"
    # Private inbox bucket, never a public URL.
    assert stored[0][0] == f"inbox-{TENANT}"
    assert stored[0][2] == b"img-bytes"
    # No text to answer from: the AI stays silent.
    fb_mocks.reply.assert_not_called()


@pytest.mark.asyncio
async def test_a_voice_dm_is_transcribed_and_answered(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)

    async def _fetch(url):
        return b"audio-bytes", "audio/mp4"

    async def _transcribe(audio, **kwargs):
        assert audio == b"audio-bytes"
        assert kwargs.get("allow_local_fallback") is False
        return {"text": "where is my order", "language": "en", "duration_ms": 3000}

    events: list[dict] = []

    async def _pub(tenant_id, event):
        events.append(event)

    monkeypatch.setattr(_consumer, "_download_instagram_media", _fetch)
    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)
    monkeypatch.setattr("app.core.storage.put_doc", lambda *a, **k: None)
    monkeypatch.setattr(
        "app.modules.channels.realtime.publish_inbox_event", _pub
    )
    raw = {
        "sender": {"id": PSID},
        "message": {
            "mid": MID,
            "attachments": [
                {"type": "audio", "payload": {"url": "https://cdn.example.com/v.mp4"}}
            ],
        },
    }

    await _consumer._process_message(_dm(raw=raw))

    rows = await _messages(db)
    inbound = [r for r in rows if r.direction == "inbound"][0]
    assert inbound.content_type == "audio"
    assert inbound.media_key and inbound.media_key.endswith(".m4a")
    assert inbound.media_mime_type == "audio/mp4"
    assert decrypt_message_content(inbound.content) == "where is my order"
    # The assistant answers the transcript, never a placeholder.
    assert fb_mocks.reply.await_args.args[3] == "where is my order"
    inbound_events = [
        e for e in events if e.get("type") == "message" and e.get("id") == inbound.id
    ]
    assert inbound_events
    assert inbound_events[0]["media_url"] == f"/api/v1/inbox/media/{inbound.id}"
    assert inbound_events[0]["media_mime_type"] == "audio/mp4"


@pytest.mark.asyncio
async def test_an_unreadable_voice_dm_is_stored_but_not_answered(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)

    async def _fetch(url):
        return b"audio-bytes", "audio/mp4"

    async def _transcribe(audio, **kwargs):
        raise RuntimeError("asr down")

    monkeypatch.setattr(_consumer, "_download_instagram_media", _fetch)
    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)
    monkeypatch.setattr("app.core.storage.put_doc", lambda *a, **k: None)
    raw = {
        "sender": {"id": PSID},
        "message": {
            "mid": MID,
            "attachments": [
                {"type": "audio", "payload": {"url": "https://cdn.example.com/v.mp4"}}
            ],
        },
    }

    await _consumer._process_message(_dm(raw=raw))

    rows = await _messages(db)
    inbound = [r for r in rows if r.direction == "inbound"]
    assert len(inbound) == 1
    assert decrypt_message_content(inbound[0].content) == "[audio message]"
    fb_mocks.reply.assert_not_called()
    assert [r for r in rows if r.direction == "outbound"] == []


def _capture_sleeps(monkeypatch):
    from types import SimpleNamespace

    from app.modules.channels.meta.providers import base as meta_base

    sleeps: list[float] = []

    async def _record(delay):
        sleeps.append(delay)

    monkeypatch.setattr(meta_base, "asyncio", SimpleNamespace(sleep=_record))
    return sleeps


@pytest.mark.asyncio
async def test_messenger_429_honors_retry_after_and_retries(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)
    sleeps = _capture_sleeps(monkeypatch)
    fb_mocks.send.side_effect = [
        MetaAPIError("rate limited", 429, retry_after=1.5),
        "FbMsgAfterRetry",
    ]

    await _consumer._process_message(_dm())

    assert fb_mocks.send.await_count == 2
    assert sleeps == [1.5]
    rows = await _messages(db)
    outbound = [r for r in rows if r.direction == "outbound"]
    assert len(outbound) == 1 and outbound[0].status == "sent"
    assert outbound[0].platform_message_id == "FbMsgAfterRetry"


@pytest.mark.asyncio
async def test_messenger_connect_failure_retries(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)
    sleeps = _capture_sleeps(monkeypatch)
    fb_mocks.send.side_effect = [
        MetaTransportError("unreachable"),
        "FbMsgReconnected",
    ]

    await _consumer._process_message(_dm())

    assert fb_mocks.send.await_count == 2
    assert len(sleeps) == 1
    rows = await _messages(db)
    outbound = [r for r in rows if r.direction == "outbound"]
    assert len(outbound) == 1 and outbound[0].status == "sent"


@pytest.mark.asyncio
async def test_messenger_ambiguous_failure_is_visible_failed_and_not_retried(
    db, fb_mocks, monkeypatch
):
    await _seed_stack(db)
    await _seed_channel(db)
    _capture_sleeps(monkeypatch)
    fb_mocks.send.side_effect = MetaAmbiguousError("ReadTimeout mid-flight")

    event = json.loads(_dm())
    with pytest.raises(MetaAmbiguousError):
        await _consumer._handle_facebook_message(event, event["payload"])

    assert fb_mocks.send.await_count == 1
    rows = await _messages(db)
    outbound = [r for r in rows if r.direction == "outbound"]
    assert len(outbound) == 1
    assert outbound[0].status == "failed"
    assert "Delivery outcome unknown" in (outbound[0].error or "")
    assert decrypt_message_content(outbound[0].content) == REPLY


@pytest.mark.asyncio
async def test_messenger_exhausted_429_records_failed_row(db, fb_mocks, monkeypatch):
    await _seed_stack(db)
    await _seed_channel(db)
    sleeps = _capture_sleeps(monkeypatch)
    fb_mocks.send.side_effect = MetaAPIError("still limited", 429, retry_after=60)

    await _consumer._process_message(_dm())

    assert fb_mocks.send.await_count == META_PROVABLY_UNSENT_ATTEMPTS
    assert len(sleeps) == META_PROVABLY_UNSENT_ATTEMPTS - 1
    rows = await _messages(db)
    outbound = [r for r in rows if r.direction == "outbound"]
    assert len(outbound) == 1 and outbound[0].status == "failed"
    assert "still limited" in (outbound[0].error or "")

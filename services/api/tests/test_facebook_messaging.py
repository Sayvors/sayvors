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


def _dm(ts=None, text="do you deliver?", mid=MID, echo=False):
    message = {"mid": mid, "text": text}
    if echo:
        message["is_echo"] = True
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

"""Resend one failed outbound text DM from the inbox.

Covers: exact content resent once, old row kept failed + superseded history,
idempotent repeat without a second provider call, failed resend recorded on
the same row, and validation/ownership gates.
"""
import uuid

import pytest
from sqlalchemy import select

from app.modules.channels.meta.credentials import encrypt_credential
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.meta.providers.base import MetaAPIError
from app.modules.channels.meta.providers.instagram import InstagramAdapter
from app.modules.channels.meta.providers.whatsapp import WhatsAppAdapter
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.service import (
    decrypt_message_content,
    encrypt_contact_phone,
    encrypt_message_content,
    hash_contact_phone,
)

pytestmark = pytest.mark.asyncio


async def _seed_whatsapp(db, user_id):
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=user_id, provider="whatsapp",
        access_token_encrypted=encrypt_credential("token"),
        status="active",
    )
    db.add(conn)
    await db.flush()
    db.add(MetaAsset(
        id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
        provider="whatsapp", asset_type="phone_number",
        external_asset_id="pn-resend", phone="+15550000001", active=True,
    ))
    channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="whatsapp",
        platform_user_id="pn-resend", display_name="Support", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


async def _failed_row(db, channel, *, content="The exact failed answer"):
    row = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        direction="outbound",
        content=encrypt_message_content(content),
        content_type="text",
        status="failed",
        error="temporary outage",
        contact_phone=encrypt_contact_phone("+966500001234"),
        contact_phone_hash=hash_contact_phone("+966500001234"),
        handled_by="ai",
        is_ai=True,
    )
    db.add(row)
    await db.commit()
    return row


async def _rows(db, channel_id):
    return (
        await db.execute(
            select(ChannelMessage)
            .where(ChannelMessage.channel_id == channel_id)
            .order_by(ChannelMessage.created_at)
        )
    ).scalars().all()


async def test_resend_failed_message_sends_exact_text_once_and_keeps_history(
    db, client, user_id, monkeypatch
):
    channel = await _seed_whatsapp(db, user_id)
    old = await _failed_row(db, channel)
    sent: list[tuple] = []

    async def _send(self, phone_number_id, token, to, text, **kwargs):
        sent.append((phone_number_id, to, text))
        return "wamid.resent.1"

    monkeypatch.setattr(WhatsAppAdapter, "send_text_message", _send)
    monkeypatch.setattr(
        "app.modules.channels.realtime.publish_inbox_event",
        lambda *a, **k: _noop(),
    )

    res = client.post(f"/api/v1/inbox/messages/{old.id}/resend")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is True
    assert body["error"] is None
    assert body["message"]["id"] != old.id
    assert body["message"]["status"] == "sent"
    assert body["message"]["content"] == "The exact failed answer"
    assert body["previous_message"]["id"] == old.id
    assert body["previous_message"]["status"] == "failed"
    assert body["previous_message"]["superseded_by_message_id"] == body["message"]["id"]
    assert sent == [("pn-resend", "+966500001234", "The exact failed answer")]

    rows = await _rows(db, channel.id)
    by_id = {row.id: row for row in rows}
    assert len(rows) == 2
    assert by_id[old.id].status == "failed"
    assert by_id[old.id].superseded_by_message_id == body["message"]["id"]
    assert by_id[body["message"]["id"]].status == "sent"
    assert by_id[body["message"]["id"]].platform_message_id == "wamid.resent.1"
    assert decrypt_message_content(by_id[body["message"]["id"]].content) == "The exact failed answer"

    # A second click is idempotent: no extra provider send, same replacement.
    res2 = client.post(f"/api/v1/inbox/messages/{old.id}/resend")
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert body2["sent"] is True
    assert body2["message"]["id"] == body["message"]["id"]
    assert len(sent) == 1
    assert len(await _rows(db, channel.id)) == 2


async def test_failed_resend_updates_the_original_row_error(
    db, client, user_id, monkeypatch
):
    channel = await _seed_whatsapp(db, user_id)
    channel_id = channel.id
    old = await _failed_row(db, channel)
    calls = {"n": 0}

    async def _fail(self, *args, **kwargs):
        calls["n"] += 1
        raise MetaAPIError("outside the 24h window", 400)

    monkeypatch.setattr(WhatsAppAdapter, "send_text_message", _fail)

    res = client.post(f"/api/v1/inbox/messages/{old.id}/resend")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is False
    assert "outside the 24h window" in (body["error"] or "")
    assert body["message"]["id"] == old.id
    assert body["previous_message"]["superseded_by_message_id"] is None
    db.expire_all()
    rows = await _rows(db, channel_id)
    assert len(rows) == 1
    assert rows[0].status == "failed"
    assert "outside the 24h window" in (rows[0].error or "")
    assert calls["n"] == 1


async def test_resend_refuses_non_failed_and_foreign_channels(
    db, client, user_id, other_user_id, monkeypatch
):
    channel = await _seed_whatsapp(db, user_id)
    sent_row = ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel.id, direction="outbound",
        content=encrypt_message_content("already sent"), content_type="text",
        status="sent", contact_phone=encrypt_contact_phone("+966500001234"),
        contact_phone_hash=hash_contact_phone("+966500001234"),
    )
    db.add(sent_row)
    await db.commit()

    res = client.post(f"/api/v1/inbox/messages/{sent_row.id}/resend")
    assert res.status_code == 422
    assert client.post("/api/v1/inbox/messages/missing/resend").status_code == 404

    from app.modules.channels.models import Channel as ChannelModel

    foreign_channel = ChannelModel(
        id=str(uuid.uuid4()), user_id=other_user_id, platform="whatsapp",
        platform_user_id="pn-foreign", display_name="Other", status="active",
    )
    db.add(foreign_channel)
    await db.flush()
    foreign = await _failed_row(db, foreign_channel)
    calls = {"n": 0}

    async def _never(self, *args, **kwargs):
        calls["n"] += 1
        return "should-not-send"

    monkeypatch.setattr(WhatsAppAdapter, "send_text_message", _never)
    res = client.post(f"/api/v1/inbox/messages/{foreign.id}/resend")
    assert res.status_code in (403, 404)
    assert calls["n"] == 0


async def test_resend_supports_instagram_failed_bubble(
    db, client, user_id, monkeypatch
):
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=user_id, provider="facebook",
        access_token_encrypted=encrypt_credential("token"), status="active",
    )
    db.add(conn)
    await db.flush()
    page = MetaAsset(
        id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id="page-resend",
        name="Page", active=True,
        asset_metadata={"page_access_token": "page-token"},
    )
    db.add(page)
    await db.flush()
    db.add(MetaAsset(
        id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
        provider="instagram", asset_type="ig_account", external_asset_id="ig-resend",
        parent_asset_id=page.id, active=True,
    ))
    channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="instagram",
        platform_user_id="ig-resend", display_name="IG", status="active",
    )
    db.add(channel)
    await db.commit()
    old = await _failed_row(db, channel, content="IG failed answer")
    sent: list[tuple] = []

    async def _send(self, page_id, page_token, to, text):
        sent.append((page_id, page_token, to, text))
        return "ig-mid-resent"

    monkeypatch.setattr(InstagramAdapter, "send_text_message", _send)
    res = client.post(f"/api/v1/inbox/messages/{old.id}/resend")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is True
    assert body["message"]["platform_message_id"] == "ig-mid-resent"
    assert sent == [("page-resend", "page-token", "+966500001234", "IG failed answer")]


async def _noop():
    return None

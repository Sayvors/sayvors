"""Outbound X DMs: endpoint, at-rest encryption, provider errors."""
import pytest

from app.modules.channels.models import Channel
from app.modules.channels.x import send
from app.modules.channels.x.client import XClient, XError


class _Resp:
    def __init__(self, status: int, payload: dict, headers: dict | None = None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class _Http:
    def __init__(self, resp: _Resp):
        self.resp = resp
        self.last: tuple | None = None

    async def post(self, url, *, json=None, headers=None):
        self.last = (url, json, headers)
        return self.resp


async def _channel(db) -> Channel:
    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


@pytest.mark.asyncio
async def test_send_dm_targets_the_participant_conversation():
    http = _Http(_Resp(200, {"data": {"dm_conversation_id": "c1", "dm_event_id": "e1"}}))

    sent = await send.send_dm(
        XClient("at", http=http), participant_id="222", text="hello"
    )

    assert sent["dm_event_id"] == "e1"
    assert http.last[0].endswith("/dm_conversations/with/222/messages")
    assert http.last[1] == {"text": "hello"}
    assert http.last[2] == {"Authorization": "Bearer at"}


@pytest.mark.asyncio
async def test_store_outbound_encrypts_and_marks_the_author(db):
    from app.modules.channels.service import (
        decrypt_contact_phone,
        decrypt_message_content,
    )

    channel = await _channel(db)

    row = await send.store_outbound(
        db, channel, contact_id="222", text="hi there",
        dm_event_id="e1", is_ai=True,
    )

    assert decrypt_contact_phone(row.contact_phone) == "222"
    assert decrypt_message_content(row.content) == "hi there"
    assert row.is_ai is True
    assert row.handled_by == "ai"
    assert row.direction == "outbound"


@pytest.mark.asyncio
async def test_dispatch_x_reports_a_provider_error(db, monkeypatch):
    channel = await _channel(db)

    async def _token(db, channel):
        return "at"

    async def _send(client, **kwargs):
        raise XError(403, "no dm access")

    monkeypatch.setattr(send, "fresh_access_token", _token)
    monkeypatch.setattr(send, "send_dm", _send)

    provider_id, error = await send.dispatch_x(db, channel, "222", "hi")

    assert provider_id == ""
    assert "403" in error

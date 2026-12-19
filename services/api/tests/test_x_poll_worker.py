"""Bounded DM polling: pagination, dedupe and the since_id cursor."""
import json

import pytest
from sqlalchemy import func, select

from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.x import poll_worker


class _FakeClient:
    pages: list[dict] = []
    calls: list[dict] = []

    def __init__(self, access_token):
        self.access_token = access_token

    async def get(self, path, params=None):
        type(self).calls.append(dict(params or {}))
        return type(self).pages.pop(0)


def _event(event_id: str) -> dict:
    return {
        "id": event_id, "event_type": "MessageCreate", "sender_id": "222",
        "text": f"hi {event_id}", "created_at": "2026-12-08T10:00:00Z",
        "dm_conversation_id": "c1",
    }


async def _token(db, channel) -> str:
    return "at"


async def _channel(db, metadata: str = "{}") -> Channel:
    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active", metadata_json=metadata,
    )
    db.add(channel)
    await db.commit()
    return channel


@pytest.mark.asyncio
async def test_pages_are_ingested_and_the_cursor_advances(db, monkeypatch):
    channel = await _channel(db)
    _FakeClient.pages = [
        {
            "data": [_event("10"), _event("11")],
            "includes": {"users": [{"id": "222", "name": "Other"}]},
            "meta": {"next_token": "p2"},
        },
        {"data": [_event("12")], "meta": {}},
    ]
    _FakeClient.calls = []
    monkeypatch.setattr(poll_worker, "fresh_access_token", _token)
    monkeypatch.setattr(poll_worker, "XClient", _FakeClient)

    stored = await poll_worker.poll_channel(db, channel)

    assert stored == 3
    count = (
        await db.execute(
            select(func.count()).select_from(ChannelMessage).where(
                ChannelMessage.channel_id == "x-ch"
            )
        )
    ).scalar_one()
    assert count == 3
    assert json.loads(channel.metadata_json)["x_dm_since_id"] == "12"


@pytest.mark.asyncio
async def test_the_cursor_is_sent_on_the_next_poll(db, monkeypatch):
    channel = await _channel(db, metadata=json.dumps({"x_dm_since_id": "12"}))
    _FakeClient.pages = [{"data": [], "meta": {}}]
    _FakeClient.calls = []
    monkeypatch.setattr(poll_worker, "fresh_access_token", _token)
    monkeypatch.setattr(poll_worker, "XClient", _FakeClient)

    await poll_worker.poll_channel(db, channel)

    assert _FakeClient.calls[0]["since_id"] == "12"


@pytest.mark.asyncio
async def test_mentions_reconcile_runs_every_tick_without_webhook(db, monkeypatch):
    channel = await _channel(db)
    monkeypatch.setattr(poll_worker.settings, "X_WEBHOOK_ID", "")

    assert poll_worker.mentions_reconcile_due(channel, now=1000) is True


@pytest.mark.asyncio
async def test_mentions_reconcile_is_bounded_to_6h_with_webhook(db, monkeypatch):
    channel = await _channel(
        db, metadata=json.dumps({"x_mentions_reconciled_at": 1000})
    )
    monkeypatch.setattr(poll_worker.settings, "X_WEBHOOK_ID", "wh-1")

    assert poll_worker.mentions_reconcile_due(channel, now=1060) is False
    assert (
        poll_worker.mentions_reconcile_due(
            channel, now=1000 + poll_worker.MENTIONS_RECONCILE_SECONDS
        )
        is True
    )


@pytest.mark.asyncio
async def test_reconcile_mentions_stamps_reconcile_time(db, monkeypatch):
    channel = await _channel(
        db, metadata=json.dumps({"x_mentions_since_id": "12"})
    )

    async def _backfill(db_, channel_):
        channel_.metadata_json = json.dumps({"x_mentions_since_id": "99"})
        return 2

    monkeypatch.setattr(poll_worker, "backfill_mentions", _backfill)

    found = await poll_worker.reconcile_mentions(db, channel)
    assert found == 2
    meta = json.loads(channel.metadata_json)
    assert meta["x_mentions_since_id"] == "99"
    assert meta["x_mentions_reconciled_at"] > 0

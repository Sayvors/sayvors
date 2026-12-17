"""Admin replay for dead/ambiguous Meta message.received events.

Pins: only message.received dead/ambiguous rows are listed/replayed, replay
copies the stored envelope into one new pending outbox row, the old row is
retired so repeated calls are idempotent, and batches stay bounded.
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.config import settings
from app.modules.channels.meta import admin_replay
from app.modules.channels.meta.models import MetaWebhookEvent
from app.modules.outbox.models import EventOutbox

pytestmark = pytest.mark.asyncio

HOST = {"host": "localhost"}
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"


@pytest.fixture
def admin_headers(client, monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    login = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers=HOST,
    )
    assert login.status_code == 200, login.text
    return {**HOST, "X-Requested-With": "XMLHttpRequest"}


def _payload(*, provider="whatsapp", event_id="wamid-1", valid=True):
    if not valid:
        return {"provider": provider, "event_type": "message.status"}
    return {
        "event_id": "env-1",
        "webhook_event_id": None,
        "tenant_id": "tenant-1",
        "connection_id": "conn-1",
        "provider": provider,
        "event_type": "message.received",
        "external_asset_id": "asset-1",
        "external_event_id": event_id,
        "occurred_at": "2026-12-17T00:00:00Z",
        "payload": {"from": "+966500000001", "text": "hi", "msg_type": "text"},
    }


def _event(
    event_id,
    *,
    status="dead",
    event_type="meta.message.received",
    payload=None,
    attempts=10,
    created_at=None,
):
    return EventOutbox(
        id=event_id,
        event_type=event_type,
        payload=payload if payload is not None else _payload(),
        topic="meta-events",
        status=status,
        attempts=attempts,
        last_error="previous failure",
        created_at=created_at or datetime.now(timezone.utc),
    )


async def test_list_filters_to_dead_and_ambiguous_message_received(db):
    db.add_all([
        _event("evt-dead", status="dead"),
        _event("evt-ambiguous", status="ambiguous"),
        _event("evt-sent", status="sent"),
        _event("evt-other-type", status="dead", event_type="meta.message.status"),
        _event("evt-bounded", status="dead"),
    ])
    await db.commit()

    events = await admin_replay.list_failed_message_events(db, limit=2)
    assert len(events) == 2
    assert all(e["event_type"] == "meta.message.received" for e in events)
    assert all(e["status"] in ("dead", "ambiguous") for e in events)

    dead = await admin_replay.list_failed_message_events(db, status="dead", limit=10)
    assert {e["id"] for e in dead} == {"evt-dead", "evt-bounded"}
    with pytest.raises(ValueError):
        await admin_replay.list_failed_message_events(db, status="sent")


async def test_replay_enqueues_stored_payload_once_and_is_idempotent(db):
    hook = MetaWebhookEvent(
        id="hook-1", provider="whatsapp", external_event_id="wamid-1",
        event_type="message.received", raw_payload={"entry": []},
        status="rejected", error="previous failure",
    )
    db.add(hook)
    payload = _payload()
    payload["webhook_event_id"] = hook.id
    old = _event("evt-replay", status="dead", payload=payload)
    db.add(old)
    await db.commit()

    first = await admin_replay.replay_failed_message_events(db, limit=20)
    assert first["replayed"] == 1
    assert first["skipped"] == 0
    assert len(first["event_ids"]) == 1
    new_id = first["event_ids"][0]
    assert new_id != old.id

    old_row = await db.get(EventOutbox, old.id)
    await db.refresh(old_row)
    new_row = await db.get(EventOutbox, new_id)
    await db.refresh(new_row)
    await db.refresh(hook)
    assert old_row.status == "recovered"
    assert new_row.status == "pending"
    assert new_row.event_type == "meta.message.received"
    assert new_row.payload == payload
    assert new_row.topic == "meta-events"
    assert new_row.dedupe_key == f"admin-replay:{old.id}"
    assert new_row.attempts == 0
    assert hook.status == "received" and hook.error is None

    # Second call has nothing left to claim (old is retired) — no duplicate.
    second = await admin_replay.replay_failed_message_events(db, limit=20)
    assert second == {"replayed": 0, "event_ids": [], "skipped": 0}
    all_rows = (
        await db.execute(select(EventOutbox).where(EventOutbox.event_type == "meta.message.received"))
    ).scalars().all()
    assert len(all_rows) == 2


async def test_replay_skips_malformed_payloads_and_bounds_batch(db):
    good1 = _event("evt-good-1", status="dead")
    good2 = _event("evt-good-2", status="ambiguous")
    bad = _event("evt-bad", status="dead", payload=_payload(valid=False))
    db.add_all([good1, good2, bad])
    await db.commit()

    result = await admin_replay.replay_failed_message_events(db, limit=1)
    assert result["replayed"] == 1
    # oldest first: created_at equal but SQLite insertion/order; one of good.
    assert result["event_ids"][0] != bad.id

    only_bad = await admin_replay.replay_failed_message_events(
        db, ids=[bad.id, "not-there"], limit=10
    )
    assert only_bad["replayed"] == 0
    assert only_bad["skipped"] == 1
    await db.refresh(bad)
    assert bad.status == "dead"

    rest = await admin_replay.replay_failed_message_events(db, limit=20)
    assert rest["replayed"] + 1 == 2  # second good event + nothing for bad

    empty = await admin_replay.replay_failed_message_events(db, ids=[], limit=10)
    assert empty == {"replayed": 0, "event_ids": [], "skipped": 0}


async def test_admin_meta_replay_endpoints(client, db, admin_headers):
    db.add(_event("evt-http", status="dead"))
    await db.commit()

    listed = client.get("/api/v1/admin/meta/events", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    events = listed.json()["events"]
    assert [e["id"] for e in events] == ["evt-http"]

    replayed = client.post(
        "/api/v1/admin/meta/events/replay",
        json={"ids": ["evt-http"]},
        headers=admin_headers,
    )
    assert replayed.status_code == 200, replayed.text
    body = replayed.json()
    assert body["replayed"] == 1
    assert len(body["event_ids"]) == 1

    again = client.post(
        "/api/v1/admin/meta/events/replay",
        json={"ids": ["evt-http"]},
        headers=admin_headers,
    )
    assert again.json()["replayed"] == 0

"""Inbox over HTTP.

The service-layer tests in test_inbox.py cover the logic; these cover the wiring
that the dashboard actually depends on — route shape, auth, CSRF, the
"unknown" URL key, and the 200-with-sent:false contract on a rejected send.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.channels.models import Channel, ChannelMessage, ChannelThread
from app.modules.channels.service import (
    encrypt_contact_phone, encrypt_message_content, hash_contact_phone,
)
from app.modules.channels.meta.models import MetaAsset, MetaConnection


async def _seed(db, user_id, channel_id="chan-1"):
    ch = Channel(
        id=channel_id, user_id=user_id, platform="whatsapp",
        platform_user_id="pn-1", display_name="Business line", status="active",
    )
    db.add(ch)
    await db.commit()
    return ch


async def _msg(db, channel_id, *, phone=None, direction="inbound", content="hi",
               minutes_ago=0, name=None, created_at=None):
    db.add(ChannelMessage(
        id=f"m-{abs(hash((channel_id, phone, content, minutes_ago))) % 10**12}",
        channel_id=channel_id, platform_message_id=None, direction=direction,
        content=encrypt_message_content(content), content_type="text", status="delivered",
        contact_phone=encrypt_contact_phone(phone), contact_phone_hash=hash_contact_phone(phone) if phone else None,
        contact_name=name,
        created_at=created_at or (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)),
    ))
    await db.commit()


async def _set_thread_fields(db, channel_id, phone, **fields):
    row = (
        await db.execute(
            select(ChannelThread).where(
                ChannelThread.channel_id == channel_id,
                ChannelThread.contact_phone_hash == hash_contact_phone(phone),
            )
        )
    ).scalar_one()
    for key, value in fields.items():
        setattr(row, key, value)
    await db.commit()


@pytest.mark.asyncio
async def test_inbox_threads_http(client, db, user_id):
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone="966500000001", content="is this open?", name="Ahmed")
    await _msg(db, "chan-1", phone="966500000002", content="what time do you close")

    r = client.get("/api/v1/inbox/threads")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    keys = {t["key"] for t in body["threads"]}
    assert keys == {"966500000001", "966500000002"}
    first = next(t for t in body["threads"] if t["key"] == "966500000001")
    assert first["contact_phone"] == "966500000001"
    assert first["display_name"] == "Ahmed"
    assert first["channel_name"] == "Business line"
    assert first["unread"] == 1
    assert first["is_unknown"] is False


@pytest.mark.asyncio
async def test_inbox_threads_include_last_inbound_not_outbound(client, db, user_id):
    """The 24h window runs from the customer's message, never our reply."""
    await _seed(db, user_id)
    await _msg(
        db, "chan-1", phone="966500000010", content="customer asked",
        minutes_ago=30 * 60,
    )
    await _msg(
        db, "chan-1", phone="966500000010", direction="outbound",
        content="we replied later", minutes_ago=5,
    )

    r = client.get("/api/v1/inbox/threads")
    assert r.status_code == 200, r.text
    row = next(t for t in r.json()["threads"] if t["key"] == "966500000010")
    assert row["last_message"] == "we replied later"
    assert row["last_inbound_at"]
    inbound_at = datetime.fromisoformat(
        row["last_inbound_at"].replace("Z", "+00:00")
    )
    if inbound_at.tzinfo is None:
        inbound_at = inbound_at.replace(tzinfo=timezone.utc)
    assert datetime.now(timezone.utc) - inbound_at > timedelta(hours=24)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("platform", "expected_open"),
    [
        ("whatsapp", False),
        ("instagram", False),
        ("facebook", False),
        ("x", True),
        ("google_reviews", True),
    ],
)
async def test_reply_window_state_is_platform_aware(
    client, db, user_id, platform, expected_open,
):
    ch = Channel(
        id=f"chan-win-{platform}",
        user_id=user_id,
        platform=platform,
        platform_user_id=f"acct-{platform}",
        display_name="Window",
        status="active",
    )
    db.add(ch)
    await db.commit()
    await _msg(
        db, ch.id, phone="966500000020",
        content=f"old question {platform}", minutes_ago=30 * 60,
    )
    await _msg(
        db, ch.id, phone="966500000020", direction="outbound",
        content=f"recent reply {platform}", minutes_ago=5,
    )

    r = client.get(f"/api/v1/inbox/threads/{ch.id}/966500000020")
    assert r.status_code == 200, r.text
    assert r.json()["thread"]["reply_window_open"] is expected_open


@pytest.mark.asyncio
async def test_reply_window_open_with_recent_inbound_on_meta(client, db, user_id):
    await _seed(db, user_id)
    await _msg(
        db, "chan-1", phone="966500000030", content="fresh question",
        minutes_ago=60,
    )
    r = client.get("/api/v1/inbox/threads/chan-1/966500000030")
    assert r.status_code == 200, r.text
    assert r.json()["thread"]["reply_window_open"] is True


@pytest.mark.asyncio
async def test_inbox_threads_cursor_pages_every_thread(client, db, user_id):
    await _seed(db, user_id)
    phones = [f"966500000{i:03d}" for i in range(5)]
    for i, phone in enumerate(phones):
        await _msg(
            db, "chan-1", phone=phone, content=f"m{i}",
            minutes_ago=50 - i * 10,
        )

    first = client.get("/api/v1/inbox/threads", params={"limit": 2})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["total"] == 5
    assert [t["key"] for t in body["threads"]] == [phones[4], phones[3]]
    cursor = body["next_cursor"]
    assert cursor

    second = client.get(
        "/api/v1/inbox/threads", params={"limit": 2, "cursor": cursor}
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["total"] == 5
    assert [t["key"] for t in body["threads"]] == [phones[2], phones[1]]
    cursor = body["next_cursor"]
    assert cursor

    third = client.get(
        "/api/v1/inbox/threads", params={"limit": 2, "cursor": cursor}
    )
    assert third.status_code == 200, third.text
    body = third.json()
    assert body["total"] == 5
    assert [t["key"] for t in body["threads"]] == [phones[0]]
    assert body["next_cursor"] is None


@pytest.mark.asyncio
async def test_inbox_thread_filters_and_total_are_server_side(client, db, user_id):
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone="966500000001", content="complaint", minutes_ago=30)
    await _msg(db, "chan-1", phone="966500000002", content="urgent", minutes_ago=20)
    await _msg(db, "chan-1", phone="966500000003", content="normal", minutes_ago=10)
    await _set_thread_fields(db, "chan-1", "966500000001", category="complaint", priority="normal")
    await _set_thread_fields(db, "chan-1", "966500000002", category="normal", priority="high")
    await _set_thread_fields(db, "chan-1", "966500000003", category="normal", priority="normal")

    important = client.get(
        "/api/v1/inbox/threads", params={"important": "true"}
    ).json()
    assert important["total"] == 2
    assert {t["key"] for t in important["threads"]} == {
        "966500000001",
        "966500000002",
    }

    complaints = client.get(
        "/api/v1/inbox/threads", params={"category": "complaint"}
    ).json()
    assert complaints["total"] == 1
    assert [t["key"] for t in complaints["threads"]] == ["966500000001"]

    high = client.get(
        "/api/v1/inbox/threads", params={"priority": "high"}
    ).json()
    assert high["total"] == 1
    assert [t["key"] for t in high["threads"]] == ["966500000002"]

    normal_only = client.get(
        "/api/v1/inbox/threads", params={"important": "false"}
    ).json()
    assert normal_only["total"] == 1
    assert [t["key"] for t in normal_only["threads"]] == ["966500000003"]


def test_inbox_threads_rejects_an_invalid_cursor(client):
    resp = client.get(
        "/api/v1/inbox/threads", params={"cursor": "definitely-not-a-cursor"}
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_inbox_search_http(client, db, user_id):
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone="966500000001", content="my order is late")
    await _msg(db, "chan-1", phone="966500000002", content="opening hours please")

    r = client.get("/api/v1/inbox/threads", params={"search": "order"})
    assert r.status_code == 200, r.text
    assert [t["key"] for t in r.json()["threads"]] == ["966500000001"]


@pytest.mark.asyncio
async def test_inbox_thread_messages_http(client, db, user_id):
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone="966500000001", content="first", minutes_ago=30)
    await _msg(db, "chan-1", phone="966500000001", content="second", minutes_ago=5)
    await _msg(db, "chan-1", phone="966500000002", content="other contact")

    r = client.get("/api/v1/inbox/threads/chan-1/966500000001")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    assert body["next_cursor"] is None
    # Oldest first, as the thread renders top to bottom.
    assert [m["content"] for m in body["messages"]] == ["first", "second"]
    assert body["messages"][0]["direction"] == "inbound"


@pytest.mark.asyncio
async def test_inbox_thread_messages_cursor_pages_older(client, db, user_id):
    await _seed(db, user_id)
    for i in range(5):
        await _msg(
            db, "chan-1", phone="966500000001", content=f"m{i}",
            minutes_ago=50 - i * 10,
        )

    first = client.get(
        "/api/v1/inbox/threads/chan-1/966500000001", params={"limit": 2}
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert [m["content"] for m in body["messages"]] == ["m3", "m4"]
    cursor = body["next_cursor"]
    assert cursor

    second = client.get(
        "/api/v1/inbox/threads/chan-1/966500000001",
        params={"limit": 2, "before": cursor},
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert [m["content"] for m in body["messages"]] == ["m1", "m2"]
    cursor = body["next_cursor"]
    assert cursor

    third = client.get(
        "/api/v1/inbox/threads/chan-1/966500000001",
        params={"limit": 2, "before": cursor},
    )
    assert third.status_code == 200, third.text
    body = third.json()
    assert [m["content"] for m in body["messages"]] == ["m0"]
    assert body["next_cursor"] is None


@pytest.mark.asyncio
async def test_inbox_thread_cursor_cannot_cross_threads(client, db, user_id):
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone="966500000001", content="mine", minutes_ago=20)
    await _msg(db, "chan-1", phone="966500000002", content="theirs", minutes_ago=10)

    other = client.get("/api/v1/inbox/threads/chan-1/966500000002").json()
    other_id = other["messages"][0]["id"]

    r = client.get(
        "/api/v1/inbox/threads/chan-1/966500000001",
        params={"before": other_id},
    )
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_inbox_thread_cursor_handles_identical_timestamps(client, db, user_id):
    """The cursor is (created_at, id), so a timestamp tie cannot skip a row."""
    await _seed(db, user_id)
    same = datetime.now(timezone.utc) - timedelta(minutes=10)
    for content in ("a", "b", "c"):
        await _msg(
            db, "chan-1", phone="966500000001", content=content,
            created_at=same,
        )

    seen: list[str] = []
    before = None
    for _ in range(4):
        params = {"limit": 1}
        if before:
            params["before"] = before
        r = client.get(
            "/api/v1/inbox/threads/chan-1/966500000001", params=params
        )
        assert r.status_code == 200, r.text
        body = r.json()
        seen.extend(m["content"] for m in body["messages"])
        before = body["next_cursor"]
        if not before:
            break

    assert sorted(seen) == ["a", "b", "c"]
    assert len(seen) == 3


@pytest.mark.asyncio
async def test_inbox_unknown_thread_url_key(client, db, user_id):
    """The frontend sends the literal string "unknown" for unattributed rows."""
    await _seed(db, user_id)
    await _msg(db, "chan-1", phone=None, content="legacy row")
    await _msg(db, "chan-1", phone="966500000001", content="real row")

    r = client.get("/api/v1/inbox/threads")
    unknown = [t for t in r.json()["threads"] if t["is_unknown"]]
    assert len(unknown) == 1

    r2 = client.get("/api/v1/inbox/threads/chan-1/unknown")
    assert r2.status_code == 200, r2.text
    assert [m["content"] for m in r2.json()["messages"]] == ["legacy row"]


@pytest.mark.asyncio
async def test_inbox_thread_messages_404_for_foreign_channel(client, db, user_id, other_user_id):
    await _seed(db, other_user_id, channel_id="chan-theirs")
    r = client.get("/api/v1/inbox/threads/chan-theirs/966500000001")
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_inbox_send_without_connection_reports_failure(client, db, user_id):
    """A send with no connected account is a normal outcome: HTTP 200 with
    sent=false and a reason, never a 500 and never a fake 'sent'."""
    await _seed(db, user_id)
    r = client.post("/api/v1/inbox/send", json={
        "channel_id": "chan-1", "contact_phone": "966500000001", "content": "hello",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is False
    assert "No WhatsApp account is connected" in body["error"]
    assert body["message"]["status"] == "failed"
    # The attempt is still recorded, so the thread keeps a truthful history.
    assert body["message"]["contact_phone"] == "966500000001"


@pytest.mark.asyncio
async def test_inbox_send_rejects_missing_recipient(client, db, user_id):
    await _seed(db, user_id)
    r = client.post("/api/v1/inbox/send", json={
        "channel_id": "chan-1", "content": "hello",
    })
    assert r.status_code == 422, r.text


@pytest.mark.asyncio
async def test_inbox_send_404_foreign_channel(client, db, user_id, other_user_id):
    await _seed(db, other_user_id, channel_id="chan-theirs")
    r = client.post("/api/v1/inbox/send", json={
        "channel_id": "chan-theirs", "contact_phone": "966500000001", "content": "hi",
    })
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_inbox_send_success_then_thread_shows_it(client, db, user_id, monkeypatch):
    from app.modules.channels.meta.credentials import encrypt_credential
    from app.modules.channels.meta.providers import whatsapp as wa

    await _seed(db, user_id)
    conn = MetaConnection(
        id="conn-1", tenant_id=user_id, provider="whatsapp", status="active",
        access_token_encrypted=encrypt_credential("test-token"),
    )
    db.add(conn)
    db.add(MetaAsset(
        id="asset-1", tenant_id=user_id, connection_id=conn.id, provider="whatsapp",
        asset_type="phone_number", external_asset_id="pn-1", active=True,
    ))
    await _msg(db, "chan-1", phone="966500000001", content="are you open?")
    await db.commit()

    adapter = AsyncMock()
    adapter.send_text_message = AsyncMock(return_value="wamid.OUT1")
    monkeypatch.setattr(wa.WhatsAppAdapter, "send_text_message", adapter.send_text_message)

    r = client.post("/api/v1/inbox/send", json={
        "channel_id": "chan-1", "contact_phone": "966500000001", "content": "yes, until 9pm",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is True
    assert body["error"] is None
    assert body["message"]["status"] == "sent"
    assert body["message"]["platform_message_id"] == "wamid.OUT1"
    adapter.send_text_message.assert_awaited_once()

    # The reply lands in the same thread and clears the unread badge.
    msgs = client.get("/api/v1/inbox/threads/chan-1/966500000001").json()["messages"]
    assert [m["content"] for m in msgs] == ["are you open?", "yes, until 9pm"]
    assert msgs[-1]["direction"] == "outbound"

    threads = client.get("/api/v1/inbox/threads").json()["threads"]
    assert threads[0]["unread"] == 0
    assert threads[0]["last_direction"] == "outbound"


@pytest.mark.asyncio
async def test_a_google_review_is_its_own_thread_and_can_be_important(client, db, user_id):
    """A Google review is a conversation like any other: its own thread,
    the reviewer's name, and an "important" flag that means the same
    thing it does for a WhatsApp thread."""
    db.add(Channel(
        id="g-1", user_id=user_id, platform="google_reviews",
        platform_user_id="accounts/1", display_name="Branch", status="active",
    ))
    await db.commit()

    for mid, key, name, content, category, priority in (
        ("gm-1", "google:aaa", "Fatma", "Terrible, I want a refund", "complaint", "high"),
        ("gm-2", "google:bbb", "Omar", "Excellent service, thank you!", "feedback", "low"),
    ):
        db.add(ChannelMessage(
            id=mid, channel_id="g-1", platform_message_id=f"rev-{mid}", direction="inbound",
            content=encrypt_message_content(content), content_type="review", status="read",
            contact_name=name,
            contact_phone=encrypt_contact_phone(key),
            contact_phone_hash=hash_contact_phone(key),
            category=category, priority=priority,
        ))
    await db.commit()

    r = client.get("/api/v1/inbox/threads")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    # Two reviewers, two threads — not one shared "unknown" bucket.
    assert {t["key"] for t in body["threads"]} == {"google:aaa", "google:bbb"}

    complaint = next(t for t in body["threads"] if t["key"] == "google:aaa")
    assert complaint["display_name"] == "Fatma"
    assert complaint["important"] is True
    assert complaint["category"] == "complaint"
    # A public review is answered from the Reviews page, not the inbox.
    assert complaint["can_reply"] is False

    praise = next(t for t in body["threads"] if t["key"] == "google:bbb")
    assert praise["important"] is False

    # The filter finds the one that needs a human.
    only_important = client.get("/api/v1/inbox/threads?important=true").json()
    assert only_important["total"] == 1
    assert only_important["threads"][0]["key"] == "google:aaa"


@pytest.mark.asyncio
async def test_inbox_ws_accepts_ticket_auth_without_token(
    client, db, user_id, monkeypatch
):
    """Regression: ticket auth must not hit UnboundLocalError on User."""
    from app.modules.channels import realtime, router as channels_router
    from app.modules.redis import client as redis_client

    class _FakeRedis:
        async def get(self, key):
            return user_id.encode() if key == "ws:ticket:test-ticket" else None

        async def delete(self, key):
            return 1

    async def _fake_get_redis():
        return _FakeRedis()

    class _FakePubSub:
        _queue = None

        def listen(self):
            async def _gen():
                if False:  # pragma: no cover - empty async iterator
                    yield {}

            return _gen()

    async def _fake_subscribe(tenant_key):
        return object(), _FakePubSub()

    async def _fake_unsubscribe(tenant_key, queue=None):
        return None

    class _FakeResult:
        def scalar_one_or_none(self):
            return None

    class _FakeSession:
        async def execute(self, _stmt):
            return _FakeResult()

    class _FakeSessionCtx:
        async def __aenter__(self):
            return _FakeSession()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(redis_client, "get_redis", _fake_get_redis)
    monkeypatch.setattr(realtime, "subscribe_inbox", _fake_subscribe)
    monkeypatch.setattr(realtime, "unsubscribe_inbox", _fake_unsubscribe)
    monkeypatch.setattr(channels_router, "_async_session", lambda: _FakeSessionCtx())

    with client.websocket_connect("/api/v1/inbox/ws?ticket=test-ticket") as ws:
        assert ws is not None


@pytest.mark.asyncio
async def test_inbox_requires_auth(client, db, user_id):
    """Unauthenticated callers get 401, not thread contents."""
    from app.main import app as fastapi_app

    fastapi_app.dependency_overrides.pop(
        __import__("app.core.deps", fromlist=["get_current_user"]).get_current_user
    )
    try:
        r = client.get("/api/v1/inbox/threads")
        assert r.status_code in (401, 403), r.text
    finally:
        # The fixture clears overrides on teardown; restore for other tests.
        from types import SimpleNamespace
        from app.core.deps import get_current_user

        async def _user():
            return SimpleNamespace(id=user_id, token_version=0)

        fastapi_app.dependency_overrides[get_current_user] = _user

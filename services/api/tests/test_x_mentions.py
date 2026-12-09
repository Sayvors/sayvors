"""X mentions: idempotent ingestion, bounded backfill, draft-first replies."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, XMention
from app.modules.channels.x import mentions
from app.modules.channels.x.client import XError
from app.modules.channels.x.normalizer import InboundPost


async def _channel(db, *, channel_id="x-ch", user_id="t1") -> Channel:
    channel = Channel(
        id=channel_id, user_id=user_id, platform="x", platform_user_id="111",
        listing_key=channel_id, status="active", metadata_json="{}",
    )
    db.add(channel)
    await db.commit()
    return channel


def _post(post_id="p1", author="222", kind="mention") -> InboundPost:
    return InboundPost(
        post_id=post_id, author_id=author, author_name="Other",
        author_username="other", text="hey there", kind=kind,
        conversation_id="c1", in_reply_to_post_id=None,
        referenced_post_id=None, created_at=datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_upsert_is_idempotent(db):
    channel = await _channel(db)

    assert await mentions.upsert_mention(db, channel, _post()) is not None
    await db.commit()
    # The webhook retry and the polling backfill can overlap: one row.
    assert await mentions.upsert_mention(db, channel, _post()) is None

    rows = (
        await db.execute(select(XMention).where(XMention.channel_id == channel.id))
    ).scalars().all()
    assert len(rows) == 1


class _FakeXClient:
    pages: list[dict] = []
    calls: list[dict] = []

    def __init__(self, token):
        self.token = token

    async def get(self, path, params=None):
        type(self).calls.append({"path": path, "params": dict(params or {})})
        return type(self).pages.pop(0)


async def _token(db, channel):
    return "at"


def _item(post_id: str, author: str = "222") -> dict:
    return {
        "id": post_id, "author_id": author, "text": f"post {post_id}",
        "created_at": "2026-12-08T10:00:00Z", "conversation_id": "c1",
        "referenced_tweets": [{"type": "replied_to", "id": "9"}],
    }


@pytest.mark.asyncio
async def test_backfill_paginates_and_advances_the_cursor(db, monkeypatch):
    channel = await _channel(db)
    _FakeXClient.pages = [
        {
            "data": [_item("10"), _item("11"), _item("12", author="111")],
            "includes": {"users": [{"id": "222", "name": "Other", "username": "other"}]},
            "meta": {"next_token": "p2"},
        },
        {"data": [_item("13")], "meta": {}},
    ]
    _FakeXClient.calls = []
    monkeypatch.setattr(mentions, "fresh_access_token", _token)
    monkeypatch.setattr(mentions, "XClient", _FakeXClient)

    stored = await mentions.backfill_mentions(db, channel)

    assert stored == 3  # our own Post (author 111) is skipped
    assert _FakeXClient.calls[0]["path"] == "/users/111/mentions"
    assert len(_FakeXClient.calls) == 2
    assert _FakeXClient.calls[1]["params"]["pagination_token"] == "p2"
    assert mentions._meta(channel)["x_mentions_since_id"] == "13"
    kinds = (
        await db.execute(select(XMention.kind).order_by(XMention.post_id))
    ).scalars().all()
    assert kinds == ["reply", "reply", "reply"]


@pytest.mark.asyncio
async def test_backfill_resumes_from_the_cursor(db, monkeypatch):
    channel = await _channel(db)
    channel.metadata_json = '{"x_mentions_since_id": "13"}'
    await db.commit()
    _FakeXClient.pages = [{"data": [], "meta": {}}]
    _FakeXClient.calls = []
    monkeypatch.setattr(mentions, "fresh_access_token", _token)
    monkeypatch.setattr(mentions, "XClient", _FakeXClient)

    await mentions.backfill_mentions(db, channel)

    assert _FakeXClient.calls[0]["params"]["since_id"] == "13"


@pytest.mark.asyncio
async def test_list_is_tenant_scoped_and_paginates(db):
    mine = await _channel(db, channel_id="x-mine", user_id="t1")
    theirs = await _channel(db, channel_id="x-theirs", user_id="t2")
    for post_id in ("p1", "p2", "p3"):
        await mentions.upsert_mention(db, mine, _post(post_id))
    await mentions.upsert_mention(db, theirs, _post("q1"))
    await db.commit()

    rows, total = await mentions.list_mentions(
        db, tenant_id="t1", channel_id="x-mine", limit=2, offset=0
    )
    assert total == 3
    assert len(rows) == 2

    with pytest.raises(ValueError):
        await mentions.list_mentions(db, tenant_id="t1", channel_id="x-theirs")


@pytest.mark.asyncio
async def test_a_reply_is_sent_exactly_once(db, monkeypatch):
    channel = await _channel(db)
    row = await mentions.upsert_mention(db, channel, _post())
    await db.commit()

    sent: list[dict] = []

    class _Sender:
        def __init__(self, token):
            pass

        async def post(self, path, body):
            sent.append({"path": path, "body": body})
            return {"data": {"id": "reply-1"}}

    monkeypatch.setattr(mentions, "fresh_access_token", _token)
    monkeypatch.setattr(mentions, "XClient", _Sender)

    drafted = await mentions.save_draft(
        db, tenant_id="t1", mention_id=row.id, text="@other thanks!"
    )
    assert drafted.status == "drafted"

    done = await mentions.send_reply(db, tenant_id="t1", mention_id=row.id)
    assert done.status == "sent"
    assert done.reply_post_id == "reply-1"
    assert sent[0]["body"]["reply"] == {"in_reply_to_tweet_id": "p1"}

    with pytest.raises(ValueError):
        await mentions.send_reply(db, tenant_id="t1", mention_id=row.id)
    assert len(sent) == 1  # never a second public reply


@pytest.mark.asyncio
async def test_a_definite_refusal_returns_the_mention_to_drafted(db, monkeypatch):
    channel = await _channel(db)
    row = await mentions.upsert_mention(db, channel, _post())
    row.draft_text = "thanks"
    await db.commit()

    class _Sender:
        def __init__(self, token):
            pass

        async def post(self, path, body):
            raise XError(403, "no write access")

    monkeypatch.setattr(mentions, "fresh_access_token", _token)
    monkeypatch.setattr(mentions, "XClient", _Sender)

    failed = await mentions.send_reply(db, tenant_id="t1", mention_id=row.id)

    assert failed.status == "drafted"
    assert "403" in failed.last_error


@pytest.mark.asyncio
async def test_an_ambiguous_send_is_never_retried(db, monkeypatch):
    channel = await _channel(db)
    row = await mentions.upsert_mention(db, channel, _post())
    row.draft_text = "thanks"
    await db.commit()

    class _Sender:
        def __init__(self, token):
            pass

        async def post(self, path, body):
            raise ConnectionError("connection reset")

    monkeypatch.setattr(mentions, "fresh_access_token", _token)
    monkeypatch.setattr(mentions, "XClient", _Sender)

    ambiguous = await mentions.send_reply(db, tenant_id="t1", mention_id=row.id)

    assert ambiguous.status == "sending"
    assert "outcome unknown" in ambiguous.last_error


@pytest.mark.asyncio
async def test_a_dead_connection_returns_the_mention_to_drafted(db):
    """A queued reply whose X connection died must not stay 'sending'.

    X is never called when the token cannot be refreshed, so this is a
    definite failure the operator can act on (reconnect), not an unknown
    outcome.
    """
    channel = await _channel(db)
    row = await mentions.upsert_mention(db, channel, _post())
    row.draft_text = "thanks"
    # No refresh token and an expired access token: fresh_access_token raises.
    channel.status = "expired"
    channel.access_token = None
    channel.refresh_token = None
    await db.commit()

    with pytest.raises(ValueError, match="reconnect"):
        await mentions.send_reply(db, tenant_id="t1", mention_id=row.id)

    await db.refresh(row)
    assert row.status == "drafted"
    assert "reconnect" in row.last_error.lower()


@pytest.mark.asyncio
async def test_mentions_endpoint_is_tenant_scoped(client, db, user_id, other_user_id):
    mine = await _channel(db, channel_id="x-mine", user_id=user_id)
    theirs = await _channel(db, channel_id="x-theirs", user_id=other_user_id)
    await mentions.upsert_mention(db, mine, _post())
    await mentions.upsert_mention(db, theirs, _post("q1"))
    await db.commit()

    res = client.get("/api/v1/channels/x/mentions?channel_id=x-mine")
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["post_id"] == "p1"

    assert client.get("/api/v1/channels/x/mentions?channel_id=x-theirs").status_code == 404

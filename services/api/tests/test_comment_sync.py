"""Missed Meta webhook recovery: Graph comment sync is idempotent and stores rows."""
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.modules.channels.meta import comment_sync
from app.modules.channels.meta import service as meta_service
from app.modules.channels.models import Channel, ChannelComment
from app.modules.channels.service import decrypt_message_content

pytestmark = pytest.mark.asyncio


class _FakeInstagramAdapter:
    async def get_recent_posts(self, ig_id, token, limit=12, comment_limit=50):
        return [{
            "id": "media-1",
            "comments": [{
                "id": "comment-18142577194742249",
                "text": "Awesome 😎",
                "username": "syedsyab",
                "ig_id": "1560689862767193",
                "timestamp": "2026-12-19T11:27:58+0000",
                "like_count": 0,
                "hidden": False,
                "replies": [],
            }],
        }]


class _FakeFacebookAdapter:
    async def get_recent_comments(self, page_id, token, **kwargs):
        return [{
            "id": "fb-comment-1",
            "media_id": "page-post-1",
            "parent_id": None,
            "message": "Do you deliver?",
            "from": {"id": "user-9", "name": "Fan One"},
            "created_time": "2026-12-19T11:27:58+0000",
            "like_count": 1,
        }, {
            "id": "fb-comment-self",
            "media_id": "page-post-1",
            "parent_id": "fb-comment-1",
            "message": "Yes we do!",
            "from": {"id": "1298807293307557", "name": "Sayvors"},
            "created_time": "2026-12-19T11:28:10+0000",
            "like_count": 0,
        }]


async def _channel(db, user_id, channel_id, platform, asset_id):
    row = Channel(
        id=channel_id, user_id=user_id, platform=platform,
        platform_user_id=asset_id, listing_key=channel_id,
        display_name="Comments test", status="active",
    )
    db.add(row)
    await db.commit()
    return row


async def test_instagram_comment_sync_recovers_and_is_idempotent(
    db, user_id, monkeypatch
):
    channel = await _channel(db, user_id, "ch-ig-sync", "instagram", "17841443721479222")
    asset = SimpleNamespace(
        external_asset_id="17841443721479222", username="sayvors"
    )

    async def _creds(db, asset):
        return "page-1", "page-token"

    async def _automate(db, channel, comment):
        return None

    monkeypatch.setattr(meta_service, "get_instagram_page_credentials", _creds)
    monkeypatch.setattr(
        meta_service, "get_adapter", lambda provider: _FakeInstagramAdapter()
    )
    from app.modules.channels.meta import ig_automation

    monkeypatch.setattr(ig_automation, "automate", _automate)

    first = await comment_sync.sync_instagram_comments(
        db, channel=channel, asset=asset, token="user-token"
    )
    second = await comment_sync.sync_instagram_comments(
        db, channel=channel, asset=asset, token="user-token"
    )
    assert first == 1
    assert second == 0
    rows = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.channel_id == channel.id
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].platform_comment_id == "comment-18142577194742249"
    assert rows[0].direction == "inbound"
    assert rows[0].author_name == "syedsyab"
    assert decrypt_message_content(rows[0].content) == "Awesome 😎"
    assert rows[0].media_id == "media-1"


async def test_facebook_comment_sync_stores_inbound_and_self_outbound(
    db, user_id, monkeypatch
):
    channel = await _channel(
        db, user_id, "ch-fb-sync", "facebook", "1298807293307557"
    )
    asset = SimpleNamespace(external_asset_id="1298807293307557")

    async def _automate(db, channel, comment):
        return None

    monkeypatch.setattr(
        meta_service, "get_adapter", lambda provider: _FakeFacebookAdapter()
    )
    from app.modules.channels.meta import fb_automation

    monkeypatch.setattr(fb_automation, "automate", _automate)

    first = await comment_sync.sync_facebook_comments(
        db, channel=channel, asset=asset, token="page-token"
    )
    second = await comment_sync.sync_facebook_comments(
        db, channel=channel, asset=asset, token="page-token"
    )
    assert first == 2
    assert second == 0
    rows = (
        await db.execute(
            select(ChannelComment)
            .where(ChannelComment.channel_id == channel.id)
            .order_by(ChannelComment.platform_comment_id)
        )
    ).scalars().all()
    assert [r.platform_comment_id for r in rows] == [
        "fb-comment-1", "fb-comment-self"
    ]
    inbound, outbound = rows
    assert inbound.direction == "inbound"
    assert inbound.author_name == "Fan One"
    assert inbound.parent_platform_comment_id is None
    assert decrypt_message_content(inbound.content) == "Do you deliver?"
    assert outbound.direction == "outbound"
    assert outbound.parent_platform_comment_id == "fb-comment-1"


async def test_worker_dispatches_channels_to_the_right_graph_sync(
    db, user_id, monkeypatch
):
    from app.modules.channels.meta import comment_sync_worker
    from app.modules.channels.meta.models import MetaAsset, MetaConnection

    await _channel(db, user_id, "ch-ig-worker", "instagram", "ig-ext-w")
    await _channel(db, user_id, "ch-fb-worker", "facebook", "fb-ext-w")
    conn = MetaConnection(
        id="mc-worker", tenant_id=user_id, provider="facebook",
        access_token_encrypted="x", status="active", connection_type="oauth",
    )
    page = MetaAsset(
        id="asset-fb-worker", tenant_id=user_id, connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id="fb-ext-w",
        active=True, asset_metadata={"page_access_token": "fb-token"},
    )
    ig = MetaAsset(
        id="asset-ig-worker", tenant_id=user_id, connection_id=conn.id,
        provider="instagram", asset_type="ig_account",
        external_asset_id="ig-ext-w", active=True, parent_asset_id=page.id,
    )
    db.add_all([conn, page, ig])
    await db.commit()

    calls: list[tuple] = []

    async def _ig(db_, *, channel, asset, token=None):
        calls.append(("ig", channel.id, asset.id, token))
        return 1

    async def _fb(db_, *, channel, asset, token=None):
        calls.append(("fb", channel.id, asset.id, token))
        return 2

    monkeypatch.setattr(comment_sync_worker, "sync_instagram_comments", _ig)
    monkeypatch.setattr(comment_sync_worker, "sync_facebook_comments", _fb)

    stored = await comment_sync_worker.sync_once(db)
    assert stored == 3
    assert ("ig", "ch-ig-worker", "asset-ig-worker", None) in calls
    assert ("fb", "ch-fb-worker", "asset-fb-worker", "fb-token") in calls


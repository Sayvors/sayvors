"""One Page-token resolver for every Meta send path (posts, stories, deletes)."""
import uuid

import pytest

from app.modules.channels.meta import service as meta_service
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.models import Channel


def _channel(platform: str, asset_id: str) -> Channel:
    return Channel(
        id=f"{platform}-publish-ch", user_id="t1", platform=platform,
        platform_user_id=asset_id, listing_key=asset_id, status="active",
    )


def _connection() -> MetaConnection:
    return MetaConnection(
        id=str(uuid.uuid4()), tenant_id="t1", provider="facebook",
        access_token_encrypted="x", status="active", connection_type="oauth",
    )


@pytest.mark.asyncio
async def test_a_facebook_channel_resolves_the_page_token(db):
    conn = _connection()
    db.add(conn)
    db.add(MetaAsset(
        id="page-asset", tenant_id="t1", connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id="page-1",
        active=True, asset_metadata={"page_access_token": "page-tok"},
    ))
    await db.commit()

    assert await meta_service.channel_page_token(db, _channel("facebook", "page-1")) == "page-tok"


@pytest.mark.asyncio
async def test_an_instagram_channel_resolves_its_parent_page_token(db):
    conn = _connection()
    db.add(conn)
    db.add(MetaAsset(
        id="ig-parent-page", tenant_id="t1", connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id="page-9",
        active=True, asset_metadata={"page_access_token": "parent-tok"},
    ))
    db.add(MetaAsset(
        id="ig-asset", tenant_id="t1", connection_id=conn.id,
        provider="instagram", asset_type="ig_account", external_asset_id="178",
        active=True, parent_asset_id="ig-parent-page",
    ))
    await db.commit()

    assert await meta_service.channel_page_token(db, _channel("instagram", "178")) == "parent-tok"


@pytest.mark.asyncio
async def test_an_unknown_asset_has_no_token(db):
    assert await meta_service.channel_page_token(db, _channel("facebook", "nope")) == ""


@pytest.mark.asyncio
async def test_batch_removal_deletes_with_the_page_token(db, monkeypatch):
    """Removing a published Facebook post must not demand a row token."""
    from app.modules.channels.meta.providers.facebook import FacebookAdapter
    from app.modules.channels.publish import service as publish_service
    from app.modules.jobs.models import Job, JobStatus

    conn = _connection()
    db.add(conn)
    db.add(MetaAsset(
        id="page-asset-del", tenant_id="t1", connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id="page-1",
        active=True, asset_metadata={"page_access_token": "page-tok"},
    ))
    db.add(Channel(
        id="fb-del-ch", user_id="t1", platform="facebook",
        platform_user_id="page-1", listing_key="page-1", status="active",
        access_token=None, refresh_token=None,
    ))
    db.add(Job(
        id="job-del-x", tenant_id="t1", job_type="post.publish", lane="publishing",
        lane_key="t1:facebook:page-1:post", status=JobStatus.succeeded,
        payload={"platform": "facebook", "external_asset_id": "page-1", "method": "post"},
        result={"id": "fb-post-9"},
    ))
    await db.commit()

    calls: dict = {}

    async def _delete_post(self, token, post_id):
        calls["token"] = token
        calls["post"] = post_id
        return {"deleted": True, "id": post_id}

    monkeypatch.setattr(FacebookAdapter, "delete_post", _delete_post)

    out = await publish_service.batch_remove_published_posts(
        db, tenant_id="t1", job_ids=["job-del-x"]
    )

    assert calls == {"token": "page-tok", "post": "fb-post-9"}
    assert out and out[0]["result"].get("deleted") is True

"""Instagram post lifecycle: a post published from the IG hub is recorded as
a publish job (so it appears in the published feed and can be removed), and
removal resolves the channel matching the post's asset — not merely the first
channel of that platform when a tenant has several Instagram accounts.
"""
import uuid

import pytest
from sqlalchemy import select

from app.modules.channels.meta.credentials import encrypt_credential
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.meta.providers.base import MetaAPIError
from app.modules.channels.meta.providers.instagram import InstagramAdapter
from app.modules.channels.models import Channel
from app.modules.jobs.models import Job, JobStatus

pytestmark = pytest.mark.asyncio

from conftest import TEST_SESSION
from tests.test_instagram_read_cache import TENANT, _ig


async def _seed_account(db, ig: str, page_id: str, page_token: str) -> Channel:
    """One tenant-visible IG account with its parent Page token, plus the
    channel row the publish feed resolves."""
    conn = (
        await db.execute(
            select(MetaConnection).where(
                MetaConnection.tenant_id == TENANT,
                MetaConnection.provider == "facebook",
            )
        )
    ).scalars().first()
    if conn is None:
        conn = MetaConnection(
            id=str(uuid.uuid4()), tenant_id=TENANT, provider="facebook",
            access_token_encrypted=encrypt_credential("user-token"),
            status="active",
        )
        db.add(conn)
        await db.flush()
    conn_id = conn.id
    page = MetaAsset(
        id=str(uuid.uuid4()), tenant_id=TENANT, connection_id=conn_id,
        provider="facebook", asset_type="page", external_asset_id=page_id,
        active=True, asset_metadata={"page_access_token": page_token},
    )
    db.add(page)
    await db.flush()
    db.add(MetaAsset(
        id=str(uuid.uuid4()), tenant_id=TENANT, connection_id=conn_id,
        provider="instagram", asset_type="ig_account", external_asset_id=ig,
        parent_asset_id=page.id, active=True,
    ))
    channel = Channel(
        id=str(uuid.uuid4()), user_id=TENANT, platform="instagram",
        platform_user_id=ig, listing_key=ig, display_name=f"ig-{ig}",
        status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


def _graph_capture(calls: list, media_ids: list[str]):
    """Record Graph calls; hand out unique container and media ids."""
    published = iter(media_ids)

    async def _inner(self, method, path, token, **kwargs):
        calls.append({"method": method, "path": path, "token": token})
        if path.endswith("/media"):
            return type("R", (), {"json": lambda self: {"id": f"cont-{len(calls)}"}})()
        if path.endswith("/media_publish"):
            return type("R", (), {"json": lambda self: {"id": next(published)}})()
        raise AssertionError(f"unexpected Graph call {method} {path}")

    return _inner


async def test_hub_publish_records_a_job_that_the_feed_can_delete(db, client, monkeypatch):
    ig = _ig()
    await _seed_account(db, ig, "page-hub", "page-token-hub")
    calls: list = []
    monkeypatch.setattr(
        InstagramAdapter, "_graph",
        _graph_capture(calls, ["media-feed-1"]),
    )

    res = client.post(
        f"/api/v1/meta/instagram/{ig}/posts/publish",
        json={"image_urls": ["https://cdn.example.com/photo.jpg"], "caption": "Hello feed"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["media_id"] == "media-feed-1"

    async with TEST_SESSION() as session:
        jobs = (
            await session.execute(
                select(Job).where(
                    Job.tenant_id == TENANT,
                    Job.job_type == "post.publish",
                )
            )
        ).scalars().all()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.status == JobStatus.succeeded.value
    assert job.payload["platform"] == "instagram"
    assert job.payload["external_asset_id"] == ig
    assert job.payload["method"] == "post"
    assert job.result["media_id"] == "media-feed-1"

    deleted: dict = {}

    async def _delete_post(self, token, media_id):
        deleted["token"] = token
        deleted["media_id"] = media_id
        return {"deleted": True, "platform": "instagram", "media_id": media_id}

    monkeypatch.setattr(InstagramAdapter, "delete_post", _delete_post)
    res = client.post(f"/api/v1/channels/publish/{job.id}/delete", json={})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "cancelled"
    assert res.json()["result"]["deleted"] is True
    assert deleted == {"token": "page-token-hub", "media_id": "media-feed-1"}

    # Removed from the platform -> gone from the Sayvors feed too.
    listed = client.get("/api/v1/channels/publish?limit=50").json()
    assert all(item["job_id"] != job.id for item in listed)


async def test_hub_story_images_record_story_jobs(db, client, monkeypatch):
    ig = _ig()
    await _seed_account(db, ig, "page-story", "page-token-story")
    calls: list = []
    monkeypatch.setattr(
        InstagramAdapter, "_graph",
        _graph_capture(calls, ["media-feed-2", "media-story-1"]),
    )

    res = client.post(
        f"/api/v1/meta/instagram/{ig}/posts/publish",
        json={
            "image_urls": ["https://cdn.example.com/photo.jpg"],
            "caption": "",
            "story_image_urls": ["https://cdn.example.com/story.jpg"],
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["story_media_ids"] == ["media-story-1"]

    async with TEST_SESSION() as session:
        jobs = (
            await session.execute(
                select(Job).where(
                    Job.tenant_id == TENANT,
                    Job.job_type == "post.publish",
                )
            )
        ).scalars().all()
    by_method = {j.payload["method"]: j for j in jobs}
    assert set(by_method) == {"post", "story"}
    assert by_method["post"].result["media_id"] == "media-feed-2"
    assert by_method["story"].result["media_id"] == "media-story-1"
    assert by_method["story"].payload["media_url"] == "https://cdn.example.com/story.jpg"


async def test_deletion_uses_the_matching_account_not_the_first_channel(db, client, monkeypatch):
    """With two Instagram accounts connected, removing a post published to
    account B must use B's Page token."""
    ig_a, ig_b = _ig(), _ig()
    await _seed_account(db, ig_a, "page-a", "page-token-A")
    await _seed_account(db, ig_b, "page-b", "page-token-B")

    job = Job(
        id="job-ig-b-0000-0000-000000000001", tenant_id=TENANT,
        job_type="post.publish", lane="publishing", lane_key="ig-b-post",
        status=JobStatus.succeeded.value,
        payload={
            "platform": "instagram", "external_asset_id": ig_b,
            "method": "post", "caption": "for B",
        },
        # A previous attempt failed with the old wrong-account resolver.
        result={
            "provider": "instagram", "media_id": "media-b-9", "method": "post",
            "delete_error": "the channel for this post is not connected",
        },
    )
    db.add(job)
    await db.commit()

    calls: list = []

    async def _delete_post(self, token, media_id):
        calls.append((token, media_id))
        return {"deleted": True, "platform": "instagram", "media_id": media_id}

    monkeypatch.setattr(InstagramAdapter, "delete_post", _delete_post)

    res = client.post(f"/api/v1/channels/publish/{job.id}/delete", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "cancelled"
    assert body["result"]["deleted"] is True
    assert body["result"]["delete_error"] is None, "a retry clears the old error"
    assert calls == [("page-token-B", "media-b-9")]


async def test_background_delete_creates_a_fresh_job_each_time(db, client):
    """Retrying Delete after a failed removal must actually run again: the
    old stable idempotency key reused the finished removal job, so the feed
    button appeared to do nothing."""
    job = Job(
        id="job-ig-retry-0000-0000-000000000001", tenant_id=TENANT,
        job_type="post.publish", lane="publishing", lane_key="ig-retry",
        status=JobStatus.succeeded.value,
        payload={"platform": "instagram", "external_asset_id": "ig-x",
                 "method": "post"},
        result={"provider": "instagram", "media_id": "media-x",
                "delete_error": "the channel for this post is not connected"},
    )
    db.add(job)
    await db.commit()

    first = client.post(
        "/api/v1/channels/publish/delete/background", json={"job_ids": [job.id]}
    )
    second = client.post(
        "/api/v1/channels/publish/delete/background", json={"job_ids": [job.id]}
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["job_id"] != second.json()["job_id"]
    assert second.json()["status"] == "queued"


async def test_a_post_already_gone_on_the_platform_is_cleared_from_the_feed(
    db, client, monkeypatch,
):
    """The tenant may have deleted the post in the native app already; Graph
    then answers not-found. The removal is the state we wanted and the card
    must leave the Sayvors feed."""
    ig = _ig()
    await _seed_account(db, ig, "page-gone", "page-token-gone")
    job = Job(
        id="job-ig-gone-0000-0000-000000000001", tenant_id=TENANT,
        job_type="post.publish", lane="publishing", lane_key="ig-gone",
        status=JobStatus.succeeded.value,
        payload={"platform": "instagram", "external_asset_id": ig,
                 "method": "post"},
        result={"provider": "instagram", "media_id": "media-gone",
                "method": "post"},
    )
    db.add(job)
    await db.commit()

    async def _delete_post(self, token, media_id):
        raise MetaAPIError("Meta Graph DELETE failed (400): Media not found", 400)

    monkeypatch.setattr(InstagramAdapter, "delete_post", _delete_post)

    res = client.post(f"/api/v1/channels/publish/{job.id}/delete", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "cancelled"
    assert body["result"]["deleted"] is True
    assert body["result"]["delete_results"][0]["already_gone"] is True

    listed = client.get("/api/v1/channels/publish?limit=50").json()
    assert all(item["job_id"] != job.id for item in listed)


async def test_batch_removal_uses_the_matching_account(db, monkeypatch):
    from app.modules.channels.publish import service as publish_service

    ig_a, ig_b = _ig(), _ig()
    await _seed_account(db, ig_a, "page-a2", "page-token-A2")
    await _seed_account(db, ig_b, "page-b2", "page-token-B2")

    job = Job(
        id="job-ig-b-0000-0000-000000000002", tenant_id=TENANT,
        job_type="post.publish", lane="publishing", lane_key="ig-b-story",
        status=JobStatus.succeeded.value,
        payload={
            "platform": "instagram", "external_asset_id": ig_b,
            "method": "story", "caption": "",
        },
        result={"provider": "instagram", "media_id": "media-b-story", "method": "story"},
    )
    db.add(job)
    await db.commit()

    calls: list = []

    async def _delete_post(self, token, media_id):
        calls.append((token, media_id))
        return {"deleted": True, "platform": "instagram", "media_id": media_id}

    monkeypatch.setattr(InstagramAdapter, "delete_post", _delete_post)

    out = await publish_service.batch_remove_published_posts(
        db, tenant_id=TENANT, job_ids=[job.id]
    )
    assert out and out[0]["status"] == "cancelled"
    assert calls == [("page-token-B2", "media-b-story")]

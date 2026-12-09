"""X analytics import: followers, Post metrics, tenancy and bounds."""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.analytics.models import ChannelDailyMetric
from app.modules.channels.models import Channel
from app.modules.channels.x import analytics
from app.modules.jobs.models import Job, JobStatus


class _FakeClient:
    me: dict = {}
    tweets: dict = {}
    calls: list = []

    def __init__(self, token):
        self.token = token

    async def get_me(self):
        return type(self).me

    async def get(self, path, params=None):
        type(self).calls.append((path, dict(params or {})))
        return type(self).tweets


async def _token(db, channel):
    return "at"


async def _channel(db, *, channel_id="x-ch", user_id="t1") -> Channel:
    channel = Channel(
        id=channel_id, user_id=user_id, platform="x", platform_user_id="111",
        listing_key=channel_id, status="active", metadata_json="{}",
    )
    db.add(channel)
    await db.commit()
    return channel


def _patch(monkeypatch) -> None:
    monkeypatch.setattr(analytics, "XClient", _FakeClient)
    monkeypatch.setattr(analytics, "fresh_access_token", _token)


@pytest.mark.asyncio
async def test_followers_land_in_todays_metric_row_and_the_profile_refreshes(db, monkeypatch):
    _patch(monkeypatch)
    _FakeClient.me = {
        "id": "111", "username": "acme", "name": "Acme",
        "public_metrics": {"followers_count": 42},
    }
    channel = await _channel(db)

    assert await analytics.sync_followers(db, channel) == 42
    assert await analytics.sync_followers(db, channel) == 42

    rows = (await db.execute(select(ChannelDailyMetric))).scalars().all()
    # Upsert per (channel, day): a second pass updates, never duplicates.
    assert len(rows) == 1
    assert rows[0].followers_count == 42
    meta = json.loads(channel.metadata_json)
    assert meta["x_profile"]["username"] == "acme"


@pytest.mark.asyncio
async def test_a_spent_budget_reads_nothing(db, monkeypatch):
    _patch(monkeypatch)

    async def _deny(db_, tenant_id, action, units=1):
        return analytics.budget.MeterResult(
            allowed=False, action=action, reason="cap reached"
        )

    monkeypatch.setattr(analytics.budget, "peek", _deny)
    channel = await _channel(db)

    assert await analytics.sync_followers(db, channel) is None
    assert (await db.execute(select(ChannelDailyMetric))).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_published_post_metrics_are_written_onto_the_job(db, monkeypatch):
    _patch(monkeypatch)
    _FakeClient.calls = []
    _FakeClient.tweets = {
        "data": [{"id": "9001", "public_metrics": {"like_count": 7, "retweet_count": 2}}]
    }
    channel = await _channel(db)
    db.add(Job(
        id="job-1", tenant_id="t1", job_type="post.publish", lane="publishing",
        lane_key="t1:x:111:post", status=JobStatus.succeeded,
        payload={"platform": "x"}, result={"id": "9001"},
    ))
    db.add(Job(
        id="job-2", tenant_id="t1", job_type="post.publish", lane="publishing",
        lane_key="x-ch", status=JobStatus.succeeded,
        payload={"platform": "facebook"}, result={"id": "fb-1"},
    ))
    await db.commit()

    out = await analytics.sync_post_metrics(db, "t1", channel)

    assert out == {"checked": 1, "synced": 1, "note": None}
    assert _FakeClient.calls[0][0] == "/tweets"
    assert _FakeClient.calls[0][1]["ids"] == "9001"  # only X jobs
    job = await db.get(Job, "job-1")
    assert job.result["metrics"] == {"like_count": 7, "retweet_count": 2}
    assert job.result["id"] == "9001"  # the publish id is preserved


@pytest.mark.asyncio
async def test_no_published_x_posts_makes_no_request(db, monkeypatch):
    _patch(monkeypatch)
    _FakeClient.calls = []
    channel = await _channel(db)

    out = await analytics.sync_post_metrics(db, "t1", channel)

    assert out["checked"] == 0
    assert _FakeClient.calls == []


@pytest.mark.asyncio
async def test_the_worker_is_inert_when_the_integration_is_off(monkeypatch):
    from app.config import settings
    from app.modules.channels.x.analytics_worker import analytics_once

    monkeypatch.setattr(settings, "X_CONNECT_ENABLED", False)

    def _never():
        raise AssertionError("must not open a session when X is off")

    totals = await analytics_once(_never)

    assert totals["channels"] == 0


@pytest.mark.asyncio
async def test_the_sync_endpoint_is_tenant_scoped(
    client, db, user_id, other_user_id, monkeypatch
):
    _patch(monkeypatch)
    db.add(Channel(
        id="x-other", user_id=other_user_id, platform="x",
        platform_user_id="999", listing_key="x-other", status="active",
    ))
    await db.commit()

    res = client.post("/api/v1/channels/x/metrics/sync?channel_id=x-other")

    assert res.status_code == 404

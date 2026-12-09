"""X per-tenant usage metering: monthly caps, admin overrides + bonuses.

X bills Sayvors per call, so a tenant's X actions are counted before they
happen and refused at the cap. These tests pin: the cap itself, an admin's
absolute per-tenant override, an additive "+20 actions" bonus on top of a
plan limit, plan-level unlimited, month rollover, cost accounting, and the
tenant/admin visibility endpoints.
"""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import settings
from app.modules.billing.models import TenantSubscription
from app.modules.channels.models import XUsageDaily
from app.modules.channels.x import budget

# bcrypt(4 rounds) of "test-admin-pass" — fast for tests, never production.
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
_HOST = {"host": "localhost"}
TENANT = "x-meter-tenant-1"


@pytest.fixture
def admin_headers(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    r = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers=_HOST,
    )
    assert r.status_code == 200, r.text
    return {**_HOST, "X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def admin_db(monkeypatch, db):
    """Admin routes open ``app.database.async_session`` directly; point it here."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


async def _tenant(db, tenant_id=TENANT, *, plan_slug="free-trial", **sub_kwargs):
    from app.modules.billing.models import Plan
    from app.modules.users.models import User

    plan = (
        await db.execute(select(Plan).where(Plan.slug == plan_slug))
    ).scalar_one()
    db.add(User(
        id=tenant_id, email=f"{tenant_id}@example.com", first_name="X",
        last_name="Tenant", password_hash="x", email_verified=True,
    ))
    sub = TenantSubscription(
        tenant_id=tenant_id, plan_id=plan.id, status="active", **sub_kwargs
    )
    db.add(sub)
    await db.commit()
    return sub


def _action(summary: dict, key: str) -> dict:
    return next(a for a in summary["actions"] if a["key"] == key)


# ── reserve / limits ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_reserve_counts_and_refuses_at_the_cap(db):
    await _tenant(db, x_limits_override={"dm_create": 2})

    assert (await budget.reserve(db, TENANT, "dm_create")).allowed
    second = await budget.reserve(db, TENANT, "dm_create")
    assert second.allowed and second.used == 2 and second.remaining == 0
    denied = await budget.reserve(db, TENANT, "dm_create")
    assert not denied.allowed and "limit" in (denied.reason or "")

    summary = await budget.usage_summary(db, TENANT)
    dm = _action(summary, "dm_create")
    assert dm["used"] == 2 and dm["limit"] == 2 and dm["remaining"] == 0
    assert dm["has_override"] is True and dm["override_limit"] == 2
    assert summary["total_cost_usd"] == pytest.approx(0.03)


@pytest.mark.asyncio
async def test_admin_bonus_adds_actions_on_top_of_the_plan_limit(db):
    """The "+20 actions for this tenant" case: plan 50 + bonus 20 = 70."""
    await _tenant(db, x_action_bonus={"dm_create": 20})

    metering = await budget.effective_limits(db, TENANT)
    assert metering.limits["dm_create"].limit == 70
    assert metering.limits["dm_create"].bonus == 20

    summary = await budget.usage_summary(db, TENANT)
    assert _action(summary, "dm_create")["limit"] == 70


@pytest.mark.asyncio
async def test_tenant_override_beats_plan_limit_and_bonus_stacks(db):
    await _tenant(
        db,
        x_limits_override={"dm_create": 10},
        x_action_bonus={"dm_create": 5},
    )
    metering = await budget.effective_limits(db, TENANT)
    assert metering.limits["dm_create"].limit == 15


@pytest.mark.asyncio
async def test_plan_unlimited_never_refuses(db):
    from app.modules.billing.models import Plan

    plan = (
        await db.execute(select(Plan).where(Plan.slug == "free-trial"))
    ).scalar_one()
    plan.x_limits = {"dm_create": None}
    await db.commit()
    await _tenant(db)

    for _ in range(5):
        assert (await budget.reserve(db, TENANT, "dm_create")).allowed
    assert _action(await budget.usage_summary(db, TENANT), "dm_create")["limit"] is None


@pytest.mark.asyncio
async def test_last_month_usage_does_not_count_against_this_month(db):
    await _tenant(db, x_limits_override={"dm_create": 1})
    last_month = date.today().replace(day=1) - timedelta(days=1)
    db.add(XUsageDaily(
        tenant_id=TENANT, day=last_month, action="dm_create",
        units=99, cost_micro_usd=99 * 15_000,
    ))
    await db.commit()

    assert (await budget.reserve(db, TENANT, "dm_create")).allowed
    summary = await budget.usage_summary(db, TENANT)
    assert _action(summary, "dm_create")["used"] == 1


@pytest.mark.asyncio
async def test_inbound_events_are_metered_but_never_blocked(db):
    await _tenant(db, x_limits_override={"dm_received": 0})

    result = await budget.reserve(db, TENANT, "dm_received", units=3)
    assert result.allowed  # deliveries cannot be undelivered
    summary = await budget.usage_summary(db, TENANT)
    assert _action(summary, "dm_received")["used"] == 3


@pytest.mark.asyncio
async def test_peek_does_not_count(db):
    await _tenant(db, x_limits_override={"dm_create": 1})
    assert (await budget.peek(db, TENANT, "dm_create")).allowed
    assert (await budget.peek(db, TENANT, "dm_create")).allowed  # still unused
    assert (await budget.reserve(db, TENANT, "dm_create")).allowed
    assert not (await budget.peek(db, TENANT, "dm_create")).allowed


def test_sanitize_rejects_unknown_actions():
    with pytest.raises(ValueError):
        budget.sanitize_x_limits({"dm_send_typo": 5})
    with pytest.raises(ValueError):
        budget.sanitize_x_bonus({"dm_create": -3})
    assert budget.sanitize_x_limits({"dm_create": None}) == {"dm_create": None}
    assert budget.sanitize_x_bonus({"dm_create": 0}) == {}


def test_post_action_uses_url_rate_when_text_links_out():
    assert budget.action_for_post("hello") == "post_create"
    assert budget.action_for_post("see https://example.com") == "post_create_with_url"


# ── enforcement at the call sites ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_consumer_refuses_to_reply_past_the_dm_cap(db, monkeypatch):
    from datetime import datetime, timezone

    from app.modules.channels.models import Channel, ChannelMessage
    from app.modules.channels.x import consumer
    from app.modules.channels.x.normalizer import InboundDm

    await _tenant(db, x_limits_override={"dm_create": 0})
    channel = Channel(
        id="x-meter-ch", user_id=TENANT, platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    db.add(ChannelMessage(
        id="in-1", channel_id=channel.id, platform_message_id="m1",
        direction="inbound", content="hello", content_type="text",
        status="delivered", contact_phone="enc", contact_phone_hash="h",
        ai_reply_status="pending",
    ))
    await db.commit()

    called = {}

    async def _reply(*a, **k):
        called["reply"] = True
        return "hi"

    monkeypatch.setattr(consumer, "_generate_reply", _reply)
    dm = InboundDm(
        event_id="m1", sender_id="222", sender_name="Other",
        sender_username="other", sender_avatar="", text="hello",
        created_at=datetime.now(timezone.utc),
    )
    await consumer.handle_inbound_dm(db, channel, dm)

    assert "reply" not in called  # no AI spend, no X send past the cap
    row = (
        await db.execute(
            select(ChannelMessage).where(ChannelMessage.platform_message_id == "m1")
        )
    ).scalar_one()
    assert row.ai_reply_status == "failed"
    assert "limit" in (row.ai_reply_error or "").lower()


@pytest.mark.asyncio
async def test_human_dm_send_refuses_past_the_cap(db):
    from app.modules.channels.models import Channel
    from app.modules.channels.x.send import dispatch_x

    await _tenant(db, x_limits_override={"dm_create": 0})
    channel = Channel(
        id="x-meter-ch2", user_id=TENANT, platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    db.add(channel)
    await db.commit()

    _provider_id, error = await dispatch_x(db, channel, "222", "hello")
    assert "limit" in (error or "").lower()


@pytest.mark.asyncio
async def test_publish_job_reserves_post_create_and_refuses_at_cap(db, monkeypatch):
    from app.modules.jobs.handlers import post_publish
    from app.modules.channels.x import service as x_service

    await _tenant(db, x_limits_override={"post_create": 0})
    channel = SimpleNamespace(
        id="ch-x", user_id=TENANT, platform="x", platform_user_id="999",
        listing_key="999", metadata_json="{}", access_token="enc",
        refresh_token="enc", token_expires_at=None, status="active",
    )

    async def fake_resolve(db_, tenant_id, platform, external_asset_id):
        return channel

    sent = {}

    class FakeAdapter:
        async def publish_post(self, **kwargs):
            sent.update(kwargs)
            return {"id": "post-1"}

    async def fake_token(db_, ch):
        return "at"

    async def fake_complete(db_, job, result):
        sent["result"] = result

    monkeypatch.setattr(post_publish, "_resolve_channel", fake_resolve)
    monkeypatch.setattr(post_publish, "_provider_for", lambda platform: FakeAdapter())
    monkeypatch.setattr(post_publish, "decrypt_token", lambda value: "plain")
    monkeypatch.setattr(post_publish, "complete_job", fake_complete)
    monkeypatch.setattr(x_service, "fresh_access_token", fake_token)

    job = SimpleNamespace(
        id="job-x", tenant_id=TENANT, ui_visible=False,
        payload={
            "platform": "x", "external_asset_id": "999", "method": "post",
            "caption": "Hello X", "description": "", "media_url": None,
            "media_type": None, "scheduled_at": None, "delete_at": None,
        },
    )
    with pytest.raises(ValueError, match="limit"):
        await post_publish.handle_post_publish(job, db)
    assert "result" not in sent


# ── same-day dedup metering (X bills once per resource per UTC day) ───────


@pytest.mark.asyncio
async def test_second_same_day_syncs_fetch_fresh_but_count_once(db, monkeypatch):
    from app.modules.channels.models import Channel
    from app.modules.channels.x import analytics
    from app.modules.jobs.models import Job, JobStatus

    calls = {"me": 0, "tweets": 0}

    class _Client:
        def __init__(self, token):
            pass

        async def get_me(self):
            calls["me"] += 1
            return {"id": "111", "public_metrics": {"followers_count": 7}}

        async def get(self, path, params=None):
            calls["tweets"] += 1
            return {"data": [{"id": "9001", "public_metrics": {"like_count": calls["tweets"]}}]}

    async def _token(db_, channel):
        return "at"

    monkeypatch.setattr(analytics, "XClient", _Client)
    monkeypatch.setattr(analytics, "fresh_access_token", _token)

    await _tenant(db)
    channel = Channel(
        id="x-dedup-ch", user_id=TENANT, platform="x", platform_user_id="111",
        listing_key="111", status="active", metadata_json="{}",
    )
    db.add(channel)
    db.add(Job(
        id="job-dedup", tenant_id=TENANT, job_type="post.publish", lane="publishing",
        lane_key=f"{TENANT}:x:111:post", status=JobStatus.succeeded,
        payload={"platform": "x"}, result={"id": "9001"},
    ))
    await db.commit()

    assert await analytics.sync_followers(db, channel) == 7
    assert await analytics.sync_followers(db, channel) == 7
    first = await analytics.sync_post_metrics(db, TENANT, channel)
    second = await analytics.sync_post_metrics(db, TENANT, channel)
    assert first["synced"] == second["synced"] == 1
    assert calls["me"] == 2 and calls["tweets"] == 2  # both passes really fetched

    job = await db.get(Job, "job-dedup")
    assert job.result["metrics"] == {"like_count": 2}  # freshest data won

    summary = await budget.usage_summary(db, TENANT)
    assert _action(summary, "user_read")["used"] == 1   # counted once per day
    assert _action(summary, "post_read")["used"] == 1   # one Post, counted once


@pytest.mark.asyncio
async def test_two_accounts_count_as_two_resources_but_share_the_month_cap(db):
    """X dedups per RESOURCE: two X accounts are two billable profile reads."""
    await _tenant(db, x_limits_override={"user_read": 3})

    await budget.record(db, TENANT, "user_read", units=1, resource_id="account-a")
    assert await budget.counted_today(db, TENANT, "user_read", resource_id="account-a")
    assert not await budget.counted_today(db, TENANT, "user_read", resource_id="account-b")

    await budget.record(db, TENANT, "user_read", units=1, resource_id="account-b")
    summary = await budget.usage_summary(db, TENANT)
    # Both accounts spent from the one month cap…
    assert _action(summary, "user_read")["used"] == 2
    # …and a third reservation still fits, a fourth does not.
    assert (await budget.reserve(db, TENANT, "user_read")).allowed
    assert not (await budget.reserve(db, TENANT, "user_read")).allowed


@pytest.mark.asyncio
async def test_profile_update_event_updates_snapshot_without_a_fetch(db):
    import json

    from app.modules.channels.models import Channel, XWebhookEvent
    from app.modules.channels.x.events_worker import process_envelope

    await _tenant(db)
    channel = Channel(
        id="x-prof-ch", user_id=TENANT, platform="x", platform_user_id="111",
        listing_key="111", status="active",
        avatar_url="https://example.com/old.jpg",
        metadata_json=json.dumps({"x_profile": {"username": "acme", "description": "old bio"}}),
    )
    db.add(channel)
    db.add(XWebhookEvent(
        event_uuid="evt-prof-1",
        event_type="profile.update.profile_picture",
        payload={
            "event_type": "profile.update.profile_picture",
            "filter": {"user_id": "111"},
            "payload": {"before": "https://example.com/old.jpg", "after": "https://example.com/new.jpg"},
        },
    ))
    await db.commit()

    await process_envelope(db, {"payload": {"event_uuid": "evt-prof-1"}})

    await db.refresh(channel)
    assert channel.avatar_url == "https://example.com/new.jpg"
    profile = json.loads(channel.metadata_json)["x_profile"]
    assert profile["profile_image_url"] == "https://example.com/new.jpg"
    assert profile["description"] == "old bio"  # untouched fields preserved

    summary = await budget.usage_summary(db, TENANT)
    assert _action(summary, "profile_update_received")["used"] == 1


def test_analytics_worker_runs_hourly():
    # Hourly is free after the day's first pass (X dedups per UTC day), so
    # freshness costs nothing beyond the daily charge.
    from app.modules.channels.x import analytics_worker

    assert analytics_worker.INTERVAL_SECONDS == 3600


# ── visibility endpoints ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_status_carries_follower_history_and_connected_since(client, db, user_id):
    from datetime import date, timedelta

    from app.modules.analytics.models import ChannelDailyMetric
    from app.modules.channels.models import Channel

    channel = Channel(
        id="x-status-ch", user_id=user_id, platform="x", platform_user_id="111",
        listing_key="111", status="active", metadata_json="{}",
    )
    db.add(channel)
    today = date.today()
    db.add_all([
        ChannelDailyMetric(
            id="fh-1", channel_id=channel.id, user_id=user_id,
            date=today - timedelta(days=1), followers_count=10,
        ),
        ChannelDailyMetric(
            id="fh-2", channel_id=channel.id, user_id=user_id,
            date=today, followers_count=15,
        ),
    ])
    await db.commit()

    res = client.get("/api/v1/channels/x/status")
    assert res.status_code == 200, res.text
    account = res.json()["accounts"][0]
    assert account["created_at"]
    assert [p["followers"] for p in account["follower_history"]] == [10, 15]


@pytest.mark.asyncio
async def test_usage_summary_includes_daily_cost_series(db):
    await _tenant(db)
    today = date.today()
    db.add_all([
        XUsageDaily(tenant_id=TENANT, day=today - timedelta(days=1), action="dm_create",
                    units=2, cost_micro_usd=30_000),
        XUsageDaily(tenant_id=TENANT, day=today, action="dm_create",
                    units=1, cost_micro_usd=15_000),
        XUsageDaily(tenant_id=TENANT, day=today, action="post_create",
                    units=1, cost_micro_usd=15_000),
    ])
    await db.commit()

    summary = await budget.usage_summary(db, TENANT)
    assert summary["daily"] == [
        {"date": (today - timedelta(days=1)).isoformat(), "units": 2, "cost_usd": 0.03},
        {"date": today.isoformat(), "units": 2, "cost_usd": 0.03},
    ]


@pytest.mark.asyncio
async def test_post_analytics_endpoint_lists_own_x_posts_with_totals(client, db, user_id):
    from app.modules.jobs.models import Job, JobStatus

    db.add_all([
        Job(
            id="job-x1", tenant_id=user_id, job_type="post.publish", lane="publishing",
            lane_key="k1", status=JobStatus.succeeded,
            payload={"platform": "x", "caption": "Hello world"},
            result={"id": "9001", "metrics": {
                "impression_count": 1200, "like_count": 30,
                "reply_count": 4, "retweet_count": 5, "bookmark_count": 2,
            }},
        ),
        Job(
            id="job-fb", tenant_id=user_id, job_type="post.publish", lane="publishing",
            lane_key="k2", status=JobStatus.succeeded,
            payload={"platform": "facebook", "caption": "not x"},
            result={"id": "fb1"},
        ),
        Job(
            id="job-other", tenant_id="someone-else", job_type="post.publish",
            lane="publishing", lane_key="k3", status=JobStatus.succeeded,
            payload={"platform": "x", "caption": "not mine"},
            result={"id": "9002", "metrics": {"impression_count": 99999}},
        ),
    ])
    await db.commit()

    res = client.get("/api/v1/channels/x/posts")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["totals"] == {
        "posts": 1, "impressions": 1200, "likes": 30,
        "replies": 4, "reposts": 5, "bookmarks": 2,
    }
    assert body["posts"][0]["post_id"] == "9001"
    assert body["posts"][0]["text"] == "Hello world"
    assert body["posts"][0]["url"] == "https://x.com/i/status/9001"


@pytest.mark.asyncio
async def test_tenant_usage_endpoint_shows_own_numbers(client, db):
    res = client.get("/api/v1/channels/x/usage")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["month"]
    dm = _action(body, "dm_create")
    assert dm["used"] == 0 and dm["limit"] == 50  # code default for free-trial


@pytest.mark.asyncio
async def test_admin_can_raise_a_tenant_limit_and_grant_bonus(client, db, admin_headers, admin_db):
    await _tenant(db)

    got = client.get(f"/api/v1/admin/tenants/{TENANT}/x-usage", headers=admin_headers)
    assert got.status_code == 200, got.text
    assert _action(got.json(), "dm_create")["limit"] == 50

    put = client.put(
        f"/api/v1/admin/tenants/{TENANT}/x-usage/limits",
        headers=admin_headers,
        json={"limits": {"dm_create": 70}, "bonuses": {"dm_create": 20}},
    )
    assert put.status_code == 200, put.text
    dm = _action(put.json(), "dm_create")
    assert dm["limit"] == 90 and dm["has_override"] is True and dm["bonus"] == 20

    # Clearing the override returns to plan/default + the surviving bonus.
    cleared = client.put(
        f"/api/v1/admin/tenants/{TENANT}/x-usage/limits",
        headers=admin_headers,
        json={"clear_limits": ["dm_create"]},
    )
    dm = _action(cleared.json(), "dm_create")
    assert dm["limit"] == 70 and dm["has_override"] is False

    # A bonus is removed by sending 0 (the UI sends 0 when its field is cleared).
    removed = client.put(
        f"/api/v1/admin/tenants/{TENANT}/x-usage/limits",
        headers=admin_headers,
        json={"bonuses": {"dm_create": 0}},
    )
    dm = _action(removed.json(), "dm_create")
    assert dm["limit"] == 50 and dm["bonus"] == 0

    bad = client.put(
        f"/api/v1/admin/tenants/{TENANT}/x-usage/limits",
        headers=admin_headers,
        json={"limits": {"nope": 5}},
    )
    assert bad.status_code == 422

    missing = client.get("/api/v1/admin/tenants/no-such-tenant/x-usage", headers=admin_headers)
    assert missing.status_code == 404

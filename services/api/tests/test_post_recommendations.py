"""Recommendations: real signals in, validated grounded ideas out, tenant scoped."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.modules.analytics.models import ChannelDailyMetric, ReviewInsight
from app.modules.channels.models import BusinessService, Channel, ChannelMessage
from app.modules.posts import recommendations as engine
from app.modules.posts.models import PostRecommendation

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)


async def _seed(db, user_id):
    channel = Channel(
        id="rec-ch", user_id=user_id, platform="google_reviews",
        platform_user_id="acc", listing_key="rec-ch", status="active",
        display_name="Jubail Branch",
    )
    db.add(channel)
    db.add_all([
        ReviewInsight(
            id="ri-r1", user_id=user_id, channel_id=channel.id, review_id="r1",
            rating=5, sentiment="positive",
            topics=[{"name": "coffee", "sentiment": "positive"}],
            created_at=NOW,
        ),
        ReviewInsight(
            id="ri-r2", user_id=user_id, channel_id=channel.id, review_id="r2",
            rating=2, sentiment="negative",
            topics=[{"name": "waiting time", "sentiment": "negative"}],
            created_at=NOW,
        ),
        BusinessService(id="svc-1", channel_id=channel.id, name="Cold brew"),
        BusinessService(id="svc-2", channel_id=channel.id, name="Brunch"),
        ChannelDailyMetric(
            id="cdm-r1", user_id=user_id, channel_id=channel.id,
            date=date.today() - timedelta(days=10), followers_count=100,
        ),
        ChannelDailyMetric(
            id="cdm-r2", user_id=user_id, channel_id=channel.id,
            date=date.today(), followers_count=130,
        ),
    ])
    for i in range(4):
        db.add(ChannelMessage(
            id=f"msg-{i}", channel_id=channel.id, platform_message_id=f"pm-{i}",
            direction="inbound", content="hi", content_type="text",
            contact_phone="enc", contact_phone_hash="h",
            created_at=NOW.replace(hour=19),
        ))
    await db.commit()
    return channel


async def test_signals_are_gathered_from_stored_data(db, user_id):
    await _seed(db, user_id)

    signals = await engine.gather_signals(db, user_id)

    themes = {(t["topic"], t["sentiment"]) for t in signals["themes"]}
    assert ("coffee", "positive") in themes
    assert ("waiting time", "negative") in themes
    assert set(signals["services"]) == {"Cold brew", "Brunch"}
    assert signals["locations"] == ["Jubail Branch"]
    assert signals["peak_hours"][0] == "19:00"
    assert signals["follower_growth_30d"] == 30


async def test_generate_validates_dedupes_and_keeps_signals(db, user_id, monkeypatch):
    await _seed(db, user_id)
    from app.modules.llm import gateway

    ideas = [
        {"title": "Coffee o'clock", "description": "Our cold brew is ready all day.",
         "hashtags": ["#coffee", "coffee", "ColdBrew"], "keywords": ["cold brew"],
         "rationale": "Reviews praise the coffee", "best_time": "19:00", "score": 0.9},
        {"title": "Coffee o'clock", "description": "A duplicate title is dropped.",
         "hashtags": [], "keywords": [], "score": 0.5},
        {"title": "", "description": "no title -> dropped", "score": 1},
        {"title": "Beat the queue", "description": "Order ahead on busy evenings.",
         "hashtags": ["waiting"], "keywords": ["order ahead"], "score": 0.7},
    ]

    async def _model(db_):
        return "fake:model"

    async def _complete(**kwargs):
        assert "Business signals" in kwargs["messages"][0].content
        return SimpleNamespace(content="```json\n" + json.dumps(ideas) + "\n```")

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    first = await engine.generate(db, user_id)

    assert [r.title for r in first] == ["Coffee o'clock", "Beat the queue"]
    assert first[0].hashtags == ["coffee", "ColdBrew"]  # deduped, no '#'
    assert first[0].signals["themes"]  # the grounding travels with the idea
    # The output language follows the tenant setting and is recorded.
    assert first[0].signals["language"] == "English"

    # Regenerating the same ideas never stacks them twice.
    again = await engine.generate(db, user_id)
    assert again == []
    rows = (await db.execute(PostRecommendation.__table__.select())).all()
    assert len(rows) == 2


async def test_the_api_is_tenant_scoped(client, db, user_id, other_user_id):
    db.add(PostRecommendation(
        id="rec-own", tenant_id=user_id, dedupe_key="a", title="Own", description="d",
    ))
    db.add(PostRecommendation(
        id="rec-other", tenant_id=other_user_id, dedupe_key="b", title="Other", description="d",
    ))
    await db.commit()

    listed = client.get("/api/v1/recommendations")
    assert listed.status_code == 200, listed.text
    assert [r["id"] for r in listed.json()] == ["rec-own"]

    assert client.post("/api/v1/recommendations/rec-other/dismiss").status_code == 404
    dismissed = client.post("/api/v1/recommendations/rec-own/dismiss")
    assert dismissed.status_code == 200
    assert dismissed.json()["status"] == "dismissed"

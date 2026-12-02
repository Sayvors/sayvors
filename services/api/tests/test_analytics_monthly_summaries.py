"""Monthly review summaries store metadata and topic/problem rollups."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.modules.analytics.models import ReviewInsight, ReviewMonthlySummary
from app.modules.analytics.monthly_summaries import refresh_channel_month


async def test_refresh_channel_month_stores_sentiment_topics_and_problems(
    db, channel_id, user_id
):
    from app.modules.channels.models import Channel

    channel = (
        await db.execute(select(Channel).where(Channel.id == channel_id))
    ).scalar_one()
    now = datetime.now(timezone.utc)
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    db.add_all([
        ReviewInsight(
            id="monthly-1", user_id=user_id, channel_id=channel_id,
            review_id="m1", rating=5, review_text="Great service",
            sentiment="positive", replied=True,
            topics=[{"name": "service", "sentiment": "positive"}],
            problems=[],
            review_updated_at=month_start + timedelta(hours=1),
        ),
        ReviewInsight(
            id="monthly-2", user_id=user_id, channel_id=channel_id,
            review_id="m2", rating=1, review_text="Slow service",
            sentiment="negative", replied=False,
            topics=[{"name": "service", "sentiment": "negative"}],
            problems=[{"name": "slow service", "severity": "high"}],
            review_updated_at=month_start + timedelta(hours=2),
        ),
        # Outside the selected month.
        ReviewInsight(
            id="monthly-old", user_id=user_id, channel_id=channel_id,
            review_id="m3", rating=5, review_text="Old",
            sentiment="positive", replied=True,
            topics=[{"name": "service", "sentiment": "positive"}],
            problems=[],
            review_updated_at=month_start - timedelta(days=400),
        ),
    ])
    await db.commit()

    summary = await refresh_channel_month(db, channel, month_start.date())
    await db.commit()

    assert summary.review_count == 2
    assert summary.avg_rating == 3.0
    assert summary.positive_count == 1
    assert summary.neutral_count == 0
    assert summary.negative_count == 1
    assert summary.replied_count == 1
    assert summary.response_rate == 0.5
    assert summary.topic_summary == [{
        "name": "service",
        "mentions": 2,
        "positive": 1,
        "neutral": 0,
        "negative": 1,
    }]
    assert summary.problem_summary == [{
        "name": "slow service",
        "mentions": 1,
        "positive": 0,
        "neutral": 0,
        "negative": 1,
    }]
    assert summary.first_review_at is not None
    assert summary.last_review_at is not None


async def test_refresh_channel_month_is_idempotent(db, channel_id, user_id):
    from app.modules.channels.models import Channel

    channel = (
        await db.execute(select(Channel).where(Channel.id == channel_id))
    ).scalar_one()
    now = datetime.now(timezone.utc)
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    db.add(
        ReviewInsight(
            id="monthly-repeat", user_id=user_id, channel_id=channel_id,
            review_id="repeat", rating=4, review_text="Good",
            sentiment="positive", replied=False,
            topics=[], problems=[],
            review_updated_at=month_start + timedelta(hours=1),
        )
    )
    await db.commit()

    first = await refresh_channel_month(db, channel, month_start.date())
    await db.commit()
    first_id = first.id
    second = await refresh_channel_month(db, channel, month_start.date())
    await db.commit()

    assert second.id == first_id
    rows = (
        await db.execute(
            select(ReviewMonthlySummary).where(
                ReviewMonthlySummary.channel_id == channel_id
            )
        )
    ).scalars().all()
    assert len(rows) == 1

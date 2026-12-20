"""Monthly rating movement endpoint for the Needs-attention analysis."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.analytics.models import ReviewInsight
from app.modules.analytics.movement import get_rating_movement

pytestmark = pytest.mark.asyncio


def _shift(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _review(
    user_id: str,
    channel_id: str,
    rating: int,
    year: int,
    month: int,
    idx: int,
    *,
    removed: bool = False,
) -> ReviewInsight:
    when = datetime(year, month, 10, tzinfo=timezone.utc)
    return ReviewInsight(
        id=f"mv-{uuid.uuid4().hex[:8]}",
        user_id=user_id,
        channel_id=channel_id,
        review_id=f"review-{idx}",
        rating=rating,
        review_text="ok",
        reviewer_name=f"Guest {idx}",
        sentiment="positive" if rating >= 4 else "negative",
        sentiment_score=0.5,
        topics=[],
        products=[],
        problems=[],
        enrichment_status="done",
        replied=False,
        skipped=False,
        review_updated_at=when,
        removed_at=when if removed else None,
    )


async def test_monthly_rating_movement_bars_and_endpoint(db, user_id, client):
    now = datetime.now(timezone.utc)
    y, m = now.year, now.month
    prev3 = _shift(y, m, -3)
    prev2 = _shift(y, m, -2)
    prev1 = _shift(y, m, -1)
    rows = [
        _review(user_id, "ch-move", 4, *prev3, 1),
        _review(user_id, "ch-move", 4, *prev2, 2),
        _review(user_id, "ch-move", 4, *prev2, 3),
        _review(user_id, "ch-move", 5, *prev1, 4),
        _review(user_id, "ch-move", 4, *prev1, 5),
        _review(user_id, "ch-move", 4, y, m, 6),
        _review(user_id, "ch-move", 4, y, m, 7),
        _review(user_id, "ch-move", 1, y, m, 8, removed=True),
    ]
    db.add_all(rows)
    await db.commit()

    out = await get_rating_movement(db, user_id, months=3)
    months = out["months"]
    assert len(months) == 3
    assert months[-1]["is_current"] is True
    assert months[-3]["month"] == f"{prev2[0]:04d}-{prev2[1]:02d}"
    assert months[-2]["month"] == f"{prev1[0]:04d}-{prev1[1]:02d}"
    assert months[-1]["month"] == f"{y:04d}-{m:02d}"
    assert months[-3]["avg_rating"] == 4.0
    assert months[-3]["delta"] == 0.0
    assert months[-3]["direction"] == "flat"
    assert months[-2]["avg_rating"] == 4.5
    assert months[-2]["delta"] == 0.5
    assert months[-2]["direction"] == "up"
    assert months[-2]["reviews"] == 2
    # Removed 1-star review is excluded; current month is 4.0 -> delta -0.5.
    assert months[-1]["avg_rating"] == 4.0
    assert months[-1]["delta"] == -0.5
    assert months[-1]["direction"] == "down"
    assert months[-1]["reviews"] == 2

    res = client.get("/api/v1/analytics/rating-movement?months=3")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["window_months"] == 3
    assert len(body["months"]) == 3
    assert body["months"][-1]["direction"] == "down"

    filtered = await get_rating_movement(
        db, user_id, channel_id="ch-other", months=3
    )
    assert all(item["reviews"] == 0 and item["delta"] is None for item in filtered["months"])


async def test_rating_movement_is_persisted_and_reused_until_ttl(db, user_id, monkeypatch):
    from app.config import settings
    from app.modules.analytics.models import (
        RatingMonthlyRollup,
        RatingRollupStamp,
    )

    now = datetime.now(timezone.utc)
    db.add(_review(user_id, "ch-cache", 5, now.year, now.month, 1))
    await db.commit()

    first = await get_rating_movement(db, user_id, channel_id="ch-cache", months=3)
    assert first["cached"] is False
    assert first["months"][-1]["avg_rating"] == 5.0
    stamps = (
        await db.execute(
            select(RatingRollupStamp).where(
                RatingRollupStamp.tenant_id == user_id,
                RatingRollupStamp.scope_channel_id == "ch-cache",
            )
        )
    ).scalars().all()
    assert len(stamps) == 1
    rows = (
        await db.execute(
            select(RatingMonthlyRollup).where(
                RatingMonthlyRollup.tenant_id == user_id,
                RatingMonthlyRollup.scope_channel_id == "ch-cache",
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].avg_rating == 5.0

    # Remove source rows: within TTL the chart is served from saved rollup.
    from sqlalchemy import delete

    await db.execute(
        delete(ReviewInsight).where(ReviewInsight.channel_id == "ch-cache")
    )
    await db.commit()
    cached = await get_rating_movement(db, user_id, channel_id="ch-cache", months=3)
    assert cached["cached"] is True
    assert cached["months"][-1]["avg_rating"] == 5.0

    # With TTL disabled the source is re-read and the stale rollup refreshed.
    monkeypatch.setattr(settings, "ANALYTICS_ROLLUP_TTL_SECONDS", 0)
    refreshed = await get_rating_movement(
        db, user_id, channel_id="ch-cache", months=3
    )
    assert refreshed["cached"] is False
    assert refreshed["months"][-1]["avg_rating"] is None
    assert refreshed["months"][-1]["reviews"] == 0

    # Each tenant's cache scope is isolated.
    other = await get_rating_movement(
        db, user_id, channel_id="ch-other", months=3
    )
    assert other["cached"] is False
    assert other["months"][-1]["avg_rating"] is None


async def test_rating_movement_without_prior_month_has_no_delta(db, user_id):
    now = datetime.now(timezone.utc)
    db.add(_review(user_id, "ch-new", 5, now.year, now.month, 1))
    await db.commit()
    out = await get_rating_movement(db, user_id, months=1)
    assert len(out["months"]) == 1
    assert out["months"][0]["avg_rating"] == 5.0
    assert out["months"][0]["reviews"] == 1
    assert out["months"][0]["delta"] is None
    assert out["months"][0]["direction"] == "none"

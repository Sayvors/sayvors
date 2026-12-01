"""Google review topics are recounted inside the admin window."""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.benchmark import topics


def test_recount_uses_only_reviews_containing_google_topic():
    google_topics = [
        {"id": "burger", "keyword": "Beef Burger", "total": 999},
        {"id": "staff", "keyword": "friendly staff", "total": 888},
    ]
    reviews = [
        {"text": "The beef burger was excellent", "rating": 5},
        {"text": "Staff was friendly", "rating": 4},
        {"text": "The beef burger was cold and staff was rude", "rating": 1},
    ]

    result = topics._recount(google_topics, reviews)

    assert [item["keyword"] for item in result] == ["Beef Burger", "friendly staff"]
    assert result[0] == {
        "id": "burger",
        "keyword": "Beef Burger",
        "total": 2,
        "positive": 1,
        "neutral": 0,
        "negative": 1,
    }
    assert result[1]["total"] == 1


def test_recount_ignores_lifetime_counts_and_arabic_inflection_noise():
    google_topics = [{"id": "shawarma", "keyword": "الشاورما", "total": 5000}]
    reviews = [{"text": "شاورما لذيذة", "rating": 5}]

    result = topics._recount(google_topics, reviews)

    assert result == [{
        "id": "shawarma",
        "keyword": "الشاورما",
        "total": 1,
        "positive": 1,
        "neutral": 0,
        "negative": 0,
    }]


async def test_fetch_subject_topics_saved_uses_cached_window_reviews(db, monkeypatch):
    from app.modules.benchmark import service

    saved = await service.save_place(
        db,
        "11111111-1111-1111-1111-111111111111",
        place_id="topic-place",
        label="Topic Place",
        review_count=2,
    )
    now = datetime.now(timezone.utc)
    saved.maps_url = "https://www.google.com/maps/place/X/data=!4m6!3m5!1s0x1:0x2"
    saved.review_topics = [{
        "id": "service",
        "keyword": "Good service",
        "total": 500,
        "positive": 400,
        "neutral": 50,
        "negative": 50,
    }]
    saved.reviews = [
        {
            "review_id": "new",
            "text": "Good service today",
            "rating": 5,
            "publish_time": now.isoformat(),
        },
        {
            "review_id": "old",
            "text": "Good service last year",
            "rating": 1,
            "publish_time": (now - timedelta(days=365)).isoformat(),
        },
    ]
    await db.commit()

    async def fail_fetch(*args, **kwargs):
        raise AssertionError("topic list should come from the saved place")

    monkeypatch.setattr(topics, "_cached_topic_names", fail_fetch)

    result = await topics.fetch_subject_topics(
        db,
        "11111111-1111-1111-1111-111111111111",
        ["saved:topic-place"],
    )

    assert result["window_days"] == 90
    assert result["subjects"][0]["status"] == "ready"
    assert result["subjects"][0]["sample_size"] == 1
    assert result["subjects"][0]["topics"] == [{
        "id": "service",
        "keyword": "Good service",
        "total": 1,
        "positive": 1,
        "neutral": 0,
        "negative": 0,
    }]

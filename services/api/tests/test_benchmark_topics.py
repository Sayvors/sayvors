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
        {"text": "The beef burger was cold", "rating": 1},
        {"text": "The fries were cold", "rating": 1},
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


async def test_cached_empty_topic_list_is_ignored(monkeypatch):
    """An empty cached list from a transient Google failure must be refetched."""
    writes: list[str] = []

    async def fake_get(key):
        return "[]"

    async def fake_set(key, value, ttl=None):
        writes.append(value)

    async def fake_place(feature_id):
        return {
            "review_topics": [
                {"id": "1", "keyword": "Burger", "total": 12},
            ]
        }

    monkeypatch.setattr(topics, "cache_get", fake_get)
    monkeypatch.setattr(topics, "cache_set", fake_set)
    monkeypatch.setattr(topics.placedetail, "get_place", fake_place)

    result = await topics._cached_topic_names("0x1:0x2")

    assert [item["keyword"] for item in result] == ["Burger"]
    assert len(writes) == 1


async def test_topic_fetch_retries_when_google_omits_topics(monkeypatch):
    """A valid place payload without the topic block is retried."""
    calls = {"n": 0}

    async def fake_get(key):
        return None

    async def fake_set(key, value, ttl=None):
        pass

    async def fake_place(feature_id):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"review_topics": []}
        return {
            "review_topics": [
                {"id": "1", "keyword": "Burger", "total": 12},
            ]
        }

    async def fake_sleep(_):
        pass

    monkeypatch.setattr(topics, "cache_get", fake_get)
    monkeypatch.setattr(topics, "cache_set", fake_set)
    monkeypatch.setattr(topics.placedetail, "get_place", fake_place)
    monkeypatch.setattr(topics.asyncio, "sleep", fake_sleep)

    result = await topics._cached_topic_names("0x1:0x2")

    assert calls["n"] == 2
    assert [item["keyword"] for item in result] == ["Burger"]


async def test_empty_topic_fetch_is_not_cached(monkeypatch):
    """Google returning no topics must not poison the cache for 24 hours."""
    writes: list[str] = []

    async def fake_get(key):
        return None

    async def fake_set(key, value, ttl=None):
        writes.append(value)

    async def fake_place(feature_id):
        return {"review_topics": []}

    monkeypatch.setattr(topics, "cache_get", fake_get)
    monkeypatch.setattr(topics, "cache_set", fake_set)
    monkeypatch.setattr(topics.placedetail, "get_place", fake_place)

    result = await topics._cached_topic_names("0x1:0x2")

    assert result == []
    assert writes == []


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

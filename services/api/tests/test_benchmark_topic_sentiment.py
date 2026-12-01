"""Topic sentiment worker: bilingual match, model classification, fallback."""
from datetime import datetime, timezone

import pytest

from app.modules.benchmark import limits, service, topic_sentiment, topics


class _FakeAgent:
    """Returns positive for text containing 'good', else negative."""

    def predict(self, state, questions):
        label = "positive" if "good" in str(state).lower() else "negative"
        return {"answers": {"sentiment": {"label": label}}}


def test_classify_batches_and_maps_labels(monkeypatch):
    monkeypatch.setattr(topic_sentiment, "_load_agent", lambda: _FakeAgent())
    out = topic_sentiment._recount_with_model(
        [{"id": "t1", "keyword": "service"}],
        [
            {"text": "good service", "rating": 5},
            {"text": "bad service", "rating": 1},
        ],
        _FakeAgent(),
    )
    assert out[0]["positive"] == 1
    assert out[0]["negative"] == 1
    assert out[0]["total"] == 2


def test_arabic_keyword_matches_arabic_review():
    # Google English keyword must still match the Arabic review via the
    # localized topic the worker stores, and rule match normalizes ال/ة.
    topics_list = [{"id": "s", "keyword": "شاورما"}]
    reviews = [{"text": "الشاورما لذيذة", "rating": 5}]
    out = topics._recount(topics_list, reviews)
    assert out and out[0]["total"] == 1


async def test_refresh_saved_uses_model_and_persists(db, monkeypatch):
    monkeypatch.setattr(topic_sentiment, "_load_agent", lambda: _FakeAgent())
    saved = await service.save_place(
        db,
        "11111111-1111-1111-1111-111111111111",
        place_id="topic-sent",
        label="Topic Sent",
        review_count=2,
    )
    now = datetime.now(timezone.utc)
    saved.review_topics = [{"id": "t1", "keyword": "service", "total": 0}]
    saved.reviews = [
        {"review_id": "a", "text": "good service", "rating": 5,
         "publish_time": now.isoformat()},
        {"review_id": "b", "text": "bad service", "rating": 1,
         "publish_time": now.isoformat()},
    ]
    await db.commit()

    result = await topic_sentiment.refresh_due_topic_sentiment(db, limit=10)

    assert result["refreshed"] >= 1
    await db.refresh(saved)
    counts = {t["keyword"]: t for t in saved.review_topics}
    assert counts["service"]["positive"] == 1
    assert counts["service"]["negative"] == 1


async def test_refresh_falls_back_when_model_unavailable(db, monkeypatch):
    def _boom():
        raise topic_sentiment.TopicSentimentUnavailable("no model")

    monkeypatch.setattr(topic_sentiment, "_load_agent", _boom)
    saved = await service.save_place(
        db,
        "11111111-1111-1111-1111-111111111111",
        place_id="topic-fb",
        label="Topic FB",
        review_count=1,
    )
    now = datetime.now(timezone.utc)
    saved.review_topics = [{"id": "t1", "keyword": "service", "total": 0}]
    saved.reviews = [
        {"review_id": "a", "text": "good service", "rating": 5,
         "publish_time": now.isoformat()},
    ]
    await db.commit()

    await topic_sentiment.refresh_due_topic_sentiment(db, limit=10)

    await db.refresh(saved)
    counts = {t["keyword"]: t for t in saved.review_topics}
    # Rating-based fallback: rating 5 -> positive.
    assert counts["service"]["positive"] == 1
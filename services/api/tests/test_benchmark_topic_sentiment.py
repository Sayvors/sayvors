"""Topic sentiment worker: bilingual match, model classification, fallback."""
from datetime import datetime, timezone

import pytest

from app.modules.benchmark import service, topic_sentiment, topics


def _fake_classify(_agent, texts):
    return ["positive" if "good" in str(t).lower() else "negative" for t in texts]


def test_classify_batches_and_maps_labels(monkeypatch):
    monkeypatch.setattr(topic_sentiment, "_classify", _fake_classify)
    out = topic_sentiment._recount_with_model(
        [{"id": "t1", "keyword": "service"}],
        [
            {"text": "good service", "rating": 5},
            {"text": "bad service", "rating": 1},
        ],
        object(),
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
    monkeypatch.setattr(topic_sentiment, "_load_agent", lambda: object())
    monkeypatch.setattr(topic_sentiment, "_classify", _fake_classify)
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


async def test_refresh_multi_place_batch_no_missing_greenlet(db, monkeypatch):
    """A rollback after one place must not expire the next row's attributes.

    The first place has nothing to classify (so the loop rolls back), the
    second must still be processed in the same pass. Before the per-place
    sessions this raised MissingGreenlet on the second row.
    """
    monkeypatch.setattr(topic_sentiment, "_load_agent", lambda: object())
    monkeypatch.setattr(topic_sentiment, "_classify", _fake_classify)
    now = datetime.now(timezone.utc)

    barren = await service.save_place(
        db,
        "11111111-1111-1111-1111-111111111111",
        place_id="topic-batch-barren",
        label="Barren",
        review_count=0,
    )
    barren.review_topics = []
    barren.reviews = []
    await db.commit()

    for idx in range(2):
        saved = await service.save_place(
            db,
            "11111111-1111-1111-1111-111111111111",
            place_id=f"topic-batch-{idx}",
            label=f"Batch {idx}",
            review_count=1,
        )
        saved.review_topics = [{"id": "t1", "keyword": "service", "total": 0}]
        saved.reviews = [
            {"review_id": f"a{idx}", "text": "good service", "rating": 5,
             "publish_time": now.isoformat()},
        ]
        await db.commit()

    result = await topic_sentiment.refresh_due_topic_sentiment(db, limit=10)
    assert result["places"] >= 3
    # The two valid places still completed after the barren one rolled back.
    assert result["refreshed"] >= 2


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

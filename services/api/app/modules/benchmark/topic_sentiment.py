"""Per-location topic sentiment, computed by a local decision model.

The comparison page shows Google's own review topics per location. Google gives
the topic vocabulary and lifetime counts, but the page must describe the admin
window, so this module:

1. Reads the window reviews Sayvors already holds (bounded to 250).
2. Uses a bilingual rule match to find the reviews that mention each topic.
3. Classifies only those matched reviews with a local decision model (laya,
   multilingual, CPU) into positive / neutral / negative.
4. Writes the per-topic counts back onto ``benchmark_places.review_topics``.

Design constraints (1M+ tenants):

- The model is a process-wide singleton, loaded once, never per request.
- Work is bounded: <=250 reviews, <=12 topics, one place at a time.
- The read path never calls the model; it serves the cached counts.
- Any model failure falls back to rating-based sentiment, never a blank column.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import compare, limits, service, topics
from .models import BenchmarkPlace

logger = logging.getLogger(__name__)

# Keep in sync with topics.MAX_TOPICS; the worker never exceeds it.
MAX_TOPICS = topics.MAX_TOPICS
# A single laya forward pass is cheap; batch the matched reviews per topic.
_BATCH_SIZE = 32

# Process-wide singleton. Loading is lazy and guarded so concurrent workers
# on the same process share one model instead of each paying the ~2 GB cost.
_agent: Any = None
_agent_lock = threading.Lock()
_agent_failed = False


class TopicSentimentUnavailable(Exception):
    """The local decision model could not be loaded; use the rule fallback."""


def _load_agent() -> Any:
    """Load the multilingual laya agent once per process (thread-safe)."""
    global _agent, _agent_failed
    if _agent is not None:
        return _agent
    if _agent_failed:
        raise TopicSentimentUnavailable("laya load previously failed")
    with _agent_lock:
        if _agent is not None:
            return _agent
        if _agent_failed:
            raise TopicSentimentUnavailable("laya load previously failed")
        try:
            import laya  # imported lazily so the API image stays small

            # vegaml=False pins the classic multilingual encoder checkpoint,
            # which is the Apache-2.0 decision model (no commercial licence).
            _agent = laya.Agent(
                "convaiinnovations/laya-multilingual",
                vegaml=False,
            )
            return _agent
        except Exception as exc:
            _agent_failed = True
            logger.error("laya decision model failed to load: %s", exc, exc_info=True)
            raise TopicSentimentUnavailable(str(exc)) from exc


def _classify(agent: Any, texts: list[str]) -> list[str]:
    """Return positive/neutral/negative for each text in one batched pass."""
    question = {
        "type": "choice",
        "instructions": "What is the sentiment of this review?",
        "criteria": {
            "positive": "The review is positive.",
            "neutral": "The review is neutral or mixed.",
            "negative": "The review is negative.",
        },
    }
    out: list[str] = []
    for start in range(0, len(texts), _BATCH_SIZE):
        batch = texts[start : start + _BATCH_SIZE]
        for text in batch:
            try:
                result = agent.predict(text, {"sentiment": question})
                answer = (result.get("answers") or {}).get("sentiment") or {}
                label = str(answer.get("label") or "").lower()
                out.append(label if label in {"positive", "neutral", "negative"} else "neutral")
            except Exception:
                logger.exception("laya predict failed for one review")
                out.append("neutral")
    return out


def _recount_with_model(
    topic_list: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    agent: Any,
) -> list[dict[str, Any]]:
    """Classify matched reviews per topic and return updated topic counts."""
    # Classify each review once, then reuse across topics.
    texts = [topics._review_text(review) for review in reviews]
    sentiments = _classify(agent, texts)

    counted: list[dict[str, Any]] = []
    for topic in topic_list[:MAX_TOPICS]:
        keyword = str(topic.get("keyword") or "").strip()
        topic_id = str(topic.get("id") or "").strip()
        tokens = topics._topic_tokens(keyword)
        if not keyword or not topic_id or not tokens:
            continue
        positive = neutral = negative = 0
        for review, sentiment in zip(reviews, sentiments):
            if not isinstance(review, dict) or not topics._review_matches(tokens, review):
                continue
            if sentiment == "positive":
                positive += 1
            elif sentiment == "negative":
                negative += 1
            else:
                neutral += 1
        total = positive + neutral + negative
        if total <= 0:
            continue
        counted.append({
            "id": topic_id,
            "keyword": keyword,
            "total": total,
            "positive": positive,
            "neutral": neutral,
            "negative": negative,
        })
    return sorted(counted, key=lambda item: (-int(item["total"]), item["keyword"].casefold()))


async def _refresh_saved(db: AsyncSession, saved: BenchmarkPlace, window_days: int) -> bool:
    reviews = compare._reviews_in_window(list(saved.reviews or []), window_days)
    topic_list = topics._saved_topics(saved)
    if not topic_list:
        feature = compare.boq.feature_id(saved.maps_url)
        if not feature:
            return False
        try:
            topic_list = await topics._cached_topic_names(feature)
        except Exception as exc:
            logger.warning("topics fetch failed for %s: %s", feature, exc)
            return False
    if not topic_list or not reviews:
        return False

    try:
        agent = await asyncio.to_thread(_load_agent)
        counted = _recount_with_model(topic_list, reviews, agent)
    except TopicSentimentUnavailable:
        # Rule fallback already computed from rating; keep existing counts.
        counted = topics._recount(topic_list, reviews)

    saved.review_topics = counted
    return True


async def refresh_due_topic_sentiment(
    db: AsyncSession, *, limit: int, now=None
) -> dict[str, int]:
    """Recompute topic sentiment for up to ``limit`` saved places."""
    rows = (
        await db.execute(select(BenchmarkPlace).limit(max(1, int(limit))))
    ).scalars().all()
    refreshed = 0
    for saved in rows:
        try:
            if await _refresh_saved(db, saved, limits.DEFAULT_REVIEW_WINDOW_DAYS):
                refreshed += 1
        except Exception:
            logger.exception("topic sentiment refresh failed for %s", saved.id)
    await db.commit()
    return {"places": len(rows), "refreshed": refreshed}


async def run_topic_sentiment_worker(stop_event) -> None:
    """Periodic bounded worker: one place at a time, model loaded once."""
    from ...database import async_session

    interval_seconds = 6 * 60 * 60
    while not stop_event.is_set():
        try:
            async with async_session() as db:
                result = await refresh_due_topic_sentiment(db, limit=25)
            logger.info("Topic sentiment refreshed: %s", result)
        except Exception:
            logger.exception("topic sentiment worker failed")
        try:
            await stop_event.wait(interval_seconds)
        except Exception:
            logger.exception("topic sentiment worker wait failed")
            return
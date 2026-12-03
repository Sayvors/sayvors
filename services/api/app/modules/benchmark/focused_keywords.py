"""Tenant-owned focused keyword radar over Google review topics.

A tenant picks Google topic chips they care about (``parking``, ``service``,
``shawarma`` …). This module aggregates the per-location, window-recounted
``review_topics`` into one positive/neutral/negative split per keyword.

Scope for v1 is deliberately narrow: only the Google topics the scraper already
stored. No review text is classified here, no provider is called on read, and
the read path never runs the sentiment model. When custom review
classification lands, only the matcher in this module grows a review-text
branch; the table, API shape and UI stay the same.

Counts are derived, never stored, so removing a location or re-syncing it can
never leave a stale rollup behind. A short Redis cache absorbs dashboard
polling; a version counter lets a sync or a keyword edit invalidate it
immediately.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..analytics.models import ReviewInsight
from ..channels.models import Channel
from ..redis.service import cache_get, cache_set
from . import compare, limits, service, topics
from .models import BenchmarkPlace, FocusedKeyword

logger = logging.getLogger(__name__)

MAX_FOCUSED_KEYWORDS = 10
KEYWORD_MIN_LENGTH = 2
KEYWORD_MAX_LENGTH = 120
INSIGHTS_CACHE_TTL_SECONDS = 300
AVAILABLE_CACHE_TTL_SECONDS = 300
_VERSION_TTL_SECONDS = 7 * 24 * 60 * 60
_VERSION_KEY = "bm:focused:ver:{tenant}"


class FocusedKeywordError(Exception):
    """Validation failure the router maps to HTTP 422."""


def _normalize_key(value: str) -> str:
    """Fold case and Arabic variants so ``Parking`` == ``parking``."""
    return topics._normalize(value)[:KEYWORD_MAX_LENGTH]


def _serialize(row: FocusedKeyword) -> dict:
    return {
        "id": row.id,
        "keyword": row.keyword,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_keywords(db: AsyncSession, tenant_id: str) -> list[dict]:
    rows = (
        await db.execute(
            select(FocusedKeyword)
            .where(FocusedKeyword.tenant_id == tenant_id)
            .order_by(FocusedKeyword.created_at.asc())
        )
    ).scalars().all()
    return [_serialize(row) for row in rows]


async def add_keyword(db: AsyncSession, tenant_id: str, keyword: str) -> dict:
    raw = str(keyword or "").strip()
    if len(raw) < KEYWORD_MIN_LENGTH:
        raise FocusedKeywordError("A topic needs at least two characters.")
    raw = raw[:KEYWORD_MAX_LENGTH]
    key = _normalize_key(raw)
    if len(key) < KEYWORD_MIN_LENGTH:
        raise FocusedKeywordError("A topic needs at least two characters.")

    existing = (
        await db.execute(
            select(FocusedKeyword.id, FocusedKeyword.keyword).where(
                FocusedKeyword.tenant_id == tenant_id
            )
        )
    ).all()
    if len(existing) >= MAX_FOCUSED_KEYWORDS:
        raise FocusedKeywordError(
            f"Your radar holds {MAX_FOCUSED_KEYWORDS} topics. Remove one first."
        )
    if any(_normalize_key(row.keyword) == key for row in existing):
        raise FocusedKeywordError("That topic is already on your radar.")

    row = FocusedKeyword(tenant_id=tenant_id, keyword=raw, keyword_key=key)
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise FocusedKeywordError("That topic is already on your radar.")
    await db.refresh(row)
    await bump_version(tenant_id)
    return _serialize(row)


async def remove_keyword(db: AsyncSession, tenant_id: str, keyword_id: str) -> bool:
    row = (
        await db.execute(
            select(FocusedKeyword).where(
                FocusedKeyword.id == keyword_id,
                FocusedKeyword.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    await bump_version(tenant_id)
    return True


def _version_key(tenant_id: str) -> str:
    return _VERSION_KEY.format(tenant=tenant_id)


async def _cache_version(tenant_id: str) -> str:
    try:
        return (await cache_get(_version_key(tenant_id))) or "0"
    except Exception:
        return "0"


async def bump_version(tenant_id: str) -> None:
    """Invalidate the tenant's cached radar after a write.

    Failure is non-fatal: the cache TTL still bounds staleness, and a Redis
    outage must never fail a save or a delete.
    """
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        key = _version_key(tenant_id)
        await redis.incr(key)
        await redis.expire(key, _VERSION_TTL_SECONDS)
    except Exception:
        logger.debug("Focused keyword cache bump failed", exc_info=True)


def _cached_json(raw: str | None) -> dict | list | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def _cache_read(key: str) -> dict | list | None:
    """Read a cached JSON payload; a Redis outage must never fail the read."""
    try:
        return _cached_json(await cache_get(key))
    except Exception:
        logger.debug("Focused keyword cache read failed", exc_info=True)
        return None


async def _saved_location_topics(
    db: AsyncSession, tenant_id: str, window_days: int
) -> list[dict]:
    """Stored Google topics per saved place, recounted against the window.

    Reads only what the scraper stored — never calls a provider. A place that
    has not synced yet simply contributes no topics.
    """
    rows = (
        await db.execute(
            select(BenchmarkPlace)
            .where(BenchmarkPlace.tenant_id == tenant_id)
            # max_saved_places is admin-capped at 500; keep the scan bounded
            # even if a legacy row predates that cap.
            .limit(500)
        )
    ).scalars().all()
    out: list[dict] = []
    for row in rows:
        raw = [item for item in (row.review_topics or []) if isinstance(item, dict)]
        # The sentiment worker writes a sentinel when a place has no matches;
        # it is not a topic and must never be counted.
        raw = [item for item in raw if not item.get("_sentinel")]
        reviews = compare._reviews_in_window(list(row.reviews or []), window_days)
        recounted = topics._recount(raw, reviews) if raw else []
        out.append(
            {
                "key": f"saved:{row.place_id}",
                "name": row.name or row.label,
                "topics": recounted,
            }
        )
    return out


async def _own_location_topics(
    db: AsyncSession, tenant_id: str, window_days: int
) -> list[dict]:
    """Google topics for the tenant's own branches.

    Own channels have no stored topic column, so their vocabulary comes from
    the same 24h Redis cache the compare page uses. A cache miss is skipped
    rather than turning a dashboard load into N provider calls.
    """
    channels = (
        await db.execute(
            select(Channel)
            .where(
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
            )
            .limit(200)
        )
    ).scalars().all()
    out: list[dict] = []
    for channel in channels:
        raw: list[dict] = []
        feature = compare.boq.feature_id(topics._own_maps_url(channel))
        if feature:
            cached = await _cache_read(f"bm:topics:{feature}")
            if isinstance(cached, list):
                raw = [item for item in cached if isinstance(item, dict)]

        bucket = func.coalesce(
            ReviewInsight.review_updated_at, ReviewInsight.created_at
        )
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
        rows = (
            await db.execute(
                select(
                    ReviewInsight.review_text,
                    ReviewInsight.rating,
                    ReviewInsight.sentiment,
                )
                .where(
                    ReviewInsight.user_id == tenant_id,
                    ReviewInsight.channel_id == channel.id,
                    ReviewInsight.removed_at.is_(None),
                    bucket >= cutoff,
                )
                .order_by(bucket.desc())
                .limit(limits.MAX_REVIEWS_PER_PLACE)
            )
        ).all()
        reviews = [
            {"text": text, "rating": rating, "sentiment": sentiment}
            for text, rating, sentiment in rows
        ]

        recounted = topics._recount(raw, reviews) if raw else []
        out.append(
            {
                "key": f"own:{channel.id}",
                "name": channel.display_name,
                "topics": recounted,
            }
        )
    return out


async def _locations(
    db: AsyncSession, tenant_id: str, window_days: int
) -> list[dict]:
    saved = await _saved_location_topics(db, tenant_id, window_days)
    own = await _own_location_topics(db, tenant_id, window_days)
    return saved + own


async def available_topics(db: AsyncSession, tenant_id: str) -> list[dict]:
    """Every Google topic keyword the tenant's locations currently expose."""
    config = await service.get_config(db)
    window = limits.review_window_days(config)
    version = await _cache_version(tenant_id)
    cache_key = f"bm:focused:available:{tenant_id}:{window}:{version}"
    cached = await _cache_read(cache_key)
    if isinstance(cached, list):
        return cached

    merged: dict[str, dict] = {}
    for location in await _locations(db, tenant_id, window):
        for topic in location["topics"]:
            keyword = str(topic.get("keyword") or "").strip()
            if not keyword:
                continue
            key = _normalize_key(keyword)
            entry = merged.setdefault(
                key, {"keyword": keyword, "total": 0, "locations": 0}
            )
            entry["total"] += int(topic.get("total") or 0)
            entry["locations"] += 1

    result = sorted(
        merged.values(), key=lambda item: (-int(item["total"]), item["keyword"].casefold())
    )
    try:
        await cache_set(
            cache_key,
            json.dumps(result, ensure_ascii=False),
            AVAILABLE_CACHE_TTL_SECONDS,
        )
    except Exception:
        logger.debug("Focused available-topics cache write failed", exc_info=True)
    return result


async def insights(db: AsyncSession, tenant_id: str) -> list[dict]:
    """Positive/neutral/negative split per focused keyword across all locations."""
    rows = await list_keywords(db, tenant_id)
    if not rows:
        return []
    config = await service.get_config(db)
    window = limits.review_window_days(config)
    version = await _cache_version(tenant_id)
    cache_key = f"bm:focused:insights:{tenant_id}:{window}:{version}"
    cached = await _cache_read(cache_key)
    if isinstance(cached, list):
        return cached

    wanted = [(row["keyword"], _normalize_key(row["keyword"])) for row in rows]
    locations = await _locations(db, tenant_id, window)

    result: list[dict] = []
    for keyword, key in wanted:
        positive = neutral = negative = total = 0
        locations_with_topic = 0
        for location in locations:
            for topic in location["topics"]:
                if _normalize_key(str(topic.get("keyword") or "")) != key:
                    continue
                pos = max(0, int(topic.get("positive") or 0))
                neu = max(0, int(topic.get("neutral") or 0))
                neg = max(0, int(topic.get("negative") or 0))
                count = int(topic.get("total") or 0) or pos + neu + neg
                if count <= 0:
                    continue
                positive += pos
                neutral += neu
                negative += neg
                total += count
                locations_with_topic += 1
                break
        result.append(
            {
                "keyword": keyword,
                "total": total,
                "positive": positive,
                "neutral": neutral,
                "negative": negative,
                "locations": locations_with_topic,
            }
        )

    result.sort(key=lambda item: (-int(item["total"]), item["keyword"].casefold()))
    try:
        await cache_set(
            cache_key,
            json.dumps(result, ensure_ascii=False),
            INSIGHTS_CACHE_TTL_SECONDS,
        )
    except Exception:
        logger.debug("Focused insights cache write failed", exc_info=True)
    return result

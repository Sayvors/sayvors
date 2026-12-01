"""Durable monthly review summaries.

The long-term history strategy is deliberately metadata-first: a month is
stored as counts, sentiment split, response health and ranked topic/problem
summaries. Raw review rows remain the short-term evidence source; this table is
what six- and twelve-month trend views should read instead of rescanning every
comment.

The worker recomputes the current and previous months every day. That keeps a
late reply or review edit reflected in the summary without a full-history job.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..channels.models import Channel
from .models import ReviewInsight, ReviewMonthlySummary

logger = logging.getLogger(__name__)

MAX_SUMMARY_ITEMS = 12


def month_bounds(moment: date) -> tuple[date, date]:
    """Return [month_start, next_month_start) for the month containing moment."""
    start = moment.replace(day=1)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _rank_summary(counter: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    ordered = sorted(
        counter.items(),
        key=lambda item: (-item[1]["mentions"], item[0].casefold()),
    )
    return [
        {
            "name": name,
            "mentions": values["mentions"],
            "positive": values["positive"],
            "neutral": values["neutral"],
            "negative": values["negative"],
        }
        for name, values in ordered[:MAX_SUMMARY_ITEMS]
    ]


async def refresh_channel_month(
    db: AsyncSession,
    channel: Channel,
    month_start: date,
    *,
    now: datetime | None = None,
) -> ReviewMonthlySummary:
    """Recompute one channel/month summary and return the persisted row."""
    moment = now or datetime.now(timezone.utc)
    start, end = month_bounds(month_start)
    bucket = func.coalesce(ReviewInsight.review_updated_at, ReviewInsight.created_at)
    rows = (
        await db.execute(
            select(
                ReviewInsight.id,
                ReviewInsight.rating,
                ReviewInsight.sentiment,
                ReviewInsight.replied,
                ReviewInsight.topics,
                ReviewInsight.problems,
                bucket,
            )
            .where(
                ReviewInsight.user_id == channel.user_id,
                ReviewInsight.channel_id == channel.id,
                ReviewInsight.removed_at.is_(None),
                bucket >= datetime(start.year, start.month, 1, tzinfo=timezone.utc),
                bucket < datetime(end.year, end.month, 1, tzinfo=timezone.utc),
            )
            .order_by(bucket)
        )
    ).all()

    topic_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"mentions": 0, "positive": 0, "neutral": 0, "negative": 0}
    )
    problem_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"mentions": 0, "positive": 0, "neutral": 0, "negative": 0}
    )
    positive = neutral = negative = replied = 0
    rating_sum = 0
    first_seen: datetime | None = None
    last_seen: datetime | None = None

    for _review_id, rating, sentiment, was_replied, topics, problems, published in rows:
        published = _as_utc(published)
        if published is not None:
            first_seen = published if first_seen is None else min(first_seen, published)
            last_seen = published if last_seen is None else max(last_seen, published)
        if isinstance(rating, int) and 1 <= rating <= 5:
            rating_sum += rating
        review_sentiment = sentiment if sentiment in {"positive", "neutral", "negative"} else "neutral"
        if review_sentiment == "positive":
            positive += 1
        elif review_sentiment == "negative":
            negative += 1
        else:
            neutral += 1
        if was_replied:
            replied += 1

        for item in (topics or []) if isinstance(topics, list) else []:
            name = str(item.get("name") or "").strip()[:120] if isinstance(item, dict) else ""
            if not name:
                continue
            counts = topic_counts[name]
            counts["mentions"] += 1
            counts[review_sentiment] += 1

        for item in (problems or []) if isinstance(problems, list) else []:
            name = str(item.get("name") or "").strip()[:120] if isinstance(item, dict) else ""
            if not name:
                continue
            counts = problem_counts[name]
            counts["mentions"] += 1
            counts[review_sentiment] += 1

    total = len(rows)
    existing = (
        await db.execute(
            select(ReviewMonthlySummary).where(
                ReviewMonthlySummary.channel_id == channel.id,
                ReviewMonthlySummary.month_start == start,
            )
        )
    ).scalar_one_or_none()
    summary = existing or ReviewMonthlySummary(
        user_id=channel.user_id,
        channel_id=channel.id,
        month_start=start,
        month_end=end,
    )
    summary.month_end = end
    summary.review_count = total
    summary.avg_rating = round(rating_sum / total, 2) if total else None
    summary.positive_count = positive
    summary.neutral_count = neutral
    summary.negative_count = negative
    summary.replied_count = replied
    summary.response_rate = round(replied / total, 4) if total else None
    summary.topic_summary = _rank_summary(dict(topic_counts))
    summary.problem_summary = _rank_summary(dict(problem_counts))
    summary.first_review_at = first_seen
    summary.last_review_at = last_seen
    summary.computed_at = moment
    db.add(summary)
    return summary


async def refresh_recent_months(
    db: AsyncSession, *, now: datetime | None = None
) -> dict[str, int]:
    """Refresh current and previous months for every Google review channel."""
    moment = now or datetime.now(timezone.utc)
    current_start, _ = month_bounds(moment.date())
    previous_start, _ = month_bounds((current_start - timedelta(days=1)))
    channels = (
        await db.execute(
            select(Channel).where(
                Channel.platform == "google_reviews",
                Channel.status == "active",
            )
        )
    ).scalars().all()

    refreshed = 0
    for channel in channels:
        for month_start in (previous_start, current_start):
            await refresh_channel_month(db, channel, month_start, now=moment)
            refreshed += 1
    await db.commit()
    return {"channels": len(channels), "summaries": refreshed}


async def run_review_monthly_summary_worker(stop_event) -> None:
    """Daily bounded worker loop for monthly review summaries."""
    from ...database import async_session

    interval_seconds = 24 * 60 * 60
    while not stop_event.is_set():
        try:
            async with async_session() as db:
                result = await refresh_recent_months(db)
            logger.info(
                "Monthly review summaries refreshed: %s channels, %s rows",
                result["channels"],
                result["summaries"],
            )
        except Exception:
            logger.exception("Monthly review summary worker failed")
        try:
            await stop_event.wait(interval_seconds)
        except Exception:
            logger.exception("Monthly review summary worker wait failed")
            return

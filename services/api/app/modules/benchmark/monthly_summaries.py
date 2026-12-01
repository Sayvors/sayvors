"""Durable monthly summaries for saved competitor benchmark places.

Competitor history must be visible month-by-month in future even when the admin
review window changes. These rows are upserted from fetched reviews; old months
are never deleted when the window shrinks. No raw comment text is stored.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..analytics.models import ReviewMonthlySummary
from ..channels.models import Channel
from . import compare, service
from .models import BenchmarkPlace, BenchmarkPlaceMonthlySummary


def month_bounds(moment: date) -> tuple[date, date]:
    start = moment.replace(day=1)
    if start.month == 12:
        return start, start.replace(year=start.year + 1, month=1)
    return start, start.replace(month=start.month + 1)


def _sentiment(review: dict[str, Any]) -> str:
    stored = str(review.get("sentiment") or "").lower()
    if stored in {"positive", "neutral", "negative"}:
        return stored
    try:
        rating = int(review.get("rating"))
    except (TypeError, ValueError):
        return "neutral"
    if rating >= 4:
        return "positive"
    if rating <= 2:
        return "negative"
    return "neutral"


def _replied(review: dict[str, Any]) -> bool:
    if review.get("replied") is True:
        return True
    answer = review.get("owner_answer") or review.get("owner_reply") or review.get("reply")
    if isinstance(answer, str) and answer.strip():
        return True
    return bool(review.get("owner_answer_time") or review.get("reply_time"))


def _review_month(review: dict[str, Any]) -> date | None:
    published = compare._publish_time(review.get("publish_time") or review.get("time") or review.get("created_at"))
    if published is None:
        return None
    return published.date().replace(day=1)


async def upsert_place_monthly_summaries(
    db: AsyncSession,
    place: BenchmarkPlace,
    reviews: list[dict[str, Any]] | None,
    *,
    source_window_days: int | None = None,
    coverage_capped: bool = False,
    now: datetime | None = None,
) -> int:
    """Upsert month rows for all months present in reviews. Returns row count."""
    moment = now or datetime.now(timezone.utc)
    buckets: dict[date, dict[str, Any]] = {}
    for raw in reviews or []:
        if not isinstance(raw, dict):
            continue
        month = _review_month(raw)
        if month is None:
            continue
        bucket = buckets.setdefault(
            month,
            {
                "review_count": 0,
                "rating_sum": 0,
                "rating_n": 0,
                "rating_counts": {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0},
                "positive": 0,
                "neutral": 0,
                "negative": 0,
                "replied": 0,
            },
        )
        bucket["review_count"] += 1
        try:
            rating = int(raw.get("rating"))
        except (TypeError, ValueError):
            rating = None
        if rating is not None and 1 <= rating <= 5:
            bucket["rating_sum"] += rating
            bucket["rating_n"] += 1
            bucket["rating_counts"][str(rating)] += 1
        sentiment = _sentiment(raw)
        bucket[sentiment] += 1
        if _replied(raw):
            bucket["replied"] += 1

    if not buckets:
        return 0

    existing_rows = (
        await db.execute(
            select(BenchmarkPlaceMonthlySummary).where(
                BenchmarkPlaceMonthlySummary.place_id == place.id,
                BenchmarkPlaceMonthlySummary.month_start.in_(list(buckets.keys())),
            )
        )
    ).scalars().all()
    existing = {row.month_start: row for row in existing_rows}

    current_month, _ = month_bounds(moment.date())
    for month_start, data in buckets.items():
        _, month_end = month_bounds(month_start)
        row = existing.get(month_start)
        total = data["review_count"]
        # Preserve durable history: never downgrade an older month with a
        # partial/capped recompute. Current month may grow.
        if (
            row is not None
            and month_start < current_month
            and row.review_count > 0
            and (coverage_capped or total < row.review_count)
        ):
            row.coverage_capped = bool(row.coverage_capped or coverage_capped)
            row.source_window_days = source_window_days or row.source_window_days
            row.computed_at = moment
            continue

        if row is None:
            row = BenchmarkPlaceMonthlySummary(
                place_id=place.id,
                tenant_id=place.tenant_id,
                month_start=month_start,
                month_end=month_end,
            )
            db.add(row)
        row.month_end = month_end
        row.review_count = total
        row.avg_rating = round(data["rating_sum"] / data["rating_n"], 2) if data["rating_n"] else None
        row.rating_counts = data["rating_counts"]
        row.positive_count = data["positive"]
        row.neutral_count = data["neutral"]
        row.negative_count = data["negative"]
        row.replied_count = data["replied"]
        row.response_rate = round(data["replied"] / total, 4) if total else None
        row.coverage_capped = bool(coverage_capped)
        row.source_window_days = source_window_days
        row.computed_at = moment
        # topic/problem summaries left empty until per-month extraction exists.
        if row.topic_summary is None:
            row.topic_summary = []
        if row.problem_summary is None:
            row.problem_summary = []

    return len(buckets)


def _month_row(row: BenchmarkPlaceMonthlySummary | ReviewMonthlySummary) -> dict[str, Any]:
    return {
        "month_start": row.month_start.isoformat() if hasattr(row.month_start, "isoformat") else str(row.month_start),
        "month_end": row.month_end.isoformat() if hasattr(row.month_end, "isoformat") else str(row.month_end),
        "review_count": row.review_count,
        "avg_rating": row.avg_rating,
        "rating_counts": getattr(row, "rating_counts", None) or {},
        "positive_count": row.positive_count,
        "neutral_count": row.neutral_count,
        "negative_count": row.negative_count,
        "replied_count": row.replied_count,
        "response_rate": row.response_rate,
        "topic_summary": row.topic_summary or [],
        "problem_summary": row.problem_summary or [],
        "coverage_capped": bool(getattr(row, "coverage_capped", False)),
        "source_window_days": getattr(row, "source_window_days", None),
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
    }


async def fetch_monthly_summaries(
    db: AsyncSession, tenant_id: str, raw_subjects: list[str], *, months: int = 12
) -> dict[str, Any]:
    months = max(1, min(int(months), 36))
    out = []
    for raw in raw_subjects:
        try:
            kind, ident = compare.parse_subject(raw)
        except Exception:
            out.append({"key": str(raw), "kind": "unknown", "name": None, "months": []})
            continue
        if kind == "saved":
            saved = await service.get_saved(db, tenant_id, ident)
            if saved is None:
                out.append({"key": str(raw), "kind": "saved", "name": None, "months": []})
                continue
            rows = (
                await db.execute(
                    select(BenchmarkPlaceMonthlySummary)
                    .where(BenchmarkPlaceMonthlySummary.place_id == saved.id)
                    .order_by(BenchmarkPlaceMonthlySummary.month_start.desc())
                    .limit(months)
                )
            ).scalars().all()
            out.append({
                "key": str(raw),
                "kind": "saved",
                "name": saved.name or saved.label,
                "months": [_month_row(r) for r in reversed(rows)],
            })
        else:
            channel = (
                await db.execute(
                    select(Channel).where(Channel.id == ident, Channel.user_id == tenant_id)
                )
            ).scalar_one_or_none()
            if channel is None:
                out.append({"key": str(raw), "kind": "own", "name": None, "months": []})
                continue
            rows = (
                await db.execute(
                    select(ReviewMonthlySummary)
                    .where(ReviewMonthlySummary.channel_id == channel.id)
                    .order_by(ReviewMonthlySummary.month_start.desc())
                    .limit(months)
                )
            ).scalars().all()
            out.append({
                "key": str(raw),
                "kind": "own",
                "name": channel.display_name,
                "months": [_month_row(r) for r in reversed(rows)],
            })
    return {"months": months, "subjects": out}

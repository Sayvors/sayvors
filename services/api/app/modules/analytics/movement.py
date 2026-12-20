"""Monthly rating movement for the Needs-attention analysis.

Groups visible (non-removed, non-disconnected-channel) reviews by the calendar
month of their latest update (falling back to creation time), averages rating
per month and compares each month with the previous calendar month.

The query aggregates in SQL (bounded to the requested window + one prior month)
so a tenant with a large review history cannot turn this into a full-history
scan.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import ReviewInsight
from .scoping import disconnected_channel_ids


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1, tzinfo=UTC)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


async def get_rating_movement(
    db: AsyncSession,
    user_id: str,
    channel_id: str | None = None,
    months: int = 6,
) -> dict:
    """Monthly average rating deltas for the last ``months`` calendar months."""
    months = max(1, min(int(months or 6), 24))
    now = datetime.now(UTC)
    current_start = _month_start(now.year, now.month)
    prior_of_first = _shift_month(now.year, now.month, -months)
    start_dt = _month_start(*prior_of_first)
    next_dt = _month_start(*_shift_month(now.year, now.month, 1))

    bucket = func.coalesce(ReviewInsight.review_updated_at, ReviewInsight.created_at)
    where = [
        ReviewInsight.user_id == user_id,
        ReviewInsight.removed_at.is_(None),
        ReviewInsight.channel_id.notin_(disconnected_channel_ids(user_id)),
        bucket >= start_dt,
        bucket < next_dt,
    ]
    if channel_id:
        where.append(ReviewInsight.channel_id == channel_id)

    rows = (
        await db.execute(
            select(
                func.extract("year", bucket),
                func.extract("month", bucket),
                func.count(ReviewInsight.id),
                func.avg(ReviewInsight.rating),
            )
            .where(*where)
            .group_by(
                func.extract("year", bucket),
                func.extract("month", bucket),
            )
        )
    ).all()
    stats: dict[tuple[int, int], tuple[int, float]] = {}
    for year, month, count, avg in rows:
        try:
            key = (int(year), int(month))
        except (TypeError, ValueError):
            continue
        stats[key] = (int(count or 0), float(avg or 0.0))

    display_keys = [
        _shift_month(now.year, now.month, -(months - 1 - offset))
        for offset in range(months)
    ]
    out: list[dict] = []
    prev_key: tuple[int, int] | None = None
    for key in [prior_of_first, *display_keys]:
        count, avg = stats.get(key, (0, 0.0))
        month_avg = round(avg, 2) if count else None
        if key == prior_of_first:
            prev_key = key
            continue
        prev_count, prev_avg = stats.get(prev_key, (0, 0.0)) if prev_key else (0, 0.0)
        prior_avg = round(prev_avg, 2) if (prev_key and prev_count) else None
        delta = (
            round(month_avg - prior_avg, 2)
            if month_avg is not None and prior_avg is not None
            else None
        )
        direction = (
            "none"
            if delta is None
            else ("up" if delta > 0 else "down" if delta < 0 else "flat")
        )
        out.append(
            {
                "month": f"{key[0]:04d}-{key[1]:02d}",
                "avg_rating": month_avg,
                "reviews": count,
                "delta": delta,
                "direction": direction,
                "is_current": key == (now.year, now.month),
            }
        )
        prev_key = key

    return {
        "months": out,
        "window_months": months,
        "as_of": now.isoformat(),
        "current_month": f"{now.year:04d}-{now.month:02d}",
        "current_month_start": current_start.date().isoformat(),
    }

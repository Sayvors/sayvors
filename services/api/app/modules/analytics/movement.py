"""Monthly rating movement for the Needs-attention analysis.

Results are persisted in ``rating_monthly_rollups`` per tenant/location-scope/
month and refreshed only when the scope stamp is older than
``settings.ANALYTICS_ROLLUP_TTL_SECONDS`` (default 5 minutes). Page reloads
therefore read a handful of small indexed rows instead of aggregating the
tenant's review history every time, while a Scope stamp lock prevents
concurrent workers from duplicating the refresh.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from .models import RatingMonthlyRollup, RatingRollupStamp, ReviewInsight
from .scoping import disconnected_channel_ids


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1, tzinfo=UTC)


def _month_date(year: int, month: int) -> date:
    return date(year, month, 1)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


async def _ensure_stamp(
    db: AsyncSession, user_id: str, scope: str, now: datetime
) -> RatingRollupStamp:
    """Create-if-missing then row-lock the scope freshness stamp."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    values = {
        "id": str(uuid.uuid4()),
        "tenant_id": user_id,
        "scope_channel_id": scope,
        "computed_at": epoch,
    }
    dialect = db.bind.dialect.name if db.bind is not None else "postgresql"
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert

    stmt = (
        dialect_insert(RatingRollupStamp)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["tenant_id", "scope_channel_id"])
    )
    await db.execute(stmt)
    query = select(RatingRollupStamp).where(
        RatingRollupStamp.tenant_id == user_id,
        RatingRollupStamp.scope_channel_id == scope,
    )
    if dialect == "postgresql":
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one()


async def _aggregate_monthly(
    db: AsyncSession,
    user_id: str,
    channel_id: str | None,
    start_dt: datetime,
    next_dt: datetime,
) -> dict[tuple[int, int], tuple[int, float]]:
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
    return stats


def _shape_months(
    stats: dict[tuple[int, int], tuple[int, float]],
    *,
    now: datetime,
    months: int,
    prior_of_first: tuple[int, int],
) -> list[dict]:
    display_keys = [
        _shift_month(now.year, now.month, -(months - 1 - offset))
        for offset in range(months)
    ]
    out: list[dict] = []
    prev_key: tuple[int, int] = prior_of_first
    for key in display_keys:
        count, avg = stats.get(key, (0, 0.0))
        month_avg = round(avg, 2) if count else None
        prev_count, prev_avg = stats.get(prev_key, (0, 0.0))
        prior_avg = round(prev_avg, 2) if prev_count else None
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
    return out


async def get_rating_movement(
    db: AsyncSession,
    user_id: str,
    channel_id: str | None = None,
    months: int = 6,
) -> dict:
    """Monthly average rating deltas for the last ``months`` calendar months."""
    months = max(1, min(int(months or 6), 24))
    now = datetime.now(UTC)
    prior_of_first = _shift_month(now.year, now.month, -months)
    start_dt = _month_start(*prior_of_first)
    next_dt = _month_start(*_shift_month(now.year, now.month, 1))
    scope = str(channel_id).strip()[:36] if channel_id else ""

    stamp = await _ensure_stamp(db, user_id, scope, now)
    computed_at = _as_aware(stamp.computed_at)
    ttl = max(
        0, int(getattr(settings, "ANALYTICS_ROLLUP_TTL_SECONDS", 300) or 0)
    )
    fresh = (
        ttl > 0
        and computed_at is not None
        and (now - computed_at).total_seconds() < ttl
    )

    if fresh:
        start_month_date = _month_date(*prior_of_first)
        end_month_date = _month_date(now.year, now.month)
        rows = (
            await db.execute(
                select(RatingMonthlyRollup).where(
                    RatingMonthlyRollup.tenant_id == user_id,
                    RatingMonthlyRollup.scope_channel_id == scope,
                    RatingMonthlyRollup.month_start >= start_month_date,
                    RatingMonthlyRollup.month_start <= end_month_date,
                )
            )
        ).scalars().all()
        stats = {
            (row.month_start.year, row.month_start.month): (
                int(row.reviews_count or 0),
                float(row.avg_rating or 0.0),
            )
            for row in rows
            if int(row.reviews_count or 0) > 0
        }
        cached = True
        computed_iso = computed_at.isoformat() if computed_at else now.isoformat()
    else:
        stats = await _aggregate_monthly(
            db, user_id, channel_id or None, start_dt, next_dt
        )
        await db.execute(
            delete(RatingMonthlyRollup).where(
                RatingMonthlyRollup.tenant_id == user_id,
                RatingMonthlyRollup.scope_channel_id == scope,
            )
        )
        rollup_rows: list[RatingMonthlyRollup] = []
        for offset in range(months + 1):
            key = _shift_month(now.year, now.month, offset - months)
            count, avg = stats.get(key, (0, 0.0))
            if count <= 0:
                continue
            rollup_rows.append(
                RatingMonthlyRollup(
                    tenant_id=user_id,
                    scope_channel_id=scope,
                    month_start=_month_date(*key),
                    reviews_count=count,
                    avg_rating=round(avg, 2),
                    computed_at=now,
                )
            )
        if rollup_rows:
            db.add_all(rollup_rows)
        stamp.computed_at = now
        db.add(stamp)
        await db.commit()
        cached = False
        computed_iso = now.isoformat()

    return {
        "months": _shape_months(
            stats, now=now, months=months, prior_of_first=prior_of_first
        ),
        "window_months": months,
        "as_of": now.isoformat(),
        "computed_at": computed_iso,
        "cached": cached,
        "current_month": f"{now.year:04d}-{now.month:02d}",
        "current_month_start": _month_start(now.year, now.month).date().isoformat(),
    }

"""Gather one location's month into the snapshot a report renders from.

Every number comes from a stored source (never a live provider call):
- health: the same 0-100 profile score the Locations page shows,
- reviews: ReviewInsight rows of the month,
- messaging: the daily rollup rows (messages, conversations, response times),
- visibility: the latest rank-grid run of the month,
- work: tickets opened/resolved in the month,
- posts: LocationPost rows of the month.

The snapshot is stored on the report row, so the PDF cannot drift from the
data it claimed to measure.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import cast, func, Integer, select

from ..analytics.models import ChannelDailyMetric, ReviewInsight
from ..channels.models import Channel
from ..locations.service import listing_id_of
from ..posts.models import LocationPost
from ..tickets.models import Ticket

logger = logging.getLogger(__name__)

# Bumped when the snapshot shape changes, so an old stored report is
# recognisable as an old format rather than silently misread.
SNAPSHOT_VERSION = 2

# Bounded competitor comparison: named benchmark-set places first, then the
# heatmap bench. All figures come from stored rows - never a live provider call.
MAX_COMPETITORS = 5


def month_bounds(month: date) -> tuple[datetime, datetime]:
    start = datetime.combine(month.replace(day=1), time.min, tzinfo=timezone.utc)
    end = (
        datetime.combine((start + timedelta(days=32)).date().replace(day=1), time.min, tzinfo=timezone.utc)
    )
    return start, end


def month_label(month: date) -> str:
    return month.strftime("%Y-%m")


async def build_snapshot(db, channel: Channel, month: date) -> dict:
    """The whole report input for one channel and one month."""
    start, end = month_bounds(month)
    tenant_id = channel.user_id
    snapshot: dict = {
        "version": SNAPSHOT_VERSION,
        "month": month.replace(day=1).isoformat(),
        "language": "en",
        "branch": {
            "name": channel.display_name or "Google Business Profile",
            "listing_id": listing_id_of(channel),
        },
        "health": None,
        "reviews": {},
        "messaging": {},
        "rank": None,
        "tickets": {},
        "posts": 0,
        "competitors": None,
        "next_steps": [],
    }

    # The report speaks the tenant's language (Arabic lays out RTL).
    try:
        from ..users.models import User

        user = await db.get(User, tenant_id)
        if (getattr(user, "language", "") or "").lower().startswith("ar"):
            snapshot["language"] = "ar"
    except Exception as e:  # noqa: BLE001 - English is the honest fallback
        logger.warning("Report language lookup failed channel=%s: %s", channel.id, e)

    # ── Profile health (stored facts + live Google attributes) ────────────────
    try:
        from ..locations.health import location_health

        listing = listing_id_of(channel)
        if listing:
            health = await location_health(db, tenant_id, listing)
            snapshot["health"] = {
                "score": health["score"],
                "grade": health["grade"],
                "checks": [
                    {
                        "key": c["key"],
                        "status": c["status"],
                        "fix": c["fix"],
                        "points": c["points"],
                        "max_points": c["max_points"],
                    }
                    for c in health["checks"]
                ],
            }
            snapshot["next_steps"] = [
                {"key": c["key"], "fix": c["fix"]}
                for c in health["checks"]
                if c["status"] != "ok"
            ][:5]
    except Exception as e:  # noqa: BLE001 - one source must not sink the report
        logger.warning("Report health source failed channel=%s: %s", channel.id, e)

    # ── Reviews of the month ─────────────────────────────────────────
    try:
        rows = (
            await db.execute(
                select(
                    func.count(ReviewInsight.id),
                    func.avg(ReviewInsight.rating),
                    func.sum(cast(ReviewInsight.replied, Integer)),
                    ReviewInsight.sentiment,
                )
                .where(
                    ReviewInsight.user_id == tenant_id,
                    # A per-location report counts only THIS location's reviews;
                    # without the channel filter every branch of a multi-location
                    # tenant showed the tenant-wide total.
                    ReviewInsight.channel_id == channel.id,
                    ReviewInsight.created_at >= start,
                    ReviewInsight.created_at < end,
                )
                .group_by(ReviewInsight.sentiment)
            )
        ).all()
        total = sum(int(r[0] or 0) for r in rows)
        weighted = sum(float(r[1] or 0) * int(r[0] or 0) for r in rows)
        replied = sum(int(r[2] or 0) for r in rows)
        by_sentiment = {str(r[3] or "neutral"): int(r[0] or 0) for r in rows}
        snapshot["reviews"] = {
            "count": total,
            "avg_rating": round(weighted / total, 2) if total else None,
            "replied": replied,
            "reply_rate_pct": round(replied * 100 / total) if total else None,
            "sentiment": by_sentiment,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("Report review source failed channel=%s: %s", channel.id, e)

    # ── Messaging rollup of the month ────────────────────────────────
    try:
        rows = (
            await db.execute(
                select(ChannelDailyMetric).where(
                    ChannelDailyMetric.channel_id == channel.id,
                    ChannelDailyMetric.date >= start.date(),
                    ChannelDailyMetric.date < end.date(),
                )
            )
        ).scalars().all()
        medians = [r.median_first_response_seconds for r in rows if r.median_first_response_seconds]
        followers = [r.followers_count for r in rows if r.followers_count is not None]
        snapshot["messaging"] = {
            "days": len(rows),
            "messages_in": sum(r.messages_in or 0 for r in rows),
            "messages_out": sum(r.messages_out or 0 for r in rows),
            "conversations_in": sum(r.conversations_in or 0 for r in rows),
            "conversations_replied": sum(r.conversations_replied or 0 for r in rows),
            "median_first_response_seconds": sorted(medians)[len(medians) // 2] if medians else None,
            "followers_end": followers[-1] if followers else None,
            "comments_in": sum(r.comments_in or 0 for r in rows),
            "comments_replied": sum(r.comments_replied or 0 for r in rows),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("Report messaging source failed channel=%s: %s", channel.id, e)

    # ── Visibility: the latest rank grid of the month ───────────────
    try:
        from ..local_rank.models import LocalRankRun

        run = (
            await db.execute(
                select(LocalRankRun)
                .where(
                    LocalRankRun.channel_id == channel.id,
                    LocalRankRun.created_at >= start,
                    LocalRankRun.created_at < end,
                )
                .order_by(LocalRankRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if run is not None:
            snapshot["rank"] = {
                "keyword": run.keyword,
                "avg_rank": run.avg_rank,
                "top3_share": run.top3_share,
                "found_share": run.found_share,
                "grid_size": run.grid_size,
                "at": run.created_at.isoformat() if run.created_at else None,
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("Report rank source failed channel=%s: %s", channel.id, e)

    # ── Work queue ──────────────────────────────────────────────────
    try:
        opened = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.created_at >= start,
                    Ticket.created_at < end,
                )
            )
        ).scalar_one()
        resolved = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.resolved_at >= start,
                    Ticket.resolved_at < end,
                )
            )
        ).scalar_one()
        open_now = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.status.in_(("open", "acknowledged")),
                )
            )
        ).scalar_one()
        overdue = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.status.in_(("open", "acknowledged")),
                    Ticket.sla_due_at < datetime.now(timezone.utc),
                )
            )
        ).scalar_one()
        snapshot["tickets"] = {
            "opened": int(opened or 0),
            "resolved": int(resolved or 0),
            "open_now": int(open_now or 0),
            "overdue": int(overdue or 0),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("Report ticket source failed channel=%s: %s", channel.id, e)

    # ── Posts published ────────────────────────────────────────────
    try:
        snapshot["posts"] = int(
            (
                await db.execute(
                    select(func.count(LocationPost.id)).where(
                        LocationPost.user_id == tenant_id,
                        LocationPost.created_at >= start,
                        LocationPost.created_at < end,
                    )
                )
            ).scalar_one()
            or 0
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Report posts source failed channel=%s: %s", channel.id, e)

    # ── Competitor comparison (stored benchmark rows only) ──────────
    # Savepoint so a broken benchmark source cannot poison the transaction.
    try:
        from ..benchmark.models import (
            BenchmarkPlace,
            BenchmarkPlaceMonthlySummary,
            BenchmarkSnapshot,
        )

        async with db.begin_nested():
            places = (
                await db.execute(
                    select(BenchmarkPlace)
                    .where(BenchmarkPlace.tenant_id == tenant_id)
                    .order_by(
                        BenchmarkPlace.in_bench_set.desc(),
                        BenchmarkPlace.in_heatmap.desc(),
                        BenchmarkPlace.created_at.asc(),
                    )
                    .limit(MAX_COMPETITORS)
                )
            ).scalars().all()
            if places:
                place_ids = [p.id for p in places]
                summaries = (
                    await db.execute(
                        select(BenchmarkPlaceMonthlySummary).where(
                            BenchmarkPlaceMonthlySummary.place_id.in_(place_ids),
                            BenchmarkPlaceMonthlySummary.month_start == month.replace(day=1),
                        )
                    )
                ).scalars().all()
                summary_by_place = {s.place_id: s for s in summaries}
                competitor_rows: list[dict] = []
                for place in places:
                    snap = (
                        await db.execute(
                            select(BenchmarkSnapshot)
                            .where(
                                BenchmarkSnapshot.tenant_id == tenant_id,
                                BenchmarkSnapshot.place_id == place.id,
                                BenchmarkSnapshot.fetched_at < end,
                            )
                            .order_by(BenchmarkSnapshot.fetched_at.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    rating = (
                        snap.rating if snap is not None and snap.rating is not None
                        else place.rating
                    )
                    review_count = (
                        snap.review_count
                        if snap is not None and snap.review_count is not None
                        else place.review_count
                    )
                    summary = summary_by_place.get(place.id)
                    competitor_rows.append({
                        "name": (
                            place.name or place.label or place.address
                            or "Saved business"
                        )[:200],
                        "rating": round(float(rating), 2) if rating is not None else None,
                        "review_count": int(review_count) if review_count is not None else None,
                        "month_reviews": (
                            int(summary.review_count) if summary is not None else None
                        ),
                        "month_avg_rating": (
                            round(float(summary.avg_rating), 2)
                            if summary is not None and summary.avg_rating is not None
                            else None
                        ),
                        "reply_rate_pct": (
                            round(float(summary.response_rate) * 100)
                            if summary is not None and summary.response_rate is not None
                            else None
                        ),
                    })
                own_count, own_avg = (
                    await db.execute(
                        select(
                            func.count(ReviewInsight.id),
                            func.avg(ReviewInsight.rating),
                        ).where(
                            ReviewInsight.user_id == tenant_id,
                            ReviewInsight.channel_id == channel.id,
                            ReviewInsight.removed_at.is_(None),
                        )
                    )
                ).one()
                reviews_now = snapshot.get("reviews") or {}
                snapshot["competitors"] = {
                    "own": {
                        "name": snapshot["branch"]["name"],
                        "rating": round(float(own_avg), 2) if own_avg is not None else None,
                        "review_count": int(own_count or 0),
                        "month_reviews": reviews_now.get("count") or 0,
                        "month_avg_rating": reviews_now.get("avg_rating"),
                        "reply_rate_pct": reviews_now.get("reply_rate_pct"),
                    },
                    "places": competitor_rows,
                }
    except Exception as e:  # noqa: BLE001 - the report is complete without competitors
        logger.warning("Report competitor source failed channel=%s: %s", channel.id, e)

    # ── Foodics POS (only when the tenant connected it) ────────────
    # A SAVEPOINT, not just try/except: a failed statement aborts the whole
    # Postgres transaction, and a logged-but-abandoned error made the next
    # query fail with InFailedSQLTransaction (a 500 on /reports/generate).
    # The savepoint rolls back only this source.
    try:
        from ..integrations.foodics.analytics import analytics as pos_analytics

        async with db.begin_nested():
            pos = await pos_analytics(db, tenant_id, month=month)
            if pos.get("connected") and any(point["orders"] for point in pos.get("series", [])):
                snapshot["pos"] = {
                    "orders": sum(point["orders"] for point in pos["series"]),
                    "revenue": round(sum(point["revenue"] for point in pos["series"]), 2),
                    "top_items": pos.get("top_items", [])[:8],
                    "peak_hours": pos.get("peak_hours", []),
                }
    except Exception as e:  # noqa: BLE001 - the report is still complete without POS
        logger.warning("Report POS source failed channel=%s: %s", channel.id, e)

    return snapshot

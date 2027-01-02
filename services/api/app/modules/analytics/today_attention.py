"""Materialized Today → Needs attention feed.

One DB read per page load instead of a fan-out of per-branch HTTP calls. A
5-minute sweep plus event-driven dirty flags keep the rows fresh; the read path
never calls Google or another service. Refreshes are idempotent and replace a
tenant's rows inside one transaction.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select

from ...database import async_session
from ..channels.models import Channel, ReviewIssue, ReviewReply
from ..guard.models import GuardAlert, GuardChange
from ..media.models import LocationMedia
from ..posts.models import LocationPost
from .models import ReviewInsight, TodayAttentionItem, TodayAttentionState

logger = logging.getLogger(__name__)

# 5-minute sweep + dirty flags on mutations.
ATTENTION_TTL_SECONDS = 300
SWEEP_BATCH_SIZE = 50
MAX_ITEMS = 8


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """SQLite stores naive timestamps; Postgres returns aware ones."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _tenant_channel_ids(db, user_id: str) -> list[str]:
    rows = (
        await db.execute(
            select(Channel.id).where(
                Channel.user_id == user_id,
                Channel.platform == "google_reviews",
            )
        )
    ).scalars().all()
    return list(rows)


async def compute_attention_rows(db, user_id: str) -> list[dict[str, Any]]:
    """Compute the bounded attention set from local tables only (no HTTP)."""
    channel_ids = await _tenant_channel_ids(db, user_id)
    now = _utcnow()
    rows: list[dict[str, Any]] = []

    def add(key: str, kind: str, severity: str, title: str, href: str, count: int,
            detail: str | None = None, order: int = 0) -> None:
        if count > 0:
            rows.append({
                "item_key": key, "kind": kind, "severity": severity,
                "title": title, "detail": detail, "href": href,
                "count": count, "sort_order": order, "computed_at": now,
            })

    if channel_ids:
        drafts = (
            await db.execute(
                select(func.count(ReviewReply.id)).where(
                    ReviewReply.channel_id.in_(channel_ids),
                    ReviewReply.status == "pending_approval",
                )
            )
        ).scalar() or 0
        add("drafts", "drafts", "high", "Replies are drafted and awaiting approval",
            "/dashboard/approvals?type=reviews",
            drafts, order=0)

        # Split failures: empty reply_text means the draft was never written
        # (e.g. AI credit ran out); a non-empty reply_text means the draft
        # exists but publishing to Google failed. (P16)
        failed_drafts = (
            await db.execute(
                select(func.count(ReviewReply.id)).where(
                    ReviewReply.channel_id.in_(channel_ids),
                    ReviewReply.status == "failed",
                    (ReviewReply.reply_text.is_(None) | (func.length(func.trim(ReviewReply.reply_text)) == 0)),
                )
            )
        ).scalar() or 0
        failed_publish = (
            await db.execute(
                select(func.count(ReviewReply.id)).where(
                    ReviewReply.channel_id.in_(channel_ids),
                    ReviewReply.status == "failed",
                    ReviewReply.reply_text.is_not(None),
                    func.length(func.trim(ReviewReply.reply_text)) > 0,
                )
            )
        ).scalar() or 0
        add("failed_drafts", "failed", "high", "Drafts could not be written",
            "/dashboard/customers?tab=inbox&view=approvals",
            failed_drafts, order=1)
        add("failed_publish", "failed", "high", "Replies could not be published to Google",
            "/dashboard/customers?tab=inbox&view=approvals",
            failed_publish, order=2)

        unanswered = (
            await db.execute(
                select(func.count(ReviewInsight.id)).where(
                    ReviewInsight.user_id == user_id,
                    ReviewInsight.channel_id.in_(channel_ids),
                    ReviewInsight.replied.is_(False),
                    ReviewInsight.skipped.is_(False),
                    ReviewInsight.removed_at.is_(None),
                )
            )
        ).scalar() or 0
        add("unanswered", "unanswered", "medium", "Unanswered reviews",
            "/dashboard/customers?tab=inbox&view=reviews&reviews_tab=unanswered",
            unanswered, order=4)

        # Rating dip over the trailing 30 days vs the previous 30 days.
        current = (
            await db.execute(
                select(func.avg(ReviewInsight.rating)).where(
                    ReviewInsight.user_id == user_id,
                    ReviewInsight.channel_id.in_(channel_ids),
                    ReviewInsight.removed_at.is_(None),
                    ReviewInsight.review_updated_at >= now - timedelta(days=30),
                )
            )
        ).scalar()
        previous = (
            await db.execute(
                select(func.avg(ReviewInsight.rating)).where(
                    ReviewInsight.user_id == user_id,
                    ReviewInsight.channel_id.in_(channel_ids),
                    ReviewInsight.removed_at.is_(None),
                    ReviewInsight.review_updated_at >= now - timedelta(days=60),
                    ReviewInsight.review_updated_at < now - timedelta(days=30),
                )
            )
        ).scalar()
        if current is not None and previous is not None:
            delta = round(float(current) - float(previous), 2)
            if delta < 0:
                add("rating", "rating", "high", "Rating dipped this month",
                    "/dashboard/growth?tab=performance", 1,
                    detail=f"{delta:.2f}", order=7)

    tickets = (
        await db.execute(
            select(func.count(ReviewIssue.id)).where(
                ReviewIssue.tenant_id == user_id,
                ReviewIssue.status.in_(["new", "open"]),
                ReviewIssue.ticket_number.is_not(None),
            )
        )
    ).scalar() or 0
    add("tickets", "tickets", "high", "Open review tickets",
        "/dashboard/customers?tab=inbox&view=tickets", tickets, order=2)

    alerts = (
        await db.execute(
            select(func.count(GuardAlert.id)).where(
                GuardAlert.tenant_id == user_id,
                GuardAlert.status.in_(["OPEN", "REPORTED"]),
            )
        )
    ).scalar() or 0
    add("alerts", "alerts", "high", "Open protection alerts",
        "/dashboard/protection?tab=alertsCases", alerts, order=3)

    changes = (
        await db.execute(
            select(func.count(GuardChange.id)).where(
                GuardChange.tenant_id == user_id,
                GuardChange.acknowledged_at.is_(None),
                GuardChange.restored_at.is_(None),
            )
        )
    ).scalar() or 0
    add("changes", "changes", "high", "Google profile changes need review",
        "/dashboard/protection?tab=branchChanges", changes, order=6)

    scheduled_posts = (
        await db.execute(
            select(func.count(LocationPost.id)).where(
                LocationPost.user_id == user_id,
                LocationPost.status == "scheduled",
            )
        )
    ).scalar() or 0
    scheduled_media = (
        await db.execute(
            select(func.count(LocationMedia.id)).where(
                LocationMedia.user_id == user_id,
                LocationMedia.status == "scheduled",
            )
        )
    ).scalar() or 0
    add("scheduled", "scheduled", "medium", "Scheduled posts and photos",
        "/dashboard/growth?tab=content", scheduled_posts + scheduled_media, order=5)

    return sorted(rows, key=lambda r: (r["sort_order"], -r["count"]))[:MAX_ITEMS]


async def refresh_today_attention(db, user_id: str) -> list[dict[str, Any]]:
    """Atomically replace a tenant's attention snapshot; safe to run twice."""
    rows = await compute_attention_rows(db, user_id)
    now = _utcnow()
    await db.execute(
        delete(TodayAttentionItem).where(TodayAttentionItem.user_id == user_id)
    )
    for row in rows:
        db.add(TodayAttentionItem(user_id=user_id, **row))
    state = await db.get(TodayAttentionState, user_id)
    if state is None:
        db.add(TodayAttentionState(
            user_id=user_id, refreshed_at=now, dirty=False, item_count=len(rows)
        ))
    else:
        state.refreshed_at = now
        state.dirty = False
        state.item_count = len(rows)
    await db.commit()
    return rows


async def mark_today_attention_dirty(db, user_id: str) -> None:
    """Cheap event hook: request a refresh without computing in the request."""
    state = await db.get(TodayAttentionState, user_id)
    if state is None:
        db.add(TodayAttentionState(user_id=user_id, dirty=True, item_count=0))
    else:
        state.dirty = True
    await db.commit()


async def get_today_attention(db, user_id: str) -> dict[str, Any]:
    """One DB read on the steady path; refresh only when stale or dirty."""
    state = await db.get(TodayAttentionState, user_id)
    stale = True
    if state is not None:
        age = (_utcnow() - _as_utc(state.refreshed_at)).total_seconds()
        stale = bool(state.dirty) or age > ATTENTION_TTL_SECONDS
    if stale:
        try:
            rows = await refresh_today_attention(db, user_id)
        except Exception:
            # Never turn a snapshot refresh failure into a blank "all clear".
            logger.exception("Today attention refresh failed for %s", user_id)
            items = (
                await db.execute(
                    select(TodayAttentionItem)
                    .where(TodayAttentionItem.user_id == user_id)
                    .order_by(TodayAttentionItem.sort_order)
                )
            ).scalars().all()
            return {
                "items": [_item_out(i) for i in items],
                "refreshed_at": _as_utc(state.refreshed_at).isoformat() if state else None,
                "stale": True,
            }
    else:
        items = (
            await db.execute(
                select(TodayAttentionItem)
                .where(TodayAttentionItem.user_id == user_id)
                .order_by(TodayAttentionItem.sort_order)
            )
        ).scalars().all()
        rows = [_item_out(i) for i in items]
    refreshed_at = (
        (await db.get(TodayAttentionState, user_id)).refreshed_at
    )
    return {
        "items": rows,
        "refreshed_at": _as_utc(refreshed_at).isoformat() if refreshed_at else None,
        "stale": False,
    }


def _item_out(item: TodayAttentionItem) -> dict[str, Any]:
    return {
        "item_key": item.item_key,
        "kind": item.kind,
        "severity": item.severity,
        "title": item.title,
        "detail": item.detail,
        "href": item.href,
        "count": item.count,
    }


async def run_today_attention_sweep(stop_event: asyncio.Event | None = None) -> None:
    """Periodic sweep refreshing stale/dirty tenants in bounded batches."""
    while stop_event is None or not stop_event.is_set():
        try:
            async with async_session() as db:
                cutoff = _utcnow() - timedelta(seconds=ATTENTION_TTL_SECONDS)
                stale_ids = (
                    await db.execute(
                        select(TodayAttentionState.user_id)
                        .where(
                            (TodayAttentionState.dirty.is_(True))
                            | (TodayAttentionState.refreshed_at < cutoff)
                        )
                        .limit(SWEEP_BATCH_SIZE)
                    )
                ).scalars().all()
                for user_id in stale_ids:
                    try:
                        await refresh_today_attention(db, user_id)
                    except Exception:
                        logger.exception("Today attention sweep failed for %s", user_id)
        except Exception:
            logger.exception("Today attention sweep iteration failed")
        if stop_event is not None:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(60)

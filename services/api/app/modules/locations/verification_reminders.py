"""Bounded Google location verification reminders.

This job never calls Google. It reads the verification state already mirrored
by the verification page and sends at most one reminder per channel/state per
week. Keyset pagination keeps a daily pass bounded at 1M+ tenants, and the
Redis claim prevents duplicate notifications across worker replicas.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ...database import async_session
from ..channels.models import Channel, VerificationRecord
from ..notifications.service import notify

logger = logging.getLogger(__name__)

BATCH_SIZE = 200
REMINDER_TTL_SECONDS = 7 * 24 * 60 * 60
DAILY_INTERVAL_SECONDS = 24 * 60 * 60
REMINDABLE_STATUSES = frozenset({
    "pending", "required", "failed", "under_review",
    "guidelines", "ownership_conflict", "unstarted",
})

_TITLES = {
    "failed": "Google verification failed",
    "under_review": "Google is reviewing your location",
    "required": "Google verification needed",
    "pending": "Google verification pending",
    "guidelines": "Google needs profile changes",
    "ownership_conflict": "Google ownership conflict",
    "unstarted": "Finish Google verification",
}


def _message(status: str, name: str) -> str:
    if status == "failed":
        return (
            f"Google could not verify {name}. Open Locations to review the "
            "verification steps and try again."
        )
    if status == "under_review":
        return f"Google is still reviewing {name}. No action is needed right now."
    if status == "guidelines":
        return f"Google needs profile changes before {name} can be verified."
    if status == "ownership_conflict":
        return f"Google reports an ownership conflict for {name}. Review the claim options."
    return f"Google is waiting for verification of {name}. Open Locations to continue."


async def remind_due(
    db=None,
    *,
    now: datetime | None = None,
    limit: int = BATCH_SIZE,
    after_id: str = "",
    redis_client=None,
) -> dict:
    """Send one reminder per eligible channel/status and return a page cursor."""
    del now  # reserved for future reminder schedules; TTL owns the cadence today.
    owns_session = db is None
    if owns_session:
        db = async_session()
    if redis_client is None:
        from ..redis.client import get_redis

        redis_client = await get_redis()

    sent = skipped = failed = 0
    last_id = after_id
    try:
        rows = (
            await db.execute(
                select(VerificationRecord, Channel)
                .join(Channel, Channel.id == VerificationRecord.channel_id)
                .where(
                    VerificationRecord.channel_id > after_id,
                    VerificationRecord.status.in_(REMINDABLE_STATUSES),
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
                .order_by(VerificationRecord.channel_id)
                .limit(max(1, min(limit, BATCH_SIZE)))
            )
        ).all()

        for record, channel in rows:
            last_id = record.channel_id
            key = f"loc:verify:reminder:{record.channel_id}:{record.status}"
            try:
                claimed = await redis_client.set(
                    key, "1", ex=REMINDER_TTL_SECONDS, nx=True
                )
            except Exception as exc:  # Redis down must not cause notification spam
                logger.warning(
                    "Location verification reminder Redis unavailable: %s",
                    type(exc).__name__,
                )
                failed += 1
                break
            if not claimed:
                skipped += 1
                continue
            name = channel.display_name or "your location"
            notification_id = await notify(
                db,
                channel.user_id,
                "location_verification",
                _TITLES.get(record.status, "Google verification needs attention"),
                _message(record.status, name),
                data={"channel_id": channel.id, "verification_status": record.status},
                href=f"/dashboard/verification?channel={channel.id}",
            )
            if notification_id is None:
                failed += 1
                continue
            await db.commit()
            sent += 1
    finally:
        if owns_session:
            await db.close()

    return {
        "sent": sent,
        "skipped": skipped,
        "failed": failed,
        "next_cursor": last_id if len(rows) >= limit else "",
        "has_more": len(rows) >= limit,
    }


async def run_location_verification_reminders() -> None:
    """Daily bounded drain; a failed pass is logged and retried next day."""
    while True:
        cursor = ""
        try:
            while True:
                result = await remind_due(after_id=cursor)
                if result["sent"] or result["failed"]:
                    logger.info("Location verification reminders: %s", result)
                cursor = result["next_cursor"]
                if not result["has_more"]:
                    break
        except Exception:
            logger.exception("Location verification reminder pass failed")
        await asyncio.sleep(DAILY_INTERVAL_SECONDS)

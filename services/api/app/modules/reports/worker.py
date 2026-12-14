"""Monthly report sweep: generate last month's report per location and email.

Idempotent by (channel, month): a re-run replaces the same rows, and a tenant
whose report was already emailed gets nothing new. Runs daily but only acts on
the 1st, so a missed day (restart) is retried on the next boot rather than
skipped for a month.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ...config import settings
from ...database import async_session
from ..channels.models import Channel
from ..users.models import User
from . import service

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 6 * 3600


async def monthly_reports_once(session_factory=None) -> dict:
    """Generate the previous month for every active Google location.

    Returns counters; safe to call twice (the second run finds the rows).
    """
    factory = session_factory or async_session
    now = datetime.now(timezone.utc)
    # Act on the 1st and the 2nd (a deploy on the 1st must not lose the month);
    # idempotency makes the second pass free.
    if now.day > 2:
        return {"skipped": "not month start"}
    month = (now.date().replace(day=1) - timedelta(days=1)).replace(day=1)
    totals = {"generated": 0, "reused": 0, "emails": 0, "errors": 0}

    async with factory() as db:
        channels = (
            await db.execute(
                select(Channel).where(
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
            )
        ).scalars().all()
        by_tenant: dict[str, list] = {}
        for channel in channels:
            try:
                existing = await service.existing_report(db, channel.id, month)
                if existing is not None and existing.status == "ready":
                    totals["reused"] += 1
                    row = existing
                else:
                    row = await service.generate_report(
                        db, channel.user_id, channel.id, month
                    )
                    totals["generated"] += 1
                by_tenant.setdefault(channel.user_id, []).append(row)
            except Exception as e:  # noqa: BLE001 - one location must not stop the rest
                logger.warning(
                    "Monthly report failed channel=%s: %s", channel.id, e
                )
                totals["errors"] += 1
                await db.rollback()

        for tenant_id, rows in by_tenant.items():
            unsent = [r for r in rows if r.sent_at is None]
            if not unsent:
                continue
            user = await db.get(User, tenant_id)
            if user is None or not user.email:
                continue
            try:
                from ..email.service import send_notification_email

                month_name = month.strftime("%B %Y")
                await send_notification_email(
                    user.email,
                    f"Your Sayvors report for {month_name}",
                    f"{len(unsent)} location report(s) for {month_name} are ready "
                    "in your dashboard.",
                    f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/reports",
                )
                await service.mark_sent(db, unsent, user.email)
                totals["emails"] += 1
            except Exception as e:  # noqa: BLE001 - the report exists either way
                logger.warning("Report email failed tenant=%s: %s", tenant_id, e)
                totals["errors"] += 1
    return totals


async def run_monthly_reports_worker() -> None:
    logger.info("Monthly reports worker started (interval=%ds)", INTERVAL_SECONDS)
    while True:
        try:
            totals = await monthly_reports_once()
            logger.info("Monthly reports pass: %s", totals)
        except Exception as e:  # noqa: BLE001 - the loop must survive
            logger.error("Monthly reports worker error: %s", e)
        await asyncio.sleep(INTERVAL_SECONDS)

"""Monthly report sweep: generate last month's report per location and email.

Idempotent by (channel, month): a re-run replaces the same rows, and a tenant
whose report was already emailed gets nothing new. Runs daily but only acts on
the 1st, so a missed day (restart) is retried on the next boot rather than
skipped for a month.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from ...config import settings
from ...database import async_session
from ..channels.models import Channel
from ..users.models import User
from . import service

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 6 * 3600
# Attach at most five report PDFs per tenant email, 15 MB raw total - well
# under Resend's 40 MB payload cap. More locations stay linked in the dashboard.
MAX_REPORT_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024


def _attachment_filename(row, index: int, total: int) -> str:
    month = row.month.strftime("%Y-%m")
    name = str(((row.metrics or {}).get("branch") or {}).get("name") or "")
    slug = re.sub(r"[^\w\-]+", "-", name, flags=re.UNICODE).strip("-")[:48]
    parts = ["sayvors-report", month]
    if slug:
        parts.append(slug)
    if total > 1:
        parts.append(str(index))
    return "-".join(parts) + ".pdf"


async def _report_attachments(tenant_id: str, rows: list) -> list[dict]:
    """Read the stored PDFs for an email; a missing file never blocks mail."""
    from ...core.storage import get_doc

    pdf_rows = [r for r in rows if r.pdf_key]
    attachments: list[dict] = []
    total_bytes = 0
    for index, row in enumerate(pdf_rows[:MAX_REPORT_ATTACHMENTS], start=1):
        try:
            data = await asyncio.to_thread(
                get_doc, f"reports-{tenant_id}", row.pdf_key
            )
        except Exception as e:  # noqa: BLE001 - link in the email still works
            logger.warning("Report attachment read failed report=%s: %s", row.id, e)
            continue
        if not data:
            continue
        if total_bytes + len(data) > MAX_ATTACHMENT_BYTES:
            logger.info(
                "Report attachment cap reached tenant=%s; remaining reports linked only",
                tenant_id,
            )
            break
        total_bytes += len(data)
        attachments.append({
            "filename": _attachment_filename(row, index, len(pdf_rows)),
            "content": base64.b64encode(data).decode("ascii"),
        })
    return attachments


async def monthly_reports_once(
    session_factory=None, *, now: datetime | None = None
) -> dict:
    """Generate the previous month for every active Google location.

    Returns counters; safe to call twice (the second run finds the rows).
    """
    factory = session_factory or async_session
    now = now or datetime.now(timezone.utc)
    # Act on the 1st and the 2nd (a deploy on the 1st must not lose the month);
    # idempotency makes the second pass free.
    if now.day > 2:
        return {"skipped": "not month start"}
    month = (now.date().replace(day=1) - timedelta(days=1)).replace(day=1)
    totals = {"generated": 0, "reused": 0, "emails": 0, "attachments": 0, "errors": 0}

    async with factory() as db:
        channels = (
            await db.execute(
                select(Channel).where(
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
            )
        ).scalars().all()
        from ..billing.entitlements import get_entitlements

        by_tenant: dict[str, list] = {}
        entitled: dict[str, bool] = {}
        for channel in channels:
            try:
                if channel.user_id not in entitled:
                    ent = await get_entitlements(channel.user_id, db)
                    entitled[channel.user_id] = ent.has_feature("reports")
                if not entitled[channel.user_id]:
                    totals["skipped_plan"] = totals.get("skipped_plan", 0) + 1
                    continue
                existing = await service.latest_report(db, channel.id, month)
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
                attachments = await _report_attachments(tenant_id, unsent)
                attached_note = (
                    f" Attached: {len(attachments)} PDF report(s)."
                    if attachments else ""
                )
                await send_notification_email(
                    user.email,
                    f"Your Sayvors report for {month_name}",
                    f"{len(unsent)} location report(s) for {month_name} are ready "
                    f"in your dashboard.{attached_note}",
                    f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/reports",
                    idempotency_key=(
                        f"monthly-report:{tenant_id}:{month.isoformat()}:"
                        f"{hashlib.sha1(user.email.encode()).hexdigest()[:12]}"
                    ),
                    attachments=attachments,
                )
                await service.mark_sent(db, unsent, user.email)
                totals["emails"] += 1
                totals["attachments"] = totals.get("attachments", 0) + len(attachments)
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

"""Generate, store and read monthly location reports.

Generation is idempotent per (channel, month): re-running replaces the same
row and its stored files. The snapshot is kept on the row, so a report stays
truthful after the underlying data changes.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.storage import get_doc, put_doc
from ..channels.models import Channel
from .builder import build_snapshot, month_label
from .models import LocationReport
from .pdf import render_pdf
from .render import render_report

logger = logging.getLogger(__name__)


class ReportNotFound(ValueError):
    pass


def _bucket(tenant_id: str) -> str:
    return f"reports-{tenant_id}"


async def owned_google_channel(
    db: AsyncSession, tenant_id: str, channel_id: str
) -> Channel | None:
    return (
        await db.execute(
            select(Channel).where(
                Channel.id == channel_id,
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
            )
        )
    ).scalar_one_or_none()


async def latest_report(
    db: AsyncSession, channel_id: str, month: date
) -> LocationReport | None:
    """The newest version for that location and month, if any."""
    return (
        await db.execute(
            select(LocationReport)
            .where(
                LocationReport.channel_id == channel_id,
                LocationReport.month == month,
            )
            .order_by(LocationReport.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def generate_report(
    db: AsyncSession,
    tenant_id: str,
    channel_id: str,
    month: date,
    *,
    with_pdf: bool = True,
    language: str | None = None,
) -> LocationReport:
    """Build, render and store one report (idempotent for the month).

    ``language`` ("en"/"ar") overrides the tenant's own setting for this
    document; the stored row is replaced, so the download is in the chosen
    language.
    """
    channel = await owned_google_channel(db, tenant_id, channel_id)
    if channel is None:
        raise ReportNotFound("Location not found")
    month = month.replace(day=1)

    snapshot = await build_snapshot(db, channel, month)
    if language in ("en", "ar"):
        snapshot["language"] = language
    html = render_report(snapshot)
    html_bytes = html.encode("utf-8")
    pdf_bytes = await render_pdf(html) if with_pdf else None

    html_key = f"{channel_id}/{month_label(month)}/report.html"
    await asyncio.to_thread(put_doc, _bucket(tenant_id), html_key, html_bytes)
    pdf_key = None
    if pdf_bytes:
        pdf_key = f"{channel_id}/{month_label(month)}/report.pdf"
        await asyncio.to_thread(put_doc, _bucket(tenant_id), pdf_key, pdf_bytes)

    row = await latest_report(db, channel_id, month)
    # A regeneration is a NEW version: history is kept (and deletable), the
    # newest one is what the archive shows and the worker emails.
    version = (row.version + 1) if row is not None else 1
    row = LocationReport(
        tenant_id=tenant_id,
        channel_id=channel_id,
        month=month,
        version=version,
    )
    db.add(row)
    row.status = "ready"
    row.html_key = html_key
    row.pdf_key = pdf_key
    row.size_bytes = len(pdf_bytes or html_bytes)
    row.metrics = snapshot
    row.error = None
    await db.commit()
    await db.refresh(row)
    logger.info(
        "Report ready tenant=%s channel=%s month=%s v%d pdf=%s",
        tenant_id, channel_id, month_label(month), version, bool(pdf_bytes),
    )
    return row


async def delete_report(db: AsyncSession, tenant_id: str, report_id: str) -> bool:
    """Remove one archived report and its stored files (tenant scoped)."""
    row = (
        await db.execute(
            select(LocationReport).where(
                LocationReport.id == report_id,
                LocationReport.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    from ...core.storage import delete_doc

    for key in (row.pdf_key, row.html_key):
        if not key:
            continue
        try:
            await asyncio.to_thread(delete_doc, _bucket(tenant_id), key)
        except Exception as e:  # noqa: BLE001 - the row still goes
            logger.warning("Report file delete failed key=%s: %s", key, e)
    await db.delete(row)
    await db.commit()
    return True


async def list_reports(
    db: AsyncSession,
    tenant_id: str,
    *,
    channel_id: str | None = None,
    limit: int = 50,
) -> list[LocationReport]:
    where = [LocationReport.tenant_id == tenant_id]
    if channel_id:
        where.append(LocationReport.channel_id == channel_id)
    return list(
        (
            await db.execute(
                select(LocationReport)
                .where(*where)
                .order_by(
                    LocationReport.month.desc(),
                    LocationReport.version.desc(),
                    LocationReport.created_at.desc(),
                )
                .limit(max(1, min(limit, 200)))            )
        ).scalars().all()
    )


async def read_report(
    db: AsyncSession, tenant_id: str, report_id: str
) -> tuple[bytes, str, str]:
    """(bytes, mime, filename) for a tenant's ready report."""
    row = (
        await db.execute(
            select(LocationReport).where(
                LocationReport.id == report_id,
                LocationReport.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None or row.status != "ready":
        raise ReportNotFound("Report not found")
    if row.pdf_key:
        key, mime, ext = row.pdf_key, "application/pdf", "pdf"
    elif row.html_key:
        key, mime, ext = row.html_key, "text/html", "html"
    else:  # pragma: no cover - a ready row always has a file
        raise ReportNotFound("Report not found")
    data = await asyncio.to_thread(get_doc, _bucket(tenant_id), key)
    return data, mime, f"sayvors-report-{month_label(row.month)}.{ext}"


async def generate_portfolio(
    db: AsyncSession,
    tenant_id: str,
    month: date,
    *,
    language: str | None = None,
    with_pdf: bool = True,
) -> LocationReport:
    """One document for every connected location: cover, index, then pages.

    Stored as the ``all-locations`` archive entry (same table, so preview,
    download and delete already work). Bounded: 50 locations per document.
    """
    from .render import render_portfolio

    month = month.replace(day=1)
    channels = await active_google_channels(db, tenant_id, limit=MAX_PORTFOLIO_LOCATIONS)
    if not channels:
        raise ReportNotFound("No connected Google locations")
    snapshots = []
    for channel in channels:
        try:
            snapshot = await build_snapshot(db, channel, month)
        except Exception as e:  # noqa: BLE001 - one location must not sink the document
            logger.warning("Portfolio skipped channel=%s: %s", channel.id, e)
            continue
        if language in ("en", "ar"):
            snapshot["language"] = language
        snapshots.append(snapshot)
    if not snapshots:
        raise ReportNotFound("No reportable locations")

    html = render_portfolio(snapshots)
    html_bytes = html.encode("utf-8")
    pdf_bytes = await render_pdf(html) if with_pdf else None
    base = f"{PORTFOLIO_CHANNEL_ID}/{month_label(month)}"
    html_key = f"{base}/report.html"
    await asyncio.to_thread(put_doc, _bucket(tenant_id), html_key, html_bytes)
    pdf_key = None
    if pdf_bytes:
        pdf_key = f"{base}/report.pdf"
        await asyncio.to_thread(put_doc, _bucket(tenant_id), pdf_key, pdf_bytes)

    latest = await latest_report(db, PORTFOLIO_CHANNEL_ID, month)
    row = LocationReport(
        tenant_id=tenant_id,
        channel_id=PORTFOLIO_CHANNEL_ID,
        month=month,
        version=(latest.version + 1) if latest is not None else 1,
        status="ready",
        html_key=html_key,
        pdf_key=pdf_key,
        size_bytes=len(pdf_bytes or html_bytes),
        metrics={"kind": "portfolio", "locations": len(snapshots)},
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info(
        "Portfolio report ready tenant=%s locations=%d month=%s v%d",
        tenant_id, len(snapshots), month_label(month), row.version,
    )
    return row


async def mark_sent(db: AsyncSession, rows: list[LocationReport], email: str) -> None:
    now = datetime.now(timezone.utc)
    for row in rows:
        row.sent_at = now
        row.emailed_to = email[:255]
    await db.commit()


# One request may queue at most this many locations: a 300-branch tenant
# gets them in batches instead of one hour-long HTTP request.
MAX_GENERATE_ALL = 25
# One portfolio document is bounded too (each location is a page).
MAX_PORTFOLIO_LOCATIONS = 50
# The archive's channel id for the combined document (no real channel row).
PORTFOLIO_CHANNEL_ID = "all-locations"


async def active_google_channels(
    db: AsyncSession, tenant_id: str, *, limit: int = MAX_GENERATE_ALL
) -> list[Channel]:
    return list(
        (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
                .order_by(Channel.created_at)
                .limit(limit)
            )
        ).scalars().all()
    )


async def generate_all_task(
    tenant_id: str,
    channel_ids: list[str],
    month: date,
    language: str | None,
) -> None:
    """Background fan-out: one version per location, failures isolated."""
    from ...database import async_session

    for channel_id in channel_ids:
        try:
            async with async_session() as db:
                await generate_report(
                    db, tenant_id, channel_id, month, language=language
                )
        except Exception as e:  # noqa: BLE001 - one location must not stop the rest
            logger.warning(
                "Bulk report failed tenant=%s channel=%s: %s", tenant_id, channel_id, e
            )

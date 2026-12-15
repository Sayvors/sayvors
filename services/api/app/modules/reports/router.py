"""Reports API: list, generate on demand, download.

Tenant scope always comes from the authenticated context; a report id from
another tenant is a 404, never a file.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user, get_db
from ..team.context import TenantContext, require_perm, tenant_id_of
from ..users.models import User
from . import service
from .models import LocationReport

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


class ReportOut(BaseModel):
    id: str
    channel_id: str
    month: str
    status: str
    has_pdf: bool
    size_bytes: int
    sent_at: str | None
    created_at: str | None
    # Page-1 headline numbers read from the stored snapshot, so the archive
    # shows what a report says without downloading it.
    overview: dict | None = None


class GenerateIn(BaseModel):
    channel_id: str = Field(min_length=1, max_length=36)
    # YYYY-MM; omitted = last month.
    month: str | None = Field(default=None, max_length=7)
    # The document's language; omitted = the tenant's own setting.
    language: str | None = Field(default=None, pattern="^(en|ar)$")


def _month_from(value: str | None) -> date:
    if not value:
        today = datetime.now(timezone.utc).date()
        return (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    try:
        return date.fromisoformat(f"{value}-01")
    except ValueError:
        raise HTTPException(422, "month must be YYYY-MM") from None


def _overview(metrics: dict | None) -> dict | None:
    """The page-1 facts from a stored snapshot (None for an old/empty one)."""
    if not metrics:
        return None
    health = metrics.get("health") or {}
    reviews = metrics.get("reviews") or {}
    messaging = metrics.get("messaging") or {}
    return {
        "health": health.get("score"),
        "grade": health.get("grade"),
        "reviews": reviews.get("count"),
        "avg_rating": reviews.get("avg_rating"),
        "reply_rate": reviews.get("reply_rate_pct"),
        "messages": (messaging.get("messages_in") or 0)
        + (messaging.get("messages_out") or 0),
    }


def _out(row: LocationReport) -> ReportOut:
    return ReportOut(
        id=row.id,
        channel_id=row.channel_id,
        month=row.month.isoformat()[:7] if row.month else "",
        status=row.status,
        has_pdf=bool(row.pdf_key),
        size_bytes=int(row.size_bytes or 0),
        sent_at=row.sent_at.isoformat() if row.sent_at else None,
        created_at=row.created_at.isoformat() if row.created_at else None,
        overview=_overview(row.metrics),
    )


@router.get("", response_model=list[ReportOut])
async def list_reports(
    channel_id: str | None = Query(None, max_length=36),
    limit: int = Query(50, ge=1, le=200),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await service.list_reports(
        db, tenant_id_of(user), channel_id=channel_id, limit=limit
    )
    return [_out(r) for r in rows]


@router.post("/generate", response_model=ReportOut)
async def generate_report(
    body: GenerateIn,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Build this month's report for one location now (also runs monthly)."""
    try:
        row = await service.generate_report(
            db, tenant_id_of(user), body.channel_id, _month_from(body.month),
            language=body.language,
        )
    except service.ReportNotFound as e:
        raise HTTPException(404, str(e)) from e
    return _out(row)


@router.get("/{report_id}/download")
async def download_report(
    report_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The stored report: PDF when it was rendered, HTML otherwise."""
    try:
        data, mime, filename = await service.read_report(
            db, tenant_id_of(user), report_id
        )
    except service.ReportNotFound as e:
        raise HTTPException(404, str(e)) from e
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

"""Rank-grid API: run a geo-grid sample and read its history.

Tenant scope comes from the authenticated context; a channel id from another
tenant is a 404. Runs are synchronous but bounded: at most 49 searches with
five in flight, so a request stays a few seconds.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db
from ..team.context import TenantContext, require_perm, tenant_id_of
from . import service

router = APIRouter(prefix="/api/v1/local-rank", tags=["local-rank"])


class RankRunIn(BaseModel):
    channel_id: str = Field(min_length=1, max_length=36)
    keyword: str = Field(min_length=1, max_length=120)
    grid_size: int = Field(default=5)


@router.post("/runs")
async def create_run(
    body: RankRunIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    db: AsyncSession = Depends(get_db),
):
    """Sample one grid now (bounded and counted against the month cap)."""
    tenant_id = tenant_id_of(ctx.user)
    channel = await service.owned_google_channel(db, tenant_id, body.channel_id)
    if channel is None:
        raise HTTPException(404, "Google location not found")
    try:
        run = await service.run_grid(
            db, tenant_id, channel, body.keyword, grid_size=body.grid_size
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {
        **service.serialize(run),
        "month_requests": await service.month_requests(db, tenant_id),
        "month_limit": int(getattr(settings, "LOCAL_RANK_MONTHLY_REQUESTS", 500) or 0),
    }


@router.get("/runs")
async def list_runs(
    channel_id: str,
    keyword: str | None = Query(None, max_length=120),
    limit: int = Query(20, ge=1, le=100),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    db: AsyncSession = Depends(get_db),
):
    """Recent runs for one location (optionally one keyword), newest first."""
    tenant_id = tenant_id_of(ctx.user)
    channel = await service.owned_google_channel(db, tenant_id, channel_id)
    if channel is None:
        raise HTTPException(404, "Google location not found")
    runs = await service.list_runs(
        db, tenant_id, channel_id, keyword=keyword, limit=limit
    )
    return {
        "items": [service.serialize(r) for r in runs],
        "month_requests": await service.month_requests(db, tenant_id),
        "month_limit": int(getattr(settings, "LOCAL_RANK_MONTHLY_REQUESTS", 500) or 0),
        "grid_sizes": list(service.GRID_SIZES),
    }

"""Recommendations API: list, generate, dismiss, mark published.

Its own prefix (/api/v1/recommendations) so it can never be shadowed by the
posts router's /{post_id} routes.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user, get_db
from ..team.context import TenantContext, require_perm, tenant_id_of
from ..users.models import User
from . import recommendations as engine
from .models import PostRecommendation

router = APIRouter(prefix="/api/v1/recommendations", tags=["recommendations"])


class RecommendationOut(BaseModel):
    id: str
    title: str
    description: str
    hashtags: list[str]
    keywords: list[str]
    rationale: str | None
    best_time: str | None
    score: float
    status: str
    created_at: str | None
    # The signals the idea was grounded in (language, themes, services,
    # peak hours, growth) - shown to the tenant as the BASIS of the idea.
    signals: dict = {}


def _out(row: PostRecommendation) -> RecommendationOut:
    return RecommendationOut(
        id=row.id,
        title=row.title,
        description=row.description,
        hashtags=list(row.hashtags or []),
        keywords=list(row.keywords or []),
        rationale=row.rationale,
        best_time=row.best_time,
        score=float(row.score or 0),
        status=row.status,
        created_at=row.created_at.isoformat() if row.created_at else None,
        signals=dict(row.signals or {}),
    )


@router.get("", response_model=list[RecommendationOut])
async def list_recommendations(
    status: str = Query("new", max_length=12),
    limit: int = Query(20, ge=1, le=50),
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await engine.list_recent(db, tenant_id_of(user), status=status, limit=limit)
    return [_out(r) for r in rows]


@router.post("/generate", response_model=list[RecommendationOut])
async def generate_recommendations(
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Draft new ideas from this tenant's signals (LLM spend, rate limited)."""
    from ..auth.rate_limit import rate_limit

    if not await rate_limit(f"recs:{user.id}", 10, 60):
        raise HTTPException(status_code=429, detail="Too many requests")
    try:
        rows = await engine.generate(db, tenant_id_of(user))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail="AI drafting failed. Try again.")
    return [_out(r) for r in rows]


@router.post("/{recommendation_id}/dismiss", response_model=RecommendationOut)
async def dismiss(
    recommendation_id: str,
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await engine.owned(db, tenant_id_of(user), recommendation_id)
    if row is None:
        raise HTTPException(404, "Recommendation not found")
    return _out(await engine.set_status(db, row, "dismissed"))


@router.post("/{recommendation_id}/published", response_model=RecommendationOut)
async def mark_published(
    recommendation_id: str,
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Called by the composer flow once the tenant actually sent it."""
    row = await engine.owned(db, tenant_id_of(user), recommendation_id)
    if row is None:
        raise HTTPException(404, "Recommendation not found")
    return _out(await engine.set_status(db, row, "published"))

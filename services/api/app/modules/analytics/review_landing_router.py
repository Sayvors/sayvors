"""Public Sayvors-hosted review landing endpoints.

These routes are unauthenticated by design: the opaque review-request token
in the path is the capability, and it reveals only the selected location's
public identity. Write endpoints are IP rate-limited (fail closed on Redis
outage) so the page cannot become a spam or enumeration surface.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db
from ..auth.rate_limit import rate_limit
from ..auth.router import get_client_ip
from . import review_landing as service
from .schemas import (
    PublicReviewFeedbackIn,
    PublicReviewFeedbackOut,
    PublicReviewLandingOut,
    PublicReviewRatingIn,
    PublicReviewRatingOut,
)

router = APIRouter(prefix="/api/v1/review-landing", tags=["review-landing"])

_VIEW_RATE_MAX = 120
_WRITE_RATE_MAX = 30
_RATE_WINDOW_SECONDS = 60


async def _rate_limit_ip(request: Request, scope: str, limit: int, *, fail_closed: bool) -> None:
    if settings.TESTING:
        return
    ip = get_client_ip(request)
    if not await rate_limit(
        f"review-landing:{scope}:{ip}",
        limit,
        _RATE_WINDOW_SECONDS,
        fail_closed=fail_closed,
    ):
        raise HTTPException(status_code=429, detail="Too many requests. Please try again shortly.")


@router.get(
    "/{token}",
    response_model=PublicReviewLandingOut,
    response_model_exclude_unset=True,
)
async def public_review_landing(
    request: Request,
    token: str = Path(..., min_length=1, max_length=service.MAX_TOKEN_LENGTH),
    db: AsyncSession = Depends(get_db),
):
    """Location identity for the review page, and first-click attribution.

    When ``token`` is a stable public share link, the response also carries a
    single-visitor ``session_token`` for the subsequent write calls. Normal
    links keep the same payload keys as before (including explicit nulls).
    """
    await _rate_limit_ip(request, "view", _VIEW_RATE_MAX, fail_closed=False)
    location = await service.get_public_landing(db, token)
    if location is None:
        raise HTTPException(status_code=404, detail="This review link is not available.")
    payload = {
        "business_name": location.business_name,
        "location": location.location,
        "category": location.category,
        "image_url": location.image_url,
    }
    if location.session_token:
        payload["session_token"] = location.session_token
    return PublicReviewLandingOut(**payload)


@router.post("/{token}/rating", response_model=PublicReviewRatingOut)
async def public_review_rating(
    body: PublicReviewRatingIn,
    request: Request,
    token: str = Path(..., min_length=1, max_length=service.MAX_TOKEN_LENGTH),
    db: AsyncSession = Depends(get_db),
):
    """Record the star rating and tell the page which flow comes next."""
    await _rate_limit_ip(request, "write", _WRITE_RATE_MAX, fail_closed=True)
    result = await service.record_rating(
        db, token, body.rating, visitor_name=body.name
    )
    if result is None:
        raise HTTPException(status_code=404, detail="This review link is not available.")
    return result


@router.post("/{token}/feedback", response_model=PublicReviewFeedbackOut)
async def public_review_feedback(
    body: PublicReviewFeedbackIn,
    request: Request,
    token: str = Path(..., min_length=1, max_length=service.MAX_TOKEN_LENGTH),
    db: AsyncSession = Depends(get_db),
):
    """Store encrypted private feedback for a 1-2 star response."""
    await _rate_limit_ip(request, "write", _WRITE_RATE_MAX, fail_closed=True)
    try:
        stored = await service.submit_feedback(
            db, token, body.rating, body.message, visitor_name=body.name
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not stored:
        raise HTTPException(status_code=404, detail="This review link is not available.")
    return PublicReviewFeedbackOut(status="received")


@router.get("/{token}/google")
async def public_review_google(
    request: Request,
    token: str = Path(..., min_length=1, max_length=service.MAX_TOKEN_LENGTH),
    db: AsyncSession = Depends(get_db),
):
    """Record the Google handoff for a 3-5 star response, then redirect."""
    await _rate_limit_ip(request, "view", _VIEW_RATE_MAX, fail_closed=False)
    target = await service.prepare_google_redirect(db, token)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="This review link is not available for Google.",
        )
    return RedirectResponse(url=target, status_code=302)

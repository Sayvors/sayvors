"""Public, unauthenticated endpoints for links printed in review replies.

The short link (``<web>/r/<code>``) is opened by strangers coming from a public
Google review, so it cannot require a session. It is not a credential: the code
is already printed publicly and only opens a chat with the business that wrote
the reply. Rate limited by IP because it is an unauthenticated DB lookup.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db
from ..auth.rate_limit import rate_limit
from ..auth.router import get_client_ip

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/public", tags=["public"])

# Generous: a real customer opens the link once. The limit only stops a
# script enumerating codes, which is useless without knowing 6 random chars
# from a 30-letter alphabet.
_HANDOFF_RATE_MAX = 60
_HANDOFF_RATE_WINDOW = 60


@router.get("/handoff/{code}")
async def resolve_handoff_link(
    code: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Resolve a short review-link code to its WhatsApp destination.

    The web route at ``/r/<code>`` calls this and redirects. Returning the URL
    as JSON (not a redirect) keeps this endpoint testable and lets the caller
    refuse to bounce anywhere that is not WhatsApp.
    """
    from .handoff import resolve_short_link

    if not settings.TESTING:
        ip = get_client_ip(request)
        if not await rate_limit(
            f"handoff:{ip}", _HANDOFF_RATE_MAX, _HANDOFF_RATE_WINDOW,
            fail_closed=False,
        ):
            raise HTTPException(status_code=429, detail="Too many requests")

    url = await resolve_short_link(db, code)
    if not url:
        raise HTTPException(status_code=404, detail="Unknown link")
    # The prefill is dropped once the code expires or is spent, so a cached
    # answer would go stale; the redirect target's number never changes.
    response.headers["Cache-Control"] = "no-store"
    return {"url": url}

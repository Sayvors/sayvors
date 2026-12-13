"""X webhook ingress: CRC handshake + signed event delivery.

Fast path only: verify -> persist raw -> enqueue -> 200. Normalisation and AI
work happen asynchronously in the ``x-events`` worker, because X requires an
answer within 10 seconds.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ....config import settings
from ....core.deps import get_db
from ...auth.rate_limit import rate_limit
from ...auth.router import get_client_ip
from ...outbox.service import enqueue_event_in
from ..models import XWebhookEvent
from .webhooks import crc_response, verify_signature

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/channels/x/webhooks", tags=["x-webhooks"])

X_EVENTS_TOPIC = "x-events"
MAX_BODY_BYTES = 1_000_000

# A flood ceiling, not a per-event budget: X retries a 429.
X_WEBHOOK_RATE_MAX = 6000
X_WEBHOOK_RATE_WINDOW_SECONDS = 60

_SIGNATURE_HEADERS = (
    "X-Twitter-Webhooks-Signature-OAuth2",
    "X-Twitter-Webhooks-Signature",
)


def _signature(request: Request) -> str | None:
    """The OAuth2 header when present, the legacy one otherwise."""
    for header in _SIGNATURE_HEADERS:
        value = request.headers.get(header)
        if value:
            return value
    return None


@router.get("")
async def crc(
    request: Request,
    crc_token: str = Query(""),
    nonce: str = Query(""),
):
    """X's challenge-response check; also re-run when a webhook is re-validated."""
    body = crc_response(settings.X_CLIENT_SECRET, crc_token, nonce, _signature(request))
    if body is None:
        logger.warning("X webhook CRC rejected")
        return Response(status_code=400, content="Invalid CRC request")
    return body


@router.post("")
async def ingress(request: Request, db: AsyncSession = Depends(get_db)):
    if not settings.TESTING:
        client_ip = get_client_ip(request)
        if not await rate_limit(
            f"x-webhook:{client_ip}",
            X_WEBHOOK_RATE_MAX,
            X_WEBHOOK_RATE_WINDOW_SECONDS,
        ):
            logger.warning("X webhook rate limited ip=%s", client_ip)
            return Response(
                status_code=429,
                content="Too many requests",
                headers={"Retry-After": str(X_WEBHOOK_RATE_WINDOW_SECONDS)},
            )

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
        return Response(status_code=413, content="Payload too large")
    from ....core.http import PayloadTooLarge, read_capped_body

    try:
        raw_body = await read_capped_body(request, MAX_BODY_BYTES)
    except PayloadTooLarge:
        return Response(status_code=413, content="Payload too large")

    if not verify_signature(settings.X_CLIENT_SECRET, raw_body, _signature(request)):
        logger.warning("X webhook signature rejected")
        return Response(status_code=403, content="Invalid signature")

    try:
        data = json.loads(raw_body or b"{}")
    except ValueError:
        return Response(status_code=400, content="Invalid JSON")

    events = data if isinstance(data, list) else [data]
    for event in events:
        envelope = event.get("data", event) if isinstance(event, dict) else {}
        event_uuid = str(envelope.get("event_uuid") or "")
        if not event_uuid:
            continue
        try:
            # Add inside the savepoint so a duplicate rolls the pending object
            # back too, leaving the session usable for the rest of the body.
            async with db.begin_nested():
                db.add(XWebhookEvent(
                    event_uuid=event_uuid,
                    event_type=str(envelope.get("event_type") or "unknown"),
                    payload=envelope,
                ))
                await db.flush()
        except IntegrityError:
            # X retried a delivery we already have; ack it and move on.
            continue
        await enqueue_event_in(
            db,
            "x.event",
            {"event_uuid": event_uuid},
            topic=X_EVENTS_TOPIC,
            dedupe_key=f"x:{event_uuid}",
        )
    await db.commit()
    return {"status": "ok"}

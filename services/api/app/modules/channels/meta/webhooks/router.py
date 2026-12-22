"""Central Meta webhook ingress: GET handshake + POST events.

Fast path only: verify -> persist raw -> enqueue -> 200. AI/automation
consumes the normalized events asynchronously (Phase 2).
"""
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .....config import settings
from .....core.deps import get_db
from .....modules.outbox.models import EventOutbox
from ....auth.rate_limit import rate_limit
from ....auth.router import get_client_ip
from ..models import MetaAsset, MetaConnection, MetaWebhookEvent
from . import parser as _parser
from .normalizer import normalize
from .verifier import MAX_BODY_BYTES, SIGNATURE_HEADER, verify_handshake, verify_signature

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/meta/webhooks", tags=["meta-webhooks"])

META_EVENTS_TOPIC = "meta-events"

# A post can carry many events, and Meta bursts during an outage recovery.
# This is a flood ceiling, not a per-event budget; Meta retries a 429.
META_WEBHOOK_RATE_MAX = 6000
META_WEBHOOK_RATE_WINDOW_SECONDS = 60


@router.get("")
async def verify(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
):
    challenge = verify_handshake(hub_mode, hub_verify_token, hub_challenge)
    if challenge is None:
        logger.warning("Meta webhook handshake rejected")
        return Response(status_code=403, content="Forbidden")
    return Response(content=challenge, media_type="text/plain")


@router.post("")
async def ingress(request: Request, db: AsyncSession = Depends(get_db)):
    # Signature checks protect authenticity, not availability: an unsigned
    # flood still costs a body read and an HMAC. The edge ceiling is generous
    # and fail-closed when Redis is unavailable, exactly like auth limits.
    if not settings.TESTING:
        client_ip = get_client_ip(request)
        if not await rate_limit(
            f"meta-webhook:{client_ip}",
            META_WEBHOOK_RATE_MAX,
            META_WEBHOOK_RATE_WINDOW_SECONDS,
        ):
            logger.warning("Meta webhook rate limited ip=%s", client_ip)
            return Response(
                status_code=429,
                content="Too many requests",
                headers={"Retry-After": str(META_WEBHOOK_RATE_WINDOW_SECONDS)},
            )

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
        return Response(status_code=413, content="Payload too large")
    raw_body = await request.body()
    if len(raw_body) > MAX_BODY_BYTES:
        return Response(status_code=413, content="Payload too large")

    if not verify_signature(raw_body, request.headers.get(SIGNATURE_HEADER)):
        logger.warning("Meta webhook signature rejected")
        return Response(status_code=403, content="Invalid signature")

    try:
        payload = json.loads(raw_body)
    except Exception:
        return Response(status_code=400, content="Invalid JSON")

    provider, raw_events = _parser.parse(payload)
    logger.info("Meta webhook provider=%s events=%d", provider, len(raw_events))
    if not raw_events and provider != "whatsapp":
        # A real payload (entry + changes) that parses to zero events means a
        # webhook shape the parser doesn't recognize yet — never silently 200
        # that; Meta delivered something we are dropping on the floor.
        _entry = (payload.get("entry") or [{}])[0]
        _changes = (_entry.get("changes") or [{}])
        _fields = [c.get("field") for c in _changes]
        logger.warning(
            "Meta webhook parsed to ZERO events provider=%s object=%s fields=%s body=%.2500s",
            provider, payload.get("object"), _fields, json.dumps(payload, default=str),
        )

    try:
        for raw in raw_events:
            await _store_event(db, provider, payload, raw)
        if raw_events:
            # One commit per webhook delivery instead of one per raw event.
            # Meta batches messages and status transitions; staging them on the
            # request session cuts the ingress commit round trips while the
            # per-event savepoints below keep a duplicate from discarding its
            # siblings. A failure rolls back the whole delivery so Meta's
            # retry re-processes it idempotently.
            await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"status": "ok", "events": len(raw_events)}


async def _store_event(
    db: AsyncSession, provider: str, payload: dict, raw: dict
) -> None:
    # ── Resolve tenant via our asset registry ──
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.provider == provider,
                MetaAsset.external_asset_id == (raw.get("external_asset_id") or ""),
            )
        )
    ).scalar_one_or_none()

    tenant_id = asset.tenant_id if asset else None
    connection_id = asset.connection_id if asset else None
    status = "received" if asset else "unresolved"

    # Edited comments reuse the comment id. The ledger dedupes on (provider,
    # external_event_id, event_type), so an edit would be swallowed as a
    # duplicate before the consumer saw the new text. Fingerprint the ledger
    # id only - the normalized envelope keeps the real comment id.
    external_id = str(raw.get("external_event_id") or "")
    ledger_external_id = external_id[:255]
    if raw.get("event_type") == "comment.received":
        fingerprint = hashlib.sha256(
            json.dumps(raw.get("data") or {}, sort_keys=True, default=str).encode()
        ).hexdigest()[:16]
        ledger_external_id = f"{external_id[:238]}#{fingerprint}"

    event_type_value = str(raw.get("event_type") or "unknown")
    row = MetaWebhookEvent(
        id=str(uuid.uuid4()),
        provider=provider if provider != "unknown" else "unknown",
        external_event_id=ledger_external_id,
        event_type=event_type_value,
        tenant_id=tenant_id,
        connection_id=connection_id,
        raw_payload=payload,
        status=status,
        occurred_at=_parse_dt(raw.get("occurred_at")),
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        # Replay / duplicate delivery: same (provider, event, type). The
        # savepoint rolled back only this insert, so sibling events staged
        # earlier in the same webhook batch stay in the caller's transaction.
        dup = (
            await db.execute(
                select(MetaWebhookEvent).where(
                    MetaWebhookEvent.provider == provider,
                    MetaWebhookEvent.external_event_id == ledger_external_id,
                    MetaWebhookEvent.event_type == event_type_value,
                )
            )
        ).scalar_one_or_none()
        if dup is not None and dup.status not in ("processed", "duplicate"):
            dup.status = "duplicate"
            db.add(dup)
            await db.flush()
        logger.info(
            "Meta webhook duplicate provider=%s event=%s",
            provider, ledger_external_id,
        )
        return

    if asset is not None:
        # Touch connection health + enqueue the normalized event for
        # async consumers. Request-scoped session: single local INSERT.
        conn = (
            await db.execute(
                select(MetaConnection).where(MetaConnection.id == connection_id)
            )
        ).scalar_one_or_none()
        if conn is not None:
            conn.last_webhook_received_at = datetime.now(timezone.utc)
            db.add(conn)
        normalized = normalize(
            raw, provider, tenant_id, connection_id,
            webhook_event_id=row.id,
        )
        db.add(
            EventOutbox(
                id=str(uuid.uuid4()),
                event_type=f"meta.{normalized['event_type']}",
                payload=normalized,
                topic=META_EVENTS_TOPIC,
            )
        )
    else:
        logger.warning(
            "Meta webhook unresolved asset provider=%s external=%s",
            provider, raw.get("external_asset_id"),
        )


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None

"""Bounded, idempotent operator replay for failed Meta DM events.

Dead/ambiguous ``meta.message.received`` outbox rows retain the original
normalized envelope. Replaying re-enqueues that exact payload through the same
idempotent consumer path: the old row is retired as ``recovered`` and a fresh
pending row is created with a stable ``dedupe_key`` so repeated/concurrent
clicks cannot produce duplicate deliveries. The batch is strictly bounded.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...outbox.models import EventOutbox
from ...outbox.service import enqueue_event_in
from .models import MetaWebhookEvent

logger = logging.getLogger(__name__)

MESSAGE_RECEIVED_EVENT_TYPE = "meta.message.received"
REPLAYABLE_STATUSES = ("dead", "ambiguous")
SUPPORTED_PROVIDERS = {"whatsapp", "instagram", "facebook"}
MAX_LIST_LIMIT = 100
MAX_REPLAY_BATCH = 100


def _event_out(row: EventOutbox) -> dict[str, Any]:
    payload = row.payload if isinstance(row.payload, dict) else {}
    return {
        "id": row.id,
        "status": row.status,
        "event_type": row.event_type,
        "provider": payload.get("provider"),
        "tenant_id": payload.get("tenant_id"),
        "external_asset_id": payload.get("external_asset_id"),
        "external_event_id": payload.get("external_event_id"),
        "occurred_at": payload.get("occurred_at"),
        "attempts": row.attempts,
        "last_error": row.last_error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_failed_message_events(
    db: AsyncSession,
    *,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List dead/ambiguous message.received events, newest first, bounded."""
    if status is not None and status not in REPLAYABLE_STATUSES:
        raise ValueError("status must be dead or ambiguous")
    bounded = max(1, min(int(limit), MAX_LIST_LIMIT))
    query = select(EventOutbox).where(
        EventOutbox.event_type == MESSAGE_RECEIVED_EVENT_TYPE,
        EventOutbox.status.in_(REPLAYABLE_STATUSES),
    )
    if status is not None:
        query = query.where(EventOutbox.status == status)
    rows = (
        await db.execute(
            query.order_by(EventOutbox.created_at.desc()).limit(bounded)
        )
    ).scalars().all()
    return [_event_out(row) for row in rows]


def _valid_message_envelope(payload: Any) -> bool:
    """Only the stored normalized message.received envelope is replayable."""
    return (
        isinstance(payload, dict)
        and payload.get("event_type") == "message.received"
        and payload.get("provider") in SUPPORTED_PROVIDERS
        and bool(payload.get("external_event_id"))
        and bool(payload.get("external_asset_id"))
        and isinstance(payload.get("payload"), dict)
    )


async def replay_failed_message_events(
    db: AsyncSession,
    *,
    ids: list[str] | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Re-enqueue dead/ambiguous events from their stored payload.

    Each old row can be replayed at most once: its status transitions
    dead/ambiguous -> recovered under a row lock, and the new row uses
    ``admin-replay:<old id>`` as its unique dedupe key.
    """
    bounded = max(1, min(int(limit), MAX_REPLAY_BATCH))
    query = select(EventOutbox).where(
        EventOutbox.event_type == MESSAGE_RECEIVED_EVENT_TYPE,
        EventOutbox.status.in_(REPLAYABLE_STATUSES),
    )
    if ids is not None:
        unique_ids = list(
            dict.fromkeys(str(item) for item in ids if str(item))
        )[:MAX_REPLAY_BATCH]
        if not unique_ids:
            return {"replayed": 0, "event_ids": [], "skipped": 0}
        query = query.where(EventOutbox.id.in_(unique_ids))
    rows = (
        await db.execute(
            query.order_by(EventOutbox.created_at)
            .limit(bounded)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()

    replayed_ids: list[str] = []
    skipped = 0
    for event in rows:
        payload = event.payload if isinstance(event.payload, dict) else None
        if not _valid_message_envelope(payload):
            skipped += 1
            continue
        claimed = await db.execute(
            update(EventOutbox)
            .where(
                EventOutbox.id == event.id,
                EventOutbox.status.in_(REPLAYABLE_STATUSES),
            )
            .values(status="recovered")
        )
        if not claimed.rowcount:
            skipped += 1
            continue
        try:
            new_id = await enqueue_event_in(
                db,
                event_type=event.event_type,
                payload=payload,
                topic=event.topic,
                dedupe_key=f"admin-replay:{event.id}",
            )
            webhook_event_id = payload.get("webhook_event_id")
            if webhook_event_id:
                await db.execute(
                    update(MetaWebhookEvent)
                    .where(
                        MetaWebhookEvent.id == webhook_event_id,
                        MetaWebhookEvent.status.in_(["rejected", "unresolved"]),
                    )
                    .values(status="received", error=None)
                )
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception("Admin replay failed for outbox event %s", event.id)
            skipped += 1
            continue
        replayed_ids.append(new_id)
        logger.info(
            "Admin replayed Meta event old=%s new=%s provider=%s",
            event.id, new_id, payload.get("provider"),
        )
    return {
        "replayed": len(replayed_ids),
        "event_ids": replayed_ids,
        "skipped": skipped,
    }

"""Foodics event worker: normalizes webhook deliveries from the outbox.

The ingress already stored the raw delivery and published ``{dedupe_key}`` to
``foodics-events``. This worker is the only place that interprets them:

- route the event to a tenant connection by Foodics' business reference
  (never create one from an event - the same rule as the Meta workers);
- normalize the documented payload shapes into a small, PII-light summary;
- mark the ledger row processed so a redelivery is a no-op.

Applying the data (order lookup, customer graph) reads these normalized rows,
so no event is ever dropped silently: unknown businesses stay in the ledger
with ``connection_id`` NULL and a warning.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ....database import async_session
from ...channels.service import encrypt_contact_phone, hash_contact_phone
from .models import FoodicsWebhookEvent, PosConnection

logger = logging.getLogger(__name__)

TOPIC = "foodics-events"
GROUP_ID = "foodics-events-worker"


def _decode_message(raw) -> dict | None:
    try:
        data = json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _phone_hash(dial_code, phone) -> str | None:
    """Hash of the E.164-ish digits, so a DM contact can be matched later.

    Only the hash and the encrypted value are stored - never the raw number.
    """
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if not digits:
        return None
    dial = "".join(ch for ch in str(dial_code or "") if ch.isdigit())
    full = f"{dial}{digits}" if dial and not digits.startswith(dial) else digits
    return hash_contact_phone(full)


def normalize(payload: dict) -> dict:
    """One Foodics webhook payload -> a small summary (no raw PII).

    Shapes follow the documented samples: order.* carry ``order`` (with
    ``branch`` and ``customer``), customer.* carry ``customer``, menu.updated
    carries ``entity`` {type, id}.
    """
    event = str(payload.get("event") or "unknown")
    business = payload.get("business") or {}
    out: dict = {
        "event": event,
        "business_ref": str(business.get("reference") or "") or None,
        "business_name": str(business.get("name") or "")[:200] or None,
        "timestamp": payload.get("timestamp"),
        "kind": "other",
    }
    order = payload.get("order")
    if isinstance(order, dict):
        branch = order.get("branch") or {}
        customer = order.get("customer") or {}
        out.update({
            "kind": "order",
            "order_id": str(order.get("id") or "") or None,
            "reference": str(order.get("reference") or "") or None,
            "number": order.get("number"),
            "status": order.get("status"),
            "delivery_status": order.get("delivery_status"),
            "total_price": order.get("total_price"),
            "business_date": order.get("business_date"),
            "opened_at": order.get("opened_at"),
            "closed_at": order.get("closed_at"),
            "updated_at": order.get("updated_at"),
            "branch_id": str(branch.get("id") or "") or None,
            "branch_name": str(branch.get("name") or "")[:200] or None,
            "customer_id": str(customer.get("id") or "") or None,
            "customer_phone_hash": _phone_hash(
                customer.get("dial_code"), customer.get("phone")
            ),
            "customer_phone": (
                encrypt_contact_phone(
                    str(customer.get("dial_code") or "")
                    + "".join(c for c in str(customer.get("phone") or "") if c.isdigit())
                )
                if customer.get("phone")
                else None
            ),
            "items": [
                {
                    "product_id": str(((p or {}).get("product") or {}).get("id") or ""),
                    "name": str(((p or {}).get("product") or {}).get("name") or "")[:200],
                    "quantity": (p or {}).get("quantity"),
                    "total_price": (p or {}).get("total_price"),
                }
                for p in (order.get("products") or [])
                if isinstance(p, dict)
            ][:50],
        })
        return out
    customer = payload.get("customer")
    if isinstance(customer, dict):
        out.update({
            "kind": "customer",
            "customer_id": str(customer.get("id") or "") or None,
            "name": str(customer.get("name") or "")[:200] or None,
            "order_count": customer.get("order_count"),
            "last_order_at": customer.get("last_order_at"),
            "is_loyalty_enabled": customer.get("is_loyalty_enabled"),
            "phone_hash": _phone_hash(customer.get("dial_code"), customer.get("phone")),
            "phone": (
                encrypt_contact_phone(
                    str(customer.get("dial_code") or "")
                    + "".join(c for c in str(customer.get("phone") or "") if c.isdigit())
                )
                if customer.get("phone")
                else None
            ),
        })
        return out
    entity = payload.get("entity")
    if isinstance(entity, dict):
        out.update({
            "kind": "menu",
            "entity_type": str(entity.get("type") or "") or None,
            "entity_id": str(entity.get("id") or "") or None,
        })
    return out


async def route_connection(db, business_ref: str | None) -> PosConnection | None:
    """The tenant connection that owns this Foodics business, if any."""
    if not business_ref:
        return None
    rows = (
        await db.execute(
            select(PosConnection)
            .where(PosConnection.provider == "foodics")
            .where(PosConnection.status != "revoked")
        )
    ).scalars().all()
    for row in rows:
        if str(row.business_id or "") == business_ref:
            return row
        if str((row.metadata_json or {}).get("business_reference") or "") == business_ref:
            return row
    return None


async def process_event(db, dedupe_key: str) -> None:
    """Route + normalize one delivery (idempotent)."""
    row = (
        await db.execute(
            select(FoodicsWebhookEvent).where(
                FoodicsWebhookEvent.dedupe_key == dedupe_key
            )
        )
    ).scalar_one_or_none()
    if row is None or row.processed_at is not None:
        return

    payload = row.payload or {}
    summary = normalize(payload)
    connection = await route_connection(db, summary.get("business_ref"))
    if connection is None:
        # Kept in the ledger for support, never applied to another tenant.
        logger.warning(
            "Foodics event without a tenant connection business_ref=%s event=%s",
            summary.get("business_ref"),
            summary.get("event"),
        )
    else:
        row.connection_id = connection.id
        connection.last_sync_at = datetime.now(timezone.utc)
        if summary.get("kind") == "order":
            # The order cache is what the DM reply reads, so it is updated in
            # the same transaction that marks the event processed.
            from .context import _upsert_order

            await _upsert_order(db, connection, summary)
        elif summary.get("kind") == "customer":
            from .context import _upsert_customer

            await _upsert_customer(db, connection, summary)
    row.normalized = summary
    row.processed_at = datetime.now(timezone.utc)
    await db.commit()


async def run_foodics_events_worker() -> None:
    """Consume the Foodics events stream until cancelled."""
    from ...kafka import client as kafka_client

    while True:
        consumer = None
        try:
            if not kafka_client.is_kafka_available(GROUP_ID):
                await asyncio.sleep(5)
                continue
            consumer = await kafka_client.create_consumer(
                GROUP_ID, [TOPIC], max_poll_records=1,
            )
            async for msg in consumer:
                envelope = _decode_message(msg.value)
                if envelope is None:
                    await consumer.commit()
                    continue
                key = str((envelope.get("payload") or {}).get("dedupe_key") or "")
                if not key:
                    await consumer.commit()
                    continue
                async with async_session() as db:
                    try:
                        await process_event(db, key)
                    except Exception:  # noqa: BLE001 - the ledger row retries
                        logger.exception("foodics event failed; outbox retries")
                await consumer.commit()
        except asyncio.CancelledError:
            if consumer is not None:
                await consumer.stop()
            raise
        except Exception:  # noqa: BLE001
            logger.exception("foodics events consumer failed - re-creating")
            kafka_client.mark_kafka_unavailable(GROUP_ID)
            if consumer is not None:
                try:
                    await consumer.stop()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(5)

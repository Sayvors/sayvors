"""Order Lens: the customer's recent Foodics orders as prompt context.

Orders are cached locally (``pos_orders``) from webhooks and a bounded
backfill, matched to an inbound contact by a hash of their phone - the raw
number never leaves the message row's encrypted column.

The rendered block is data, not instructions: like every knowledge source it
tells the model what is true and leaves the judgement to the prompt policy.
It is bounded (a few orders, few items) so a long history cannot flood the
context window.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .client import FoodicsAuthError, FoodicsClient, FoodicsError, FoodicsRateLimited
from .models import PosConnection, PosOrder
from .service import mark_needs_reauth

logger = logging.getLogger(__name__)

MAX_ORDERS = 5
MAX_ITEMS = 8
LOOKBACK_DAYS = 30


def _phone_hash(contact: str | None) -> str | None:
    """Hash of the contact's digits, the same key the events worker stores."""
    from ...channels.service import hash_contact_phone

    digits = "".join(ch for ch in str(contact or "") if ch.isdigit())
    if len(digits) < 6:
        return None
    return hash_contact_phone(digits)


def _short_date(value: str | None) -> str:
    text = str(value or "")
    return text[:10] if text else ""


def render_orders(orders: list[PosOrder]) -> str:
    """The prompt block. Empty when there is nothing to say."""
    if not orders:
        return ""
    lines: list[str] = []
    for order in orders[:MAX_ORDERS]:
        items = [
            f"{int(i.get('quantity') or 1)}x {str(i.get('name') or '')[:60]}"
            for i in (order.items or [])[:MAX_ITEMS]
            if isinstance(i, dict) and i.get("name")
        ]
        parts = [
            f"Order {order.reference or order.number or order.foodics_order_id[:8]}",
            f"branch: {order.branch_name}" if order.branch_name else "",
            f"status: {order.status}" if order.status else "",
            f"delivery: {order.delivery_status}" if order.delivery_status else "",
            f"total: {order.total_price}" if order.total_price is not None else "",
            f"date: {_short_date(order.business_date or order.opened_at)}"
            if (order.business_date or order.opened_at) else "",
            f"items: {', '.join(items)}" if items else "",
        ]
        lines.append(" | ".join(p for p in parts if p))
    return (
        "RECENT FOODICS ORDERS for this customer (data from the restaurant's "
        "POS - state only what it says, never invent a status):\n"
        + "\n".join(f"- {line}" for line in lines)
    )


async def orders_block(db, *, tenant_id: str, contact: str | None) -> str:
    """The customer's recent orders at this tenant's Foodics business.

    Best effort: no connection, no phone, no orders or any failure renders
    nothing (an empty block is never an error to the reply).
    """
    phone_hash = _phone_hash(contact)
    if not phone_hash:
        return ""
    try:
        connection = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == tenant_id,
                    PosConnection.provider == "foodics",
                    PosConnection.status == "active",
                )
            )
        ).scalar_one_or_none()
        if connection is None:
            return ""
        rows = (
            await db.execute(
                select(PosOrder)
                .where(
                    PosOrder.connection_id == connection.id,
                    PosOrder.customer_phone_hash == phone_hash,
                )
                .order_by(PosOrder.opened_at.desc().nullslast(), PosOrder.updated_at.desc())
                .limit(MAX_ORDERS)
            )
        ).scalars().all()
        return render_orders(list(rows))
    except Exception as e:  # noqa: BLE001 - never cost the reply
        logger.warning("Foodics orders context skipped tenant=%s: %s", tenant_id, e)
        return ""


async def _upsert_order(db, connection: PosConnection, summary: dict) -> bool:
    """Insert/update one order from a normalized event. False = unchanged."""
    order_id = str(summary.get("order_id") or "")
    if not order_id:
        return False
    row = (
        await db.execute(
            select(PosOrder).where(
                PosOrder.connection_id == connection.id,
                PosOrder.foodics_order_id == order_id,
            )
        )
    ).scalar_one_or_none()
    facts = {
        "reference": summary.get("reference"),
        "number": str(summary.get("number") or "")[:16] or None,
        "branch_id": summary.get("branch_id"),
        "branch_name": summary.get("branch_name"),
        "status": str(summary.get("status") or "")[:24] or None,
        "delivery_status": str(summary.get("delivery_status") or "")[:24] or None,
        "total_price": summary.get("total_price"),
        "business_date": str(summary.get("business_date") or "")[:10] or None,
        "customer_id": summary.get("customer_id"),
        "customer_phone_hash": summary.get("customer_phone_hash"),
        "items": summary.get("items") or [],
        "opened_at": str(summary.get("opened_at") or "")[:32] or None,
        "closed_at": str(summary.get("closed_at") or "")[:32] or None,
        "provider_updated_at": str(summary.get("updated_at") or "")[:32] or None,
    }
    if row is None:
        db.add(
            PosOrder(
                connection_id=connection.id, foodics_order_id=order_id, **facts
            )
        )
        await db.flush()
        return True
    changed = False
    for key, value in facts.items():
        # A sparse update event must not erase what we already know.
        if value in (None, "", []) and getattr(row, key) not in (None, "", []):
            continue
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed = True
    await db.flush()
    return changed


async def _upsert_customer(db, connection: PosConnection, summary: dict) -> bool:
    """Insert/update one Foodics customer from a normalized event."""
    from .models import PosCustomer

    customer_id = str(summary.get("customer_id") or "")
    if not customer_id:
        return False
    row = (
        await db.execute(
            select(PosCustomer).where(
                PosCustomer.connection_id == connection.id,
                PosCustomer.foodics_customer_id == customer_id,
            )
        )
    ).scalar_one_or_none()
    facts = {
        "name": str(summary.get("name") or "")[:200] or None,
        "phone_hash": summary.get("phone_hash"),
        "order_count": summary.get("order_count"),
        "last_order_at": str(summary.get("last_order_at") or "")[:32] or None,
        "loyalty_enabled": bool(summary.get("is_loyalty_enabled")),
        "loyalty_points": summary.get("loyalty_points"),
        "provider_updated_at": str(summary.get("updated_at") or "")[:32] or None,
    }
    if row is None:
        db.add(PosCustomer(connection_id=connection.id, foodics_customer_id=customer_id, **facts))
        await db.flush()
        return True
    changed = False
    for key, value in facts.items():
        # A sparse event never erases what we know (same rule as orders).
        if value in (None, "") and getattr(row, key) not in (None, ""):
            continue
        if key == "loyalty_enabled" and not value and getattr(row, key):
            continue
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed = True
    await db.flush()
    return changed


def render_customer(row) -> str:
    """The guest block for the prompt. Empty for a nameless, orderless row."""
    if row is None:
        return ""
    facts = []
    if row.order_count is not None:
        facts.append(f"{int(row.order_count)} order(s) so far")
    if row.last_order_at:
        facts.append(f"last order {str(row.last_order_at)[:10]}")
    if row.loyalty_enabled:
        points = (
            f" with {row.loyalty_points:g} points" if row.loyalty_points is not None else ""
        )
        facts.append(f"loyalty member{points}")
    if not row.name and not facts:
        return ""
    who = row.name or "a returning customer"
    return (
        f"FOODICS GUEST (this customer, from the restaurant's POS - data only, "
        f"never invent details): {who}"
        + (f" | {', '.join(facts)}" if facts else "")
    )


async def customer_block(db, *, tenant_id: str, contact: str | None) -> str:
    """The Foodics guest profile for this contact, or "" (best effort)."""
    from .models import PosCustomer

    phone_hash = _phone_hash(contact)
    if not phone_hash:
        return ""
    try:
        connection = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == tenant_id,
                    PosConnection.provider == "foodics",
                    PosConnection.status == "active",
                )
            )
        ).scalar_one_or_none()
        if connection is None:
            return ""
        row = (
            await db.execute(
                select(PosCustomer)
                .where(
                    PosCustomer.connection_id == connection.id,
                    PosCustomer.phone_hash == phone_hash,
                )
                .order_by(PosCustomer.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return render_customer(row)
    except Exception as e:  # noqa: BLE001 - never cost the reply
        logger.warning("Foodics guest context skipped tenant=%s: %s", tenant_id, e)
        return ""


async def backfill_orders(
    db,
    connection: PosConnection,
    *,
    client: FoodicsClient | None = None,
    max_pages: int = 3,
) -> dict:
    """Pull recent orders into the cache (bounded, rate-limited).

    The documented orders resource is paged; the exact filter syntax is not
    pinned in this code yet, so no invented filters are sent - the caller can
    pass Foodics' own params once the sandbox shows them.
    """
    from ...channels.service import decrypt_token

    totals = {"orders": 0, "written": 0}
    if client is None:
        token = decrypt_token(connection.access_token) if connection.access_token else ""
        if not token:
            raise FoodicsAuthError(401, "no stored token")
        client = FoodicsClient(token)
    params: dict = {}
    for _ in range(max_pages):
        page = await client.orders(**params)
        data = [o for o in (page.get("data") or []) if isinstance(o, dict)]
        for order in data:
            summary = _order_summary(order)
            totals["orders"] += 1
            if await _upsert_order(db, connection, summary):
                totals["written"] += 1
        meta = page.get("meta") or {}
        current = int(meta.get("current_page") or 1)
        last = int(meta.get("last_page") or current)
        if current >= last or not data:
            break
        params["page"] = current + 1
    await db.commit()
    return totals


def _order_summary(order: dict) -> dict:
    """The same shape the events worker normalizes (one source of truth)."""
    from .events_worker import normalize

    return normalize({"event": "order.backfill", "order": order})


async def sync_orders_connection(db, connection: PosConnection) -> dict:
    """Backfill one connection with its lifecycle handled."""
    try:
        return await backfill_orders(db, connection)
    except FoodicsAuthError as e:
        await mark_needs_reauth(db, connection, str(e))
        return {"error": "needs_reauth"}
    except FoodicsRateLimited as e:
        logger.info(
            "Foodics order backfill rate limited connection=%s retry=%ss",
            connection.id, e.retry_after,
        )
        return {"error": "rate_limited"}
    except FoodicsError as e:
        logger.warning("Foodics order backfill failed connection=%s: %s", connection.id, e)
        return {"error": f"foodics_{e.status}"}

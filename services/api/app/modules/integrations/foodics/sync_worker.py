"""Menu mirror: Foodics products -> the Sayvors catalog.

Bounded by design: a page cap per pass, the per-connection 90/min window, and
a payload hash so an unchanged product costs no write. A pass that did not
read every page never deactivates anything - a rate-limited run must not empty
a tenant's catalog.

The tenant's visibility choice is respected: a synced update refreshes the
facts Foodics owns (name, price, availability) but never flips ``active`` back
on after a tenant hid an item.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from ....database import async_session
from . import ratelimit
from .client import FoodicsAuthError, FoodicsClient, FoodicsRateLimited
from .models import PosConnection, PosProductLink
from .service import mark_needs_reauth

logger = logging.getLogger(__name__)

SYNC_INTERVAL_SECONDS = 15 * 60
# Five pages x 90/min is far inside Foodics' limit and bounds one pass.
MAX_PRODUCT_PAGES = 5

_FACT_KEYS = (
    "id", "name", "name_localized", "description", "sku", "price", "image",
    "is_active", "is_ready", "deleted_at", "updated_at",
)


def _payload_hash(product: dict) -> str:
    payload = {key: product.get(key) for key in _FACT_KEYS}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()


def _available(product: dict) -> bool:
    return (
        bool(product.get("is_active", True))
        and bool(product.get("is_ready", True))
        and not product.get("deleted_at")
    )


async def _upsert_product(db, connection: PosConnection, product: dict) -> str:
    """created | updated | skipped for one Foodics product."""
    from ...catalog.models import CatalogItem

    product_id = str(product.get("id") or "")
    digest = _payload_hash(product)
    link = (
        await db.execute(
            select(PosProductLink).where(
                PosProductLink.connection_id == connection.id,
                PosProductLink.foodics_product_id == product_id,
            )
        )
    ).scalar_one_or_none()
    if link is not None and link.catalog_item_id and link.payload_hash == digest:
        return "skipped"

    item = (
        await db.get(CatalogItem, link.catalog_item_id)
        if link is not None and link.catalog_item_id
        else None
    )
    available = _available(product)
    price = product.get("price")
    facts = {
        "name": str(product.get("name") or product.get("name_localized") or product_id)[:200],
        "description": str(product.get("description") or "")[:2000] or None,
        "sku": str(product.get("sku") or "")[:80] or None,
        "price": float(price) if price is not None else None,
        "image_url": str(product.get("image") or "")[:1000] or None,
        "in_stock": available,
        "availability_note": None if available else "Unavailable in Foodics",
    }
    created = False
    if item is None:
        item = CatalogItem(
            id=str(uuid.uuid4()),
            tenant_id=connection.tenant_id,
            active=True,
            **facts,
        )
        db.add(item)
        await db.flush()
        created = True
    else:
        for key, value in facts.items():
            setattr(item, key, value)

    if link is None:
        link = PosProductLink(
            connection_id=connection.id, foodics_product_id=product_id
        )
        db.add(link)
    link.catalog_item_id = item.id
    link.payload_hash = digest
    link.foodics_updated_at = str(product.get("updated_at") or "")[:64] or None
    category = product.get("category")
    link.foodics_category = (
        str((category or {}).get("name") or "")[:200] or None
        if isinstance(category, dict)
        else None
    )
    await db.flush()
    return "created" if created else "updated"


async def sync_menu(
    db,
    connection: PosConnection,
    *,
    client: FoodicsClient | None = None,
    max_pages: int = MAX_PRODUCT_PAGES,
) -> dict:
    """Mirror one connection's menu; returns counters."""
    from ...catalog.models import CatalogItem
    from ...channels.service import decrypt_token

    totals = {"products": 0, "created": 0, "updated": 0, "skipped": 0, "deactivated": 0}
    if client is None:
        token = decrypt_token(connection.access_token) if connection.access_token else ""
        if not token:
            raise FoodicsAuthError(401, "no stored token")
        client = FoodicsClient(token)

    seen: set[str] = set()
    complete = False
    params: dict = {}
    for _ in range(max_pages):
        if not await ratelimit.acquire(connection.id):
            break
        page = await client.products(**params)
        data = [p for p in (page.get("data") or []) if isinstance(p, dict)]
        for product in data:
            product_id = str(product.get("id") or "")
            if not product_id:
                continue
            seen.add(product_id)
            totals["products"] += 1
            totals[await _upsert_product(db, connection, product)] += 1
        meta = page.get("meta") or {}
        current = int(meta.get("current_page") or 1)
        last = int(meta.get("last_page") or current)
        if current >= last or not data:
            complete = True
            break
        params["page"] = current + 1

    if complete:
        # Only a full pass may retire products: a partial one saw too little.
        links = (
            await db.execute(
                select(PosProductLink).where(
                    PosProductLink.connection_id == connection.id
                )
            )
        ).scalars().all()
        for link in links:
            if link.foodics_product_id in seen or not link.catalog_item_id:
                continue
            item = await db.get(CatalogItem, link.catalog_item_id)
            if item is None:
                continue
            if item.active or item.in_stock:
                item.in_stock = False
                item.active = False
                item.availability_note = "Removed from Foodics"
                totals["deactivated"] += 1

    connection.last_sync_at = datetime.now(timezone.utc)
    connection.last_error = None
    await db.commit()
    return totals


async def sync_connection(
    db, connection: PosConnection, *, client: FoodicsClient | None = None
) -> dict:
    """One connection with its lifecycle handled.

    A revoked token parks the connection (needs_reauth) instead of retrying
    forever; a rate limit ends the pass quietly - the next one resumes.
    ``client`` is injectable so tests never open a socket.
    """
    try:
        return await sync_menu(db, connection, client=client)
    except FoodicsAuthError as e:
        await mark_needs_reauth(db, connection, str(e))
        return {"error": "needs_reauth"}
    except FoodicsRateLimited as e:
        logger.info(
            "Foodics menu sync rate limited connection=%s retry=%ss",
            connection.id, e.retry_after,
        )
        return {"error": "rate_limited"}


async def run_foodics_sync_worker() -> None:
    """Refresh every active connection's menu on a cadence."""
    while True:
        try:
            async with async_session() as db:
                connections = (
                    await db.execute(
                        select(PosConnection).where(PosConnection.status == "active")
                    )
                ).scalars().all()
                for connection in connections:
                    try:
                        totals = await sync_connection(db, connection)
                        logger.info(
                            "Foodics menu sync connection=%s %s", connection.id, totals
                        )
                    except Exception as e:  # noqa: BLE001 - one connection must not stop the rest
                        logger.warning(
                            "Foodics menu sync failed connection=%s: %s", connection.id, e
                        )
                        await db.rollback()
        except Exception:  # noqa: BLE001 - the loop must survive
            logger.exception("Foodics sync worker failed")
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)

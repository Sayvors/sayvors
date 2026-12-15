"""Foodics connect lifecycle: start, complete, disconnect, reauth.

Same rules as every other provider connect in this repo: the state is opaque,
stored hashed, bound to the tenant server-side, single-use and expiring, and
the callback must also present the initiating browser's cookie. The access
token is encrypted with the channel key before it touches the database.
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...channels.oauth_binding import matches, new_binding
from ...channels.service import decrypt_token, encrypt_token
from ....config import settings
from . import oauth
from .models import FoodicsOAuthTransaction, PosBranchLink, PosConnection, PosProductLink

logger = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
# Consumed transactions are audit history only; keep the table bounded.
TRANSACTION_RETENTION = timedelta(days=1)
PROVIDER = "foodics"


class FoodicsConnectError(ValueError):
    """The connect request cannot be honoured (disabled, bad state, mismatch)."""


def _state_hash(state: str) -> str:
    return sha256(state.encode()).hexdigest()


def _as_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def start_connect(db: AsyncSession, tenant_id: str) -> tuple[str, str]:
    """Create a one-time OAuth transaction; returns (authorize URL, nonce).

    The nonce goes into the initiating browser's cookie (the router sets it);
    only its hash is stored, so a state planted on another browser cannot
    complete.
    """
    if not settings.FOODICS_CONNECT_ENABLED:
        raise FoodicsConnectError("Foodics connections are paused")
    if not settings.FOODICS_CLIENT_ID or not settings.FOODICS_CLIENT_SECRET:
        raise FoodicsConnectError("Foodics app credentials are not configured")

    now = datetime.now(timezone.utc)
    await db.execute(
        delete(FoodicsOAuthTransaction).where(
            FoodicsOAuthTransaction.expires_at < now - TRANSACTION_RETENTION
        )
    )
    state = secrets.token_urlsafe(32)
    nonce, browser_hash = new_binding()
    db.add(FoodicsOAuthTransaction(
        tenant_id=tenant_id,
        state_hash=_state_hash(state),
        browser_hash=browser_hash,
        expires_at=now + STATE_TTL,
    ))
    await db.commit()
    logger.info("Foodics connect started tenant=%s", tenant_id)
    return oauth.authorize_url(state), nonce


async def consume_transaction(
    db: AsyncSession, state: str | None
) -> FoodicsOAuthTransaction | None:
    """Atomically claim a pending, unexpired state (one-time use).

    A conditional UPDATE, not SELECT-then-UPDATE: two concurrent callbacks
    with the same state can never both win, on Postgres or SQLite.
    """
    if not state:
        return None
    state_hash = _state_hash(state)
    now = datetime.now(timezone.utc)
    claimed = await db.execute(
        update(FoodicsOAuthTransaction)
        .where(
            FoodicsOAuthTransaction.state_hash == state_hash,
            FoodicsOAuthTransaction.status == "pending",
        )
        .values(status="completed")
    )
    await db.commit()
    if (claimed.rowcount or 0) == 0:
        logger.warning("Foodics OAuth state rejected")
        return None
    row = (
        await db.execute(
            select(FoodicsOAuthTransaction).where(
                FoodicsOAuthTransaction.state_hash == state_hash,
                FoodicsOAuthTransaction.status == "completed",
            )
        )
    ).scalar_one_or_none()
    if row is None:  # pragma: no cover - just updated
        return None
    if (_as_aware(row.expires_at) or now) <= now:
        row.status = "expired"
        await db.commit()
        logger.warning("Foodics OAuth state expired")
        return None
    return row


async def complete_connect(
    db: AsyncSession,
    *,
    state: str,
    code: str,
    browser_nonce: str | None,
    connected_by: str | None = None,
) -> PosConnection:
    """Claim the state, exchange the code and upsert the tenant connection."""
    row = await consume_transaction(db, state)
    if row is None:
        raise FoodicsConnectError("Invalid or expired Foodics connect request")
    if not matches(row.browser_hash, browser_nonce):
        logger.warning("Foodics OAuth state rejected: browser binding mismatch")
        raise FoodicsConnectError("Invalid or expired Foodics connect request")

    tokens = await oauth.exchange_code(code)
    token = str(tokens.get("access_token") or "")
    if not token:
        raise oauth.FoodicsOAuthError(502, "token response had no access_token")

    connection = (
        await db.execute(
            select(PosConnection).where(
                PosConnection.tenant_id == row.tenant_id,
                PosConnection.provider == PROVIDER,
            )
        )
    ).scalar_one_or_none()
    if connection is None:
        connection = PosConnection(
            tenant_id=row.tenant_id,
            provider=PROVIDER,
            access_token=encrypt_token(token),
            status="active",
            connected_by=connected_by,
        )
        db.add(connection)
    else:
        # Reconnect heals a needs_reauth/revoked row in place (same id, so
        # branch links and history survive).
        connection.access_token = encrypt_token(token)
        connection.status = "active"
        connection.last_error = None

    # Whoami is the connect-time identity: the business id/name and the
    # reference webhooks are routed by. Best effort - a successful connect is
    # never undone by a failed read.
    try:
        from .client import FoodicsClient

        identity = await FoodicsClient(token).whoami()
        business = identity.get("business") or {}
        if isinstance(business, dict) and business:
            connection.business_id = str(business.get("id") or "")[:64] or None
            connection.business_name = str(business.get("name") or "")[:200] or None
            meta = dict(connection.metadata_json or {})
            if business.get("reference") is not None:
                meta["business_reference"] = str(business.get("reference"))[:64]
            if business.get("country_iso_code"):
                meta["country"] = str(business["country_iso_code"])[:8]
            connection.metadata_json = meta
            if business.get("is_blocked"):
                connection.last_error = "Foodics reports this business as blocked"
        scopes = identity.get("scopes")
        if isinstance(scopes, list):
            connection.scopes = [str(s)[:60] for s in scopes][:50]
    except Exception as e:  # noqa: BLE001 - connect already succeeded
        logger.warning("Foodics whoami failed after connect: %s", e)

    await db.commit()
    await db.refresh(connection)
    logger.info(
        "Foodics connect completed tenant=%s connection=%s",
        row.tenant_id,
        connection.id,
    )
    return connection


async def list_connections(db: AsyncSession, tenant_id: str) -> list[PosConnection]:
    return list(
        (
            await db.execute(
                select(PosConnection)
                .where(
                    PosConnection.tenant_id == tenant_id,
                    PosConnection.provider == PROVIDER,
                )
                .order_by(PosConnection.created_at)
            )
        ).scalars().all()
    )


async def disconnect(
    db: AsyncSession, tenant_id: str, connection_id: str
) -> bool:
    """Revoke the token at Foodics (best effort) and purge the local row."""
    connection = (
        await db.execute(
            select(PosConnection).where(
                PosConnection.id == connection_id,
                PosConnection.tenant_id == tenant_id,
                PosConnection.provider == PROVIDER,
            )
        )
    ).scalar_one_or_none()
    if connection is None:
        return False
    token = decrypt_token(connection.access_token) if connection.access_token else ""
    # The mirrored catalog items must not outlive the connection: the
    # assistant quotes catalog rows as live prices, so a disconnected POS
    # retires exactly the items it mirrored (manual items are untouched).
    from ...catalog.models import CatalogItem

    mirrored = (
        await db.execute(
            select(PosProductLink.catalog_item_id).where(
                PosProductLink.connection_id == connection.id,
                PosProductLink.catalog_item_id.isnot(None),
            )
        )
    ).scalars().all()
    if mirrored:
        await db.execute(
            update(CatalogItem)
            .where(CatalogItem.id.in_(mirrored))
            .values(
                active=False,
                in_stock=False,
                availability_note="Foodics disconnected",
            )
        )
    try:
        revoked = await oauth.revoke_token(token)
        if not revoked:
            logger.warning(
                "Foodics token revoke refused connection=%s; purging locally",
                connection_id,
            )
    except Exception as e:  # noqa: BLE001 - local purge is what matters
        logger.warning("Foodics token revoke failed connection=%s: %s", connection_id, e)
    await db.delete(connection)
    await db.commit()
    return True


async def mark_needs_reauth(
    db: AsyncSession, connection: PosConnection, error: str
) -> None:
    """A 401/403 from Foodics means the merchant revoked us; stop retrying."""
    connection.status = "needs_reauth"
    connection.last_error = error[:500]
    await db.commit()


# ── Branches (F4) ────────────────────────────────────────────────────────

# One Foodics page is plenty for most restaurants; the cap keeps a huge
# account from turning one hub click into an unbounded crawl.
BRANCH_PAGES_MAX = 5


async def _connection(db: AsyncSession, tenant_id: str) -> PosConnection | None:
    return (
        await db.execute(
            select(PosConnection).where(
                PosConnection.tenant_id == tenant_id,
                PosConnection.provider == PROVIDER,
            )
        )
    ).scalar_one_or_none()


async def list_branches(
    db: AsyncSession, tenant_id: str
) -> tuple[PosConnection | None, list[dict]]:
    """Foodics branches with our mapping attached, or ([], no connection).

    A revoked token flips the connection to needs_reauth and surfaces as a
    FoodicsConnectError so the UI says "reconnect", not "empty list".
    """
    from .client import FoodicsAuthError, FoodicsClient, FoodicsError

    connection = await _connection(db, tenant_id)
    if connection is None:
        return None, []
    token = decrypt_token(connection.access_token) if connection.access_token else ""
    if not token:
        await mark_needs_reauth(db, connection, "no stored token")
        raise FoodicsConnectError("Foodics access was revoked; reconnect it.")
    client = FoodicsClient(token)
    rows: list[dict] = []
    params: dict = {}
    try:
        for _ in range(BRANCH_PAGES_MAX):
            page = await client.branches(**params)
            data = page.get("data") or []
            rows.extend(
                {
                    "id": str(b.get("id") or b.get("uuid") or ""),
                    "name": str(b.get("name") or b.get("name_localized") or ""),
                    "reference": str(b.get("reference") or "") or None,
                    "phone": str(b.get("phone") or "") or None,
                }
                for b in data
                if isinstance(b, dict)
            )
            meta = page.get("meta") or {}
            current = int(meta.get("current_page") or 1)
            last = int(meta.get("last_page") or current)
            if current >= last or not data:
                break
            params["page"] = current + 1
    except FoodicsAuthError as e:
        await mark_needs_reauth(db, connection, str(e))
        raise FoodicsConnectError("Foodics access was revoked; reconnect it.") from e
    except FoodicsError as e:
        raise FoodicsConnectError(f"Foodics could not list branches ({e.status}).") from e

    links = {
        link.foodics_branch_id: link
        for link in (
            await db.execute(
                select(PosBranchLink).where(PosBranchLink.connection_id == connection.id)
            )
        ).scalars().all()
    }
    for row in rows:
        link = links.get(row["id"])
        row["channel_id"] = link.channel_id if link else None
    return connection, rows


async def list_products(
    db: AsyncSession, tenant_id: str, *, search: str | None = None, limit: int = 200
) -> list[dict]:
    """Synced Foodics products (from the mirror links), grouped-friendly.

    Reads our catalog, never Foodics: the hub stays fast and works offline.
    """
    from ...catalog.models import CatalogItem

    connection = await _connection(db, tenant_id)
    if connection is None:
        return []
    stmt = (
        select(PosProductLink, CatalogItem)
        .join(CatalogItem, CatalogItem.id == PosProductLink.catalog_item_id)
        .where(PosProductLink.connection_id == connection.id)
        .order_by(PosProductLink.foodics_category, CatalogItem.name)
        .limit(max(1, min(limit, 500)))
    )
    if search and search.strip():
        stmt = stmt.where(CatalogItem.name.ilike(f"%{search.strip()}%"))
    rows = (await db.execute(stmt)).all()
    return [
        {
            "foodics_product_id": link.foodics_product_id,
            "name": item.name,
            "category": link.foodics_category,
            "price": float(item.price) if item.price is not None else None,
            "currency": item.currency,
            "in_stock": bool(item.in_stock),
            "active": bool(item.active),
            "updated_at": link.foodics_updated_at,
        }
        for link, item in rows
    ]


async def menu_groups(db: AsyncSession, tenant_id: str) -> list[dict]:
    """The synced menu grouped by Foodics category (uncategorised last)."""
    products = await list_products(db, tenant_id, limit=500)
    groups: dict[str, list[dict]] = {}
    for product in products:
        key = product["category"] or "Other"
        groups.setdefault(key, []).append(product)
    return [
        {"category": category, "items": items}
        for category, items in sorted(
            groups.items(), key=lambda pair: (pair[0] == "Other", pair[0].lower())
        )
    ]


async def save_branch_mapping(
    db: AsyncSession,
    tenant_id: str,
    *,
    foodics_branch_id: str,
    branch_name: str | None,
    channel_id: str | None,
) -> PosBranchLink:
    """Map (or unmap, with channel_id None) one branch to an owned location."""
    from ...channels.models import Channel

    branch_id = (foodics_branch_id or "").strip()[:64]
    if not branch_id:
        raise ValueError("branch id is required")
    connection = await _connection(db, tenant_id)
    if connection is None:
        raise FoodicsConnectError("Foodics is not connected.")
    if channel_id:
        # Never trust the id from the client: it must be THIS tenant's
        # Google location channel.
        owned = (
            await db.execute(
                select(Channel.id).where(
                    Channel.id == channel_id,
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                )
            )
        ).scalar_one_or_none()
        if owned is None:
            raise ValueError("Location not found")
    link = (
        await db.execute(
            select(PosBranchLink).where(
                PosBranchLink.connection_id == connection.id,
                PosBranchLink.foodics_branch_id == branch_id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        link = PosBranchLink(
            connection_id=connection.id,
            foodics_branch_id=branch_id,
        )
        db.add(link)
    link.foodics_branch_name = (branch_name or None)
    link.channel_id = channel_id or None
    await db.commit()
    await db.refresh(link)
    return link

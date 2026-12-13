"""X connection lifecycle: OAuth transactions, Channel persistence, refresh.

One rule everywhere: the browser is never trusted for identity. The ``state``
is opaque, stored hashed, bound to a tenant server-side, single-use and
expiring; tokens are encrypted with the same channel key as every other
platform.
"""
from __future__ import annotations

import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ....config import settings
from ..models import Channel, XOAuthTransaction
from ..service import decrypt_token, encrypt_token
from . import oauth
from .client import XClient

logger = logging.getLogger(__name__)

# A connect is a two-minute user detour; 10 minutes is generous and bounds how
# long a leaked state stays useful.
STATE_TTL = timedelta(minutes=10)
# Refresh slightly before expiry so a call cannot race the two-hour deadline.
REFRESH_SKEW = timedelta(minutes=5)
# X's documented default when a token response omits expires_in.
DEFAULT_TOKEN_SECONDS = 7200
# Keep the transaction table bounded; consumed rows are only audit history.
TRANSACTION_RETENTION = timedelta(days=1)


class XConnectError(ValueError):
    """The connect request cannot be honoured (disabled, invalid state)."""


class XAccountInUseError(XConnectError):
    """This X account already belongs to another Sayvors workspace.

    Webhook routing is by X user id alone, so one X account can only be
    owned by one workspace; a second connect is refused with a distinct,
    human-readable error instead of silently splitting the account's DMs
    and mentions between two tenants.
    """


def _state_hash(state: str) -> str:
    return sha256(state.encode()).hexdigest()


def _as_aware(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; stored datetimes are UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def start_connect(
    db: AsyncSession,
    tenant_id: str,
) -> tuple[str, str]:
    """Create a one-time OAuth transaction; return (authorize URL, nonce).

    The nonce goes into the initiating browser's cookie (the router sets it);
    only its hash is stored, so a state planted on another browser cannot
    complete.

    Raises ``XConnectError`` when the feature is off or the app credentials
    are missing, so the router can answer 403/503 without leaking which.
    """
    if not settings.X_CONNECT_ENABLED:
        raise XConnectError("X connections are paused")
    if not settings.X_CLIENT_ID or not settings.X_CLIENT_SECRET:
        raise XConnectError("X app credentials are not configured")

    from ..oauth_binding import new_binding

    now = datetime.now(timezone.utc)
    # Bound the table: a pending row past its TTL can never be used again.
    await db.execute(
        delete(XOAuthTransaction).where(
            XOAuthTransaction.expires_at < now - TRANSACTION_RETENTION
        )
    )
    state = secrets.token_urlsafe(32)
    nonce, browser_hash = new_binding()
    verifier, challenge = oauth.pkce_pair()
    db.add(XOAuthTransaction(
        tenant_id=tenant_id,
        state_hash=_state_hash(state),
        code_verifier=verifier,
        browser_hash=browser_hash,
        expires_at=now + STATE_TTL,
    ))
    await db.commit()
    logger.info("X connect started tenant=%s", tenant_id)
    return oauth.authorize_url(state, challenge), nonce


async def consume_transaction(
    db: AsyncSession, state: str | None
) -> XOAuthTransaction | None:
    """Atomically claim a pending, unexpired state (one-time use).

    A conditional UPDATE, not SELECT-then-UPDATE: two concurrent callbacks
    with the same state can never both win, and rowcount arbitrates on both
    Postgres and SQLite.
    """
    if not state:
        return None
    state_hash = _state_hash(state)
    now = datetime.now(timezone.utc)

    claimed = await db.execute(
        update(XOAuthTransaction)
        .where(
            XOAuthTransaction.state_hash == state_hash,
            XOAuthTransaction.status == "pending",
        )
        .values(status="completed")
    )
    await db.commit()
    if (claimed.rowcount or 0) == 0:
        logger.warning("X OAuth state rejected")
        return None

    row = (
        await db.execute(
            select(XOAuthTransaction).where(
                XOAuthTransaction.state_hash == state_hash,
                XOAuthTransaction.status == "completed",
            )
        )
    ).scalar_one_or_none()
    if row is None:  # pragma: no cover - the row was just updated
        return None
    if _as_aware(row.expires_at) <= now:
        row.status = "expired"
        await db.commit()
        logger.warning("X OAuth state expired")
        return None
    return row


async def fail_transaction(db: AsyncSession, transaction_id: str) -> None:
    await db.execute(
        update(XOAuthTransaction)
        .where(XOAuthTransaction.id == transaction_id)
        .values(status="failed")
    )
    await db.commit()


async def _get_or_create_channel(
    db: AsyncSession, tenant_id: str, x_user_id: str
) -> Channel:
    """Upsert the (tenant, x, user id) row.

    The partial unique index (user_id, platform, listing_key) makes the race
    safe: the loser rolls back its savepoint and reuses the winner's row.
    """
    found = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "x",
                Channel.listing_key == x_user_id,
            )
        )
    ).scalar_one_or_none()
    if found is not None:
        return found
    # Unique-owner rule: the same X account connected under another tenant
    # would make webhook routing ambiguous (events carry only the X user
    # id). Refuse the second connect; the owning workspace keeps the account.
    other_owner = (
        await db.execute(
            select(Channel.id).where(
                Channel.platform == "x",
                Channel.listing_key == x_user_id,
                Channel.user_id != tenant_id,
            )
        )
    ).scalar_one_or_none()
    if other_owner is not None:
        raise XAccountInUseError(
            "This X account is already connected to another Sayvors workspace."
        )
    channel = Channel(
        id=str(uuid.uuid4()),
        user_id=tenant_id,
        platform="x",
        platform_user_id=x_user_id,
        listing_key=x_user_id,
    )
    try:
        async with db.begin_nested():
            db.add(channel)
            await db.flush()
    except IntegrityError:
        channel = (
            await db.execute(
                select(Channel).where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "x",
                    Channel.listing_key == x_user_id,
                )
            )
        ).scalar_one()
    return channel


async def complete_connect(
    db: AsyncSession, *, state: str, code: str, browser_nonce: str | None = None
) -> Channel:
    """Consume the state, exchange the code, upsert the channel.

    The transaction is claimed before the network call, so a retried callback
    can never exchange the same code twice. A failure marks it failed instead
    of leaving it reusable. The browser nonce must match the one stored at
    start (absent only for rows created before binding shipped).
    """
    row = await consume_transaction(db, state)
    if row is None:
        raise XConnectError("Invalid or expired X connect request")
    from ..oauth_binding import matches

    if not matches(row.browser_hash, browser_nonce):
        logger.warning("X OAuth state rejected: browser binding mismatch")
        raise XConnectError("Invalid or expired X connect request")

    try:
        tokens = await oauth.exchange_code(code, row.code_verifier)
        me = await XClient(tokens["access_token"]).get_me()
    except Exception:
        await fail_transaction(db, row.id)
        raise

    now = datetime.now(timezone.utc)
    channel = await _get_or_create_channel(db, row.tenant_id, str(me["id"]))
    channel.display_name = str(me.get("name") or me.get("username") or "").strip() or None
    channel.avatar_url = str(me.get("profile_image_url") or "").strip() or None
    channel.access_token = encrypt_token(tokens["access_token"])
    if tokens.get("refresh_token"):
        channel.refresh_token = encrypt_token(tokens["refresh_token"])
    channel.token_expires_at = now + timedelta(
        seconds=int(tokens.get("expires_in") or DEFAULT_TOKEN_SECONDS)
    )
    channel.status = "active"
    # Merge into the existing metadata instead of replacing it: the polling
    # cursors (x_dm_since_id / x_mentions_since_id) must survive a reconnect,
    # or the next poll re-reads (and re-pays for) already-seen history.
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    meta["username"] = me.get("username")
    meta["name"] = me.get("name")
    meta["x_profile"] = me
    channel.metadata_json = json.dumps(meta)
    await db.commit()
    await db.refresh(channel)
    logger.info("X connect completed tenant=%s channel=%s", row.tenant_id, channel.id)
    # The users/me read above is billable once per UTC day (X dedups same-day
    # re-reads); count it only if today has none yet. Best effort — metering
    # must never undo a good connection.
    try:
        from . import budget as _x_budget

        if not await _x_budget.counted_today(
            db, row.tenant_id, "user_read", resource_id=channel.id
        ):
            await _x_budget.record(
                db, row.tenant_id, "user_read", units=1, resource_id=channel.id
            )
    except Exception as e:  # noqa: BLE001 - connect already succeeded
        logger.warning("X connect usage metering failed: %s", e)
    # Best effort: without a webhook id there is nothing to subscribe to, and
    # a subscription failure must not undo a good connection (polling covers
    # DMs meanwhile).
    try:
        from .activity import ensure_subscriptions

        await ensure_subscriptions(
            db, channel=channel, user_token=tokens["access_token"]
        )
    except Exception as e:  # noqa: BLE001 - connect already succeeded
        logger.warning("XAA subscriptions failed channel=%s: %s", channel.id, e)
    return channel


async def fresh_access_token(db: AsyncSession, channel: Channel) -> str:
    """A valid access token, refreshing and rotating when near expiry.

    The row is locked for the refresh so two workers cannot both spend the
    same refresh token (X may rotate it, and the loser would persist a dead
    one). A refused refresh means the grant is gone: mark the channel expired
    rather than retry forever.
    """
    now = datetime.now(timezone.utc)
    access = decrypt_token(channel.access_token) if channel.access_token else ""
    expires = _as_aware(channel.token_expires_at)
    if access and (expires is None or expires > now + REFRESH_SKEW):
        return access

    await db.execute(
        select(Channel.id).where(Channel.id == channel.id).with_for_update()
    )
    refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else ""
    if not refresh:
        channel.status = "expired"
        await db.commit()
        raise XConnectError("X connection expired; reconnect required")
    try:
        tokens = await oauth.refresh_access_token(refresh)
    except oauth.XOAuthError as e:
        if e.status in (400, 401):
            channel.status = "expired"
            await db.commit()
            raise XConnectError("X connection expired; reconnect required") from e
        raise
    channel.access_token = encrypt_token(tokens["access_token"])
    if tokens.get("refresh_token"):
        channel.refresh_token = encrypt_token(tokens["refresh_token"])
    channel.token_expires_at = now + timedelta(
        seconds=int(tokens.get("expires_in") or DEFAULT_TOKEN_SECONDS)
    )
    await db.commit()
    return tokens["access_token"]

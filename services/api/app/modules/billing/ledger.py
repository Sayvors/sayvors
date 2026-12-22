"""Durable AI-credit ledger: reserve, settle, reaper, cutover, reconcile.

The wallet is ``users.ai_credit_cents``. Every mutation locks that row, so two
workers cannot spend the last cents twice. ``billing_events`` records the
movement and is the idempotency boundary:

* reserve inserts one ``ai_usage`` row with ``status=pending``;
* settle changes that same row to ``settled`` or ``released``;
* the reaper changes an abandoned row to ``expired`` and refunds the hold;
* a late settle reverses an expiry refund and charges the real cost.

PostgreSQL is the source of truth. Redis is updated only after commit, through
``budget.sync_balance``, and its failure never changes a ledger result.
"""
from __future__ import annotations

import asyncio
import logging
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .budget import RESERVE_CENTS, BudgetExhausted, BudgetUnavailable
from .models import BillingEvent
from .units import (
    cents_to_micro,
    event_amount_micro,
    event_balance_after_micro,
    event_reserved_micro,
    micro_to_cents_ceil,
    micro_to_cents_floor,
    set_wallet_micro,
    wallet_micro_usd,
)

logger = logging.getLogger(__name__)

# How long a provider request may hold credit before the reaper assumes the
# process died. LLM calls have a much shorter hard deadline; this is deliberately
# generous so a slow stream is not refunded mid-flight.
HOLD_TTL_SECONDS = 15 * 60

# Reaper cadence and per-pass bound. The bound keeps one pass from holding a
# transaction open while a large crash backlog drains.
REAPER_INTERVAL_SECONDS = 60
REAPER_BATCH = 100

OPENING_KEY_PREFIX = "ledger-opening:"

# Overridable in tests (defaults to the production session factory).
_session_factory = None


def _get_session_factory():
    if _session_factory is not None:
        return _session_factory
    from ...database import async_session

    return async_session


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes despite DateTime(timezone=True)."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Reservation:
    """One successful hold. Pass this to settle; do not rebuild it by hand."""

    id: str
    tenant_id: str
    amount_cents: int
    amount_micro_usd: int = 0

    @property
    def micro_usd(self) -> int:
        return (
            int(self.amount_micro_usd)
            if self.amount_micro_usd
            else cents_to_micro(self.amount_cents)
        )


@dataclass(frozen=True)
class SettleResult:
    """The terminal state recorded for a hold."""

    ledger_id: str
    status: str
    actual_cents: int
    balance_after_cents: int
    actual_micro_usd: int = 0
    balance_after_micro_usd: int = 0


class UnsafeLedgerBootstrap(Exception):
    """The legacy window predates retention and may overstate the wallet."""

    def __init__(self, tenant_id: str, preview: dict[str, Any]):
        self.tenant_id = tenant_id
        self.preview = preview
        super().__init__(
            preview.get("warning")
            or "Opening balance is not reliable; pass force=true to apply it."
        )


def _opening_key(tenant_id: str) -> str:
    return f"{OPENING_KEY_PREFIX}{tenant_id}"


async def _lock_user(db: AsyncSession, tenant_id: str):
    from ..users.models import User

    user = (
        await db.execute(select(User).where(User.id == tenant_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")
    return user


def _is_transient_db_error(exc: Exception) -> bool:
    """Whether a reserve failure is worth retrying.

    Lock timeouts, connection drops and pool waits are transient: the next
    attempt usually succeeds once the holder releases. Logic errors (integrity,
    not-null, programming) are not.
    """
    from sqlalchemy.exc import DBAPIError, OperationalError

    if isinstance(exc, (OperationalError, DBAPIError)):
        text = str(exc).lower()
        if "lock timeout" in text or "canceling statement" in text:
            return True
        if "connection" in text or "timeout" in text or "too many clients" in text:
            return True
        orig = getattr(exc, "orig", None)
        if orig is not None and "locknotavailable" in type(orig).__name__.lower():
            return True
        return False
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
        return True
    return False


async def _log_lock_diagnostics(tenant_id: str) -> None:
    """Best-effort: log who is holding locks when a reserve times out.

    Runs in its own short session so it cannot be blocked by the contended
    transaction. Swallows every error: diagnostics must never raise.
    """
    try:
        factory = _get_session_factory()
        async with factory() as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT pid, state, wait_event_type, wait_event, "
                        "left(query, 200) AS q "
                        "FROM pg_stat_activity "
                        "WHERE state = 'active' AND pid <> pg_backend_pid() "
                        "ORDER BY query_start LIMIT 8"
                    )
                )
            ).mappings().all()
        if rows:
            logger.warning(
                "Credit reserve lock contention for tenant %s; active backends: %s",
                tenant_id,
                [dict(r) for r in rows],
            )
    except Exception:  # pragma: no cover - diagnostics only
        logger.debug("Lock diagnostics unavailable", exc_info=True)


async def _opening_row(db: AsyncSession, tenant_id: str) -> BillingEvent | None:
    return (
        await db.execute(
            select(BillingEvent).where(
                BillingEvent.tenant_id == tenant_id,
                BillingEvent.idempotency_key == _opening_key(tenant_id),
            )
        )
    ).scalar_one_or_none()


async def ensure_ledger_initialized(
    tenant_id: str,
    db: AsyncSession,
    *,
    allow_unreliable: bool = True,
    force: bool = False,
    _return_created: bool = False,
) -> int | tuple[int, bool]:
    """Create the one-time opening balance and return the current wallet.

    Existing tenants have grants and metered spend but no ledger holds. This
    writes one ``balance_resync`` baseline with the legacy computed balance and
    sets ``users.ai_credit_cents`` in the same transaction. The unique
    ``ledger-opening:<tenant>`` key makes a retry a no-op.

    The caller owns the commit. It must already hold (or be willing to take)
    the user row lock; taking it here is safe because it is the same row.

    ``allow_unreliable=False`` raises :class:`UnsafeLedgerBootstrap` when the
    computed window predates usage retention. The backfill script uses that to
    require an explicit ``--force``.
    """
    # Pre-compute the opening baseline OUTSIDE the row lock. ``compute_balance``
    # is a streamed aggregate over grants and usage events; running it while
    # holding the users row stalled every concurrent reserve/settle caller for
    # the whole duration (the lock_timeout incident). The opening row does not
    # exist yet for this tenant, so no other mutation can commit one without
    # first taking this same lock — the pre-computed value stays valid until we
    # acquire it below. If a concurrent creator wins, we discard it and use
    # theirs.
    existing = await _opening_row(db, tenant_id)
    preview: dict[str, Any] | None = None
    if existing is None:
        from .wallet import compute_balance

        preview = await compute_balance(tenant_id, db)
        if preview["warning"] and not allow_unreliable and not force:
            raise UnsafeLedgerBootstrap(tenant_id, preview)

    user = await _lock_user(db, tenant_id)
    existing = await _opening_row(db, tenant_id)
    if existing is not None:
        balance = micro_to_cents_floor(wallet_micro_usd(user))
        return (balance, False) if _return_created else balance

    if preview is None:
        from .wallet import compute_balance

        preview = await compute_balance(tenant_id, db)
        if preview["warning"] and not allow_unreliable and not force:
            raise UnsafeLedgerBootstrap(tenant_id, preview)

    balance_cents = max(0, int(preview["balance_cents"]))
    balance_micro = max(
        0, int(preview.get("balance_micro_usd", cents_to_micro(balance_cents)))
    )
    balance_cents = micro_to_cents_floor(balance_micro)
    db.add(
        BillingEvent(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            kind="balance_resync",
            status="posted",
            amount_cents=0,
            balance_after_cents=balance_cents,
            balance_after_micro_usd=balance_micro,
            idempotency_key=_opening_key(tenant_id),
            note=(
                "Ledger opening balance (one-time cutover; grants and spend "
                "before this row are summarized here)."
            ),
            created_by="system",
        )
    )
    set_wallet_micro(user, balance_micro)
    await db.flush()
    logger.info(
        "Credit ledger opened for %s: %s cents / %s micro-USD (reliable=%s)",
        tenant_id,
        balance_cents,
        balance_micro,
        preview["reliable"],
    )
    return (balance_cents, True) if _return_created else balance_cents


async def _mirror(tenant_id: str, balance_micro: int) -> None:
    """Update the Redis mirror. Never raises and never affects the DB result.

    The mirror keeps the legacy whole-cent display value; the DB micro-USD
    wallet is authoritative and the reconciler compares the same display unit.
    """
    from .budget import sync_balance

    await sync_balance(tenant_id, micro_to_cents_floor(balance_micro))


async def lookup_idempotent_hold(
    tenant_id: str, idempotency_key: str
) -> dict[str, Any] | None:
    """Read a hold by idempotency key without changing it.

    Used by post-paid voice metering: a provider call may be retried by a
    worker after the charge was already settled, so the charge path needs to
    return the recorded result instead of failing on the unique key.
    """
    try:
        factory = _get_session_factory()
        async with factory() as db:
            row = (
                await db.execute(
                    select(BillingEvent).where(
                        BillingEvent.tenant_id == tenant_id,
                        BillingEvent.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            reserved_micro = event_reserved_micro(row)
            actual_micro = max(0, -event_amount_micro(row))
            return {
                "id": row.id,
                "status": row.status,
                "reserved_cents": int(row.reserved_cents or 0),
                "actual_cents": max(0, -int(row.amount_cents or 0)),
                "reserved_micro_usd": reserved_micro,
                "actual_micro_usd": actual_micro,
            }
    except Exception as e:  # noqa: BLE001 - caller falls back to reserve
        logger.warning(
            "Credit idempotency lookup failed for tenant %s: %s", tenant_id, e
        )
        return None


async def reserve(
    tenant_id: str,
    cents: int = RESERVE_CENTS,
    *,
    amount_micro_usd: int | None = None,
    model_id: str | None = None,
    purpose: str | None = None,
    idempotency_key: str | None = None,
) -> Reservation:
    """Atomically hold credit from the durable micro-USD wallet.

    ``amount_micro_usd`` takes precedence for exact sub-cent holds; the legacy
    ``cents`` positional remains for existing callers/tests. Raises
    :class:`BudgetExhausted` when the balance cannot cover the hold and
    :class:`BudgetUnavailable` when the DB cannot be reached. A DB failure is
    fail-closed: the provider must not run unmetered.
    """
    hold_micro = (
        int(amount_micro_usd)
        if amount_micro_usd is not None
        else cents_to_micro(cents)
    )
    if hold_micro <= 0:
        return Reservation(
            id="", tenant_id=tenant_id, amount_cents=0, amount_micro_usd=0
        )

    # Transient contention (lock timeout, connection blip) must not take down
    # the whole LLM call. The transaction is all-or-nothing, so retrying from
    # scratch is safe: a failed attempt never commits a partial hold. Budget
    # exhaustion and validation errors are never retried.
    max_attempts = 3
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            factory = _get_session_factory()
            async with factory() as db:
                user = await _lock_user(db, tenant_id)
                _balance_cents, created = await ensure_ledger_initialized(
                    tenant_id, db, allow_unreliable=True, _return_created=True
                )
                balance_micro = wallet_micro_usd(user)

                if idempotency_key:
                    existing = (
                        await db.execute(
                            select(BillingEvent).where(
                                BillingEvent.tenant_id == tenant_id,
                                BillingEvent.idempotency_key == idempotency_key,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        if existing.status != "pending":
                            raise ValueError(
                                "Idempotency key is already finalized for another call."
                            )
                        if created:
                            await db.commit()
                        existing_micro = event_reserved_micro(existing)
                        return Reservation(
                            id=existing.id,
                            tenant_id=tenant_id,
                            amount_cents=micro_to_cents_ceil(existing_micro),
                            amount_micro_usd=existing_micro,
                        )

                if balance_micro < hold_micro:
                    # Persist a newly created opening row so the next request
                    # does not redo the historical calculation, then deny.
                    if created:
                        await db.commit()
                    else:
                        await db.rollback()
                    raise BudgetExhausted(tenant_id)

                new_micro = balance_micro - hold_micro
                hold = BillingEvent(
                    id=str(uuid.uuid4()),
                    tenant_id=tenant_id,
                    kind="ai_usage",
                    status="pending",
                    amount_cents=0,
                    reserved_cents=micro_to_cents_ceil(hold_micro),
                    balance_after_cents=micro_to_cents_floor(new_micro),
                    amount_micro_usd=0,
                    reserved_micro_usd=hold_micro,
                    balance_after_micro_usd=new_micro,
                    model_id=model_id,
                    idempotency_key=idempotency_key,
                    expires_at=_now() + timedelta(seconds=HOLD_TTL_SECONDS),
                    note=(purpose or "")[:500] or None,
                    created_by="system",
                )
                set_wallet_micro(user, new_micro)
                db.add(hold)
                await db.commit()
                reservation = Reservation(
                    id=hold.id,
                    tenant_id=tenant_id,
                    amount_cents=micro_to_cents_ceil(hold_micro),
                    amount_micro_usd=hold_micro,
                )
            await _mirror(tenant_id, new_micro)
            return reservation
        except BudgetExhausted:
            raise
        except ValueError:
            raise
        except Exception as e:
            last_exc = e
            transient = _is_transient_db_error(e)
            logger.warning(
                "Credit reserve attempt %d/%d failed for %s (transient=%s): %s",
                attempt,
                max_attempts,
                tenant_id,
                transient,
                e,
            )
            if not transient or attempt >= max_attempts:
                break
            await asyncio.sleep(0.5 * attempt)

    assert last_exc is not None
    if isinstance(last_exc, SQLAlchemyError):
        await _log_lock_diagnostics(tenant_id)
        logger.exception("Credit reserve DB failure for %s", tenant_id)
        raise BudgetUnavailable(tenant_id, "database error") from last_exc
    logger.exception("Credit reserve failed for %s", tenant_id)
    raise last_exc


def _result_from_hold(hold: BillingEvent) -> SettleResult:
    actual_micro = max(0, -event_amount_micro(hold))
    balance_micro = event_balance_after_micro(hold) or 0
    return SettleResult(
        ledger_id=hold.id,
        status=hold.status,
        actual_cents=(
            micro_to_cents_ceil(actual_micro) if actual_micro > 0 else 0
        ),
        balance_after_cents=micro_to_cents_floor(balance_micro),
        actual_micro_usd=actual_micro,
        balance_after_micro_usd=balance_micro,
    )


async def settle(
    reservation: Reservation | str,
    actual_cents: int = 0,
    *,
    actual_micro_usd: int | None = None,
    tenant_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> SettleResult | None:
    """Finalize a hold exactly once. Never raises into the provider path.

    ``actual_micro_usd`` is the authoritative exact charge; legacy callers
    pass whole cents positionally. A terminal hold returns its recorded
    result, so a retried settle cannot double-charge. An expired hold has
    already been refunded; a late settle reverses that refund and charges the
    real cost.
    """
    hold_id = reservation.id if isinstance(reservation, Reservation) else reservation
    if not hold_id:
        return None
    expected_tenant = reservation.tenant_id if isinstance(reservation, Reservation) else tenant_id
    actual_micro = (
        max(0, int(actual_micro_usd))
        if actual_micro_usd is not None
        else cents_to_micro(actual_cents)
    )

    try:
        factory = _get_session_factory()
        async with factory() as db:
            hold = (
                await db.execute(
                    select(BillingEvent)
                    .where(BillingEvent.id == hold_id, BillingEvent.kind == "ai_usage")
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if hold is None:
                logger.error("Credit settle: hold %s not found", hold_id)
                return None
            if expected_tenant and hold.tenant_id != expected_tenant:
                logger.error(
                    "Credit settle: hold %s belongs to %s, not %s",
                    hold_id,
                    hold.tenant_id,
                    expected_tenant,
                )
                return None

            if hold.status in ("settled", "released"):
                return _result_from_hold(hold)
            if hold.status == "expired":
                if actual_micro == 0:
                    return _result_from_hold(hold)
                # The reaper refunded the hold; charge the real cost now.
                user = await _lock_user(db, hold.tenant_id)
                new_micro = wallet_micro_usd(user) - actual_micro
            elif hold.status == "pending":
                user = await _lock_user(db, hold.tenant_id)
                reserved_micro = event_reserved_micro(hold)
                new_micro = (
                    wallet_micro_usd(user) + reserved_micro - actual_micro
                )
                if actual_micro > reserved_micro:
                    logger.warning(
                        "Credit settle overage: tenant=%s hold=%s reserved_micro=%s "
                        "actual_micro=%s",
                        hold.tenant_id,
                        hold.id,
                        reserved_micro,
                        actual_micro,
                    )
            else:
                logger.error(
                    "Credit settle: hold %s has unknown status %r", hold.id, hold.status
                )
                return None

            set_wallet_micro(user, new_micro)
            hold.status = "settled" if actual_micro > 0 else "released"
            hold.amount_micro_usd = -actual_micro if actual_micro > 0 else 0
            hold.amount_cents = (
                -micro_to_cents_ceil(actual_micro) if actual_micro > 0 else 0
            )
            hold.balance_after_micro_usd = new_micro
            hold.balance_after_cents = micro_to_cents_floor(new_micro)
            hold.prompt_tokens = max(0, int(prompt_tokens))
            hold.completion_tokens = max(0, int(completion_tokens))
            hold.settled_at = _now()
            await db.commit()
            result = SettleResult(
                ledger_id=hold.id,
                status=hold.status,
                actual_cents=(
                    micro_to_cents_ceil(actual_micro) if actual_micro > 0 else 0
                ),
                balance_after_cents=micro_to_cents_floor(new_micro),
                actual_micro_usd=actual_micro,
                balance_after_micro_usd=new_micro,
            )
        await _mirror(hold.tenant_id, new_micro)
        return result
    except Exception as e:
        # The usage row carries ledger_id + cost, so the reaper can recover a
        # charge whose settle call died. Never break the provider response.
        logger.exception(
            "Credit settle failed for hold %s (usage row can recover it): %s",
            hold_id,
            e,
        )
        return None


async def _expire_one(hold_id: str) -> int:
    """Expire one hold under a row lock. Returns 1 when this pass changed it."""
    try:
        factory = _get_session_factory()
        async with factory() as db:
            hold = (
                await db.execute(
                    select(BillingEvent)
                    .where(BillingEvent.id == hold_id, BillingEvent.kind == "ai_usage")
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if hold is None or hold.status != "pending":
                return 0
            if hold.expires_at is not None and _aware(hold.expires_at) > _now():
                return 0
            user = await _lock_user(db, hold.tenant_id)
            reserved_micro = event_reserved_micro(hold)
            new_micro = wallet_micro_usd(user) + reserved_micro
            set_wallet_micro(user, new_micro)
            hold.status = "expired"
            hold.amount_micro_usd = 0
            hold.amount_cents = 0
            hold.reserved_micro_usd = reserved_micro
            hold.balance_after_micro_usd = new_micro
            hold.balance_after_cents = micro_to_cents_floor(new_micro)
            hold.settled_at = _now()
            await db.commit()
            tenant_id = hold.tenant_id
        await _mirror(tenant_id, new_micro)
        logger.warning(
            "Credit hold expired: tenant=%s hold=%s refunded_micro=%s",
            tenant_id,
            hold_id,
            reserved_micro,
        )
        return 1
    except Exception as e:
        logger.error("Credit hold expiry failed for %s: %s", hold_id, e)
        return 0


async def reconcile_usage_holds(limit: int = REAPER_BATCH) -> int:
    """Settle holds that already have a priced usage row.

    This is the recovery path for a process that died after the provider
    returned but before ``settle`` ran. It must happen before expiry so the
    real cost is not refunded.
    """
    from ..llm.models import LLMUsageEvent

    try:
        factory = _get_session_factory()
        async with factory() as db:
            rows = (
                await db.execute(
                    select(
                        BillingEvent.id,
                        BillingEvent.tenant_id,
                        BillingEvent.reserved_cents,
                        BillingEvent.reserved_micro_usd,
                        LLMUsageEvent.charge_micro_usd,
                        LLMUsageEvent.cost_cents,
                    )
                    .join(LLMUsageEvent, LLMUsageEvent.ledger_id == BillingEvent.id)
                    .where(
                        BillingEvent.kind == "ai_usage",
                        BillingEvent.status == "pending",
                        LLMUsageEvent.status.in_(("ok", "cancelled")),
                        (
                            (LLMUsageEvent.charge_micro_usd > 0)
                            | (LLMUsageEvent.cost_cents > 0)
                        ),
                    )
                    .order_by(BillingEvent.expires_at)
                    .limit(limit)
                )
            ).all()
    except Exception as e:
        logger.error("Credit usage-hold scan failed: %s", e)
        return 0

    settled = 0
    seen: set[str] = set()
    for hold_id, tenant_id, reserved_cents, reserved_micro, charge_micro, cost_cents in rows:
        if hold_id in seen:
            continue
        seen.add(hold_id)
        actual_micro = int(charge_micro or 0) or cents_to_micro(cost_cents)
        held_micro = (
            int(reserved_micro)
            if reserved_micro is not None
            else cents_to_micro(reserved_cents)
        )
        result = await settle(
            Reservation(
                id=hold_id,
                tenant_id=tenant_id,
                amount_cents=int(reserved_cents or 0),
                amount_micro_usd=held_micro,
            ),
            actual_micro_usd=actual_micro,
        )
        if result is not None and result.status == "settled":
            settled += 1
    if settled:
        logger.info("Credit reaper recovered %s settled usage hold(s)", settled)
    return settled


async def _expire_stale_only(limit: int = REAPER_BATCH) -> int:
    """Refund expired holds that have no priced usage row to settle."""
    try:
        factory = _get_session_factory()
        async with factory() as db:
            ids = (
                await db.execute(
                    select(BillingEvent.id)
                    .where(
                        BillingEvent.kind == "ai_usage",
                        BillingEvent.status == "pending",
                        BillingEvent.expires_at <= _now(),
                    )
                    .order_by(BillingEvent.expires_at)
                    .limit(limit)
                )
            ).scalars().all()
    except Exception as e:
        logger.error("Credit hold expiry scan failed: %s", e)
        return 0

    expired = 0
    for hold_id in ids:
        expired += await _expire_one(hold_id)
    if expired:
        logger.warning("Credit reaper expired %s stale hold(s)", expired)
    return expired


async def expire_stale_holds(limit: int = REAPER_BATCH) -> int:
    """Recover priced holds, then refund the remaining expired holds.

    Safe to run from multiple workers concurrently: every row is re-selected
    under ``FOR UPDATE`` and a terminal status is skipped.
    """
    recovered = await reconcile_usage_holds(limit)
    expired = await _expire_stale_only(limit)
    return recovered + expired


async def reap_once() -> dict[str, int]:
    """One reaper pass. The worker loop calls this every minute."""
    from ..llm.usage import abandon_stale_usage_events

    recovered = await reconcile_usage_holds()
    expired = await _expire_stale_only()
    abandoned = await abandon_stale_usage_events()
    return {
        "recovered": recovered,
        "expired": expired,
        "abandoned": abandoned,
    }


async def run_hold_reaper() -> None:
    """Background loop; jitter avoids every replica firing at once."""
    interval = max(10, REAPER_INTERVAL_SECONDS)
    await asyncio.sleep(random.uniform(0, min(10, interval)))
    while True:
        try:
            result = await reap_once()
            if result["recovered"] or result["expired"] or result["abandoned"]:
                logger.info("Credit reaper: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("Credit reaper pass failed: %s", e)
        await asyncio.sleep(interval)


async def reconcile_wallet(
    tenant_id: str,
    db: AsyncSession,
    *,
    dry_run: bool = True,
    note: str | None = None,
    created_by: str = "admin",
) -> dict[str, Any]:
    """Compare Redis with the DB wallet and optionally repair the cache.

    The target is always the DB balance. A caller cannot supply a balance. The
    audit row is written only when the cache is missing or differs, so a second
    apply with no drift does not create noise.
    """
    from .budget import get_cached_balance, sync_balance

    if dry_run:
        from ..users.models import User

        user = await db.get(User, tenant_id)
    else:
        user = await _lock_user(db, tenant_id)
    if user is None:
        raise ValueError("Tenant not found.")

    db_micro = wallet_micro_usd(user)
    db_balance = micro_to_cents_floor(db_micro)
    redis_balance = await get_cached_balance(tenant_id)
    drift = redis_balance is None or redis_balance != db_balance
    result: dict[str, Any] = {
        "tenant_id": tenant_id,
        "applied": False,
        "balance_cents": db_balance,
        "db_balance_cents": db_balance,
        "db_balance_micro_usd": db_micro,
        "redis_balance_cents": redis_balance,
        "previous_balance_cents": redis_balance,
        "delta_cents": (
            db_balance - redis_balance if redis_balance is not None else None
        ),
        "redis_synced": None,
        "reliable": True,
        "warning": None,
    }
    if dry_run:
        return result

    if drift:
        db.add(
            BillingEvent(
                id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                kind="balance_reconcile",
                status="posted",
                amount_cents=0,
                balance_after_cents=db_balance,
                balance_after_micro_usd=db_micro,
                note=(note or "Redis wallet mirror reconciled to the durable DB balance")[:500],
                created_by=created_by,
            )
        )
        await db.commit()
    result["applied"] = True
    result["redis_synced"] = (
        await sync_balance(tenant_id, db_balance) if drift else True
    )
    logger.info(
        "Wallet reconcile: tenant=%s db=%s redis=%s drift=%s synced=%s by=%s",
        tenant_id,
        db_balance,
        redis_balance,
        drift,
        result["redis_synced"],
        created_by,
    )
    return result

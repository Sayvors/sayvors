"""Monthly AI-credit allowance for paid subscription terms.

A term carries ``credit_allowance_cents``: how much credit the tenant gets
each month. At each month boundary the wallet is hard-reset to that amount —
leftover credit is wiped, not carried forward — and a
``tenant_subscription_snapshots`` row records allowance, spend and leftover so
admin can see who costs more and who had leftovers.

Why a hard reset? It is the predictable, auditable contract: the tenant sees
exactly their allowance every month, and the ledger never drifts with
rollover arithmetic. The snapshot table is the audit trail that makes the
reset defensible.

Idempotency: a term can only produce one snapshot per month (unique
``(term_id, month_start)``), so a double-run or a crashed-and-retried worker
cannot reset the wallet twice.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..users.models import User
from .models import TenantSubscription, TenantSubscriptionSnapshot, TenantSubscriptionTerm
from .units import (
    cents_to_micro,
    micro_to_cents_ceil,
    micro_to_cents_floor,
    set_wallet_micro,
    wallet_micro_usd,
)

logger = logging.getLogger(__name__)

# How often the sweep looks for due month boundaries.
SWEEP_INTERVAL_SECONDS = 6 * 60 * 60
# A month boundary is "now" once we are past month_start + this slack, so the
# daily worker does not race the exact second.
BOUNDARY_SLACK_SECONDS = 60


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def month_boundaries(period_start: datetime, period_end: datetime) -> list[tuple[datetime, datetime]]:
    """Index of (month_start, month_end) intervals covering a term."""
    from .service import add_months

    start = _aware(period_start)
    end = _aware(period_end)
    out: list[tuple[datetime, datetime]] = []
    cursor = start
    while cursor < end:
        next_month = add_months(cursor, 1)
        month_end = min(next_month, end)
        out.append((cursor, month_end))
        cursor = next_month
    return out


async def first_allowance_grant(
    db: AsyncSession,
    term: TenantSubscriptionTerm,
    *,
    now: datetime | None = None,
) -> int:
    """Grant the first month's allowance immediately when a term is created.

    Sets the wallet to the term's allowance and writes month one's snapshot.
    Caller owns the commit.
    """
    now = now or datetime.now(timezone.utc)
    allowance = max(0, int(term.credit_allowance_cents or 0))
    user = (
        await db.execute(select(User).where(User.id == term.tenant_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")
    set_wallet_micro(user, cents_to_micro(allowance))

    start = _aware(term.period_start)
    end = _aware(term.period_end)
    first_end = min(start, end)  # placeholder, replaced below
    from .service import add_months  # noqa: PLC0415

    first_end = min(add_months(start, 1), end)
    db.add(
        TenantSubscriptionSnapshot(
            id=str(uuid4()),
            term_id=term.id,
            tenant_id=term.tenant_id,
            month_start=start,
            month_end=first_end,
            allowance_cents=allowance,
            spent_cents=0,
            leftover_cents=0,
            balance_after_cents=allowance,
        )
    )
    await db.flush()
    return allowance


async def _spent_in_month(
    db: AsyncSession, tenant_id: str, month_start: datetime, month_end: datetime
) -> int:
    """Usage debited between month_start and month_end, from the ledger."""
    from .ledger import BillingEvent

    spent_micro = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(
                        -func.coalesce(
                            BillingEvent.amount_micro_usd,
                            BillingEvent.amount_cents * 10_000,
                        )
                    ),
                    0,
                )
            ).where(
                BillingEvent.tenant_id == tenant_id,
                BillingEvent.kind == "ai_usage",
                BillingEvent.status == "settled",
                BillingEvent.settled_at >= _aware(month_start),
                BillingEvent.settled_at < _aware(month_end) + __import__("datetime").timedelta(seconds=1),
            )
        )
    ).scalar_one()
    return micro_to_cents_ceil(max(0, int(spent_micro or 0)))


async def process_due_allowance_resets(
    db: AsyncSession, *, now: datetime | None = None, limit: int = 200
) -> dict[str, int]:
    """Reset the wallet to the allowance for every term with a due month.

    Returns counts; the caller owns the commit. Rows are locked so two worker
    replicas cannot both reset the same tenant.
    """
    now = now or datetime.now(timezone.utc)
    resets = 0
    scanned = 0
    terms = (
        await db.execute(
            select(TenantSubscriptionTerm)
            .where(TenantSubscriptionTerm.period_end > now)
            .order_by(TenantSubscriptionTerm.period_start)
            .limit(max(1, int(limit)))
        )
    ).scalars().all()

    for term in terms:
        scanned += 1
        sub = (
            await db.execute(
                select(TenantSubscription)
                .where(TenantSubscription.tenant_id == term.tenant_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if sub is None or (sub.status or "active").lower() not in ("active", "trialing"):
            continue
        start = _aware(term.period_start)
        end = _aware(term.period_end)
        boundaries = month_boundaries(start, end)
        for month_start, month_end in boundaries:
            if month_start <= now and (now - _aware(month_start)).total_seconds() >= BOUNDARY_SLACK_SECONDS:
                existing = (
                    await db.execute(
                        select(TenantSubscriptionSnapshot).where(
                            TenantSubscriptionSnapshot.term_id == term.id,
                            TenantSubscriptionSnapshot.month_start == _aware(month_start),
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    continue
                allowance = max(0, int(term.credit_allowance_cents or 0))
                spent = await _spent_in_month(db, term.tenant_id, month_start, month_end)
                user = (
                    await db.execute(
                        select(User).where(User.id == term.tenant_id).with_for_update()
                    )
                ).scalar_one_or_none()
                if user is None:
                    continue
                leftover = max(0, micro_to_cents_floor(wallet_micro_usd(user)))
                set_wallet_micro(user, cents_to_micro(allowance))
                db.add(
                    TenantSubscriptionSnapshot(
                        id=str(uuid4()),
                        term_id=term.id,
                        tenant_id=term.tenant_id,
                        month_start=_aware(month_start),
                        month_end=_aware(month_end),
                        allowance_cents=allowance,
                        spent_cents=spent,
                        leftover_cents=leftover,
                        balance_after_cents=allowance,
                    )
                )
                resets += 1
    return {"scanned": scanned, "resets": resets}


async def run_credit_allowance_worker() -> None:
    """Periodic worker: sweep due month boundaries and hard-reset wallets."""
    import asyncio

    from ...database import async_session

    while True:
        try:
            async with async_session() as db:
                result = await process_due_allowance_resets(db)
                await db.commit()
            if result["resets"]:
                logger.info("Credit allowance resets applied: %s", result)
        except Exception:
            logger.exception("Credit allowance worker failed")
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)

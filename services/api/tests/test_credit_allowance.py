"""Monthly credit allowance: first grant, hard reset, leftover archive, edit."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.billing import service as billing_service
from app.modules.billing.allowance import (
    first_allowance_grant,
    month_boundaries,
    process_due_allowance_resets,
)
from app.modules.billing.models import (
    Plan,
    TenantSubscription,
    TenantSubscriptionSnapshot,
    TenantSubscriptionTerm,
)
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio


async def _plan(db, slug: str) -> Plan:
    existing = (
        await db.execute(select(Plan).where(Plan.slug == slug))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    plan = Plan(
        id=str(uuid.uuid4()),
        slug=slug,
        name=slug.title(),
        price_cents=4900,
        included_credit_cents=0,
        is_active=True,
    )
    db.add(plan)
    await db.commit()
    return plan


async def _user(db, user_id: str) -> User:
    existing = await db.get(User, user_id)
    if existing is not None:
        return existing
    user = User(
        id=user_id,
        email=f"{user_id}@sayvors.com",
        first_name="Credit",
        last_name="Tester",
        password_hash="x",
    )
    db.add(user)
    await db.commit()
    return user


async def test_first_grant_sets_wallet_to_allowance(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    result = await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=3,
        amount_cents=30_000,
        credit_allowance_cents=2000,  # $20 / month
    )
    await db.commit()
    term = result["term"]

    user = await db.get(User, user_id)
    assert user.ai_credit_cents == 2000
    assert term.credit_allowance_cents == 2000

    snapshots = (
        await db.execute(
            select(TenantSubscriptionSnapshot).where(
                TenantSubscriptionSnapshot.term_id == term.id
            )
        )
    ).scalars().all()
    assert len(snapshots) == 1
    assert snapshots[0].allowance_cents == 2000
    assert snapshots[0].balance_after_cents == 2000


async def test_hard_reset_archives_leftover(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    result = await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=2,
        amount_cents=20_000,
        credit_allowance_cents=2000,
    )
    await db.commit()
    term = result["term"]

    # User spends 500, leaving 1500.
    user = await db.get(User, user_id)
    user.ai_credit_cents = 1500
    await db.commit()

    # One full month already elapsed; the second month is still running.
    # Only the first boundary is due, so exactly one reset archives the 1500.
    term.period_start = datetime.now(timezone.utc) - timedelta(days=20)
    term.period_end = datetime.now(timezone.utc) + timedelta(days=40)
    await db.commit()
    import sys

    print("WALLET_BEFORE", user.ai_credit_cents, file=sys.stderr)
    print("PERIOD", term.period_start.isoformat(), term.period_end.isoformat(), file=sys.stderr)

    # The first month already has a snapshot from the first grant; the reset
    # sweep must add the second month snapshot and reset the wallet.
    now = datetime.now(timezone.utc)
    resets = await process_due_allowance_resets(db, now=now)
    await db.commit()

    assert resets["resets"] >= 1
    user = await db.get(User, user_id)
    assert user.ai_credit_cents == 2000

    snapshots = (
        await db.execute(
            select(TenantSubscriptionSnapshot)
            .where(TenantSubscriptionSnapshot.term_id == term.id)
            .order_by(TenantSubscriptionSnapshot.month_start)
        )
    ).scalars().all()
    # First grant snapshot + the month-boundary reset snapshot.
    assert len(snapshots) >= 2
    start = term.period_start
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    resets_found = [
        s
        for s in snapshots
        if (
            s.month_start
            if s.month_start.tzinfo is not None
            else s.month_start.replace(tzinfo=timezone.utc)
        )
        == start
    ]
    assert len(resets_found) == 1
    reset = resets_found[0]
    assert reset.allowance_cents == 2000
    assert reset.leftover_cents == 1500
    assert reset.balance_after_cents == 2000


async def test_worker_idempotent_no_double_reset(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    result = await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=1,
        amount_cents=10_000,
        credit_allowance_cents=2000,
    )
    await db.commit()
    term = result["term"]
    term.period_start = datetime.now(timezone.utc) - timedelta(days=40)
    term.period_end = datetime.now(timezone.utc) - timedelta(days=10)
    await db.commit()

    first = await process_due_allowance_resets(db, now=datetime.now(timezone.utc))
    await db.commit()
    second = await process_due_allowance_resets(db, now=datetime.now(timezone.utc))
    await db.commit()

    snapshots = (
        await db.execute(
            select(TenantSubscriptionSnapshot).where(
                TenantSubscriptionSnapshot.term_id == term.id
            )
        )
    ).scalars().all()
    # First grant + at most one reset for the lapsed month.
    assert len(snapshots) <= 2
    assert second["resets"] == 0


async def test_month_boundaries_cover_term(db):
    start = datetime(2026, 1, 15, tzinfo=timezone.utc)
    end = datetime(2026, 4, 15, tzinfo=timezone.utc)
    bounds = month_boundaries(start, end)
    assert len(bounds) == 3
    assert bounds[0][0] == start
    assert bounds[-1][1] == end


async def test_update_allowance_changes_live_and_term(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    result = await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=3,
        amount_cents=30_000,
        credit_allowance_cents=2000,
    )
    await db.commit()

    await billing_service.update_subscription_allowance(
        db, user_id, allowance_cents=5000
    )
    await db.commit()

    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()
    term = await db.get(TenantSubscriptionTerm, result["term"].id)
    assert sub.credit_allowance_cents == 5000
    assert term.credit_allowance_cents == 5000


async def test_apply_now_tops_up_the_wallet_and_updates_the_running_month(db, user_id):
    """An explicit apply must make the wallet and the log agree immediately,
    not wait for the next month boundary (the admin saw \$0 in the log)."""
    await _user(db, user_id)
    await _plan(db, "pro")

    await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=3,
        amount_cents=30_000,
        credit_allowance_cents=0,  # term created before the admin set a credit
    )
    await db.commit()

    _, granted = await billing_service.update_subscription_allowance(
        db, user_id, allowance_cents=2000, apply_now=True
    )
    await db.commit()

    user = await db.get(User, user_id)
    snapshot = (
        await db.execute(
            select(TenantSubscriptionSnapshot)
            .where(TenantSubscriptionSnapshot.tenant_id == user_id)
            .order_by(TenantSubscriptionSnapshot.month_start.desc())
            .limit(1)
        )
    ).scalar_one()
    assert granted == 2000
    assert user.ai_credit_cents == 2000
    assert snapshot.allowance_cents == 2000
    assert snapshot.balance_after_cents == 2000


async def test_without_apply_the_wallet_is_untouched(db, user_id):
    """The default stays deferred: only the setting changes."""
    await _user(db, user_id)
    await _plan(db, "pro")

    await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=3,
        amount_cents=30_000,
        credit_allowance_cents=0,
    )
    await db.commit()

    _, granted = await billing_service.update_subscription_allowance(
        db, user_id, allowance_cents=2000
    )
    await db.commit()

    user = await db.get(User, user_id)
    assert granted == 0
    assert user.ai_credit_cents == 0

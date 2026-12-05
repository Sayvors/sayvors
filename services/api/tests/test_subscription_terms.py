"""Paid subscription terms: assignment, extension, idempotency and expiry."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.admin.models import PlatformConfig
from app.modules.billing import service as billing_service
from app.modules.billing.entitlements import get_entitlements
from app.modules.billing.models import Plan, TenantSubscription, TenantSubscriptionTerm
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio


async def _plan(db, slug: str, *, price: int = 5000, credit: int = 0) -> Plan:
    existing = (
        await db.execute(select(Plan).where(Plan.slug == slug))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    plan = Plan(
        id=str(uuid.uuid4()),
        slug=slug,
        name=slug.title(),
        price_cents=price,
        included_credit_cents=credit,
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
        first_name="Term",
        last_name="Tester",
        password_hash="x",
    )
    db.add(user)
    await db.commit()
    return user


async def _config(db, grace: int) -> None:
    row = await db.get(PlatformConfig, "default")
    if row is None:
        row = PlatformConfig(id="default", subscription_grace_days=grace)
        db.add(row)
    else:
        row.subscription_grace_days = grace
    await db.commit()


async def _sub(db, user_id: str) -> TenantSubscription:
    return (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()


async def test_assign_term_sets_period_amount_and_history(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    result = await billing_service.assign_subscription_term(
        db,
        user_id,
        plan_slug="pro",
        months=12,
        amount_cents=60_000,
        payment_reference="WIRE-1",
        created_by="admin",
        idempotency_key="term-1",
    )
    await db.commit()

    sub = await _sub(db, user_id)
    assert sub.interval_months == 12
    assert sub.paid_amount_cents == 60_000
    assert sub.payment_method == "wire"
    assert sub.auto_renew is False
    assert sub.status == "active"
    assert sub.period_start is not None and sub.period_end is not None
    # SQLite hands back naive timestamps; Postgres keeps the offset.
    start = sub.period_start if sub.period_start.tzinfo else sub.period_start.replace(tzinfo=timezone.utc)
    end = sub.period_end if sub.period_end.tzinfo else sub.period_end.replace(tzinfo=timezone.utc)
    assert end == billing_service.add_months(start, 12)
    term = result["term"]
    assert term.months == 12
    assert term.monthly_amount_cents == 5000
    assert term.payment_reference == "WIRE-1"


async def test_next_term_extends_from_current_end(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    first = await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=1, amount_cents=5000
    )
    await db.commit()
    first_end = first["term"].period_end

    second = await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=3, amount_cents=15_000
    )
    await db.commit()

    assert second["term"].period_start == first_end
    assert second["term"].period_end == billing_service.add_months(first_end, 3)


async def test_idempotency_key_does_not_double_book(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")

    first = await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=6, amount_cents=30_000, idempotency_key="same"
    )
    await db.commit()
    second = await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=6, amount_cents=30_000, idempotency_key="same"
    )
    await db.commit()

    assert first["duplicate"] is False
    assert second["duplicate"] is True
    rows = (
        await db.execute(
            select(TenantSubscriptionTerm).where(TenantSubscriptionTerm.tenant_id == user_id)
        )
    ).scalars().all()
    assert len(rows) == 1


async def test_plan_access_ends_after_period_and_grace(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")
    await _plan(db, "free-trial")
    await _config(db, grace=3)

    await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=1, amount_cents=5000
    )
    await db.commit()
    sub = await _sub(db, user_id)
    now = datetime.now(timezone.utc)

    # Inside the paid term: full plan.
    sub.period_end = now + timedelta(days=1)
    await db.commit()
    assert (await get_entitlements(user_id, db)).plan_slug == "pro"

    # Past period_end but inside grace: still the plan.
    sub.period_end = now - timedelta(days=1)
    await db.commit()
    assert (await get_entitlements(user_id, db)).plan_slug == "pro"

    # Past grace: fall back to free-trial.
    sub.period_end = now - timedelta(days=10)
    await db.commit()
    assert (await get_entitlements(user_id, db)).plan_slug == "free-trial"


async def test_canceled_term_runs_to_period_end_then_stops(db, user_id):
    await _user(db, user_id)
    await _plan(db, "pro")
    await _plan(db, "free-trial")
    await _config(db, grace=3)

    await billing_service.assign_subscription_term(
        db, user_id, plan_slug="pro", months=1, amount_cents=5000
    )
    await db.commit()
    sub = await _sub(db, user_id)
    sub.status = "canceled"
    sub.period_end = datetime.now(timezone.utc) + timedelta(days=5)
    await db.commit()
    assert (await get_entitlements(user_id, db)).plan_slug == "pro"

    sub.period_end = datetime.now(timezone.utc) - timedelta(days=1)
    await db.commit()
    assert (await get_entitlements(user_id, db)).plan_slug == "free-trial"


async def test_legacy_subscription_without_period_end_keeps_plan(db, user_id):
    """Deploying expiry enforcement must not lock out existing tenants."""
    await _user(db, user_id)
    plan = await _plan(db, "pro")
    await _plan(db, "free-trial")
    await _config(db, grace=3)

    sub = TenantSubscription(
        tenant_id=user_id, plan_id=plan.id, status="active", period_end=None
    )
    db.add(sub)
    await db.commit()

    assert (await get_entitlements(user_id, db)).plan_slug == "pro"

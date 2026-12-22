"""Billing service: profiles + card-on-file records (tenant-scoped)."""
import calendar
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    BillingEvent,
    BillingProfile,
    PaymentMethod,
    Plan,
    TenantSubscription,
)
from .schemas import BillingProfileIn, PaymentMethodIn

logger = logging.getLogger(__name__)

_MANUAL_PROVIDER = "manual"


def _expired(month: int, year: int) -> bool:
    now = datetime.now(timezone.utc)
    return (year, month) < (now.year, now.month)


def _serialize_method(row: PaymentMethod) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "brand": row.brand,
        "last4": row.last4,
        "exp_month": row.exp_month,
        "exp_year": row.exp_year,
        "holder_name": row.holder_name,
        "is_default": row.is_default,
        "provider": row.provider,
        "verified": row.verified,
        "expired": _expired(row.exp_month, row.exp_year),
    }


async def get_profile(user_id: str, db: AsyncSession) -> dict | None:
    row = (
        await db.execute(
            select(BillingProfile).where(BillingProfile.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "id": row.id,
        "user_id": row.user_id,
        "full_name": row.full_name,
        "email": row.email,
        "phone": row.phone,
        "address_line1": row.address_line1,
        "address_line2": row.address_line2,
        "city": row.city,
        "region": row.region,
        "postal_code": row.postal_code,
        "country": row.country,
        "tax_id": row.tax_id,
    }


async def save_profile(user_id: str, body: BillingProfileIn, db: AsyncSession) -> dict:
    row = (
        await db.execute(
            select(BillingProfile).where(BillingProfile.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        row = BillingProfile(id=str(uuid.uuid4()), user_id=user_id)
        db.add(row)
    for field in ("full_name", "email", "phone", "address_line1",
                  "address_line2", "city", "region", "postal_code",
                  "country", "tax_id"):
        setattr(row, field, getattr(body, field))
    row.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(row)
    result = await get_profile(user_id, db)
    assert result is not None
    return result


async def list_methods(user_id: str, db: AsyncSession) -> list[dict]:
    rows = (
        await db.execute(
            select(PaymentMethod)
            .where(PaymentMethod.user_id == user_id)
            .order_by(PaymentMethod.is_default.desc(),
                      PaymentMethod.created_at.desc())
        )
    ).scalars().all()
    return [_serialize_method(r) for r in rows]


async def _unset_others_default(user_id: str, db: AsyncSession, keep_id: str) -> None:
    rows = (
        await db.execute(
            select(PaymentMethod).where(
                PaymentMethod.user_id == user_id,
                PaymentMethod.is_default.is_(True),
                PaymentMethod.id != keep_id,
            )
        )
    ).scalars().all()
    for r in rows:
        r.is_default = False
        db.add(r)


async def add_method(user_id: str, body: PaymentMethodIn, db: AsyncSession) -> dict:
    provider = (body.provider or _MANUAL_PROVIDER).strip().lower()
    provider_pm_id: str | None = None
    if provider == _MANUAL_PROVIDER:
        verified = False
    elif provider == "stub":
        from .providers import get_payment_provider

        gw = get_payment_provider("stub")
        if body.provider_token:
            gw.verify_token(body.provider_token)
            provider_pm_id = body.provider_token
        else:
            tok = gw.tokenize(
                brand=body.brand,
                last4=body.last4,
                exp_month=body.exp_month,
                exp_year=body.exp_year,
                holder_name=body.holder_name,
            )
            provider_pm_id = tok["token"]
        verified = True
    else:
        # Real gateway ids fail loudly until keys are configured
        # (see providers.py) — never persisted for an unverifiable claim.
        from .providers import get_payment_provider

        get_payment_provider(provider)
        verified = False
    if _expired(body.exp_month, body.exp_year):
        raise ValueError("Card is already expired.")
    existing = await list_methods(user_id, db)
    row = PaymentMethod(
        id=str(uuid.uuid4()),
        user_id=user_id,
        brand=body.brand.strip().lower()[:20],
        last4=body.last4,
        exp_month=body.exp_month,
        exp_year=body.exp_year,
        holder_name=(body.holder_name or "").strip() or None,
        # First card becomes the default automatically.
        is_default=body.is_default or not existing,
        provider=provider,
        provider_payment_method_id=provider_pm_id,
        verified=verified,
    )
    db.add(row)
    await db.flush()
    if row.is_default:
        await _unset_others_default(user_id, db, row.id)
    await db.commit()
    await db.refresh(row)
    return _serialize_method(row)


async def _owned_method(method_id: str, user_id: str, db: AsyncSession):
    row = (
        await db.execute(
            select(PaymentMethod).where(
                PaymentMethod.id == method_id,
                PaymentMethod.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("Payment method not found.")
    return row


async def remove_method(method_id: str, user_id: str, db: AsyncSession) -> None:
    row = await _owned_method(method_id, user_id, db)
    was_default = row.is_default
    await db.delete(row)
    await db.flush()
    if was_default:
        # Promote the newest remaining card so the account keeps a default.
        nxt = (
            await db.execute(
                select(PaymentMethod)
                .where(PaymentMethod.user_id == user_id)
                .order_by(PaymentMethod.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if nxt is not None:
            nxt.is_default = True
            db.add(nxt)
    await db.commit()


async def set_default(method_id: str, user_id: str, db: AsyncSession) -> dict:
    row = await _owned_method(method_id, user_id, db)
    row.is_default = True
    db.add(row)
    await db.flush()
    await _unset_others_default(user_id, db, row.id)
    await db.commit()
    await db.refresh(row)
    return _serialize_method(row)


# ── Plan + AI credits (D1) ─────────────────────────────────

async def get_budget(tenant_id: str, db: AsyncSession) -> dict:
    """Tenant-facing wallet: plan + durable available balance.

    The DB wallet is authoritative. A tenant that predates the ledger gets its
    one-time opening baseline on first read; after that this is a plain row
    read. Redis is never consulted for the number.
    """
    from ..users.models import User
    from .ledger import OPENING_KEY_PREFIX, ensure_ledger_initialized
    from .models import BillingEvent
    from .units import micro_to_cents_floor, wallet_micro_usd

    user = await db.get(User, tenant_id)
    if user is None:
        raise ValueError("Tenant not found.")
    fallback_micro = wallet_micro_usd(user)
    plan = user.plan or "free"
    try:
        from .entitlements import get_effective_plan

        effective, _status, _by, _until, _override = await get_effective_plan(
            tenant_id, db
        )
        plan = effective.slug
    except Exception as e:
        logger.warning(
            "Could not resolve effective plan for %s; using user.plan: %s",
            tenant_id,
            e,
        )
    try:
        # Fast path: after cutover the opening row exists, so a dashboard read
        # is a plain row read with no wallet lock. Only a tenant that still
        # predates the ledger pays for the one-time reconstruction.
        opening = (
            await db.execute(
                select(BillingEvent.id).where(
                    BillingEvent.tenant_id == tenant_id,
                    BillingEvent.idempotency_key == f"{OPENING_KEY_PREFIX}{tenant_id}",
                )
            )
        ).scalar_one_or_none()
        if opening is not None:
            balance_micro = fallback_micro
        else:
            await ensure_ledger_initialized(tenant_id, db)
            await db.commit()
            balance_micro = wallet_micro_usd(user)
    except Exception as e:
        logger.exception(
            "Wallet read failed for %s; showing the last committed DB balance: %s",
            tenant_id,
            e,
        )
        await db.rollback()
        balance_micro = fallback_micro
    from . import pricing

    await pricing.ensure_fresh(db)
    per_usd = pricing.sc_per_usd()
    balance = micro_to_cents_floor(balance_micro)
    return {
        "plan": plan,
        "balance_cents": balance,
        "balance_micro_usd": balance_micro,
        "balance_dollars": round(balance_micro / 1_000_000, 2),
        "currency": "usd",
        # Credits are the customer-facing unit; micro-USD is the ledger's
        # authoritative storage unit. Cents remain for compatibility.
        "credits_per_usd": per_usd,
        "balance_credits": round((balance_micro / 1_000_000) * per_usd, 2),
    }


async def grant_trial_credit(user, db: AsyncSession) -> bool:
    """Give a new tenant the one-time free-trial AI credit.

    Runs inside the signup transaction, after the user row has an id. The
    ledger key is the idempotency boundary: a retried signup, a duplicate
    social callback or a backfill run cannot grant the same tenant twice.
    The wallet, ledger event and subscription move together; a failure here
    rolls the signup back instead of silently creating a zero-credit account.
    """
    from ...config import settings
    from .units import (
        cents_to_micro,
        micro_to_cents_floor,
        set_wallet_micro,
        wallet_micro_usd,
    )

    key = f"trial:{user.id}"
    existing = (
        await db.execute(
            select(BillingEvent.id).where(
                BillingEvent.tenant_id == user.id,
                BillingEvent.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False

    amount = max(0, int(settings.TRIAL_CREDIT_CENTS))
    if amount == 0:
        return False
    now = datetime.now(timezone.utc)
    trial_end = now + timedelta(days=max(0, int(settings.FREE_TRIAL_DAYS)))

    plan = (
        await db.execute(
            select(Plan).where(Plan.slug == "free-trial", Plan.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if plan is not None:
        sub = (
            await db.execute(
                select(TenantSubscription).where(
                    TenantSubscription.tenant_id == user.id
                )
            )
        ).scalar_one_or_none()
        if sub is None:
            db.add(
                TenantSubscription(
                    tenant_id=user.id,
                    plan_id=plan.id,
                    status="active",
                    granted_by="signup",
                    period_start=now,
                    period_end=trial_end,
                )
            )
        elif (user.plan or "free") == "free":
            sub.plan_id = plan.id
            sub.status = "active"
            sub.granted_by = "signup"
            sub.period_start = sub.period_start or now
            sub.period_end = sub.period_end or trial_end

    balance_micro = wallet_micro_usd(user) + cents_to_micro(amount)
    set_wallet_micro(user, balance_micro)
    if (user.plan or "free") == "free":
        user.plan = "free-trial"
    db.add(
        BillingEvent(
            id=str(uuid.uuid4()),
            tenant_id=user.id,
            kind="plan_grant",
            status="posted",
            amount_cents=amount,
            reserved_cents=0,
            amount_micro_usd=cents_to_micro(amount),
            reserved_micro_usd=0,
            balance_after_cents=micro_to_cents_floor(balance_micro),
            balance_after_micro_usd=balance_micro,
            idempotency_key=key,
            note=f"Free trial credit (${amount / 100:.2f})",
            created_by="signup",
        )
    )
    await db.flush()
    return True


async def grant_plan(user_id: str, plan: str, add_credit_cents: int,
                     note: str | None, created_by: str | None,
                     db: AsyncSession) -> dict:
    """Admin purchase flow: set the plan, add credits, ledger it, sync Redis.

    The plan's own ``included_credit_cents`` is bundled on a plan change, so
    the wallet matches the card the tenant saw. The grant adds to the locked
    durable wallet; it never recomputes a balance from grants, so a top-up
    cannot re-grant credit the tenant already spent. The subscription row is
    updated here as well so entitlement checks and the wallet cannot disagree.
    """
    from ..users.models import User
    from .budget import PLAN_INCLUDED_CENTS, sync_balance
    from .ledger import ensure_ledger_initialized
    from .units import (
        cents_to_micro,
        micro_to_cents_floor,
        set_wallet_micro,
        wallet_micro_usd,
    )

    if plan not in ("free", "pro"):
        raise ValueError("Unknown plan.")
    plan_row = (
        await db.execute(select(Plan).where(Plan.slug == plan))
    ).scalar_one_or_none()
    # Serialise grants so two admins cannot lose one top-up to a
    # read-modify-write race.
    user = (
        await db.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")
    old_plan = user.plan or "free"
    plan_changed = old_plan != plan
    if plan_changed:
        bundled = (
            plan_row.included_credit_cents
            if plan_row is not None
            else PLAN_INCLUDED_CENTS.get(plan, 0)
        )
    else:
        bundled = 0
    total_add = (add_credit_cents or 0) + bundled

    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one_or_none()
    if plan_row is not None and plan_changed:
        if sub is None:
            db.add(
                TenantSubscription(
                    tenant_id=user_id,
                    plan_id=plan_row.id,
                    status="active",
                    granted_by=created_by or "admin",
                )
            )
        else:
            sub.plan_id = plan_row.id
            sub.status = "active"
            sub.granted_by = created_by or "admin"
            sub.granted_until = None

    await ensure_ledger_initialized(user_id, db)
    before_micro = wallet_micro_usd(user)
    new_micro = before_micro + cents_to_micro(total_add)
    user.plan = plan
    set_wallet_micro(user, new_micro)
    new_balance = micro_to_cents_floor(new_micro)
    db.add(BillingEvent(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        kind="plan_grant" if plan_changed else "credit_topup",
        status="posted",
        amount_cents=total_add,
        reserved_cents=0,
        amount_micro_usd=cents_to_micro(total_add),
        reserved_micro_usd=0,
        balance_after_cents=new_balance,
        balance_after_micro_usd=new_micro,
        note=note,
        created_by=created_by,
    ))
    await db.commit()
    synced = await sync_balance(user_id, new_balance)
    if not synced:
        logger.warning(
            "Plan grant committed; Redis mirror sync failed: tenant=%s balance=%s¢",
            user_id,
            new_balance,
        )
    logger.info("Plan grant: tenant=%s plan=%s +%s¢ (by=%s)", user_id, plan, total_add, created_by)
    return {
        "plan": plan,
        "balance_cents": new_balance,
        "balance_micro_usd": new_micro,
        "balance_dollars": round(new_micro / 1_000_000, 2),
        "currency": "usd",
    }


async def apply_plan_change(
    user_id: str,
    plan_slug: str,
    *,
    granted_until: datetime | None,
    note: str | None,
    created_by: str | None,
    idempotency_key: str | None,
    db: AsyncSession,
) -> dict:
    """Switch one tenant's plan and grant its included credit atomically.

    The caller owns the transaction commit. The user row is locked before the
    idempotency check so concurrent retries cannot both grant credit. A plan
    reapplication without a plan change never grants the included amount again.
    """
    from ..users.models import User
    from .ledger import ensure_ledger_initialized
    from .units import (
        cents_to_micro,
        micro_to_cents_floor,
        set_wallet_micro,
        wallet_micro_usd,
    )

    slug = (plan_slug or "").strip()
    if not slug or len(slug) > 40:
        raise ValueError("Invalid plan identifier.")
    plan = (
        await db.execute(
            select(Plan).where(Plan.slug == slug, Plan.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if plan is None:
        raise ValueError("Plan not found.")

    user = (
        await db.execute(select(User).where(User.id == user_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")

    key = idempotency_key or f"plan-change:{user_id}:{uuid.uuid4()}"
    existing = (
        await db.execute(
            select(BillingEvent).where(
                BillingEvent.tenant_id == user_id,
                BillingEvent.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        balance_micro = wallet_micro_usd(user)
        balance = micro_to_cents_floor(balance_micro)
        return {
            "plan_slug": user.plan or "free",
            "plan_name": plan.name,
            "balance_cents": balance,
            "balance_micro_usd": balance_micro,
            "balance_dollars": round(balance_micro / 1_000_000, 2),
            "granted_credit_cents": 0,
            "duplicate": True,
        }

    sub = (
        await db.execute(
            select(TenantSubscription)
            .where(TenantSubscription.tenant_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    current_plan = await db.get(Plan, sub.plan_id) if sub is not None else None
    old_slug = current_plan.slug if current_plan is not None else (user.plan or "free")
    plan_changed = old_slug != plan.slug
    included = max(0, int(plan.included_credit_cents or 0)) if plan_changed else 0

    if sub is None:
        sub = TenantSubscription(
            tenant_id=user_id,
            plan_id=plan.id,
            status="active",
            granted_by=created_by or "admin",
            granted_until=granted_until,
        )
        db.add(sub)
    else:
        sub.plan_id = plan.id
        sub.status = "active"
        sub.granted_by = created_by or "admin"
        sub.granted_until = granted_until
    user.plan = plan.slug

    balance_micro = wallet_micro_usd(user)
    if plan_changed:
        if included > 0:
            await ensure_ledger_initialized(user_id, db)
            balance_micro = wallet_micro_usd(user)
        added_micro = cents_to_micro(included)
        if added_micro:
            balance_micro += added_micro
            set_wallet_micro(user, balance_micro)
        # Record the plan-change grant row even when included credit is zero
        # (idempotency/audit boundary, exactly like the legacy behavior).
        db.add(
            BillingEvent(
                id=str(uuid.uuid4()),
                tenant_id=user_id,
                kind="plan_grant",
                status="posted",
                amount_cents=included,
                reserved_cents=0,
                amount_micro_usd=added_micro,
                reserved_micro_usd=0,
                balance_after_cents=micro_to_cents_floor(balance_micro),
                balance_after_micro_usd=balance_micro,
                idempotency_key=key,
                note=(note or f"Included credit for {plan.name}")[:500],
                created_by=(created_by or "admin")[:36],
            )
        )
    balance = micro_to_cents_floor(balance_micro)
    await db.flush()
    return {
        "plan_slug": plan.slug,
        "plan_name": plan.name,
        "balance_cents": balance,
        "balance_micro_usd": balance_micro,
        "balance_dollars": round(balance_micro / 1_000_000, 2),
        "granted_credit_cents": included,
        "duplicate": False,
    }


def add_months(value: datetime, months: int) -> datetime:
    """Calendar-aware month addition (Jan 31 + 1 month clamps to Feb 28/29)."""
    index = value.month - 1 + int(months)
    year = value.year + index // 12
    month = index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def assign_subscription_term(
    db: AsyncSession,
    tenant_id: str,
    *,
    plan_slug: str,
    months: int,
    amount_cents: int = 0,
    credit_allowance_cents: int = 0,
    payment_method: str = "wire",
    payment_reference: str | None = None,
    note: str | None = None,
    created_by: str | None = None,
    idempotency_key: str | None = None,
    start_at: datetime | None = None,
) -> dict:
    """Sell or extend a paid term (wire transfer today, gateway later).

    The plan switch runs through ``apply_plan_change`` so the wallet, included
    credit and entitlement row stay consistent. The term is appended to
    ``tenant_subscription_terms`` (immutable history for finance) and mirrored
    on the live subscription. Consecutive purchases extend from the current
    ``period_end`` instead of truncating paid time. The caller owns the commit.
    """
    from ..users.models import User
    from .models import TenantSubscriptionTerm

    months = int(months)
    if not 1 <= months <= 36:
        raise ValueError("Term length must be between 1 and 36 months.")
    amount = max(0, int(amount_cents or 0))

    # Lock the tenant once. apply_plan_change re-locks the same row inside the
    # same transaction (a no-op), so credit and term cannot race.
    user = (
        await db.execute(select(User).where(User.id == tenant_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")

    key = (idempotency_key or "").strip() or None
    if key is not None:
        existing = (
            await db.execute(
                select(TenantSubscriptionTerm).where(
                    TenantSubscriptionTerm.tenant_id == tenant_id,
                    TenantSubscriptionTerm.idempotency_key == key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {
                "term": existing,
                "duplicate": True,
                "granted_credit_cents": 0,
                "balance_cents": int(user.ai_credit_cents or 0),
                "balance_micro_usd": (
                    int(user.ai_credit_micro_usd)
                    if user.ai_credit_micro_usd is not None
                    else int(user.ai_credit_cents or 0) * 10_000
                ),
            }

    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    period_start = _aware(start_at) if start_at is not None else now
    if sub is not None and sub.period_end is not None:
        current_end = _aware(sub.period_end)
        # Extend an unexpired term; a lapsed one restarts now.
        if current_end > period_start:
            period_start = current_end
    period_end = add_months(period_start, months)

    result = await apply_plan_change(
        tenant_id,
        plan_slug,
        granted_until=None,
        note=note,
        created_by=created_by,
        idempotency_key=f"term-plan:{key}" if key else None,
        db=db,
    )
    plan = (
        await db.execute(select(Plan).where(Plan.slug == plan_slug))
    ).scalar_one()
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one()
    sub.period_start = period_start
    sub.period_end = period_end
    sub.interval_months = months
    sub.paid_amount_cents = amount
    sub.auto_renew = False  # a wire transfer cannot renew itself
    sub.cancel_at_period_end = False
    sub.payment_method = (payment_method or "wire")[:20]
    sub.last_payment_reference = (payment_reference or "")[:120] or None
    sub.status = "active"
    # A paid term supersedes a promo window; otherwise granted_until would
    # keep the plan alive past period_end.
    sub.granted_until = None
    if credit_allowance_cents is not None:
        sub.credit_allowance_cents = max(0, int(credit_allowance_cents))

    # Integer cents per month; the final month absorbs the remainder.
    monthly = amount // months if months else 0
    term = TenantSubscriptionTerm(
        tenant_id=tenant_id,
        plan_id=plan.id,
        plan_slug=plan.slug,
        plan_name=plan.name,
        months=months,
        amount_cents=amount,
        monthly_amount_cents=monthly,
        credit_allowance_cents=max(0, int(credit_allowance_cents or 0)),
        period_start=period_start,
        period_end=period_end,
        payment_method=(payment_method or "wire")[:20],
        payment_reference=(payment_reference or "")[:120] or None,
        note=(note or "")[:500] or None,
        idempotency_key=key,
        created_by=(created_by or "admin")[:64],
    )
    db.add(term)
    await db.flush()
    try:
        from .allowance import first_allowance_grant

        await first_allowance_grant(db, term)
    except Exception:
        logger.exception(
            "First credit allowance grant failed for term %s (tenant %s)",
            term.id,
            tenant_id,
        )
    return {
        "term": term,
        "duplicate": False,
        "granted_credit_cents": result["granted_credit_cents"],
        "balance_cents": result["balance_cents"],
    }


async def update_subscription_allowance(
    db: AsyncSession,
    tenant_id: str,
    *,
    allowance_cents: int,
    note: str | None = None,
    created_by: str | None = None,
    apply_now: bool = False,
) -> tuple[TenantSubscription, int]:
    """Change the monthly AI-credit allowance for the current term.

    By default the wallet is not rewritten mid-month: the new allowance takes
    effect at the next month boundary. ``apply_now`` (an explicit admin choice)
    also tops the wallet up to the new allowance and rewrites the in-progress
    month's snapshot, so the credit log and the wallet agree immediately.

    Returns the subscription and the cents granted to the wallet now (0 when
    nothing was applied).
    """
    if not 0 <= int(allowance_cents) <= 100_000_000:
        raise ValueError("Allowance out of range.")
    sub = (
        await db.execute(
            select(TenantSubscription)
            .where(TenantSubscription.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if sub is None:
        raise ValueError("No subscription for this tenant.")
    sub.credit_allowance_cents = int(allowance_cents)

    from .models import TenantSubscriptionTerm

    term = (
        await db.execute(
            select(TenantSubscriptionTerm)
            .where(TenantSubscriptionTerm.tenant_id == tenant_id)
            .order_by(TenantSubscriptionTerm.period_start.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if term is not None:
        term.credit_allowance_cents = int(allowance_cents)

    granted = 0
    if apply_now and term is not None:
        granted = await _apply_allowance_to_current_month(
            db, tenant_id, term_id=term.id,
            allowance_cents=int(allowance_cents),
            note=note, created_by=created_by,
        )
    await db.flush()
    return sub, granted


async def _apply_allowance_to_current_month(
    db: AsyncSession,
    tenant_id: str,
    *,
    term_id: str,
    allowance_cents: int,
    note: str | None,
    created_by: str | None,
) -> int:
    """Top the wallet up to an allowance and update the in-progress snapshot.

    Only the month that is running right now is touched: closed months are
    history. The top-up is the difference to the allowance (never a negative
    adjustment), recorded in the ledger like any grant so the wallet and the
    audit trail stay in step. Returns the granted cents.
    """
    from uuid import uuid4

    from ..users.models import User
    from .ledger import BillingEvent
    from .models import TenantSubscriptionSnapshot
    from .units import (
        cents_to_micro,
        micro_to_cents_ceil,
        micro_to_cents_floor,
        set_wallet_micro,
        wallet_micro_usd,
    )

    now = datetime.now(timezone.utc)
    snapshot = (
        await db.execute(
            select(TenantSubscriptionSnapshot)
            .where(
                TenantSubscriptionSnapshot.term_id == term_id,
                TenantSubscriptionSnapshot.month_start <= now,
                TenantSubscriptionSnapshot.month_end > now,
            )
            .order_by(TenantSubscriptionSnapshot.month_start.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if snapshot is None:
        # No month is running (term has not started or already ended): the
        # allowance applies when the next month opens.
        return 0

    user = (
        await db.execute(select(User).where(User.id == tenant_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        return 0

    allowance_micro = cents_to_micro(allowance_cents)
    current_micro = wallet_micro_usd(user)
    granted_micro = max(0, allowance_micro - current_micro)
    if granted_micro:
        new_micro = current_micro + granted_micro
        set_wallet_micro(user, new_micro)
        granted_cents = micro_to_cents_ceil(granted_micro)
        db.add(
            BillingEvent(
                id=str(uuid4()),
                tenant_id=tenant_id,
                kind="credit_adjust",
                status="posted",
                amount_cents=granted_cents,
                reserved_cents=0,
                amount_micro_usd=granted_micro,
                reserved_micro_usd=0,
                balance_after_cents=micro_to_cents_floor(new_micro),
                balance_after_micro_usd=new_micro,
                note=(note or "AI-credit allowance applied to the current month")[:500],
                created_by=created_by,
            )
        )
    else:
        granted_cents = 0
    snapshot.allowance_cents = allowance_cents
    snapshot.balance_after_cents = micro_to_cents_floor(wallet_micro_usd(user))
    return granted_cents


async def set_subscription_status(
    db: AsyncSession,
    tenant_id: str,
    *,
    status: str,
    cancel_at_period_end: bool | None = None,
) -> TenantSubscription:
    """Admin lifecycle change: active, canceled (runs to period_end) or expired.

    A canceled term keeps access until ``period_end``; expired cuts it at once.
    Both are reversible by assigning a new term.
    """
    if status not in ("active", "canceled", "expired"):
        raise ValueError("Unknown subscription status.")
    sub = (
        await db.execute(
            select(TenantSubscription)
            .where(TenantSubscription.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if sub is None:
        raise ValueError("No subscription for this tenant.")
    sub.status = status
    if cancel_at_period_end is not None:
        sub.cancel_at_period_end = cancel_at_period_end
    # Manual terms never auto-renew; activating again is an explicit admin act.
    sub.auto_renew = False
    await db.flush()
    return sub


async def grant_credit(
    user_id: str,
    amount_cents: int,
    note: str | None,
    created_by: str | None,
    db: AsyncSession,
    *,
    idempotency_key: str | None = None,
) -> dict:
    """Add AI credit without changing the tenant's plan.

    Unlike the legacy ``grant_plan`` flow this works for free-trial and
    enterprise tenants too. The wallet row is locked, the ledger row and the
    balance move in one transaction, and an optional idempotency key makes a
    double-click or a retried request harmless.
    """
    from ..users.models import User
    from .budget import sync_balance
    from .ledger import ensure_ledger_initialized
    from .units import (
        cents_to_micro,
        micro_to_cents_floor,
        set_wallet_micro,
        wallet_micro_usd,
    )

    amount = int(amount_cents or 0)
    if amount <= 0:
        raise ValueError("Credit amount must be greater than zero.")
    if amount > 1_000_000:
        raise ValueError("Credit amount exceeds the per-grant limit.")

    if idempotency_key:
        existing = (
            await db.execute(
                select(BillingEvent).where(
                    BillingEvent.tenant_id == user_id,
                    BillingEvent.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            user = await db.get(User, user_id)
            if user is None:
                raise ValueError("Tenant not found.")
            balance_micro = wallet_micro_usd(user)
            balance = micro_to_cents_floor(balance_micro)
            return {
                "plan": user.plan or "free",
                "balance_cents": balance,
                "balance_micro_usd": balance_micro,
                "balance_dollars": round(balance_micro / 1_000_000, 2),
                "currency": "usd",
                "granted_cents": 0,
                "duplicate": True,
            }

    user = (
        await db.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if user is None:
        raise ValueError("Tenant not found.")

    await ensure_ledger_initialized(user_id, db)
    before_micro = wallet_micro_usd(user)
    new_micro = before_micro + cents_to_micro(amount)
    set_wallet_micro(user, new_micro)
    new_balance = micro_to_cents_floor(new_micro)
    db.add(
        BillingEvent(
            id=str(uuid.uuid4()),
            tenant_id=user_id,
            kind="credit_topup",
            status="posted",
            amount_cents=amount,
            reserved_cents=0,
            amount_micro_usd=cents_to_micro(amount),
            reserved_micro_usd=0,
            balance_after_cents=new_balance,
            balance_after_micro_usd=new_micro,
            note=note,
            created_by=created_by,
            idempotency_key=idempotency_key,
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent request with the same idempotency key won the unique
        # index. The grant already exists; report the current wallet.
        await db.rollback()
        user = await db.get(User, user_id)
        if user is None:
            raise ValueError("Tenant not found.")
        return {
            "plan": user.plan or "free",
            "balance_cents": micro_to_cents_floor(wallet_micro_usd(user)),
            "balance_micro_usd": wallet_micro_usd(user),
            "balance_dollars": round(wallet_micro_usd(user) / 1_000_000, 2),
            "currency": "usd",
            "granted_cents": 0,
            "duplicate": True,
        }

    synced = await sync_balance(user_id, new_balance)
    if not synced:
        logger.warning(
            "Credit top-up committed; Redis mirror sync failed: tenant=%s balance=%s¢",
            user_id,
            new_balance,
        )
    logger.info("Credit top-up: tenant=%s +%s¢ (by=%s)", user_id, amount, created_by)
    return {
        "plan": user.plan or "free",
        "balance_cents": new_balance,
        "balance_micro_usd": new_micro,
        "balance_dollars": round(new_micro / 1_000_000, 2),
        "currency": "usd",
        "granted_cents": amount,
        "duplicate": False,
    }

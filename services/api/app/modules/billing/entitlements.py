"""Plan entitlements — resolves a tenant's effective plan and enforces limits.

The wallet (billing/ledger.py) is the source of truth for *credit balance*.
This module is the source of truth for *what a tenant is allowed to do*:
which features are enabled and which numeric caps apply.

Effective plan = base subscription plan + any active admin/promo override
(granted_until in the future). When an override expires, the tenant
silently drops to the base plan's limits — no code deploy required. This
is what makes time-limited promos (e.g. "free Pro for early adopters")
safe to run and to revoke.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Plan, TenantSubscription

logger = logging.getLogger(__name__)

# Overridable in tests (defaults to the production session factory).
_session_factory = None


def _get_session_factory():
    if _session_factory is not None:
        return _session_factory
    from ...database import async_session

    return async_session


class EntitlementDenied(Exception):
    """Raised when a tenant's effective plan lacks a required feature or quota.

    Carries the feature key (or "quota") so the API layer can attach a
    machine-readable header — the dashboard shows an upgrade prompt instead
    of a bare 403.
    """

    def __init__(self, message: str, feature: str | None = None):
        super().__init__(message)
        self.feature = feature


#: Response header marking a 403/429 as a plan-limit denial rather than a
#: permission or auth failure. Value is the feature key, or "quota".
ENTITLEMENT_DENIED_HEADER = "X-Entitlement-Denied"


def entitlement_403(detail: str, feature: str | None = None):
    """Build a 403 that the dashboard renders as an upgrade prompt.

    Use this (instead of a bare HTTPException) for every plan/feature gate
    so tenants always get the same "this is premium" path.
    """
    from fastapi import HTTPException

    return HTTPException(
        status_code=403,
        detail=detail,
        headers={ENTITLEMENT_DENIED_HEADER: feature or "plan"},
    )


@dataclass
class Entitlements:
    plan_slug: str
    plan_name: str
    status: str
    # Numeric caps (None = unlimited).
    max_channels: int | None
    max_messages_per_month: int | None
    included_credit_cents: int
    # Google Business Profile location cap (None = unlimited). Defaulted so
    # callers constructing Entitlements for older caps keep working.
    max_locations: int | None = None
    # Workspace seat cap (None = unlimited).
    max_team_members: int | None = None
    # Daily manual reply-regeneration cap (None = unlimited).
    max_regenerations_day: int | None = None
    # Review Campaign caps (None = unlimited).
    max_campaigns_per_month: int | None = None
    max_campaign_days: int | None = None
    max_quick_research_month: int | None = None
    max_deep_research_month: int | None = None
    # Feature flags.
    features: dict[str, bool] = field(default_factory=dict)
    # The plan's raw baseline before the tenant override is applied.
    plan_features: dict[str, bool] = field(default_factory=dict)
    # The per-tenant override keys that produced `features` (empty = inherit).
    features_override: dict[str, bool] = field(default_factory=dict)
    # Promo override state.
    granted_by: str | None = None
    granted_until: datetime | None = None
    promo_active: bool = False
    # Effective plan access used by gates that must not treat a lapsed term as
    # an active free-trial plan. Non-MCP entitlements keep their existing
    # free-trial fallback behaviour.
    access_active: bool = True
    access_reason: str = "active"
    trial_ends_at: datetime | None = None

    def has_feature(self, key: str) -> bool:
        return bool(self.features.get(key, False))

    def channel_quota_ok(self, current_count: int) -> bool:
        if self.max_channels is None:
            return True
        return current_count < self.max_channels

    def message_quota_ok(self, used_this_month: int) -> bool:
        if self.max_messages_per_month is None:
            return True
        return used_this_month < self.max_messages_per_month

    def location_quota_ok(self, current_count: int) -> bool:
        if self.max_locations is None:
            return True
        return current_count < self.max_locations

    def team_member_quota_ok(self, current_count: int) -> bool:
        if self.max_team_members is None:
            return True
        return current_count < self.max_team_members

    def regeneration_quota_ok(self, used_today: int) -> bool:
        if self.max_regenerations_day is None:
            return True
        return used_today < self.max_regenerations_day

    def campaign_quota_ok(self, used_this_month: int) -> bool:
        if self.max_campaigns_per_month is None:
            return True
        return used_this_month < self.max_campaigns_per_month

    def campaign_days_ok(self, days: int) -> bool:
        if self.max_campaign_days is None:
            return True
        return 1 <= days <= self.max_campaign_days


def merge_feature_override(
    plan_features: dict | None, override: dict | None
) -> dict[str, bool]:
    """Merge per-tenant overrides over the plan baseline.

    Override keys win per key (True forces a feature on, False forces it
    off); absent keys inherit the plan. Only override keys are checked
    against the catalog: a typo can then never enable something unknown,
    while a pre-catalog key already stored on a plan keeps working exactly
    as it did before overrides existed.
    """
    from .features import FEATURE_KEYS

    merged: dict[str, bool] = {k: bool(v) for k, v in (plan_features or {}).items()}
    for k, v in (override or {}).items():
        if k in FEATURE_KEYS:
            merged[k] = bool(v)
    return merged


# Used only when the admin config row does not exist yet (fresh database).
DEFAULT_SUBSCRIPTION_GRACE_DAYS = 3


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive timestamps; Postgres returns aware ones."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _subscription_grace_days(db: AsyncSession) -> int:
    """Admin-configured grace after period_end, from the DB (no deploy).

    Queried only when a subscription actually has a period_end, so legacy rows
    cost nothing. This is a single primary-key lookup on the same session.
    """
    from ..admin.models import PlatformConfig

    row = (
        await db.execute(select(PlatformConfig).where(PlatformConfig.id == "default"))
    ).scalar_one_or_none()
    if row is None:
        return DEFAULT_SUBSCRIPTION_GRACE_DAYS
    return max(0, int(row.subscription_grace_days))


def _term_grants_access(sub: TenantSubscription, now: datetime, grace_days: int) -> bool:
    """Whether a stored subscription still grants its plan.

    Legacy rows without ``period_end`` keep their plan: no expiry was ever
    recorded, and a deploy must not lock existing tenants out. Once an admin
    assigns a term, ``period_end`` is authoritative:

    - active/trialing: through ``period_end`` + grace (a late wire transfer);
    - canceled/expired: through ``period_end`` (paid time is not refunded);
    - anything else: no access.
    """
    if sub.period_end is None:
        return True
    period_end = _as_utc(sub.period_end)
    status = (sub.status or "active").lower()
    if status in ("canceled", "expired"):
        return now <= period_end
    if status not in ("active", "trialing"):
        return False
    return now <= period_end + timedelta(days=max(0, grace_days))


@dataclass(frozen=True)
class PlanAccess:
    """Whether the workspace has a live plan/trial/promo for gated surfaces."""

    active: bool
    reason: str
    trial_ends_at: datetime | None = None


@dataclass(frozen=True)
class _EffectivePlan:
    plan: Plan
    status: str
    granted_by: str | None
    granted_until: datetime | None
    override: dict
    access_active: bool
    access_reason: str
    trial_ends_at: datetime | None


def _term_access_state(
    plan: Plan, sub: TenantSubscription, now: datetime, grace_days: int
) -> tuple[bool, str]:
    """MCP-facing access state for a subscription term.

    Kept separate from ``_term_grants_access`` so non-MCP entitlements retain
    their existing fallback semantics. Free trials never get the paid grace
    window; an explicitly expired subscription is inactive immediately even if
    its period_end is still in the future.
    """
    status = (sub.status or "active").lower()
    period_end = _as_utc(sub.period_end) if sub.period_end is not None else None
    is_trial = plan.slug == "free-trial"
    if status == "expired":
        return False, "trial_ended" if is_trial else "plan_expired"
    if period_end is None:
        # Legacy rows predating explicit terms are grandfathered.
        return True, "legacy"
    if is_trial:
        return (True, "trialing") if now <= period_end else (False, "trial_ended")
    if now <= period_end:
        return True, ("trialing" if status == "trialing" else "active")
    if status in ("active", "trialing") and now <= period_end + timedelta(
        days=max(0, grace_days)
    ):
        return True, "grace"
    return False, "plan_expired"


async def _resolve_effective_plan(
    tenant_id: str, db: AsyncSession
) -> _EffectivePlan:
    """Resolve the plan plus the live access state used by MCP gating."""
    row = (
        await db.execute(
            select(TenantSubscription, Plan)
            .outerjoin(Plan, Plan.id == TenantSubscription.plan_id)
            .where(TenantSubscription.tenant_id == tenant_id)
        )
    ).first()
    sub = row[0] if row is not None else None
    base_plan = row[1] if row is not None else None
    now = datetime.now(timezone.utc)

    if sub is not None:
        status = sub.status
        granted_by = sub.granted_by
        granted_until = sub.granted_until
        override = dict(sub.features_override or {})
        # Promo override: if granted_until is in the future, use the granted plan.
        if granted_until is not None and _as_utc(granted_until) > now:
            if base_plan is not None and base_plan.is_active:
                trial_ends = (
                    _as_utc(sub.period_end)
                    if base_plan.slug == "free-trial" and sub.period_end is not None
                    else None
                )
                return _EffectivePlan(
                    base_plan, status, granted_by, granted_until, override,
                    True, "promo", trial_ends,
                )
        # Otherwise use the base plan, but only while its paid term is live.
        if base_plan is not None and base_plan.is_active:
            grace_days = (
                await _subscription_grace_days(db)
                if sub.period_end is not None
                else 0
            )
            if _term_grants_access(sub, now, grace_days):
                access_active, access_reason = _term_access_state(
                    base_plan, sub, now, grace_days
                )
                trial_ends = (
                    _as_utc(sub.period_end)
                    if base_plan.slug == "free-trial" and sub.period_end is not None
                    else None
                )
                return _EffectivePlan(
                    base_plan, status, granted_by, granted_until, override,
                    access_active, access_reason, trial_ends,
                )

    # Fallback: free-trial plan (preserves the existing non-MCP behaviour).
    fallback = (
        await db.execute(
            select(Plan).where(Plan.slug == "free-trial", Plan.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if fallback is None:
        fallback = (
            await db.execute(
                select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)
            )
        ).scalar_one_or_none()
    if fallback is None:
        raise RuntimeError("No active plan found — seed the plans table.")
    if sub is None:
        # Legacy/test tenants without a subscription: keep the free-trial
        # fallback active. Signup creates an explicit trial term now.
        return _EffectivePlan(
            fallback, "active", None, None, {}, True, "legacy", None
        )

    is_trial = base_plan is not None and base_plan.slug == "free-trial"
    status_norm = (sub.status or "active").lower()
    period_end = _as_utc(sub.period_end) if sub.period_end is not None else None
    if base_plan is None or not base_plan.is_active:
        access_reason = "subscription_inactive"
    elif status_norm in ("canceled", "expired") or (
        period_end is not None and now > period_end
    ):
        access_reason = "trial_ended" if is_trial else "plan_expired"
    else:
        access_reason = "subscription_inactive"
    trial_ends = (
        period_end
        if is_trial and period_end is not None
        else None
    )
    return _EffectivePlan(
        fallback, "active", None, None, {}, False, access_reason, trial_ends
    )


async def get_effective_plan(tenant_id: str, db: AsyncSession) -> tuple[Plan, str, str | None, datetime | None, dict]:
    """Resolve (plan, status, granted_by, granted_until, features_override).

    Falls back to the free-trial plan if no subscription exists (override is
    then empty — there is no row to carry one).
    """
    resolved = await _resolve_effective_plan(tenant_id, db)
    return (
        resolved.plan,
        resolved.status,
        resolved.granted_by,
        resolved.granted_until,
        resolved.override,
    )


async def get_plan_access(tenant_id: str, db: AsyncSession) -> PlanAccess:
    """Live access state for gates that must distinguish a lapsed plan from a
    genuinely active free-trial fallback (MCP gateway, token exchange)."""
    resolved = await _resolve_effective_plan(tenant_id, db)
    return PlanAccess(
        active=resolved.access_active,
        reason=resolved.access_reason,
        trial_ends_at=resolved.trial_ends_at,
    )


async def get_entitlements(tenant_id: str, db: AsyncSession) -> Entitlements:
    from sqlalchemy import select

    from .models import TenantSubscription

    resolved = await _resolve_effective_plan(tenant_id, db)
    plan = resolved.plan
    status = resolved.status
    granted_by = resolved.granted_by
    granted_until = resolved.granted_until
    override = resolved.override
    now = datetime.now(timezone.utc)
    promo_active = granted_until is not None and _as_utc(granted_until) > now
    bonuses = (
        await db.execute(
            select(
                TenantSubscription.message_bonus,
                TenantSubscription.channels_bonus,
            ).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).first()
    message_limit = plan.max_messages_per_month
    channel_limit = plan.max_channels
    location_limit = plan.max_locations
    team_member_limit = plan.max_team_members
    regeneration_limit = plan.max_regenerations_day
    campaign_monthly_limit = plan.max_campaigns_per_month
    campaign_days_limit = plan.max_campaign_days
    quick_research_limit = plan.max_quick_research_month
    deep_research_limit = plan.max_deep_research_month
    # Top-ups are additive, never an absolute replacement. A plan change or a
    # plan-catalog edit therefore applies immediately without losing the
    # amount the tenant bought.
    if bonuses is not None:
        if message_limit is not None:
            message_limit += max(0, bonuses[0] or 0)
        if channel_limit is not None:
            channel_limit += max(0, bonuses[1] or 0)
    return Entitlements(
        plan_slug=plan.slug,
        plan_name=plan.name,
        status=status,
        max_channels=channel_limit,
        max_messages_per_month=message_limit,
        max_locations=location_limit,
        max_team_members=team_member_limit,
        max_regenerations_day=regeneration_limit,
        max_campaigns_per_month=campaign_monthly_limit,
        max_campaign_days=campaign_days_limit,
        max_quick_research_month=quick_research_limit,
        max_deep_research_month=deep_research_limit,
        included_credit_cents=plan.included_credit_cents,
        features=merge_feature_override(plan.features, override),
        plan_features={k: bool(v) for k, v in (plan.features or {}).items()},
        features_override=override,
        granted_by=granted_by,
        granted_until=granted_until,
        promo_active=promo_active,
        access_active=resolved.access_active,
        access_reason=resolved.access_reason,
        trial_ends_at=resolved.trial_ends_at,
    )


async def count_messages_this_month(tenant_id: str, db: AsyncSession) -> int:
    """Count outbound WhatsApp messages for the current calendar month.

    The plan's "messages" allowance is WhatsApp-only. Instagram, Facebook and
    every other channel have their own limits and must not consume it.
    """
    from datetime import datetime, timezone

    from sqlalchemy import func, select

    from ..channels.models import Channel, ChannelMessage

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    from ..channels.meta.spend_models import WhatsAppMonthlyUsage

    reserved_usage = (
        await db.execute(
            select(WhatsAppMonthlyUsage.used_count).where(
                WhatsAppMonthlyUsage.tenant_id == tenant_id,
                WhatsAppMonthlyUsage.month == month_start.date(),
            )
        )
    ).scalar_one_or_none()
    if reserved_usage is not None:
        return int(reserved_usage)
    # Compatibility for pre-migration/test databases with no counter row yet.
    channel_ids = (
        await db.execute(
            select(Channel.id).where(
                Channel.user_id == tenant_id,
                Channel.platform == "whatsapp",
            )
        )
    ).scalars().all()
    if not channel_ids:
        return 0
    result = await db.execute(
        select(func.count()).select_from(ChannelMessage).where(
            ChannelMessage.channel_id.in_(channel_ids),
            ChannelMessage.direction == "outbound",
            ChannelMessage.created_at >= month_start,
        )
    )
    return int(result.scalar() or 0)


async def check_feature(tenant_id: str, feature: str) -> None:
    """Raise EntitlementDenied if the tenant's effective plan lacks `feature`.

    Opens its own DB session so callers (e.g. the LLM gateway) don't need
    to thread one through. Fail-closed: a DB error denies rather than
    allowing free usage.
    """
    factory = _get_session_factory()
    async with factory() as db:
        ent = await get_entitlements(tenant_id, db)
        if not ent.has_feature(feature):
            raise EntitlementDenied(
                f"Feature '{feature}' is not included in plan '{ent.plan_slug}'.",
                feature=feature,
            )


def require_feature(feature: str):
    """FastAPI dependency: deny the route when the tenant's plan lacks `feature`.

    Used at router boundaries so whole product surfaces (reports, staff
    mentions, leads, Guard) share one fail-closed plan check. The endpoint
    still performs its own permission checks; this only adds the plan gate.
    """
    from fastapi import Depends

    from ...core.deps import get_current_user
    from ..team.context import tenant_id_of

    async def _dependency(user=Depends(get_current_user)) -> None:
        await check_feature(tenant_id_of(user), feature)

    return _dependency

"""X money controls: per-tenant monthly action metering + daily USD guard.

X bills the Sayvors app owner per API call, so every X action is counted
against the tenant BEFORE the call is made. Two layers, by design:

1. **Monthly per-action caps (this module's ``reserve``)** — the durable,
   source-of-truth limit. Units land in ``x_usage_daily`` day rows; the month
   total is the sum of those rows; the increment takes today's row
   ``FOR UPDATE`` so concurrent workers cannot both spend the tenant's last
   unit. Limits resolve per tenant: tenant override -> plan ``x_limits`` ->
   code defaults, then the tenant's admin-granted bonus is added on top
   (``effective_limits``). A reserved unit is never refunded: an X call that
   fails ambiguously may still have been billed/processed by X, so refunding
   would under-count real money — the same conservative rule the WhatsApp
   quota reservations use.
2. **Daily USD ceiling (the legacy Redis ``allow``)** — a global safety cap
   (``X_DAILY_BUDGET_USD``) that bounds blast radius while the monthly caps
   bound steady-state spend. It fails open on Redis errors: a cost control
   must not mute the assistant the way a security control would fail closed.

Metered-but-never-blocked actions (``limited=False``, e.g. inbound webhook
deliveries X charges us for whether we like it or not) are counted for cost
visibility and admin review, never refused — dropping a delivered DM would
lose a customer conversation to save a cent.

Reads fetched in pages (DM polling, mention backfill, analytics batches) are
metered with ``peek`` (check before the next fetch) + ``record`` (count what
the fetch actually returned), because their unit count is only known after
the billable call. Outbound writes whose units are known up front (a DM, a
Post, a media upload) use ``reserve``: check-and-count in one transaction,
then the caller makes the call.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ....config import settings
from ..models import XUsageDaily

logger = logging.getLogger(__name__)

# X's published unit prices (USD), one place for every caller.
COSTS_USD = {
    "dm_read": 0.010,
    "dm_create": 0.015,
    "post_read": 0.005,
    "post_create": 0.015,
    "post_create_with_url": 0.200,
    "media_metadata": 0.005,
    # User: Read (GET /users/me etc.) — priced above Post reads.
    "user_read": 0.010,
}

KEY_TTL_SECONDS = 2 * 24 * 60 * 60

# Hard ceiling for any single admin-set number: a tenant limit is a cost
# guardrail, never a licence to type 2^31 and disable it by accident.
MAX_X_LIMIT = 1_000_000


@dataclass(frozen=True)
class ActionSpec:
    """One metered X action: what X charges, the default monthly cap, and
    whether hitting the cap blocks the call (``limited``) or only records it."""

    label: str
    cost_usd: float
    default_limit: int | None  # None = unlimited unless a plan/tenant sets one
    limited: bool = True
    # Key into COSTS_USD for the legacy Redis daily-USD guard.
    redis_action: str = ""


ACTION_SPECS: dict[str, ActionSpec] = {
    "dm_create": ActionSpec("DM messages sent", COSTS_USD["dm_create"], 50),
    "post_create": ActionSpec("Posts published", COSTS_USD["post_create"], 50),
    "post_create_with_url": ActionSpec(
        "Posts with links", COSTS_USD["post_create_with_url"], 10
    ),
    "media_upload": ActionSpec(
        "Media uploads", COSTS_USD["media_metadata"], 50,
        redis_action="media_metadata",
    ),
    # Interaction: Delete is $0.010/request on X's table.
    "post_delete": ActionSpec(
        "Posts deleted", 0.010, 50, redis_action="post_read"
    ),
    "mention_read": ActionSpec(
        "Mentions fetched", COSTS_USD["post_read"], 500, redis_action="post_read"
    ),
    "dm_read": ActionSpec("DM reads (polling)", COSTS_USD["dm_read"], 1000),
    # Units are posts counted once per UTC day (X dedups re-reads within the
    # day), so the cap is in post-days: 3000 ≈ 100 posts tracked daily.
    "post_read": ActionSpec(
        "Post reads", COSTS_USD["post_read"], 3000, redis_action="post_read"
    ),
    # GET /users/me (profile + followers). Counted once per UTC day; the
    # 31 cap is one per day, mirroring X's own dedup window.
    "user_read": ActionSpec(
        "Profile & follower reads", COSTS_USD["user_read"], 31,
        redis_action="user_read",
    ),
    # Inbound deliveries: X bills per event whether we process it or not, so
    # these are counted for cost visibility and never refused.
    "dm_received": ActionSpec("DMs received", COSTS_USD["dm_read"], None, limited=False),
    "mention_received": ActionSpec(
        "Mentions received", COSTS_USD["post_read"], None, limited=False,
        redis_action="post_read",
    ),
    "profile_update_received": ActionSpec(
        "Profile changes received", 0.005, None, limited=False,
        redis_action="post_read",
    ),
    # Autopilot reactions on mentions (User Interaction: Create / Bookmark).
    "like_create": ActionSpec("Mentions liked", 0.015, 100),
    "bookmark": ActionSpec("Mentions bookmarked", 0.005, 100),
}


def _key(tenant_id: str, now: datetime | None = None) -> str:
    day = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    return f"x:spend:{tenant_id}:{day}"


async def allow(tenant_id: str, action: str) -> bool:
    """Reserve one call's cost against the daily USD ceiling; False at the cap."""
    if settings.TESTING or settings.X_DAILY_BUDGET_USD <= 0:
        return True
    cost = COSTS_USD.get(action, 0.0)
    try:
        from ...redis.client import get_redis

        redis = await get_redis()
        key = _key(tenant_id)
        spent = float(await redis.get(key) or 0)
        if spent + cost > settings.X_DAILY_BUDGET_USD:
            logger.warning(
                "X budget exhausted tenant=%s spent=%.3f limit=%.2f",
                tenant_id, spent, settings.X_DAILY_BUDGET_USD,
            )
            return False
        await redis.incrbyfloat(key, cost)
        await redis.expire(key, KEY_TTL_SECONDS)
        return True
    except Exception as e:  # noqa: BLE001 - cost guard must not mute replies
        logger.warning("X budget counter unavailable: %s", e)
        return True


# ── Limit resolution ──────────────────────────────────────────────────────


@dataclass
class EffectiveLimit:
    action: str
    limit: int | None  # None = unlimited
    plan_limit: int | None
    has_override: bool
    override_limit: int | None  # meaningful only when has_override
    bonus: int
    default_limit: int | None


@dataclass
class Metering:
    plan_slug: str | None
    plan_name: str | None
    limits: dict[str, EffectiveLimit]


def _clean_int(value) -> int | None:
    """A stored limit/bonus value as a bounded int, or None when unusable."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, min(number, MAX_X_LIMIT))


def sanitize_x_limits(raw: dict | None) -> dict:
    """Validate an admin-supplied limits dict; unknown keys are an error.

    Values are monthly caps (0..MAX_X_LIMIT) or explicit ``None`` = unlimited.
    Raising (instead of dropping) means a typoed admin payload fails loudly
    instead of silently leaving the tenant unlimited.
    """
    out: dict = {}
    for key, value in (raw or {}).items():
        if key not in ACTION_SPECS:
            raise ValueError(f"Unknown X action: {key}")
        if value is None:
            out[key] = None
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"Invalid X limit for {key}: {value!r}")
        out[key] = min(value, MAX_X_LIMIT)
    return out


def sanitize_x_bonus(raw: dict | None) -> dict[str, int]:
    """Validate admin-granted bonus actions; 0 entries are dropped (no bonus)."""
    out: dict[str, int] = {}
    for key, value in (raw or {}).items():
        if key not in ACTION_SPECS:
            raise ValueError(f"Unknown X action: {key}")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"Invalid X bonus for {key}: {value!r}")
        if value:
            out[key] = min(value, MAX_X_LIMIT)
    return out


async def effective_limits(db, tenant_id: str) -> Metering:
    """Resolve one tenant's effective monthly cap per action.

    Precedence per action: tenant override (``x_limits_override``) -> plan
    ``x_limits`` -> code default in ``ACTION_SPECS``; the tenant bonus
    (``x_action_bonus``) is then added, so an admin top-up survives plan
    changes exactly like the message/channel bonuses.
    """
    from ...billing.entitlements import get_effective_plan
    from ...billing.models import TenantSubscription

    plan, _status, _by, _until, _override = await get_effective_plan(tenant_id, db)
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    plan_limits = dict(getattr(plan, "x_limits", None) or {})
    overrides = dict(getattr(sub, "x_limits_override", None) or {}) if sub else {}
    bonuses = dict(getattr(sub, "x_action_bonus", None) or {}) if sub else {}

    limits: dict[str, EffectiveLimit] = {}
    for action, spec in ACTION_SPECS.items():
        plan_limit = (
            None if action not in plan_limits
            else (None if plan_limits[action] is None else _clean_int(plan_limits[action]))
        )
        plan_has = action in plan_limits
        has_override = action in overrides
        override_limit = (
            None if overrides.get(action) is None else _clean_int(overrides.get(action))
        )
        if has_override:
            base = override_limit
        elif plan_has:
            base = plan_limit
        else:
            base = spec.default_limit
        bonus = _clean_int(bonuses.get(action)) or 0
        effective = None if base is None else base + bonus
        limits[action] = EffectiveLimit(
            action=action,
            limit=effective,
            plan_limit=plan_limit if plan_has else spec.default_limit,
            has_override=has_override,
            override_limit=override_limit if has_override else None,
            bonus=bonus,
            default_limit=spec.default_limit,
        )
    return Metering(
        plan_slug=getattr(plan, "slug", None),
        plan_name=getattr(plan, "name", None),
        limits=limits,
    )


# ── Counting ──────────────────────────────────────────────────────────────


@dataclass
class MeterResult:
    allowed: bool
    action: str
    used: int = 0  # month-to-date units (after this call when allowed)
    limit: int | None = None
    remaining: int | None = None
    reason: str | None = None  # tenant-facing sentence when denied


def _month_start(day: date | None = None) -> date:
    today = day or datetime.now(timezone.utc).date()
    return today.replace(day=1)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _denied(action: str, used: int, limit: int | None, reason: str) -> MeterResult:
    return MeterResult(
        allowed=False, action=action, used=used, limit=limit,
        remaining=0 if limit is not None else None, reason=reason,
    )


def _limit_reason(spec: ActionSpec, used: int, limit: int, units: int) -> str:
    return (
        f"This month's X limit for {spec.label.lower()} is reached "
        f"({used} of {limit} used). New {spec.label.lower()} pause until "
        f"next month — ask Sayvors support if you need more."
    )


def _scoped_action(action: str, resource_id: str | None) -> str:
    """Per-resource meter key for dedup-scoped reads (user/post reads).

    X dedups billing per resource per UTC day, so two connected accounts in
    one tenant are two billable resources. The scoped key keeps the day-row
    PK distinct per resource while month totals still sum by base action.
    """
    if not resource_id:
        return action
    import hashlib

    return f"{action}:{hashlib.sha256(str(resource_id).encode()).hexdigest()[:8]}"


async def _month_used(db, tenant_id: str, action: str) -> int:
    total = (
        await db.execute(
            select(func.coalesce(func.sum(XUsageDaily.units), 0)).where(
                XUsageDaily.tenant_id == tenant_id,
                or_(
                    XUsageDaily.action == action,
                    XUsageDaily.action.startswith(action + ":"),
                ),
                XUsageDaily.day >= _month_start(),
            )
        )
    ).scalar_one()
    return int(total or 0)


async def _ensure_today_row(db, tenant_id: str, action: str) -> None:
    today = _today()
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert

        await db.execute(
            insert(XUsageDaily)
            .values(tenant_id=tenant_id, day=today, action=action, units=0, cost_micro_usd=0)
            .on_conflict_do_nothing(index_elements=["tenant_id", "day", "action"])
        )
        return
    try:
        async with db.begin_nested():
            db.add(XUsageDaily(
                tenant_id=tenant_id, day=today, action=action, units=0, cost_micro_usd=0,
            ))
            await db.flush()
    except IntegrityError:
        pass


async def _locked_today_row(db, tenant_id: str, action: str) -> XUsageDaily:
    await _ensure_today_row(db, tenant_id, action)
    query = select(XUsageDaily).where(
        XUsageDaily.tenant_id == tenant_id,
        XUsageDaily.day == _today(),
        XUsageDaily.action == action,
    )
    if db.bind.dialect.name == "postgresql":
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one()


async def _increment(
    db, tenant_id: str, action: str, units: int, resource_id: str | None = None
) -> int:
    """Count ``units`` under the day-row lock and commit; returns month-to-date."""
    spec = ACTION_SPECS[action]
    scoped = _scoped_action(action, resource_id)
    row = await _locked_today_row(db, tenant_id, scoped)
    row.units = int(row.units or 0) + units
    row.cost_micro_usd = int(row.cost_micro_usd or 0) + round(
        spec.cost_usd * units * 1_000_000
    )
    used = await _month_used(db, tenant_id, action)
    await db.commit()
    return used


async def peek(db, tenant_id: str, action: str, units: int = 1) -> MeterResult:
    """Check the monthly cap without counting (for page-fetch loops).

    Fails closed: when metering itself is unavailable, fetching more billable
    pages is exactly the spend we must not make blind.
    """
    spec = ACTION_SPECS.get(action)
    if spec is None:
        return MeterResult(allowed=True, action=action)
    units = max(1, int(units))
    try:
        metering = await effective_limits(db, tenant_id)
        eff = metering.limits[action]
        used = await _month_used(db, tenant_id, action)
    except Exception as e:  # noqa: BLE001 - caller decides; reads stay stopped
        logger.warning("X meter peek failed tenant=%s action=%s: %s", tenant_id, action, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        return _denied(action, 0, None, "X usage metering is unavailable right now.")
    if (
        spec.limited and eff.limit is not None
        and used + units > eff.limit
    ):
        return _denied(action, used, eff.limit, _limit_reason(spec, used, eff.limit, units))
    return MeterResult(
        allowed=True, action=action, used=used, limit=eff.limit,
        remaining=None if eff.limit is None else max(0, eff.limit - used),
    )


async def reserve(db, tenant_id: str, action: str, units: int = 1) -> MeterResult:
    """Count ``units`` NOW, refusing when the monthly cap (or daily USD
    ceiling) is spent. The caller makes the billable call only when allowed.

    The count is committed before the call and never refunded (see module
    docstring). Metering errors fail closed: a DB that cannot count must not
    authorise spend it cannot see.
    """
    spec = ACTION_SPECS.get(action)
    if spec is None:
        logger.warning("X meter reserve for unknown action %s", action)
        return MeterResult(allowed=True, action=action)
    units = max(1, int(units))
    try:
        metering = await effective_limits(db, tenant_id)
        eff = metering.limits[action]
        used = await _month_used(db, tenant_id, action)
        if spec.limited and eff.limit is not None and used + units > eff.limit:
            return _denied(
                action, used, eff.limit, _limit_reason(spec, used, eff.limit, units)
            )
        # Legacy daily-USD guard second: cheap, and the patch point existing
        # cost tests use. A refusal here leaves the monthly count untouched.
        if not await allow(tenant_id, spec.redis_action or action):
            return _denied(
                action, used, eff.limit,
                "X daily budget exhausted. Try again tomorrow or ask Sayvors support.",
            )
        if spec.limited and eff.limit is not None:
            # Re-check under the day-row lock: a concurrent worker may have
            # taken the last unit between the peek above and this lock.
            row = await _locked_today_row(db, tenant_id, action)
            used_now = await _month_used(db, tenant_id, action)
            if used_now + units > eff.limit:
                await db.rollback()
                return _denied(
                    action, used_now, eff.limit,
                    _limit_reason(spec, used_now, eff.limit, units),
                )
            row.units = int(row.units or 0) + units
            row.cost_micro_usd = int(row.cost_micro_usd or 0) + round(
                spec.cost_usd * units * 1_000_000
            )
            await db.commit()
            used = used_now + units
        else:
            used = await _increment(db, tenant_id, action, units)
    except Exception as e:  # noqa: BLE001 - fail closed, but leave a usable session
        logger.warning("X meter reserve failed tenant=%s action=%s: %s", tenant_id, action, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        return _denied(action, 0, None, "X usage metering is unavailable right now.")
    return MeterResult(
        allowed=True, action=action, used=used, limit=eff.limit,
        remaining=None if eff.limit is None else max(0, eff.limit - used),
    )


async def record(
    db, tenant_id: str, action: str, units: int = 1, resource_id: str | None = None
) -> MeterResult:
    """Count units already spent (post-fetch metering, inbound events).

    Accounting, not a gate: failures are logged and swallowed so a metering
    hiccup can never lose an already-delivered customer message. The spend
    itself was gated by ``peek``/``reserve`` before the fetch.
    """
    spec = ACTION_SPECS.get(action)
    if spec is None:
        return MeterResult(allowed=True, action=action)
    units = max(1, int(units))
    try:
        used = await _increment(db, tenant_id, action, units, resource_id=resource_id)
        metering = await effective_limits(db, tenant_id)
        eff = metering.limits[action]
        return MeterResult(
            allowed=True, action=action, used=used, limit=eff.limit,
            remaining=None if eff.limit is None else max(0, eff.limit - used),
        )
    except Exception as e:  # noqa: BLE001 - accounting must not break ingestion
        logger.warning("X meter record failed tenant=%s action=%s: %s", tenant_id, action, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        return MeterResult(allowed=True, action=action)


async def counted_today(
    db, tenant_id: str, action: str, resource_id: str | None = None
) -> bool:
    """True when this action already has units counted for today (UTC).

    X dedups read billing per resource per UTC day: the first read of a
    resource that day is charged, later same-day re-reads are free (and still
    return fresh data). Read-side metering mirrors that here — callers check
    this before fetching: counted → fetch freely and record nothing;
    not counted → peek the monthly cap, fetch, then ``record`` once.
    Best-effort: a metering read failure answers False (the subsequent peek
    is the gate, and ``record`` failures are swallowed by design).
    """
    try:
        total = (
            await db.execute(
                select(func.coalesce(func.sum(XUsageDaily.units), 0)).where(
                    XUsageDaily.tenant_id == tenant_id,
                    XUsageDaily.action == _scoped_action(action, resource_id),
                    XUsageDaily.day == _today(),
                )
            )
        ).scalar_one()
        return int(total or 0) > 0
    except Exception as e:  # noqa: BLE001 - peek/record remain the safeguards
        logger.warning("X counted_today failed tenant=%s action=%s: %s", tenant_id, action, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        return False


def has_url(text: str | None) -> bool:
    """X bills a Post containing a URL at the with-URL rate ($0.200)."""
    lowered = (text or "").lower()
    return "http://" in lowered or "https://" in lowered or "www." in lowered


def action_for_post(text: str | None) -> str:
    return "post_create_with_url" if has_url(text) else "post_create"


async def usage_summary(db, tenant_id: str) -> dict:
    """Month-to-date usage vs effective limits, for tenant and admin UIs.

    One builder for both surfaces: the tenant sees how much of each action
    they have used and what it costs; the admin sees the same numbers plus
    where each limit came from (plan / override / bonus) to edit it.
    """
    metering = await effective_limits(db, tenant_id)
    month_start = _month_start()
    rows = (
        await db.execute(
            select(
                XUsageDaily.action,
                func.coalesce(func.sum(XUsageDaily.units), 0),
                func.coalesce(func.sum(XUsageDaily.cost_micro_usd), 0),
            )
            .where(
                XUsageDaily.tenant_id == tenant_id,
                XUsageDaily.day >= month_start,
            )
            .group_by(XUsageDaily.action)
        )
    ).all()
    spent: dict[str, tuple[int, int]] = {}
    for row_action, units_sum, micro_sum in rows:
        base = str(row_action).split(":")[0]
        prev_units, prev_micro = spent.get(base, (0, 0))
        spent[base] = (prev_units + int(units_sum or 0), prev_micro + int(micro_sum or 0))

    from datetime import timedelta

    daily_rows = (
        await db.execute(
            select(
                XUsageDaily.day,
                func.coalesce(func.sum(XUsageDaily.units), 0),
                func.coalesce(func.sum(XUsageDaily.cost_micro_usd), 0),
            )
            .where(
                XUsageDaily.tenant_id == tenant_id,
                XUsageDaily.day >= _today() - timedelta(days=29),
            )
            .group_by(XUsageDaily.day)
            .order_by(XUsageDaily.day)
        )
    ).all()
    daily = [
        {
            "date": day.isoformat(),
            "units": int(units or 0),
            "cost_usd": int(micro or 0) / 1_000_000,
        }
        for day, units, micro in daily_rows
    ]

    actions = []
    total_micro = 0
    for action, spec in ACTION_SPECS.items():
        eff = metering.limits[action]
        used, micro = spent.get(action, (0, 0))
        total_micro += micro
        actions.append({
            "key": action,
            "label": spec.label,
            "unit_cost_usd": spec.cost_usd,
            "limited": spec.limited,
            "used": used,
            "limit": eff.limit,
            "remaining": None if eff.limit is None else max(0, eff.limit - used),
            "cost_usd": micro / 1_000_000,
            "plan_limit": eff.plan_limit,
            "default_limit": eff.default_limit,
            "has_override": eff.has_override,
            "override_limit": eff.override_limit,
            "bonus": eff.bonus,
        })
    return {
        "tenant_id": tenant_id,
        "month": month_start.isoformat(),
        "plan_slug": metering.plan_slug,
        "plan_name": metering.plan_name,
        "total_cost_usd": total_micro / 1_000_000,
        "actions": actions,
        "daily": daily,
    }

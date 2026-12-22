"""AI credit pricing plus the Redis mirror for the durable wallet.

PostgreSQL is the source of truth: ``users.ai_credit_cents`` is the available
balance and ``billing_events`` is the ledger. The reserve/settle implementation
lives in :mod:`billing.ledger`; the functions here keep the historical import
surface and own the best-effort Redis cache.

Redis policy
------------
The cache is written only after a DB commit. If Redis is down, reserve/settle
still work and the DB stays correct. The cache is never used to decide a
charge; it exists for dashboard compatibility and cheap reads. Keys have no
TTL (the previous 24h TTL was the original wallet-loss bug).
"""
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .ledger import Reservation, SettleResult

logger = logging.getLogger(__name__)

# Flat pre-authorization per LLM call (cents). Covers a typical grounded
# reply (~3k prompt + ~500 completion tokens on a budget model); the
# difference to the real cost is settled afterwards.
RESERVE_CENTS = 5

# Credits bundled with each plan on grant (cents). Pro = $20 of AI budget.
PLAN_INCLUDED_CENTS = {"free": 0, "pro": 2000}

# Conservative USD cents per 1M tokens: (prompt, completion), keyed by the
# model-id family prefix (the part before ":"). Deliberately above list
# price — headroom for price moves plus margin.
#
# DEPRECATED: the effective rate card is ``billing.pricing`` (admin-editable).
# This dict is kept so existing imports and the dashboard's historical
# estimate still resolve; new code must use pricing.rate().
TOKEN_PRICES: dict[str, tuple[float, float]] = {
    "groq": (15.0, 60.0),
    "openai": (150.0, 600.0),
    # OpenRouter resells every family at its own price. Use the middle
    # OpenAI-compatible rate rather than the zero "unknown" fallback, so a
    # cheap model is slightly overcharged and an expensive one is not free.
    "openrouter": (150.0, 600.0),
    "anthropic": (300.0, 1500.0),
    "google": (30.0, 120.0),
    "gemini": (30.0, 120.0),
    "mistral": (50.0, 150.0),
    "ollama": (0.0, 0.0),
    "local": (0.0, 0.0),
    "mock": (0.0, 0.0),
    "unknown": (0.0, 0.0),
}


class BudgetExhausted(Exception):
    """Raised before any provider call when the wallet cannot cover it."""

    status_code = 402

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        super().__init__(
            "AI credit balance exhausted. Top up your plan to keep using AI features."
        )


class BudgetUnavailable(Exception):
    """The durable wallet could not be read/locked. Never call the provider."""

    status_code = 503

    def __init__(self, tenant_id: str, reason: str | None = None):
        self.tenant_id = tenant_id
        detail = f" ({reason})" if reason else ""
        super().__init__(
            "The AI credit wallet is temporarily unavailable. Try again shortly." + detail
        )


def _key(tenant_id: str) -> str:
    return f"ai_balance:{tenant_id}"


def cost_cents(model_id: str | None, prompt_tokens: int, completion_tokens: int) -> int:
    """Real cost of a call in USD cents (rounded up, never negative).

    The rate card lives in ``billing.pricing`` and is admin-editable; this
    wrapper keeps the existing call sites (provider paths, wallet backfill)
    unchanged. Callers in async paths should ``await pricing.ensure_fresh()``
    first so a freshly edited rate is used on the next call.
    """
    from . import pricing

    return pricing.llm_cost_cents(model_id, prompt_tokens, completion_tokens)


async def get_cached_balance(tenant_id: str) -> int | None:
    """Raw Redis mirror, or None when the key is missing/unavailable.

    Never decide a charge from this value. The reconciler uses it only to
    report and repair drift.
    """
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        raw = await redis.get(_key(tenant_id))
        if raw is None:
            return None
        try:
            await redis.persist(_key(tenant_id))
        except Exception as e:  # a failed PERSIST must not hide a valid value
            logger.warning("AI budget PERSIST failed for %s: %s", tenant_id, e)
        return int(raw)
    except Exception as e:
        logger.warning("AI budget cache read failed for %s: %s", tenant_id, e)
        return None


async def sync_balance(tenant_id: str, cents: int) -> bool:
    """Overwrite the Redis mirror without a TTL.

    Returns True when Redis accepted the write. DB state is already committed;
    a False result is a cache warning, never a billing failure.
    """
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        # Keep the mirror byte-for-byte equal to the DB wallet, including a
        # negative overage debt. Clamping here would make the reconciler see
        # permanent drift after a real cost exceeded its hold.
        await redis.set(_key(tenant_id), int(cents))
        return True
    except Exception as e:
        logger.warning(
            "AI budget cache sync failed for %s (DB remains authoritative): %s",
            tenant_id,
            e,
        )
        return False


async def seed_balance(tenant_id: str, cents: int) -> bool:
    """Set the mirror only when it is missing (legacy/cold-start helper)."""
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        key = _key(tenant_id)
        wrote = await redis.set(key, int(cents), nx=True)
        if wrote:
            return True
        return bool(await redis.exists(key))
    except Exception as e:
        logger.warning("AI budget cache seed failed for %s: %s", tenant_id, e)
        return False


async def get_balance(tenant_id: str) -> int | None:
    """Durable available balance in legacy whole cents (floored).

    Display/preflight compatibility only; the authoritative wallet is
    :func:`get_balance_micro`, which the budget gate uses. A DB failure falls
    back to the Redis mirror when possible; otherwise None.
    """
    micro = await get_balance_micro(tenant_id)
    if micro is None:
        return None
    from .units import micro_to_cents_floor

    return micro_to_cents_floor(micro)


async def get_balance_micro(tenant_id: str) -> int | None:
    """Durable available balance in exact micro-USD (None on DB failure)."""
    try:
        from sqlalchemy import select

        from ..users.models import User
        from .ledger import (
            OPENING_KEY_PREFIX,
            _get_session_factory,
            ensure_ledger_initialized,
        )
        from .models import BillingEvent
        from .units import cents_to_micro, wallet_micro_usd

        async with _get_session_factory()() as db:
            user = (
                await db.execute(select(User).where(User.id == tenant_id))
            ).scalar_one_or_none()
            if user is None:
                return 0
            opening = (
                await db.execute(
                    select(BillingEvent.id).where(
                        BillingEvent.tenant_id == tenant_id,
                        BillingEvent.idempotency_key == (
                            f"{OPENING_KEY_PREFIX}{tenant_id}"
                        ),
                    )
                )
            ).scalar_one_or_none()
            if opening is not None:
                return wallet_micro_usd(user)
            balance, created = await ensure_ledger_initialized(
                tenant_id, db, allow_unreliable=True, _return_created=True
            )
            if created:
                await db.commit()
                return cents_to_micro(balance)
            await db.rollback()
            return wallet_micro_usd(user)
    except Exception as e:
        logger.warning(
            "AI budget DB read failed for %s; falling back to cache: %s", tenant_id, e
        )
        cached = await get_cached_balance(tenant_id)
        return None if cached is None else cents_to_micro(cached)


# ── Compatibility surface (implementation in billing.ledger) ─────────────


async def reserve(
    tenant_id: str,
    cents: int = RESERVE_CENTS,
    *,
    amount_micro_usd: int | None = None,
    model_id: str | None = None,
    purpose: str | None = None,
    idempotency_key: str | None = None,
) -> "Reservation":
    """Pre-authorize credit against the durable wallet. See ledger.reserve."""
    from .ledger import reserve as _reserve

    return await _reserve(
        tenant_id,
        cents,
        amount_micro_usd=amount_micro_usd,
        model_id=model_id,
        purpose=purpose,
        idempotency_key=idempotency_key,
    )


async def settle(
    reservation: "Reservation | str",
    actual_cents: int = 0,
    *,
    actual_micro_usd: int | None = None,
    tenant_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> "SettleResult | None":
    """Finalize a hold exactly once. See ledger.settle."""
    from .ledger import settle as _settle

    return await _settle(
        reservation,
        actual_cents,
        actual_micro_usd=actual_micro_usd,
        tenant_id=tenant_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )

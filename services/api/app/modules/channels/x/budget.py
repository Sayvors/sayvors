"""Per-tenant daily X spend guard.

X bills the app owner per call, so one runaway loop or a burst across tenants
costs real money. The counter is a Redis day key; when Redis is unavailable
the guard fails open and logs: a cost control must not mute the assistant the
way a security control would fail closed.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from ....config import settings

logger = logging.getLogger(__name__)

# X's published unit prices (USD), one place for every caller.
COSTS_USD = {
    "dm_read": 0.010,
    "dm_create": 0.015,
    "post_read": 0.005,
    "post_create": 0.015,
    "post_create_with_url": 0.200,
    "media_metadata": 0.005,
}

KEY_TTL_SECONDS = 2 * 24 * 60 * 60


def _key(tenant_id: str, now: datetime | None = None) -> str:
    day = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    return f"x:spend:{tenant_id}:{day}"


async def allow(tenant_id: str, action: str) -> bool:
    """Reserve one call's cost; False when today's ceiling is reached."""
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

"""Per-connection window for Foodics' 90 requests/minute limit.

The limit is per access token AND IP; keying it per connection keeps one busy
tenant's menu sync from starving another tenant's order lookup. A limiter
that cannot reach Redis allows the call: Foodics answers 429 with
Retry-After and the caller backs off - a limiter outage must not mute the
integration.
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

LIMIT_PER_MINUTE = 90
# One extra second so a request at 59.9s and one at 60.1s never share a bucket.
WINDOW_TTL_SECONDS = 65


def _key(connection_id: str, now: float) -> str:
    return f"foodics:rl:{connection_id}:{int(now // 60)}"


async def acquire(
    connection_id: str,
    *,
    limit: int = LIMIT_PER_MINUTE,
    redis=None,
) -> bool:
    """Take one slot. False means: wait for the next minute (or honour a 429)."""
    try:
        if redis is None:
            from ....modules.redis.client import get_redis

            redis = await get_redis()
        key = _key(connection_id, time.time())
        used = int(await redis.incr(key))
        if used == 1:
            await redis.expire(key, WINDOW_TTL_SECONDS)
        if used > limit:
            logger.info("Foodics rate limit hit connection=%s used=%d", connection_id, used)
            return False
        return True
    except Exception as e:  # noqa: BLE001 - see module docstring
        logger.warning("Foodics rate limiter unavailable: %s", e)
        return True

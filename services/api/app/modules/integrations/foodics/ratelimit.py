"""Foodics rate limiting: a per-connection window plus the shared IP gate.

Foodics limits 90 requests/minute per access token **per IP**, and punishes
abuse at the IP level: ten consecutive 429s in ten seconds block the address
for a minute, and sixty 401/403s in a minute block it for an hour. Two layers
follow from that:

- a window per connection, so one busy tenant's menu sync cannot starve
  another tenant's order lookup;
- one shared "do not call until" gate fed by the response headers
  (``retry-after`` / ``X-RateLimit-Remaining``), so a 429 pauses every caller
  on this host instead of inviting the block with more requests.

Every helper is best effort: a limiter that cannot reach Redis allows the
call (Foodics still answers 429 with Retry-After). It never hides a request.
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

LIMIT_PER_MINUTE = 90
# One extra second so a request at 59.9s and one at 60.1s never share a bucket.
WINDOW_TTL_SECONDS = 65
BLOCKED_KEY = "foodics:blocked_until"
REMAINING_KEY = "foodics:remaining"


def _key(connection_id: str, now: float) -> str:
    return f"foodics:rl:{connection_id}:{int(now // 60)}"


async def _redis_or_none(redis):
    if redis is not None:
        return redis
    from ....modules.redis.client import get_redis

    return await get_redis()


async def blocked_for(*, now: float | None = None, redis=None) -> int:
    """Seconds until the shared gate opens (0 = free to call)."""
    try:
        client = await _redis_or_none(redis)
        until = await client.get(BLOCKED_KEY)
        if until is None:
            return 0
        return max(0, int(float(until) - (now if now is not None else time.time())))
    except Exception as e:  # noqa: BLE001 - see module docstring
        logger.warning("Foodics block gate unavailable: %s", e)
        return 0


async def block_for(seconds: int, *, redis=None) -> None:
    """Close the shared gate for ``seconds`` (a 429's Retry-After)."""
    if seconds <= 0:
        return
    try:
        client = await _redis_or_none(redis)
        await client.set(BLOCKED_KEY, str(time.time() + seconds), ex=seconds + 5)
    except Exception as e:  # noqa: BLE001
        logger.warning("Foodics block gate write failed: %s", e)


async def observe_headers(headers, *, redis=None) -> None:
    """Mirror Foodics' rate headers into the gate (best effort).

    ``retry-after`` closes the gate for that long; a zero remaining closes it
    for the rest of the minute; otherwise the remaining count is recorded so
    callers can pace themselves.
    """
    try:
        retry = headers.get("retry-after") if hasattr(headers, "get") else None
        if retry is not None:
            await block_for(int(float(retry)), redis=redis)
            return
        remaining = headers.get("x-ratelimit-remaining") if hasattr(headers, "get") else None
        if remaining is None:
            return
        left = int(float(remaining))
        if left <= 0:
            await block_for(60, redis=redis)
            return
        client = await _redis_or_none(redis)
        await client.set(REMAINING_KEY, str(left), ex=WINDOW_TTL_SECONDS)
    except Exception as e:  # noqa: BLE001 - headers are advisory
        logger.debug("Foodics rate headers not applied: %s", e)


async def acquire(
    connection_id: str,
    *,
    limit: int = LIMIT_PER_MINUTE,
    redis=None,
) -> bool:
    """Take one slot. False means: wait for the next minute / the gate."""
    try:
        client = await _redis_or_none(redis)
        until = await client.get(BLOCKED_KEY)
        if until is not None and float(until) > time.time():
            return False
        key = _key(connection_id, time.time())
        used = int(await client.incr(key))
        if used == 1:
            await client.expire(key, WINDOW_TTL_SECONDS)
        if used > limit:
            logger.info(
                "Foodics rate limit hit connection=%s used=%d", connection_id, used
            )
            return False
        return True
    except Exception as e:  # noqa: BLE001 - see module docstring
        logger.warning("Foodics rate limiter unavailable: %s", e)
        return True

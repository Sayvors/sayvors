"""Short-TTL Redis cache for Guard / Protection read endpoints.

The Protection page fans out several Guard read endpoints (locations, changes,
performance, competitor changes, brand overview, alerts) and the brand
overview is expensive. Each response is cached per tenant for a short window
and every Guard mutation bumps a per-tenant version token embedded in the key,
so writes are visible immediately. Redis outages degrade to a normal DB read
and never fail the request.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

from ...config import settings
from ..redis.client import get_redis

logger = logging.getLogger(__name__)

CACHE_PREFIX = "guard:cache"
VERSION_PREFIX = "guard:cache:ver"
DEFAULT_TTL_SECONDS = 45


def _version_key(tenant_id: str) -> str:
    return f"{VERSION_PREFIX}:{tenant_id}"


async def _version(tenant_id: str) -> str:
    redis = await get_redis()
    raw = await redis.get(_version_key(tenant_id))
    return str(raw or "0")


async def cache_key(
    tenant_id: str, name: str, params: dict[str, Any] | None = None
) -> str:
    version = await _version(tenant_id)
    encoded = json.dumps(params or {}, sort_keys=True, separators=(",", ":"), default=str)
    return f"{CACHE_PREFIX}:{tenant_id}:{version}:{name}:{encoded}"


async def get_or_set(
    tenant_id: str,
    name: str,
    params: dict[str, Any] | None,
    loader: Callable[[], Awaitable[Any]],
    *,
    ttl: int = DEFAULT_TTL_SECONDS,
) -> Any:
    """Return the cached JSON for this tenant/name/params or run `loader`.

    Pydantic models are stored as JSON; on a miss the original object is
    returned so FastAPI validates it normally.
    """
    # The test suite seeds the database directly (bypassing Guard mutations)
    # and shares one local Redis, so disable the cache while TESTING.
    if settings.TESTING:
        return await loader()

    key: str | None = None
    cached: str | None = None
    try:
        key = await cache_key(tenant_id, name, params)
        redis = await get_redis()
        cached = await redis.get(key)
    except Exception:
        logger.debug(
            "Guard cache read skipped tenant=%s name=%s", tenant_id, name, exc_info=True
        )

    if cached is not None:
        try:
            return json.loads(cached)
        except Exception:
            logger.warning(
                "Guard cache decode failed tenant=%s name=%s", tenant_id, name
            )

    value = await loader()

    try:
        payload = (
            value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        )
        if key is not None:
            redis = await get_redis()
            await redis.set(key, json.dumps(payload, default=str), ex=ttl)
    except Exception:
        logger.warning(
            "Guard cache write failed tenant=%s name=%s", tenant_id, name, exc_info=True
        )

    return value


async def invalidate(tenant_id: str) -> None:
    """Make all cached Guard reads for this tenant unreachable."""
    if settings.TESTING:
        return
    try:
        redis = await get_redis()
        await redis.incr(_version_key(tenant_id))
    except Exception:
        logger.warning(
            "Guard cache invalidation failed tenant=%s", tenant_id, exc_info=True
        )

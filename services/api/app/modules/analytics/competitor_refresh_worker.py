"""Scheduled competitor monitoring worker.

Refreshes saved Google Places competitor peers for eligible Pro tenants at most
once per ``COMPETITOR_SCHEDULED_REFRESH_HOURS`` (default 24h) so Guard's
competitor-change list works without a manual refresh.

Budget and safety:
- Dormant when ``GOOGLE_PLACES_API_KEY`` is unset.
- Skips tenants whose ``benchmark_external`` entitlement is off, that have no
  active Google location, whose saved peers are still fresh, or that paused
  Guard mode (all locations unchecked).
- One bounded keyset page of tenants per sweep; failures are isolated per
  tenant and a cooldown slot prevents retry storms (Redis lease in production,
  in-memory fallback when Redis is unavailable).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from ...config import settings
from ...database import async_session
from ..billing.entitlements import get_entitlements
from ..channels.models import Channel
from . import competitors
from .models import CompetitorSnapshot

logger = logging.getLogger(__name__)

LOCK_PREFIX = "competitor:refresh:"
FEATURE = "benchmark_external"

# Fallback cooldown when Redis is unavailable or in tests. Pruned on every
# sweep so it stays bounded by tenants attempted within one window.
_local_cooldowns: dict[str, datetime] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _prune_local_cooldowns(now: datetime) -> None:
    stale = [tenant_id for tenant_id, expiry in _local_cooldowns.items() if expiry <= now]
    for tenant_id in stale:
        _local_cooldowns.pop(tenant_id, None)


async def _acquire_slot(tenant_id: str, now: datetime, ttl_seconds: int) -> bool:
    """Claim this tenant's single scheduled refresh slot for the window."""
    if ttl_seconds <= 0:
        return True
    expiry = now + timedelta(seconds=ttl_seconds)
    if settings.TESTING:
        if _local_cooldowns.get(tenant_id, now) > now:
            return False
        _local_cooldowns[tenant_id] = expiry
        return True
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        ok = await redis.set(f"{LOCK_PREFIX}{tenant_id}", "1", nx=True, ex=ttl_seconds)
        return bool(ok)
    except Exception as exc:  # noqa: BLE001 - degrade to bounded per-process slots
        logger.debug("Competitor refresh lease unavailable for %s: %s", tenant_id, exc)
        if _local_cooldowns.get(tenant_id, now) > now:
            return False
        _local_cooldowns[tenant_id] = expiry
        return True


async def _refresh_one(
    factory,
    tenant_id: str,
    *,
    now: datetime,
    cutoff: datetime,
    ttl_seconds: int,
) -> dict:
    """Check eligibility/freshness and refresh one tenant in its own session."""
    async with factory() as db:
        ent = await get_entitlements(tenant_id, db)
        if not ent.has_feature(FEATURE):
            return {"status": "skipped_plan"}

        from ..guard.service import guard_mode_status

        mode = await guard_mode_status(db, tenant_id)
        if not mode.get("enabled"):
            return {"status": "skipped_guard_off"}

        identity = await competitors.google_channel_identity(db, tenant_id)
        if identity == (None, None, None):
            return {"status": "skipped_no_location"}

        last_fetched = _as_aware(
            (
                await db.execute(
                    select(func.max(CompetitorSnapshot.fetched_at)).where(
                        CompetitorSnapshot.user_id == tenant_id,
                        CompetitorSnapshot.source == "google_places",
                    )
                )
            ).scalar_one_or_none()
        )
        if last_fetched is not None and last_fetched > cutoff:
            return {"status": "skipped_fresh"}

        if not await _acquire_slot(tenant_id, now, ttl_seconds):
            return {"status": "skipped_budget"}

        result = await competitors.refresh_external_peers(
            db,
            tenant_id,
            name=identity[0],
            address=identity[1],
            category=identity[2],
        )
        if not result.get("configured"):
            return {"status": "skipped_not_configured", "reason": result.get("reason")}
        if result.get("reason"):
            return {
                "status": "error",
                "reason": result.get("reason"),
                "inserted": 0,
                "changes": 0,
            }
        return {
            "status": "refreshed",
            "inserted": int(result.get("inserted") or 0),
            "changes": int(result.get("changes") or 0),
        }


async def run_competitor_refresh_sweep(
    *,
    now: datetime | None = None,
    after_tenant_id: str = "",
    limit: int | None = None,
    concurrency: int | None = None,
    session_factory=None,
) -> dict:
    """Process one bounded, keyset-paged batch of tenants."""
    factory = session_factory or async_session
    current = now or _utcnow()
    hours = max(1, int(getattr(settings, "COMPETITOR_SCHEDULED_REFRESH_HOURS", 24) or 24))
    cutoff = current - timedelta(hours=hours)
    ttl_seconds = hours * 3600
    batch_size = max(
        1,
        int(
            limit
            if limit is not None
            else (getattr(settings, "COMPETITOR_SCHEDULED_BATCH_SIZE", 50) or 50)
        ),
    )
    workers = max(
        1,
        int(
            concurrency
            if concurrency is not None
            else (getattr(settings, "COMPETITOR_SCHEDULED_CONCURRENCY", 4) or 4)
        ),
    )
    totals = {
        "tenants": 0,
        "refreshed": 0,
        "inserted": 0,
        "changes": 0,
        "skipped": 0,
        "errors": 0,
        "next_cursor": after_tenant_id,
    }
    if not competitors.places_configured():
        return totals

    _prune_local_cooldowns(current)
    async with factory() as db:
        tenant_ids = list(
            (
                await db.execute(
                    select(Channel.user_id)
                    .where(
                        Channel.platform == "google_reviews",
                        Channel.status == "active",
                        Channel.user_id > after_tenant_id,
                    )
                    .distinct()
                    .order_by(Channel.user_id)
                    .limit(batch_size)
                )
            ).scalars().all()
        )
    if not tenant_ids:
        totals["next_cursor"] = ""
        return totals

    semaphore = asyncio.Semaphore(workers)

    async def _one(tenant_id: str) -> tuple[str, dict]:
        async with semaphore:
            try:
                outcome = await _refresh_one(
                    factory,
                    tenant_id,
                    now=current,
                    cutoff=cutoff,
                    ttl_seconds=ttl_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate one tenant
                logger.warning(
                    "Scheduled competitor refresh failed for %s: %s", tenant_id, exc
                )
                return tenant_id, {"status": "error", "reason": str(exc)[:300]}
            return tenant_id, outcome

    results = await asyncio.gather(*(_one(tenant_id) for tenant_id in tenant_ids))
    totals["tenants"] = len(results)
    for _tenant_id, outcome in results:
        status = outcome.get("status")
        if status == "refreshed":
            totals["refreshed"] += 1
            totals["inserted"] += int(outcome.get("inserted") or 0)
            totals["changes"] += int(outcome.get("changes") or 0)
        elif status == "error":
            totals["errors"] += 1
        else:
            totals["skipped"] += 1
    totals["next_cursor"] = (
        tenant_ids[-1] if len(tenant_ids) == batch_size else ""
    )
    return totals


async def run_competitor_refresh_worker() -> None:
    """Background loop registered as the ``competitor-refresh`` worker."""
    tick = max(
        30,
        int(getattr(settings, "COMPETITOR_REFRESH_WORKER_TICK_SECONDS", 300) or 300),
    )
    cursor = ""
    while True:
        try:
            if competitors.places_configured():
                result = await run_competitor_refresh_sweep(
                    after_tenant_id=cursor
                )
                cursor = str(result.get("next_cursor") or "")
                if result.get("tenants"):
                    logger.info("Competitor refresh sweep: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Competitor refresh sweep failed")
        await asyncio.sleep(tick)

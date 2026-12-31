"""Scheduled Guard brand-protection scan worker.

Runs a bounded sweep every ``GUARD_BRAND_SCAN_TICK_SECONDS`` (default 5 min).
Each due, enabled brand is leased in Redis, its connected Google locations are
synced into the official whitelist, then bounded Places keyword searches and
website-protection discovery run in the same scan. Failures are isolated per
brand and recorded on the brand row with backoff.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, or_, select

from ...config import settings
from ...database import async_session
from ..channels.models import Channel
from . import brand_protection
from . import media_protection
from .models import GuardBrand

logger = logging.getLogger(__name__)

LOCK_PREFIX = "guard:brand_scan:"
LOCK_TTL_SECONDS = 900


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _acquire_lock(brand_id: str) -> bool:
    if settings.TESTING:
        return True
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        return bool(
            await redis.set(
                f"{LOCK_PREFIX}{brand_id}",
                "1",
                nx=True,
                ex=LOCK_TTL_SECONDS,
            )
        )
    except Exception as exc:  # noqa: BLE001 - fail open into DB lease/backoff
        logger.debug("Guard brand scan lease unavailable for %s: %s", brand_id, exc)
        return True


async def _release_lock(brand_id: str) -> None:
    if settings.TESTING:
        return
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        await redis.delete(f"{LOCK_PREFIX}{brand_id}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("Guard brand scan lease release skipped for %s: %s", brand_id, exc)


async def _scan_one(factory, brand_id: str, now: datetime) -> dict:
    async with factory() as db:
        from ..billing.entitlements import get_entitlements

        brand = await db.get(GuardBrand, brand_id)
        if brand is None or not brand.scan_enabled:
            return {"brand_id": brand_id, "skipped": True}
        ent = await get_entitlements(brand.tenant_id, db)
        if not ent.has_feature("brand_protection"):
            if not ent.has_feature("guard") or not media_protection.media_scan_enabled():
                # Park an unentitled downgraded/legacy brand for one interval
                # instead of re-selecting it on every sweep.
                interval_hours = max(1, min(168, int(brand.scan_interval_hours or 12)))
                brand.next_scan_at = now + timedelta(hours=interval_hours)
                db.add(brand)
                await db.commit()
                return {"brand_id": brand_id, "skipped": True, "reason": "plan"}
        next_at = brand.next_scan_at
        if next_at is not None:
            if next_at.tzinfo is None:
                next_at = next_at.replace(tzinfo=timezone.utc)
            if next_at > now:
                return {"brand_id": brand_id, "skipped": True}
        await brand_protection.sync_whitelist_from_channels(db, brand, commit=True)
        if not ent.has_feature("brand_protection"):
            return await brand_protection.scan_guard_media_only(
                db, brand, source="scheduled", now=now
            )
        return await brand_protection.scan_brand(
            db, brand, source="scheduled", now=now
        )


async def run_brand_scan_sweep(
    *,
    now: datetime | None = None,
    batch_size: int | None = None,
    concurrency: int | None = None,
    session_factory=None,
) -> dict:
    """Process one bounded batch of due brands. Safe across worker replicas."""
    current = now or _utcnow()
    factory = session_factory or async_session
    totals = {
        "configured": brand_protection.scan_available(),
        "due": 0,
        "scanned": 0,
        "queries": 0,
        "candidates": 0,
        "alerts_created": 0,
        "skipped": 0,
        "errors": 0,
    }
    if not getattr(settings, "GUARD_BRAND_SCANNING_ENABLED", True):
        return totals
    if not brand_protection.scan_available():
        return totals
    size = max(
        1,
        int(
            batch_size
            if batch_size is not None
            else (getattr(settings, "GUARD_BRAND_SCAN_BATCH_SIZE", 50) or 50)
        ),
    )
    workers = max(
        1,
        int(
            concurrency
            if concurrency is not None
            else (getattr(settings, "GUARD_BRAND_SCAN_CONCURRENCY", 4) or 4)
        ),
    )
    places_available = brand_protection.search_available()
    async with factory() as db:
        due_query = select(GuardBrand.id).where(
            GuardBrand.scan_enabled.is_(True),
            or_(
                GuardBrand.next_scan_at.is_(None),
                GuardBrand.next_scan_at <= current,
            ),
        )
        if not places_available:
            # Website/media-only deployments must not repeatedly select brands
            # that cannot run any scan: website protection enabled, or a
            # connected Google channel with credentials for media protection.
            runnable = [GuardBrand.website_scan_enabled.is_(True)]
            if media_protection.media_scan_enabled():
                channel_exists = exists(
                    select(Channel.id).where(
                        Channel.user_id == GuardBrand.tenant_id,
                        Channel.platform == "google_reviews",
                        Channel.status.in_(("active", "expired")),
                        or_(
                            Channel.access_token.isnot(None),
                            Channel.refresh_token.isnot(None),
                        ),
                        Channel.platform_user_id.isnot(None),
                        Channel.platform_user_id != "",
                    )
                )
                runnable.append(channel_exists)
            due_query = due_query.where(or_(*runnable))
        brand_ids = list(
            (
                await db.execute(
                    due_query.order_by(
                        GuardBrand.next_scan_at.asc().nullsfirst(), GuardBrand.id
                    ).limit(size)
                )
            ).scalars().all()
        )
    totals["due"] = len(brand_ids)
    if not brand_ids:
        return totals
    semaphore = asyncio.Semaphore(workers)

    async def _one(brand_id: str) -> dict:
        async with semaphore:
            if not await _acquire_lock(brand_id):
                return {"brand_id": brand_id, "skipped": True}
            try:
                return await _scan_one(factory, brand_id, current)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate one brand
                logger.warning("Guard brand scan failed brand=%s: %s", brand_id, exc)
                return {"brand_id": brand_id, "error": str(exc)[:300]}
            finally:
                await _release_lock(brand_id)

    results = await asyncio.gather(*(_one(bid) for bid in brand_ids))
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("error"):
            totals["errors"] += 1
        elif result.get("skipped"):
            totals["skipped"] += 1
        else:
            totals["scanned"] += 1
            totals["queries"] += int(result.get("queries") or 0)
            totals["candidates"] += int(result.get("candidates") or 0)
            totals["alerts_created"] += int(result.get("alerts_created") or 0)
    if totals["scanned"] or totals["errors"]:
        logger.info(
            "Guard brand scan: due=%d scanned=%d alerts=%d errors=%d skipped=%d",
            totals["due"],
            totals["scanned"],
            totals["alerts_created"],
            totals["errors"],
            totals["skipped"],
        )
    return totals


async def run_guard_brand_scan_worker() -> None:
    """Background loop registered as the ``guard-brand-scan`` worker."""
    tick = max(30, int(getattr(settings, "GUARD_BRAND_SCAN_TICK_SECONDS", 300) or 300))
    while True:
        try:
            await run_brand_scan_sweep()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Guard brand scan sweep failed")
        await asyncio.sleep(tick)

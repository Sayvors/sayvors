"""Sayvors Guard background monitor.

Runs a bounded sweep every ``GUARD_WORKER_TICK_SECONDS`` (default 5 minutes).
Only channels whose persisted ``next_check_at`` is due (or that have no state
yet) are picked; each successful/attempted snapshot pushes ``next_check_at``
forward by the configured twice-daily interval or an exponential failure
backoff. Multiple worker replicas are safe: a Redis per-channel lease avoids
duplicate Google calls, and the DB compare-and-save in ``service.capture_channel``
prevents duplicate change rows even if Redis is unavailable.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import and_, or_, select

from ...config import settings
from ...database import async_session
from ..channels.models import Channel
from .models import GuardState
from .service import capture_channel

logger = logging.getLogger(__name__)

LOCK_PREFIX = "guard:snapshot:"
LOCK_TTL_SECONDS = 600


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _acquire_lock(channel_id: str) -> bool:
    if settings.TESTING:
        return True
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        return bool(
            await redis.set(
                f"{LOCK_PREFIX}{channel_id}",
                "1",
                nx=True,
                ex=LOCK_TTL_SECONDS,
            )
        )
    except Exception as e:
        logger.debug("Guard lease unavailable for %s: %s", channel_id, e)
        return True


async def _release_lock(channel_id: str) -> None:
    if settings.TESTING:
        return
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        await redis.delete(f"{LOCK_PREFIX}{channel_id}")
    except Exception as e:
        logger.debug("Guard lease release skipped for %s: %s", channel_id, e)


async def _capture_channel(channel_id: str) -> dict:
    async with async_session() as db:
        channel = await db.get(Channel, channel_id)
        if (
            channel is None
            or channel.platform != "google_reviews"
            or channel.status != "active"
        ):
            return {"channel_id": channel_id, "skipped": True}
        from ..billing.entitlements import get_entitlements

        ent = await get_entitlements(channel.user_id, db)
        if not ent.has_feature("guard"):
            # Persist a paused GuardState so the due-channel query does not
            # re-select this Core/ungated channel every sweep (which would
            # starve entitled tenants out of the bounded batch).
            from .models import GuardState

            state = (
                await db.execute(
                    select(GuardState).where(GuardState.channel_id == channel.id)
                )
            ).scalar_one_or_none()
            if state is None:
                try:
                    meta = json.loads(channel.metadata_json or "{}")
                except (ValueError, TypeError):
                    meta = {}
                db.add(
                    GuardState(
                        id=str(uuid.uuid4()),
                        tenant_id=channel.user_id,
                        channel_id=channel.id,
                        location_id=str(meta.get("location_id") or channel.id)[:128],
                        monitor_enabled=False,
                        fields={},
                    )
                )
                await db.commit()
            return {"channel_id": channel_id, "skipped": True, "reason": "plan"}
        # Growth gets Guard media alerts without Brand Protection. Ensure a
        # brand row exists so the media-only sweep can lease and scan it.
        from . import brand_protection, media_protection

        if media_protection.media_scan_enabled():
            try:
                await brand_protection.ensure_brand(db, channel.user_id)
            except Exception as exc:  # noqa: BLE001 - media bootstrap must not block Guard capture
                logger.warning(
                    "Guard media brand bootstrap failed channel=%s: %s",
                    channel_id,
                    exc,
                )
        return await capture_channel(db, channel, source="scheduled")


async def run_guard_sweep(*, now: datetime | None = None) -> dict:
    """Process one bounded batch of due channels. Returns counters."""
    current = now or _utcnow()
    batch_size = max(1, int(getattr(settings, "GUARD_BATCH_SIZE", 50) or 50))
    concurrency = max(1, int(getattr(settings, "GUARD_CONCURRENCY", 8) or 8))
    async with async_session() as db:
        due_ids = list(
            (
                await db.execute(
                    select(Channel.id)
                    .outerjoin(GuardState, GuardState.channel_id == Channel.id)
                    .where(
                        Channel.platform == "google_reviews",
                        Channel.status == "active",
                        or_(
                            GuardState.id.is_(None),
                            and_(
                                GuardState.monitor_enabled.is_(True),
                                or_(
                                    GuardState.next_check_at.is_(None),
                                    GuardState.next_check_at <= current,
                                ),
                            ),
                        ),
                    )
                    .order_by(GuardState.next_check_at.asc().nullsfirst(), Channel.id)
                    .limit(batch_size)
                )
            ).scalars().all()
        )
    if not due_ids:
        return {"due": 0, "checked": 0, "changed": 0, "errors": 0, "skipped": 0}

    semaphore = asyncio.Semaphore(concurrency)

    async def _one(channel_id: str) -> dict:
        async with semaphore:
            if not await _acquire_lock(channel_id):
                return {"channel_id": channel_id, "skipped": True}
            try:
                return await _capture_channel(channel_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Guard capture failed channel=%s: %s", channel_id, exc)
                return {"channel_id": channel_id, "error": str(exc)[:300]}
            finally:
                await _release_lock(channel_id)

    results = await asyncio.gather(*(_one(cid) for cid in due_ids))
    changed = sum(int(r.get("changed") or 0) for r in results if isinstance(r, dict))
    errors = sum(1 for r in results if isinstance(r, dict) and r.get("error"))
    skipped = sum(1 for r in results if isinstance(r, dict) and r.get("skipped"))
    checked = len(results) - skipped
    if changed or errors:
        logger.info(
            "Guard sweep: due=%d checked=%d changed=%d errors=%d skipped=%d",
            len(due_ids), checked, changed, errors, skipped,
        )
    return {
        "due": len(due_ids),
        "checked": checked,
        "changed": changed,
        "errors": errors,
        "skipped": skipped,
    }


async def run_guard_monitor_worker() -> None:
    """Background loop registered as the ``guard-monitor`` worker."""
    tick = max(30, int(getattr(settings, "GUARD_WORKER_TICK_SECONDS", 300) or 300))
    while True:
        try:
            await run_guard_sweep()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Guard monitor sweep failed")
        await asyncio.sleep(tick)

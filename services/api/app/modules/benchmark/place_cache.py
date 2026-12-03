"""Cross-tenant freshness store for benchmark places.

Public provider data is identical for every tenant, so a Google place is
fetched once and shared. This module owns the durable cache, the single-flight
lock that stops concurrent tenants/replicas paying for the same call, and the
fan-out that keeps each tenant row current without changing any read path.

Contract:

- ``force=False`` (scheduler/replica refresh): reuse a payload fetched within
  ``refresh_hours``.
- ``force=True`` (manual Sync / Live): reuse only a payload fetched within
  ``manual_refresh_guard_seconds``; otherwise fetch once under the lock.
- A waiter never starts a duplicate fetch while another holder is working; it
  returns the fresh payload or the last good one.
- A provider failure never destroys the last good payload; it only records the
  error and keeps tenants on the previous data.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from . import boq, limits, outscraper, places, provider, service
from .models import BenchmarkConfig, BenchmarkPlace, BenchmarkPlaceCache

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 120
WAIT_TIMEOUT_SECONDS = 12
WAIT_POLL_SECONDS = 0.25
FANOUT_CHUNK = 200
MAX_ERROR_LEN = 300

# Only public provider fields belong in the shared payload. Tenant-private
# columns (label, notes, flags, history) are never written here.
PAYLOAD_FIELDS = (
    "place_id",
    "name",
    "address",
    "types",
    "rating",
    "review_count",
    "reviews",
    "photos",
    "reviews_per_score",
    "review_topics",
    "maps_url",
    "thumbnail",
)


class PlaceRefreshBusy(RuntimeError):
    """Another worker is fetching this place and no usable payload exists yet."""


def variant(config: BenchmarkConfig) -> tuple[str, int, str]:
    """Cache variant: a source/window change must never serve old data.

    The configured source is kept verbatim: ``provider.get_details`` resolves
    credentials and fallback order at fetch time, so the same key always means
    "the admin's selected provider", not whichever fallback answered.
    """
    source = str(getattr(config, "source", "") or "").strip() or "google_places"
    return source, limits.review_window_days(config), "en"


def _aware(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo on read; compare aware timestamps everywhere."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _age_seconds(fetched_at: datetime | None, now: datetime) -> float | None:
    stamped = _aware(fetched_at)
    if stamped is None:
        return None
    return (now - stamped).total_seconds()


def _fresh(entry: BenchmarkPlaceCache | None, now: datetime, max_age_seconds: int) -> bool:
    if entry is None or not entry.payload:
        return False
    age = _age_seconds(entry.fetched_at, now)
    return age is not None and age <= max_age_seconds


def _payload(details: dict[str, Any]) -> dict[str, Any]:
    return {key: details[key] for key in PAYLOAD_FIELDS if key in details}


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def get_entry(
    db: AsyncSession,
    place_id: str,
    source: str,
    window_days: int,
    language: str,
) -> BenchmarkPlaceCache | None:
    return (
        await db.execute(
            select(BenchmarkPlaceCache).where(
                BenchmarkPlaceCache.place_id == place_id,
                BenchmarkPlaceCache.source == source,
                BenchmarkPlaceCache.window_days == window_days,
                BenchmarkPlaceCache.language == language,
            )
        )
    ).scalar_one_or_none()


async def _ensure_entry(
    db: AsyncSession,
    place_id: str,
    source: str,
    window_days: int,
    language: str,
) -> BenchmarkPlaceCache:
    entry = await get_entry(db, place_id, source, window_days, language)
    if entry is not None:
        return entry
    entry = BenchmarkPlaceCache(
        place_id=place_id,
        source=source,
        window_days=window_days,
        language=language,
    )
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError:
        # Another replica inserted the same variant first; use its row.
        await db.rollback()
        entry = await get_entry(db, place_id, source, window_days, language)
        if entry is None:
            raise
        return entry
    await db.refresh(entry)
    return entry


async def _upsert(
    db: AsyncSession,
    place_id: str,
    source: str,
    window_days: int,
    language: str,
    details: dict[str, Any],
    now: datetime,
) -> tuple[BenchmarkPlaceCache, bool]:
    payload = _payload(details)
    digest = _digest(payload)
    entry = await _ensure_entry(db, place_id, source, window_days, language)
    changed = entry.payload_hash != digest
    entry.payload = payload
    entry.payload_hash = digest
    entry.fetched_at = now
    entry.last_attempt_at = now
    entry.last_error = None
    entry.fetch_count = int(entry.fetch_count or 0) + 1
    await db.commit()
    await db.refresh(entry)
    return entry, changed


async def _mark_failure(
    db: AsyncSession,
    place_id: str,
    source: str,
    window_days: int,
    language: str,
    message: str,
    now: datetime,
) -> None:
    """Record a failed attempt without touching the last good payload."""
    entry = await _ensure_entry(db, place_id, source, window_days, language)
    entry.last_attempt_at = now
    entry.last_error = message[:MAX_ERROR_LEN]
    await db.commit()


async def mark_place_error(db: AsyncSession, place_id: str, message: str) -> None:
    """Surface a failed refresh on every tenant row for this place."""
    await db.execute(
        update(BenchmarkPlace)
        .where(BenchmarkPlace.place_id == place_id)
        .values(last_scrape_error=message[:MAX_ERROR_LEN])
    )
    await db.commit()


async def fan_out(
    db: AsyncSession,
    place_id: str,
    details: dict[str, Any],
    *,
    moment: datetime,
    source_window_days: int | None,
    coverage_capped: bool,
    append_snapshot: bool,
) -> int:
    """Apply one payload to every tenant row for the place, in bounded chunks.

    A real fetch appends a history point for each row. A cache hit only hydrates
    rows that are older than the payload (a newly saved place) and appends a
    point only for a row that had no data, so page loads never flood history.
    """
    total = 0
    last_id: str | None = None
    while True:
        stmt = select(BenchmarkPlace).where(BenchmarkPlace.place_id == place_id)
        if last_id is not None:
            stmt = stmt.where(BenchmarkPlace.id > last_id)
        rows = (
            await db.execute(
                stmt.order_by(BenchmarkPlace.id).limit(FANOUT_CHUNK)
            )
        ).scalars().all()
        if not rows:
            break
        for row in rows:
            stale = row.fetched_at is None or (_aware(row.fetched_at) or moment) < moment
            if not append_snapshot and not stale:
                continue
            await service.store_place_details(
                db,
                row,
                details,
                now=moment,
                append_snapshot=append_snapshot or row.fetched_at is None,
                source_window_days=source_window_days,
                coverage_capped=coverage_capped,
                commit=False,
            )
            total += 1
        await db.commit()
        last_id = rows[-1].id
    return total


def _lock_key(source: str, window_days: int, language: str, place_id: str) -> str:
    return f"bm:place-fetch:{source}:{window_days}:{language}:{place_id}"


async def _acquire_lock(key: str, token: str) -> bool | None:
    """True=acquired, False=held by another, None=Redis unavailable.

    A Redis outage must not stop benchmark refreshes, so ``None`` lets the
    caller proceed without a lock; the cache still dedupes the next request.
    """
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        ok = await redis.set(key, token, nx=True, ex=LOCK_TTL_SECONDS)
        return bool(ok)
    except Exception:
        logger.debug("Place fetch lock unavailable; proceeding without it", exc_info=True)
        return None


async def _release_lock(key: str, token: str, acquired: bool | None) -> None:
    if acquired is not True:
        return
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        # Compare-and-delete: never remove a lock re-acquired by another owner.
        await redis.eval(
            "if redis.call('get', KEYS[1]) == ARGV[1] then "
            "return redis.call('del', KEYS[1]) else return 0 end",
            1,
            key,
            token,
        )
    except Exception:
        logger.debug("Place fetch lock release failed", exc_info=True)


async def _fetch(
    source: str,
    place_id: str,
    *,
    reviews_limit: int,
    maps_url: str | None,
    cutoff: int | None,
    window_days: int,
) -> dict[str, Any]:
    """The worker's canonical provider order: official facts + deep reviews.

    Both the scheduler and an explicit Sync go through this, so a shared cache
    entry always has the same depth. Using the read-path router here would
    silently downgrade a manual refresh to the 10-review Places sample.
    """
    return await provider.get_details(
        source,
        place_id,
        reviews_limit=reviews_limit,
        maps_url=maps_url,
        cutoff=cutoff,
        review_days=window_days,
    )


async def ensure_details(
    db: AsyncSession,
    *,
    place_id: str,
    maps_url: str | None,
    config: BenchmarkConfig,
    now: datetime | None = None,
    force: bool = False,
    wait: bool = True,
) -> tuple[dict[str, Any], str]:
    """Return provider details for one place, fetching at most once.

    States: ``cache`` (fresh shared payload), ``fetched`` (this call paid for
    it), ``waited``/``stale`` (another holder's payload), ``locked`` (worker
    skipped a place another replica is fetching).
    """
    moment = now or datetime.now(timezone.utc)
    source, window_days, language = variant(config)
    reviews_limit = limits.reviews_per_place_limit(config, source)
    cutoff = int((moment - timedelta(days=window_days)).timestamp())

    if not bool(getattr(config, "shared_place_cache_enabled", True)):
        details = await _fetch(
            source,
            place_id,
            reviews_limit=reviews_limit,
            maps_url=maps_url,
            cutoff=cutoff,
            window_days=window_days,
        )
        return details, "fetched"

    entry = await get_entry(db, place_id, source, window_days, language)
    max_age = (
        int(getattr(config, "manual_refresh_guard_seconds", 90))
        if force
        else max(1, int(config.refresh_hours)) * 3600
    )
    if _fresh(entry, moment, max_age):
        assert entry is not None and entry.payload is not None
        await fan_out(
            db,
            place_id,
            entry.payload,
            moment=_aware(entry.fetched_at) or moment,
            source_window_days=window_days,
            coverage_capped=False,
            append_snapshot=False,
        )
        return entry.payload, "cache"

    initial = _aware(entry.fetched_at) if entry is not None else None
    key = _lock_key(source, window_days, language, place_id)
    token = uuid.uuid4().hex
    acquired = await _acquire_lock(key, token)

    if acquired is False:
        if not wait:
            if entry is not None and entry.payload:
                return entry.payload, "locked"
            return {}, "locked"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WAIT_TIMEOUT_SECONDS
        while loop.time() < deadline:
            await asyncio.sleep(WAIT_POLL_SECONDS)
            fresh = await get_entry(db, place_id, source, window_days, language)
            if fresh is None or not fresh.payload:
                continue
            moved = _aware(fresh.fetched_at) != initial
            if moved or _fresh(fresh, datetime.now(timezone.utc), max_age):
                await fan_out(
                    db,
                    place_id,
                    fresh.payload,
                    moment=_aware(fresh.fetched_at) or moment,
                    source_window_days=window_days,
                    coverage_capped=False,
                    append_snapshot=False,
                )
                return fresh.payload, "waited"
        acquired = await _acquire_lock(key, token)
        if acquired is False:
            if entry is not None and entry.payload:
                return entry.payload, "stale"
            raise PlaceRefreshBusy(
                "This place is being refreshed right now. Try again in a moment."
            )

    try:
        # Release the read transaction before the network call; a slow provider
        # must never leave an idle Postgres connection open.
        await db.commit()
        details = await _fetch(
            source,
            place_id,
            reviews_limit=reviews_limit,
            maps_url=maps_url,
            cutoff=cutoff,
            window_days=window_days,
        )
    except (places.PlacesError, boq.BoqError, outscraper.OutscraperError) as exc:
        await _mark_failure(
            db, place_id, source, window_days, language, str(exc), moment
        )
        raise
    finally:
        await _release_lock(key, token, acquired)

    await _upsert(
        db, place_id, source, window_days, language, details, moment
    )
    await fan_out(
        db,
        place_id,
        details,
        moment=moment,
        source_window_days=window_days,
        coverage_capped=bool(details.get("reviews") and reviews_limit),
        append_snapshot=True,
    )
    return details, "fetched"

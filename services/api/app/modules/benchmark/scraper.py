"""Scheduled benchmark collector: official Places facts, BOQ deep reviews.

Search uses ``mapsearch`` (the canonical Maps URL/feature ID). Place facts and
a bounded review sample use Google Places (New) when a key is configured;
``boq`` supplies deep recent reviews and is the complete fallback when Places
is unavailable. ``benchmark/provider.py`` owns that order, so the worker and
read handlers cannot drift.

Admin owns the cadence. `BenchmarkConfig` carries it:

- `refresh_hours` — how stale a snapshot may get before a place is scraped again.
- `retention_days` — how long snapshots are kept before the pruner removes them.
- `place_cache_enabled` — false pauses scraping entirely without deleting history.

One pass is bounded: a fixed number of places, one provider call per distinct
Google place id (a competitor saved by many tenants is fetched once), and a
failure on one place never stops the pass. Every failure is stored on the row
it belongs to, so a silent outage is impossible.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...database import async_session
from . import boq, outscraper, place_cache, places, service
from .models import BenchmarkPlace, BenchmarkPlaceCache, BenchmarkSnapshot

logger = logging.getLogger(__name__)

# How often the loop checks for work. The real cadence is `refresh_hours`;
# this only decides how quickly an admin change is picked up.
TICK_SECONDS = 300
# Hard cost cap: small batch, bounded provider work.
BATCH_LIMIT = 10
# Politeness gap between provider calls; keeps a pass from bursting.
CALL_PACING_SECONDS = 0.25
TICKS_PER_HOUR = 3600 // TICK_SECONDS

def _resolve_provider(config: Any) -> Any:
    """Pick the provider; legacy ``gosom`` rows now use the free endpoints."""
    source = str(getattr(config, "source", "") or "").strip()
    if source in {"boq", "gosom"}:
        return boq
    if source == "outscraper":
        return outscraper
    return places


def capacity_warning(config: Any) -> str | None:
    """Warn when the saved-place cap exceeds one cadence's scrape capacity."""
    capacity = BATCH_LIMIT * TICKS_PER_HOUR * max(1, int(config.refresh_hours))
    if int(config.max_saved_places) <= capacity:
        return None
    return (
        f"At the current cadence the collector can refresh about {capacity} places "
        f"per cycle, but the saved-place cap is {config.max_saved_places}. "
        "Lower the cap or shorten refresh_hours."
    )


class ScrapeAborted(RuntimeError):
    """The pass cannot continue (the selected provider is not configured).

    Never retried in-pass; the worker idles until an admin configures it.
    """


async def _due_places(
    db: AsyncSession,
    cutoff: datetime,
    limit: int,
    *,
    source: str,
    window_days: int,
    language: str,
) -> list[tuple[str, str | None]]:
    """Distinct Google places whose shared cache is missing or stale.

    Grouping by ``place_id`` is the cost contract: the same competitor saved by
    several tenants is one provider call, not one per tenant. Freshness comes
    from the shared cache, not one tenant's snapshot, so a place another tenant
    just fetched is not selected again. ``maps_url`` is identical across a
    place's rows by construction; the aggregate picks a representative.
    """
    last_at = func.max(BenchmarkPlaceCache.fetched_at)
    rows = (
        await db.execute(
            select(
                BenchmarkPlace.place_id.label("google_place_id"),
                func.max(BenchmarkPlace.maps_url).label("maps_url"),
            )
            .outerjoin(
                BenchmarkPlaceCache,
                and_(
                    BenchmarkPlaceCache.place_id == BenchmarkPlace.place_id,
                    BenchmarkPlaceCache.source == source,
                    BenchmarkPlaceCache.window_days == window_days,
                    BenchmarkPlaceCache.language == language,
                ),
            )
            .group_by(BenchmarkPlace.place_id)
            .having(or_(last_at.is_(None), last_at <= cutoff))
            .order_by(last_at.asc().nullsfirst())
            .limit(limit)
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


async def _prune(db: AsyncSession, now: datetime, retention_days: int) -> int:
    cutoff = now - timedelta(days=max(1, retention_days))
    result = await db.execute(
        delete(BenchmarkSnapshot).where(BenchmarkSnapshot.fetched_at < cutoff)
    )
    await db.commit()
    return int(result.rowcount or 0)


async def refresh_due_places(
    *, limit: int = BATCH_LIMIT, now: datetime | None = None
) -> dict[str, Any]:
    """Run one bounded scrape pass.

    Returns a counter dict — the worker logs it and tests assert on it. A 503
    from a configured provider aborts the pass (quota/block); every other
    per-place failure is isolated and recorded on that row.
    """
    moment = now or datetime.now(timezone.utc)
    async with async_session() as db:
        config = await service.get_config(db)
        if not config.place_cache_enabled:
            return {"scraped": 0, "failed": 0, "pruned": 0, "reason": "scraping disabled"}

        source = str(getattr(config, "source", "") or "").strip()
        # Official Places supplies facts; BOQ supplies deep reviews and is the
        # complete fallback. A row without a canonical Maps feature id can only
        # be refreshed when a non-BOQ primary can answer on its own.
        boq_only = source in {"boq", "gosom"} or (
            source == "google_places" and not places.configured()
        )
        cache_source, cache_window, cache_language = place_cache.variant(config)
        cutoff = moment - timedelta(hours=max(1, config.refresh_hours))
        due = await _due_places(
            db,
            cutoff,
            limit,
            source=cache_source,
            window_days=cache_window,
            language=cache_language,
        )
        skipped = 0
        if boq_only:
            refreshable = [row for row in due if boq.feature_id(row[1])]
            skipped = len(due) - len(refreshable)
            due = refreshable
            if skipped:
                logger.debug("Skipped %d benchmark places without a Maps feature id", skipped)
        scraped = failed = cached = 0

        for google_place_id, maps_url in due:
            try:
                # A shared payload fetched within refresh_hours is reused; an
                # unchanged one still fans out so newly saved rows hydrate.
                _details, state = await place_cache.ensure_details(
                    db,
                    place_id=google_place_id,
                    maps_url=maps_url,
                    config=config,
                    now=moment,
                    force=False,
                    wait=False,
                )
            except (places.PlacesError, boq.BoqError, outscraper.OutscraperError) as exc:
                if getattr(exc, "status_code", None) == 503:
                    # No API key / not configured: every remaining call fails the same way.
                    logger.error("Benchmark scrape aborted: %s", exc)
                    raise ScrapeAborted(str(exc)) from exc
                failed += 1
                logger.warning("Benchmark scrape failed for %s: %s", google_place_id, exc)
                await place_cache.mark_place_error(db, google_place_id, str(exc))
                continue
            except Exception:
                failed += 1
                logger.exception("Benchmark scrape crashed for %s", google_place_id)
                await place_cache.mark_place_error(
                    db, google_place_id, "Scrape failed with an unexpected error."
                )
                continue

            if state == "fetched":
                scraped += 1
                # Politeness gap only between real provider calls.
                await asyncio.sleep(CALL_PACING_SECONDS)
            else:
                cached += 1

        pruned = await _prune(db, moment, config.retention_days)
        return {
            "scraped": scraped,
            "cached": cached,
            "failed": failed,
            "pruned": pruned,
            "due": len(due) + skipped,
            "skipped": skipped,
            "refresh_hours": config.refresh_hours,
            "retention_days": config.retention_days,
        }


async def run_benchmark_scraper() -> None:
    """Worker loop. Never exits: a crashed pass is logged and retried."""
    while True:
        try:
            result = await refresh_due_places()
            if result.get("scraped") or result.get("failed") or result.get("reason"):
                logger.info("Benchmark scrape pass: %s", result)
        except ScrapeAborted:
            # Logged where it happened; idle until the provider recovers.
            pass
        except Exception:
            logger.exception("Benchmark scrape pass crashed; retrying next tick")
        await asyncio.sleep(TICK_SECONDS)

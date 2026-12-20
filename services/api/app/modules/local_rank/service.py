"""Geo-grid rank tracking: where a location ranks on Maps around itself.

A run samples a square grid of points around one Google location, searches
the keyword from each point, and records the business's position in the
results. That turns one rank number into a map of visibility ("#2 next door,
#14 three kilometres north"), which is what a multi-branch owner can act on.

Provider policy (same as the benchmark module): official Places API first,
Google Maps' public endpoint as the fallback. Places is priced per request
(no dedup), so runs are bounded by a monthly request cap per tenant; the
fallback is free but fragile, and each point records which one answered.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..channels.models import Channel
from ..locations.map_links import parse_maps_coordinates
from . import providers
from .models import LocalRankRun

logger = logging.getLogger(__name__)

GRID_SIZES = (3, 5, 7)
DEFAULT_GRID_SIZE = 5
DEFAULT_RADIUS_M = 3000
# One search per point, five in flight: a 7x7 run stays a few seconds.
MAX_CONCURRENT_SEARCHES = 5
MAX_RESULTS = 20
MAX_OVERLAY_COMPETITORS = 5


def grid_points(
    lat: float, lng: float, grid_size: int, radius_m: int = DEFAULT_RADIUS_M
) -> list[dict]:
    """Square grid centred on the location: row 0 is north, col 0 is west."""
    n = grid_size
    step = (2 * radius_m) / (n - 1) if n > 1 else 0.0
    lat_per_m = 1 / 111_320
    lng_per_m = 1 / (111_320 * max(0.2, math.cos(math.radians(lat))))
    points = []
    for row in range(n):
        for col in range(n):
            north_m = radius_m - row * step
            east_m = -radius_m + col * step
            points.append({
                "row": row,
                "col": col,
                "lat": round(lat + north_m * lat_per_m, 7),
                "lng": round(lng + east_m * lng_per_m, 7),
            })
    return points


def _meta(channel: Channel) -> dict:
    try:
        data = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def _center(db: AsyncSession, channel: Channel) -> tuple[float, float]:
    """The location's lat/lng, cached in metadata after the first lookup.

    Free paths first: stored coordinates, then the Maps link we already
    store. Only when neither has them do we spend one Maps search on the
    business's own name to find its pin.
    """
    meta = _meta(channel)
    cached = meta.get("rank_center") or {}
    try:
        return float(cached["lat"]), float(cached["lng"])
    except (KeyError, TypeError, ValueError):
        pass
    for lat_key, lng_key in (("latitude", "longitude"), ("lat", "lng")):
        try:
            return float(meta[lat_key]), float(meta[lng_key])
        except (KeyError, TypeError, ValueError):
            continue
    coords = parse_maps_coordinates(str(meta.get("maps_url") or ""))
    if coords is None:
        coords = parse_maps_coordinates(
            f"https://www.google.com/maps/place/?q=place_id:{meta.get('place_id') or ''}"
        )
    if coords is None:
        # Last resort, still free: search our own name and take our pin.
        from ..benchmark import mapsearch

        try:
            found = await mapsearch.search_places(
                channel.display_name or "",
                country_code=str(meta.get("country") or "") or None,
            )
        except Exception as e:  # noqa: BLE001 - reported as "no location"
            raise ValueError(
                "Could not resolve this location's coordinates. "
                "Open the location once and save its map link."
            ) from e
        ours = next(
            (p for p in found if str(p.get("place_id")) == str(meta.get("place_id"))),
            None,
        )
        if ours and ours.get("latitude") is not None:
            coords = (float(ours["latitude"]), float(ours["longitude"]))
    if coords is None:
        raise ValueError(
            "Could not resolve this location's coordinates. "
            "Open the location once and save its map link."
        )
    meta["rank_center"] = {"lat": coords[0], "lng": coords[1]}
    channel.metadata_json = json.dumps(meta)
    await db.commit()
    return coords


def _month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def month_requests(db: AsyncSession, tenant_id: str) -> int:
    total = (
        await db.execute(
            select(func.coalesce(func.sum(LocalRankRun.cost_requests), 0)).where(
                LocalRankRun.tenant_id == tenant_id,
                LocalRankRun.created_at >= _month_start(),
            )
        )
    ).scalar_one()
    return int(total or 0)


async def _tracked_competitors(db: AsyncSession, tenant_id: str) -> list[dict]:
    """Saved external peers for this tenant, capped for a readable overlay."""
    from ..analytics.models import CompetitorSnapshot

    rows = (
        await db.execute(
            select(CompetitorSnapshot)
            .where(
                CompetitorSnapshot.user_id == tenant_id,
                CompetitorSnapshot.source == "google_places",
            )
            .order_by(
                CompetitorSnapshot.review_count.desc(),
                CompetitorSnapshot.name.asc(),
            )
            .limit(MAX_OVERLAY_COMPETITORS)
        )
    ).scalars().all()
    return [
        {
            "place_id": str(row.place_id),
            "name": row.name or str(row.place_id),
            "category": row.category,
        }
        for row in rows
        if row.place_id
    ]


async def run_grid(
    db: AsyncSession,
    tenant_id: str,
    channel: Channel,
    keyword: str,
    grid_size: int = DEFAULT_GRID_SIZE,
) -> LocalRankRun:
    """Sample one grid and persist the run. Raises ValueError on bad input."""
    keyword = (keyword or "").strip()[:120]
    if not keyword:
        raise ValueError("A keyword is required.")
    if grid_size not in GRID_SIZES:
        raise ValueError(f"Grid size must be one of {GRID_SIZES}.")
    cost = grid_size * grid_size
    limit = int(getattr(settings, "LOCAL_RANK_MONTHLY_REQUESTS", 500) or 0)
    if limit > 0 and await month_requests(db, tenant_id) + cost > limit:
        raise ValueError(
            f"This month's rank-grid limit ({limit} searches) is reached. "
            "It resets on the 1st, or ask Sayvors support for more."
        )

    meta = _meta(channel)
    place_id = str(meta.get("place_id") or "").strip()
    if not place_id:
        raise ValueError("This location has no Google place id; reconnect Google.")
    lat, lng = await _center(db, channel)
    competitors = await _tracked_competitors(db, tenant_id)
    tracked_ids = {item["place_id"] for item in competitors}
    points = grid_points(lat, lng, grid_size)
    country = str(meta.get("country") or "").strip().upper()[:2] or None
    point_radius = max(500, int(DEFAULT_RADIUS_M / max(1, grid_size - 1)))
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_SEARCHES)

    async def sample(point: dict) -> dict:
        async with semaphore:
            try:
                ids, source = await providers.search_point(
                    point["lat"], point["lng"], keyword, point_radius, country
                )
            except Exception as e:  # noqa: BLE001 - one point must not kill the run
                logger.warning("Rank point failed at %s,%s: %s", point["lat"], point["lng"], e)
                return {**point, "rank": None, "found": False, "source": None,
                        "competitor_ranks": {},
                        "error": str(e)[:200]}
            rank = ids.index(place_id) + 1 if place_id in ids[:MAX_RESULTS] else None
            competitor_ranks = {}
            if tracked_ids:
                for index, candidate in enumerate(ids[:MAX_RESULTS], 1):
                    if candidate in tracked_ids:
                        competitor_ranks[candidate] = index
            return {
                **point,
                "rank": rank,
                "found": rank is not None,
                "source": source,
                "competitor_ranks": competitor_ranks,
            }

    results = await asyncio.gather(*(sample(p) for p in points))
    answered = [r for r in results if r["source"]]
    if not answered:
        raise ValueError(
            "Rank search failed at every point. Try again later or check the "
            "Google Places key."
        )
    sources = {r["source"] for r in answered}
    source = sources.pop() if len(sources) == 1 else "mixed"
    found = [r["rank"] for r in results if r["rank"]]
    run = LocalRankRun(
        tenant_id=tenant_id,
        channel_id=channel.id,
        keyword=keyword,
        grid_size=grid_size,
        radius_m=DEFAULT_RADIUS_M,
        center_lat=lat,
        center_lng=lng,
        place_id=place_id,
        avg_rank=round(sum(found) / len(found), 2) if found else None,
        top3_share=round(sum(1 for r in found if r <= 3) / len(results), 3),
        found_share=round(len(found) / len(results), 3),
        points=results,
        competitors=competitors,
        source=source,
        status="done" if len(answered) == len(results) else "partial",
        cost_requests=len(answered),
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


async def owned_google_channel(
    db: AsyncSession, tenant_id: str, channel_id: str
) -> Channel | None:
    return (
        await db.execute(
            select(Channel).where(
                Channel.id == channel_id,
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
            )
        )
    ).scalar_one_or_none()


async def list_runs(
    db: AsyncSession,
    tenant_id: str,
    channel_id: str,
    *,
    keyword: str | None = None,
    limit: int = 20,
) -> list[LocalRankRun]:
    where = [LocalRankRun.tenant_id == tenant_id, LocalRankRun.channel_id == channel_id]
    if keyword:
        where.append(LocalRankRun.keyword == keyword)
    return list(
        (
            await db.execute(
                select(LocalRankRun)
                .where(*where)
                .order_by(LocalRankRun.created_at.desc())
                .limit(max(1, min(limit, 100)))
            )
        ).scalars().all()
    )


def serialize(run: LocalRankRun) -> dict:
    return {
        "id": run.id,
        "channel_id": run.channel_id,
        "keyword": run.keyword,
        "grid_size": run.grid_size,
        "radius_m": run.radius_m,
        "center": {"lat": run.center_lat, "lng": run.center_lng},
        "avg_rank": run.avg_rank,
        "top3_share": run.top3_share,
        "found_share": run.found_share,
        "points": run.points or [],
        "competitors": list(run.competitors or []),
        "source": run.source,
        "status": run.status,
        "cost_requests": run.cost_requests,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }

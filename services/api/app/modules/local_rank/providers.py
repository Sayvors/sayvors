"""Place search from one grid point: Places first, free Maps fallback.

Both return an ordered list of place ids, so "rank" is just the index of the
business's own place id. Places is the official, stable, paid path; the free
Maps endpoint is the same one the benchmark module uses and is fragile (blocks,
consent pages), so it is a fallback, never the promise.
"""
from __future__ import annotations

import logging

import httpx

from ...config import settings

logger = logging.getLogger(__name__)

PLACES_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
# Only these fields: IDs/name/location stay on the cheap Text Search Pro SKU.
FIELD_MASK = "places.id,places.displayName,places.location"
MAX_RESULTS = 20


class RankSearchError(Exception):
    """No provider could answer this point."""


async def _places_search(
    lat: float, lng: float, keyword: str, radius_m: int, country: str | None
) -> list[str]:
    if not settings.GOOGLE_PLACES_API_KEY:
        raise RankSearchError("Google Places key is not configured")
    body: dict = {
        "textQuery": keyword,
        "locationBias": {
            "circle": {
                "center": {"latitude": lat, "longitude": lng},
                "radius": float(max(100, min(radius_m, 50_000))),
            }
        },
        "maxResultCount": MAX_RESULTS,
    }
    if country:
        body["regionCode"] = country
    async with httpx.AsyncClient(timeout=15) as http:
        resp = await http.post(
            PLACES_SEARCH_URL,
            headers={
                "X-Goog-Api-Key": settings.GOOGLE_PLACES_API_KEY,
                "X-Goog-FieldMask": FIELD_MASK,
            },
            json=body,
        )
    if resp.status_code >= 400:
        raise RankSearchError(
            f"Places search {resp.status_code}: {resp.text[:200]}"
        )
    return [
        str(place.get("id") or "")
        for place in resp.json().get("places") or []
        if place.get("id")
    ]


async def _free_maps_search(
    lat: float, lng: float, keyword: str, radius_m: int, country: str | None
) -> list[str]:
    from ..benchmark import mapsearch

    found = await mapsearch.search_places(
        keyword,
        latitude=lat,
        longitude=lng,
        radius_km=max(0.5, radius_m / 1000),
        country_code=country,
    )
    return [str(p.get("place_id") or "") for p in found if p.get("place_id")]


async def search_point(
    lat: float, lng: float, keyword: str, radius_m: int, country: str | None
) -> tuple[list[str], str]:
    """Ordered place ids at one point, and which provider answered."""
    try:
        return await _places_search(lat, lng, keyword, radius_m, country), "places"
    except Exception as e:  # noqa: BLE001 - fall back, but never hide it
        logger.warning("Places rank search failed (%s); using free Maps", e)
        try:
            return (
                await _free_maps_search(lat, lng, keyword, radius_m, country),
                "boq",
            )
        except Exception as free_error:  # noqa: BLE001 - reported per point
            raise RankSearchError(
                f"both providers failed: {e}; {free_error}"
            ) from free_error

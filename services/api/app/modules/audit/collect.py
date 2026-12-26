"""Collect the public data used by the free Sayvors audit report.

Primary source: Google Places API (New) Place Details (official, requires
``GOOGLE_PLACES_API_KEY``). Fallback when a Maps link carries a feature id:
the existing free Maps ``placedetail`` + ``boq`` review readers. Website
basics are fetched through the SSRF-safe, DNS-pinned fetcher (512 KB cap).

Every failure is explicit: transient failures raise ``AuditTransientError`` so
the worker retries with backoff; configuration/lead problems raise
``AuditConfigurationError`` so a retry cannot help. No source failure is
silently stored as a clean audit.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from ...config import settings
from ...core.pinned_http import fetch_pinned_evidence

PLACES_DETAILS_URL = "https://places.googleapis.com/v1/places/"
PLACES_TIMEOUT_SECONDS = 12.0
WEBSITE_TIMEOUT_SECONDS = 8.0
WEBSITE_MAX_BYTES = 512 * 1024
MAX_REVIEWS_API = 5
FREE_REVIEWS_LIMIT = 20
FREE_REVIEWS_DAYS = 120
MAX_SAMPLE_REVIEWS = 3
MAX_REVIEW_EXCERPT = 180

_PLACE_ID_RE = re.compile(r"place_id:([A-Za-z0-9_-]{8,})")
_QUERY_PLACE_ID_RE = re.compile(r"[?&]query_place_id=([A-Za-z0-9_-]{8,})")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_META_RE = re.compile(r"<meta\s+[^>]*>", re.I | re.S)
_CONTENT_RE = re.compile(r"""content\s*=\s*["']([^"']*)["']""", re.I | re.S)
_NAME_RE = re.compile(r"""name\s*=\s*["']([^"']*)["']""", re.I | re.S)


class AuditDataError(RuntimeError):
    """Base error for audit data collection."""


class AuditConfigurationError(AuditDataError):
    """No data source can run for this lead (no key + no feature id, 404...)."""


class AuditTransientError(AuditDataError):
    """Temporary upstream failure; the worker should retry with backoff."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, limit: int = 500) -> str | None:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    return text[:limit] if text else None


def _localized(value: Any, limit: int = 500) -> str | None:
    if isinstance(value, dict):
        return _clean(value.get("text"), limit)
    return _clean(value, limit)


def place_id_from_link(link: str | None) -> str | None:
    raw = str(link or "")
    for pattern in (_PLACE_ID_RE, _QUERY_PLACE_ID_RE):
        match = pattern.search(raw)
        if match:
            return match.group(1)[:255]
    return None


def _field_mask(include_reviews: bool = True) -> str:
    fields = [
        "id", "displayName", "formattedAddress", "nationalPhoneNumber",
        "internationalPhoneNumber", "websiteUri", "googleMapsUri", "rating",
        "userRatingCount", "businessStatus", "primaryType",
        "primaryTypeDisplayName", "types", "regularOpeningHours", "photos",
        "location", "editorialSummary",
    ]
    if include_reviews:
        fields.append("reviews")
    return ",".join(fields)


async def _fetch_places_api(place_id: str) -> dict[str, Any]:
    key = (getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip()
    if not key:
        raise AuditConfigurationError("GOOGLE_PLACES_API_KEY is not configured.")
    url = f"{PLACES_DETAILS_URL}{quote(place_id, safe='')}"
    include_reviews = True
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=PLACES_TIMEOUT_SECONDS) as client:
                resp = await client.get(
                    url,
                    headers={
                        "X-Goog-Api-Key": key,
                        "X-Goog-FieldMask": _field_mask(include_reviews),
                    },
                )
        except httpx.HTTPError as exc:
            raise AuditTransientError("Google Places is temporarily unavailable.") from exc
        if resp.status_code == 404:
            raise AuditConfigurationError("Google Place ID was not found.")
        if resp.status_code in (429, 500, 502, 503, 504):
            raise AuditTransientError(
                f"Google Places returned HTTP {resp.status_code}."
            )
        if resp.status_code == 400:
            # Older/newer API field availability: retry once without reviews.
            if include_reviews:
                include_reviews = False
                continue
            raise AuditTransientError("Google Places rejected the request.")
        if resp.status_code != 200:
            raise AuditTransientError(
                f"Google Places returned HTTP {resp.status_code}."
            )
        try:
            payload = resp.json() or {}
        except ValueError as exc:
            raise AuditTransientError("Google Places returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise AuditTransientError("Google Places returned an invalid payload.")
        return payload
    raise AuditTransientError("Google Places is temporarily unavailable.")


def _parse_places(payload: dict[str, Any], *, lead_place_id: str | None, gmaps_link: str | None) -> dict[str, Any]:
    display = payload.get("displayName")
    name = _localized(display, 255)
    address = _clean(payload.get("formattedAddress"), 500)
    phone = _clean(
        payload.get("nationalPhoneNumber") or payload.get("internationalPhoneNumber"),
        40,
    )
    website = _clean(payload.get("websiteUri"), 1000)
    maps_url = _clean(payload.get("googleMapsUri"), 1000) or gmaps_link
    category = _localized(payload.get("primaryTypeDisplayName"), 120)
    if not category and payload.get("primaryType"):
        category = _clean(str(payload["primaryType"]).replace("_", " "), 120)
    types = [str(t)[:80] for t in (payload.get("types") or []) if t][:10]
    rating = _safe_float(payload.get("rating"))
    review_count = _safe_int(payload.get("userRatingCount"))
    hours_obj = payload.get("regularOpeningHours") or {}
    hours = [
        str(day)[:120] for day in (hours_obj.get("weekdayDescriptions") or [])
        if str(day or "").strip()
    ][:7]
    photos = payload.get("photos") or []
    photo_count = len(photos) if isinstance(photos, list) else 0
    description = _localized(payload.get("editorialSummary"), 600)
    loc = payload.get("location") or {}
    latitude = _safe_float(loc.get("latitude")) if isinstance(loc, dict) else None
    longitude = _safe_float(loc.get("longitude")) if isinstance(loc, dict) else None
    reviews = []
    for raw in (payload.get("reviews") or [])[:MAX_REVIEWS_API]:
        if not isinstance(raw, dict):
            continue
        text = _localized(raw.get("text") or raw.get("originalText"), MAX_REVIEW_EXCERPT)
        reviews.append({
            "rating": _safe_int(raw.get("rating")) or 0,
            "relative_time": _clean(raw.get("relativePublishTimeDescription"), 60),
            "publish_time": _clean(raw.get("publishTime"), 40),
            "excerpt": text,
            "has_reply": bool(raw.get("reviewReply")),
        })
    business = {
        "name": name,
        "address": address,
        "phone": phone,
        "website": website,
        "maps_url": maps_url,
        "category": category,
        "types": types,
        "status": _clean(payload.get("businessStatus"), 40),
        "rating": rating,
        "review_count": review_count,
        "has_hours": bool(hours),
        "hours": hours,
        "photo_count": photo_count,
        "photos_capped": photo_count >= 10,
        "description": description,
        "latitude": latitude,
        "longitude": longitude,
    }
    return {
        "source": "google_places_api",
        "limited": False,
        "warnings": [],
        "business": business,
        "review_samples": reviews,
    }


def _parse_free_place(place: dict[str, Any], reviews_raw: list[dict[str, Any]], *, lead_place_id: str | None, gmaps_link: str | None) -> dict[str, Any]:
    types = [str(t)[:80] for t in (place.get("types") or []) if t][:10]
    business = {
        "name": _clean(place.get("name"), 255),
        "address": _clean(place.get("address"), 500),
        "phone": None,
        "website": None,
        "maps_url": gmaps_link or f"https://www.google.com/maps/place/?q=place_id:{quote(str(lead_place_id or ''), safe='')}",
        "category": (types[0].replace("_", " ") if types else None),
        "types": types,
        "status": None,
        "rating": _safe_float(place.get("rating")),
        "review_count": _safe_int(place.get("review_count")),
        "has_hours": False,
        # The free Maps endpoint does not expose phone/website/hours/description
        # or photo count; the report marks those checks "unknown" instead of
        # pretending they are missing on the profile.
        "hours": [],
        "photo_count": 1 if place.get("thumbnail") else None,
        "photos_capped": False,
        "description": None,
        "latitude": _safe_float(place.get("latitude")),
        "longitude": _safe_float(place.get("longitude")),
    }
    samples = []
    for raw in reviews_raw[:MAX_REVIEWS_API]:
        if not isinstance(raw, dict):
            continue
        samples.append({
            "rating": _safe_int(raw.get("rating")) or 0,
            "relative_time": _clean(raw.get("publish_time"), 40),
            "publish_time": _clean(raw.get("publish_time"), 40),
            "excerpt": _clean(raw.get("text"), MAX_REVIEW_EXCERPT),
            "has_reply": bool(raw.get("owner_answer")),
        })
    return {
        "source": "google_maps_free",
        "limited": True,
        "warnings": [
            "Free Google Maps data was used; phone, website, hours, description and exact photo count are not available from this source."
        ],
        "business": business,
        "review_samples": samples,
    }


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    number = _safe_float(value)
    return int(number) if number is not None else None


def _parse_html_snippet(body: str) -> dict[str, Any]:
    title_match = _TITLE_RE.search(body)
    title = html_lib.unescape(_clean(title_match.group(1), 240) or "") if title_match else None
    description = None
    viewport = False
    for tag in _META_RE.findall(body)[:80]:
        name_m = _NAME_RE.search(tag)
        if not name_m:
            continue
        name = name_m.group(1).strip().lower()
        if name == "description" and description is None:
            content_m = _CONTENT_RE.search(tag)
            if content_m:
                description = html_lib.unescape(_clean(content_m.group(1), 300) or "")
        elif name == "viewport":
            only = tag.lower()
            if "width=device-width" in only or "initial-scale" in only:
                viewport = True
    return {"title": title, "description": description, "viewport": viewport}


async def check_website(url: str | None) -> dict[str, Any]:
    """Fetch website basics through the SSRF-safe pinned fetcher."""
    raw = str(url or "").strip()
    base: dict[str, Any] = {
        "url": raw or None,
        "checked": False,
        "reachable": False,
        "https": raw.lower().startswith("https://") if raw else False,
        "status_code": None,
        "final_url": None,
        "redirects": 0,
        "title": None,
        "description": None,
        "viewport": False,
        "error": None,
    }
    if not raw:
        return base
    if not raw.lower().startswith(("http://", "https://")):
        base["error"] = "invalid_url"
        return base
    try:
        result = await asyncio.to_thread(
            fetch_pinned_evidence,
            raw,
            timeout=WEBSITE_TIMEOUT_SECONDS,
            max_bytes=WEBSITE_MAX_BYTES,
        )
    except Exception as exc:  # noqa: BLE001 - a website error never fails the audit
        base["checked"] = True
        base["error"] = type(exc).__name__[:80]
        return base
    base.update({
        "checked": True,
        "reachable": 200 <= int(result.status) < 400,
        "status_code": int(result.status),
        "final_url": str(result.final_url or raw)[:1000],
        "https": str(result.final_url or raw).lower().startswith("https://"),
        "redirects": max(0, len(getattr(result, "redirect_chain", None) or []) - 1),
    })
    content_type = str(getattr(result, "content_type", "") or "").lower()
    if "html" in content_type or "text/" in content_type or content_type == "":
        body = (result.body or b"")[:WEBSITE_MAX_BYTES].decode("utf-8", errors="ignore")
        base.update(_parse_html_snippet(body))
    return base


def _aggregate_reviews(place_rating: float | None, place_count: int | None, samples: list[dict[str, Any]]) -> dict[str, Any]:
    ratings = [
        int(item["rating"]) for item in samples
        if isinstance(item.get("rating"), (int, float)) and 1 <= int(item["rating"]) <= 5
    ]
    low = sum(1 for rating in ratings if rating <= 2)
    avg_sample = round(sum(ratings) / len(ratings), 2) if ratings else None
    # Show negative reviews first (actionable), newest order preserved.
    ordered = sorted(
        [item for item in samples if isinstance(item, dict)],
        key=lambda item: int(item.get("rating") or 5),
    )
    return {
        "rating": place_rating,
        "count": place_count,
        "sample_size": len(samples),
        "avg_sample": avg_sample,
        "low_star_recent": low,
        "samples": [
            {
                "rating": int(item.get("rating") or 0),
                "relative_time": _clean(item.get("relative_time"), 60),
                "excerpt": _clean(item.get("excerpt"), MAX_REVIEW_EXCERPT),
                "has_reply": bool(item.get("has_reply")),
            }
            for item in ordered[:MAX_SAMPLE_REVIEWS]
        ],
    }


async def collect_audit_data(lead: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Collect normalized public facts for one audit lead."""
    stamp = now or _utcnow()
    place_id = _clean(getattr(lead, "place_id", None), 255)
    gmaps_link = _clean(getattr(lead, "gmaps_link", None), 1000)
    no_business_yet = bool(getattr(lead, "no_business_yet", False))
    language = "ar" if str(getattr(lead, "locale", "en") or "").lower().startswith("ar") else "en"
    if not place_id and gmaps_link:
        place_id = place_id_from_link(gmaps_link)
    base: dict[str, Any] = {
        "generated_at": stamp.isoformat(),
        "language": language,
        "source": "none",
        "limited": False,
        "warnings": [],
        "no_business_yet": bool(no_business_yet or (not place_id and not gmaps_link)),
        "business": {
            "name": None, "address": None, "phone": None, "website": None,
            "maps_url": gmaps_link, "category": None, "types": [],
            "status": None, "rating": None, "review_count": None,
            "has_hours": False, "hours": [], "photo_count": None,
            "photos_capped": False, "description": None,
            "latitude": None, "longitude": None,
        },
        "reviews": _aggregate_reviews(None, None, []),
        "website": await check_website(None) if not (place_id or gmaps_link) else {
            "url": None, "checked": False, "reachable": False, "https": False,
            "status_code": None, "final_url": None, "redirects": 0,
            "title": None, "description": None, "viewport": False, "error": None,
        },
    }
    if base["no_business_yet"]:
        return base

    feature = None
    try:
        from ..benchmark import placedetail
        feature = placedetail.feature_id(gmaps_link)
    except Exception:  # noqa: BLE001
        feature = None

    warnings: list[str] = []
    place_payload: dict[str, Any] | None = None
    source = "none"
    # Primary: official Places API when a place id exists.
    if place_id and (getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip():
        try:
            place_payload = await _fetch_places_api(place_id)
            source = "google_places_api"
        except AuditConfigurationError:
            if not feature:
                raise
            warnings.append("Google Places lookup failed; used free Google Maps data instead.")
        except AuditTransientError as exc:
            if not feature:
                raise
            warnings.append(f"Google Places unavailable ({exc}); used free Google Maps data instead.")
    if place_payload is not None:
        parsed = _parse_places(place_payload, lead_place_id=place_id, gmaps_link=gmaps_link)
        parsed["warnings"] = warnings
    else:
        if feature:
            try:
                from ..benchmark import boq, placedetail
                place = await placedetail.get_place(feature)
                reviews_raw: list[dict[str, Any]] = []
                try:
                    reviews_raw = await boq.fetch_reviews(
                        feature,
                        max_reviews=FREE_REVIEWS_LIMIT,
                        days=FREE_REVIEWS_DAYS,
                    )
                except Exception as exc:  # noqa: BLE001 - facts still work
                    warnings.append(f"Review sample unavailable ({type(exc).__name__}).")
                parsed = _parse_free_place(
                    place, reviews_raw,
                    lead_place_id=place_id,
                    gmaps_link=gmaps_link,
                )
                parsed["warnings"] = [*warnings, *parsed["warnings"]]
            except Exception as exc:  # noqa: BLE001
                if (getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip():
                    raise AuditTransientError(
                        f"Google place data unavailable ({type(exc).__name__})."
                    ) from exc
                raise AuditTransientError(
                    f"Google Maps place data unavailable ({type(exc).__name__})."
                ) from exc
        elif place_id:
            raise AuditConfigurationError(
                "GOOGLE_PLACES_API_KEY is not configured and this lead has no Google Maps feature link."
            )
        else:
            raise AuditConfigurationError(
                "The Google Maps link does not contain a place ID or feature id."
            )

    business = parsed["business"]
    business["maps_url"] = business.get("maps_url") or gmaps_link
    base.update({
        "source": parsed["source"],
        "limited": bool(parsed.get("limited")),
        "warnings": list(parsed.get("warnings") or []),
        "business": business,
        "reviews": _aggregate_reviews(
            business.get("rating"), business.get("review_count"),
            parsed.get("review_samples") or [],
        ),
    })
    if business.get("website"):
        base["website"] = await check_website(business["website"])
    return base

"""Google Business Profile health score (0-100) with fix-next findings.

Deterministic scoring over stored facts, with attributes read from the same
cached Google consumer snapshot that powers "Currently on Google" (budgeted
and shared with the Locations page). Checks pass only on evidence we actually
have: no invented values, no stale local substitutes for what Google shows.

The pure ``evaluate`` half is what tests pin; ``location_health`` only
gathers facts.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..channels.models import BusinessService
from ..media.models import LocationMedia
from ..posts.models import LocationPost
from . import google_status
from .models import LocationProfile
from .service import channel_for_listing, channel_meta


@dataclass(frozen=True)
class CheckSpec:
    key: str
    label: str
    weight: int
    fix: str


# Weights sum to exactly 100 (asserted at import). Identity fields carry the
# most because a wrong/missing NAP loses every search; freshness (posts,
# media) matters but less than being findable at all.
CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec("name", "Business name", 5, "Set the location's display name."),
    CheckSpec("address", "Address", 10, "Add the full street address so customers and Maps can find you."),
    CheckSpec("phone", "Phone number", 10, "Add a phone number customers can call."),
    CheckSpec("website", "Website", 10, "Add your website so searchers can visit it."),
    CheckSpec("description", "Description", 10, "Write at least 100 characters about what you do."),
    CheckSpec("categories", "Categories", 10, "Pick a primary category and add at least one more relevant one."),
    CheckSpec("hours", "Opening hours", 10, "Set opening hours for all seven days."),
    CheckSpec("services", "Services", 8, "Declare at least three services you offer."),
    CheckSpec("attributes", "Attributes", 8, "Set at least three attributes (payment, accessibility, ...)."),
    CheckSpec("media", "Photos", 9, "Publish at least five photos - customers trust a real place."),
    CheckSpec("recent_post", "Recent post", 10, "Publish a Google post in the last 30 days."),
)

assert sum(c.weight for c in CHECKS) == 100, "health check weights must sum to 100"

GRADES = (
    (85, "excellent"),
    (70, "good"),
    (50, "fair"),
    (0, "poor"),
)

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def grade_for(score: int) -> str:
    for floor, grade in GRADES:
        if score >= floor:
            return grade
    return "poor"


def _category_counts(categories) -> tuple[bool, int]:
    """(has primary, additional count) for both our shape and Google's."""
    if not isinstance(categories, dict):
        return False, 0
    primary = categories.get("primary") or categories.get("primaryCategory")
    if isinstance(primary, dict):
        primary = primary.get("name")
    additional = (
        categories.get("additional")
        or categories.get("additionalCategories")
        or []
    )
    if isinstance(additional, str):
        additional = [additional]
    if not isinstance(additional, list):
        additional = []
    cleaned = [a for a in additional if a]
    return bool(str(primary or "").strip()), len(cleaned)


def _normalize_day(value) -> str | None:
    """Google sends MONDAY / monday / Monday; stored shapes use Monday."""
    text = str(value or "").strip().capitalize()
    return text if text in _DAYS else None


def _hour_days(hours) -> int:
    """How many weekdays have opening hours, across stored shapes."""
    if not isinstance(hours, dict):
        return 0
    regular = hours.get("regular") if "regular" in hours else hours
    if isinstance(regular, list):
        # Google periods: [{openDay, closeDay, openTime, closeTime}, ...]
        days = set()
        for period in regular:
            day = _normalize_day(period.get("openDay")) if isinstance(period, dict) else None
            if day:
                days.add(day)
        return len(days)
    if not isinstance(regular, dict):
        return 0
    count = 0
    for raw_day, value in regular.items():
        day = _normalize_day(raw_day)
        if day is None or not value:
            continue
        if isinstance(value, dict):
            # A day explicitly marked closed is still a configured schedule
            # (a shop open Sun-Thu must not need fake hours on Fri/Sat).
            if value.get("closed") or value.get("open") or value.get("openTime") or value.get("all_day"):
                count += 1
        else:
            count += 1
    return count


def _attributes_count(attributes) -> int:
    if isinstance(attributes, dict):
        return sum(1 for v in attributes.values() if v not in (None, "", False))
    if isinstance(attributes, list):
        return len(attributes)
    return 0


def _media_count(facts: dict) -> int:
    return int(facts.get("media") or 0)


def _status_for(key: str, facts: dict) -> tuple[str, str]:
    """(status, detail) for one check. status: ok | warn | missing."""
    description = str(facts.get("description") or "").strip()
    has_primary, extra_categories = _category_counts(facts.get("categories"))
    hour_days = _hour_days(facts.get("hours"))
    services = int(facts.get("services") or 0)
    attributes = _attributes_count(facts.get("attributes"))
    media = _media_count(facts)
    posts = int(facts.get("recent_posts") or 0)

    if key == "name":
        ok = bool(str(facts.get("name") or "").strip())
        return ("ok" if ok else "missing"), ""
    if key in ("address", "phone", "website"):
        ok = bool(str(facts.get(key) or "").strip())
        return ("ok" if ok else "missing"), ""
    if key == "description":
        if len(description) >= 100:
            return "ok", f"{len(description)} characters"
        if description:
            return "warn", f"{len(description)} characters - aim for 100+"
        return "missing", ""
    if key == "categories":
        if has_primary and extra_categories:
            return "ok", ""
        if has_primary:
            return "warn", "primary only"
        return "missing", ""
    if key == "hours":
        if hour_days >= 7:
            return "ok", ""
        if hour_days:
            return "warn", f"{hour_days}/7 days"
        return "missing", ""
    if key == "services":
        return (
            ("ok", "") if services >= 3
            else ("warn", f"{services} declared") if services
            else ("missing", "")
        )
    if key == "attributes":
        return (
            ("ok", "") if attributes >= 3
            else ("warn", f"{attributes} set") if attributes
            else ("missing", "")
        )
    if key == "media":
        return (
            ("ok", "") if media >= 5
            else ("warn", f"{media} photo(s)") if media
            else ("missing", "")
        )
    if key == "recent_post":
        return ("ok" if posts >= 1 else "missing"), (f"{posts} in 30 days" if posts else "")
    return "missing", ""


_RANK = {"missing": 0, "warn": 1, "ok": 2}


def evaluate(listing_id: str, facts: dict) -> dict:
    """Pure scoring: facts in, score/grade/ordered checks out."""
    results = []
    total = 0
    for spec in CHECKS:
        status, detail = _status_for(spec.key, facts)
        points = spec.weight if status == "ok" else spec.weight // 2 if status == "warn" else 0
        total += points
        results.append({
            "key": spec.key,
            "label": spec.label,
            "status": status,
            "points": points,
            "max_points": spec.weight,
            "fix": spec.fix,
            "detail": detail,
        })
    # Fix next first: worst status, then the heaviest check.
    results.sort(key=lambda r: (_RANK[r["status"]], -r["max_points"]))
    return {
        "listing_id": listing_id,
        "score": total,
        "grade": grade_for(total),
        "checks": results,
        "counts": {
            status: sum(1 for r in results if r["status"] == status)
            for status in ("ok", "warn", "missing")
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class LocationNotFound(ValueError):
    pass


async def location_health(
    db: AsyncSession, tenant_id: str, listing_id: str
) -> dict:
    """Gather stored facts for one location and score them."""
    channel = await channel_for_listing(
        db, tenant_id, listing_id, statuses=("active", "expired")
    )
    if channel is None:
        raise LocationNotFound("Location not found")
    meta = channel_meta(channel)
    profile = (
        await db.execute(
            select(LocationProfile).where(
                LocationProfile.user_id == tenant_id,
                LocationProfile.listing_id == listing_id,
            )
        )
    ).scalar_one_or_none()

    # Health scores what the merchant has saved in Sayvors, not just the
    # connect-time Google snapshot in channel metadata. Same precedence as
    # get_profile: local overrides win; Google metadata fills untouched fields.
    description = (
        profile.description
        if profile is not None and profile.description is not None
        else meta.get("description")
    )
    local_categories = dict(profile.categories or {}) if profile is not None else {}
    categories = (
        local_categories if local_categories else meta.get("categories")
    )
    local_hours = dict(profile.hours or {}) if profile is not None else {}
    hours = dict(meta.get("hours") or {})
    for section in ("regular", "special", "more"):
        if section in local_hours:
            hours[section] = local_hours[section]

    # Attributes must match what Google actually shows today. The snapshot is
    # the same cached/budgeted source behind the "Currently on Google" panel;
    # profile/meta snapshots can be empty or pending and made the score lie.
    google_snap = await google_status.snapshot(channel, listing_id)
    current = google_snap.get("current")
    attributes = (
        dict(current.get("attributes") or {})
        if isinstance(current, dict)
        else {}
    )

    services = 0
    media = 0
    posts = 0
    try:
        services = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(BusinessService)
                    .where(BusinessService.channel_id == channel.id)
                )
            ).scalar_one()
            or 0
        )
        media = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(LocationMedia)
                    .where(
                        LocationMedia.listing_id == listing_id,
                        LocationMedia.status == "published",
                    )
                )
            ).scalar_one()
            or 0
        )
        posts = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(LocationPost)
                    .where(
                        LocationPost.listing_id == listing_id,
                        LocationPost.created_at >= datetime.now(timezone.utc) - timedelta(days=30),
                        LocationPost.status != "failed",
                    )
                )
            ).scalar_one()
            or 0
        )
    except Exception:  # noqa: BLE001 - a missing optional table scores as 0
        # Older databases may lack one of these tables; the score then reflects
        # what exists rather than failing the whole page.
        pass

    facts = {
        "name": channel.display_name or meta.get("name"),
        "address": meta.get("address"),
        "phone": meta.get("phone"),
        "website": meta.get("website"),
        "description": description,
        "categories": categories,
        "hours": hours,
        "services": services,
        "attributes": attributes,
        "media": media,
        "recent_posts": posts,
    }
    return evaluate(listing_id, facts)

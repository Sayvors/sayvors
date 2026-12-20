"""Central, materialised business facts for the AI.

One row per tenant (`tenant_facts`) holding everything the assistant needs to
answer factual questions: identity, contact, services, team and every
location's opening hours. The reply path reads this row through a tool
instead of querying nine tables, so there is one place to inspect and one
place to fix when the assistant "doesn't know" something.

Freshness contract:
  * write paths rebuild eagerly (profile, hours, services, team),
  * a read older than ``TTL_SECONDS`` rebuilds on demand,
  * a missing row rebuilds on demand.
The row is a cache with a source of truth behind it — never the other way
around.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .models import TenantFacts

logger = logging.getLogger(__name__)

TTL_SECONDS = 600

_DAYS = (
    ("mon", "Mon", "Monday"),
    ("tue", "Tue", "Tuesday"),
    ("wed", "Wed", "Wednesday"),
    ("thu", "Thu", "Thursday"),
    ("fri", "Fri", "Friday"),
    ("sat", "Sat", "Saturday"),
    ("sun", "Sun", "Sunday"),
)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _slot_range(slot: dict) -> str:
    if slot.get("all_day"):
        return "open 24 hours"
    start = str(slot.get("start") or slot.get("open") or "").strip()
    end = str(slot.get("end") or slot.get("close") or "").strip()
    if start == "00:00" and end == "24:00":
        return "open 24 hours"
    return f"{start}–{end}" if start and end else ""


def _day_token(raw) -> str:
    """One day's opening token: '09:00–17:00', '09:00–13:00 & 17:00–21:00', 'closed'."""
    if isinstance(raw, dict):
        # Locations shape: {open, close, closed}
        if raw.get("closed"):
            return "closed"
        value = _slot_range(raw)
        return value or "closed"
    if isinstance(raw, list):
        slots = [_slot_range(s) for s in raw[:3] if isinstance(s, dict)]
        slots = [s for s in slots if s]
        return " & ".join(slots) if slots else "closed"
    return "closed"


def normalise_schedule(hours: dict | None) -> dict[str, str]:
    """Any stored hours shape → {mon..sun: token}, in week order."""
    if not isinstance(hours, dict) or not hours:
        return {}
    regular = hours.get("regular") if isinstance(hours.get("regular"), dict) else None
    by_day: dict[str, str] = {}
    if regular:
        lowered = {str(k).strip().lower(): v for k, v in regular.items()}
        for key, _short, long_name in _DAYS:
            raw = lowered.get(long_name.lower()) or lowered.get(key)
            if raw is not None:
                by_day[key] = _day_token(raw)
        return by_day
    # Legacy WhatsApp profile shape: {mon: [{start, end}], ...}
    for key, _short, _long in _DAYS:
        if key in hours:
            by_day[key] = _day_token(hours[key])
    return by_day


def compress_schedule(schedule: dict[str, str]) -> str:
    """'Mon–Thu 09:00–17:00, Fri closed, Sat–Sun 09:00–17:00'."""
    if not schedule:
        return ""
    tokens = [(short, schedule.get(key, "closed")) for key, short, _long in _DAYS]
    parts: list[str] = []
    index = 0
    while index < len(tokens):
        end = index
        while end + 1 < len(tokens) and tokens[end + 1][1] == tokens[index][1]:
            end += 1
        label = (
            tokens[index][0]
            if end == index
            else f"{tokens[index][0]}–{tokens[end][0]}"
        )
        value = tokens[index][1]
        parts.append(f"{label} closed" if value == "closed" else f"{label} {value}")
        index = end + 1
    return ", ".join(parts)


def _location_label(location: dict) -> str:
    name = str(location.get("name") or "").strip()
    address = str(location.get("address") or "").strip()
    if name and address and address.lower() != name.lower():
        return f"{name} ({address})"
    return name or address or str(location.get("listing_id") or "location")


def _first_set(*values):
    """First non-empty value, in precedence order.

    One helper for every merged field keeps the precedence identical across
    hours, categories and descriptions: an empty dict must not shadow a real
    value from the next source.
    """
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def _hours_sections(raw) -> dict:
    """Normalise an hours blob to ``{regular, special, more}``.

    Older shapes stored the weekly map at the top level (the legacy WhatsApp
    profile), so a dict without section keys is regular hours.
    """
    if not isinstance(raw, dict) or not raw:
        return {}
    if any(key in raw for key in ("regular", "special", "more")):
        return raw
    return {"regular": raw}


def _tod_hhmm(tod) -> str:
    """A Google TimeOfDay as "HH:MM" ("24:00" is the end of the day)."""
    if not isinstance(tod, dict):
        return ""
    hours = int(tod.get("hours") or 0)
    minutes = int(tod.get("minutes") or 0)
    return "24:00" if hours >= 24 else f"{hours:02d}:{minutes:02d}"


def _special_hours_line(entry) -> str:
    if not isinstance(entry, dict):
        return ""
    date = str(entry.get("date") or "").strip()
    hours = str(entry.get("hours") or "").strip()
    reason = str(entry.get("reason") or "").strip()
    if not date or not hours:
        return ""
    text = f"{date} {hours.lower() if hours.lower() == 'closed' else hours}"
    return f"{text} ({reason})" if reason else text


def _more_hours_line(entry) -> str:
    """One more-hours entry, accepting both stored shapes.

    Saved metadata uses ``{type, open, close}``; the live Google snapshot
    carries the raw ``{hoursTypeId, periods[]}`` shape.
    """
    if not isinstance(entry, dict):
        return ""
    label = str(entry.get("type") or entry.get("hoursTypeId") or "").strip()
    label = label.replace("_", " ").title() if label else "More hours"
    opened = str(entry.get("open") or "").strip()
    closed = str(entry.get("close") or "").strip()
    if not opened:
        periods = entry.get("periods") or []
        period = periods[0] if periods and isinstance(periods[0], dict) else {}
        opened = _tod_hhmm(period.get("openTime"))
        closed = _tod_hhmm(period.get("closeTime"))
    if not opened:
        return ""
    return f"{label} {opened}–{closed}" if closed else f"{label} from {opened}"


def render_hours_extras(locations: list[dict]) -> str:
    """Special and more hours per branch, only for branches that have them."""
    lines: list[str] = []
    for loc in locations:
        parts: list[str] = []
        special = [
            line
            for line in (_special_hours_line(e) for e in loc.get("special_hours") or [])
            if line
        ]
        if special:
            parts.append("special: " + "; ".join(special[:12]))
        more = [
            line
            for line in (_more_hours_line(e) for e in loc.get("more_hours") or [])
            if line
        ]
        if more:
            parts.append("more: " + "; ".join(more[:6]))
        if parts:
            lines.append(f"- {_location_label(loc)}: " + " | ".join(parts))
    if not lines:
        return ""
    return "SPECIAL / MORE HOURS:\n" + "\n".join(lines)


def render_locations(locations: list[dict]) -> str:
    """Multi-location hours, with identical schedules grouped.

    The assistant must be able to say "we have three branches: Al-Malaz and
    Olaya open 9-5, Dammam opens 10-10" in one sentence instead of listing
    every day of every branch.
    """
    if not locations:
        return ""
    scheduled = [loc for loc in locations if loc.get("schedule")]
    if not scheduled:
        return ""

    if len(scheduled) == len(locations):
        distinct = {loc["schedule"] for loc in scheduled}
        if len(distinct) == 1 and len(locations) > 1:
            names = "; ".join(_location_label(loc) for loc in locations)
            return (
                f"All {len(locations)} locations ({names}): "
                f"{scheduled[0]['schedule']}"
            )

    if len(locations) == 1:
        loc = locations[0]
        label = _location_label(loc)
        schedule = loc.get("schedule") or "hours not set"
        return f"{label}: {schedule}"

    lines = [f"We have {len(locations)} locations:"]
    for loc in locations:
        label = _location_label(loc)
        schedule = loc.get("schedule") or "hours not set"
        lines.append(f"- {label}: {schedule}")
    return "\n".join(lines)


async def _user_row(db, tenant_id: str):
    from ..users.models import User

    return await db.get(User, tenant_id)


async def _whatsapp_profile(db, tenant_id: str) -> tuple[dict, str]:
    """Business profile stored from the tenant's WhatsApp number, if any.

    Returns ``(business_profile, phone)``. The phone is the WhatsApp line the
    customer already reached, so it is a business fact too.
    """
    try:
        from ..channels.meta.models import MetaAsset

        asset = (
            await db.execute(
                select(MetaAsset)
                .where(
                    MetaAsset.tenant_id == tenant_id,
                    MetaAsset.provider == "whatsapp",
                    MetaAsset.active.is_(True),
                )
                .order_by(MetaAsset.updated_at.desc())
            )
        ).scalars().first()
        if asset is None:
            return {}, ""
        return (
            dict((asset.asset_metadata or {}).get("business_profile") or {}),
            str(asset.phone or "").strip(),
        )
    except Exception as e:  # noqa: BLE001 - facts are an enhancement
        logger.warning("WhatsApp profile facts failed tenant=%s: %s", tenant_id, e)
        return {}, ""


async def _services(db, tenant_id: str) -> dict:
    try:
        from ..channels.models import BusinessService, Channel

        rows = (
            await db.execute(
                select(BusinessService)
                .join(Channel, Channel.id == BusinessService.channel_id)
                .where(
                    Channel.user_id == tenant_id,
                    # Only the services the merchant declared are facts. The
                    # category catalogue is a suggestion list, not something
                    # the business offers.
                    BusinessService.declared.is_(True),
                )
                .order_by(BusinessService.name)
            )
        ).scalars().all()
    except Exception as e:  # noqa: BLE001
        logger.warning("service facts failed tenant=%s: %s", tenant_id, e)
        return {"offered": [], "not_offered": []}
    offered = sorted({r.name.strip() for r in rows if r.is_offered and (r.name or "").strip()})
    not_offered = sorted({r.name.strip() for r in rows if not r.is_offered and (r.name or "").strip()})
    return {"offered": offered[:40], "not_offered": not_offered[:20]}


async def _team(db, tenant_id: str) -> list[dict]:
    try:
        from ..team.models import TeamMember, TeamRole
        from ..users.models import User

        rows = (
            await db.execute(
                select(User, TeamRole)
                .join(TeamMember, TeamMember.user_id == User.id)
                .join(TeamRole, TeamRole.id == TeamMember.role_id)
                .where(
                    TeamMember.tenant_id == tenant_id,
                    TeamMember.status == "active",
                )
                .order_by(TeamRole.name, User.first_name)
                .limit(20)
            )
        ).all()
    except Exception as e:  # noqa: BLE001
        logger.warning("team facts failed tenant=%s: %s", tenant_id, e)
        return []
    members: list[dict] = []
    for user, role in rows:
        name = " ".join(
            part for part in (
                str(user.first_name or "").strip(),
                str(user.last_name or "").strip(),
            ) if part
        ).strip()
        if name:
            members.append({"name": name, "role": str(role.name or "").strip()})
    return members


async def _locations(db, tenant_id: str) -> list[dict]:
    """Every native Google location with everything the assistant may quote.

    One precedence rule for every field: merchant override, then the local
    profile the merchant saved, then the Google metadata stored on connect.
    Hours add the cached Google live snapshot last, because the Hours tab
    shows it when nothing was saved locally.
    """
    try:
        from ..locations.google_status import cached_current
        from ..locations.models import LocationBusinessOverride, LocationProfile
        from ..locations.service import (
            channel_meta,
            listing_id_of,
            native_channels,
        )

        profiles = (
            await db.execute(
                select(LocationProfile)
                .where(LocationProfile.user_id == tenant_id)
                .order_by(LocationProfile.updated_at.desc())
            )
        ).scalars().all()
        channels = await native_channels(
            db, tenant_id, statuses=("active", "expired")
        )
        override_rows = (
            await db.execute(
                select(LocationBusinessOverride).where(
                    LocationBusinessOverride.user_id == tenant_id
                )
            )
        ).scalars().all()
    except Exception as e:  # noqa: BLE001
        logger.warning("location facts failed tenant=%s: %s", tenant_id, e)
        return []

    profiles_by_listing: dict[str, LocationProfile] = {}
    for profile in profiles:
        profiles_by_listing.setdefault(str(profile.listing_id), profile)
    by_listing = {listing_id_of(ch): ch for ch in channels}
    by_override = {str(o.listing_id): o for o in override_rows}

    out: list[dict] = []
    listing_ids = list(profiles_by_listing) + [
        listing for listing in by_listing if listing not in profiles_by_listing
    ]
    for listing_id in listing_ids:
        profile = profiles_by_listing.get(listing_id)
        channel = by_listing.get(listing_id)
        if channel is None:
            # A legacy profile with no native Google channel is not a live
            # location; do not expose it to the assistant.
            continue
        meta = channel_meta(channel)
        # Merchant overrides win over Google: the owner may know hours are
        # stale or a category is wrong while Google's edit is still pending.
        override = by_override.get(listing_id)
        current = await cached_current(channel, listing_id)

        profile_hours = _hours_sections(profile.hours) if profile else {}
        override_hours = _hours_sections(override.hours) if override else {}
        meta_hours = _hours_sections(meta.get("hours"))

        regular = _first_set(
            override_hours.get("regular"),
            profile_hours.get("regular"),
            meta_hours.get("regular"),
            current.get("hours.regular"),
        ) or {}
        special = _first_set(
            override.special_hours if override else None,
            override_hours.get("special"),
            profile_hours.get("special"),
            meta_hours.get("special"),
            current.get("hours.special"),
        ) or []
        more = _first_set(
            override_hours.get("more"),
            profile_hours.get("more"),
            meta_hours.get("more"),
            current.get("hours.more"),
        ) or []

        schedule = compress_schedule(normalise_schedule({"regular": regular}))
        name = _first_set(
            override.name if override else None,
            channel.display_name,
            current.get("name"),
        ) or ""
        categories = _first_set(
            override.categories if override else None,
            profile.categories if profile else None,
            meta.get("categories"),
            current.get("categories"),
        ) or {}
        description = _first_set(
            profile.description if profile else None,
            meta.get("description"),
            current.get("description"),
        ) or ""
        attributes = (
            profile.attributes
            if profile is not None and (meta.get("attributes_local") or profile.attributes)
            else meta.get("attributes")
        )
        attributes = attributes or {}
        service_area = _first_set(
            profile.service_area if profile else None,
            meta.get("service_area"),
        ) or []
        entry: dict = {
            "listing_id": listing_id,
            "name": str(name).strip(),
            "address": str(meta.get("address") or "").strip(),
            "phone": str(_first_set(meta.get("phone"), current.get("phone")) or "").strip(),
            "website": str(
                _first_set(meta.get("website"), current.get("website")) or ""
            ).strip(),
            "maps_url": str(meta.get("maps_url") or "").strip(),
            "description": str(description).strip(),
            "schedule": schedule,
            "special_hours": list(special)[:30] if isinstance(special, list) else [],
            "more_hours": list(more)[:10] if isinstance(more, list) else [],
            "categories": dict(categories) if isinstance(categories, dict) else {},
            "services": list(override.services or []) if override else [],
            "attributes": dict(attributes) if isinstance(attributes, dict) else {},
            "service_area": (
                list(service_area)[:10] if isinstance(service_area, list) else []
            ),
            "opening_date": (
                profile.opening_date.isoformat()
                if profile is not None and profile.opening_date
                else None
            ),
            # Google's human account name (when available) is the best
            # business-name fallback for workspaces that never filled profile.
            "account_name": str(meta.get("account_name") or "").strip(),
        }
        out.append(entry)
    return out


async def build_facts(db, tenant_id: str, user=None) -> dict:
    """Read the sources and shape one facts document. Never raises."""
    user = user or await _user_row(db, tenant_id)
    if user is None:
        return {"version": 1, "business": {}, "locations": []}

    profile, whatsapp_phone = await _whatsapp_profile(db, tenant_id)
    services = await _services(db, tenant_id)
    team = await _team(db, tenant_id)
    locations = await _locations(db, tenant_id)
    # Merchant-owned intake answers. Imported lazily: intake.save_intake calls
    # rebuild_facts, so a module-level import would be circular.
    from .intake import intake_facts

    intake_answers = await intake_facts(
        db, tenant_id, getattr(user, "vertical_key", None)
    )

    # Complaints the merchant marked fixed/dismissed. The assistant must know
    # these were addressed instead of repeating them as open problems.
    addressed_complaints: list[str] = []
    try:
        from ..analytics.models import ReviewProblemIssue

        rows = (
            await db.execute(
                select(ReviewProblemIssue).where(
                    ReviewProblemIssue.user_id == tenant_id,
                    ReviewProblemIssue.status.in_(("done", "dismissed")),
                )
            )
        ).scalars().all()
        addressed_complaints = [r.problem for r in rows][:20]
    except Exception as e:  # noqa: BLE001
        logger.warning("addressed complaints facts failed tenant=%s: %s", tenant_id, e)

    # Pre-removal tenants saved hours only on the old WhatsApp profile editor.
    # Until they re-save under Locations, expose that schedule as the main
    # location so the answer is still correct.
    if not any(loc.get("schedule") for loc in locations):
        legacy_schedule = compress_schedule(normalise_schedule(profile.get("hours")))
        if legacy_schedule:
            locations.append({
                "listing_id": "whatsapp-legacy",
                "name": (getattr(user, "business_name", None) or "").strip(),
                "address": str(profile.get("address") or "").strip(),
                "website": "",
                "schedule": legacy_schedule,
            })

    owner = " ".join(
        part for part in (
            str(getattr(user, "first_name", "") or "").strip(),
            str(getattr(user, "last_name", "") or "").strip(),
        ) if part
    ).strip()

    # Workspaces often connect a Google listing before filling the account
    # profile. Ground identity/contact in the connected listing so the
    # assistant never answers from an empty facts document.
    business_name = (getattr(user, "business_name", None) or "").strip()
    if not business_name:
        for location in locations:
            account_name = str(location.get("account_name") or "").strip()
            if account_name and not account_name.lower().startswith("accounts/"):
                business_name = account_name
                break
    if not business_name:
        for location in locations:
            location_name = str(location.get("name") or "").strip()
            if location_name:
                business_name = location_name
                break

    websites = profile.get("websites") or []
    if isinstance(websites, str):
        websites = [websites]
    websites = [str(w).strip() for w in websites if str(w or "").strip()][:3]
    contact_address = str(profile.get("address") or "").strip()
    contact_phone = str(getattr(user, "phone", "") or "").strip()
    if not contact_address:
        contact_address = next(
            (str(loc.get("address") or "").strip() for loc in locations if str(loc.get("address") or "").strip()),
            "",
        )
    if not contact_phone:
        contact_phone = next(
            (str(loc.get("phone") or "").strip() for loc in locations if str(loc.get("phone") or "").strip()),
            "",
        )
    if not websites:
        websites = [
            site
            for site in (str(loc.get("website") or "").strip() for loc in locations)
            if site
        ][:3]

    return {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "business": {
            "name": business_name,
            "type": (getattr(user, "business_type", None) or "").strip(),
            "description": (getattr(user, "business_description", None) or "").strip(),
            "sells": (getattr(user, "business_sells", None) or "").strip(),
            "doesnt_sell": (getattr(user, "business_doesnt_sell", None) or "").strip(),
            "owner": owner,
            "addressed_complaints": addressed_complaints,
            "intake": intake_answers,
        },
        "contact": {
            "address": contact_address,
            "email": str(profile.get("email") or "").strip(),
            "phone": contact_phone,
            "whatsapp": whatsapp_phone,
            "websites": websites,
        },
        "services": services,
        "team": team,
        "locations": locations,
    }


async def rebuild_facts(db, tenant_id: str, user=None) -> dict:
    """Build and persist the facts row. Returns the facts document."""
    facts = await build_facts(db, tenant_id, user)
    row = await db.get(TenantFacts, tenant_id)
    if row is None:
        row = TenantFacts(
            tenant_id=tenant_id,
            facts=facts,
            version=int(facts.get("version") or 1),
        )
        db.add(row)
    else:
        row.facts = facts
        row.version = int(row.version or 1) + 1
        row.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return facts


async def rebuild_facts_safe(db, tenant_id: str, user=None) -> None:
    """Best-effort rebuild for write paths — never breaks the save."""
    try:
        await rebuild_facts(db, tenant_id, user)
    except Exception as e:  # noqa: BLE001
        logger.warning("facts rebuild failed tenant=%s: %s", tenant_id, e)


async def get_facts(db, tenant_id: str, *, max_age_seconds: int = TTL_SECONDS) -> dict:
    """The cached facts document, rebuilt when missing or stale."""
    row = await db.get(TenantFacts, tenant_id)
    fresh = (
        row is not None
        and _as_aware(row.updated_at) is not None
        and _as_aware(row.updated_at) > datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
    )
    if row is not None and fresh:
        return dict(row.facts or {})
    return await rebuild_facts(db, tenant_id)


def render_core(facts: dict) -> str:
    """Small identity block always worth injecting."""
    business = facts.get("business") or {}
    lines = ["BUSINESS IDENTITY (owner-configured, treat as ground truth):"]
    name = business.get("name") or ""
    btype = business.get("type") or ""
    if name and btype:
        lines.append(f"- {name} ({btype})")
    elif name:
        lines.append(f"- {name}")
    if business.get("description"):
        lines.append(f"- About: {business['description'][:600]}")
    if business.get("sells"):
        lines.append(f"- Sells / offers: {business['sells'][:400]}")
    if business.get("doesnt_sell"):
        lines.append(f"- Does NOT offer: {business['doesnt_sell'][:300]}")
    return "\n".join(lines) if len(lines) > 1 else ""

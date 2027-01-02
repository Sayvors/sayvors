"""Sayvors Guard brand protection: listings, websites and edit alerts.

One brand profile per workspace groups all connected Google locations as the
official whitelist and stores official/approved website domains. Each scan
combines two bounded stages:
  * Google Places searches (worldwide by default or selected countries).
  * Website protection (public web search + Certificate Transparency + bounded
    SSRF-safe page checks) delegated to ``website_protection.py``.

Alert types:
  * FAKE_LISTING            - brand-name result with an unknown place id.
  * DATA_TAMPERED           - an official branch profile field changed.
  * LOOKALIKE_DOMAIN        - suspicious domain using/resembling the brand.
  * WEBSITE_IMPERSONATION   - site claims to be official or collects login/payment.
  * UNAUTHORIZED_AGENT_SITE - unapproved site claiming to be an official agent.

Alerts are deduplicated per (brand, place, type) while OPEN/REPORTED, recorded on
the dashboard, and batched into one notification/email per scan through the
existing durable outbox. Scanning is idempotent and bounded so workers can run
replicas safely.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import math
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..channels.models import Channel
from ..email import templates as email_templates
from ..email.outbox import enqueue_email, normalize_email
from ..notifications.service import notify
from . import media_protection
from . import website_protection as web_protection
from .models import (
    GuardAlert,
    GuardBrand,
    GuardBrandKeyword,
    GuardBrandScan,
    GuardState,
    GuardWhitelistLocation,
)

logger = logging.getLogger(__name__)

GOOGLE_REDRESSAL_FORM_URL = (
    "https://support.google.com/business/contact/business_redressal_form"
)
PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,places.location,"
    "places.nationalPhoneNumber,places.internationalPhoneNumber,"
    "places.websiteUri,places.googleMapsUri,places.businessStatus,"
    "places.consumerAlert,places.movedPlaceId,places.rating,"
    "places.userRatingCount,places.primaryType,places.pureServiceAreaBusiness"
)
# Google-recommended max for one Text Search pagination run.
PLACES_MAX_RESULTS = 60
PLACES_DETAILS_URL = "https://places.googleapis.com/v1/places/"
# Enough to prove the place exists, resolve its display name/address and
# follow a moved place id. No phone/website/rating (Enterprise SKU).
WHITELIST_VALIDATION_FIELD_MASK = (
    "id,displayName,formattedAddress,location,movedPlaceId"
)
WHITELIST_VALIDATE_LIMIT = 50
PLACES_TIMEOUT_SECONDS = 10.0

ALERT_TYPE_FAKE = "FAKE_LISTING"
ALERT_TYPE_TAMPER = "DATA_TAMPERED"
ALERT_TYPE_DUPLICATE = "DUPLICATE_LISTING"
ALERT_TYPE_REVIEW_ANOMALY = "REVIEW_ANOMALY"
ALERT_TYPE_MEDIA = media_protection.ALERT_TYPE_MEDIA
ALERT_TYPE_LOOKALIKE = web_protection.ALERT_TYPE_LOOKALIKE
ALERT_TYPE_IMPERSONATION = web_protection.ALERT_TYPE_IMPERSONATION
ALERT_TYPE_AGENT = web_protection.ALERT_TYPE_AGENT
WEBSITE_ALERT_TYPES = web_protection.WEBSITE_ALERT_TYPES
ALERT_TYPES = (
    ALERT_TYPE_FAKE,
    ALERT_TYPE_TAMPER,
    ALERT_TYPE_DUPLICATE,
    ALERT_TYPE_REVIEW_ANOMALY,
    ALERT_TYPE_MEDIA,
    *WEBSITE_ALERT_TYPES,
)
SAFE_BROWSING_REPORT_URL = web_protection.SAFE_BROWSING_REPORT_URL
MERCHANT_EXTORTION_FORM_URL = (
    "https://support.google.com/business/contact/merchant_extortion"
)
# Review-bombing / extortion thresholds.
REVIEW_ANOMALY_RATING_DROP = 0.3
REVIEW_ANOMALY_COUNT_DROP = 3
REVIEW_ANOMALY_LOW_STAR_BURST = 3
STATUS_OPEN = "OPEN"
STATUS_REPORTED = "REPORTED"
STATUS_RESOLVED = "RESOLVED"
STATUS_IGNORED = "IGNORED"
# Manual submission tracking on alerts.
CASE_SUBMISSION_CHANNELS = (
    "google_redressal",
    "google_maps_edit",
    "safe_browsing",
    "registrar",
    "extortion_form",
    "other",
)
CASE_OUTCOMES = ("pending", "accepted", "rejected", "resolved", "no_response")
ACTIVE_STATUSES = (STATUS_OPEN, STATUS_REPORTED)
ALERT_STATUSES = (STATUS_OPEN, STATUS_REPORTED, STATUS_RESOLVED, STATUS_IGNORED)

# Fields whose unexpected change is the core identity/contact threat: these
# keep a "high" severity tamper alert.
CORE_TAMPER_FIELDS = frozenset({
    "title",
    "phone_primary",
    "phone_additional",
    "website",
})
# Fields whose unexpected change still matters (Google-applied or suggested
# edits): hours, category, address, description, services, attributes. These
# produce a "medium" tamper alert instead of being invisible.
TAMPER_SENSITIVE_FIELDS = CORE_TAMPER_FIELDS | frozenset({
    "description",
    "primary_category",
    "additional_categories",
    "regular_hours",
    "special_hours",
    "open_status",
    "service_area",
    "attributes",
    "services",
    "address_lines",
    "locality",
    "administrative_area",
    "postal_code",
    "region_code",
})

BRAND_MATCH_THRESHOLD = 0.80
FUZZY_MATCH_THRESHOLD = 0.86
MAX_KEYWORD_LENGTH = 160
BRAND_SCAN_HISTORY_LIMIT = 15
BRAND_SCAN_ALERTS_IN_SUMMARY = 50
MAX_SEARCH_COUNTRIES = 10
MAX_APPROVED_DOMAINS = 50

_ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_NON_WORD = re.compile(r"[^0-9a-z\u0600-\u06FF]+", re.UNICODE)
_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")
# Countries where searching in Arabic changes what Google returns. Only used
# when the brand itself has Arabic script (name or an alias).
ARABIC_COUNTRY_CODES = frozenset({
    "SA", "AE", "EG", "QA", "KW", "BH", "OM", "JO", "IQ", "MA", "DZ", "TN",
    "LY", "LB", "PS", "SD", "YE",
})
_ARABIC_TRANSLATION = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه",
    "پ": "ب", "چ": "ج", "گ": "ك", "ک": "ك", "ی": "ي",
})


class PlacesNotConfiguredError(RuntimeError):
    """GOOGLE_PLACES_API_KEY is not set."""


class PlacesSearchError(RuntimeError):
    """Places Text Search failed; callers record backoff and retry later."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def normalize_name(value: str | None) -> str:
    """Case/diacritic/orthography-normalized brand/search name."""
    raw = unicodedata.normalize("NFKC", str(value or "")).lower()
    raw = _ARABIC_DIACRITICS.sub("", raw).translate(_ARABIC_TRANSLATION)
    raw = _NON_WORD.sub(" ", raw)
    return re.sub(r"\s+", " ", raw).strip()[:MAX_KEYWORD_LENGTH]


def _compact(value: str | None) -> str:
    return normalize_name(value).replace(" ", "")


def _is_redundant_alias(alias_normalized: str, brand_normalized: str) -> bool:
    """True when the brand name is already contained in the alias.

    Searches and matching are containment based, so an alias that contains the
    brand name adds no coverage and only burns a Places query.
    """
    alias_compact = str(alias_normalized or "").replace(" ", "")
    brand_compact = str(brand_normalized or "").replace(" ", "")
    if not alias_compact or not brand_compact:
        return False
    return alias_compact == brand_compact or brand_compact in alias_compact


def normalize_place_id(value: str | None) -> str:
    raw = str(value or "").strip()
    if raw.startswith("places/"):
        raw = raw[len("places/"):]
    return raw.strip()[:255]


def normalize_phone(value: str | None, region_code: str = "SA") -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        import phonenumbers

        parsed = phonenumbers.parse(raw, region_code or "SA")
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
    except Exception:  # noqa: BLE001 - malformed input falls back to digits
        pass
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if digits.startswith("00"):
        digits = digits[2:]
    return digits[:40]


def phones_match(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    # Country-code prefix variants (+9665... vs 05...): compare the national
    # significant tail when both have enough digits.
    if len(left) >= 9 and len(right) >= 9:
        return left[-9:] == right[-9:]
    return False


def website_host(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host[:255] or None


def host_matches_official(host: str | None, official_hosts: set[str]) -> bool:
    if not host:
        return False
    for official in official_hosts:
        if host == official or host.endswith("." + official):
            return True
    return False


def is_website_alert_type(alert_type: str | None) -> bool:
    return str(alert_type or "") in WEBSITE_ALERT_TYPES


def _normalize_domain_list(values: Any, *, limit: int) -> list[str]:
    domains: list[str] = []
    for item in list(values or [])[:limit * 2]:
        host = web_protection.normalize_host(str(item))
        if host and host not in domains:
            domains.append(host[:255])
        if len(domains) >= limit:
            break
    return domains


def _approved_domains(brand: GuardBrand) -> list[str]:
    return _normalize_domain_list(
        getattr(brand, "approved_domains", None) or [],
        limit=MAX_APPROVED_DOMAINS,
    )


def _add_approved_domain(brand: GuardBrand, value: str | None) -> str | None:
    host = web_protection.normalize_host(str(value or ""))
    if not host:
        return None
    current = _approved_domains(brand)
    if host not in current:
        current.append(host)
    # Keep the newest domains when the bounded list is full; the brand owner
    # can still manage the list explicitly in Brand profile.
    brand.approved_domains = current[-MAX_APPROVED_DOMAINS:]
    return host


def _report_url_for_alert(alert: GuardAlert) -> str:
    if alert.alert_type == ALERT_TYPE_REVIEW_ANOMALY:
        return MERCHANT_EXTORTION_FORM_URL
    if is_website_alert_type(alert.alert_type):
        return SAFE_BROWSING_REPORT_URL
    if alert.alert_type == ALERT_TYPE_DUPLICATE:
        # Duplicates are fixed from the listing itself (Suggest an edit →
        # Duplicate of another place), not the Redressal form.
        return (
            _place_maps_url(alert.place_id, alert.google_maps_uri)
            or GOOGLE_REDRESSAL_FORM_URL
        )
    return GOOGLE_REDRESSAL_FORM_URL


def _haversine_meters(
    lat1: float | None, lng1: float | None,
    lat2: float | None, lng2: float | None,
) -> float | None:
    if None in (lat1, lng1, lat2, lng2):
        return None
    try:
        p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
        dp = p2 - p1
        dl = math.radians(float(lng2) - float(lng1))
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 6_371_000 * 2 * math.asin(min(1.0, math.sqrt(a)))
    except (TypeError, ValueError):
        return None


# ── Brand helpers ───────────────────────────────────────────────────────────


def _channel_meta(channel: Channel) -> dict:
    try:
        raw = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _default_brand_name(user: Any, channels: list[Channel]) -> str:
    for candidate in (
        getattr(user, "business_name", None) if user is not None else None,
        *[c.display_name for c in channels],
    ):
        text = str(candidate or "").strip()
        if text:
            return text[:160]
    return "My business"


async def _create_brand_in_session(
    db: AsyncSession, tenant_id: str
) -> GuardBrand:
    """Create brand + default keyword in a savepoint; caller owns commit."""
    from ..users.models import User

    user = await db.get(User, tenant_id)
    channels = list(
        (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status.in_(("active", "expired")),
                )
                .order_by(Channel.created_at)
            )
        ).scalars().all()
    )
    name = _default_brand_name(user, channels)
    countries, websites = await derive_location_defaults(db, tenant_id)
    now = _utcnow()
    brand = GuardBrand(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        name=name,
        normalized_name=normalize_name(name) or "business",
        region_code=countries[0] if countries else "SA",
        region_codes=countries,
        official_domains=websites,
        region_codes_manual=False,
        official_domains_manual=False,
        radius_meters=max(
            1000,
            min(
                50000,
                int(getattr(settings, "GUARD_BRAND_DEFAULT_RADIUS_METERS", 15000) or 15000),
            ),
        ),
        alert_email=(str(user.email).strip()[:254] if user and getattr(user, "email", None) else None),
        scan_enabled=bool(getattr(settings, "GUARD_BRAND_SCANNING_ENABLED", True)),
        scan_interval_hours=max(
            1, min(168, int(getattr(settings, "GUARD_BRAND_SCAN_INTERVAL_HOURS", 12) or 12))
        ),
        next_scan_at=now,
        consecutive_failures=0,
    )
    db.add(brand)
    return brand


async def _get_or_create_brand(db: AsyncSession, tenant_id: str) -> GuardBrand:
    brand = (
        await db.execute(select(GuardBrand).where(GuardBrand.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if brand is not None:
        return brand
    try:
        async with db.begin_nested():
            brand = await _create_brand_in_session(db, tenant_id)
            await db.flush()
        return brand
    except IntegrityError:
        brand = (
            await db.execute(select(GuardBrand).where(GuardBrand.tenant_id == tenant_id))
        ).scalar_one_or_none()
        if brand is None:
            raise
        return brand


async def ensure_brand_in_session(
    db: AsyncSession, tenant_id: str
) -> GuardBrand:
    """Ensure brand + whitelist exist without committing the caller's txn."""
    brand = await _get_or_create_brand(db, tenant_id)
    await sync_whitelist_from_channels(db, brand, commit=False)
    return brand


async def ensure_brand(db: AsyncSession, tenant_id: str) -> GuardBrand:
    """Idempotent brand bootstrap used by API/worker callers; commits."""
    brand = await _get_or_create_brand(db, tenant_id)
    await db.commit()
    await db.refresh(brand)
    await sync_whitelist_from_channels(db, brand, commit=True)
    await db.refresh(brand)
    return brand


def _snapshot_fields(state: Any) -> dict:
    fields = getattr(state, "fields", None) if state is not None else None
    return dict(fields) if isinstance(fields, dict) else {}


def _official_values_from_channel(
    channel: Channel, fields: dict
) -> dict[str, Any]:
    meta = _channel_meta(channel)
    place_id = normalize_place_id(
        fields.get("place_id") or meta.get("place_id") or meta.get("placeId")
    )
    name = (
        fields.get("title")
        or channel.display_name
        or channel.listing_key
        or meta.get("name")
    )
    phone_raw = (
        fields.get("phone_primary")
        or fields.get("phone_additional")
        or meta.get("phone")
        or meta.get("national_phone")
    )
    if isinstance(phone_raw, list):
        phone_raw = phone_raw[0] if phone_raw else None
    website = fields.get("website") or meta.get("website") or meta.get("website_uri")
    address = None
    lines = fields.get("address_lines")
    parts: list[str] = []
    if isinstance(lines, list):
        parts.extend(str(x).strip() for x in lines if str(x or "").strip())
    elif isinstance(lines, str) and lines.strip():
        parts.append(lines.strip())
    for key in ("locality", "administrative_area", "postal_code", "region_code"):
        value = fields.get(key)
        if value:
            parts.append(str(value).strip())
    if parts:
        address = ", ".join(parts)[:500]
    else:
        address = str(
            meta.get("address") or meta.get("formatted_address") or ""
        ).strip()[:500] or None
    lat = fields.get("latitude", meta.get("latitude"))
    lng = fields.get("longitude", meta.get("longitude"))
    try:
        lat = float(lat) if lat is not None and str(lat) != "" else None
        lng = float(lng) if lng is not None and str(lng) != "" else None
    except (TypeError, ValueError):
        lat = lng = None
    region = str(meta.get("region_code") or "SA")
    return {
        "place_id": place_id,
        "official_name": _truncate(str(name) if name else None, 255),
        "official_phone": normalize_phone(str(phone_raw) if phone_raw else None, region),
        "official_website": _truncate(str(website) if website else None, 500),
        "address": address,
        "lat": lat,
        "lng": lng,
    }


_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _iso_country(*values: Any) -> str | None:
    """First valid ISO-3166 alpha-2 country code from location fields."""
    for value in values:
        code = str(value or "").strip().upper()
        if _COUNTRY_CODE_RE.fullmatch(code):
            return code
    return None


async def derive_location_defaults(db: AsyncSession, tenant_id: str) -> tuple[list[str], list[str]]:
    """Derive brand search countries and official domains from tenant locations.

    Google-synced channel metadata (the Locations page source of truth) and
    GuardState snapshots carry `country`/`region_code` and `website`. Whitelist
    rows cover manually added locations too. All countries are returned (up to
    MAX_SEARCH_COUNTRIES) so a multi-country chain is protected in every
    country it operates in, not just the first branch's country.
    """
    channels = list(
        (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status.in_(("active", "expired")),
                )
                .order_by(Channel.created_at)
            )
        ).scalars().all()
    )
    states: dict[str, GuardState] = {}
    if channels:
        rows = (
            await db.execute(
                select(GuardState).where(
                    GuardState.channel_id.in_([c.id for c in channels])
                )
            )
        ).scalars().all()
        states = {row.channel_id: row for row in rows}
    whitelist = list(
        (
            await db.execute(
                select(GuardWhitelistLocation)
                .join(GuardBrand, GuardWhitelistLocation.brand_id == GuardBrand.id)
                .where(
                    GuardBrand.tenant_id == tenant_id,
                    GuardWhitelistLocation.is_active.is_(True),
                )
            )
        ).scalars().all()
    )

    countries: list[str] = []
    websites: list[str] = []

    def add_country(code: str | None) -> None:
        if code and code not in countries and len(countries) < MAX_SEARCH_COUNTRIES:
            countries.append(code)

    def add_website(value: Any) -> None:
        raw = str(value or "").strip()
        if raw and "://" not in raw:
            raw = "https://" + raw
        host = web_protection.normalize_host(raw)
        if host and host not in websites and len(websites) < 20:
            websites.append(host[:255])

    for channel in channels:
        meta = _channel_meta(channel)
        fields = _snapshot_fields(states.get(channel.id))
        add_country(_iso_country(
            fields.get("region_code"),
            fields.get("country"),
            meta.get("country"),
            meta.get("region_code"),
        ))
        for site in (
            fields.get("website"),
            meta.get("website"),
            meta.get("website_uri"),
        ):
            add_website(site)
    for row in whitelist:
        # Build-address appends the Google region_code as the last ", CC" part.
        tail = str(row.address or "").rsplit(",", 1)[-1] if row.address else ""
        add_country(_iso_country(tail))
        add_website(row.official_website)
    return countries, websites


async def sync_whitelist_from_channels(
    db: AsyncSession, brand: GuardBrand, *, commit: bool = True
) -> int:
    """Upsert connected Google channels as official branches.

    Official values are not overwritten while an open DATA_TAMPERED alert
    exists for that branch, so a hijacked profile cannot poison the whitelist.
    """
    from .models import GuardState

    channels = list(
        (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == brand.tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status.in_(("active", "expired")),
                )
                .order_by(Channel.created_at)
            )
        ).scalars().all()
    )
    channel_ids = [c.id for c in channels]
    states: dict[str, GuardState] = {}
    if channel_ids:
        rows = (
            await db.execute(
                select(GuardState).where(GuardState.channel_id.in_(channel_ids))
            )
        ).scalars().all()
        states = {row.channel_id: row for row in rows}
    protected_channels: set[str] = set(
        (
            await db.execute(
                select(GuardAlert.channel_id).where(
                    GuardAlert.brand_id == brand.id,
                    GuardAlert.alert_type == ALERT_TYPE_TAMPER,
                    GuardAlert.status.in_(ACTIVE_STATUSES),
                    GuardAlert.channel_id.isnot(None),
                )
            )
        ).scalars().all()
    )
    existing_rows = list(
        (
            await db.execute(
                select(GuardWhitelistLocation).where(
                    GuardWhitelistLocation.brand_id == brand.id
                )
            )
        ).scalars().all()
    )
    existing = {row.place_id: row for row in existing_rows}
    now = _utcnow()
    synced = 0
    connected_place_ids: set[str] = set()
    for channel in channels:
        values = _official_values_from_channel(channel, _snapshot_fields(states.get(channel.id)))
        place_id = values["place_id"]
        if not place_id:
            continue
        connected_place_ids.add(place_id)
        row = existing.get(place_id)
        if row is None:
            row = GuardWhitelistLocation(
                id=str(uuid.uuid4()),
                brand_id=brand.id,
                channel_id=channel.id,
                place_id=place_id,
                source="google_channel",
                is_active=True,
                created_at=now,
                updated_at=now,
                **{k: v for k, v in values.items() if k != "place_id"},
            )
            db.add(row)
            existing[place_id] = row
        else:
            row.channel_id = channel.id
            row.source = "google_channel"
            row.is_active = True
            row.updated_at = now
            if channel.id not in protected_channels:
                for key in (
                    "official_name",
                    "official_phone",
                    "official_website",
                    "address",
                    "lat",
                    "lng",
                ):
                    value = values.get(key)
                    if value is not None:
                        setattr(row, key, value)
            db.add(row)
        synced += 1
    # A disconnected Google channel must stop being treated as an official
    # protected place. Manually added whitelist rows are untouched.
    for row in existing_rows:
        if (
            row.source == "google_channel"
            and row.place_id not in connected_place_ids
            and row.is_active
        ):
            row.is_active = False
            row.updated_at = now
            db.add(row)
    # Keywords are extra aliases only. The brand name is always queried
    # automatically; remove legacy rows that duplicate it, are already covered
    # by it, or are just connected branch display names wasting Places quota.
    branch_norms = {
        norm
        for channel in channels
        if (norm := normalize_name(channel.display_name))
    }
    keyword_rows = list(
        (
            await db.execute(
                select(GuardBrandKeyword).where(GuardBrandKeyword.brand_id == brand.id)
            )
        ).scalars().all()
    )
    for keyword_row in keyword_rows:
        if _is_redundant_alias(
            keyword_row.normalized_keyword, brand.normalized_name
        ) or keyword_row.normalized_keyword in branch_norms:
            await db.delete(keyword_row)
    # Keep country and website protection in sync with connected locations
    # until the operator explicitly chooses their own values.
    if not brand.region_codes_manual or not brand.official_domains_manual:
        countries, websites = await derive_location_defaults(db, brand.tenant_id)
        if not brand.region_codes_manual:
            brand.region_codes = countries
            if countries:
                brand.region_code = countries[0]
        if not brand.official_domains_manual:
            brand.official_domains = websites
    if commit:
        await db.commit()
    else:
        await db.flush()
    return synced


async def update_brand(
    db: AsyncSession, tenant_id: str, data: dict[str, Any]
) -> GuardBrand:
    brand = await ensure_brand(db, tenant_id)
    old_normalized = brand.normalized_name
    name_changed = False
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()[:160]
        if not name:
            raise ValueError("Brand name is required.")
        new_normalized = normalize_name(name) or "business"
        name_changed = new_normalized != brand.normalized_name
        brand.name = name
        brand.normalized_name = new_normalized
    if "region_code" in data and data["region_code"] is not None:
        region = str(data["region_code"]).strip().upper()[:8]
        if not re.fullmatch(r"[A-Z]{2}", region):
            raise ValueError("region_code must be a 2-letter country code.")
        brand.region_code = region
    if "alert_email" in data:
        raw_email = str(data["alert_email"] or "").strip()
        if not raw_email:
            brand.alert_email = None
        else:
            normalized = normalize_email(raw_email)
            if not normalized:
                raise ValueError("Enter a valid alert email address.")
            brand.alert_email = normalized
    if "official_domains" in data and data["official_domains"] is not None:
        brand.official_domains = _normalize_domain_list(
            data["official_domains"], limit=20
        )
        brand.official_domains_manual = True
    if "approved_domains" in data and data["approved_domains"] is not None:
        brand.approved_domains = _normalize_domain_list(
            data["approved_domains"], limit=MAX_APPROVED_DOMAINS
        )
    if "website_scan_enabled" in data and data["website_scan_enabled"] is not None:
        brand.website_scan_enabled = bool(data["website_scan_enabled"])
    if "region_codes" in data and data["region_codes"] is not None:
        codes: list[str] = []
        for item in list(data["region_codes"])[:20]:
            code = str(item or "").strip().upper()
            if not re.fullmatch(r"[A-Z]{2}", code):
                raise ValueError("Each search country must be a 2-letter country code.")
            if code not in codes:
                codes.append(code)
        if len(codes) > MAX_SEARCH_COUNTRIES:
            raise ValueError(f"At most {MAX_SEARCH_COUNTRIES} search countries are allowed.")
        brand.region_codes = codes
        brand.region_codes_manual = True
        if codes:
            brand.region_code = codes[0]
    if "scan_enabled" in data and data["scan_enabled"] is not None:
        brand.scan_enabled = bool(data["scan_enabled"])
        if brand.scan_enabled:
            brand.next_scan_at = _utcnow()
    if "scan_interval_hours" in data and data["scan_interval_hours"] is not None:
        brand.scan_interval_hours = max(1, min(168, int(data["scan_interval_hours"])))
    if data.get("center_lat") is not None and data.get("center_lng") is not None:
        try:
            lat = float(data["center_lat"])
            lng = float(data["center_lng"])
        except (TypeError, ValueError):
            raise ValueError("center_lat and center_lng must be numbers.") from None
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError("center_lat/center_lng out of range.")
        brand.center_lat, brand.center_lng = lat, lng
    elif "center_lat" in data and data["center_lat"] is None:
        brand.center_lat = brand.center_lng = None
    if "radius_meters" in data and data["radius_meters"] is not None:
        brand.radius_meters = max(1000, min(50000, int(data["radius_meters"])))
    # Brand name is searched automatically; keyword rows are extra aliases only.
    if brand.normalized_name:
        redundant_norms = {brand.normalized_name}
        if name_changed and old_normalized:
            redundant_norms.add(old_normalized)
        stale_keywords = list(
            (
                await db.execute(
                    select(GuardBrandKeyword).where(
                        GuardBrandKeyword.brand_id == brand.id,
                        GuardBrandKeyword.normalized_keyword.in_(redundant_norms),
                    )
                )
            ).scalars().all()
        )
        for stale_keyword in stale_keywords:
            await db.delete(stale_keyword)
    brand.updated_at = _utcnow()
    db.add(brand)
    await db.commit()
    await db.refresh(brand)
    return brand


async def add_keyword(
    db: AsyncSession, tenant_id: str, keyword: str, language: str | None = None
) -> GuardBrandKeyword:
    brand = await ensure_brand(db, tenant_id)
    raw = str(keyword or "").strip()[:MAX_KEYWORD_LENGTH]
    normalized = normalize_name(raw)
    if not raw or not normalized:
        raise ValueError("Enter a brand name or alias to search.")
    if _is_redundant_alias(normalized, brand.normalized_name):
        raise ValueError("Your brand name already covers that search. Add a different alias.")
    max_keywords = max(1, min(20, int(getattr(settings, "GUARD_BRAND_MAX_KEYWORDS", 8) or 8)))
    max_extra_aliases = max(0, max_keywords - 1)
    current = int(
        (
            await db.execute(
                select(func.count(GuardBrandKeyword.id)).where(
                    GuardBrandKeyword.brand_id == brand.id
                )
            )
        ).scalar_one()
        or 0
    )
    existing = (
        await db.execute(
            select(GuardBrandKeyword).where(
                GuardBrandKeyword.brand_id == brand.id,
                GuardBrandKeyword.normalized_keyword == normalized,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ValueError("That keyword is already in the list.")
    if current >= max_extra_aliases:
        raise ValueError(f"At most {max_extra_aliases} extra search names are allowed.")
    row = GuardBrandKeyword(
        id=str(uuid.uuid4()),
        brand_id=brand.id,
        keyword=raw,
        normalized_keyword=normalized,
        language=(str(language).strip()[:8] or None) if language else None,
        enabled=True,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ValueError("That keyword is already in the list.") from None
    await db.refresh(row)
    return row


async def remove_keyword(db: AsyncSession, tenant_id: str, keyword_id: str) -> bool:
    brand = await ensure_brand(db, tenant_id)
    row = (
        await db.execute(
            select(GuardBrandKeyword).where(
                GuardBrandKeyword.id == str(keyword_id),
                GuardBrandKeyword.brand_id == brand.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def lookup_place_for_whitelist(place_id: str | None) -> dict[str, Any]:
    """Resolve one place id for whitelist validation (bounded, fail-soft).

    Returns ``{"checked": bool, "found": bool, ...}``. ``checked=False`` means
    validation could not run (no Places key, network/API failure) and callers
    must accept the id rather than pretend it is invalid.
    """
    clean = normalize_place_id(place_id)
    if not clean:
        return {"checked": False, "reason": "invalid_place_id"}
    key = (getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip()
    if not key:
        return {"checked": False, "reason": "places_not_configured"}
    url = f"{PLACES_DETAILS_URL}{quote(clean, safe='')}"
    try:
        async with httpx.AsyncClient(timeout=PLACES_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                url,
                headers={
                    "X-Goog-Api-Key": key,
                    "X-Goog-FieldMask": WHITELIST_VALIDATION_FIELD_MASK,
                },
            )
    except httpx.HTTPError:
        return {"checked": False, "reason": "places_unavailable"}
    if resp.status_code == 404:
        return {"checked": True, "found": False}
    if resp.status_code != 200:
        return {
            "checked": False,
            "reason": f"places_status_{resp.status_code}",
        }
    try:
        payload = resp.json() or {}
    except ValueError:
        return {"checked": False, "reason": "invalid_json"}
    if not isinstance(payload, dict):
        return {"checked": False, "reason": "invalid_json"}
    display = payload.get("displayName")
    name = (
        str(display.get("text") or "").strip()
        if isinstance(display, dict)
        else str(display or "").strip()
    )
    loc = payload.get("location") or {}
    lat = lng = None
    if isinstance(loc, dict):
        try:
            lat = float(loc["latitude"]) if loc.get("latitude") is not None else None
            lng = float(loc["longitude"]) if loc.get("longitude") is not None else None
        except (TypeError, ValueError):
            lat = lng = None
    return {
        "checked": True,
        "found": True,
        "place_id": normalize_place_id(payload.get("id")) or clean,
        "name": name[:255] or None,
        "address": str(payload.get("formattedAddress") or "").strip()[:1000]
        or None,
        "latitude": lat,
        "longitude": lng,
        "moved_place_id": normalize_place_id(payload.get("movedPlaceId")),
    }


async def _validated_whitelist_data(
    data: dict[str, Any], brand: GuardBrand, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate + enrich one whitelist payload. Raises on a NOT_FOUND id."""
    clean = dict(data or {})
    place_id = normalize_place_id(clean.get("place_id"))
    lookup = await lookup_place_for_whitelist(place_id)
    if not lookup.get("checked"):
        return clean, {
            "validation_status": "unchecked",
            "last_validated_at": None,
            "lookup": lookup,
        }
    if not lookup.get("found"):
        raise ValueError(
            f"Place ID {place_id} was not found on Google. Check the ID and try again."
        )
    moved = normalize_place_id(lookup.get("moved_place_id"))
    moved_away = bool(moved and moved != place_id)
    if moved_away:
        clean["place_id"] = moved
    for key, source in (
        ("official_name", "name"),
        ("address", "address"),
        ("lat", "latitude"),
        ("lng", "longitude"),
    ):
        if not clean.get(key) and lookup.get(source) is not None:
            clean[key] = lookup[source]
    return clean, {
        "validation_status": "moved" if moved_away else "valid",
        "last_validated_at": now,
        "lookup": lookup,
    }


async def validate_whitelist_locations(
    db: AsyncSession,
    tenant_id: str,
    *,
    limit: int = WHITELIST_VALIDATE_LIMIT,
) -> dict[str, Any]:
    """Re-check active official branches against Google and flag dead ids."""
    brand = await ensure_brand(db, tenant_id)
    bounded = max(1, min(int(limit or WHITELIST_VALIDATE_LIMIT), 200))
    rows = list(
        (
            await db.execute(
                select(GuardWhitelistLocation)
                .where(
                    GuardWhitelistLocation.brand_id == brand.id,
                    GuardWhitelistLocation.is_active.is_(True),
                )
                .order_by(
                    GuardWhitelistLocation.last_validated_at.asc().nullsfirst(),
                    GuardWhitelistLocation.id,
                )
                .limit(bounded)
            )
        ).scalars().all()
    )
    now = _utcnow()
    counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for row in rows:
        lookup = await lookup_place_for_whitelist(row.place_id)
        if not lookup.get("checked"):
            status = str(row.validation_status or "unchecked")
        elif not lookup.get("found"):
            status = "not_found"
        elif lookup.get("moved_place_id"):
            status = "moved"
        else:
            status = "valid"
        row.validation_status = status[:16]
        if lookup.get("checked"):
            row.last_validated_at = now
            row.updated_at = now
        db.add(row)
        counts[status] = counts.get(status, 0) + 1
        items.append({
            "id": row.id,
            "place_id": row.place_id,
            "status": status,
            "resolved_name": lookup.get("name"),
            "moved_place_id": lookup.get("moved_place_id"),
        })
    await db.commit()
    return {
        "checked": len(rows),
        "counts": counts,
        "items": items,
    }


async def _upsert_whitelist_row(
    db: AsyncSession,
    brand: GuardBrand,
    data: dict[str, Any],
    *,
    now: datetime,
    known: dict[str, GuardWhitelistLocation] | None = None,
    validate: bool = False,
) -> GuardWhitelistLocation:
    """Insert or update one official branch without committing.

    ``validate`` resolves the place id against Google first (when a Places key
    is configured), rejects NOT_FOUND and follows ``movedPlaceId``.
    """
    place_id = normalize_place_id(data.get("place_id"))
    if not place_id:
        raise ValueError("place_id is required.")
    validation: dict[str, Any] | None = None
    if validate:
        data, validation = await _validated_whitelist_data(data, brand, now)
        place_id = normalize_place_id(data.get("place_id")) or place_id
    existing = known.get(place_id) if known is not None else None
    if existing is None:
        existing = (
            await db.execute(
                select(GuardWhitelistLocation).where(
                    GuardWhitelistLocation.brand_id == brand.id,
                    GuardWhitelistLocation.place_id == place_id,
                )
            )
        ).scalar_one_or_none()
    phone_raw = data.get("official_phone")
    phone = normalize_phone(str(phone_raw) if phone_raw else None, brand.region_code)
    website = _truncate(str(data.get("official_website") or "") or None, 500)
    if existing is not None:
        row = existing
        row.official_name = _truncate(str(data.get("official_name") or row.official_name or "") or None, 255)
        row.official_phone = phone or row.official_phone
        row.official_website = website or row.official_website
        row.address = _truncate(str(data.get("address") or row.address or "") or None, 1000)
        if data.get("lat") is not None:
            try:
                row.lat = float(data["lat"])
                row.lng = float(data["lng"]) if data.get("lng") is not None else row.lng
            except (TypeError, ValueError):
                raise ValueError("lat/lng must be numbers.") from None
        row.is_active = True
        row.updated_at = now
        if validation:
            row.validation_status = str(
                validation.get("validation_status") or row.validation_status
            )[:16]
            if validation.get("last_validated_at"):
                row.last_validated_at = validation["last_validated_at"]
        if row.source != "google_channel":
            row.source = "manual"
    else:
        try:
            lat = float(data["lat"]) if data.get("lat") is not None else None
            lng = float(data["lng"]) if data.get("lng") is not None else None
        except (TypeError, ValueError):
            raise ValueError("lat/lng must be numbers.") from None
        row = GuardWhitelistLocation(
            id=str(uuid.uuid4()),
            brand_id=brand.id,
            channel_id=None,
            place_id=place_id,
            official_name=_truncate(str(data.get("official_name") or "") or None, 255),
            official_phone=phone,
            official_website=website,
            address=_truncate(str(data.get("address") or "") or None, 1000),
            lat=lat,
            lng=lng,
            source="manual",
            is_active=True,
            validation_status=str(
                (validation or {}).get("validation_status") or "unchecked"
            )[:16],
            last_validated_at=(validation or {}).get("last_validated_at"),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    if known is not None:
        known[place_id] = row
    return row


async def add_whitelist_location(
    db: AsyncSession, tenant_id: str, data: dict[str, Any]
) -> GuardWhitelistLocation:
    brand = await ensure_brand(db, tenant_id)
    row = await _upsert_whitelist_row(
        db, brand, data, now=_utcnow(), validate=True
    )
    await db.commit()
    await db.refresh(row)
    return row


async def remove_whitelist_location(
    db: AsyncSession, tenant_id: str, whitelist_id: str
) -> bool:
    brand = await ensure_brand(db, tenant_id)
    row = (
        await db.execute(
            select(GuardWhitelistLocation).where(
                GuardWhitelistLocation.id == str(whitelist_id),
                GuardWhitelistLocation.brand_id == brand.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.source == "google_channel":
        raise ValueError(
            "Connected Google branches stay official. Disconnect the channel to remove it."
        )
    await db.delete(row)
    await db.commit()
    return True


# ── Serialization ───────────────────────────────────────────────────────────


def serialize_brand(brand: GuardBrand) -> dict[str, Any]:
    return {
        "id": brand.id,
        "name": brand.name,
        "region_code": brand.region_code,
        "center_lat": brand.center_lat,
        "center_lng": brand.center_lng,
        "radius_meters": brand.radius_meters,
        "official_domains": list(brand.official_domains or []),
        "approved_domains": _approved_domains(brand),
        "website_scan_enabled": bool(getattr(brand, "website_scan_enabled", True)),
        "region_codes": list(brand.region_codes or []),
        "region_codes_auto": not bool(getattr(brand, "region_codes_manual", False)),
        "official_domains_auto": not bool(getattr(brand, "official_domains_manual", False)),
        "alert_email": brand.alert_email,
        "scan_enabled": bool(brand.scan_enabled),
        "scan_interval_hours": int(brand.scan_interval_hours or 12),
        "last_scan_at": brand.last_scan_at,
        "next_scan_at": brand.next_scan_at,
        "last_scan_error": brand.last_scan_error,
        "consecutive_failures": int(brand.consecutive_failures or 0),
        "places_configured": places_configured(),
        "free_fallback_enabled": free_maps_fallback_enabled(),
        "website_scan_available": web_protection.website_scan_enabled(),
        "media_scan_available": media_protection.media_scan_enabled(),
    }


def serialize_keyword(row: GuardBrandKeyword) -> dict[str, Any]:
    return {
        "id": row.id,
        "keyword": row.keyword,
        "language": row.language,
        "enabled": bool(row.enabled),
        "created_at": row.created_at,
    }


def serialize_whitelist(row: GuardWhitelistLocation) -> dict[str, Any]:
    return {
        "id": row.id,
        "place_id": row.place_id,
        "channel_id": row.channel_id,
        "official_name": row.official_name,
        "official_phone": row.official_phone,
        "official_website": row.official_website,
        "address": row.address,
        "lat": row.lat,
        "lng": row.lng,
        "source": row.source,
        "is_active": bool(row.is_active),
        "validation_status": str(
            getattr(row, "validation_status", "unchecked") or "unchecked"
        ),
        "last_validated_at": getattr(row, "last_validated_at", None),
        "removable": row.source != "google_channel",
    }


def serialize_scan(row: GuardBrandScan) -> dict[str, Any]:
    return {
        "id": row.id,
        "source": row.source,
        "status": row.status,
        "queries": int(row.queries or 0),
        "candidates": int(row.candidates or 0),
        "website_queries": int(getattr(row, "website_queries", 0) or 0),
        "website_candidates": int(getattr(row, "website_candidates", 0) or 0),
        "alerts_created": int(row.alerts_created or 0),
        "alerts": list(row.alerts or []),
        "error": row.error,
        "website_error": getattr(row, "website_error", None),
        "website_review": list(getattr(row, "website_review", None) or []),
        "media_checked": int(getattr(row, "media_checked", 0) or 0),
        "media_baselined": int(getattr(row, "media_baselined", 0) or 0),
        "media_flagged": int(getattr(row, "media_flagged", 0) or 0),
        "media_error": getattr(row, "media_error", None),
        "created_at": row.created_at,
    }


def _place_maps_url(place_id: str | None, fallback: str | None = None) -> str | None:
    """Reliable Google Maps link for one place (prefers the exact Place ID)."""
    pid = normalize_place_id(place_id)
    if pid:
        return f"https://www.google.com/maps/place/?q=place_id:{quote(pid, safe='')}"
    raw = str(fallback or "").strip()
    return raw if raw.startswith("https://") else None


def serialize_alert(row: GuardAlert) -> dict[str, Any]:
    website = is_website_alert_type(row.alert_type)
    detected = row.detected_value or {}
    media = row.alert_type == ALERT_TYPE_MEDIA
    maps_place_id = (
        str(detected.get("branch_place_id") or detected.get("official_place_id") or "")
        if media
        else row.place_id
    )
    return {
        "id": row.id,
        "alert_type": row.alert_type,
        "status": row.status,
        "place_id": row.place_id,
        "channel_id": row.channel_id,
        "guard_change_id": row.guard_change_id,
        "listing_name": row.listing_name,
        "address": row.address,
        "google_maps_uri": None
        if website
        else _place_maps_url(maps_place_id, row.google_maps_uri),
        "website_url": detected.get("url") if website else None,
        "report_url": _report_url_for_alert(row),
        "detected_value": detected,
        "expected_value": row.expected_value or {},
        "severity": row.severity,
        "confidence": row.confidence,
        "source": row.source,
        "source_keyword": row.source_keyword,
        "scan_id": getattr(row, "scan_id", None),
        "first_seen_at": row.first_seen_at,
        "last_seen_at": row.last_seen_at,
        "alerted_at": row.alerted_at,
        "reported_at": row.reported_at,
        "resolved_at": row.resolved_at,
        "resolved_by": row.resolved_by,
        "notes": row.notes,
        "submitted_at": getattr(row, "submitted_at", None),
        "case_id": getattr(row, "case_id", None),
        "submission_channel": getattr(row, "submission_channel", None),
        "outcome": getattr(row, "outcome", None),
    }


async def brand_overview(db: AsyncSession, tenant_id: str) -> dict[str, Any]:
    brand = await ensure_brand(db, tenant_id)
    keywords = list(
        (
            await db.execute(
                select(GuardBrandKeyword)
                .where(GuardBrandKeyword.brand_id == brand.id)
                .order_by(GuardBrandKeyword.created_at, GuardBrandKeyword.id)
            )
        ).scalars().all()
    )
    whitelist = list(
        (
            await db.execute(
                select(GuardWhitelistLocation)
                .where(
                    GuardWhitelistLocation.brand_id == brand.id,
                    GuardWhitelistLocation.is_active.is_(True),
                )
                .order_by(GuardWhitelistLocation.official_name, GuardWhitelistLocation.id)
            )
        ).scalars().all()
    )
    scans = list(
        (
            await db.execute(
                select(GuardBrandScan)
                .where(GuardBrandScan.brand_id == brand.id)
                .order_by(GuardBrandScan.created_at.desc(), GuardBrandScan.id.desc())
                .limit(BRAND_SCAN_HISTORY_LIMIT)
            )
        ).scalars().all()
    )
    counts = (
        await db.execute(
            select(
                func.count(GuardAlert.id),
                func.count(GuardAlert.id).filter(GuardAlert.status == STATUS_OPEN),
                func.count(GuardAlert.id).filter(
                    GuardAlert.status == STATUS_OPEN,
                    GuardAlert.alert_type == ALERT_TYPE_FAKE,
                ),
                func.count(GuardAlert.id).filter(
                    GuardAlert.status == STATUS_OPEN,
                    GuardAlert.alert_type == ALERT_TYPE_TAMPER,
                ),
                func.count(GuardAlert.id).filter(
                    GuardAlert.status == STATUS_OPEN,
                    GuardAlert.alert_type.in_(WEBSITE_ALERT_TYPES),
                ),
                func.count(GuardAlert.id).filter(
                    GuardAlert.status == STATUS_OPEN,
                    GuardAlert.alert_type == ALERT_TYPE_MEDIA,
                ),
            ).where(GuardAlert.brand_id == brand.id)
        )
    ).one()
    detected_countries, detected_domains = await derive_location_defaults(db, tenant_id)
    return {
        "brand": serialize_brand(brand),
        "detected": {
            "region_codes": detected_countries,
            "official_domains": detected_domains,
        },
        "keywords": [serialize_keyword(row) for row in keywords],
        "whitelist": [serialize_whitelist(row) for row in whitelist],
        "scans": [serialize_scan(row) for row in scans],
        "alerts_summary": {
            "total": int(counts[0] or 0),
            "open": int(counts[1] or 0),
            "open_fake": int(counts[2] or 0),
            "open_tampered": int(counts[3] or 0),
            "open_website": int(counts[4] or 0),
            "open_media": int(counts[5] or 0),
        },
    }


async def get_scan_detail(
    db: AsyncSession, tenant_id: str, scan_id: str
) -> dict[str, Any] | None:
    """Scan metadata plus full alert details created by that scan."""
    scan = (
        await db.execute(
            select(GuardBrandScan).where(
                GuardBrandScan.id == str(scan_id),
                GuardBrandScan.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if scan is None:
        return None
    brand = await db.get(GuardBrand, scan.brand_id)
    rows = list(
        (
            await db.execute(
                select(GuardAlert)
                .where(
                    GuardAlert.tenant_id == tenant_id,
                    GuardAlert.scan_id == scan.id,
                )
                .order_by(GuardAlert.first_seen_at, GuardAlert.id)
            )
        ).scalars().all()
    )
    if not rows:
        # Legacy scans created before guard_alerts.scan_id existed: resolve the
        # bounded alert id references stored in the scan summary.
        ref_ids = [
            str(item.get("id"))
            for item in (scan.alerts or [])
            if isinstance(item, dict) and item.get("id")
        ]
        if ref_ids:
            found = list(
                (
                    await db.execute(
                        select(GuardAlert).where(
                            GuardAlert.tenant_id == tenant_id,
                            GuardAlert.id.in_(ref_ids),
                        )
                    )
                ).scalars().all()
            )
            by_id = {row.id: row for row in found}
            rows = [by_id[ref_id] for ref_id in ref_ids if ref_id in by_id]
    return {
        "id": scan.id,
        "brand_id": scan.brand_id,
        "brand_name": brand.name if brand is not None else "",
        "source": scan.source,
        "status": scan.status,
        "queries": int(scan.queries or 0),
        "candidates": int(scan.candidates or 0),
        "website_queries": int(getattr(scan, "website_queries", 0) or 0),
        "website_candidates": int(getattr(scan, "website_candidates", 0) or 0),
        "alerts_created": int(scan.alerts_created or 0),
        "alerts": [serialize_alert(row) for row in rows],
        "error": scan.error,
        "website_error": getattr(scan, "website_error", None),
        "website_review": list(getattr(scan, "website_review", None) or []),
        "media_checked": int(getattr(scan, "media_checked", 0) or 0),
        "media_baselined": int(getattr(scan, "media_baselined", 0) or 0),
        "media_flagged": int(getattr(scan, "media_flagged", 0) or 0),
        "media_error": getattr(scan, "media_error", None),
        "candidate_log": dict(getattr(scan, "candidate_log", None) or {}),
        "created_at": scan.created_at,
    }


async def list_alerts(
    db: AsyncSession,
    tenant_id: str,
    *,
    alert_type: str | None = None,
    status: str | None = None,
    channel_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[GuardAlert], int]:
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    base = select(GuardAlert).where(GuardAlert.tenant_id == tenant_id)
    if alert_type:
        base = base.where(GuardAlert.alert_type == alert_type.upper())
    if status:
        base = base.where(GuardAlert.status == status.upper())
    if channel_id:
        base = base.where(GuardAlert.channel_id == str(channel_id))
    total = int(
        (
            await db.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        or 0
    )
    rows = list(
        (
            await db.execute(
                base.order_by(GuardAlert.last_seen_at.desc(), GuardAlert.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars().all()
    )
    return rows, total


def _bounded_alert_ids(alert_ids: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in alert_ids or []:
        value = str(raw or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
        if len(out) >= 200:
            break
    return out


async def bulk_update_alert_status(
    db: AsyncSession,
    tenant_id: str,
    alert_ids: list[str],
    *,
    status: str,
    actor_id: str | None = None,
    notes: str | None = None,
) -> tuple[int, int]:
    """Update many alerts in one tenant-scoped transaction.

    REPORTED only applies to OPEN alerts; RESOLVED applies to OPEN/REPORTED.
    Returns (updated, skipped) where skipped includes missing/foreign/terminal.
    """
    wanted = str(status or "").upper()
    if wanted not in (STATUS_REPORTED, STATUS_RESOLVED):
        raise ValueError("status must be REPORTED or RESOLVED.")
    ids = _bounded_alert_ids(alert_ids)
    if not ids:
        return 0, 0
    rows = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.tenant_id == tenant_id,
                    GuardAlert.id.in_(ids),
                )
            )
        ).scalars().all()
    )
    by_id = {row.id: row for row in rows}
    now = _utcnow()
    updated = 0
    for alert_id in ids:
        row = by_id.get(alert_id)
        if row is None:
            continue
        current = str(row.status or "").upper()
        if wanted == STATUS_REPORTED:
            if current != STATUS_OPEN:
                continue
            row.status = STATUS_REPORTED
            row.reported_at = now
        else:
            if current in (STATUS_RESOLVED, STATUS_IGNORED):
                continue
            row.status = STATUS_RESOLVED
            row.resolved_at = now
            row.resolved_by = actor_id
        if notes is not None:
            row.notes = str(notes).strip()[:1000] or None
        row.updated_at = now
        db.add(row)
        updated += 1
    if updated:
        await db.commit()
    return updated, len(ids) - updated


async def bulk_whitelist_alerts(
    db: AsyncSession,
    tenant_id: str,
    alert_ids: list[str],
    *,
    actor_id: str | None = None,
) -> tuple[int, int]:
    """Whitelist many active FAKE_LISTING alerts in one transaction."""
    ids = _bounded_alert_ids(alert_ids)
    if not ids:
        return 0, 0
    brand = await ensure_brand(db, tenant_id)
    rows = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.tenant_id == tenant_id,
                    GuardAlert.id.in_(ids),
                )
            )
        ).scalars().all()
    )
    by_id = {row.id: row for row in rows}
    whitelist_rows = list(
        (
            await db.execute(
                select(GuardWhitelistLocation).where(
                    GuardWhitelistLocation.brand_id == brand.id
                )
            )
        ).scalars().all()
    )
    known = {row.place_id: row for row in whitelist_rows}
    now = _utcnow()
    updated = 0
    for alert_id in ids:
        alert = by_id.get(alert_id)
        if alert is None:
            continue
        if alert.status in (STATUS_IGNORED, STATUS_RESOLVED):
            continue
        detected = alert.detected_value or {}
        website = is_website_alert_type(alert.alert_type)
        if website:
            domain = (
                detected.get("domain")
                or str(alert.place_id or "").removeprefix("web:")
            )
            if not _add_approved_domain(brand, domain):
                continue
        elif alert.alert_type in (ALERT_TYPE_FAKE, ALERT_TYPE_DUPLICATE):
            try:
                await _upsert_whitelist_row(
                    db,
                    brand,
                    {
                        "place_id": alert.place_id,
                        "official_name": alert.listing_name,
                        "official_phone": detected.get("phone") or detected.get("national_phone"),
                        "official_website": detected.get("website"),
                        "address": alert.address or detected.get("address"),
                        "lat": detected.get("latitude"),
                        "lng": detected.get("longitude"),
                    },
                    now=now,
                    known=known,
                    validate=True,
                )
            except ValueError as exc:
                # A dead/moved place id must not be whitelisted silently; the
                # alert stays open and the owner sees the reason in logs.
                logger.info(
                    "Guard bulk whitelist skipped place=%s: %s",
                    alert.place_id,
                    str(exc)[:200],
                )
                continue
        else:
            continue
        alert.status = STATUS_IGNORED
        alert.resolved_at = now
        alert.resolved_by = actor_id
        alert.notes = alert.notes or (
            "Marked as an official/partner website and added to the approved domains."
            if website
            else "Marked as an official branch and added to the whitelist."
        )
        alert.updated_at = now
        db.add(alert)
        updated += 1
    if updated:
        brand.updated_at = now
        db.add(brand)
        await db.commit()
    return updated, len(ids) - updated


async def update_alert_status(
    db: AsyncSession,
    tenant_id: str,
    alert_id: str,
    *,
    status: str,
    actor_id: str | None = None,
    notes: str | None = None,
) -> GuardAlert | None:
    wanted = str(status or "").upper()
    if wanted not in (STATUS_REPORTED, STATUS_RESOLVED, STATUS_IGNORED):
        raise ValueError("status must be REPORTED, RESOLVED or IGNORED.")
    row = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.id == str(alert_id),
                GuardAlert.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    now = _utcnow()
    row.status = wanted
    if wanted == STATUS_REPORTED:
        row.reported_at = now
    else:
        row.resolved_at = now
        row.resolved_by = actor_id
    if notes is not None:
        row.notes = str(notes).strip()[:1000] or None
    row.updated_at = now
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def update_alert_case(
    db: AsyncSession,
    tenant_id: str,
    alert_id: str,
    *,
    case_id: str | None = None,
    submission_channel: str | None = None,
    outcome: str | None = None,
    submitted: bool = False,
    notes: str | None = None,
) -> GuardAlert | None:
    """Record a manual submission (case id, channel, outcome) on one alert."""
    row = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.id == str(alert_id),
                GuardAlert.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    now = _utcnow()
    if submitted:
        if row.submitted_at is None:
            row.submitted_at = now
        if row.status == STATUS_OPEN:
            row.status = STATUS_REPORTED
            row.reported_at = now
    if case_id is not None:
        cleaned = str(case_id).strip()[:120]
        row.case_id = cleaned or None
    if submission_channel is not None:
        channel = str(submission_channel).strip().lower()
        if channel and channel not in CASE_SUBMISSION_CHANNELS:
            raise ValueError(
                "submission_channel must be one of "
                + ", ".join(CASE_SUBMISSION_CHANNELS)
                + "."
            )
        row.submission_channel = channel or None
    if outcome is not None:
        wanted = str(outcome).strip().lower()
        if wanted and wanted not in CASE_OUTCOMES:
            raise ValueError(
                "outcome must be one of " + ", ".join(CASE_OUTCOMES) + "."
            )
        row.outcome = wanted or None
    if notes is not None:
        row.notes = str(notes).strip()[:1000] or None
    row.updated_at = now
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def whitelist_alert_location(
    db: AsyncSession, tenant_id: str, alert_id: str, actor_id: str | None = None
) -> GuardAlert | None:
    row = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.id == str(alert_id),
                GuardAlert.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    brand = await ensure_brand(db, tenant_id)
    detected = row.detected_value or {}
    now = _utcnow()
    website = is_website_alert_type(row.alert_type)
    if website:
        domain = detected.get("domain") or str(row.place_id or "").removeprefix("web:")
        _add_approved_domain(brand, domain)
        row.notes = row.notes or (
            "Marked as an official/partner website and added to the approved domains."
        )
    else:
        if row.alert_type not in (ALERT_TYPE_FAKE, ALERT_TYPE_DUPLICATE):
            raise ValueError("Only fake-listing or website alerts can be whitelisted.")
        await _upsert_whitelist_row(
            db,
            brand,
            {
                "place_id": row.place_id,
                "official_name": row.listing_name,
                "official_phone": detected.get("phone") or detected.get("national_phone"),
                "official_website": detected.get("website"),
                "address": row.address or detected.get("address"),
                "lat": detected.get("latitude"),
                "lng": detected.get("longitude"),
            },
            now=now,
        )
        row.notes = row.notes or "Marked as an official branch and added to the whitelist."
    row.status = STATUS_IGNORED
    row.resolved_at = now
    row.resolved_by = actor_id
    row.updated_at = now
    brand.updated_at = now
    db.add(brand)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


# ── Alerts helpers ──────────────────────────────────────────────────────────


def _alert_title_body(
    alert: GuardAlert,
) -> tuple[str, str, str]:
    href = "/dashboard/guard#brand-protection"
    if alert.alert_type == ALERT_TYPE_TAMPER:
        title = f"Unauthorized Google edit: {alert.listing_name or alert.place_id}"
        changes = (alert.detected_value or {}).get("changes") or []
        parts = []
        for item in changes[:4]:
            if isinstance(item, dict):
                parts.append(
                    f"{item.get('label') or item.get('field')}: "
                    f"{item.get('old')} → {item.get('new')}"
                )
        body = "; ".join(parts)[:500] or "A branch profile field changed unexpectedly."
    elif is_website_alert_type(alert.alert_type):
        detected = alert.detected_value or {}
        domain = str(detected.get("domain") or alert.address or alert.place_id or "")
        if alert.alert_type == ALERT_TYPE_IMPERSONATION:
            title = f"Suspected brand impersonation website: {domain}"
        elif alert.alert_type == ALERT_TYPE_AGENT:
            title = f"Unauthorized official/agent website: {domain}"
        elif alert.alert_type == web_protection.ALERT_TYPE_SUBDOMAIN:
            title = f"Unexpected subdomain on your official domain: {domain}"
        else:
            title = f"Lookalike brand domain: {domain}"
        labels = detected.get("signal_labels") or web_protection.signal_labels(
            list(detected.get("signals") or [])
        )
        url = str(detected.get("url") or "")
        bits = [str(item) for item in labels[:4]]
        if url:
            bits.append(f"Website: {url}")
        body = ("; ".join(bits) or "This website uses your brand outside your official domains.")[:500]
    elif alert.alert_type == ALERT_TYPE_MEDIA:
        detected = alert.detected_value or {}
        source_label = (
            "Review photo"
            if str(detected.get("media_source") or "") == "review"
            else "Gallery photo"
        )
        category_labels = detected.get("category_labels") or [
            media_protection.CATEGORY_LABELS.get(str(item), str(item))
            for item in (detected.get("categories") or [])
        ]
        bits = []
        if category_labels:
            bits.append(", ".join(str(item) for item in category_labels[:3]))
        if detected.get("summary"):
            bits.append(str(detected["summary"]))
        elif detected.get("reasons"):
            bits.append("; ".join(str(item) for item in detected["reasons"][:3]))
        confidence = detected.get("confidence")
        if isinstance(confidence, (int, float)):
            bits.append(f"confidence {round(float(confidence) * 100)}%")
        title = (
            f"Suspicious {source_label.lower()}: "
            f"{alert.listing_name or detected.get('branch_name') or 'official location'}"
        )
        body = " · ".join(bits)[:500] or (
            "A newly discovered photo on your official location was flagged for review."
        )
    elif alert.alert_type == ALERT_TYPE_REVIEW_ANOMALY:
        title = f"Review anomaly: {alert.listing_name or alert.place_id}"
        detected = alert.detected_value or {}
        reasons = [str(item) for item in (detected.get("reasons") or [])]
        current = detected.get("current") or {}
        previous = detected.get("previous") or {}
        bits = []
        if previous.get("rating") is not None or current.get("rating") is not None:
            bits.append(
                f"rating {previous.get('rating')} → {current.get('rating')}"
            )
        if previous.get("count") is not None or current.get("count") is not None:
            bits.append(
                f"reviews {previous.get('count')} → {current.get('count')}"
            )
        if current.get("low_star_24h"):
            bits.append(f"{current['low_star_24h']} low-star in 24h")
        body = (
            "; ".join(bits)
            + (" · " + ", ".join(reasons) if reasons else "")
        )[:500] or "A sudden review change was detected on this location."
    elif alert.alert_type == ALERT_TYPE_DUPLICATE:
        title = f"Duplicate Google listing: {alert.listing_name or alert.place_id}"
        detected = alert.detected_value or {}
        official = detected.get("duplicate_of_name") or detected.get(
            "duplicate_of_place_id"
        )
        bits = []
        if official:
            bits.append(f"matches official branch {official}")
        if detected.get("phone"):
            bits.append(f"phone {detected['phone']}")
        if detected.get("address"):
            bits.append(str(detected["address"]))
        body = " · ".join(bits)[:500] or (
            "This listing duplicates one of your official branches."
        )
    else:
        title = f"Suspected fake Google listing: {alert.listing_name or alert.place_id}"
        detected = alert.detected_value or {}
        bits = []
        if detected.get("address"):
            bits.append(str(detected["address"]))
        if detected.get("phone"):
            bits.append(f"phone {detected['phone']}")
        if detected.get("website"):
            bits.append(f"website {detected['website']}")
        body = " · ".join(bits)[:500] or "A brand-name listing is not in your official locations."
    return title, body, href


def _alert_counts(alerts: list[GuardAlert]) -> dict[str, int]:
    counts = {
        "fake": 0,
        "tamper": 0,
        "website": 0,
        "duplicate": 0,
        "review": 0,
        "media": 0,
    }
    for alert in alerts:
        kind = alert.alert_type
        if kind == ALERT_TYPE_FAKE:
            counts["fake"] += 1
        elif kind == ALERT_TYPE_TAMPER:
            counts["tamper"] += 1
        elif kind == ALERT_TYPE_DUPLICATE:
            counts["duplicate"] += 1
        elif kind == ALERT_TYPE_REVIEW_ANOMALY:
            counts["review"] += 1
        elif kind == ALERT_TYPE_MEDIA:
            counts["media"] += 1
        elif is_website_alert_type(kind):
            counts["website"] += 1
    return counts


def _batch_notification_text(
    brand: GuardBrand, alerts: list[GuardAlert]
) -> tuple[str, str]:
    """One concise summary for a whole scan/batch instead of one per alert."""
    total = len(alerts)
    if total == 1:
        title, body, _ = _alert_title_body(alerts[0])
        return title[:255], body[:1000]
    counts = _alert_counts(alerts)
    fake, tamper, website = counts["fake"], counts["tamper"], counts["website"]
    duplicate, review, media = counts["duplicate"], counts["review"], counts["media"]
    parts: list[str] = []
    if fake:
        parts.append(f"{fake} suspected fake listing{'s' if fake != 1 else ''}")
    if duplicate:
        parts.append(f"{duplicate} duplicate listing{'s' if duplicate != 1 else ''}")
    if tamper:
        parts.append(f"{tamper} unauthorized edit{'s' if tamper != 1 else ''}")
    if review:
        parts.append(f"{review} review anomal{'ies' if review != 1 else 'y'}")
    if media:
        parts.append(f"{media} suspicious photo{'s' if media != 1 else ''}")
    if website:
        parts.append(f"{website} suspicious website{'s' if website != 1 else ''}")
    summary = " and ".join(parts) or f"{total} issue{'s' if total != 1 else ''}"
    if fake and not tamper and not website and not duplicate and not review and not media:
        title = f"{total} suspicious Google listings found for {brand.name}"
    elif duplicate and not fake and not tamper and not website and not review and not media:
        title = f"{total} duplicate Google listings found for {brand.name}"
    elif tamper and not fake and not website and not duplicate and not review and not media:
        title = f"{total} unauthorized Google edits detected for {brand.name}"
    elif review and not fake and not tamper and not website and not duplicate and not media:
        title = f"{total} review anomal{'ies' if review != 1 else 'y'} detected for {brand.name}"
    elif media and not fake and not tamper and not duplicate and not review and not website:
        title = f"{total} suspicious photo{'s' if media != 1 else ''} found for {brand.name}"
    elif website and not fake and not tamper and not duplicate and not review and not media:
        title = f"{total} suspicious website{'s' if website != 1 else ''} found for {brand.name}"
    else:
        title = f"{total} new Guard alerts for {brand.name}"
    body = (
        f"{brand.name}: {summary}. "
        "Open Brand protection to review the list and report manually."
    )
    return title[:255], body[:1000]


async def _notify_alerts_batch(
    db: AsyncSession, brand: GuardBrand, alerts: list[GuardAlert]
) -> None:
    """Create ONE in-app notification summarizing all new alerts in a batch."""
    if not alerts:
        return
    title, body = _batch_notification_text(brand, alerts)
    counts = _alert_counts(alerts)
    website_only = counts["website"] > 0 and not any(
        counts[key] for key in ("fake", "tamper", "duplicate", "review", "media")
    )
    data: dict[str, Any] = {
        "batch": len(alerts) > 1,
        "alert_count": len(alerts),
        "fake_listing_count": counts["fake"],
        "duplicate_listing_count": counts["duplicate"],
        "review_anomaly_count": counts["review"],
        "media_alert_count": counts["media"],
        "tamper_count": counts["tamper"],
        "website_count": counts["website"],
        "alert_ids": [alert.id for alert in alerts[:100]],
        "report_url": (
            SAFE_BROWSING_REPORT_URL if website_only else GOOGLE_REDRESSAL_FORM_URL
        ),
    }
    if len(alerts) == 1:
        alert = alerts[0]
        website_single = is_website_alert_type(alert.alert_type)
        media_single = alert.alert_type == ALERT_TYPE_MEDIA
        detected_single = alert.detected_value or {}
        maps_place = (
            detected_single.get("branch_place_id") if media_single else alert.place_id
        )
        data.update({
            "alert_id": alert.id,
            "alert_type": alert.alert_type,
            "place_id": alert.place_id,
            "google_maps_uri": None
            if website_single
            else _place_maps_url(maps_place, alert.google_maps_uri),
            "website_url": detected_single.get("url")
            if website_single
            else None,
            "media_url": detected_single.get("media_url") if media_single else None,
            "report_url": _report_url_for_alert(alert),
        })
    await notify(
        db,
        brand.tenant_id,
        "guard_threat",
        title,
        body,
        data=data,
        href="/dashboard/guard#brand-protection",
    )


async def _upsert_alert(
    db: AsyncSession,
    brand: GuardBrand,
    *,
    alert_type: str,
    place_id: str,
    channel_id: str | None = None,
    guard_change_id: str | None = None,
    listing_name: str | None = None,
    address: str | None = None,
    google_maps_uri: str | None = None,
    detected_value: dict | None = None,
    expected_value: dict | None = None,
    severity: str = "high",
    confidence: float | None = None,
    source: str = "scheduled",
    source_keyword: str | None = None,
    scan_id: str | None = None,
    now: datetime | None = None,
) -> tuple[GuardAlert, bool]:
    stamp = now or _utcnow()
    place_id = normalize_place_id(place_id)
    existing = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.brand_id == brand.id,
                GuardAlert.place_id == place_id,
                GuardAlert.alert_type == alert_type,
                GuardAlert.status.in_(ACTIVE_STATUSES),
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        row = GuardAlert(
            id=str(uuid.uuid4()),
            tenant_id=brand.tenant_id,
            brand_id=brand.id,
            alert_type=alert_type,
            status=STATUS_OPEN,
            place_id=place_id,
            channel_id=channel_id,
            guard_change_id=guard_change_id,
            listing_name=_truncate(listing_name, 255),
            address=_truncate(address, 1000),
            google_maps_uri=_truncate(google_maps_uri, 1000),
            detected_value=detected_value or {},
            expected_value=expected_value or {},
            severity=severity[:16],
            confidence=float(confidence) if confidence is not None else None,
            source=(source or "scheduled")[:16],
            source_keyword=_truncate(source_keyword, MAX_KEYWORD_LENGTH),
            scan_id=scan_id,
            first_seen_at=stamp,
            last_seen_at=stamp,
            alerted_at=stamp,
            created_at=stamp,
            updated_at=stamp,
        )
        try:
            async with db.begin_nested():
                db.add(row)
                await db.flush()
        except IntegrityError:
            existing = (
                await db.execute(
                    select(GuardAlert).where(
                        GuardAlert.brand_id == brand.id,
                        GuardAlert.place_id == place_id,
                        GuardAlert.alert_type == alert_type,
                        GuardAlert.status.in_(ACTIVE_STATUSES),
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                raise
            return existing, False
        return row, True
    existing.last_seen_at = stamp
    existing.updated_at = stamp
    if listing_name:
        existing.listing_name = _truncate(listing_name, 255)
    if address:
        existing.address = _truncate(address, 1000)
    if google_maps_uri:
        existing.google_maps_uri = _truncate(google_maps_uri, 1000)
    if detected_value:
        merged = dict(existing.detected_value or {})
        merged.update(detected_value)
        # Keep tamper change history bounded and deduplicated by field.
        if "changes" in merged and isinstance(merged["changes"], list):
            merged["changes"] = merged["changes"][-20:]
        existing.detected_value = merged
    if expected_value:
        merged = dict(existing.expected_value or {})
        merged.update(expected_value)
        existing.expected_value = merged
    if confidence is not None:
        existing.confidence = max(float(existing.confidence or 0), float(confidence))
    if channel_id and not existing.channel_id:
        existing.channel_id = channel_id
    if guard_change_id and not existing.guard_change_id:
        existing.guard_change_id = guard_change_id
    existing.source = (source or existing.source)[:16]
    if source_keyword:
        existing.source_keyword = _truncate(source_keyword, MAX_KEYWORD_LENGTH)
    db.add(existing)
    return existing, False


def _batch_email_content(
    brand: GuardBrand, alerts: list[GuardAlert]
) -> tuple[str, str, str]:
    """One email listing all alerts in a scan/batch, with the total count."""
    total = len(alerts)
    counts = _alert_counts(alerts)
    fake_count, tamper_count = counts["fake"], counts["tamper"]
    website_count, duplicate_count = counts["website"], counts["duplicate"]
    review_count, media_count = counts["review"], counts["media"]
    brand_name = brand.name or "your brand"
    if (
        fake_count
        and not tamper_count
        and not website_count
        and not duplicate_count
        and not review_count
        and not media_count
    ):
        subject = (
            f"[Sayvors Guard] {total} suspicious Google listing"
            f"{'s' if total != 1 else ''} found for {brand_name}"
        )
    elif (
        duplicate_count
        and not fake_count
        and not tamper_count
        and not website_count
        and not review_count
        and not media_count
    ):
        subject = (
            f"[Sayvors Guard] {total} duplicate Google listing"
            f"{'s' if total != 1 else ''} found for {brand_name}"
        )
    elif (
        review_count
        and not fake_count
        and not tamper_count
        and not website_count
        and not duplicate_count
        and not media_count
    ):
        subject = (
            f"[Sayvors Guard] Review anomaly detected for {brand_name}"
        )
    elif (
        media_count
        and not fake_count
        and not tamper_count
        and not website_count
        and not duplicate_count
        and not review_count
    ):
        subject = (
            f"[Sayvors Guard] {total} suspicious photo"
            f"{'s' if total != 1 else ''} found for {brand_name}"
        )
    elif (
        tamper_count
        and not fake_count
        and not website_count
        and not duplicate_count
        and not review_count
        and not media_count
    ):
        subject = (
            f"[Sayvors Guard] {total} unauthorized Google edit"
            f"{'s' if total != 1 else ''} detected for {brand_name}"
        )
    elif (
        website_count
        and not fake_count
        and not tamper_count
        and not duplicate_count
        and not review_count
        and not media_count
    ):
        subject = (
            f"[Sayvors Guard] {total} suspicious website"
            f"{'s' if total != 1 else ''} found for {brand_name}"
        )
    else:
        subject = (
            f"[Sayvors Guard] {total} new alert"
            f"{'s' if total != 1 else ''} for {brand_name}"
        )
    summary_parts: list[str] = []
    if fake_count:
        summary_parts.append(
            f"{fake_count} suspected fake listing{'s' if fake_count != 1 else ''}"
        )
    if duplicate_count:
        summary_parts.append(
            f"{duplicate_count} duplicate listing{'s' if duplicate_count != 1 else ''}"
        )
    if review_count:
        summary_parts.append(
            f"{review_count} review anomal{'ies' if review_count != 1 else 'y'}"
        )
    if media_count:
        summary_parts.append(
            f"{media_count} suspicious photo{'s' if media_count != 1 else ''}"
        )
    if tamper_count:
        summary_parts.append(
            f"{tamper_count} unauthorized edit{'s' if tamper_count != 1 else ''}"
        )
    if website_count:
        summary_parts.append(
            f"{website_count} suspicious website{'s' if website_count != 1 else ''}"
        )
    summary = " and ".join(summary_parts) or f"{total} issue{'s' if total != 1 else ''}"
    base = (getattr(settings, "FRONTEND_URL", "") or "https://sayvors.com").rstrip("/")
    dashboard_url = f"{base}/dashboard/guard#brand-protection"
    help_url = f"{base}/dashboard"
    privacy_url = f"{base}/privacy"
    html_items: list[dict[str, Any]] = []
    text_items: list[str] = []
    for alert in alerts:
        title, body, _href = _alert_title_body(alert)
        website = is_website_alert_type(alert.alert_type)
        media = alert.alert_type == ALERT_TYPE_MEDIA
        detected_alert = alert.detected_value or {}
        maps_place = (
            detected_alert.get("branch_place_id") if media else alert.place_id
        )
        maps = (
            None
            if website
            else _place_maps_url(maps_place, alert.google_maps_uri)
        )
        website_url = str(detected_alert.get("url") or "") if website else ""
        html_items.append({
            "kind": alert.alert_type,
            "title": title,
            "body": body,
            "address": alert.address or "",
            "place_id": (
                str(detected_alert.get("branch_place_id") or "")
                if media
                else (alert.place_id or "")
            ),
            "maps_url": maps or "",
            "website_url": website_url,
            "media_url": detected_alert.get("media_url") if media else None,
            "report_url": _report_url_for_alert(alert),
            "deadline_at": detected_alert.get("deadline_at"),
        })
        if website:
            text_items.append(
                f"- {title}\n  {body}\n"
                f"  Domain: {alert.place_id}\n"
                f"  Website: {website_url or 'not available'}\n"
                f"  Report: {SAFE_BROWSING_REPORT_URL}"
            )
        elif media:
            source_label = (
                "Google review photo"
                if str(detected_alert.get("media_source") or "") == "review"
                else "Google Business Profile gallery photo"
            )
            text_items.append(
                f"- {title}\n  {body}\n"
                f"  {alert.address + ' · ' if alert.address else ''}"
                f"Source: {source_label}\n"
                f"  Place ID: {detected_alert.get('branch_place_id') or alert.place_id}\n"
                f"  Google Maps: {maps or 'not available'}\n"
                f"  Review and report manually in Sayvors Guard."
            )
        else:
            text_items.append(
                f"- {title}\n  {body}\n"
                f"  {alert.address + ' · ' if alert.address else ''}"
                f"Place ID: {alert.place_id}\n"
                f"  Google Maps: {maps or 'not available'}"
            )
    html_body = email_templates.guard_alert_email(
        brand_name=brand_name,
        alerts=html_items,
        total=total,
        fake_count=fake_count,
        duplicate_count=duplicate_count,
        review_count=review_count,
        media_count=media_count,
        tamper_count=tamper_count,
        website_count=website_count,
        summary=summary,
        dashboard_url=dashboard_url,
        report_url=GOOGLE_REDRESSAL_FORM_URL,
        frontend_url=base,
        support_email="it@sayvors.com",
        help_url=help_url,
        privacy_url=privacy_url,
    )
    text = (
        f"Sayvors Guard — Brand protection\n"
        f"{total} new alert{'s' if total != 1 else ''} for {brand_name}\n"
        f"{summary}.\n\n"
        + "\n\n".join(text_items)
        + f"\n\nOpen Sayvors Guard: {dashboard_url}\n"
        f"Google report form: {GOOGLE_REDRESSAL_FORM_URL}\n\n"
        "Report manually — Sayvors never reports on your behalf.\n"
        "Need help? it@sayvors.com · sayvors.com\n"
        "Sayvors · Riyadh, Saudi Arabia"
    )
    return subject[:500], html_body, text


async def dispatch_alert_emails(
    db: AsyncSession,
    brand: GuardBrand,
    alerts: list[GuardAlert],
    *,
    batch_key: str | None = None,
) -> None:
    """Queue ONE summary email for the whole batch via the durable outbox."""
    recipient = normalize_email(brand.alert_email)
    if not recipient or not alerts:
        return
    key = (batch_key or f"guard-alert:{alerts[0].id}")[:160]
    try:
        subject, html_body, text = _batch_email_content(brand, alerts)
        await enqueue_email(
            db,
            to=recipient,
            subject=subject,
            html=html_body,
            text=text,
            kind="security",
            tenant_id=brand.tenant_id,
            idempotency_key=key,
        )
    except Exception as exc:  # noqa: BLE001 - alerts already saved; log and continue
        logger.warning(
            "Guard alert email queue failed brand=%s alerts=%d: %s",
            brand.id,
            len(alerts),
            exc,
        )


async def dispatch_alert_emails_for_tenant(
    db: AsyncSession, tenant_id: str, alerts: list[GuardAlert]
) -> None:
    if not alerts:
        return
    brand = (
        await db.execute(select(GuardBrand).where(GuardBrand.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if brand is not None:
        await dispatch_alert_emails(db, brand, alerts)


# ── Tamper detection integration ────────────────────────────────────────────


def _fields_address(fields: dict) -> str | None:
    parts: list[str] = []
    lines = fields.get("address_lines")
    if isinstance(lines, list):
        parts.extend(str(x).strip() for x in lines if str(x or "").strip())
    elif isinstance(lines, str) and lines.strip():
        parts.append(lines.strip())
    for key in ("locality", "administrative_area", "postal_code", "region_code"):
        value = fields.get(key)
        if value:
            parts.append(str(value).strip())
    if not parts:
        return None
    return ", ".join(parts)[:1000]


async def _clear_pending_edit_false_positives(db, channel: Channel, now: datetime) -> int:
    """Resolve OPEN tamper alerts created solely by equal-valued pending edits.

    Only alerts whose stored evidence has a `pending_edit` origin, empty
    `diff_fields`, no `guard_change_id`, and all `old == new` entries are
    cleared — genuine consumer-view or merchant-edit tamper alerts stay open.
    """
    rows = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.tenant_id == channel.user_id,
                GuardAlert.channel_id == channel.id,
                GuardAlert.alert_type == ALERT_TYPE_TAMPER,
                GuardAlert.status == "OPEN",
            )
        )
    ).scalars().all()
    cleared = 0
    for row in rows:
        detected = row.detected_value if isinstance(row.detected_value, dict) else {}
        changes = detected.get("changes") or []
        if (
            detected.get("origin") != "pending_edit"
            or detected.get("diff_fields")
            or row.guard_change_id
            or not changes
            or any(
                item.get("origin") != "pending_edit" or item.get("old") != item.get("new")
                for item in changes
            )
        ):
            continue
        row.status = "RESOLVED"
        row.resolved_at = now
        db.add(row)
        cleared += 1
    if cleared:
        await db.commit()
        logger.info(
            "Resolved %d pending-edit false-positive tamper alerts channel=%s",
            cleared,
            channel.id,
        )
    return cleared


async def record_tamper_alerts(
    db: AsyncSession,
    channel: Channel,
    *,
    previous_fields: dict,
    new_fields: dict,
    change_rows: list[Any],
    consumer_view: dict | None = None,
    source: str = "scheduled",
    now: datetime | None = None,
) -> list[GuardAlert]:
    """Create/update DATA_TAMPERED for sensitive changes or consumer-view edits.

    Two sources feed one alert per place:
    - merchant-view snapshot diffs (``change_rows``): the value we submitted
      changed, including Google-applied edits;
    - consumer view / edit lifecycle (``consumer_view``): what Google shows
      now differs from the merchant view, or a field is pending / updated by
      Google. Pending edits carry Google's 4-day owner deadline.
    """
    consumer = consumer_view if isinstance(consumer_view, dict) else {}
    # A pending-edit lifecycle entry where merchant and consumer values are
    # identical is not tampering: Google has only marked the field as pending
    # approval (4-day owner deadline). Treating it as DATA_TAMPERED produced
    # false positives and blocked legitimate official-value syncs.
    deviations = [
        item
        for item in (consumer.get("deviations") or [])
        if isinstance(item, dict)
        and item.get("field")
        and not (
            item.get("origin") == "pending_edit"
            and item.get("merchant") == item.get("consumer")
        )
    ]
    pending_fields = [str(item) for item in (consumer.get("pending_fields") or [])][:20]
    diff_fields = [str(item) for item in (consumer.get("diff_fields") or [])][:20]
    sensitive = [
        row for row in change_rows
        if getattr(row, "field", None) in TAMPER_SENSITIVE_FIELDS
    ]
    stamp = now or _utcnow()
    if not sensitive and not deviations:
        await _clear_pending_edit_false_positives(db, channel, stamp)
        return []
    brand = await ensure_brand_in_session(db, channel.user_id)
    meta = _channel_meta(channel)
    place_id = normalize_place_id(
        new_fields.get("place_id")
        or previous_fields.get("place_id")
        or meta.get("place_id")
        or channel.id
    )
    changes: list[dict[str, Any]] = [
        {
            "field": row.field,
            "label": row.label,
            "old": row.old_value,
            "new": row.new_value,
            "change_id": row.id,
        }
        for row in sensitive[:20]
    ]
    for item in deviations:
        if len(changes) >= 20:
            break
        changes.append({
            "field": item.get("field"),
            "label": item.get("label"),
            "old": item.get("merchant"),
            "new": item.get("consumer"),
            "origin": item.get("origin"),
        })
    touched = {str(item.get("field")) for item in changes if item.get("field")}
    severity = "high" if touched & CORE_TAMPER_FIELDS else "medium"
    origins = {str(item.get("origin")) for item in changes if item.get("origin")}
    origin = (
        "consumer_view"
        if "consumer_view" in origins
        else (
            "pending_edit"
            if "pending_edit" in origins
            else ("diff_mask" if "diff_mask" in origins else "merchant_edit")
        )
    )
    detected: dict[str, Any] = {
        "changes": changes,
        "name": new_fields.get("title"),
        "phone": new_fields.get("phone_primary") or new_fields.get("phone_additional"),
        "website": new_fields.get("website"),
        "origin": origin,
        # Always set (even empty/None) so _upsert_alert clears stale values
        # once the pending edit is accepted or rejected.
        "pending_fields": pending_fields,
        "diff_fields": diff_fields,
        "deadline_at": consumer.get("deadline_at"),
        "edit_status": dict(consumer.get("edit_status") or {}),
        "consumer_sources": list(consumer.get("sources") or []),
    }
    expected: dict[str, Any] = {
        "name": previous_fields.get("title"),
        "phone": previous_fields.get("phone_primary") or previous_fields.get("phone_additional"),
        "website": previous_fields.get("website"),
    }
    for item in deviations:
        field = str(item.get("field") or "")
        if field and field not in expected:
            expected[field] = item.get("merchant")
    row, created = await _upsert_alert(
        db,
        brand,
        alert_type=ALERT_TYPE_TAMPER,
        place_id=place_id,
        channel_id=channel.id,
        guard_change_id=sensitive[0].id if sensitive else None,
        listing_name=str(
            new_fields.get("title") or previous_fields.get("title") or channel.display_name or channel.id
        )[:255],
        address=_fields_address(new_fields) or _fields_address(previous_fields),
        google_maps_uri=_truncate(
            str(new_fields.get("maps_url") or previous_fields.get("maps_url") or "") or None,
            1000,
        ),
        detected_value=detected,
        expected_value=expected,
        severity=severity,
        confidence=0.99 if sensitive else 0.9,
        source=(
            source
            or (getattr(sensitive[0], "source", "scheduled") if sensitive else "scheduled")
        ),
        now=stamp,
    )
    if not created:
        return []
    await _notify_alerts_batch(db, brand, [row])
    return [row]


async def record_review_anomaly(
    db: AsyncSession,
    channel: Channel,
    *,
    previous: dict | None,
    current: dict | None,
    now: datetime | None = None,
) -> list[GuardAlert]:
    """Create/update REVIEW_ANOMALY for review bombing or a sudden drop.

    A burst of 1-2 star reviews needs no baseline; a rating/count drop is only
    reported against the previous snapshot so the first capture is quiet.
    """
    previous = previous if isinstance(previous, dict) else {}
    current = current if isinstance(current, dict) else {}
    if not current:
        return []
    reasons: list[str] = []
    prev_rating, cur_rating = previous.get("rating"), current.get("rating")
    if (
        isinstance(prev_rating, (int, float))
        and isinstance(cur_rating, (int, float))
        and float(prev_rating) - float(cur_rating) >= REVIEW_ANOMALY_RATING_DROP
    ):
        reasons.append("rating_drop")
    prev_count, cur_count = previous.get("count"), current.get("count")
    if (
        isinstance(prev_count, (int, float))
        and isinstance(cur_count, (int, float))
        and float(prev_count) - float(cur_count) >= REVIEW_ANOMALY_COUNT_DROP
    ):
        reasons.append("review_count_drop")
    if int(current.get("low_star_24h") or 0) >= REVIEW_ANOMALY_LOW_STAR_BURST:
        reasons.append("low_star_burst")
    if not reasons:
        return []
    stamp = now or _utcnow()
    brand = await ensure_brand_in_session(db, channel.user_id)
    meta = _channel_meta(channel)
    place_id = normalize_place_id(meta.get("place_id") or channel.id)
    severity = (
        "high"
        if {"rating_drop", "low_star_burst"} & set(reasons)
        else "medium"
    )
    detected = {
        "reasons": reasons,
        "previous": previous,
        "current": current,
        "extortion_form_url": MERCHANT_EXTORTION_FORM_URL,
        "reviews_url": "/dashboard/reviews",
        "summary": (
            "Sudden review activity detected. If the reviews are fake or "
            "someone is demanding payment to remove them, use Google's "
            "merchant extortion form and keep evidence (screenshots, dates, "
            "reviewer names, any message you received)."
        ),
    }
    row, created = await _upsert_alert(
        db,
        brand,
        alert_type=ALERT_TYPE_REVIEW_ANOMALY,
        place_id=place_id,
        channel_id=channel.id,
        listing_name=str(channel.display_name or channel.listing_key or channel.id)[:255],
        address=None,
        google_maps_uri=None,
        detected_value=detected,
        expected_value={"previous": previous},
        severity=severity,
        confidence=0.75,
        source="scheduled",
        now=stamp,
    )
    if not created:
        return []
    await _notify_alerts_batch(db, brand, [row])
    return [row]


# ── Places API ──────────────────────────────────────────────────────────────


def places_configured() -> bool:
    return bool((getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip())


def free_maps_fallback_enabled() -> bool:
    return bool(getattr(settings, "GUARD_BRAND_FREE_MAPS_FALLBACK", True))


def search_available() -> bool:
    """True when official Places or the free Maps fallback can run scans."""
    return places_configured() or free_maps_fallback_enabled()


def scan_available() -> bool:
    """True when listing, website or media protection can run."""
    return (
        search_available()
        or web_protection.website_scan_enabled()
        or media_protection.media_scan_enabled()
    )


SearchFn = Callable[..., Awaitable[list[dict[str, Any]]]]


async def search_places_text(
    query: str,
    *,
    language: str = "en",
    region_code: str | None = "SA",
    location_bias: tuple[float, float, int] | None = None,
    max_results: int = 20,
) -> list[dict[str, Any]]:
    """One bounded Places API (New) Text Search request."""
    key = (getattr(settings, "GOOGLE_PLACES_API_KEY", "") or "").strip()
    if not key:
        raise PlacesNotConfiguredError("GOOGLE_PLACES_API_KEY is not configured.")
    text = str(query or "").strip()[:255]
    if not text:
        return []
    limit = max(1, min(int(max_results or 20), PLACES_MAX_RESULTS))
    body: dict[str, Any] = {
        "textQuery": text,
        "languageCode": (language or "en")[:8],
    }
    region = str(region_code or "").strip().upper()
    if re.fullmatch(r"[A-Z]{2}", region):
        body["regionCode"] = region
    if location_bias is not None:
        lat, lng, radius = location_bias
        body["locationBias"] = {
            "circle": {
                "center": {"latitude": float(lat), "longitude": float(lng)},
                "radius": float(max(1000, min(int(radius), 50000))),
            }
        }
    out: list[dict[str, Any]] = []
    page_token: str | None = None
    try:
        async with httpx.AsyncClient(timeout=PLACES_TIMEOUT_SECONDS) as client:
            while len(out) < limit:
                body["maxResultCount"] = min(20, limit - len(out))
                if page_token:
                    body["pageToken"] = page_token
                else:
                    body.pop("pageToken", None)
                resp = await client.post(
                    PLACES_TEXT_SEARCH_URL,
                    headers={
                        "Content-Type": "application/json",
                        "X-Goog-Api-Key": key,
                        "X-Goog-FieldMask": PLACES_FIELD_MASK,
                    },
                    json=body,
                )
                if resp.status_code != 200:
                    logger.warning(
                        "Guard Places search failed status=%s", resp.status_code
                    )
                    if out:
                        # Keep the pages already fetched: partial results are
                        # better than discarding a successful first page.
                        break
                    raise PlacesSearchError(
                        "Places search is temporarily unavailable."
                    )
                try:
                    payload = resp.json() or {}
                except ValueError as exc:
                    raise PlacesSearchError(
                        "Places search returned invalid JSON."
                    ) from exc
                places = payload.get("places") or []
                for place in places:
                    if len(out) >= limit:
                        break
                    parsed = _parse_places_result(place)
                    if parsed:
                        out.append(parsed)
                page_token = str(payload.get("nextPageToken") or "") or None
                if not page_token or not places:
                    break
    except httpx.HTTPError as exc:
        logger.warning("Guard Places search transport failed: %s", type(exc).__name__)
        if not out:
            raise PlacesSearchError("Places search is temporarily unavailable.") from exc
    return out


def _parse_places_result(place: Any) -> dict[str, Any] | None:
    if not isinstance(place, dict):
        return None
    place_id = normalize_place_id(place.get("id"))
    if not place_id:
        return None
    display = place.get("displayName")
    name = (
        str(display.get("text") or "").strip()
        if isinstance(display, dict)
        else str(display or "").strip()
    )
    loc = place.get("location") or {}
    lat = lng = None
    if isinstance(loc, dict):
        try:
            lat = float(loc["latitude"]) if loc.get("latitude") is not None else None
            lng = float(loc["longitude"]) if loc.get("longitude") is not None else None
        except (TypeError, ValueError):
            lat = lng = None
    consumer_alert = place.get("consumerAlert")
    rating = place.get("rating")
    rating_count = place.get("userRatingCount")
    return {
        "place_id": place_id,
        "name": name[:255] or None,
        "address": str(place.get("formattedAddress") or "").strip()[:500] or None,
        "phone": (
            str(
                place.get("nationalPhoneNumber")
                or place.get("internationalPhoneNumber")
                or ""
            ).strip()[:40]
            or None
        ),
        "international_phone": str(
            place.get("internationalPhoneNumber") or ""
        ).strip()[:40] or None,
        "website": str(place.get("websiteUri") or "").strip()[:500] or None,
        "google_maps_uri": str(place.get("googleMapsUri") or "").strip()[:1000] or None,
        "latitude": lat,
        "longitude": lng,
        "business_status": str(place.get("businessStatus") or "").strip()[:40] or None,
        "consumer_alert": (
            consumer_alert if isinstance(consumer_alert, dict) and consumer_alert else None
        ),
        "moved_place_id": normalize_place_id(place.get("movedPlaceId")),
        "rating": float(rating) if isinstance(rating, (int, float)) else None,
        "user_rating_count": (
            int(rating_count) if isinstance(rating_count, (int, float)) else None
        ),
        "primary_type": str(place.get("primaryType") or "").strip()[:120] or None,
        "pure_service_area": bool(place.get("pureServiceAreaBusiness")),
    }


async def _search_free_maps(
    query: str,
    *,
    region_code: str,
    location_bias: tuple[float, float, int] | None,
    max_results: int,
) -> list[dict[str, Any]]:
    """Free Google Maps search fallback. Less detail than Places (no phone/website)."""
    from ..benchmark import mapsearch

    text = str(query or "").strip()[:255]
    if not text:
        return []
    lat = lng = None
    radius_km = 15.0
    if location_bias is not None:
        lat = float(location_bias[0])
        lng = float(location_bias[1])
        radius_km = max(0.5, min(50.0, float(location_bias[2]) / 1000.0))
    # Empty country code means worldwide: mapsearch omits `gl` instead of
    # forcing the default "us".
    country_code = str(region_code or "").strip().upper()[:2]
    try:
        found = await mapsearch.search_places(
            text,
            limit=max(1, min(int(max_results or 20), 20)),
            latitude=lat,
            longitude=lng,
            radius_km=radius_km,
            country_code=country_code,
        )
    except Exception as exc:  # noqa: BLE001 - free endpoint is best effort
        logger.warning("Guard free Maps fallback failed: %s", type(exc).__name__)
        raise PlacesSearchError("Google Maps search is temporarily unavailable.") from exc
    out: list[dict[str, Any]] = []
    for item in found[:20]:
        if not isinstance(item, dict):
            continue
        place_id = normalize_place_id(item.get("place_id"))
        if not place_id:
            continue
        out.append({
            "place_id": place_id,
            "name": _truncate(str(item.get("name") or "") or None, 255),
            "address": _truncate(str(item.get("address") or "") or None, 500),
            "phone": _truncate(str(item.get("phone") or "") or None, 40),
            "website": _truncate(str(item.get("website") or "") or None, 500),
            "google_maps_uri": _place_maps_url(
                place_id,
                str(item.get("maps_url") or item.get("google_maps_uri") or "") or None,
            ),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "rating": item.get("rating"),
            "user_rating_count": item.get("review_count"),
        })
    return out


async def search_brand_places(
    query: str,
    *,
    language: str = "en",
    region_code: str | None = "SA",
    location_bias: tuple[float, float, int] | None = None,
    max_results: int = 20,
) -> list[dict[str, Any]]:
    """Official Places Text Search first; free Maps fallback when unavailable."""
    if places_configured():
        try:
            return await search_places_text(
                query,
                language=language,
                region_code=region_code,
                location_bias=location_bias,
                max_results=max_results,
            )
        except (PlacesNotConfiguredError, PlacesSearchError) as exc:
            if not free_maps_fallback_enabled():
                raise
            logger.warning(
                "Guard Places search failed (%s); using free Maps fallback", exc
            )
    elif not free_maps_fallback_enabled():
        raise PlacesNotConfiguredError("GOOGLE_PLACES_API_KEY is not configured.")
    return await _search_free_maps(
        query,
        region_code=region_code or "",
        location_bias=location_bias,
        max_results=max_results,
    )


# ── Matching and scan ───────────────────────────────────────────────────────


def brand_aliases(
    brand: GuardBrand, keywords: list[GuardBrandKeyword]
) -> list[tuple[str, str]]:
    """Normalized aliases paired with their display keyword."""
    aliases: list[tuple[str, str]] = []
    seen: set[str] = set()
    for keyword in [brand.name, *[kw.keyword for kw in keywords if kw.enabled]]:
        normalized = normalize_name(keyword)
        if normalized and normalized not in seen:
            aliases.append((normalized, keyword))
            seen.add(normalized)
    return aliases


def match_brand_name(
    candidate_name: str | None, aliases: list[tuple[str, str]]
) -> tuple[str | None, float]:
    """Return best matching alias display value and confidence (0-1)."""
    candidate = normalize_name(candidate_name)
    if not candidate:
        return None, 0.0
    candidate_compact = candidate.replace(" ", "")
    candidate_tokens = candidate.split()
    best_alias: str | None = None
    best = 0.0
    for alias_norm, alias_display in aliases:
        alias_compact = alias_norm.replace(" ", "")
        if not alias_compact:
            continue
        if candidate == alias_norm:
            score = 1.0
        elif len(alias_compact) >= 4 and alias_compact in candidate_compact:
            score = 0.93
        elif len(alias_norm.split()) == 1 and len(alias_compact) >= 3 and alias_compact in candidate_tokens:
            score = 0.90
        else:
            alias_tokens = alias_norm.split()
            if len(alias_tokens) >= 2 and all(tok in candidate_tokens for tok in alias_tokens):
                score = 0.90
            elif len(alias_compact) >= 4:
                ratio = difflib.SequenceMatcher(
                    None, alias_compact, candidate_compact
                ).ratio()
                score = 0.70 + max(0.0, ratio - 0.75) * 0.8 if ratio >= FUZZY_MATCH_THRESHOLD else 0.0
            else:
                score = 0.0
        if score > best:
            best = score
            best_alias = alias_display
            if best >= 1.0:
                break
    if best < BRAND_MATCH_THRESHOLD:
        return None, 0.0
    return best_alias, round(min(best, 1.0), 3)


def _location_bias(
    brand: GuardBrand, whitelist: list[GuardWhitelistLocation]
) -> tuple[float, float, int] | None:
    if brand.center_lat is not None and brand.center_lng is not None:
        return (
            float(brand.center_lat),
            float(brand.center_lng),
            max(1000, min(int(brand.radius_meters or 15000), 50000)),
        )
    coords = [
        (float(row.lat), float(row.lng))
        for row in whitelist
        if row.lat is not None and row.lng is not None
    ]
    if not coords:
        return None
    avg_lat = sum(c[0] for c in coords) / len(coords)
    avg_lng = sum(c[1] for c in coords) / len(coords)
    max_dist = max(
        (_haversine_meters(avg_lat, avg_lng, lat, lng) or 0.0) for lat, lng in coords
    )
    if max_dist > 45000:
        # Branches span multiple cities: don't bias one city's circle and miss
        # another. regionCode still bounds the query to the country.
        return None
    radius = int(min(50000, max(5000, max_dist + 15000)))
    return avg_lat, avg_lng, radius


def _normalized_address(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = re.sub(r"[^\w\u0600-\u06FF]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _duplicate_official_match(
    candidate: dict,
    whitelist: list[GuardWhitelistLocation],
    region_code: str,
) -> tuple[GuardWhitelistLocation | None, str | None]:
    """Official branch the unknown place duplicates (phone or address).

    Duplicates split reviews/ranking and need Google's "duplicate of another
    place" remedy instead of an impersonation report, so they must be told
    apart from fakes.
    """
    candidate_phone = normalize_phone(candidate.get("phone"), region_code)
    if candidate_phone:
        for row in whitelist:
            official_phone = normalize_phone(row.official_phone, region_code)
            if official_phone and phones_match(candidate_phone, official_phone):
                return row, "same_official_phone"
    candidate_address = _normalized_address(candidate.get("address"))
    candidate_name = normalize_name(candidate.get("name"))
    # Address alone is not enough: a different business can share a building.
    # Require the same normalized name too, per the duplicate-listing rule.
    if len(candidate_address) >= 12 and candidate_name:
        for row in whitelist:
            official_address = _normalized_address(row.address)
            if not official_address or len(official_address) < 12:
                continue
            if normalize_name(row.official_name) != candidate_name:
                continue
            if (
                candidate_address == official_address
                or candidate_address in official_address
                or official_address in candidate_address
            ):
                return row, "same_official_name_and_address"
    return None, None


def _nearest_branch_distance(
    candidate: dict, whitelist: list[GuardWhitelistLocation]
) -> float | None:
    distances = [
        _haversine_meters(
            candidate.get("latitude"), candidate.get("longitude"), row.lat, row.lng
        )
        for row in whitelist
        if row.lat is not None and row.lng is not None
    ]
    valid = [d for d in distances if d is not None]
    return round(min(valid)) if valid else None


def _compare_candidate_to_whitelist(
    candidate: dict, official: GuardWhitelistLocation, region_code: str
) -> tuple[dict, dict]:
    changes: list[dict[str, Any]] = []
    if candidate.get("name") and official.official_name:
        if normalize_name(candidate.get("name")) != normalize_name(official.official_name):
            changes.append({
                "field": "title",
                "label": "Business name",
                "old": official.official_name,
                "new": candidate.get("name"),
            })
    candidate_phone = normalize_phone(candidate.get("phone"), region_code)
    if candidate_phone and official.official_phone and not phones_match(
        candidate_phone, official.official_phone
    ):
        changes.append({
            "field": "phone_primary",
            "label": "Primary phone",
            "old": official.official_phone,
            "new": candidate.get("phone"),
        })
    candidate_host = website_host(candidate.get("website"))
    official_host = website_host(official.official_website)
    if candidate_host and official_host and not (
        candidate_host == official_host or candidate_host.endswith("." + official_host)
    ):
        changes.append({
            "field": "website",
            "label": "Website",
            "old": official.official_website,
            "new": candidate.get("website"),
        })
    detected = {
        "changes": changes,
        "name": candidate.get("name"),
        "phone": candidate.get("phone"),
        "website": candidate.get("website"),
    }
    expected = {
        "name": official.official_name,
        "phone": official.official_phone,
        "website": official.official_website,
    }
    return detected, expected


def _failure_backoff_seconds(consecutive_failures: int, interval_hours: int) -> int:
    failures = max(1, int(consecutive_failures or 1))
    interval = max(3600, interval_hours * 3600)
    return int(min(interval, 300 * (2 ** min(failures - 1, 7))))


async def _upsert_website_alert(
    db: AsyncSession,
    brand: GuardBrand,
    finding: dict[str, Any],
    *,
    source: str,
    scan_id: str,
    now: datetime,
) -> tuple[GuardAlert, bool, bool]:
    """Keep one active website alert per domain, escalating its type if needed.

    The DB unique index is per (brand, place_id, alert_type), so a domain that
    was first a lookalike and later confirmed as impersonation would otherwise
    create a second alert. Collapsing website types here keeps the alert list
    actionable while preserving the higher-severity classification.

    Returns ``(alert, created, escalated)``. ``escalated`` is True when an
    existing active alert moved to a more serious type or severity, so the
    caller can notify the owner about the upgrade.
    """
    place_id = normalize_place_id(finding.get("place_id"))
    alert_type = str(finding.get("alert_type") or "")
    existing_rows = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.brand_id == brand.id,
                    GuardAlert.place_id == place_id,
                    GuardAlert.alert_type.in_(WEBSITE_ALERT_TYPES),
                    GuardAlert.status.in_(ACTIVE_STATUSES),
                )
            )
        ).scalars().all()
    )
    if not existing_rows:
        alert, created = await _upsert_alert(
            db,
            brand,
            alert_type=alert_type,
            place_id=place_id,
            listing_name=finding.get("listing_name"),
            address=finding.get("address"),
            detected_value=finding.get("detected_value"),
            expected_value=finding.get("expected_value"),
            severity=str(finding.get("severity") or "medium"),
            confidence=finding.get("confidence"),
            source=source,
            source_keyword=finding.get("source_keyword"),
            scan_id=scan_id,
            now=now,
        )
        return alert, created, False

    def _rank(row: GuardAlert) -> int:
        return web_protection.WEBSITE_ALERT_TYPE_RANK.get(row.alert_type, 0)

    row = next((item for item in existing_rows if item.alert_type == alert_type), None)
    if row is None:
        row = max(existing_rows, key=_rank)
    previous_type_rank = _rank(row)
    severity_rank = {"low": 1, "medium": 2, "high": 3}
    previous_severity_rank = severity_rank.get(str(row.severity or "low").lower(), 0)
    new_rank = web_protection.WEBSITE_ALERT_TYPE_RANK.get(alert_type, 0)
    if new_rank > previous_type_rank:
        row.alert_type = alert_type
    row.listing_name = _truncate(finding.get("listing_name"), 255) or row.listing_name
    row.address = _truncate(finding.get("address"), 1000) or row.address
    detected = dict(row.detected_value or {})
    detected.update(finding.get("detected_value") or {})
    row.detected_value = detected
    expected = dict(row.expected_value or {})
    expected.update(finding.get("expected_value") or {})
    row.expected_value = expected
    new_severity = str(finding.get("severity") or row.severity or "medium")[:16]
    if severity_rank.get(new_severity, 0) >= previous_severity_rank:
        row.severity = new_severity
    confidence = finding.get("confidence")
    if confidence is not None:
        row.confidence = max(float(row.confidence or 0), float(confidence))
    row.source = (source or row.source or "scheduled")[:16]
    keyword = finding.get("source_keyword")
    if keyword:
        row.source_keyword = _truncate(str(keyword), MAX_KEYWORD_LENGTH)
    row.last_seen_at = now
    row.updated_at = now
    escalated = new_rank > previous_type_rank or (
        severity_rank.get(str(row.severity or "").lower(), 0) > previous_severity_rank
    )
    db.add(row)
    return row, False, escalated


async def scan_brand(
    db: AsyncSession,
    brand: GuardBrand,
    *,
    source: str = "scheduled",
    now: datetime | None = None,
    search_fn: SearchFn | None = None,
    website_search_fn: web_protection.SearchFn | None = None,
    website_ct_fn: web_protection.CtFn | None = None,
    website_official_ct_fn: web_protection.OfficialCtFn | None = None,
    website_fetch_fn: web_protection.FetchPageFn | None = None,
    website_resolve_fn: web_protection.ResolveFn | None = None,
    website_rdap_fn: Any | None = None,
    website_dns_fn: Any | None = None,
    website_tls_fn: Any | None = None,
    website_web_risk_fn: Any | None = None,
    website_favicon_fn: web_protection.FaviconFn | None = None,
) -> dict[str, Any]:
    """Search brand keywords, classify candidates, upsert alerts, schedule next."""
    places_available = search_fn is not None or search_available()
    # When a unit test injects only the Places search double, do not make live
    # web-search/CT requests. Website tests inject website_search_fn (or one of
    # the other website seams) explicitly.
    website_available = (
        bool(getattr(brand, "website_scan_enabled", True))
        and web_protection.website_scan_enabled()
        and (website_search_fn is not None or search_fn is None)
    )
    stamp = now or _utcnow()
    media_channels: list[Channel] = []
    if media_protection.media_scan_enabled():
        try:
            media_channels = await media_protection.load_media_channels(db, brand)
        except Exception as exc:  # noqa: BLE001 - media never blocks other stages
            logger.warning(
                "Guard media channel lookup failed brand=%s: %s",
                brand.id,
                type(exc).__name__,
            )
            media_channels = []
    media_available = bool(media_channels)
    if not places_available and not website_available and not media_available:
        return {
            "configured": False,
            "brand_id": brand.id,
            "queries": 0,
            "candidates": 0,
            "alerts_created": 0,
            "reason": "No brand protection search provider is configured",
        }
    brand_id = brand.id
    tenant_id = brand.tenant_id
    interval_hours = max(1, min(168, int(brand.scan_interval_hours or 12)))
    try:
        extra_keywords = list(
            (
                await db.execute(
                    select(GuardBrandKeyword)
                    .where(
                        GuardBrandKeyword.brand_id == brand.id,
                        GuardBrandKeyword.enabled.is_(True),
                    )
                    .order_by(GuardBrandKeyword.created_at, GuardBrandKeyword.id)
                )
            ).scalars().all()
        )
        # The brand name is always the first query; aliases add optional extra
        # coverage and duplicate/covered rows are skipped.
        keywords: list[GuardBrandKeyword] = []
        seen_terms: set[str] = set()
        brand_term = GuardBrandKeyword(
            brand_id=brand.id,
            keyword=brand.name,
            normalized_keyword=brand.normalized_name,
            enabled=True,
        )
        for term in [brand_term, *extra_keywords]:
            term_norm = normalize_name(term.keyword) or term.normalized_keyword
            if not term_norm or term_norm in seen_terms:
                continue
            seen_terms.add(term_norm)
            keywords.append(term)
        whitelist = list(
            (
                await db.execute(
                    select(GuardWhitelistLocation).where(
                        GuardWhitelistLocation.brand_id == brand.id,
                        GuardWhitelistLocation.is_active.is_(True),
                    )
                )
            ).scalars().all()
        )
        wl_by_place = {row.place_id: row for row in whitelist}
        aliases = brand_aliases(brand, keywords)
        official_phones = {
            phone
            for row in whitelist
            if (phone := normalize_phone(row.official_phone, brand.region_code))
        }
        official_hosts = {
            host
            for row in whitelist
            if (host := website_host(row.official_website))
        }
        official_hosts.update(
            host for host in (website_host(d) for d in (brand.official_domains or []))
            if host
        )
        approved_hosts = set(_approved_domains(brand))
        # Approved partner sites are allowed for listing checks too: never flag
        # their listings or pages as impostors. Keep the two lists separate for
        # website evidence so alerts show official vs approved domains clearly.
        allowed_hosts = official_hosts | approved_hosts
        official_addresses = [
            str(row.address).strip()
            for row in whitelist
            if row.address and str(row.address).strip()
        ][:20]
        official_names = [row.official_name for row in whitelist if row.official_name][:20]
        # Brand protection is intentionally not area-limited: no location bias
        # circle. Empty region_codes means worldwide; otherwise scan each
        # selected country separately.
        countries: list[str | None] = []
        for raw_code in list(getattr(brand, "region_codes", None) or []):
            code = str(raw_code or "").strip().upper()
            if re.fullmatch(r"[A-Z]{2}", code) and code not in countries:
                countries.append(code)
            if len(countries) >= MAX_SEARCH_COUNTRIES:
                break
        if not countries:
            countries = [None]
        max_keywords = max(
            1, min(20, int(getattr(settings, "GUARD_BRAND_MAX_KEYWORDS", 8) or 8))
        )
        max_queries = max(
            1,
            min(
                200,
                int(getattr(settings, "GUARD_BRAND_MAX_QUERIES_PER_SCAN", 40) or 40),
            ),
        )
        max_results = max(
            1,
            min(
                PLACES_MAX_RESULTS,
                int(getattr(settings, "GUARD_BRAND_MAX_RESULTS", 20) or 20),
            ),
        )
        max_places = max(
            1,
            min(
                500,
                int(getattr(settings, "GUARD_BRAND_MAX_PLACES_PER_SCAN", 100) or 100),
            ),
        )
        search = search_fn or search_brand_places
        scan_id = str(uuid.uuid4())
        checked: set[str] = set()
        new_alerts: list[GuardAlert] = []
        escalated_alerts: list[GuardAlert] = []
        queries = 0
        # Bounded per-candidate verdicts (official/alert/not-brand) so the scan
        # detail page can answer "what was checked and what was fine", not only
        # "what alerted".
        location_log: list[dict[str, Any]] = []
        location_log_truncated = False

        def _log_location(entry: dict[str, Any]) -> None:
            nonlocal location_log_truncated
            if len(location_log) >= web_protection.MAX_CANDIDATE_LOG:
                location_log_truncated = True
                return
            location_log.append(entry)
        place_keywords = keywords[:max_keywords] if places_available else []
        # (query, language) pairs: configured keywords keep their language,
        # Arabic-script terms force Arabic, and one official-phone query is
        # added so listings using only the phone number are found too.
        place_terms: list[tuple[str, str]] = []
        for kw in place_keywords:
            term_language = str(kw.language or "").strip().lower()[:8]
            if not term_language:
                term_language = (
                    "ar" if _ARABIC_SCRIPT.search(str(kw.keyword or "")) else "en"
                )
            place_terms.append((str(kw.keyword), term_language))
        # One official-phone query (not per country): the number is
        # language-neutral and a worldwide search still finds the listing.
        phone_query = (
            sorted(official_phones)[0]
            if places_available and official_phones
            else None
        )
        if phone_query:
            place_terms.append((phone_query, "en"))
        arabic_brand = bool(_ARABIC_SCRIPT.search(str(brand.name or ""))) or any(
            _ARABIC_SCRIPT.search(str(item.keyword or "")) for item in keywords
        )
        for keyword, term_language in place_terms:
            for country in countries:
                if queries >= max_queries or len(checked) >= max_places:
                    break
                if phone_query and keyword == phone_query and country != countries[0]:
                    continue
                language = term_language
                if language == "en" and arabic_brand and country in ARABIC_COUNTRY_CODES:
                    # Arabic-speaking markets: Google ranks Arabic-language
                    # listings differently, so search in Arabic too.
                    language = "ar"
                results = await search(
                    keyword,
                    language=language,
                    region_code=country or "",
                    location_bias=None,
                    max_results=max_results,
                )
                queries += 1
                for candidate in results or []:
                    place_id = normalize_place_id(candidate.get("place_id") or candidate.get("id"))
                    if not place_id or place_id in checked:
                        continue
                    if len(checked) >= max_places:
                        break
                    checked.add(place_id)
                    official = wl_by_place.get(place_id)
                    if official is not None:
                        detected, expected = _compare_candidate_to_whitelist(
                            candidate, official, brand.region_code
                        )
                        detected["search_country"] = country or "worldwide"
                        if not detected["changes"]:
                            _log_location({
                                "kind": "location",
                                "verdict": "official",
                                "reason": "matches_official_branch",
                                "place_id": place_id,
                                "name": candidate.get("name") or official.official_name,
                            })
                            continue
                        alert, created = await _upsert_alert(
                            db,
                            brand,
                            alert_type=ALERT_TYPE_TAMPER,
                            place_id=place_id,
                            channel_id=official.channel_id,
                            listing_name=candidate.get("name") or official.official_name,
                            address=candidate.get("address") or official.address,
                            google_maps_uri=candidate.get("google_maps_uri"),
                            detected_value=detected,
                            expected_value=expected,
                            severity="high",
                            confidence=0.99,
                            source=source,
                            source_keyword=keyword,
                            scan_id=scan_id,
                            now=stamp,
                        )
                        if created:
                            new_alerts.append(alert)
                        _log_location({
                            "kind": "location",
                            "verdict": "alert",
                            "alert_type": ALERT_TYPE_TAMPER,
                            "alert_status": "created" if created else "already_open",
                            "place_id": place_id,
                            "name": candidate.get("name") or official.official_name,
                            "reason": "official_branch_changed",
                            "changes": [
                                str(change.get("field"))
                                for change in detected["changes"][:10]
                                if change.get("field")
                            ],
                        })
                        continue
                    matched_alias, confidence = match_brand_name(
                        candidate.get("name"), aliases
                    )
                    if matched_alias is None:
                        _log_location({
                            "kind": "location",
                            "verdict": "not_brand",
                            "reason": "brand_name_mismatch",
                            "place_id": place_id,
                            "name": candidate.get("name"),
                        })
                        continue
                    phone = normalize_phone(candidate.get("phone"), brand.region_code)
                    host = website_host(candidate.get("website"))
                    phone_official = (
                        any(phones_match(phone, official_phone) for official_phone in official_phones)
                        if phone and official_phones
                        else None
                    )
                    website_official = (
                        host_matches_official(host, allowed_hosts)
                        if host and allowed_hosts
                        else None
                    )
                    reasons: list[str] = ["brand_name_match", "unknown_place_id"]
                    suspicious = False
                    consumer_alert = candidate.get("consumer_alert")
                    if isinstance(consumer_alert, dict) and consumer_alert:
                        # Google's own risk flag on this listing is a strong,
                        # free signal (IDs-only SKU).
                        reasons.append("google_consumer_alert")
                        suspicious = True
                    if candidate.get("moved_place_id"):
                        reasons.append("place_moved")
                    if phone and official_phones and not phone_official:
                        reasons.append("phone_not_official")
                        suspicious = True
                    elif not phone:
                        reasons.append("phone_missing")
                    if host and allowed_hosts and not website_official:
                        reasons.append("website_not_official")
                        suspicious = True
                    elif not host:
                        reasons.append("website_missing")
                    if phone and not official_phones:
                        reasons.append("no_official_phone_to_compare")
                    if host and not allowed_hosts:
                        reasons.append("no_official_website_to_compare")
                    distance = _nearest_branch_distance(candidate, whitelist)
                    duplicate, duplicate_reason = _duplicate_official_match(
                        candidate, whitelist, brand.region_code
                    )
                    if duplicate is not None:
                        reasons = [
                            item for item in reasons if item != "unknown_place_id"
                        ] + ["duplicate_of_official_branch", duplicate_reason]
                        severity = "medium"
                        alert_type = ALERT_TYPE_DUPLICATE
                    else:
                        severity = "high" if suspicious else "medium"
                        alert_type = ALERT_TYPE_FAKE
                    detected = {
                        "name": candidate.get("name"),
                        "phone": candidate.get("phone"),
                        "website": candidate.get("website"),
                        "address": candidate.get("address"),
                        "latitude": candidate.get("latitude"),
                        "longitude": candidate.get("longitude"),
                        "matched_alias": matched_alias,
                        "search_keyword": keyword,
                        "search_country": country or "worldwide",
                        "confidence": confidence,
                        "reasons": reasons[:10],
                        "nearest_official_meters": distance,
                        "duplicate_of_place_id": duplicate.place_id if duplicate else None,
                        "duplicate_of_name": duplicate.official_name if duplicate else None,
                        "business_status": candidate.get("business_status"),
                        "consumer_alert": consumer_alert,
                        "moved_place_id": candidate.get("moved_place_id"),
                        "rating": candidate.get("rating"),
                        "user_rating_count": candidate.get("user_rating_count"),
                        "primary_type": candidate.get("primary_type"),
                        "pure_service_area": candidate.get("pure_service_area"),
                    }
                    expected = {
                        "official_names": official_names,
                        "official_phones": sorted(official_phones)[:20],
                        "official_websites": sorted(allowed_hosts)[:20],
                        "official_place_ids": sorted(wl_by_place)[:20],
                    }
                    alert, created = await _upsert_alert(
                        db,
                        brand,
                        alert_type=alert_type,
                        place_id=place_id,
                        listing_name=candidate.get("name"),
                        address=candidate.get("address"),
                        google_maps_uri=candidate.get("google_maps_uri"),
                        detected_value=detected,
                        expected_value=expected,
                        severity=severity,
                        confidence=confidence,
                        source=source,
                        source_keyword=keyword,
                        scan_id=scan_id,
                        now=stamp,
                    )
                    if created:
                        new_alerts.append(alert)
                    _log_location({
                        "kind": "location",
                        "verdict": "alert",
                        "alert_type": alert_type,
                        "alert_status": "created" if created else "already_open",
                        "place_id": place_id,
                        "name": candidate.get("name"),
                        "reason": "brand_name_match",
                        "severity": severity,
                        "reasons": reasons[:10],
                        "nearest_official_meters": distance,
                        "search_keyword": keyword,
                        "search_country": country or "worldwide",
                    })
        if len(checked) >= max_places or queries >= max_queries:
            _log_location({
                "kind": "location",
                "verdict": "skipped",
                "reason": "scan_limit_reached",
                "checked": len(checked),
                "queries": queries,
            })

        website_queries = 0
        website_candidates = 0
        website_suppressed = 0
        website_review: list[dict[str, Any]] = []
        website_log: list[dict[str, Any]] = []
        website_log_truncated = False
        website_error: str | None = None
        if website_available:
            alias_terms = [
                str(term.keyword)
                for term in keywords[:max_keywords]
                if str(term.keyword or "").strip()
            ]
            prior_scans = int(
                (
                    await db.execute(
                        select(func.count(GuardBrandScan.id)).where(
                            GuardBrandScan.brand_id == brand_id
                        )
                    )
                ).scalar_one()
                or 0
            )
            try:
                web_result = await web_protection.scan_websites(
                    tenant_id=tenant_id,
                    brand_id=brand_id,
                    brand_name=brand.name,
                    aliases=alias_terms,
                    official_hosts=official_hosts,
                    approved_domains=list(approved_hosts),
                    official_phones=official_phones,
                    official_addresses=official_addresses,
                    search_fn=website_search_fn,
                    ct_fn=website_ct_fn,
                    official_ct_fn=website_official_ct_fn,
                    fetch_fn=website_fetch_fn,
                    resolve_fn=website_resolve_fn,
                    rdap_fn=website_rdap_fn,
                    dns_fn=website_dns_fn,
                    tls_fn=website_tls_fn,
                    web_risk_fn=website_web_risk_fn,
                    favicon_fn=website_favicon_fn,
                    scan_ordinal=prior_scans,
                    monitor_since=getattr(brand, "created_at", None),
                    now=stamp,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate website stage
                if not places_available:
                    raise
                logger.warning(
                    "Guard website scan failed brand=%s tenant=%s: %s",
                    brand_id,
                    tenant_id,
                    type(exc).__name__,
                )
                website_error = f"Website scan failed: {type(exc).__name__}"[:1000]
            else:
                website_queries = int(web_result.queries or 0)
                website_candidates = int(web_result.candidates or 0)
                website_suppressed = int(getattr(web_result, "suppressed", 0) or 0)
                website_review = list(
                    getattr(web_result, "review_suppressed", None) or []
                )
                website_log = list(getattr(web_result, "candidate_log", None) or [])
                website_log_truncated = bool(
                    getattr(web_result, "candidate_log_truncated", False)
                )
                website_error = web_result.error
                if (
                    not places_available
                    and website_error
                    and website_error.startswith("Website sources unavailable")
                ):
                    # When website protection was the only scan source and every
                    # discovery source failed, surface it as a failed scan so the
                    # owner sees it and the worker backs off instead of treating
                    # the run as a clean result.
                    raise RuntimeError(website_error)
                if web_result.findings:
                    if web_protection.website_shadow_enabled():
                        # Shadow mode records would-be findings for review/tuning
                        # without creating alerts or sending notifications.
                        shadow_rows = [
                            {
                                "host": (finding.get("detected_value") or {}).get("host"),
                                "domain": (finding.get("detected_value") or {}).get("domain"),
                                "alert_type": finding.get("alert_type"),
                                "reason": "shadow_mode",
                                "score": int(
                                    ((finding.get("detected_value") or {}).get("score"))
                                    or 0
                                ),
                            }
                            for finding in web_result.findings
                        ]
                        website_review.extend(shadow_rows[:100])
                        for entry in website_log:
                            if entry.get("verdict") == "alert":
                                entry["verdict"] = "shadow"
                                entry["reason"] = "shadow_mode"
                        if website_error is None:
                            website_error = (
                                f"Shadow mode: {len(shadow_rows)} website finding(s) "
                                "recorded but not alerted."
                            )
                    else:
                        for finding in web_result.findings:
                            alert, created, escalated = await _upsert_website_alert(
                                db,
                                brand,
                                finding,
                                source=source,
                                scan_id=scan_id,
                                now=stamp,
                            )
                            if created:
                                new_alerts.append(alert)
                            elif escalated:
                                escalated_alerts.append(alert)
                            domain = (finding.get("detected_value") or {}).get(
                                "domain"
                            )
                            for entry in website_log:
                                if (
                                    entry.get("verdict") == "alert"
                                    and entry.get("domain") == domain
                                ):
                                    entry["alert_status"] = (
                                        "created"
                                        if created
                                        else ("escalated" if escalated else "already_open")
                                    )
                                    break
                if website_suppressed:
                    logger.info(
                        "Guard website review pass suppressed=%d brand=%s scan=%s",
                        website_suppressed,
                        brand_id,
                        scan_id,
                    )
                queries += website_queries

        media_checked = 0
        media_baselined = 0
        media_flagged = 0
        media_error: str | None = None
        media_log: list[dict[str, Any]] = []
        media_log_truncated = False
        if media_available:
            try:
                media_result = await media_protection.sync_media_for_brand(
                    db,
                    brand,
                    channels=media_channels,
                    source=source,
                    scan_id=scan_id,
                    now=stamp,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate media stage
                if not places_available and not website_available:
                    raise
                logger.warning(
                    "Guard media scan failed brand=%s tenant=%s: %s",
                    brand_id,
                    tenant_id,
                    type(exc).__name__,
                )
                media_error = f"Media protection failed: {type(exc).__name__}"[:1000]
            else:
                media_checked = int(media_result.get("media_checked") or 0)
                media_baselined = int(media_result.get("media_baselined") or 0)
                media_flagged = int(media_result.get("media_flagged") or 0)
                media_error = media_result.get("media_error")
                media_log = list(media_result.get("log") or [])
                media_log_truncated = bool(media_result.get("log_truncated"))
                for finding in media_result.get("findings") or []:
                    alert, created = await _upsert_alert(
                        db,
                        brand,
                        alert_type=ALERT_TYPE_MEDIA,
                        place_id=str(finding.get("place_id") or ""),
                        channel_id=finding.get("channel_id"),
                        listing_name=finding.get("listing_name"),
                        address=finding.get("address"),
                        google_maps_uri=finding.get("google_maps_uri"),
                        detected_value=finding.get("detected_value"),
                        expected_value=finding.get("expected_value"),
                        severity=str(finding.get("severity") or "medium"),
                        confidence=finding.get("confidence"),
                        source=source,
                        source_keyword=None,
                        scan_id=scan_id,
                        now=stamp,
                    )
                    item = finding.get("item")
                    if item is not None:
                        item.alert_id = alert.id
                        if isinstance(getattr(item, "verdict", None), dict):
                            item.verdict["alert_id"] = alert.id
                        db.add(item)
                    log_entry = finding.get("log_entry")
                    if isinstance(log_entry, dict):
                        log_entry["alert_status"] = (
                            "created" if created else "already_open"
                        )
                    if created:
                        new_alerts.append(alert)

        candidate_log = {
            "locations": location_log,
            "websites": website_log,
            "media": media_log,
            "truncated": {
                "locations": location_log_truncated,
                "websites": website_log_truncated,
                "media": media_log_truncated,
            },
        }
        alert_refs = [
            {
                "id": row.id,
                "type": row.alert_type,
                "place_id": row.place_id,
                "name": row.listing_name,
            }
            for row in new_alerts[:BRAND_SCAN_ALERTS_IN_SUMMARY]
        ]
        brand.last_scan_at = stamp
        brand.next_scan_at = stamp + timedelta(hours=interval_hours)
        brand.last_scan_error = None
        brand.consecutive_failures = 0
        brand.updated_at = stamp
        db.add(brand)
        db.add(
            GuardBrandScan(
                id=scan_id,
                tenant_id=tenant_id,
                brand_id=brand_id,
                source=source,
                status="ok",
                queries=queries,
                candidates=len(checked) + website_candidates + media_checked,
                website_queries=website_queries,
                website_candidates=website_candidates,
                media_checked=media_checked,
                media_baselined=media_baselined,
                media_flagged=media_flagged,
                media_error=media_error,
                alerts_created=len(new_alerts),
                alerts=alert_refs,
                error=None,
                website_error=website_error,
                website_review=website_review[:100],
                candidate_log=candidate_log,
                created_at=stamp,
            )
        )
        batch_alerts = [*new_alerts, *escalated_alerts]
        # Low-risk findings stay on the dashboard; notifications and emails are
        # reserved for medium/high alerts so owners don't get noise.
        notify_alerts = [
            alert
            for alert in batch_alerts
            if str(alert.severity or "").lower() != "low"
        ]
        if notify_alerts:
            await _notify_alerts_batch(db, brand, notify_alerts)
        await db.commit()
        if notify_alerts:
            await dispatch_alert_emails(
                db,
                brand,
                notify_alerts,
                batch_key=f"guard-scan:{scan_id}",
            )
        return {
            "configured": True,
            "brand_id": brand_id,
            "scan_id": scan_id,
            "queries": queries,
            "candidates": len(checked) + website_candidates + media_checked,
            "website_queries": website_queries,
            "website_candidates": website_candidates,
            "website_suppressed": website_suppressed,
            "website_review": website_review[:100],
            "media_checked": media_checked,
            "media_baselined": media_baselined,
            "media_flagged": media_flagged,
            "media_error": media_error,
            "candidate_log": candidate_log,
            "alerts_created": len(new_alerts),
            "alerts_escalated": len(escalated_alerts),
            "alerts": alert_refs,
            "website_error": website_error,
        }
    except Exception as exc:
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        try:
            fresh = await db.get(GuardBrand, brand_id)
            if fresh is not None:
                failures = int(fresh.consecutive_failures or 0) + 1
                fresh.consecutive_failures = failures
                fresh.last_scan_error = str(exc)[:1000]
                fresh.next_scan_at = stamp + timedelta(
                    seconds=_failure_backoff_seconds(failures, interval_hours)
                )
                fresh.updated_at = stamp
                db.add(fresh)
                db.add(
                    GuardBrandScan(
                        id=str(uuid.uuid4()),
                        tenant_id=tenant_id,
                        brand_id=brand_id,
                        source=source,
                        status="failed",
                        queries=0,
                        candidates=0,
                        alerts_created=0,
                        alerts=[],
                        error=str(exc)[:1000],
                        created_at=stamp,
                    )
                )
                await db.commit()
        except Exception as record_error:  # noqa: BLE001
            logger.warning("Guard brand scan failure state failed: %s", record_error)
        raise


async def scan_guard_media_only(
    db: AsyncSession,
    brand: GuardBrand,
    *,
    source: str = "scheduled",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run only the Guard media-protection stage for a Growth tenant.

    Growth has ``guard`` (profile watching + foreign-contact-number photo
    alerts) but not ``brand_protection`` (fake listings, lookalike domains,
    evidence packets). The full ``scan_brand`` path stays Enterprise-only;
    this path never searches for or classifies brand listings/websites.
    """
    stamp = now or _utcnow()
    if not media_protection.media_scan_enabled():
        return {"configured": False, "brand_id": brand.id, "reason": "Media protection is not configured"}
    media_channels = await media_protection.load_media_channels(db, brand)
    if not media_channels:
        return {"configured": False, "brand_id": brand.id, "reason": "No connected Google media location"}

    brand_id = brand.id
    tenant_id = brand.tenant_id
    interval_hours = max(1, min(168, int(brand.scan_interval_hours or 12)))
    scan_id = str(uuid.uuid4())
    try:
        media_result = await media_protection.sync_media_for_brand(
            db,
            brand,
            channels=media_channels,
            source=source,
            scan_id=scan_id,
            now=stamp,
        )
        new_alerts: list[GuardAlert] = []
        for finding in media_result.get("findings") or []:
            alert, created = await _upsert_alert(
                db,
                brand,
                alert_type=ALERT_TYPE_MEDIA,
                place_id=str(finding.get("place_id") or ""),
                channel_id=finding.get("channel_id"),
                listing_name=finding.get("listing_name"),
                address=finding.get("address"),
                google_maps_uri=finding.get("google_maps_uri"),
                detected_value=finding.get("detected_value"),
                expected_value=finding.get("expected_value"),
                severity=str(finding.get("severity") or "medium"),
                confidence=finding.get("confidence"),
                source=source,
                source_keyword=None,
                scan_id=scan_id,
                now=stamp,
            )
            item = finding.get("item")
            if item is not None:
                item.alert_id = alert.id
                if isinstance(getattr(item, "verdict", None), dict):
                    item.verdict["alert_id"] = alert.id
                db.add(item)
            if created:
                new_alerts.append(alert)

        media_checked = int(media_result.get("media_checked") or 0)
        media_baselined = int(media_result.get("media_baselined") or 0)
        media_flagged = int(media_result.get("media_flagged") or 0)
        media_error = media_result.get("media_error")
        candidate_log = {
            "locations": [],
            "websites": [],
            "media": list(media_result.get("log") or []),
            "truncated": {
                "locations": False,
                "websites": False,
                "media": bool(media_result.get("log_truncated")),
            },
        }
        brand.last_scan_at = stamp
        brand.next_scan_at = stamp + timedelta(hours=interval_hours)
        brand.last_scan_error = None
        brand.consecutive_failures = 0
        brand.updated_at = stamp
        db.add(brand)
        db.add(
            GuardBrandScan(
                id=scan_id,
                tenant_id=tenant_id,
                brand_id=brand_id,
                source="guard_media",
                status="ok",
                queries=0,
                candidates=media_checked,
                media_checked=media_checked,
                media_baselined=media_baselined,
                media_flagged=media_flagged,
                media_error=media_error,
                alerts_created=len(new_alerts),
                alerts=[
                    {
                        "id": row.id,
                        "type": row.alert_type,
                        "place_id": row.place_id,
                        "name": row.listing_name,
                    }
                    for row in new_alerts[:BRAND_SCAN_ALERTS_IN_SUMMARY]
                ],
                candidate_log=candidate_log,
                created_at=stamp,
            )
        )
        notify_alerts = [
            alert
            for alert in new_alerts
            if str(alert.severity or "").lower() != "low"
        ]
        if notify_alerts:
            await _notify_alerts_batch(db, brand, notify_alerts)
        await db.commit()
        if notify_alerts:
            await dispatch_alert_emails(
                db,
                brand,
                notify_alerts,
                batch_key=f"guard-scan:{scan_id}",
            )
        return {
            "configured": True,
            "brand_id": brand_id,
            "scan_id": scan_id,
            "media_checked": media_checked,
            "media_baselined": media_baselined,
            "media_flagged": media_flagged,
            "alerts_created": len(new_alerts),
        }
    except Exception as exc:  # noqa: BLE001 - mirror full-scan failure bookkeeping
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        try:
            fresh = await db.get(GuardBrand, brand_id)
            if fresh is not None:
                failures = int(fresh.consecutive_failures or 0) + 1
                fresh.consecutive_failures = failures
                fresh.last_scan_error = str(exc)[:1000]
                fresh.next_scan_at = stamp + timedelta(
                    seconds=_failure_backoff_seconds(failures, interval_hours)
                )
                fresh.updated_at = stamp
                db.add(fresh)
                await db.commit()
        except Exception as record_error:  # noqa: BLE001
            logger.warning("Guard media scan failure state failed: %s", record_error)
        raise

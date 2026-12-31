"""Sayvors Guard service: snapshot, diff, notify, restore-request.

Design for scale and safety:
- the latest snapshot lives in one ``guard_states`` row per channel; only
  field-level differences are appended to ``guard_changes`` (bounded table).
- capture fetches live Google data OUTSIDE the DB row lock, then locks only
  the state row to compare-and-save. A concurrent capture that already saved
  a newer snapshot wins, preventing duplicate change rows and alerts.
- failures are recorded with exponential backoff; a transient read failure
  never looks like "the business field was cleared".
- restore never writes directly from a read endpoint or MCP tool: it creates
  an executable approval request via the existing MCP approval queue, and the
  executor applies the previous values through ``locations.service`` after a
  human approves (or workspace MCP Auto Pilot, when explicitly enabled).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..channels.google_business import (
    GoogleBusinessClient,
    masks_to_sections,
    parse_attribute_values,
    parse_edit_status,
)
from ..channels.google_reviews import GoogleReviewsError, location_attributes
from ..channels.models import Channel
from ..channels.service import decrypt_token
from ..notifications.service import notify
from . import brand_protection
from . import fields as guard_fields
from .models import GuardChange, GuardDailyCount, GuardState

logger = logging.getLogger(__name__)

# Every tracked field except serviceItems (fetched separately) and attributes
# (separate resource). Google rejects an invalid field in readMask, so this is
# the exact documented Location field set we rely on.
GUARD_LOCATION_READ_MASK = (
    "name,languageCode,storeCode,title,phoneNumbers,categories,"
    "storefrontAddress,websiteUri,regularHours,specialHours,moreHours,"
    "serviceArea,labels,openInfo,latlng,profile,serviceItems,metadata"
)
PERFORMANCE_WINDOW_DAYS = 7
MAX_RESTORE_FIELDS = 20
MIN_RETRY_SECONDS = 300
MAX_FAILURE_BACKOFF_SECONDS = 6 * 3600
# Owners get 4 days to accept/reject Google suggested edits before Google may
# publish them, so a pending consumer-visible edit carries that deadline.
CONSUMER_EDIT_DEADLINE_DAYS = 4
# Edit-status sections (channels.google_business.GOOGLE_FIELD_TO_SECTION and
# the stable mask parser) → canonical Guard field keys.
CONSUMER_SECTION_TO_FIELD = {
    "name": "title",
    "phone": "phone_primary",
    "website": "website",
    "description": "description",
    "categories": "primary_category",
    "hours.regular": "regular_hours",
    "hours.special": "special_hours",
    "hours.more": "more_hours",
    "service_area": "service_area",
    "opening_date": "opening_date",
    "address": "address_lines",
    "services": "services",
    "attributes": "attributes",
    "open_status": "open_status",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _channel_meta(channel: Channel) -> dict:
    try:
        data = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def location_id_of(channel: Channel) -> str:
    meta = _channel_meta(channel)
    return str(
        meta.get("location_id")
        or channel.platform_user_id
        or channel.listing_key
        or channel.id
    )


def snapshot_interval_seconds() -> int:
    hours = int(getattr(settings, "GUARD_SNAPSHOT_INTERVAL_HOURS", 12) or 12)
    return max(3600, hours * 3600)


def _failure_retry_seconds(consecutive_failures: int) -> int:
    failures = max(1, int(consecutive_failures or 1))
    delay = MIN_RETRY_SECONDS * (2 ** min(failures - 1, 7))
    return int(min(snapshot_interval_seconds(), MAX_FAILURE_BACKOFF_SECONDS, delay))


def _make_client(channel: Channel) -> GoogleBusinessClient:
    access = decrypt_token(channel.access_token) if channel.access_token else None
    refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access and not refresh:
        raise GoogleReviewsError(
            "Google account is not connected; reconnect Google first.", 401
        )
    client = GoogleBusinessClient(access or "", refresh)
    client.set_known_expiry(channel.token_expires_at)
    return client


async def _fetch_attributes(
    client: GoogleBusinessClient, location_id: str, previous_fields: dict
) -> dict[str, str] | None:
    """Live attribute values; None means unavailable (preserve previous)."""
    attributes: dict[str, str] | None = None
    alpha_ok = False
    try:
        extended = await client.get_extended_attributes(location_id)
        alpha_ok = True
        attributes = parse_attribute_values(extended)
    except Exception as e:
        logger.debug("Guard attributes alpha unavailable for %s: %s", location_id, e)

    # If the alpha endpoint returned nothing, or is disabled, the older
    # locations.getAttributes response still reports the consumer-visible set.
    if not attributes:
        try:
            raw = await client.get_attributes(location_id)
            legacy = location_attributes(raw)
            if legacy:
                attributes = legacy
            elif alpha_ok or isinstance(raw, list):
                attributes = attributes if attributes is not None else {}
        except Exception as e:
            logger.debug("Guard attributes legacy read failed for %s: %s", location_id, e)
    if attributes is None:
        if isinstance(previous_fields, dict) and "attributes" in previous_fields:
            prev = previous_fields["attributes"]
            if isinstance(prev, dict):
                return prev
        return None
    return attributes


async def fetch_live_snapshot(
    client: GoogleBusinessClient,
    location_id: str,
    *,
    previous_fields: dict | None = None,
) -> dict[str, Any]:
    """Fetch and normalise one live Google Business Profile snapshot."""
    previous = previous_fields if isinstance(previous_fields, dict) else {}
    loc = await client.get_location(location_id, read_mask=GUARD_LOCATION_READ_MASK)
    if not isinstance(loc, dict) or not loc:
        raise GoogleReviewsError("Google returned an empty location profile", 502)

    attributes = await _fetch_attributes(client, location_id, previous)
    services: Any = loc.get("serviceItems") if "serviceItems" in loc else None
    if services is None:
        try:
            services = await client.get_service_items(location_id)
        except Exception as e:
            logger.debug("Guard services read failed for %s: %s", location_id, e)
            services = previous.get("services") if "services" in previous else None
    return guard_fields.extract_fields(
        loc, attributes=attributes, services=services
    )


def _consumer_key(field: str, value: Any) -> str:
    """Comparison key for merchant-vs-consumer values (normalisation only).

    Formatting differences (phone punctuation, https/www, case) must not look
    like an unauthorized edit; real value changes still differ.
    """
    if value in (None, "", [], {}):
        return ""
    if field in {"phone_primary", "phone_additional"}:
        digits = "".join(ch for ch in str(value) if ch.isdigit())
        return digits[-9:] if len(digits) >= 9 else digits
    if field == "website":
        try:
            host = (urlsplit(str(value)).hostname or "").lower()
        except ValueError:
            host = str(value).lower()
        return host.removeprefix("www.")
    if isinstance(value, str):
        return " ".join(value.lower().split())
    if isinstance(value, list):
        return guard_fields.canonical(
            sorted(
                " ".join(str(item).lower().split())
                for item in value
                if str(item).strip()
            )
        )
    return guard_fields.canonical(value)


async def fetch_consumer_view(
    client: GoogleBusinessClient,
    location_id: str,
    *,
    merchant_fields: dict | None = None,
) -> dict[str, Any]:
    """Best-effort consumer-facing view and per-field edit lifecycle.

    ``locations.get`` returns the merchant view, which cannot see
    Google-applied edits or suggested edits. ``getGoogleUpdated`` adds the
    consumer-visible location plus ``diffMask``/``pendingMask``, and
    ``getExtended`` (v1alpha, optional) adds the per-field lifecycle stage.
    Every call is best-effort: failures are recorded and never fail capture.
    """
    merchant = merchant_fields if isinstance(merchant_fields, dict) else {}
    consumer_fields: dict[str, Any] = {}
    diff_fields: set[str] = set()
    pending_fields: set[str] = set()
    edit_status: dict[str, str] = {}
    sources: list[str] = []
    errors: list[str] = []

    try:
        data = await client.get_google_updated(
            location_id, GUARD_LOCATION_READ_MASK
        )
        sources.append("google_updated")
        data = data if isinstance(data, dict) else {}
        location = data.get("location")
        if isinstance(location, dict) and location:
            consumer_fields.update(
                guard_fields.extract_fields(
                    location,
                    attributes=None,
                    services=location.get("serviceItems"),
                )
            )
        for section in masks_to_sections(data.get("diffMask")):
            field = CONSUMER_SECTION_TO_FIELD.get(section)
            if field:
                diff_fields.add(field)
        for section in masks_to_sections(data.get("pendingMask")):
            field = CONSUMER_SECTION_TO_FIELD.get(section)
            if field:
                pending_fields.add(field)
    except Exception as exc:  # noqa: BLE001 - consumer view is best effort
        errors.append(f"google_updated:{type(exc).__name__}")
        logger.debug(
            "Guard consumer view unavailable for %s: %s", location_id, exc
        )

    try:
        extended = await client.get_extended_location(location_id)
        sources.append("extended")
        extended = extended if isinstance(extended, dict) else {}
        for section, entry in parse_edit_status(extended).items():
            stage = str((entry or {}).get("stage") or "")
            field = CONSUMER_SECTION_TO_FIELD.get(section)
            if not field or not stage:
                continue
            edit_status[field] = stage
            if stage in {"pending", "draft"}:
                pending_fields.add(field)
            elif stage == "google_updated":
                diff_fields.add(field)
        consumer = extended.get("locationSeenByConsumers")
        if isinstance(consumer, dict) and consumer:
            consumer_fields.update(
                guard_fields.extract_fields(
                    consumer,
                    attributes=None,
                    services=consumer.get("serviceItems"),
                )
            )
    except Exception as exc:  # noqa: BLE001 - v1alpha may not be enabled
        errors.append(f"extended:{type(exc).__name__}")
        logger.debug(
            "Guard extended edit status unavailable for %s: %s", location_id, exc
        )

    deviations: list[dict[str, Any]] = []
    for field, label in guard_fields.FIELD_SPECS:
        if field not in merchant or field not in consumer_fields:
            continue
        merchant_key = _consumer_key(field, merchant[field])
        consumer_key = _consumer_key(field, consumer_fields[field])
        if not merchant_key or not consumer_key or merchant_key == consumer_key:
            continue
        deviations.append({
            "field": field,
            "label": label,
            "merchant": merchant[field],
            "consumer": consumer_fields[field],
            "origin": "consumer_view",
        })
    seen = {str(item.get("field")) for item in deviations}
    for field in sorted(pending_fields | diff_fields):
        if field in seen or field not in merchant:
            continue
        deviations.append({
            "field": field,
            "label": guard_fields.FIELD_LABELS.get(field, field),
            "merchant": merchant[field],
            "consumer": consumer_fields.get(field),
            # Google's own mask is the evidence here, not a value comparison:
            # the field is pending review or already differs on Maps.
            "origin": "pending_edit" if field in pending_fields else "diff_mask",
        })

    pending_sorted = sorted(pending_fields)
    return {
        "available": bool(sources),
        "sources": sources,
        "diff_fields": sorted(diff_fields),
        "pending_fields": pending_sorted,
        "edit_status": edit_status,
        "deviations": deviations[:20],
        "deadline_at": (
            (_utcnow() + timedelta(days=CONSUMER_EDIT_DEADLINE_DAYS)).isoformat()
            if pending_sorted
            else None
        ),
        "error": "; ".join(errors) or None,
    }


async def fetch_review_health(
    db: AsyncSession, channel: Channel
) -> dict[str, Any]:
    """Aggregate review snapshot for anomaly detection (bounded SQL only).

    Uses the synced ``review_insights`` rows: aggregate rating/count plus how
    many 1-2 star reviews were first stored in the last 24 hours (review
    bombing / extortion is typically several low stars in a burst).
    """
    from ..analytics.models import ReviewInsight

    now = _utcnow()
    since = now - timedelta(hours=24)
    base = (
        ReviewInsight.channel_id == channel.id,
        ReviewInsight.skipped.is_(False),
    )
    total, average = (
        await db.execute(
            select(func.count(ReviewInsight.id), func.avg(ReviewInsight.rating)).where(
                *base
            )
        )
    ).one()
    low_star = (
        await db.execute(
            select(func.count(ReviewInsight.id)).where(
                *base,
                ReviewInsight.rating <= 2,
                ReviewInsight.created_at >= since,
            )
        )
    ).scalar_one()
    return {
        "captured_at": now.isoformat(),
        "rating": round(float(average), 2) if average is not None else None,
        "count": int(total or 0),
        "low_star_24h": int(low_star or 0),
    }


async def fetch_performance_summary(
    client: GoogleBusinessClient, location_id: str
) -> dict[str, Any] | None:
    """Best-effort performance-metrics window summary (never fails capture)."""
    end = _utcnow().date() - timedelta(days=1)  # Google reports yesterday latest
    start = end - timedelta(days=PERFORMANCE_WINDOW_DAYS - 1)
    start_dt = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    end_dt = datetime(end.year, end.month, end.day, tzinfo=timezone.utc)
    try:
        series = await client.fetch_performance_timeseries(
            location_id, start_dt, end_dt
        )
    except Exception as e:
        logger.debug("Guard performance read failed for %s: %s", location_id, e)
        return None
    if not isinstance(series, dict):
        return None

    def _total(*metrics: str) -> int:
        total = 0
        for metric in metrics:
            for _day, value in series.get(metric, []) or []:
                try:
                    total += int(value or 0)
                except (TypeError, ValueError):
                    continue
        return total

    return {
        "available": True,
        "fetched_at": _utcnow().isoformat(),
        "window_days": PERFORMANCE_WINDOW_DAYS,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "totals": {
            "impressions_maps": _total(
                "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
                "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
            ),
            "impressions_search": _total(
                "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
                "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
            ),
            "website_clicks": _total("WEBSITE_CLICKS"),
            "calls": _total("CALL_CLICKS"),
            "directions": _total("BUSINESS_DIRECTION_REQUESTS"),
        },
    }


async def _ensure_state(db: AsyncSession, channel: Channel) -> GuardState:
    """Create the state row (idempotent) before external work; commits."""
    state = (
        await db.execute(
            select(GuardState).where(GuardState.channel_id == channel.id)
        )
    ).scalar_one_or_none()
    if state is None:
        state = GuardState(
            id=str(uuid.uuid4()),
            tenant_id=channel.user_id,
            channel_id=channel.id,
            location_id=location_id_of(channel),
            monitor_enabled=True,
            fields={},
            next_check_at=_utcnow(),
        )
        db.add(state)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            state = (
                await db.execute(
                    select(GuardState).where(GuardState.channel_id == channel.id)
                )
            ).scalar_one()
    else:
        # Clear any read transaction before external HTTP calls.
        await db.commit()
    return state


async def _record_failure(
    db: AsyncSession, channel: Channel, error: Exception
) -> None:
    failures = 1
    try:
        state = (
            await db.execute(
                select(GuardState).where(GuardState.channel_id == channel.id)
            )
        ).scalar_one_or_none()
        if state is None:
            state = GuardState(
                id=str(uuid.uuid4()),
                tenant_id=channel.user_id,
                channel_id=channel.id,
                location_id=location_id_of(channel),
                monitor_enabled=True,
                fields={},
                next_check_at=_utcnow(),
            )
            db.add(state)
        failures = int(state.consecutive_failures or 0) + 1
        state.consecutive_failures = failures
        state.last_error = str(error)[:1000]
        state.next_check_at = _utcnow() + timedelta(
            seconds=_failure_retry_seconds(failures)
        )
        await db.commit()
    except Exception as record_error:
        logger.warning(
            "Guard failure state could not be saved channel=%s: %s",
            channel.id,
            record_error,
        )
        try:
            await db.rollback()
        except Exception as rollback_error:
            logger.debug("Guard failure rollback failed: %s", rollback_error)


async def _notify_changes(
    db: AsyncSession,
    channel: Channel,
    state: GuardState,
    change_rows: list[GuardChange],
) -> None:
    if not change_rows:
        return
    shown = [
        f"{row.label}: {guard_fields.value_preview(row.old_value, limit=60)} → "
        f"{guard_fields.value_preview(row.new_value, limit=60)}"
        for row in change_rows[:4]
    ]
    more = (
        f" (+{len(change_rows) - 4} more fields)"
        if len(change_rows) > 4
        else ""
    )
    body = "; ".join(shown) + more
    title = (
        f"Google profile changed: {len(change_rows)} field"
        f"{'s' if len(change_rows) != 1 else ''}"
    )
    await notify(
        db,
        channel.user_id,
        "guard_change",
        title,
        body,
        data={
            "channel_id": channel.id,
            "location_id": state.location_id,
            "change_ids": [row.id for row in change_rows[:50]],
            "fields": [row.field for row in change_rows[:50]],
            "change_count": len(change_rows),
        },
        href=f"/dashboard/guard?channel={channel.id}",
    )


async def capture_channel(
    db: AsyncSession,
    channel: Channel,
    *,
    source: str = "scheduled",
    client: GoogleBusinessClient | None = None,
) -> dict[str, Any]:
    """Capture one channel's live GBP snapshot, diff, record changes, notify.

    Returns a summary dict. Raises on Google/credential failures after
    recording backoff state so callers (worker/API) can surface/log it.
    """
    if channel.platform != "google_reviews":
        raise ValueError("Guard only monitors Google Business Profile channels.")
    await _ensure_state(db, channel)
    previous_state = (
        await db.execute(
            select(GuardState).where(GuardState.channel_id == channel.id)
        )
    ).scalar_one()
    previous_fields = (
        dict(previous_state.fields)
        if isinstance(previous_state.fields, dict)
        else {}
    )
    started_at = _utcnow()
    location_id = location_id_of(channel)
    created_client = client is None
    try:
        if client is None:
            client = _make_client(channel)
        new_fields = await fetch_live_snapshot(
            client, location_id, previous_fields=previous_fields
        )
        consumer_view = await fetch_consumer_view(
            client, location_id, merchant_fields=new_fields
        )
        review_health = await fetch_review_health(db, channel)
        performance = await fetch_performance_summary(client, location_id)
    except Exception as exc:
        await _record_failure(db, channel, exc)
        raise
    finally:
        if created_client and client is not None:
            try:
                await client.close()
            except Exception as close_error:
                logger.debug("Guard client close failed channel=%s: %s", channel.id, close_error)

    try:
        state = (
            await db.execute(
                select(GuardState)
                .where(GuardState.channel_id == channel.id)
                .with_for_update()
            )
        ).scalar_one()
        # Another capture finished while this one was fetching Google: keep
        # the newer snapshot, never write duplicate change rows/alerts.
        last_checked = _as_aware(state.last_checked_at)
        # Strictly after: on coarse clocks (e.g. Windows ~15ms resolution) a
        # sequential capture can share the same tick as started_at and must
        # not be mistaken for a newer concurrent capture.
        if last_checked is not None and last_checked > started_at:
            await db.commit()
            return {
                "channel_id": channel.id,
                "location_id": state.location_id,
                "changed": 0,
                "fields": [],
                "baseline": False,
                "concurrent": True,
                "last_checked_at": state.last_checked_at,
            }
        current_fields = (
            dict(state.fields) if isinstance(state.fields, dict) else {}
        )
        changes = (
            guard_fields.diff_fields(current_fields, new_fields)
            if current_fields
            else []
        )
        baseline = not bool(current_fields)
        now = _utcnow()
        change_rows: list[GuardChange] = []
        for item in changes[:50]:
            row = GuardChange(
                id=str(uuid.uuid4()),
                tenant_id=channel.user_id,
                channel_id=channel.id,
                location_id=location_id,
                field=item["field"],
                label=item["label"],
                old_value=item["old_value"],
                new_value=item["new_value"],
                source=(source or "scheduled")[:16],
                detected_at=now,
            )
            db.add(row)
            change_rows.append(row)
        new_alerts = await brand_protection.record_tamper_alerts(
            db,
            channel,
            previous_fields=current_fields,
            new_fields=new_fields,
            change_rows=change_rows,
            consumer_view=consumer_view,
            source=source,
            now=now,
        )
        review_alerts = await brand_protection.record_review_anomaly(
            db,
            channel,
            previous=(
                dict(state.review_health)
                if isinstance(state.review_health, dict)
                else {}
            ),
            current=review_health,
            now=now,
        )
        new_alerts = [*new_alerts, *review_alerts]
        state.location_id = location_id
        state.fields = new_fields
        state.review_health = review_health
        if performance is not None:
            state.performance = performance
        state.last_checked_at = now
        state.next_check_at = now + timedelta(seconds=snapshot_interval_seconds())
        state.last_error = None
        state.consecutive_failures = 0
        if change_rows:
            state.last_changed_at = now
            await record_daily_change_counts(
                db,
                channel.user_id,
                channel.id,
                now.date(),
                len(change_rows),
            )
            await _notify_changes(db, channel, state, change_rows)
        await db.commit()
        if new_alerts:
            await brand_protection.dispatch_alert_emails_for_tenant(
                db, channel.user_id, new_alerts
            )
        return {
            "channel_id": channel.id,
            "location_id": location_id,
            "changed": len(change_rows),
            "fields": [row.field for row in change_rows],
            "labels": [row.label for row in change_rows],
            "change_ids": [row.id for row in change_rows],
            "alert_ids": [row.id for row in new_alerts],
            "baseline": baseline,
            "concurrent": False,
            "last_checked_at": state.last_checked_at,
            "performance": state.performance,
            "consumer_view_available": bool(consumer_view.get("available")),
            "pending_fields": list(consumer_view.get("pending_fields") or []),
            "diff_fields": list(consumer_view.get("diff_fields") or []),
        }
    except Exception:
        await db.rollback()
        raise


async def resolve_owned_channel(
    db: AsyncSession, tenant_id: str, channel_ref: str
) -> Channel | None:
    """Resolve by channel id, listing key or Google location id (tenant-scoped)."""
    ident = str(channel_ref or "").strip()
    if not ident:
        return None
    rows = (
        await db.execute(
            select(Channel)
            .where(
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
            )
            .order_by(Channel.created_at)
        )
    ).scalars().all()
    for row in rows:
        if row.id == ident:
            return row
    for row in rows:
        if row.listing_key == ident or location_id_of(row) == ident:
            return row
    return None


async def location_summary(
    db: AsyncSession, tenant_id: str, channel: Channel
) -> dict[str, Any]:
    state = (
        await db.execute(
            select(GuardState).where(
                GuardState.tenant_id == tenant_id,
                GuardState.channel_id == channel.id,
            )
        )
    ).scalar_one_or_none()
    total_changes = open_changes = 0
    if state is not None:
        counts = (
            await db.execute(
                select(
                    func.count(GuardChange.id),
                    func.count(GuardChange.id).filter(
                        GuardChange.acknowledged_at.is_(None),
                        GuardChange.restored_at.is_(None),
                    ),
                ).where(
                    GuardChange.tenant_id == tenant_id,
                    GuardChange.channel_id == channel.id,
                )
            )
        ).one()
        total_changes, open_changes = int(counts[0] or 0), int(counts[1] or 0)
    return {
        "channel_id": channel.id,
        "location_id": location_id_of(channel),
        "name": channel.display_name or channel.listing_key or channel.id,
        "status": channel.status,
        "monitor_enabled": bool(state.monitor_enabled) if state else True,
        "last_checked_at": state.last_checked_at if state else None,
        "next_check_at": state.next_check_at if state else None,
        "last_changed_at": state.last_changed_at if state else None,
        "last_error": state.last_error if state else None,
        "consecutive_failures": (
            int(state.consecutive_failures or 0) if state else 0
        ),
        "change_count": total_changes,
        "open_changes": open_changes,
        "performance": state.performance if state else None,
        "has_snapshot": bool(state and state.fields),
        "fields": (
            dict(state.fields)
            if state is not None and isinstance(state.fields, dict)
            else None
        ),
    }


async def list_locations(
    db: AsyncSession,
    tenant_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """All native Google channels for this tenant with Guard state summary."""
    limit = max(1, min(int(limit or 100), 200))
    offset = max(0, int(offset or 0))
    base = select(Channel).where(
        Channel.user_id == tenant_id,
        Channel.platform == "google_reviews",
        Channel.status.in_(("active", "expired")),
    )
    total = int(
        (
            await db.execute(
                select(func.count()).select_from(base.subquery())
            )
        ).scalar_one()
        or 0
    )
    channels = (
        await db.execute(
            base.order_by(Channel.display_name, Channel.id).limit(limit).offset(offset)
        )
    ).scalars().all()
    ids = [channel.id for channel in channels]
    states: dict[str, GuardState] = {}
    change_counts: dict[str, tuple[int, int]] = {}
    if ids:
        state_rows = (
            await db.execute(select(GuardState).where(GuardState.channel_id.in_(ids)))
        ).scalars().all()
        states = {row.channel_id: row for row in state_rows}
        counts = (
            await db.execute(
                select(
                    GuardChange.channel_id,
                    func.count(GuardChange.id),
                    func.count(GuardChange.id).filter(
                        GuardChange.acknowledged_at.is_(None),
                        GuardChange.restored_at.is_(None),
                    ),
                )
                .where(GuardChange.channel_id.in_(ids))
                .group_by(GuardChange.channel_id)
            )
        ).all()
        change_counts = {
            cid: (int(total_count or 0), int(open_count or 0))
            for cid, total_count, open_count in counts
        }
    items: list[dict[str, Any]] = []
    for channel in channels:
        state = states.get(channel.id)
        total_changes, open_changes = change_counts.get(channel.id, (0, 0))
        items.append({
            "channel_id": channel.id,
            "location_id": location_id_of(channel),
            "name": channel.display_name or channel.listing_key or channel.id,
            "status": channel.status,
            "monitor_enabled": bool(state.monitor_enabled) if state else True,
            "last_checked_at": state.last_checked_at if state else None,
            "next_check_at": state.next_check_at if state else None,
            "last_changed_at": state.last_changed_at if state else None,
            "last_error": state.last_error if state else None,
            "consecutive_failures": int(state.consecutive_failures or 0) if state else 0,
            "change_count": total_changes,
            "open_changes": open_changes,
            "performance": state.performance if state else None,
            "has_snapshot": bool(state and state.fields),
        })
    return items, total


async def list_changes(
    db: AsyncSession,
    tenant_id: str,
    *,
    channel_id: str | None = None,
    channel_ids: list[str] | None = None,
    location_id: str | None = None,
    field: str | None = None,
    days: int = 30,
    include_acknowledged: bool = True,
    include_restored: bool = True,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[GuardChange], int]:
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    days = max(1, min(int(days or 30), 365))
    since = _utcnow() - timedelta(days=days)
    where = [GuardChange.tenant_id == tenant_id, GuardChange.detected_at >= since]
    if channel_id:
        where.append(GuardChange.channel_id == str(channel_id))
    if channel_ids is not None:
        cleaned_ids = [str(cid) for cid in channel_ids if cid]
        if not cleaned_ids:
            return [], 0
        where.append(GuardChange.channel_id.in_(cleaned_ids))
    if location_id:
        channel = await resolve_owned_channel(db, tenant_id, str(location_id))
        if channel is not None:
            where.append(GuardChange.channel_id == channel.id)
        else:
            where.append(GuardChange.location_id == str(location_id))
    if field:
        where.append(GuardChange.field == str(field)[:64])
    if not include_acknowledged:
        where.append(GuardChange.acknowledged_at.is_(None))
    if not include_restored:
        where.append(GuardChange.restored_at.is_(None))
    total = int(
        (
            await db.execute(
                select(func.count()).select_from(GuardChange).where(*where)
            )
        ).scalar_one()
        or 0
    )
    rows = (
        await db.execute(
            select(GuardChange)
            .where(*where)
            .order_by(GuardChange.detected_at.desc(), GuardChange.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return list(rows), total


def _as_date(value) -> date:
    from datetime import date as _date

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    return _date.fromisoformat(str(value)[:10])


async def record_daily_change_counts(
    db: AsyncSession,
    tenant_id: str,
    channel_id: str,
    day: date,
    delta: int,
) -> None:
    """Atomically increment persisted daily Guard change counters.

    Updates both the per-channel scope and the all-locations scope (""). The
    counters are read directly by the daily chart; ``guard_changes`` stays the
    source of truth and the migration backfills any pre-existing rows.
    """
    delta = int(delta or 0)
    if delta <= 0:
        return
    now = _utcnow()
    dialect = db.bind.dialect.name if db.bind is not None else "postgresql"
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert

    for scope in ("", str(channel_id)):
        values = {
            "id": str(uuid.uuid4()),
            "tenant_id": tenant_id,
            "scope_channel_id": scope,
            "day": day,
            "change_count": delta,
            "computed_at": now,
        }
        stmt = dialect_insert(GuardDailyCount).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["tenant_id", "scope_channel_id", "day"],
            set_={
                "change_count": GuardDailyCount.change_count + stmt.excluded.change_count,
                "computed_at": now,
            },
        )
        await db.execute(stmt)


async def daily_change_counts(
    db: AsyncSession,
    tenant_id: str,
    *,
    channel_id: str | None = None,
    days: int = 30,
) -> dict[str, Any]:
    """Zero-filled daily counts read from persisted Guard daily rollups."""
    days = max(1, min(int(days or 30), 90))
    today = _utcnow().date()
    start_date = today - timedelta(days=days - 1)
    scope = str(channel_id).strip()[:36] if channel_id else ""
    rows = (
        await db.execute(
            select(GuardDailyCount.day, GuardDailyCount.change_count).where(
                GuardDailyCount.tenant_id == tenant_id,
                GuardDailyCount.scope_channel_id == scope,
                GuardDailyCount.day >= start_date,
                GuardDailyCount.day <= today,
            )
        )
    ).all()
    counts = {_as_date(day): int(count or 0) for day, count in rows}
    items: list[dict[str, Any]] = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        items.append({"date": day.isoformat(), "count": counts.get(day, 0)})
    return {
        "items": items,
        "total": sum(item["count"] for item in items),
        "days": days,
        "channel_id": channel_id,
        "as_of": _utcnow().isoformat(),
    }


async def performance_history(
    db: AsyncSession,
    tenant_id: str,
    *,
    channel_id: str | None = None,
    days: int = 30,
) -> dict[str, Any]:
    """Zero-filled daily Google performance trend from persisted metrics.

    Reads ``location_daily_metrics`` (written by the performance-sync worker)
    for one location or all locations in the tenant. Google reports yesterday
    last, so the current day is expected to be zero.
    """
    from ..analytics.models import LocationDailyMetric
    from ..analytics.scoping import disconnected_channel_ids

    days = max(1, min(int(days or 30), 90))
    today = _utcnow().date()
    start_date = today - timedelta(days=days - 1)
    where = [
        LocationDailyMetric.user_id == tenant_id,
        LocationDailyMetric.channel_id.notin_(disconnected_channel_ids(tenant_id)),
        LocationDailyMetric.date >= start_date,
        LocationDailyMetric.date <= today,
    ]
    scope = str(channel_id).strip()[:36] if channel_id else ""
    if scope:
        where.append(LocationDailyMetric.channel_id == scope)
    rows = (
        await db.execute(
            select(LocationDailyMetric).where(*where).order_by(LocationDailyMetric.date)
        )
    ).scalars().all()

    def _empty() -> dict[str, int]:
        return {
            "impressions_maps": 0,
            "impressions_search": 0,
            "calls": 0,
            "website_clicks": 0,
            "directions": 0,
        }

    by_day: dict[date, dict[str, int]] = {}
    for row in rows:
        day = _as_date(row.date)
        bucket = by_day.setdefault(day, _empty())
        bucket["impressions_maps"] += int(row.impressions_maps_desktop or 0) + int(
            row.impressions_maps_mobile or 0
        )
        extra = row.extra if isinstance(row.extra, dict) else {}
        try:
            bucket["impressions_search"] += int(extra.get("impressions_search") or 0)
        except (TypeError, ValueError):
            pass
        bucket["calls"] += int(row.call_clicks or 0)
        bucket["website_clicks"] += int(row.website_clicks or 0)
        bucket["directions"] += int(row.direction_requests or 0)

    totals = _empty()
    items: list[dict[str, Any]] = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        values = by_day.get(day) or _empty()
        for key in totals:
            totals[key] += values[key]
        items.append({"date": day.isoformat(), **values})
    return {
        "items": items,
        "days": days,
        "channel_id": channel_id,
        "start_date": start_date.isoformat(),
        "end_date": today.isoformat(),
        "totals": totals,
        "has_data": bool(by_day),
        "source": "location_daily_metrics",
        "as_of": _utcnow().isoformat(),
    }


def serialize_change(row: GuardChange) -> dict[str, Any]:
    return {
        "id": row.id,
        "channel_id": row.channel_id,
        "location_id": row.location_id,
        "field": row.field,
        "label": row.label,
        "old_value": row.old_value,
        "new_value": row.new_value,
        "source": row.source,
        "detected_at": row.detected_at,
        "acknowledged_at": row.acknowledged_at,
        "acknowledged_by": row.acknowledged_by,
        "restored_at": row.restored_at,
        "restored_by": row.restored_by,
        "restore_request_id": row.restore_request_id,
        "restorable": bool(
            row.restored_at is None
            and guard_fields.change_restorable(row.field, row.old_value)
        ),
    }


async def guard_mode_status(
    db: AsyncSession, tenant_id: str
) -> dict[str, Any]:
    """Derived workspace Guard mode from per-location monitor states.

    A location without a GuardState row defaults to enabled (matching the
    per-location summary); turning Guard mode off pauses every location,
    turning it on resumes every location.
    """
    from ..channels.models import Channel

    channels = list(
        (
            await db.execute(
                select(Channel).where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status.in_(("active", "expired")),
                )
            )
        ).scalars().all()
    )
    channel_ids = [channel.id for channel in channels]
    states: dict[str, GuardState] = {}
    if channel_ids:
        rows = (
            await db.execute(
                select(GuardState).where(GuardState.channel_id.in_(channel_ids))
            )
        ).scalars().all()
        states = {state.channel_id: state for state in rows}
    monitored = 0
    for channel in channels:
        state = states.get(channel.id)
        if state is None or bool(state.monitor_enabled):
            monitored += 1
    total = len(channels)
    return {
        "enabled": monitored > 0 if total else False,
        "monitored_locations": monitored,
        "total_locations": total,
        "all_locations_enabled": bool(total) and monitored == total,
    }


async def set_guard_mode(
    db: AsyncSession, tenant_id: str, enabled: bool
) -> dict[str, Any]:
    """Turn workspace Guard mode on/off by updating every location state."""
    from ..channels.models import Channel

    channels = list(
        (
            await db.execute(
                select(Channel).where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                )
            )
        ).scalars().all()
    )
    if not channels:
        return await guard_mode_status(db, tenant_id)
    for channel in channels:
        await _ensure_state(db, channel)
    channel_ids = [channel.id for channel in channels]
    states = list(
        (
            await db.execute(
                select(GuardState)
                .where(GuardState.channel_id.in_(channel_ids))
                .with_for_update()
            )
        ).scalars().all()
    )
    now = _utcnow()
    for state in states:
        state.monitor_enabled = bool(enabled)
        if enabled:
            state.next_check_at = now
        db.add(state)
    await db.commit()
    return await guard_mode_status(db, tenant_id)


async def set_monitoring(
    db: AsyncSession, tenant_id: str, channel_ref: str, enabled: bool
) -> GuardState | None:
    channel = await resolve_owned_channel(db, tenant_id, channel_ref)
    if channel is None:
        return None
    state = await _ensure_state(db, channel)
    state = (
        await db.execute(
            select(GuardState)
            .where(GuardState.channel_id == channel.id)
            .with_for_update()
        )
    ).scalar_one()
    state.monitor_enabled = bool(enabled)
    if enabled:
        state.next_check_at = _utcnow()
    await db.commit()
    await db.refresh(state)
    return state


async def acknowledge_changes(
    db: AsyncSession, tenant_id: str, change_ids: list[str], user_id: str | None
) -> int:
    ids = list(dict.fromkeys(str(cid).strip() for cid in change_ids if str(cid).strip()))
    if not ids or len(ids) > 100:
        raise ValueError("Provide between 1 and 100 change ids.")
    rows = (
        await db.execute(
            select(GuardChange).where(
                GuardChange.tenant_id == tenant_id, GuardChange.id.in_(ids)
            )
        )
    ).scalars().all()
    now = _utcnow()
    count = 0
    for row in rows:
        if row.acknowledged_at is None:
            row.acknowledged_at = now
            row.acknowledged_by = user_id
            db.add(row)
            count += 1
    await db.commit()
    return count


async def create_restore_request(
    db: AsyncSession,
    *,
    tenant_id: str,
    change_ids: list[str],
    actor_kind: str = "web",
    actor_id: str | None = None,
    actor_client_id: str | None = None,
    idempotency_key: str | None = None,
):
    """Create one approval-gated restore request for selected changes.

    Refuses cross-tenant/cross-channel selections, non-restorable fields, and
    conflicting values for the same field. Returns ``(approval_row, created)``.
    """
    from ..mcp_server import approvals

    ids = list(
        dict.fromkeys(str(cid).strip() for cid in (change_ids or []) if str(cid).strip())
    )
    if not ids or len(ids) > MAX_RESTORE_FIELDS:
        raise ValueError(
            f"Select between 1 and {MAX_RESTORE_FIELDS} restored fields."
        )
    rows = (
        await db.execute(
            select(GuardChange).where(
                GuardChange.tenant_id == tenant_id,
                GuardChange.id.in_(ids),
            )
        )
    ).scalars().all()
    by_id = {row.id: row for row in rows}
    missing = [cid for cid in ids if cid not in by_id]
    if missing:
        raise ValueError("Some selected changes were not found in this workspace.")
    changes = [by_id[cid] for cid in ids]
    channel_ids = {row.channel_id for row in changes}
    if len(channel_ids) != 1:
        raise ValueError("Restore one location at a time.")
    field_values: dict[str, Any] = {}
    for row in changes:
        if row.restored_at is not None:
            raise ValueError(f"'{row.label}' was already restored.")
        if not guard_fields.change_restorable(row.field, row.old_value):
            raise ValueError(
                f"'{row.label}' cannot be restored automatically "
                "(Google-only field or empty previous value)."
            )
        if row.field in field_values:
            raise ValueError(
                f"Select only one change for '{row.label}' — "
                "the restore target would be ambiguous."
            )
        field_values[row.field] = row.old_value
    channel = await db.get(Channel, next(iter(channel_ids)))
    if channel is None or channel.user_id != tenant_id:
        raise ValueError("Location not found in this workspace.")
    if channel.status != "active":
        raise ValueError("Google connection is not active; reconnect Google first.")
    if not channel.access_token and not channel.refresh_token:
        raise ValueError("Google account is not connected; reconnect Google first.")

    address_fields = {
        key: value
        for key, value in field_values.items()
        if key in guard_fields.ADDRESS_FIELDS
    }
    if address_fields:
        state = (
            await db.execute(
                select(GuardState).where(GuardState.channel_id == channel.id)
            )
        ).scalar_one_or_none()
        snapshot = (
            dict(state.fields)
            if state is not None and isinstance(state.fields, dict)
            else {}
        )
        if guard_fields.build_storefront_address(address_fields, snapshot) is None:
            raise ValueError(
                "Address restore needs street, city and country values in the "
                "Guard snapshot; reconnect Google and run a fresh check first."
            )

    sections = [
        {
            "title": row.label,
            "text": (
                f"Current: {guard_fields.value_preview(row.new_value)} → "
                f"Restore: {guard_fields.value_preview(row.old_value)}"
            ),
        }
        for row in sorted(changes, key=lambda r: r.field)
    ]
    payload = {
        "title": f"Restore {len(changes)} Google profile field"
        f"{'s' if len(changes) != 1 else ''} at {channel.display_name or location_id_of(channel)}",
        "text": "Restore previous Google Business Profile values: "
        + ", ".join(row.label for row in changes),
        "sections": sections,
        "fields": field_values,
        "change_ids": [row.id for row in changes],
        "location_id": location_id_of(channel),
        "warnings": [
            "Approving changes the live Google Business Profile back to the earlier values.",
            "Google may moderate or reject a section; partial results are reported visibly.",
        ],
        "citations": [
            f"Location: {channel.display_name or location_id_of(channel)}",
            f"Channel id: {channel.id}",
            "Detected changes: "
            + ", ".join(f"{row.label} at {row.detected_at.isoformat() if row.detected_at else '-'}" for row in changes),
        ],
    }
    target = {
        "channel_id": channel.id,
        "location_id": location_id_of(channel),
        "change_ids": [row.id for row in changes],
    }
    row, created = await approvals.create_request(
        db,
        tenant_id=tenant_id,
        kind="guard_restore",
        target=target,
        payload=payload,
        idempotency_key=idempotency_key,
        execution_kind="guard_restore",
        actor_kind=(actor_kind or "web")[:16],
        actor_id=actor_id,
        actor_client_id=actor_client_id,
    )
    return row, created


def _restored_field_sections(fields: dict[str, Any]) -> dict[str, str]:
    return {
        field: guard_fields.RESTORE_SECTION[field]
        for field in fields
        if field in guard_fields.RESTORE_SECTION
    }


async def restore_changes(
    db: AsyncSession,
    *,
    tenant_id: str,
    channel: Channel,
    fields: dict[str, Any],
    change_ids: list[str],
    actor_user_id: str | None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Apply approved previous values through the existing locations pipeline.

    Local profile save happens first (existing product invariant); Google push
    results are inspected field-by-field. Only fields actually accepted by
    Google are marked restored, so a rejected push stays visible/retryable.
    """
    from ..locations import service as locations_service

    if channel.user_id != tenant_id or channel.platform != "google_reviews":
        raise ValueError("Google location not found for this workspace.")
    if channel.status != "active":
        raise ValueError("Google connection is not active; reconnect Google first.")
    if not channel.access_token and not channel.refresh_token:
        raise ValueError("Google account is not connected; reconnect Google first.")
    kwargs = guard_fields.restore_update_kwargs(fields)
    location_id = location_id_of(channel)
    rows = []
    if change_ids:
        rows = list(
            (
                await db.execute(
                    select(GuardChange).where(
                        GuardChange.tenant_id == tenant_id,
                        GuardChange.id.in_(list(change_ids)),
                    )
                )
            ).scalars().all()
        )
    current_values = {row.field: row.new_value for row in rows}
    previous_attributes = current_values.get("attributes")
    state = (
        await db.execute(
            select(GuardState).where(GuardState.channel_id == channel.id)
        )
    ).scalar_one_or_none()
    storefront_address = None
    if "address_fields" in kwargs:
        snapshot = (
            dict(state.fields)
            if state is not None and isinstance(state.fields, dict)
            else {}
        )
        storefront_address = guard_fields.build_storefront_address(
            kwargs["address_fields"], snapshot
        )
        if storefront_address is None:
            raise ValueError(
                "Address restore needs street, city and country values in the "
                "Guard snapshot."
            )
    try:
        out = await locations_service.update_profile(
            db,
            tenant_id,
            location_id,
            description=kwargs.get("description"),
            categories=kwargs.get("categories"),
            hours=kwargs.get("hours"),
            service_area=kwargs.get("service_area"),
            attributes=kwargs.get("attributes"),
            opening_date=kwargs.get("opening_date"),
            name=kwargs.get("name"),
            phone=kwargs.get("phone"),
            website=kwargs.get("website"),
            labels=kwargs.get("labels"),
            services=kwargs.get("services"),
            open_status=kwargs.get("open_status"),
            storefront_address=storefront_address,
            # Unauthorized edits live on Google while our local profile still
            # holds the old value. A normal update would diff locally, find
            # nothing changed and never push — Guard restore must force the
            # selected sections back to Google.
            force_push=True,
            attributes_previous_override=(
                previous_attributes if isinstance(previous_attributes, dict) else None
            ),
        )
    except ValueError as exc:
        raise ValueError(str(exc)) from exc

    pushed = set(out.get("google_pushed") or [])
    skipped = dict(out.get("google_skipped") or {})
    field_sections = _restored_field_sections(fields)
    restored_fields = [
        field for field, section in field_sections.items() if section in pushed
    ]
    skipped_fields = [
        field for field, section in field_sections.items() if section not in pushed
    ]
    now = _utcnow()
    if rows:
        for row in rows:
            if row.field in restored_fields and row.restored_at is None:
                row.restored_at = now
                row.restored_by = actor_user_id
                row.restore_request_id = request_id
                db.add(row)
        # Put the channel immediately back on the scheduler so the next worker
        # tick re-baselines the live Google snapshot after the push, and adopt
        # the restored values into the local snapshot so our own approved
        # restore is not reported back as a fresh unauthorized change.
        if state is not None:
            snapshot = dict(state.fields) if isinstance(state.fields, dict) else {}
            for field in restored_fields:
                if field in snapshot and field in fields:
                    snapshot[field] = fields[field]
            state.fields = snapshot
            state.next_check_at = now
            db.add(state)
    await db.commit()

    if not restored_fields:
        reasons = "; ".join(f"{k}: {v}" for k, v in skipped.items())
        raise ValueError(
            "Google did not accept the restore"
            + (f" ({reasons[:500]})" if reasons else "")
        )
    partial = bool(skipped_fields)
    summary_parts = []
    if restored_fields:
        summary_parts.append(
            "restored " + ", ".join(restored_fields)
        )
    if skipped_fields:
        summary_parts.append(
            "not accepted by Google: " + ", ".join(skipped_fields)
        )
    return {
        "location_id": location_id,
        "channel_id": channel.id,
        "restored_fields": restored_fields,
        "skipped_fields": skipped_fields,
        "google_pushed": sorted(pushed),
        "google_skipped": skipped,
        "partial": partial,
        "summary": "; ".join(summary_parts),
    }

"""Competitor monitoring MCP tools (P2 parity).

Reads saved external peers only (Google Places API New snapshots stored by the
Benchmark module). Refreshing the peer set costs a paid Places call and is
therefore an approval-gated request, re-checked for Pro entitlement and API
key configuration at execution time.
"""
from __future__ import annotations

from sqlalchemy import select

from ..auth import current_tenant
from ..scope import (
    apply_channel_scope,
    has_allowed_google_channel,
    is_scope_restricted,
)
from ..tooling import register_publish_request_tool, register_read_tool
from .actions import _action_markdown, _create_action
from .common import (
    as_of_line,
    clamp_int,
    location_label,
    metadata,
    no_location_message,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)

_PRO_FEATURE = "benchmark_external"


def _when_value(value) -> str:
    if isinstance(value, str) and value.strip():
        from datetime import datetime

        try:
            return when(datetime.fromisoformat(value.strip()))
        except ValueError:
            return short(value.strip(), 40)
    return when(value) if value is not None else "-"


@register_read_tool
async def sayvors_competitor_report(limit: int = 20) -> str:
    """Saved nearby competitor report from Google Places snapshots.

    Args:
        limit: maximum peer rows to show (1-50).

    Returns:
        Markdown: provenance (source, category, radius, fetched time, stale
        flag), cohort medians and deltas, and peer rows with rating/review
        counts and month-over-month movement. Reads stored snapshots only; no
        live Places call is made by this read.
    """
    from ...analytics import competitors
    from ...billing.entitlements import get_entitlements

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 50)
    async with session() as db:
        ent = await get_entitlements(tenant, db)
        if not ent.has_feature(_PRO_FEATURE):
            return (
                "External competitor monitoring is a Pro feature "
                "(benchmark_external). Upgrade the workspace plan or ask an "
                "admin to enable it."
            )
        if not competitors.places_configured():
            return (
                "Competitor monitoring is dormant: GOOGLE_PLACES_API_KEY is not "
                "configured on this deployment."
            )
        if not await has_allowed_google_channel(db, tenant):
            return "No Google location is available in this connection's location scope."
        data = await competitors.get_external_peer_set(db, tenant)

    lines = [
        "# Competitor report — saved Google Places peers",
        as_of_line(),
    ]
    count = int(data.get("count") or 0)
    if not count:
        lines.extend(
            [
                "- No saved nearby competitors yet.",
                "- Request a refresh with sayvors_request_competitor_refresh; a human must approve the paid Places lookup.",
            ]
        )
        return "\n".join(lines)
    available = bool(data.get("available"))
    lines.extend(
        [
            (
                f"- Source: {data.get('source') or 'google_places'} · "
                f"Category: {short(str(data.get('category') or '-'), 80)} · "
                f"Radius: {data.get('radius_m') or '-'} m"
            ),
            (
                f"- Fetched: {_when_value(data.get('fetched_at'))} · "
                f"Stale: {'yes' if data.get('stale') else 'no'} · "
                f"Cohort: {count} peer(s) · Medians trusted: "
                f"{'yes' if available else 'no (needs at least 3 peers)'}"
            ),
            (
                f"- Median rating: {data.get('median_rating') if data.get('median_rating') is not None else '-'} · "
                f"Median reviews: {data.get('median_reviews') if data.get('median_reviews') is not None else '-'}"
            ),
            (
                f"- Median rating delta ({data.get('delta_window_days') or 30}d): "
                f"{data.get('median_rating_delta') if data.get('median_rating_delta') is not None else '-'} · "
                f"Median reviews delta: {data.get('median_reviews_delta') if data.get('median_reviews_delta') is not None else '-'} · "
                f"Median velocity/month: {data.get('median_velocity_per_month') if data.get('median_velocity_per_month') is not None else '-'}"
            ),
            "",
        ]
    )
    peers = [p for p in (data.get("peers") or []) if isinstance(p, dict)]
    lines.extend(
        table(
            [
                "Competitor",
                "Category",
                "Rating",
                "Reviews",
                "Δ rating",
                "Δ reviews",
                "Velocity/mo",
                "Baseline days",
            ],
            [
                [
                    short(str(p.get("name") or "-"), 60),
                    short(str(p.get("category") or "-"), 40),
                    f"{float(p['rating']):.2f}" if p.get("rating") is not None else "-",
                    p.get("review_count") if p.get("review_count") is not None else "-",
                    p.get("rating_delta") if p.get("rating_delta") is not None else "-",
                    p.get("reviews_delta") if p.get("reviews_delta") is not None else "-",
                    p.get("velocity_per_month") if p.get("velocity_per_month") is not None else "-",
                    p.get("baseline_days") if p.get("baseline_days") is not None else "-",
                ]
                for p in peers[:limit]
            ],
        )
    )
    if len(peers) > limit:
        lines.append(f"- {len(peers) - limit} more peer(s) not shown (raise limit up to 50).")
    lines.append(
        "- Values are stored Google Places snapshots, not live Google Business Profile data; "
        "deltas compare the current month with the latest prior monthly row."
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_competitor_changes(
    place_id: str | None = None,
    days: int = 30,
    limit: int = 50,
) -> str:
    """Stored changes detected on tracked competitors during Places refreshes.

    Args:
        place_id: optional Google Place id to filter one competitor.
        days: lookback window in days (1-365).
        limit: maximum rows (1-100).

    Returns:
        Markdown table of competitor field changes (rating, reviews, name,
        category, address) with previous/current values and timestamps.
    """
    from ...analytics import competitors

    tenant = current_tenant()
    days = clamp_int(days, 30, 1, 365)
    limit = clamp_int(limit, 50, 1, 100)
    async with session() as db:
        if not await has_allowed_google_channel(db, tenant):
            return "No Google location is available in this connection's location scope."
        rows, total = await competitors.list_competitor_changes(
            db,
            tenant,
            place_id=place_id,
            days=days,
            limit=limit,
        )

    def _preview(value) -> str:
        if value is None or value == "":
            return "(empty)"
        if isinstance(value, float):
            return f"{value:.2f}"
        return short(str(value), 80)

    lines = [
        "# Competitor changes — tracked Google Places peers",
        as_of_line(),
        f"- Showing {len(rows)} of {total} change(s) in the last {days} days"
        + (f" for place {short(str(place_id), 60)}" if place_id else ""),
        "",
    ]
    if rows:
        lines.extend(
            table(
                ["When", "Competitor", "Field", "Previous", "Current", "Place id"],
                [
                    [
                        when(row.detected_at),
                        short(str(row.competitor_name or "-"), 60),
                        row.label,
                        _preview(row.old_value),
                        _preview(row.new_value),
                        short(str(row.place_id or "-"), 40),
                    ]
                    for row in rows
                ],
            )
        )
    else:
        lines.append(
            "- No competitor changes recorded yet. Changes are detected when "
            "the saved nearby competitors are refreshed from Google Places "
            "(sayvors_request_competitor_refresh)."
        )
    lines.append(
        "- Stored audit rows from approved Places refreshes only; no live Places call was made."
    )
    return "\n".join(lines)


@register_publish_request_tool
async def sayvors_request_competitor_refresh(
    location_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to refresh nearby competitors from Google Places.

    Args:
        location_id: optional owned Google location id/channel id/listing key
            to derive the business name/address/category query from; omitted
            uses the oldest active Google location in this connection's scope.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is fetched from Places
        until a human with analytics.view (and branch edit access) approves,
        or workspace Auto Pilot is explicitly enabled. Requires the Pro
        ``benchmark_external`` entitlement and GOOGLE_PLACES_API_KEY.
    """
    from ...analytics import competitors
    from ...billing.entitlements import get_entitlements
    from ...channels.models import Channel

    tenant = current_tenant()
    async with session() as db:
        ent = await get_entitlements(tenant, db)
        if not ent.has_feature(_PRO_FEATURE):
            return (
                "External competitor monitoring is a Pro feature "
                "(benchmark_external). Upgrade the workspace plan or ask an "
                "admin to enable it."
            )
        if not competitors.places_configured():
            return (
                "Competitor refresh is unavailable: GOOGLE_PLACES_API_KEY is "
                "not configured on this deployment."
            )
        if not await has_allowed_google_channel(db, tenant):
            return "No Google location is available in this connection's location scope."
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
        else:
            channel = (
                await db.execute(
                    apply_channel_scope(
                        select(Channel)
                        .where(
                            Channel.user_id == tenant,
                            Channel.platform == "google_reviews",
                            Channel.status == "active",
                        )
                        .order_by(Channel.created_at)
                        .limit(1),
                        Channel.id,
                    )
                )
            ).scalar_one_or_none()
            if channel is None:
                if is_scope_restricted():
                    return "No active Google location is available in this connection's location scope."
                return "No active Google location connected; connect Google first."
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google before refreshing competitors."
            )
        meta = metadata(channel)
        name = channel.display_name or channel.listing_key or channel.id
        address = meta.get("address")
        category = meta.get("category")
        label = location_label(channel)
        payload = {
            "title": f"Refresh competitor peers — {short(label, 60)}",
            "text": (
                f"Refresh nearby Google Places competitors for {label}.\n"
                f"- Business: {name}\n"
                f"- Address: {address or '(not set)'}\n"
                f"- Category: {category or '(not set)'}"
            ),
            "business_name": str(name)[:255],
            "address": str(address or "")[:255] or None,
            "category": str(category or "")[:255] or None,
            "location_id": meta.get("location_id") or channel.listing_key or channel.id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · query: {name}"
            ],
            "warnings": [
                "Nothing has been fetched yet. Approving spends a paid Google Places API lookup and replaces the saved external peer set with the fresh result.",
                "Google Places results are third-party public data; rating/review deltas update monthly snapshots.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="competitor_refresh",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

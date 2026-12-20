"""Live Google Business Profile read tools (P2 parity).

These tools read Google directly for one owned location: profile fields,
attributes + available metadata, verification state, edit lifecycle /
pending edits, category search, gallery media and live service items. They
are read-only, tenant-scoped, owner-checked and always close their Google
client. Errors from Google are returned as visible text instead of being
silently converted into empty results.

Quota note: edit status goes through ``locations.google_status.snapshot``
(the existing per-minute budget + cache mediator) so polling cannot starve
publishing, reviews or media. Category search, live profile, attributes,
verification, media and services are single bounded reads behind the MCP
read-tool rate limit.
"""
from __future__ import annotations

from ..auth import current_tenant
from ..tooling import register_read_tool
from .common import (
    as_of_line,
    clamp_int,
    escape_cell,
    location_label,
    metadata,
    no_location_message,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)

_MEDIA_CATEGORIES = frozenset(
    {
        "COVER",
        "PROFILE",
        "LOGO",
        "EXTERIOR",
        "INTERIOR",
        "PRODUCT",
        "AT_WORK",
        "FOOD_AND_DRINK",
        "MENU",
        "COMMON_AREA",
        "ROOMS",
        "TEAMS",
        "ADDITIONAL",
    }
)


async def _live_context(db, tenant: str, location_id: str):
    """Resolve an owned active Google channel and build its live client.

    Returns ``(channel, client, listing_id, error_text)``. The caller must
    close ``client`` in a finally block when it is not None.
    """
    channel = await resolve_google_channel(db, tenant, location_id)
    if channel is None:
        return None, None, None, no_location_message(location_id)
    if channel.status != "active":
        return (
            None,
            None,
            None,
            (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google first."
            ),
        )
    if not channel.access_token and not channel.refresh_token:
        return None, None, None, "Google account is not connected; reconnect Google first."
    from ...locations import service as locations_service

    try:
        client = await locations_service._google_client(db, channel)
    except ValueError as exc:
        return None, None, None, str(exc)
    return channel, client, locations_service.listing_id_of(channel), None


def _failure(what: str, exc: Exception) -> str:
    return f"Google {what} read failed: {short(str(exc), 350)}"


@register_read_tool
async def sayvors_google_profile(location_id: str) -> str:
    """Live Google Business Profile fields for one owned location.

    Reads the merchant Business Profile directly from Google (title, phone,
    website, description, categories, address, regular/special/more hours,
    service area, labels, opening date, open status, coordinates, Place ID,
    Maps/review links, services). Attributes are reported separately by
    ``sayvors_google_attributes``.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.

    Returns:
        Markdown field table with the live values from Google.
    """
    from ...guard import fields as guard_fields
    from ...guard import service as guard_service

    tenant = current_tenant()
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            loc = await client.get_location(
                listing_id, read_mask=guard_service.GUARD_LOCATION_READ_MASK
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("profile", exc)
        finally:
            await client.close()

    fields = guard_fields.extract_fields(loc)
    rows = [
        [
            label,
            guard_fields.value_preview(fields[key], limit=300),
        ]
        for key, label in guard_fields.FIELD_SPECS
        if key != "attributes" and key in fields
    ]
    lines = [
        f"# Live Google profile — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id}",
        "",
        *table(["Field", "Live value"], rows),
        "",
        "- Live read from Google Business Profile. Attributes: sayvors_google_attributes. Services: sayvors_google_service_items.",
    ]
    return "\n".join(lines)


@register_read_tool
async def sayvors_google_attributes(
    location_id: str, include_available: bool = True
) -> str:
    """Live Google attributes and available attribute metadata.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        include_available: include attributes Google supports for this
            location's category/country (default true; one extra Google call).

    Returns:
        Markdown: current consumer-visible attribute values with any edit
        status, plus the available attribute catalog (id, type, display name).
    """
    from ...channels.google_attributes import normalize_attribute_metadata
    from ...channels.google_business import (
        parse_attribute_edit_status,
        parse_attribute_values,
    )
    from ...channels.google_reviews import location_attributes

    tenant = current_tenant()
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            values: dict[str, str] | None = None
            statuses: dict[str, dict] = {}
            read_errors: list[str] = []
            try:
                extended = await client.get_extended_attributes(listing_id)
                values = parse_attribute_values(extended)
                statuses = parse_attribute_edit_status(extended)
            except Exception as exc:  # noqa: BLE001 - provider failure stays visible
                read_errors.append(str(exc))
            if not values:
                try:
                    raw = await client.get_attributes(listing_id)
                    values = location_attributes(raw)
                except Exception as exc:  # noqa: BLE001 - provider failure stays visible
                    read_errors.append(str(exc))
            if values is None:
                return (
                    "Google attributes read failed: "
                    + short("; ".join(read_errors) or "unknown error", 350)
                )
            available: list[dict] = []
            available_error: str | None = None
            if include_available:
                try:
                    available = normalize_attribute_metadata(
                        await client.get_attribute_metadata(listing_id)
                    )
                except Exception as exc:  # noqa: BLE001 - provider failure stays visible
                    available_error = str(exc)
        finally:
            await client.close()

    status_by_id = {
        str(key).split("/")[-1]: value for key, value in (statuses or {}).items()
    }
    value_rows = []
    for attr_id in sorted(values):
        status = status_by_id.get(attr_id) or {}
        stage = str(status.get("stage") or "-")
        reason = status.get("rejection_reason")
        value_rows.append(
            [
                attr_id,
                short(str(values[attr_id]), 160),
                stage,
                short(str(reason), 120) if reason else "-",
            ]
        )
    lines = [
        f"# Live Google attributes — {escape_cell(location_label(channel))}",
        as_of_line(),
        (
            f"- Channel id: {channel.id} · Google location id: {listing_id} · "
            f"Current values: {len(values)}"
        ),
        "",
        "## Current values (seen by consumers)",
        *table(["Attribute", "Value", "Edit status", "Rejection reason"], value_rows),
    ]
    if include_available:
        if available_error:
            lines.extend(
                [
                    "",
                    "## Available attributes",
                    f"- Could not load available attributes: {short(available_error, 250)}",
                ]
            )
        else:
            lines.extend(["", "## Available attributes"])
            if not available:
                lines.append("- Google returned no available attributes for this category.")
            else:
                lines.extend(
                    table(
                        ["Attribute", "Type", "Display name", "Values"],
                        [
                            [
                                item["id"],
                                item.get("value_type") or "-",
                                short(item.get("display_name") or "-", 80),
                                short(
                                    ", ".join(
                                        str(option.get("label") or option.get("value") or "")
                                        for option in (item.get("values") or [])
                                    )
                                    or "-",
                                    160,
                                ),
                            ]
                            for item in available[:100]
                        ],
                    )
                )
                if len(available) > 100:
                    lines.append(f"- {len(available) - 100} more available attributes not shown")
    return "\n".join(lines)


@register_read_tool
async def sayvors_google_verification(
    location_id: str, include_options: bool = False
) -> str:
    """Live Google verification state for one owned location.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        include_options: also fetch eligible verification methods when the
            location is not yet verified (default false).

    Returns:
        Markdown: Voice of Merchant state, recorded verification requests and
        optional eligible verification options.
    """
    tenant = current_tenant()
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            state = await client.get_voice_of_merchant_state(listing_id)
            verifications = await client.list_verifications(listing_id)
            options: list[dict] = []
            if include_options and not bool((state or {}).get("hasVoiceOfMerchant")):
                options = await client.fetch_verification_options(listing_id)
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible  # noqa: BLE001 - provider failure stays visible
            return _failure("verification", exc)
        finally:
            await client.close()

    state = state if isinstance(state, dict) else {}
    lines = [
        f"# Live Google verification — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id}",
        f"- Voice of Merchant: {'verified' if state.get('hasVoiceOfMerchant') else 'not verified'}",
        f"- Business authority: {'yes' if state.get('hasBusinessAuthority') else 'no'}",
    ]
    extra_state = {
        key: value
        for key, value in state.items()
        if key not in {"hasVoiceOfMerchant", "hasBusinessAuthority"}
        and value not in (None, "", [], {})
    }
    if extra_state:
        lines.append(
            "- State: "
            + ", ".join(
                f"{escape_cell(key)}={short(str(value), 120)}"
                for key, value in sorted(extra_state.items())
            )[:500]
        )
    lines.extend(["", "## Verification requests"])
    if verifications:
        lines.extend(
            table(
                ["Name", "Method", "State", "Created"],
                [
                    [
                        short(str(item.get("name") or "-"), 100),
                        short(str(item.get("method") or "-"), 40),
                        short(str(item.get("state") or "-"), 40),
                        _time_text(item.get("createTime")),
                    ]
                    for item in (verifications or [])[:30]
                    if isinstance(item, dict)
                ],
            )
        )
    else:
        lines.append("- No verification requests recorded by Google.")
    if include_options:
        lines.extend(["", "## Eligible verification options"])
        if options:
            lines.extend(
                table(
                    ["Method", "Details"],
                    [
                        [
                            short(str(item.get("method") or "-"), 40),
                            short(
                                ", ".join(
                                    f"{key}={value}"
                                    for key, value in sorted(item.items())
                                    if key != "method"
                                    and isinstance(value, (str, int, float, bool))
                                )
                                or "-",
                                180,
                            ),
                        ]
                        for item in options[:20]
                        if isinstance(item, dict)
                    ],
                )
            )
        else:
            lines.append("- None (already verified or Google returned no eligible method).")
    return "\n".join(lines)


def _time_text(value) -> str:
    """Format a Google timestamp string/datetime; keep unparseable text visible."""
    if isinstance(value, str) and value.strip():
        from datetime import datetime

        try:
            return when(datetime.fromisoformat(value.strip()))
        except ValueError:
            return short(value.strip(), 40)
    from datetime import date, datetime

    if isinstance(value, (datetime, date)):
        return when(value)
    return "-"


@register_read_tool
async def sayvors_google_pending_edits(
    location_id: str, force: bool = False
) -> str:
    """Live Google edit lifecycle and pending/rejected/suggested changes.

    Uses Sayvors' budgeted edit-status snapshot (v1alpha per-field lifecycle
    with stable-v1 pending/diff fallback), so repeated calls cannot exhaust
    shared Google quota. Reports both merchant-submitted edit status and the
    current values Google shows consumers.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        force: bypass the fresh cache once (still respects the quota budget);
            default false uses a fresh cached snapshot when available.

    Returns:
        Markdown: source/checked time, per-section edit stages with rejection
        reasons, and current consumer-facing values when Google returned them.
    """
    from ...guard import fields as guard_fields
    from ...locations import google_status

    tenant = current_tenant()
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google first."
            )
        if not channel.access_token and not channel.refresh_token:
            return "Google account is not connected; reconnect Google first."
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)
        snap = await google_status.snapshot(channel, listing_id, force=bool(force))

    sections = snap.get("sections") or {}
    current = snap.get("current") or {}
    source = str(snap.get("source") or "unavailable")
    lines = [
        f"# Live Google edit status — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id}",
        f"- Source: {source} · Checked: {snap.get('checked_at') or '-'} · "
        f"Per-field alpha status: {'yes' if snap.get('alpha_available') else 'no'}"
        + (
            f" · Reason: {snap.get('reason')}"
            if snap.get("reason")
            else ""
        ),
    ]
    if source == "unavailable":
        lines.extend(
            [
                "",
                (
                    "Google edit status is unavailable right now (see "
                    "source/reason above). No pending state is inferred while "
                    "Google cannot be read."
                ),
            ]
        )
        return "\n".join(lines)
    lines.extend(["", "## Edit lifecycle by section"])
    if sections:
        lines.extend(
            table(
                ["Section", "Stage", "Rejection reason", "Updated"],
                [
                    [
                        section,
                        str(entry.get("stage") or "-"),
                        short(str(entry.get("rejection_reason") or "-"), 180),
                        _time_text(entry.get("update_time")),
                    ]
                    for section, entry in sorted(sections.items())
                    if isinstance(entry, dict)
                ],
            )
        )
    else:
        lines.append("- No pending, rejected or Google-updated sections reported.")
    if current:
        lines.extend(["", "## Current values seen by consumers"])
        lines.extend(
            table(
                ["Field", "Value"],
                [
                    [
                        key,
                        guard_fields.value_preview(value, limit=220),
                    ]
                    for key, value in sorted(current.items())
                ],
            )
        )
    else:
        lines.extend(["", "## Current values seen by consumers", "- Google returned none."])
    if not snap.get("alpha_available"):
        lines.append(
            "- Note: Google's per-field alpha lifecycle is unavailable for this project; "
            "stages come from the coarse pending/diff masks (no rejection reason)."
        )
    return "\n".join(lines)


@register_read_tool
async def sayvors_search_google_categories(
    query: str,
    location_id: str | None = None,
    region_code: str | None = None,
    limit: int = 20,
) -> str:
    """Search Google's business category catalog.

    Args:
        query: category display name or prefix to search (for example
            "restaurant", "coffee", "Software company").
        location_id: optional owned Google location id/channel id/listing key
            to derive the country/region code from.
        region_code: optional ISO-3166 alpha-2 country code (default: location
            country or US).
        limit: maximum results (1-50).

    Returns:
        Markdown table of matching Google category resource names and display
        names. Use a display name with sayvors_request_location_details_update.
    """
    tenant = current_tenant()
    wanted = str(query or "").strip()
    if not wanted:
        return "Provide a category search query."
    limit = clamp_int(limit, 20, 1, 50)
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            region = (
                (region_code or metadata(channel).get("country") or "US")
                .strip()
                .upper()[:2]
                or "US"
            )
        else:
            region = (region_code or "US").strip().upper()[:2] or "US"
        from ...locations import service as locations_service

        try:
            rows = await locations_service.list_google_categories(
                db, tenant, wanted, region
            )
        except ValueError as exc:
            return f"Google category search failed: {short(str(exc), 350)}"
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("category search", exc)
    rows = rows[:limit]
    lines = [
        "# Google category search",
        as_of_line(),
        f"- Query: {escape_cell(wanted)} · Region: {region} · Results: {len(rows)}",
        "",
        *table(
            ["Google category resource", "Display name"],
            [
                [short(str(row.get("name") or "-"), 120), short(str(row.get("display_name") or "-"), 120)]
                for row in rows
                if isinstance(row, dict)
            ],
        ),
    ]
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_google_media(
    location_id: str,
    category: str | None = None,
    limit: int = 50,
) -> str:
    """List live gallery photos/videos on a Google Business Profile location.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        category: optional Google media category filter (COVER, PROFILE,
            LOGO, EXTERIOR, INTERIOR, PRODUCT, AT_WORK, FOOD_AND_DRINK,
            MENU, COMMON_AREA, ROOMS, TEAMS, ADDITIONAL).
        limit: maximum items to show (1-100).

    Returns:
        Markdown table of live Google media resource names, category, format,
        creation time and description. Resource names are usable with an
        approval-gated media delete request.
    """
    tenant = current_tenant()
    limit = clamp_int(limit, 50, 1, 100)
    cat: str | None = None
    if category is not None and str(category).strip():
        cat = str(category).strip().upper()
        if cat not in _MEDIA_CATEGORIES:
            return (
                "Invalid media category. Use one of: "
                + ", ".join(sorted(_MEDIA_CATEGORIES))
                + "."
            )
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            data = await client.list_media(
                channel.platform_user_id or "",
                listing_id,
                category=cat,
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("media", exc)
        finally:
            await client.close()

    items = [
        item for item in (data.get("mediaItems") or []) if isinstance(item, dict)
    ]
    total = data.get("totalMediaItemCount")
    shown = items[:limit]
    rows = []
    for item in shown:
        assoc = item.get("locationAssociation") or {}
        rows.append(
            [
                short(str(item.get("name") or "-"), 140),
                str(assoc.get("category") or "-"),
                str(item.get("mediaFormat") or "-"),
                _time_text(item.get("createTime")),
                short(str(item.get("description") or "-"), 120),
            ]
        )
    lines = [
        f"# Live Google media — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id} · "
        f"Shown: {len(shown)}"
        + (f" of {total}" if isinstance(total, int) else "")
        + (f" · Category: {cat}" if cat else ""),
        "",
        *table(["Media resource name", "Category", "Format", "Created", "Description"], rows),
    ]
    if isinstance(total, int) and total > len(shown):
        lines.append(f"- {total - len(shown)} more media items not shown (raise limit up to 100).")
    if data.get("nextPageToken"):
        lines.append("- Google has more pages beyond this result.")
    return "\n".join(lines)


@register_read_tool
async def sayvors_google_service_items(location_id: str) -> str:
    """Live Google serviceItems currently published for one location.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.

    Returns:
        Markdown list of service names Google currently reports for the
        location. This is the live Google list; use ``sayvors_list_services``
        for Sayvors declared services and ``sayvors_request_services_update``
        to request a replacement list.
    """
    from ...guard import fields as guard_fields

    tenant = current_tenant()
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            items = await client.get_service_items(listing_id)
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("services", exc)
        finally:
            await client.close()

    fields = guard_fields.extract_fields({"serviceItems": items or []})
    names = list(fields.get("services") or [])
    lines = [
        f"# Live Google services — {escape_cell(location_label(channel))}",
        as_of_line(),
        (
            f"- Channel id: {channel.id} · Google location id: {listing_id} · "
            f"Service items: {len(items or [])}"
        ),
        "",
    ]
    if names:
        lines.extend(f"- {escape_cell(name)}" for name in names[:100])
        if len(names) > 100:
            lines.append(f"- {len(names) - 100} more service names not shown")
    else:
        lines.append("- Google reports no service items for this location.")
    lines.append(
        "- Use sayvors_list_services for Sayvors declared services; use "
        "sayvors_request_services_update to request a replacement list."
    )
    return "\n".join(lines)


def _format_post_window(block: dict | None) -> str:
    if not isinstance(block, dict):
        return "-"
    schedule = block.get("schedule") or {}
    if not isinstance(schedule, dict):
        return "-"
    start = schedule.get("startDate") or {}
    end = schedule.get("endDate") or {}
    try:
        start_text = (
            f"{int(start.get('year')):04d}-{int(start.get('month')):02d}-"
            f"{int(start.get('day')):02d}"
        )
    except (TypeError, ValueError):
        start_text = "-"
    try:
        end_text = (
            f"{int(end.get('year')):04d}-{int(end.get('month')):02d}-"
            f"{int(end.get('day')):02d}"
        )
    except (TypeError, ValueError):
        end_text = "-"
    return f"{start_text} → {end_text}"


@register_read_tool
async def sayvors_list_google_posts_live(
    location_id: str,
    limit: int = 20,
) -> str:
    """List live Google Business Profile local posts for one location.

    Live read from the Google Business Profile v4 localPosts endpoint (the
    stored read is ``sayvors_list_posts``). Useful for verifying exactly what
    Google currently serves, including posts edited directly in Google.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        limit: maximum posts to show (1-50; newest first by createTime).

    Returns:
        Markdown table of live posts with resource name, type, state, summary,
        CTA/offer details, dates and timestamps.
    """
    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 50)
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            posts = await client.list_local_posts(
                channel.platform_user_id or "", listing_id
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("posts", exc)
        finally:
            await client.close()

    items = [p for p in (posts or []) if isinstance(p, dict)]

    def _created_key(post: dict) -> str:
        return str(post.get("createTime") or post.get("updateTime") or "")

    items.sort(key=_created_key, reverse=True)
    shown = items[:limit]
    rows = []
    for post in shown:
        cta = post.get("callToAction") if isinstance(post.get("callToAction"), dict) else {}
        cta_text = ""
        if cta:
            cta_text = str(cta.get("actionType") or "")
            if cta.get("url"):
                cta_text += f" → {short(str(cta['url']), 70)}"
        extra = ""
        if isinstance(post.get("offer"), dict):
            offer = post["offer"]
            extra = (
                (" · coupon=" + short(str(offer.get("couponCode") or "-"), 40))
                + (" · redeem=" + short(str(offer.get("redeemOnlineUrl") or "-"), 70))
            )
        if isinstance(post.get("event"), dict):
            extra = " · event " + _format_post_window(post["event"])
        rows.append(
            [
                short(str(post.get("name") or "-"), 120),
                str(post.get("topicType") or "-"),
                str(post.get("state") or "-"),
                short(str(post.get("summary") or "-"), 160),
                short(cta_text or "-", 100),
                _time_text(post.get("createTime")),
                short(extra or "-", 120),
            ]
        )
    lines = [
        f"# Live Google posts — {escape_cell(location_label(channel))}",
        as_of_line(),
        (
            f"- Channel id: {channel.id} · Google location id: {listing_id} · "
            f"Shown: {len(shown)} of {len(items)} live post(s)"
        ),
        "",
        *table(
            ["Resource name", "Type", "State", "Summary", "CTA", "Created", "Offer/Event"],
            rows,
        ),
    ]
    if len(items) > len(shown):
        lines.append(f"- {len(items) - len(shown)} more live post(s) not shown.")
    lines.append(
        "- Live read from Google Business Profile localPosts; use sayvors_list_posts "
        "for Sayvors stored posts and sayvors_request_google_post_update/delete for changes."
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_google_performance_live(
    location_id: str,
    days: int = 30,
) -> str:
    """Live Google Business Profile performance totals for a date window.

    Calls the Business Profile Performance API daily metrics directly for one
    owned location (the stored read is ``sayvors_google_performance``).

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        days: number of trailing complete days to read (1-180; Google lags
            about one day).

    Returns:
        Markdown totals table for map/search impressions, website clicks,
        call clicks and direction requests over the live window.
    """
    from datetime import UTC, datetime, timedelta

    tenant = current_tenant()
    days = clamp_int(days, 30, 1, 180)
    end = datetime.now(UTC).date() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    async with session() as db:
        channel, client, listing_id, error = await _live_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            series = await client.fetch_performance_timeseries(
                listing_id,
                datetime(start.year, start.month, start.day, tzinfo=UTC),
                datetime(end.year, end.month, end.day, tzinfo=UTC),
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return _failure("performance", exc)
        finally:
            await client.close()

    series = series if isinstance(series, dict) else {}

    def _total(*metrics: str) -> int:
        total = 0
        for metric in metrics:
            for _day, value in series.get(metric, []) or []:
                try:
                    total += int(value or 0)
                except (TypeError, ValueError):
                    continue
        return total

    active_days: set = set()
    for metric in (
        "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
        "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
        "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
        "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
        "WEBSITE_CLICKS",
        "CALL_CLICKS",
        "BUSINESS_DIRECTION_REQUESTS",
    ):
        for day, _value in series.get(metric, []) or []:
            if day is not None:
                active_days.add(day)
    totals = {
        "Map views": _total(
            "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
            "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
        ),
        "Search views": _total(
            "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
            "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
        ),
        "Website clicks": _total("WEBSITE_CLICKS"),
        "Calls": _total("CALL_CLICKS"),
        "Directions": _total("BUSINESS_DIRECTION_REQUESTS"),
    }
    lines = [
        f"# Live Google performance — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id}",
        (
            f"- Window: {start.isoformat()} → {end.isoformat()} ({days} day(s)) · "
            f"Days with data: {len(active_days)}"
        ),
        "",
        *table(
            ["Metric", "Total"],
            [[label, value] for label, value in totals.items()],
        ),
        "",
        "- Live read from Google Business Profile Performance API; no stored metrics were used.",
        "- Zero can mean no activity or no metrics returned for the window; values are never fabricated.",
    ]
    return "\n".join(lines)

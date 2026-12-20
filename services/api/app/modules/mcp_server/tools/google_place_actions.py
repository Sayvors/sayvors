"""Live Google place-action links and open/closed override MCP tools (P2).

Read tools list action links and available action types live from the My
Business Place Actions API. Write tools are approval-gated request-only tools
for action link create/update/delete and location open/closed override
(permanent closure requires explicit confirm_permanent=true). Nothing changes
on Google until a human with locations.manage + branch edit approves (or
workspace MCP Auto Pilot is enabled).
"""
from __future__ import annotations

import re

from ...channels.google_place_actions import PLACE_ACTION_TYPES
from ..auth import current_tenant
from ..scope import apply_channel_scope
from ..tooling import register_publish_request_tool, register_read_tool
from .actions import _action_markdown, _create_action
from .common import (
    as_of_line,
    escape_cell,
    location_label,
    metadata,
    no_location_message,
    resolve_google_channel,
    session,
    short,
    table,
)

_OPEN_STATUSES = ("OPEN", "CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY")
_URI_RE = re.compile(r"^https?://", re.IGNORECASE)


def _listing_id(channel) -> str:
    from ...locations.service import listing_id_of

    return str(listing_id_of(channel) or "").strip().split("/")[-1]


def _link_prefix(listing_id: str) -> str:
    return f"locations/{listing_id}/placeActionLinks/"


def _valid_link_name(listing_id: str, name: str) -> bool:
    prefix = _link_prefix(listing_id)
    if not name.startswith(prefix) or len(name) <= len(prefix):
        return False
    remainder = name[len(prefix):]
    return "/" not in remainder and not any(ch.isspace() for ch in remainder)


async def _place_actions_context(db, tenant: str, location_id: str):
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
    from ...channels.google_place_actions import open_client
    from ...channels.google_reviews import GoogleReviewsError

    try:
        client = await open_client(db, channel)
    except GoogleReviewsError as exc:
        return None, None, None, short(str(exc), 350)
    return channel, client, _listing_id(channel), None


def _when_text(value) -> str:
    if isinstance(value, str) and value.strip():
        from datetime import datetime

        try:
            from .common import when

            return when(datetime.fromisoformat(value.strip()))
        except ValueError:
            return short(value.strip(), 40)
    return "-"


@register_read_tool
async def sayvors_list_google_action_links(
    location_id: str,
    place_action_type: str | None = None,
) -> str:
    """List live Google place-action links (order/reserve/book/shop) for a location.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.
        place_action_type: optional action type filter (APPOINTMENT,
            ONLINE_APPOINTMENT, DINING_RESERVATION, FOOD_ORDERING,
            FOOD_DELIVERY, FOOD_TAKEOUT, SHOP_ONLINE,
            SOLOPRENEUR_APPOINTMENT).

    Returns:
        Markdown table of live action links with resource name, type, URI,
        preferred/disabled/editable flags and update time. Use the returned
        resource name with action link update/delete request tools.
    """
    tenant = current_tenant()
    action_type: str | None = None
    if place_action_type is not None and str(place_action_type).strip():
        action_type = str(place_action_type).strip().upper()
        if action_type not in PLACE_ACTION_TYPES:
            return (
                "Invalid place_action_type. Use one of: "
                + ", ".join(sorted(PLACE_ACTION_TYPES))
                + "."
            )
    async with session() as db:
        channel, client, listing_id, error = await _place_actions_context(
            db, tenant, location_id
        )
        if error:
            return error
        try:
            links = await client.list_place_action_links(
                listing_id, place_action_type=action_type
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return f"Google action links read failed: {short(str(exc), 350)}"
        finally:
            await client.close()

    rows = [
        [
            short(str(link.get("name") or "-"), 120),
            str(link.get("placeActionType") or "-"),
            short(str(link.get("uri") or "-"), 120),
            "yes" if link.get("isPreferred") else "no",
            "yes" if link.get("isDisabled") else "no",
            "yes" if link.get("isEditable") else "no",
            str(link.get("providerType") or "-"),
            _when_text(link.get("updateTime")),
        ]
        for link in links[:100]
        if isinstance(link, dict)
    ]
    lines = [
        f"# Live Google action links — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {listing_id} · "
        f"Links: {len(links)}"
        + (f" · Type filter: {action_type}" if action_type else ""),
        "",
        *table(
            ["Resource name", "Type", "URI", "Preferred", "Disabled", "Editable", "Provider", "Updated"],
            rows,
        ),
    ]
    if len(links) > 100:
        lines.append("- 100 link(s) shown; refine the type filter for more.")
    lines.append(
        "- Live read from Google My Business Place Actions API; use action link "
        "update/delete request tools with the resource name."
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_google_action_types(
    location_id: str | None = None,
    region_code: str | None = None,
    language_code: str = "en",
) -> str:
    """List Google place-action types available for a location or region.

    Args:
        location_id: optional Google location id/channel id/listing key; when
            given the available action types are scoped to that location and
            its channel credentials are used.
        region_code: optional ISO-3166 alpha-2 country code for region-scoped
            types when location_id is omitted (default: channel country).
        language_code: BCP-47 language code for localized display names
            (default en).

    Returns:
        Markdown table of action type enum values and display names.
    """
    tenant = current_tenant()
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
        else:
            from sqlalchemy import select

            from ...channels.models import Channel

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
                return "No active Google location connected; connect Google first."
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google first."
            )
        if not channel.access_token and not channel.refresh_token:
            return "Google account is not connected; reconnect Google first."
        from ...channels.google_place_actions import open_client

        try:
            client = await open_client(db, channel)
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return f"Google action types read failed: {short(str(exc), 350)}"
        try:
            listing_id = _listing_id(channel) if location_id else None
            region = (
                (region_code or metadata(channel).get("country") or "").strip().upper()[:2]
                or None
            )
            if not listing_id and not region:
                region = "US"
            types = await client.list_place_action_types(
                location_id=listing_id,
                region_code=region if not listing_id else None,
                language_code=language_code or "en",
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return f"Google action types read failed: {short(str(exc), 350)}"
        finally:
            await client.close()

    lines = [
        f"# Google place-action types — {escape_cell(location_label(channel))}",
        as_of_line(),
        f"- Scope: {'location ' + str(listing_id) if location_id else 'region ' + str(region)}",
        "",
        *table(
            ["Action type", "Display name"],
            [
                [
                    str(item.get("placeActionType") or "-"),
                    short(str(item.get("displayName") or "-"), 100),
                ]
                for item in types[:100]
                if isinstance(item, dict)
            ],
        ),
    ]
    return "\n".join(lines)


@register_publish_request_tool
async def sayvors_request_google_action_link_create(
    location_id: str,
    uri: str,
    place_action_type: str,
    is_preferred: bool = False,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to add a Google place-action link (order/reserve/book/shop).

    Args:
        location_id: Google location id, channel id or listing key.
        uri: public http(s) action URL (max 1000 chars).
        place_action_type: action type enum (use sayvors_list_google_action_types).
        is_preferred: mark preferred for this action type (default false).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes on Google until
        a human with locations.manage + branch edit approves (or Auto Pilot).
    """
    tenant = current_tenant()
    clean_uri = str(uri or "").strip()
    if not _URI_RE.match(clean_uri) or len(clean_uri) > 1000:
        return "uri must be an http(s) URL of at most 1000 characters."
    action_type = str(place_action_type or "").strip().upper()
    if action_type not in PLACE_ACTION_TYPES:
        return (
            "Invalid place_action_type. Use one of: "
            + ", ".join(sorted(PLACE_ACTION_TYPES))
            + "."
        )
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
        listing_id = _listing_id(channel)
        label = location_label(channel)
        payload = {
            "title": f"Add {action_type} action link — {short(label, 60)}",
            "text": (
                f"Add a {action_type} action link to {label}.\n"
                f"- URI: {clean_uri}\n- Preferred: {'yes' if is_preferred else 'no'}"
            ),
            "uri": clean_uri,
            "place_action_type": action_type,
            "is_preferred": bool(is_preferred),
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has been added yet. Approving creates this action link on the live Google profile.",
                "Google rejects a duplicate of the same (location, action type, URI) combination.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_action_link_create",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_action_link_update(
    location_id: str,
    action_link_name: str,
    uri: str | None = None,
    place_action_type: str | None = None,
    is_preferred: bool | None = None,
    is_disabled: bool | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to update a Google place-action link.

    Args:
        location_id: Google location id, channel id or listing key.
        action_link_name: full resource name
            ``locations/{locationId}/placeActionLinks/{id}`` from
            sayvors_list_google_action_links.
        uri: optional new http(s) URL (max 1000).
        place_action_type: optional action type enum.
        is_preferred: optional preferred flag.
        is_disabled: optional disable/enable flag (AGGREGATOR_3P links only per Google).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes until approved.
    """
    tenant = current_tenant()
    name = str(action_link_name or "").strip()
    if not name:
        return "action_link_name is required."
    updates: dict = {}
    if uri is not None:
        clean_uri = str(uri).strip()
        if not _URI_RE.match(clean_uri) or len(clean_uri) > 1000:
            return "uri must be an http(s) URL of at most 1000 characters."
        updates["uri"] = clean_uri
    if place_action_type is not None:
        action_type = str(place_action_type).strip().upper()
        if action_type not in PLACE_ACTION_TYPES:
            return (
                "Invalid place_action_type. Use one of: "
                + ", ".join(sorted(PLACE_ACTION_TYPES))
                + "."
            )
        updates["place_action_type"] = action_type
    if is_preferred is not None:
        updates["is_preferred"] = bool(is_preferred)
    if is_disabled is not None:
        updates["is_disabled"] = bool(is_disabled)
    if not updates:
        return (
            "Provide at least one field to update: uri, place_action_type, "
            "is_preferred or is_disabled."
        )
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
        listing_id = _listing_id(channel)
        if not _valid_link_name(listing_id, name):
            return (
                "action_link_name does not belong to this Google location "
                "(use sayvors_list_google_action_links)."
            )
        label = location_label(channel)
        payload = {
            "title": f"Update Google action link — {short(label, 60)}",
            "text": f"Update action link on {label}.\n- Resource: {name}",
            "action_link_name": name,
            "updates": updates,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · link: {name}"
            ],
            "warnings": [
                "Nothing has changed yet. Approving patches this action link on the live Google profile.",
                "Google may reject a duplicate URI/type combination or disabling a merchant-managed link.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_action_link_update",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_action_link_delete(
    location_id: str,
    action_link_name: str,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to delete a Google place-action link.

    Args:
        location_id: Google location id, channel id or listing key.
        action_link_name: full resource name
            ``locations/{locationId}/placeActionLinks/{id}`` from
            sayvors_list_google_action_links.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is deleted until approved.
    """
    tenant = current_tenant()
    name = str(action_link_name or "").strip()
    if not name:
        return "action_link_name is required."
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
        listing_id = _listing_id(channel)
        if not _valid_link_name(listing_id, name):
            return (
                "action_link_name does not belong to this Google location "
                "(use sayvors_list_google_action_links)."
            )
        label = location_label(channel)
        payload = {
            "title": f"Delete Google action link — {short(label, 60)}",
            "text": f"Delete action link from {label}.\n- Resource: {name}",
            "action_link_name": name,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · link: {name}"
            ],
            "warnings": [
                "Nothing has been deleted yet. Approving removes this action link from the live Google profile.",
                "Deletion is permanent on Google; re-create the link if needed after approval.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_action_link_delete",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_open_override(
    location_id: str,
    status: str,
    confirm_permanent: bool = False,
    reason: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to temporarily or permanently close/reopen a Google location.

    Args:
        location_id: Google location id, channel id or listing key.
        status: OPEN, CLOSED_TEMPORARILY or CLOSED_PERMANENTLY.
        confirm_permanent: explicit confirmation required for
            CLOSED_PERMANENTLY; must be true for permanent closure.
        reason: optional short reason recorded in the request (not sent to Google).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes on Google until
        a human with locations.manage + branch edit approves (or Auto Pilot).
        Permanent closure is high-risk: sayvors_request_google_open_override
        refuses it unless confirm_permanent=true.
    """
    tenant = current_tenant()
    clean_status = str(status or "").strip().upper()
    if clean_status not in _OPEN_STATUSES:
        return (
            "status must be OPEN, CLOSED_TEMPORARILY or CLOSED_PERMANENTLY."
        )
    if clean_status == "CLOSED_PERMANENTLY" and not confirm_permanent:
        return (
            "Permanent closure requires confirm_permanent=true. It is a "
            "high-impact action on the live Google profile."
        )
    clean_reason = str(reason or "").strip()[:500] or None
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
        listing_id = _listing_id(channel)
        label = location_label(channel)
        payload = {
            "title": f"Set Google open status to {clean_status} — {short(label, 60)}",
            "text": (
                f"Change the live Google open status for {label}.\n"
                f"- Status: {clean_status}\n- Reason: {clean_reason or '(none)'}"
            ),
            "status": clean_status,
            "confirm_permanent": bool(confirm_permanent),
            "reason": clean_reason,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has changed yet. Approving patches openInfo.status on the live Google profile.",
                "CLOSED_TEMPORARILY hides normal open status while closed; remember to request OPEN when reopening.",
                "CLOSED_PERMANENTLY is a permanent closure signal on Google; re-check the location before approving.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_open_override",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

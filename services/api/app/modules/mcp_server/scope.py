"""Optional per-credential channel/location restriction for MCP tokens.

Legacy and unscoped credentials have ``channel_scope = NULL`` and keep full
tenant access. A non-empty list of channel ids restricts the credential to
those branches/channels only: tools receive an explicit context-scope check
and any tool not marked scope-aware is denied fail-closed by the guarded
wrapper.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from .auth import current_channel_scope
from .constants import parse_channel_scope_request

MAX_CHANNEL_SCOPE_OPTIONS = 200


def allowed_channel_ids() -> frozenset[str] | None:
    """Allowed channel ids for this request, or None when unrestricted."""
    return current_channel_scope()


def is_scope_restricted() -> bool:
    return current_channel_scope() is not None


def is_channel_allowed(channel_id: str | None) -> bool:
    allowed = current_channel_scope()
    if allowed is None:
        return True
    if not channel_id:
        return False
    return str(channel_id) in allowed


def scope_channel_ids() -> tuple[str, ...] | None:
    allowed = current_channel_scope()
    if allowed is None:
        return None
    return tuple(sorted(allowed))


def apply_channel_scope(stmt, column):
    """Add ``column IN allowlist`` only for a restricted credential."""
    allowed = current_channel_scope()
    if allowed is None:
        return stmt
    return stmt.where(column.in_(sorted(allowed)))


async def has_allowed_google_channel(db, tenant_id: str) -> bool:
    """Whether this credential can access at least one owned Google branch.

    Competitor peers and the saved benchmark bench are tenant-level datasets
    with no channel column, so they stay available to a scoped connection only
    when that connection includes a Google location; a social-only scope must
    not inherit competitor data.
    """
    allowed = current_channel_scope()
    if allowed is None:
        return True
    if not allowed:
        return False
    from ..channels.models import Channel

    row = (
        await db.execute(
            select(Channel.id)
            .where(
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
                Channel.id.in_(sorted(allowed)),
            )
            .limit(1)
        )
    ).first()
    return row is not None


def location_scope_denial(tool_name: str | None = None) -> str:
    label = f" '{tool_name}'" if tool_name else ""
    return (
        f"Location-restricted MCP connection cannot use tool{label}. "
        "This tool returns workspace-wide data or targets branches outside "
        "this connection's location scope. Use an all-locations connection "
        "or a tool scoped to the selected locations."
    )


def channel_out_of_scope_message(location_id: str | None = None) -> str:
    label = f" '{location_id}'" if location_id else ""
    return (
        f"Location{label} is outside this MCP connection's location scope. "
        "Use sayvors_list_locations to see the locations allowed for this connection."
    )


async def resolve_target_channel_id(db, tenant_id: str, target: dict) -> str | None:
    """Resolve the channel a request targets (channel_id or location_id)."""
    from sqlalchemy import select

    from ..channels.models import Channel
    from ..locations.service import listing_id_of, native_channels

    target = target if isinstance(target, dict) else {}
    for key in ("channel_id", "location_id"):
        raw = target.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        ident = raw.strip()
        if ident == "all-locations":
            continue
        row = await db.get(Channel, ident)
        if row is not None and row.user_id == tenant_id:
            return row.id
        found = (
            await db.execute(
                select(Channel).where(
                    Channel.user_id == tenant_id,
                    Channel.listing_key == ident,
                )
            )
        ).scalars().first()
        if found is not None:
            return found.id
        for channel in await native_channels(
            db, tenant_id, statuses=("active", "expired", "disconnected", "error")
        ):
            if listing_id_of(channel) == ident:
                return channel.id
    return None


def parse_scope_value(raw: Any) -> list[str] | None:
    """Strict request/storage parser (raises ValueError on malformed input)."""
    return parse_channel_scope_request(raw)


async def filter_facts_for_scope(db, tenant_id: str, facts: dict) -> dict:
    """Return a copy of facts whose locations are limited to the credential scope."""
    allowed = current_channel_scope()
    if allowed is None or not isinstance(facts, dict):
        return facts
    import json

    from ..channels.models import Channel

    rows = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.id.in_(sorted(allowed)),
            )
        )
    ).scalars().all()
    identifiers: set[str] = set(allowed)
    for channel in rows:
        identifiers.add(str(channel.id))
        if channel.listing_key:
            identifiers.add(str(channel.listing_key))
        try:
            meta = json.loads(channel.metadata_json or "{}")
        except (TypeError, ValueError):
            meta = {}
        if isinstance(meta, dict) and meta.get("location_id"):
            identifiers.add(str(meta.get("location_id")))
    filtered = dict(facts)
    locations = facts.get("locations")
    if isinstance(locations, list):
        filtered["locations"] = [
            location
            for location in locations
            if isinstance(location, dict)
            and str(location.get("listing_id") or "") in identifiers
        ]
    # Team members are workspace-wide; hide them from a location-scoped token.
    if "team" in filtered:
        filtered["team"] = []
    return filtered


async def allowed_listing_identifiers(db, tenant_id: str) -> set[str] | None:
    """Identifiers for allowed Google listings (channel id, listing key and location id)."""
    allowed = current_channel_scope()
    if allowed is None:
        return None
    from ..channels.models import Channel
    from ..locations.service import channel_meta, listing_id_of

    rows = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.id.in_(sorted(allowed)),
            )
        )
    ).scalars().all()
    identifiers: set[str] = set(allowed)
    for channel in rows:
        identifiers.add(str(channel.id))
        if channel.listing_key:
            identifiers.add(str(channel.listing_key))
        location_id = channel_meta(channel).get("location_id")
        if location_id:
            identifiers.add(str(location_id))
        identifiers.add(str(listing_id_of(channel)))
    return identifiers


async def validate_channel_scope(
    db, tenant_id: str, raw: Any
) -> list[str] | None:
    """Validate requested channel ids are owned by the tenant.

    Empty/None means unrestricted (all locations), preserving all existing
    token behaviour. Unknown or cross-tenant ids fail closed with ValueError.
    """
    cleaned = parse_scope_value(raw)
    if not cleaned:
        return None
    from ..channels.models import Channel

    rows = (
        await db.execute(
            select(Channel.id).where(
                Channel.user_id == tenant_id,
                Channel.id.in_(cleaned),
            )
        )
    ).all()
    owned = {str(row[0]) for row in rows}
    unknown = sorted(set(cleaned) - owned)
    if unknown:
        raise ValueError(
            "Unknown or out-of-workspace location/channel id(s) in channel_scope: "
            + ", ".join(unknown[:10])
        )
    return cleaned


async def channel_scope_options(db, tenant_id: str) -> list[dict[str, Any]]:
    """Owned channels a tenant can grant to a scoped MCP credential.

    Google locations are listed first because location-scoped agency tokens
    usually target branches; connected social/inbox channels are included so
    inbox/social tools can be granted deliberately too.
    """
    from ..channels.models import Channel

    rows = (
        await db.execute(
            select(Channel)
            .where(Channel.user_id == tenant_id)
            .order_by(Channel.created_at.asc())
            .limit(MAX_CHANNEL_SCOPE_OPTIONS)
        )
    ).scalars().all()
    rows.sort(key=lambda ch: (ch.platform != "google_reviews", (ch.display_name or ch.listing_key or ch.id) or ""))
    return [
        {
            "id": row.id,
            "name": row.display_name or row.listing_key or row.id,
            "platform": row.platform,
            "status": row.status,
        }
        for row in rows
    ]


# Tools that explicitly filter their SQL/text output (and resolve explicit
# location/channel arguments through the scope-aware helpers). Any MCP tool
# not listed here is denied for a restricted credential by the wrapper, so a
# new tool cannot accidentally leak cross-branch data.
SCOPED_TOOL_NAMES: frozenset[str] = frozenset({
    # Core reads (patched in this iteration as we audit each surface)
    "sayvors_list_locations",
    "sayvors_list_integrations",
    "sayvors_get_location_context",
    "sayvors_location_health",
    "sayvors_today_brief",
    "sayvors_create_chart",
    "sayvors_inbox_summary",
    "sayvors_list_conversations",
    "sayvors_get_conversation",
    "sayvors_list_leads",
    "sayvors_get_ticket",
    "sayvors_social_overview",
    "sayvors_list_posts",
    "sayvors_list_comments",
    "sayvors_list_mentions",
    "sayvors_business_overview",
    "sayvors_business_facts",
    "sayvors_list_reviews",
    "sayvors_reviews_summary",
    "sayvors_list_tickets",
    "sayvors_list_reports",
    "sayvors_compare_benchmark",
    "sayvors_ai_visibility",
    "sayvors_competitor_report",
    "sayvors_list_competitor_changes",
    "sayvors_local_rank_latest",
    "sayvors_list_local_rank_runs",
    "sayvors_guard_status",
    "sayvors_guard_performance_history",
    "sayvors_list_guard_changes",
    "sayvors_review_topics",
    "sayvors_review_growth",
    "sayvors_list_review_replies",
    "sayvors_list_review_requests",
    "sayvors_list_review_issues",
    "sayvors_get_review",
    "sayvors_google_performance",
    "sayvors_get_report",
    "sayvors_google_profile",
    "sayvors_google_attributes",
    "sayvors_google_verification",
    "sayvors_google_pending_edits",
    "sayvors_list_google_media",
    "sayvors_google_service_items",
    "sayvors_list_google_posts_live",
    "sayvors_google_performance_live",
    "sayvors_list_google_action_links",
    "sayvors_list_google_action_types",
    "sayvors_list_services",
    "sayvors_list_ai_visibility_runs",
    "sayvors_get_ai_visibility_run",
    "sayvors_request_ai_visibility_scan",
    # Actions / requests (scope-checked before creating approval rows)
    "sayvors_monitor_location",
    "sayvors_check_guard_now",
    "sayvors_acknowledge_guard_changes",
    "sayvors_request_guard_restore",
    "sayvors_request_hours_update",
    "sayvors_request_location_details_update",
    "sayvors_request_services_update",
    "sayvors_request_local_rank_scan",
    "sayvors_request_competitor_refresh",
    "sayvors_request_google_media_add",
    "sayvors_request_google_media_delete",
    "sayvors_request_google_post_update",
    "sayvors_request_google_post_delete",
    "sayvors_request_google_action_link_create",
    "sayvors_request_google_action_link_update",
    "sayvors_request_google_action_link_delete",
    "sayvors_request_google_open_override",
    "sayvors_request_review_reply_publish",
    "sayvors_request_review_reply_edit",
    "sayvors_request_review_reply_delete",
    "sayvors_request_batch_review_replies",
    "sayvors_draft_review_reply",
    "sayvors_draft_dm_reply",
    "sayvors_draft_comment_reply",
    "sayvors_draft_mention_reply",
    "sayvors_draft_content_calendar",
    "sayvors_draft_campaign_pack",
    "sayvors_draft_review_request",
    "sayvors_request_comment_reply_publish",
    "sayvors_request_comment_moderation",
    "sayvors_request_mention_reply_publish",
    "sayvors_request_dm_reply_publish",
    "sayvors_request_post_publish",
    "sayvors_request_review_request_send",
    "sayvors_trigger_report",
    "sayvors_open_ticket",
    "sayvors_assign_ticket",
    "sayvors_resolve_ticket",
    "sayvors_cancel_draft",
})


def scoped_tool_allowed(tool_name: str) -> bool:
    allowed = current_channel_scope()
    if allowed is None:
        return True
    return tool_name in SCOPED_TOOL_NAMES

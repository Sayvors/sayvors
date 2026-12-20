"""Approval-gated Google Business Profile media and post action tools.

Every tool creates an executable request in the shared MCP approval queue
(``execution_kind`` set) and never touches Google from the MCP call itself.
A human with the matching permission (or workspace MCP Auto Pilot, when
explicitly enabled) approves; the executor re-validates ownership, branch
access and provider inputs before calling the existing Google pipeline.
"""
from __future__ import annotations

import re

from sqlalchemy import select

from ..auth import current_tenant
from ..scope import is_channel_allowed
from ..tooling import register_publish_request_tool
from .actions import _action_markdown, _create_action
from .common import (
    location_label,
    no_location_message,
    resolve_google_channel,
    session,
    short,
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
_POST_CTA_TYPES = frozenset({"book", "order", "shop", "learn_more", "sign_up", "call"})


def _active_google_channel_error(channel) -> str | None:
    if channel.status != "active":
        return (
            f"Google location is not active (status: {channel.status}); "
            "reconnect Google first."
        )
    if not channel.access_token and not channel.refresh_token:
        return "Google account is not connected; reconnect Google first."
    return None


@register_publish_request_tool
async def sayvors_request_google_media_add(
    location_id: str,
    source_url: str,
    category: str = "ADDITIONAL",
    description: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to add a photo/video to a Google location gallery.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        source_url: public http(s) image URL. Fetched at execution through the
            SSRF-guarded pinned fetcher (max 5 MB), never directly by Google.
        category: Google media category (COVER, PROFILE, LOGO, EXTERIOR,
            INTERIOR, PRODUCT, AT_WORK, FOOD_AND_DRINK, MENU, COMMON_AREA,
            ROOMS, TEAMS, ADDITIONAL).
        description: optional description (max 1000 chars; not allowed for
            COVER).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes on Google
        until a human with channels.edit approves (or workspace Auto Pilot is
        explicitly enabled). Execution reports any category fallback.
    """
    tenant = current_tenant()
    url = str(source_url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return "source_url must be a valid http:// or https:// URL."
    if len(url) > 2000:
        return "source_url must be at most 2000 characters."
    cat = str(category or "ADDITIONAL").strip().upper()
    if cat not in _MEDIA_CATEGORIES:
        return (
            "Invalid media category. Use one of: "
            + ", ".join(sorted(_MEDIA_CATEGORIES))
            + "."
        )
    desc: str | None = None
    if description is not None:
        desc = str(description).strip()
        if len(desc) > 1000:
            return "description must be at most 1000 characters."
        if desc and cat == "COVER":
            return "description is not allowed for COVER media."
        desc = desc or None

    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        error = _active_google_channel_error(channel)
        if error:
            return error
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)
        label = location_label(channel)
        payload = {
            "title": f"Add Google media — {short(label, 60)}",
            "text": (
                f"Add a {cat} media item to {label}.\n"
                f"- Source URL: {url}\n"
                f"- Description: {desc or '(none)'}"
            ),
            "source_url": url,
            "category": cat,
            "description": desc,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has been added yet. Approving fetches the image once through Sayvors' SSRF-guarded fetcher and uploads it to Google.",
                "Google may reject the photo or apply the ADDITIONAL category instead of the requested cover/profile slot; the result reports any fallback.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_media_add",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_media_delete(
    location_id: str,
    media_name: str,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to delete one media item from a Google gallery.

    Args:
        location_id: Google location id, channel id or listing key from
            ``sayvors_list_locations``.
        media_name: full Google media resource name from
            ``sayvors_list_google_media`` (must belong to this location).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is deleted until a
        human with channels.edit approves (or workspace Auto Pilot is
        explicitly enabled).
    """
    tenant = current_tenant()
    name = str(media_name or "").strip()
    if not name or len(name) > 500 or any(ch.isspace() for ch in name):
        return "media_name must be a full Google media resource name (use sayvors_list_google_media)."
    if "/media/" not in name:
        return "media_name must be a full Google media resource name (use sayvors_list_google_media)."

    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        error = _active_google_channel_error(channel)
        if error:
            return error
        from ...channels.google_reviews import GoogleReviewsClient, GoogleReviewsError
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)
        try:
            _, _, parent = GoogleReviewsClient._normalize_parent(
                channel.platform_user_id or "", listing_id
            )
        except GoogleReviewsError:
            return "Google account is not connected properly; reconnect Google first."
        if not name.startswith(parent + "/media/"):
            return "media_name does not belong to this Google location."
        label = location_label(channel)
        payload = {
            "title": f"Delete Google media — {short(label, 60)}",
            "text": f"Delete a live Google media item from {label}.\n- Media: {name}",
            "media_name": name,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has been deleted yet. Approving removes this media item from the live Google Business Profile gallery.",
                "Deletion is permanent on Google; this tool cannot undo it.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_media_delete",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_post_update(
    post_id: str,
    title: str | None = None,
    description: str | None = None,
    cta_type: str | None = None,
    cta_url: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    coupon_code: str | None = None,
    terms_conditions: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to edit a Google post already live on Google.

    Only fields Google allows changing after publish are accepted; post type
    is immutable. Use null/empty cta_type or cta_url to clear a button.

    Args:
        post_id: Sayvors post id from ``sayvors_list_posts`` (must carry a
            live Google resource id).
        title: optional post headline (max 500).
        description: optional post body (max 1500).
        cta_type: optional button: book, order, shop, learn_more, sign_up,
            call, or empty string to clear the button.
        cta_url: optional http(s) button URL, or empty string to clear.
        start_date/end_date: optional ISO datetime for event/offer windows.
        coupon_code: optional offer code (max 64; empty string clears).
        terms_conditions: optional offer terms (max 2000; empty string clears).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes on Google
        until a human with posts.create approves (or Auto Pilot is enabled).
    """
    tenant = current_tenant()
    ident = str(post_id or "").strip()
    if not ident:
        return "Provide a post id from sayvors_list_posts."
    data: dict = {}
    if title is not None:
        clean = str(title).strip()
        if not clean:
            return "title cannot be empty."
        if len(clean) > 500:
            return "title must be at most 500 characters."
        data["title"] = clean
    if description is not None:
        clean = str(description).strip()
        if not clean:
            return "description cannot be empty."
        if len(clean) > 1500:
            return "description must be at most 1500 characters."
        data["description"] = clean
    if cta_type is not None:
        clean = str(cta_type).strip().lower()
        if clean and clean not in _POST_CTA_TYPES:
            return (
                "cta_type must be one of book, order, shop, learn_more, "
                "sign_up, call, or empty to clear."
            )
        data["cta_type"] = clean or None
    if cta_url is not None:
        clean = str(cta_url).strip()
        if clean and not re.match(r"^https?://", clean, re.IGNORECASE):
            return "cta_url must be an http(s) URL or empty to clear."
        if len(clean) > 1000:
            return "cta_url must be at most 1000 characters."
        data["cta_url"] = clean or None
    if start_date is not None:
        clean = str(start_date).strip()
        if not clean:
            return "start_date must be an ISO datetime."
        try:
            from ...channels.meta.providers.google_post_fields import parse_instant

            parse_instant(clean)
        except ValueError:
            return "start_date must be an ISO datetime."
        data["start_date"] = clean
    if end_date is not None:
        clean = str(end_date).strip()
        if not clean:
            return "end_date must be an ISO datetime."
        try:
            from ...channels.meta.providers.google_post_fields import parse_instant

            parse_instant(clean)
        except ValueError:
            return "end_date must be an ISO datetime."
        data["end_date"] = clean
    if coupon_code is not None:
        clean = str(coupon_code).strip()
        if len(clean) > 64:
            return "coupon_code must be at most 64 characters."
        data["coupon_code"] = clean or None
    if terms_conditions is not None:
        clean = str(terms_conditions).strip()
        if len(clean) > 2000:
            return "terms_conditions must be at most 2000 characters."
        data["terms_conditions"] = clean or None
    if not data:
        return (
            "Provide at least one field to update: title, description, "
            "cta_type, cta_url, start_date, end_date, coupon_code or "
            "terms_conditions."
        )

    from ...locations.service import channel_for_listing
    from ...posts.models import LocationPost

    async with session() as db:
        post = (
            await db.execute(
                select(LocationPost).where(
                    LocationPost.id == ident,
                    LocationPost.user_id == tenant,
                )
            )
        ).scalar_one_or_none()
        if post is None:
            return f"Post '{ident}' not found in this workspace."
        if not post.google_post_id:
            return (
                "This post is not live on Google yet; publish it first with "
                "sayvors_request_post_publish."
            )
        channel = await channel_for_listing(
            db, tenant, post.listing_id, statuses=("active", "expired")
        )
        if channel is None or not is_channel_allowed(channel.id):
            return f"Post '{ident}' not found in this workspace."
        label = location_label(channel)
        payload = {
            "title": f"Update Google post — {short(post.title or ident, 60)}",
            "text": f"Update live Google post for {label}.\n- Post id: {post.id}\n- Google post: {post.google_post_id}",
            "post_id": post.id,
            "data": data,
            "location_id": post.listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google post id: {post.google_post_id}"
            ],
            "warnings": [
                "Nothing has changed yet. Approving edits the live Google post in place.",
                "Google may reject fields that are invalid for this post type; failures are reported visibly.",
            ],
        }
        target = {"channel_id": channel.id, "post_id": post.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_post_update",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_google_post_delete(
    post_id: str,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to delete a Google post live on Google.

    Args:
        post_id: Sayvors post id from ``sayvors_list_posts`` (must carry a
            live Google resource id).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is deleted until a
        human with posts.publish approves (or Auto Pilot is enabled).
    """
    tenant = current_tenant()
    ident = str(post_id or "").strip()
    if not ident:
        return "Provide a post id from sayvors_list_posts."
    from ...locations.service import channel_for_listing
    from ...posts.models import LocationPost

    async with session() as db:
        post = (
            await db.execute(
                select(LocationPost).where(
                    LocationPost.id == ident,
                    LocationPost.user_id == tenant,
                )
            )
        ).scalar_one_or_none()
        if post is None:
            return f"Post '{ident}' not found in this workspace."
        if not post.google_post_id:
            return (
                "This post is not live on Google; nothing to delete on Google. "
                "Delete the local draft in Sayvors instead."
            )
        channel = await channel_for_listing(
            db, tenant, post.listing_id, statuses=("active", "expired")
        )
        if channel is None or not is_channel_allowed(channel.id):
            return f"Post '{ident}' not found in this workspace."
        label = location_label(channel)
        payload = {
            "title": f"Delete Google post — {short(post.title or ident, 60)}",
            "text": f"Delete live Google post from {label}.\n- Post id: {post.id}\n- Google post: {post.google_post_id}",
            "post_id": post.id,
            "location_id": post.listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google post id: {post.google_post_id}"
            ],
            "warnings": [
                "Nothing has been deleted yet. Approving removes the post from Google and its Sayvors mirror row.",
                "Deletion is permanent on Google; this tool cannot undo it.",
            ],
        }
        target = {"channel_id": channel.id, "post_id": post.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="google_post_delete",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

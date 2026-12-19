"""Recover missed Meta comment webhooks via bounded Graph API reconciliation.

Webhooks are the primary path, but Meta can drop a comment delivery (or the
local callback/tunnel can miss one). Comments tabs call this sync with
``refresh=1`` so the stored ``channel_comments`` rows reconcile with Graph
without waiting for a redelivery. Inserts are idempotent by platform comment
id and only fresh inbound comments are handed to the normal Autopilot path.
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import Channel, ChannelComment
from .models import MetaAsset

logger = logging.getLogger(__name__)


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


async def _insert_comment(
    db,
    *,
    channel: Channel,
    platform_comment_id: str,
    parent_id: str | None,
    media_id: str | None,
    text: str | None,
    author_id: str | None,
    author_name: str | None,
    timestamp,
    direction: str,
    like_count: int = 0,
    hidden: bool = False,
) -> tuple[ChannelComment | None, bool]:
    """Insert one Graph-visible comment if not already stored.

    Returns ``(row, created)``. Existing rows are left intact except for an
    edited text / hidden flag refresh, matching the webhook consumer.
    """
    comment_id = str(platform_comment_id or "").strip()[:200]
    if not comment_id:
        return None, False
    existing = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.platform_comment_id == comment_id
            )
        )
    ).scalar_one_or_none()
    plain = str(text or "").strip()
    if existing is not None:
        changed = False
        if plain and existing.direction == "inbound":
            from ..service import decrypt_message_content, encrypt_message_content

            try:
                current = decrypt_message_content(existing.content) or ""
            except Exception:  # noqa: BLE001 - stale plaintext row
                current = ""
            if current != plain:
                existing.content = encrypt_message_content(plain)
                changed = True
        if bool(existing.hidden) != bool(hidden):
            existing.hidden = bool(hidden)
            changed = True
        if changed:
            db.add(existing)
            await db.commit()
        return existing, False

    from ..service import encrypt_message_content

    is_outbound = direction == "outbound"
    row = ChannelComment(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_comment_id=comment_id,
        parent_platform_comment_id=(str(parent_id)[:200] if parent_id else None),
        media_id=(str(media_id)[:200] if media_id else None),
        direction="outbound" if is_outbound else "inbound",
        content=encrypt_message_content(plain or "[non-text comment]"),
        author_id=None if is_outbound else (str(author_id)[:64] if author_id else None),
        author_name=(
            None if is_outbound else (str(author_name)[:120] if author_name else None)
        ),
        like_count=max(0, int(like_count or 0)),
        hidden=bool(hidden),
        status="sent" if is_outbound else "received",
        platform_timestamp=_parse_ts(timestamp),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return None, False
    try:
        from ..realtime import publish_inbox_event

        await publish_inbox_event(channel.user_id, {
            "type": "comment",
            "id": row.id,
            "channel_id": channel.id,
            "platform": channel.platform,
            "comment_id": comment_id,
            "media_id": row.media_id,
            "direction": row.direction,
            "content": plain or "[non-text comment]",
            "author_id": row.author_id,
            "author_name": row.author_name,
            "platform_timestamp": row.platform_timestamp,
            "created_at": row.created_at,
        })
    except Exception as e:  # noqa: BLE001 - realtime fanout is best-effort
        logger.debug("Comment realtime publish failed: %s", e)
    return row, True


async def _maybe_automate(db, channel: Channel, row: ChannelComment) -> None:
    if row.direction != "inbound":
        return
    try:
        if channel.platform == "instagram":
            from .ig_automation import automate
        else:
            from .fb_automation import automate
        await automate(db, channel, row)
    except Exception as e:  # noqa: BLE001 - sync must never fail on triage
        logger.warning("Comment sync automation failed comment=%s: %s", row.id, e)


async def sync_instagram_comments(
    db, *, channel: Channel, asset: MetaAsset, token: str | None = None
) -> int:
    """Reconcile recent @sayvors media comments from Graph; returns new rows."""
    from .service import get_adapter, get_instagram_page_credentials

    _page_id, page_token = await get_instagram_page_credentials(db, asset)
    use_token = page_token or token
    if not use_token:
        return 0
    adapter = get_adapter("instagram")
    posts = await adapter.get_recent_posts(
        asset.external_asset_id, use_token, limit=12, comment_limit=50
    )
    handle = str(asset.username or "").lstrip("@").lower()
    stored = 0
    for post in posts or []:
        media_id = str(post.get("id") or "")
        for comment in post.get("comments") or []:
            cid = str(comment.get("id") or "")
            username = str(comment.get("username") or "").strip()
            author_id = comment.get("ig_id")
            is_self = (
                (bool(handle) and username.lower() == handle)
                or (bool(author_id) and str(author_id) == asset.external_asset_id)
            )
            row, created = await _insert_comment(
                db,
                channel=channel,
                platform_comment_id=cid,
                parent_id=None,
                media_id=media_id,
                text=comment.get("text"),
                author_id=author_id,
                author_name=username or None,
                timestamp=comment.get("timestamp"),
                direction="outbound" if is_self else "inbound",
                like_count=int(comment.get("like_count") or 0),
                hidden=bool(comment.get("hidden")),
            )
            if created:
                stored += 1
                if row is not None:
                    await _maybe_automate(db, channel, row)
            for reply in comment.get("replies") or []:
                reply_cid = str(reply.get("id") or "")
                reply_name = str(reply.get("username") or "").strip()
                reply_author = reply.get("ig_id")
                reply_self = (
                    (bool(handle) and reply_name.lower() == handle)
                    or (
                        bool(reply_author)
                        and str(reply_author) == asset.external_asset_id
                    )
                )
                row, created = await _insert_comment(
                    db,
                    channel=channel,
                    platform_comment_id=reply_cid,
                    parent_id=cid,
                    media_id=media_id,
                    text=reply.get("text"),
                    author_id=reply_author,
                    author_name=reply_name or None,
                    timestamp=reply.get("timestamp"),
                    direction="outbound" if reply_self else "inbound",
                    like_count=int(reply.get("like_count") or 0),
                    hidden=bool(reply.get("hidden")),
                )
                if created:
                    stored += 1
                    if row is not None:
                        await _maybe_automate(db, channel, row)
    if stored:
        logger.info(
            "Instagram comment sync stored=%d channel=%s", stored, channel.id
        )
    return stored


async def sync_facebook_comments(
    db, *, channel: Channel, asset: MetaAsset, token: str | None = None
) -> int:
    """Reconcile recent Page post comments from Graph; returns new rows."""
    from .service import get_adapter

    if not token:
        return 0
    adapter = get_adapter("facebook")
    comments = await adapter.get_recent_comments(
        asset.external_asset_id, token, limit_posts=10, comment_limit=50
    )
    stored = 0
    for item in comments or []:
        author = item.get("from") if isinstance(item.get("from"), dict) else {}
        author_id = author.get("id")
        author_name = author.get("name") or author.get("username")
        is_self = bool(author_id) and str(author_id) == str(asset.external_asset_id)
        row, created = await _insert_comment(
            db,
            channel=channel,
            platform_comment_id=str(item.get("id") or ""),
            parent_id=item.get("parent_id"),
            media_id=item.get("media_id"),
            text=item.get("message"),
            author_id=author_id,
            author_name=author_name,
            timestamp=item.get("created_time"),
            direction="outbound" if is_self else "inbound",
            like_count=int(item.get("like_count") or 0),
        )
        if created:
            stored += 1
            if row is not None:
                await _maybe_automate(db, channel, row)
    if stored:
        logger.info(
            "Facebook comment sync stored=%d channel=%s", stored, channel.id
        )
    return stored

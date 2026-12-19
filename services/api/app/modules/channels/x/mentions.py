"""Public X mentions: ingestion, bounded backfill and draft-first replies.

Scale rules:
* ingestion is idempotent through the (channel_id, post_id) unique index, so
  webhook retries and the polling backfill can overlap safely;
* backfill is bounded per run (pages, cursor) because the mentions endpoint is
  300 requests / 15 min per user and every returned Post is billable;
* a reply is claimed with a conditional UPDATE before the network call, so
  two operators or workers can never post the same reply twice;
* all reads are tenant-scoped and served by (channel_id, status/created_at).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from ..models import Channel, XMention
from . import budget
from .client import XClient, XError, XRateLimited
from .normalizer import InboundPost, normalize_mention_item
from .service import XConnectError, fresh_access_token

logger = logging.getLogger(__name__)

BACKFILL_PAGE_SIZE = 100
# Five pages = 500 Posts and five requests per run, well inside 300/15 min.
BACKFILL_MAX_PAGES = 5
# X's reply limit is a Post: 280 characters unless the account has Premium.
REPLY_MAX_CHARS = 280

_OPEN_STATUSES = ("new", "drafted")


def _meta(channel: Channel) -> dict:
    try:
        data = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _newer(current: str, candidate: str) -> str:
    if not candidate:
        return current
    if not current:
        return candidate
    try:
        return candidate if int(candidate) > int(current) else current
    except ValueError:
        return candidate


async def upsert_mention(db, channel: Channel, post: InboundPost) -> XMention | None:
    """Store one inbound Post; None when it was already seen."""
    seen = (
        await db.execute(
            select(XMention.id).where(
                XMention.channel_id == channel.id,
                XMention.post_id == post.post_id,
            )
        )
    ).scalar_one_or_none()
    if seen:
        return None
    row = XMention(
        channel_id=channel.id,
        post_id=post.post_id,
        author_id=post.author_id,
        author_username=post.author_username or None,
        author_name=post.author_name or None,
        text=post.text,
        kind=post.kind,
        conversation_id=post.conversation_id,
        in_reply_to_post_id=post.in_reply_to_post_id,
        referenced_post_id=post.referenced_post_id,
        created_at=post.created_at,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        # Another worker stored it first.
        return None
    logger.info(
        "X %s stored channel=%s post=%s author=%s",
        post.kind, channel.id, post.post_id,
        post.author_username or post.author_id or "-",
    )
    return row


async def backfill_mentions(
    db, channel: Channel, *, max_pages: int = BACKFILL_MAX_PAGES
) -> int:
    """Fetch mentions newer than the cursor; returns how many were stored.

    One run is bounded to ``max_pages`` pages and advances a persisted
    ``since_id`` so the next run resumes instead of re-reading (and re-paying
    for) the same Posts. Fetching is metered in posts (what X bills for):
    the monthly mentions cap is peeked before each page and the page's posts
    are recorded after it lands, so a capped tenant stops paying for reads
    instead of silently accumulating them.
    """
    token = await fresh_access_token(db, channel)
    client = XClient(token)
    meta = _meta(channel)
    cursor = str(meta.get("x_mentions_since_id") or "")
    params: dict = {
        "max_results": BACKFILL_PAGE_SIZE,
        "tweet.fields": (
            "id,text,author_id,conversation_id,created_at,referenced_tweets,"
            "in_reply_to_tweet_id"
        ),
        "expansions": "author_id",
        "user.fields": "name,username",
    }
    if cursor:
        params["since_id"] = cursor

    stored = 0
    newest = cursor
    for _ in range(max_pages):
        if not (await budget.peek(db, channel.user_id, "mention_read")).allowed:
            break
        page = await client.get(f"/users/{channel.platform_user_id}/mentions", params)
        await budget.record(
            db, channel.user_id, "mention_read",
            units=max(1, len(page.get("data") or [])),
        )
        users = {
            str(user.get("id")): user
            for user in (page.get("includes") or {}).get("users") or []
        }
        for item in page.get("data") or []:
            post = normalize_mention_item(
                item, users, connected_user_id=channel.platform_user_id
            )
            stored_row = await upsert_mention(db, channel, post) if post else None
            if stored_row is not None:
                stored += 1
                # Same Autopilot as the webhook path; the 24h window inside
                # keeps old backfilled history in the human queue.
                from .mention_actions import automate

                await automate(db, channel, stored_row)
            newest = _newer(newest, str(item.get("id") or ""))
        next_token = (page.get("meta") or {}).get("next_token")
        if not next_token:
            break
        params["pagination_token"] = next_token

    if newest != cursor:
        meta["x_mentions_since_id"] = newest
        channel.metadata_json = json.dumps(meta)
    await db.commit()
    return stored


async def _owned(db, tenant_id: str, mention_id: str) -> XMention:
    """The mention, only if its channel belongs to this tenant."""
    row = (
        await db.execute(
            select(XMention)
            .join(Channel, Channel.id == XMention.channel_id)
            .where(
                XMention.id == mention_id,
                Channel.user_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("Mention not found")
    return row


async def list_mentions(
    db,
    *,
    tenant_id: str,
    channel_id: str,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[XMention], int]:
    channel = (
        await db.execute(
            select(Channel.id).where(
                Channel.id == channel_id, Channel.user_id == tenant_id
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise ValueError("Channel not found")
    where = [XMention.channel_id == channel_id]
    if status:
        where.append(XMention.status == status)
    total = (
        await db.execute(select(func.count()).select_from(XMention).where(*where))
    ).scalar_one()
    rows = (
        await db.execute(
            select(XMention)
            .where(*where)
            .order_by(XMention.created_at.desc(), XMention.id.desc())
            .limit(max(1, min(limit, 100)))
            .offset(max(0, offset))
        )
    ).scalars().all()
    return list(rows), int(total)


async def save_draft(
    db, *, tenant_id: str, mention_id: str, text: str
) -> XMention:
    row = await _owned(db, tenant_id, mention_id)
    if row.status not in _OPEN_STATUSES:
        raise ValueError("This mention can no longer be edited")
    draft = text.strip()
    if not draft:
        raise ValueError("Write a reply first")
    row.draft_text = draft[:REPLY_MAX_CHARS]
    row.status = "drafted"
    await db.commit()
    await db.refresh(row)
    return row


async def discard(db, *, tenant_id: str, mention_id: str) -> XMention:
    row = await _owned(db, tenant_id, mention_id)
    if row.status == "sent":
        raise ValueError("A sent reply cannot be discarded")
    row.status = "discarded"
    await db.commit()
    await db.refresh(row)
    return row


async def send_reply(
    db,
    *,
    tenant_id: str,
    mention_id: str,
    text: str | None = None,
) -> XMention:
    """Post the public reply exactly once.

    A conditional UPDATE claims the row first. A definite X refusal returns it
    to ``drafted`` with the reason; an ambiguous outcome leaves it ``sending``
    with an error, because retrying could double-post.
    """
    row = await _owned(db, tenant_id, mention_id)
    draft = (text if text is not None else row.draft_text or "").strip()
    if not draft:
        raise ValueError("Write a reply first")

    claimed = await db.execute(
        update(XMention)
        .where(
            XMention.id == mention_id,
            XMention.status.in_(_OPEN_STATUSES),
        )
        .values(status="sending", draft_text=draft[:REPLY_MAX_CHARS], last_error=None)
    )
    await db.commit()
    if (claimed.rowcount or 0) == 0:
        raise ValueError("This mention is already being answered")
    await db.refresh(row)

    channel = await db.get(Channel, row.channel_id)
    if channel is None:
        # The account was disconnected while this reply was queued. Nothing
        # can be sent, and pretending the outcome is unknown would strand the
        # row in "sending" forever.
        row.status = "drafted"
        row.last_error = "X account was disconnected; reconnect it to send this reply"
        await db.commit()
        raise ValueError("X account was disconnected; reconnect it to send this reply")
    meter = await budget.reserve(
        db, tenant_id, budget.action_for_post(row.draft_text or draft)
    )
    if not meter.allowed:
        reason = meter.reason or "X monthly limit reached"
        row.status = "drafted"
        row.last_error = reason
        await db.commit()
        raise ValueError(reason)

    try:
        token = await fresh_access_token(db, channel)
    except XConnectError as e:
        # The connection is dead (expired, no refresh token): X was never
        # called, so this is a definite failure, not an unknown outcome.
        row.status = "drafted"
        row.last_error = str(e)[:500]
        await db.commit()
        raise ValueError(str(e)) from e

    try:
        data = await XClient(token).post("/tweets", {
            "text": row.draft_text,
            "reply": {"in_reply_to_tweet_id": row.post_id},
        })
        row.reply_post_id = str((data.get("data") or {}).get("id") or "") or None
        row.status = "sent"
        row.replied_at = datetime.now(timezone.utc)
    except XRateLimited as e:
        row.status = "drafted"
        row.last_error = f"rate limited; retry after {e.retry_after}s"
    except XError as e:
        if e.status < 500:
            row.status = "drafted"
            row.last_error = str(e)[:500]
        else:
            row.last_error = f"outcome unknown ({e.status}); check X before retrying"
    except Exception as e:  # noqa: BLE001 - ambiguous send must not retry blindly
        logger.warning("X reply outcome unknown mention=%s: %s", mention_id, e)
        row.last_error = f"outcome unknown: {str(e)[:400]}"
    await db.commit()
    await db.refresh(row)
    return row

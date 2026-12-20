"""MCP read tools: social overview, posts, comments and X mentions."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select

from ..auth import current_tenant
from ..scope import (
    allowed_channel_ids,
    allowed_listing_identifiers,
    apply_channel_scope,
)
from ..tooling import register_read_tool
from .common import (
    as_of_line,
    as_utc,
    clamp_days,
    clamp_int,
    cursor_for,
    location_label,
    mask_contact,
    no_location_message,
    now_utc,
    parse_cursor,
    resolve_channel,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)

_SOCIAL_PLATFORMS = ("instagram", "facebook", "x", "whatsapp", "linkedin", "telegram")


@register_read_tool
async def sayvors_social_overview(
    channel_id: str | None = None,
    platform: str | None = None,
    days: int = 30,
) -> str:
    """Social/messaging accounts: followers, volume, comments, mentions, leads.

    Args:
        channel_id: optional channel id to narrow to one account.
        platform: optional platform filter (instagram, facebook, x, whatsapp,
            linkedin, telegram).
        days: lookback window in days (1-365).

    Returns:
        Markdown per-account table from stored rollups and stored engagement
        rows (no live Graph/API calls).
    """
    from ...analytics.models import ChannelDailyMetric
    from ...channels.models import (
        Channel,
        ChannelComment,
        ChannelThread,
        Lead,
        XMention,
    )

    tenant = current_tenant()
    days = clamp_days(days, 30)
    today = now_utc().date()
    start_date = today - timedelta(days=days - 1)
    since_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(Channel).where(Channel.user_id == tenant), Channel.id
        )
        if channel_id:
            stmt = stmt.where(Channel.id == channel_id)
        if platform:
            stmt = stmt.where(Channel.platform == platform.strip().lower())
        else:
            stmt = stmt.where(Channel.platform.in_(_SOCIAL_PLATFORMS))
        channels = list(
            (await db.execute(stmt.order_by(Channel.platform, Channel.created_at))).scalars().all()
        )
        if channel_id and not channels:
            return f"No channel '{channel_id}' in this workspace. Use sayvors_list_integrations."
        if not channels:
            return "\n".join(
                ["# Social overview", as_of_line(), "", "No social/messaging accounts match this filter."]
            )
        ids = [c.id for c in channels]
        metrics = list(
            (
                await db.execute(
                    select(ChannelDailyMetric)
                    .where(
                        ChannelDailyMetric.channel_id.in_(ids),
                        ChannelDailyMetric.date >= start_date,
                    )
                    .order_by(ChannelDailyMetric.channel_id, ChannelDailyMetric.date)
                )
            ).scalars().all()
        )
        latest = {}
        for row in metrics:
            latest[row.channel_id] = row
        for cid in ids:
            if cid in latest:
                continue
            row = (
                await db.execute(
                    select(ChannelDailyMetric)
                    .where(ChannelDailyMetric.channel_id == cid)
                    .order_by(ChannelDailyMetric.date.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is not None:
                latest[cid] = row
        comment_counts = dict(
            (
                await db.execute(
                    select(ChannelComment.channel_id, func.count(ChannelComment.id))
                    .where(
                        ChannelComment.channel_id.in_(ids),
                        ChannelComment.created_at >= since_dt,
                        ChannelComment.direction == "inbound",
                        ChannelComment.deleted_at.is_(None),
                    )
                    .group_by(ChannelComment.channel_id)
                )
            ).all()
        )
        mention_counts = dict(
            (
                await db.execute(
                    select(XMention.channel_id, func.count(XMention.id))
                    .where(
                        XMention.channel_id.in_(ids),
                        XMention.created_at >= since_dt,
                    )
                    .group_by(XMention.channel_id)
                )
            ).all()
        )
        waiting = dict(
            (
                await db.execute(
                    select(ChannelThread.channel_id, func.count(ChannelThread.id))
                    .where(
                        ChannelThread.channel_id.in_(ids),
                        ChannelThread.archived_at.is_(None),
                        ChannelThread.unread_count > 0,
                        ChannelThread.last_direction == "inbound",
                    )
                    .group_by(ChannelThread.channel_id)
                )
            ).all()
        )
        lead_counts = dict(
            (
                await db.execute(
                    select(Lead.channel_id, func.count(Lead.id))
                    .where(Lead.tenant_id == tenant, Lead.channel_id.in_(ids))
                    .group_by(Lead.channel_id)
                )
            ).all()
        )

    lines = [f"# Social overview — last {days} days", as_of_line(), ""]
    rows = []
    totals = {"in": 0, "out": 0, "comments": 0, "mentions": 0, "waiting": 0, "leads": 0}
    for ch in channels:
        ch_metrics = [m for m in metrics if m.channel_id == ch.id]
        msgs_in = sum(int(m.messages_in or 0) for m in ch_metrics)
        msgs_out = sum(int(m.messages_out or 0) for m in ch_metrics)
        comments_in = sum(int(m.comments_in or 0) for m in ch_metrics)
        replies_comments = sum(int(m.comments_replied or 0) for m in ch_metrics)
        mentions = int(mention_counts.get(ch.id, 0) or 0)
        wait = int(waiting.get(ch.id, 0) or 0)
        leads = int(lead_counts.get(ch.id, 0) or 0)
        latest_row = latest.get(ch.id)
        followers = latest_row.followers_count if latest_row is not None else None
        totals["in"] += msgs_in
        totals["out"] += msgs_out
        totals["comments"] += int(comment_counts.get(ch.id, 0) or comments_in)
        totals["mentions"] += mentions
        totals["waiting"] += wait
        totals["leads"] += leads
        rows.append(
            [
                location_label(ch),
                ch.platform,
                ch.status,
                ch.id,
                followers if followers is not None else "-",
                msgs_in,
                msgs_out,
                f"{int(comment_counts.get(ch.id, 0) or comments_in)}/{replies_comments}",
                mentions,
                wait,
                leads,
            ]
        )
    lines.extend(
        [
            f"- Accounts: {len(channels)} · inbound messages: {totals['in']} · outbound messages: {totals['out']} · "
            f"comments: {totals['comments']} · mentions: {totals['mentions']} · waiting threads: {totals['waiting']} · leads: {totals['leads']}",
            "- Sources: stored daily metrics, stored comments/mentions and lead rows; no live provider calls.",
            "",
            *table(
                [
                    "Account",
                    "Platform",
                    "Status",
                    "Channel id",
                    "Followers (latest)",
                    "Messages in",
                    "Messages out",
                    "Comments in/replied",
                    "Mentions",
                    "Waiting threads",
                    "Leads",
                ],
                rows,
            ),
        ]
    )
    return "\n".join(lines)


async def _load_meta_asset_token(db, tenant: str, provider: str, external_id: str):
    from ...channels.meta.credentials import decrypt_connection_token
    from ...channels.meta.models import MetaAsset, MetaConnection

    asset_type = "ig_account" if provider == "instagram" else "page"
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant,
                MetaAsset.provider == provider,
                MetaAsset.asset_type == asset_type,
                MetaAsset.external_asset_id == external_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        return None, None
    if provider == "facebook":
        token = str((asset.asset_metadata or {}).get("page_access_token") or "") or None
        if not token:
            conn = await db.get(MetaConnection, asset.connection_id)
            token = decrypt_connection_token(conn) if conn else None
        return asset, token
    conn = await db.get(MetaConnection, asset.connection_id)
    token = decrypt_connection_token(conn) if conn else None
    return asset, token


@register_read_tool
async def sayvors_list_posts(
    platform: str = "google",
    location_id: str | None = None,
    channel_id: str | None = None,
    status: str | None = None,
    days: int | None = None,
    limit: int = 20,
) -> str:
    """Recent posts: Google Business Profile (stored) or IG/FB (cached live read).

    Args:
        platform: google (default), instagram, facebook, or x (not exposed -
            paid API; use sayvors_list_mentions for stored X mentions).
        location_id: Google location id for google posts.
        channel_id: social channel id for instagram/facebook posts.
        status: optional Google post status (draft, scheduled, published,
            failed, archived).
        days: optional lookback window for Google posts (1-365).
        limit: maximum rows (1-100).

    Returns:
        Markdown table of posts with ids, status/time and available metrics.
    """
    from ...posts.models import LocationPost

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    plat = (platform or "google").strip().lower()
    if plat in ("gbp", "google_reviews", "google_business"):
        plat = "google"
    lines = [f"# Posts — {plat}", as_of_line(), ""]
    if plat == "x":
        return "\n".join(
            lines
            + [
                "X post lists are not exposed through MCP (X API reads are paid); "
                "use sayvors_list_mentions for stored mentions and drafts."
            ]
        )
    if plat == "google":
        from .common import metadata as channel_metadata

        async with session() as db:
            stmt = select(LocationPost).where(LocationPost.user_id == tenant)
            listing_ids: list[str] = []
            if location_id:
                channel = await resolve_google_channel(db, tenant, location_id)
                if channel is None:
                    return no_location_message(location_id)
                meta = channel_metadata(channel)
                listing_ids = [
                    v for v in (meta.get("location_id"), channel.listing_key) if v
                ]
                if listing_ids:
                    stmt = stmt.where(LocationPost.listing_id.in_([str(v) for v in listing_ids]))
            elif allowed_channel_ids() is not None:
                scoped_ids = await allowed_listing_identifiers(db, tenant)
                if not scoped_ids:
                    return "\n".join(lines + ["No Google posts match this filter."])
                stmt = stmt.where(
                    LocationPost.listing_id.in_(sorted(str(v) for v in scoped_ids))
                )
            if status:
                stmt = stmt.where(LocationPost.status == status.strip().lower())
            if days is not None:
                want_days = clamp_days(days, 90)
                stmt = stmt.where(
                    LocationPost.created_at >= now_utc() - timedelta(days=want_days)
                )
            rows = list(
                (
                    await db.execute(
                        stmt.order_by(LocationPost.created_at.desc()).limit(limit + 1)
                    )
                ).scalars().all()
            )
        has_more = len(rows) > limit
        rows = rows[:limit]
        if not rows:
            return "\n".join(lines + ["No Google posts match this filter."])
        lines.extend(
            table(
                [
                    "When",
                    "Type",
                    "Status",
                    "Title",
                    "Scheduled",
                    "Published",
                    "Views",
                    "CTA clicks",
                    "Post id",
                    "Error",
                ],
                [
                    [
                        when(row.created_at),
                        row.post_type,
                        row.status,
                        short(row.title or row.description or "", 90),
                        when(row.scheduled_on),
                        when(row.published_at),
                        row.views if row.views is not None else "-",
                        row.cta_clicks if row.cta_clicks is not None else "-",
                        row.id,
                        short(row.error, 80) if row.error else "-",
                    ]
                    for row in rows
                ],
            )
        )
        if has_more:
            lines.append(f"- showing {limit}; narrow with location_id/status/days")
        lines.extend(["", "- Dashboard: /dashboard/posts"])
        return "\n".join(lines)

    if plat not in ("instagram", "facebook"):
        return "\n".join(
            lines + ["platform must be google, instagram or facebook."]
        )

    from ...channels.models import Channel

    async with session() as db:
        if channel_id:
            channel = await resolve_channel(db, tenant, channel_id)
            if channel is None or channel.platform != plat:
                return f"No {plat} channel '{channel_id}' in this workspace. Use sayvors_list_integrations."
        else:
            channel = (
                await db.execute(
                    apply_channel_scope(
                        select(Channel)
                        .where(
                            Channel.user_id == tenant,
                            Channel.platform == plat,
                        )
                        .order_by(Channel.created_at)
                        .limit(1),
                        Channel.id,
                    )
                )
            ).scalar_one_or_none()
            if channel is None:
                return f"No {plat} account connected in this workspace."
        external_id = channel.platform_user_id
        asset, token = await _load_meta_asset_token(db, tenant, plat, external_id)

    if not token:
        return "\n".join(
            lines
            + [
                f"{plat} posts unavailable: reconnect {plat.title()} so Sayvors has a usable token."
            ]
        )

    from ...channels.meta import igcache
    from ...channels.meta.providers.base import MetaAPIError
    from ...channels.meta.service import get_adapter

    cache_kind = "posts" if plat == "instagram" else "fb_posts"
    cached = await igcache.get(cache_kind, external_id)
    posts: list[dict] = []
    if isinstance(cached, dict) and isinstance(cached.get("posts"), list):
        posts = cached["posts"]
    else:
        adapter = get_adapter(plat)
        try:
            if plat == "instagram":
                raw = await adapter.get_recent_posts(external_id, token)
                posts = list(raw or [])
            else:
                raw = await adapter.get_page_feed(external_id, token)
                posts = list(raw or [])
        except MetaAPIError as exc:
            return "\n".join(
                lines
                + [
                    f"{plat} posts unavailable (provider error {exc.status_code}); reconnect if it persists."
                ]
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            return "\n".join(
                lines
                + [f"{plat} posts unavailable ({type(exc).__name__}); try again shortly."]
            )
        try:
            await igcache.set(
                cache_kind,
                external_id,
                {"posts": posts[:50]},
                igcache.LIST_TTL_SECONDS,
            )
        except Exception:  # noqa: BLE001 - cache is optional
            pass

    if not posts:
        return "\n".join(lines + [f"No {plat} posts returned for this account."])
    rows = []
    for post in posts[:limit]:
        if not isinstance(post, dict):
            continue
        if plat == "instagram":
            rows.append(
                [
                    when(_parse_when(post.get("timestamp"))),
                    short(post.get("media_type") or post.get("media_product_type") or "post", 30),
                    short(post.get("caption") or "", 140),
                    int(post.get("like_count") or 0),
                    int(post.get("comments_count") or 0),
                    post.get("permalink") or "-",
                    str(post.get("id") or "-"),
                ]
            )
        else:
            likes = post.get("like_count")
            if likes is None:
                likes = (((post.get("likes") or {}).get("summary") or {}).get("total_count"))
            comments = post.get("comments_count")
            if comments is None:
                comments = (((post.get("comments") or {}).get("summary") or {}).get("total_count"))
            rows.append(
                [
                    when(_parse_when(post.get("created_time"))),
                    "post",
                    short(post.get("message") or "", 140),
                    likes if likes is not None else "-",
                    comments if comments is not None else "-",
                    post.get("permalink_url") or "-",
                    str(post.get("id") or "-"),
                ]
            )
    if not rows:
        return "\n".join(lines + [f"No {plat} posts returned for this account."])
    lines.extend(
        table(
            ["When", "Type", "Caption/message", "Likes", "Comments", "Link", "Post id"],
            rows,
        )
    )
    lines.append("")
    if not channel_id:
        lines.append(
            f"- Account shown: {location_label(channel)} ({channel.id}); pass channel_id to pick another {plat} account."
        )
    lines.append("- Live/cached Graph read; no publishing action.")
    return "\n".join(lines)


def _parse_when(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


@register_read_tool
async def sayvors_list_comments(
    channel_id: str | None = None,
    platform: str | None = None,
    direction: str | None = None,
    hidden: bool | None = None,
    decision: str | None = None,
    sentiment: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Stored Instagram/Facebook comments with sentiment and action state.

    Args:
        channel_id: optional channel id.
        platform: optional instagram or facebook.
        direction: optional inbound or outbound.
        hidden: optional hidden state filter.
        decision: optional autopilot decision filter (reply, hide, none, escalate).
        sentiment: optional positive, neutral or negative.
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: when, platform/channel, author, direction, comment
        snippet, sentiment, decision/action status, hidden, comment id, error.
    """
    from ...channels.models import Channel, ChannelComment
    from ...channels.service import decrypt_message_content

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(ChannelComment, Channel)
            .join(Channel, Channel.id == ChannelComment.channel_id)
            .where(Channel.user_id == tenant, ChannelComment.deleted_at.is_(None)),
            Channel.id,
        )
        if channel_id:
            stmt = stmt.where(ChannelComment.channel_id == channel_id)
        if platform:
            stmt = stmt.where(Channel.platform == platform.strip().lower())
        if direction:
            stmt = stmt.where(ChannelComment.direction == direction.strip().lower())
        if hidden is not None:
            stmt = stmt.where(ChannelComment.hidden.is_(hidden))
        if decision:
            stmt = stmt.where(ChannelComment.decision == decision.strip().lower())
        if sentiment:
            stmt = stmt.where(ChannelComment.sentiment == sentiment.strip().lower())
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ChannelComment.created_at < t,
                    and_(ChannelComment.created_at == t, ChannelComment.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ChannelComment.created_at.desc(), ChannelComment.id.desc()
                    ).limit(limit + 1)
                )
            ).all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = ["# Comments", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No comments match this filter."])
    out_rows = []
    for comment, channel in rows:
        try:
            content = decrypt_message_content(comment.content) or ""
        except Exception:  # noqa: BLE001
            content = ""
        out_rows.append(
            [
                when(comment.created_at),
                f"{channel.platform} · {location_label(channel)}",
                short(comment.author_name or comment.author_id or "-", 40),
                comment.direction,
                short(content, 130),
                comment.sentiment or "-",
                f"{comment.decision or '-'}/{comment.action_status or '-'}",
                "yes" if comment.hidden else "no",
                comment.id,
                short(comment.error, 70) if comment.error else "-",
            ]
        )
    lines.extend(
        table(
            [
                "When",
                "Platform/channel",
                "Author",
                "Dir",
                "Comment",
                "Sentiment",
                "Decision/action",
                "Hidden",
                "Comment id",
                "Error",
            ],
            out_rows,
        )
    )
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1][0].created_at, rows[-1][0].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_mentions(
    channel_id: str | None = None,
    status: str | None = None,
    decision: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Stored X mentions/replies with autopilot decision and draft state.

    Args:
        channel_id: optional X channel id.
        status: optional new, drafted, sending, sent or discarded.
        decision: optional like, reply, like_reply, bookmark, none or escalate.
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: when, author, kind, text snippet, status, decision,
        action status, draft snippet, error, post id.
    """
    from ...channels.models import Channel, XMention

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(XMention, Channel)
            .join(Channel, Channel.id == XMention.channel_id)
            .where(Channel.user_id == tenant),
            Channel.id,
        )
        if channel_id:
            stmt = stmt.where(XMention.channel_id == channel_id)
        if status:
            stmt = stmt.where(XMention.status == status.strip().lower())
        if decision:
            stmt = stmt.where(XMention.decision == decision.strip().lower())
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    XMention.created_at < t,
                    and_(XMention.created_at == t, XMention.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(XMention.created_at.desc(), XMention.id.desc()).limit(
                        limit + 1
                    )
                )
            ).all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = ["# X mentions", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No X mentions match this filter."])
    lines.extend(
        table(
            [
                "When",
                "Author",
                "Kind",
                "Text",
                "Status",
                "Decision",
                "Action",
                "Draft",
                "Error",
                "Post id",
                "Mention id",
            ],
            [
                [
                    when(row.created_at),
                    short(
                        row.author_username
                        or row.author_name
                        or mask_contact(row.author_id),
                        40,
                    ),
                    row.kind,
                    short(row.text, 120),
                    row.status,
                    row.decision or "-",
                    row.action_status or "-",
                    short(row.draft_text, 80) if row.draft_text else "-",
                    short(row.last_error, 70) if row.last_error else "-",
                    row.post_id,
                    row.id,
                ]
                for row, _channel in rows
            ],
        )
    )
    lines.append("")
    lines.append("- Public posts on x.com: https://x.com/i/status/<post_id>")
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1][0].created_at, rows[-1][0].id)}")
    return "\n".join(lines)

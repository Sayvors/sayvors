"""MCP read tools: review detail, topics, reply queue, growth, requests, issues."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import and_, case, func, or_, select

from ..auth import current_tenant
from ..scope import allowed_channel_ids, apply_channel_scope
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
    percent,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


@register_read_tool
async def sayvors_get_review(review_id: str) -> str:
    """One Google review in full: meaning, reply state and linked ticket.

    Args:
        review_id: internal review id or Google review resource id from
            sayvors_list_reviews.

    Returns:
        Markdown detail with full text (bounded), topics/problems/products,
        stored reply state, linked review ticket and deep links.
    """
    from ...analytics.models import ReviewInsight
    from ...channels.models import Channel, ReviewIssue, ReviewReply

    tenant = current_tenant()
    ident = str(review_id or "").strip()
    if not ident:
        return "A review_id is required."
    async with session() as db:
        review = (
            await db.execute(
                apply_channel_scope(
                    select(ReviewInsight).where(
                        ReviewInsight.user_id == tenant,
                        or_(
                            ReviewInsight.id == ident,
                            ReviewInsight.review_id == ident,
                        ),
                    ),
                    ReviewInsight.channel_id,
                )
            )
        ).scalar_one_or_none()
        if review is None:
            return f"Review '{ident}' not found in this workspace. Use sayvors_list_reviews."
        channel = await db.get(Channel, review.channel_id)
        replies = list(
            (
                await db.execute(
                    select(ReviewReply)
                    .where(
                        ReviewReply.channel_id == review.channel_id,
                        ReviewReply.review_id == review.review_id,
                    )
                    .order_by(ReviewReply.created_at.desc())
                    .limit(3)
                )
            ).scalars().all()
        )
        issue = (
            await db.execute(
                select(ReviewIssue).where(
                    ReviewIssue.channel_id == review.channel_id,
                    ReviewIssue.review_id == review.review_id,
                )
            )
        ).scalar_one_or_none()

    lines = [
        f"# Review — {review.rating}★ · {short(review.reviewer_name or 'Guest', 60)}",
        as_of_line(),
        f"- Review id: {review.id} · Google id: {review.review_id}",
        f"- Location: {location_label(channel) if channel else review.channel_id} · Channel id: {review.channel_id}",
        f"- When: {when(review.created_at)} · Sentiment: {review.sentiment} ({review.sentiment_score:.2f}) · Replied: {'yes' if review.replied else 'no'}",
    ]
    if review.review_url:
        lines.append(f"- Google link: {review.review_url}")
    lines.append("- Dashboard: /dashboard/reviews")
    if review.removed_at is not None:
        lines.append(f"- Removed from Google feed at: {when(review.removed_at)}")
    if review.skipped:
        lines.append("- Marked skipped (no reply possible)")

    text = (review.review_text or "").replace("\r\n", "\n").strip()
    lines.extend(["", "## Review text", text[:1500] + ("…" if len(text) > 1500 else "") if text else "(no text; star rating only)"])

    def _items(label: str, raw) -> None:
        entries = []
        for item in raw or []:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                extra = item.get("sentiment") or item.get("severity") or ""
                entries.append(f"{name}" + (f" ({extra})" if extra else ""))
        if entries:
            lines.extend(["", f"## {label}", "- " + ", ".join(entries[:15])])

    _items("Topics", review.topics)
    _items("Problems", review.problems)
    _items("Products", review.products)

    lines.extend(["", "## Reply"])
    if not replies:
        lines.append("- No reply stored.")
    else:
        latest = replies[0]
        lines.append(
            f"- Status: {latest.status} · Google moderation: {latest.google_reply_state or 'unknown'} · Attempts: {latest.generation_attempt}"
        )
        if latest.error:
            lines.append(f"- Error: {short(latest.error, 200)}")
        reply_text = (latest.reply_text or "").strip()
        lines.append(f"- Draft/reply: {short(reply_text, 600) if reply_text else '(empty)'}")
        if latest.status == "pending_approval":
            lines.append("- Approval link: /dashboard/outbox")

    lines.extend(["", "## Linked review ticket"])
    if issue is None:
        lines.append("- No review issue/ticket linked.")
    else:
        handoff = "-"
        if issue.handoff_code:
            if issue.handoff_code_used_at is not None:
                handoff = "used"
            elif (
                issue.handoff_code_expires_at is not None
                and as_utc(issue.handoff_code_expires_at) < now_utc()
            ):
                handoff = "expired"
            else:
                handoff = "active"
        lines.append(
            f"- Ticket: {issue.ticket_number or 'unnumbered'} · Status: {issue.status} · Priority: {issue.priority} · "
            f"Category: {issue.primary_category}/{issue.subcategory} · Handoff code: {handoff}"
        )
        if issue.summary:
            lines.append(f"- Summary: {short(issue.summary, 200)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_review_topics(location_id: str | None = None, days: int = 30) -> str:
    """Recurring review topics and problems with sentiment and prior-period trend.

    Args:
        location_id: optional Google location id from sayvors_list_locations.
        days: current and comparison window length in days (1-365).

    Returns:
        Markdown: review totals, sentiment split, topic and problem tables
        with mention counts, sentiment, change vs the prior equal window and
        short example snippets.
    """
    from ...analytics.models import ReviewInsight

    tenant = current_tenant()
    days = clamp_days(days, 30)
    now = now_utc()
    since = now - timedelta(days=days)
    prior_since = since - timedelta(days=days)
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        base = [ReviewInsight.user_id == tenant, ReviewInsight.removed_at.is_(None)]
        allowed = allowed_channel_ids()
        if allowed is not None:
            base.append(ReviewInsight.channel_id.in_(sorted(allowed)))
        if channel_id:
            base.append(ReviewInsight.channel_id == channel_id)
        current = list(
            (
                await db.execute(
                    select(ReviewInsight).where(*base, ReviewInsight.created_at >= since)
                )
            ).scalars().all()
        )
        prior = list(
            (
                await db.execute(
                    select(ReviewInsight).where(
                        *base,
                        ReviewInsight.created_at >= prior_since,
                        ReviewInsight.created_at < since,
                    )
                )
            ).scalars().all()
        )

    lines = [
        f"# Review topics — last {days} days",
        as_of_line(),
    ]
    if not current:
        return "\n".join(lines + ["", f"No reviews in the last {days} days."])
    current_avg = sum(r.rating for r in current) / len(current)
    prior_avg = (sum(r.rating for r in prior) / len(prior)) if prior else None
    delta = f" ({current_avg - prior_avg:+.2f} vs prior)" if prior_avg is not None else " (no prior-window reviews)"
    lines.append(
        f"- Reviews analysed: {len(current)} · average {current_avg:.2f}/5{delta} · "
        f"prior window reviews: {len(prior)}"
    )
    lines.append(
        f"- Sentiment: {sum(1 for r in current if r.sentiment == 'positive')} positive, "
        f"{sum(1 for r in current if r.sentiment == 'neutral')} neutral, "
        f"{sum(1 for r in current if r.sentiment == 'negative')} negative"
    )

    def _collect(rows, field: str):
        stats: dict[str, dict] = {}
        samples: dict[str, list[str]] = {}
        for review in rows:
            for item in getattr(review, field) or []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                entry = stats.setdefault(
                    name, {"count": 0, "positive": 0, "neutral": 0, "negative": 0}
                )
                entry["count"] += 1
                tone = str(item.get("sentiment") or "").lower()
                if tone not in ("positive", "neutral", "negative"):
                    tone = str(review.sentiment or "neutral").lower()
                entry[tone if tone in ("positive", "neutral", "negative") else "neutral"] += 1
                if review.review_text and len(samples.setdefault(name, [])) < 2:
                    samples[name].append(short(review.review_text, 100))
        return stats, samples

    def _section(title: str, field: str) -> None:
        stats, samples = _collect(current, field)
        prior_stats, _ = _collect(prior, field)
        if not stats:
            lines.extend(["", f"## {title}", "- none tagged"])
            return
        rows = []
        for name, entry in sorted(
            stats.items(), key=lambda pair: (-pair[1]["count"], pair[0])
        )[:15]:
            change = entry["count"] - prior_stats.get(name, {}).get("count", 0)
            tone = (
                f"+{entry['positive']} / ={entry['neutral']} / -{entry['negative']}"
            )
            example = samples.get(name, ["-"])
            rows.append(
                [
                    name,
                    entry["count"],
                    tone,
                    f"{change:+d}" if prior else f"{change:+d} (no prior)",
                    short(" | ".join(example), 160),
                ]
            )
        lines.extend(["", f"## {title}", *table(["Name", "Mentions", "Sentiment (+/=/−)", "Δ vs prior", "Example"], rows)])

    _section("Topics", "topics")
    _section("Problems", "problems")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_review_replies(
    location_id: str | None = None,
    status: str = "pending_approval",
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Review replies in the approval queue or history (Outbox).

    Args:
        location_id: optional Google location id to narrow to one branch.
        status: pending_approval, failed, posted, approved, rejected or all.
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: when, status, stars, reviewer, channel, draft snippet,
        error, reply id and link.
    """
    from ...channels.models import Channel, ReviewReply

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    wanted = (status or "pending_approval").strip().lower()
    allowed = {"pending_approval", "failed", "posted", "approved", "rejected", "all"}
    if wanted not in allowed:
        return "status must be one of: pending_approval, failed, posted, approved, rejected, all."
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        stmt = apply_channel_scope(
            select(ReviewReply, Channel)
            .join(Channel, Channel.id == ReviewReply.channel_id)
            .where(Channel.user_id == tenant),
            Channel.id,
        )
        if channel_id:
            stmt = stmt.where(ReviewReply.channel_id == channel_id)
        if wanted != "all":
            stmt = stmt.where(ReviewReply.status == wanted)
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ReviewReply.created_at < t,
                    and_(ReviewReply.created_at == t, ReviewReply.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ReviewReply.created_at.desc(), ReviewReply.id.desc()
                    ).limit(limit + 1)
                )
            ).all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = [
        f"# Review replies — {wanted}",
        as_of_line(),
        "",
    ]
    if not rows:
        return "\n".join(lines + ["No review replies match this filter."])
    lines.extend(
        table(
            ["When", "Status", "Stars", "Reviewer", "Channel", "Reply/draft", "Error", "Reply id"],
            [
                [
                    when(reply.created_at),
                    reply.status,
                    reply.rating,
                    short(reply.reviewer_name or "Guest", 40),
                    location_label(channel),
                    short(reply.reply_text, 120),
                    short(reply.error, 80) if reply.error else "-",
                    reply.id,
                ]
                for reply, channel in rows
            ],
        )
    )
    lines.append("")
    lines.append("- Dashboard: /dashboard/outbox")
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1][0].created_at, rows[-1][0].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_review_growth(
    location_id: str | None = None, days: int = 30
) -> str:
    """Review-request funnel: sent, clicked, reviewed, by channel and trigger.

    Args:
        location_id: optional Google location id to narrow to one branch.
        days: window length in days (1-365).

    Returns:
        Markdown: funnel totals and conversion rates, breakdown by channel
        and trigger, recent campaigns, and an honest note on untracked
        stages/attribution.
    """
    from ...analytics.models import ReviewCampaign, ReviewRequest
    from ...channels.models import Channel

    tenant = current_tenant()
    days = clamp_days(days, 30)
    since = now_utc() - timedelta(days=days)
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        base = [ReviewRequest.user_id == tenant, ReviewRequest.sent_at >= since]
        allowed = allowed_channel_ids()
        if allowed is not None:
            base.append(ReviewRequest.channel_id.in_(sorted(allowed)))
        if channel_id:
            base.append(ReviewRequest.channel_id == channel_id)
        def _stage_exprs():
            # Funnel stages use timestamps/attribution, not only the current
            # status string: a request that reached `reviewed` no longer
            # reports status `sent`, so counting statuses would erase the
            # earlier stages from the funnel.
            return [
                func.count(ReviewRequest.id).label("requests"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(
                                    ReviewRequest.delivered_at.isnot(None),
                                    ReviewRequest.status.in_(
                                        ("delivered", "clicked", "reviewed")
                                    ),
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("delivered"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(
                                    ReviewRequest.clicked_at.isnot(None),
                                    ReviewRequest.status.in_(("clicked", "reviewed")),
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("clicked"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(
                                    ReviewRequest.reviewed_at.isnot(None),
                                    ReviewRequest.review_id.isnot(None),
                                    ReviewRequest.status == "reviewed",
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("reviewed"),
                func.coalesce(
                    func.sum(
                        case((ReviewRequest.status == "failed", 1), else_=0)
                    ),
                    0,
                ).label("failed"),
                func.coalesce(
                    func.sum(
                        case((ReviewRequest.status == "opted_out", 1), else_=0)
                    ),
                    0,
                ).label("opted_out"),
            ]

        total_row = (await db.execute(select(*_stage_exprs()).where(*base))).one()
        total = int(total_row.requests or 0)
        totals = {
            "requests": total,
            "delivered": int(total_row.delivered or 0),
            "clicked": int(total_row.clicked or 0),
            "reviewed": int(total_row.reviewed or 0),
            "failed": int(total_row.failed or 0),
            "opted_out": int(total_row.opted_out or 0),
        }
        by_channel = (
            await db.execute(
                select(ReviewRequest.channel, *_stage_exprs())
                .where(*base)
                .group_by(ReviewRequest.channel)
            )
        ).all()
        by_trigger = (
            await db.execute(
                select(ReviewRequest.trigger, *_stage_exprs())
                .where(*base)
                .group_by(ReviewRequest.trigger)
            )
        ).all()
        branches = (
            await db.execute(
                select(ReviewRequest.channel_id, *_stage_exprs())
                .where(*base)
                .group_by(ReviewRequest.channel_id)
            )
        ).all()
        channels = {}
        branch_ids = {row[0] for row in branches if row[0]}
        if branch_ids:
            channels = {
                c.id: c
                for c in (
                    await db.execute(select(Channel).where(Channel.id.in_(branch_ids)))
                ).scalars().all()
            }
        campaign_stmt = select(ReviewCampaign).where(
            ReviewCampaign.tenant_id == tenant
        )
        if allowed is not None:
            campaign_stmt = campaign_stmt.where(
                ReviewCampaign.channel_id.in_(sorted(allowed))
            )
        campaigns = list(
            (
                await db.execute(
                    campaign_stmt.order_by(ReviewCampaign.created_at.desc()).limit(5)
                )
            ).scalars().all()
        )

    lines = [f"# Review growth — last {days} days", as_of_line(), ""]
    if total == 0:
        return "\n".join(lines + [f"No review requests in the last {days} days."])
    sent = total
    delivered = totals["delivered"]
    clicked = totals["clicked"]
    reviewed = totals["reviewed"]
    failed = totals["failed"]
    opted_out = totals["opted_out"]
    lines.extend(
        [
            f"- Requests recorded: {total} · sent {sent} · delivered {delivered} · clicked {clicked} ({percent(clicked, sent)}) · "
            f"reviewed {reviewed} ({percent(reviewed, sent)}) · failed {failed} · opted out {opted_out}",
            "- Tracking note: delivery/click/review attribution exists only where the channel reports it; "
            "stages with zero may be untracked rather than truly zero.",
        ]
    )

    def _group_rows(raw_rows, key_name: str, label_fn=None):
        rows = []
        for row in raw_rows:
            key = row[0]
            requests, delivered_n, clicked_n, reviewed_n, failed_n, opted_out_n = [
                int(v or 0) for v in row[1:]
            ]
            name = label_fn(key) if label_fn else (key or "-")
            rows.append(
                [
                    str(name),
                    requests,
                    requests,
                    clicked_n,
                    reviewed_n,
                    failed_n,
                    percent(reviewed_n, requests),
                ]
            )
        return sorted(rows, key=lambda item: item[0])

    lines.extend(
        [
            "",
            "## By channel",
            *table(
                ["Channel", "Requests", "Sent", "Clicked", "Reviewed", "Failed", "Reviewed/sent"],
                _group_rows(by_channel, "channel"),
            ),
            "",
            "## By trigger",
            *table(
                ["Trigger", "Requests", "Sent", "Clicked", "Reviewed", "Failed", "Reviewed/sent"],
                _group_rows(by_trigger, "trigger"),
            ),
        ]
    )
    branch_rows = _group_rows(
        branches,
        "channel_id",
        lambda cid: location_label(channels[cid]) if cid in channels else (cid or "unassigned"),
    )
    lines.extend(
        [
            "",
            "## By location",
            *table(
                ["Location", "Requests", "Sent", "Clicked", "Reviewed", "Failed", "Reviewed/sent"],
                branch_rows[:25],
            ),
        ]
    )
    lines.extend(["", "## Recent campaigns"])
    if not campaigns:
        lines.append("- none")
    else:
        lines.extend(
            table(
                ["Name", "Window", "Status", "Recipients", "Sent", "Clicked", "Reviewed"],
                [
                    [
                        short(c.name, 60),
                        f"{c.from_date} → {c.to_date}",
                        c.status,
                        c.recipient_count,
                        c.sent_count,
                        c.clicked_count,
                        c.reviewed_count,
                    ]
                    for c in campaigns
                ],
            )
        )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_review_requests(
    location_id: str | None = None,
    status: str | None = None,
    days: int = 30,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Recent review-request sends with status, channel and attribution.

    Args:
        location_id: optional Google location id to narrow to one branch.
        status: optional request status filter (sent, delivered, clicked,
            reviewed, failed, opted_out).
        days: lookback window in days (1-365).
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: sent time, channel/trigger, status, masked contact,
        campaign, attributed review and error.
    """
    from ...analytics.models import ReviewCampaign, ReviewRequest

    tenant = current_tenant()
    days = clamp_days(days, 30)
    limit = clamp_int(limit, 20, 1, 100)
    since = now_utc() - timedelta(days=days)
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        stmt = apply_channel_scope(
            select(ReviewRequest).where(
                ReviewRequest.user_id == tenant, ReviewRequest.sent_at >= since
            ),
            ReviewRequest.channel_id,
        )
        if channel_id:
            stmt = stmt.where(ReviewRequest.channel_id == channel_id)
        if status:
            stmt = stmt.where(ReviewRequest.status == status)
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ReviewRequest.sent_at < t,
                    and_(ReviewRequest.sent_at == t, ReviewRequest.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ReviewRequest.sent_at.desc(), ReviewRequest.id.desc()
                    ).limit(limit + 1)
                )
            ).scalars().all()
        )
        campaign_ids = {r.campaign_id for r in rows if r.campaign_id}
        campaigns = {}
        if campaign_ids:
            campaigns = {
                c.id: c.name
                for c in (
                    await db.execute(
                        select(ReviewCampaign).where(ReviewCampaign.id.in_(campaign_ids))
                    )
                ).scalars().all()
            }
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = [f"# Review requests — last {days} days", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No review requests match this filter."])
    lines.extend(
        table(
            ["Sent", "Channel", "Trigger", "Status", "Contact", "Campaign", "Review attributed", "Error"],
            [
                [
                    when(r.sent_at),
                    r.channel,
                    r.trigger,
                    r.status,
                    mask_contact(r.contact),
                    short(campaigns.get(r.campaign_id) or "-", 40),
                    "yes" if r.review_id else ("no" if r.reviewed_at is None else "yes"),
                    short(r.error, 80) if r.error else "-",
                ]
                for r in rows
            ],
        )
    )
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1].sent_at, rows[-1].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_review_issues(
    status: str = "open",
    priority: str | None = None,
    location_id: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Classified review complaints/tickets needing attention.

    Args:
        status: open (new + open + in_progress), all, or one of new, open,
            in_progress, resolved, closed.
        priority: optional low, normal, high or urgent.
        location_id: optional Google location id.
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: created, ticket number, priority, status, category,
        intent, handoff state, reviewer and summary.
    """
    from ...channels.models import ReviewIssue

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    wanted = (status or "open").strip().lower()
    valid_status = {"new", "open", "in_progress", "resolved", "closed"}
    if wanted not in valid_status and wanted != "all":
        return "status must be open, all, new, open, in_progress, resolved or closed."
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        stmt = apply_channel_scope(
            select(ReviewIssue).where(ReviewIssue.tenant_id == tenant),
            ReviewIssue.channel_id,
        )
        if wanted == "open":
            stmt = stmt.where(
                ReviewIssue.status.in_(("new", "open", "in_progress"))
            )
        elif wanted != "all":
            stmt = stmt.where(ReviewIssue.status == wanted)
        if priority:
            stmt = stmt.where(ReviewIssue.priority == priority.strip().lower())
        if channel_id:
            stmt = stmt.where(ReviewIssue.channel_id == channel_id)
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ReviewIssue.created_at < t,
                    and_(ReviewIssue.created_at == t, ReviewIssue.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ReviewIssue.created_at.desc(), ReviewIssue.id.desc()
                    ).limit(limit + 1)
                )
            ).scalars().all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    now = now_utc()
    lines = [f"# Review issues — {wanted}", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + [f"No review issues ({wanted})."])
    table_rows = []
    for row in rows:
        handoff = "-"
        if row.handoff_code:
            if row.handoff_code_used_at is not None:
                handoff = "used"
            elif (
                row.handoff_code_expires_at is not None
                and as_utc(row.handoff_code_expires_at) < now
            ):
                handoff = "expired"
            else:
                handoff = "active"
        table_rows.append(
            [
                when(row.created_at),
                row.ticket_number or "-",
                row.priority,
                row.status,
                f"{row.primary_category}/{row.subcategory}",
                row.intent,
                handoff,
                short(row.reviewer_name or "-", 40),
                short(row.summary or row.review_text or "", 100),
            ]
        )
    lines.extend(
        table(
            ["Created", "Ticket", "Priority", "Status", "Category", "Intent", "Handoff", "Reviewer", "Summary"],
            table_rows,
        )
    )
    lines.append("")
    lines.append("- Dashboard: /dashboard/reviews/issues")
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1].created_at, rows[-1].id)}")
    return "\n".join(lines)

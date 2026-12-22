"""Overview tools: business facts/health, locations, reviews, tickets, reports.

Read-only and tenant-scoped by the credential context. The guard wrapper adds
scopes, audit, rate limits and the output cap around each one; core output
lines stay compatible with the original pre-Phase-1 tool responses.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, and_, case, cast, func, or_, select

from ..auth import current_tenant
from ..links import dashboard_url
from ..scope import (
    allowed_channel_ids,
    apply_channel_scope,
    filter_facts_for_scope,
)
from ..tooling import register_read_tool
from ..widgets import widget_text
from .common import (
    as_of_line,
    clamp_days,
    clamp_int,
    cursor_for,
    escape_cell,
    location_label,
    metadata,
    no_location_message,
    now_utc,
    parse_cursor,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


def _num(value) -> str:
    if value is None:
        return "-"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def _when(value) -> str:
    if value is None:
        return "-"
    return str(value)[:16].replace("T", " ")


@register_read_tool
async def sayvors_business_facts(topic: str | None = None) -> str:
    """What this business is: profile, hours, contact, services, locations.

    Args:
        topic: optional slice - hours, locations, website, contact, services,
            details, team, owner, all. Omit for the full working facts summary.

    Returns:
        Markdown facts with an as-of timestamp, or a clear note when nothing is
        stored yet.
    """
    from ...profile.facts_store import get_facts, render_core
    from ...profile.facts_tool import render_topic

    tenant = current_tenant()
    async with session() as db:
        facts = await get_facts(db, tenant)
        facts = await filter_facts_for_scope(db, tenant, facts)
    if not facts:
        return (
            "No business facts are stored yet for this workspace. Complete "
            "the business profile in Settings → Profile or connect a Google "
            "Business Profile location."
        )
    generated_at = str(facts.get("generated_at") or "").strip()
    freshness = (
        f"_As of {generated_at[:16].replace('T', ' ')} UTC_"
        if generated_at
        else as_of_line()
    )
    if topic:
        slice_text = render_topic(facts, topic.strip().lower())
        if not slice_text:
            return (
                f"No '{topic}' facts are stored. Try: hours, locations, "
                "website, contact, services, details, team, owner, all."
            )
        return f"# Business facts - {topic}\n{freshness}\n{slice_text}"
    core = render_core(facts).strip()
    extra = render_topic(facts, "all").strip()
    if not core and not extra:
        return (
            "No business facts are stored yet for this workspace. Complete "
            "the business profile in Settings → Profile or connect a Google "
            "Business Profile location."
        )
    parts = ["# Business facts", freshness]
    if core:
        parts.append(core)
    if extra:
        parts.extend(["", extra])
    return "\n".join(parts)


@register_read_tool
async def sayvors_business_overview(period_days: int = 30) -> str:
    """Business health at a glance: total and recent reviews, rating, replies, tickets.

    Args:
        period_days: recent window length in days (1-365), ending today.

    Returns:
        Markdown: all-time review count and average rating, reply rate, recent
        review count and average, open/overdue ticket counts, and a per-location
        review table.
    """
    from ...analytics.models import ReviewInsight
    from ...channels.models import Channel
    from ...profile.facts_store import get_facts
    from ...tickets.models import Ticket

    tenant = current_tenant()
    period_days = clamp_days(period_days, 30)
    now = now_utc()
    since = now - timedelta(days=period_days)
    async with session() as db:
        facts = await filter_facts_for_scope(
            db, tenant, await get_facts(db, tenant)
        )
        business_name = (
            ((facts.get("business") or {}).get("name") or "Your business")
            if facts
            else "Your business"
        )
        base_filters = (
            ReviewInsight.user_id == tenant,
            ReviewInsight.removed_at.is_(None),
        )
        total, average, replied = (
            await db.execute(
                apply_channel_scope(
                    select(
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                        func.coalesce(
                            func.sum(
                                case((ReviewInsight.replied.is_(True), 1), else_=0)
                            ),
                            0,
                        ),
                    ).where(*base_filters),
                    ReviewInsight.channel_id,
                )
            )
        ).one()
        recent, recent_average = (
            await db.execute(
                apply_channel_scope(
                    select(
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                    ).where(*base_filters, ReviewInsight.created_at >= since),
                    ReviewInsight.channel_id,
                )
            )
        ).one()
        channels = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(Channel)
                        .where(Channel.user_id == tenant, Channel.platform == "google_reviews")
                        .order_by(Channel.created_at),
                        Channel.id,
                    )
                )
            ).scalars().all()
        )
        open_tickets, overdue = (
            await db.execute(
                apply_channel_scope(
                    select(
                        func.count(Ticket.id),
                        func.coalesce(
                            func.sum(case((Ticket.sla_due_at < now, 1), else_=0)), 0
                        ),
                    ).where(
                        Ticket.tenant_id == tenant,
                        Ticket.status.in_(("open", "acknowledged")),
                    ),
                    Ticket.channel_id,
                )
            )
        ).one()
        per_location = (
            await db.execute(
                apply_channel_scope(
                    select(
                        ReviewInsight.channel_id,
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                        func.coalesce(
                            func.sum(
                                case((ReviewInsight.created_at >= since, 1), else_=0)
                            ),
                            0,
                        ),
                    )
                    .where(*base_filters)
                    .group_by(ReviewInsight.channel_id),
                    ReviewInsight.channel_id,
                )
            )
        ).all()
        names = {c.id: c.display_name or c.listing_key or c.id for c in channels}

    lines = [
        f"# Business overview — {business_name}",
        f"- Locations: {len(channels)}",
    ]
    if int(total or 0) > 0:
        reply_pct = round(int(replied or 0) * 100 / int(total))
        lines.append(
            f"- Reviews (all time): {int(total)} · Average rating: "
            f"{float(average or 0):.2f} / 5 · Replied: {int(replied or 0)} "
            f"({reply_pct}%)"
        )
        lines.append(
            f"- Reviews (last {period_days} days): {int(recent or 0)} · "
            f"Average rating: {float(recent_average or 0):.2f} / 5"
        )
    else:
        lines.append("- Reviews (all time): 0")
        lines.append(f"- Reviews (last {period_days} days): 0")
    lines.append(
        f"- Open tickets: {int(open_tickets or 0)} ({int(overdue or 0)} overdue)"
    )
    if per_location:
        ordered = sorted(per_location, key=lambda row: (-int(row[1]), str(row[0])))
        lines.extend(
            [
                "",
                "## Reviews by location",
                "| Location | Reviews | Average | New in window |",
                "|---|---|---|---|",
            ]
        )
        for channel_id, count, loc_average, new_count in ordered[:25]:
            name = names.get(channel_id) or channel_id
            lines.append(
                f"| {name} | {int(count)} | {float(loc_average or 0):.2f} / 5 | "
                f"{int(new_count or 0)} |"
            )
        if len(ordered) > 25:
            lines.append(f"| +{len(ordered) - 25} more locations | | | |")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_locations(
    limit: int = 25, include_channels: bool = True
) -> str:
    """Connected Google locations with ids, Foodics links, review links and channels.

    When the user asks for a review link to share with a customer or friend,
    return the public Sayvors-hosted link in this table (never a Google Maps
    URL). Anyone can open it without signing in; it shows only public
    location details and routes 3-5 stars to Google while collecting 1-2 star
    private feedback in Sayvors.

    Args:
        limit: maximum location rows (1-100).
        include_channels: include a compact summary of connected non-Google
            social/messaging channels.

    Returns:
        A markdown table: location name, channel id, Google location id,
        status, Foodics branch and public Sayvors review link; plus an
        optional connected-channels summary.
    """
    from ...analytics.review_requests import review_share_link_for_channel
    from ...channels.models import Channel
    from ...integrations.foodics.models import PosBranchLink, PosConnection

    tenant = current_tenant()
    limit = clamp_int(limit, 25, 1, 100)
    async with session() as db:
        rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(Channel)
                        .where(Channel.user_id == tenant, Channel.platform == "google_reviews")
                        .order_by(Channel.created_at)
                        .limit(limit),
                        Channel.id,
                    )
                )
            ).scalars().all()
        )
        if not rows:
            return "No Google locations are connected in this workspace."
        pos_conn = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == tenant,
                    PosConnection.provider == "foodics",
                )
            )
        ).scalar_one_or_none()
        links_by_channel: dict[str, list] = {}
        if pos_conn is not None:
            for link in (
                await db.execute(
                    select(PosBranchLink).where(
                        PosBranchLink.connection_id == pos_conn.id,
                        PosBranchLink.channel_id.isnot(None),
                    )
                )
            ).scalars().all():
                links_by_channel.setdefault(link.channel_id, []).append(link)
        other_channels = []
        if include_channels:
            other_channels = list(
                (
                    await db.execute(
                        apply_channel_scope(
                            select(Channel).where(
                                Channel.user_id == tenant,
                                Channel.platform != "google_reviews",
                            ),
                            Channel.id,
                        )
                    )
                ).scalars().all()
            )

    lines = [
        "| Location | Channel id | Google location id | Status | Foodics branch | Public review link |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        links = links_by_channel.get(row.id, [])
        branch_text = ", ".join(
            f"{link.foodics_branch_name or link.foodics_branch_id} ({link.foodics_branch_id})"
            for link in links
        ) or "-"
        share_link = review_share_link_for_channel(row) or "-"
        lines.append(
            f"| {escape_cell(row.display_name or '-')} | {row.id} | "
            f"{escape_cell(metadata(row).get('location_id') or row.listing_key or '-')} | "
            f"{row.status} | {escape_cell(branch_text)} | "
            f"{escape_cell(share_link)} |"
        )
    if include_channels:
        lines.extend(["", "## Connected channels"])
        if other_channels:
            grouped: dict[str, list[str]] = {}
            for row in other_channels:
                grouped.setdefault(row.platform, []).append(row.status)
            for platform, statuses in sorted(grouped.items()):
                lines.append(
                    f"- {platform}: {len(statuses)} ({sum(1 for s in statuses if s == 'active')} active)"
                )
        else:
            lines.append("- none")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_reviews(
    location_id: str | None = None,
    limit: int = 20,
    max_rating: int | None = None,
    days: int | None = None,
    min_rating: int | None = None,
    replied: bool | None = None,
    sentiment: str | None = None,
    topic: str | None = None,
    query: str | None = None,
    cursor: str | None = None,
) -> str:
    """Recent Google reviews with filters, newest first, with their sentiment.

    Args:
        location_id: optional Google location id (from sayvors_list_locations)
            to narrow to one branch.
        limit: maximum reviews (1-100).
        max_rating: only reviews at or below this star rating (1-5).
        days: optional lookback window in days (1-365).
        min_rating: only reviews at or above this star rating (1-5).
        replied: optional reply-state filter.
        sentiment: optional positive, neutral or negative.
        topic: optional topic name substring filter.
        query: optional text search in review text.
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: date, stars, sentiment, replied, reviewer, quote,
        review id and deep link.
    """
    from ...analytics.models import ReviewInsight

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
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
            select(ReviewInsight).where(
                ReviewInsight.user_id == tenant,
                ReviewInsight.removed_at.is_(None),
            ),
            ReviewInsight.channel_id,
        )
        if channel_id:
            stmt = stmt.where(ReviewInsight.channel_id == channel_id)
        if max_rating is not None:
            stmt = stmt.where(ReviewInsight.rating <= max(1, min(int(max_rating), 5)))
        if min_rating is not None:
            stmt = stmt.where(ReviewInsight.rating >= max(1, min(int(min_rating), 5)))
        if days is not None:
            stmt = stmt.where(
                ReviewInsight.created_at >= now_utc() - timedelta(days=clamp_days(days, 30))
            )
        if replied is not None:
            stmt = stmt.where(ReviewInsight.replied.is_(replied))
        if sentiment:
            stmt = stmt.where(
                ReviewInsight.sentiment == sentiment.strip().lower()
            )
        if topic:
            needle = topic.strip().replace("%", "").replace("_", "")[:60]
            if needle:
                stmt = stmt.where(
                    cast(ReviewInsight.topics, String).ilike(f'%"{needle}%')
                )
        if query and query.strip():
            escaped = (
                query.strip()[:100]
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            stmt = stmt.where(ReviewInsight.review_text.ilike(f"%{escaped}%", escape="\\"))
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ReviewInsight.created_at < t,
                    and_(ReviewInsight.created_at == t, ReviewInsight.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ReviewInsight.created_at.desc(), ReviewInsight.id.desc()
                    ).limit(limit + 1)
                )
            ).scalars().all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    if not rows:
        return "No reviews match that filter."
    lines = [
        "| When | Stars | Sentiment | Replied | Reviewer | Quote | Review id |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        quote = short(row.review_text or "(no text)", 140)
        lines.append(
            f"| {_when(row.created_at)} | {row.rating} | {row.sentiment} | "
            f"{'yes' if row.replied else 'no'} | {escape_cell(row.reviewer_name or '-')} | "
            f"{quote} | {row.id} |"
        )
    lines.append("")
    lines.append("- Dashboard: /dashboard/reviews")
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1].created_at, rows[-1].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_reviews_summary(
    days: int = 30, location_id: str | None = None
) -> str:
    """Review health for a window: volume, rating, sentiment, recurring topics.

    Args:
        days: window length (1-365), ending today.
        location_id: optional Google location id to narrow to one branch.

    Returns:
        Markdown: totals, average rating and deltas vs the prior equal window,
        sentiment split, recurring topics and top problems.
    """
    from collections import Counter

    from ...analytics.models import ReviewInsight

    tenant = current_tenant()
    days = clamp_days(days, 30)
    now = now_utc()
    since = now - timedelta(days=days)
    prior_since = since - timedelta(days=days)
    location_name: str | None = None
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                message = no_location_message(location_id)
                return widget_text(
                    message,
                    {
                        "empty": True,
                        "reason": "no_location",
                        "days": days,
                        "message": message,
                        "links": {"dashboard": dashboard_url("/dashboard/reviews")},
                    },
                )
            channel_id = channel.id
            location_name = location_label(channel)
        base = [ReviewInsight.user_id == tenant, ReviewInsight.removed_at.is_(None)]
        allowed = allowed_channel_ids()
        if allowed is not None:
            base.append(ReviewInsight.channel_id.in_(sorted(allowed)))
        if channel_id:
            base.append(ReviewInsight.channel_id == channel_id)
        rows = list(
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
    if not rows:
        message = f"No reviews in the last {days} days."
        return widget_text(
            message,
            {
                "empty": True,
                "days": days,
                "total": 0,
                "location": location_name,
                "message": message,
                "links": {"dashboard": dashboard_url("/dashboard/reviews")},
            },
        )
    ratings = [r.rating for r in rows]
    replied = sum(1 for r in rows if r.replied)
    sentiment = Counter(r.sentiment or "neutral" for r in rows)
    topics: Counter = Counter()
    problems: Counter = Counter()
    for row in rows:
        for item in row.topics or []:
            name = str((item or {}).get("name") or "").strip()
            if name:
                topics[name] += 1
        for item in row.problems or []:
            name = str((item or {}).get("name") or "").strip()
            if name:
                problems[name] += 1
    top = "\n".join(f"- {name}: {count}" for name, count in topics.most_common(8)) or "- none tagged"
    lines = [
        f"# Reviews - last {days} days",
        f"- Reviews: {len(rows)}",
        f"- Average rating: {sum(ratings) / len(ratings):.2f} / 5",
        f"- Replied: {replied} ({round(replied * 100 / len(rows))}%)",
        f"- Sentiment: {sentiment.get('positive', 0)} positive, "
        f"{sentiment.get('neutral', 0)} neutral, {sentiment.get('negative', 0)} negative",
    ]
    if prior:
        prior_avg = sum(r.rating for r in prior) / len(prior)
        prior_reply = round(sum(1 for r in prior if r.replied) * 100 / len(prior))
        lines.append(
            f"- Vs prior {days} days: {len(rows) - len(prior):+d} reviews · "
            f"rating {prior_avg:.2f} → {sum(ratings) / len(ratings):.2f} · "
            f"reply rate {prior_reply}% → {round(replied * 100 / len(rows))}%"
        )
    else:
        lines.append(f"- Vs prior {days} days: no reviews in the comparison window")
    lines.extend(["", "## Recurring topics", top])
    if problems:
        lines.extend(["", "## Top problems"])
        lines.extend(
            f"- {name}: {count}" for name, count in problems.most_common(8)
        )
    prior_structured = None
    if prior:
        prior_structured = {
            "total": len(prior),
            "average_rating": round(sum(r.rating for r in prior) / len(prior), 2),
            "reply_rate_pct": round(
                sum(1 for r in prior if r.replied) * 100 / len(prior)
            ),
        }
    structured = {
        "days": days,
        "location": location_name,
        "total": len(rows),
        "average_rating": round(sum(ratings) / len(ratings), 2),
        "replied": replied,
        "reply_rate_pct": round(replied * 100 / len(rows)),
        "sentiment": {
            "positive": int(sentiment.get("positive", 0)),
            "neutral": int(sentiment.get("neutral", 0)),
            "negative": int(sentiment.get("negative", 0)),
        },
        "prior": prior_structured,
        "topics": [
            {"name": name, "count": count} for name, count in topics.most_common(8)
        ],
        "problems": [
            {"name": name, "count": count}
            for name, count in problems.most_common(8)
        ],
        "links": {"dashboard": dashboard_url("/dashboard/reviews")},
    }
    return widget_text("\n".join(lines), structured)


@register_read_tool
async def sayvors_list_tickets(
    status: str = "open",
    limit: int = 20,
    channel_id: str | None = None,
    severity: str | None = None,
    overdue_only: bool = False,
    cursor: str | None = None,
) -> str:
    """Support tickets (complaints with a branch and an SLA).

    Args:
        status: open (open + acknowledged), all, resolved or dismissed.
        limit: maximum rows (1-100).
        channel_id: optional channel/location filter.
        severity: optional critical, high, medium or low.
        overdue_only: only open/acknowledged tickets past their SLA.
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: severity, status, subject, SLA due, overdue flag,
        ticket id and channel.
    """
    from ...channels.models import Channel
    from ...tickets.models import Ticket

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(Ticket).where(Ticket.tenant_id == tenant), Ticket.channel_id
        )
        if status == "open":
            stmt = stmt.where(Ticket.status.in_(("open", "acknowledged")))
        elif status in ("resolved", "dismissed"):
            stmt = stmt.where(Ticket.status == status)
        if channel_id:
            stmt = stmt.where(Ticket.channel_id == channel_id)
        if severity:
            stmt = stmt.where(Ticket.severity == severity.strip().lower())
        if overdue_only:
            stmt = stmt.where(
                Ticket.status.in_(("open", "acknowledged")),
                Ticket.sla_due_at < now_utc(),
            )
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    Ticket.sla_due_at > t,
                    and_(Ticket.sla_due_at == t, Ticket.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(Ticket.sla_due_at.asc(), Ticket.id.desc()).limit(limit + 1)
                )
            ).scalars().all()
        )
        channel_rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(Channel).where(Channel.user_id == tenant),
                        Channel.id,
                    )
                )
            ).scalars().all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    if not rows:
        return f"No tickets ({status})."
    channel_names = {c.id: location_label(c) for c in channel_rows}
    now = now_utc()
    lines = [
        "| Severity | Status | Subject | SLA due | Overdue | Ticket id | Channel |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        due = row.sla_due_at
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        overdue = (
            "yes"
            if due is not None
            and row.status in ("open", "acknowledged")
            and due < now
            else "no"
        )
        lines.append(
            f"| {row.severity} | {row.status} | {escape_cell((row.subject or '-')[:80])} | "
            f"{_when(due)} | {overdue} | {row.id} | "
            f"{escape_cell(channel_names.get(row.channel_id, '-'))} |"
        )
    if has_more and rows:
        lines.append("")
        lines.append(f"- next_cursor: {cursor_for(rows[-1].sla_due_at, rows[-1].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_reports(
    limit: int = 10,
    location_id: str | None = None,
    month: str | None = None,
) -> str:
    """Archived monthly reports (per location and the all-locations portfolio).

    Args:
        limit: maximum rows (1-50), newest first.
        location_id: optional Google location id to narrow to one branch.
        month: optional YYYY-MM month filter.

    Returns:
        Markdown rows: month, version, what it covers, status, size, report id.
    """
    import re

    from ...channels.models import Channel
    from ...reports.models import LocationReport

    tenant = current_tenant()
    limit = clamp_int(limit, 10, 1, 50)
    month_start = None
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month.strip()):
            return "month must be in YYYY-MM format."
        try:
            month_start = datetime.strptime(month.strip(), "%Y-%m").date().replace(day=1)
        except ValueError:
            return "month must be in YYYY-MM format."
    async with session() as db:
        channel_id = None
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channel_id = channel.id
        stmt = apply_channel_scope(
            select(LocationReport).where(LocationReport.tenant_id == tenant),
            LocationReport.channel_id,
        )
        if channel_id:
            stmt = stmt.where(LocationReport.channel_id == channel_id)
        if month_start is not None:
            stmt = stmt.where(LocationReport.month == month_start)
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        LocationReport.month.desc(),
                        LocationReport.version.desc(),
                        LocationReport.created_at.desc(),
                    ).limit(limit)
                )
            ).scalars().all()
        )
        channel_ids = {r.channel_id for r in rows if r.channel_id != "all-locations"}
        names = {}
        if channel_ids:
            names = {
                c.id: location_label(c)
                for c in (
                    await db.execute(select(Channel).where(Channel.id.in_(channel_ids)))
                ).scalars().all()
            }
    if not rows:
        return "No monthly reports yet."
    lines = [
        "| Month | Version | Covers | Status | Size | Report id |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        if row.channel_id == "all-locations":
            covers = "All locations"
        else:
            covers = names.get(row.channel_id) or row.channel_id[:8]
        lines.append(
            f"| {row.month.isoformat()[:7] if row.month else '-'} | v{row.version} | "
            f"{escape_cell(covers)} | {row.status} | {_num(row.size_bytes)} B | {row.id} |"
        )
    return "\n".join(lines)

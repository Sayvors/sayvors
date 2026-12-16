"""Sayvors MCP server: the tenant's business data, read-only.

One server for every MCP client (ChatGPT connectors, Claude, Gemini, Siri
shortcuts, anything speaking MCP). The tenant comes from the bearer token
resolved by McpAuthMiddleware - never from a tool argument - and every tool
only READS: there is no write tool in this server by design, so a connected
assistant can analyse a business but cannot change it.

Tools return compact markdown: clients feed it to a model, so the format is
chosen for reading, with ids included where a follow-up call needs them.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from mcp.server import MCPServer

from .auth import current_tenant

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Sayvors gives you read-only access to one business's customer data: "
    "locations, Google reviews, review summaries, support tickets and monthly "
    "reports. For 'how many reviews do I have' or general business health, "
    "call sayvors_business_overview first (all-time totals plus the recent "
    "window). Use sayvors_business_facts for what the business is, then "
    "sayvors_list_locations for their ids. Never claim you changed anything "
    "- this server cannot write."
)

mcp = MCPServer("sayvors_mcp", instructions=INSTRUCTIONS)


def _session():
    from ...database import async_session

    return async_session()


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


@mcp.tool()
async def sayvors_business_facts(topic: str | None = None) -> str:
    """What this business is: profile, hours, contact, services, locations.

    Args:
        topic: optional slice - hours, locations, website, contact, services,
            details, team, owner, all. Omit for the operational core.

    Returns:
        Markdown facts, or a clear note when nothing is stored yet.
    """
    tenant = current_tenant()
    async with _session() as db:
        from ..profile.facts_store import get_facts, render_core
        from ..profile.facts_tool import render_topic

        facts = await get_facts(db, tenant)
        if not facts:
            return "No business facts are stored yet for this workspace."
        if topic:
            slice_text = render_topic(facts, topic.strip().lower())
            if not slice_text:
                return (
                    f"No '{topic}' facts are stored. Try: hours, locations, "
                    "website, contact, services, details, team, owner, all."
                )
            return f"# Business facts - {topic}\n{slice_text}"
        return f"# Business facts\n{render_core(facts)}"


@mcp.tool()
async def sayvors_business_overview(period_days: int = 30) -> str:
    """Business health at a glance: total and recent reviews, rating, replies, tickets.

    Args:
        period_days: recent window length in days (1-365), ending today.

    Returns:
        Markdown: all-time review count and average rating, reply rate, recent
        review count and average, open/overdue ticket counts, and a per-location
        review table.
    """
    tenant = current_tenant()
    period_days = max(1, min(int(period_days), 365))
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=period_days)
    async with _session() as db:
        from sqlalchemy import case, func, select

        from ..analytics.models import ReviewInsight
        from ..channels.models import Channel
        from ..profile.facts_store import get_facts
        from ..tickets.models import Ticket

        facts = await get_facts(db, tenant)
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
                select(
                    func.count(ReviewInsight.id),
                    func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                    func.coalesce(
                        func.sum(
                            case((ReviewInsight.replied.is_(True), 1), else_=0)
                        ),
                        0,
                    ),
                ).where(*base_filters)
            )
        ).one()
        recent, recent_average = (
            await db.execute(
                select(
                    func.count(ReviewInsight.id),
                    func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                ).where(*base_filters, ReviewInsight.created_at >= since)
            )
        ).one()
        channels = (
            await db.execute(
                select(Channel)
                .where(Channel.user_id == tenant, Channel.platform == "google_reviews")
                .order_by(Channel.created_at)
            )
        ).scalars().all()
        open_tickets, overdue = (
            await db.execute(
                select(
                    func.count(Ticket.id),
                    func.coalesce(
                        func.sum(case((Ticket.sla_due_at < now, 1), else_=0)), 0
                    ),
                ).where(
                    Ticket.tenant_id == tenant,
                    Ticket.status.in_(("open", "acknowledged")),
                )
            )
        ).one()
        per_location = (
            await db.execute(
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
                .group_by(ReviewInsight.channel_id)
            )
        ).all()
        names = {
            c.id: c.display_name or c.listing_key or c.id for c in channels
        }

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
        ordered = sorted(
            per_location, key=lambda row: (-int(row[1]), str(row[0]))
        )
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


@mcp.tool()
async def sayvors_list_locations(limit: int = 25) -> str:
    """The business's connected Google locations, with the ids other tools use.

    Args:
        limit: maximum rows (1-100).

    Returns:
        A markdown table: location name, channel id, Google location id, status.
    """
    tenant = current_tenant()
    limit = max(1, min(int(limit), 100))
    async with _session() as db:
        from sqlalchemy import select

        from ..channels.models import Channel

        rows = (
            await db.execute(
                select(Channel)
                .where(Channel.user_id == tenant, Channel.platform == "google_reviews")
                .order_by(Channel.created_at)
                .limit(limit)
            )
        ).scalars().all()
    if not rows:
        return "No Google locations are connected in this workspace."
    lines = ["| Location | Channel id | Google location id | Status |", "|---|---|---|---|"]
    for row in rows:
        try:
            meta = json.loads(row.metadata_json or "{}")
        except ValueError:
            meta = {}
        lines.append(
            f"| {row.display_name or '-'} | {row.id} | {meta.get('location_id') or row.listing_key or '-'} | {row.status} |"
        )
    return "\n".join(lines)


@mcp.tool()
async def sayvors_list_reviews(
    location_id: str | None = None,
    limit: int = 20,
    max_rating: int | None = None,
) -> str:
    """Recent Google reviews, newest first, with their sentiment.

    Args:
        location_id: optional Google location id (from sayvors_list_locations)
            to narrow to one branch.
        limit: maximum reviews (1-100).
        max_rating: only reviews at or below this star rating (1-5) - use 2 for
            complaints worth acting on.

    Returns:
        Markdown rows: date, stars, sentiment, replied, a short quote.
    """
    tenant = current_tenant()
    limit = max(1, min(int(limit), 100))
    async with _session() as db:
        from sqlalchemy import select

        from ..analytics.models import ReviewInsight
        from ..channels.models import Channel

        stmt = select(ReviewInsight).where(ReviewInsight.user_id == tenant)
        if location_id:
            channel = (
                await db.execute(
                    select(Channel.id).where(
                        Channel.user_id == tenant,
                        Channel.platform == "google_reviews",
                        Channel.listing_key == location_id,
                    )
                )
            ).scalar_one_or_none()
            if channel is None:
                # Try matching the metadata location id of each branch.
                channels = (
                    await db.execute(
                        select(Channel).where(
                            Channel.user_id == tenant,
                            Channel.platform == "google_reviews",
                        )
                    )
                ).scalars().all()
                for ch in channels:
                    try:
                        if str(json.loads(ch.metadata_json or "{}").get("location_id")) == location_id:
                            channel = ch.id
                            break
                    except ValueError:
                        continue
            if channel is None:
                return f"No location '{location_id}' in this workspace. Use sayvors_list_locations."
            stmt = stmt.where(ReviewInsight.channel_id == channel)
        if max_rating is not None:
            stmt = stmt.where(ReviewInsight.rating <= max(1, min(int(max_rating), 5)))
        rows = (
            await db.execute(stmt.order_by(ReviewInsight.created_at.desc()).limit(limit))
        ).scalars().all()
    if not rows:
        return "No reviews match that filter."
    lines = ["| When | Stars | Sentiment | Replied | Reviewer | Quote |", "|---|---|---|---|---|---|"]
    for row in rows:
        quote = (row.review_text or "").replace("|", "/").replace("\n", " ")[:140]
        lines.append(
            f"| {_when(row.created_at)} | {row.rating} | {row.sentiment} | "
            f"{'yes' if row.replied else 'no'} | {row.reviewer_name or '-'} | {quote} |"
        )
    return "\n".join(lines)


@mcp.tool()
async def sayvors_reviews_summary(days: int = 30) -> str:
    """Review health for a window: volume, rating, sentiment, recurring topics.

    Args:
        days: window length (1-365), ending today.

    Returns:
        Markdown: totals, the sentiment split, and the top topics with their
        sentiment - the one-glance answer to "how are we doing".
    """
    tenant = current_tenant()
    days = max(1, min(int(days), 365))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    async with _session() as db:
        from collections import Counter

        from sqlalchemy import select

        from ..analytics.models import ReviewInsight

        rows = (
            await db.execute(
                select(ReviewInsight).where(
                    ReviewInsight.user_id == tenant,
                    ReviewInsight.created_at >= since,
                )
            )
        ).scalars().all()
    if not rows:
        return f"No reviews in the last {days} days."
    ratings = [r.rating for r in rows]
    replied = sum(1 for r in rows if r.replied)
    sentiment = Counter(r.sentiment or "neutral" for r in rows)
    topics: Counter = Counter()
    for row in rows:
        for item in row.topics or []:
            name = str((item or {}).get("name") or "").strip()
            if name:
                topics[name] += 1
    top = "\n".join(f"- {name}: {count}" for name, count in topics.most_common(8)) or "- none tagged"
    return "\n".join([
        f"# Reviews - last {days} days",
        f"- Reviews: {len(rows)}",
        f"- Average rating: {sum(ratings) / len(ratings):.2f} / 5",
        f"- Replied: {replied} ({round(replied * 100 / len(rows))}%)",
        f"- Sentiment: {sentiment.get('positive', 0)} positive, "
        f"{sentiment.get('neutral', 0)} neutral, {sentiment.get('negative', 0)} negative",
        "",
        "## Recurring topics",
        top,
    ])


@mcp.tool()
async def sayvors_list_tickets(status: str = "open", limit: int = 20) -> str:
    """Support tickets (complaints with a branch and an SLA).

    Args:
        status: open (open + acknowledged), all, resolved or dismissed.
        limit: maximum rows (1-100).

    Returns:
        Markdown rows: severity, status, subject, SLA due, overdue flag.
    """
    tenant = current_tenant()
    limit = max(1, min(int(limit), 100))
    async with _session() as db:
        from sqlalchemy import select

        from ..tickets.models import Ticket

        stmt = select(Ticket).where(Ticket.tenant_id == tenant)
        if status == "open":
            stmt = stmt.where(Ticket.status.in_(("open", "acknowledged")))
        elif status in ("resolved", "dismissed"):
            stmt = stmt.where(Ticket.status == status)
        rows = (
            await db.execute(stmt.order_by(Ticket.sla_due_at).limit(limit))
        ).scalars().all()
    if not rows:
        return f"No tickets ({status})."
    now = datetime.now(timezone.utc)
    lines = ["| Severity | Status | Subject | SLA due | Overdue |", "|---|---|---|---|---|"]
    for row in rows:
        due = row.sla_due_at
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        overdue = "yes" if due is not None and row.status in ("open", "acknowledged") and due < now else "no"
        lines.append(
            f"| {row.severity} | {row.status} | {(row.subject or '-')[:80]} | {_when(due)} | {overdue} |"
        )
    return "\n".join(lines)


@mcp.tool()
async def sayvors_list_reports(limit: int = 10) -> str:
    """Archived monthly reports (per location and the all-locations portfolio).

    Args:
        limit: maximum rows (1-50), newest first.

    Returns:
        Markdown rows: month, version, what it covers, status, size.
    """
    tenant = current_tenant()
    limit = max(1, min(int(limit), 50))
    async with _session() as db:
        from sqlalchemy import select

        from ..reports.models import LocationReport

        rows = (
            await db.execute(
                select(LocationReport)
                .where(LocationReport.tenant_id == tenant)
                .order_by(LocationReport.month.desc(), LocationReport.version.desc())
                .limit(limit)
            )
        ).scalars().all()
    if not rows:
        return "No monthly reports yet."
    lines = ["| Month | Version | Covers | Status | Size |", "|---|---|---|---|---|"]
    for row in rows:
        covers = "All locations" if row.channel_id == "all-locations" else row.channel_id[:8]
        lines.append(
            f"| {row.month.isoformat()[:7] if row.month else '-'} | v{row.version} | "
            f"{covers} | {row.status} | {_num(row.size_bytes)} B |"
        )
    return "\n".join(lines)


class McpPathAliasMiddleware:
    """Serve ``/api/v1/mcp`` exactly like ``/api/v1/mcp/`` without a 307.

    MCP clients POST JSON-RPC to the configured server URL; a redirect can
    drop the method, body or Authorization header. Rewriting the exact path
    before routing keeps both forms working.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path") == "/api/v1/mcp":
            scope = dict(scope)
            scope["path"] = "/api/v1/mcp/"
        await self.app(scope, receive, send)


def build_app():
    """The ASGI app to mount: Streamable HTTP, stateless, behind our auth."""
    from .auth import McpAuthMiddleware
    from mcp.server.transport_security import TransportSecuritySettings

    inner = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        # The public host is the API's own domain; DNS-rebinding protection is
        # for localhost-style servers, and our auth gate is the real control.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
    )
    return McpAuthMiddleware(inner)


def session_lifespan():
    """The MCP session manager's lifespan context.

    FastAPI does not run the lifespan of a mounted ASGI app, so the API's own
    lifespan enters this one around its yield.
    """
    return mcp.session_manager.run()

"""MCP resources: stable tenant-scoped context for AI clients and Apps.

Resources reuse the same auth context, read scope and audit/rate-limit guarded
tools as the rest of the server, or query only tenant-scoped stored rows. JSON
resources include absolute dashboard deep links so clients can send users back
to the exact Sayvors screen.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from mcp.server.mcpserver.exceptions import ResourceError
from sqlalchemy import select

from .auth import current_scopes, current_tenant
from .constants import READ_SCOPE
from .instance import mcp
from .links import dashboard_links, dashboard_url
from .scope import (
    allowed_channel_ids,
    apply_channel_scope,
    is_channel_allowed,
    resolve_target_channel_id,
)
from .skills import SKILLS, skill_markdown, skills_index_markdown


def _require_read() -> str:
    tenant = current_tenant()
    if READ_SCOPE not in current_scopes():
        raise ResourceError(
            "Permission denied: reading Sayvors MCP resources requires scope "
            "'sayvors:read'."
        )
    return tenant


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


@mcp.resource(
    "sayvors://facts",
    name="business_facts",
    title="Business facts",
    description="Tenant business profile, services, locations, hours and contact facts.",
    mime_type="text/markdown",
)
async def resource_facts() -> str:
    _require_read()
    from .tools.overview import sayvors_business_facts

    return await sayvors_business_facts()


@mcp.resource(
    "sayvors://locations",
    name="locations",
    title="Locations",
    description="Google locations and connected channels with ids for follow-up tools.",
    mime_type="text/markdown",
)
async def resource_locations() -> str:
    _require_read()
    from .tools.overview import sayvors_list_locations

    return await sayvors_list_locations()


@mcp.resource(
    "sayvors://today-brief",
    name="today_brief",
    title="Today brief",
    description="What needs attention today: reviews, approvals, tickets, inbox and failed sends.",
    mime_type="text/markdown",
)
async def resource_today_brief() -> str:
    _require_read()
    from .tools.locations import sayvors_today_brief

    return await sayvors_today_brief(since_hours=24)


@mcp.resource(
    "sayvors://reviews/recent",
    name="recent_reviews",
    title="Recent reviews",
    description="Recent Google reviews with ratings, reply state and ids.",
    mime_type="text/markdown",
)
async def resource_recent_reviews() -> str:
    _require_read()
    from .tools.overview import sayvors_list_reviews

    return await sayvors_list_reviews(days=30, limit=10)


@mcp.resource(
    "sayvors://social/inbox",
    name="social_inbox",
    title="Social & inbox summary",
    description="Recent messaging, comments, mentions, unanswered conversations and leads.",
    mime_type="text/markdown",
)
async def resource_social_inbox() -> str:
    _require_read()
    from .tools.inbox import sayvors_inbox_summary

    return await sayvors_inbox_summary(days=7)


@mcp.resource(
    "sayvors://reports/latest",
    name="latest_reports",
    title="Latest reports",
    description="Latest archived monthly location and portfolio reports with links.",
    mime_type="text/markdown",
)
async def resource_latest_reports() -> str:
    _require_read()
    from .tools.overview import sayvors_list_reports

    return await sayvors_list_reports(limit=5)


@mcp.resource(
    "sayvors://guard/changes",
    name="guard_changes",
    title="Guard changes",
    description="Recent Google Business Profile field changes and restore eligibility.",
    mime_type="text/markdown",
)
async def resource_guard_changes() -> str:
    _require_read()
    from .tools.guard import sayvors_list_guard_changes

    return await sayvors_list_guard_changes(days=30, limit=50)


@mcp.resource(
    "sayvors://guard/performance",
    name="guard_performance",
    title="Guard performance history",
    description="Structured 30-day daily Google performance trend for all locations.",
    mime_type="application/json",
)
async def resource_guard_performance() -> str:
    tenant = _require_read()
    if allowed_channel_ids() is not None:
        raise ResourceError(
            "Location-restricted MCP connection cannot read workspace-wide Guard "
            "performance. Use sayvors_guard_performance_history with an allowed location_id."
        )
    from ..guard import service as guard_service
    from .tools.common import session

    async with session() as db:
        data = await guard_service.performance_history(db, tenant, days=30)
    return _json(data)


@mcp.resource(
    "sayvors://approvals",
    name="pending_approvals",
    title="Pending approvals",
    description="Pending MCP draft/action approval requests with dashboard links.",
    mime_type="application/json",
)
async def resource_pending_approvals() -> str:
    tenant = _require_read()
    from .approvals import KIND_LABELS, decode_payload
    from .models import McpApprovalRequest
    from .tools.common import session

    async with session() as db:
        rows = list(
            (
                await db.execute(
                    select(McpApprovalRequest)
                    .where(
                        McpApprovalRequest.tenant_id == tenant,
                        McpApprovalRequest.status == "pending",
                    )
                    .order_by(McpApprovalRequest.created_at.desc())
                    .limit(100)
                )
            ).scalars().all()
        )
        scoped = allowed_channel_ids() is not None
        if scoped:
            visible_rows = []
            for row in rows:
                channel_id = await resolve_target_channel_id(
                    db, tenant, row.target or {}
                )
                if channel_id and is_channel_allowed(channel_id):
                    visible_rows.append(row)
                if len(visible_rows) >= 25:
                    break
            rows = visible_rows
        else:
            rows = rows[:25]
    items = []
    for row in rows:
        payload = decode_payload(row.payload_encrypted)
        items.append(
            {
                "id": row.id,
                "kind": row.kind,
                "kind_label": KIND_LABELS.get(row.kind, row.kind),
                "title": payload.get("title") or KIND_LABELS.get(row.kind, row.kind),
                "status": row.status,
                "executable": row.execution_kind is not None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "approval_url": dashboard_url(f"/dashboard/approvals/{row.id}"),
            }
        )
    return _json(
        {
            "count": len(items),
            "items": items,
            "approvals_url": dashboard_url("/dashboard/approvals"),
        }
    )


@mcp.resource(
    "sayvors://rank-grid/latest",
    name="latest_rank_grid",
    title="Latest rank grid",
    description="Latest stored local rank-grid runs with summarized points for heatmap rendering.",
    mime_type="application/json",
)
async def resource_latest_rank_grid() -> str:
    tenant = _require_read()
    from ..local_rank.models import LocalRankRun
    from .tools.common import session

    async with session() as db:
        rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(LocalRankRun)
                        .where(LocalRankRun.tenant_id == tenant)
                        .order_by(LocalRankRun.created_at.desc())
                        .limit(3),
                        LocalRankRun.channel_id,
                    )
                )
            ).scalars().all()
        )
    items = []
    for row in rows:
        points = []
        for point in (row.points or [])[:100]:
            if not isinstance(point, dict):
                continue
            points.append(
                {
                    "row": point.get("row"),
                    "col": point.get("col"),
                    "rank": point.get("rank"),
                    "found": point.get("found"),
                }
            )
        items.append(
            {
                "id": row.id,
                "channel_id": row.channel_id,
                "keyword": row.keyword,
                "grid_size": row.grid_size,
                "radius_m": row.radius_m,
                "avg_rank": row.avg_rank,
                "top3_share": row.top3_share,
                "found_share": row.found_share,
                "status": row.status,
                "source": row.source,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "points": points,
                "dashboard_url": dashboard_url("/dashboard/local-rank"),
            }
        )
    return _json(
        {
            "count": len(items),
            "items": items,
            "dashboard_url": dashboard_url("/dashboard/local-rank"),
            "as_of": datetime.now(timezone.utc).isoformat(),
        }
    )


@mcp.resource(
    "sayvors://links",
    name="dashboard_links",
    title="Dashboard deep links",
    description="Absolute Sayvors dashboard, approvals, settings and documentation links.",
    mime_type="application/json",
)
async def resource_links() -> str:
    _require_read()
    return _json(dashboard_links())


@mcp.resource(
    "sayvors://skills",
    name="skills",
    title="MCP skills index",
    description="Index of reusable Sayvors MCP operating playbooks.",
    mime_type="text/markdown",
)
async def resource_skills_index() -> str:
    _require_read()
    return skills_index_markdown()


@mcp.resource(
    "sayvors://skills/{slug}",
    name="skill",
    title="MCP skill",
    description="One reusable operating playbook as SKILL.md (for example weekly_business_review).",
    mime_type="text/markdown",
)
async def resource_skill(slug: str) -> str:
    _require_read()
    if slug not in SKILLS:
        raise ResourceError(
            f"Unknown Sayvors skill '{slug}'. Read sayvors://skills for the index."
        )
    return skill_markdown(slug)


RESOURCE_URIS: tuple[str, ...] = (
    "sayvors://facts",
    "sayvors://locations",
    "sayvors://today-brief",
    "sayvors://reviews/recent",
    "sayvors://social/inbox",
    "sayvors://reports/latest",
    "sayvors://guard/changes",
    "sayvors://guard/performance",
    "sayvors://approvals",
    "sayvors://rank-grid/latest",
    "sayvors://links",
    "sayvors://skills",
)

__all__ = ["RESOURCE_URIS", "resource_links"]

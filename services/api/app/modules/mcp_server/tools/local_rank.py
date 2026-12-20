"""MCP tools for local geo-grid rank tracking.

Reads stored runs only (bounded) and exposes an approval-gated scan request
through the shared MCP approval executor. Scan execution re-runs the same
monthly request-cap gate as the web route and respects workspace Auto Pilot
when the Local rank scans feature area is enabled.
"""
from __future__ import annotations

import json

from ....config import settings
from ..auth import current_tenant
from ..links import dashboard_url
from ..scope import apply_channel_scope
from ..tooling import register_publish_request_tool, register_read_tool
from ..widgets import widget_text
from .actions import _action_markdown, _create_action
from .common import (
    as_of_line,
    clamp_int,
    location_label,
    no_location_message,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


def _grid_display(run) -> list[str]:
    try:
        n = int(run.grid_size or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0 or n > 15:
        return []
    cells: list[list[str]] = [["-" for _ in range(n)] for _ in range(n)]
    for point in run.points or []:
        if not isinstance(point, dict):
            continue
        try:
            row = int(point.get("row"))
            col = int(point.get("col"))
        except (TypeError, ValueError):
            continue
        if not (0 <= row < n and 0 <= col < n):
            continue
        if point.get("error"):
            cells[row][col] = "x"
        elif point.get("rank"):
            cells[row][col] = str(int(point["rank"]))
        else:
            cells[row][col] = "-"
    lines = [
        "Grid ranks (row 0 north, col 0 west; `-` not in top 20, `x` failed):",
        "```",
    ]
    for row in cells:
        lines.append(" ".join(f"{cell:>2}" for cell in row))
    lines.append("```")
    return lines


def _run_line(run, *, name: str = "") -> list[str]:
    avg = f"{run.avg_rank:.2f}" if run.avg_rank is not None else "-"
    top3 = f"{round(float(run.top3_share or 0) * 100, 1)}%"
    found = f"{round(float(run.found_share or 0) * 100, 1)}%"
    lines = [
        f"# Local rank grid — {short(name or run.channel_id, 80)}",
        as_of_line(),
        f"- Run id: {run.id} · Status: {run.status} · Source: {run.source}",
        f"- Keyword: {short(run.keyword, 120)} · Grid: {run.grid_size}x{run.grid_size} · Radius: {run.radius_m} m",
        f"- Average rank: {avg} · Top-3 share: {top3} · Found share: {found}",
        f"- Created: {when(run.created_at)} · Cost: {run.cost_requests} request(s)",
        f"- Dashboard: {dashboard_url('/dashboard/local-rank')}",
    ]
    matrix = _grid_display(run)
    if matrix:
        lines.extend(["", *matrix])
    if run.competitors:
        lines.extend(["", "## Competitors tracked on this grid"])
        for competitor in (run.competitors or [])[:5]:
            if isinstance(competitor, dict):
                lines.append(
                    f"- {short(competitor.get('name') or competitor.get('place_id') or '-', 80)}"
                )
    return lines


def _widget_payload(run, *, name: str = "") -> dict:
    """Bounded structured grid data for the MCP Apps rank-grid heatmap."""
    try:
        n = int(run.grid_size or 0)
    except (TypeError, ValueError):
        n = 0
    valid_grid = 1 <= n <= 15
    points = []
    if valid_grid:
        for point in run.points or []:
            if not isinstance(point, dict):
                continue
            try:
                row = int(point.get("row"))
                col = int(point.get("col"))
            except (TypeError, ValueError):
                continue
            if not (0 <= row < n and 0 <= col < n):
                continue
            raw_rank = point.get("rank")
            try:
                rank = int(raw_rank) if raw_rank is not None else None
            except (TypeError, ValueError):
                rank = None
            points.append(
                {
                    "row": row,
                    "col": col,
                    "rank": rank,
                    "found": bool(point.get("found"))
                    if point.get("found") is not None
                    else rank is not None,
                    "error": bool(point.get("error")),
                }
            )
    competitors = []
    for competitor in (run.competitors or [])[:5]:
        if isinstance(competitor, dict):
            label = competitor.get("name") or competitor.get("place_id")
        else:
            label = competitor
        if label:
            competitors.append(short(label, 80))
    return {
        "run_id": run.id,
        "channel_id": run.channel_id,
        "location": short(name or run.channel_id, 80),
        "keyword": short(run.keyword, 120),
        "status": run.status,
        "source": run.source,
        "grid_size": n if valid_grid else 0,
        "radius_m": int(run.radius_m) if run.radius_m is not None else None,
        "avg_rank": round(float(run.avg_rank), 2) if run.avg_rank is not None else None,
        "top3_share": round(float(run.top3_share or 0) * 100, 1),
        "found_share": round(float(run.found_share or 0) * 100, 1),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "cost_requests": int(run.cost_requests or 0),
        "points": points,
        "competitors": competitors,
        "links": {"dashboard": dashboard_url("/dashboard/local-rank")},
    }


@register_read_tool
async def sayvors_local_rank_latest(
    location_id: str | None = None,
    keyword: str | None = None,
) -> str:
    """Latest stored local rank-grid run for one location or the workspace.

    Args:
        location_id: optional Google location id, channel id or listing key.
        keyword: optional keyword filter.

    Returns:
        Markdown summary of the latest run with average rank, top-3/found
        shares, a compact rank grid and the local-rank dashboard link.
    """
    from ...local_rank import service as local_rank_service
    from ...local_rank.models import LocalRankRun
    from sqlalchemy import select

    tenant = current_tenant()
    clean_keyword = str(keyword or "").strip()[:120] or None
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                message = no_location_message(location_id)
                return widget_text(
                    message,
                    {
                        "empty": True,
                        "message": message,
                        "links": {"dashboard": dashboard_url("/dashboard/local-rank")},
                    },
                )
            runs = await local_rank_service.list_runs(
                db,
                tenant,
                channel.id,
                keyword=clean_keyword,
                limit=1,
            )
            run = runs[0] if runs else None
            name = location_label(channel)
        else:
            stmt = apply_channel_scope(
                select(LocalRankRun).where(LocalRankRun.tenant_id == tenant),
                LocalRankRun.channel_id,
            )
            if clean_keyword:
                stmt = stmt.where(LocalRankRun.keyword == clean_keyword)
            run = (
                await db.execute(
                    stmt.order_by(LocalRankRun.created_at.desc()).limit(1)
                )
            ).scalar_one_or_none()
            name = ""
    if run is None:
        message = (
            "No local rank-grid runs are stored yet for this scope. "
            "Request a scan with sayvors_request_local_rank_scan or run one at "
            f"{dashboard_url('/dashboard/local-rank')}."
        )
        return widget_text(
            message,
            {
                "empty": True,
                "message": message,
                "links": {"dashboard": dashboard_url("/dashboard/local-rank")},
            },
        )
    return widget_text(
        "\n".join(_run_line(run, name=name)),
        _widget_payload(run, name=name),
    )


@register_read_tool
async def sayvors_list_local_rank_runs(
    location_id: str | None = None,
    keyword: str | None = None,
    limit: int = 20,
) -> str:
    """List stored local rank-grid runs for one location or the workspace.

    Args:
        location_id: optional Google location id, channel id or listing key.
        keyword: optional keyword filter.
        limit: maximum rows (1-50).

    Returns:
        Markdown table of recent runs with keyword, grid size, average rank,
        top-3/found shares and status.
    """
    from ...channels.models import Channel
    from ...local_rank import service as local_rank_service
    from ...local_rank.models import LocalRankRun
    from sqlalchemy import select

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 50)
    clean_keyword = str(keyword or "").strip()[:120] or None
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            runs = await local_rank_service.list_runs(
                db,
                tenant,
                channel.id,
                keyword=clean_keyword,
                limit=limit,
            )
            names = {channel.id: location_label(channel)}
        else:
            stmt = apply_channel_scope(
                select(LocalRankRun).where(LocalRankRun.tenant_id == tenant),
                LocalRankRun.channel_id,
            )
            if clean_keyword:
                stmt = stmt.where(LocalRankRun.keyword == clean_keyword)
            runs = list(
                (
                    await db.execute(
                        stmt.order_by(LocalRankRun.created_at.desc()).limit(limit)
                    )
                ).scalars().all()
            )
            channel_ids = sorted({run.channel_id for run in runs})
            names = {}
            if channel_ids:
                rows = (
                    await db.execute(
                        select(Channel).where(
                            Channel.user_id == tenant,
                            Channel.id.in_(channel_ids),
                        )
                    )
                ).scalars().all()
                names = {
                    row.id: (row.display_name or row.listing_key or row.id)
                    for row in rows
                }
        month_requests = await local_rank_service.month_requests(db, tenant)
    if not runs:
        return (
            "No local rank-grid runs found. Request one with "
            "sayvors_request_local_rank_scan or open "
            f"{dashboard_url('/dashboard/local-rank')}."
        )
    lines = [
        "# Local rank-grid runs",
        as_of_line(),
        f"- Rows: {len(runs)} · Month searches used: {month_requests}"
        f" · Dashboard: {dashboard_url('/dashboard/local-rank')}",
        "",
    ]
    lines.extend(
        table(
            [
                "run id",
                "when",
                "location",
                "keyword",
                "grid",
                "avg rank",
                "top3",
                "found",
                "status",
            ],
            [
                [
                    run.id,
                    when(run.created_at),
                    short(names.get(run.channel_id, run.channel_id), 40),
                    short(run.keyword, 40),
                    f"{run.grid_size}x{run.grid_size}",
                    f"{run.avg_rank:.2f}" if run.avg_rank is not None else "-",
                    f"{round(float(run.top3_share or 0) * 100, 1)}%",
                    f"{round(float(run.found_share or 0) * 100, 1)}%",
                    run.status,
                ]
                for run in runs
            ],
        )
    )
    return "\n".join(lines)


@register_publish_request_tool
async def sayvors_request_local_rank_scan(
    location_id: str,
    keyword: str,
    grid_size: int = 5,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to run one paid local rank-grid scan.

    Args:
        location_id: Google location id, channel id or listing key.
        keyword: search keyword to test from each grid point (max 120 chars).
        grid_size: grid side length, 3, 5 or 7 (default 5).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id, approval link and status. Nothing is scanned
        until a human with channels.edit approves (or workspace Auto Pilot is
        enabled for Local rank scans). The monthly request cap is re-checked
        both here and again at execution.
    """
    from ...channels.models import Channel
    from ...local_rank import service as local_rank_service

    tenant = current_tenant()
    clean_keyword = str(keyword or "").strip()[:120]
    if not clean_keyword:
        return "A keyword is required."
    try:
        grid = int(grid_size)
    except (TypeError, ValueError):
        return f"grid_size must be one of {list(local_rank_service.GRID_SIZES)}."
    if grid not in local_rank_service.GRID_SIZES:
        return f"grid_size must be one of {list(local_rank_service.GRID_SIZES)}."
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if not isinstance(channel, Channel) or channel.platform != "google_reviews":
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google first."
            )
        try:
            meta = json.loads(channel.metadata_json or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict) or not str(meta.get("place_id") or "").strip():
            return (
                "This location has no Google place id; reconnect Google before "
                "requesting a rank-grid scan."
            )
        cost = grid * grid
        limit = int(getattr(settings, "LOCAL_RANK_MONTHLY_REQUESTS", 500) or 0)
        used = await local_rank_service.month_requests(db, tenant)
        if limit > 0 and used + cost > limit:
            return (
                f"This month's rank-grid limit ({limit} searches) is reached "
                f"({used} used; this scan needs {cost}). Requesting fewer grid "
                "points or waiting for next month's reset may help."
            )
        label = location_label(channel)
        listing_id = str(
            meta.get("location_id") or channel.platform_user_id or channel.listing_key or channel.id
        )
        payload = {
            "title": f"Run local rank grid — {short(label, 60)} · {short(clean_keyword, 60)}",
            "text": (
                f"Run a {grid}x{grid} local rank-grid scan for {label}.\n"
                f"- Keyword: {clean_keyword}\n"
                f"- Cost: up to {cost} Google Places searches\n"
                f"- Monthly usage before approval: {used}/{limit if limit > 0 else 'unlimited'}"
            ),
            "keyword": clean_keyword,
            "grid_size": grid,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}",
                "Runs are stored in Sayvors and shown at /dashboard/local-rank.",
            ],
            "warnings": [
                "Nothing has run yet. Approving spends up to the stated number of Places searches and records one scan.",
                "The monthly rank-grid cap is re-checked at execution; a cap failure is shown on the approval row.",
                "Search coverage depends on the configured Google Places key or free fallback provider.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="local_rank_scan",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

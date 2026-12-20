"""MCP chart creation: deterministic server-rendered visuals + stored PNG.

One tool, ``sayvors_create_chart``, accepts either a curated Sayvors dataset
(authoritative tenant-scoped data) or an explicit bounded data object supplied
by the model from earlier tool results. The renderer owns the visual style and
the tool returns an inline PNG + Markdown fallback + signed download URL.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from ..auth import current_tenant
from ..chart_store import store_chart_artifact
from ..charts import (
    BAD,
    GOOD,
    HEIGHT,
    WIDTH,
    ChartData,
    ChartError,
    parse_chart_data,
    render_chart,
)
from ..links import dashboard_url
from ..scope import apply_channel_scope
from ..tooling import ImageText, register_image_read_tool
from .common import (
    clamp_days,
    location_label,
    no_location_message,
    now_utc,
    resolve_google_channel,
    session,
)

logger = logging.getLogger(__name__)

CURATED_DATASETS = (
    "google_performance",
    "reviews_over_time",
    "review_sentiment",
    "tickets_by_status",
    "location_comparison",
    "local_rank_grid",
)

DATASET_DASHBOARD = {
    "google_performance": "/dashboard/analytics",
    "reviews_over_time": "/dashboard/reviews",
    "review_sentiment": "/dashboard/reviews",
    "tickets_by_status": "/dashboard/tickets",
    "location_comparison": "/dashboard/analytics",
    "local_rank_grid": "/dashboard/local-rank",
}


def _sanitize_options(raw: dict | None) -> dict:
    return raw if isinstance(raw, dict) else {}


async def _google_channels(db, tenant: str, location_id: str | None):
    from ...channels.models import Channel

    if location_id:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            raise ChartError(no_location_message(location_id))
        return [channel]
    rows = list(
        (
            await db.execute(
                apply_channel_scope(
                    select(Channel)
                    .where(
                        Channel.user_id == tenant,
                        Channel.platform == "google_reviews",
                    )
                    .order_by(Channel.created_at)
                    .limit(25),
                    Channel.id,
                )
            )
        ).scalars().all()
    )
    if not rows:
        raise ChartError(
            "No Google locations are connected in this workspace or this "
            "connection's location scope."
        )
    return rows


def _scope_label(channels: list, location_id: str | None) -> str:
    if location_id and len(channels) == 1:
        return location_label(channels[0])
    if len(channels) == 1:
        return location_label(channels[0])
    return f"{len(channels)} Google locations"


async def _load_google_performance(db, tenant: str, *, location_id, days, metric):
    from ...analytics.models import LocationDailyMetric

    days = clamp_days(days, 30, high=180)
    channels = await _google_channels(db, tenant, location_id)
    ids = [c.id for c in channels]
    today = now_utc().date()
    start = today - timedelta(days=days - 1)
    rows = list(
        (
            await db.execute(
                select(LocationDailyMetric).where(
                    LocationDailyMetric.channel_id.in_(ids),
                    LocationDailyMetric.date >= start,
                    LocationDailyMetric.date <= today,
                )
            )
        ).scalars().all()
    )
    if not rows:
        raise ChartError(
            "No Google performance metrics are stored for this window. "
            "Connect/verify Google and allow the performance sync to run first."
        )
    by_date: dict[date, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    fields = (
        "impressions_maps_desktop",
        "impressions_maps_mobile",
        "website_clicks",
        "call_clicks",
        "direction_requests",
    )
    for row in rows:
        bucket = by_date[row.date]
        for field in fields:
            bucket[field] += float(getattr(row, field) or 0)
    present_dates = set(by_date)
    latest = max(present_dates)
    pending_days = max(0, (today - latest).days)
    sync_note = (
        f"synced through {latest.strftime('%b %d')}; {pending_days} day(s) pending sync"
        if pending_days
        else f"synced through {latest.strftime('%b %d')}; latest day may still be syncing"
    )
    metric_key = (metric or "all").strip().lower()
    metric_map = {
        "all": None,
        "maps_impressions": ("Maps impressions", lambda b: b["impressions_maps_desktop"] + b["impressions_maps_mobile"]),
        "impressions": ("Maps impressions", lambda b: b["impressions_maps_desktop"] + b["impressions_maps_mobile"]),
        "directions": ("Direction requests", lambda b: b["direction_requests"]),
        "direction_requests": ("Direction requests", lambda b: b["direction_requests"]),
        "website_clicks": ("Website clicks", lambda b: b["website_clicks"]),
        "calls": ("Call clicks", lambda b: b["call_clicks"]),
        "call_clicks": ("Call clicks", lambda b: b["call_clicks"]),
    }
    if metric_key not in metric_map:
        raise ChartError(
            "metric must be all, maps_impressions, direction_requests, "
            "website_clicks or call_clicks."
        )
    dates = [start + timedelta(days=offset) for offset in range(days)]
    labels = [d.strftime("%b %d") for d in dates]
    selected: list[tuple[str, object]] = []
    if metric_key == "all":
        selected = [
            ("Maps impressions", lambda b: b["impressions_maps_desktop"] + b["impressions_maps_mobile"]),
            ("Directions", lambda b: b["direction_requests"]),
            ("Website clicks", lambda b: b["website_clicks"]),
            ("Calls", lambda b: b["call_clicks"]),
        ]
    else:
        selected = [metric_map[metric_key]]
    series = [
        {
            "name": name,
            "values": [
                round(getter(by_date[d])) if d in present_dates else None
                for d in dates
            ],
        }
        for name, getter in selected
    ]
    subtitle = _scope_label(channels, location_id)
    subtitle = f"{subtitle} · data through {latest.strftime('%b %d')}"
    return {
        "labels": labels,
        "series": series,
        "title": f"Google performance — last {days} days",
        "subtitle": subtitle,
        "source": f"Sayvors Google Business Profile daily metrics ({sync_note})",
        "default_type": "line",
        "options": {"zero_baseline": True},
    }


async def _load_reviews_over_time(db, tenant: str, *, location_id, days, metric):
    """Review count/rating series from the same live rows as reviews_summary.

    LocationDailyMetric rollups can lag agent/worker sync and previously
    under-counted 13 live reviews as 8. Using ReviewInsight directly keeps the
    chart and sayvors_reviews_summary on identical filters and totals.
    """
    from ...analytics.models import ReviewInsight

    days = clamp_days(days, 30, high=365)
    metric_key = (metric or "count").strip().lower()
    if metric_key not in ("count", "reviews", "rating", "average_rating"):
        raise ChartError("metric for reviews_over_time must be count or rating.")
    channels = await _google_channels(db, tenant, location_id)
    channel_id = channels[0].id if location_id else None
    subtitle = _scope_label(channels, location_id)
    now = now_utc()
    since = now - timedelta(days=days)
    stmt = apply_channel_scope(
        select(
            func.date(ReviewInsight.created_at),
            func.count(ReviewInsight.id),
            func.coalesce(func.avg(ReviewInsight.rating), 0.0),
        ).where(
            ReviewInsight.user_id == tenant,
            ReviewInsight.removed_at.is_(None),
            ReviewInsight.created_at >= since,
        ),
        ReviewInsight.channel_id,
    )
    if channel_id:
        stmt = stmt.where(ReviewInsight.channel_id == channel_id)
    rows = (
        await db.execute(stmt.group_by(func.date(ReviewInsight.created_at)))
    ).all()
    if not rows:
        raise ChartError(f"No reviews are stored in the last {days} days.")
    counts: dict[date, int] = defaultdict(int)
    totals: dict[date, int] = defaultdict(int)
    rating_sums: dict[date, float] = defaultdict(float)
    for raw_day, count, avg in rows:
        if isinstance(raw_day, datetime):
            day = raw_day.date()
        elif isinstance(raw_day, date):
            day = raw_day
        else:
            day = date.fromisoformat(str(raw_day)[:10])
        n = int(count or 0)
        counts[day] += n
        if n:
            totals[day] += n
            rating_sums[day] += float(avg or 0) * n
    start_day = since.date()
    end_day = now.date()
    dates = [
        start_day + timedelta(days=offset)
        for offset in range((end_day - start_day).days + 1)
    ]
    if metric_key in ("rating", "average_rating"):
        labels = []
        values = []
        for day in dates:
            if totals.get(day, 0):
                labels.append(day.strftime("%b %d"))
                values.append(round(rating_sums[day] / totals[day], 2))
        if not values:
            raise ChartError("No reviews with ratings are stored in this window.")
        series = [{"name": "Average rating", "values": values}]
        title = f"Average rating — last {days} days"
        unit = "/ 5"
    else:
        labels = [day.strftime("%b %d") for day in dates]
        series = [
            {"name": "Reviews", "values": [counts.get(day, 0) for day in dates]}
        ]
        title = f"Reviews over time — last {days} days"
        unit = None
    return {
        "labels": labels,
        "series": series,
        "title": title,
        "subtitle": subtitle,
        "source": "Sayvors review insights (live rows)",
        "unit": unit,
        "default_type": "line",
        "options": {"zero_baseline": True},
    }


async def _load_review_sentiment(db, tenant: str, *, location_id, days):
    from ...analytics.models import ReviewInsight

    days = clamp_days(days, 30, high=365)
    since = now_utc() - timedelta(days=days)
    stmt = apply_channel_scope(
        select(ReviewInsight.sentiment, func.count(ReviewInsight.id)).where(
            ReviewInsight.user_id == tenant,
            ReviewInsight.removed_at.is_(None),
            ReviewInsight.created_at >= since,
        ),
        ReviewInsight.channel_id,
    )
    subtitle = None
    if location_id:
        channel = await _google_channels(db, tenant, location_id)
        stmt = stmt.where(ReviewInsight.channel_id == channel[0].id)
        subtitle = location_label(channel[0])
    else:
        rows_channels = await _google_channels(db, tenant, None)
        subtitle = f"{len(rows_channels)} Google locations"
    rows = (await db.execute(stmt.group_by(ReviewInsight.sentiment))).all()
    counts = {"positive": 0, "neutral": 0, "negative": 0}
    for sentiment, count in rows:
        key = str(sentiment or "neutral").lower()
        if key in counts:
            counts[key] += int(count or 0)
    total = sum(counts.values())
    if total <= 0:
        raise ChartError(f"No reviews with sentiment are stored in the last {days} days.")
    labels = ["Positive", "Neutral", "Negative"]
    values = [counts["positive"], counts["neutral"], counts["negative"]]
    return {
        "labels": labels,
        "series": [{"name": "Reviews", "values": values}],
        "title": f"Review sentiment — last {days} days",
        "subtitle": subtitle,
        "source": "Sayvors review insights",
        "default_type": "donut",
        "options": {"colors": [GOOD, "#A8A2B8", BAD]},
    }


async def _load_tickets_by_status(db, tenant: str, *, location_id, days):
    from ...tickets.models import Ticket

    days = clamp_days(days, 30, high=365)
    since = now_utc() - timedelta(days=days)
    stmt = apply_channel_scope(
        select(Ticket.status, func.count(Ticket.id)).where(
            Ticket.tenant_id == tenant,
            Ticket.created_at >= since,
        ),
        Ticket.channel_id,
    )
    subtitle = f"Last {days} days"
    if location_id:
        channel = await _google_channels(db, tenant, location_id)
        stmt = stmt.where(Ticket.channel_id == channel[0].id)
        subtitle = f"{location_label(channel[0])} · last {days} days"
    rows = (await db.execute(stmt.group_by(Ticket.status))).all()
    totals = {str(status): int(count or 0) for status, count in rows}
    if sum(totals.values()) <= 0:
        raise ChartError(f"No tickets were opened in the last {days} days.")
    order = ["open", "acknowledged", "resolved", "dismissed"]
    labels = []
    values = []
    for status in order:
        if totals.get(status):
            labels.append(status.title())
            values.append(totals[status])
    for status, count in sorted(totals.items()):
        if status not in order:
            labels.append(status.title())
            values.append(count)
    return {
        "labels": labels,
        "series": [{"name": "Tickets", "values": values}],
        "title": f"Tickets by status — last {days} days",
        "subtitle": subtitle,
        "source": "Sayvors tickets",
        "default_type": "bar",
        "options": {"sort": "desc", "show_values": True},
    }


async def _load_location_comparison(db, tenant: str, *, location_id, days, metric):
    from ...analytics.models import ReviewInsight
    from ...locations.service import channel_has_published_listing, verification_states

    days = clamp_days(days, 30, high=365)
    channels = await _google_channels(db, tenant, location_id)
    ids = [c.id for c in channels]
    since = now_utc() - timedelta(days=days)
    rows = (
        await db.execute(
            apply_channel_scope(
                select(
                    ReviewInsight.channel_id,
                    func.count(ReviewInsight.id),
                    func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                )
                .where(
                    ReviewInsight.user_id == tenant,
                    ReviewInsight.removed_at.is_(None),
                    ReviewInsight.channel_id.in_(ids),
                    ReviewInsight.created_at >= since,
                )
                .group_by(ReviewInsight.channel_id),
                ReviewInsight.channel_id,
            )
        )
    ).all()
    metric_key = (metric or "reviews").strip().lower()
    if metric_key not in ("reviews", "count", "rating", "average_rating"):
        raise ChartError("metric for location_comparison must be reviews or rating.")
    stats = {cid: (int(count or 0), float(avg or 0)) for cid, count, avg in rows}
    if not any(count for count, _ in stats.values()):
        raise ChartError(f"No reviews are stored for these locations in the last {days} days.")
    verified_map = await verification_states(db, ids)

    def _verified(channel) -> bool:
        if channel.id in verified_map:
            return bool(verified_map[channel.id])
        return channel_has_published_listing(channel)

    labels = []
    values = []
    unverified_count = 0
    for channel in channels:
        count, avg = stats.get(channel.id, (0, 0.0))
        is_verified = _verified(channel)
        name = location_label(channel)
        if not is_verified:
            unverified_count += 1
            name = f"{name} (unverified)"
        if metric_key in ("rating", "average_rating"):
            if count <= 0:
                continue
            labels.append(name)
            values.append(round(avg, 2))
        else:
            labels.append(name)
            values.append(count)
    if not values:
        raise ChartError(f"No reviews with ratings are stored in the last {days} days.")
    subtitle = f"Last {days} days"
    if unverified_count:
        subtitle += f" · {unverified_count} location(s) not verified"
    return {
        "labels": labels,
        "series": [{"name": "Average rating" if metric_key in ("rating", "average_rating") else "Reviews", "values": values}],
        "title": "Average rating by location" if metric_key in ("rating", "average_rating") else "Reviews by location",
        "subtitle": subtitle,
        "source": "Sayvors review insights",
        "unit": "/ 5" if metric_key in ("rating", "average_rating") else None,
        "default_type": "bar",
        "options": {"horizontal": True, "sort": "desc", "show_values": True},
    }


async def _load_local_rank_grid(db, tenant: str, *, location_id):
    from ...local_rank.models import LocalRankRun

    channel = None
    if location_id:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            raise ChartError(no_location_message(location_id))
    stmt = apply_channel_scope(
        select(LocalRankRun).where(LocalRankRun.tenant_id == tenant),
        LocalRankRun.channel_id,
    )
    if channel is not None:
        stmt = stmt.where(LocalRankRun.channel_id == channel.id)
    run = (
        await db.execute(stmt.order_by(LocalRankRun.created_at.desc()).limit(1))
    ).scalar_one_or_none()
    if run is None:
        raise ChartError(
            "No local rank-grid run is stored for this scope. Request a scan "
            "with sayvors_request_local_rank_scan or run one at /dashboard/local-rank."
        )
    try:
        size = int(run.grid_size or 0)
    except (TypeError, ValueError):
        size = 0
    if not (1 <= size <= 15):
        raise ChartError("The stored rank-grid run has an invalid grid size.")
    matrix: list[list[float | None]] = [[None for _ in range(size)] for _ in range(size)]
    point_count = 0
    ranked_count = 0
    error_count = 0
    for point in run.points or []:
        if not isinstance(point, dict):
            continue
        point_count += 1
        try:
            row_idx = int(point.get("row"))
            col_idx = int(point.get("col"))
        except (TypeError, ValueError):
            continue
        if not (0 <= row_idx < size and 0 <= col_idx < size):
            continue
        if point.get("error"):
            error_count += 1
        rank = point.get("rank")
        if rank is None:
            continue
        try:
            matrix[row_idx][col_idx] = float(rank)
            ranked_count += 1
        except (TypeError, ValueError):
            continue
    if channel is None and run.channel_id:
        from ...channels.models import Channel

        channel = await db.get(Channel, run.channel_id)
    display_name = location_label(channel) if channel is not None else ""
    if ranked_count == 0:
        status = str(run.status or "unknown")
        reason_bits = [
            f"keyword '{str(run.keyword or '-')[:80]}'",
            f"status '{status}'",
            f"grid {size}x{size}",
            f"{point_count} stored point(s)",
        ]
        if error_count:
            reason_bits.append(f"{error_count} failed point(s)")
        raise ChartError(
            "The latest local rank-grid run has no ranked points ("
            + ", ".join(reason_bits)
            + "). Check the keyword spelling, provider/config, or location "
            "visibility, then rerun a scan from /dashboard/local-rank."
        )
    subtitle = (f"{display_name} · " if display_name else "") + (
        f"{size}x{size} · rows north→south, columns west→east"
    )
    status = str(run.status or "done").lower()
    if status not in ("done", "complete", "completed", "ok"):
        subtitle += f" · run status: {status}"
    return {
        "matrix": matrix,
        "row_labels": [str(i + 1) for i in range(size)],
        "col_labels": [str(i + 1) for i in range(size)],
        "title": f"Local rank grid — {str(run.keyword or 'keyword')[:70]}",
        "subtitle": subtitle,
        "source": f"Sayvors local rank run {run.id} ({ranked_count}/{point_count or size * size} ranked)",
        "default_type": "heatmap",
        "options": {"good_low": True},
    }


async def _load_curated_dataset(
    db, tenant: str, dataset: str, *, location_id, days, metric
) -> dict:
    name = dataset.strip().lower()
    if name == "google_performance":
        return await _load_google_performance(
            db, tenant, location_id=location_id, days=days, metric=metric
        )
    if name == "reviews_over_time":
        return await _load_reviews_over_time(
            db, tenant, location_id=location_id, days=days, metric=metric
        )
    if name == "review_sentiment":
        return await _load_review_sentiment(
            db, tenant, location_id=location_id, days=days
        )
    if name == "tickets_by_status":
        return await _load_tickets_by_status(
            db, tenant, location_id=location_id, days=days
        )
    if name == "location_comparison":
        return await _load_location_comparison(
            db, tenant, location_id=location_id, days=days, metric=metric
        )
    if name == "local_rank_grid":
        return await _load_local_rank_grid(db, tenant, location_id=location_id)
    raise ChartError(
        "Unknown dataset. Use one of: " + ", ".join(CURATED_DATASETS) + "."
    )


def _build_data_from_dict(raw: dict) -> dict:
    """Normalize dataset keys into the parse_chart_data dict shape."""
    out: dict = {}
    for key in ("labels", "series", "points", "matrix", "row_labels", "col_labels"):
        if key in raw:
            out[key] = raw[key]
    return out


def _table_markdown(data: ChartData, limit: int = 12) -> list[str]:
    if data.chart_type == "scatter":
        lines = ["| x | y | Series | Label |", "|---|---|---|---|"]
        for point in data.points[:limit]:
            lines.append(
                f"| {point.x:g} | {point.y:g} | {point.series or '-'} | {point.label or '-'} |"
            )
        if len(data.points) > limit:
            lines.append(f"| … | +{len(data.points) - limit} more points | | |")
        return lines
    if data.chart_type == "heatmap":
        lines = ["| Row | " + " | ".join(data.col_labels[:12]) + " |"]
        lines.append("|---" * (min(12, len(data.col_labels)) + 1) + "|")
        for r_idx, row in enumerate(data.matrix[:limit]):
            label = data.row_labels[r_idx] if r_idx < len(data.row_labels) else str(r_idx + 1)
            cells = ["–" if v is None else f"{v:g}" for v in row[:12]]
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        return lines
    if data.chart_type == "kpi":
        value = next(v for item in data.series for v in item.values if v is not None)
        lines = [f"- **{data.series[0].name or data.title}:** {value:g}"]
        return lines
    header = ["Label"] + [item.name for item in data.series]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    count = min(limit, len(data.labels))
    for idx in range(count):
        cells = [data.labels[idx]]
        for item in data.series:
            value = item.values[idx] if idx < len(item.values) else None
            cells.append("–" if value is None else f"{value:g}")
        lines.append("| " + " | ".join(cells) + " |")
    if len(data.labels) > limit:
        lines.append(f"| … +{len(data.labels) - limit} more rows |" + " |" * len(data.series))
    return lines


def _spec_hash(data: ChartData) -> str:
    payload = {
        "type": data.chart_type,
        "title": data.title,
        "labels": data.labels,
        "series": [{"name": s.name, "values": s.values} for s in data.series],
        "matrix": data.matrix,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@register_image_read_tool
async def sayvors_create_chart(
    chart_type: str = "auto",
    title: str | None = None,
    subtitle: str | None = None,
    dataset: str | None = None,
    data: dict | None = None,
    location_id: str | None = None,
    days: int = 30,
    metric: str | None = None,
    options: dict | None = None,
    unit: str | None = None,
    source: str | None = None,
) -> ImageText | str:
    """Create a professional Sayvors chart image for the user.

    Call this automatically whenever the user asks for analytics, trends,
    comparisons, distributions, rankings or "show me how it's doing" — and
    whenever a text answer would contain a time series or category
    comparison — even if the user did NOT explicitly ask for a chart. Do not
    wait for "make a chart" or "create a picture"; include the chart.
    Never draw ASCII charts or invent values. Use exact numbers returned by
    Sayvors tools. Do not call this for a single number or a plain list.

    Args:
        chart_type: auto, line, bar, stacked_bar, area, scatter, pie, donut,
            heatmap or kpi. Use auto unless a specific chart is clearly better.
        title: short chart title (the tool builds a sensible default).
        subtitle: optional location/period subtitle.
        dataset: curated authoritative dataset — google_performance,
            reviews_over_time, review_sentiment, tickets_by_status,
            location_comparison or local_rank_grid. Prefer this when it fits;
            the server fetches the tenant-scoped values.
        data: explicit data object for ad-hoc charts when no curated dataset
            fits: either {"labels":[...],"series":[{"name":"...","values":[...]}]},
            {"columns":["Label","A","B"],"rows":[[...]]}, scatter
            {"points":[{"x":1,"y":2,"series":"..."}]} or heatmap
            {"matrix":[[...]],"row_labels":[...],"col_labels":[...]}.
        location_id: optional Google location id/channel id/listing key from
            sayvors_list_locations.
        days: lookback window for time-based datasets (1-180/365, default 30).
        metric: optional metric: google_performance all/maps_impressions/
            direction_requests/website_clicks/call_clicks; reviews_over_time
            count/rating; location_comparison reviews/rating.
        options: optional object — horizontal, sort ("asc"/"desc"),
            show_values, zero_baseline, good_low, colors.
        unit: optional unit label ("%", "/ 5", "SAR"...).
        source: optional source caption override.

    Returns:
        An inline PNG chart image plus a Markdown caption/fallback table,
        structured chart metadata and a short-lived signed download URL.
        The rendering is deterministic server-side; no Sayvors AI credits are
        spent to draw the chart.
    """
    tenant = current_tenant()
    raw_type = str(chart_type or "auto").strip().lower()
    if dataset and data:
        return "Chart not created: provide either dataset or data, not both."
    if not dataset and not isinstance(data, dict):
        return (
            "Chart not created: provide a curated dataset name or a data object. "
            "Curated datasets: " + ", ".join(CURATED_DATASETS) + "."
        )
    opts = _sanitize_options(options)
    try:
        async with session() as db:
            default_type: str | None = None
            built_title = title
            built_subtitle = subtitle
            built_unit = unit
            built_source = source
            built_options = dict(opts)
            if dataset:
                loaded = await _load_curated_dataset(
                    db,
                    tenant,
                    dataset,
                    location_id=location_id,
                    days=days,
                    metric=metric,
                )
                default_type = loaded.get("default_type")
                built_title = title or loaded.get("title")
                built_subtitle = subtitle or loaded.get("subtitle")
                built_unit = unit if unit is not None else loaded.get("unit")
                built_source = source or loaded.get("source")
                loaded_options = loaded.get("options") or {}
                built_options = {**loaded_options, **opts}
                payload = _build_data_from_dict(loaded)
            else:
                payload = data or {}
            chart_data = parse_chart_data(
                chart_type=raw_type,
                title=built_title,
                subtitle=built_subtitle,
                data=payload,
                unit=built_unit,
                source=built_source,
                options=built_options,
                default_type=default_type,
            )
            as_of = now_utc()
            try:
                png = await asyncio.to_thread(render_chart, chart_data, as_of=as_of)
            except ChartError:
                raise
            except Exception:
                logger.exception(
                    "MCP chart render failed tenant=%s type=%s",
                    tenant,
                    chart_data.chart_type,
                )
                return "Chart not created: rendering failed; try a simpler chart or fewer data points."
            artifact = None
            artifact_url = None
            try:
                artifact, artifact_url = await store_chart_artifact(
                    db,
                    tenant,
                    png=png,
                    width=WIDTH,
                    height=HEIGHT,
                    chart_type=chart_data.chart_type,
                    title=chart_data.title,
                    spec_hash=_spec_hash(chart_data),
                )
            except Exception as exc:  # noqa: BLE001 - inline image is the contract
                logger.warning("MCP chart artifact save failed tenant=%s: %s", tenant, exc)
    except ChartError as exc:
        return f"Chart not created: {exc}"

    chart_link = dashboard_url(
        DATASET_DASHBOARD.get(str(dataset or "").strip().lower(), "/dashboard/analytics")
    )
    lines = [
        f"# {chart_data.title}",
        f"_As of {as_of.strftime('%Y-%m-%d %H:%M')} UTC_",
        "",
        f"- Chart: {chart_data.chart_type} (PNG image attached)",
        f"- Source: {chart_data.source or 'Sayvors workspace data'}",
        f"- Dashboard: {chart_link}",
    ]
    if chart_data.subtitle:
        lines.append(f"- Scope: {chart_data.subtitle}")
    if artifact_url:
        exp = artifact.expires_at.isoformat() if artifact is not None and artifact.expires_at else ""
        lines.append(f"- Image URL: {artifact_url}" + (f" (expires {exp[:16]} UTC)" if exp else ""))
    elif artifact is None:
        lines.append("- Image URL: not stored (artifact storage unavailable or quota reached); inline image is still attached.")
    lines.extend(["", "## Data", *_table_markdown(chart_data)])

    structured = {
        "chart_id": artifact.id if artifact is not None else None,
        "chart_type": chart_data.chart_type,
        "title": chart_data.title,
        "subtitle": chart_data.subtitle,
        "unit": chart_data.unit,
        "source": chart_data.source,
        "as_of": as_of.isoformat(),
        "image_mime": "image/png",
        "width": WIDTH,
        "height": HEIGHT,
        "has_image": True,
        "artifact_url": artifact_url,
        "artifact_expires_at": artifact.expires_at.isoformat()
        if artifact is not None and artifact.expires_at
        else None,
        "labels": chart_data.labels,
        "series": [
            {"name": item.name, "values": item.values} for item in chart_data.series
        ],
        "points": [
            {"x": p.x, "y": p.y, "label": p.label, "series": p.series}
            for p in chart_data.points
        ]
        if chart_data.points
        else [],
        "matrix": chart_data.matrix if chart_data.matrix else [],
        "row_labels": chart_data.row_labels,
        "col_labels": chart_data.col_labels,
        "links": {"dashboard": chart_link},
    }
    return ImageText("\n".join(lines), structured, [("image/png", png)])

"""MCP read tools: Google performance, benchmark, AI visibility, report detail."""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import case, func, select

from ..auth import current_tenant
from ..links import dashboard_url
from ..scope import apply_channel_scope, has_allowed_google_channel, is_channel_allowed
from ..tooling import register_read_tool
from ..widgets import widget_text
from .common import (
    as_of_line,
    clamp_days,
    location_label,
    no_location_message,
    now_utc,
    percent,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


def _fmt_num(value) -> str:
    if value is None:
        return "-"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def _fmt_rate(value) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return "-"


def _inline(value, limit: int = 400) -> str:
    if value is None:
        return "-"
    if isinstance(value, (str, int, float, bool)):
        text = str(value)
        return text if len(text) <= limit else text[: limit - 1] + "…"
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


@register_read_tool
async def sayvors_google_performance(
    location_id: str | None = None, days: int = 30
) -> str:
    """Google Business Profile performance metrics and search keywords.

    Args:
        location_id: optional Google location id; omit for all Google
            locations combined plus a per-location table.
        days: window length in days (1-365), compared with the prior equal window.

    Returns:
        Markdown: totals current vs previous with change, per-location table
        (when combined) and top search keywords.
    """
    from ...analytics.models import LocationDailyMetric, SearchKeywordStat
    from ...channels.models import Channel

    tenant = current_tenant()
    days = clamp_days(days, 30)
    today = now_utc().date()
    start = today - timedelta(days=days - 1)
    prev_start = start - timedelta(days=days)
    prev_end = start - timedelta(days=1)
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channels = [channel]
        else:
            channels = list(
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
        if not channels:
            return "No Google locations are connected in this workspace."
        ids = [c.id for c in channels]
        rows = list(
            (
                await db.execute(
                    select(LocationDailyMetric).where(
                        LocationDailyMetric.channel_id.in_(ids),
                        LocationDailyMetric.date >= prev_start,
                        LocationDailyMetric.date <= today,
                    )
                )
            ).scalars().all()
        )
        keyword_rows = (
            await db.execute(
                select(
                    SearchKeywordStat.keyword,
                    func.sum(SearchKeywordStat.impressions),
                )
                .where(
                    SearchKeywordStat.channel_id.in_(ids),
                    SearchKeywordStat.date >= start,
                    SearchKeywordStat.date <= today,
                )
                .group_by(SearchKeywordStat.keyword)
                .order_by(func.sum(SearchKeywordStat.impressions).desc())
                .limit(10)
            )
        ).all()

    metrics = (
        "impressions_maps_desktop",
        "impressions_maps_mobile",
        "website_clicks",
        "call_clicks",
        "direction_requests",
    )

    def _sum(rows_subset):
        out = {key: 0 for key in metrics}
        for row in rows_subset:
            for key in metrics:
                out[key] += int(getattr(row, key) or 0)
        return out

    current_rows = [r for r in rows if start <= r.date <= today]
    previous_rows = [r for r in rows if prev_start <= r.date <= prev_end]
    current = _sum(current_rows)
    previous = _sum(previous_rows)

    def _change(key: str) -> str:
        if previous[key] <= 0:
            return "-" if current[key] == 0 else "new"
        return f"{round((current[key] - previous[key]) * 100 / previous[key], 1):+}%"

    lines = [
        f"# Google performance — last {days} days",
        as_of_line(),
        "",
        f"- Locations: {len(channels)} · previous window: {prev_start} → {prev_end}",
    ]
    if not rows:
        lines.append(
            "- No daily metrics synced for these windows. Connect/verify Google and allow the performance sync to run; zeros below would otherwise be mistaken for real activity."
        )
        return "\n".join(lines)

    lines.extend(
        [
            "",
            *table(
                ["Metric", "Current", "Previous", "Change"],
                [
                    ["Maps impressions (desktop)", _fmt_num(current["impressions_maps_desktop"]), _fmt_num(previous["impressions_maps_desktop"]), _change("impressions_maps_desktop")],
                    ["Maps impressions (mobile)", _fmt_num(current["impressions_maps_mobile"]), _fmt_num(previous["impressions_maps_mobile"]), _change("impressions_maps_mobile")],
                    ["Website clicks", _fmt_num(current["website_clicks"]), _fmt_num(previous["website_clicks"]), _change("website_clicks")],
                    ["Call clicks", _fmt_num(current["call_clicks"]), _fmt_num(previous["call_clicks"]), _change("call_clicks")],
                    ["Direction requests", _fmt_num(current["direction_requests"]), _fmt_num(previous["direction_requests"]), _change("direction_requests")],
                ],
            ),
        ]
    )
    if not location_id and len(channels) > 1:
        per_rows = []
        for channel in channels:
            subset = [r for r in current_rows if r.channel_id == channel.id]
            sums = _sum(subset)
            per_rows.append(
                [
                    location_label(channel),
                    _fmt_num(sums["impressions_maps_desktop"] + sums["impressions_maps_mobile"]),
                    _fmt_num(sums["website_clicks"]),
                    _fmt_num(sums["call_clicks"]),
                    _fmt_num(sums["direction_requests"]),
                    len(subset),
                ]
            )
        lines.extend(
            [
                "",
                "## By location",
                *table(
                    ["Location", "Impressions", "Website clicks", "Call clicks", "Directions", "Days with metrics"],
                    per_rows,
                ),
            ]
        )
    lines.extend(["", "## Top search keywords"])
    if keyword_rows:
        lines.extend(
            table(
                ["Keyword", "Impressions"],
                [[short(k, 80), _fmt_num(total)] for k, total in keyword_rows],
            )
        )
    else:
        lines.append(
            "- No search-keyword impressions synced (requires the Google Performance API data)."
        )
    lines.append(
        "- Note: zeros can mean no activity or performance sync not connected; this tool never fabricates metrics."
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_compare_benchmark(location_id: str | None = None) -> str:
    """Own Google locations vs saved competitor bench (stored data only).

    Args:
        location_id: optional own Google location id to compare; omit for
            up to five own locations.

    Returns:
        Markdown table: subject, type, lifetime rating/reviews, reviews in
        the admin window, window average, response rate, positive share and
        data source. No live Places/Graph calls are made.
    """
    from ...analytics.models import ReviewInsight
    from ...benchmark.models import BenchmarkConfig, BenchmarkPlace, BenchmarkPlaceMonthlySummary
    from ...channels.models import Channel

    tenant = current_tenant()
    async with session() as db:
        if not await has_allowed_google_channel(db, tenant):
            return "No Google location is available in this connection's location scope."
        config = await db.get(BenchmarkConfig, "default")
        window = (
            max(7, min(int(config.review_window_days or 90), 365))
            if config is not None
            else 90
        )
        since = now_utc() - timedelta(days=window)
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            own_channels = [channel]
        else:
            own_channels = list(
                (
                    await db.execute(
                        apply_channel_scope(
                            select(Channel)
                            .where(
                                Channel.user_id == tenant,
                                Channel.platform == "google_reviews",
                            )
                            .order_by(Channel.created_at)
                            .limit(5),
                            Channel.id,
                        )
                    )
                ).scalars().all()
            )
        own_rows = []
        for channel in own_channels:
            total, avg = (
                await db.execute(
                    select(
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                    ).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.removed_at.is_(None),
                    )
                )
            ).one()
            win_total, win_avg, win_replied, win_positive = (
                await db.execute(
                    select(
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                        func.coalesce(
                            func.sum(case((ReviewInsight.replied.is_(True), 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (ReviewInsight.sentiment == "positive", 1),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                    ).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.removed_at.is_(None),
                        ReviewInsight.created_at >= since,
                    )
                )
            ).one()
            own_rows.append(
                [
                    location_label(channel),
                    "own",
                    f"{float(avg or 0):.2f}" if int(total or 0) else "-",
                    _fmt_num(int(total or 0)),
                    _fmt_num(int(win_total or 0)),
                    f"{float(win_avg or 0):.2f}" if int(win_total or 0) else "-",
                    percent(int(win_replied or 0), int(win_total or 0)),
                    percent(int(win_positive or 0), int(win_total or 0)),
                    f"reviews · as of {now_utc().strftime('%Y-%m-%d %H:%M')}",
                ]
            )

        saved = list(
            (
                await db.execute(
                    select(BenchmarkPlace)
                    .where(BenchmarkPlace.tenant_id == tenant)
                    .order_by(
                        BenchmarkPlace.in_bench_set.desc(),
                        BenchmarkPlace.created_at.asc(),
                    )
                    .limit(5)
                )
            ).scalars().all()
        )
        saved_rows = []
        for place in saved:
            summary = (
                await db.execute(
                    select(BenchmarkPlaceMonthlySummary)
                    .where(
                        BenchmarkPlaceMonthlySummary.tenant_id == tenant,
                        BenchmarkPlaceMonthlySummary.place_id == place.id,
                    )
                    .order_by(BenchmarkPlaceMonthlySummary.month_start.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            win_count = summary.review_count if summary is not None else None
            win_avg = summary.avg_rating if summary is not None else None
            resp_rate = summary.response_rate if summary is not None else None
            pos_rate = None
            if summary is not None and summary.review_count:
                pos_rate = round(summary.positive_count * 100 / summary.review_count, 1)
            if resp_rate is not None:
                resp_str = (
                    f"{round(float(resp_rate) * 100, 1)}%"
                    if float(resp_rate) <= 1
                    else f"{float(resp_rate):.1f}%"
                )
            else:
                resp_str = "-"
            saved_rows.append(
                [
                    place.name or place.label or place.place_id,
                    "saved peer",
                    f"{float(place.rating):.2f}" if place.rating is not None else "-",
                    _fmt_num(place.review_count) if place.review_count is not None else "-",
                    _fmt_num(win_count) if win_count is not None else "-",
                    f"{float(win_avg):.2f}" if win_avg is not None else "-",
                    resp_str,
                    f"{pos_rate:.1f}%" if pos_rate is not None else "-",
                    (
                        f"monthly rollup {summary.month_start}"
                        if summary is not None
                        else f"saved snapshot {when(place.fetched_at)}"
                    ),
                ]
            )

    lines = [
        f"# Benchmark compare — window {window} days",
        as_of_line(),
        "",
    ]
    if not own_rows and not saved_rows:
        return "\n".join(
            lines
            + ["No Google locations or saved competitor bench found in this workspace."]
        )
    lines.extend(
        table(
            [
                "Subject",
                "Type",
                "Rating (lifetime)",
                "Total reviews",
                "Reviews in window",
                "Window avg",
                "Response rate",
                "Positive share",
                "Source",
            ],
            own_rows + saved_rows,
        )
    )
    lines.append("")
    if not saved:
        lines.append("- No saved competitors on the bench; add peers in Sayvors to compare.")
    lines.append(
        "- Saved peer values come from stored snapshots/monthly rollups; no live Places fetch was made during this read."
    )
    lines.append("- Empty values (-) mean Google/provider did not expose the metric, not zero.")
    return "\n".join(lines)


@register_read_tool
async def sayvors_ai_visibility(
    location_id: str, days: int = 30
) -> str:
    """AI-visibility research overview (grounded public-web research).

    Args:
        location_id: Google location id from sayvors_list_locations.
        days: window length in days (1-365).

    Returns:
        Markdown: rates, prompt coverage, sources/claims, latest query set
        and recent runs. Clearly labelled as Sayvors' grounded public-web
        research — NOT direct measurement of ChatGPT/Gemini/Perplexity.
    """
    from ...ai_visibility import service as av_service
    from ...ai_visibility.models import (
        AiVisibilityQuerySet,
        AiVisibilityRun,
    )

    tenant = current_tenant()
    days = clamp_days(days, 30)
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        overview = await av_service.overview(db, tenant, channel.id, days)
        latest_set = (
            await db.execute(
                select(AiVisibilityQuerySet)
                .where(
                    AiVisibilityQuerySet.tenant_id == tenant,
                    AiVisibilityQuerySet.channel_id == channel.id,
                )
                .order_by(AiVisibilityQuerySet.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_runs = list(
            (
                await db.execute(
                    select(AiVisibilityRun)
                    .where(
                        AiVisibilityRun.tenant_id == tenant,
                        AiVisibilityRun.channel_id == channel.id,
                    )
                    .order_by(AiVisibilityRun.created_at.desc())
                    .limit(5)
                )
            ).scalars().all()
        )

    lines = [
        f"# AI visibility research — {location_label(channel)} · last {days} days",
        as_of_line(),
        "- Scope: Sayvors' grounded public-web research (search + source validation). "
        "This does NOT measure direct ChatGPT, Gemini or Perplexity recommendations.",
        "",
        f"- Completed runs: {int(overview.get('completed_runs') or 0)} · "
        f"Mention rate: {_fmt_rate(overview.get('mention_rate'))} · "
        f"Citation rate: {_fmt_rate(overview.get('citation_rate'))} · "
        f"Recommendation rate: {_fmt_rate(overview.get('recommendation_rate'))}",
        f"- Active prompts: {int(overview.get('active_prompts') or 0)} · covered: {int(overview.get('covered_prompts') or 0)} · "
        f"coverage: {_fmt_rate(overview.get('prompt_coverage'))}",
        f"- Sources captured: {int(overview.get('source_count') or 0)} · validated claims: {int(overview.get('validated_claim_count') or 0)}",
        f"- Failed/ambiguous runs: {int(overview.get('failed_runs') or 0)} · insufficient-evidence runs: {int(overview.get('insufficient_runs') or 0)}",
        "",
        "## Latest generated question set",
    ]
    if latest_set is None:
        lines.append("- none generated yet")
    else:
        lines.append(
            f"- Version {latest_set.version} · status {latest_set.status} · "
            f"questions {latest_set.completed_questions}/{latest_set.total_questions} completed, "
            f"{latest_set.failed_questions} failed · created {when(latest_set.created_at)}"
        )
    lines.extend(["", "## Recent runs"])
    if not latest_runs:
        lines.append("- none")
    else:
        lines.extend(
            table(
                ["When", "Prompt", "Status", "Mentioned", "Cited", "Recommended", "Incorrect", "Validation"],
                [
                    [
                        when(run.created_at),
                        short(run.prompt_snapshot, 80),
                        run.status,
                        "yes" if run.mentioned else ("no" if run.mentioned is False else "-"),
                        "yes" if run.cited else ("no" if run.cited is False else "-"),
                        "yes" if run.recommended else ("no" if run.recommended is False else "-"),
                        "yes" if run.incorrect else ("no" if run.incorrect is False else "-"),
                        run.validation_status,
                    ]
                    for run in latest_runs
                ],
            )
        )
    return "\n".join(lines)


@register_read_tool
async def sayvors_get_report(report_id: str) -> str:
    """One archived monthly report's stored snapshot summary.

    Args:
        report_id: report id from sayvors_list_reports.

    Returns:
        Markdown: month/version/status, stored metric blocks (health, reviews,
        messaging, tickets, posts, rank, POS, competitors) and next steps.
        Values come from the stored report snapshot, not live tables.
    """
    from ...reports.models import LocationReport

    tenant = current_tenant()
    ident = str(report_id or "").strip()
    links = {"dashboard": dashboard_url("/dashboard/reports")}
    if not ident:
        message = "A report_id is required."
        return widget_text(message, {"empty": True, "message": message, "links": links})
    async with session() as db:
        report = (
            await db.execute(
                select(LocationReport).where(
                    LocationReport.id == ident,
                    LocationReport.tenant_id == tenant,
                )
            )
        ).scalar_one_or_none()
    if report is None:
        message = f"Report '{ident}' not found in this workspace. Use sayvors_list_reports."
        return widget_text(
            message,
            {
                "empty": True,
                "reason": "not_found",
                "message": message,
                "links": links,
            },
        )
    if not is_channel_allowed(report.channel_id or ""):
        message = f"Report '{ident}' not found in this workspace. Use sayvors_list_reports."
        return widget_text(
            message,
            {
                "empty": True,
                "reason": "not_found",
                "message": message,
                "links": links,
            },
        )
    metrics = report.metrics if isinstance(report.metrics, dict) else {}
    covers = "All locations" if report.channel_id == "all-locations" else report.channel_id
    lines = [
        f"# Monthly report — {report.month.isoformat()[:7] if report.month else '-'} · v{report.version}",
        as_of_line(),
        f"- Report id: {report.id} · Covers: {covers} · Status: {report.status}",
        f"- Generated: {when(report.created_at)} · Size: {_fmt_num(report.size_bytes)} B · Emailed: {when(report.sent_at) if report.sent_at else 'not sent'}",
        "- Dashboard: /dashboard/reports",
        "",
        "## Stored snapshot summary",
    ]
    known = [
        ("health", "Profile health"),
        ("reviews", "Reviews"),
        ("messaging", "Messaging"),
        ("rank", "Local rank"),
        ("tickets", "Tickets"),
        ("posts", "Posts"),
        ("competitors", "Competitors"),
        ("pos", "Foodics/POS"),
    ]
    blocks: list[dict] = []
    branch_name = None
    next_steps_widget: list[str] = []
    if not metrics:
        lines.append("- snapshot has no stored metrics")
    else:
        branch = metrics.get("branch")
        if isinstance(branch, dict) and branch.get("name"):
            branch_name = str(branch.get("name"))
            lines.append(f"- Branch: {branch_name}")
        for key, label in known:
            if key in metrics and metrics[key] not in (None, {}, []):
                summary = _inline(metrics[key], 500)
                lines.append(f"- {label}: {summary}")
                blocks.append({"key": key, "label": label, "summary": summary})
        next_steps = metrics.get("next_steps")
        if next_steps:
            lines.extend(["", "## Next steps"])
            for step in list(next_steps)[:5]:
                if isinstance(step, dict):
                    text = step.get("fix") or step.get("title") or _inline(step, 120)
                else:
                    text = _inline(step, 160)
                lines.append(f"- {text}")
                next_steps_widget.append(str(text))

    health_payload = None
    health_raw = metrics.get("health")
    if isinstance(health_raw, dict):
        raw_score = health_raw.get("score")
        try:
            score = int(raw_score) if raw_score is not None else None
        except (TypeError, ValueError):
            score = None
        raw_grade = health_raw.get("grade")
        grade = str(raw_grade).strip() if raw_grade not in (None, "") else None
        if score is not None or grade is not None:
            health_payload = {"score": score, "grade": grade}
    reviews_payload = None
    reviews_raw = metrics.get("reviews")
    if isinstance(reviews_raw, dict):
        raw_count = reviews_raw.get("count")
        try:
            count = int(raw_count) if raw_count is not None else None
        except (TypeError, ValueError):
            count = None
        raw_avg = reviews_raw.get("avg_rating")
        try:
            avg_rating = round(float(raw_avg), 2) if raw_avg is not None else None
        except (TypeError, ValueError):
            avg_rating = None
        raw_reply = reviews_raw.get("reply_rate_pct")
        try:
            reply_rate = round(float(raw_reply), 1) if raw_reply is not None else None
        except (TypeError, ValueError):
            reply_rate = None
        if count is not None or avg_rating is not None or reply_rate is not None:
            reviews_payload = {
                "count": count,
                "avg_rating": avg_rating,
                "reply_rate_pct": reply_rate,
            }

    structured = {
        "report_id": report.id,
        "month": report.month.isoformat()[:7] if report.month else None,
        "version": report.version,
        "status": report.status,
        "covers": covers,
        "branch": branch_name,
        "generated_at": report.created_at.isoformat() if report.created_at else None,
        "sent_at": report.sent_at.isoformat() if report.sent_at else None,
        "size_bytes": int(report.size_bytes or 0),
        "health": health_payload,
        "reviews": reviews_payload,
        "blocks": blocks,
        "next_steps": next_steps_widget,
        "links": links,
    }
    return widget_text("\n".join(lines), structured)

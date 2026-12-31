"""Analytics API: business overview, timeseries, enriched-review list."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from ...config import settings
from ...core.deps import get_current_user, get_db
from ..users.models import User
from . import benchmark, competitors, growth, growth_cards, insights_cards, intelligence, movement, pulse, service, summary
from .models import ReviewInsight
from .schemas import (
    AcquisitionResponse,
    AnalyzeIntelligenceRequest,
    BenchmarkResponse,
    ExecutiveSummaryResponse,
    IssueListResponse,
    IssueUpdateBody,
    KeywordsResponse,
    LocationIssueOut,
    ProblemIssueOut,
    MessagingOverviewResponse,
    OpportunitiesResponse,
    OverviewResponse,
    ProblemsResponse,
    ProductsResponse,
    PulseResponse,
    InsightsCardsResponse,
    GrowthCardsResponse,
    GoogleQuestionAnswerIn,
    GoogleQuestionAnswerListOut,
    GoogleQuestionAnswerOut,
    GoogleQuestionDraftIn,
    ReviewRequestIn,
    ReviewRequestOut,
    ReviewRequestFailIn,
    ReviewRequestBulkIn,
    ReviewRequestBulkOut,
    ReviewTemplateIn,
    ReviewTemplateOut,
    ReviewRequestItemOut,
    ReviewRequestListOut,
    ReviewRequestRetryOut,
    ReviewFeedbackListOut,
    ReviewInsightItem,
    ReviewInsightListResponse,
    ReviewIntelligenceResponse,
    TimeseriesPoint,
    TimeseriesResponse,
    TopicsResponse,
    VisibilityResponse,
)
from ..billing.entitlements import require_feature
from ..team.context import tenant_id_of, require_perm, TenantContext
from pydantic import BaseModel, Field
from datetime import date

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.get("/today/attention")
async def get_today_attention_feed(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Materialized Today → Needs attention items (one tenant-scoped DB read)."""
    from .today_attention import get_today_attention

    return await get_today_attention(db, tenant_id_of(user))


# ── Review Campaigns (FACT-9) ────────────────────────────────────────────

class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    from_date: date
    to_date: date
    message_template: str | None = Field(default=None, max_length=8000)
    channel_id: str | None = Field(default=None, max_length=36)


class CampaignOut(BaseModel):
    id: str
    tenant_id: str
    name: str
    from_date: str
    to_date: str
    status: str
    message_template: str | None = None
    channel_id: str | None = None
    duplicated_from: str | None = None
    recipient_count: int
    sent_count: int
    clicked_count: int
    reviewed_count: int
    conversion_rate: float | None = None
    created_at: str | None = None


@router.get("/campaigns", response_model=list[CampaignOut])
async def list_campaigns(
    limit: int = Query(50, ge=1, le=100),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from .campaigns import list_campaigns as _list
    return await _list(db, tenant_id_of(user), limit=limit)


@router.post("/campaigns", response_model=CampaignOut, status_code=201, dependencies=[Depends(require_feature("review_requests"))])
async def create_campaign(body: CampaignIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from .campaigns import CampaignError, create_campaign as _create, serialize

    try:
        row = await _create(
            db, tenant_id=tenant_id_of(user), name=body.name,
            from_date=body.from_date, to_date=body.to_date,
            message_template=body.message_template, channel_id=body.channel_id,
        )
    except CampaignError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return serialize(row)


@router.post("/campaigns/{campaign_id}/duplicate", response_model=CampaignOut, status_code=201, dependencies=[Depends(require_feature("review_requests"))])
async def duplicate_campaign(campaign_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from .campaigns import CampaignError, duplicate_campaign as _duplicate, serialize

    try:
        row = await _duplicate(db, tenant_id_of(user), campaign_id)
    except CampaignError as e:
        raise HTTPException(status_code=404 if "not found" in str(e).lower() else 422, detail=str(e))
    return serialize(row)


@router.post("/campaigns/{campaign_id}/cancel", response_model=CampaignOut, dependencies=[Depends(require_feature("review_requests"))])
async def cancel_campaign(campaign_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from .campaigns import CampaignError, cancel_campaign as _cancel, serialize

    try:
        row = await _cancel(db, tenant_id_of(user), campaign_id)
    except CampaignError as e:
        raise HTTPException(status_code=404 if "not found" in str(e).lower() else 422, detail=str(e))
    return serialize(row)


@router.post("/campaigns/{campaign_id}/refresh", response_model=CampaignOut, dependencies=[Depends(require_feature("review_requests"))])
async def refresh_campaign_results(campaign_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from .campaigns import CampaignError, refresh_results, serialize

    try:
        row = await refresh_results(db, tenant_id_of(user), campaign_id)
    except CampaignError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return serialize(row)


# ── Tracked issues ─────────────────────────────────────────────
#
# "Fix this" on the dashboard used to link to the review list. These endpoints
# are what it points at now: one addressable item per subject per location,
# built from the same checked meaning layer the report uses, so the counts here
# and the counts in the report are the same numbers by construction.

async def _issue_payload(db: AsyncSession, user: User, issues: list) -> list[dict]:
    """Serialise issues, resolving the channel name for display."""
    from ..channels.models import Channel
    from .subjects import SUBJECTS

    names: dict[str, str] = {}
    if issues:
        rows = await db.execute(
            select(Channel.id, Channel.display_name).where(
                Channel.id.in_({i.channel_id for i in issues})
            )
        )
        names = {cid: name for cid, name in rows.all()}
    return [
        LocationIssueOut.model_validate(i).model_dump()
        | {
            "channel_name": names.get(i.channel_id),
            "subject_label": SUBJECTS.get(i.subject, i.subject),
        }
        for i in issues
    ]


async def _held_out_counts(
    db: AsyncSession, user_id: str, channel_id: str | None
) -> dict[str, int]:
    """Reviews that exist but cannot become an issue, counted cheaply.

    A review the meaning layer refused to categorise, or never read, is
    correctly absent from the issue list. Silently, that makes the list look
    complete. The number is cheap enough to always compute — two counts, no
    review loading — so the gap is never invisible.
    """
    from .models import ReviewInsight
    from .scoping import disconnected_channel_ids

    def _filters():
        f = [
            ReviewInsight.user_id == user_id,
            ReviewInsight.channel_id.notin_(disconnected_channel_ids(user_id)),
            ReviewInsight.removed_at.is_(None),
        ]
        if channel_id:
            f.append(ReviewInsight.channel_id == channel_id)
        return f

    total = (
        await db.execute(
            select(func.count()).select_from(ReviewInsight).where(*_filters())
        )
    ).scalar_one()
    readable = (
        await db.execute(
            select(func.count())
            .select_from(ReviewInsight)
            .where(*_filters(), ReviewInsight.meaning.is_not(None))
        )
    ).scalar_one()
    return {
        "total": max(0, total - readable),
        "reviewable": readable,
        "reviews": total,
    }


async def _problem_issue_payload(db: AsyncSession, issues: list) -> list[dict]:
    """Serialise AI-detected complaint themes, resolving channel names."""
    from ..channels.models import Channel

    names: dict[str, str] = {}
    channel_ids = {i.channel_id for i in issues if i.channel_id}
    if channel_ids:
        rows = await db.execute(
            select(Channel.id, Channel.display_name).where(Channel.id.in_(channel_ids))
        )
        names = {cid: name for cid, name in rows.all()}
    return [
        ProblemIssueOut.model_validate(i).model_dump()
        | {"channel_name": names.get(i.channel_id) if i.channel_id else None}
        for i in issues
    ]


@router.get("/issues", response_model=IssueListResponse)
async def list_issues(
    channel_id: str | None = Query(None),
    status: str | None = Query(
        None, description="open | in_progress | done | dismissed"
    ),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Tracked issues for this tenant, most-negative first.

    Also syncs the AI-detected complaint themes from current reviews so they
    appear without requiring a manual re-check.
    """
    from . import issues as issues_service

    try:
        await issues_service.sync_problem_issues(db, tenant_id_of(user))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    try:
        rows = await issues_service.list_issues(db, tenant_id_of(user), channel_id, status)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    all_rows = await issues_service.list_issues(db, tenant_id_of(user), channel_id)
    counts: dict[str, int] = {s: 0 for s in issues_service.ALL_STATUSES}
    for r in all_rows:
        counts[r.status] = counts.get(r.status, 0) + 1

    problem_rows = await issues_service.list_problem_issues(db, tenant_id_of(user), status)
    for r in problem_rows:
        counts[r.status] = counts.get(r.status, 0) + 1

    return {
        "items": await _issue_payload(db, user, rows),
        "problem_items": await _problem_issue_payload(db, problem_rows),
        "held_out": await _held_out_counts(db, tenant_id_of(user), channel_id),
        "counts": counts,
    }


@router.post("/issues/refresh", response_model=dict)
async def refresh_issues(
    channel_id: str | None = Query(None),
    days: int = Query(90, ge=1, le=3650),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Recompute issues from current review meaning.

    Never changes an issue's status, note or resolution — the merchant owns the
    outcome. Only the evidence and counts move, and `last_seen_at` records when.
    """
    from . import intelligence_ai, issues as issues_service

    rows = await intelligence_ai._load_reviews(db, tenant_id_of(user), channel_id, days)
    summary = await issues_service.refresh_issues(db, tenant_id_of(user), rows)
    problem_summary = await issues_service.sync_problem_issues(db, tenant_id_of(user), days)
    summary["problems"] = problem_summary
    return summary


@router.patch("/issues/{issue_id}", response_model=LocationIssueOut)
async def update_issue(
    issue_id: str,
    body: IssueUpdateBody,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Move an issue along, or add a note about what was done."""
    from . import issues as issues_service
    from .subjects import SUBJECTS

    try:
        issue = await issues_service.update_issue(
            db, tenant_id_of(user), issue_id,
            status=body.status,
            resolution_note=body.resolution_note,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found")

    payload = LocationIssueOut.model_validate(issue).model_dump()
    payload["subject_label"] = SUBJECTS.get(issue.subject, issue.subject)
    return payload


@router.patch("/issues/problems/{issue_id}", response_model=ProblemIssueOut)
async def update_problem_issue(
    issue_id: str,
    body: IssueUpdateBody,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Move an AI-detected complaint theme along (start / fix / dismiss / reopen)."""
    from . import issues as issues_service

    try:
        issue = await issues_service.update_problem_issue(
            db, tenant_id_of(user), issue_id,
            status=body.status,
            resolution_note=body.resolution_note,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found")
    return ProblemIssueOut.model_validate(issue).model_dump()


@router.get("/overview", response_model=OverviewResponse)
async def get_overview(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """KPI block: ratings, sentiment, response metrics, scores, Google performance."""
    uid = tenant_id_of(user)
    return await service.get_overview(db, uid, channel_id, days)


@router.get("/pulse", response_model=PulseResponse)
async def get_pulse(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=90),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Two Overview cards in one read: reputation pulse + who is waiting.

    Separate from `/overview` so the hot dashboard path does two bounded
    aggregate passes instead of loading every KPI block.
    """
    uid = tenant_id_of(user)
    return await pulse.get_pulse(db, uid, channel_id, days)


@router.get("/messaging/overview", response_model=MessagingOverviewResponse)
async def get_messaging_overview(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Message volume + response health across WhatsApp / IG / FB.

    Served from the `channel_daily_metrics` rollup table only — the worker
    owns every calculation, this endpoint just reads stored rows.
    """
    uid = tenant_id_of(user)
    return await service.get_messaging_overview(db, uid, channel_id, days)


@router.get("/market-benchmarks")
async def get_market_benchmarks(
    metric: str | None = Query(None),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Stored market benchmarks (cross-tenant aggregates). Reads stored rows only."""
    from .models import MarketBenchmark
    from sqlalchemy import select

    filters = []
    if metric:
        filters.append(MarketBenchmark.metric == metric)
    rows = (
        await db.execute(
            select(MarketBenchmark)
            .where(*filters)
            .order_by(MarketBenchmark.date.desc())
            .limit(50)
        )
    ).scalars().all()
    return [
        {
            "date": r.date.isoformat(),
            "scope_market": r.scope_market,
            "scope_network": r.scope_network,
            "metric": r.metric,
            "median": r.median,
            "p25": r.p25,
            "p75": r.p75,
            "business_count": r.business_count,
        }
        for r in rows
    ]


@router.get("/conversations/insights")
async def get_conversation_insights(
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Stored conversation insights (what customers ask). Reads stored rows only.

    Returns the latest insight row for the tenant, or an empty object when no
    insights have been computed yet (worker hasn't run or there's no data).
    """
    from .models import ConversationInsight
    from sqlalchemy import select

    uid = tenant_id_of(user)
    row = (
        await db.execute(
            select(ConversationInsight)
            .where(ConversationInsight.tenant_id == uid)
            .order_by(ConversationInsight.window_end.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return {"insights": {}, "message_count": 0, "window_start": None, "window_end": None, "computed_at": None}
    return {
        "insights": row.insights or {},
        "message_count": row.message_count,
        "window_start": row.window_start.isoformat() if row.window_start else None,
        "window_end": row.window_end.isoformat() if row.window_end else None,
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
    }


@router.get("/rating-movement")
async def get_rating_movement_endpoint(
    months: int = Query(6, ge=1, le=24),
    channel_id: str | None = Query(None, max_length=36),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Monthly average-rating deltas for the Needs-attention analysis."""
    return await movement.get_rating_movement(
        db, tenant_id_of(user), channel_id=channel_id, months=months
    )


@router.get("/timeseries", response_model=TimeseriesResponse)
async def get_timeseries(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Daily rollup series for charts (reviews, sentiment, impressions, actions)."""
    uid = tenant_id_of(user)
    rows = await service.get_timeseries(db, uid, channel_id, days)

    def _extra_int(row, key: str) -> int:
        # Search impressions / messages / bookings ride in the `extra` JSON
        # blob; tolerate a non-dict or junk value rather than 500-ing a chart.
        extra = getattr(row, "extra", None)
        if not isinstance(extra, dict):
            return 0
        try:
            return int(extra.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    points = [
        TimeseriesPoint(
            date=row.date.isoformat(),
            channel_id=row.channel_id,
            reviews_count=row.reviews_count,
            avg_rating=row.avg_rating,
            positive_count=row.positive_count,
            neutral_count=row.neutral_count,
            negative_count=row.negative_count,
            replies_count=row.replies_count,
            impressions_maps=row.impressions_maps_desktop + row.impressions_maps_mobile,
            impressions_search=_extra_int(row, "impressions_search"),
            website_clicks=row.website_clicks,
            call_clicks=row.call_clicks,
            direction_requests=row.direction_requests,
            messages=0,  # filled from channel_messages below (WhatsApp/IG/FB)
            bookings=_extra_int(row, "bookings"),
        )
        for row in rows
    ]

    # Real inbox message volume per day from ChannelMessage (the `messages`
    # extra on analytics rows is normally empty). Merge so the Messages chart
    # shows actual traffic.
    from ..channels.models import Channel, ChannelMessage

    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    chan_rows = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == uid,
                Channel.platform.in_(("whatsapp", "instagram", "facebook")),
            )
        )
    ).scalars().all()
    # Deselected/disconnected Meta assets must not keep feeding the Messages
    # chart — same rule as the inbox thread list: the channel status flag,
    # plus the inactive-asset lookup that catches disconnects from before the
    # flag existed.
    from ..channels.meta.models import MetaAsset

    inactive_assets = {
        (provider, external)
        for provider, external in (
            await db.execute(
                select(MetaAsset.provider, MetaAsset.external_asset_id).where(
                    MetaAsset.tenant_id == uid,
                    MetaAsset.active.is_(False),
                )
            )
        ).all()
    }
    chan_ids = [
        c.id
        for c in chan_rows
        if c.status != "disconnected"
        and (c.platform, c.platform_user_id) not in inactive_assets
    ]
    msg_stmt = (
        select(func.date(ChannelMessage.created_at), func.count(ChannelMessage.id))
        .where(ChannelMessage.channel_id.in_(chan_ids))
        .where(ChannelMessage.created_at >= cutoff_dt)
        .group_by(func.date(ChannelMessage.created_at))
    )
    if channel_id:
        msg_stmt = msg_stmt.where(ChannelMessage.channel_id == channel_id)
    per_day: dict[str, int] = {}
    for d, n in (await db.execute(msg_stmt)).all():
        per_day[str(d)] = int(n)
    seen: set[str] = set()
    for p in points:
        seen.add(p.date)
        p.messages = per_day.get(p.date, 0)
    for d, n in per_day.items():
        if d not in seen:
            points.append(
                TimeseriesPoint(
                    date=d,
                    channel_id=channel_id or "all",
                    reviews_count=0,
                    avg_rating=0.0,
                    positive_count=0,
                    neutral_count=0,
                    negative_count=0,
                    replies_count=0,
                    impressions_maps=0,
                    website_clicks=0,
                    call_clicks=0,
                    direction_requests=0,
                    messages=n,
                    bookings=0,
                )
            )
    points.sort(key=lambda p: p.date)
    return TimeseriesResponse(points=points)


@router.get("/reviews/insights", response_model=ReviewInsightListResponse)
async def list_review_insights(
    channel_id: str | None = Query(None),
    sentiment: str | None = Query(None, pattern="^(positive|neutral|negative)$"),
    rating: int | None = Query(None, ge=1, le=5),
    status: str | None = Query(None, pattern="^(replied|unanswered|skipped)$"),
    edited: bool | None = Query(None),
    search: str | None = Query(None, max_length=200),
    # Tri-state: omit to hide reviews Google no longer returns, true to show
    # only those, false to show only live ones.
    removed: bool | None = Query(None),
    # Tri-state for the abuse queue: omit for all, true for flagged only.
    abusive: bool | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Enriched reviews for the AI Review Inbox (filter/sort/paginate)."""
    items, total = await service.list_insights(
        db,
        tenant_id_of(user),
        channel_id=channel_id,
        sentiment=sentiment,
        rating=rating,
        status=status,
        edited=edited,
        search=search,
        removed=removed,
        abusive=abusive,
        limit=limit,
        offset=offset,
    )
    return ReviewInsightListResponse(
        total=total,
        items=[ReviewInsightItem.model_validate(r) for r in items],
    )


@router.post("/reviews/insights/{insight_id}/skip", response_model=ReviewInsightItem)
async def skip_review(
    insight_id: str,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Mark a review as skipped — reviewer deleted it or Google removed it.

    The cached insight stays visible but is treated as unavailable:
    it no longer counts toward "unanswered" and cannot be replied to.
    """
    row = await db.execute(select(ReviewInsight).where(ReviewInsight.id == insight_id))
    insight = row.scalar_one_or_none()
    if insight is None:
        raise HTTPException(status_code=404, detail="Review insight not found")
    if insight.user_id != tenant_id_of(user):
        raise HTTPException(status_code=403, detail="Not your review")
    insight.skipped = True
    db.add(insight)
    await db.commit()
    await db.refresh(insight)
    return insight


@router.post("/reviews/insights/{insight_id}/dismiss-edit", response_model=ReviewInsightItem)
async def dismiss_review_edit(
    insight_id: str,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Leave an edited review as it is.

    The merchant has seen the before/after and does not want a new response.
    Clear the edit flag, reject every unposted draft created for this review,
    and set ``draft_dismissed`` so the next sync does not auto-draft again.
    The live posted reply is never touched.
    """
    from ..channels.models import ReviewReply

    row = await db.execute(select(ReviewInsight).where(ReviewInsight.id == insight_id))
    insight = row.scalar_one_or_none()
    if insight is None:
        raise HTTPException(status_code=404, detail="Review insight not found")
    if insight.user_id != tenant_id_of(user):
        raise HTTPException(status_code=403, detail="Not your review")
    drafts = (
        await db.execute(
            select(ReviewReply).where(
                ReviewReply.channel_id == insight.channel_id,
                ReviewReply.review_id == insight.review_id,
                ReviewReply.status.in_(("pending_approval", "failed", "approved")),
            )
        )
    ).scalars().all()
    for draft in drafts:
        draft.status = "rejected"
        draft.error = None
    insight.edited = False
    insight.edited_at = None
    insight.previous_rating = None
    insight.previous_review_text = None
    insight.draft_dismissed = True
    db.add(insight)
    await db.commit()
    await db.refresh(insight)
    return insight


def _parse_interval(
    date_from: str | None, date_to: str | None, days: int
) -> tuple[datetime | None, datetime | None, int]:
    """Normalize a requested interval into (from, to, days).

    Presets pass `days` only. The month picker passes ISO dates, which take
    precedence; they also get their own cache slot so the owner pays for an
    LLM run once per month, not once per click.
    """
    if not date_from and not date_to:
        return None, None, days
    start = None
    end = None
    try:
        if date_from:
            start = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
        if date_to:
            end = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc)
    except ValueError:
        # Unparseable input falls back to the preset rather than erroring out a
        # dashboard the owner is trying to read.
        logger.warning("Bad intelligence interval %r..%r — using days=%s", date_from, date_to, days)
        return None, None, days
    return start, end, 0


@router.get("/review-intelligence", response_model=ReviewIntelligenceResponse | None)
async def get_review_intelligence(
    channel_id: str | None = Query(None),
    days: int = Query(90, ge=1, le=365),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Stored intelligence report for an interval (no re-analysis).

    Null when this interval has never been analyzed — the UI then shows the
    instant heuristic scorecard until the owner presses Analyze.
    """
    from .intelligence_ai import get_stored_report

    start, end, window = _parse_interval(date_from, date_to, days)
    stored = await get_stored_report(db, tenant_id_of(user), channel_id, window, start, end)
    if stored is None:
        return None
    stored["stats"]["distribution"] = {
        str(k): v for k, v in stored["stats"]["distribution"].items()
    }
    return stored


@router.post("/review-intelligence/analyze", response_model=ReviewIntelligenceResponse)
async def analyze_review_intelligence(
    body: AnalyzeIntelligenceRequest,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Run the AI analysis now for the requested interval and store it.

    Re-analyzing the same interval overwrites that interval's cached report;
    other intervals keep theirs.
    """
    from .intelligence_ai import analyze_and_store

    start, end, window = _parse_interval(body.date_from, body.date_to, body.days)
    result = await analyze_and_store(
        db, user, body.channel_id, window, body.databank_id, start, end
    )
    result["stats"]["distribution"] = {
        str(k): v for k, v in result["stats"]["distribution"].items()
    }
    return result


# ── Understand pillar ──────────────────────────────────────────────────

@router.get("/topics", response_model=TopicsResponse)
async def get_topics(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """What customers talk about: frequency, sentiment, trend, emerging topics."""
    uid = tenant_id_of(user)
    return await intelligence.get_topics(db, uid, channel_id, days)


@router.get("/problems", response_model=ProblemsResponse)
async def get_problems(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Most common problems, AI-prioritized by impact (volume x severity x growth)."""
    uid = tenant_id_of(user)
    return await intelligence.get_problems(db, uid, channel_id, days)


@router.get("/insights-cards", response_model=InsightsCardsResponse)
async def get_insights_cards(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=90),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Insights tab cards in one read: themes, what changed, location sentiment,
    a deterministic summary with counts, and the stored action plan."""
    uid = tenant_id_of(user)
    return await insights_cards.get_insights_cards(db, uid, channel_id, days)


@router.get("/growth-cards", response_model=GrowthCardsResponse)
async def get_growth_cards(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=90),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Growth tab cards: review-request funnel, new contacts, ask timing,
    retention availability, and recommended actions."""
    uid = tenant_id_of(user)
    return await growth_cards.get_growth_cards(db, uid, channel_id, days)


@router.post("/review-requests", response_model=ReviewRequestOut, dependencies=[Depends(require_feature("review_requests"))])
async def record_review_request(
    body: ReviewRequestIn,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Record a review request and optionally deliver it.

    WhatsApp/in-person are recorded without a server send (the client opens the
    deep link). SMS/email go through the env-gated provider and store the real
    outcome; a provider failure is visible on the row, never hidden.
    """
    from .campaigns import CampaignError
    from .review_requests import (
        create_and_deliver,
        email_requests_in_window,
        tracked_link,
    )

    allowed_channels = {
        "whatsapp", "instagram", "facebook", "email", "in_person",
    }
    allowed_triggers = {"manual", "qr", "after_visit", "campaign"}
    uid = tenant_id_of(user)
    if body.channel == "email" and body.deliver:
        used = await email_requests_in_window(db, uid)
        limit = settings.BULK_EMAIL_DAILY_LIMIT
        if used >= limit:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Daily email limit reached ({limit} per 24 hours). "
                    "Try again later."
                ),
            )
    try:
        row = await create_and_deliver(
            db,
            uid,
            channel_id=body.channel_id,
            contact=body.contact,
            contact_name=body.contact_name,
            channel=body.channel if body.channel in allowed_channels else "whatsapp",
            trigger=body.trigger if body.trigger in allowed_triggers else "manual",
            deliver=body.deliver,
            campaign_id=body.campaign_id,
        )
    except CampaignError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ReviewRequestOut(
        id=row.id,
        status=row.status,
        sent_at=row.sent_at,
        channel=row.channel,
        sent_via=row.sent_via,
        link=tracked_link(row.token),
        error=row.error,
    )


@router.post("/review-requests/{request_id}/failed", response_model=ReviewRequestOut, dependencies=[Depends(require_feature("review_requests"))])
async def mark_review_request_failed(
    request_id: str,
    body: ReviewRequestFailIn,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Record an out-of-band channel send failure against a review request.

    Sending an Instagram/Facebook DM happens through the inbox after the
    per-recipient request token is minted (the message needs the link). If the
    provider refuses that send, this flips the row from optimistic ``sent`` to
    visible ``failed`` so the request log never claims a failed DM went out.
    """
    from .models import ReviewRequest
    from .review_requests import tracked_link

    uid = tenant_id_of(user)
    row = (
        await db.execute(
            select(ReviewRequest).where(
                ReviewRequest.id == request_id,
                ReviewRequest.user_id == uid,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Review request not found.")
    if row.status in ("sent", "queued"):
        row.status = "failed"
        row.error = (body.error or "Channel send failed.")[:300]
        await db.commit()
        await db.refresh(row)
    return ReviewRequestOut(
        id=row.id,
        status=row.status,
        sent_at=row.sent_at,
        channel=row.channel,
        sent_via=row.sent_via,
        link=tracked_link(row.token),
        error=row.error,
    )


@router.get("/review-requests/{token}/click")
async def review_request_click(token: str, db: AsyncSession = Depends(get_db)):
    """Legacy public review link: record the click and open the hosted page.

    New links point directly at ``<frontend>/review/<token>``. Old messages
    already delivered still hit this URL; forwarding them to the Sayvors page
    keeps the same flow without leaking whether a token exists.
    """
    from fastapi.responses import RedirectResponse

    from .review_requests import track_click, tracked_link

    await track_click(db, token)
    return RedirectResponse(url=tracked_link(token) or "https://www.google.com/maps", status_code=302)


@router.post("/review-requests/bulk", response_model=ReviewRequestBulkOut, dependencies=[Depends(require_feature("review_requests"))])
async def bulk_review_requests(
    body: ReviewRequestBulkIn,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Queue up to 500 review asks, immediately or in staggered batches.

    Rows are created as "queued" and a durable `review_request.send` job is
    enqueued for each one. The worker sends it; the API never blocks on a
    provider loop. WhatsApp sends consume the plan's monthly message allowance,
    so the queue is capped at the remaining entitlement - the response reports
    exactly how many were skipped for quota, never silently over-sending.
    """
    from datetime import datetime, timedelta, timezone

    from ..billing.entitlements import count_messages_this_month, get_entitlements
    from ..jobs.service import submit_job
    from .campaigns import CampaignError, get_active_campaign
    from .review_requests import create_queued, email_requests_in_window

    if body.channel not in ("email", "whatsapp"):
        raise HTTPException(status_code=400, detail="Bulk delivery supports email or whatsapp.")
    if len(body.contacts) == 0:
        raise HTTPException(status_code=400, detail="No contacts supplied.")

    uid = tenant_id_of(user)
    try:
        campaign = await get_active_campaign(db, uid, campaign_id=body.campaign_id)
    except CampaignError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    now = datetime.now(timezone.utc)
    valid = []
    for contact in body.contacts:
        value = (contact.email if body.channel == "email" else contact.phone) or ""
        value = value.strip()
        if value:
            valid.append((value, contact.name))
    skipped_contact = len(body.contacts) - len(valid)

    quota = None
    allowed = len(valid)
    skipped_quota = 0
    if body.channel == "whatsapp":
        ent = await get_entitlements(uid, db)
        used = await count_messages_this_month(uid, db)
        max_msgs = ent.max_messages_per_month
        remaining = None if max_msgs is None else max(0, max_msgs - used)
        allowed = len(valid) if remaining is None else min(len(valid), remaining)
        skipped_quota = len(valid) - allowed
        quota = {
            "used": used,
            "max": max_msgs,
            "remaining": remaining,
            "requested": len(valid),
            "window": "month",
        }
    elif body.channel == "email":
        # Email is not part of the plan's WhatsApp allowance, but it is not
        # unlimited either: the shared Resend domain needs a per-tenant ceiling.
        used = await email_requests_in_window(db, uid)
        max_emails = settings.BULK_EMAIL_DAILY_LIMIT
        remaining = max(0, max_emails - used)
        allowed = min(len(valid), remaining)
        skipped_quota = len(valid) - allowed
        quota = {
            "used": used,
            "max": max_emails,
            "remaining": remaining,
            "requested": len(valid),
            "window": "24h",
        }

    queued = 0
    try:
        for value, name in valid[:allowed]:
            row = await create_queued(
                db,
                uid,
                channel_id=body.channel_id,
                contact=value,
                contact_name=name,
                channel=body.channel,
                trigger=body.trigger,
                subject=body.subject,
                body=body.body,
                campaign_id=campaign.id,
            )
            delay = 0 if body.mode == "now" else (queued // body.batch_size) * body.interval_minutes
            await submit_job(
                db,
                tenant_id=uid,
                job_type="review_request.send",
                payload={"request_id": row.id},
                subject_type="review_request",
                subject_id=row.id,
                idempotency_key=f"review_request:{row.id}",
                next_run_at=now + timedelta(minutes=delay),
            )
            queued += 1
        await db.commit()
    except CampaignError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ReviewRequestBulkOut(
        queued=queued,
        sent_now=queued if body.mode == "now" else 0,
        scheduled=0 if body.mode == "now" else queued,
        skipped=skipped_contact,
        skipped_quota=skipped_quota,
        quota=quota,
    )


@router.post("/review-requests/template", response_model=ReviewTemplateOut, dependencies=[Depends(require_feature("review_requests"))])
async def generate_review_template(
    body: ReviewTemplateIn,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Draft a review-ask template, with a deterministic fallback.

    The customer-facing templates are short. `{name}` and `{link}` are the only
    placeholders; the link is the tracked redirect, never the raw Google URL.
    """
    fallback_body = (
        "Hi {name}, thanks for visiting! Would you mind leaving us a quick review? "
        "It really helps us improve: {link}"
    )
    fallback_subject = "Would you leave us a quick review?"
    if body.channel == "whatsapp":
        fallback_body = "Hi {name}, thanks for visiting! Could you leave us a quick review? {link}"

    try:
        from ..llm.gateway import LLMMessage, complete, resolve_tenant_model

        model = await resolve_tenant_model(db)
        resp = await complete(
            model=model,
            messages=[LLMMessage(role="user", content=(
                f"Write a {body.tone} {body.channel} message asking a customer to leave a "
                "Google review. Keep it under 45 words. Include {name} and {link} exactly "
                "once. No emojis. Return only the message text."
            ))],
            purpose="review_request.template",
            tenant_id=tenant_id_of(user),
            max_tokens=200,
            temperature=0.5,
        )
        text = (resp.content or "").strip().strip('"')
        if text and "{link}" in text:
            return ReviewTemplateOut(
                subject=fallback_subject,
                body=text[:1200],
                source="ai",
            )
    except Exception as e:
        logger.warning("review template generation failed: %s", e)
    return ReviewTemplateOut(subject=fallback_subject, body=fallback_body, source="fallback")


@router.get("/review-requests", response_model=ReviewRequestListOut)
async def list_review_requests(
    status: str | None = Query(None),
    channel: str | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Paginated review-request log with status counts.

    This is the management surface: every bulk row is stored, visible, and
    retryable. Counts are tenant-scoped and computed in one grouped query.
    """
    from sqlalchemy import func, or_

    from .models import ReviewRequest

    uid = tenant_id_of(user)
    filters = [ReviewRequest.user_id == uid]
    if status:
        filters.append(ReviewRequest.status == status)
    if channel:
        filters.append(ReviewRequest.channel == channel)
    if q:
        like = f"%{q.strip()}%"
        filters.append(or_(
            ReviewRequest.contact.ilike(like),
            ReviewRequest.contact_name.ilike(like),
        ))

    total = (await db.execute(select(func.count()).where(*filters))).scalar() or 0
    rows = (
        await db.execute(
            select(ReviewRequest)
            .where(*filters)
            .order_by(ReviewRequest.sent_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    count_rows = (
        await db.execute(
            select(ReviewRequest.status, func.count())
            .where(ReviewRequest.user_id == uid)
            .group_by(ReviewRequest.status)
        )
    ).all()
    from .review_requests import tracked_link

    return ReviewRequestListOut(
        total=int(total),
        counts={s or "unknown": int(n or 0) for s, n in count_rows},
        items=[
            ReviewRequestItemOut(
                id=r.id,
                contact=r.contact,
                contact_name=r.contact_name,
                channel=r.channel,
                trigger=r.trigger,
                status=r.status,
                sent_via=r.sent_via,
                sent_at=r.sent_at,
                clicked_at=r.clicked_at,
                reviewed_at=r.reviewed_at,
                error=r.error,
                link=tracked_link(r.token),
            )
            for r in rows
        ],
    )


@router.get("/review-feedback", response_model=ReviewFeedbackListOut)
async def list_review_feedback(
    rating: int | None = Query(None, ge=1, le=5),
    channel_id: str | None = Query(None, max_length=36),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.view")),
    db: AsyncSession = Depends(get_db),
):
    """Hosted review-page ratings + private feedback for this tenant.

    Returns the paginated responses plus an overall rating summary so the
    dashboard can show how customers rate the business across locations.
    Feedback text is decrypted per row after the tenant-scoped query.
    """
    from .review_landing import list_tenant_feedback

    uid = tenant_id_of(user)
    return await list_tenant_feedback(
        db,
        uid,
        rating=rating,
        channel_id=channel_id,
        limit=limit,
        offset=offset,
    )


@router.post("/review-requests/{request_id}/retry", response_model=ReviewRequestRetryOut, dependencies=[Depends(require_feature("review_requests"))])
async def retry_review_request(
    request_id: str,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Retry one terminal-failed request by replaying its job."""
    from ..jobs.models import Job
    from ..jobs.service import replay_job, submit_job
    from .models import ReviewRequest

    uid = tenant_id_of(user)
    row = await db.get(ReviewRequest, request_id)
    if row is None or row.user_id != uid:
        raise HTTPException(status_code=404, detail="Request not found.")
    if row.status != "failed":
        raise HTTPException(status_code=409, detail="Only failed requests can be retried.")
    job = (
        await db.execute(
            select(Job)
            .where(Job.tenant_id == uid, Job.subject_id == row.id, Job.job_type == "review_request.send")
            .order_by(Job.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if job is not None and await replay_job(db, job_id=job.id, tenant_id=uid) is not None:
        pass
    else:
        await submit_job(
            db,
            tenant_id=uid,
            job_type="review_request.send",
            payload={"request_id": row.id},
            subject_type="review_request",
            subject_id=row.id,
            idempotency_key=f"review_request:{row.id}:retry:{row.status}",
        )
    row.status = "queued"
    row.error = None
    await db.commit()
    return ReviewRequestRetryOut(retried=1)


@router.post("/review-requests/retry-failed", response_model=ReviewRequestRetryOut, dependencies=[Depends(require_feature("review_requests"))])
async def retry_failed_review_requests(
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Replay up to 200 failed requests for this tenant. Bounded on purpose."""
    from ..jobs.models import Job
    from ..jobs.service import replay_job, submit_job
    from .models import ReviewRequest

    uid = tenant_id_of(user)
    rows = (
        await db.execute(
            select(ReviewRequest)
            .where(ReviewRequest.user_id == uid, ReviewRequest.status == "failed")
            .order_by(ReviewRequest.sent_at.desc())
            .limit(200)
        )
    ).scalars().all()
    retried = 0
    for row in rows:
        job = (
            await db.execute(
                select(Job)
                .where(Job.tenant_id == uid, Job.subject_id == row.id, Job.job_type == "review_request.send")
                .order_by(Job.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if job is not None and await replay_job(db, job_id=job.id, tenant_id=uid) is not None:
            pass
        else:
            await submit_job(
                db,
                tenant_id=uid,
                job_type="review_request.send",
                payload={"request_id": row.id},
                subject_type="review_request",
                subject_id=row.id,
                idempotency_key=f"review_request:{row.id}:retry:{retried}",
            )
        row.status = "queued"
        row.error = None
        retried += 1
    await db.commit()
    return ReviewRequestRetryOut(retried=retried)


@router.post("/review-requests/{request_id}/cancel", response_model=ReviewRequestRetryOut, dependencies=[Depends(require_feature("review_requests"))])
async def cancel_review_request(
    request_id: str,
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("reviews.reply")),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a queued request before the worker sends it."""
    from ..jobs.models import Job
    from ..jobs.service import cancel_job
    from .models import ReviewRequest

    uid = tenant_id_of(user)
    row = await db.get(ReviewRequest, request_id)
    if row is None or row.user_id != uid:
        raise HTTPException(status_code=404, detail="Request not found.")
    if row.status != "queued":
        raise HTTPException(status_code=409, detail="Only queued requests can be cancelled.")
    job = (
        await db.execute(
            select(Job)
            .where(Job.tenant_id == uid, Job.subject_id == row.id, Job.job_type == "review_request.send")
            .order_by(Job.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if job is not None:
        await cancel_job(db, job=job)
    row.status = "cancelled"
    row.error = "Cancelled by merchant."
    await db.commit()
    return ReviewRequestRetryOut(retried=1)


@router.get("/products", response_model=ProductsResponse)
async def get_products(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Product/service intelligence: mentions, sentiment, loved vs criticized."""
    uid = tenant_id_of(user)
    return await intelligence.get_products(db, uid, channel_id, days)


# ── Grow pillar ────────────────────────────────────────────────────────

@router.get("/visibility", response_model=VisibilityResponse)
async def get_visibility(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Google visibility: impressions and conversion into customer actions."""
    uid = tenant_id_of(user)
    return await growth.get_visibility(db, uid, channel_id, days)


@router.get("/acquisition", response_model=AcquisitionResponse)
async def get_acquisition(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Google-generated customer actions: clicks, calls, directions."""
    return await growth.get_acquisition(db, tenant_id_of(user), channel_id, days)


@router.get("/messaging/growth")
async def get_messaging_growth(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Messaging growth: new contacts, message volume, follower trends.

    Reads stored `channel_daily_metrics` rows only.
    """
    return await growth.get_messaging_growth(db, tenant_id_of(user), channel_id, days)


@router.get("/opportunities", response_model=OpportunitiesResponse)
async def get_opportunities(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Prioritized growth actions derived from live business data."""
    uid = tenant_id_of(user)
    return await growth.get_opportunities(db, uid, channel_id, days)


@router.get("/growth/keywords", response_model=KeywordsResponse)
async def get_keywords(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Search keywords tenants were found by (native Google only)."""
    uid = tenant_id_of(user)
    return await growth.get_keywords(db, uid, channel_id, days)


@router.get("/benchmark/comparison", response_model=BenchmarkResponse)
async def get_benchmark_comparison(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Benchmark the tenant against the second demo business profile (stand-in for comparable businesses)."""
    uid = tenant_id_of(user)
    return await benchmark.get_benchmark(db, uid, channel_id, days)


@router.get("/benchmark/external")
async def get_external_benchmark(
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """External nearby peer set (Pro). Dormant when the Places key is unset."""
    from ..billing.entitlements import get_entitlements

    uid = tenant_id_of(user)
    ent = await get_entitlements(uid, db)
    from ..billing.entitlements import entitlement_403

    if not ent.has_feature("benchmark_external"):
        raise entitlement_403("External benchmarking is a Pro feature.", "benchmark_external")
    return await competitors.get_external_peer_set(db, uid)


@router.post("/benchmark/external/refresh")
async def refresh_external_benchmark(
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """Fetch nearby competitors from Google Places and upsert the peer set.

    Gated by the Pro entitlement and by the API key. The business identity is
    taken from the tenant's first synced listing (name/address/category).
    """
    from ..billing.entitlements import get_entitlements
    from ..billing.entitlements import entitlement_403

    uid = tenant_id_of(user)
    ent = await get_entitlements(uid, db)
    if not ent.has_feature("benchmark_external"):
        raise entitlement_403("External benchmarking is a Pro feature.", "benchmark_external")
    return await competitors.refresh_tenant_external_peers(db, uid)


@router.get("/executive-summary", response_model=ExecutiveSummaryResponse)
async def get_executive_summary(
    channel_id: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(get_current_user),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    db: AsyncSession = Depends(get_db),
):
    """AI-composed business briefing pinned to the top of the dashboard."""
    uid = tenant_id_of(user)
    return await summary.get_executive_summary(db, uid, channel_id, days)

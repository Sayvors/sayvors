"""Analytics API schemas."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class PeriodComparison(BaseModel):
    days: int
    reviews: int
    avg_rating: float | None = None
    reviews_delta_pct: float | None = None
    rating_delta: float | None = None
    velocity_ratio: float | None = None


class SentimentSplit(BaseModel):
    positive: int
    neutral: int
    negative: int
    positive_pct: float
    neutral_pct: float
    negative_pct: float


class GooglePerformance(BaseModel):
    impressions_maps: int
    website_clicks: int
    call_clicks: int
    direction_requests: int
    customer_actions: int


class OverviewResponse(BaseModel):
    total_reviews: int
    avg_rating: float
    rating_distribution: dict[str, int]
    sentiment: SentimentSplit
    response_rate: float
    avg_response_seconds: int | None = None
    unanswered: int
    reputation_score: int
    health_score: int
    period: PeriodComparison
    google_performance: GooglePerformance


class TimeseriesPoint(BaseModel):
    date: str
    channel_id: str
    reviews_count: int
    avg_rating: float
    positive_count: int
    neutral_count: int
    negative_count: int
    replies_count: int
    impressions_maps: int
    # Search impressions, messages and bookings live in the `extra` JSON blob
    # (see analytics/performance.py) — surfaced here so the presence chart can
    # plot every metric on one axis set instead of a subset.
    impressions_search: int = 0
    website_clicks: int
    call_clicks: int
    direction_requests: int
    messages: int = 0
    bookings: int = 0


class TimeseriesResponse(BaseModel):
    points: list[TimeseriesPoint]


class ReviewInsightItem(BaseModel):
    id: str
    channel_id: str
    review_id: str
    rating: int
    review_text: str | None = None
    reviewer_name: str | None = None
    reviewer_photo_url: str | None = None
    sentiment: str
    sentiment_score: float
    topics: list[Any]
    products: list[Any]
    problems: list[Any]
    replied: bool
    replied_at: datetime | None = None
    skipped: bool = False
    # Per-review meaning: subject from a closed vocabulary, verbatim evidence,
    # and whether a human still needs to look at it. `source` is
    # "llm" | "heuristic" | "human" — a human correction is authoritative and
    # is never overwritten by a re-analysis.
    meaning: dict[str, Any] | None = None
    # Reviewer-attached photos: [{url, kind, label}]. `url` is our own copy.
    media: list[Any] = []
    # Set when a complete sync stopped returning the review, i.e. Google no
    # longer serves it. The row is kept for history; this clears itself if the
    # review reappears.
    removed_at: datetime | None = None
    # Abuse reporting. Google exposes no report endpoint, so Sayvors records the
    # merchant's decision and tracks whether they filed it; abuse_score/labels
    # are the model's advisory triage and never act on their own.
    abuse_flagged: bool = False
    abuse_reported_at: datetime | None = None
    abuse_note: str | None = None
    abuse_score: float | None = None
    abuse_labels: list[Any] = []
    # Human decision: None (not reviewed) | "confirmed" | "dismissed"
    abuse_verdict: str | None = None
    abuse_reviewed_at: datetime | None = None
    edited: bool = False
    edited_at: datetime | None = None
    previous_rating: int | None = None
    previous_review_text: str | None = None
    review_url: str | None = None
    review_updated_at: datetime | None = None
    created_at: datetime    # Latest response row for this review, if any (pending / posted /
    # failed / approved). Lets the review page show and edit every
    # response inline.
    reply_id: str | None = None
    reply_text: str | None = None
    reply_status: str | None = None
    reply_state: str | None = None
    # The live reply currently published on Google, kept separately from the
    # latest row so an edit-created draft cannot hide the wording that is
    # already public.
    published_reply_id: str | None = None
    published_reply_text: str | None = None
    published_reply_at: datetime | None = None

    @field_validator(
        "topics", "products", "problems", "media", "abuse_labels", mode="before"
    )
    @classmethod
    def _null_list_is_empty(cls, v):
        """A NULL list column must not take down the whole list endpoint.

        These columns are `nullable=True` with no server default, so any writer
        that omits them — an older process still running, a raw insert, a
        migration added later — leaves NULL behind. One such row used to make
        `GET /analytics/reviews/insights` return 500 for the entire tenant,
        which reads as "the reviews page is broken" rather than "one field is
        empty". Absent means empty.
        """
        return [] if v is None else v

    @field_validator("media", mode="before")
    @classmethod
    def _served_media_urls(cls, v):
        """Hand out a URL this API can serve, even for rows stored earlier.

        `put_media` used to persist the backend's own object URL, and on S3
        that is a private bucket: every reviewer photo rendered as a broken
        image (403). The storage key is enough to rebuild the served path,
        so the read path repairs old rows instead of requiring a data
        migration for every environment.
        """
        if not v:
            return []
        from .review_media import served_media_entry

        return [served_media_entry(entry) for entry in v]

    class Config:
        from_attributes = True


class IssueUpdateBody(BaseModel):
    """Move an issue along, or leave a note on what was done about it.

    Both fields are optional so a note can be added without changing status.
    """

    status: str | None = Field(
        None, pattern="^(open|in_progress|done|dismissed)$"
    )
    resolution_note: str | None = Field(None, max_length=2000)


class LocationIssueOut(BaseModel):
    """One tracked issue. `evidence` quotes are verbatim spans from the review."""

    id: str
    channel_id: str
    channel_name: str | None = None
    subject: str
    # Not a column: resolved from the vocabulary at serialisation time so the
    # label can change without a data migration. Always set by the endpoint,
    # which is why it defaults to empty rather than being required here.
    subject_label: str = ""
    review_count: int
    negative_count: int
    avg_rating: float
    evidence: list[dict[str, Any]] = []
    title: str
    detail: str
    status: str
    resolution_note: str | None = None
    resolved_at: datetime | None = None
    assignee_kind: str | None = None
    assignee_ref: str | None = None
    notified_at: datetime | None = None
    first_seen_at: datetime
    last_seen_at: datetime

    @field_validator("evidence", mode="before")
    @classmethod
    def _null_evidence_is_empty(cls, v):
        return [] if v is None else v

    class Config:
        from_attributes = True


class ProblemIssueOut(BaseModel):
    """One AI-detected complaint theme (free-text problem name), tenant-wide."""

    id: str
    user_id: str
    channel_id: str | None = None
    channel_name: str | None = None
    problem: str
    severity: str
    mentions_last: int
    negative_count: int
    avg_rating: float
    impact_last: float
    evidence: list[dict[str, Any]] = []
    title: str
    detail: str
    status: str
    resolution_note: str | None = None
    resolved_at: datetime | None = None
    first_seen_at: datetime
    last_seen_at: datetime

    @field_validator("evidence", mode="before")
    @classmethod
    def _null_evidence_is_empty(cls, v):
        return [] if v is None else v

    class Config:
        from_attributes = True


class IssueListResponse(BaseModel):
    items: list[LocationIssueOut]
    # AI-detected complaint themes (free-text problems) tracked alongside the
    # closed-vocabulary issues above.
    problem_items: list[ProblemIssueOut] = []
    # Reviews the meaning layer refused to categorise. Surfaced so the list is
    # never mistaken for the whole picture.
    held_out: dict[str, int] = Field(default_factory=dict)
    counts: dict[str, int] = Field(default_factory=dict)


class AbuseFlagBody(BaseModel):
    """Merchant flags a review as a likely policy violation."""

    note: str | None = Field(None, max_length=2000)


class MeaningCorrectionBody(BaseModel):
    """A human correcting what the AI understood a review to mean.

    Every field is optional: correct only what is wrong. `subject` is validated
    against the closed vocabulary, so a correction cannot introduce a category
    the vocabulary does not have. An unknown value is a 422, not a silent
    fallback to "other".
    """

    subject: str | None = None
    intent: str | None = Field(None, max_length=120)
    problem: str | None = Field(None, max_length=1000)
    asks: list[str] | None = None
    needs_human: bool | None = None
    note: str | None = Field(None, max_length=500)


class AbuseVerdictBody(BaseModel):
    """The human decision on a flagged review."""

    verdict: str = Field(..., pattern="^(confirmed|dismissed)$")


class ReviewInsightListResponse(BaseModel):
    total: int
    items: list[ReviewInsightItem]


# ── AI Review Intelligence (LLM + RAG, verified) ──────────────

class IntelThemeOut(BaseModel):
    name: str
    mentions: int
    avg_rating: float
    positive_pct: int
    phrases: list[str] = []
    trend: str = "stable"


class IntelOpportunityOut(BaseModel):
    level: str
    title: str
    detail: str
    impact: str


class IntelStrengthOut(BaseModel):
    title: str
    mentions: int
    avg: float


class IntelActionOut(BaseModel):
    title: str
    detail: str


class IntelStatsOut(BaseModel):
    total: int
    avg_rating: float
    distribution: dict[str, int]
    positive: int
    neutral: int
    negative: int
    replied: int
    unanswered: int
    response_rate: int


class IntelEvidenceOut(BaseModel):
    quote: str
    rating: int


class IntelDimensionOut(BaseModel):
    """One scored business dimension. Bidirectional: praise + complaints."""

    key: str
    label: str
    standard: bool = True
    mentions: int = 0
    positive: int = 0
    negative: int = 0
    avg_rating: float = 0
    positive_pct: int = 0
    signal: str = "mixed"  # strong | mixed | weak
    confidence: str = "low"  # low | medium | high
    verdict: str = ""
    evidence: list[IntelEvidenceOut] = []


class IntelCompetitiveOut(BaseModel):
    """Where this business leads / trails the anonymised cohort.

    `scope` discloses what "competitors" means today: other businesses on the
    platform, not tracked named rivals.
    """

    wins: list[str] = []
    gaps: list[str] = []
    scope: str | None = None


class ReviewIntelligenceResponse(BaseModel):
    source: str  # "ai" | "fallback"
    model: str | None = None
    stats: IntelStatsOut
    summary: str
    themes: list[IntelThemeOut] = []
    opportunities: list[IntelOpportunityOut] = []
    strengths: list[IntelStrengthOut] = []
    actions: list[IntelActionOut] = []
    dimensions: list[IntelDimensionOut] = []
    competitive: IntelCompetitiveOut = IntelCompetitiveOut()
    scope_key: str = "90"
    rag_used: bool = False
    rag_chunks: int = 0
    rag_bank: str | None = None
    fallback_reason: str | None = None
    analyzed_at: str | None = None
    review_count: int = 0
    current_count: int = 0
    stale: bool = False


class AnalyzeIntelligenceRequest(BaseModel):
    channel_id: str | None = None
    days: int = Field(90, ge=1, le=365)
    databank_id: str | None = None
    # Explicit interval (month picker). When set, they win over `days` and get
    # their own cache slot, so re-selecting a month is free.
    date_from: str | None = None  # ISO date, inclusive
    date_to: str | None = None    # ISO date, exclusive


# ── Understand pillar ──────────────────────────────────────────────────

class TopicStat(BaseModel):
    name: str
    mentions: int
    positive: int
    neutral: int
    negative: int
    positive_pct: float
    trend_pct: float | None = None
    emerging: bool


class TopicsResponse(BaseModel):
    days: int
    topics: list[TopicStat]
    positive_topics: list[str]
    negative_topics: list[str]


class ProblemStat(BaseModel):
    name: str
    category: str = "other"
    mentions: int
    severity: str
    trend_pct: float | None = None
    status: str
    impact_score: float
    staff_named: int = 0
    serious: int = 0


class ComplaintTerm(BaseModel):
    name: str
    mentions: int


class ComplaintArea(BaseModel):
    category: str
    mentions: int
    staff_named: int = 0
    serious: int = 0
    trend_pct: float | None = None
    status: str
    top_terms: list[ComplaintTerm] = []


class ProblemsResponse(BaseModel):
    days: int
    problems: list[ProblemStat]
    by_area: list[ComplaintArea] = []


class ProductStat(BaseModel):
    name: str
    mentions: int
    positive: int
    negative: int
    positive_pct: float
    avg_rating: float | None = None
    trend_pct: float | None = None
    emerging: bool


class ProductsResponse(BaseModel):
    days: int
    products: list[ProductStat]
    most_loved: str | None = None
    most_criticized: str | None = None
    fastest_growing: str | None = None


# ── Grow pillar ────────────────────────────────────────────────────────

class VisibilityResponse(BaseModel):
    days: int
    impressions_maps: int
    impressions_trend_pct: float | None = None
    customer_actions: int
    actions_trend_pct: float | None = None
    click_through_pct: float | None = None


class ActionStat(BaseModel):
    total: int
    trend_pct: float | None = None


class AcquisitionResponse(BaseModel):
    days: int
    website_clicks: ActionStat
    call_clicks: ActionStat
    direction_requests: ActionStat
    customer_actions: ActionStat


class Opportunity(BaseModel):
    priority: int
    type: str
    title: str
    detail: str
class OpportunitiesResponse(BaseModel):
    days: int
    opportunities: list[Opportunity]


class KeywordStat(BaseModel):
    keyword: str
    impressions: int
    trend_pct: float | None = None


class KeywordsResponse(BaseModel):
    days: int
    available: bool
    keywords: list[KeywordStat]


# ── Benchmarking pillar ─────────────────────────────────────────────

class BranchBenchmark(BaseModel):
    channel_id: str
    name: str
    avg_rating: float
    reviews_total: int
    positive_pct: float
    response_rate: float
    reputation_score: int
    health_score: int | None = None
    rating_delta: float | None = None
    reviews_delta_pct: float | None = None
    velocity_ratio: float | None = None
    reviews_last_period: int = 0
    velocity_per_month: float | None = None
    impressions_maps: int = 0
    customer_actions: int = 0
    action_rate: float | None = None
    gap_vs_leader_per_year: int | None = None
    top_problem: str | None = None
    top_problem_mentions: int = 0
    rank: int


class BranchHighlight(BaseModel):
    channel_id: str
    name: str
    reasons: list[str]


class ServiceHighlight(BaseModel):
    name: str
    mentions: int = 0
    positive_pct: float = 0
    avg_rating: float | None = None
    negative: int = 0


class BranchRecommendation(BaseModel):
    channel_id: str
    name: str
    priority: str
    text: str


class BenchmarkResponse(BaseModel):
    days: int
    current_avg_rating: float
    similar_avg_rating: float
    current_reviews_total: int
    similar_reviews_total: int
    current_sentiment_positive_pct: float
    similar_sentiment_positive_pct: float
    current_response_rate: float
    similar_response_rate: float
    current_customer_actions: int
    similar_customer_actions: int
    current_reputation_score: int
    similar_reputation_score: int
    benchmark_text: str
    percentile_text: str
    outperforms: list[str]
    underperforms: list[str]
    competitive_opportunities: list[str]
    industry_trends: list[str]
    branches: list[BranchBenchmark] = []
    leader: BranchHighlight | None = None
    needs_attention: BranchHighlight | None = None
    recommendations: list[BranchRecommendation] = []
    top_services: list[ServiceHighlight] = []
    needs_fix_services: list[ServiceHighlight] = []
    top_topics: list[dict] = []
    # Owner-centric additions
    distribution: dict[str, dict] | None = None
    portfolio_health_score: int | None = None
    portfolio_action_rate: float | None = None
    portfolio_velocity_per_month: float | None = None
    portfolio_impressions: int | None = None
    portfolio_actions: int | None = None
    plain_summary: str | None = None
    # Tenant-cohort market view: your branches ranked against every other
    # Sayvors business in your city + category. No manual entry, no
    # synthetic aggregates.
    cohort: dict | None = None
    market: list[dict] = []
    my_rank: int | None = None
    # Recency + gap-to-4.5 cards. dicts keep the response stable while the
    # card copy evolves (same convention as `cohort`/`distribution`).
    recency: dict | None = None
    gap_to_target: dict | None = None
    # Pro: external nearby peer set (Places/crawler). None when not entitled
    # or when the provider is not configured.
    external: dict | None = None


class ExecutiveSummaryResponse(BaseModel):
    days: int
    headline: str
    avg_rating: float
    reputation_score: int
    health_score: int
    wins: list[str]
    problems: list[str]
    opportunity: str
    recommended_action: str
    benchmark_text: str


# ── Messaging overview (served from channel_daily_metrics rows only) ──

class MessagingChannelRow(BaseModel):
    channel_id: str
    platform: str
    label: str
    messages_in: int
    messages_out: int
    ai_handled_out: int = 0
    human_handled_out: int = 0
    messages_in_prev: int
    conversations: int
    conversations_prev: int
    response_rate: float | None = None
    median_first_response_seconds: int | None = None
    unanswered_now: int | None = None
    comments_in: int
    comments_replied: int


class MessagingTotals(BaseModel):
    messages_in: int
    messages_out: int
    ai_handled_out: int = 0
    ai_handled_out_prev: int = 0
    messages_in_prev: int
    messages_out_prev: int
    conversations: int
    conversations_prev: int
    response_rate: float | None = None
    response_rate_prev: float | None = None
    median_first_response_seconds: int | None = None
    median_first_response_seconds_prev: int | None = None
    p90_first_response_seconds: int | None = None
    unanswered_now: int | None = None
    oldest_unanswered_seconds: int | None = None
    as_of: datetime | None = None


class MessagingOverviewResponse(BaseModel):
    days: int
    # Meta's own "Very responsive to messages" gate: 90% answered, median
    # reply < 15 min. The UI draws the goal line here.
    goal: dict[str, float]
    totals: MessagingTotals
    channels: list[MessagingChannelRow]
    by_hour_in: list[int] = []  # 24-int heatmap feed, summed across the window



class PulseSource(BaseModel):
    platform: str
    count: int


class ReputationPulse(BaseModel):
    avg_rating: float
    rating_delta: float | None = None
    new_reviews: int
    new_reviews_delta_pct: float | None = None
    response_rate: float
    awaiting_reply: int
    oldest_wait_days: int | None = None
    sources: list[PulseSource] = []
    last_synced_at: datetime | None = None


class WaitingPulse(BaseModel):
    unanswered_texts: int
    missed_calls: int | None = None
    missed_calls_available: bool = False
    median_first_response_seconds: int | None = None
    waiting_over_1h: int
    oldest_unanswered_seconds: int | None = None
    business_hours: dict | None = None
    as_of: datetime | None = None


class LocationPulse(BaseModel):
    channel_id: str
    name: str
    platform: str
    new_reviews: int
    avg_rating: float | None = None
    response_rate: float
    unanswered: int
    below_threshold: bool


class OneThingPulse(BaseModel):
    kind: str
    category: str
    mentions: int
    trend_pct: float | None = None
    status: str | None = None
    staff_named: int = 0
    serious: int = 0
    top_terms: list[dict] = []
    period_days: int


class AttentionItem(BaseModel):
    kind: str
    severity: str
    title: str
    detail: str | None = None
    href: str | None = None


class PulseResponse(BaseModel):
    as_of: datetime
    period_days: int
    reputation: ReputationPulse
    waiting: WaitingPulse
    locations: list[LocationPulse] = []
    one_thing: OneThingPulse | None = None
    attention: list[AttentionItem] = []



class ThemeCardOut(BaseModel):
    name: str
    mentions: int
    negative: int
    negative_pct: float
    trend_pct: float | None = None
    top_location: str | None = None
    quote: str | None = None


class WhatChangedOut(BaseModel):
    low_reviews: int
    prior_low_reviews: int
    theme: str | None = None
    location: str | None = None
    example: str | None = None
    period_days: int = 7


class LocationSentimentOut(BaseModel):
    channel_id: str
    name: str
    avg_rating: float | None = None
    rating_trend: float | None = None
    top_negative_theme: str | None = None
    response_rate: float
    unanswered: int


class SummaryBulletOut(BaseModel):
    text: str
    n: int


class InsightsSummaryOut(BaseModel):
    bullets: list[SummaryBulletOut] = []
    review_count: int
    confidence: str
    source: str
    analyzed_at: datetime


class ActionCardOut(BaseModel):
    id: str
    subject: str
    title: str
    detail: str
    status: str
    negative_count: int
    review_count: int


class InsightsCardsResponse(BaseModel):
    days: int
    top_themes: list[ThemeCardOut] = []
    what_changed: WhatChangedOut
    sentiment_by_location: list[LocationSentimentOut] = []
    summary: InsightsSummaryOut
    action_plan: list[ActionCardOut] = []


class FunnelChannelOut(BaseModel):
    channel: str
    requests: int


class FunnelTriggerOut(BaseModel):
    trigger: str
    requests: int


class ReviewFunnelOut(BaseModel):
    requests_sent: int
    delivered: int
    clicked: int
    failed: int = 0
    reviews: int
    reviews_via_request: int
    conversion_rate: float | None = None
    avg_rating: float | None = None
    delivery_tracked: bool
    click_tracked: bool
    # The service always supplies this, but make it nullable so an older or
    # partial payload renders "—" instead of the frontend turning NaN into text.
    attribution_window_days: int | None = None
    by_channel: list[FunnelChannelOut] = []
    by_trigger: list[FunnelTriggerOut] = []


class ContactPlatformOut(BaseModel):
    platform: str
    contacts: int


class GrowthContactsOut(BaseModel):
    new_contacts: int
    prior_contacts: int
    delta_pct: float | None = None
    by_platform: list[ContactPlatformOut] = []
    attribution: str = "unknown"


class GrowthActionOut(BaseModel):
    kind: str
    title: str
    detail: str
    expected: str | None = None
    href: str | None = None


class RetentionOut(BaseModel):
    available: bool
    reason: str | None = None


class GrowthCardsResponse(BaseModel):
    days: int
    funnel: ReviewFunnelOut
    contacts: GrowthContactsOut
    retention: RetentionOut
    actions: list[GrowthActionOut] = []


class ReviewRequestIn(BaseModel):
    channel_id: str | None = None
    contact: str | None = None
    contact_name: str | None = None
    # whatsapp | instagram | facebook | email | in_person
    channel: str = "whatsapp"
    # manual | qr | after_visit | campaign
    trigger: str = "manual"
    status: str = "sent"
    # Server-side send for sms/email. WhatsApp/in-person stay client-side.
    deliver: bool = False
    # Optional; defaults to the tenant's currently active campaign.
    campaign_id: str | None = Field(default=None, max_length=36)


class ReviewRequestOut(BaseModel):
    id: str
    status: str
    sent_at: datetime
    channel: str
    sent_via: str | None = None
    link: str | None = None
    error: str | None = None


class ReviewRequestFailIn(BaseModel):
    error: str | None = Field(default=None, max_length=300)


class BulkContactIn(BaseModel):
    email: str | None = None
    phone: str | None = None
    name: str | None = None


class ReviewRequestBulkIn(BaseModel):
    channel_id: str | None = None
    # email | whatsapp
    channel: str = "email"
    contacts: list[BulkContactIn] = Field(default_factory=list, max_length=500)
    # now | batched
    mode: str = "now"
    batch_size: int = Field(10, ge=1, le=500)
    interval_minutes: int = Field(60, ge=1, le=10080)
    trigger: str = "campaign"
    subject: str | None = None
    body: str | None = None
    # Optional; defaults to the tenant's currently active campaign.
    campaign_id: str | None = Field(default=None, max_length=36)


class BulkQuotaOut(BaseModel):
    used: int
    max: int | None = None
    remaining: int | None = None
    requested: int
    # "month" for the plan's WhatsApp allowance, "24h" for the email cap.
    window: str = "month"


class ReviewRequestBulkOut(BaseModel):
    queued: int
    sent_now: int
    scheduled: int
    skipped: int
    skipped_quota: int = 0
    quota: BulkQuotaOut | None = None


class ReviewRequestItemOut(BaseModel):
    id: str
    contact: str | None = None
    contact_name: str | None = None
    channel: str
    trigger: str
    status: str
    sent_via: str | None = None
    sent_at: datetime
    clicked_at: datetime | None = None
    reviewed_at: datetime | None = None
    error: str | None = None
    link: str | None = None


class ReviewRequestListOut(BaseModel):
    items: list[ReviewRequestItemOut] = []
    total: int
    counts: dict[str, int] = {}


class ReviewRequestRetryOut(BaseModel):
    retried: int


class PublicReviewLandingOut(BaseModel):
    """Public location identity for the Sayvors-hosted review page.

    ``session_token`` is only returned when the URL is a stable share link;
    the frontend uses it for the rating/feedback/Google calls so each visitor
    has an independent response row.
    """

    business_name: str
    location: str | None = None
    category: str | None = None
    image_url: str | None = None
    session_token: str | None = None


class PublicReviewRatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    # Optional visitor-provided name for share links; ignored when the
    # per-recipient request already carries a named contact.
    name: str | None = Field(default=None, max_length=120)


class ReviewSuggestionOut(BaseModel):
    tag: str
    text: str


class PublicReviewRatingOut(BaseModel):
    # google: show starter lines + continue to the Google review composer.
    # feedback: show the private feedback form.
    mode: str
    suggestions: list[ReviewSuggestionOut] = []
    google_review_url: str | None = None


class PublicReviewFeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=2)
    message: str = Field(min_length=4, max_length=2000)
    name: str | None = Field(default=None, max_length=120)

    @field_validator("message", mode="before")
    @classmethod
    def _strip_message(cls, value):
        return value.strip() if isinstance(value, str) else value


class PublicReviewFeedbackOut(BaseModel):
    status: str


class ReviewFeedbackItemOut(BaseModel):
    id: str
    review_request_id: str
    rating: int
    feedback: str | None = None
    contact: str | None = None
    contact_name: str | None = None
    channel_id: str | None = None
    location_name: str | None = None
    created_at: datetime
    feedback_submitted_at: datetime | None = None
    google_clicked_at: datetime | None = None


class ReviewFeedbackSummaryOut(BaseModel):
    total_responses: int
    feedback_count: int
    google_click_count: int
    average_rating: float | None = None
    rating_counts: dict[str, int] = {}


class ReviewFeedbackListOut(BaseModel):
    items: list[ReviewFeedbackItemOut] = []
    total: int
    summary: ReviewFeedbackSummaryOut


class ReviewTemplateIn(BaseModel):
    # email | whatsapp
    channel: str = "email"
    tone: str = "friendly"


class ReviewTemplateOut(BaseModel):
    subject: str
    body: str
    source: str  # ai | fallback


class GoogleQuestionAnswerOut(BaseModel):
    id: str
    channel_id: str
    question_id: str
    question_text: str
    asker_name: str | None = None
    asker_profile_photo_url: str | None = None
    question_created_at: datetime | None = None
    answer_text: str | None = None
    answerer_name: str | None = None
    answer_type: str | None = None
    answer_created_at: datetime | None = None
    last_synced_at: datetime | None = None
    is_answered: bool = False
    is_ignored: bool = False
    upvote_count: int = 0
    draft_answer_text: str | None = None
    draft_status: str = "none"
    draft_error: str | None = None
    draft_generated_at: datetime | None = None
    draft_approved_at: datetime | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class GoogleQuestionAnswerListOut(BaseModel):
    items: list[GoogleQuestionAnswerOut] = []
    total: int
    unanswered_count: int
    ignored_count: int


class GoogleQuestionDraftIn(BaseModel):
    # Optional manual text. When omitted, the reply engine generates a draft.
    answer_text: str | None = Field(None, min_length=1, max_length=4000)


class GoogleQuestionAnswerIn(BaseModel):
    answer_text: str = Field(..., min_length=1, max_length=4000)

"""Analytics & business intelligence models.

Everything the intelligence layer needs is stored in PostgreSQL:

- ReviewInsight       per-review AI enrichment (sentiment, topics, products,
                      problems) — the "Understand" data set
- LocationDailyMetric per-channel daily rollups (review counts, sentiment
                      split, Google impressions/actions) — the "Grow" data set
- SearchKeywordStat per-channel daily search-keyword impressions (native
                      Google Performance API only)

Events flow through the outbox → Kafka (`review-events`, `metrics-events`),
mirroring the existing event architecture in `modules/outbox`.
"""
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Enum, Float, ForeignKey, Index, Integer, JSON, SmallInteger, String, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base
from ...db_indexes import register_postgres_index_ddl
from .subjects import SUBJECT_KEYS

# A JSON list column with no server default is a trap: `default=list` only
# applies when *this* SQLAlchemy version builds the INSERT. Any writer that
# omits the column — an older process still running against the new schema, a
# raw insert, a migration that added the column later — leaves NULL, and a NULL
# then fails list validation and 500s the endpoint that reads the whole table.
# The literal is written unquoted-cast so it is valid on both Postgres and the
# SQLite the tests run on.
_EMPTY_JSON = text("'[]'")


class ReviewInsight(Base):
    """AI-enriched view of one Google review (idempotent upsert target)."""

    __tablename__ = "review_insights"
    __table_args__ = (
        UniqueConstraint("channel_id", "review_id", name="uq_review_insights_channel_review"),
        # The reviews page filters by tenant and orders by created_at desc.
        # The single-column user_id index forces a sort of every review the
        # tenant has; this one returns the page already ordered.
        Index("ix_review_insights_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    # Google review resource name: accounts/{a}/locations/{l}/reviews/{r}
    review_id: Mapped[str] = mapped_column(String(500), index=True)
    rating: Mapped[int] = mapped_column(Integer)
    review_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Reviewer profile photo (Google profilePhotoUrl). UI falls back to
    # initials when null.
    reviewer_photo_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # positive / neutral / negative (LLM or heuristic)
    sentiment: Mapped[str] = mapped_column(
        Enum("positive", "neutral", "negative", name="review_sentiment"),
        default="neutral",
        index=True,
    )
    # -1.0 .. 1.0
    sentiment_score: Mapped[float] = mapped_column(Float, default=0.0)
    # [{"name": "service", "sentiment": "positive"}, ...]
    topics: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)
    # [{"name": "Chicken Burger", "sentiment": "positive"}, ...]
    products: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)
    # [{"name": "slow service", "severity": "high"}, ...]
    problems: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)
    # pending -> done | failed
    enrichment_status: Mapped[str] = mapped_column(
        Enum("pending", "done", "failed", name="enrichment_status"),
        default="pending",
        index=True,
    )
    # Response bookkeeping (response-rate / response-time metrics)
    replied: Mapped[bool] = mapped_column(Boolean, default=False)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set when the reviewer deleted the review or Google removed it —
    # the review is still cached locally but no reply is possible.
    skipped: Mapped[bool] = mapped_column(Boolean, default=False)
    # Reviewer edited the review after we first synced it (detected by
    # content comparison at sync time).
    # Cleared when the updated reply is posted or the edit is dismissed.
    edited: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    previous_review_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Merchant dismissed the draft (rejected in Outbox): sync/worker must
    # not auto-draft again. Cleared when the reviewer edits the review
    # (new content) — manual regenerate/retry bypass it regardless.
    draft_dismissed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Link to the review on Google, for "View on Google".
    review_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Photos the reviewer attached, stored as
    # [{url, kind, label, source_url}]. `url` points at OUR copy under
    # /media-files, because Google's thumbnailUrl is a short-lived FIFE link
    # that stops resolving within hours. `source_url` is kept only to detect
    # a changed photo on the next sync.
    media: Mapped[list | None] = mapped_column(
        JSON, default=list, server_default=_EMPTY_JSON, nullable=True
    )
    # Per-review meaning record — the layer the intelligence report reads
    # instead of re-interpreting raw text. See analytics/subjects.py for the
    # closed vocabulary and the evidence rule that stops the model inventing
    # complaints. `source` is "llm" | "heuristic" | "human"; a human
    # correction is never overwritten by a re-analysis.
    meaning: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Last sync that returned this review. A complete sync that does not
    # include it means Google no longer serves it (reviewer deleted, Google
    # removed, or filtered) — see `removed_at`.
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when a complete sync stopped returning the review. Soft: the row and
    # its replies are kept for history, and cleared automatically if the
    # review reappears. Distinct from `skipped`, which the merchant sets by hand.
    removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    # Consecutive complete syncs that did NOT return this review. Reset to 0
    # on every sighting. A review is only called deleted after several misses,
    # so a single flaky fetch can never hide a live review.
    missed_syncs: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Merchant flagged the review as abusive / violating Google's policies.
    # Google's API cannot submit the report, so Sayvors tracks the decision
    # and the merchant files it in the Business Profile UI.
    abuse_flagged: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # When the merchant confirmed they filed the report with Google.
    abuse_reported_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    abuse_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # AI triage. `abuse_score` 0..1 is the model's confidence that this review
    # breaks Google's content policies; `abuse_verdict` is the human decision
    # (None = not yet reviewed). The AI never acts on its own.
    abuse_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    abuse_labels: Mapped[list | None] = mapped_column(
        JSON, default=list, server_default=_EMPTY_JSON, nullable=True
    )
    abuse_verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)
    abuse_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When Google last updated the review (bucket date for daily rollups)
    review_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LocationIssue(Base):
    """One addressable problem at one location, derived from checked meaning.

    "Fix this" on the dashboard used to link to the review list, which promised
    a fix and delivered reading. This is the thing it should have pointed at: a
    tracked item with a fix, the evidence behind it, and a status the merchant
    owns.

    Two decisions shape the schema:

    The evidence is a frozen snapshot rather than a live join. If the page
    queried `review_insights` directly, an issue marked done could silently
    resurrect as new reviews arrived and nobody would know why. Snapshotting
    makes the issue a stable object you can reason about; `last_seen_at` tells
    you it is still active.

    `status` is never written by the refresh path. The merchant closes their
    own issues, which is what keeps `avg_rating` before and after `resolved_at`
    answerable — the only way to learn whether the fix actually worked.
    """

    __tablename__ = "location_issues"
    __table_args__ = (
        # One open item per subject per location. A resolved issue keeps its
        # row, so the unique index covers the pair without the status.
        UniqueConstraint("channel_id", "subject", name="uq_location_issue_channel_subject"),
        # The list endpoint is always "my issues, worst first" within a scope.
        Index("ix_location_issues_user_channel_status", "user_id", "channel_id", "status"),
        # The subject must be a real member of the closed vocabulary. Enforced
        # in the database as well as in code, because an invented category is
        # exactly the failure this whole layer exists to prevent.
        CheckConstraint(
            "subject IN (" + ", ".join(f"'{s}'" for s in sorted(SUBJECT_KEYS)) + ")",
            name="ck_location_issue_subject_vocab",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    # A key from the meaning layer's closed vocabulary, never free text.
    subject: Mapped[str] = mapped_column(String(60), index=True)

    # Impact, snapshotted at refresh. Frozen for the same reason the evidence
    # is: the number the merchant reacted to must not move underneath them.
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    negative_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_rating: Mapped[float] = mapped_column(Float, default=0.0)
    # [{"review_id", "quote", "rating"}] — quotes are verbatim spans the meaning
    # layer already checked against the source review.
    evidence: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)

    # The fix. Written from the deterministic playbook, never by the model.
    title: Mapped[str] = mapped_column(String(120), default="")
    detail: Mapped[str] = mapped_column(String(300), default="")

    status: Mapped[str] = mapped_column(
        Enum(
            "open", "in_progress", "done", "dismissed",
            name="location_issue_status",
        ),
        default="open",
        nullable=False,
        server_default="open",
        index=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Reserved for assigning the work and notifying someone. Deliberately not a
    # foreign key: there is no team table yet, and a dangling FK is worse than
    # a column waiting to be filled.
    assignee_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assignee_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notified_channel: Mapped[str | None] = mapped_column(String(32), nullable=True)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewProblemIssue(Base):
    """One AI-detected complaint theme, tracked across reviews (tenant-wide).

    Unlike `LocationIssue` (which groups reviews into the closed subject
    vocabulary), this row captures the free-text problem names the enrichment
    layer writes onto reviews — e.g. "lack of respect for customers". The
    merchant fixes/dismisses them here; the status feeds the AI's grounding so
    it knows a complaint was addressed.

    `channel_id` is informational only (the most recent channel the problem
    appeared on); an issue is tenant-wide, so one row per problem name.
    """

    __tablename__ = "review_problem_issues"
    __table_args__ = (
        UniqueConstraint("user_id", "problem", name="uq_review_problem_issue_user_problem"),
        Index("ix_review_problem_issues_user_status", "user_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # The free-text problem as the enrichment layer named it, normalised.
    problem: Mapped[str] = mapped_column(String(255), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    # Latest snapshot, recomputed from current reviews on refresh.
    mentions_last: Mapped[int] = mapped_column(Integer, default=0)
    negative_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_rating: Mapped[float] = mapped_column(Float, default=0.0)
    impact_last: Mapped[float] = mapped_column(Float, default=0.0)
    # [{"review_id", "quote", "rating", "reviewer"}] — latest snippet quotes.
    evidence: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)

    title: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(String(400), default="")

    status: Mapped[str] = mapped_column(
        Enum(
            "open", "in_progress", "done", "dismissed",
            name="review_problem_issue_status",
        ),
        default="open",
        nullable=False,
        server_default="open",
        index=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Mentions at the moment the merchant marked it done; if the problem
    # resurfaces beyond this, the issue reopens so the fix is re-checked.
    mentions_at_resolve: Mapped[int | None] = mapped_column(Integer, nullable=True)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LocationDailyMetric(Base):
    """One row per channel per day: review rollup + Google performance metrics."""

    __tablename__ = "location_daily_metrics"
    __table_args__ = (
        UniqueConstraint("channel_id", "date", name="uq_location_daily_channel_date"),
        # Analytics reads a tenant's date range and orders by date. Two
        # single-column indexes force Postgres to choose one and sort the
        # result; this composite serves the filter and the ORDER BY.
        Index("ix_location_daily_metrics_user_date", "user_id", "date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    date: Mapped[datetime] = mapped_column(Date, index=True)

    # ── Review rollups (recomputed from review_insights) ──
    reviews_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_rating: Mapped[float] = mapped_column(Float, default=0.0)
    positive_count: Mapped[int] = mapped_column(Integer, default=0)
    neutral_count: Mapped[int] = mapped_column(Integer, default=0)
    negative_count: Mapped[int] = mapped_column(Integer, default=0)
    replies_count: Mapped[int] = mapped_column(Integer, default=0)

    # ── Google performance (Business Profile Performance API) ──
    impressions_maps_desktop: Mapped[int] = mapped_column(Integer, default=0)
    impressions_maps_mobile: Mapped[int] = mapped_column(Integer, default=0)
    website_clicks: Mapped[int] = mapped_column(Integer, default=0)
    call_clicks: Mapped[int] = mapped_column(Integer, default=0)
    direction_requests: Mapped[int] = mapped_column(Integer, default=0)

    # Room for future metrics without a migration (e.g. bookings, menu interactions)
    extra: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ChannelDailyMetric(Base):
    """One row per messaging channel per day: conversation rollups.

    The messaging analog of `location_daily_metrics`. Written ONLY by the
    rollup worker (`messaging_rollup.py`) — every analytics read of this
    table serves stored rows; nothing derives numbers from
    `channel_messages` at request time.

    Response-time semantics: a conversation is (channel_id, contact_phone_hash).
    FRT = the day's first inbound → the next outbound in that thread, and a
    reply may land up to 48h after the inbound — each worker pass recomputes
    the last 2 days so late replies land in the right row, and rows freeze
    after that (a reply 3+ days later is not counted; rare and honest).

    Raw per-conversation FRTs ride in `frt_samples` (capped, evenly thinned)
    so a window median/p90 is computed from real samples instead of
    averaging daily medians.
    """

    __tablename__ = "channel_daily_metrics"
    __table_args__ = (
        UniqueConstraint("channel_id", "date", name="uq_channel_daily_channel_date"),
        # Same shape as location_daily_metrics: tenant + date range, ordered
        # by date. Keeps growth/messaging analytics off a sort of every row.
        Index("ix_channel_daily_metrics_user_date", "user_id", "date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    date: Mapped[datetime] = mapped_column(Date, index=True)

    # ── Message volume ──
    messages_in: Mapped[int] = mapped_column(Integer, default=0)
    messages_out: Mapped[int] = mapped_column(Integer, default=0)

    # ── Conversations & response health ──
    # Distinct non-null contact_phone with ≥1 inbound that day.
    conversations_in: Mapped[int] = mapped_column(Integer, default=0)
    # Of those, how many got ≥1 outbound reply (within the 48h lookback).
    conversations_replied: Mapped[int] = mapped_column(Integer, default=0)
    median_first_response_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    p90_first_response_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The day's real FRT values, seconds, ascending, thinned to ≤500 samples.
    frt_samples: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)
    # Snapshot-only (today's row): conversations with inbound and no reply
    # yet, and the age of the oldest. NULL on frozen days.
    unanswered_open: Mapped[int | None] = mapped_column(Integer, nullable=True)
    oldest_unanswered_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # ── Comments (inbox on the tenant's own media) ──
    comments_in: Mapped[int] = mapped_column(Integer, default=0)
    # Inbound comments that received ≥1 direct outbound reply.
    comments_replied: Mapped[int] = mapped_column(Integer, default=0)

    # ── Future pillars (filled by later phases, columns exist so the
    #    rollup worker never needs a second migration) ──
    ai_handled_out: Mapped[int] = mapped_column(Integer, default=0)  # needs handled_by flag
    human_handled_out: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # needs handled_by flag
    contacts_new: Mapped[int] = mapped_column(Integer, default=0)  # first-ever inbound that day
    followers_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # daily snapshot
    posts_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # daily snapshot
    # 24 ints, UTC-hour buckets of inbound volume — heatmap feed (later phase).
    by_hour_in: Mapped[list] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON)

    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Bumped when the rollup logic changes in a way that invalidates stored
    # rows (the contact grouping moved from Fernet ciphertext to the stable
    # HMAC). 0 = pre-versioned; the worker recomputes stale rows in bounded
    # slices, then a normal pass is back to the last three days.
    rollup_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewIntelligenceReport(Base):
    """Cached AI review-intelligence analysis (analyze once, serve many).

    One row per (user, channel scope, window). Recomputed only when the
    user presses Analyze — the UI serves this row otherwise.
    """

    __tablename__ = "review_intelligence_reports"
    __table_args__ = (
        UniqueConstraint("user_id", "channel_id", "scope_key", name="uq_intel_report_scope"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    # "" means all channels; otherwise the channel id.
    channel_id: Mapped[str] = mapped_column(String(36), default="")
    # Rolling-window length for preset intervals; 0 for an explicit date range.
    days: Mapped[int] = mapped_column(Integer, default=90)
    # Cache identity for the interval: "7"/"30"/"90"/"365"/"all" for presets,
    # or "2026-09-01..2026-09-30" for a custom month range. Nullable matches
    # the migrated table; the default still fills every ORM insert.
    scope_key: Mapped[str | None] = mapped_column(String(40), default="90", nullable=True)

    source: Mapped[str] = mapped_column(String(16), default="fallback")  # ai | fallback
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    themes: Mapped[list] = mapped_column(JSON, default=list)
    opportunities: Mapped[list] = mapped_column(JSON, default=list)
    strengths: Mapped[list] = mapped_column(JSON, default=list)
    actions: Mapped[list] = mapped_column(JSON, default=list)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    # Business Health Scorecard (standard dimensions + LLM-discovered extras).
    dimensions: Mapped[list | None] = mapped_column(JSON, default=list, nullable=True)
    # Where this business leads / trails the anonymised cohort.
    competitive: Mapped[dict | None] = mapped_column(JSON, default=dict, nullable=True)
    rag_used: Mapped[bool] = mapped_column(Boolean, default=False)
    rag_chunks: Mapped[int] = mapped_column(Integer, default=0)
    rag_bank: Mapped[str | None] = mapped_column(String(36), nullable=True)
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Review count at analysis time (staleness signal).
    review_count: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class SearchKeywordStat(Base):
    """Daily search-keyword impressions per channel (Grow data set).

    Populated ONLY for native-Google channels: keyword breakdowns come from
    the Business Profile Performance API (SEARCH_KEYWORD_IMPRESSIONS). A
    channel without native OAuth gets an honest empty state, never fake rows.
    """

    __tablename__ = "search_keyword_stats"
    __table_args__ = (
        UniqueConstraint("channel_id", "keyword", "date", name="uq_keyword_channel_day"),
        # Keyword reports query one tenant over a date range and group by
        # keyword; the composite keeps the range scan inside the tenant.
        Index("ix_search_keyword_stats_user_date", "user_id", "date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    keyword: Mapped[str] = mapped_column(String(255), index=True)
    date: Mapped[datetime] = mapped_column(Date, index=True)
    impressions: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ConversationInsight(Base):
    __tablename__ = "conversation_insights"
    __table_args__ = (
        # Unique index (not a UniqueConstraint) to match the migrated object
        # name, so a models-only rebuild and the migration chain agree.
        Index(
            "ix_conversation_insights_tenant_window",
            "tenant_id",
            "window_start",
            "window_end",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    window_start: Mapped[datetime] = mapped_column(Date, nullable=False)
    window_end: Mapped[datetime] = mapped_column(Date, nullable=False)
    insights: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class MarketBenchmark(Base):
    __tablename__ = "market_benchmarks"
    __table_args__ = (
        # Unique index name matches the migration; see ConversationInsight.
        Index(
            "ix_market_benchmarks_date_scope",
            "date",
            "scope_market",
            "scope_network",
            "metric",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    date: Mapped[datetime] = mapped_column(Date, nullable=False, index=True)
    scope_market: Mapped[str] = mapped_column(String(64), nullable=False, server_default="global")
    scope_network: Mapped[str] = mapped_column(String(32), nullable=False, server_default="all")
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    median: Mapped[float | None] = mapped_column(Float, nullable=True)
    p25: Mapped[float | None] = mapped_column(Float, nullable=True)
    p75: Mapped[float | None] = mapped_column(Float, nullable=True)
    business_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


# Expression + partial indexes over the JSON `meaning` column. PostgreSQL-only;
# registered here so a models-only rebuild still gets them.
register_postgres_index_ddl(
    ReviewInsight.__table__,
    [
        "CREATE INDEX IF NOT EXISTS ix_review_insights_meaning_needs_human "
        "ON review_insights (((meaning ->> 'needs_human')::boolean)) "
        "WHERE meaning IS NOT NULL AND (meaning ->> 'needs_human') = 'true'",
        "CREATE INDEX IF NOT EXISTS ix_review_insights_meaning_subject "
        "ON review_insights ((meaning ->> 'subject')) "
        "WHERE meaning IS NOT NULL",
    ],
    names=[
        "ix_review_insights_meaning_needs_human",
        "ix_review_insights_meaning_subject",
    ],
)


class GoogleQuestionAnswer(Base):
    """One Q&A pair from a Google Business Profile listing.

    Google sends no webhooks for questions, so they are discovered by
    polling `accounts/{account}/locations/{location}/questions` (see
    reviews_worker.py). Merchant answers and customer questions are both
    stored; only merchant answers are ever posted back to Google.

    `question_id` is the full resource name
    ``accounts/{a}/locations/{l}/questions/{q}``.
    """

    __tablename__ = "google_question_answers"
    __table_args__ = (
        # One question per listing — duplicates across polls are deduped.
        UniqueConstraint("channel_id", "question_id", name="uq_google_qa_channel_question"),
        # The dashboard reads “my open questions, newest first”; this composite
        # serves filter + ORDER BY without a sort.
        Index("ix_google_qa_channel_created", "channel_id", "created_at"),
        # Answering status is a common filter (“needs my answer”).
        Index("ix_google_qa_channel_answered", "channel_id", "is_answered"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    # Google question resource name: accounts/{a}/locations/{l}/questions/{q}
    question_id: Mapped[str] = mapped_column(String(500), index=True)
    question_text: Mapped[str] = mapped_column(Text)
    asker_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    asker_profile_photo_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    question_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Only merchant answers are posted back to Google. Customer answers are
    # stored read-only.
    answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    answerer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    answer_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    answer_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_answered: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    upvote_count: Mapped[int] = mapped_column(Integer, default=0)
    # Merchant draft flowing through the same approval gate as review replies.
    # The draft is never visible on Google; `answer_text` is the live posted
    # answer. `draft_status`: none | pending_approval | posted | rejected |
    # failed.
    draft_answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_status: Mapped[str] = mapped_column(
        String(24), default="none", server_default="none", index=True
    )
    draft_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    draft_generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    draft_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewCampaign(Base):
    """A time-boxed "please review us" campaign for one tenant.

    A campaign is the planning record (window, copy, plan-limited duration) and
    the result rollup (sent/clicked/reviewed). Individual sends stay in
    ReviewRequest with a campaign_id, so the existing delivery and attribution
    machinery is reused rather than duplicated.
    """

    __tablename__ = "review_campaigns"
    __table_args__ = (
        Index("ix_review_campaigns_tenant_created", "tenant_id", "created_at"),
        Index("ix_review_campaigns_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    # scheduled | active | ended | cancelled — derived from the window, stored
    # for stable listings; cancelled is the only manual terminal state.
    status: Mapped[str] = mapped_column(String(16), default="scheduled", server_default="scheduled")
    message_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="SET NULL"), nullable=True
    )
    # The source campaign when this row was created by duplicate/reuse.
    duplicated_from: Mapped[str | None] = mapped_column(String(36), nullable=True)
    recipient_count: Mapped[int] = mapped_column(Integer, default=0)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    clicked_count: Mapped[int] = mapped_column(Integer, default=0)
    reviewed_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewRequest(Base):
    """One review-request send, recorded when a merchant asks a customer.

    The Growth funnel needs a denominator: "21 reviews" is only a result when
    it is "21 reviews from 420 requests". Delivery/click events are recorded
    when the channel reports them; until then the UI labels the untracked
    stages instead of inventing numbers.

    `trigger` is the how: manual, qr, after_visit, campaign, share, assistant.
    `channel` is the medium: whatsapp, instagram, facebook, sms, email,
    in_person, link. Keeping them separate lets the ask-timing card compare
    "QR 12%" with "SMS 2h 6%".
    """

    __tablename__ = "review_requests"
    __table_args__ = (
        Index("ix_review_requests_user_sent", "user_id", "sent_at"),
        Index("ix_review_requests_user_status", "user_id", "status"),
        Index("ix_review_requests_user_channel", "user_id", "channel"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Optional parent campaign. NULL keeps every pre-campaign ask working.
    campaign_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("review_campaigns.id", ondelete="SET NULL"),
        nullable=True, index=True
    )
    # Hash-safe contact identifier: phone (E.164-ish) or email. No message body.
    contact: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # whatsapp | instagram | facebook | sms | email | in_person | link
    channel: Mapped[str] = mapped_column(String(20), default="whatsapp", server_default="whatsapp")
    # manual | qr | after_visit | campaign | share | assistant
    trigger: Mapped[str] = mapped_column(String(30), default="manual", server_default="manual")
    # sent | delivered | clicked | reviewed | failed | opted_out
    status: Mapped[str] = mapped_column(String(16), default="sent", server_default="sent")
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clicked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The review this request produced, when the platform can match it.
    review_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Opaque click token used by the public redirect. Unique + indexed so the
    # click endpoint is a single lookup; null for in-person/manual asks that
    # never get a tracked link.
    token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    # Where the click redirects (Google "write a review" URL for this listing).
    review_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # How it was delivered: whatsapp_manual | sms | email | in_person.
    sent_via: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Provider/validation failure reason. Never exposed to customers.
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Rendered copy captured at queue time, so a later template edit does not
    # change an already-scheduled send.
    subject: Mapped[str | None] = mapped_column(String(200), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewResponse(Base):
    """One customer's response on the Sayvors-hosted review landing page.

    Exactly one row per ReviewRequest token (upserted on re-rating). ``rating``
    is the star chosen on the page; 3-5 stars unlock the Google review target,
    while 1-2 stars may add private feedback encrypted at rest. Keeping this
    separate from ``review_requests`` avoids widening the high-volume request
    log with large text columns and lets the tenant query feedback by rating.
    """

    __tablename__ = "review_responses"
    __table_args__ = (
        UniqueConstraint(
            "review_request_id", name="uq_review_responses_request"
        ),
        CheckConstraint(
            "rating >= 1 AND rating <= 5",
            name="ck_review_responses_rating",
        ),
        Index("ix_review_responses_user_created", "user_id", "created_at"),
        Index("ix_review_responses_user_rating", "user_id", "rating"),
        Index(
            "ix_review_responses_channel_created",
            "channel_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    review_request_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("review_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    channel_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("channels.id", ondelete="SET NULL"),
        nullable=True,
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # Free-form customer input: encrypted with the channel message cipher at
    # rest (may contain phone/email/health or other PII).
    feedback_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    google_clicked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class CompetitorSnapshotHistory(Base):
    """One monthly history row for an external competitor.

    CompetitorSnapshot is the current peer set (one row per place). This table
    keeps one row per peer per calendar month so rating/review-count deltas and
    velocity can be shown without growing on every manual refresh. Refreshes
    upsert the current month's row; the comparison reads the latest prior
    month. That keeps the table bounded at ~20 peers × 24 months per active
    tenant instead of one row per click.
    """

    __tablename__ = "competitor_snapshot_history"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "place_id", "source", "period_start",
            name="uq_competitor_history_period",
        ),
        Index(
            "ix_competitor_history_user_place_period",
            "user_id", "place_id", "period_start",
        ),
        Index("ix_competitor_history_user_period", "user_id", "period_start"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    place_id: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    photos_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    source: Mapped[str] = mapped_column(String(20), default="google_places", server_default="google_places")
    query_radius_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    query_category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # First day of the month this row describes; the unique key is per month.
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    # Last time this month's row was refreshed.
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class CompetitorSnapshot(Base):
    """One external competitor listing captured for a tenant's peer set.

    The source is explicit: "google_places" (Places API New) today, with room
    for a licensed crawler/aggregator later. Snapshots are upserted per
    (user_id, place_id, source) and stamped with fetched_at, so the benchmark
    can disclose the peer radius, sample size, and age instead of presenting
    a black-box median.

    This table is intentionally separate from Sayvors tenants: the peer set is
    external businesses that are not customers of the platform.
    """

    __tablename__ = "competitor_snapshots"
    __table_args__ = (
        UniqueConstraint("user_id", "place_id", "source", name="uq_competitor_user_place_source"),
        Index("ix_competitor_snapshots_user_fetched", "user_id", "fetched_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    place_id: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    photos_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    distance_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # google_places | crawler | manual
    source: Mapped[str] = mapped_column(String(20), default="google_places", server_default="google_places")
    # The query that produced the row, for provenance (radius/category text).
    query_radius_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    query_category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class RatingMonthlyRollup(Base):
    """Persisted monthly rating aggregate for the rating-movement chart.

    One row per (tenant, location scope, month) where reviews exist. The
    endpoint computes these from ``review_insights`` only when the scope stamp
    is stale, so page reloads read a handful of rollup rows instead of
    scanning the tenant's review history every time.
    """

    __tablename__ = "rating_monthly_rollups"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_channel_id",
            "month_start",
            name="uq_rating_rollup_scope_month",
        ),
        Index("ix_rating_rollup_tenant_month", "tenant_id", "month_start"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE")
    )
    # "" = all locations combined; otherwise the channel id.
    scope_channel_id: Mapped[str] = mapped_column(
        String(36), default="", server_default=""
    )
    month_start: Mapped[date] = mapped_column(Date)
    reviews_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RatingRollupStamp(Base):
    """Freshness marker for one tenant/location-scope rating rollup."""

    __tablename__ = "rating_rollup_stamps"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_channel_id",
            name="uq_rating_rollup_stamp_scope",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE")
    )
    scope_channel_id: Mapped[str] = mapped_column(
        String(36), default="", server_default=""
    )
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class CompetitorChange(Base):
    """Audit row for a field change detected on a tracked competitor.

    Written when an approved Google Places refresh compares a newly fetched
    peer against the stored snapshot (rating, review count, name, category or
    address changed). Keeps Guard competitor monitoring auditable without a
    per-tick snapshot table; the bounded history is queried by Guard.
    """

    __tablename__ = "competitor_changes"
    __table_args__ = (
        Index(
            "ix_competitor_changes_tenant_detected",
            "tenant_id",
            "detected_at",
        ),
        Index(
            "ix_competitor_changes_tenant_place_detected",
            "tenant_id",
            "place_id",
            "detected_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    place_id: Mapped[str] = mapped_column(String(255))
    competitor_name: Mapped[str] = mapped_column(String(255))
    field: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(120))
    old_value: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    new_value: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(
        String(20), default="google_places", server_default="google_places"
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class StaffMember(Base):
    """One employee of the business, per branch. NOT a login user.

    The owner curates this list on the Team page. It exists so review mentions
    ("Ahmad was so supportive") can be attached to a real person and counted
    per employee. `listing_id` is the Google location (branch) the employee
    works at, matching the channel/listing ids used everywhere else.

    `aliases` carries the name variants customers actually type
    (["Ahmed", "Ahmad"], ["Al Bakhair", "albakhair"]). `normalized_name` is
    the matcher key (see analytics/staff_match.py) and is unique per
    (tenant, listing) so the same person is not registered twice.

    `active` is a soft-disable: past mentions and history survive, the
    employee just stops being offered in the UI.
    """

    __tablename__ = "staff_members"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "listing_id", "normalized_name",
            name="uq_staff_members_user_listing_name",
        ),
        Index("ix_staff_members_user_listing", "user_id", "listing_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    listing_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(120))
    # Matcher key: lowercase, diacritics/tatweel stripped, alef/hamza unified.
    normalized_name: Mapped[str] = mapped_column(String(120))
    aliases: Mapped[list | None] = mapped_column(JSON, default=list, server_default=_EMPTY_JSON, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    # ── Profile (the employee's own page) ──────────────────────────────
    # The registry started as name + branch only, enough to attach review
    # mentions. A profile page needs a face and a way to reach the person, so
    # these are optional merchant-entered fields. `avatar_storage_key` is the
    # object key behind `avatar_url`, kept so replacing the picture can delete
    # the one it supersedes (same pattern as users.avatar_storage_key).
    avatar_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    avatar_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class ReviewStaffMention(Base):
    """One detected employee mention in one review.

    Written by the mention pass that runs after meaning extraction. A mention
    that matches no registered employee is still stored, with
    `staff_member_id = NULL` — the "unassigned names" bucket the owner can
    resolve later (assign to an employee, or add the name as a new one, and
    the rows retro-link).

    `review_created_at` is snapshotted so per-employee aggregation and trends
    never need a join back to review_insights.
    """

    __tablename__ = "review_staff_mentions"
    __table_args__ = (
        # One mention row per (review, normalized name): the same review
        # naming "Ahmad" twice, or naming two employees, is fine, but the
        # enrichment re-run must not duplicate rows.
        UniqueConstraint(
            "user_id", "channel_id", "review_id", "name_normalized",
            name="uq_staff_mentions_review_name",
        ),
        Index("ix_staff_mentions_user_staff_date", "user_id", "staff_member_id", "review_created_at"),
        Index("ix_staff_mentions_user_unmatched", "user_id", "name_normalized"),
        Index("ix_staff_mentions_review", "channel_id", "review_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    review_id: Mapped[str] = mapped_column(String(500), nullable=False)
    # NULL = a name we saw but no employee matches (the unassigned bucket).
    staff_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("staff_members.id", ondelete="SET NULL"), nullable=True
    )
    name_display: Mapped[str] = mapped_column(String(255))
    name_normalized: Mapped[str] = mapped_column(String(120))
    sentiment: Mapped[str] = mapped_column(
        String(20), default="neutral", server_default="neutral"
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    review_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class ReviewMonthlySummary(Base):
    """One durable monthly review rollup per connected location.

    The meeting decision is to keep long-term history without storing every
    raw comment forever. This row keeps the month's metadata, sentiment split,
    response health and topic/problem summaries. It is recomputable from the
    current review set, but once written it gives six- and twelve-month trend
    endpoints a bounded source instead of scanning all raw reviews.
    """

    __tablename__ = "review_monthly_summaries"
    __table_args__ = (
        UniqueConstraint("channel_id", "month_start", name="uq_review_monthly_channel_month"),
        Index("ix_review_monthly_summaries_user_month", "user_id", "month_start"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    month_start: Mapped[datetime] = mapped_column(Date, nullable=False, index=True)
    month_end: Mapped[datetime] = mapped_column(Date, nullable=False)

    review_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    avg_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    positive_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    neutral_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    negative_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    replied_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    response_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Closed summary payloads, not raw comments. Each topic/problem item is
    # {name, mentions, positive, neutral, negative}.
    topic_summary: Mapped[list] = mapped_column(
        JSON, default=list, server_default=_EMPTY_JSON
    )
    problem_summary: Mapped[list] = mapped_column(
        JSON, default=list, server_default=_EMPTY_JSON
    )

    first_review_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_review_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class TodayAttentionState(Base):
    """Freshness bookkeeping for a tenant's materialized Today attention list."""

    __tablename__ = "today_attention_state"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    dirty: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class TodayAttentionItem(Base):
    """One materialized 'needs attention' row shown on Today ? Needs decision."""

    __tablename__ = "today_attention_items"
    __table_args__ = (
        UniqueConstraint("user_id", "item_key", name="uq_today_attention_user_key"),
        Index("ix_today_attention_user_order", "user_id", "sort_order", "computed_at"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    item_key: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    href: Mapped[str] = mapped_column(Text, nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

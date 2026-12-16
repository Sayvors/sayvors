"""Location posts (native Google Business Profile local posts).

Sayvors is the schedule of record: drafts/scheduled posts live here and a
background worker publishes due rows as GBP `localPosts`. Google-side edits/
deletes are limited to the post lifecycle Google honors (event/offer end
dates); our stored copy is authoritative for everything else, including
scheduled local deletion (delete_at).
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class LocationPost(Base):
    __tablename__ = "location_posts"
    __table_args__ = (
        # Due-scan covering index: the worker's hot query.
        Index("ix_posts_due", "status", "scheduled_on"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    listing_id: Mapped[str] = mapped_column(String(64), index=True)
    # Link to the unified jobs table. NULL for rows created before migration.
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    location_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    business_name: Mapped[str] = mapped_column(String(255), default="")

    title: Mapped[str] = mapped_column(String(500), default="")
    post_type: Mapped[str] = mapped_column(
        Enum("update", "event", "offer", name="post_type"), default="update"
    )
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    cta_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cta_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    status: Mapped[str] = mapped_column(
        Enum("draft", "scheduled", "published", "failed", "archived", name="post_status"),
        default="draft",
        index=True,
    )
    scheduled_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    google_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Scheduled local deletion (ISO in, UTC out). The Google copy follows
    # Google's own lifecycle (end_date below); Sayvors rows vanish here.
    delete_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    # Event/offer end date, forwarded to Google at publish time — the one
    # Google-side removal lever that exists (Google takes down ended posts).
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Event start date (required by Google for events).
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Offer fields. Native Google takes coupon_code and terms_conditions in
    # the offer object; both are sent separately now.
    coupon_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    terms_conditions: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Google-side post id captured at publish time (the localPost resource
    # name), when the provider returns one. Reserved for true remote deletion.
    google_post_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Per-post performance, pulled from Google's reportInsights. None =
    # never synced (or no native Google connection). Rows are matched to
    # Google's copies by caption prefix, publish time as fallback.
    views: Mapped[int | None] = mapped_column(nullable=True)
    cta_clicks: Mapped[int | None] = mapped_column(nullable=True)
    metrics_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Retry-then-park: consecutive publish failures + next retry time.
    # Kept scheduled until MAX_PUBLISH_ATTEMPTS, then parked as failed.
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PostRecommendation(Base):
    """An AI-drafted content idea grounded in this tenant's own signals.

    Generated from review themes, declared services, locations, audience
    hours and follower movement - never from thin air. ``dedupe_key`` (a hash
    of the title) keeps a regenerate from stacking the same suggestion, and
    the status is the tenant's decision: new -> published | dismissed.
    """

    __tablename__ = "post_recommendations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_post_recommendations_dedupe"),
        Index("ix_post_recommendations_tenant_status", "tenant_id", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    hashtags: Mapped[list] = mapped_column(JSON, default=list)
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    # Why this idea: the exact signals it cites (shown to the tenant).
    rationale: Mapped[str | None] = mapped_column(String(600), nullable=True)
    best_time: Mapped[str | None] = mapped_column(String(60), nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    signals: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="new")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

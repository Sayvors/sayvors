"""Sayvors Guard models: monitored Google Business Profile snapshots + changes.

For million-location scale we store one *current* snapshot row per channel
(``guard_states``) and append only actual field differences to
``guard_changes``. There is no unbounded per-tick snapshot history: the
current snapshot answers "what does Google show now", the change log answers
"what changed when" and carries the old value needed for approval-gated
restore.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base

_EMPTY_OBJECT = text("'{}'")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class GuardState(Base):
    """Latest GBP snapshot + monitoring schedule for one Google channel."""

    __tablename__ = "guard_states"
    __table_args__ = (
        UniqueConstraint("channel_id", name="uq_guard_states_channel"),
        Index("ix_guard_states_tenant_updated", "tenant_id", "updated_at"),
        # The scheduler's due query: enabled monitors ordered by next check.
        Index("ix_guard_states_due", "monitor_enabled", "next_check_at"),
        Index("ix_guard_states_tenant_location", "tenant_id", "location_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    location_id: Mapped[str] = mapped_column(String(128))
    monitor_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    # Canonical field map from guard/fields.py (20+ profile fields).
    fields: Mapped[dict] = mapped_column(JSON, default=dict, server_default=_EMPTY_OBJECT)
    # Best-effort performance summary captured with the snapshot.
    performance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Aggregate review health snapshot for anomaly detection:
    # {rating, count, low_star_24h, captured_at}
    review_health: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class GuardDailyCount(Base):
    """Persisted daily count of Guard-detected field changes.

    Maintained incrementally when ``capture_channel`` records change rows, so
    the analytics daily chart reads one indexed range instead of grouping the
    append-only change table on every page load. Scope ``""`` is all locations;
    otherwise a channel id.
    """

    __tablename__ = "guard_daily_counts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_channel_id",
            "day",
            name="uq_guard_daily_scope_day",
        ),
        Index("ix_guard_daily_tenant_day", "tenant_id", "day"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    scope_channel_id: Mapped[str] = mapped_column(
        String(36), default="", server_default=""
    )
    day: Mapped[date] = mapped_column(Date)
    change_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class GuardChange(Base):
    """One detected field-level change from a Google Business Profile check."""

    __tablename__ = "guard_changes"
    __table_args__ = (
        Index("ix_guard_changes_tenant_detected", "tenant_id", "detected_at"),
        Index("ix_guard_changes_channel_detected", "channel_id", "detected_at"),
        Index("ix_guard_changes_channel_field", "channel_id", "field", "detected_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    location_id: Mapped[str] = mapped_column(String(128))
    field: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(120))
    old_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    new_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="scheduled")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    restored_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    restore_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class GuardBrand(Base):
    """One workspace's public brand identity for fake-listing detection."""

    __tablename__ = "guard_brands"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_guard_brands_tenant"),
        Index("ix_guard_brands_scan_due", "scan_enabled", "next_scan_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(160), nullable=False)
    region_code: Mapped[str] = mapped_column(String(8), default="SA", server_default="SA", nullable=False)
    center_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    center_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    radius_meters: Mapped[int] = mapped_column(Integer, default=15000, server_default="15000", nullable=False)
    official_domains: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    # Explicitly approved partner/agency domains. Never alerted on by the
    # website protection scan and treated as official for listing checks.
    approved_domains: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    # Website protection runs in the same brand scan when enabled.
    website_scan_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    # Selected ISO country codes for brand-name scans; [] means worldwide.
    # Auto-derived from the tenant's connected locations until the operator
    # explicitly edits them (see *_manual flags).
    region_codes: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    region_codes_manual: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    official_domains_manual: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    alert_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    scan_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    scan_interval_hours: Mapped[int] = mapped_column(Integer, default=12, server_default="12", nullable=False)
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_scan_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class GuardBrandKeyword(Base):
    """Search term (Arabic/English/alias) scanned for a brand."""

    __tablename__ = "guard_brand_keywords"
    __table_args__ = (
        UniqueConstraint("brand_id", "normalized_keyword", name="uq_guard_brand_keywords_term"),
        Index("ix_guard_brand_keywords_brand", "brand_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    brand_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("guard_brands.id", ondelete="CASCADE"), nullable=False
    )
    keyword: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_keyword: Mapped[str] = mapped_column(String(160), nullable=False)
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class GuardBrandScan(Base):
    """Append-only result record for each brand-protection scan run.

    Compact summary only (counts + new-alert refs) so the history stays small
    at scale; full alert details live in ``guard_alerts``.
    """

    __tablename__ = "guard_brand_scans"
    __table_args__ = (
        Index("ix_guard_brand_scans_brand_created", "brand_id", "created_at"),
        Index("ix_guard_brand_scans_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    brand_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("guard_brands.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(
        String(16), default="scheduled", server_default="scheduled", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default="ok", server_default="ok", nullable=False
    )
    queries: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    candidates: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    website_queries: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    website_candidates: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    alerts_created: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    alerts: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    website_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bounded list of website candidates suppressed by the review pass (or
    # shadow mode) for tuning visibility: [{host, domain, alert_type, reason, score}]
    website_review: Mapped[list] = mapped_column(
        JSON, default=list, server_default="[]", nullable=False
    )
    # Gallery + review media protection counters for this scan.
    media_checked: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    media_baselined: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    media_flagged: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    media_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bounded per-candidate verdicts for the scan detail page:
    # {"locations": [...], "websites": [...], "media": [...], "truncated": {...}}
    candidate_log: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class GuardMediaItem(Base):
    """One gallery/review media item tracked for a brand's official locations.

    The first sync for a (channel, source) records every existing item with
    status ``baseline`` (and a tiny sentinel row) without downloading or
    checking it. Later syncs only queue unseen items (or retry an item that
    previously failed). Stored bytes are limited to suspicious findings for
    evidence/report previews; Google's short-lived FIFE URLs are never stored.
    """

    __tablename__ = "guard_media_items"
    __table_args__ = (
        UniqueConstraint(
            "brand_id",
            "channel_id",
            "source",
            "google_name",
            name="uq_guard_media_item_key",
        ),
        Index("ix_guard_media_brand_status", "brand_id", "status"),
        Index("ix_guard_media_brand_sha", "brand_id", "content_sha256"),
        Index("ix_guard_media_tenant_seen", "tenant_id", "first_seen_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    brand_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("guard_brands.id", ondelete="CASCADE"), nullable=False
    )
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    place_id: Mapped[str] = mapped_column(String(255), nullable=False)
    location_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # gallery | review
    source: Mapped[str] = mapped_column(
        String(16), default="gallery", server_default="gallery", nullable=False
    )
    # Google media resource name (gallery) or review_id#index (review).
    google_name: Mapped[str] = mapped_column(String(512), nullable=False)
    parent_review_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # image | video | marker (marker = per source baseline sentinel)
    media_kind: Mapped[str] = mapped_column(
        String(16), default="image", server_default="image", nullable=False
    )
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # baseline | pending | clean | suspicious | shadow | skipped | failed
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending", nullable=False
    )
    # Classification result: engine, categories, confidence, summary, reasons,
    # signals, model and (on failure) bounded error text.
    verdict: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False
    )
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    alert_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class GuardWhitelistLocation(Base):
    """Official branch place id + canonical contact details for one brand."""

    __tablename__ = "guard_whitelist_locations"
    __table_args__ = (
        UniqueConstraint("brand_id", "place_id", name="uq_guard_whitelist_brand_place"),
        Index("ix_guard_whitelist_brand_active", "brand_id", "is_active"),
        Index("ix_guard_whitelist_channel", "channel_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    brand_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("guard_brands.id", ondelete="CASCADE"), nullable=False
    )
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    place_id: Mapped[str] = mapped_column(String(255), nullable=False)
    official_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    official_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    official_website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="google_channel", server_default="google_channel", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    # unchecked | valid | not_found | moved (Google place-id validation)
    validation_status: Mapped[str] = mapped_column(
        String(16), default="unchecked", server_default="unchecked", nullable=False
    )
    last_validated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class GuardAlert(Base):
    """Unified threat alert: suspected fake listing or unauthorized edit."""

    __tablename__ = "guard_alerts"
    __table_args__ = (
        Index("ix_guard_alerts_tenant_status", "tenant_id", "status", "first_seen_at"),
        Index("ix_guard_alerts_brand_place_type", "brand_id", "place_id", "alert_type"),
        Index("ix_guard_alerts_channel", "channel_id"),
        Index("ix_guard_alerts_scan_id", "scan_id"),
        Index(
            "uq_guard_alerts_active",
            "brand_id",
            "place_id",
            "alert_type",
            unique=True,
            postgresql_where=text("status IN ('OPEN', 'REPORTED')"),
            sqlite_where=text("status IN ('OPEN', 'REPORTED')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    brand_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("guard_brands.id", ondelete="CASCADE"), nullable=False
    )
    alert_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", server_default="OPEN", nullable=False)
    place_id: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    guard_change_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    listing_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_maps_uri: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    detected_value: Mapped[dict] = mapped_column(JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False)
    expected_value: Mapped[dict] = mapped_column(JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="high", server_default="high", nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="scheduled", server_default="scheduled", nullable=False)
    source_keyword: Mapped[str | None] = mapped_column(String(160), nullable=True)
    scan_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Case tracking for manual submissions (Google, registrar, host...):
    # the owner records what they filed so outcomes and re-checks are auditable.
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    case_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    submission_channel: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

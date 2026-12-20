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

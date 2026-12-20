"""Where one Google location ranks on Maps around itself.

A run samples a square grid of points around the location, searches the
keyword from each point and stores the business's position per point, so the
dashboard can draw the visibility heatmap and the trend over time.

Idempotency is not the concern here (each run is a paid sample, kept as
history); the bounds are: grid size from the plan, a monthly request cap per
tenant, and one row per run with its points as JSON.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class LocalRankRun(Base):
    """One sampled geo-grid for (location, keyword) at a moment in time."""

    __tablename__ = "local_rank_runs"
    __table_args__ = (
        # Latest-per-location reads and per-keyword trends.
        Index("ix_local_rank_runs_channel_created", "channel_id", "created_at"),
        # Monthly request-cap sum per tenant.
        Index("ix_local_rank_runs_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    keyword: Mapped[str] = mapped_column(String(120))
    grid_size: Mapped[int] = mapped_column(Integer, default=5)
    radius_m: Mapped[int] = mapped_column(Integer, default=3000)
    center_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    center_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    place_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Rank is 1-based; None = not in the top 20 from that point.
    avg_rank: Mapped[float | None] = mapped_column(Float, nullable=True)
    top3_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    found_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    # [{row, col, lat, lng, rank, found, source, error}] - one per grid point.
    # Each point also carries competitor_ranks: {place_id: rank} for tracked
    # competitors when the tenant has saved external peers.
    points: Mapped[list] = mapped_column(JSON, default=list)
    # Snapshot of tracked competitor metadata used for this run:
    # [{"place_id", "name", "category"}].
    competitors: Mapped[list] = mapped_column(JSON, default=list)
    # places | boq | mixed - which search answered (official vs free fallback).
    source: Mapped[str] = mapped_column(String(12), default="places")
    status: Mapped[str] = mapped_column(String(12), default="done")
    cost_requests: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

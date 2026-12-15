"""Monthly per-location reports: one row per channel per month.

The row is the archive the tenant downloads and the worker emails. The
rendered files live in private storage (HTML always, PDF when a browser is
available), and ``metrics`` keeps the snapshot the numbers came from, so a
report stays truthful after the underlying data changes.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class LocationReport(Base):
    """One location's report for one month (history kept by version).

    Regenerating a month adds a version instead of overwriting: tenants can
    compare what changed and delete old ones. ``(channel_id, month, version)``
    is unique; the newest version is the one emailed and shown first.
    """

    __tablename__ = "location_reports"
    __table_args__ = (
        UniqueConstraint(
            "channel_id", "month", "version", name="uq_location_reports_channel_month_version"
        ),
        Index("ix_location_reports_tenant_month", "tenant_id", "month"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    # First day of the reported month, UTC.
    month: Mapped[date] = mapped_column(Date)
    # 1, 2, 3 ... - a regeneration keeps the old one in history.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # pending | ready | failed
    status: Mapped[str] = mapped_column(String(12), default="pending")
    html_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pdf_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    size_bytes: Mapped[int] = mapped_column(default=0)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    emailed_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

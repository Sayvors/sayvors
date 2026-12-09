"""Unified customer tickets: one queue for complaints from any channel.

A review, a social comment, an X mention or a DM complaint is the same
business object: something a customer is unhappy about that must reach the
right branch with a deadline. Keeping them in one tenant-scoped table (with
``source``/``source_ref`` pointing back at the original row) is what makes a
branch-level queue and an SLA possible without forking each channel.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class Ticket(Base):
    """One complaint/request with an owner branch, severity and SLA.

    Idempotent by ``(tenant_id, source, source_ref)``: a replayed webhook or a
    second automation pass cannot open the same ticket twice. ``body`` is
    customer text and is encrypted at rest like every message body.
    """

    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "source_ref", name="uq_tickets_source"),
        # The work queue: open tickets per tenant, soonest SLA first.
        Index("ix_tickets_tenant_status_sla", "tenant_id", "status", "sla_due_at"),
        # Branch-level views (a manager sees only their own branch).
        Index("ix_tickets_channel_created", "channel_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # The branch/channel it belongs to (NULL only for channel-less sources).
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # review | comment | mention | dm | survey | manual
    source: Mapped[str] = mapped_column(String(16))
    # Platform id of the origin row (review id, comment id, post id…).
    source_ref: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(300), default="")
    # Encrypted at rest (customer text).
    body: Mapped[str] = mapped_column(Text, default="")
    # critical | high | medium | low
    severity: Mapped[str] = mapped_column(String(10), default="medium", index=True)
    # open | acknowledged | resolved | dismissed
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    sla_minutes: Mapped[int] = mapped_column(Integer, default=1440)
    sla_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # First human/automated touch (acknowledge), and closure.
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_to: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

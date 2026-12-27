"""Audit request leads delivered by the public website's audit form.

The public site keeps its own copy of the lead and POSTs it here so Sayvors
can (later) run the audit job and email the PDF report. This table is the
platform-side queue: one row per unique email / webhook delivery.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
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


class AuditRequest(Base):
    """One inbound audit.requested lead from the marketing site webhook."""

    __tablename__ = "audit_requests"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_audit_requests_delivery"),
        UniqueConstraint("email", name="uq_audit_requests_email"),
        Index("ix_audit_requests_created_at", "created_at"),
        Index("ix_audit_requests_status", "status"),
        Index("ix_audit_requests_status_due", "status", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    # X-Sayvors-Delivery header; nullable for clients that omit it (email is
    # still the unique idempotency key).
    delivery_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    event: Mapped[str] = mapped_column(
        String(64), default="audit.requested", server_default="audit.requested", nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Stored normalized lowercase; unique so a retry or second form submit
    # never creates a second lead.
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # Normalized to E.164 when possible (e.g. 0535643335 -> +966535643335).
    mobile: Mapped[str] = mapped_column(String(32), nullable=False)
    locale: Mapped[str] = mapped_column(String(8), default="en", server_default="en", nullable=False)
    place_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    no_business_yet: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    gmaps_link: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    source_page: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # received/queued -> auditing -> report_ready -> emailed; failed retries
    # with backoff until attempts reaches the cap.
    status: Mapped[str] = mapped_column(
        String(24), default="received", server_default="received", nullable=False
    )
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_payload: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False
    )
    # Worker lease/retry state.
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Audit result snapshot (bounded JSON).
    audit_report: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=_EMPTY_OBJECT, nullable=False
    )
    report_html_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    report_pdf_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    report_generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    email_status: Mapped[str] = mapped_column(
        String(24), default="pending", server_default="pending", nullable=False
    )
    email_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    emailed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    email_outbox_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

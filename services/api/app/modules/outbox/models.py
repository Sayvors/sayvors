import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class EventOutbox(Base):
    __tablename__ = "event_outbox"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    # Optional producer-supplied identity for the event. Two writers that
    # retry the same logical event pass the same key and the second one is
    # dropped instead of being dispatched twice. NULL means "no identity" -
    # many rows may be NULL, which is what a unique index allows.
    dedupe_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the relay handed the row to Kafka. ``published`` is not a terminal
    # outcome (the consumer still owns sent/failed/dead/ambiguous); the stale
    # published sweep re-queues rows whose Kafka message was lost or whose
    # consumer never recorded an outcome before the timeout.
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    topic: Mapped[str] = mapped_column(String(100), default="auth-events")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        # Many rows may have no key (NULL is never "equal" in a unique
        # index), but a key that is set is unique across the table.
        Index("uq_event_outbox_dedupe_key", "dedupe_key", unique=True),
        # Cleanup deletes by status + age. Without it every hourly sweep
        # scans the full dispatch log.
        Index("ix_event_outbox_status_created", "status", "created_at"),
        # Stale published-row replay sweep: status='published' older than the
        # replay timeout (meta-events only, still bounded by the index).
        Index("ix_event_outbox_status_published", "status", "published_at"),
        # Lease expiry reaper. Name matches the migration's raw CREATE INDEX.
        Index("ix_event_outbox_lease_expires", "lease_expires_at"),
    )

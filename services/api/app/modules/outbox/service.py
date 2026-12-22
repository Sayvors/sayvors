import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database import async_session
from .models import EventOutbox

logger = logging.getLogger(__name__)

# Max retries before giving up (mark as dead)
MAX_RETRIES = 10
# Base backoff: 2^attempts seconds, capped at 5 minutes
BASE_BACKOFF_SECONDS = 2
MAX_BACKOFF_SECONDS = 300
# Cleanup: delete sent events older than this
SENT_RETENTION_HOURS = 24
# Dead events are the terminal failure record: kept longer than sent rows so
# an operator can still inspect what failed, but not forever. Without this
# window the dispatch log grows for every event that ever exhausted retries.
DEAD_RETENTION_DAYS = 30
# Delete in bounded batches. One unbounded DELETE on a large outbox holds
# locks for the whole statement; the sweep walks it in small transactions.
OUTBOX_DELETE_BATCH = 2000
OUTBOX_MAX_BATCHES = 10
# A meta event marked ``published`` is consumer-owned. If no consumer records
# an outcome (sent/failed/dead/ambiguous) before this timeout, the Kafka
# message was lost or the consumer never saw it; re-queue the row for the
# existing relay rather than leaving it published forever.
PUBLISHED_REPLAY_TIMEOUT_SECONDS = max(
    1, int(os.environ.get("META_PUBLISHED_REPLAY_TIMEOUT_SECONDS", "300"))
)
PUBLISHED_REPLAY_BATCH = 100
# Lease window for a drainer that claimed an outbox row and is sending it to
# Kafka. A live drainer refreshes nothing (the batch send is short); a crashed
# drainer's rows become claimable again after this window. Long enough for a
# normal batch, bounded so a dead worker doesn't park work for long.
OUTBOX_LEASE_SECONDS = max(30, int(os.environ.get("OUTBOX_LEASE_SECONDS", "300")))


async def enqueue_event(
    event_type: str,
    payload: dict,
    topic: str = "auth-events",
    dedupe_key: str | None = None,
) -> str:
    """Write an event to the outbox. Returns the event ID.

    This is the only call the request path makes. It's a single local
    PostgreSQL INSERT (~1-2ms) — non-blocking, never hangs.

    ``dedupe_key`` is the producer's identity for the event: a retry that
    passes the same key returns the first event instead of writing a second
    one, so the event is dispatched once.
    """
    event_id = str(uuid.uuid4())
    async with async_session() as db:
        if dedupe_key:
            existing = (
                await db.execute(
                    select(EventOutbox).where(EventOutbox.dedupe_key == dedupe_key)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing.id
        row = EventOutbox(
            id=event_id,
            event_type=event_type,
            payload=payload,
            topic=topic,
            status="pending",
            attempts=0,
            next_retry_at=datetime.now(timezone.utc),
            dedupe_key=dedupe_key,
        )
        try:
            async with db.begin_nested():
                db.add(row)
                await db.flush()
        except IntegrityError:
            # Another writer inserted the same key between the check and the
            # insert. The savepoint rolled back our row; theirs is the one
            # that counts.
            existing = (
                await db.execute(
                    select(EventOutbox).where(EventOutbox.dedupe_key == dedupe_key)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing.id
            raise
        await db.commit()
    return event_id


async def enqueue_event_in(
    db: AsyncSession,
    event_type: str,
    payload: dict,
    topic: str = "auth-events",
    dedupe_key: str | None = None,
) -> str:
    """Write an event to the outbox using the caller's session.

    Caller commits once — job row + outbox row are atomic (R2 in design doc).

    With a ``dedupe_key`` the event is written once: a second writer with
    the same key gets the first event's id back and nothing is dispatched
    twice.
    """
    if dedupe_key:
        existing = (
            await db.execute(
                select(EventOutbox).where(EventOutbox.dedupe_key == dedupe_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing.id
    event_id = str(uuid.uuid4())
    row = EventOutbox(
        id=event_id,
        event_type=event_type,
        payload=payload,
        topic=topic,
        status="pending",
        attempts=0,
        next_retry_at=datetime.now(timezone.utc),
        dedupe_key=dedupe_key,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        # Lost the race with another writer for the same key.
        existing = (
            await db.execute(
                select(EventOutbox).where(EventOutbox.dedupe_key == dedupe_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing.id
        raise
    return event_id


async def fetch_pending_events(
    batch_size: int = 100,
    *,
    topic: str | None = None,
    worker_id: str | None = None,
    lease_seconds: int = OUTBOX_LEASE_SECONDS,
) -> list[EventOutbox]:
    """Claim a batch of due outbox rows with a durable lease.

    Postgres uses ``FOR UPDATE SKIP LOCKED`` for the batch selection and the
    claim is then committed as ``lease_owner`` / ``lease_expires_at`` on every
    claimed row. The lock no longer has to be held across Kafka I/O: a second
    drainer skips rows while the lease is live, and can reclaim them only after
    the lease expires (at-least-once delivery; consumers are idempotent by
    event id / message id). Rows whose lease is still live are never returned.
    """
    owner = (worker_id or f"outbox-{uuid.uuid4().hex[:12]}")[:64]
    ttl = max(1, int(lease_seconds))
    async with async_session() as db:
        now = datetime.now(timezone.utc)
        query = select(EventOutbox).where(
            EventOutbox.status.in_(["pending", "failed"]),
            EventOutbox.next_retry_at <= now,
            EventOutbox.attempts < MAX_RETRIES,
            or_(
                EventOutbox.lease_expires_at.is_(None),
                EventOutbox.lease_expires_at <= now,
            ),
        )
        if topic is not None:
            query = query.where(EventOutbox.topic == topic)
        result = await db.execute(
            query.order_by(EventOutbox.created_at)
            .with_for_update(skip_locked=True)
            .limit(batch_size)
        )
        events = list(result.scalars().all())
        if not events:
            return []
        expires_at = now + timedelta(seconds=ttl)
        for event in events:
            event.lease_owner = owner
            event.lease_expires_at = expires_at
        # Commit the durable claim; the returned instances stay usable outside
        # the session (expire_on_commit=False) and carry the lease identity.
        await db.commit()
        for event in events:
            db.expunge(event)
        return events


async def mark_published(events: list[EventOutbox]) -> None:
    """Mark rows accepted by Kafka, without overwriting consumer progress.

    Kafka returns before the consumer finishes. This compare-and-set keeps the
    outbox row from regressing after the consumer has marked it sent, failed,
    or ambiguous, and requires the exact lease owner that claimed the row so a
    late worker whose lease was reclaimed cannot overwrite the new drainer's
    work. Rows are left in ``published`` until the consumer closes the
    business outcome, so retained Kafka lag is visible as pending work rather
    than pretending a message was consumed.
    """
    if not events:
        return
    published_at = datetime.now(timezone.utc)
    async with async_session() as db:
        for event in events:
            conditions = [
                EventOutbox.id == event.id,
                EventOutbox.status.in_(["pending", "failed"]),
                EventOutbox.attempts == event.attempts,
                EventOutbox.next_retry_at == event.next_retry_at,
            ]
            if event.lease_owner is not None:
                conditions.append(EventOutbox.lease_owner == event.lease_owner)
            await db.execute(
                update(EventOutbox)
                .where(*conditions)
                .values(
                    status="published",
                    published_at=published_at,
                    last_error=None,
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )
        await db.commit()


async def mark_sent(
    event_ids: list[str], *, lease_owner: str | None = None
) -> None:
    """Mark events as successfully delivered and release their lease."""
    if not event_ids:
        return
    async with async_session() as db:
        conditions = [
            EventOutbox.id.in_(event_ids),
            EventOutbox.status.in_(["pending", "failed"]),
        ]
        if lease_owner is not None:
            conditions.append(EventOutbox.lease_owner == lease_owner)
        await db.execute(
            update(EventOutbox)
            .where(*conditions)
            .values(
                status="sent",
                last_error=None,
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        await db.commit()


async def mark_failed(
    event_id: str, error: str, *, lease_owner: str | None = None
) -> None:
    """Mark an event as failed and schedule retry with backoff.

    Clears the lease and ignores a late failure from a worker that no longer
    owns the row (its lease expired and another drainer reclaimed it).
    """
    async with async_session() as db:
        result = await db.execute(
            select(EventOutbox)
            .where(EventOutbox.id == event_id)
            .with_for_update()
        )
        row = result.scalar_one_or_none()
        if not row:
            return
        if lease_owner is not None and row.lease_owner != lease_owner:
            logger.warning(
                "Ignoring stale outbox failure for %s (owner=%r, current=%r)",
                event_id,
                lease_owner,
                row.lease_owner,
            )
            await db.rollback()
            return

        row.attempts += 1
        row.last_error = error[:500]
        row.lease_owner = None
        row.lease_expires_at = None

        if row.attempts >= MAX_RETRIES:
            row.status = "dead"
            logger.error(
                "Event %s (%s) marked dead after %d attempts: %s",
                event_id, row.event_type, row.attempts, error,
            )
        else:
            row.status = "failed"
            backoff = min(BASE_BACKOFF_SECONDS ** row.attempts, MAX_BACKOFF_SECONDS)
            row.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=backoff)

        await db.commit()


async def release_event_leases(events: list[EventOutbox]) -> None:
    """Release leases without changing delivery state.

    Used when a drainer claims rows but cannot reach Kafka: returning them to
    the queue immediately avoids waiting out the full lease window. The owner
    predicate keeps the release from touching a row already reclaimed by
    another drainer.
    """
    if not events:
        return
    async with async_session() as db:
        for event in events:
            if not event.lease_owner:
                continue
            await db.execute(
                update(EventOutbox)
                .where(
                    EventOutbox.id == event.id,
                    EventOutbox.lease_owner == event.lease_owner,
                    EventOutbox.status.in_(["pending", "failed"]),
                )
                .values(lease_owner=None, lease_expires_at=None)
            )
        await db.commit()


async def requeue_stale_published_meta_events(
    *,
    older_than_seconds: int | None = None,
    batch_size: int = PUBLISHED_REPLAY_BATCH,
    now: datetime | None = None,
) -> dict[str, int]:
    """Re-queue meta events stuck in ``published`` with no consumer outcome.

    Kafka was previously the only path after the relay marked a meta row
    ``published``. If the broker lost the message (single broker, RF=1) or the
    consumer died before writing any outcome, nothing ever touched the row
    again and the customer's message was silently lost. This bounded sweep
    finds rows whose publish timestamp is older than the replay timeout,
    increments their attempt budget, and returns them to ``pending`` so the
    normal relay re-publishes the exact envelope. The consumer is idempotent
    by message id, so a late duplicate from the first publish is safe.

    Rows that exhaust ``MAX_RETRIES`` are marked ``dead`` (and the raw webhook
    row, if any, becomes rejected) for operator visibility instead of
    retrying forever. Uses FOR UPDATE SKIP LOCKED so concurrent sweepers do
    not double-requeue the same row. Commits before returning.
    """
    from sqlalchemy import func

    moment = now or datetime.now(timezone.utc)
    timeout = (
        PUBLISHED_REPLAY_TIMEOUT_SECONDS
        if older_than_seconds is None
        else max(0, int(older_than_seconds))
    )
    cutoff = moment - timedelta(seconds=timeout)
    bounded = max(1, min(int(batch_size), 500))
    stats = {"scanned": 0, "requeued": 0, "dead": 0}

    async with async_session() as db:
        rows = (
            await db.execute(
                select(EventOutbox)
                .where(
                    EventOutbox.topic == "meta-events",
                    EventOutbox.status == "published",
                    func.coalesce(
                        EventOutbox.published_at, EventOutbox.created_at
                    )
                    < cutoff,
                )
                .order_by(EventOutbox.created_at)
                .limit(bounded)
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()

        for row in rows:
            stats["scanned"] += 1
            attempts = int(row.attempts or 0) + 1
            row.attempts = attempts
            row.published_at = None
            row.lease_owner = None
            row.lease_expires_at = None
            row.last_error = (
                f"published meta event had no consumer outcome after "
                f"{timeout}s (replay attempt {attempts})"
            )
            if attempts >= MAX_RETRIES:
                row.status = "dead"
                stats["dead"] += 1
                payload = row.payload if isinstance(row.payload, dict) else {}
                webhook_event_id = payload.get("webhook_event_id")
                if webhook_event_id:
                    from ..channels.meta.models import MetaWebhookEvent

                    await db.execute(
                        update(MetaWebhookEvent)
                        .where(
                            MetaWebhookEvent.id == webhook_event_id,
                            MetaWebhookEvent.status.in_(
                                ["received", "unresolved"]
                            ),
                        )
                        .values(
                            status="rejected",
                            error=row.last_error[:500],
                        )
                    )
            else:
                row.status = "pending"
                row.next_retry_at = moment
                stats["requeued"] += 1
        await db.commit()
    return stats


async def cleanup_outbox_events() -> int:
    """Delete terminal outbox events older than their retention window.

    Sent rows are dispatch history and go after a day; dead rows are the
    failure record and are kept for a month. Pending and failed rows are
    still deliverable work and are never touched. Deletes are batched so a
    large backlog cannot hold row locks for one long statement.
    """
    from sqlalchemy import delete

    now = datetime.now(timezone.utc)
    windows = (
        (["sent"], now - timedelta(hours=SENT_RETENTION_HOURS)),
        # "recovered" rows are terminated by the reply-recovery sweep; they
        # carry the same failure history as dead events and must age out too.
        (["dead", "recovered"], now - timedelta(days=DEAD_RETENTION_DAYS)),
    )
    deleted = 0
    async with async_session() as db:
        for statuses, cutoff in windows:
            for _ in range(OUTBOX_MAX_BATCHES):
                batch_ids = (
                    select(EventOutbox.id)
                    .where(
                        EventOutbox.status.in_(statuses),
                        EventOutbox.created_at < cutoff,
                    )
                    .limit(OUTBOX_DELETE_BATCH)
                )
                result = await db.execute(
                    delete(EventOutbox).where(EventOutbox.id.in_(batch_ids))
                )
                await db.commit()
                if not result.rowcount:
                    break
                deleted += result.rowcount
                if result.rowcount < OUTBOX_DELETE_BATCH:
                    break
    return deleted


async def get_outbox_stats() -> dict:
    """Return counts by status for monitoring."""
    async with async_session() as db:
        from sqlalchemy import func

        result = await db.execute(
            select(EventOutbox.status, func.count()).group_by(EventOutbox.status)
        )
        return {row[0]: row[1] for row in result.all()}

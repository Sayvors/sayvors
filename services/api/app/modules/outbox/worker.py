import asyncio
import json
import logging
import uuid

logger = logging.getLogger(__name__)

# How often to poll for pending events (seconds)
POLL_INTERVAL = 3
# How often to check Kafka health when it's down (seconds)
KAFKA_RETRY_INTERVAL = 30
# How often to run cleanup (seconds)
CLEANUP_INTERVAL = 3600  # 1 hour
# How often to re-drive meta events stuck in published with no consumer
# outcome (lost Kafka message / dead consumer) (seconds).
STALE_PUBLISHED_CHECK_INTERVAL = 30


def _event_partition_key(event, payload: dict) -> bytes:
    """Choose the Kafka partition key for one outbox row.

    Meta events switch to conversation keying only when
    OUTBOX_META_CONVERSATION_KEYING is enabled (after the old backlog drains),
    so a rolling deploy cannot interleave one conversation across old and new
    partition layouts. Every other event keeps the historical key.
    """
    event_type = getattr(event, "event_type", "") or ""
    if event_type.startswith("meta."):
        from ...config import settings

        if getattr(settings, "OUTBOX_META_CONVERSATION_KEYING", False):
            from ..channels.meta.partition_key import meta_event_partition_key

            conversation_key = meta_event_partition_key(payload)
            if conversation_key:
                return conversation_key
    key_source = (
        payload.get("connection_id")
        or payload.get("tenant_id")
        or event_type
    )
    return str(key_source).encode("utf-8")


class OutboxWorker:
    """Background worker that drains the event outbox to Kafka.

    Runs as an asyncio task in the FastAPI lifespan. Polls for pending
    events, sends them to Kafka, and retries failed ones with backoff.
    """

    def __init__(self):
        self._running = False
        self._task: asyncio.Task | None = None
        # Stable per drainer so every claim, publish and failure is fenced to
        # the worker instance that actually took the lease.
        self.worker_id = f"outbox-{uuid.uuid4().hex[:12]}"

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("Outbox worker started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Outbox worker stopped")

    async def _loop(self):
        last_cleanup = 0
        last_kafka_check = 0
        last_published_replay = -1.0

        while self._running:
            try:
                now = asyncio.get_event_loop().time()

                # Re-drive meta events stuck in `published` with no consumer
                # outcome (lost Kafka message / consumer died before writing
                # the result). This is the safety net that keeps a published
                # row from sitting forever when the broker loses the message.
                if (
                    last_published_replay < 0
                    or now - last_published_replay > STALE_PUBLISHED_CHECK_INTERVAL
                ):
                    last_published_replay = now
                    try:
                        await self.replay_stale_meta_events()
                    except Exception:
                        logger.exception("Stale published meta replay sweep failed")

                # Periodic cleanup of old sent events + retention for growing tables
                if now - last_cleanup > CLEANUP_INTERVAL:
                    from .service import cleanup_outbox_events
                    deleted = await cleanup_outbox_events()
                    if deleted:
                        logger.info("Outbox cleanup: deleted %d terminal events", deleted)
                    # Retention: prune old rows from unbounded tables
                    from ..retention import cleanup_all
                    counts = await cleanup_all()
                    for table, n in counts.items():
                        if n and n > 0:
                            logger.info("Retention cleanup: deleted %d %s", n, table)
                    # LAUNCH-B2/B3 tail: a reply event that went dead after its
                    # retry budget still leaves the inbound row pending. Re-drive
                    # it from the dead event's own payload, or flag it for a human.
                    try:
                        from ..channels.reply_recovery import recover_stranded_replies

                        recovered = await recover_stranded_replies()
                        if recovered["redriven"] or recovered["flagged"]:
                            logger.info("Reply recovery: %s", recovered)
                    except Exception:
                        logger.exception("Reply recovery sweep failed")
                    # 30-day personal-data deletion: day-25 reminders and
                    # due-day anonymization. Workspace business records stay.
                    from ...database import async_session
                    from ..users.account_deletion import (
                        process_due_deletions,
                        send_due_reminders,
                    )

                    async with async_session() as deletion_db:
                        reminders = await send_due_reminders(deletion_db)
                        completed = await process_due_deletions(deletion_db)
                    if reminders or completed:
                        logger.info(
                            "Account deletion: reminders=%d completed=%d",
                            reminders, completed,
                        )
                    last_cleanup = now

                # If Kafka is down, periodically try to reconnect
                from ..kafka.client import is_kafka_available
                if not is_kafka_available() and now - last_kafka_check > KAFKA_RETRY_INTERVAL:
                    last_kafka_check = now
                    try:
                        from ..kafka.client import get_kafka_producer, mark_kafka_available
                        await get_kafka_producer(retry=True)
                        mark_kafka_available()
                        logger.info("Kafka reconnected!")
                    except Exception:
                        pass  # Still down, will retry next cycle

                # Drain pending events
                await self._drain()

            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Outbox worker error")

            await asyncio.sleep(POLL_INTERVAL)

    async def replay_stale_meta_events(self) -> dict:
        """One bounded sweep of published meta events that lost their outcome."""
        from .service import requeue_stale_published_meta_events

        stats = await requeue_stale_published_meta_events()
        if stats["scanned"] or stats["dead"]:
            logger.warning("Meta published replay sweep: %s", stats)
        return stats

    async def _drain(self):
        from .service import fetch_pending_events

        events = await fetch_pending_events(
            batch_size=100, worker_id=self.worker_id
        )
        if not events:
            return

        # Group by topic for batch sending
        by_topic: dict[str, list] = {}
        for event in events:
            by_topic.setdefault(event.topic, []).append(event)

        for topic, batch in by_topic.items():
            await self._send_batch(topic, batch)

    async def _send_batch(self, topic: str, events: list):
        from .service import mark_failed, mark_published, mark_sent, release_event_leases

        lease_owner = (
            events[0].lease_owner
            if events and getattr(events[0], "lease_owner", None)
            else None
        )
        # Try to get a Kafka producer
        try:
            from ..kafka.client import get_kafka_producer
            producer = await get_kafka_producer()
        except Exception:
            # Kafka unavailable — release the claim so the next poll (not the
            # full lease window) retries instead of parking pending work.
            await release_event_leases(events)
            return

        published_events = []
        sent_ids = []
        for event in events:
            try:
                payload = event.payload if isinstance(event.payload, dict) else {}
                key = _event_partition_key(event, payload)
                value = json.dumps(
                    {
                        "event_id": event.id,
                        "event_type": event.event_type,
                        "payload": event.payload,
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                await producer.send(topic, key=key, value=value)
                if event.event_type.startswith("meta."):
                    published_events.append(event)
                else:
                    sent_ids.append(event.id)
            except Exception as e:
                logger.warning("Failed to send event %s: %s", event.id, e)
                if lease_owner is not None:
                    await mark_failed(event.id, str(e), lease_owner=lease_owner)
                else:
                    await mark_failed(event.id, str(e))

        if published_events:
            await mark_published(published_events)
        if sent_ids:
            if lease_owner is not None:
                await mark_sent(sent_ids, lease_owner=lease_owner)
            else:
                await mark_sent(sent_ids)
            logger.debug("Sent %d events to %s", len(sent_ids), topic)
        if published_events:
            logger.debug(
                "Published %d meta events to %s; processing is consumer-owned",
                len(published_events),
                topic,
            )

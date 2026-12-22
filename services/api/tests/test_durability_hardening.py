"""DUR-1/DUR-2 hardening tests.

DUR-1: a meta event marked ``published`` after the Kafka relay previously sat
       forever if the broker lost the message / consumer never recorded an
       outcome. The stale-published sweep must requeue it through the normal
       relay, bound attempts, and surface exhausted rows.
DUR-2: a slow job handler previously outlived its 300s lease and could be
       reclaimed and run by a second worker in parallel. The runner must renew
       its lease while running, and completion/failure must verify it still
       owns the lease before recording any outcome.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.channels.meta.models import MetaWebhookEvent
from app.modules.jobs import runner as runner_module
from app.modules.jobs.models import Job, JobStatus
from app.modules.jobs.service import (
    claim_due_jobs,
    complete_job,
    renew_job_lease,
    submit_job,
)
from app.modules.outbox import service as outbox_service
from app.modules.outbox.models import EventOutbox
from app.modules.outbox.worker import OutboxWorker


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# DUR-1: stale published meta-event replay
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def outbox_db(db, monkeypatch):
    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(outbox_service, "async_session", factory)
    return db, factory


def _meta_row(
    event_id: str,
    *,
    status: str = "published",
    attempts: int = 0,
    published_at: datetime | None = None,
    topic: str = "meta-events",
    webhook_event_id: str | None = None,
) -> EventOutbox:
    now = datetime.now(timezone.utc)
    payload = {
        "provider": "whatsapp",
        "event_type": "message.received",
        "external_asset_id": "pn-1",
        "external_event_id": f"wamid.{event_id}",
        "tenant_id": "tenant-dur1",
        "occurred_at": now.isoformat(),
        "payload": {"from": "966500000001", "text": "hello", "msg_type": "text"},
    }
    if webhook_event_id:
        payload["webhook_event_id"] = webhook_event_id
    return EventOutbox(
        id=event_id,
        event_type="meta.message.received",
        payload=payload,
        topic=topic,
        status=status,
        attempts=attempts,
        published_at=published_at,
        next_retry_at=published_at or now,
        created_at=(published_at or now),
    )


@pytest.mark.asyncio
async def test_stale_published_meta_event_is_requeued_and_republished(outbox_db):
    db, factory = outbox_db
    now = datetime.now(timezone.utc)
    stale_at = now - timedelta(minutes=10)
    row = _meta_row("meta-stale-1", published_at=stale_at, attempts=0)
    db.add(row)
    await db.commit()

    stats = await outbox_service.requeue_stale_published_meta_events(
        older_than_seconds=300, now=now
    )
    assert stats == {"scanned": 1, "requeued": 1, "dead": 0}

    async with factory() as fresh:
        stored = (await fresh.execute(
            select(EventOutbox).where(EventOutbox.id == row.id)
        )).scalar_one()
        assert stored.status == "pending"
        assert stored.attempts == 1
        assert stored.published_at is None
        assert stored.next_retry_at is not None
        assert _aware(stored.next_retry_at) <= now
        assert "no consumer outcome" in (stored.last_error or "")

    # The normal relay re-picks the re-queued row and publishes it again.
    fetched = await outbox_service.fetch_pending_events(batch_size=100)
    assert row.id in [event.id for event in fetched]
    await outbox_service.mark_published([e for e in fetched if e.id == row.id])

    async with factory() as fresh:
        stored = (await fresh.execute(
            select(EventOutbox).where(EventOutbox.id == row.id)
        )).scalar_one()
        assert stored.status == "published"
        assert stored.published_at is not None
        assert stored.last_error is None


@pytest.mark.asyncio
async def test_fresh_published_and_non_meta_rows_are_not_replayed(outbox_db):
    db, factory = outbox_db
    now = datetime.now(timezone.utc)
    fresh_meta = _meta_row(
        "meta-fresh-1", published_at=now - timedelta(seconds=30)
    )
    old_review = _meta_row(
        "review-old-1",
        published_at=now - timedelta(hours=2),
        topic="review-events",
    )
    old_review.event_type = "review.enriched"
    db.add_all([fresh_meta, old_review])
    await db.commit()

    stats = await outbox_service.requeue_stale_published_meta_events(
        older_than_seconds=300, now=now
    )
    assert stats == {"scanned": 0, "requeued": 0, "dead": 0}

    async with factory() as fresh:
        rows = (await fresh.execute(
            select(EventOutbox).order_by(EventOutbox.id)
        )).scalars().all()
        assert {r.id: r.status for r in rows} == {
            "meta-fresh-1": "published",
            "review-old-1": "published",
        }


@pytest.mark.asyncio
async def test_exhausted_stale_published_event_dies_and_rejects_webhook(outbox_db):
    db, factory = outbox_db
    now = datetime.now(timezone.utc)
    hook = MetaWebhookEvent(
        id="wh-dead-1",
        provider="whatsapp",
        external_event_id="wamid.meta-dead-1",
        event_type="message.received",
        raw_payload={},
        status="received",
    )
    row = _meta_row(
        "meta-dead-1",
        published_at=now - timedelta(hours=1),
        attempts=outbox_service.MAX_RETRIES - 1,
        webhook_event_id=hook.id,
    )
    db.add_all([hook, row])
    await db.commit()

    stats = await outbox_service.requeue_stale_published_meta_events(
        older_than_seconds=300, now=now
    )
    assert stats == {"scanned": 1, "requeued": 0, "dead": 1}

    async with factory() as fresh:
        stored = (await fresh.execute(
            select(EventOutbox).where(EventOutbox.id == row.id)
        )).scalar_one()
        assert stored.status == "dead"
        assert stored.attempts == outbox_service.MAX_RETRIES
        assert stored.published_at is None
        closed = (await fresh.execute(
            select(MetaWebhookEvent).where(MetaWebhookEvent.id == hook.id)
        )).scalar_one()
        assert closed.status == "rejected"
        assert "no consumer outcome" in (closed.error or "")


@pytest.mark.asyncio
async def test_outbox_worker_invokes_stale_published_sweep(monkeypatch):
    calls: list[dict] = []

    async def _sweep(**kwargs):
        calls.append(kwargs)
        return {"scanned": 0, "requeued": 0, "dead": 0}

    monkeypatch.setattr(
        outbox_service, "requeue_stale_published_meta_events", _sweep
    )
    stats = await OutboxWorker().replay_stale_meta_events()
    assert stats == {"scanned": 0, "requeued": 0, "dead": 0}
    assert calls == [{}]


# ---------------------------------------------------------------------------
# DUR-2: job lease renewal + ownership checks
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def jobs_factory(db, monkeypatch):
    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "async_session", factory)
    monkeypatch.setattr("app.modules.jobs.service.async_session", factory)
    return factory


async def _submit_and_claim(
    factory, *, worker_id: str = "worker-1", lease_seconds: int = 300
) -> Job:
    tenant = f"tenant-dur2-{uuid.uuid4().hex[:8]}"
    async with factory() as session:
        job = await submit_job(
            session,
            tenant_id=tenant,
            job_type="stt.job",
            lane="bulk",
            payload={},
            lane_key="key-dur2",
        )
        await session.commit()
        claimed = await claim_due_jobs(
            session,
            lane="bulk",
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            limit=10,
        )
        await session.commit()
        assert [j.id for j in claimed] == [job.id]
        return claimed[0]


def _runner(monkeypatch, worker_id: str = "worker-1", lane: str = "bulk"):
    runner = runner_module.JobRunner(lane=lane, worker_id=worker_id)

    async def _admit(*_args, **_kwargs):
        return True

    async def _release(*_args, **_kwargs):
        return None

    monkeypatch.setattr(runner, "_admit_tenant", _admit)
    monkeypatch.setattr(runner, "_release_tenant", _release)
    return runner


@pytest.mark.asyncio
async def test_renew_job_lease_requires_current_owner_and_running_status(jobs_factory):
    claimed = await _submit_and_claim(jobs_factory, lease_seconds=100)
    original_expiry = _aware(claimed.lease_expires_at)

    async with jobs_factory() as session:
        # A different worker must not be able to steal/renew this lease.
        assert await renew_job_lease(
            session,
            job_id=claimed.id,
            tenant_id=claimed.tenant_id,
            worker_id="other-worker",
            lease_seconds=900,
        ) is False
        await session.commit()

    async with jobs_factory() as session:
        row = (await session.execute(
            select(Job).where(Job.id == claimed.id)
        )).scalar_one()
        assert _aware(row.lease_expires_at) <= original_expiry + timedelta(seconds=2)
        assert row.lease_owner == "worker-1"

        assert await renew_job_lease(
            session,
            job_id=claimed.id,
            tenant_id=claimed.tenant_id,
            worker_id="worker-1",
            lease_seconds=900,
        ) is True
        await session.commit()

    async with jobs_factory() as session:
        row = (await session.execute(
            select(Job).where(Job.id == claimed.id)
        )).scalar_one()
        assert _aware(row.lease_expires_at) >= original_expiry + timedelta(seconds=500)

        await complete_job(session, job=row, result={"ok": True})
        await session.commit()

    async with jobs_factory() as session:
        assert await renew_job_lease(
            session,
            job_id=claimed.id,
            tenant_id=claimed.tenant_id,
            worker_id="worker-1",
            lease_seconds=900,
        ) is False


@pytest.mark.asyncio
async def test_heartbeat_loop_calls_renew_and_stops_on_lost_lease(
    monkeypatch,
):
    calls: list[dict] = []

    class _FakeSession:
        async def commit(self):
            return None

    class _SessionCtx:
        async def __aenter__(self):
            return _FakeSession()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(runner_module, "async_session", lambda: _SessionCtx())
    monkeypatch.setattr(runner_module, "LEASE_SECONDS", 30)
    monkeypatch.setattr(runner_module, "LEASE_HEARTBEAT_SECONDS", 0.005)
    runner = _runner(monkeypatch)

    async def _renew(db, **kwargs):
        calls.append(kwargs)
        return len(calls) < 3

    monkeypatch.setattr(runner_module, "renew_job_lease", _renew)
    job = Job(id="job-hb-1", tenant_id="tenant-hb-1")
    lost = asyncio.Event()
    await asyncio.wait_for(runner._heartbeat_job_lease(job, lost), timeout=2.0)

    assert lost.is_set()
    assert len(calls) == 3
    assert calls[0] == {
        "job_id": "job-hb-1",
        "tenant_id": "tenant-hb-1",
        "worker_id": "worker-1",
        "lease_seconds": 30,
    }


@pytest.mark.asyncio
async def test_late_completion_after_lease_loss_is_discarded(
    jobs_factory, monkeypatch
):
    claimed = await _submit_and_claim(jobs_factory)
    runner = _runner(monkeypatch)

    async def _handler(job, db):
        # Simulate the reaper handing the job to worker-2 while worker-1 runs.
        await db.execute(
            update(Job).where(Job.id == job.id).values(lease_owner="worker-2")
        )
        await db.commit()
        return {"stale": True}

    monkeypatch.setitem(runner_module.HANDLERS, "stt.job", _handler)
    await runner._process_job(claimed)

    async with jobs_factory() as session:
        row = (await session.execute(
            select(Job).where(Job.id == claimed.id)
        )).scalar_one()
        assert row.status == JobStatus.running.value
        assert row.lease_owner == "worker-2"
        assert row.result is None
        events = (await session.execute(select(EventOutbox))).scalars().all()
        assert not [e for e in events if e.event_type == "job.succeeded"]


@pytest.mark.asyncio
async def test_late_failure_after_lease_loss_is_discarded(
    jobs_factory, monkeypatch
):
    claimed = await _submit_and_claim(jobs_factory)
    runner = _runner(monkeypatch)

    async def _handler(job, db):
        await db.execute(
            update(Job).where(Job.id == job.id).values(lease_owner="worker-2")
        )
        await db.commit()
        raise RuntimeError("late worker failed")

    monkeypatch.setitem(runner_module.HANDLERS, "stt.job", _handler)
    await runner._process_job(claimed)

    async with jobs_factory() as session:
        row = (await session.execute(
            select(Job).where(Job.id == claimed.id)
        )).scalar_one()
        assert row.status == JobStatus.running.value
        assert row.lease_owner == "worker-2"
        assert row.attempts == 0
        assert row.last_error is None
        events = (await session.execute(select(EventOutbox))).scalars().all()
        assert not [e for e in events if e.event_type == "job.failed"]


# ---------------------------------------------------------------------------
# DUR-4: durable outbox relay lease + fenced outcomes
# ---------------------------------------------------------------------------


def _pending_outbox(
    event_id: str,
    *,
    event_type: str = "review.enriched",
    topic: str = "review-events",
) -> EventOutbox:
    return EventOutbox(
        id=event_id,
        event_type=event_type,
        payload={"tenant_id": "tenant-dur4"},
        topic=topic,
        status="pending",
        attempts=0,
        next_retry_at=datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_fetch_pending_events_claims_durable_lease(outbox_db):
    db, factory = outbox_db
    db.add(_pending_outbox("dur4-lease-1"))
    await db.commit()

    first = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-a"
    )
    assert [e.id for e in first] == ["dur4-lease-1"]
    assert first[0].lease_owner == "drainer-a"
    assert _aware(first[0].lease_expires_at) > datetime.now(timezone.utc)

    # A second drainer cannot pick the live-leased row.
    assert (
        await outbox_service.fetch_pending_events(
            batch_size=10, worker_id="drainer-b"
        )
        == []
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-lease-1")
            )
        ).scalar_one()
        assert row.lease_owner == "drainer-a"
        row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await check.commit()

    second = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-b"
    )
    assert [e.id for e in second] == ["dur4-lease-1"]
    assert second[0].lease_owner == "drainer-b"


@pytest.mark.asyncio
async def test_outbox_stale_owner_cannot_mark_published_sent_or_failed(outbox_db):
    db, factory = outbox_db
    now = datetime.now(timezone.utc)

    # mark_published is fenced to the owner that claimed the row.
    meta = _pending_outbox(
        "dur4-pub-1", event_type="meta.message.received", topic="meta-events"
    )
    db.add(meta)
    await db.commit()
    claimed_a = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-a"
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-pub-1")
            )
        ).scalar_one()
        row.lease_expires_at = now - timedelta(seconds=1)
        await check.commit()
    claimed_b = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-b"
    )
    assert claimed_a[0].id == claimed_b[0].id == "dur4-pub-1"

    await outbox_service.mark_published(claimed_a)
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-pub-1")
            )
        ).scalar_one()
        assert row.status == "pending"
        assert row.lease_owner == "drainer-b"
    await outbox_service.mark_published(claimed_b)
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-pub-1")
            )
        ).scalar_one()
        assert row.status == "published"
        assert row.lease_owner is None
        assert row.lease_expires_at is None

    # mark_sent ignores a late owner and clears the lease for the real owner.
    db.add(_pending_outbox("dur4-sent-1"))
    await db.commit()
    a = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-a"
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-sent-1")
            )
        ).scalar_one()
        row.lease_expires_at = now - timedelta(seconds=1)
        await check.commit()
    b = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-b"
    )
    assert a[0].id == b[0].id == "dur4-sent-1"
    await outbox_service.mark_sent(["dur4-sent-1"], lease_owner="drainer-a")
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-sent-1")
            )
        ).scalar_one()
        assert row.status == "pending"
        assert row.lease_owner == "drainer-b"
    await outbox_service.mark_sent(["dur4-sent-1"], lease_owner="drainer-b")
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-sent-1")
            )
        ).scalar_one()
        assert row.status == "sent"
        assert row.lease_owner is None

    # mark_failed ignores a stale owner and increments only for the owner.
    db.add(_pending_outbox("dur4-fail-1"))
    await db.commit()
    a = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-a"
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-fail-1")
            )
        ).scalar_one()
        row.lease_expires_at = now - timedelta(seconds=1)
        await check.commit()
    b = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="drainer-b"
    )
    assert a[0].id == b[0].id == "dur4-fail-1"
    await outbox_service.mark_failed(
        "dur4-fail-1", "stale boom", lease_owner="drainer-a"
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-fail-1")
            )
        ).scalar_one()
        assert row.status == "pending"
        assert row.attempts == 0
        assert row.lease_owner == "drainer-b"
    await outbox_service.mark_failed(
        "dur4-fail-1", "real boom", lease_owner="drainer-b"
    )
    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-fail-1")
            )
        ).scalar_one()
        assert row.status == "failed"
        assert row.attempts == 1
        assert "real boom" in (row.last_error or "")
        assert row.lease_owner is None


@pytest.mark.asyncio
async def test_outbox_worker_releases_lease_when_kafka_unavailable(
    outbox_db, monkeypatch
):
    db, factory = outbox_db
    db.add(_pending_outbox("dur4-kafka-down"))
    await db.commit()
    worker = OutboxWorker()
    events = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id=worker.worker_id
    )

    async def _no_kafka():
        raise RuntimeError("kafka down")

    monkeypatch.setattr(
        "app.modules.kafka.client.get_kafka_producer", _no_kafka
    )
    await worker._send_batch("review-events", events)

    async with factory() as check:
        row = (
            await check.execute(
                select(EventOutbox).where(EventOutbox.id == "dur4-kafka-down")
            )
        ).scalar_one()
        assert row.status == "pending"
        assert row.lease_owner is None
        assert row.lease_expires_at is None
    # Immediately claimable by the next poll instead of waiting out the TTL.
    again = await outbox_service.fetch_pending_events(
        batch_size=10, worker_id="next-drainer"
    )
    assert [e.id for e in again] == ["dur4-kafka-down"]


@pytest.mark.asyncio
async def test_outbox_worker_uses_stable_worker_id(monkeypatch):
    calls: list[dict] = []

    async def _fetch(**kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(
        outbox_service, "fetch_pending_events", _fetch
    )
    worker = OutboxWorker()
    await worker._drain()
    await worker._drain()
    assert len(calls) == 2
    assert calls[0]["worker_id"] == worker.worker_id
    assert calls[1]["worker_id"] == worker.worker_id

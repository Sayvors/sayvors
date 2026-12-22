"""Phase 1 throughput guards for the meta-events Kafka worker.

The worker used to run one sequential consumer (max_poll_records=1). These
tests pin the replacement contract:

* multiple consumer slots run in the same group and process different
  partitions concurrently
* each slot still processes its own messages sequentially (partition order)
* offsets commit only after processing succeeds; a failed slot is recreated
  and retries the uncommitted message without disturbing sibling slots
* malformed payloads are committed and skipped
* consumer factories keep the legacy client_id unless a distinct one is given
"""

import asyncio
from contextlib import suppress

import pytest

from app.modules.channels.meta import meta_events_worker as worker
from app.modules.kafka import client as kafka_client


def _envelope(event_id: str) -> dict:
    return {
        "event_id": event_id,
        "event_type": "meta.message.received",
        "payload": {
            "provider": "whatsapp",
            "event_type": "message.received",
            "payload": {"from": "9665", "text": "hello"},
        },
    }


class _FakeMsg:
    def __init__(self, value, *, offset: int = 0):
        self.value = value
        self.offset = offset
        self.topic = worker.TOPIC


class _FakeConsumer:
    """Async iterator that drains its messages then stays idle until cancelled."""

    def __init__(self, messages=()):
        self._messages = list(messages)
        self._idle = asyncio.Event()
        self.commits = 0
        self.stopped = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._messages:
            return self._messages.pop(0)
        await self._idle.wait()
        raise StopAsyncIteration

    async def commit(self):
        self.commits += 1

    async def stop(self):
        self.stopped = True


class _FakeSession:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *exc_info):
        return False


async def _wait_until(predicate, *, timeout: float = 2.0) -> None:
    async def _poll():
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(_poll(), timeout=timeout)


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.fixture
def fake_runtime(monkeypatch):
    monkeypatch.setattr(worker, "async_session", lambda: _FakeSession())
    monkeypatch.setattr(worker, "CONSUMER_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(
        kafka_client, "is_kafka_available", lambda group_id=None: True
    )
    return monkeypatch


@pytest.mark.asyncio
async def test_worker_runs_consumer_slots_concurrently_and_keeps_slot_order(
    fake_runtime,
):
    fake_runtime.setattr(
        worker.settings, "META_EVENTS_CONSUMER_CONCURRENCY", 2, raising=False
    )
    consumers: dict[str, _FakeConsumer] = {}

    async def fake_create(group_id, topics, **kwargs):
        slot = kwargs["client_id"].rsplit("-", 1)[-1]
        consumer = _FakeConsumer([
            _FakeMsg(_envelope(f"s{slot}-0"), offset=0),
            _FakeMsg(_envelope(f"s{slot}-1"), offset=1),
        ])
        consumers[slot] = consumer
        return consumer

    fake_runtime.setattr(kafka_client, "create_consumer", fake_create)

    active = 0
    max_active = 0
    active_by_slot: dict[str, int] = {}
    max_by_slot: dict[str, int] = {}
    order: list[str] = []
    done: list[str] = []

    async def fake_process(db, event_data):
        nonlocal active, max_active
        event_id = event_data["id"]
        slot = event_id.split("-")[0][1:]
        active += 1
        active_by_slot[slot] = active_by_slot.get(slot, 0) + 1
        max_active = max(max_active, active)
        max_by_slot[slot] = max(
            max_by_slot.get(slot, 0), active_by_slot[slot]
        )
        order.append(event_id)
        await asyncio.sleep(0.03)
        active -= 1
        active_by_slot[slot] -= 1
        done.append(event_id)
        return True

    fake_runtime.setattr(worker, "_process_event", fake_process)

    task = asyncio.create_task(worker.run_meta_events_worker())
    try:
        await _wait_until(lambda: len(done) == 4)
        assert max_active >= 2, (
            "different consumer slots must be able to process concurrently"
        )
        assert all(max_by_slot[slot] == 1 for slot in ("0", "1")), (
            "one slot must never overlap its own messages"
        )
        assert [e for e in order if e.startswith("s0-")] == ["s0-0", "s0-1"]
        assert [e for e in order if e.startswith("s1-")] == ["s1-0", "s1-1"]
        assert consumers["0"].commits == 2
        assert consumers["1"].commits == 2
    finally:
        await _stop(task)
    assert consumers["0"].stopped is True
    assert consumers["1"].stopped is True


@pytest.mark.asyncio
async def test_failed_slot_does_not_kill_sibling_and_retries_uncommitted(
    fake_runtime,
):
    fake_runtime.setattr(
        worker.settings, "META_EVENTS_CONSUMER_CONCURRENCY", 2, raising=False
    )
    created_by_slot: dict[str, list[_FakeConsumer]] = {}

    async def fake_create(group_id, topics, **kwargs):
        slot = kwargs["client_id"].rsplit("-", 1)[-1]
        created = created_by_slot.setdefault(slot, [])
        if slot == "0":
            consumer = _FakeConsumer([_FakeMsg(_envelope("s0-boom"))])
        else:
            consumer = _FakeConsumer([_FakeMsg(_envelope("s1-ok"))])
        created.append(consumer)
        return consumer

    fake_runtime.setattr(kafka_client, "create_consumer", fake_create)

    attempts: dict[str, int] = {}

    async def fake_process(db, event_data):
        event_id = event_data["id"]
        attempts[event_id] = attempts.get(event_id, 0) + 1
        if event_id == "s0-boom" and attempts[event_id] == 1:
            raise RuntimeError("db flush failed")
        return True

    fake_runtime.setattr(worker, "_process_event", fake_process)

    task = asyncio.create_task(worker.run_meta_events_worker())
    try:
        await _wait_until(
            lambda: attempts.get("s0-boom") == 2
            and attempts.get("s1-ok") == 1
            and len(created_by_slot.get("0", [])) >= 2
            and created_by_slot["0"][1].commits == 1
            and created_by_slot["1"][0].commits == 1
        )
        failed_consumer = created_by_slot["0"][0]
        sibling_consumer = created_by_slot["1"][0]
        assert failed_consumer.commits == 0, (
            "a failed message must not advance the committed offset"
        )
        assert failed_consumer.stopped is True
        assert sibling_consumer.stopped is False
        assert not task.done(), "sibling slot must stay alive"
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_malformed_message_commits_without_processing(fake_runtime):
    consumer = _FakeConsumer()
    called = False

    async def fake_process(db, event_data):
        nonlocal called
        called = True

    fake_runtime.setattr(worker, "_process_event", fake_process)

    await worker._handle_meta_kafka_message(
        consumer, _FakeMsg(None, offset=7)
    )

    assert called is False
    assert consumer.commits == 1


@pytest.mark.asyncio
async def test_create_consumer_accepts_distinct_client_id(monkeypatch):
    seen: dict = {}

    class _FakeAIOKafkaConsumer:
        def __init__(self, *topics, **kwargs):
            seen.update(kwargs)
            self.topics = topics

        async def start(self):
            seen["started"] = True

    monkeypatch.setattr(kafka_client, "AIOKafkaConsumer", _FakeAIOKafkaConsumer)

    await kafka_client.create_consumer("group-x", ["topic-a"], client_id="slot-1")
    assert seen["client_id"] == "slot-1"
    assert seen["started"] is True

    seen.clear()
    await kafka_client.create_consumer("group-x", ["topic-a"])
    assert seen["client_id"] == "sayvors-group-x"

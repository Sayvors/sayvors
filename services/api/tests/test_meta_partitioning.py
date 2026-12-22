"""Phase 2 scaling guards: meta partition topology and conversation keying.

Covers:
* the meta-events topic plan is 96 partitions and existing topics expand
  additively (idempotent, never shrink, tolerate concurrent expansion)
* outbox publishing keeps the legacy key by default and switches meta events
  to conversation keying only when the rollout flag is enabled
* conversation keys stay stable per conversation across event types/providers
  and do not expose raw participant identifiers
"""
from types import SimpleNamespace

import pytest

from app.modules.channels.meta.partition_key import meta_event_partition_key
from app.modules.kafka import topics as kafka_topics
from app.modules.outbox import service as outbox_service
from app.modules.outbox import worker as outbox_worker


def _meta_payload(
    *,
    provider: str = "whatsapp",
    event_type: str = "message.received",
    data: dict | None = None,
    connection_id: str | None = "conn-1",
    tenant_id: str | None = "tenant-1",
    asset: str = "pn-1",
) -> dict:
    return {
        "event_id": "evt-1",
        "tenant_id": tenant_id,
        "connection_id": connection_id,
        "provider": provider,
        "event_type": event_type,
        "external_asset_id": asset,
        "external_event_id": "ext-1",
        "occurred_at": "2026-12-22T00:00:00Z",
        "payload": data or {"from": "966500000001", "text": "hi"},
    }


def test_whatsapp_conversation_key_stable_and_spread_by_contact():
    received = meta_event_partition_key(
        _meta_payload(event_type="message.received")
    )
    status = meta_event_partition_key(
        _meta_payload(
            event_type="message.status.read",
            data={"to": "966500000001", "status": "read"},
        )
    )
    echo = meta_event_partition_key(
        _meta_payload(
            event_type="message.echo",
            data={"to": "966500000001", "text": "reply"},
        )
    )
    other_contact = meta_event_partition_key(
        _meta_payload(data={"from": "966500000002", "text": "hi"})
    )
    other_asset = meta_event_partition_key(
        _meta_payload(asset="pn-2")
    )

    assert received == status == echo
    assert received != other_contact
    assert received != other_asset
    assert received.startswith(b"meta-conversation:")
    assert b"966500000001" not in received, "raw phone must not be a Kafka key"


def test_instagram_and_facebook_keys_use_sender_or_comment_author():
    ig_msg = meta_event_partition_key(
        _meta_payload(
            provider="instagram",
            event_type="message.received",
            data={"raw": {"sender": {"id": "igsid-1"}, "message": {"text": "hi"}}},
            asset="ig-1",
        )
    )
    ig_comment = meta_event_partition_key(
        _meta_payload(
            provider="instagram",
            event_type="comment.received",
            data={"from": {"id": "igsid-1"}, "text": "nice"},
            asset="ig-1",
        )
    )
    fb_msg = meta_event_partition_key(
        _meta_payload(
            provider="facebook",
            event_type="message.received",
            data={"raw": {"sender": {"id": "psid-1"}, "message": {"text": "hi"}}},
            asset="page-1",
        )
    )
    fb_other = meta_event_partition_key(
        _meta_payload(
            provider="facebook",
            event_type="message.received",
            data={"raw": {"sender": {"id": "psid-2"}, "message": {"text": "hi"}}},
            asset="page-1",
        )
    )

    assert ig_msg == ig_comment
    assert ig_msg.startswith(b"meta-conversation:tenant-1:instagram:ig-1:")
    assert fb_msg != fb_other
    assert fb_msg.startswith(b"meta-conversation:tenant-1:facebook:page-1:")


def test_connection_level_meta_events_fall_back_to_connection_key():
    key = meta_event_partition_key(
        _meta_payload(
            event_type="smb.contacts",
            data={"contacts": []},
        )
    )
    assert key == b"meta-connection:tenant-1:conn-1"

    asset_only = meta_event_partition_key(
        _meta_payload(
            event_type="connection.disconnect",
            connection_id=None,
            data={"field": "partner_removed"},
        )
    )
    assert asset_only == b"meta-asset:tenant-1:whatsapp:pn-1"


def test_partition_key_returns_none_for_unusable_payload():
    assert meta_event_partition_key({}) is None
    assert meta_event_partition_key({"provider": "whatsapp"}) is None
    assert meta_event_partition_key("not-a-dict") is None


def _outbox_event(event_id: str, event_type: str, payload: dict):
    return SimpleNamespace(
        id=event_id,
        event_type=event_type,
        payload=payload,
        topic="meta-events" if event_type.startswith("meta.") else "review-events",
    )


async def _capture_relay_keys(monkeypatch, events):
    sent: list[tuple[str, bytes]] = []

    class _Producer:
        async def send(self, topic, *, key, value):
            sent.append((topic, key))

    async def _get_producer():
        return _Producer()

    async def _mark_published(_events):
        return None

    async def _mark_sent(_ids):
        return None

    monkeypatch.setattr(
        "app.modules.kafka.client.get_kafka_producer", _get_producer
    )
    monkeypatch.setattr(outbox_service, "mark_published", _mark_published)
    monkeypatch.setattr(outbox_service, "mark_sent", _mark_sent)
    worker = outbox_worker.OutboxWorker()
    by_topic: dict[str, list] = {}
    for event in events:
        by_topic.setdefault(event.topic, []).append(event)
    for topic, batch in by_topic.items():
        await worker._send_batch(topic, batch)
    return sent


@pytest.mark.asyncio
async def test_outbox_relay_keeps_legacy_key_by_default(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(
        settings, "OUTBOX_META_CONVERSATION_KEYING", False, raising=False
    )
    events = [
        _outbox_event(
            "e-1", "meta.message.received", _meta_payload(event_type="message.received")
        )
    ]
    sent = await _capture_relay_keys(monkeypatch, events)
    assert sent == [("meta-events", b"conn-1")]


@pytest.mark.asyncio
async def test_outbox_relay_uses_conversation_key_when_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(
        settings, "OUTBOX_META_CONVERSATION_KEYING", True, raising=False
    )
    first = _outbox_event(
        "e-1", "meta.message.received", _meta_payload(event_type="message.received")
    )
    second = _outbox_event(
        "e-2",
        "meta.message.status.read",
        _meta_payload(
            event_type="message.status.read",
            data={"to": "966500000001", "status": "read"},
        ),
    )
    non_meta = _outbox_event(
        "r-1",
        "review.enriched",
        {"tenant_id": "tenant-1", "connection_id": "conn-1"},
    )
    sent = await _capture_relay_keys(monkeypatch, [first, second, non_meta])
    assert sent[0][0] == "meta-events"
    assert sent[0][1].startswith(b"meta-conversation:")
    assert sent[1][1] == sent[0][1]
    assert sent[2] == ("review-events", b"conn-1")


def _planned_described(meta_events_partitions: int = 96, x_partitions: int = 12):
    counts = {
        name: (meta_events_partitions if name == "meta-events" else parts)
        for name, parts, _ in kafka_topics.TOPICS
    }
    counts["x-events"] = x_partitions
    return [
        {"topic": name, "partitions": [{"partition": i} for i in range(n)]}
        for name, n in counts.items()
    ]


def _topic_settings(monkeypatch, *, enabled: bool = True):
    from app.config import settings

    monkeypatch.setattr(settings, "KAFKA_PROVISION_TOPICS", enabled, raising=False)
    monkeypatch.setattr(settings, "KAFKA_REPLICATION_FACTOR", 1, raising=False)
    monkeypatch.setattr(settings, "KAFKA_BOOTSTRAP_SERVERS", "kafka:9092", raising=False)


@pytest.mark.asyncio
async def test_provision_topics_plan_and_expand_existing_meta_events(monkeypatch):
    _topic_settings(monkeypatch)
    assert dict((n, p) for n, p, _ in kafka_topics.TOPICS)["meta-events"] == 96

    calls = {"created": [], "expanded": {}, "started": False, "closed": False}
    existing = [
        {"topic": "meta-events", "partitions": [{"partition": i} for i in range(12)]},
        {"topic": "review-events", "partitions": [{"partition": i} for i in range(6)]},
        # Above plan: must never be shrunk.
        {"topic": "x-events", "partitions": [{"partition": i} for i in range(20)]},
    ]

    class _Admin:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            calls["started"] = True

        async def close(self):
            calls["closed"] = True

        async def describe_topics(self):
            return existing

        async def create_topics(self, *, new_topics, validate_only=False):
            calls["created"] = list(new_topics)

        async def create_partitions(self, *, topic_partitions, validate_only=False):
            calls["expanded"] = dict(topic_partitions)

    monkeypatch.setattr(kafka_topics, "AIOAdminClient", _Admin)
    await kafka_topics.provision_topics()

    assert calls["started"] and calls["closed"]
    created_names = {t.name for t in calls["created"]}
    assert "meta-events" not in created_names
    assert "review-events" not in created_names
    assert "x-events" not in created_names
    assert "foodics-events" in created_names
    assert set(calls["expanded"]) == {"meta-events"}
    assert calls["expanded"]["meta-events"].total_count == 96


@pytest.mark.asyncio
async def test_provision_topics_is_idempotent_and_never_shrinks(monkeypatch):
    _topic_settings(monkeypatch)
    calls = {"created": 0, "expanded": 0}

    class _Admin:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return None

        async def close(self):
            return None

        async def describe_topics(self):
            return _planned_described(meta_events_partitions=120)

        async def create_topics(self, **kwargs):
            calls["created"] += 1

        async def create_partitions(self, **kwargs):
            calls["expanded"] += 1

    monkeypatch.setattr(kafka_topics, "AIOAdminClient", _Admin)
    await kafka_topics.provision_topics()

    assert calls == {"created": 0, "expanded": 0}


@pytest.mark.asyncio
async def test_provision_topics_tolerates_concurrent_expansion(monkeypatch):
    _topic_settings(monkeypatch)
    describes = iter([
        _planned_described(meta_events_partitions=12),
        _planned_described(meta_events_partitions=96),
    ])
    calls = {"expanded": 0}

    class _Admin:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return None

        async def close(self):
            return None

        async def describe_topics(self):
            return next(describes)

        async def create_topics(self, **kwargs):
            raise AssertionError("no missing topics expected")

        async def create_partitions(self, *, topic_partitions, validate_only=False):
            calls["expanded"] += 1
            raise RuntimeError("already expanded by another worker")

    monkeypatch.setattr(kafka_topics, "AIOAdminClient", _Admin)
    await kafka_topics.provision_topics()
    assert calls["expanded"] == 1


@pytest.mark.asyncio
async def test_provision_topics_raises_when_expansion_still_short(monkeypatch):
    _topic_settings(monkeypatch)
    described = _planned_described(meta_events_partitions=12)

    class _Admin:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return None

        async def close(self):
            return None

        async def describe_topics(self):
            return described

        async def create_topics(self, **kwargs):
            raise AssertionError("no missing topics expected")

        async def create_partitions(self, *, topic_partitions, validate_only=False):
            raise RuntimeError("broker rejected partition expansion")

    monkeypatch.setattr(kafka_topics, "AIOAdminClient", _Admin)
    with pytest.raises(RuntimeError, match="broker rejected"):
        await kafka_topics.provision_topics()


@pytest.mark.asyncio
async def test_provision_topics_skips_when_disabled(monkeypatch):
    _topic_settings(monkeypatch, enabled=False)

    class _Admin:
        def __init__(self, **kwargs):
            raise AssertionError("admin client must not be created when disabled")

    monkeypatch.setattr(kafka_topics, "AIOAdminClient", _Admin)
    await kafka_topics.provision_topics()

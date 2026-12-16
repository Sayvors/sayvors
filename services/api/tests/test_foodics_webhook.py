"""Foodics webhook ingress + the per-connection rate window."""
import json

import pytest

from app.config import settings
from app.modules.integrations.foodics import ratelimit, webhooks
from app.modules.integrations.foodics.models import FoodicsWebhookEvent
from app.modules.outbox.models import EventOutbox

pytestmark = pytest.mark.asyncio

SECRET = "wh-secret-1"

ORDER_EVENT = {
    "timestamp": 1603798700,
    "event": "order.created",
    "business": {"name": "Happy Meal", "reference": 154543},
    "order": {
        "id": "8f3d59aa",
        "created_at": "2019-11-28 10:23:21",
        "updated_at": "2019-11-28 10:23:21",
        "total_price": 24.15,
    },
}


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(settings, "FOODICS_WEBHOOK_SECRET", SECRET)


async def _events(db):
    return (await db.execute(FoodicsWebhookEvent.__table__.select())).all()


async def test_a_signed_delivery_is_stored_once_and_enqueued(db, client):
    body = json.dumps(ORDER_EVENT).encode()

    first = client.post(f"/api/v1/integrations/foodics/webhook?token={SECRET}", content=body)
    assert first.status_code == 200, first.text
    assert first.json() == {"status": "ok"}

    # Foodics retries: the same event is acknowledged but stored once.
    second = client.post(f"/api/v1/integrations/foodics/webhook?token={SECRET}", content=body)
    assert second.status_code == 200
    assert second.json() == {"status": "duplicate"}

    rows = await _events(db)
    assert len(rows) == 1
    assert rows[0].event_type == "order.created"
    assert rows[0].business_ref == "154543"
    outbox = (await db.execute(EventOutbox.__table__.select())).all()
    assert len(outbox) == 1
    assert outbox[0].topic == "foodics-events"


async def test_a_wrong_or_missing_token_is_rejected(db, client):
    body = json.dumps(ORDER_EVENT).encode()

    assert client.post("/api/v1/integrations/foodics/webhook", content=body).status_code == 403
    assert (
        client.post("/api/v1/integrations/foodics/webhook?token=nope", content=body).status_code
        == 403
    )
    assert await _events(db) == []


async def test_an_unconfigured_secret_fails_closed(db, client, monkeypatch):
    monkeypatch.setattr(settings, "FOODICS_WEBHOOK_SECRET", "")

    res = client.post(
        f"/api/v1/integrations/foodics/webhook?token={SECRET}",
        content=json.dumps(ORDER_EVENT).encode(),
    )

    assert res.status_code == 403


def test_dedupe_key_prefers_the_entity_identity():
    a = webhooks.dedupe_key(ORDER_EVENT)
    b = webhooks.dedupe_key({**ORDER_EVENT, "timestamp": 1})
    assert a == b  # the order's own identity wins over the envelope time
    changed = webhooks.dedupe_key(
        {**ORDER_EVENT, "order": {**ORDER_EVENT["order"], "updated_at": "2020-01-01"}}
    )
    assert changed != a


def test_dedupe_key_falls_back_to_the_body_hash():
    payload = {"event": "something.new", "business": {"reference": 1}, "x": 1}
    assert webhooks.dedupe_key(payload) == webhooks.dedupe_key(dict(payload))


class _Redis:
    def __init__(self):
        self.counts: dict[str, int] = {}
        self.expired: list[str] = []

    async def get(self, key):
        return None

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, ttl):
        self.expired.append(key)


class _Gate:
    """Redis stand-in for the shared IP gate (get/set/incr/expire)."""

    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value

    async def incr(self, key):
        self.store[key] = str(int(self.store.get(key, 0)) + 1)
        return int(self.store[key])

    async def expire(self, key, ttl):
        pass


async def test_a_retry_after_closes_the_shared_gate():
    gate = _Gate()

    await ratelimit.observe_headers({"retry-after": "30"}, redis=gate)

    assert await ratelimit.blocked_for(redis=gate) > 0
    assert await ratelimit.acquire("conn-1", redis=gate) is False


async def test_zero_remaining_closes_the_gate_for_the_minute():
    gate = _Gate()

    await ratelimit.observe_headers({"x-ratelimit-remaining": "0"}, redis=gate)

    assert await ratelimit.acquire("conn-1", redis=gate) is False


async def test_the_remaining_count_is_recorded():
    gate = _Gate()

    await ratelimit.observe_headers({"x-ratelimit-remaining": "42"}, redis=gate)

    assert gate.store[ratelimit.REMAINING_KEY] == "42"


async def test_the_window_allows_ninety_per_minute_per_connection():
    redis = _Redis()

    results = [await ratelimit.acquire("conn-1", redis=redis) for _ in range(91)]

    assert all(results[:90])
    assert results[90] is False
    # A different connection has its own window.
    assert await ratelimit.acquire("conn-2", redis=redis) is True
    assert len(redis.expired) == 2  # one expiry per fresh window


async def test_a_limiter_outage_allows_the_call():
    class _Down:
        async def incr(self, key):
            raise ConnectionError("redis down")

    assert await ratelimit.acquire("conn-1", redis=_Down()) is True

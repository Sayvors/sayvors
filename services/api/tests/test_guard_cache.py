"""Guard / Protection Redis cache: short TTL, tenant/params isolation, invalidation."""
from __future__ import annotations

import types

import pytest
from pydantic import BaseModel

from app.modules.guard import cache as guard_cache

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _enable_cache(monkeypatch):
    monkeypatch.setattr(
        guard_cache, "settings", types.SimpleNamespace(TESTING=False)
    )


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    async def get(self, key: str):
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None):
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def incr(self, key: str):
        cur = int(self.store.get(key, 0)) + 1
        self.store[key] = str(cur)
        return cur


def _patch_redis(monkeypatch, redis: FakeRedis) -> None:
    async def fake_get_redis():
        return redis

    monkeypatch.setattr(guard_cache, "get_redis", fake_get_redis)


async def test_caches_per_tenant_and_params_and_invalidates(monkeypatch):
    redis = FakeRedis()
    _patch_redis(monkeypatch, redis)
    calls = {"n": 0}

    async def loader():
        calls["n"] += 1
        return {"value": calls["n"]}

    first = await guard_cache.get_or_set("tenant-1", "locations", {"limit": 100}, loader)
    second = await guard_cache.get_or_set("tenant-1", "locations", {"limit": 100}, loader)
    assert first == second == {"value": 1}
    assert calls["n"] == 1
    assert set(redis.ttls.values()) == {guard_cache.DEFAULT_TTL_SECONDS}

    # Different params and different tenant do not share a cache entry.
    third = await guard_cache.get_or_set("tenant-1", "locations", {"limit": 50}, loader)
    fourth = await guard_cache.get_or_set("tenant-2", "locations", {"limit": 100}, loader)
    assert third == {"value": 2}
    assert fourth == {"value": 3}
    assert calls["n"] == 3

    # Invalidating one tenant leaves the other tenant's cache intact.
    await guard_cache.invalidate("tenant-1")
    fifth = await guard_cache.get_or_set("tenant-1", "locations", {"limit": 100}, loader)
    sixth = await guard_cache.get_or_set("tenant-2", "locations", {"limit": 100}, loader)
    assert fifth == {"value": 4}
    assert sixth == {"value": 3}
    assert calls["n"] == 4


async def test_serializes_pydantic_models_and_honours_custom_ttl(monkeypatch):
    redis = FakeRedis()
    _patch_redis(monkeypatch, redis)

    class Sample(BaseModel):
        name: str
        count: int

    async def loader():
        return Sample(name="Sayvors", count=2)

    fresh = await guard_cache.get_or_set("tenant-1", "brand", {}, loader, ttl=15)
    assert isinstance(fresh, Sample)
    cached = await guard_cache.get_or_set("tenant-1", "brand", {}, loader, ttl=15)
    assert cached == {"name": "Sayvors", "count": 2}
    assert set(redis.ttls.values()) == {15}


async def test_testing_mode_bypasses_redis(monkeypatch):
    calls = {"n": 0}

    async def loader():
        calls["n"] += 1
        return {"n": calls["n"]}

    def fail_redis():
        raise AssertionError("redis must not be used while TESTING")

    monkeypatch.setattr(guard_cache, "settings", types.SimpleNamespace(TESTING=True))
    monkeypatch.setattr(guard_cache, "get_redis", fail_redis)

    assert await guard_cache.get_or_set("tenant-1", "x", {}, loader) == {"n": 1}
    assert await guard_cache.get_or_set("tenant-1", "x", {}, loader) == {"n": 2}
    await guard_cache.invalidate("tenant-1")
    assert calls["n"] == 2


async def test_redis_outage_or_corrupt_cache_never_breaks_reads(monkeypatch):
    async def loader():
        return {"ok": True}

    async def boom():
        raise ConnectionError("redis down")

    monkeypatch.setattr(guard_cache, "get_redis", boom)
    assert await guard_cache.get_or_set("tenant-1", "alerts", {}, loader) == {"ok": True}
    await guard_cache.invalidate("tenant-1")

    redis = FakeRedis()
    _patch_redis(monkeypatch, redis)
    key = await guard_cache.cache_key("tenant-1", "alerts", {})
    redis.store[key] = "not-json"
    assert await guard_cache.get_or_set("tenant-1", "alerts", {}, loader) == {"ok": True}

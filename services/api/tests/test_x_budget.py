"""The per-tenant daily X spend guard."""
from datetime import datetime, timezone

import pytest

from app.modules.channels.x import budget


class _Redis:
    def __init__(self, value: str = "0"):
        self.value = value
        self.incremented: float | None = None
        self.expired = False

    async def get(self, key):
        return self.value

    async def incrbyfloat(self, key, amount):
        self.incremented = amount

    async def expire(self, key, ttl):
        self.expired = True


def _patch_redis(monkeypatch, redis: _Redis) -> None:
    from app.modules.redis import client

    async def _get_redis():
        return redis

    monkeypatch.setattr(client, "get_redis", _get_redis)


@pytest.mark.asyncio
async def test_testing_never_touches_redis(monkeypatch):
    assert await budget.allow("t1", "dm_create") is True


@pytest.mark.asyncio
async def test_a_call_is_charged_when_under_the_limit(monkeypatch):
    monkeypatch.setattr(budget.settings, "TESTING", False)
    monkeypatch.setattr(budget.settings, "X_DAILY_BUDGET_USD", 1.0)
    redis = _Redis("0.10")
    _patch_redis(monkeypatch, redis)

    assert await budget.allow("t1", "dm_create") is True
    assert redis.incremented == budget.COSTS_USD["dm_create"]
    assert redis.expired is True


@pytest.mark.asyncio
async def test_the_ceiling_refuses_the_call(monkeypatch):
    monkeypatch.setattr(budget.settings, "TESTING", False)
    monkeypatch.setattr(budget.settings, "X_DAILY_BUDGET_USD", 0.02)
    redis = _Redis("0.015")
    _patch_redis(monkeypatch, redis)

    assert await budget.allow("t1", "dm_create") is False
    assert redis.incremented is None


@pytest.mark.asyncio
async def test_redis_failure_fails_open(monkeypatch):
    monkeypatch.setattr(budget.settings, "TESTING", False)

    async def _boom():
        raise ConnectionError("redis down")

    from app.modules.redis import client

    monkeypatch.setattr(client, "get_redis", _boom)

    assert await budget.allow("t1", "dm_create") is True


def test_the_key_is_per_tenant_and_per_day():
    key = budget._key("t1", datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert key == "x:spend:t1:2026-12-08"

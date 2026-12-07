"""Official OpenRouter prices: conversion, parsing and safe failure."""
import json

import pytest

from app.modules.billing import official_prices as op

pytestmark = pytest.mark.asyncio

PAYLOAD = {
    "data": [
        {
            "id": "deepseek/deepseek-v4.1-flash",
            "name": "DeepSeek v4.1 Flash",
            "pricing": {"prompt": "0.00000015", "completion": "0.0000006"},
        },
        {
            "id": "openai/gpt-4o-mini",
            "name": "GPT-4o mini",
            "pricing": {"prompt": "0.00000015", "completion": "0.0000006"},
        },
        {"id": "broken/no-pricing"},
        {"name": "no id"},
    ]
}


def test_usd_per_token_becomes_cents_per_million():
    # $0.15 per 1M prompt tokens == 15 cents.
    assert op._cents_per_million("0.00000015") == 15.0
    assert op._cents_per_million(None) == 0.0
    assert op._cents_per_million("junk") == 0.0


def test_parse_keeps_only_named_models_and_sorts():
    models = op._parse(PAYLOAD)

    assert [m["id"] for m in models] == [
        "broken/no-pricing",
        "deepseek/deepseek-v4.1-flash",
        "openai/gpt-4o-mini",
    ]
    deepseek = models[1]
    assert deepseek["input_cents_per_million"] == 15.0
    assert deepseek["output_cents_per_million"] == 60.0


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _Client:
    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, _url):
        if self.error:
            raise self.error
        return _Resp(self.payload)


@pytest.fixture
def cache(monkeypatch):
    store: dict[str, str] = {}

    async def get(key):
        return store.get(key)

    async def set_(key, value, ttl=None):
        store[key] = value

    monkeypatch.setattr(op, "cache_get", get)
    monkeypatch.setattr(op, "cache_set", set_)
    return store


@pytest.mark.asyncio
async def test_prices_are_fetched_then_served_from_cache(cache, monkeypatch):
    calls = []

    def factory(*_a, **_k):
        calls.append(1)
        return _Client(PAYLOAD)

    monkeypatch.setattr(op.httpx, "AsyncClient", factory)

    first = await op.openrouter_prices()
    second = await op.openrouter_prices()

    assert first["source"] == "openrouter"
    assert len(first["models"]) == 3
    assert second == first
    assert len(calls) == 1, "the second read must come from the cache"
    assert json.loads(cache[op.CACHE_KEY])["models"] == first["models"]


@pytest.mark.asyncio
async def test_a_provider_outage_is_empty_not_an_exception(cache, monkeypatch):
    monkeypatch.setattr(
        op.httpx, "AsyncClient", lambda *a, **k: _Client(error=RuntimeError("down"))
    )

    result = await op.openrouter_prices()

    assert result["source"] == "unavailable"
    assert result["models"] == []

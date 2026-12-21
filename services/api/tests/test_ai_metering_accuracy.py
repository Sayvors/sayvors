"""Metering accuracy regressions: embeddings record real model identity/usage."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.modules.llm import usage as usage_mod
from app.modules.rag import embeddings


def test_embedding_usage_uses_provider_family_and_reported_tokens(monkeypatch):
    captured: dict = {}

    def _capture(req, resp, latency_ms, **kwargs):
        captured.update(req=req, resp=resp, latency_ms=latency_ms, **kwargs)

    monkeypatch.setattr(usage_mod, "record_usage_event", _capture)
    provider = SimpleNamespace(
        provider="openai",
        model="text-embedding-3-small",
        model_tag="OpenAIEmbeddingProvider:text-embedding-3-small",
    )

    embeddings.record_embedding_usage(
        "tenant-1", provider, ["hello world"], [[0.1, 0.2]], token_usage=42
    )

    req = captured["req"]
    resp = captured["resp"]
    assert req.tenant_id == "tenant-1"
    assert req.purpose == "rag.embed"
    assert req.model_id == "openai:text-embedding-3-small"
    assert req.model == "text-embedding-3-small"
    assert resp.provider == "openai"
    assert resp.usage.prompt_tokens == 42
    assert resp.usage.total_tokens == 42
    assert captured["status"] == "ok"


def test_embedding_usage_falls_back_to_character_estimate(monkeypatch):
    captured: dict = {}

    def _capture(req, resp, latency_ms, **kwargs):
        captured.update(req=req, resp=resp, **kwargs)

    monkeypatch.setattr(usage_mod, "record_usage_event", _capture)
    provider = SimpleNamespace(
        provider="gemini",
        model="gemini-embedding-001",
        model_tag="GeminiEmbeddingProvider:gemini-embedding-001",
    )

    embeddings.record_embedding_usage(
        "tenant-1", provider, ["abcdefgh", "ij"], [[0.1]], token_usage=None
    )
    # ceil(8/4) + ceil(2/4) = 2 + 1 = 3
    assert captured["resp"].usage.prompt_tokens == 3
    assert captured["req"].model_id == "gemini:gemini-embedding-001"
    assert captured["resp"].provider == "gemini"


@pytest.mark.asyncio
async def test_query_embedding_records_usage_with_tenant(monkeypatch):
    captured: dict = {}

    class _Provider:
        provider = "openai"
        model = "text-embedding-3-small"
        model_tag = "OpenAIEmbeddingProvider:text-embedding-3-small"

        async def embed_with_usage(self, texts, input_type="query"):
            return [[0.1, 0.2]], 17

    async def _provider():
        return _Provider()

    async def _cache(*args, **kwargs):
        return None

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(embeddings, "get_embedding_provider", _provider)
    monkeypatch.setattr("app.modules.rag.cache.get_cached_embedding", _cache)
    monkeypatch.setattr("app.modules.rag.cache.set_cached_embedding", _noop)
    monkeypatch.setattr("app.modules.rag.cache.note_embed_cache_result", _noop)
    monkeypatch.setattr(
        usage_mod,
        "record_usage_event",
        lambda req, resp, latency_ms, **kw: captured.update(
            req=req, resp=resp, **kw
        ),
    )

    vector, model = await embeddings.embed_query("price?", tenant_id="tenant-9")
    assert vector == [0.1, 0.2]
    assert model.startswith("OpenAIEmbeddingProvider:")
    assert captured["req"].tenant_id == "tenant-9"
    assert captured["req"].model_id == "openai:text-embedding-3-small"
    assert captured["resp"].usage.prompt_tokens == 17

"""Voice + embedding cost accounting: wallet charges, usage rows, finance.

These cover the gaps that used to leave first-month projections incomplete:
per-model/embedding rates, TTS/ASR events with cost fields and idempotent
wallet debits, embeddings charged through the wallet, and durable metered
event writes with retry.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.config import settings
from app.modules.billing import pricing
from app.modules.billing.models import (
    BillingEvent,
    PricingRate,
    TenantFinanceMonth,
)
from app.modules.billing.budget import BudgetExhausted
from app.modules.llm import usage as usage_mod
from app.modules.llm.models import LLMUsageEvent
from app.modules.rag import embeddings
from app.modules.tts.models import VoiceModelConfig
from app.modules.users.models import User
from conftest import TEST_SESSION


async def _seed_wallet(db, tenant_id: str, cents: int = 500) -> None:
    db.add(User(
        id=tenant_id,
        email=f"{tenant_id}@example.com",
        first_name="Bill",
        last_name="Tenant",
        password_hash="x",
        onboarded=True,
        plan="pro",
        ai_credit_cents=cents,
    ))
    db.add(BillingEvent(
        id=f"opening-{tenant_id}",
        tenant_id=tenant_id,
        kind="balance_resync",
        status="posted",
        amount_cents=0,
        balance_after_cents=cents,
        idempotency_key=f"ledger-opening:{tenant_id}",
        created_by="test",
    ))
    await db.commit()


async def _wallet(tenant_id: str) -> int:
    async with TEST_SESSION() as session:
        user = await session.get(User, tenant_id)
        assert user is not None
        return int(user.ai_credit_cents or 0)


async def _wallet_micro(tenant_id: str) -> int:
    from app.modules.billing.units import wallet_micro_usd

    async with TEST_SESSION() as session:
        user = await session.get(User, tenant_id)
        assert user is not None
        return wallet_micro_usd(user)


async def _events(*, tenant_id: str | None = None, purpose: str | None = None):
    async with TEST_SESSION() as session:
        stmt = select(LLMUsageEvent)
        if tenant_id is not None:
            stmt = stmt.where(LLMUsageEvent.tenant_id == tenant_id)
        if purpose is not None:
            stmt = stmt.where(LLMUsageEvent.purpose == purpose)
        return list((await session.execute(stmt)).scalars().all())


# —————————————————————— pricing: model + embedding rates ——————————————————


@pytest.mark.asyncio
async def test_model_override_beats_family_rate_and_family_stays_fallback(db):
    await pricing.save_rate(db, pricing.LLM_INPUT, "openrouter", 150.0)
    await pricing.save_rate(db, pricing.LLM_OUTPUT, "openrouter", 600.0)
    await pricing.save_rate(
        db, pricing.LLM_INPUT, "openrouter:openai/gpt-4o-mini", 10.0
    )
    await pricing.save_rate(
        db, pricing.LLM_OUTPUT, "openrouter:openai/gpt-4o-mini", 40.0
    )

    assert pricing.model_rate(
        pricing.LLM_INPUT, "openrouter:openai/gpt-4o-mini"
    ) == 10.0
    assert pricing.model_rate(
        pricing.LLM_OUTPUT, "openrouter:openai/gpt-4o-mini"
    ) == 40.0
    # A sibling model with no exact override still uses its family rate.
    assert pricing.model_rate(
        pricing.LLM_INPUT, "openrouter:meta-llama/llama-3"
    ) == 150.0
    # 1M prompt tokens at 10c/1M = 100,000 micro-USD provider cost.
    assert pricing.llm_provider_cost_micro_usd(
        "openrouter:openai/gpt-4o-mini", 1_000_000, 0
    ) == 100_000
    assert pricing.llm_cost_cents(
        "openrouter:openai/gpt-4o-mini", 1_000_000, 0
    ) == 25

    rows = await pricing.list_rates(db)
    override = next(
        r for r in rows
        if r["kind"] == "llm_input"
        and r["key"] == "openrouter:openai/gpt-4o-mini"
    )
    assert override["scope"] == "model"
    assert override["family"] == "openrouter"
    assert override["unit_price_cents"] == 10.0
    assert override["default_cents"] == 150.0
    assert override["overridden"] is True


@pytest.mark.asyncio
async def test_embedding_rate_card_is_separate_and_supports_model_overrides(db):
    # Defaults are non-zero for paid families and separate from chat tokens.
    assert pricing.model_rate(pricing.EMBED_INPUT, "openai:text-embedding-3-small") == 2.0
    assert pricing.model_rate(pricing.LLM_INPUT, "openai:gpt-4o") == 250.0
    assert pricing.model_rate(pricing.EMBED_INPUT, "ollama:nomic") == 0.0

    await pricing.save_rate(
        db, pricing.EMBED_INPUT, "openai:text-embedding-3-large", 13.0
    )
    large = "openai:text-embedding-3-large"
    assert pricing.model_rate(pricing.EMBED_INPUT, large) == 13.0
    assert pricing.model_rate(
        pricing.EMBED_INPUT, "openai:text-embedding-3-small"
    ) == 2.0
    assert pricing.embedding_provider_cost_micro_usd(large, 1_000_000) == 130_000
    assert pricing.embedding_cost_cents(large, 1_000_000) == 33

    rows = await pricing.list_rates(db)
    embed_families = [r for r in rows if r["kind"] == "embed_input"]
    assert any(r["key"] == "openai" and r["scope"] == "family" for r in embed_families)
    assert any(r["key"] == large and r["scope"] == "model" for r in embed_families)


@pytest.mark.asyncio
async def test_unknown_embedding_family_is_never_free(db):
    assert pricing.model_rate(pricing.EMBED_INPUT, "brandnew:embed-1") > 0
    assert pricing.embedding_cost_cents("brandnew:embed-1", 1_000_000) > 0


# —————————————————————— TTS: charge + durable event ———————————————————————


TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)


@pytest.fixture
def admin_headers(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    r = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200, r.text
    return {"host": "localhost", "X-Requested-With": "XMLHttpRequest"}


@pytest_asyncio.fixture
async def edge_engine(db):
    db.add(VoiceModelConfig(
        id="edge-simple",
        label="Edge simple",
        provider="edge",
        tier="simple",
        languages="*",
        enabled=True,
    ))
    await db.commit()


@pytest.mark.asyncio
async def test_tts_charges_wallet_and_records_cost_event_idempotently(
    db, edge_engine, monkeypatch
):
    await pricing.save_rate(db, pricing.TTS_KCHAR, "default", 3.0)
    await pricing.save_rate(db, pricing.TTS_KCHAR_COST, "edge", 1.0)
    tenant = "tts-tenant-1"
    await _seed_wallet(db, tenant, 500)
    expected_provider = pricing.tts_provider_cost_micro_usd(
        "edge", "en-US-JennyNeural", len(("hello world " * 100).strip())
    )

    observed_tts_status: list[str] = []

    async def _fake_edge(api_model, language, text):
        async with TEST_SESSION() as session:
            rows = (await session.execute(
                select(LLMUsageEvent).where(
                    LLMUsageEvent.tenant_id == tenant,
                    LLMUsageEvent.purpose == "voice.tts",
                )
            )).scalars().all()
            observed_tts_status.extend(r.status for r in rows)
        return b"MP3DATA", "audio/mpeg"

    monkeypatch.setattr(
        "app.modules.tts.engines.edge.synthesize", _fake_edge
    )
    from app.modules.tts.api import AudioFormat, SynthesisRequest, synthesize

    text = "hello world " * 100
    expected_chars = len(text.strip())
    expected_cents = pricing.tts_cost_cents(expected_chars)
    expected_micro = pricing.tts_charge_micro_usd(expected_chars)
    assert expected_cents > 0
    assert expected_micro > 0
    assert expected_micro < expected_cents * 10_000, (
        "exact micro charge must not round up to whole cents per call"
    )
    req = SynthesisRequest(
        text=text,
        language="en",
        tenant_id=tenant,
        format=AudioFormat.MP3,
        purpose="tts.job",
        idempotency_key="tts:test:1",
    )

    result = await synthesize(req, db=db)
    assert result is not None and result.audio == b"MP3DATA"
    assert observed_tts_status == ["pending"], (
        "TTS usage row must exist before the provider renders audio"
    )
    assert await _wallet(tenant) == 500 - expected_cents
    assert await _wallet_micro(tenant) == 500 * 10_000 - expected_micro

    events = await _events(tenant_id=tenant, purpose="voice.tts")
    assert len(events) == 1
    event = events[0]
    assert event.status == "ok"
    assert event.provider == "edge"
    assert event.model_id == "voice:edge:simple"
    assert event.total_tokens == expected_chars
    assert event.cost_cents == expected_cents
    assert event.ledger_id is not None
    assert event.provider_cost_micro_usd == expected_provider
    assert event.provider_cost_micro_usd > 0
    assert event.delivery_cost_micro_usd == (
        event.provider_cost_micro_usd + event.infrastructure_cost_micro_usd
    )
    assert event.charge_micro_usd == expected_micro
    assert event.credits_micro == event.charge_micro_usd * pricing.sc_per_usd()

    # A retried job with the same idempotency key must not double-charge or
    # duplicate the usage row.
    again = await synthesize(req, db=db)
    assert again is not None
    assert await _wallet_micro(tenant) == 500 * 10_000 - expected_micro
    assert len(await _events(tenant_id=tenant, purpose="voice.tts")) == 1


@pytest.mark.asyncio
async def test_failed_tts_records_zero_cost_event_and_leaves_wallet(
    db, edge_engine, monkeypatch
):
    await pricing.save_rate(db, pricing.TTS_KCHAR, "default", 3.0)
    tenant = "tts-tenant-fail"
    await _seed_wallet(db, tenant, 500)

    async def _boom(api_model, language, text):
        raise RuntimeError("tts down")

    monkeypatch.setattr("app.modules.tts.engines.edge.synthesize", _boom)
    from app.modules.tts.api import AudioFormat, SynthesisRequest, synthesize

    res = await synthesize(SynthesisRequest(
        text="hello there",
        language="en",
        tenant_id=tenant,
        format=AudioFormat.MP3,
        purpose="tts.job",
        idempotency_key="tts:fail:1",
    ), db=db)
    assert res is None
    assert await _wallet(tenant) == 500
    events = await _events(tenant_id=tenant, purpose="voice.tts")
    assert len(events) == 1
    assert events[0].status == "failed"
    assert events[0].cost_cents == 0
    assert events[0].delivery_cost_micro_usd == 0
    assert events[0].ledger_id is None


# —————————————————————— ASR: charge + durable event ———————————————————————


@pytest.mark.asyncio
async def test_asr_charges_wallet_and_records_cost_event_idempotently(
    db, monkeypatch
):
    from app.modules.stt import provider as stt_provider

    await pricing.save_rate(db, pricing.ASR_MINUTE, "default", 10.0)
    await pricing.save_rate(db, pricing.ASR_MINUTE_COST, "elevenlabs", 3.0)
    tenant = "asr-tenant-1"
    await _seed_wallet(db, tenant, 500)

    async def _active(_db, _language):
        return {
            "provider": "elevenlabs",
            "api_key": "sk-test",
            "model": "scribe_v1",
            "base_url": None,
            "languages": "*",
            "enabled": True,
            "active": True,
        }

    async def _hosted(_config, _audio, _filename, _content_type, _language):
        return {
            "text": "hello from voice",
            "language": "en",
            "confidence": 0.9,
            "duration_ms": 60_000,
            "segments": [],
        }

    monkeypatch.setattr(stt_provider, "_active_hosted_engine", _active)
    monkeypatch.setattr(stt_provider, "_transcribe_hosted_bytes", _hosted)

    result = await stt_provider.transcribe_bytes(
        b"OggS-audio",
        filename="voice.ogg",
        content_type="audio/ogg",
        language="en",
        tenant_id=tenant,
        idempotency_key="asr:test:1",
    )
    assert result["text"] == "hello from voice"
    assert result["provider"] == "elevenlabs"
    assert result["model"] == "scribe_v1"
    assert await _wallet(tenant) == 490

    events = await _events(tenant_id=tenant, purpose="voice.asr")
    assert len(events) == 1
    event = events[0]
    assert event.status == "ok"
    assert event.provider == "elevenlabs"
    assert event.model_id == "elevenlabs:scribe_v1"
    assert event.total_tokens == 60_000, "ASR quantity is audio milliseconds"
    assert event.cost_cents == 10
    assert event.charge_micro_usd == 100_000
    assert event.ledger_id is not None
    # Wholesale cost is independent of retail × margin: configured 3¢/min,
    # not 40% of the 10¢ retail charge.
    assert event.provider_cost_micro_usd == 30_000
    assert event.delivery_cost_micro_usd == (
        30_000 + event.infrastructure_cost_micro_usd
    )

    # Webhook/job replay with the same key is a no-op for billing + events.
    await stt_provider.transcribe_bytes(
        b"OggS-audio",
        filename="voice.ogg",
        content_type="audio/ogg",
        language="en",
        tenant_id=tenant,
        idempotency_key="asr:test:1",
    )
    assert await _wallet(tenant) == 490
    assert len(await _events(tenant_id=tenant, purpose="voice.asr")) == 1


@pytest.mark.asyncio
async def test_asr_local_whisper_meters_visibility_at_zero_cost(db, monkeypatch):
    from app.modules.stt import provider as stt_provider

    tenant = "asr-local-tenant"
    await _seed_wallet(db, tenant, 100)

    async def _active(_db, _language):
        return None

    async def _local(_path, *_args):
        return {
            "text": "local words",
            "language": "en",
            "confidence": 0.8,
            "duration_ms": 30_000,
            "segments": [],
        }

    from pathlib import Path

    monkeypatch.setattr(stt_provider, "_active_hosted_engine", _active)
    monkeypatch.setattr(stt_provider, "_transcribe_path", _local)

    async def _download(_url):
        return Path("unused-local-audio.ogg")

    monkeypatch.setattr(stt_provider, "_download_audio", _download)

    result = await stt_provider.transcribe_audio(
        "https://media.example/a.ogg",
        language="en",
        tenant_id=tenant,
        idempotency_key="asr:local:1",
    )
    assert result["provider"] == "faster_whisper"
    assert await _wallet(tenant) == 100
    events = await _events(tenant_id=tenant, purpose="voice.asr")
    assert len(events) == 1
    assert events[0].provider == "faster_whisper"
    assert events[0].cost_cents == 0
    assert events[0].total_tokens == 30_000


# —————————————————————— embeddings: charge + budget gate ——————————————————


class _EmbedProvider:
    provider = "openai"
    model = "text-embedding-3-large"
    model_tag = "OpenAIEmbeddingProvider:text-embedding-3-large"

    def __init__(self, tokens: int = 2000, fail: bool = False):
        self.tokens = tokens
        self.fail = fail
        self.calls = 0

    async def embed_with_usage(self, texts, input_type="query"):
        self.calls += 1
        if self.fail:
            raise RuntimeError("embedding provider down")
        return [[0.1, 0.2] for _ in texts], self.tokens


@pytest.mark.asyncio
async def test_embedding_charges_wallet_and_records_cost_event(db):
    await pricing.save_rate(
        db, pricing.EMBED_INPUT, "openai:text-embedding-3-large", 100.0
    )
    tenant = "embed-tenant-1"
    await _seed_wallet(db, tenant, 500)
    provider = _EmbedProvider(tokens=2000)

    vectors, reported = await embeddings.metered_embed_texts(
        provider, ["hello world"], input_type="query", tenant_id=tenant
    )
    assert len(vectors) == 1 and reported == 2000
    expected_micro = pricing.embedding_charge_micro_usd(
        "openai:text-embedding-3-large", 2000
    )
    expected_cents = pricing.embedding_cost_cents(
        "openai:text-embedding-3-large", 2000
    )
    assert expected_micro > 0
    assert expected_micro < expected_cents * 10_000, (
        "wallet debits exact micro-USD, not a per-call rounded cent"
    )
    assert await _wallet_micro(tenant) == 500 * 10_000 - expected_micro
    assert await _wallet(tenant) == (500 * 10_000 - expected_micro) // 10_000

    events = await _events(tenant_id=tenant, purpose="rag.embed")
    assert len(events) == 1
    event = events[0]
    assert event.status == "ok"
    assert event.provider == "openai"
    assert event.model_id == "openai:text-embedding-3-large"
    assert event.prompt_tokens == 2000
    assert event.total_tokens == 2000
    assert event.cost_cents == expected_cents
    assert event.charge_micro_usd == expected_micro
    assert event.ledger_id is not None
    expected_provider = pricing.embedding_provider_cost_micro_usd(
        "openai:text-embedding-3-large", 2000
    )
    assert event.provider_cost_micro_usd == expected_provider
    assert event.delivery_cost_micro_usd == (
        expected_provider + pricing.infra_cost_micro_usd()
    )


@pytest.mark.asyncio
async def test_embedding_budget_exhausted_blocks_provider_call(db):
    await pricing.save_rate(db, pricing.EMBED_INPUT, "openai", 100.0)
    tenant = "embed-tenant-empty"
    await _seed_wallet(db, tenant, 0)
    provider = _EmbedProvider()

    with pytest.raises(BudgetExhausted):
        await embeddings.metered_embed_texts(
            provider, ["should not run"], tenant_id=tenant
        )
    assert provider.calls == 0
    assert await _events(tenant_id=tenant, purpose="rag.embed") == []
    assert await _wallet(tenant) == 0


@pytest.mark.asyncio
async def test_embedding_provider_failure_refunds_hold_and_records_error(db):
    await pricing.save_rate(db, pricing.EMBED_INPUT, "openai", 100.0)
    tenant = "embed-tenant-fail"
    await _seed_wallet(db, tenant, 500)
    provider = _EmbedProvider(fail=True)

    with pytest.raises(RuntimeError, match="embedding provider down"):
        await embeddings.metered_embed_texts(
            provider, ["will fail"], tenant_id=tenant
        )
    assert await _wallet(tenant) == 500
    events = await _events(tenant_id=tenant, purpose="rag.embed")
    assert len(events) == 1
    assert events[0].status == "error"
    assert events[0].cost_cents == 0
    assert events[0].delivery_cost_micro_usd == 0


@pytest.mark.asyncio
async def test_embedding_opening_balance_uses_embedding_rate_not_llm_rate(db):
    from datetime import timedelta

    from app.modules.billing.wallet import compute_balance

    await pricing.save_rate(
        db, pricing.EMBED_INPUT, "openai:text-embedding-3-large", 13.0
    )
    tenant = "embed-wallet-tenant"
    await _seed_wallet(db, tenant, 500)
    now = datetime.now(timezone.utc)
    # Older history before the opening? Use a grant baseline without opening
    # row to exercise compute_balance's replay path.
    db.add(BillingEvent(
        id="embed-wallet-grant",
        tenant_id=tenant,
        kind="plan_grant",
        status="posted",
        amount_cents=500,
        balance_after_cents=500,
        created_at=now - timedelta(days=1),
    ))
    db.add(LLMUsageEvent(
        tenant_id=tenant,
        provider="openai",
        model_id="openai:text-embedding-3-large",
        api_model="text-embedding-3-large",
        purpose="rag.embed",
        prompt_tokens=1_000_000,
        completion_tokens=0,
        total_tokens=1_000_000,
        status="ok",
        cost_cents=33,
        created_at=now - timedelta(hours=2),
    ))
    await db.commit()
    # Remove the synthetic opening baseline rows so this tenant looks like
    # pre-ledger history; grants + usage are replayed from metering.
    await db.execute(
        BillingEvent.__table__.delete().where(
            BillingEvent.tenant_id == tenant,
            BillingEvent.kind == "balance_resync",
        )
    )
    await db.commit()

    out = await compute_balance(tenant, db)
    assert out["spent_cents"] == 33, "embedding rows must use the embed rate card"
    assert out["calls"] == 1


# —————————————————————— durable usage write retry ——————————————————————


@pytest.mark.asyncio
async def test_usage_event_write_retries_transient_failure(db, monkeypatch):
    monkeypatch.setattr(usage_mod, "USAGE_WRITE_RETRY_DELAY_SECONDS", 0.0)
    real_insert = usage_mod._insert_usage_fields
    calls = {"n": 0}

    async def _flaky(fields):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("transient db blip")
        return await real_insert(fields)

    monkeypatch.setattr(usage_mod, "_insert_usage_fields", _flaky)
    req = SimpleNamespace(
        tenant_id="retry-tenant", model_id="groq:oss-120b", model="oss",
        purpose="test.retry", channel_id=None,
    )
    resp = SimpleNamespace(
        provider="groq",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    ok = await usage_mod.record_usage_event(
        req, resp, 12, cost_cents=2, ledger_id="hold-9"
    )
    assert ok is True
    assert calls["n"] == 3
    rows = await _events(tenant_id="retry-tenant")
    assert len(rows) == 1
    assert rows[0].status == "ok" and rows[0].cost_cents == 2
    assert rows[0].ledger_id == "hold-9"


@pytest.mark.asyncio
async def test_usage_event_write_logs_permanent_failure_and_returns_false(
    db, monkeypatch, caplog
):
    monkeypatch.setattr(usage_mod, "USAGE_WRITE_RETRY_DELAY_SECONDS", 0.0)
    calls = {"n": 0}

    async def _broken(_fields):
        calls["n"] += 1
        raise RuntimeError("database gone")

    monkeypatch.setattr(usage_mod, "_insert_usage_fields", _broken)
    req = SimpleNamespace(
        tenant_id="dead-tenant", model_id="groq:oss-120b", model="oss",
        purpose="test.dead", channel_id=None,
    )
    with caplog.at_level("ERROR", logger="app.modules.llm.usage"):
        ok = await usage_mod.record_usage_event(req, None, 1, status="error")
    assert ok is False
    assert calls["n"] == usage_mod.USAGE_WRITE_ATTEMPTS
    assert any(
        "Usage event write failed permanently" in r.message for r in caplog.records
    )


# —————————————————————— finance includes voice + embeddings ————————————————


@pytest.mark.asyncio
async def test_monthly_finance_includes_voice_and_embedding_events(db):
    from app.modules.admin.service import ensure_finance_rows

    tenant = "finance-tenant-1"
    db.add(User(
        id=tenant, email="finance@example.com", first_name="Fin",
        last_name="T", password_hash="x", onboarded=True,
    ))
    now = datetime.now(timezone.utc)
    rows = [
        ("chat.message", 3, 7_500),
        ("voice.tts", 4, 10_000),
        ("voice.asr", 10, 25_000),
        ("rag.embed", 2, 5_000),
    ]
    for purpose, cost, delivery in rows:
        db.add(LLMUsageEvent(
            tenant_id=tenant,
            provider="test",
            model_id=f"test:{purpose}",
            api_model="m",
            purpose=purpose,
            total_tokens=10,
            status="ok",
            cost_cents=cost,
            provider_cost_micro_usd=delivery,
            delivery_cost_micro_usd=delivery,
            created_at=now,
        ))
    await db.commit()

    month = now.strftime("%Y-%m")
    await ensure_finance_rows(db, month)
    row = (await db.execute(
        select(TenantFinanceMonth).where(
            TenantFinanceMonth.tenant_id == tenant,
            TenantFinanceMonth.month == now.date().replace(day=1),
        )
    )).scalar_one()
    assert row.credits_used_cents == 3 + 4 + 10 + 2
    assert row.actual_cost_micro == 7_500 + 10_000 + 25_000 + 5_000


@pytest.mark.asyncio
async def test_admin_voice_usage_endpoint_includes_asr(client, db, admin_headers):
    db.add(LLMUsageEvent(
        tenant_id="voice-usage-tenant",
        provider="elevenlabs",
        model_id="elevenlabs:scribe_v1",
        api_model="scribe_v1",
        purpose="voice.asr",
        prompt_tokens=0,
        completion_tokens=60_000,
        total_tokens=60_000,
        latency_ms=1200,
        status="ok",
    ))
    await db.commit()
    r = client.get(
        "/api/v1/admin/usage/voice?days=30", headers=admin_headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["asr"]["totals"]["duration_ms"] >= 60_000
    assert body["asr"]["per_engine"][0]["provider"] == "elevenlabs"


@pytest.mark.asyncio
async def test_admin_pricing_endpoint_accepts_model_override_and_embed_rate(
    client, admin_headers
):
    r = client.put(
        "/api/v1/admin/pricing",
        headers=admin_headers,
        json={
            "kind": "llm_input",
            "key": "openrouter:openai/gpt-4o-mini",
            "unit_price_cents": 10,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["key"] == "openrouter:openai/gpt-4o-mini"

    r2 = client.put(
        "/api/v1/admin/pricing",
        headers=admin_headers,
        json={"kind": "embed_input", "key": "openai", "unit_price_cents": 5},
    )
    assert r2.status_code == 200, r2.text

    listed = client.get("/api/v1/admin/pricing", headers=admin_headers).json()
    override = next(
        row for row in listed
        if row["kind"] == "llm_input"
        and row["key"] == "openrouter:openai/gpt-4o-mini"
    )
    assert override["scope"] == "model"
    assert override["unit_price_cents"] == 10
    embed = next(
        row for row in listed
        if row["kind"] == "embed_input" and row["key"] == "openai"
    )
    assert embed["unit_price_cents"] == 5
    assert embed["unit"] == "cents per 1M embedding tokens"

    bad = client.put(
        "/api/v1/admin/pricing",
        headers=admin_headers,
        json={"kind": "llm_input", "key": "not-a-family", "unit_price_cents": 1},
    )
    assert bad.status_code == 400

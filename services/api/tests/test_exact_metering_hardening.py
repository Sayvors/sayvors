"""Hardening regressions: exact micro-USD billing, separate voice wholesale
costs, official-price sync and crash-safe pending usage events.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.billing import pricing
from app.modules.billing.models import (
    BillingEvent,
    PricingRate,
    TenantFinanceMonth,
)
from app.modules.llm import usage as usage_mod
from app.modules.llm.models import LLMUsageEvent
from app.modules.users.models import User
from conftest import TEST_SESSION


async def _seed_wallet(db, tenant_id: str, cents: int = 100) -> None:
    micro = cents * 10_000
    db.add(User(
        id=tenant_id,
        email=f"{tenant_id}@example.com",
        first_name="Exact",
        last_name="Tenant",
        password_hash="x",
        onboarded=True,
        plan="pro",
        ai_credit_cents=cents,
        ai_credit_micro_usd=micro,
    ))
    db.add(BillingEvent(
        id=f"opening-{tenant_id}",
        tenant_id=tenant_id,
        kind="balance_resync",
        status="posted",
        amount_cents=0,
        balance_after_cents=cents,
        balance_after_micro_usd=micro,
        idempotency_key=f"ledger-opening:{tenant_id}",
        created_by="test",
    ))
    await db.commit()


async def _wallet_micro(tenant_id: str) -> int:
    from app.modules.billing.units import wallet_micro_usd

    async with TEST_SESSION() as session:
        user = await session.get(User, tenant_id)
        assert user is not None
        return wallet_micro_usd(user)


async def _events(tenant_id: str) -> list[LLMUsageEvent]:
    async with TEST_SESSION() as session:
        return list((await session.execute(
            select(LLMUsageEvent).where(LLMUsageEvent.tenant_id == tenant_id)
        )).scalars().all())


def test_curated_per_model_defaults_beat_family_but_family_fallback_remains(db):
    assert pricing.model_rate(pricing.LLM_INPUT, "openai:gpt-4o") == 250.0
    assert pricing.model_rate(pricing.LLM_INPUT, "openai:gpt-4o-mini") == 15.0
    assert pricing.model_rate(pricing.LLM_OUTPUT, "openai:gpt-4o-mini") == 60.0
    assert pricing.model_rate(
        pricing.EMBED_INPUT, "openai:text-embedding-3-large"
    ) == 13.0
    # A custom model in the same family still uses the family fallback.
    assert pricing.model_rate(pricing.LLM_INPUT, "openai:custom-model") == 150.0


@pytest.mark.asyncio
async def test_admin_model_override_beats_curated_default(db):
    await pricing.save_rate(db, pricing.LLM_INPUT, "openai:gpt-4o", 200.0)
    assert pricing.model_rate(pricing.LLM_INPUT, "openai:gpt-4o") == 200.0
    rows = await pricing.list_rates(db)
    row = next(
        r for r in rows
        if r["kind"] == "llm_input" and r["key"] == "openai:gpt-4o"
    )
    assert row["unit_price_cents"] == 200.0
    assert row["default_cents"] == 250.0
    assert row["scope"] == "model"


@pytest.mark.asyncio
async def test_ten_small_llm_calls_debit_exact_micro_not_ten_cents(
    engine, db
):
    from app.modules.llm.providers.base import (
        LLMProvider,
        LLMRequest,
        LLMResponse,
        LLMUsage,
    )

    tenant = "micro-llm-tenant"
    await _seed_wallet(db, tenant, 100)

    class _SmallProvider(LLMProvider):
        async def _complete(self, req):
            return LLMResponse(
                content="ok", provider="openai", model="gpt-4o-mini",
                usage=LLMUsage(prompt_tokens=1000, completion_tokens=0,
                               total_tokens=1000),
            )

        async def stream(self, req):
            yield "ok"

        def name(self):
            return "openai"

    expected_each = pricing.llm_charge_micro_usd("openai:gpt-4o-mini", 1000, 0)
    assert 0 < expected_each < 10_000, "sub-cent call"
    req = LLMRequest(
        model="gpt-4o-mini",
        model_id="openai:gpt-4o-mini",
        tenant_id=tenant,
        purpose="test.small",
    )
    for _ in range(10):
        await _SmallProvider().complete(req)

    assert await _wallet_micro(tenant) == 100 * 10_000 - 10 * expected_each
    rows = await _events(tenant)
    assert len(rows) == 10
    for row in rows:
        assert row.status == "ok"
        assert row.charge_micro_usd == expected_each
        assert row.cost_cents == 1, "legacy display rounds per row only"
    # Legacy per-call cent rounding would have charged 10 cents (100,000µ$);
    # exact micro-USD charged less and the wallet keeps the remainder.
    assert 10 * expected_each < 10 * 10_000


@pytest.mark.asyncio
async def test_finance_aggregates_exact_micro_and_rounds_once_for_display(db):
    from app.modules.admin.service import ensure_finance_rows

    tenant = "micro-finance-tenant"
    db.add(User(
        id=tenant, email="micro-fin@example.com", first_name="M",
        last_name="F", password_hash="x", onboarded=True,
    ))
    now = datetime.now(timezone.utc)
    for i in range(10):
        db.add(LLMUsageEvent(
            id=f"micro-fin-{i}",
            tenant_id=tenant,
            provider="openai",
            model_id="openai:gpt-4o-mini",
            api_model="gpt-4o-mini",
            purpose="test.small",
            prompt_tokens=1000,
            completion_tokens=0,
            total_tokens=1000,
            status="ok",
            cost_cents=1,
            charge_micro_usd=375,
            delivery_cost_micro_usd=150,
            provider_cost_micro_usd=150,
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
    assert row.credits_used_micro_usd == 3750
    assert row.credits_used_cents == 1, "round once per aggregate, not per call"
    assert row.actual_cost_micro == 1500


@pytest.mark.asyncio
async def test_usage_event_is_prewritten_before_provider_call(engine, db):
    from app.modules.llm.providers.base import (
        LLMProvider,
        LLMRequest,
        LLMResponse,
        LLMUsage,
    )

    tenant = "prewrite-tenant"
    await _seed_wallet(db, tenant, 50)
    observed: list[str] = []

    class _ObservingProvider(LLMProvider):
        async def _complete(self, req):
            async with TEST_SESSION() as session:
                rows = (await session.execute(
                    select(LLMUsageEvent).where(
                        LLMUsageEvent.tenant_id == tenant
                    )
                )).scalars().all()
                observed.extend(r.status for r in rows)
            return LLMResponse(
                content="hi", provider="openai", model="gpt-4o-mini",
                usage=LLMUsage(10, 5, 15),
            )

        async def stream(self, req):
            yield "hi"

        def name(self):
            return "openai"

    await _ObservingProvider().complete(LLMRequest(
        model="gpt-4o-mini",
        model_id="openai:gpt-4o-mini",
        tenant_id=tenant,
        purpose="test.prewrite",
    ))
    assert observed == ["pending"], "the row must exist before the provider replies"
    rows = await _events(tenant)
    assert len(rows) == 1
    assert rows[0].status == "ok"
    assert rows[0].total_tokens == 15


@pytest.mark.asyncio
async def test_reaper_marks_stale_pending_usage_abandoned(
    engine, db
):
    from app.modules.billing import ledger

    handle = await usage_mod.start_usage_event(
        tenant_id="abandoned-tenant",
        provider="groq",
        model_id="groq:oss-120b",
        api_model="oss-120b",
        purpose="test.abandoned",
    )
    assert handle.event_id
    async with TEST_SESSION() as session:
        row = await session.get(LLMUsageEvent, handle.event_id)
        assert row is not None and row.status == "pending"
        row.created_at = datetime.now(timezone.utc) - timedelta(
            seconds=usage_mod.USAGE_PENDING_STALE_SECONDS + 60
        )
        await session.commit()
    result = await ledger.reap_once()
    assert result["abandoned"] >= 1
    async with TEST_SESSION() as session:
        row = await session.get(LLMUsageEvent, handle.event_id)
        assert row is not None
        assert row.status == "error"
        assert "abandoned" in (row.error or "")
        assert row.charge_micro_usd == 0


@pytest.mark.asyncio
async def test_voice_wholesale_cost_is_independent_of_retail(db):
    await pricing.save_rate(db, pricing.ASR_MINUTE, "default", 100.0)
    await pricing.save_rate(db, pricing.ASR_MINUTE_COST, "elevenlabs", 3.0)
    # provider:model override wins for wholesale lookup only.
    await pricing.save_rate(
        db, pricing.ASR_MINUTE_COST, "elevenlabs:scribe_v1", 4.0
    )
    assert pricing.asr_charge_micro_usd(60_000) == 1_000_000
    assert pricing.asr_provider_cost_micro_usd(
        "elevenlabs", "scribe_v1", 60_000
    ) == 40_000
    assert pricing.asr_provider_cost_micro_usd(
        "elevenlabs", "other_model", 60_000
    ) == 30_000
    # TTS wholesale is its own card too.
    await pricing.save_rate(db, pricing.TTS_KCHAR, "default", 20.0)
    await pricing.save_rate(db, pricing.TTS_KCHAR_COST, "fish", 5.0)
    assert pricing.tts_charge_micro_usd(1000) == 200_000
    assert pricing.tts_provider_cost_micro_usd("fish", "s2", 1000) == 50_000


@pytest.mark.asyncio
async def test_sync_configured_openrouter_rates_saves_exact_overrides(db, monkeypatch):
    from app.modules.billing import official_prices
    from app.modules.llm.models import ModelConfig

    db.add(ModelConfig(
        model_id="openrouter:openai/gpt-4o-mini",
        provider="openrouter",
        api_model="openai/gpt-4o-mini",
        enabled=True,
    ))
    db.add(ModelConfig(
        model_id="openrouter:unknown/model",
        provider="openrouter",
        api_model="unknown/model",
        enabled=True,
    ))
    await db.commit()

    async def _fake_prices(*, refresh: bool = False):
        return {
            "source": "openrouter",
            "fetched_at": "2026-12-21T00:00:00+00:00",
            "models": [{
                "id": "openai/gpt-4o-mini",
                "name": "GPT-4o mini",
                "input_cents_per_million": 10.0,
                "output_cents_per_million": 40.0,
            }],
        }

    monkeypatch.setattr(official_prices, "openrouter_prices", _fake_prices)
    result = await official_prices.sync_configured_openrouter_rates(db)
    assert result["source"] == "openrouter"
    assert result["updated"] == 1
    assert result["missing"] == ["unknown/model"]
    row_in = await db.get(PricingRate, ("llm_input", "openrouter:openai/gpt-4o-mini"))
    row_out = await db.get(PricingRate, ("llm_output", "openrouter:openai/gpt-4o-mini"))
    assert row_in is not None and row_in.unit_price_cents == 10.0
    assert row_out is not None and row_out.unit_price_cents == 40.0
    assert pricing.model_rate(
        pricing.LLM_INPUT, "openrouter:openai/gpt-4o-mini"
    ) == 10.0
    assert pricing.model_rate(
        pricing.LLM_OUTPUT, "openrouter:openai/gpt-4o-mini"
    ) == 40.0


@pytest.mark.asyncio
async def test_sync_unavailable_does_not_write_rates(db, monkeypatch):
    from app.modules.billing import official_prices
    from app.modules.llm.models import ModelConfig

    db.add(ModelConfig(
        model_id="openrouter:openai/gpt-4o-mini",
        provider="openrouter",
        api_model="openai/gpt-4o-mini",
        enabled=True,
    ))
    await db.commit()

    async def _down(*, refresh: bool = False):
        return {
            "source": "unavailable",
            "fetched_at": None,
            "models": [],
            "error": "network down",
        }

    monkeypatch.setattr(official_prices, "openrouter_prices", _down)
    result = await official_prices.sync_configured_openrouter_rates(db)
    assert result["updated"] == 0
    assert result["source"] == "unavailable"
    assert await db.get(
        PricingRate, ("llm_input", "openrouter:openai/gpt-4o-mini")
    ) is None

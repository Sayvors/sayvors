"""LLM metering: template records events, aggregations add up."""
import asyncio

import pytest
import pytest_asyncio

from app.modules.llm import usage as usage_mod
from app.modules.llm.models import LLMUsageEvent
from app.modules.llm.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderError,
)


class _FakeProvider(LLMProvider):
    def __init__(self, usage=None, fail=False):
        self._usage = usage or LLMUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30)
        self._fail = fail

    def name(self) -> str:
        return "fake"

    async def _complete(self, req: LLMRequest) -> LLMResponse:
        if self._fail:
            raise ProviderError("fake", "boom", 502)
        return LLMResponse(content="hi", provider="fake", model="fake-1", usage=self._usage)

    async def stream(self, req: LLMRequest):
        yield "hi"


@pytest_asyncio.fixture
async def usage_factory(db, monkeypatch):
    """Route metering inserts into the test DB."""
    from conftest import TEST_SESSION

    monkeypatch.setattr(usage_mod, "_session_factory", TEST_SESSION)
    return TEST_SESSION


def _req(**kw):
    base = dict(model="fake-1", messages=[LLMMessage(role="user", content="hi")],
                tenant_id="t1", model_id="fake:fake-1", purpose="test.ping")
    base.update(kw)
    return LLMRequest(**base)


async def _drain():
    await asyncio.sleep(0.05)


async def _flush(timeout: float = 10.0):
    """Await all pending metering inserts (deterministic, no sleep-guessing)."""
    import time

    start = time.monotonic()
    while usage_mod._pending and time.monotonic() - start < timeout:
        pending = list(usage_mod._pending)
        if not pending:
            return
        await asyncio.wait(pending, timeout=timeout)
    await asyncio.sleep(0)


async def _events(db):
    from sqlalchemy import select

    return (await db.execute(select(LLMUsageEvent))).scalars().all()


async def _fund(db, tenant_id: str, cents: int = 100):
    """Budget gate is real in these tests — seed a ledger-backed wallet."""
    from app.modules.billing.models import BillingEvent
    from app.modules.users.models import User

    db.add(User(
        id=tenant_id, email=f"{tenant_id}@sayvors.com", first_name="T",
        last_name="1", password_hash="x", onboarded=True, plan="pro",
        ai_credit_cents=cents,
    ))
    db.add(BillingEvent(
        id=f"opening-{tenant_id}", tenant_id=tenant_id,
        kind="balance_resync", status="posted", amount_cents=0,
        balance_after_cents=cents,
        idempotency_key=f"ledger-opening:{tenant_id}", created_by="test",
    ))
    await db.commit()


async def test_complete_records_event(engine, db, usage_factory):
    await _fund(db, "t1")
    p = _FakeProvider()
    resp = await p.complete(_req())
    assert resp.content == "hi"
    await _flush()
    rows = await _events(db)
    assert len(rows) == 1
    e = rows[0]
    assert e.tenant_id == "t1"
    assert e.provider == "fake"
    assert e.model_id == "fake:fake-1"
    assert e.api_model == "fake-1"
    assert e.purpose == "test.ping"
    assert (e.prompt_tokens, e.completion_tokens, e.total_tokens) == (10, 20, 30)
    assert e.status == "ok"
    assert e.latency_ms >= 0
    # An unpriced family is charged conservatively, never settled at zero:
    # a zero settle refunds the hold while we still pay the provider (H-10).
    assert e.cost_cents > 0
    assert e.ledger_id is not None


async def test_complete_error_records_and_reraises(engine, db, usage_factory):
    await _fund(db, "t1")
    p = _FakeProvider(fail=True)
    with pytest.raises(ProviderError):
        await p.complete(_req())
    await _flush()
    rows = await _events(db)
    assert len(rows) == 1
    assert rows[0].status == "error"
    assert "boom" in (rows[0].error or "")
    assert rows[0].total_tokens == 0
    assert rows[0].ledger_id is not None


async def test_record_error_event_persists(engine, db, usage_factory):
    ok = await usage_mod.record_usage_event(
        _req(), None, 5, status="error", error="x"
    )
    assert ok is True
    rows = await _events(db)
    assert len(rows) == 1 and rows[0].status == "error"


async def test_tenant_summary_math(engine, db, usage_factory):
    from app.modules.llm.usage import get_tenant_summary

    db.add_all([
        LLMUsageEvent(tenant_id="t1", provider="groq", model_id="groq:oss-120b",
                      api_model="openai/gpt-oss-120b", purpose="review_engine.generate",
                      prompt_tokens=100, completion_tokens=50, total_tokens=150, latency_ms=1000),
        LLMUsageEvent(tenant_id="t1", provider="groq", model_id="groq:oss-120b",
                      api_model="openai/gpt-oss-120b", purpose="review_engine.analysis",
                      prompt_tokens=200, completion_tokens=100, total_tokens=300, latency_ms=2000),
        LLMUsageEvent(tenant_id="t2", provider="gemini", model_id="gemini:x",
                      api_model="x", purpose="chat.message",
                      prompt_tokens=10, completion_tokens=10, total_tokens=20, latency_ms=500),
    ])
    await db.commit()

    s = await get_tenant_summary(db, "t1", include_engineering=True)
    assert s["totals"]["calls"] == 2
    assert s["totals"]["total_tokens"] == 450
    assert s["totals"]["prompt_tokens"] == 300
    assert s["totals"]["avg_latency_ms"] == 1500
    assert len(s["engineering"]["by_model"]) == 1 and s["engineering"]["by_model"][0]["model"] == "groq:oss-120b"
    assert {p["purpose"] for p in s["engineering"]["by_purpose"]} == {"review_engine.generate", "review_engine.analysis"}
    assert len(s["daily"]) == 1 and s["daily"][0]["total_tokens"] == 450

    owner = await get_tenant_summary(db, "t1")
    assert owner["engineering"] is None


async def test_admin_overview_math(engine, db, usage_factory):
    from app.modules.llm.usage import get_admin_overview
    from app.modules.users.models import User

    db.add(User(id="t1", email="a@x.com", first_name="A", last_name="B",
               password_hash="x", onboarded=True))
    db.add(LLMUsageEvent(tenant_id="t1", provider="groq", model_id="groq:oss-120b",
                         api_model="y", purpose="p", total_tokens=100, latency_ms=100))
    db.add(LLMUsageEvent(tenant_id=None, provider="groq", model_id="groq:oss-120b",
                         api_model="y", purpose="admin.test", total_tokens=50, latency_ms=50))
    await db.commit()

    o = await get_admin_overview(db)
    assert o["totals"]["calls"] == 2
    assert o["totals"]["total_tokens"] == 150
    assert o["totals"]["active_tenants"] == 1
    row = next(r for r in o["per_tenant"] if r["tenant_id"] == "t1")
    assert row["email"] == "a@x.com" and row["total_tokens"] == 100
    assert len(o["daily"]) == 1 and o["daily"][0]["total_tokens"] == 150


async def test_usage_summary_endpoint(client, db, user_id, usage_factory):
    db.add(LLMUsageEvent(tenant_id=user_id, provider="groq", model_id="groq:oss-120b",
                         api_model="y", purpose="review_engine.generate",
                         prompt_tokens=10, completion_tokens=5, total_tokens=15, latency_ms=200))
    await db.commit()
    res = client.get("/api/v1/llm/usage/summary?days=30", headers={"host": "localhost"})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["totals"]["total_tokens"] == 15
    assert data["owner"]["replies_drafted"] == 0
    assert data["owner"]["reviews_analysed"] == 0
    assert data["owner"]["credit_used_cents"] == 0
    assert data["engineering"] is None


async def test_usage_owner_counters_exclude_failed_calls_and_match_ledger(db, user_id):
    from app.modules.billing.models import BillingEvent
    from app.modules.llm.usage import get_tenant_summary

    db.add_all([
        LLMUsageEvent(tenant_id=user_id, provider="groq", model_id="groq:x",
                      api_model="y", purpose="review_engine.generate", status="ok",
                      prompt_tokens=100, completion_tokens=50, total_tokens=150, latency_ms=100),
        LLMUsageEvent(tenant_id=user_id, provider="groq", model_id="groq:x",
                      api_model="y", purpose="review_engine.generate", status="error",
                      prompt_tokens=0, completion_tokens=0, total_tokens=0, latency_ms=10),
    ])
    db.add(BillingEvent(
        tenant_id=user_id, kind="ai_usage", status="settled",
        amount_cents=-5, amount_micro_usd=-50000,
    ))
    await db.commit()

    s = await get_tenant_summary(db, user_id)
    assert s["totals"]["calls"] == 1
    assert s["totals"]["total_tokens"] == 150
    assert s["owner"]["credit_used_cents"] == 5
    assert s["engineering"] is None


async def test_usage_summary_engineering_only_for_sayvors_staff(
    client, db, user_id
):
    import jwt
    from datetime import datetime, timedelta, timezone

    from app.config import settings

    admin_token = jwt.encode(
        {
            "sub": "operator-1",
            "type": "admin",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    res_staff = client.get(
        "/api/v1/llm/usage/summary?days=30",
        headers={"host": "localhost"},
        cookies={settings.ADMIN_COOKIE_NAME: admin_token},
    )
    assert res_staff.status_code == 200, res_staff.text
    assert res_staff.json()["engineering"] is not None

    res_bad = client.get(
        "/api/v1/llm/usage/summary?days=30",
        headers={"host": "localhost"},
        cookies={settings.ADMIN_COOKIE_NAME: "not-a-token"},
    )
    assert res_bad.status_code == 200
    assert res_bad.json()["engineering"] is None


async def test_voice_events_excluded_from_token_overviews(db, usage_factory):
    from app.modules.llm.usage import get_admin_overview, get_tenant_summary

    db.add(LLMUsageEvent(tenant_id="t1", provider="groq", model_id="groq:x",
                         api_model="y", purpose="chat.message",
                         total_tokens=100, latency_ms=100))
    db.add(LLMUsageEvent(tenant_id="t1", provider="edge", model_id="voice:edge:simple",
                         api_model="en-US-JennyNeural", purpose="voice.tts",
                         completion_tokens=400, total_tokens=400, latency_ms=900))
    await db.commit()

    o = await get_admin_overview(db)
    assert o["totals"]["calls"] == 1
    assert o["totals"]["total_tokens"] == 100
    assert [m["model"] for m in o["per_model"]] == ["groq:x"]

    s = await get_tenant_summary(db, "t1")
    assert s["totals"]["calls"] == 1
    assert s["totals"]["total_tokens"] == 100


async def test_voice_overview_math(db, usage_factory):
    from app.modules.llm.usage import get_voice_overview, record_voice_event

    db.add_all([
        LLMUsageEvent(tenant_id="t1", provider="edge", model_id="voice:edge:simple",
                      api_model="en-US-JennyNeural", purpose="voice.tts",
                      completion_tokens=400, total_tokens=400, latency_ms=800),
        LLMUsageEvent(tenant_id="t2", provider="edge", model_id="voice:edge:simple",
                      api_model="en-US-JennyNeural", purpose="voice.tts",
                      completion_tokens=200, total_tokens=200, latency_ms=600),
        LLMUsageEvent(tenant_id="t1", provider="fish", model_id="voice:fish:advanced",
                      api_model="s2.1-pro", purpose="voice.tts", status="failed",
                      error="no audio", latency_ms=1200),
        LLMUsageEvent(tenant_id="t1", provider="groq", model_id="groq:x",
                      api_model="y", purpose="chat.message", total_tokens=999),
    ])
    await db.commit()

    # A meter event lands one more ok note.
    await record_voice_event("t3", "fish", "voice:fish:advanced", "s2.1-pro",
                             chars=150, latency_ms=700)

    v = await get_voice_overview(db)
    assert v["totals"]["notes"] == 3
    assert v["totals"]["failed"] == 1
    assert v["totals"]["chars"] == 750
    assert v["totals"]["active_engines"] == 2
    edge = next(e for e in v["per_engine"] if e["engine"] == "voice:edge:simple")
    assert edge["notes"] == 2 and edge["chars"] == 600
    assert edge["provider"] == "edge" and edge["failures"] == 0
    fish = next(e for e in v["per_engine"] if e["engine"] == "voice:fish:advanced")
    assert fish["notes"] == 1 and fish["failures"] == 1
    assert len(v["daily"]) == 1 and v["daily"][0]["notes"] == 3

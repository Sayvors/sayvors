"""Admin financials: month rows, rollups, admin patch."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.admin.service import (
    ensure_finance_rows,
    list_financials,
    patch_finance,
)
from app.modules.billing.models import (
    Plan,
    TenantFinanceMonth,
    TenantSubscription,
    TenantSubscriptionTerm,
)
from app.modules.llm.models import LLMUsageEvent
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio

MONTH = "2026-11"


async def _seed(db, user_id: str) -> None:
    db.add(User(id=user_id, email="fin@example.com", first_name="Fin", last_name="Tenant", password_hash="x"))
    plan = (await db.execute(select(Plan).where(Plan.slug == "pro"))).scalar_one()
    db.add(TenantSubscription(tenant_id=user_id, plan_id=plan.id, status="active"))
    db.add(LLMUsageEvent(
        tenant_id=user_id,
        provider="openai",
        model_id="openai:gpt-4o-mini",
        api_model="gpt-4o-mini",
        purpose="review_engine.generate",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        latency_ms=10,
        status="ok",
        cost_cents=3,
        provider_cost_micro_usd=25000,
        infrastructure_cost_micro_usd=500,
        delivery_cost_micro_usd=25500,
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    ))
    await db.commit()


async def test_ensure_creates_row_and_rollup(db, user_id):
    await _seed(db, user_id)
    n = await ensure_finance_rows(db, MONTH)
    assert n >= 1

    result = await list_financials(db, MONTH)
    assert result["month"] == MONTH
    assert result["totals"]["infra_cost_micro"] >= 25500
    row = next(i for i in result["items"] if i["tenant_id"] == user_id)
    assert row["plan_slug"] == "pro"
    assert row["plan_price_cents"] > 0
    assert row["credits_used_cents"] == 3
    assert row["status"] == "unpaid"


async def test_received_payments_are_rolled_up_as_a_suggestion(db, user_id):
    """Money received this month is computed, but never overwrites the
    admin's confirmed status/collected fields."""
    await _seed(db, user_id)
    db.add(TenantSubscriptionTerm(
        tenant_id=user_id,
        plan_slug="pro",
        plan_name="Pro",
        months=1,
        amount_cents=50000,
        monthly_amount_cents=50000,
        period_start=datetime(2026, 11, 1, tzinfo=timezone.utc),
        period_end=datetime(2026, 12, 1, tzinfo=timezone.utc),
        created_at=datetime(2026, 11, 3, tzinfo=timezone.utc),
    ))
    await db.commit()

    await ensure_finance_rows(db, MONTH)
    result = await list_financials(db, MONTH)
    row = next(i for i in result["items"] if i["tenant_id"] == user_id)

    assert row["payments_cents"] == 50000
    assert result["totals"]["payments_cents"] >= 50000
    # Suggestion only: the confirmed fields are untouched.
    assert row["status"] == "unpaid"
    assert row["collected_cents"] == 0


async def test_recognized_revenue_is_prorated_over_the_term(db, user_id):
    """The whole payment is cash this month; only its share is earned."""
    await _seed(db, user_id)
    # 30 days of November, then 61 more into December: Nov earns ~30/91.
    db.add(TenantSubscriptionTerm(
        tenant_id=user_id,
        plan_slug="pro",
        plan_name="Pro",
        months=3,
        amount_cents=91000,
        monthly_amount_cents=30333,
        period_start=datetime(2026, 11, 16, tzinfo=timezone.utc),
        period_end=datetime(2027, 2, 16, tzinfo=timezone.utc),
        created_at=datetime(2026, 11, 10, tzinfo=timezone.utc),
    ))
    await db.commit()

    await ensure_finance_rows(db, MONTH)
    result = await list_financials(db, MONTH)
    row = next(i for i in result["items"] if i["tenant_id"] == user_id)

    # Cash: the full payment landed in November.
    assert row["payments_cents"] == 91000
    # Accrual: November covers Nov 16 -> Dec 1 = 15 of the 92 term days.
    expected = round(91000 * 15 / 92)
    assert abs(row["recognized_cents"] - expected) <= 1
    assert 0 < row["recognized_cents"] < row["payments_cents"]


async def test_patch_sets_status_collected_and_adjustments(db, user_id):
    await _seed(db, user_id)
    await ensure_finance_rows(db, MONTH)

    patched = await patch_finance(
        db, user_id, MONTH,
        status="paid",
        collected_cents=100000,
        adjustments={"extra_cost_cents": 1000},
        note="Paid manually in November.",
    )
    assert patched["status"] == "paid"
    assert patched["collected_cents"] == 100000
    assert patched["adjustments"] == {"extra_cost_cents": 1000}

    result = await list_financials(db, MONTH)
    row = next(i for i in result["items"] if i["tenant_id"] == user_id)
    assert row["collected_cents"] == 100000
    assert row["billed_cents"] == row["plan_price_cents"] + 1000

"""Admin subscription serializers must carry the AI-credit allowance.

Regression: SubscriptionOut had no such field and _term_out never passed it,
so the admin page always displayed $0 no matter what was stored.
"""
from datetime import datetime, timezone

from app.modules.admin.router import _subscription_out, _term_out
from app.modules.billing.models import TenantSubscription, TenantSubscriptionTerm


def test_subscription_out_carries_the_allowance():
    sub = TenantSubscription(
        id="sub-1",
        tenant_id="tenant-1",
        plan_id="plan-1",
        status="active",
        credit_allowance_cents=2000,
    )

    out = _subscription_out(sub)

    assert out.credit_allowance_cents == 2000


def test_term_out_carries_the_allowance():
    term = TenantSubscriptionTerm(
        id="term-1",
        tenant_id="tenant-1",
        plan_slug="enterprise",
        plan_name="Enterprise",
        months=6,
        amount_cents=400000,
        monthly_amount_cents=66666,
        credit_allowance_cents=2000,
        period_start=datetime(2026, 12, 7, tzinfo=timezone.utc),
        period_end=datetime(2027, 6, 7, tzinfo=timezone.utc),
        created_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
    )

    out = _term_out(term)

    assert out.credit_allowance_cents == 2000

from datetime import datetime

from pydantic import BaseModel, Field


class BillingProfileIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=8)
    tax_id: str | None = Field(default=None, max_length=50)


class BillingProfileOut(BillingProfileIn):
    id: str
    user_id: str


class PaymentMethodIn(BaseModel):
    brand: str = Field(..., min_length=1, max_length=20,
                       description="Card brand: visa, mastercard, mada, amex, ...")
    last4: str = Field(..., min_length=4, max_length=4, pattern=r"^[0-9]{4}$")
    exp_month: int = Field(..., ge=1, le=12)
    exp_year: int = Field(..., ge=2000, le=2100)
    holder_name: str | None = Field(default=None, max_length=200)
    is_default: bool = False
    # Gateway provider id. "manual" = unverified local record; "stub" =
    # local stub gateway (tokenized, verified). Anything else 422s until
    # real keys are configured (see providers.py).
    provider: str = Field(default="manual", max_length=30)
    # Opaque token from POST /billing/gateway/tokenize (stub: pm_stub_*).
    provider_token: str | None = Field(default=None, max_length=255)


class GatewayTokenizeIn(BaseModel):
    brand: str = Field(..., min_length=1, max_length=20)
    last4: str = Field(..., min_length=4, max_length=4, pattern=r"^[0-9]{4}$")
    exp_month: int = Field(..., ge=1, le=12)
    exp_year: int = Field(..., ge=2000, le=2100)
    holder_name: str | None = Field(default=None, max_length=200)


class GatewayTokenizeOut(BaseModel):
    token: str
    provider: str
    brand: str
    last4: str
    exp_month: int
    exp_year: int
    holder_name: str | None = None


class GatewayChargeIn(BaseModel):
    token: str = Field(..., min_length=1, max_length=255)
    amount_cents: int = Field(..., ge=1, le=100_000_000)
    currency: str = Field(default="usd", max_length=8)
    description: str | None = Field(default=None, max_length=200)


class GatewayChargeOut(BaseModel):
    id: str
    provider: str
    status: str
    amount_cents: int
    currency: str
    description: str | None = None


class PaymentMethodOut(BaseModel):
    id: str
    user_id: str
    brand: str
    last4: str
    exp_month: int
    exp_year: int
    holder_name: str | None = None
    is_default: bool
    provider: str
    verified: bool
    expired: bool = False


class BudgetOut(BaseModel):
    plan: str
    balance_cents: int
    balance_micro_usd: int = 0
    balance_dollars: float
    currency: str = "usd"
    # Sayvors Credits display: 1 SC = 1/credits_per_usd dollar.
    credits_per_usd: int = 1000
    balance_credits: float = 0


class PlanGrantIn(BaseModel):
    plan: str = Field(..., pattern=r"^(free|pro)$")
    add_credit_cents: int = Field(default=0, ge=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=500)


class PlanOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    price_cents: int
    included_credit_cents: int
    max_channels: int | None = None
    max_messages_per_month: int | None = None
    max_locations: int | None = None
    max_team_members: int | None = None
    max_regenerations_day: int | None = None
    max_quick_research_month: int | None = None
    max_deep_research_month: int | None = None
    # Monthly X action caps by meter key; absent = code default, null = unlimited.
    x_limits: dict = {}
    features: dict = {}
    is_active: bool
    is_public: bool = True
    sort_order: int


class PlanCreate(BaseModel):
    slug: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    price_cents: int = Field(default=0, ge=0)
    included_credit_cents: int = Field(default=0, ge=0)
    max_channels: int | None = Field(default=None, ge=1)
    max_messages_per_month: int | None = Field(default=None, ge=1)
    max_locations: int | None = Field(default=None, ge=1)
    max_team_members: int | None = Field(default=None, ge=1)
    max_regenerations_day: int | None = Field(default=None, ge=1)
    max_quick_research_month: int | None = Field(default=None, ge=1)
    max_deep_research_month: int | None = Field(default=None, ge=1)
    x_limits: dict = Field(default_factory=dict)
    features: dict = Field(default_factory=dict)
    is_active: bool = True
    is_public: bool = True
    sort_order: int = 0


class PlanUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    price_cents: int | None = Field(default=None, ge=0)
    included_credit_cents: int | None = Field(default=None, ge=0)
    max_channels: int | None = Field(default=None)
    max_messages_per_month: int | None = Field(default=None)
    max_locations: int | None = Field(default=None)
    max_team_members: int | None = Field(default=None)
    max_regenerations_day: int | None = Field(default=None)
    max_quick_research_month: int | None = Field(default=None)
    max_deep_research_month: int | None = Field(default=None)
    x_limits: dict | None = None
    features: dict | None = None
    is_active: bool | None = None
    is_public: bool | None = None
    sort_order: int | None = None


class SubscriptionOut(BaseModel):
    id: str
    tenant_id: str
    plan_id: str
    email: str | None = None
    plan_slug: str | None = None
    plan_name: str | None = None
    status: str
    period_start: datetime | None = None
    period_end: datetime | None = None
    interval_months: int | None = None
    paid_amount_cents: int = 0
    auto_renew: bool = False
    cancel_at_period_end: bool = False
    payment_method: str | None = None
    last_payment_reference: str | None = None
    granted_by: str | None = None
    granted_until: datetime | None = None
    features_override: dict = Field(default_factory=dict)
    # AI credit granted at each month boundary. Serialized explicitly by the
    # admin router; a missing field here silently returned 0 to the UI.
    credit_allowance_cents: int = 0
    granted_credit_cents: int = 0
    balance_cents: int | None = None
    duplicate: bool = False


class GrantPlanIn(BaseModel):
    plan_slug: str = Field(..., min_length=1, max_length=40)
    granted_until: datetime | None = None
    note: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=160)


class SubscriptionTermIn(BaseModel):
    """One wire-transfer purchase: plan, term length and the money received.

    ``amount_cents`` is the total prepaid; the term history divides it across
    the covered months for finance. Omit ``start_at`` to extend from the
    current period_end (or start now when the term lapsed).
    """

    plan_slug: str = Field(..., min_length=1, max_length=40)
    months: int = Field(..., ge=1, le=36)
    amount_cents: int = Field(default=0, ge=0, le=100_000_000)
    credit_allowance_cents: int = Field(default=0, ge=0, le=100_000_000)
    payment_method: str = Field(default="wire", max_length=20)
    payment_reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=160)
    start_at: datetime | None = None


class SubscriptionTermOut(BaseModel):
    id: str
    tenant_id: str
    plan_slug: str
    plan_name: str
    months: int
    amount_cents: int
    monthly_amount_cents: int
    credit_allowance_cents: int = 0
    period_start: datetime
    period_end: datetime
    payment_method: str | None = None
    payment_reference: str | None = None
    note: str | None = None
    created_by: str | None = None
    created_at: datetime


class SubscriptionStatusIn(BaseModel):
    status: str = Field(..., pattern="^(active|canceled|expired)$")
    cancel_at_period_end: bool | None = None


class SubscriptionAllowanceIn(BaseModel):
    """Change the monthly AI-credit allowance for the current term."""

    allowance_cents: int = Field(..., ge=0, le=100_000_000)
    note: str | None = Field(default=None, max_length=500)
    # Also top the wallet up to the new allowance now and update the running
    # month's log row, instead of waiting for the next month boundary.
    apply_now: bool = False


class SubscriptionDetailOut(BaseModel):
    """Everything the subscription page renders, in one read."""

    tenant_id: str
    email: str | None = None
    plan_slug: str | None = None
    plan_name: str | None = None
    plan_price_cents: int = 0
    plan_included_credit_cents: int = 0
    features: dict[str, bool] = Field(default_factory=dict)
    subscription: SubscriptionOut | None = None
    terms: list[SubscriptionTermOut] = Field(default_factory=list)
    active_term: SubscriptionTermOut | None = None
    grace_days: int = 3
    snapshots: list[dict] = Field(default_factory=list)


class TenantFeaturesIn(BaseModel):
    """Per-tenant feature overrides. True forces on, False forces off,
    null removes the key (inherit the plan again). Unknown keys are dropped."""

    features: dict[str, bool | None] = Field(default_factory=dict)

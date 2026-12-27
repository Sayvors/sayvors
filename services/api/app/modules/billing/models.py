"""Billing profiles + saved payment methods (card-on-file records).

PCI scope note: raw card numbers (PANs) and CVCs are NEVER accepted,
stored, or logged anywhere in this module. Cards are stored as
brand/last4/expiry metadata; live charging/verification happens through
a payment gateway later (see providers.py). Until a gateway is wired,
rows are `verified=False` records the merchant maintains.
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class BillingProfile(Base):
    """One billing identity per tenant (details for invoices/receipts)."""

    __tablename__ = "billing_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    address_line1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    country: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # VAT / tax registration number (e.g. Saudi ZATCA VAT number).
    tax_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PaymentMethod(Base):
    """A saved card record. Metadata only — never a PAN or CVC."""

    __tablename__ = "payment_methods"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    brand: Mapped[str] = mapped_column(String(20), default="card")
    last4: Mapped[str] = mapped_column(String(4))
    exp_month: Mapped[int] = mapped_column(Integer)
    exp_year: Mapped[int] = mapped_column(Integer)
    holder_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # Gateway that verified/charges this card. "manual" until a gateway
    # is wired (see providers.py); gateway ids accepted only when their
    # provider is configured.
    provider: Mapped[str] = mapped_column(String(30), default="manual")
    provider_payment_method_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # True once a gateway confirms the card. Manual records stay False.
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class BillingEvent(Base):
    """Durable credit ledger: grants, holds, charges, refunds, and baselines.

    One ``ai_usage`` row per LLM call. It is inserted as ``pending`` when the
    wallet is reserved and finalized exactly once by ``settle`` (``settled``
    or ``released``). Grants/top-ups use ``posted`` and carry the full amount.

    ``balance_resync`` is a one-time opening baseline for a tenant that
    predates the ledger. ``balance_reconcile`` is a zero-amount audit row
    written when an operator repairs a drifted Redis cache. Neither is counted
    as new credit.

    The row is the idempotency boundary: settle changes this row, never
    inserts a second charge for the same reservation.
    """

    __tablename__ = "billing_events"
    __table_args__ = (
        # Partial unique index: a NULL key means "never dedupe", so the index
        # only covers rows that actually carry a key. Same object the
        # migration creates; PostgreSQL-only WHERE is ignored on SQLite,
        # where a full unique index has identical NULL semantics.
        Index(
            "uq_billing_events_tenant_idempotency",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_billing_events_status_expires", "status", "expires_at"),
        Index("ix_billing_events_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32))
    # posted | pending | settled | released | expired
    status: Mapped[str] = mapped_column(String(16), default="posted")
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    reserved_cents: Mapped[int] = mapped_column(Integer, default=0)
    balance_after_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Exact micro-USD ledger columns (authoritative). The cents columns above
    # are whole-cent snapshots for compatibility/admin display.
    amount_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reserved_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    balance_after_micro_usd: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )

    def __init__(self, **kwargs):
        # Legacy callers/tests construct events with cents only; translate once
        # so new rows never have a missing micro side.
        if kwargs.get("amount_micro_usd") is None:
            kwargs["amount_micro_usd"] = (
                int(kwargs.get("amount_cents") or 0) * 10_000
            )
        if kwargs.get("reserved_micro_usd") is None:
            kwargs["reserved_micro_usd"] = (
                int(kwargs.get("reserved_cents") or 0) * 10_000
            )
        if (
            kwargs.get("balance_after_micro_usd") is None
            and kwargs.get("balance_after_cents") is not None
        ):
            kwargs["balance_after_micro_usd"] = (
                int(kwargs.get("balance_after_cents") or 0) * 10_000
            )
        super().__init__(**kwargs)
    model_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PricingRate(Base):
    """Admin-managed unit price, in USD cents, for one billable unit.

    ``kind`` names the meter and ``key`` the thing being priced:
      llm_input / llm_output  family or provider:model, cents per 1M tokens
      embed_input             family or provider:model, cents per 1M embed tokens
      asr_minute / tts_kchar  key="default", retail cents per minute / 1k chars
      asr_minute_cost / tts_kchar_cost
                              provider or provider:model, wholesale cents
    Rows override the code defaults in ``billing.pricing``; an absent row
    means "use the default", so this table starts empty and behaviour is
    unchanged until an admin edits a rate.
    """

    __tablename__ = "pricing_rates"

    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    # Family key or a provider:model exact override (catalog model ids can
    # exceed 64 chars, so the column follows the model-id budget).
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    unit_price_cents: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class BillingRequest(Base):
    """A tenant's request to buy something that has no self-serve checkout.

    Payments are not connected yet, so message/channel packs, AI credit and
    sales-assisted plans are requested here. Approval applies the change using
    the same grant paths as the admin console, so the ledger stays consistent.
    """

    __tablename__ = "billing_requests"
    __table_args__ = (
        Index("ix_billing_requests_tenant_created", "tenant_id", "created_at"),
        Index("ix_billing_requests_status_created", "status", "created_at"),
        # The 24h check in requests.py is a UX nicety (it returns the old row
        # instead of erroring); this index is the actual invariant. Without
        # it two concurrent submissions both pass the SELECT and both insert.
        # Pending only: once a request is decided, the tenant may ask again.
        Index(
            "uq_billing_requests_pending_dedupe",
            "tenant_id",
            "kind",
            text("COALESCE(amount, -1)"),
            text("COALESCE(plan_slug, '')"),
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # messages | channels | ai_credit | plan
    kind: Mapped[str] = mapped_column(String(16), index=True)
    # Plan requests only.
    plan_slug: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Message/channel count for allowance requests, cents for AI credit.
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending", index=True
    )
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Plan(Base):
    """A sellable plan. Admin-managed; tenants pick one.

    Features and limits live in the JSONB features column so new
    entitlements can be added without a migration. Numeric caps
    (max_channels, max_messages_per_month) are nullable = unlimited.
    """

    __tablename__ = "plans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    slug: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Monthly price in cents (0 = free).
    price_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # AI credit granted on activation / renewal, in cents.
    included_credit_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_messages_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Google Business Profile locations (stored as google_reviews channels).
    # Separate from max_channels because locations are created through their
    # own endpoint and the OAuth callback, which never saw the channel quota.
    max_locations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Workspace seats (team_members rows: invited + active + suspended all
    # occupy a slot). Null = unlimited.
    max_team_members: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Daily manual reply-regeneration cap. Null = unlimited.
    max_regenerations_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Review Campaign limits. Null = unlimited. Defaults mirror the pre-campaign
    # behaviour (no campaigns can be created until a plan opts in).
    max_campaigns_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_campaign_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_quick_research_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_deep_research_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Per-month X (Twitter) action caps by meter key (see
    # channels/x/budget.ACTION_SPECS): absent key = code default, explicit
    # null = unlimited for that action on this plan. Per-tenant overrides and
    # bonuses layer on top in channels/x/budget.effective_limits.
    x_limits: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
    # Feature flags / arbitrary limits.
    features: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Whether the plan is shown in the public/tenant catalog (Core/Growth/
    # Enterprise). Legacy rows stay active for existing subscribers but are
    # hidden from the pricing surface.
    is_public: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class TenantSubscriptionTerm(Base):
    """Immutable history of one purchased (or granted) subscription term.

    The live TenantSubscription row is a cache of the current term; this table
    is what finance reconciles. ``monthly_amount_cents`` is the prepaid amount
    divided across the covered months (the last month absorbs rounding), so
    month-by-month revenue recognition needs no recomputation.
    """

    __tablename__ = "tenant_subscription_terms"
    __table_args__ = (
        Index("ix_tenant_subscription_terms_tenant_start", "tenant_id", "period_start"),
        Index(
            "uq_tenant_subscription_terms_idem",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Snapshot: plans can be renamed/retired, old invoices must still read.
    plan_slug: Mapped[str] = mapped_column(String(40))
    plan_name: Mapped[str] = mapped_column(String(80))
    months: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    monthly_amount_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # AI-credit allowance each month of this term, in cents. Independent of the
    # money received: the wallet is hard-reset to this amount at each month
    # boundary (leftover is wiped and audited in tenant_subscription_snapshots).
    credit_allowance_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # wire | manual | gateway
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    payment_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class TenantSubscriptionSnapshot(Base):
    """Per-month audit row for a paid term's credit allowance.

    Written at every month boundary of a term. The allowance is what the
    tenant received after the hard reset; spent is usage; leftover is what was
    wiped. Admin can see who costs more and who had leftovers, and change the
    allowance for the next term.
    """

    __tablename__ = "tenant_subscription_snapshots"
    __table_args__ = (
        Index(
            "ix_tenant_subscription_snapshots_term_month",
            "term_id",
            "month_start",
        ),
        # A term cannot snapshot the same month twice.
        UniqueConstraint(
            "term_id", "month_start", name="uq_tenant_subscription_snapshots_term_month"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    term_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenant_subscription_terms.id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    month_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    month_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    allowance_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    spent_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    leftover_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    balance_after_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class TenantFinanceMonth(Base):
    """Admin bookkeeping: one row per tenant per month.

    `actual_cost_micro` is the real delivered cost (provider + infra) summed
    from the metering events; `plan_price_cents` is what the plan bills.
    `collected_cents` + `status` are admin-maintained until real payments
    exist; `adjustments` holds admin edits (extra cost, discounts) as JSON.
    """

    __tablename__ = "tenant_finance_month"
    __table_args__ = (
        UniqueConstraint("tenant_id", "month", name="uq_tenant_finance_month_tenant_month"),
        Index("ix_tenant_finance_month", "month"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    month: Mapped[date] = mapped_column(Date)
    plan_slug: Mapped[str | None] = mapped_column(String(40), nullable=True)
    plan_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    plan_price_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    credits_used_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Exact sum of llm_usage_events.charge_micro_usd for the month.
    credits_used_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actual_cost_micro: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Money actually received this month, summed from purchased subscription
    # terms (cash basis). Recomputed automatically; `collected_cents` stays the
    # admin's confirmed figure, so a received payment is a SUGGESTION the admin
    # accepts in one click and never an overwrite of a reconciliation.
    payments_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Revenue EARNED this month: each prepaid term's amount spread evenly over
    # its days, prorated to the days of this month it covers. `payments_cents`
    # is cash (the whole term on the day it was paid); this is the accrual view.
    recognized_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    collected_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # unpaid | paid | partial
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unpaid", server_default="unpaid")
    adjustments: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'")
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class TenantSubscription(Base):
    """A tenant's current plan + status. One active row per tenant."""

    __tablename__ = "tenant_subscriptions"
    __table_args__ = (
        Index("ix_tenant_subscriptions_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("plans.id", ondelete="RESTRICT"), index=True
    )
    # active | trialing | canceled | expired
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Length of the latest purchased term (1, 3, 7, 12 months …). Manual wire
    # transfers set this; period_end is what access is enforced against.
    interval_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Amount prepaid for the latest term, in cents. The immutable term history
    # lives in tenant_subscription_terms; finance divides it across months.
    paid_amount_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # AI-credit allowance per month of the current term, in cents. The wallet
    # is hard-reset to this at each month boundary; leftover is archived in
    # tenant_subscription_snapshots and never carried to the user.
    credit_allowance_cents: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Wire/manual terms never charge themselves. Gateway-backed terms can.
    auto_renew: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # wire | manual | gateway
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_payment_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # admin_id or 'signup' / 'promo' / 'backfill'
    granted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Promo override expiry.
    granted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Per-tenant feature overrides. Keys win over the plan's features dict;
    # absent keys inherit the plan. Empty dict = no overrides (this is what
    # the admin "Special list" keys off).
    features_override: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
    # Additive top-ups bought from the billing page. The effective allowance is
    # always plan limit + bonus, so an admin plan change moves the tenant
    # immediately and the purchased amount survives. 0 = no top-up.
    message_bonus: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    channels_bonus: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Per-tenant X (Twitter) monthly caps by meter key. A present key is the
    # tenant's absolute cap (explicit null stored as JSON null = unlimited);
    # absent keys inherit plan x_limits, then the code defaults in
    # channels/x/budget. x_action_bonus is the additive top-up an admin grants
    # ("give this tenant 20 more DMs") and survives plan changes, exactly like
    # message_bonus above.
    x_limits_override: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
    x_action_bonus: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'"))
    # Legacy absolute overrides from before the additive model. The migration
    # converts them into bonuses and clears them; they are no longer read or
    # written. Kept physically so a rolling deploy cannot break old workers.
    message_limit_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channels_limit_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

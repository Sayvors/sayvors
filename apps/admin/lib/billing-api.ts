"use client";

import { adminFetch } from "@/lib/admin-api";

export interface BillingOverviewRow {
  tenant_id: string;
  email: string;
  plan: string;
  balance_cents: number;
  held_cents: number;
  total_cents: number;
  status: "ok" | "low" | "empty" | "debt";
  subscription?: {
    plan_id: string | null;
    sub_status: string | null;
    interval_months: number | null;
    period_end: string | null;
    paid_amount_cents: number;
    payment_method: string | null;
  } | null;
}

export interface BillingLedgerEntry {
  id: string;
  kind: string;
  status: string;
  amount_cents: number;
  reserved_cents: number;
  balance_after_cents: number | null;
  model_id: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  idempotency_key: string | null;
  expires_at: string | null;
  settled_at: string | null;
  note: string | null;
  created_at: string | null;
}

export interface TenantBilling {
  tenant_id: string;
  email: string;
  plan: string;
  balance_cents: number;
  held_cents: number;
  total_cents: number;
  status: "ok" | "low" | "empty" | "debt";
  holds: BillingLedgerEntry[];
  ledger: BillingLedgerEntry[];
}

export interface WalletReconcileResult {
  tenant_id: string;
  applied: boolean;
  balance_cents: number;
  db_balance_cents: number;
  redis_balance_cents: number | null;
  previous_balance_cents: number | null;
  delta_cents: number | null;
  redis_synced: boolean | null;
  reliable: boolean;
  warning: string | null;
}

export async function fetchBillingOverview(): Promise<BillingOverviewRow[]> {
  return adminFetch<BillingOverviewRow[]>("/api/v1/admin/billing/overview");
}

export async function fetchTenantBilling(id: string): Promise<TenantBilling> {
  return adminFetch<TenantBilling>(`/api/v1/admin/tenants/${encodeURIComponent(id)}/billing`);
}

export interface CreditGrantResult {
  plan: string;
  balance_cents: number;
  balance_dollars: number;
  currency: string;
  granted_cents: number;
  duplicate: boolean;
}

/** Add AI credit without changing the tenant's plan. */
export async function grantTenantCredit(
  id: string,
  amountCents: number,
  note: string | null,
  idempotencyKey: string,
): Promise<CreditGrantResult> {
  return adminFetch<CreditGrantResult>(
    `/api/v1/admin/tenants/${encodeURIComponent(id)}/credit`,
    {
      method: "POST",
      body: JSON.stringify({
        amount_cents: amountCents,
        note: note || null,
        idempotency_key: idempotencyKey,
      }),
    },
  );
}

export async function reconcileWallet(
  id: string,
  dryRun: boolean,
): Promise<WalletReconcileResult> {
  return adminFetch<WalletReconcileResult>(`/api/v1/admin/tenants/${encodeURIComponent(id)}/resync-balance`, {
    method: "POST",
    body: JSON.stringify({ dry_run: dryRun }),
  });
}

export interface PlanFeatureSpec {
  key: string;
  label: string;
  description: string;
  default: boolean;
}

export interface AdminPlan {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  price_cents: number;
  included_credit_cents: number;
  max_channels: number | null;
  max_messages_per_month: number | null;
  max_locations: number | null;
  max_team_members: number | null;
  max_regenerations_day: number | null;
  max_quick_research_month: number | null;
  max_deep_research_month: number | null;
  features: Record<string, boolean>;
  x_limits?: Record<string, number | null>;
  is_active: boolean;
  is_public: boolean;
  sort_order: number;
}

export interface PlanCreateInput {
  slug: string;
  name: string;
  description?: string | null;
  price_cents?: number;
  included_credit_cents?: number;
  max_channels?: number | null;
  max_messages_per_month?: number | null;
  max_locations?: number | null;
  max_team_members?: number | null;
  max_regenerations_day?: number | null;
  max_quick_research_month?: number | null;
  max_deep_research_month?: number | null;
  x_limits?: Record<string, number | null>;
  features?: Record<string, boolean>;
  is_active?: boolean;
  is_public?: boolean;
  sort_order?: number;
}

export async function fetchPlanFeatures(): Promise<PlanFeatureSpec[]> {
  return adminFetch<PlanFeatureSpec[]>("/api/v1/admin/plan-features");
}

export async function fetchPlans(): Promise<AdminPlan[]> {
  return adminFetch<AdminPlan[]>("/api/v1/admin/plans");
}

export async function createPlan(input: PlanCreateInput): Promise<AdminPlan> {
  return adminFetch<AdminPlan>("/api/v1/admin/plans", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function updatePlan(id: string, input: Partial<PlanCreateInput>): Promise<AdminPlan> {
  return adminFetch<AdminPlan>(`/api/v1/admin/plans/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

// ── Per-tenant feature overrides ─────────────────────────────────────

export interface TenantSubscriptionState {
  status: string;
  period_start: string | null;
  period_end: string | null;
  interval_months: number | null;
  paid_amount_cents: number;
  credit_allowance_cents: number;
  auto_renew: boolean;
  cancel_at_period_end: boolean;
  payment_method: string | null;
  last_payment_reference: string | null;
}

export interface TenantEntitlements {
  plan_slug: string;
  plan_name: string;
  status: string;
  max_channels: number | null;
  max_messages_per_month: number | null;
  included_credit_cents: number;
  /** Effective flags after merging the tenant override over the plan. */
  features: Record<string, boolean>;
  /** The plan's raw baseline, so the UI can offer a true "reset". */
  plan_features: Record<string, boolean>;
  /** Only the keys this tenant overrides; empty means pure plan inheritance. */
  features_override: Record<string, boolean>;
  promo_active: boolean;
  granted_by: string | null;
  granted_until: string | null;
  subscription?: TenantSubscriptionState | null;
}

export interface SubscriptionTerm {
  id: string;
  tenant_id: string;
  plan_slug: string;
  plan_name: string;
  months: number;
  amount_cents: number;
  monthly_amount_cents: number;
  credit_allowance_cents: number;
  period_start: string;
  period_end: string;
  payment_method: string | null;
  payment_reference: string | null;
  note: string | null;
  created_by: string | null;
  created_at: string;
}

export interface SubscriptionSnapshot {
  id: string;
  term_id: string;
  month_start: string | null;
  month_end: string | null;
  allowance_cents: number;
  spent_cents: number;
  leftover_cents: number;
  balance_after_cents: number;
}

export interface SubscriptionDetail {
  tenant_id: string;
  email: string | null;
  plan_slug: string | null;
  plan_name: string | null;
  plan_price_cents: number;
  plan_included_credit_cents: number;
  features: Record<string, boolean>;
  subscription: (TenantSubscriptionRow & TenantSubscriptionState) | null;
  terms: SubscriptionTerm[];
  active_term: SubscriptionTerm | null;
  grace_days: number;
  snapshots: SubscriptionSnapshot[];
}

export async function updateSubscriptionAllowance(
  tenantId: string,
  allowanceCents: number,
  applyNow = false,
): Promise<TenantSubscriptionRow & { granted_credit_cents?: number }> {
  return adminFetch<TenantSubscriptionRow & { granted_credit_cents?: number }>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/subscription-allowance`,
    {
      method: "POST",
      body: JSON.stringify({ allowance_cents: allowanceCents, apply_now: applyNow }),
    },
  );
}

export async function fetchSubscriptionDetail(
  tenantId: string,
  snapshotLimit = 120,
): Promise<SubscriptionDetail> {
  return adminFetch<SubscriptionDetail>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/subscription-detail?snapshot_limit=${snapshotLimit}`,
  );
}

export async function fetchSubscriptionTerms(tenantId: string): Promise<SubscriptionTerm[]> {
  return adminFetch<SubscriptionTerm[]>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/subscription-terms`,
  );
}

/** Record a wire payment and extend the tenant's paid term. */
export async function assignSubscriptionTerm(
  tenantId: string,
  input: {
    plan_slug: string;
    months: number;
    amount_cents: number;
    credit_allowance_cents?: number;
    payment_reference?: string | null;
    note?: string | null;
    idempotency_key: string;
  },
): Promise<SubscriptionTerm> {
  return adminFetch<SubscriptionTerm>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/subscription-term`,
    { method: "POST", body: JSON.stringify(input) },
  );
}

export interface SubscriptionConfig {
  subscription_grace_days: number;
  updated_at?: string | null;
}

export async function fetchSubscriptionConfig(): Promise<SubscriptionConfig> {
  return adminFetch<SubscriptionConfig>("/api/v1/admin/config/subscription");
}

export async function saveSubscriptionConfig(
  subscriptionGraceDays: number,
): Promise<SubscriptionConfig> {
  return adminFetch<SubscriptionConfig>("/api/v1/admin/config/subscription", {
    method: "PUT",
    body: JSON.stringify({ subscription_grace_days: subscriptionGraceDays }),
  });
}

export async function setSubscriptionStatus(
  tenantId: string,
  status: "active" | "canceled" | "expired",
): Promise<TenantSubscriptionRow> {
  return adminFetch<TenantSubscriptionRow>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/subscription-status`,
    { method: "POST", body: JSON.stringify({ status }) },
  );
}

export interface TenantSubscriptionRow {
  id: string;
  tenant_id: string;
  plan_id: string;
  email: string | null;
  plan_slug: string | null;
  plan_name: string | null;
  status: string;
  granted_by: string | null;
  granted_until: string | null;
  features_override: Record<string, boolean>;
  granted_credit_cents?: number;
  balance_cents?: number | null;
  duplicate?: boolean;
}

export async function fetchTenantEntitlements(tenantId: string): Promise<TenantEntitlements> {
  return adminFetch<TenantEntitlements>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/entitlements`,
  );
}

// ── Per-tenant X (Twitter) usage metering ─────────────────────────────────

export interface XUsageAction {
  key: string;
  label: string;
  unit_cost_usd: number;
  limited: boolean;
  used: number;
  limit: number | null;
  remaining: number | null;
  cost_usd: number;
  plan_limit: number | null;
  default_limit: number | null;
  has_override: boolean;
  override_limit: number | null;
  bonus: number;
}

export interface XUsageSummary {
  tenant_id: string;
  month: string;
  plan_slug: string | null;
  plan_name: string | null;
  total_cost_usd: number;
  actions: XUsageAction[];
}

export async function fetchTenantXUsage(tenantId: string): Promise<XUsageSummary> {
  return adminFetch<XUsageSummary>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/x-usage`,
  );
}

/**
 * Set one tenant's absolute X monthly caps and/or additive bonus actions.
 * A null limit means unlimited for that action; ``clear_limits`` removes
 * overrides so the plan value applies again. Bonuses stack on top of the
 * effective (plan or override) limit and survive plan changes.
 */
export async function saveTenantXLimits(
  tenantId: string,
  input: {
    limits?: Record<string, number | null>;
    bonuses?: Record<string, number>;
    clear_limits?: string[];
  },
): Promise<XUsageSummary> {
  return adminFetch<XUsageSummary>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/x-usage/limits`,
    { method: "PUT", body: JSON.stringify(input) },
  );
}

export async function fetchSpecialTenants(): Promise<TenantSubscriptionRow[]> {
  return adminFetch<TenantSubscriptionRow[]>("/api/v1/admin/tenants/special");
}

/**
 * Replace a tenant's overrides. `true` forces a feature on, `false` forces it
 * off; keys left out inherit the plan. Sending `{}` clears the tenant back to
 * pure plan inheritance and removes it from the Special list.
 */
export async function saveTenantFeatures(
  tenantId: string,
  features: Record<string, boolean>,
): Promise<TenantSubscriptionRow> {
  return adminFetch<TenantSubscriptionRow>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/features`,
    { method: "PUT", body: JSON.stringify({ features }) },
  );
}

/**
 * Direct plan change — switches the tenant's subscription to any active plan
 * without a tenant request. Applies immediately and permanently.
 */
export async function changeTenantPlan(
  tenantId: string,
  planSlug: string,
  idempotencyKey: string,
): Promise<TenantSubscriptionRow> {
  return adminFetch<TenantSubscriptionRow>(
    `/api/v1/admin/tenants/${encodeURIComponent(tenantId)}/grant-plan`,
    {
      method: "POST",
      body: JSON.stringify({ plan_slug: planSlug, idempotency_key: idempotencyKey }),
    },
  );
}
# Plans, entitlements and AI credits

This document describes how a tenant's plan is resolved, how the free trial is
funded, where the plan is enforced, and which parts are deliberately not built
yet. It is the durable implementation reference; dated audit notes live in
`readiness-report.html`.

## 1. Plan catalog

Plans live in the `plans` table, not in application branches.

| Column | Meaning |
|---|---|
| `slug` | Stable identifier used by code. Public: `core`, `growth`, `enterprise`. Internal/legacy: `free-trial`, `starter`, `pro` (and conditional `growth-legacy`). |
| `price_cents` | Monthly price shown to the tenant. |
| `included_credit_cents` | AI credit bundled when the plan is activated. |
| `max_channels`, `max_messages_per_month` | Usage limits (null = unlimited). |
| `max_locations` | Google location cap (Core 3, Growth 5, Enterprise null = unlimited with a 20-branch sales floor). |
| `features` | JSON map of feature flags (`ai_replies`, `reports`, `guard`, ...). |
| `is_active`, `is_public`, `sort_order` | Catalog visibility and ordering. `is_public=false` hides legacy/internal rows from `/api/v1/billing/plans` while keeping them active for existing subscribers. |

The launch rows are seeded by migration `1043cfd670ba`; migration
`a1c2e3f4b5d6` sets the free-trial credit to $10. Migration
`20261231390000` aligns the public catalog to **Core / Growth / Enterprise**
and adds `plans.is_public`; `free-trial` stays active internally (Core
features, 14-day signup trial) and legacy Starter/Pro stay active but hidden.
If any tenant was subscribed to the old Growth row, the migration copies it
to a hidden `growth-legacy` plan and moves those subscriptions so nothing is
silently downgraded. Operators can edit the catalog through
`/api/v1/admin/plans` and the admin **Plans** page. Runtime code must not add
`if plan == "pro"` checks for entitlement decisions.

## 2. Resolution and enforcement

`billing/entitlements.py` is the only resolver:

1. Read the tenant's `tenant_subscriptions` row.
2. If a future `granted_until` exists, use the granted plan while it is active.
3. Otherwise use the subscription's base plan.
4. If there is no subscription, fall back to the active `free-trial` plan.

`get_entitlements()` returns the plan slug/name, status, limits, merged feature
flags, and the per-tenant override. `features_override` on the subscription is
merged over the plan per key; a tenant override never mutates the plan row.

Enforcement points:

- **AI calls:** `check_feature(tenant_id, "ai_replies")` plus the wallet
  reserve/settle gate in `llm/gateway.py`. The gate is fail-closed on an
  unreadable wallet and returns `402` when credit is exhausted.
- **Messaging:** `ensure_messaging_quota()` counts outbound **WhatsApp**
  messages (human sends, templates and AI replies) against
  `max_messages_per_month + message_bonus`. Instagram/Facebook are excluded.
- **Channel/location connects:** the connect path checks the plan's channel
  limits before creating rows.
- **MCP connector:** every active plan gets MCP (free trial, starter, pro,
  growth, enterprise, custom plans and active promos). `mcp_server/access.py`
  uses `get_plan_access()` to check live plan access on every authenticated
  MCP request, OAuth consent/token/refresh, PAT creation and MCP-originated
  approval execution. A lapsed paid term (after grace), an ended free trial,
  an explicitly expired subscription or an inactive plan returns
  `403 plan_inactive` (503 if access verification fails) before any tool runs.
  Existing credentials are not deleted: access resumes immediately on renewal.
  Non-MCP entitlements keep their existing free-trial fallback; this gate
  narrows only MCP surfaces.

### Enforced feature keys

The admin catalog contains **29 keys**. The keys below are wired into a
request path (and, where noted below, the MCP tool wrapper and background
workers); the rest are stored and displayed but do not gate anything.

| Key | Enforced at | What it actually blocks |
|---|---|---|
| `channels` | `channels/router.py` connect path | Starting a new channel connection |
| `messaging` | inbox, template and WhatsApp AI reply paths | Outbound messaging (WhatsApp quota also gates sends) |
| `ai_replies` | `llm/gateway.py` | Every LLM call through the gateway (review replies, assistant, AI analytics, chat) |
| `scheduling` | `posts/router.py` schedule write paths | Scheduling a post (instant publish/draft stay open) |
| `benchmarking` | `benchmark/router.py` dependency on every benchmark route | The Benchmark dashboard/API, including own-location comparisons |
| `benchmark_external` | analytics external-peer endpoints; benchmark search/save/refresh and any comparison/history/review/theme/AI-summary request containing a saved peer | Fetching, refreshing, or comparing external competitor peers |
| `databank` | `rag/router.py` write paths | Creating a databank, uploading files, writing crawl sources |
| `crawler` | `rag/router.py` crawl write/preview paths | Website discovery, one-shot scrape, creating/updating a crawl source |
| `verifications` | `channels/router.py` verification write paths | Starting/completing location verification |
| `bulk_edit_csv` | `locations/router.py` bulk upload path | Bulk CSV location updates |
| `ticket_assignment` | inbox/review-issue assignment write paths | Assigning tickets/conversations to teammates |
| `reports` | `reports/router.py` all routes; monthly reports worker | Reports archive/generation/download and automatic monthly generation/email |
| `employee_mentions` | `analytics/staff_router.py` all `/api/v1/staff` routes | Employee registry, mentions, backfill and staff profiles |
| `leads` | `channels/leads.py` all `/api/v1/leads` routes; MCP lead tool | Reading/working captured leads |
| `social_inbox` | non-Google channel connect, Meta OAuth/WhatsApp session, X connect; social inbox MCP tools; `/dashboard/channels/{inbox,whatsapp,instagram,facebook,x}` page gates | Connecting or using WhatsApp/Instagram/Facebook/X social inbox surfaces |
| `review_requests` | analytics review-request + campaign write routes; MCP draft/send tools | Creating/sending/cancelling review requests and campaigns |
| `guard` | `guard/router.py` all routes; `guard-monitor` worker; Guard MCP tools; `/dashboard/guard` page gate | Guard profile monitoring, pending-edit checks, restore requests and photo alerts |
| `brand_protection` | Guard brand routes + brand-only alert access; `guard-brand-scan` worker; Brand Protection MCP tools | Brand profile/keywords/whitelist/scans, fake-listing/lookalike alerts, report guides and evidence packets |
| `integrations_api` | Foodics router authenticated routes; Foodics/order MCP tools | POS (Foodics) integration endpoints and order tools |

`crawler` is Enterprise-only. Migration `20261117120000` sets it false on every
plan, then true on `enterprise`; a per-tenant `features_override` can grant it
for a negotiated deal. Reads (source list, page list, delete) deliberately stay
open so a downgraded tenant can inspect and clean up existing data. The UI
hides the Website card when the flag is off, but the API denial — including the
`X-Entitlement-Denied: crawler` header — is the real gate.

Guard split: `guard` (Growth+) covers profile watching, pending edits, restore
and **media alerts** (foreign-contact-number photo alerts). `brand_protection`
(Enterprise) covers brand scans, fake-branch / lookalike / impersonation
alerts, report guides and evidence packets. Growth's `/guard/alerts` feed is
filtered to `SUSPICIOUS_MEDIA` alerts; brand-only alert types, brand routes
and evidence packets return `403` with `X-Entitlement-Denied: brand_protection`.
The branded scan worker runs the full `scan_brand` for Enterprise and a
media-only sweep for Growth (`scan_guard_media_only`), so photo alerts do not
require the Brand Protection plan. `guard-monitor` skips tenants without
`guard`.

MCP parity: `mcp_server/tooling.py` maps guarded tool names to the same
feature keys (Guard, Brand Protection, social inbox, leads, review requests,
reports, POS/order tools). A denied tool returns a tool error and writes a
`denied` audit row with `error_code=feature_denied`.

The plan limits `max_channels`, `max_messages_per_month`, `max_locations`,
`max_team_members`, `max_regenerations_day` are enforced at those same paths.
A per-tenant `features_override` works for the enforced keys above; for every
other catalog key it persists but has no runtime effect yet.

`ai_replies` is currently a master AI switch, not a review-only flag. Turning
it off disables every budgeted LLM call. The separate `assistant`, `reviews`,
`analytics`, `automation`, `voice`, `voice_replies`, `posts`, `media`,
`social_response_style` and `growth` keys are not independently enforced.

### AI Visibility Research

AI Visibility is available to all plans; there is no plan-specific visibility
gate. Reads require `analytics.view`, and writes require `ai.edit` plus effective
`edit` access to the selected channel.

- Run creation and retry preflight `ai_replies` and the durable wallet balance
  before enqueueing work. The gateway checks again and reserves credit before
  the provider call.
- The LLM purpose is `ai_visibility_research`; spend appears in the existing
  wallet and usage ledger.
- Public web search has no paid provider key. Redis provides query caching,
  tenant/global rate limits, and provider-block cooldowns.
- Create and retry share a durable per-prompt policy: 20 accepted attempts
  in the trailing hour and a 5-second cooldown. An append-only attempt ledger
  survives run deletion; prompt text is locked after research begins, and
  prompt deletion archives rather than erases the policy identity.
- AI Visibility jobs are internal-only; the generic client job API is not an
  alternate enqueue or cancellation path.

Implementation and integrity invariants live in
[`ai-visibility-research.md`](ai-visibility-research.md).

The remaining catalog keys are **catalog-only today**:

`reviews`, `posts`, `media`, `analytics`, `automation`, `voice`,
`assistant`, `social_response_style`, `growth`, `voice_replies`.

The phantom keys (`ai_search`, `ask_sayvors_premium`, `priority_support`,
`sla`) were removed from the catalog and from every plan's features JSONB by
migration `20261114170000`; they are not catalog-only, they do not exist.

Wiring a key means adding `has_feature`/`check_feature` at the write path and a
negative test proving the request is denied with the entitlement header. Do
not hide read-only data, and do not gate shared plumbing (auth, storage,
webhooks) behind a product feature.

The resolver takes the tenant id from the authenticated context, never from a
request body, so a tenant cannot ask for another tenant's plan or override.

## 3. Free trial

`config.TRIAL_CREDIT_CENTS` defaults to `1000` ($10).

`billing/service.grant_trial_credit()` runs inside the signup transaction for
password, Google and Facebook signups, after the user id exists. It:

- writes one `billing_events` row with `kind=plan_grant` and the idempotency
  key `trial:<tenant_id>`;
- increases `users.ai_credit_cents` by the same amount;
- sets `users.plan` to `free-trial` when the user was on `free`;
- creates the `free-trial` subscription if the tenant has none, with
  `period_start = now` and `period_end = now + FREE_TRIAL_DAYS` (default 14
  days); an existing free-trial subscription with missing bounds gets them set.

The unique `(tenant_id, idempotency_key)` index is the duplicate boundary. A
retried signup, a duplicate social callback or a repeated backfill cannot grant
the credit twice. The signup is rolled back if the grant fails, so a tenant is
never created silently without the trial credit.

Migration `20261231290000_mcp_plan_access.py` backfills existing `free-trial`
subscriptions whose `period_end` is NULL from `users.created_at + 14 days`
(one-way data migration; idempotent because it only touches NULL rows). Paid
subscriptions and legacy paid rows without a term are untouched and remain
grandfathered. The trial end is enforced on MCP surfaces through
`access_reason = "trial_ended"`; non-MCP features keep their existing
free-trial plan fallback.

Existing accounts are handled by `scripts/backfill_trial_credits.py`. It is a
dry run by default, skips tenants that already have the trial event or a paid
subscription, and can target one email:

```bash
python -m scripts.backfill_trial_credits --email user@example.com --apply
```

## 4. Wallet and ledger

`users.ai_credit_cents` is the available wallet. It is changed only while the
user row is locked. `billing_events` is the audit trail:

- `plan_grant`, `credit_topup`, `credit_adjust` add credit;
- `ai_usage` rows are holds/settlements for one provider call;
- `balance_resync` is the one-time opening baseline for a tenant that predates
  the ledger.

`billing/ledger.py` reserves before the provider call and settles exactly once
afterward. A crash releases the hold through the reaper. Redis
`ai_balance:{tenant}` is only a cache; deleting it does not change the true
balance. A DB failure returns `503` and the provider call is not made.

## 5. Plan changes

There are two operator paths:

- `POST /api/v1/admin/tenants/{id}/plan` — legacy `free`/`pro` grant that sets
  `users.plan`, writes the wallet/ledger and syncs Redis. It also updates the
  subscription so entitlements and the wallet agree.
- `POST /api/v1/admin/tenants/{id}/grant-plan` — full-catalog plan switch used
  by the admin console and plan-request approvals. It locks the user and
  subscription, updates `users.plan`, and grants the target plan's
  `included_credit_cents` exactly once when the plan actually changes. The
  wallet and a `plan_grant` ledger row move in the same transaction; Redis is
  synced only after commit. A client-generated `idempotency_key` makes retries
  harmless, and reapplying the same plan never grants the included credit again.

Both require an admin session (`require_admin`), are rate-limited, and are
recorded in the admin audit middleware. A customer cannot call either route.
Plan slugs follow the catalog's 40-character contract; migration
`20261128100000` widens `users.plan` to match without changing existing values.

### Admin credit top-up

`POST /api/v1/admin/tenants/{id}/credit` adds AI credit **without changing the
tenant's plan**, so it works for `free-trial` and `enterprise` tenants as well
as the legacy `free`/`pro` rows. It takes `amount_cents`, an optional `note`,
and an optional client-generated `idempotency_key`; the key is the duplicate
boundary, so a double-click or retried request cannot grant twice. The wallet
row is locked, the balance and a `credit_topup` ledger row move in one
transaction, and Redis is resynced afterward. The per-request limit is
$10,000, and repeated grants have no lifetime cap. The form lives in the
tenant's **Billing · AI credit ledger** section in the admin console.

### Tenant lifecycle controls

The console can grant a plan and add manual AI credit. Tenant suspend,
reactivate, export-before-purge and permanent purge controls are implemented
and documented in [`tenant-lifecycle.md`](tenant-lifecycle.md). It does not yet
have a promotion-code system. `TenantSubscription.status = canceled` changes
billing state; it does not block login. The customer deletion route is a 30-day
personal-data anonymization that retains business records, not a tenant purge.

Planned controls and their required safety properties are tracked as AT-1 to
AT-6 in `readiness-report.html#admin-tenant-controls`.

The customer-facing plans page is read-only. There is **no downgrade action**;
the current plan is disabled. Starter/Pro/Growth are disabled until a real
payment provider and webhook exist. Enterprise opens an email to
`it@sayvors.com` rather than pretending to charge a card.

## 6. Payment data

- Full card numbers and CVCs never reach the API. The browser validates the
  number locally and the stub tokenization route receives only brand, last
  four digits, expiry and cardholder name.
- Saved payment methods store brand/last4/expiry, never PAN or CVC.
- OAuth tokens, provider API keys and connection secrets use the credential
  encryption key; they are not stored in plan or billing rows.
- The current charge route is a stub. It moves no money, creates no
  subscription and grants no credit. Enabling real checkout requires a
  provider adapter plus a signature-verified, idempotent webhook.

## 7. Known gaps

1. Real payment checkout and webhook are not implemented.
2. Trial/term expiry enforcement is scoped to MCP (per product decision);
   non-MCP features still resolve the free-trial plan fallback after a lapse.
3. The legacy grant endpoint accepts only `free` and `pro`; full-catalog plan
   changes use `grant-plan` and the plan's `included_credit_cents`.
4. WABA/Meta conversation cost attribution is not tracked per tenant.
5. `features_override` changes are audited by the admin middleware, but there
   is no dedicated per-feature change history table.
6. Legacy paid subscriptions with no `period_end` remain grandfathered active
   until an operator assigns a term.

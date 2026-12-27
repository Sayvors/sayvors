# Plan alignment — Core / Growth / Enterprise

> Tracking checklist for aligning the product plan catalog, entitlements and
> marketing package copy with the three plans in `deck/`.
> Authoritative status lives in `readiness-report.html`; implementation
> reference is `docs/security/plans-and-credits.md`.

## Done

- [x] Feature catalog expanded from 22 to 29 keys:
  `reports`, `employee_mentions`, `social_inbox`, `review_requests`,
  `guard`, `brand_protection`, `integrations_api`.
- [x] `plans.is_public` column + migration `20261231390000_plan_alignment`:
  - Core: 3 locations, $100-equivalent limits, Core feature map.
  - Growth: 5 locations, Core + WhatsApp/social inbox, leads, review requests,
    Guard (profile monitoring + media alerts), messaging/voice.
  - Enterprise: unlimited locations (20-branch sales floor), all 29 features
    including Brand Protection, website crawler and integrations/API.
  - `free-trial` kept active for signup/fallback, Core features, hidden from
    the public catalog.
  - Legacy Starter/Pro stay active + hidden; old Growth subscribers (if any)
    are preserved on a hidden `growth-legacy` plan.
- [x] Public `/api/v1/billing/plans` filtered to `is_public=true`; admin plan
  serializers/UI expose the `Public catalog` flag; tenant plans page lists
  Core / Growth / Enterprise and lets all three raise a plan request.
- [x] Backend gates with `X-Entitlement-Denied`:
  - `reports`: all `/api/v1/reports*` routes + monthly-reports worker skips
    tenants without the feature.
  - `employee_mentions`: all `/api/v1/staff*` routes.
  - `leads`: all `/api/v1/leads*` routes.
  - `guard` + `brand_protection`: Guard router (brand routes Enterprise-only;
    Growth `/guard/alerts` filtered to media alerts), `guard-monitor` worker
    skips non-Guard tenants, brand worker runs full scan for Enterprise and
    `scan_guard_media_only` for Growth Guard-only tenants.
  - `social_inbox`: non-Google channel connect, Meta OAuth/WhatsApp session
    callbacks, X connect.
  - `review_requests`: campaign + review-request write routes.
  - `integrations_api`: Foodics authenticated routes.
- [x] MCP parity in `mcp_server/tooling.py`: Guard, Brand Protection, social
  inbox, leads, review requests, reports and Foodics/order tools enforce the
  same plan keys and audit `feature_denied`.
- [x] Frontend: `feature-labels` EN/AR covers all 29 keys (including the
  previously missing `crawler`/`benchmark_external`); plan gating routes for
  Guard, Reports and social inbox; PlanGate layouts for guard/reports/inbox/
  WhatsApp/Instagram/Facebook/X; `planNames.core` EN/AR.
- [x] Fixed existing `channels/router.py` connect-path import bug
  (`from ...channels.service` → `.service`) exposed by the social gate test.
- [x] Tests: `tests/test_plan_alignment.py` (migration feature maps, public
  catalog filter, each new gate + denial headers, Guard/Brand alert split,
  worker entitlement skips, MCP feature denial; 11 tests). Existing plan gate,
  reports, Guard, staff and MCP suites run green.
- [x] Docs: `docs/security/plans-and-credits.md` updated for 29 keys,
  19 enforced keys, Core/Growth/Enterprise and `is_public`; checklist added to
  `readiness-report.html`.

## Still open / needs product decision

- [ ] Freeze prices, included AI credit, channels/messages/team/regen/campaign/
      research/X limits for Core/Growth/Enterprise (currently Core copies old
      Pro numbers with 3 locations; Growth keeps $500 limits with 5 locations;
      Enterprise keeps custom pricing).
- [ ] Decide whether "Review requests after order or payment" stays in deck
      copy or gets built: review requests exist, but there is **no order/payment
      trigger** yet (Foodics order events are cached only). Building it needs
      an opt-in tenant setting + approved WhatsApp template or 24h-window rule.
- [ ] Define "Advanced integrations and API" precisely. Current
      `integrations_api` gates Foodics POS/order surfaces and `crawler` gates
      website crawling; MCP remains available on all active plans per prior
      product decision. No public API-key product exists.
- [ ] Growth UI for media-only Guard alerts: backend now exposes only
      `SUSPICIOUS_MEDIA` alerts without Brand Protection, but the Guard page's
      Brand Protection tab/component still expects the brand overview route
      (403 for Growth). Split a dedicated Growth alerts view or degrade the
      brand tab gracefully.
- [ ] Hide/guard Staff tab + Team staff manager UI when `employee_mentions` is
      off (API already returns 403).
- [ ] Trial/term expiry for non-MCP features: lapsed free trials still fall
      back to `free-trial` plan features (existing known gap); only MCP cuts
      off on expiry.
- [ ] Self-serve plan purchasing: Core/Growth requests currently go through
      the billing plan-request queue; online card checkout is still stubbed.
- [ ] Optional: gate remaining catalog-only keys (`reviews`, `posts`, `media`,
      `analytics`, `automation`, `voice`, `voice_replies`, `assistant`,
      `social_response_style`, `growth`) or stop displaying them as tier
      entitlements.

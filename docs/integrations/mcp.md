# MCP Connector (AI connections)

How Sayvors exposes a business's data to MCP clients (Meta Muse, ChatGPT,
Claude, Gemini, Alexa+, shortcuts, anything speaking the Model Context
Protocol): what authenticates it, what it can do, and what it deliberately
cannot.

Implementation: `app/modules/mcp_server/` (`server.py`, `auth.py`,
`oauth.py`, `tokens_router.py`, `models.py`).

## Endpoint

- `POST /api/v1/mcp` - Streamable HTTP transport (stateless, JSON responses),
  served by the MCP Python SDK (`MCPServer`) mounted into the FastAPI app.
- `/api/v1/mcp` and `/api/v1/mcp/` are treated identically by
  `McpPathAliasMiddleware` so a POST never hits a 307 redirect that could drop
  method, body or Authorization.
- Public documentation page: `GET /api/v1/mcp/docs` (the URL submitted to
  connector directories).
- Mounted ASGI app: FastAPI does not run a mounted app's lifespan, so the API's
  own lifespan enters the MCP session manager (`session_lifespan()`).

## Authentication

### OAuth 2.1 account linking (recommended; Meta Muse / directory clients)

Discovery (public):

- `GET /.well-known/oauth-protected-resource` and
  `GET /.well-known/oauth-protected-resource/api/v1/mcp` -> `{resource,
  authorization_servers, bearer_methods_supported, scopes_supported,
  resource_documentation}`.
- `GET /.well-known/oauth-authorization-server` -> issuer + endpoints,
  `code_challenge_methods_supported: ["S256"]`, auth methods `none`,
  `client_secret_basic`, `client_secret_post`.
- Every 401 from the MCP app sends
  `WWW-Authenticate: Bearer realm="sayvors-mcp", resource_metadata="<base>/.well-known/oauth-protected-resource/api/v1/mcp"`.

Flow (`/api/v1/mcp/oauth/*`):

1. `POST /oauth/register` - Dynamic Client Registration (RFC 7591). Accepts
   exact redirect URIs: HTTPS, or HTTP on localhost/127.0.0.1/[::1] for native
   clients; no fragments/credentials; max 10. Public clients (`none`) use PKCE
   only; confidential clients receive `client_secret` once (hash stored).
2. `GET /oauth/authorize` - validates client, exact redirect URI, PKCE S256 and
   any subset of the four supported scopes (`sayvors:read` is the default when
   `scope` is omitted); redirects the browser to the Sayvors web consent page at
   `<FRONTEND_URL>/mcp/authorize`. Invalid client/redirect is a direct 400;
   later errors redirect back to the registered URI with `error` and `iss`.
3. Consent page (`apps/web/app/mcp/authorize`) - requires the workspace owner
   (team members are refused with 403); shows the client name, requested scopes (EN/AR
   copy from `lib/mcp-scopes.ts`) and the owned channels/locations picker.
   `GET /oauth/authorize/info` returns the validated consent details including
   `scopes` and owned `channels`; `POST /oauth/authorize/decision` records
   allow/deny (cookie + CSRF). Allow accepts optional `channel_scope` (owned
   channel ids; omitted/empty = all locations; unknown ids are rejected) and
   creates a 5-minute single-use code bound to `client_id`, exact
   `redirect_uri`, PKCE challenge, tenant/user, resource, granted scopes and
   `channel_scope`; redirect carries `code`, `state`, `iss`.
4. `POST /oauth/token` (CSRF-exempt; client auth + PKCE) - exchanges a code for
   an opaque `svo_at_...` access token (1 hour) and rotating `svo_rt_...`
   refresh token (30 days). The connection stores `channel_scope`; refresh
   keeps it and auth resolves it from the connection on every request. Refresh
   rotation is an atomic compare-and-set on the old token hash: two concurrent
   refreshes with the same token produce one winner, and the loser gets
   `invalid_grant` without overwriting the stored token. Old refresh tokens
   fail. Responses are `Cache-Control: no-store`.
5. `POST /oauth/revoke` - RFC 7009 (always 200); client must authenticate.
6. Browser management (cookie + CSRF, owner-only): `GET /oauth/connections`
   lists active OAuth grants (including `channel_scope`);
   `DELETE /oauth/connections/{id}` revokes the connection and its access
   tokens immediately. Shown in Settings -> Connections for the workspace
   owner only; team members do not see the Connections tab.

### Connection management is owner-only

Every MCP management endpoint uses `require_owner` (`team/context.py`), not a
delegable role permission:

`GET/POST/DELETE /api/v1/mcp/tokens*`, `GET /api/v1/mcp/scope-options`,
`GET /api/v1/mcp/usage`, `GET/PUT /api/v1/mcp/settings`,
`GET /api/v1/mcp/oauth/connections`, `DELETE /api/v1/mcp/oauth/connections/{id}`,
`GET /api/v1/mcp/oauth/authorize/info` and
`POST /api/v1/mcp/oauth/authorize/decision`.

Team members (including default Admin and Branch Manager roles, even with
`settings.view`/`settings.edit`) receive 403 `Workspace owner access required`
and Settings hides the Connections tab for non-owners. Team members can still
use the normal approvals queue for MCP action requests according to their
inbox/branch permissions.

### Plan access and expiry (all active plans included)

MCP is included on **every active plan** — Free Trial, Starter, Pro, Growth,
Enterprise and custom/promo plans — with no plan-tier upsell. Per-tool limits
still apply (AI credits, AI-visibility quick/deep research quotas, Pro
`benchmark_external` competitor tools, local-rank monthly cap, rate limits).

`McpAuthMiddleware` checks `mcp_server/access.check_mcp_access()` after token
resolution using one DB session; OAuth consent/token/refresh, PAT creation and
MCP approval execution check the same live state. Lapsed paid terms (after the
configured grace), ended free trials, expired subscriptions and inactive plans
receive **403 `plan_inactive`** (503 if verification fails, fail closed) before
any tool runs. The response includes `error`, `reason` and a readable
`message`, and no `WWW-Authenticate` challenge so OAuth clients do not loop.

- Free trials now store explicit `period_start`/`period_end` (`FREE_TRIAL_DAYS`,
  default 14) at signup; migration `20261231290000_mcp_plan_access.py` backfills
  existing trial rows from `users.created_at`. Trials have no paid grace.
- Legacy paid subscriptions without `period_end` remain grandfathered active.
- Existing PAT/OAuth credentials are not revoked on expiry; the owner can still
  list/revoke them and inspect `GET /api/v1/mcp/access`. Renewal restores access
  immediately. New token creation and consent/token exchange are blocked while
  inactive.
- Settings → Connections shows an EN/AR inactive-plan banner and disables
  creating connections; the OAuth consent screen shows a localized plan-inactive
  message.
- Other pipelines (Google/review ingestion/reply, posting, general AI features)
  retain their existing entitlement/fallback behavior; only MCP surfaces are
  gated by this access state.

### Scopes

The credential layer supports four scopes (`constants.py`):

| Scope | Grants | Current use |
|---|---|---|
| `sayvors:read` | Read-only tools | Default; advertised in OAuth discovery; 67 read-only tools |
| `sayvors:draft` | Create drafts / approval requests inside Sayvors (no external effect) | Advertised in OAuth discovery; 7 draft tools (Phase 2) |
| `sayvors:write` | Routine internal ticket writes + cancel own pending draft + Guard monitoring and Brand Protection actions | Advertised in OAuth discovery; 13 write tools |
| `sayvors:publish` | Request publish/send/moderation/report/profile-update actions (human approval required in Sayvors; approval executes through existing pipelines) | Advertised in OAuth discovery; 26 request-only tools |

- OAuth discovery (`scopes_supported`) advertises all four scopes. The
  authorize/token endpoints accept any subset of the four supported scopes,
  deduped in canonical order and validated strictly (unknown scopes return
  `invalid_scope` / `invalid_client_metadata`). Existing grants remain
  `sayvors:read`; DCR default stays read-only so clients opt in explicitly.
- PATs (`POST /api/v1/mcp/tokens`) accept an optional `scopes` list, default
  and fallback `sayvors:read`; responses echo `scopes`. Stored values with
  unknown tokens never widen access (unknown tokens are ignored). PAT creation
  also accepts `auto_pilot: true` (the Settings → Connections "Grant all
  permissions + turn on Auto Pilot" checkbox): it grants all four scopes and
  enables every workspace Auto Pilot feature area in the same commit.
- Missing scope is refused at the tool wrapper with an MCP tool error before
  any data is read. `sayvors:read` is the only implicitly available scope for
  direct in-process tool callers; broader scopes must be explicitly granted.

### Location-scoped tokens (agencies / per-branch setups)

An optional `channel_scope` list of owned channel ids restricts one PAT or
OAuth connection to those locations/channels. `NULL`/empty means all locations
(legacy and default behaviour: existing tokens are unchanged).

- **Models:** `channel_scope` JSON lives on `mcp_tokens`,
  `mcp_oauth_codes` (carried from consent to token exchange) and
  `mcp_oauth_connections`; `mcp_approval_requests` snapshots the creator's
  scope in `requester_channel_scope`. Migration
  `20261231280000_mcp_channel_scope.py` adds the nullable columns idempotently.
- **Validation:** `POST /api/v1/mcp/tokens` accepts `channel_scope` (max 100
  unique ids); every id must belong to the caller's workspace or the request
  is rejected with 400. `GET /api/v1/mcp/scope-options` returns owned channels
  for the Settings → Connections token form (EN/AR branch picker). OAuth
  `authorize/info` returns owned `channels`; the consent page posts the
  selection as `channel_scope` and invalid/cross-tenant ids return 400.
- **Auth:** `McpAuthMiddleware` resolves the PAT row / OAuth connection scope
  into a context variable (`channel_scope=None` = unrestricted, otherwise a
  frozenset). Corrupt stored scope fails closed (empty set = no access).
- **Wrapper policy:** the guarded tool wrapper denies any tool not in the
  explicit `SCOPED_TOOL_NAMES` allowlist with `location_scope_denied` when the
  credential is restricted (audited in `mcp_tool_calls`). Allowlisted tools
  filter SQL and explicit location/channel arguments through the shared
  scope helpers (`resolve_google_channel`/`resolve_channel` return None for
  out-of-scope ids; facts/team/locations/exports are filtered).
- **Scope-aware surface:** locations, integrations (Meta/Foodics hidden),
  location context/health, services, today brief, business overview/facts,
  reviews/read models, tickets, inbox/conversations/leads, social
  comments/mentions/posts, local rank, Guard status/changes/actions, Google
  live posts/profile/media/attributes/verification/service items/action
  links/performance, AI-visibility overview/runs/scan requests,
  benchmark compare, competitor report/changes/refresh, reports list/detail,
  review-activity drafts/requests, ticket writes, report trigger and all
  approval-gated Google/review/social/post request tools. Workspace-wide
  tools (team, alerts, automations, Foodics, message templates, category
  search) are denied for restricted tokens rather than leaking cross-branch
  data. Global read tools that cannot be reasonably filtered reject or
  require an allowed `location_id` (e.g. Guard performance history).
  Competitor/bench tables have no channel column: saved peer/bench rows are
  shown only when the scope includes at least one Google location, and
  explicit location arguments still resolve through the scope allowlist.
- **Resources:** `sayvors://facts`, locations, today-brief, reviews, social
  inbox, reports, Guard changes, rank-grid/latest and approvals are filtered;
  workspace-wide `sayvors://guard/performance` is refused for restricted
  tokens; skills/links/help remain static.
- **Approvals/executor:** requests created by a scoped tool snapshot the
  requester scope; the executor refuses execution if the target channel is
  outside that snapshot (even if the row target or credential later
  changes). Cancellation and Guard/review/branch actions re-check scope too.
- **Pipelines unaffected:** Google OAuth/connection, location sync, review
  ingestion/reply pipelines and posting pipelines still run at workspace
  level; only what this MCP credential can read/request is narrowed.

- Planned draft/write/publish tools and approval queue:
  `docs/plans/2026-12-17-mcp-tool-catalog-expansion.md`.

Every access code and token is stored as a SHA-256 hash, never plaintext.
Migrations `20261229120000_mcp_oauth.py`,
`20261231120000_mcp_scopes_and_audit.py`,
`20261231180000_mcp_approvals.py`,
`20261231200000_mcp_action_execution.py`,
`20261231280000_mcp_channel_scope.py`,
`20261231290000_mcp_plan_access.py` and
`20261231295000_mcp_chart_artifacts.py`.

### Personal access tokens (custom connectors / CLI / Siri shortcuts)

- Per-tenant tokens created in Settings -> Connections
  (`/api/v1/mcp/tokens`): one per connector, named by the tenant. Tokens
  default to `sayvors:read`; `scopes` is optional and additive.
  `channel_scope` optionally selects owned locations/channels; leaving it
  omitted keeps all locations. Settings shows an EN/AR location picker per
  new token and displays each token's scope.
- Raw `svm_...` value shown once; only SHA-256 hash + prefix stored. Revoking
  takes effect on the next request. Max 20 active tokens per tenant.
- `Authorization: Bearer svm_...` works with every MCP client that lets you
  set a bearer/API-key header.
- Tenant scope: `McpAuthMiddleware` resolves PAT or OAuth access token to
  `tenant_id` + scopes and puts them in context vars; tools read the tenant
  ONLY from that context, never from a tool argument. A missing/unknown/
  revoked token or auth-store failure is a 401, never a 500.
- The MCP endpoint and OAuth machine endpoints (`register`, `token`, `revoke`)
  are CSRF-exempt because they authenticate by Bearer/code/client secret, not
  cookies. `/api/v1/mcp/tokens`, `/oauth/connections` and `/oauth/authorize/decision`
  remain cookie APIs with CSRF protection.
- Usage visibility (owner-only): `GET /api/v1/mcp/usage?days=1..90`
  aggregates `mcp_tool_calls` for the caller's tenant only into summary,
  per-credential rows (label, prefix, scopes, active/revoked, calls/ok/denied/
  errors/avg latency/last call), top tools with avg latency, and recent non-ok
  calls. Settings → Connections renders a compact MCP usage section (summary
  tiles, per-connection table, top tools). Platform operators get
  `GET /api/v1/admin/mcp/usage?days=1..90&tenant_limit=1..200`, shown in
  Admin → Usage → MCP connections (calls/failures/latency, top credentials by
  tenant, top tools). Both queries are bounded to 90 days and fixed row caps;
  `mcp_tool_calls`, `mcp_approval_requests` and `mcp_approval_events` are
  covered by tenant export/purge and retention pruning.

## Read tools (`sayvors:read`, 67 tools)

Read tools cannot mutate data. Draft, write and approval-gated publish tools
are separate scopes described below; no external publish/send runs from an MCP
call without a human approval in Sayvors. There are **67 read-only tools** across fifteen
modules under `mcp_server/tools/` (`overview.py`, `locations.py`,
`reviews.py`, `inbox.py`, `social.py`, `insights.py`, `foodics.py`,
`guard.py`, `brand_protection.py`, `google_live.py`, `competitors.py`,
`google_place_actions.py`, `local_rank.py`, `ai_visibility.py`, `charts.py`):

**Visualization**
- `sayvors_create_chart` - server-rendered professional PNG chart (line, bar,
  stacked bar, area, scatter, pie/donut, heatmap, KPI; `auto` picks by data
  shape) returned as MCP `image/png` content plus Markdown/table fallback,
  deep link and short-lived signed URL. Call automatically for trends,
  comparisons, distributions and rankings even when the user did not ask for a
  chart. Uses curated authoritative datasets (`google_performance`,
  `reviews_over_time`, `review_sentiment`, `tickets_by_status`,
  `location_comparison`, `local_rank_grid`) or bounded ad-hoc `data`
  (`labels`+`series`, `columns`+`rows`, scatter `points`, heatmap `matrix`).
  chart measures live `review_insights` with the same filters as
  `sayvors_reviews_summary` so totals match; `google_performance` renders
  unsynced days as gaps (`None`) and labels the synced-through date/pending
  days instead of fake zeros; `location_comparison` marks unverified locations;
  an all-unranked local-rank run explains the keyword/status/failed points.
  Deterministic Sayvors house styling; no LLM/credit spend; no arbitrary
  HTML/CSS/JS; artifacts are private, tenant-capped (1000) and expire after 30
  days via retention cleanup. Does not chart a single number or plain list.

**Overview**
- `sayvors_business_facts` - full working facts summary (identity, contact, services, locations/hours, team/intake) with `_As of_` timestamp; accepts one topic slice or `all`. Workspaces that connected Google before filling their profile fall back to Google account/location name and contact details; the empty-state names the exact fix steps.
- `sayvors_business_overview` - all-time/recent review totals, rating, replies, open/overdue tickets, per-location table
- `sayvors_list_locations` - Google locations with ids, status, Foodics branch mapping, connected-channel summary
- `sayvors_list_reviews` - reviews with location/rating/reply/sentiment/topic/text filters, cursor pagination
- `sayvors_reviews_summary` - volume, rating, reply rate, sentiment, topics/problems vs prior period
- `sayvors_list_tickets` - tickets with status, severity, SLA, channel, overdue filter, cursor
- `sayvors_list_reports` - archived monthly reports with month/location filter and report ids

**Locations, integrations, daily operations**
- `sayvors_list_integrations` - channels across platforms, Meta connections/assets, Foodics status
- `sayvors_get_location_context` - one branch: facts, verification, channels, Foodics, services, automation, review themes
- `sayvors_location_health` - verification state, poll/review freshness, cached pending/rejected Google edits, metrics date, failed posts
- `sayvors_list_services` - declared services with id/category/offered/source/description plus optional undeclared Google catalogue suggestions
- `sayvors_today_brief` - new reviews, unanswered <=3★, pending/failed replies, tickets, review complaints, waiting chats, failed sends, alerts
- `sayvors_list_alerts` - recent notifications (unread filter)
- `sayvors_list_team` - owner + team members, roles, status, branch override counts (emails masked)
- `sayvors_list_automations` - read-only Google auto-reply / IG / FB / X autopilot settings

**Reviews, growth and recovery**
- `sayvors_get_review` - full text, meaning, stored reply, linked review issue, handoff state
- `sayvors_review_topics` - recurring topics/problems, sentiment split, prior-period delta, example snippets
- `sayvors_list_review_replies` - approval queue/history with draft snippet, errors, cursor
- `sayvors_review_growth` - request funnel (sent/delivered/clicked/reviewed/failed/opted-out) by channel, trigger, location; campaigns
- `sayvors_list_review_requests` - recent sends, status, masked contact, campaign, attribution, errors
- `sayvors_list_review_issues` - classified review complaints/tickets, priority, handoff state

**Inbox, leads, templates**
- `sayvors_inbox_summary` - daily-rollup volume, pooled FRT, unresolved snapshot, comments, mentions, leads pipeline
- `sayvors_list_conversations` - threads with unread/mode/assignee/priority, masked contact, preview, cursor
- `sayvors_get_conversation` - recent decrypted messages (bounded), stored summary, linked lead/ticket, 24h reply-window state
- `sayvors_list_leads` - ticket identity, stage, category, priority, next action, masked contact, cursor
- `sayvors_list_message_templates` - WhatsApp template status/category/variables/preview
- `sayvors_get_ticket` - full ticket: decrypted body (bounded), SLA, assignment, resolution note

**Social, performance, insights, reports**
- `sayvors_social_overview` - accounts, followers, message/comment/mention volume, waiting threads, leads (stored data only)
- `sayvors_list_posts` - Google posts from DB; Instagram/Facebook cached live Graph read; X excluded (paid API)
- `sayvors_list_comments` - stored IG/FB comments with sentiment, decision/action, hidden state
- `sayvors_list_mentions` - stored X mentions with decision, action, draft, mention id
- `sayvors_google_performance` - impressions/clicks/calls/directions vs prior window + top search keywords
- `sayvors_compare_benchmark` - own locations vs saved bench peers from stored snapshots/monthly rollups (no live Places fetch)
- `sayvors_ai_visibility` - Sayvors grounded public-web research overview; explicitly **not** direct ChatGPT/Gemini/Perplexity measurement
- `sayvors_get_report` - stored report snapshot summary, health/reviews/messaging/tickets/POS blocks, next steps

**Foodics / POS**
- `sayvors_foodics_summary` - today/yesterday orders/revenue, live queue, window totals, new customers, out-of-stock items, top items, peak hours
- `sayvors_foodics_menu` - synced products with price/currency/stock/category, name search
- `sayvors_foodics_branches` - synced branch links and Sayvors location mappings
- `sayvors_order_lookup` - one cached order by id/reference/number (no customer phone/id)
- `sayvors_order_context` - bounded candidate orders around a review/ticket (branch+time caveat), contact hash, or branch window

**Sayvors Guard (stored snapshots only; no live Google call)**
- `sayvors_guard_status` - per-location monitoring status, last/next check, open changes, last error and latest 7-day performance summary
- `sayvors_guard_performance_history` - persisted daily Google performance trend (map/search views, calls, website clicks, directions) for one location or all locations
- `sayvors_list_guard_changes` - bounded field-level GBP change history (window/field/location filters) with previous/current values and restore eligibility

**Sayvors Guard Brand Protection (workspace-wide; denied to location-scoped credentials)**
- `sayvors_guard_brand_profile` - full editable brand profile: brand name, alert email, schedule, website-scan toggle, countries, official/approved domains, keywords and official branches
- `sayvors_guard_brand_status` - brand profile summary, open alerts by category, last scan result/error and next scheduled scan
- `sayvors_guard_brand_alerts` - Brand Protection alerts (fake listings, unauthorized edits, lookalike domains, impersonation/agent websites) with optional `alert_type`, `status`, `limit`, `offset`
- `sayvors_guard_brand_scans` - recent scan history (queries, candidates, website counts, new alerts, errors)
- `sayvors_guard_brand_scan` - one scan with full alert evidence, changes and signals
- `sayvors_guard_alert_report_guide` - copy-ready Google Business Redressal complaint guide for listing/edit alerts, or Safe Browsing + registrar abuse guidance for website alerts

Website alerts carry deterministic evidence in `detected_value` (signals, `rule_version`, `rules`, RDAP registrar/abuse email/domain age, DNS/TLS/Web Risk summaries) and scan details include `website_review` (suppressed candidates with reasons or shadow-mode findings) plus `candidate_log` (bounded per-candidate verdicts for locations and websites: official, alert, suppressed, not suspicious, approved partner, not brand).

**Live Google Business Profile reads (P2 parity)**
- `sayvors_google_profile` - live GBP fields for one owned location (readMask profile, hours, categories, address, service area, links, services)
- `sayvors_google_attributes` - live consumer-visible attribute values + edit status plus available attribute metadata (id/type/display name/options)
- `sayvors_google_verification` - live Voice of Merchant state, verification requests and optional eligible verification methods
- `sayvors_google_pending_edits` - live per-section edit lifecycle (pending/accepted/rejected/Google-updated) with rejection reasons and consumer-visible values; uses the budgeted/cached `locations.google_status.snapshot` quota mediator
- `sayvors_search_google_categories` - Google category catalog search with optional country code derived from an owned location
- `sayvors_list_google_media` - live gallery media (resource name, category, format, created, description; optional category filter)
- `sayvors_google_service_items` - live Google `serviceItems` published for one location
- `sayvors_list_google_action_links` - live My Business Place Actions links (type/URI/preferred/disabled/editable/provider/updated) with optional action-type filter
- `sayvors_list_google_action_types` - live available place-action type metadata for a location or region (localized display names)
- `sayvors_list_google_posts_live` - live Google localPosts table (name/type/state/summary/CTA/offer/event/dates) newest first
- `sayvors_google_performance_live` - live Google Performance API trailing-window totals (map/search views, website clicks, calls, directions)

**Local rank grid + AI visibility research (P1 visibility parity)**
- `sayvors_local_rank_latest` - latest stored geo-grid rank scan for one location or workspace with average rank, top-3/found shares and compact rank grid; `sayvors://rank-grid/latest` resource is also available
- `sayvors_list_local_rank_runs` - recent stored rank-grid runs with location/keyword/grid/status filters and monthly request usage
- `sayvors_request_local_rank_scan` - approval-gated paid geo-grid scan request; owner/grid/keyword validated, monthly request cap checked at request and execution, Auto Pilot feature `local_rank_scans`
- `sayvors_list_ai_visibility_runs` - stored AI-visibility research runs for a location with status/prompt filters and outcome flags
- `sayvors_get_ai_visibility_run` - one run detail: answer excerpt, validation status, evidence coverage, competitor mentions, claims, suggested actions and bounded source table
- `sayvors_request_ai_visibility_scan` - approval-gated AI-visibility research request (prompt text or prompt id, quick/deep); feature/entitlement, monthly research quota and AI credit balance are re-checked at execution; Auto Pilot feature `ai_visibility_scans`

**Competitors (stored Google Places snapshots; no live Places call)**
- `sayvors_competitor_report` - saved nearby external peers with source/category/radius/fetched/stale provenance, cohort medians/deltas and per-peer movement (including hours and photo counts); Pro `benchmark_external` gated and returns a clear dormant message when `GOOGLE_PLACES_API_KEY` is absent
- `sayvors_list_competitor_changes` - stored competitor field-change audit rows (rating, reviews, name, category, address) detected on approved Places refreshes, filterable by place id and lookback days

Tools return compact markdown with `as_of`, open their own short DB session,
bound arguments (row limits 1-100, date windows 1-365 days, per-location
tables <=25 rows), and mask customer contact identifiers in list output
(`sayvors_get_conversation` is the one bounded exception for reading the
thread selected by id). Stored-data read tools make no external provider calls
except `sayvors_list_posts` for Instagram/Facebook (cached Graph provider read,
`igcache`, short TTL, visible provider error). The live Google read tools call
Google directly for the resolved owned active channel (token refresh persisted
through the existing client persister; errors returned visibly, never as empty
results); `sayvors_google_pending_edits` goes through the same budget/cache
mediator as the Locations page. Guard read tools only read stored
snapshots/changes; the write tool `sayvors_check_guard_now` performs live
Google Business Profile reads (no Google writes) under the shared 30/hour
manual-check limit.

## Draft tools and approval queue (`sayvors:draft`, Phase 2)

Seven `register_draft_tool` tools create drafts/approval requests but can
never send, publish, spend or approve themselves:

| Tool | Behavior |
|---|---|
| `sayvors_draft_review_reply` | Runs the existing review-reply generator and saves a `ReviewReply(status="pending_approval")` in the existing Outbox; returns the pending draft (existing pending draft returned idempotently). No duplicate `McpApprovalRequest`. |
| `sayvors_draft_dm_reply` | Grounded template from thread context/business facts in EN/AR; creates `dm_reply` approval request; warns when the WhatsApp/IG/FB 24h window is closed. |
| `sayvors_draft_comment_reply` | Draft reply to a stored inbound IG/FB comment; `comment_reply` approval request. |
| `sayvors_draft_mention_reply` | Draft <=280 char X reply to a stored mention; `mention_reply` approval request; does not mutate `XMention`. |
| `sayvors_draft_review_request` | Compliant WhatsApp/email/SMS ask containing the public Google review URL (or approved template with URL appended); compliance gate blocks incentive/rating-gating/quota wording; `review_request` approval request. |
| `sayvors_draft_content_calendar` | Dated 1-30 day multi-channel planning calendar grounded in services, branch and recent positive review themes; `content_calendar` approval request. |
| `sayvors_draft_campaign_pack` | One brief -> GBP offer copy, IG/FB caption, 15s reel script, WhatsApp template suggestion, email copy; `campaign_pack` approval request. |

Storage and security:
- `mcp_approval_requests` stores the draft payload (text, sections,
  citations, warnings, reviewer note) encrypted via the existing content
  encryption helper; `target` holds only non-sensitive ids/keys. Append-only
  `mcp_approval_events` records `created`, `edited`, `approved`, `rejected`
  transitions with actor kind/id; queued/running lifecycle events are appended
  by the async worker.
- All draft tools require `sayvors:draft` (audited like read tools; rate
  limit 20/min per credential, fail closed). Every approval request accepts an
  optional `idempotency_key` (max 80 chars, unique per tenant; replays return
  the existing draft; reuse for a different kind/target is rejected).
  Independently of the client key, server-side dedupe fingerprints
  (kind/target/payload/execution kind/scope) return an existing **active**
  (pending/approved/queued/executing) request for keyless calls instead of
  inserting a duplicate approval row; terminal rows stop matching so a
  legitimate later repeat still creates a fresh request. Explicit distinct
  idempotency keys keep their caller-controlled behavior. Review replies are
  inherently idempotent: one pending reply per review.
- Browser API (`/api/v1/mcp/approvals`, cookie + CSRF; MCP credentials cannot
  call it):
  - `GET /api/v1/mcp/approvals?status=&kind=&limit=&cursor=` - tenant-scoped
    decrypted drafts visible to the member's branches (`inbox.view`).
    `status` accepts exact states (`pending`, `approved`, `queued`,
    `executing`, `executed`, `failed`, `rejected`, `cancelled`) plus
    `decided` for the Approved tab's post-approval lifecycle
    (`approved`/`queued`/`executing`/`executed`/`failed`).
  - `POST /api/v1/mcp/approvals/{id}/decision` - body
    `{decision: "approve"|"reject", note?, text?}`. Per-kind permission and
    branch edit access are enforced: DM reply `inbox.reply`; comment/mention
    reply `channels.edit`; review request `reviews.reply`; content calendar /
    campaign pack `posts.publish`. Single-text drafts may be edited on
    approval; packs cannot. Repeated identical decisions are idempotent;
    conflicting ones return 409. Phase 2 drafts have `execution_kind` NULL and
    never execute (`executed: false` in the response). Phase 3 action requests
    with `execution_kind` set become `queued` and return immediately
    (`queued: true, executed: false`) while the durable `mcp.execute_action`
    job runs on the unified jobs worker.
  - `GET /api/v1/mcp/approvals/{id}/events` - bounded transition trail
    (`created`, `edited`, `approved`, `queued`, `auto_approved`, `executing`,
    `requeued`, `executed`, `failed`, `rejected`, `cancelled`).
- UI: `/dashboard/approvals` (sidebar -> Advanced -> Approvals) lists
  pending/approved/rejected/all drafts, edits single-text drafts, records
  decisions with an optional note, marks executable requests "Approve & execute"
  and shows queued/running/completed statuses. The Approved tab includes the
  full post-approval lifecycle and polls every 2s while a request is
  `queued` or `executing`; completed results and failures stay visible.
  Review reply drafts stay in `/dashboard/outbox`.
- Retention: terminal approval requests
  (approved/executed/rejected/cancelled/failed) older than 365 days are pruned
  with their events (`retention.cleanup_mcp_approval_requests`); pending,
  queued and executing requests are never pruned by retention.
- Settings -> Connections token creation has opt-in "Allow preparing drafts",
  "Allow ticket actions" and "Allow publish requests" checkboxes
  (`sayvors:draft`, `sayvors:write`, `sayvors:publish`); default tokens stay
  read-only. The consent page renders requested scopes dynamically in EN/AR.

### Tool wrapper (`tooling.py` + `tools/`)

All tools are declared in `mcp_server/tools/*.py` and registered via
`register_read_tool`; `server.py` is the composition root and re-exports the
original seven functions. Every registration passes through one guard:

- **Scope check** - required scope must be in the request's scopes
  (`sayvors:read` for read tools, `sayvors:draft` for drafts, `sayvors:write`
  for ticket writes, `sayvors:publish` for action requests); missing scope
  returns an MCP tool error (no data).
- **Per-credential rate limits** - Redis sliding windows keyed by credential
  (PAT id / OAuth connection id, or `direct:<tenant>` for in-process calls):
  reads 60/min + 600/hour (fail open if Redis unavailable because bounded and
  read-only); draft/write/publish use 20/30/10 per minute and fail closed.
- **Audit** - every call writes one `mcp_tool_calls` row: tenant, credential
  kind/id/client, tool, scope, redacted argument summary (ids/filters/limits
  only; strings capped at 120 chars), status (`ok|denied|error`), duration,
  result size, error code. Read-call audit is best-effort: an audit store
  failure logs a warning and never fails the read. Rows are tenant-scoped so
  workspace export/purge includes them, and retention prunes rows older than
  90 days (`retention.cleanup_mcp_tool_calls`).
- **Output cap** - responses over 20,000 chars are truncated with an explicit
  note telling the client to narrow filters. Existing tool outputs are far
  below the cap and unchanged.
- **Annotations** - every read tool carries `readOnlyHint: true`,
  `destructiveHint: false` in MCP `tools/list`.
- **Helpers for later phases** - `encode_cursor` / `decode_cursor` (opaque
  keyset cursors, tamper-rejecting), `escape_cell` (strips control chars and
  table separators) and `guarded` (unit-testable wrapper used by
  `register_draft_tool`, `register_write_tool` and
  `register_publish_request_tool`). Phase 1 list tools use the cursor helpers
  on reviews, replies, requests, issues, conversations, leads, tickets,
  comments, mentions, and Google posts.

## Action tools and approved execution (`sayvors:write` / `sayvors:publish`, Phase 3)

**Routine writes (`sayvors:write`, direct internal effects only):**

| Tool | Behavior |
|---|---|
| `sayvors_open_ticket` | Opens a `Ticket` via `tickets.service.open_ticket`; idempotent by `source_ref`/`idempotency_key`; returns existing ticket on replay. |
| `sayvors_assign_ticket` | Assigns an open/acknowledged ticket to a workspace member (id or email) and optionally acknowledges it; validates assignee membership. |
| `sayvors_resolve_ticket` | Marks a ticket resolved with a bounded resolution note; idempotent when already resolved; rejects dismissed tickets. |
| `sayvors_cancel_draft` | Cancels one pending `mcp_approval_requests` row for this tenant and appends a `cancelled` event; non-pending rows are immutable. |
| `sayvors_monitor_location` | Enables or pauses Sayvors Guard twice-daily monitoring for one Google location. |
| `sayvors_check_guard_now` | Captures one live Guard snapshot now (`source="mcp"`), records field-level changes/notifications and shares the workspace limit of 30 manual checks/hour (fail-closed). |
| `sayvors_acknowledge_guard_changes` | Marks 1-100 tenant-scoped Guard changes as acknowledged; history and restore eligibility are preserved. |
| `sayvors_update_guard_brand_profile` | Updates Brand Protection profile: brand name, alert email, official/approved domains, `region_codes` (`WORLDWIDE` = worldwide), `scan_enabled`, `website_scan_enabled`, `scan_interval_hours`. |
| `sayvors_add_guard_brand_keyword` | Adds an extra Brand Protection search alias/keyword (the brand name is always searched). |
| `sayvors_remove_guard_brand_keyword` | Removes an extra Brand Protection search alias/keyword by id. |
| `sayvors_run_guard_brand_scan` | Runs one manual Brand Protection scan now (Google listings + websites, `source="mcp"`); shares the workspace limit of 10 scans/hour (fail-closed). |
| `sayvors_update_guard_alert_status` | Marks one Brand Protection alert `REPORTED`, `RESOLVED` or `IGNORED` with an optional note. |
| `sayvors_whitelist_guard_alert` | Marks one fake-listing or website alert as an official branch / approved partner website and ignores future alerts for it. |

**Approval-gated action requests (`sayvors:publish`, request-only):**

| Tool | After human approval, executor runs |
|---|---|
| `sayvors_request_review_reply_publish` | Google reply publish (`GoogleReviewsClient` + `ReviewReply` update + review storage/replied analytics) for a still-pending reply. |
| `sayvors_request_comment_reply_publish` | IG/Facebook comment reply via the existing Meta adapter and stores an outbound `ChannelComment`. |
| `sayvors_request_comment_moderation` | Hide/delete an IG/Facebook inbound comment; requires reason code `spam`/`abuse`/`harassment`/`policy_violation` (criticism alone is never hidden). |
| `sayvors_request_mention_reply_publish` | X reply via existing `x.mentions.send_reply` (X budget metering); `text` <=280 chars. |
| `sayvors_request_dm_reply_publish` | DM send via existing `channels.service.send_message`; re-checks 24h window/consent/templates at execution; provider failures become visible failed inbox rows. |
| `sayvors_request_post_publish` | Google local post via `posts.service.create_post` (publish or future-dated schedule); Instagram via Meta adapter containers; Facebook Page via adapter post/photo helpers. |
| `sayvors_request_review_request_send` | One compliant review request via `analytics.review_requests.create_and_deliver`; requires active campaign, re-runs compliance gate, uses `{link}` tracked redirect. |
| `sayvors_trigger_report` | Generates one archived monthly `LocationReport` snapshot (`reports.service.generate_report`, HTML archive; no email sent). |
| `sayvors_request_hours_update` | Updates a Google location's regular/special/more hours via `locations.service.update_profile` (partial regular days merge with current hours; `special`/`more` replace lists). Result records Google per-section status (`pending`/`accepted`/`rejected`/`skipped`) so the assistant/user knows what is pending on Google review before it appears publicly. |
| `sayvors_request_location_details_update` | Updates Google location fields via `locations.service.update_profile`: name, phone, website, description, categories, service_area, attributes or opening_date. Attributes may use Google IDs (`has_wheelchair_accessible_entrance`, `wi_fi`, `url_facebook`) or legacy aliases, with typed BOOL / ENUM / URL / REPEATED_ENUM values; `null` removes a stored attribute. Address is read-only. Result records Google per-section status and pending review sections. |
| `sayvors_request_services_update` | Replaces the location's declared services via `BusinessService` rows + `google_services.push_services` (complete `serviceItems` replacement), rebuilds AI facts and records Google per-section status pending/accepted/rejected plus skipped service names; failures visible. Requires `channels.edit` + branch edit. |
| `sayvors_request_guard_restore` | Creates a `guard_restore` approval request for 1-20 allowlisted Guard changes from one location; after approval the executor force-pushes the previous values through `locations.service.update_profile(force_push=True, attributes_previous_override=...)`, marks only fields Google accepted as restored and reports rejected fields visibly. Nothing writes to Google from the request itself. |
| `sayvors_request_google_media_add` | Creates a `google_media_add` request (`channels.edit` + branch edit). The executor fetches the supplied URL through the SSRF-guarded pinned fetcher (max 5 MB), uploads via `startUpload`/`media` bytes, creates the media with `create_location_media` (category fallback reported) and invalidates the cached gallery. |
| `sayvors_request_google_media_delete` | Creates a `google_media_delete` request (`channels.edit` + branch edit). Validates the media resource name belongs to the target location parent at request time and again at execution, calls `delete_media`, invalidates the gallery cache and reports failures visibly. |
| `sayvors_request_google_post_update` | Creates a `google_post_update` request (`posts.create` + branch edit) for a post carrying `google_post_id`; executor calls `posts.service.update_google_post` (Google `localPosts.patch` + local mirror update) and reports provider refusals. |
| `sayvors_request_google_post_delete` | Creates a `google_post_delete` request (`posts.publish` + branch edit) for a post carrying `google_post_id`; executor calls `posts.service.delete_google_post` (Google delete + local mirror removal). |
| `sayvors_request_competitor_refresh` | Creates a `competitor_refresh` request (`analytics.view` + branch edit). Re-checks `benchmark_external` entitlement, `GOOGLE_PLACES_API_KEY` and the owned active Google channel at execution, then calls `analytics.competitors.refresh_external_peers` (paid Places lookup; upserts current peers + monthly history). |
| `sayvors_request_review_reply_edit` | Creates a `review_reply_edit` request (`reviews.publish` + branch edit) for a pending, failed or posted reply; executor calls `reply_to_review` + `read_reply_state`, marks Google rejection visibly, clears siblings, updates ReviewInsight and mirrors the outbound message. |
| `sayvors_request_review_reply_delete` | Creates a `review_reply_delete` request (`reviews.publish` + branch edit) for a posted reply; executor calls `delete_reply` (404 treated as already gone), marks the reply rejected, clears reply state/external id/replied time and marks ReviewInsight not replied. |
| `sayvors_request_batch_review_replies` | Creates a `review_reply_batch_publish` request (`reviews.publish` + branch edit) for 1-10 pending replies from one location; executor re-checks each is still pending, publishes sequentially through `reply_to_review`/`read_reply_state`, reports per-item published/failed/skipped results, a partial summary, and fails the request when nothing was published. |
| `sayvors_request_google_action_link_create` | Creates a `google_action_link_create` request (`locations.manage` + branch edit) for a My Business Place Actions link (uri + placeActionType + optional isPreferred); executor calls the Place Actions API create endpoint and returns the created resource. |
| `sayvors_request_google_action_link_update` | Creates a `google_action_link_update` request (`locations.manage` + branch edit) for one owned `locations/{id}/placeActionLinks/{link}` name; executor patches only the supplied editable fields (`uri`, `placeActionType`, `isPreferred`, `isDisabled`) through `updateMask`. |
| `sayvors_request_google_action_link_delete` | Creates a `google_action_link_delete` request (`locations.manage` + branch edit); executor validates the resource-name location prefix, deletes through the Place Actions API and treats 404 as already gone. |
| `sayvors_request_google_open_override` | Creates a `google_open_override` request (`locations.manage` + branch edit) for `OPEN`, `CLOSED_TEMPORARILY` or `CLOSED_PERMANENTLY`; permanent closure is refused unless `confirm_permanent=true`; executor patches only `openInfo.status`, clears the Google status cache and updates the Guard snapshot's `open_status` so Guard does not alert on our own approved change. |

**Execution model (`executor.py`):**
- Requests store `execution_kind` (NULL for legacy Phase 2 drafts), so
  **Phase 2 drafts approved before Phase 3 can never auto-execute**.
- Approval decisions enqueue a durable `mcp.execute_action` job on the
  `publishing` lane with idempotency key `mcp-exec:<request_id>` in the same
  transaction as the approval decision (`mcp_server/execution.py`). The HTTP
  approval endpoint and Auto Pilot tool call return immediately; the unified
  jobs worker claims the job and calls `executor.execute_approved_request`.
  `execution_kind`/`execution_attempts`/`execution_started_at` remain on the
  approval row.
- Executor claim is an atomic conditional `UPDATE` from `approved` (legacy /
  tests) or `queued` to `executing` (+ `execution_attempts`,
  `execution_started_at`, `execution_heartbeat_at`), so concurrent workers
  cannot send twice. While a handler runs, the executor heartbeats
  `execution_heartbeat_at` every `EXECUTION_HEARTBEAT_SECONDS` (80s, a third of
  `STALE_EXECUTION_SECONDS` = 240s) fenced by the exact attempt number, so a
  slow provider call is not mistaken for a dead worker. Terminal success/failure
  updates are also fenced to the same attempt: a late result after the claim
  changed is discarded instead of overwriting the new owner.
- A durable one-row-per-request `mcp_execution_effects` record is committed
  BEFORE any handler runs. On recovery (jobs reaper → `recover_stale_executions`),
  a stale claim with `status='succeeded'` is finalized from the stored result
  without re-running the handler; a claim with `status='started'` fails closed
  with an outcome-unknown error and its job is cancelled, because replaying a
  non-idempotent provider send (Meta comment reply, DM send, review-request
  send) could double-apply. Requests with no effect record (crash before the
  provider step) are requeued while attempts remain and marked failed after
  `MAX_EXECUTION_ATTEMPTS` (3). The reaper skips claims whose job lease is still
  live and claims with a fresh heartbeat.
- Successful runs append `executing` + `executed` events, set `executed_at`
  and `result_ref`; failures record `failed` + sanitized `error` on the request
  and an event, and the approvals UI shows it. Approving a failed request again
  is rejected (conflict); a new request is required.
- Per-kind approval permission and branch edit access (view for
  `report_generate`) are checked before the decision; the executor re-validates
  targets (tenant ownership, pending status, still-open mention/comment,
  compliance gate, provider credentials). One text-edit allowance applies only
  to single-text Phase 2 drafts; action requests execute their stored payload.
- Profile updates (`hours_update`, `location_details_update`) require
  `locations.manage` + branch edit and an active tokenized Google channel.
  The executor calls `locations.service.update_profile` (local save + Google
  push) and stores `result_ref` with `google_pushed`, `google_skipped`,
  `google_status`, `pending_google_review`, `accepted_by_google`,
  `rejected_by_google`, `partial` and `summary`. If Google skips every section
  the request is marked `failed` with the reasons (the local save is noted);
  partial pushes execute with `partial: true` and visible skipped reasons.
  The approval notice includes the result summary, so "pending on Google
  review" is shown immediately. `sayvors_location_health` also reads the
  cached Google status snapshot (no extra quota) to list pending/rejected
  sections.
- Services (`services_update`) use `channels.edit` + branch edit. The request
  carries the full resolved service list (existing rows keep id/source and
  inherit category/description when omitted; unlisted services are undeclared).
  Execution updates `channel_services`, rebuilds AI facts, calls
  `google_services.push_services` and records `services_declared`,
  `services_undeclared`, `google_pushed`, `google_skipped`, `google_status`,
  `pending_google_review`, `accepted_by_google`, `rejected_by_google`,
  `partial` and `summary`. A Google push error marks the request failed visibly
  after the local save; skipped names are shown. `sayvors_list_services` and
  `sayvors_get_location_context` only treat `declared` rows as offered.
- Guard restores (`guard_restore`) require `locations.manage` + branch edit
  and an active tokenized Google channel. Payload fields are re-validated
  against the restore allowlist by `guard.fields.restore_update_kwargs`;
  execution calls `locations.service.update_profile(force_push=True,
  attributes_previous_override=<live attributes>)`, marks only fields present
  in Google's accepted `google_pushed` as restored, refreshes the local Guard
  snapshot for accepted fields, updates `next_check_at`, and raises a visible
  failure when Google rejects every field (partial successes report skipped
  fields).
- Google media/post/competitor requests re-validate ownership at execution.
  Media add uses `core.pinned_http.fetch_pinned_media` (SSRF-guarded, 5 MB
  cap) and reports category fallback; media delete requires the full resource
  name to sit under the location's `accounts/{a}/locations/{l}/media/`
  parent. Post update/delete call the existing `posts.service.update_google_post`
  / `delete_google_post` pipeline. Competitor refresh re-checks the Pro
  `benchmark_external` entitlement and Places key, then calls
  `analytics.competitors.refresh_external_peers`; a missing key or failed
  Places request fails the request visibly.
- Rate limits: write 30/min, publish 10/min per credential, fail closed.
- **MCP Auto Pilot (optional workspace setting, owner-only):** Settings -> Connections has
  an off-by-default feature list backed by
  `GET/PUT /api/v1/mcp/settings` (`require_owner`), stored in
  `users.mcp_settings` JSON on the workspace owner. Turn on all / turn off all
  maps to the legacy `auto_approve_actions` boolean (all eight areas); users can
  also select individual areas (`auto_approve_features`: review replies, social
  replies & moderation, review requests, posts & media, Google profile & Guard,
  action links, competitor monitoring, reports). When enabled for an area, NEW
  executable action requests in that area are approved by the workspace Auto
  Pilot actor (`auto_approved` event), a durable `mcp.execute_action` job is
  queued, and the tool reply returns `Status: queued` immediately; the worker
  runs the same `executor` and policy re-checks in the background. Draft-only
  Phase 2 rows never execute, existing pending requests stay pending, and
  turning Auto Pilot off restores approval-required behavior. The call still
  needs the `sayvors:publish` scope; `sayvors:draft` tools stay decision-only.
- UI: executable requests are marked "Approve & execute", show the queued /
  running / completed lifecycle plus execution result/error, and refresh
  automatically while queued or executing. The dashboard header shows an
  Approvals action button beside notifications with a pending-count badge that
  shakes while approvals wait (disabled under prefers-reduced-motion);
  `GET /api/v1/mcp/approvals/pending-count` returns the visible pending count.
  Settings token creation offers opt-in draft/write/publish scope checkboxes;
  default stays read-only.
- Migrations `20261231200000_mcp_action_execution.py`,
  `20261231210000_mcp_auto_pilot.py`,
  `20261231300000_mcp_async_execution.py`,
  `20261231310400_mcp_execution_effects.py` and
  `20261231310600_mcp_approval_default_dedupe.py` add execution markers,
  `execution_heartbeat_at`, the durable effect ledger, `users.mcp_settings`,
  the stale-claim index, the `mcp.execute_action` job enum value and the
  `dedupe_hash` partial unique index for keyless active requests.
  `20261231310500_whatsapp_send_claims.py` (outside MCP) adds the durable
  WhatsApp send-claim ledger.

### Permissions vs Workspace Auto Pilot (two checkbox groups)

Settings → Connections intentionally has two different checkbox areas; users
must not confuse them:

1. **Workspace MCP Auto Pilot** (top list of 10 checkboxes + Turn on all / Turn
   off all): a **workspace-wide policy** stored in `users.mcp_settings`. Each
   area decides whether executable MCP action requests in that area may run
   without manual approval for **every** connection/token. Checked all =
   `auto_approve_actions=true` (Auto Pilot ON); unchecked all = OFF. Partial
   selection stores `auto_approve_features` and auto-runs only those areas;
   unchecked areas still create approval requests in Sayvors. Reads and drafts
   are unaffected.
2. **Permissions for this new connection** (lower checkboxes in the create form)
   plus the shortcut **Grant all permissions + turn on Auto Pilot**: these set
   the OAuth/PAT **scopes of that one new token** (always read, optionally
   `sayvors:draft`, `sayvors:write`, `sayvors:publish`). The shortcut is
   equivalent to selecting all scopes for the new token and turning on every
   Workspace Auto Pilot area; existing connections keep their own scopes.

The same explanation is shown to users in Help & guides → "AI connections
(MCP): permissions vs Auto Pilot" and in the settings panel hints.

## Prompts, resources, skills and llms.txt

- **MCP prompts** (`prompts/list`, `prompts/get`) register in
  `mcp_server/prompts.py` and cover 12 guided workflows:
  `weekly_business_review`, `weekly_reputation_review`, `visibility_audit`,
  `review_triage`, `draft_review_reply` (required `review_id`),
  `inbox_triage`, `gbp_update_plan`, `complaint_escalation`,
  `content_calendar`, `draft_campaign_brief`, `guard_restore_plan` and
  `monthly_owner_report`. Prompts contain instructions only; they never embed
  tenant data and always tell the client which scoped tools/resources to call
  and that execution requires approval unless Auto Pilot is enabled.
- **MCP resources** (`resources/list`, `resources/read`, and template
  `sayvors://skills/{slug}` via `resources/templates/list`) register in
  `mcp_server/resources.py` and require `sayvors:read` with the tenant context
  from the auth middleware. Static resources: `sayvors://facts`,
  `sayvors://locations`, `sayvors://today-brief`, `sayvors://reviews/recent`,
  `sayvors://social/inbox`, `sayvors://reports/latest`, `sayvors://guard/changes`,
  `sayvors://guard/performance` (JSON), `sayvors://approvals` (JSON, pending
  requests with approval links), `sayvors://rank-grid/latest` (JSON, latest 3
  runs with summarized points), `sayvors://links` (JSON, absolute dashboard
  deep links) and `sayvors://skills`. Four additional `ui://sayvors/...`
  HTML resources are MCP Apps widget templates (see below); they are static
  documents with no tenant data.
- **MCP Apps interactive widgets (`io.modelcontextprotocol/ui`):**
  `mcp_server/widgets.py` registers the extension and four self-contained
  `text/html;profile=mcp-app` resources: `ui://sayvors/today-brief.html`,
  `ui://sayvors/rank-grid.html`, `ui://sayvors/review-sentiment.html` and
  `ui://sayvors/report-snapshot.html`. The tools `sayvors_today_brief`,
  `sayvors_local_rank_latest`, `sayvors_reviews_summary` and
  `sayvors_get_report` advertise `_meta.ui.resourceUri` (visibility
  `["model", "app"]`) and return the same Markdown in `content` plus bounded
  `structuredContent` JSON for the card. The HTML has no external network/CDN
  dependencies, uses host theme CSS variables when present, renders all values
  with `textContent`, opens dashboard deep links through `ui/open-link`, and
  reports size changes. Hosts without MCP Apps support (Siri, plain API
  clients, older connectors) see exactly the existing Markdown output; direct
  Python tool calls still return strings.
- **Skills** live in `mcp_server/skills.py` as SKILL.md playbooks and are
  exposed both as prompt workflows and `sayvors://skills` /
  `sayvors://skills/{slug}` resources. They cover the same 12 workflows with
  step-by-step tool order and safety rules.
- **Structured results and deep links:** JSON resources include absolute
  dashboard links from `FRONTEND_URL` (`mcp_server/links.py`), including
  approvals, rank grid, settings connections and docs. Markdown tools remain
  the standard tool output; the resources give Apps and clients a stable
  machine-readable context layer.
- **Public docs and llms.txt:** `GET /llms.txt` and
  `GET /api/v1/mcp/llms.txt` serve `mcp_server/public_content.py` (product
  overview, endpoint, OAuth metadata, scopes, two checkbox groups, all-active-
  plans MCP access/expiry note, prompts, resources, skills, setup guides, deep
  links, safety). `GET /api/v1/mcp/docs`
  now includes prompts/resources/skills, the two-checkbox explanation and
  setup snippets. The web app also serves `/llms.txt` (proxying the API with a
  static fallback).
- **Public smoke check:** `scripts/mcp_smoke.py` (stdlib only) checks
  `/llms.txt`, `/api/v1/mcp/docs`, both OAuth metadata documents, the 401
  challenge, and with `--token`/`SAYVORS_MCP_TOKEN` runs initialize,
  tools/list, prompts/list, resources/list, resources/templates/list,
  resource reads (including an MCP Apps widget HTML resource with the
  `text/html;profile=mcp-app` MIME type) and prompt rendering. It prints no
  token value.

## Connecting a client

### Meta Muse (Custom Connector)

1. Settings -> Connections -> AI connections (MCP): create a connection named
   `Meta Muse`; copy the `svm_...` token and the MCP URL. The creation panel
   includes a **Copy Muse prompt** button for this exact setup.
2. Send the copied prompt to Muse. It gives Muse the endpoint URL
   (`<PUBLIC_API_URL>/api/v1/mcp`), the token and Bearer authentication; Muse
   creates the custom connector and asks for the token in its secure prompt.
3. If the client supports OAuth discovery, it follows the OAuth flow instead:
   discovery -> dynamic registration -> Sayvors sign-in + consent -> token.
4. Test with "Ask Sayvors how many reviews I got this month."
5. Directory listing: submit through `platform.muse.ai` using the production
   endpoint, public docs URL (`<PUBLIC_API_URL>/api/v1/mcp/docs`), privacy/
   terms URLs, icon, test workspace and credentials. See
   `docs/operations/muse-connector.md`.

### Generic MCP client (ChatGPT, Claude, Gemini, Alexa+, others)

1. Create a connection/token or use OAuth discovery if the client supports it.
2. Add remote MCP server URL `<PUBLIC_API_URL>/api/v1/mcp` with bearer auth.
3. Public HTTPS is required; Meta/OpenAI clouds cannot reach localhost.

## Tests

- `tests/test_mcp_server.py`: bearer gate, 401 metadata challenge, CSRF
  exemption for `/api/v1/mcp` with token API still protected, catalog
  annotations (no direct publish/send tool names), read tools against seeded
  tables (caught the `render_topic` import regression), tenant scoping, refusal
  without tenant context, token API.
- `tests/test_mcp_oauth.py`: discovery metadata + docs page, 401 metadata,
  DCR validation/public/confidential, authorize validation + consent redirect
  + error redirects, full PKCE flow (wrong verifier does not consume code,
  single-use code, middleware context), refresh rotation + reuse rejection,
  connections list + disconnect revoke, deny redirect, revoke endpoint,
  confidential client auth; multi-scope subset validation in DCR, authorize
  info/consent/decision/token/refresh/connections and unknown-scope rejection
  while discovery advertises all four supported scopes.
- `tests/test_mcp_visibility.py`: local-rank read/list/latest + pending scan
  request, Auto Pilot local-rank scan execution (real run_grid with mocked
  provider), AI-visibility run list/detail tenant isolation, Auto Pilot
  AI-visibility scan request + credit failure, and executable-kind to
  Auto-Pilot-feature coverage.
- `tests/test_mcp_prompts_resources.py`: prompts catalog + rendering, static
  and template resource listing, read-scope refusal, tenant-scoped resource
  data (facts, locations, approvals, rank grid, Guard performance), public
  `llms.txt`/`/api/v1/mcp/docs`, HTTP JSON-RPC prompts/resources with a PAT,
  and smoke-script CLI sanity.
- `tests/test_mcp_apps.py`: MCP Apps tool metadata (`_meta.ui.resourceUri`
  and visibility), 4 `ui://` HTML resources served as
  `text/html;profile=mcp-app`, extension capability registration, structured
  results for all four widget tools (Today Brief counts/items, rank grid
  points/error/competitor, review sentiment/topics/problems/empty state,
  report health/blocks/next steps/missing state), JSON serializability, and
  HTTP wire shape (tools/list metadata, resources/read, tools/call
  `structuredContent`).
- `tests/test_mcp_plan_access.py`: active-plan matrix (free-trial, starter,
  pro, growth, enterprise, custom), trial end boundary, paid grace/expiry,
  canceled/expired/promo/legacy/no-subscription states, signup trial period,
  middleware 403 + token creation block + list/revoke still available + renewal
  restore, OAuth consent/info/token/refresh denial and code/refresh preservation
  across renewal, and executor refusal before any handler/provider call.
- `tests/test_team_rbac.py`: role catalog/templates and permission gating,
  including MCP connection management owner-only (a team member on the Admin
  role with `settings.edit` gets 403 on token, scope, access, usage, settings
  and OAuth consent/connection endpoints; the owner still gets 200).
- `tests/test_mcp_scope.py`: PAT `channel_scope` validation/normalization and
  `/scope-options`, scoped auth identity + middleware context, OAuth consent
  `channel_scope` flow (code → connection → access/refresh → connections
  list, cross-tenant rejection), and branch isolation across locations,
  reviews, tickets, brief, local rank, Guard, reports, Google performance,
  facts/overview, inbox/leads, resources, wrapper denial audit, approval
  snapshot and executor re-check.
- `tests/test_mcp_charts.py`: renderer for every chart type + auto selection +
  deterministic PNG (1200x750), custom-data tool returning `ImageText`, MCP
  `CallToolResult` `ImageContent` + text + structuredContent, signed artifact
  URL serving/403 tamper/expiry, tenant artifact cap, curated datasets
  (google performance/reviews/rating/sentiment/tickets/location comparison/
  local rank) and channel-scope isolation, artifact retention cleanup, and
  server instructions/skills/llms auto-visualization guidance.
- `tests/test_mcp_tooling.py`: annotations on the 114-tool catalog (68 read +
  7 draft + 13 write + 26 publish request), audit row content/credential/args,
  scope denial (tool never runs, denied audit), granted draft scope runs,
  rate-limit refusal + fail-closed policy differs by scope class, output
  truncation note, audit failure never breaks reads, no-tenant RuntimeError,
  `escape_cell`, cursor round-trip/tamper rejection, PAT scopes
  default/validate/canonical order, `auto_pilot` create grants all scopes +
  enables workspace Auto Pilot, stored-unknown-scope non-escalation, retention
  pruning of old audit rows.
- `tests/test_guard.py`: snapshot field extraction/diff/restore allowlist,
  baseline/change/notification flow, transient read failures, backoff,
  concurrent captures, approval-gated restore execution (partial/rejected/
  force-push/attribute-previous override), snapshot refresh after restore,
  worker due sweep, Guard API, retention cleanup and Guard MCP tools
  (`status`, `list_changes`, `monitor_location`, `check_guard_now`,
  `acknowledge_guard_changes`, `request_guard_restore`).
- `tests/test_mcp_google_live.py`: live profile extraction/mask, live
  attributes + available metadata, verification state/options, live media,
  pending edits through the budgeted snapshot (including unavailable budget),
  category search with location country, live service items, live posts and
  live performance totals, tenant isolation, inactive connection refusal and
  visible Google errors.
- `tests/test_mcp_google_actions.py`: approval-gated Google media add/delete
  (validation, idempotency, executor upload/delete, SSRF-fetch failure
  visibility without a Google call) and Google post update/delete (validation,
  tenant scoping, executor success/failure visibility).
- `tests/test_mcp_competitors.py`: Pro-gated stored competitor report,
  missing Places key handling, refresh request validation/idempotency/executor,
  fail-closed missing-key execution and tenant-scoped stored competitor-change
  listing; `test_analytics_competitors.py` covers change detection/notification.
  Guard UI `/dashboard/guard` renders the competitor change log section.
- `tests/test_mcp_review_actions.py`: approval-gated review reply edit
  (validation, idempotency, executor success/Google rejection), reply delete
  (posted-only validation + executor), and bounded batch publish (dedupe,
  same-location/pending validation, partial execution reporting and all-failed
  request failure).
- `tests/test_mcp_google_action_links.py`: live action-link + action-type
  reads, approval-gated action-link create/update/delete validation and
  executor paths (404 treated as already gone), and open/closed override
  (permanent confirmation required, Google patch mask, Guard snapshot + cache
  invalidation).
- `tests/test_mcp_read_tools.py`: Phase 1 seeded coverage for every new tool
  and upgraded list tool: locations/integrations/health/brief/alerts/team/
  automations, review filters/cursor/detail/topics/replies/growth words,
  request/issues, inbox summary/conversations/get_conversation/leads/
  templates/ticket, social overview/Google+IG posts/comments/mentions,
  Google performance, benchmark compare, AI visibility scope note, reports,
  Foodics summary/menu/branches/order lookup/order context, plus tenant
  isolation, masked contacts, invalid cursors/ids and no-Foodics states.
- `tests/test_mcp_drafts.py` (7): draft scope denial, review reply draft
  Outbox/idempotency/failure, DM/comment/mention drafts + payload encryption
  + idempotency conflicts, review-request compliance gate/templates/AR copy,
  content calendar/campaign pack, approvals API list/edit/approve/reject
  events + tenant/permission/branch isolation, and 365-day retention pruning.
- `tests/test_mcp_actions.py` (8): write tools (ticket open/assign/resolve,
  cancel draft, permission denial), publish-request validation + idempotency +
  draft reuse + compliance block + pending request rows (including hours/details
  validation), executor happy paths for all action kinds with policy
  re-checks (hours/details verify pending/accepted Google status and stored
  local profile), services list/update/executor test (declared filter, full
  replacement, Google pending status, failure visibility and local row
  retention), MCP Auto Pilot settings API + auto-approval/execute/event trail
  + existing-pending untouched + failed execution visible + toggle off restores
  manual approval, pending-approval-count endpoint for the header badge,
  legacy Phase 2 never executed, duplicate execution blocked,
  failure visible on row/event (including Google skipping all sections), and
  HTTP approval endpoint executing a comment reply + an hours update whose
  notice reports pending Google review.
- `tests/test_mcp_usage.py`: tenant `/api/v1/mcp/usage` per-credential
  aggregation (PAT label/prefix/scopes, OAuth client label/scopes, errors/
  denied/latency, 30-day window excludes old rows, tenant isolation) and
  platform admin `/api/v1/admin/mcp/usage` (totals, per-tenant rows with email,
  per-credential labels including direct calls, top tools with avg latency).
- Frontend: consent page `apps/web/app/mcp/authorize/page.tsx` +
  `components/integrations/McpAuthorize.tsx` (owner-only + plan-inactive
  messages EN/AR); connection management in `McpConnections.tsx` (opt-in
  draft/write/publish scopes plus the create-time "Grant all permissions + turn
  on Auto Pilot" shortcut, the workspace Auto Pilot feature checklist, the MCP
  usage section, and the plan-inactive banner/disabled creation state);
  `McpConnections.test.tsx` covers the inactive-plan UI. Admin Usage page
  `apps/admin/app/(dashboard)/usage/page.tsx` renders the MCP connections
  panel; approvals page
  `apps/web/app/dashboard/approvals/page.tsx` (execution states/errors/result);
  scope copy helper `apps/web/lib/mcp-scopes.ts` with
  `apps/web/lib/mcp-scopes.test.ts`.

# MCP Tool Catalog Expansion — Implementation Plan

> **For agentic workers:** Use `subagent-driven-development` (recommended) or
> `executing-plans` to implement this plan task-by-task. Steps use checkbox
> (`- [ ]`) syntax for tracking. Do not push; the user merges via PR.

**Status (2026-12-17):** Phase 0 shipped locally in `6ed68f3e`; Phase 1
shipped locally in `273c6396` (39 read-only tools); Phase 2 draft tools +
approval queue shipped locally in `f119edb4`; Phase 3 action tools +
approved-execution executor shipped locally in `8f52b6b3`; follow-up
`4e6f22c4` added approval-gated Google working-hours/location-details update
tools and Muse test fixes; services list + approval-gated update tools shipped
locally in `bb32a691`; MCP Auto Pilot settings + header approvals action
button/shake + approvals scroll fix shipped locally in `ae66230f` (62 tools
total: 40 read + 7 draft + 4 write + 11 request-only). Phase 4 is partly
shipped (prompts/resources/skills, per-credential usage admin, 4 MCP Apps
HTML widgets, per-credential location/channel scope); remaining open items
are directory packaging and broader interactive action confirmation tokens.

**Goal:** Make the Sayvors MCP connector the operational read/draft/request
surface for reviews, inbox/social channels, Foodics/POS context, Google
performance, benchmarks, AI visibility and reports — while Sayvors stays the
system of record, approval owner and executor.

**Architecture:** Split the single `server.py` into domain tool modules under
`mcp_server/tools/` registered through one guarded wrapper layer
(`mcp_server/tooling.py`). Extend the credential model from a single
`sayvors:read` scope to four explicit scopes (`read`, `draft`, `write`,
`publish`), add per-call audit + rate limiting, and later a persisted approval
queue. Read tools only read; draft tools create visible drafts/approval
requests; publish tools only *request* an external action and never execute it
from the MCP client. New models/migrations follow the existing encryption,
tenant-scoping, stable-cursor and idempotency patterns.

**Tech Stack:** FastAPI, MCP Python SDK (`MCPServer`, Streamable HTTP, tool
annotations, prompts/resources), SQLAlchemy async, Alembic, Redis (rate
limits), Next.js web (`/mcp/authorize`, Settings → Connections, approvals UI),
pytest/pytest-asyncio, Vitest.

**Baseline:** `development` HEAD `69dcd112` (local); current server is 7
read-only tools (`sayvors_business_facts`, `sayvors_business_overview`,
`sayvors_list_locations`, `sayvors_list_reviews`, `sayvors_reviews_summary`,
`sayvors_list_tickets`, `sayvors_list_reports`), OAuth 2.1 + PAT, scope
`sayvors:read` only. Date: 2026-12-17.

---

## Why this, and what it must never do

**Positioning:** “Muse prepares, Sayvors executes and proves.” A connected
assistant (Meta Muse, ChatGPT, Claude, Gemini, Siri shortcuts) can inspect the
whole business, prepare work, and request actions. It cannot silently send,
publish, spend, delete or promise compensation on the owner's behalf.

**Non-goals (do not build here):**

- No direct publish/send/moderation/spend from an MCP client without a human
  approval inside Sayvors.
- No raw Foodics customer or order dumps; no unbounded message or review dumps.
- No Meta Ads write integration or new ad permissions.
- No new external review/delivery-app integrations (HungerStation/Jahez/Keeta
  etc. remain blocked on partnerships); tools expose only data Sayvors already
  stores.
- No generic chat assistant competing with Muse; the existing in-app assistant
  (`app/modules/assistant/`) is not exposed 1:1 through MCP.

**Hard invariants:**

1. **Tenant comes from the credential only.** Never from a tool argument.
   Every id (location, review, ticket, conversation, post) is resolved inside
   the token's tenant; a foreign id is “not found in this workspace”.
2. **Bounded everything.** `limit` 1–100 (defaults 10–25), `days` 1–365,
   strings capped, output capped (`MAX_TOOL_OUTPUT_CHARS`; default 20,000).
   Lists paginate by opaque cursor; summaries aggregate instead of dumping rows.
3. **Untrusted text stays data.** Review text, messages, comments and tool
   outputs are untrusted. Escape table separators/newlines, strip control
   characters, never treat retrieved text as instructions, never echo provider
   error bodies that could contain secrets.
4. **PII minimisation.** Message bodies appear only in bounded
   `get_conversation` output; list tools mask contact identifiers; Foodics
   phone numbers stay hashed; tokens/secrets are never returned.
5. **Scope enforcement at the tool wrapper, not in prompts.** A credential
   only runs tools its scope covers. Missing scope returns an MCP tool error,
   never data.
6. **Approval is separate from drafting.** Drafting uses `sayvors:draft`;
   executing a sensitive action requires a fresh human approval in Sayvors by
   a member with the matching domain permission (`reviews.publish`,
   `inbox.reply`, `posts.publish`, `channels.edit`). The MCP credential never
   self-approves.
7. **Idempotency where a write exists.** Draft/action tools accept an
   `idempotency_key` (optional but recommended; deterministic keys derived
   from the source when omitted) backed by a unique index. Replays return the
   existing row.
8. **No silent failure.** Every draft/action row records status and error;
   audit inserts for write/draft/publish calls happen in the same transaction
   as the action (fail closed). Read-call audit is best-effort with a
   contextual warning log + metric.
9. **Freshness is explicit.** Every read response states `as_of` UTC and
   source freshness where relevant (`last_synced`, report snapshot, “no data
   synced yet” instead of fake zeros).
10. **Fail closed on security paths.** Scope checks, approval execution,
    revoke, and write-path rate limiting deny on failure. Read-path rate
    limiting may fail open with a warning only because the surface is
    read-only and already bounded (document this in the docstring).

---

## Credential model and scopes

Add to `app/modules/mcp_server/constants.py`:

| Scope | Grants | Tool annotations |
|---|---|---|
| `sayvors:read` | Existing read-only tools + all Phase 1 read tools | `read_only_hint=True`, `destructive_hint=False` |
| `sayvors:draft` | Create/update Sayvors drafts and approval requests; no external effect | `read_only_hint=False`, `destructive_hint=False`, `idempotent_hint=True` |
| `sayvors:write` | Routine internal writes (create/ack/assign tickets; cancel own pending draft) | `read_only_hint=False`, `destructive_hint=True`, `idempotent_hint=True` |
| `sayvors:publish` | Create a *request* to publish/send/moderate; execution happens only after human approval in Sayvors | `read_only_hint=False`, `destructive_hint=True`, `idempotent_hint=True`, `open_world_hint=True` |

- **PATs:** add `scopes` column to `mcp_tokens` (stored as space-separated
  text, default `sayvors:read`). `POST /api/v1/mcp/tokens` accepts optional
  `scopes` (validated subset; empty defaults to read). Response echoes scopes.
  Existing PATs resolve as read-only.
- **OAuth 2.1:** `scopes_supported` advertises all four scopes. Authorize/DCR
  validate that every requested scope is in the supported set (reject with
  `invalid_scope` otherwise); token response `scope` is the space-separated
  granted set; DB rows (`mcp_oauth_codes`, `mcp_oauth_connections`,
  `mcp_oauth_access_tokens`) already store scope strings — widen column use,
  no schema change required.
- **Existing grants** (rows holding `sayvors:read`) stay valid and read-only.
- **Identity:** extend `McpAuthIdentity` with `credential_id` (PAT token id or
  OAuth connection id) and `user_id` where available so audit/rate limits key
  on the credential, not just tenant. `current_scopes()` keeps its
  direct-caller fallback of `READ_SCOPES` only when tenant context is set;
  draft/write/publish wrappers require an explicitly present scope, never the
  fallback.
- **Consent UI (`McpAuthorize.tsx`):** render requested scopes from a
  server-provided catalog (`GET /oauth/authorize/info` returns `scopes` plus
  descriptions), EN + AR copy, explicitly say drafts/requests never publish
  without approval. Remove the hardcoded “read-only / cannot change anything”
  copy.
- **Docs (`GET /api/v1/mcp/docs` and `docs/integrations/mcp.md`):** tool
  catalog tables grouped by domain/scope, scopes list, approval model, data
  boundaries. Update `docs/operations/muse-connector.md` submission text when
  scopes ship.

---

## Output contract and tool wrappers

Create `mcp_server/tooling.py`:

- `register_read_tool(fn)` — applies `@mcp.tool(annotations=ToolAnnotations(
  read_only_hint=True, destructive_hint=False))`, checks `sayvors:read`,
  rate-limits, runs audit, caps output.
- `register_draft_tool(fn)` / `register_write_tool(fn)` /
  `register_publish_request_tool(fn)` — same pipeline with their required
  scope and annotations; `publish` requests fail closed if audit cannot be
  persisted; drafts/writes include audit insert in the action transaction.
- `render_kv`, `render_table`, `escape_cell`, `truncate_output`,
  `encode_cursor` / `decode_cursor` (base64 JSON: sort value + id + filter
  hash), `resolve_google_channel`, `resolve_channel`, `mask_contact`.
- Response shape (Markdown): `# <Title>`, optional `as_of: 2026-12-17
  12:00 UTC`, body tables/sections, footer with ids/deep links
  (`<FRONTEND_URL>/dashboard/...`) and truncation note when clipped.
- Deep links use `settings.FRONTEND_URL` with a path-only fallback in tests.
- Tool descriptions include the `Args:` bounds and what “Returns:” contains,
  and state read-only/draft/approval semantics where relevant.

**Audit + rate limits:**

- New model `McpToolCall` (`mcp_tool_calls`): `id`, `tenant_id`,
  `credential_kind` (`pat|oauth`), `credential_id`, `client_id` (nullable),
  `tool_name`, `scope_used`, `args` JSON (redacted: ids/filters/limits only;
  no message/review text args), `status` (`ok|denied|error`), `duration_ms`,
  `result_chars`, `error_code`, `approval_request_id` (nullable), `created_at`.
  Indexes: `(tenant_id, created_at)`, `(tool_name, created_at)`,
  `(credential_id, created_at)`.
- Rate limits via existing `app.modules.auth.rate_limit.rate_limit`:
  - read: 60/min + 600/hour per credential, `fail_closed=False` with warning log
    (read-only, bounded; documented in docstring);
  - draft: 20/min per credential, fail closed;
  - write: 30/min per credential, fail closed;
  - publish-request: 10/min per credential, fail closed.
  Named constants with reasons; on limit return a clear MCP tool error (no
  partial data).
- Prometheus metrics: counter/histogram by `tool_name`, `status`, `scope`.

---

## Phase map

| Phase | Scope | Delivers | Ships alone |
|---|---|---|---|
| 0 | `sayvors:read` unchanged | Tool wrapper, audit table, scopes, rate limits, module split, docs/consent refresh | Yes — no new domain tool |
| 1 | `sayvors:read` | ~30 read tools across identity/locations, reviews, inbox/leads, social, Google performance, benchmark, AI visibility, reports, Foodics | Yes, in 4 batches |
| 2 | `sayvors:draft` | Draft/approval storage, 6 draft tools, approvals UI, review-reply drafts in existing Outbox | Yes |
| 3 | `sayvors:write`, `sayvors:publish` | Ticket writes + request-only publish/send/moderation/campaign tools, approval execution pipeline | Yes |
| 4 | all | MCP prompts/resources, per-credential analytics admin view, directory packaging (ChatGPT/Gemini/Alexa+/Siri), Muse listing refresh | Incremental |

**Verification gates (every phase):** scoped tests for touched files using the
configured pytest-xdist workers (do not pass `-n 0`); because models and
migrations change, run the **full** backend suite before commit per
`AGENTS.md` §1; `npx tsc --noEmit` + `npm run build` in `apps/web` for frontend
changes; migration up/down/up on SQLite and Postgres; update
`readiness-report.html` and `docs/integrations/mcp.md` in the same change.

---

## Phase 0 — Foundations (still read-only)

### Task 0.1 — Scopes on credentials

**Files:**
- Modify: `services/api/app/modules/mcp_server/constants.py`
- Modify: `services/api/app/modules/mcp_server/auth.py`
- Modify: `services/api/app/modules/mcp_server/models.py`
- Modify: `services/api/app/modules/mcp_server/tokens_router.py`
- Modify: `services/api/app/modules/mcp_server/oauth.py`
- Migration: `<rev>_mcp_scopes_and_audit.py` (down_revision = current
  `alembic heads`; verify with `alembic heads` before writing — do not assume
  a filename)
- Tests: `services/api/tests/test_mcp_oauth.py`, `test_mcp_server.py`, new
  `test_mcp_tooling.py`

Steps:
- [ ] Add `SUPPORTED_SCOPES`, `DEFAULT_SCOPES = (READ_SCOPE,)`, scope labels,
      and `SCOPE_REQUIREMENTS` map (tool → required scope) in `constants.py`.
- [ ] Add `McpToolCall` model + `McpToken.scopes` column (default
      `sayvors:read`); migration is idempotent (`ADD COLUMN IF NOT EXISTS`
      where supported, create table/index with `IF NOT EXISTS`), enum-free.
- [ ] `auth.py`: return `credential_id` in `McpAuthIdentity`; PAT resolution
      parses `row.scopes` (fallback `sayvors:read`); OAuth resolution uses
      connection id; add `require_scope(scope)` helper.
- [ ] `tokens_router.py`: `TokenIn.scopes: list[str] | None`; validate subset;
      persist space-joined; return `scopes` in `TokenOut` (never the raw token
      again); keep default read-only for existing clients.
- [ ] `oauth.py`: accept space-separated subset of supported scopes in
      authorize + token + DCR scope default; reject unknown-only requests with
      `invalid_scope`; discovery lists all four; info endpoint returns scope
      catalog; update `_DOCS_HTML` (`scopes`, no longer “only scope is
      sayvors:read”, approval/read-only distinction, tool table expanded in
      Phase 1).
- [ ] Tests: existing scope tests updated to assert subset validation (invalid
      scope rejected; mixed valid/invalid rejected; read-only default still
      issued for DCR/authorize without scope). PAT with `sayvors:draft` gets
      identity with that scope; legacy PAT row with no scopes behaves read-only.

### Task 0.2 — Tool wrapper, audit, rate limits, module split

**Files:**
- Create: `services/api/app/modules/mcp_server/tooling.py`
- Create: `services/api/app/modules/mcp_server/tools/__init__.py`
- Create: `services/api/app/modules/mcp_server/tools/overview.py` (existing 7
  tools moved verbatim, wrapped with `register_read_tool`)
- Modify: `services/api/app/modules/mcp_server/server.py` (composition root:
  imports `tools`, keeps `INSTRUCTIONS`, `build_app`, `session_lifespan`;
  re-export existing tool functions for test compatibility or update imports)
- Tests: new `services/api/tests/test_mcp_tooling.py`

Steps:
- [ ] Implement wrapper pipeline: scope → rate limit → audit start → run →
      cap output → audit finish (status ok/error/denied, duration, result
      chars); catch domain exceptions into clear tool errors without leaking
      provider internals; log unexpected exceptions with tenant/tool.
- [ ] `McpToolCall` writes: read tools best-effort (warning log + metric on
      failure, never break the tool); expose `record_tool_call()` reused by
      write tools in-transaction.
- [ ] Rate limits using `rate_limit()` keys
      `mcp:rl:{scope_class}:{credential_id}:{window}` with named constants.
- [ ] Move existing 7 tools; keep their current outputs byte-compatible where
      tests assert exact text (extend only with `as_of` line if tests updated
      intentionally).
- [ ] Tests: scope denial (PAT read cannot call draft/write/publish wrapper;
      no data leaked), audit row created with tenant/credential/tool/status,
      output truncation note, cursor round-trip/tamper rejection, table cell
      escaping (pipes/newlines/control chars), rate-limit refusal (mock Redis),
      tenant context missing raises refusal, no tool description empty.
- [ ] Update `test_the_catalog_is_read_only`: keep the assertion for read
      tools (no write-looking names in read scope, all read tools
      `read_only_hint=True`); add a separate catalog test for later scoped
      tools when they exist.

### Task 0.3 — Consent + connection UI copy

**Files:**
- Modify: `apps/web/components/integrations/McpAuthorize.tsx` (+ its page
  `apps/web/app/mcp/authorize/page.tsx` if props/API shape changes)
- Modify: `apps/web/components/integrations/McpConnections.tsx`
- Tests: add a web test for scope rendering if existing test harness covers
  components; otherwise rely on TypeScript + build and backend contract tests.
- [ ] Consent page reads scope list from `authorize/info`, renders per-scope
      descriptions in EN/AR, badge text changes from “Read-only access” to the
      actual grant (e.g. “Read + prepare drafts”), keep “cannot publish without
      your approval” copy accurate for each scope combo.
- [ ] Settings copy: existing tokens remain read-only by default; do not
      promise “read-only only” once scopes exist.

---

## Phase 1 — Read tool catalog (`sayvors:read`)

All tools in Phase 1 are read-only, use the wrapper, return compact Markdown
with `as_of`, include ids for follow-up calls, and are tenant-scoped. Existing
tools are upgraded without breaking old parameter names.

### Batch 1A — Identity, locations, integrations, daily brief

| Tool | Inputs | Data sources | Output |
|---|---|---|---|
| `sayvors_list_integrations` | `platform?`, `status?`, `limit?` | `channels` (all platforms), `meta_connections`/`meta_assets`, `pos_connections`, `channel_verifications`, `pos_branch_links` | Per integration: provider, account/channel id, branch/location mapping, status, last sync/error, token expiry warning (never tokens), capabilities (read/inbox/comment/publish/pos) |
| `sayvors_list_locations` (upgrade) | `limit?`, `include_channels?` | `channels` (google_reviews) + `PosBranchLink` + `pos_connections` + Meta/IG/WhatsApp/X channel links where they exist | Existing table + Foodics branch id/name, timezone/address from facts/metadata, connected-platform summary, last sync, status |
| `sayvors_get_location_context` | `location_id` | facts, channel, verification, `PosBranchLink`, `AutoReplyConfig` summary, `ReviewInsight` top topics 90d, connected channel ids | One-call branch context bundle for grounding drafts/answers |
| `sayvors_location_health` | `location_id?` | channel status, metadata last errors, `ChannelVerification`, `LocationDailyMetric`/`SearchKeywordStat` freshness, `LocationPost` failures, Google cover/photo monitor state where stored | Per branch: verification/voice-of-merchant, last sync, sync errors, metrics freshness, failed posts, cover status; explicit “not connected/no data” |
| `sayvors_today_brief` | `since_hours=24` (max 168) | `ReviewInsight` new/unreplied negative, `ReviewReply` pending/failed, `Ticket` open/overdue, `ReviewIssue` needs_attention/open, `ChannelThread` unread/needs reply, `ChannelMessage` failed outbound, `Notification` unread, `ReviewRequest` failed, `PosConnection` needs_reauth | Sectioned “what needs attention” with counts + top items + deep links; “no changes since” when empty |
| `sayvors_list_alerts` | `unread_only?`, `limit?` | `notifications` | Type, title, body snippet, href, when, read state |
| `sayvors_list_team` | `limit?` | `team_members`, `team_roles`, `team_member_channels` | Member name/role/branch scope/status (mask email if not owner?) — assignment helper |
| `sayvors_list_automations` | `location_id?` | `AutoReplyConfig`, `InstagramAutomationSettings`, `FacebookAutomationSettings`, `XAutomationSettings` | Per channel: enabled, approval_mode/min_rating_auto (Google), auto_reply/auto_hide, dry_run, min_confidence, daily_action_cap, dialect/language, handoff enabled |

### Batch 1B — Reviews, replies, review growth, review tickets

| Tool | Inputs | Data sources | Output |
|---|---|---|---|
| `sayvors_list_reviews` (upgrade) | `location_id?`, `days?`, `rating_min?`, `rating_max?`, `replied?`, `sentiment?`, `topic?`, `query?`, `limit?`, `cursor?` | `review_insights` (tenant/channel scoped; `removed_at is null`) | Date, stars, sentiment, replied, reviewer, snippet, review id and deep link; `next_cursor` |
| `sayvors_get_review` | `review_id` | `ReviewInsight`, latest `ReviewReply`, `ReviewIssue`, media metadata, abuse flags | Full review, topics/problems/products, reply status/text (bounded), linked review ticket number/handoff state, deep link |
| `sayvors_reviews_summary` (upgrade) | `days=30`, `location_id?` | `ReviewInsight` current vs prior window, `ReviewMonthlySummary` for long history if useful | Totals, rating, reply rate, sentiment split, deltas vs prior period, top topics + top problems; explicit no-data state |
| `sayvors_review_topics` | `location_id?`, `days=30` | `ReviewInsight.topics/problems` (+ `ReviewMonthlySummary` when window longer than raw retention? keep raw for ≤365d; no fabrication) | Topic/problem, mentions, sentiment split, trend vs prior window, up to 2 short example snippets each |
| `sayvors_list_review_replies` | `location_id?`, `status=pending_approval|failed|posted`, `limit?`, `cursor?` | `review_replies` joined to review snippet | Reply id, review id, rating, draft/reply snippet, status, google_reply_state, error, deep link to `/dashboard/outbox` or review |
| `sayvors_review_growth` | `location_id?`, `days=30` | `review_requests`, `review_campaigns` | Funnel by status (sent/delivered/clicked/reviewed/failed/opted_out), conversion rates where denominators exist, by channel/trigger, per-location when aggregate, active campaign, attribution window; label untracked stages honestly; “no requests yet” state |
| `sayvors_list_review_requests` | `location_id?`, `status?`, `days=30`, `limit?`, `cursor?` | `review_requests` | Recent rows: id, when, channel/trigger, status, masked contact, campaign, error, review attribution |
| `sayvors_list_review_issues` | `status="open"`, `priority?`, `location_id?`, `limit?`, `cursor?` | `review_issues` | Ticket number, category/subcategory, intent, sentiment, priority, status, assignee, handoff code state (unused/used/expired), created/resolved; answers “which review complaints are still open” |

### Batch 1C — Inbox, conversations, leads, templates

| Tool | Inputs | Data sources | Output |
|---|---|---|---|
| `sayvors_inbox_summary` | `location_id?`, `platform?`, `days=7` | `channel_daily_metrics` rollups + current `channel_threads` (unread, mode) + `channel_comments` counts + `x_mentions` counts + `leads` by stage | Volume, response health (daily rollup median FRT/p90 if stored), unanswered snapshot, AI vs human handled, comments replies, mention counts, leads pipeline; per-channel table; source/freshness notes |
| `sayvors_list_conversations` | `location_id?`, `platform?`, `unread_only?`, `category?`, `priority?`, `mode?`, `limit?`, `cursor?` | reuse `channels/service.list_inbox_threads_page` (extract tenant-only helper) | Thread key fields `(channel_id, contact_key)`, channel/platform, masked contact, preview, last direction/time, unread count, mode, assignee, deep link |
| `sayvors_get_conversation` | `channel_id`, `contact` (exact thread key), `limit=20` (≤50) | `channel_threads`, `channel_messages` (decrypt bounded recent rows), latest `ConversationContext`, `Lead`/ticket link, reply-window state | Thread state, recent messages (direction/handled_by/status/time/text; media as labels not bytes), latest summary, linked lead/ticket, window open/closed with reason; mask customer identifiers except thread addressing |
| `sayvors_list_leads` | `stage?`, `category?`, `priority?`, `assigned_to?`, `due_before?`, `limit?`, `cursor?` | `leads` | Ticket number/status, stage, category, summary, priority, next action, assigned, opt-out; masked contact |
| `sayvors_list_message_templates` | `channel_id?`, `status?`, `category?`, `limit?` | `whatsapp_templates` | Name, language, category, status, variable count, last synced; no body dumps beyond short preview if needed |
| `sayvors_get_ticket` | `ticket_id` | `tickets` | Existing list fields + decrypted body bounded, resolution note, first response, timeline timestamps, source ref, channel, deep link |
| `sayvors_list_tickets` (upgrade) | add `channel_id?`, `severity?`, `overdue_only?`, `limit?`, `cursor?` | `tickets` | Keep existing columns; add ids and overdue filter; include deep link |

### Batch 1D — Social, Google performance, benchmark, AI visibility, reports

| Tool | Inputs | Data sources | Output |
|---|---|---|---|
| `sayvors_social_overview` | `location_id?`, `platform?`, `days=30` | `channels` social, `channel_daily_metrics` (followers_count, messages/comments), `leads`, `x_mentions`, `meta_assets` | Connected social accounts, followers snapshots where present, conversation/comment/mention volume, response health, unanswered, content activity counts; never live Graph calls here |
| `sayvors_list_posts` | `platform?"google"|"instagram"|"facebook"`, `location_id?`, `status?`, `days?`, `limit?` | Google: `location_posts` (stored, views/cta_clicks/error); IG/FB: existing router read paths (`get_instagram_posts` / `get_facebook_posts`) extracted to a cached service helper (short Redis TTL, mocked in tests) | Post id (namespaced `google:<id>`, `ig:<media_id>`, `fb:<post_id>`), caption/title snippet, type, status/scheduled/published time, metrics where available, link; X live posts intentionally omitted (paid API) — use `sayvors_list_mentions` |
| `sayvors_list_comments` | `location_id?`, `platform?`, `hidden?`, `decision?`, `sentiment?`, `limit?`, `cursor?` | `channel_comments` (IG/FB webhook-stored) | Comment id, platform, media id, author, snippet, sentiment, decision/action status, hidden/deleted, replies count, when; deep link |
| `sayvors_list_mentions` | `channel_id?`, `status?`, `decision?`, `limit?`, `cursor?` | `x_mentions` | Mention id, author, kind, text snippet, status, decision/action status, draft reply snippet, error, link |
| `sayvors_google_performance` | `location_id?`, `days=30` | `location_daily_metrics` (impressions desktop/mobile, website/call clicks, direction requests) + `search_keyword_stats` | Window totals with prior-period deltas, top keywords, per-location table (bounded 25), honest “Performance API data not synced” when rows absent |
| `sayvors_compare_benchmark` | `location_id?`, `days=90` (use admin benchmark window) | benchmark module saved places/snapshots (`benchmark_places`, `benchmark_snapshots`, monthly summaries) — reuse compare/summary read logic | Own locations vs saved peers: rating, review count, velocity, response rate, sentiment where available, window and sample-size labels; only verified/saved peers; empty state when none saved |
| `sayvors_ai_visibility` | `location_id` (Google channel), `days=30` | `ai_visibility/service.overview(db, tenant, channel_id, days)` + latest query set status | Completed runs, mention/citation/recommendation rates, prompt coverage, validated claims, source count, failed/insufficient runs; explicitly labelled **public-web grounded research, not direct ChatGPT/Gemini/Perplexity measurement** (matches readiness report) |
| `sayvors_list_reports` (upgrade) | `location_id?`, `month?`, `limit?` | `location_reports` | Existing columns + report id + location name + preview/download deep link |
| `sayvors_get_report` | `report_id` | `location_reports.metrics` snapshot | Executive summary numbers/findings from stored snapshot, month/version/status, deep link (MCP bearer cannot use cookie-only download; return page link) |

### Batch 1E — Foodics / POS

| Tool | Inputs | Data sources | Output |
|---|---|---|---|
| `sayvors_foodics_summary` | `days=7`, `location_id?` | `integrations/foodics/analytics.analytics()` (local `pos_orders`/`pos_customers` cache; optional branch filter via `PosBranchLink`) | Connected status, orders/revenue today/yesterday, live queue, new customers week, unavailable menu items, top items (bounded 10), peak hours summary, truncated series (bounded days); “not connected” state |
| `sayvors_foodics_menu` | `location_id?`, `query?`, `limit=25` | `pos_product_links` + `catalog_items` (+ category from link) | Product name, category, price/currency, in stock/availability note, active, mapped catalog item id |
| `sayvors_foodics_branches` | — | `pos_branch_links`, `pos_connections` | Foodics branch id/name, mapped Sayvors location channel (or unmapped), sync status |
| `sayvors_order_lookup` | `order_reference` (Foodics order id or reference/number) | `pos_orders` within tenant's active connection | Branch, status/delivery status, total, dates, items (name/qty, ≤8), refunds/discounts if stored; no raw phone/customer identity |
| `sayvors_order_context` | `review_id?` / `ticket_id?` / `channel_id? + contact?`, `days=7` | `pos_orders` matched by branch + window around review/ticket time, or by `customer_phone_hash` for a conversation (reuse `foodics/context.py` matching) | Candidate orders (≤5) with “matched by branch and time window, not confirmed identity” caveat unless hash-matched; items/status/delivery/total only; supports order-aware replies |

**Phase 1 tests:** `test_mcp_read_tools.py` (or domain-split
`test_mcp_reviews.py`, `test_mcp_inbox.py`, `test_mcp_social.py`,
`test_mcp_foodics.py`, `test_mcp_insights.py`), each seeding real tables and
asserting output content, tenant isolation (other tenant’s rows absent),
filters, bounds/cursor, no-data states, and that provider helpers are not
called by DB-only tools. Mock Meta adapter reads and Redis cache in social
tests. No live network.

---

## Phase 2 — Draft tools and approval queue (`sayvors:draft`)

**Key finding from the code:** durable draft storage exists only for Google
review replies (`review_replies.pending_approval`, surfaced in
`/dashboard/outbox`) and Google local posts (`location_posts.draft`). DM,
comment, mention, review-request and campaign drafts have no persistent store
yet — add one.

### Task 2.1 — Approval/draft storage + UI

**Files:**
- Create: `services/api/app/modules/mcp_server/drafts.py` (model
  `McpApprovalRequest`, service `create_request`, `list_requests`,
  `decide_request`, `execute_request`)
- Modify: `services/api/app/modules/mcp_server/models.py` (import/export) or
  keep in `drafts.py` and register table
- Migration: `<rev>_mcp_approval_requests.py`
- New router: `services/api/app/modules/mcp_server/approvals_router.py`
  (cookie + CSRF, tenant-scoped, permission-checked per kind), mounted in app
- Web: `apps/web/app/dashboard/approvals/page.tsx` + components; nav link in
  sidebar; EN/AR i18n strings; reuse permissions in UI.
- Tests: `test_mcp_drafts.py`, `test_mcp_approvals.py`, Vitest for the
  approvals page if UI tests exist for similar pages.

Schema `mcp_approval_requests`:
- `id`, `tenant_id`, `kind` (`review_reply|dm_reply|comment_reply|
  mention_reply|google_post|review_request|campaign_pack|content_calendar|
  recovery_plan|report_summary`), `target` JSON (ids/keys only),
  `payload_encrypted` Text (customer-visible text encrypted with existing
  content encryption helper; non-sensitive metadata in `meta` JSON),
  `status` (`pending|approved|rejected|executing|executed|failed|cancelled`),
  `scope_required`, `idempotency_key`, `created_by_kind/id`, `created_by_client_id`,
  `decided_by` (user id), `decided_at`, `decision_note`, `executed_at`,
  `result_ref` (e.g. message id/post id/review reply id), `error`, timestamps.
- Unique index `(tenant_id, idempotency_key)` where key is not null; indexes
  `(tenant_id, status, created_at)`.

Behaviour:
- Create returns the draft id + approval page URL
  (`<FRONTEND_URL>/dashboard/approvals/<id>`) + compact preview.
- Approve/reject endpoints require the matching domain permission for the
  kind (`reviews.publish`, `inbox.reply`, `posts.publish`, `channels.edit`,
  `channels.connect`? choose per kind with explicit map) AND branch-level
  channel visibility (`ctx.channel_level`). Approve is only the *decision*;
  for kinds that map to existing objects (review replies) approve uses the
  existing publish pipeline. Execution for send/publish kinds lands in Phase
  3; in Phase 2 approve records the decision and (for review replies) posts
  via the existing path.
- Every state transition writes an audit event (same table or
  `McpApprovalEvent` rows) with actor, time, outcome.

### Task 2.2 — Draft tools

| Tool | Inputs | Behaviour |
|---|---|---|
| `sayvors_draft_review_reply` | `review_id`, `instructions?` (bounded ≤500), `language?` | Runs the existing guarded review-reply generator for that review, saves/replaces a `ReviewReply(status="pending_approval")` with provenance, returns draft text + claims/fact basis + explicit `sayvors_list_review_replies`/outbox link. Never posts. Reuses existing approval UI. |
| `sayvors_draft_dm_reply` | `conversation/channel_id + contact`, `instructions?`, `language?` | Builds grounded draft from thread context + facts/databank (read-only generation), stores `McpApprovalRequest(kind="dm_reply")`; response includes draft, cited facts, window/consent caveats (24h window, WhatsApp template requirement outside window), approval URL. No send. |
| `sayvors_draft_comment_reply` | `comment_id`, `instructions?` | Draft for a stored IG/FB comment; stores request; never replies. |
| `sayvors_draft_mention_reply` | `mention_id`, `instructions?` | Draft for an X mention (≤280 chars); stores request (or sets `XMention.draft_text` without sending? Prefer approval request so X send path stays the same later); never sends. |
| `sayvors_draft_review_request` | `location_id`, `channel="whatsapp"|"email"`, `timing?`, `template_id?` | Generates compliant review-ask copy; compliance gate: no incentives, no rating filters/gating, no quotas; every recipient gets the public link; stores request; no sends. Notes active-campaign requirement from FACT-9 (`ReviewRequest` send requires active `ReviewCampaign`; approval execution must create/attach campaign). |
| `sayvors_draft_content_calendar` | `location_id`, `days=14` (≤30), `goal?`, `channels?` | Post ideas/captions mapped to dates/channels grounded in tenant reviews/topics/services/locations (`PostRecommendation` signals), stores request; no publishing. |
| `sayvors_draft_campaign_pack` | `location_id`, `offer` (bounded), `objective`, `channels?` | One brief → Google post/offer copy + IG/FB caption + reel script + WhatsApp template suggestion + email copy; fact/claim checker against tenant facts; stores request; no publish/send/spend. |

All draft tools: tenant-scoped ids, `idempotency_key?` argument, bounded
arguments, output includes draft id, preview, citations/facts used, warnings
(e.g. missing phone/hours in facts), and approval URL. Draft content is
untrusted output to the client too — label it clearly.

---

## Phase 3 — Controlled action tools (`sayvors:write`, `sayvors:publish`)

### 3.1 Routine writes (`sayvors:write`)

| Tool | Inputs | Behaviour |
|---|---|---|
| `sayvors_open_ticket` | `source` (`manual|review|comment|mention|dm`), `source_ref?`, `review_id?`/`conversation?`, `subject`, `body?`, `severity?`, `channel_id?`, `idempotency_key` | Uses `tickets.service.open_ticket` (idempotent by `(tenant, source, source_ref)`), validates ids belong to tenant, returns ticket id/number/deep link; audit in transaction. For review-sourced tickets, link existing `ReviewIssue` if present or accept `source="manual"` with `source_ref=<key>` to avoid colliding with existing review-sourced rows. |
| `sayvors_assign_ticket` | `ticket_id`, `assignee_id?`, `assignee_email?` (resolve within tenant), `acknowledge?` | Validates assignee member + channel permission/assignment rules (`channels/assignment.py` helper if applicable); updates `assigned_to`/`status=acknowledged`; idempotent; audit. |
| `sayvors_resolve_ticket` | `ticket_id`, `resolution_note` (bounded) | Marks resolved with note; idempotent; audit. Only for tickets (not review issues) unless an explicit safe path is added. |
| `sayvors_cancel_draft` | `request_id` | Cancels a pending `McpApprovalRequest` created by the same tenant; audit. |

### 3.2 Publish / send / moderation requests (`sayvors:publish`)

**Rule: these tools never execute an external action directly.** They create
an `McpApprovalRequest` (status `pending`) bound to the credential and return
the approval URL. A human in Sayvors approves with the matching permission and
channel visibility; the execution worker/service then performs the action
through existing domain pipelines and writes `result_ref`/`error`.

| Tool | Inputs | Request kind / execution target |
|---|---|---|
| `sayvors_request_review_reply_publish` | `reply_id` or `draft_request_id` | Existing `ReviewReply` approve + publish pipeline (`{channel_id}/reviews/{reply_id}/approve` service path). Re-checks channel ownership, status still pending, auto-reply policy. |
| `sayvors_request_comment_reply_publish` | `comment_id`, `text` (or approved draft id) | Executes existing IG/FB comment reply service; re-checks platform scope/token, stores outbound row. |
| `sayvors_request_comment_moderation` | `comment_id`, `action=hide|delete` | Executes existing hide/delete endpoint logic; never auto-hides criticism (spam/abuse only, matching automation rules; state constraint in request). |
| `sayvors_request_mention_reply_publish` | `mention_id`, `text` (≤280) | Existing `mentions.send_reply` path; checks X budget/credits; never sends from tool directly. |
| `sayvors_request_dm_reply_publish` | `request_id` or `channel_id + contact + text` | Existing inbox send path; re-validates 24h window/consent/WhatsApp template rules at execution time; rejects with visible reason if window closed. |
| `sayvors_request_post_publish` | draft request id (`google_post` or social draft) and optional `scheduled_at` | Google: creates/publishes `LocationPost` via existing posts service; IG/FB: existing publish endpoint logic; no Meta Ads. |
| `sayvors_request_review_request_send` | draft request id, `channel`, recipients? (bounded or explicit request batch) | Requires active campaign (FACT-9) or attaches to selected campaign; compliance gates run at execution; dedupe per contact/order; no gating/incentives. |
| `sayvors_trigger_report` | `location_id`, `month?` | Creates a queued report generation job (`reports/service.generate_report` is synchronous + PDF browser; bound with job/worker pattern) — could be considered write; return report id/deep link when ready job queued. |

Every request tool accepts `idempotency_key?`, checks that the target still
belongs to the tenant and is in a valid state, stores payload safely, and
returns a concise summary + approval URL. On approval execution, all policy
gates are re-run; failure is recorded on the request (`failed` + error) and
surfaced in the approvals UI — never silent.

**Approvals UI** (`/dashboard/approvals`): tabs by status/kind; per-item card
shows target review/comment/conversation link, drafted text, fact citations,
warnings, requester credential/client, created time; Approve / Reject /
Edit-then-approve (for text kinds) with permission-aware controls; history
view. Review-reply drafts stay in the existing Outbox; the approvals page can
link to it rather than duplicating it.

---

## Phase 4 — Advanced distribution

- **MCP prompts** (`@mcp.prompt`) for common workflows:
  `weekly_reputation_review`, `draft_review_reply`, `draft_campaign_brief`,
  `monthly_owner_report` — prompt text instructs the client which tools to
  call and to ask for approval before any request tool.
- **MCP resources** for stable tenant context: `sayvors://facts`,
  `sayvors://locations`, `sayvors://brand-kit` (read-only, tenant-scoped, same
  auth) — verify SDK `list_resources`/`read_resource` support in this version.
- [x] **Per-credential usage admin (shipped locally 2026-12-20):**
  `GET /api/v1/mcp/usage` + `GET /api/v1/admin/mcp/usage` aggregate bounded
  `mcp_tool_calls` by tenant/credential/tool/status/latency; Settings →
  Connections shows the tenant usage section and Admin → Usage shows
  MCP connections. Tenant export/purge and retention coverage already include
  `mcp_tool_calls`, `mcp_approval_requests` and `mcp_approval_events`.
  Remaining Phase 4 items below are still open.
- **Location-scoped approval (shipped locally 2026-12-20):**
  `channel_scope` JSON on PAT tokens, OAuth codes/connections plus
  `requester_channel_scope` snapshot on approval requests (migration
  `20261231280000_mcp_channel_scope.py`); auth context, fail-closed tool
  wrapper allowlist, scope-aware SQL resources, OAuth consent/PAT branch
  pickers EN/AR, and executor re-check. See
  `docs/security/mcp-channel-scope.md` and `docs/integrations/mcp.md`.
- **Directory packaging:** ChatGPT Apps, Gemini Enterprise/CLI, Alexa+ add-on,
  Siri App Intents/Shortcut using the same OAuth server; update Muse
  submission doc examples with the new read tools (submission itself remains
  blocked on production domains/DNS).

---

## Risks, blockers, and decisions

- **Meta Muse review:** keep the first submitted listing read-only (Phase 0 +
  Phase 1 tools only); draft/request scopes are additive and should not
  change the read-only review story. Do not submit write tools before the
  approval pipeline is shipped and tested.
- **Approval execution coverage:** Phase 2/3 touch many domain services; each
  execution path must reuse the existing pipeline (not reimplement provider
  calls in `mcp_server`). If a domain service currently lives only in a
  router (e.g. Meta comment reply/hide, inbox send), extract the service
  function first with tests, then call it from both router and executor.
- **Live provider reads:** only Meta IG/FB post lists are live reads (Graph
  GET, short cache); X reads stay DB-only to avoid paid API cost. No live
  reads in other tools.
- **Encryption:** `McpApprovalRequest.payload_encrypted` uses the same
  content encryption helper as `Ticket.body`; never log decrypted payloads.
- **Existing tests that pin read-only:** update intentionally (scope tests,
  catalog test, docs page assertions) and add negative tests proving read
  credentials cannot call scoped tools.
- **Migrations:** two new migrations total (Phase 0 scopes+audit, Phase 2
  approval requests). Check `alembic heads` before each; idempotent DDL;
  verify up/down/up locally; update tenant export/purge tests.
- **Global constraints:** never push; no subagents unless the user asks; keep
  `research-*.md` untracked files untouched; update `readiness-report.html`
  when each phase ships (replace this plan's pending row with Done + commit +
  test evidence).

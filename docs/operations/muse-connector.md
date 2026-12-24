# Meta Muse connector: build, deploy, submit

Order: build the flow -> deploy production -> verify in Muse -> submit the
Muse Connector Platform listing with real production links. Do not submit the
temporary `dev-api.sayvors.com` tunnel for review.

## 1. Build (done in repo)

- OAuth 2.1 account linking + discovery metadata + Dynamic Client
  Registration + PKCE + rotating refresh tokens + revoke.
- Consent page `<FRONTEND_URL>/mcp/authorize` with allow/deny, English +
  Arabic.
- Settings -> Connections (workspace owner only) shows OAuth-connected apps and lets the owner
  disconnect them; PAT tokens remain for custom connectors. MCP is included on
  every active plan and pauses automatically when the workspace plan/trial
  lapses (existing tokens resume after renewal). Migration
  `20261231290000_mcp_plan_access.py` backfills explicit trial end dates.
- New `sayvors_business_overview` tool answers "How many reviews do I have?"
  with all-time + recent totals, average rating, reply rate, locations and
  tickets.
- Public docs page at `<PUBLIC_API_URL>/api/v1/mcp/docs`.
- Migration `20261229120000_mcp_oauth.py` adds the OAuth tables.

## 2. Deploy checklist

1. Set production env:
   - `PUBLIC_API_URL=https://<production-api-host>` (public HTTPS; used by
     discovery metadata, WWW-Authenticate and the docs URL)
   - `FRONTEND_URL=https://<production-web-host>` (the consent page origin)
   - `COOKIE_SECURE=true`, production cookie domain/samesite as usual.
2. Run migrations: `alembic upgrade head` (head `20261229120000`).
3. Restart API + web + tunnels/reverse proxy. Verify from the public internet:
   - `GET https://<api>/.well-known/oauth-authorization-server` -> 200 JSON
   - `GET https://<api>/.well-known/oauth-protected-resource/api/v1/mcp` -> 200
   - `GET https://<api>/api/v1/mcp/docs` -> 200 HTML
   - `POST https://<api>/api/v1/mcp` without token -> 401 with
     `resource_metadata` in `WWW-Authenticate` (not 403/307)
4. In Muse app + WhatsApp: create/refresh the custom connector using the
   copied Muse prompt (or OAuth if Muse follows discovery). Ask:
   - "How many Google reviews did my business get this month?"
   - "Give me an overview of my business."
   - "Show my open support tickets."
5. Create a **reviewer test workspace** with sample reviews, tickets and
   reports, plus credentials that stay usable during review. Reviewers cannot
   depend on SMS/email codes or interactive MFA for the test account; document
   any regional limits.

## 3. Muse Connector Platform submission

Step 1 Overview:

- Connector name: `Sayvors`
- Company/developer: `Sayvors`
- Product website: `https://www.sayvors.com`
- Example prompts: review count for this month, 30-day review summary and top
  complaints, overdue support tickets, business hours and connected locations,
  recent monthly reports.
- Icon: `apps/web/public/Sayvors_Muse_Icon_512.png` (512x512 opaque RGB PNG).
- Payments: **My connector does not accept payments** (read-only; no
  purchases/checkout).
- Your name / work email: real legal name (matching government ID) and company
  email.
- Support: monitored support email (e.g. `support@sayvors.com`) or help URL.
- Privacy: `https://www.sayvors.com/privacy`
- Terms: `https://www.sayvors.com/terms`
- Anything else: read-only MCP connector for business owners; tools expose
  business facts, locations, reviews, review summaries, tickets, monthly
  reports; no write actions or payments.

Step 2 Technical specs:

- Existing MCP; hosted endpoint `https://<api>/api/v1/mcp` (Streamable HTTP,
  production only).
- Documentation URL: `https://<api>/api/v1/mcp/docs`.
- Authentication: OAuth account linking (read-only scope `sayvors:read`) with
  bearer PAT fallback for custom connector testing.
- Test credentials: workspace email/password + test review/ticket/report data,
  or an active reviewer token/consent path; keep usable throughout review.

Review expects: complete tasks you start, real value beyond browser browsing,
factual tool docs/classifications, sensitive writes require approval (none
here), tenant isolation, prompt-injection-safe tool output, immediate stop on
revocation, privacy/security answers consistent with the policy.

## Known follow-ups after this phase

- Per-credential rate limiting + `mcp_tool_calls` audit shipped in Phase 0.
  Phase 1 added 32 read-only tools (39 read tools; 40 with `sayvors_list_services`). Phase 2 added
  `sayvors:draft` + 7 draft tools + encrypted approval requests +
  `/dashboard/approvals`. Phase 3 adds `sayvors:write` (4 ticket/cancel write
  tools) and `sayvors:publish` (11 request-only action tools, including Google
  hours, location-details and services updates that report pending/accepted status) +
  executor that
  runs approved requests through existing domain pipelines after re-checking
  permissions/policies. Sayvors Guard v1 adds 6 tools: read `sayvors_guard_status`
  and `sayvors_list_guard_changes`; write `sayvors_monitor_location`,
  `sayvors_check_guard_now`, `sayvors_acknowledge_guard_changes`; publish
  request `sayvors_request_guard_restore`; read
  `sayvors_guard_performance_history`. P2 live GBP parity slice adds 13 more
  tools: 7 live read tools (`sayvors_google_profile`, `sayvors_google_attributes`,
  `sayvors_google_verification`, `sayvors_google_pending_edits`,
  `sayvors_search_google_categories`, `sayvors_list_google_media`,
  `sayvors_google_service_items`), saved competitor report
  (`sayvors_competitor_report`), and 5 approval-gated action requests
  (`sayvors_request_google_media_add`, `sayvors_request_google_media_delete`,
  `sayvors_request_google_post_update`, `sayvors_request_google_post_delete`,
  `sayvors_request_competitor_refresh`). Approval-gated review reply actions
  add 3 more (`sayvors_request_review_reply_edit`,
  `sayvors_request_review_reply_delete`,
  `sayvors_request_batch_review_replies`). Action-link + open/closed parity adds
  6 more: read `sayvors_list_google_action_links`,
  `sayvors_list_google_action_types`; publish requests
  `sayvors_request_google_action_link_create`,
  `sayvors_request_google_action_link_update`,
  `sayvors_request_google_action_link_delete`,
  `sayvors_request_google_open_override`). Guard competitor change monitoring
  adds `sayvors_list_competitor_changes`; live posts/performance add
  `sayvors_list_google_posts_live` and `sayvors_google_performance_live`.
  Guard Brand Protection adds 12 tools: 6 read (`sayvors_guard_brand_profile`,
  `sayvors_guard_brand_status`, `sayvors_guard_brand_alerts`,
  `sayvors_guard_brand_scans`, `sayvors_guard_brand_scan`,
  `sayvors_guard_alert_report_guide`) and 6 write
  (`sayvors_update_guard_brand_profile`, `sayvors_add_guard_brand_keyword`,
  `sayvors_remove_guard_brand_keyword`, `sayvors_run_guard_brand_scan`,
  `sayvors_update_guard_alert_status`, `sayvors_whitelist_guard_alert`), in
  addition to the earlier 7 Guard monitoring tools. Current catalog: 114 tools
  (68 read + 7 draft + 13 write + 26 publish requests); discovery advertises all four scopes, server-rendered PNG charts via
  <code>sayvors_create_chart</code> ship alongside the four read tools
  (`sayvors_today_brief`, `sayvors_local_rank_latest`,
  `sayvors_reviews_summary`, `sayvors_get_report`) also ship MCP Apps HTML
  widgets (`ui://sayvors/...`) with the same Markdown fallback for hosts
  without MCP Apps. Credentials can optionally be restricted to selected
  owned locations/channels with `channel_scope` (Settings token picker or
  OAuth consent); tools, resources, approvals and executor enforce the scope
  fail-closed. Phases 4 packaging/hardening remain
  (`docs/plans/2026-12-17-mcp-tool-catalog-expansion.md`).
- ChatGPT Apps directory, Gemini Enterprise/CLI docs, Alexa+ MCP add-on, Siri
  App Intents/Shortcut packaging (reuse the same OAuth MCP server).
- Optional test reviewers' own isolated tenant provisioning.

# MCP channel scope (location-scoped tokens)

Location-scoped MCP credentials let one workspace give an agency or a
per-branch AI client access to only selected Sayvors locations/channels
without changing Google connections, review workers or posting pipelines.
This document describes how the guard is implemented now.

## Invariants

0. **Credential management is owner-only.** Every token/connection/OAuth
   consent endpoint uses `require_owner`; team roles (including Admin with
   `settings.view`/`settings.edit`) cannot list, create, revoke or authorize
   MCP credentials. Settings hides the Connections tab for non-owners. Team
   members can still decide MCP approval requests through their normal
   inbox/branch permissions.

   **Active plan required; all active plans included.** MCP is available on
   every active plan (free trial, paid tiers, enterprise, custom plans and
   active promos) with no plan-tier upsell. `McpAuthMiddleware`, OAuth consent
   (`authorize/info` and `authorize/decision`), OAuth token/refresh,
   `POST /api/v1/mcp/tokens`, and MCP approval execution call
   `mcp_server/access.check_mcp_access()`. Lapsed paid terms (after the
   configured grace), ended free trials, expired subscriptions and missing
   active plans return `403 plan_inactive` with a clear message before any tool
   or provider call; verification failures fail closed (503). No existing
   credentials are deleted: list/revoke stay available and renewal restores
   access immediately. Free trials carry an explicit 14-day `period_end`
   (backfilled by migration `20261231290000_mcp_plan_access.py`) and have no
   paid grace; legacy paid rows with no term remain grandfathered. Other
   pipelines keep their existing entitlement behavior.
1. **Tenant first, scope second.** The MCP auth middleware resolves a PAT or
   OAuth access token to `tenant_id`, scopes and an optional `channel_scope`
   set. Tools never take the tenant from arguments.
2. **Default unrestricted, explicit restriction.** `channel_scope = NULL`
   (and API `[]`/omitted) means all locations, preserving legacy tokens.
   A non-empty JSON list of owned channel ids restricts the credential.
   Stored malformed values fail closed to an empty allowlist.
3. **Owned ids only.** PAT creation and OAuth authorization validate every
   requested channel id against `channels.user_id == tenant_id`; unknown or
   cross-tenant ids return 400. Max 100 ids, 64 chars each.
4. **Fail-closed tool wrapper.** `mcp_server/tooling.py` checks
   `scope.scoped_tool_allowed(tool_name)`. A restricted credential may call
   only tools in `scope.SCOPED_TOOL_NAMES`; every other tool is rejected with
   `ToolError` and audited as `location_scope_denied` before the body runs.
   New tools are therefore denied by default until made scope-aware.
5. **Scope-aware reads.** Allowlisted tools use shared helpers:
   `resolve_google_channel`/`resolve_channel` return `None` for out-of-scope
   ids; SQL reads call `apply_channel_scope`; explicit cross-branch ids are
   reported as not found; tenant-wide identity/team facts are filtered
   (`filter_facts_for_scope` hides team and other branches). Benchmark,
   competitor and AI-visibility tools are scope-aware too:
   `sayvors_compare_benchmark` selects only allowed Google channels when
   `location_id` is omitted and resolves explicit ids through the scope
   helper; `sayvors_ai_visibility` requires an allowed Google location;
   `sayvors_request_competitor_refresh` defaults to the oldest active allowed
   channel and its approval carries the requester scope. The stored Google
   Places peer set and saved benchmark bench have no channel column, so
   `sayvors_competitor_report`, `sayvors_list_competitor_changes` and the
   saved-peer rows of `sayvors_compare_benchmark` are exposed only when the
   credential's scope includes at least one owned Google location.
6. **Resources follow the same scope.** `sayvors://facts`, locations,
   today-brief, reviews, social inbox, reports, Guard changes,
   rank-grid/latest and approvals are filtered; workspace-wide
   `sayvors://guard/performance` raises `ResourceError` for restricted
   credentials; static skills/links/help remain public to any read token.
7. **Approval snapshot + executor re-check.** `approvals.create_request`
   stores `mcp_approval_requests.requester_channel_scope` from the active MCP
   context. `executor.execute_approved_request` resolves the request target
   channel (`channel_id` or `location_id`) and fails the request if it is
   missing or outside the snapshot. Cancellation/Guard/review actions
   re-check scope in their tools as well.
8. **No cross-tenant leak in errors.** Out-of-scope ids return generic
   not-found/no-location/no-ticket responses; wrapper denials name only the
   tool policy, not other branches.

## Data model

Migration `20261231280000_mcp_channel_scope.py` adds nullable JSON columns:

- `mcp_tokens.channel_scope`
- `mcp_oauth_codes.channel_scope` (carries consent choice through PKCE exchange)
- `mcp_oauth_connections.channel_scope` (auth reads it live, so changes apply
  immediately; refresh rotation preserves it)
- `mcp_approval_requests.requester_channel_scope` (execution snapshot)

All columns are `ADD COLUMN IF NOT EXISTS` and downgraded with
`DROP COLUMN IF EXISTS`.

## UI

- Settings → Connections: each new token has a branch/channel checkbox list
  fed by `GET /api/v1/mcp/scope-options`; none checked shows "All locations".
  Token rows display their saved scope.
- OAuth consent (`/mcp/authorize`): `authorize/info` returns owned channels;
  the picker posts `channel_scope` with the allow decision.

## Out of scope / limitations

- Google OAuth connections, location sync, review ingestion/AI reply and
  posting pipelines remain workspace-level services; this guard narrows only
  what an MCP credential can read/request.
- Tools that are workspace-wide by design (team, alerts, automations,
  Foodics, templates, category search, etc.) are denied to restricted
  credentials instead of guessed filters; use an all-locations connection for
  those.
- Competitor and benchmark reads are location-scope aware as described above,
  but their stored peer/bench tables are tenant-level public Google Places
  data with no branch column. They are allowed only when the scope contains at
  least one Google location; they cannot identify which branch's peer set was
  last refreshed.
- `workspace Auto Pilot` stays workspace-level; a branch-scoped credential
  can only create/auto-run requests for its allowed branches and cannot use
  non-allowlisted tools.
- Dashboard/API user access remains governed by team roles and branch
  permissions, not MCP token scope. Managing MCP tokens/connections and OAuth
  consent is the exception: it is restricted to the workspace owner.

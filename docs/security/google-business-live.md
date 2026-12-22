# Google Business Profile Live Reads and Approval-Gated Actions (P2)

## Scope

This documents the live Google Business Profile read tools
(`mcp_server/tools/google_live.py`) and approval-gated GBP media/post/competitor
actions (`mcp_server/tools/google_actions.py`,
`mcp_server/tools/competitors.py`, handlers in `mcp_server/executor.py`).

## Analytics Rollup Persistence

The Needs-attention analysis endpoints do not recompute from raw tables on
every page load:

- `get_rating_movement` stores monthly aggregates in `rating_monthly_rollups`
  with per `(tenant_id, scope_channel_id)` freshness stamps in
  `rating_rollup_stamps`. The stamp row is created with
  `ON CONFLICT DO NOTHING`, locked with `FOR UPDATE` on PostgreSQL, and
  refreshed when older than `ANALYTICS_ROLLUP_TTL_SECONDS` (default 300s).
- `guard_daily_counts` stores per-tenant/channel/all-locations daily change
  counts. `capture_channel` increments both scopes atomically via dialect
  upserts (`change_count = existing + new`), and migration
  `20261231260000_chart_rollups.py` backfills pre-existing `guard_changes`
  rows. Retention prunes daily rollups on the same window as `guard_changes`.

## Scheduled Competitor Refresh

- `analytics/competitor_refresh_worker.py` runs as the `competitor-refresh`
  worker loop (and in the dev API lifespan when background workers are on).
  It refreshes saved Google Places peers at most once per tenant per
  `COMPETITOR_SCHEDULED_REFRESH_HOURS` (default 24h), skipping tenants without
  the `benchmark_external` entitlement, without an active Google location, whose
  peers are still fresh, or whose Guard mode is off.
- Each sweep processes one keyset-paged batch
  (`COMPETITOR_SCHEDULED_BATCH_SIZE`, `COMPETITOR_SCHEDULED_CONCURRENCY`),
  isolates failures per tenant, and takes a per-tenant Redis lease
  (`competitor:refresh:{tenant_id}`) with an in-memory fallback when Redis is
  unavailable so retries cannot storm Places.
- Manual refreshes from the Guard page call
  `POST /api/v1/guard/competitors/refresh` (`locations.manage`,
  `benchmark_external` entitlement) and share
  `competitors.refresh_tenant_external_peers` with the Benchmark endpoint.
  `refresh_external_peers` locks the tenant row on PostgreSQL after the Places
  call so concurrent manual/scheduled refreshes cannot write duplicate change
  rows.
- Monitored fields are rating, review count, name, category, address, regular
  hours and photo count. Newly appearing or removed peers are recorded as
  `presence` change rows. An empty Places result preserves the saved peer set
  and logs a warning instead of wiping it. Migration
  `20261231270000_competitor_hours_photos.py` adds the snapshot columns.

## Live Read Tools

- Every live read resolves the tenant from the authenticated MCP credential
  (`current_tenant()`) and resolves the target location through
  `resolve_google_channel` (only `Channel.user_id == tenant` rows match by
  channel id, Google location id or listing key).
- Reads require an `active` Google channel with OAuth tokens. The client is
  built through `locations.service._google_client`, which decrypts tokens in
  memory and persists refreshed access tokens through the existing persister.
- Tools close their Google client in `finally`; Google/provider errors are
  returned as visible failure text, never converted into empty results.
- Output is bounded markdown tables (`limit` clamped; active attributes capped
  at 100, media at 100, verification requests at 30, options at 20).
- `sayvors_google_pending_edits` does not build its own client: it calls
  `locations.google_status.snapshot` (per-minute budget, cache, single-flight
  lock, alpha-to-stable fallback) so repeated MCP reads cannot exhaust shared
  Google quota. `force=true` skips the freshness check but still respects the
  budget.
- `sayvors_search_google_categories` uses
  `locations.service.list_google_categories` (channel resolution, category
  catalog authority, bounded results).
- Live action-link reads (`sayvors_list_google_action_links`,
  `sayvors_list_google_action_types`) use
  `channels.google_place_actions.GooglePlaceActionsClient` with the same
  owned-channel/token persistence guard; live local posts
  (`sayvors_list_google_posts_live`) and live performance
  (`sayvors_google_performance_live`) use the resolved location's Google
  client with bounded windows/display limits.
- Read tools require `sayvors:read` and pass through the shared MCP wrapper
  (scope check, per-credential rate limits, audit row, output cap).

## Approval-Gated Actions

None of these tools modifies Google synchronously. Each creates an encrypted,
tenant-scoped `mcp_approval_requests` row with `execution_kind` set. A human
approver with the kind permission and branch edit access (or workspace MCP
Auto Pilot when explicitly enabled) approves the request, which atomically
queues a durable `mcp.execute_action` job (`mcp-exec:<request_id>`); the
unified jobs worker runs the executor with the same policy re-checks. A stale
`executing` claim is recovered by the jobs reaper (bounded attempts).

| Kind | Permission | Executor re-validation and effect |
| --- | --- | --- |
| `google_media_add` | `channels.edit` | Active tokenized Google channel + branch access; URL must be http(s); image fetched through `core.pinned_http.fetch_pinned_media` (SSRF-guarded, 5 MB cap) at execution, never handed to Google as a URL; uploaded via `start_media_upload` / `upload_media_bytes` / `create_location_media`; category validation and fallback reported; gallery cache invalidated best-effort. |
| `google_media_delete` | `channels.edit` | Media resource name must be a full `accounts/{a}/locations/{l}/media/{id}` belonging to the target location's `_normalize_parent` prefix (checked at request time and again at execution); calls `delete_media`; cache invalidated. |
| `google_post_update` | `posts.create` | Post must be tenant-owned and carry `google_post_id`; executor calls `posts.service.update_google_post` (Google `localPosts.patch` + local mirror update). |
| `google_post_delete` | `posts.publish` | Post must be tenant-owned and carry `google_post_id`; executor calls `posts.service.delete_google_post` (Google delete + local mirror removal). |
| `competitor_refresh` | `analytics.view` | Re-checks Pro `benchmark_external` entitlement, `GOOGLE_PLACES_API_KEY` and an owned active Google channel at execution, then calls `analytics.competitors.refresh_external_peers` (paid Places lookup; upserts current peers + monthly history). When a stored peer's rating, review count, name, category or address changed it appends bounded `competitor_changes` audit rows and one `competitor_change` notification per changed competitor (max 20 per refresh); repeated unchanged refreshes create none. |
| `review_reply_edit` | `reviews.publish` | Reply must be tenant/branch-owned and pending/failed/posted; execution calls `reply_to_review` + `read_reply_state`, marks Google rejection `failed` visibly, updates the reply text/status, clears insight edited flag, mirrors outbound message and clears duplicate drafts. |
| `review_reply_delete` | `reviews.publish` | Reply must be tenant/branch-owned and posted; execution calls `delete_reply` (404 treated as already gone), marks reply `rejected`, clears reply external id/state/time and marks `ReviewInsight.replied=False`; failures leave the row posted and the request failed visibly. |
| `review_reply_batch_publish` | `reviews.publish` | 1-10 tenant/branch-owned pending replies from one location; execution re-checks each is still pending, posts sequentially through the same Google pipeline, reports per-item published/failed/skipped results with `partial`, and fails the request when nothing was published. |
| `google_action_link_create` | `locations.manage` | Active tokenized Google channel + branch edit; validates http(s) URI and action type; calls Place Actions API create. Duplicate (location,type,uri) is rejected by Google and fails visibly. |
| `google_action_link_update` | `locations.manage` | Validates the link resource name belongs to the location's `locations/{id}/placeActionLinks/` prefix; patches only allowed fields (`uri`, `placeActionType`, `isPreferred`, `isDisabled`) with an explicit updateMask. |
| `google_action_link_delete` | `locations.manage` | Validates the resource-name location prefix; calls Place Actions API delete; 404 is treated as already gone. |
| `google_open_override` | `locations.manage` | Active tokenized Google channel + branch edit; `CLOSED_PERMANENTLY` requires `confirm_permanent=true` in the stored request; patches only `openInfo.status`; invalidates the Google status cache and syncs Guard's `open_status` snapshot so our own approved change does not raise a change alert. |

Execution failures are recorded on the approval row (`status=failed`, bounded
`error`) with an append-only event so partial/refused provider operations stay
visible and retryable only as a new request. The media add fetch failure uses a
generic message to avoid turning the executor into an internal-network oracle.

## Not Yet Covered

Rank-grid competitor overlay and historical performance continuity beyond the
existing LocationDailyMetric sync are the remaining P2 polish items.

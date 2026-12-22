# Sayvors Guard (GBP Change Monitoring)

## Scope

Sayvors Guard monitors connected Google Business Profile locations, stores the
latest canonical snapshot, records field-level changes, notifies the workspace,
and lets a user request an approval-gated restore of previous values.

Code lives in `services/api/app/modules/guard/` (`models.py`, `fields.py`,
`service.py`, `worker.py`, `router.py`, `schemas.py`). MCP exposure is in
`services/api/app/modules/mcp_server/tools/guard.py`; restore execution reuses
the shared approval queue and executor (`mcp_server/approvals.py`,
`mcp_server/executor.py`). Migration:
`alembic/versions/20261231230000_guard_monitor.py`.

## Data Model

- `guard_states`: one row per channel (`channel_id` unique). Holds the latest
  canonical `fields` JSON snapshot (28 GBP fields plus attributes/services when
  readable), the latest 7-day performance summary, schedule/backoff fields
  (`last_checked_at`, `next_check_at`, `last_changed_at`, `last_error`,
  `consecutive_failures`) and `monitor_enabled`. One row per channel avoids
  unbounded per-tick snapshot history.
- `guard_changes`: append-only field-level differences (`tenant_id`,
  `channel_id`, `location_id`, `field`, `label`, `old_value`, `new_value`,
  `source`, `detected_at`) with acknowledgement and restore audit columns
  (`acknowledged_at/by`, `restored_at/by`, `restore_request_id`).

Historical changes are pruned by `retention.cleanup_guard_changes()` using
`settings.GUARD_CHANGE_RETENTION_DAYS` (default 365). Current snapshots are not
pruned.

## Snapshot Capture and Failure Safety

- Live Google reads (location, attributes, services, performance) happen
  **outside** database row locks. The compare-and-save runs in a transaction
  that locks the `guard_states` row with `SELECT ... FOR UPDATE`.
- If another capture finished after this fetch started (`last_checked_at >=
  started_at`), the result is discarded as `concurrent` and no duplicate change
  rows or notifications are written.
- Missing optional sources (attributes/services read failure) omit those keys
  from the live snapshot rather than storing an empty value, and `diff_fields`
  skips keys absent from either side. Transient read failures therefore never
  look like a field was cleared.
- The first capture is a silent baseline. Subsequent captures append one
  `guard_changes` row per changed field and send a `guard_change` notification
  linking to `/dashboard/guard?channel=<channel_id>`.
- On Google/credential failure the previous good snapshot is preserved, while
  `last_error`, `consecutive_failures` and an exponential `next_check_at`
  backoff are persisted.

## Worker and API

- `guard-monitor` worker (`app/workers/main.py`) runs a bounded sweep every
  `GUARD_WORKER_TICK_SECONDS` (default 300s), claims due monitored channels with
  a Redis lease, processes at most `GUARD_BATCH_SIZE` (50) with
  `GUARD_CONCURRENCY` (8) and a bounded `next_check_at` horizon. Default
  monitoring interval is `GUARD_SNAPSHOT_INTERVAL_HOURS` (12).
- API (`/api/v1/guard`):
  - `GET /locations`, `GET /locations/{ref}`, `GET /changes`: tenant-scoped,
    permission `locations.view`.
  - `PATCH /locations/{ref}` (monitoring toggle), `POST
    /locations/{ref}/check` (manual snapshot): permission `locations.manage`.
    Manual checks are rate-limited per tenant (30/hour, fail-closed).
  - `POST /changes/acknowledge`: permission `locations.view`.
  - `POST /restore`: permission `locations.manage`; creates an approval
    request only.
- Channel references resolve only within the authenticated tenant (channel id,
  listing key or Google location id).

## Approval-Gated Restore

`POST /api/v1/guard/restore` and the MCP tool
`sayvors_request_guard_restore` never write to Google synchronously.

1. Request creation validates that every selected change belongs to the
   tenant, all belong to one channel, were not already restored, are within one
   change per field, and that the field/value is on the restore allowlist
   (`fields.RESTORABLE_FIELDS`: title, phone, website, description, primary and
   additional categories, address/components, regular/special/more hours,
   service area, attributes, opening date, open/closed status, labels and
   services). Address components are combined with the current Guard snapshot
   into a complete `storefrontAddress` because Google rejects partial address
   patches. The channel must be an active Google connection with stored
   credentials.
2. A row is created in `mcp_approval_requests` with `kind="guard_restore"` and
   `execution_kind="guard_restore"`, an encrypted payload containing the
   approved field map and preview, and optional idempotency key.
3. Approval requires a human with `locations.manage`, or workspace MCP Auto
   Pilot when the owner explicitly enabled it. Approval atomically queues the
   durable `mcp.execute_action` job; the jobs worker runs the same executor
   and policy checks in the background, with bounded stale-claim recovery.
4. The executor calls `locations.service.update_profile(...,
   force_push=True, attributes_previous_override=<live attributes>)` so the
   forced push reaches Google even when the local profile still matches the
   pre-change value, and removes attributes added on Google.
5. Only fields Google actually accepted (`google_pushed`) are marked restored.
   Rejected fields stay unrestored and visible; partial results and rejections
   are reported in the approval result/error. Accepted fields are also written
   back into the local `guard_states` snapshot so the next scheduled capture
   does not raise a fresh alert for our own approved restore.

## MCP Tools and Token Creation

- `sayvors_guard_status` and `sayvors_list_guard_changes` (`sayvors:read`):
  tenant-scoped status and change history.
- `sayvors_monitor_location` (`sayvors:write`): toggle monitoring.
- `sayvors_check_guard_now` (`sayvors:write`): capture one live snapshot now
  (`source="mcp"`); shares the workspace `guard:check:<tenant>` limit of 30
  manual checks per hour, fail-closed.
- `sayvors_acknowledge_guard_changes` (`sayvors:write`): acknowledge 1-100
  tenant-scoped changes while keeping history and restore eligibility.
- `sayvors_request_guard_restore` (`sayvors:publish`): create restore approval
  request only.
- Personal token creation (`POST /api/v1/mcp/tokens`, workspace owner only via
  `require_owner`) accepts `auto_pilot: true`, which grants all four scopes and
  enables the workspace `auto_approve_actions` setting in one commit so a
  partial failure cannot leave a full-scope token without the setting. The
  Settings → Connections create form exposes this as the "Grant all
  permissions + turn on Auto Pilot" shortcut.

## Workspace Guard Mode, Daily Chart and Rollups

- `GET/PATCH /api/v1/guard/mode` expose and toggle the workspace Guard mode
  (derived from per-location `monitor_enabled`; turning off pauses every
  location, turning on schedules an immediate check). The Guard page shows the
  toggle and explains exactly what on/off do.
- `guard_daily_counts` stores per-tenant/channel/all-locations daily change
  counts, incremented atomically by `capture_channel` and read by
  `GET /api/v1/guard/changes/daily`. Migration `20261231260000_chart_rollups.py`
  backfills pre-existing changes; retention prunes it with `guard_changes`.
- `GET /api/v1/analytics/rating-movement` reads persisted monthly rollups
  (`rating_monthly_rollups` + `rating_rollup_stamps`) refreshed at most every
  `ANALYTICS_ROLLUP_TTL_SECONDS` (default 300s), with a per-scope stamp row lock
  to serialize refreshes.
- `GET /api/v1/guard/performance` returns a zero-filled daily trend (map/search
  impressions, calls, website clicks, directions) for one location or all from
  persisted `location_daily_metrics` rows; the MCP read tool
  `sayvors_guard_performance_history` exposes the same stored trend, and the
  Guard page renders it with a metric selector and 7/30/90-day windows.

## Competitor Change Monitoring

- Saved Google Places peers are refreshed at most once per tenant per
  `COMPETITOR_SCHEDULED_REFRESH_HOURS` (default 24h) by the `competitor-refresh`
  worker while Guard mode is on. Eligible tenants need the
  `benchmark_external` entitlement, an active Google location and
  `GOOGLE_PLACES_API_KEY`; sweeps are bounded and keyset-paged, with a
  per-tenant Redis lease and per-tenant failure isolation.
- Refreshes compare rating, review count, name, category and address against
  the previous snapshot, append `competitor_changes` rows and send up to 20
  `competitor_change` notifications per refresh.
- Manual refresh is available from the Guard page
  (`POST /api/v1/guard/competitors/refresh`, `locations.manage` +
  `benchmark_external`), Benchmark (`POST /api/v1/analytics/benchmark/external/refresh`)
  and MCP `sayvors_request_competitor_refresh` (approval-gated). Refreshes share
  `competitors.refresh_tenant_external_peers`; on PostgreSQL the tenant row is
  locked after the Places call so concurrent refreshes cannot duplicate change
  rows.

## Not In Scope (Yet)

- Google-managed identity fields (`latitude`, `longitude`, `place_id`,
  `maps_url`, `new_review_url`) stay alert/history-only because Google's API
  does not allow writing them. Restore now covers address components, labels,
  services and open/closed status in addition to the original profile fields.

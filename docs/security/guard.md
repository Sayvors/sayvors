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

## Brand Protection: Fake Listings & Unauthorized Edits

Migrations `20261231320000_guard_brand_protection.py`,
`20261231320100_guard_brand_scan_history.py`,
`20261231320200_guard_alert_scan_link.py`, and
`20261231320300_guard_brand_search_countries.py` add brand protection on top of
the same Guard module (`guard/brand_protection.py`, `guard/brand_worker.py`,
Guard API routes, and the Guard dashboard):

- `guard_brands`: one brand profile per workspace (`tenant_id` unique) with
  name, region code, `region_codes` (selected ISO search countries; empty list
  means worldwide), optional scan center/radius, official website domains,
  alert email, scan schedule and failure backoff. Brand setup auto-creates from
  the workspace business name / first Google channel. Brand-name scans are not
  area-limited: no location bias circle is sent; each selected country runs
  every keyword with that country code (bounded by
  `GUARD_BRAND_MAX_QUERIES_PER_SCAN`, default 40; max 10 countries).
- `guard_brand_keywords`: optional extra Arabic/English aliases searched
  through Google Places API (New) Text Search. The brand name itself is always
  searched automatically as the first query and is not stored as a removable
  keyword row. Aliases already covered by the brand name (containing it) or
  equal to a connected branch display name are rejected/pruned as redundant.
  Default cap is 8 total queries per scan (brand name + up to 7 extra aliases,
  configurable).
- `guard_whitelist_locations`: official branch `place_id`s and canonical
  name/phone/website/address/coordinates. Every connected Google channel is
  automatically synced into the whitelist; canonical values are not overwritten
  while a `DATA_TAMPERED` alert is active for that branch. Operators can add
  unconnected official branches manually; connected branches cannot be removed.
  Manual adds are validated against Google when a Places key is configured:
  `NOT_FOUND` ids are rejected with a 400, `movedPlaceId` is followed, and the
  resolved name/address fill empty fields. `validation_status`
  (`unchecked`/`valid`/`not_found`/`moved`) and `last_validated_at` are stored;
  `POST /api/v1/guard/brand/whitelist/validate` re-checks active branches
  (bounded) and flags dead/moved ids without deleting them.
- `guard_alerts`: unified threat log for `FAKE_LISTING` (brand-name result with
  an unknown `place_id`), `DUPLICATE_LISTING` (unknown place whose official
  phone matches a branch, or same normalized name + address) and
  `DATA_TAMPERED` (sensitive field mismatch on an official branch, from the
  merchant snapshot or the consumer view), `REVIEW_ANOMALY` (sudden rating/
  review-count drop or a 1-2 star review burst). Statuses are `OPEN`,
  `REPORTED`, `RESOLVED`, `IGNORED`. A partial unique index (`brand_id`, `place_id`,
  `alert_type` where status is `OPEN`/`REPORTED`) prevents duplicate active
  alerts; repeat scans update `last_seen_at` and the latest detected values
  instead of alerting again.
- `guard_brand_scans`: append-only, bounded scan history (manual/scheduled
  source, `ok`/`failed` status, keyword/candidate/new-alert counts, compact new
  alert refs, error text, `website_review`, `candidate_log`). Failed scans after
  backoff record a `failed` row; the overview returns the latest 15 scans
  ordered by time.

### Scanning and matching

- `guard-brand-scan` worker loop (`GUARD_BRAND_SCANNING_ENABLED`, tick 300s,
  batch 50, concurrency 4) leases each due brand in Redis, syncs the connected
  channel whitelist, runs at most `GUARD_BRAND_MAX_KEYWORDS` bounded Places
  Text Search calls (field mask: id, displayName, formattedAddress, location,
  national/international phone, websiteUri, googleMapsUri, businessStatus,
  consumerAlert, movedPlaceId, rating, userRatingCount, primaryType,
  pureServiceAreaBusiness; up to 60 results via `nextPageToken` pagination),
  caps candidates per scan, and records failure backoff on the brand row. A
  Google `consumerAlert` on a brand-matching listing adds the
  `google_consumer_alert` reason and raises it to high severity. When `GOOGLE_PLACES_API_KEY`
  is unset or a Places call fails, `GUARD_BRAND_FREE_MAPS_FALLBACK` (default
  true) falls back to `benchmark.mapsearch.search_places` (free Google Maps
  endpoint, fewer fields — no phone/website). Manual `scan-now` and the worker
  therefore still run without a Places key; setting the fallback to false
  restores the official-only behavior. The brand overview exposes both
  `places_configured` and `free_fallback_enabled`, and the dashboard labels
  fallback mode clearly.
- Each keyword keeps its configured language; Arabic-script terms always run
  as `ar`, and for Arabic-speaking countries (`ARABIC_COUNTRY_CODES`) an
  English term runs as `ar` too when the brand has Arabic script in its name
  or an alias. One official-phone query is added per scan (not per country).
- Matching is deterministic: NFKC/Arabic diacritic+letter normalization,
  exact/alias token containment and bounded fuzzy ratio; unrelated results are
  ignored. Candidate phone is normalized with `phonenumbers`; website hosts are
  normalized and official subdomains accepted. High severity requires a
  suspicious phone/website mismatch; ambiguous brand-name duplicates are
  `medium` for owner review. A candidate matching an official branch phone
  (or identical normalized name + address) becomes `DUPLICATE_LISTING`
  instead of `FAKE_LISTING`, with the official place id stored for the merge
  guide. LLM classification is not in the critical path.
- `capture_channel` reads the **consumer-facing** location too:
  `getGoogleUpdated` (`location` + `diffMask` + `pendingMask`) and the optional
  v1alpha `getExtended` (per-field edit lifecycle). Both are best-effort and
  never fail the capture. Merchant-vs-consumer value differences, pending
  edits and Google-updated fields create/update one `DATA_TAMPERED` alert with
  `origin` (`consumer_view` / `pending_edit` / `diff_mask` / `merchant_edit`),
  `pending_fields`, `edit_status` and `deadline_at` (detected + 4 days while an
  edit is pending). Sensitive merchant changes cover the core identity fields
  (`title`, phones, `website`, severity high) plus `description`, categories,
  hours, `open_status`, address components, `service_area`, `attributes` and
  `services` (severity medium). Restore remains the existing human-approval
  pipeline.
- `capture_channel` also snapshots review health (`review_insights` aggregate
  rating/count plus 1-2 star reviews first stored in 24h) into
  `guard_states.review_health`. A rating drop (>= 0.3), review-count drop
  (>= 3) or low-star burst (>= 3) creates/updates `REVIEW_ANOMALY` with the
  previous/current snapshot and links to the reviews page and Google's
  merchant extortion form. Never auto-reports.
- Owner actions never auto-report: alerts expose the Google Maps URI, the
  official Business Redressal Complaint Form URL, mark `REPORTED`/`RESOLVED`/
  `IGNORED`, and "this is my official branch" which whitelists the place.

### Alerts and API

- New alerts are batched: each scan (or tamper capture) creates ONE in-app
  `guard_threat` notification with the total count and breakdown and queues ONE
  transactional summary email through the durable email outbox to the brand
  alert email. The email uses the shared branded Sayvors shell (logo/header,
  summary tiles, "Open Sayvors Guard" CTA, support/footer links) and lists
  every new listing/edit with canonical Google Maps links
  (`google.com/maps/place/?q=place_id:<place_id>`) and the Google Business
  Redressal Complaint Form link. High-risk tamper emails include the 4-day
  owner deadline banner and no-guarantee/not-legal-advice wording.
  Batch idempotency key is `guard-scan:<scan_id>`; tamper captures use
  `guard-alert:<alert_id>`.
- Guard API additions (tenant-scoped, `locations.view` read /
  `locations.manage` write): `GET/PUT /api/v1/guard/brand`,
  `POST/DELETE /api/v1/guard/brand/keywords`, `POST/DELETE
  /api/v1/guard/brand/whitelist`,
  `POST /api/v1/guard/brand/whitelist/validate`, `POST /api/v1/guard/brand/scan-now`
  (10/hour/tenant, fail-closed), `GET /api/v1/guard/alerts`,
  `POST /api/v1/guard/alerts/{id}/status`,
  `POST /api/v1/guard/alerts/bulk-status` (bounded 200 ids, one transaction),
  `POST /api/v1/guard/alerts/bulk-whitelist` (bounded 200 ids, active
  FAKE_LISTING alerts only), `GET /api/v1/guard/brand/scans/{scan_id}`
  (tenant-scoped scan details with every alert created by that scan; legacy
  scans fall back to their stored alert ids),
  `POST /api/v1/guard/alerts/{id}/whitelist`,
  `POST /api/v1/guard/alerts/{id}/case` (case id/channel/outcome/submitted/notes),
  and `GET /api/v1/guard/alerts/{id}/evidence-packet` (complaint text, Maps
  URL CSV, evidence manifest with hashes, submission log, 2/4/6-week
  re-check reminders). Migration `20261231320200_guard_alert_scan_link.py`
  adds nullable indexed `guard_alerts.scan_id`; migration
  `20261231350000_guard_alert_case_tracking.py` adds case-tracking fields.
  The Guard dashboard
  Scans & results table links each row to `/dashboard/guard/scans/<scan_id>` with
  full scan metadata and alert details.
- Guard dashboard separates the page into two tabs:
  `Monitoring & edits` (Guard mode, how-monitoring-works guide, monitored
  locations, performance trend, change history, competitor changes) and
  `Brand protection`. The Brand Protection tab is laid out in order: official
  branches under the brand with add-branch instructions (Google Place ID Finder
  link + manual branch form), configuration (brand identity settings + keyword
  aliases), scans & results (last/next scan, scan-now, scan history table with
  new alert results), suspicious listings/alerts with suspicious vs expected
  values, Google Maps/report links and status actions, and the "How brand
  protection works" information section at the bottom. `/dashboard/guard#brand-protection`
  opens the Brand Protection tab.
- Provenance and readable change rendering: alert cards and change history show
  the detection trigger (`source`: scheduled worker, manual UI scan or MCP tool),
  the alert-level detection basis (`origin`: merchant profile diff, consumer-view
  difference, pending Google edit or diff mask) and the triggering keyword.
  Structured values (hours, attributes, services, lists) are formatted in
  `apps/web/lib/guard-format.ts`; pending/diff-mask entries with identical or
  unpublished values are shown as Google flags rather than before→after diffs;
  identical non-flag rows are hidden; long descriptions clamp with show
  more/less. Raw SQLAlchemy/asyncpg scan failures are summarized in the scans
  table and top banner (full error remains available via tooltip and scan
  detail). Google does not disclose who edited a profile (Business Profile UI,
  API/partner or Google), so the UI states the detection basis and never claims
  actor attribution. MCP `sayvors_guard_brand_alerts`,
  `sayvors_guard_brand_scan` and `sayvors_list_guard_changes` expose the same
  source/origin information and readable values.

### Website protection: lookalike domains & impersonation pages

Migration `20261231320400_guard_brand_website_protection.py` adds
`guard_brands.approved_domains` (JSON, partner/agency domains),
`guard_brands.website_scan_enabled` (BOOLEAN, default true) and scan metrics
`guard_brand_scans.website_queries`, `website_candidates`, `website_error`.
Migration `20261231320500_guard_brand_website_review.py` adds
`guard_brand_scans.website_review` JSON (bounded list of suppressed candidates
or shadow-mode findings with `host`, `domain`, `alert_type`, `reason`, `score`).
Migration `20261231330000_guard_brand_candidate_log.py` adds
`guard_brand_scans.candidate_log` JSON
(`{"locations": [...], "websites": [...], "truncated": {...}}`): bounded
per-candidate verdicts (official / alert / suppressed / not suspicious /
approved partner / not brand) with reason, score, fetch status/error and
discovery source, so the scan detail page shows what was checked and what was
fine instead of only what alerted.
Website protection lives in
`services/api/app/modules/guard/website_protection.py` (scoring, page analysis,
classification, review pass, scan orchestration), `website_discovery.py` (host
normalization, IDN skeletons, permutations, CT sources, DNS prefilter) and
`website_evidence.py` (RDAP, DNS, TLS, parked-domain heuristics, Google Web
Risk). It runs inside the same `scan_brand` run as Google listing checks
(scheduled worker and manual/MCP scan). It never auto-reports to Google,
registrars or hosting providers.

Alert types (place id `web:<registrable-domain>`, or `web:<host>` for official
subdomains):
- `LOOKALIKE_DOMAIN` - suspicious domain using/resembling the brand outside
  official/approved domains.
- `WEBSITE_IMPERSONATION` - page claims to be official or collects
  login/payment/OTP.
- `UNAUTHORIZED_AGENT_SITE` - unapproved site claiming to be an official
  branch/agent/dealer/distributor.
- `UNEXPECTED_SUBDOMAIN` - a high-risk subdomain certificate (e.g.
  `login.<official-domain>`) appeared in Certificate Transparency logs after
  the brand profile was created and is not in official/approved domains.

Discovery and analysis (deterministic, no LLM in the decision path):
- Public web search through `ai_visibility.search.search_public_web`
  (Bing RSS -> Bing HTML -> DuckDuckGo; 6h cache, tenant/global rate limits).
- `_search_query_plan` always queries the brand name first, then rotates extra
  queries by the brand's prior scan count: brand/alias + login/support/official/
  verify account in the script of each term (English or Arabic) plus the first
  official phone number. Configured aliases are included (bounded per scan by
  `GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES`, default 3).
- Certificate Transparency via `crt.sh` JSON with two URL forms and bounded
  retries (`GUARD_BRAND_WEBSITE_CT_ATTEMPTS`, default 2). CT outage is logged
  and does not fail a scan when public web search succeeded; if all discovery
  sources fail and website protection is the only source, the scan is marked
  failed.
- Up to `GUARD_BRAND_WEBSITE_MAX_FETCHES` (default 8) candidates are fetched
  through the SSRF-guarded, DNS-pinned `core.pinned_http.fetch_pinned_media`
  (timeout 6s, 512 KB cap, content types HTML/XHTML/plain text). Parsed signals:
  title, meta description, bounded visible text, forms/inputs, password field,
  payment fields, `tel:` links, official/agent claim phrases (English + Arabic),
  brand mention/title, official phone/address presence.
- Official domains come from `guard_brands.official_domains` and whitelist
  `official_website`; partner/agency domains from
  `guard_brands.approved_domains` (max 50). Approved domains are never flagged
  and are treated as official for listing checks too.

Phase 1 discovery and evidence (all bounded, fail-soft, no LLM):
- **Official-domain CT:** `website_discovery.lookup_official_ct` queries
  ctlogs.dev `/v1/hosts/{domain}` (default) and falls back to Cert Spotter
  `/v1/issuances?domain=...&include_subdomains=true` (optional bearer
  `SSL_MATE_CT_API_KEY`). Subdomains that are not official/approved, whose
  earliest certificate is **after** `guard_brands.created_at`, and whose label
  contains a high-risk keyword (or brand + suspicious keyword) are checked and
  can raise `UNEXPECTED_SUBDOMAIN` (`score_official_subdomain`). Generic hosts
  (`www`, `api`, `staging`, `mail`) stay quiet. Optional ctlogs.dev org search
  (`CTLOGS_API_KEY`) runs as a brand CT fallback when crt.sh fails.
- **Permutations:** `website_discovery.generate_domain_permutations` builds a
  bounded list (default max 200, `GUARD_BRAND_WEBSITE_MAX_PERMUTATIONS`) of
  typo variants, TLD swaps and brand+keyword domains (login/verify/support/
  official/care/service/agent/order/pay/payment/account/sa/ksa/gulf/admin) for
  the brand's ASCII tokens, interleaved across tokens. Each candidate is DNS
  resolved first (`resolve_public_ips` through `filter_registered_domains`,
  concurrency `GUARD_BRAND_WEBSITE_PERMUTATION_DNS_CONCURRENCY`, default 20)
  and only publicly resolving domains become candidates (`source=permutation`).
- **IDN / homoglyphs:** `website_discovery.idn_skeleton` decodes `xn--` labels
  and folds common confusables/digits (e.g. Cyrillic `а` -> `a`,
  `0` -> `o`, `1` -> `l`). A brand match found only after folding adds
  `homoglyph_domain`.
- **RDAP / DNS / TLS / favicon / clone similarity:** for the fetched candidates
  (`website_evidence.py`) we look up RDAP (IANA bootstrap, fallback
  `rdap.org`, cached bootstrap, raw JSON SHA-256), DNS A/AAAA/MX/NS/TXT, the
  TLS certificate summary (SHA-256, issuer, subject, SAN, validity), the
  favicon SHA-256 (bounded 64 KB), and compare page text shingles with the
  official homepage. Signals: `newly_registered_domain` (< 90 days),
  `parked_domain`, `no_mx_record`, `redirects_to_official`,
  `favicon_matches_official`, `page_cloned_from_official`.
- **Google Web Risk (optional):** when `GOOGLE_WEB_RISK_API_KEY` is set,
  fetched candidate URLs are checked with the Web Risk Lookup API (`URIs`
  search over MALWARE/SOCIAL_ENGINEERING/UNWANTED_SOFTWARE, 100k calls/month
  free) and flagged as `web_risk_flagged`. The non-commercial Safe Browsing API
  is never called.
- **Richer page evidence:** HTTPS fetches use
  `core.pinned_http.fetch_pinned_evidence` (same SSRF + DNS-pinning
  guarantees) and record HTTP status, final URL, redirect chain and a curated
  header subset. When the first fetch fails, one bounded fallback attempt uses
  the other scheme on the root path (many parked/forwarded domains only answer
  there) and the failure is recorded verbatim (`fetch_error`, `fetch_attempts`,
  `fetch_fallback_url`) instead of a generic "unreachable". Parsed signals add
  OTP prompts, IBAN/card/CVV fields, WhatsApp links, iframes, meta refresh and
  JS-only pages.
- **Review/suppression data:** suppression reasons are stored per scan in
  `guard_brand_scans.website_review` (and returned by the scan APIs); the full
  bounded verdict list is stored in `guard_brand_scans.candidate_log` and
  exposed on the scan detail API/page and MCP. Low severity findings (< 40) are
  created on the dashboard but never emailed or notified.
  `GUARD_BRAND_WEBSITE_SHADOW=true` records would-be findings in
  `website_review` with reason `shadow_mode` and creates no alerts.
  Registrar parking landers (e.g. Namecheap's "has been recently registered"
  page) are detected as `parked_domain` even when the first URL did not load.

Domain scoring (`score_domain` + `SIGNAL_WEIGHTS`, rule version
`brand_website_rules_v1`) is explainable: `brand_in_domain` (+35),
`brand_in_url_path` (+35), `typo_domain` (+35, SequenceMatcher >= 0.82 for
tokens >= 5 chars), `homoglyph_domain` (+15), `shared_hosting` (+10),
`suspicious_keyword` (+15), `multiple_suspicious_keywords` (+15),
`suspicious_tld` (+15), `hyphenated_domain` (+5), `brand_mentioned_on_page`
(+10), `brand_in_title` (+10), `login_form` (+25), `payment_form` (+25),
`otp_form` (+25), `official_claim` (+15), `agent_claim` (+20),
`official_phone_found` (+10), `official_address_found` (+10),
`favicon_matches_official` (+15), `page_cloned_from_official` (+20),
`newly_registered_domain` (+15), `web_risk_flagged` (+30), `parked_domain`
(-25), `redirects_to_official` (-20), `unexpected_official_subdomain` (+45),
`brand_in_subdomain` (+10). Severity: high >= 70, medium 40-69, low < 40. Each
finding stores `rule_version` and `rules: [{rule_id, weight, explanation}]`.
Shared-hosting user content is a candidate even when its parent domain is
ignored (`sites.google.com`, `*.pages.dev`, `*.vercel.app`, `*.netlify.app`,
`*.github.io`, `*.workers.dev`, `*.web.app`, `*.firebaseapp.com`,
`*.blogspot.com`, `*.glitch.me`); private suffixes are grouped per tenant
subdomain and `sites.google.com` reads the brand from the URL path. Real
Google/social/search hosts stay ignored.

Classification (`_classify`) and review pass (`review_website_finding`): page
evidence with brand mention + login/payment/OTP form -> `WEBSITE_IMPERSONATION`
(high); brand + official claim/phone/address -> `WEBSITE_IMPERSONATION`;
brand + agent claim -> `UNAUTHORIZED_AGENT_SITE`; official-domain CT
subdomain -> `UNEXPECTED_SUBDOMAIN`; lookalike without page evidence ->
`LOOKALIKE_DOMAIN`. The review pass suppresses weak lookalike-only matches
(score < 45, or < 60 without suspicious context), parked/redirecting pages,
typo-only domains that were neither reachable nor backed by extra evidence
(`unverified_typo_domain`, or `fetch_limit_reached` when the per-scan fetch cap
hit), and weak impersonation/agent findings; suppression reasons are stored in
`website_review` and `candidate_log`. One active website alert per domain is kept; escalating
lookalike -> agent -> impersonation updates the same alert in place and
triggers a fresh batched notification/email.

Actions:
- Owner reports go to Google Safe Browsing
  (`https://safebrowsing.google.com/safebrowsing/report_phish/`) or the
  registrar lookup (`https://lookup.icann.org/en/lookup?q=<domain>`), never
  automatically. `POST /api/v1/guard/alerts/{id}/whitelist` and
  `POST /api/v1/guard/alerts/bulk-whitelist` add a website alert's domain to
  `approved_domains` and mark it `IGNORED`.
- `GET /api/v1/guard/alerts/{id}/report-guide` (`guard/report_guide.py`) returns
  the Google Business Redressal guide for listing/edit alerts, and for website
  alerts returns Safe Browsing + registrar/ICANN links, RDAP registrar and
  abuse email when available, the domain/URL/signals, and copy-ready English
  and Arabic abuse report messages (subdomain alerts get their own checklist).
- Alerts, scan details and the report guide page are shown on
  `/dashboard/guard#brand-protection` and
  `/dashboard/guard/alerts/[alertId]/report-guide`; scan history links to
  `/dashboard/guard/scans/[scanId]` (including website query/candidate counts,
  warnings and the review/suppressed list).

Configuration (`services/api/app/config.py`):
`GUARD_BRAND_WEBSITE_ENABLED` (true), `GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES`
(3), `GUARD_BRAND_WEBSITE_MAX_CANDIDATES` (30),
`GUARD_BRAND_WEBSITE_MAX_FETCHES` (8),
`GUARD_BRAND_WEBSITE_FETCH_CONCURRENCY` (4),
`GUARD_BRAND_WEBSITE_FETCH_TIMEOUT_SECONDS` (6.0),
`GUARD_BRAND_WEBSITE_MAX_PAGE_BYTES` (524288),
`GUARD_BRAND_WEBSITE_CT_ENABLED` (true),
`GUARD_BRAND_WEBSITE_CT_TIMEOUT_SECONDS` (8.0),
`GUARD_BRAND_WEBSITE_CT_MAX_BYTES` (2097152),
`GUARD_BRAND_WEBSITE_CT_ATTEMPTS` (2),
`GUARD_BRAND_WEBSITE_MAX_PERMUTATIONS` (200),
`GUARD_BRAND_WEBSITE_PERMUTATION_DNS_CONCURRENCY` (20),
`GUARD_BRAND_WEBSITE_SHADOW` (false),
`GUARD_BRAND_WEBSITE_CTLOGS_ENABLED` (true),
`GUARD_BRAND_WEBSITE_CERTSPOTTER_ENABLED` (true),
`SSL_MATE_CT_API_KEY` (empty), `CTLOGS_API_KEY` (empty),
`GOOGLE_WEB_RISK_API_KEY` (empty).

### Media protection — gallery + review photos

Media protection runs inside the same brand scan on the brand's configured
`scan_interval_hours` cadence (scheduled worker, manual `Scan now`, MCP scan)
for every connected Google Business Profile location that has credentials.
Implementation: `services/api/app/modules/guard/media_protection.py`.

Coverage and source limits:
- **Gallery/profile media:** `locations.media.list` (owner Business Profile
  media, paginated by the existing client, bounded per location).
- **Review-attached media:** `locations.reviews.list` `reviewMediaItems`
  (attached photos/videos on customer reviews).
- Google's Business Profile API does **not** expose customer-contributed Maps
  photos or Street View/360 imagery; those are not covered and the report
  guide states this explicitly.
- Google's FIFE/thumbnail URLs are short-lived. The sync never stores those
  URLs; it downloads bytes when checking a new item and, for suspicious
  non-sensitive findings, stores one preview in Sayvors media storage
  (`/media-files/...`). Preview bytes for `nsfw`, `illegal_goods` and
  `abusive_hate` categories are **not** copied to storage
  (`preview_withheld: sensitive_category`); the alert keeps the categories,
  hash, summary, reasons and report guide.

Baseline vs new items (`guard_media_items`):
- First sync for each `(channel_id, source)` inserts a tiny sentinel row plus
  every existing item with `status=baseline` (gallery name or
  `review_id#index`, media kind, place/location). Baseline items are never
  downloaded or checked; only `last_seen_at` is refreshed on later syncs.
- Later syncs only queue unseen items (`status=pending`); items that failed a
  check are retried up to `GUARD_BRAND_MEDIA_MAX_ATTEMPTS` (default 3). A
  per-scan check cap (`GUARD_BRAND_MEDIA_MAX_CHECKS_PER_SCAN`, default 20)
  leaves extra new items `pending` for the next scan; a per-location cap
  bounds listing (`GUARD_BRAND_MEDIA_MAX_ITEMS_PER_LOCATION`, default 200) and
  the number of branches (`GUARD_BRAND_MEDIA_MAX_LOCATIONS`, default 20).
- Non-image/video media is metadata-only (no download/visual classification);
  its description/review text still goes through the deterministic checks.
- Per-location gallery or review listing failures are isolated, logged and
  recorded in `guard_brand_scans.media_error`; an item check failure is stored
  on the item (`status=pending|failed`, bounded error in `verdict`) and in the
  scan candidate log. Media errors never fail the scan.

Checks run cheapest-first:
1. SSRF-safe, DNS-pinned download (`core.http.assert_public_http_url` +
   `core.pinned_http.fetch_pinned_bytes`), size cap
   `GUARD_BRAND_MEDIA_MAX_BYTES` (default 8 MB), magic-byte raster check
   (JPEG/PNG/GIF/WEBP only; HTML/SVG rejected) and Pillow decode/decompression
   bomb check (40 MP ceiling).
2. SHA-256 fingerprint. Identical bytes reuse the first verdict
   (`engine=cached_hash`) so one scan never spends duplicate vision calls.
   If the owner marked a media alert `IGNORED`, future identical content is
   suppressed (`engine=hash_suppressed`, `reasons=[owner_ignored_same_content]`).
3. Deterministic metadata rules (`metadata_signals`) over gallery
   description/label and attached review text/name: URL, email and phone
   regexes (official hosts/phones ignored), contact/order keywords, scam/
   gambling/loan keywords, impersonation claims, abusive/hate, NSFW and
   illegal-goods keywords (English + Arabic). Any hit flags the item with
   explainable signals/categories and skips the vision call.
4. Optional multimodal vision classification when a model is configured
   (settings `GUARD_BRAND_MEDIA_VISION_MODEL`, else admin Platform config
   `banner_vision_model`, else `BANNER_VISION_MODEL`). One image per call via
   `llm.gateway.complete(..., purpose="guard.media_verdict")`; the prompt
   requires strict JSON `{verdict, categories, confidence, summary, reasons}`
   with concrete violation categories only (`spam_contact`, `scam_fraud`,
   `impersonation`, `abusive_hate`, `nsfw`, `illegal_goods`). It flags visible
   mobile/phone numbers, website links/URLs, email addresses, WhatsApp/Telegram
   handles, QR codes, spammy/scam offers, nudes/sexual content, hate speech/
   abusive content, impersonation and illegal goods. An unrelated but
   non-spammy/ordinary photo is **not** a violation category and stays clean;
   unknown categories (including legacy `unrelated`) are dropped and only
   allowed categories can alert. There is **no confidence floor**: any
   returned concrete violation category alerts (confidence is stored for
   transparency/severity only). The prompt receives the official branch
   name(s), official phone number(s) and official website(s) and explicitly
   excludes normal storefront/building/sign photos showing the business's own
   name/phone/website/address; a visibly written non-official mobile number/
   email/URL/QR code is flagged as `spam_contact` (and scam/impersonation
   content as those categories). Invalid JSON/model errors are retried
   failures, never silent clean results. With no vision model configured only
   step 3 runs and the verdict records `vision_skipped=not_configured`.

Alerting and actions:
- Suspicious items become `SUSPICIOUS_MEDIA` alerts
  (`place_id=media:<guard_media_items.id>`) with the official branch
  `place_id`, channel, source, categories/labels, confidence, summary,
  reasons/signals, model, content SHA-256 and preview metadata
  (`media_url`/`preview_withheld`). Severity is high for scam/impersonation/
  abusive/NSFW/illegal categories or confidence >= 0.9, otherwise medium.
- One batched in-app notification and one Sayvors-branded summary email cover
  the scan/batch alongside other alert types (`Suspicious photo` tile/card).
  Subjects/From never include attacker-controlled text; titles use the
  official branch name and fixed wording.
- `GUARD_BRAND_MEDIA_SHADOW=true` records suspicious items with
  `status=shadow` and candidate-log reason `shadow_mode`, creates no alerts/
  notifications/emails, and notes the count in `media_error` (same pattern as
  website shadow mode).
- Nothing is auto-deleted or auto-reported. **Explicit owner deletion for
  gallery media:** `POST /api/v1/guard/alerts/{id}/media/delete` (UI action
  `Delete from Google gallery`, with inline confirmation, `locations.manage`
  permission, rate limit 20/hour/tenant) deletes the flagged photo from the
  owner's Google Business Profile gallery via `locations.media.delete` using
  the alert's connected channel (owner/tenant checked), marks the alert
  `RESOLVED` with a note and the media item `removed`. It never runs from the
  scan worker or AI; only from the explicit owner click. Google `404` is
  treated as `already removed` and resolves the alert; `401/403` asks the
  owner to reconnect Google; other failures return a bounded 502 without
  changing the alert. Customer review photos cannot be deleted through
  Google's API (`400` explains this; the report guide tells the owner to use
  Report review / Report photo on Google Maps). `GET
  /api/v1/guard/alerts/{id}/report-guide` returns a media-specific copy-ready
  guide (Maps branch URL, media location gallery vs review, labels, SHA-256,
  explanation, checklist to delete gallery media or report the photo/review
  directly in Google Maps or via the Business Redressal Complaint Form,
  no-guarantee/not-legal-advice notes). The evidence packet manifest includes
  `manifest.media` and uses the official branch role in Google Maps URL rows.
  Marking the alert `IGNORED` suppresses identical content by hash;
  `RESOLVED`/`REPORTED` behave as other alerts.
- Scan records store `media_checked`, `media_baselined`, `media_flagged` and
  `media_error`; `candidate_log.media` holds bounded per-scan verdicts
  (`baseline` summary, `pending`, `clean`, `alert`, `shadow`, `failed`,
  `skipped` with `truncated.media`). The scan detail page, Guard Brand
  Protection UI (filter/label/evidence card/`Ignore photo`) and MCP status/
  alert/scan tools expose these readouts.
- Configuration (`services/api/app/config.py`): `GUARD_BRAND_MEDIA_ENABLED`
  (true), `GUARD_BRAND_MEDIA_SHADOW` (false),
  `GUARD_BRAND_MEDIA_VISION_MODEL` (""),
  `GUARD_BRAND_MEDIA_MAX_LOCATIONS` (20),
  `GUARD_BRAND_MEDIA_MAX_CHECKS_PER_SCAN` (20),
  `GUARD_BRAND_MEDIA_MAX_ITEMS_PER_LOCATION` (200),
  `GUARD_BRAND_MEDIA_MAX_ATTEMPTS` (3),
  `GUARD_BRAND_MEDIA_MAX_BYTES` (8388608),
  `GUARD_BRAND_MEDIA_TIMEOUT_SECONDS` (15.0),
  `GUARD_BRAND_MEDIA_RETENTION_DAYS` (90).
- Migration `20261231360000_guard_brand_media_protection.py` creates
  `guard_media_items` and adds the `guard_brand_scans.media_*` columns.

Retention: `retention.cleanup_guard_alerts`, `retention.cleanup_guard_scans` and
`retention.cleanup_guard_media` (registered in `cleanup_all`) prune
`RESOLVED`/`IGNORED` `guard_alerts`, `guard_brand_scans` older than
`GUARD_ALERT_RETENTION_DAYS` (default 365) and media rows not seen within
`GUARD_BRAND_MEDIA_RETENTION_DAYS` (default 90; baseline sentinel rows are
kept, suspicious preview files deleted best-effort with their row).
`OPEN`/`REPORTED` alerts are never pruned.

Not yet implemented (planned in `readiness-report.html#brand-protection-plan`):
rendered screenshot capture (Playwright), plan metering and the Places API
caching/data-retention compliance decisions.

MCP Brand Protection tools (`services/api/app/modules/mcp_server/tools/brand_protection.py`):
- Read (`sayvors:read`): `sayvors_guard_brand_profile`,
  `sayvors_guard_brand_status`, `sayvors_guard_brand_alerts`,
  `sayvors_guard_brand_scans`, `sayvors_guard_brand_scan`,
  `sayvors_guard_alert_report_guide`, `sayvors_guard_alert_evidence_packet`.
  Status/scan output includes media protection state, media counters/warnings
  and `SUSPICIOUS_MEDIA` alerts/candidate-log rows.
- Write (`sayvors:write`): `sayvors_update_guard_brand_profile`,
  `sayvors_add_guard_brand_keyword`, `sayvors_remove_guard_brand_keyword`,
  `sayvors_run_guard_brand_scan`, `sayvors_update_guard_alert_status`,
  `sayvors_whitelist_guard_alert`.
- Brand Protection is workspace-wide; location-restricted MCP credentials are
  denied fail-closed by the standard scoped-tool wrapper.

Tests: `services/api/tests/test_guard_brand_protection.py` (shared-hosting and
IDN/path-host scoring, permutations, RDAP/DNS/Web Risk evidence, official-domain
CT fallback and subdomain alerts, query rotation/aliases/Arabic, review pass
(unverified typo suppression, registrar-parking suppression, scheme fallback
with exact fetch errors), candidate log persistence for locations and
websites, shadow mode, low-severity notification gating, CT retries, website
batching/escalation, whitelisting, report guide, retention, consumer-view
tamper with pending-edit deadline, medium severity for non-identity fields,
duplicate-listing detection, Arabic-market language selection and the
official-phone query, Places pagination/consumer-alert fields, whitelist
validation (rejected NOT_FOUND, moved ids, stored status), and review-health
anomaly alerts with the extortion guide) and
`services/api/tests/test_mcp_brand_protection.py` (MCP read/write/profile/
scope) and `services/api/tests/test_guard_media_protection.py` (metadata
signals, strict vision JSON, image validation, baseline-then-new gallery +
review sync, source failure isolation, vision dedupe/low confidence, retry/
invalid image handling, shadow mode, ignored-hash suppression, per-scan check
cap, media-only scan + worker cadence, report guide/evidence packet/API/MCP,
retention cleanup).

## Not In Scope (Yet)

- Google-managed identity fields (`latitude`, `longitude`, `place_id`,
  `maps_url`, `new_review_url`) stay alert/history-only because Google's API
  does not allow writing them. Restore now covers address components, labels,
  services and open/closed status in addition to the original profile fields.

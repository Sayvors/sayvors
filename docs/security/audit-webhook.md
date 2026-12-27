# Audit request webhook

Public lead intake from the marketing site's `/audit` form. The site keeps its
own copy of each lead; this endpoint is the platform-side queue for the future
audit job + PDF email report.

## Endpoint

`POST /webhooks/sayvors-audit` (JSON, 64 KB body cap, unauthenticated except
for the shared-secret signature below; CSRF-middleware exempt because it is
server-to-server and never cookie-authenticated).

Headers sent by the client:

- `Content-Type: application/json`
- `User-Agent: Sayvors-Audit-Webhook/1.0`
- `X-Sayvors-Event: audit.requested`
- `X-Sayvors-Delivery: <uuid>` (unique per attempt; idempotency key)
- `X-Sayvors-Timestamp: <unix seconds>` (required; ±300 seconds allowed)
- `X-Sayvors-Signature: sha256=<hex>` (only required when
  `AUDIT_WEBHOOK_SECRET` is set)

Signature: HMAC-SHA256 with `AUDIT_WEBHOOK_SECRET` over
`<X-Sayvors-Timestamp>.<raw body bytes>` using the **raw** request body before
JSON parsing (never re-stringified JSON). Verification uses
`hmac.compare_digest`; missing/empty/mismatched `X-Sayvors-Signature` or a
timestamp older/newer than 5 minutes returns `401`. The endpoint **fails
closed**: when `AUDIT_WEBHOOK_SECRET` is empty it rejects every delivery with
`503` and stores nothing. Set the shared secret in both the sender and the API
environment (`services/api/.env` locally, `.env.prod`/`.env.production` or
secret manager in deployed environments) and restart the API.

## Processing

- Implementation: `services/api/app/modules/audit/` (`router.py`, `service.py`,
  `schema.py`, `models.py`).
- Valid body: `event` must be `audit.requested`; `contact.name` 2–120,
  `contact.email` valid + normalized lowercase, `contact.mobile` normalized to
  E.164 (default region SA: `0535643335` -> `+966535643335`),
  `contact.locale` `en`|`ar`; `business.place_id` nullable (forced null when
  `no_business_yet=true`), `business.gmaps_link` http(s) URL or null; `source`
  page/user_agent/ip bounded/truncated.
- Returns `200 {"ok": true, "status": "received"|"duplicate", "id": ...,
  "dedupe": null|"delivery"|"email"}` after the verified insert; invalid
  bodies return `422`, invalid JSON `400`, stale timestamp/signature `401`,
  unconfigured secret `503`, oversized body `413`.
- Idempotency: `X-Sayvors-Delivery` is the retry key (same delivery UUID
  returns 200 `duplicate` with `dedupe: "delivery"` and the same row), while
  normalized `contact.email` is the lead key (same email even with a new
  delivery UUID returns 200 `duplicate` with `dedupe: "email"` and the same
  lead; a new delivery + new email creates a new lead). Both columns are
  unique in `audit_requests`; concurrent duplicates are caught via
  `IntegrityError` and resolved to the existing row.
- Tables: `audit_requests` (migration `20261231370000_audit_requests.py`) with
  status `received` for the future audit job, raw payload, normalized contact,
  business and source fields.
- Admin notification: each newly created lead creates one durable
  `admin_notifications` row (`kind=audit_request`, `href=/audit-requests`), so
  the admin bell popup shows it as unread and clicking opens the leads page.
  Notification failure is logged and never fails the webhook after the lead is
  saved.
- Admin page: `apps/admin/app/(dashboard)/audit-requests/page.tsx` (nav:
  **Operations → Audit requests**) lists/searches/filters leads via
  `GET /api/v1/admin/audit-requests` (`require_admin` + admin rate limit;
  returned by `brand_protection`-independent audit service). It exposes no raw
  payload details in the table, only the normalized contact/business/source
  summary and status.
- Admin API route lives in `services/api/app/modules/admin/router.py`
  (`/api/v1/admin/audit-requests`) so the standard admin gate regression test
  (`test_every_admin_route_is_gated_except_login`) covers it.

## Audit worker, PDF report and email

- Implementation: `services/api/app/modules/audit/worker.py` (claim loop,
  retry/lease), `collect.py` (public Google data + SSRF-safe website fetch),
  `report.py` (deterministic scoring + bilingual HTML renderer + PDF
  fallback), `email/templates.py::audit_report_email`.
- Worker loop name: `audit-worker` (registered in `app/workers/main.py`; also
  started inline in `app/main.py` when `RUN_BACKGROUND_WORKERS=true`). With
  `RUN_BACKGROUND_WORKERS=false` (the dev `.env` default) run
  `python -m app.workers` or set `WORKER_LOOPS=audit-worker`; local API-only
  restart will not process leads.
- Claiming: bounded batch (`AUDIT_BATCH_SIZE`, default 20), concurrency
  (`AUDIT_CONCURRENCY`, default 2), optimistic conditional UPDATE on
  `(id, status, attempts)` so replicas cannot double-claim; stale `auditing`
  leases older than `AUDIT_LEASE_SECONDS` (default 600) are reclaimable;
  attempts capped by `AUDIT_MAX_ATTEMPTS` (default 3) with exponential backoff
  from `AUDIT_RETRY_BACKOFF_SECONDS` (default 300, capped 1h). Each lead runs
  in its own DB session.
- Lifecycle: `received` -> `auditing` -> `report_ready` -> `emailed`; transient
  errors -> `failed` + `next_attempt_at` retry; configuration errors (missing
  Places key with no Maps feature id, unknown Place ID) are terminal `failed`
  with `next_attempt_at=NULL` and an admin `warn` bell notification. Terminal
  transient exhaustion also notifies admins. Terminal failures never retry
  automatically; admin "Run again" resets `attempts/status/next_attempt_at`.
- Data collection: primary Google Places API (New) Place Details using
  `GOOGLE_PLACES_API_KEY` (name, category, address, phone, website, rating,
  review count, hours, photo count up to API cap, description, status, up to 5
  recent reviews). Optional free fallback when a Google Maps feature id is in
  the lead (`benchmark.placedetail` + `boq` bounded review sample), with
  unavailable fields explicitly marked `unknown` in scoring. Website homepage
  basics are fetched via the SSRF-safe, DNS-pinned `fetch_pinned_evidence`
  (8s, 512 KB cap): reachable, HTTPS, mobile viewport, title/meta description.
  `no_business_yet` leads skip collection and get the setup-guide report.
- Report/scoring (`audit_report` JSON on the row): deterministic weighted
  checks across Google Business Profile completeness, reputation/reviews and
  website basics; score 0-100 + grade; pass/warn/fail/unknown per check;
  priority recommendations (EN/AR). No LLM in the audit decision path.
- PDF: `report.py` renders bilingual EN/AR HTML (Sayvors-branded, A4, escaped
  values) and converts it with the existing Chromium/Playwright pipeline
  (`reports.pdf.render_pdf`; the production Docker image installs headless
  Chromium). When Chromium is unavailable (local dev), a Pillow text fallback
  produces a valid PDF (English text) so email delivery still succeeds.
  HTML and PDF are stored in private docs storage under bucket
  `audit-reports` (`<lead_id>/report.html` and `<lead_id>/report.pdf`), capped
  by `AUDIT_REPORT_MAX_BYTES` (default 10 MB).
- Email: `enqueue_email` (durable `email_outbox`, kind `notification`,
  idempotency key `audit-report:<lead_id>`) with the PDF attached (base64),
  localized subject/body, Sayvors shell, no-guarantee wording; tracking fields
  `email_status` (`pending|queued|suppressed|failed`), `emailed_at`,
  `email_outbox_id`, `email_error`. Actual delivery/retries remain the email
  outbox worker's job.
- Admin visibility/actions (`/api/v1/admin/audit-requests*`, all
  `require_admin` + admin rate limit; page `/audit-requests`):
  - list shows status, attempts, score/grade, last error, email status,
    report/email timestamps; polls every 15s;
  - `GET /{id}/report` streams the stored PDF (`application/pdf`);
  - `POST /{id}/run` resets a lead for a fresh audit run;
  - `POST /{id}/resend` re-queues the existing PDF email (new outbox
    idempotency key) and returns `email_queued`.
  - Completion/failure creates admin bell notifications
    (`Audit report ready: …` / `Audit failed: …`).
- Config (`services/api/app/config.py`): `AUDIT_WORKER_ENABLED` (true),
  `AUDIT_WORKER_TICK_SECONDS` (20), `AUDIT_BATCH_SIZE` (20),
  `AUDIT_CONCURRENCY` (2), `AUDIT_MAX_ATTEMPTS` (3),
  `AUDIT_RETRY_BACKOFF_SECONDS` (300), `AUDIT_LEASE_SECONDS` (600),
  `AUDIT_REPORT_MAX_BYTES` (10485760).
- Migration `20261231380000_audit_job.py` adds worker/report/email columns and
  the `(status, next_attempt_at)` index to `audit_requests`.
- Tests: `tests/test_audit_job.py` (scoring/escaping/AR rendering, PDF fallback,
  Places mapping + website check, worker success/AR/no-business, transient
  retry + terminal config failure, stale lease reclaim, admin list/report
  download/resend/run).

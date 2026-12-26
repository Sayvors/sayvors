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

Not built yet: the audit worker/job, result storage and automatic PDF email
report. `status` is ready for that lifecycle (`received` -> `queued` ->
`auditing` -> `reported`/`failed`).

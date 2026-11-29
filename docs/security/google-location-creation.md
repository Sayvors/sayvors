# Google location creation

Last updated: 2026-11-29.

## Implementation

Location creation follows Google's duplicate-check workflow:

1. The dashboard collects business name, primary category, storefront address, phone and website.
2. `POST /api/v1/locations/search` calls Google's `googleLocations.search` with the same storefront payload.
3. If a match is claimed by another owner, the UI offers Google's request-access URL and blocks creation of a duplicate.
4. `POST /api/v1/locations` checks locations already managed by the connected account before creation.
5. Sayvors resolves the category through `categories.list` with `languageCode=en` and the address's `regionCode`, then calls `accounts.locations.create` with `validateOnly=true`.
6. The real create call uses a client idempotency `requestId`; only after Google returns the new resource does Sayvors persist the `google_reviews` channel.

## Failure handling and abuse bounds

- Creation attempts are rate-limited to five per tenant per hour. The limit
  fails open if Redis is unavailable; the plan location quota still applies.
- Missing Google OAuth app secrets are logged as
  `Google location creation: OAuth API secrets not found (temporary)`.
  Development/test receive that temporary diagnostic; deployed tenants receive
  only `Location creation is temporarily unavailable. Try again shortly.`
- Google provider errors are normalized. Secret names, raw payloads, tokens and
  internal paths never reach the tenant response.
- Places being unavailable does not block creation: service areas are skipped
  and the location is created with its region. The merchant UI should continue
  to treat service areas as optional.

## Verification reminders

New locations get a `channel_verifications` row with status `pending` at
creation. The `location-verification-reminders` worker runs daily and never
calls Google:

- Keyset-scans at most 200 active Google channels per page.
- Sends only for pending, required, failed, under-review, guidelines,
  ownership-conflict, or unstarted states.
- Uses one Redis claim per channel/status with a seven-day TTL, so replicas
  cannot double-send.
- If Redis is unavailable it sends nothing and retries the next pass rather
  than risking notification spam.
- The verification page remains the live Google-state refresher; the worker
  only reminds from stored state.

## Verification methods

Sayvors supports the five methods Google exposes to merchants: `ADDRESS`
(postcard), `EMAIL`, `PHONE_CALL`, `SMS`, and `AUTO` (instant).

- `TRUSTED_PARTNER` is filtered out of the options and rejected by the request
  schema. It requires a Google-vetted partner token and is not available here.
- Video verification has no API method. When Google offers no eligible method
  (for example after a failed `AUTO` attempt), Sayvors directs the merchant to
  Google Business Profile and mirrors the state after refresh.
- The SPA sends the tenant language (`ar` or `en`) to
  `fetchVerificationOptions` and `verify`; Google's eligible methods can differ
  by language.
- Starting verification is limited to five attempts per tenant/channel/hour.
  PIN completion is limited to five attempts per tenant/channel/15 minutes.
  Both fail closed when Redis is unavailable, so SMS/postcard spam and PIN
  brute force cannot bypass the limiter.
- No-method responses carry a stable `provider_error_code` so the UI can
  localize instant-failed, under-review, attempt-failed, no-authority, and
  no-method states instead of showing one misleading message.
- Postcard options include Google's expected delivery window in the UI.

## Verification status alignment

The Verification page and the Locations page read the same source of truth:
the mirrored `channel_verifications` row. A row with `status = verified` or a
non-null `verified_at` marks the location verified. The Places ID / Maps URL is
only a fallback for older imports that predate verification records; when a
record exists, the record wins even if Google has since failed a re-check.

The list endpoint fetches the records for the page in one bounded query and
makes no Google call. The profile endpoint does the same for one channel. When
verification completes in the SPA, it invalidates the Locations query so a
cached row cannot stay “Unverified.”

## Account selection

A connected login can expose more than one Business Profile account. Sayvors
lists the distinct accounts from the tenant-owned Google channels at
`GET /api/v1/locations/google-accounts` and lets the create/search request carry
`account_id`. If no account is supplied, the previous behavior (first active
connected account) is unchanged. The endpoint makes no Google call and is
tenant-scoped.

## Per-location timezone

New locations store an optional IANA `timezone` in channel metadata, defaulted
from the merchant's browser. Google post scheduling prefers that value and
falls back to `GOOGLE_POST_TIMEZONE` when absent or invalid. This removes the
need for a global Saudi offset while keeping old locations compatible.

## Map pin without the Maps key

The draggable map needs `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY`. When that key is
missing, or when the address is ambiguous, the address step offers two
fallbacks:

- paste a Google Maps link (short share link or full URL), or
- type coordinates (`24.7136, 46.6753`).

`POST /api/v1/locations/map-pin` turns either into `latitude`/`longitude` for
the create payload. The address step also shows a screenshot guide with the
browser address bar highlighted, so a tenant can see exactly which URL to copy;
mobile users get a “Share → Copy link” note. Long links and coordinates are
parsed in-process with no network call. Short links (`maps.app.goo.gl`,
`goo.gl`) are resolved through
`fetch_pinned_final_url`, which applies the same SSRF guard and DNS pinning as
other user-supplied fetches, and additionally requires every redirect hop to be
in an exact Google-host allowlist. It uses HEAD, reads no page body, caps the
chain at three redirects, and times out after five seconds. The endpoint is
tenant-authenticated, rate-limited to 30 lookups per tenant per hour, and
returns coordinates only.

The pin is optional for precise addresses: Google geocodes the structured
address when no `latlng` is sent. The fallback exists for the cases where Google
returns `PIN_DROP_REQUIRED`.

## Operational readiness

`GET /api/v1/admin/google-readiness` (platform admin only) returns fixed-size
aggregates for the admin console at `/google-readiness`:

- channel totals by status, OAuth-token coverage, and distinct account count;
- verification coverage (locations with no record), awaiting/verified/failed
  counts, and requests pending longer than seven days;
- presence-only flags for the OAuth client, redirect URI and Places key.

The response never includes tenant ids, names, tokens, or secret values. Every
query is an aggregate with a bounded result and no per-tenant listing, so the
screen stays cheap as the fleet grows. It reads only Postgres and settings; it
never calls Google. Places stays informational: a missing key is reported as
degraded service-area/map enrichment, not as a blocked create.

## Security invariants

- A connected Google channel supplies the Business Profile account and OAuth tokens; the tenant cannot select an arbitrary account.
- `listing_key` is the Google location id, and a unique-index race reuses the existing channel instead of creating a second one.
- Google create permission is not assumed: 403 responses are surfaced as "must be an owner or manager with create access."
- A 409 from Google means the listing already exists, so the API rejects it rather than saving a local duplicate.
- Search results and Google errors are normalized; raw provider payloads are not rendered to the browser.
- `PIN_DROP_REQUIRED` means Google cannot locate the textual address precisely enough. Sayvors tells the merchant to create/pin it in Google Business Profile instead of guessing coordinates.

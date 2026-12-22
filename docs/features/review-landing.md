# Hosted Review Landing

Sayvors review-request links now open a Sayvors-hosted review page at
`<FRONTEND_URL>/review/<token>` instead of jumping straight to Google Maps.
The opaque `review_requests.token` remains the capability; no session is
required.

Locations also have a stable public share link in the readable form
`<FRONTEND_URL>/review/<location-name-slug>~<short-channel-code>` (for example
`/review/aster-coffee-olaya~uAbCd...`). The name prefix makes the URL
recognisable; the short code identifies the channel with one primary-key
lookup and no database write or migration. Legacy
`/review/rs.<channel_id>.<signature>` links that were already shared remain
valid. MCP read tools (`sayvors_list_locations`,
`sayvors_get_location_context`) and review drafts return the readable link
instead of a Google Maps URL, so an AI client can hand a business owner a link
to send to a friend. Opening a stable link mints a fresh single-visitor
`review_requests` row; the response carries its `session_token` and the page
uses that for the rating, feedback and Google handoff calls. Multiple people
can therefore use the same shared URL without overwriting one another's
responses.

## Flow

1. Customer opens the link (from WhatsApp, email, MCP-sent request, or the
   legacy `/api/v1/analytics/review-requests/<token>/click` URL, which now
   redirects to the hosted page).
2. `GET /api/v1/review-landing/{token}` returns the request location's public
   identity (`business_name`, `location`, `category`, `image_url`) and records
   the first click on the request. When `token` is a stable share token it also
   returns a per-visitor `session_token`; the public URL remains shareable and
   all later writes in the browser use that session token.
   - Name: `location_business_overrides.name` → Google channel display name →
     `users.business_name` → "Local business".
   - Image: preferred published `location_media` photo for the listing (cover
     → profile → oldest) → channel avatar → frontend illustrated fallback.
3. `POST /api/v1/review-landing/{token}/rating` upserts one `review_responses`
   row per request token. A share-link page also shows an optional visitor
   name field; the backend stores it on the per-visitor `ReviewRequest` only
   when no recipient name is already attached, so a public visitor can never
   overwrite a known contact's name. The same optional `name` is accepted on
   private feedback:
   - **3–5★**: returns three short review starter lines plus the verified
     Google review target. The `Continue to Google` button opens
     `GET /api/v1/review-landing/{token}/google`, which records the handoff
     and 302s to Google (only after a 3–5★ rating).
   - **1–2★**: returns `mode: "feedback"` with no Google URL. The page shows
     the private feedback form.
4. `POST /api/v1/review-landing/{token}/feedback` accepts a 1–2★ rating and a
   bounded message, encrypts it with the channel message cipher, and stores it
   on the response row. No Google handoff is available for that rating.
5. The dashboard's sidebar **Customer feedback** page
   (`/dashboard/customer-feedback`) and Reviews → Ask for review read
   `GET /api/v1/analytics/review-feedback`: paginated responses (decrypted for
   the owning tenant) plus average rating, per-star counts, private-note count
   and Google handoff count.
6. MCP review-request drafts and send requests embed the public Sayvors review
   link; the executor swaps either the hosted link or a legacy Google link for
   `{link}` before delivery so each recipient gets a fresh tracked session
   token. Per-recipient sends from Ask for Review (WhatsApp browser handoff,
   Instagram/Messenger inbox send, email, bulk, MCP) attach the contact name to
   the request. When a caller supplies only a phone, the backend fills the name
   from an active Foodics customer by phone hash, then from the latest named
   inbox thread. Instagram/Facebook sends use the existing inbox provider; a
   provider rejection flips the request to `failed` through
   `POST /api/v1/analytics/review-requests/{id}/failed` so the log never claims
   a rejected DM was sent.

## Implementation map

| Area | File |
|------|------|
| Model (`ReviewResponse`) | `services/api/app/modules/analytics/models.py` |
| Migration | `services/api/alembic/versions/20261231310700_review_landing_responses.py` |
| Domain service | `services/api/app/modules/analytics/review_landing.py` |
| Public API | `services/api/app/modules/analytics/review_landing_router.py` |
| Tenant feedback API | `services/api/app/modules/analytics/router.py` |
| Link generation | `services/api/app/modules/analytics/review_requests.py` (`tracked_link`, `resolve_review_channel`) |
| Public page | `apps/web/app/review/[token]/page.tsx` + `review-landing.css` |
| Dashboard page + panel | `apps/web/app/dashboard/customer-feedback/page.tsx`, `apps/web/components/dashboard/ReviewFeedbackPanel.tsx` |
| MCP public link | `services/api/app/modules/mcp_server/tools/{overview,locations,drafts,actions}.py`, `executor.py` |

## Security and scale notes

- Public endpoints reveal only the selected location's public identity; no
  contact details or customer tokens are returned. Share-link responses return
  a freshly minted per-visitor session token needed for writes, never the
  stable share secret.
- Public writes and Google redirects are IP rate-limited in production; write
  rate limiting fails closed if Redis is unavailable.
- Feedback is encrypted at rest and decrypted only inside the tenant-scoped
  dashboard query. Contact names are bounded, control-character-stripped and
  only ever returned to the owning tenant; public GET responses never expose
  them.
- Review page writes are exempt from cookie CSRF middleware because the path
  token is the credential and no cookie-authenticated state is accepted; the
  Next.js auth probe treats `/review/` as public.
- Google redirect targets must pass an https Google-host allowlist; otherwise
  the API falls back to a Google Maps search URL built from the location name.
- `review_responses` has a unique `review_request_id`, a 1–5 rating check
  constraint, and `(user_id, created_at)` / `(user_id, rating)` /
  `(channel_id, created_at)` indexes for dashboard reads.
- Token URL responses use `no-referrer` and `no-store` in `next.config.ts`.

# Hosted Review Landing

Sayvors review-request links now open a Sayvors-hosted review page at
`<FRONTEND_URL>/review/<token>` instead of jumping straight to Google Maps.
The opaque `review_requests.token` remains the capability; no session is
required.

## Flow

1. Customer opens the link (from WhatsApp, email, MCP-sent request, or the
   legacy `/api/v1/analytics/review-requests/<token>/click` URL, which now
   redirects to the hosted page).
2. `GET /api/v1/review-landing/{token}` returns the request location's public
   identity (`business_name`, `location`, `category`, `image_url`) and records
   the first click on the request.
   - Name: `location_business_overrides.name` → Google channel display name →
     `users.business_name` → "Local business".
   - Image: preferred published `location_media` photo for the listing (cover
     → profile → oldest) → channel avatar → frontend illustrated fallback.
3. `POST /api/v1/review-landing/{token}/rating` upserts one `review_responses`
   row per request token:
   - **3–5★**: returns three short review starter lines plus the verified
     Google review target. The `Continue to Google` button opens
     `GET /api/v1/review-landing/{token}/google`, which records the handoff
     and 302s to Google (only after a 3–5★ rating).
   - **1–2★**: returns `mode: "feedback"` with no Google URL. The page shows
     the private feedback form.
4. `POST /api/v1/review-landing/{token}/feedback` accepts a 1–2★ rating and a
   bounded message, encrypts it with the channel message cipher, and stores it
   on the response row. No Google handoff is available for that rating.
5. The dashboard (Reviews → Ask for review → Customer feedback) reads
   `GET /api/v1/analytics/review-feedback`: paginated responses (decrypted for
   the owning tenant) plus average rating, per-star counts, private-note count
   and Google handoff count.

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
| Dashboard panel | `apps/web/components/dashboard/ReviewFeedbackPanel.tsx` |

## Security and scale notes

- Public endpoints reveal only the selected location's public identity; no
  contact details, tokens, or internal IDs are returned.
- Public writes and Google redirects are IP rate-limited in production; write
  rate limiting fails closed if Redis is unavailable.
- Feedback is encrypted at rest and decrypted only inside the tenant-scoped
  dashboard query.
- Review page writes are exempt from cookie CSRF middleware because the path
  token is the credential and no cookie-authenticated state is accepted; the
  Next.js auth probe treats `/review/` as public.
- Google redirect targets must pass an https Google-host allowlist; otherwise
  the API falls back to a Google Maps search URL built from the location name.
- `review_responses` has a unique `review_request_id`, a 1–5 rating check
  constraint, and `(user_id, created_at)` / `(user_id, rating)` /
  `(channel_id, created_at)` indexes for dashboard reads.
- Token URL responses use `no-referrer` and `no-store` in `next.config.ts`.

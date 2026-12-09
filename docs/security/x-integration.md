# X (Twitter) Integration

How the X channel is implemented now: what authenticates it, what the
webhook trusts, what the assistant may do with it, and what it honestly
cannot cover. This is the durable "how it works" document; per-task history
lives in `docs/plans/2026-12-07-x-twitter-integration.md`.

## Where it lives

| Piece | Location |
|---|---|
| OAuth + token storage | `app/modules/channels/x/oauth.py`, `service.py` |
| Connect API | `app/modules/channels/x/router.py` (`/api/v1/channels/x/...`) |
| Webhook ingress | `channels/x/webhook_router.py`, `webhooks.py` |
| Event processing | `channels/x/events_worker.py`, `normalizer.py`, `consumer.py`, `send.py` |
| Mentions | `channels/x/mentions.py`, `mentions_router.py` |
| Publishing | `channels/x/publish.py` (registered in `channels/publish/service.py`) |
| Analytics | `channels/x/analytics.py`, `analytics_worker.py` |
| Cost guard | `channels/x/budget.py` |
| Models | `XOAuthTransaction`, `XWebhookEvent`, `XActivitySubscription`, `XMention` (`channels/models.py`) |

## Connect: OAuth 2.0 with PKCE

- **Only OAuth 2.0.** OAuth 1.0a is retired by X on 2027-01-31. The app is a
  confidential *Web App* client: the client id/secret never leave the server.
- **State is server-side.** The browser carries an opaque random `state`; only
  its SHA-256 is stored (`x_oauth_transactions.state_hash`), bound to the
  tenant, with a 10-minute expiry and a single use enforced by a conditional
  `UPDATE ... WHERE status='pending'` (rowcount arbitrates; it works on
  Postgres and SQLite).
- **State is browser-bound.** Connect also sets a short-lived httpOnly nonce
  cookie (`oauth_bind_x`); only its hash is stored. The callback must present
  both the state and the cookie, so an authorize URL planted on another
  browser cannot link that person's X account to the attacker's tenant.
- **Tokens are encrypted at rest** with the channel encryption key.
  `offline.access` is always requested because X access tokens live two hours;
  refresh rotates the refresh token, under a row lock so two workers can never
  spend the same one. A refused refresh (`400/401`) marks the channel
  `expired` instead of retrying forever.

## Webhook ingress

Endpoint: `/api/v1/channels/x/webhooks` (exempt from CSRF because it
authenticates by signature, like the Meta ingress).

- **CRC (GET)** is answered only after validating the request: `crc_token`
  must be exactly 48 URL-safe Base64 characters, and the request signature
  (HMAC over `crc_token=<token>&nonce=<nonce>`) must match. Signing an
  arbitrary token would make the endpoint a signing oracle.
- **Events (POST)**: HMAC-SHA256 of the **raw body** with the OAuth 2.0
  client secret, Base64, compared in constant time. The OAuth2 header is
  preferred; the legacy OAuth 1.0a header is accepted during migration.
  Bodies are capped at 1 MB and the edge is rate-limited.
- **Fast path only**: verify → persist the raw delivery → enqueue to the
  outbox → `200`. X allows 10 seconds; all AI work happens in the worker.
- **Idempotency**: X retries and may deliver duplicates. `x_webhook_events`
  is unique on X's `event_uuid`, and the outbox uses `x:<event_uuid>` as its
  dedupe key, so a retry is acknowledged but never processed twice.

## Event processing

`x-events` (Kafka, via the transactional outbox) is consumed by the
`x-events` worker: one message per poll, offset committed only after the DB
outcome is durable.

- `dm.received` → `normalizer.normalize_dm` → `ChannelMessage` (content and
  contact id encrypted) → AI reply lifecycle.
- `post.mention.create` / `post.reply.create` / `post.quote.create` /
  `post.repost.create` → `x_mentions`, unique per `(channel_id, post_id)`.
- Deliveries X never sends are recovered by a bounded DM poll
  (`GET /2/dm_events`, 15 min cadence, per-channel Redis lock, persisted
  `since_id`) and a mentions backfill (5 pages per pass) that only runs when
  no webhook is configured.

## What the assistant may do

- **DMs** may be answered automatically: one reply per inbound burst (the
  newest message owns it), only inside a 10-minute window (backfilled history
  is never answered), only when the channel's auto-reply setting is on and
  the thread is in AI mode. A send that is ambiguous is never retried - it
  could double-message - and the inbound row's `ai_reply_status` is the
  one-shot lifecycle.
- **Public mentions are never answered automatically.** A reply is a draft a
  human confirms; the row is claimed with a conditional UPDATE before the
  network call, a definite X refusal returns it to `drafted`, and an
  ambiguous outcome stays `sending` with an error.
- The business facts the assistant quotes come from the shared facts layer,
  so X replies know the same hours, phones and services as WhatsApp.

## Cost control

X bills the app owner per call (DM read $0.010, DM create $0.015, Post create
$0.015/$0.200 with a URL, media metadata $0.005, `dm.received` webhook event
$0.010), so every X action is metered per tenant BEFORE it is made
(`channels/x/budget.py`, the single choke point):

- **Monthly per-action caps are the durable limit.** Units land in
  `x_usage_daily` (one row per tenant/day/action, units + estimated bill in
  micro-USD); the month total is the sum of the day rows. Reserving takes
  today's row `FOR UPDATE`, so concurrent workers cannot both spend a
  tenant's last unit at any worker count. A reserved unit is never refunded:
  an ambiguously-failed X call may still have been billed, so refunding
  would under-count real money.
- **Limit resolution:** tenant override (`tenant_subscriptions.x_limits_override`)
  → plan `plans.x_limits` → code defaults (`ACTION_SPECS`: e.g. 50 DMs, 50
  Posts, 10 with-URL Posts, 500 mentions fetched, 1000 poll pages per month),
  then the admin-granted `x_action_bonus` is added on top — so "give this
  tenant 20 more DMs" is plan-independent and survives plan changes, exactly
  like `message_bonus`. Explicit JSON `null` at any layer means unlimited.
- **Outbound writes reserve before the call** (AI/human DMs, mention replies,
  publish-job Posts + media uploads, Post deletes). **Page reads peek before
  each fetch and record what landed** (DM polling, mentions backfill,
  analytics batches). **Inbound webhook events are metered but never
  blocked**: X bills them on delivery whether we process them or not, and
  dropping a delivered DM to save a cent would lose a customer.
- **Visibility:** the tenant sees used/limit/remaining + estimated cost per
  action in the X hub (`GET /channels/x/usage`, also embedded in `/status`);
  an admin sees the same numbers with limit provenance on the tenant page
  and edits absolute caps and bonus actions there
  (`GET/PUT /admin/tenants/{id}/x-usage[/limits]`).
- `X_DAILY_BUDGET_USD` remains as a global daily safety ceiling in Redis
  (`x:spend:<tenant>:<yyyy-mm-dd>`). It is a cost control, not a security
  control, so it fails open (with a warning) when Redis is unavailable rather
  than muting the assistant; the monthly DB caps fail closed, because a DB
  that cannot count must not authorise spend it cannot see.

Rate limits shape the design as much as price: DM read/send are 15 requests
per 15 minutes per user, so webhooks are the primary ingress and polling is a
bounded fallback.

## Coverage limits (honest)

- **Legacy DMs only.** `dm.received` covers X's unencrypted DM system.
  Encrypted X Chat is a different stack (`chat.received`, the Chat API plus
  X's encryption SDK) and is not covered. Measure the split before deciding
  to build it; a customer writing via X Chat would otherwise get silence.
- **The profile is read-only.** X API v2 has no profile-update endpoint; the
  hub displays the synced profile and links to x.com.
- Quote posts are Enterprise-only on X, so the composer never offers them.

## Known gap

`x_webhook_events.payload` keeps the raw delivery (including DM text) for
replay and debugging. Message text is also stored encrypted in
`channel_messages`, so the raw copy should get a retention window (or be
cleared once `processed_at` is set) before it accumulates.

# X (Twitter) Integration

How the X channel is implemented now: what authenticates it, what the
webhook trusts, what the assistant may do with it, and what it honestly
cannot cover. This is the durable "how it works" document; per-task history
lives in `docs/plans/2026-12-07-x-twitter-integration.md`.

## Where it lives

| Piece | Location |
|---|---|
| OAuth + token storage | `app/modules/channels/x/oauth.py`, `service.py` |
| Connect/API + usage | `app/modules/channels/x/router.py` (`/api/v1/channels/x/...`) |
| Webhook ingress | `channels/x/webhook_router.py`, `webhooks.py` |
| Event processing | `channels/x/events_worker.py`, `normalizer.py`, `consumer.py`, `send.py` |
| Polling fallback | `channels/x/poll_worker.py` (DM poll + mentions backfill) |
| Mentions | `channels/x/mentions.py`, `mentions_router.py` |
| Publishing | `channels/x/publish.py` adapter; metering in `jobs/handlers/post_publish.py`; registry in `channels/publish/service.py` |
| Analytics | `channels/x/analytics.py`, `analytics_worker.py` (hourly) |
| Subscriptions | `channels/x/activity.py` (create on connect, delete on disconnect) |
| Cost metering + caps | `channels/x/budget.py`; `XUsageDaily` (`channels/models.py`); limits on `Plan`/`TenantSubscription` (`billing/models.py`) |
| Models | `XOAuthTransaction`, `XWebhookEvent`, `XActivitySubscription`, `XMention`, `XUsageDaily` |
| Tenant UI | `apps/web/components/channels/x/` (hub, mentions queue), `lib/x-status.ts` |
| Admin UI/API | Tenant page "X usage & limits" section (`apps/admin`), `admin/router.py` |

## How the pieces fit together

**Connect.** Tenant clicks Connect in the X hub → `POST /channels/x/connect`
creates a server-side PKCE transaction → browser authorizes on x.com →
callback exchanges the code, stores encrypted tokens on the tenant's
`Channel` row (`platform="x"`, `listing_key` = X user id), syncs the profile
snapshot, and best-effort creates the Activity subscriptions (below). A
failed subscription never fails the connect — polling covers DMs meanwhile.

**Inbound DM.** X pushes `dm.received` (or the 15-minute poll finds it) →
`ChannelMessage` row in the shared inbox tables → the consumer may generate
one AI reply (rules below) and send it as an outbound DM. Humans reply from
the shared inbox; that send path (`x/send.dispatch_x`) draws on the same
metering as AI sends.

**Mention → reply.** X pushes `post.mention.create` / `post.reply.create`
(quote/repost events also stored) → `x_mentions` queue → a human drafts and
confirms a reply in the hub's Mentions tab → atomic claim → `POST /tweets`
with `reply.in_reply_to_tweet_id`. Never automatic.

**Publish.** The shared publish pipeline (composer, scheduling, job runner)
hands the X adapter a caption + optional media URL + fresh token. The
adapter uploads media (base64 image, or initialize/append/finalize for
video) and creates the Post. Scheduling/deletion-job plumbing is shared;
the job handler reserves the tenant's monthly Post/media caps before any
billable call, and deletes reserve the delete cap via
`publish/service.delete_published_from_platform`.

**Profile + analytics.** `profile.update.*` webhooks apply before/after
values straight onto the stored snapshot (no fetch). The hourly analytics
pass refreshes followers + per-Post public metrics; the profile read in
that pass is the heal path for any missed profile event.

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
- **One X account, one workspace.** Webhook events identify the account by X
  user id only, so a second tenant connecting the same X account is refused
  (`account_in_use`) rather than splitting that account's DMs between two
  tenants. Legacy duplicate rows route to the oldest channel deterministically
  and log the collision.
- **Reconnect merges metadata** (it never replaces it), so the polling
  cursors survive a re-consent and history is not re-read.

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
  contact id encrypted, like every platform) → AI reply lifecycle. A whole
  delivery is ingested before any reply runs, so the burst rule sees every
  message in it.
- `post.mention.create` / `post.reply.create` / `post.quote.create` /
  `post.repost.create` → `x_mentions`, unique per `(channel_id, post_id)`.
- `profile.update.*` (picture, banner, screenname, handle, bio, geo, url,
  badges) → `apply_profile_update`: the event's `after` value is written
  into the stored `x_profile` snapshot (and `avatar_url`/`display_name`)
  with no API fetch. Only the five hub-rendered subtypes are subscribed;
  the rest are ignored if ever delivered.
- Deliveries X never sends are recovered by a bounded DM poll
  (`GET /2/dm_events`, 15 min cadence, per-channel Redis lock, persisted
  `since_id`) and a mentions backfill (5 pages per pass) that only runs when
  no webhook is configured. Newly recovered DMs go through the same reply
  lifecycle; already-stored ones belong to the webhook path.
- A bounded subscription reconciler runs alongside the poll (10 channels
  per tick) so an account that connected before an event type shipped, or
  whose XAA create failed once, heals without a manual reconnect.
- After processing, the raw delivery is reduced to its envelope keys
  (`event_uuid`, `event_type`, `filter`): the DM text lives encrypted in
  `channel_messages`, not in a plaintext ledger forever.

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
- **Read metering mirrors X's own dedup**: X charges a resource read once
  per UTC day however often it is re-read that day (re-reads still return
  fresh data). So `user_read` (profile/followers) and `post_read` (Post
  metrics, per Post returned) are counted only on the day's first pass, and
  day rows are resource-scoped (`user_read:<hash>`) so two X accounts in one
  workspace count as the two billable resources they are while sharing the
  workspace's month cap. That makes the hourly analytics cadence free after
  the first pass of the day.
- **Profile freshness is webhook-first**: we subscribe to the five
  `profile.update.*` events the hub renders (picture, banner, screenname,
  handle, bio); the handler applies X's before/after value to the stored
  snapshot with no API fetch. X has no wildcard, so each subtype is a
  subscription (self-serve cap 1,500 app-wide): core DM/mention events are
  created first and profile events last, so at the cap they degrade to the
  daily followers read, which remains the heal path and also carries the
  followers count (per-follow events at $0.010 each would cost more than
  the $0.010/day read). Existing accounts gain the new subscriptions on
  reconnect.
- **Visibility:** the tenant sees used/limit/remaining + estimated cost per
  action in the X hub (`GET /channels/x/usage`, also embedded in `/status`),
  their published Posts with live public metrics and totals
  (`GET /channels/x/posts`), and a 30-day follower trend; an admin sees the
  same numbers with limit provenance on the tenant page and edits absolute
  caps and bonus actions there (`GET/PUT /admin/tenants/{id}/x-usage[/limits]`),
  or plan-level caps on the Plans page (`plans.x_limits` via the plans API).
- `X_DAILY_BUDGET_USD` remains as a global daily safety ceiling in Redis
  (`x:spend:<tenant>:<yyyy-mm-dd>`). It is a cost control, not a security
  control, so it fails open (with a warning) when Redis is unavailable rather
  than muting the assistant; the monthly DB caps fail closed, because a DB
  that cannot count must not authorise spend it cannot see.

Rate limits shape the design as much as price: DM read/send are 15 requests
per 15 minutes per user, so webhooks are the primary ingress and polling is a
bounded fallback.

## Publishing

Posts belong in the shared publish pipeline, not the X hub: the composer,
scheduling, job runner, Posts list and scheduled removal are platform-wide
machinery (`channels/publish/`, `jobs/handlers/post_publish.py`,
`post_delete.py`). The X adapter (`x/publish.py`) owns only what's
X-specific:

- **Text**: 280 characters unless the account has Premium; over-length text
  is refused, never truncated (the composer caps at 280 for the same reason).
- **Media**: one attachment per Post — image/GIF as a single base64 upload,
  video via initialize → append chunks (4 MB) → finalize → poll processing
  status. Media is fetched from our own uploaded-media URL with a 25 MB cap.
- **Scheduling**: X has none; Sayvors' scheduler runs the job at `scheduled_at`
  and the adapter then publishes immediately.
- **Metering**: the job handler reserves `post_create` (or
  `post_create_with_url` when the caption carries a link) plus
  `media_upload` when media is attached, before the adapter runs; a refusal
  fails the job with the limit reason shown in the Posts feed. Deletes
  reserve `post_delete` in `delete_published_from_platform` and in the
  publish router's direct-delete paths. A job retry after a partial failure
  reserves again, mirroring X billing each attempt.
- **No quote Posts** (Enterprise-only on X) and **no profile editing** (no
  v2 endpoint) — the hub shows the synced profile and links to x.com.

## Workers and configuration

| Loop (`WORKER_LOOPS` name) | Cadence | Job |
|---|---|---|
| `x-events` | continuous (Kafka `x-events`, 12 partitions) | Consume webhook envelopes; normalize DMs/mentions/profile updates; drive AI replies |
| `x-dm-poll` | 15 min | Poll `GET /2/dm_events` per active channel (cursor + Redis lock); mentions backfill only when no webhook id is configured |
| `x-analytics` | hourly | Followers + profile heal read, per-Post public metrics onto publish jobs |

All three are registered in `app/workers/main.py` alongside the Meta loops
and obey the same one-place rule (workers ON in exactly one process).

| Setting | Meaning |
|---|---|
| `X_CONNECT_ENABLED` / `NEXT_PUBLIC_X_CONNECT_ENABLED` | Gate new connections only (never existing channels' messages). On locally, off in staging/production. |
| `X_CLIENT_ID`, `X_CLIENT_SECRET` | X app OAuth 2.0 confidential client (Developer Console, app inside a Project). |
| `X_REDIRECT_URI` | OAuth callback (`/api/v1/channels/x/callback`). |
| `X_WEBHOOK_ID` | App-wide webhook id from registration; empty = no subscriptions, polling only. |
| `X_WEBHOOK_URL` | Public HTTPS URL registered with X (no port). |
| `X_DAILY_BUDGET_USD` | Daily per-tenant USD safety ceiling (default $5; 0 disables). The monthly caps in `budget.py` are the durable limit. |

## Operations

1. **Register the webhook once per app** (public HTTPS URL reachable, API
   running so CRC passes): from `services/api`,
   `python ../../scripts/x_register_webhook.py` (`--list` / `--validate ID`
   / `--delete ID` for the lifecycle). Put the printed id in `X_WEBHOOK_ID`
   and restart the API.
2. **Subscriptions are created on connect** with the channel's user token:
   3 core (`dm.received`, `post.mention.create`, `post.reply.create`) + 5
   profile subtypes = 8 per account. The self-serve app cap is 1,500
   subscriptions (≈187 accounts; Enterprise raises it to 75,000) — at the
   cap, profile subscriptions fail last (logged) and daily reads heal.
   Accounts connected before a new event type shipped gain it on reconnect.
3. **Disconnect** (`DELETE /channels/{id}`) removes the X subscriptions and
   revokes the token best-effort before deleting the channel row, so a
   disconnected account stops generating billable deliveries.
4. **Prerequisite**: the X app must be enrolled in a Project with API
   credits — until then every X call returns `403 client-not-enrolled` and
   the integration cannot be live-tested (see readiness report).

## Coverage limits (honest)

- **Legacy DMs only.** `dm.received` covers X's unencrypted DM system.
  Encrypted X Chat is a different stack (`chat.received`, the Chat API plus
  X's encryption SDK) and is not covered. Measure the split before deciding
  to build it; a customer writing via X Chat would otherwise get silence.
- **The profile is read-only.** X API v2 has no profile-update endpoint; the
  hub displays the synced profile and links to x.com.
- Quote posts are Enterprise-only on X, so the composer never offers them.

## Known gaps

- Nothing has run against the live X API yet: the app must be enrolled in a
  Project with API credits (`403 client-not-enrolled` until then), so the
  webhook/subscription/publish paths are mock-tested only.
- Encrypted X Chat (`chat.received`) is not covered; measure the split on
  live traffic before deciding to build it.
- Inbound DM media attachments are dropped (text DMs only): an
  attachment-only DM is stored with a placeholder and never AI-answered.
- Video uploads make several X requests (init/append/finalize/status) but the
  meter counts one media unit; DM polls are metered per event returned while
  X dedups reads per resource per day, so the internal estimate can drift
  from the X invoice in either direction (the caps, not the estimate, are the
  enforcement).

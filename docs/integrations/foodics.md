# Foodics POS Integration

How Sayvors is wired to Foodics: what authenticates it, what the webhook
trusts, what gets mirrored where, and what honestly is not built yet. This is
the durable "how it works" document; the product plan lives in the Foodics
master plan.

Foodics is a **data source**, not a messaging channel: it never appears in the
`channels` platform enum. Its connection is a `pos_connections` row.

## Where it lives

| Piece | Location |
|---|---|
| Models | `app/modules/integrations/foodics/models.py` |
| OAuth | `oauth.py` (authorize, token, revoke) |
| Connect lifecycle | `service.py` (start, complete, disconnect, reauth, branches) |
| API client | `client.py` (v5, Bearer, 401/403/429 mapping) |
| Webhook ingress | `router.py` `POST /webhook`, `webhooks.py` (token, dedupe key) |
| Event worker | `events_worker.py` (`foodics-events`) |
| Menu mirror | `sync_worker.py` (`foodics-sync`) |
| Rate window | `ratelimit.py` (90/min per connection) |
| API surface | `/api/v1/integrations/foodics/*` |
| UI | Channels entry + `/dashboard/channels/foodics` hub (`apps/web/components/integrations/`) |

## Hosts (sandbox vs production)

| | Sandbox | Production |
|---|---|---|
| Consent screen | `console-sandbox.foodics.com` | `console.foodics.com` |
| API (v5) | `api-sandbox.foodics.com/v5` | `api.foodics.com/v5` |
| Token | `POST /oauth/token` at the origin root | same |

`FOODICS_API_BASE` decides both (a base containing "sandbox" points the
consent screen at the sandbox too), so a sandbox token can never be minted
against the production console by accident.

## Connect (F0)

- `POST /integrations/foodics/connect` (`channels.connect`) creates a
  server-side transaction: the state is opaque, stored **hashed**, bound to
  the tenant, bound to the initiating browser (nonce cookie, only its hash
  stored), single use (conditional UPDATE) and expires in 10 minutes.
- The callback claims the state, checks the browser, exchanges the code
  (valid 600 s) and stores the access token **encrypted** with the channel
  key.
- The Foodics token **never expires**. A 401/403 is therefore treated as
  revocation: the connection flips to `needs_reauth`, and the tenant must
  reconnect. Only an explicit disconnect calls `DELETE /v5/tokens/client`.
- **Whoami at connect** (`GET /v5/whoami`, no scope needed) records the
  business id/name, the business reference webhooks are routed by, the country
  and the granted scopes. It is best effort: a failed read never undoes a good
  connect, but without it the connection is only routable once an event names
  a reference we already stored.
- Disconnecting also retires the catalog items mirrored from that
  connection, so the assistant stops quoting a POS that is gone (manual
  catalog items are untouched).

## Webhooks (F5)

Endpoint: `POST /api/v1/integrations/foodics/webhook?token=<secret>`
(CSRF-exempt: server-to-server, no cookies).

- Foodics **does not sign** deliveries, so the URL capability is the secret:
  constant-time compared, never logged, and **fail closed** when
  `FOODICS_WEBHOOK_SECRET` is unset.
- Fast path only: verify → store the raw event → outbox (`foodics-events`) →
  `200`. Foodics retries twice and blocks a URL that errors 100 times a
  minute, so no work happens inline. Bodies are capped at 1 MB.
- **No event id exists** in their payload: the dedupe key is derived from the
  entity id + its timestamps (order/customer), entity type/id + envelope time
  (menu), or a body hash. A redelivery is stored and applied once.
- The `foodics-events` worker routes an event to its tenant connection by the
  business reference (an event never creates or picks a tenant by itself),
  normalizes it into a PII-light summary (phone hash + encrypted phone, never
  raw), and marks it processed. Unknown businesses stay in the ledger with a
  warning.

Event names we consume: `order.created`, `order.updated`,
`order.delivery.created/updated`, `customer.order.created/updated`,
`customer.created`, `menu.updated` (the entity id is then fetched).

## Branches (F4)

`GET /integrations/foodics/branches` reads `GET /v5/branches` (bounded
pages), and `PUT /integrations/foodics/branches/{id}` maps a branch to one of
**this tenant's Google location channels** (foreign or non-Google ids are a
404). `pos_branch_links.channel_id` is SET NULL when the location is deleted.
The hub UI suggests matches by name only - never auto-commits.

## Menu mirror (F1)

`sync_worker.sync_menu` copies `GET /v5/products` into the shared
`catalog_items` through `pos_product_links`:

- bounded pages, one slot from the per-connection 90/min window per page;
- a payload hash means an unchanged product costs no write;
- Foodics-owned facts (name, price, availability, image, SKU) are refreshed,
  but a tenant's `active` choice is never flipped back on;
- removed products are retired **only after a complete pass** (a rate-limited
  run can never empty a catalog).

## Customers (F3 - Guest Graph)

`customer.*` webhooks fill `pos_customers` (keyed by connection + Foodics
customer id, matched by `phone_hash`). The `guest` source of the reply context
renders the returning customer's profile - name, order count, last order,
loyalty flag and (only when Foodics sends it) the points balance. Sparse
events never erase a known name or loyalty state, and loyalty is never
estimated. The merge into Lead fields happens in the messaging engine, which
already owns that rule; this module only supplies the data.

## Orders (F2 - Order Lens)

Orders are cached in `pos_orders` (unique per connection + Foodics order id),
fed by `order.*` webhooks and a bounded backfill from `GET /v5/orders`. The
`orders` source of the shared reply context
(`assistant/reply_context.py`) renders the customer's recent orders for an
inbound DM, matched by `customer_phone_hash` - the raw phone is never stored
or printed. Sparse update events never erase known fields, and a contact with
no match (or another tenant's contact) gets no block at all.

Still to verify in the sandbox: the exact order filter parameters, the meaning
of the numeric `status` codes, and which order events Foodics sends in
practice.

## Limits and rules

- **90 requests/minute per access token per IP.** Two layers: a window per
  connection (one busy tenant cannot starve another) and one shared
  "do not call until" gate fed by Foodics' own response headers
  (`retry-after`, `X-RateLimit-Remaining`), because their policy blocks the
  **IP**: 10 consecutive 429s in 10 s → 60 s block, 60 x 401/403 in 60 s →
  1-hour block. A 429 therefore pauses every caller on the host, and a
  revoked token parks its connection instead of hammering.
- Every request sends `Accept` and `Content-Type: application/json`
  (required) and `Authorization: Bearer`.
- Webhook URL must be HTTPS and answer within 5 seconds.
- Tokens are per business; one connection per tenant in v1.
- All Foodics timestamps are UTC.

## Configuration

```
FOODICS_CONNECT_ENABLED=false
FOODICS_CLIENT_ID=
FOODICS_CLIENT_SECRET=
FOODICS_REDIRECT_URI=https://dev-api.sayvors.com/api/v1/integrations/foodics/callback
FOODICS_API_BASE=https://api-sandbox.foodics.com/v5
FOODICS_WEBHOOK_URL=
FOODICS_WEBHOOK_SECRET=
NEXT_PUBLIC_FOODICS_CONNECT_ENABLED=false   # web, build time
```

## Status (honest)

Shipped and tested against fakes: connect/token vault/reauth/revoke,
webhook ingress + ledger + normalizer, branch mapping (API + UI), menu
mirror, rate window.

Not shipped: revenue analytics (F6), the
monthly brief (F9), marketplace listing (F10).

Never yet exercised against Foodics itself: the OAuth round-trip, pagination
(assumed `page` + `meta.current_page/last_page`), payload field names and
scopes. The sandbox is the next gate.

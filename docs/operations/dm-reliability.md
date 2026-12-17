# DM reliability & failure recovery

Covers outbound DM retries, failed-bubble resends, multi-part WhatsApp
recovery, and admin replay of failed `message.received` events.

## Failure taxonomy (Meta Graph)

`app/modules/channels/meta/providers/base.py`

| Failure | Meaning | Handling |
| --- | --- | --- |
| `MetaTransportError` (connect error / connect timeout) | Request provably never reached Meta | Bounded retry (3 connect attempts in `_graph`; caller-level `call_with_provably_unsent_retry` adds up to 3 attempts for IG/Messenger sends), then a visible failed row |
| HTTP 429 with `Retry-After` | Meta rejected before creating a message | Caller-level bounded retry honors `Retry-After` seconds or HTTP-date, capped at 5s wait; after 3 attempts a visible failed row |
| `MetaAmbiguousError` (read timeout, broken response, write error) | Request may have landed and Meta sends have no idempotency key | **Never auto-retried.** IG/Messenger record a failed row (`Delivery outcome unknown: ...`) then re-raise so the events worker files the outbox event `ambiguous` (terminal). WhatsApp keeps the inbound row `pending` and re-raises. |
| Other `MetaAPIError` (4xx/5xx) | Provider answered with an error | Existing caller handling: visible failed row (permanent), or transient pending retry for WhatsApp AI replies |

Regular `MetaAPIError` carries `retry_after: float | None` parsed from
`Retry-After` (`parse_retry_after`). Only 429 and connect failures are retried
by `call_with_provably_unsent_retry`; 5xx stays with the caller's taxonomy so a
potentially processed request is not blindly duplicated.

## Resend failed outbound bubble

- `POST /api/v1/inbox/messages/{message_id}/resend` (`inbox.reply` + channel
  edit access) resends one failed outbound **text** DM with its exact stored
  content and recipient on WhatsApp, Instagram, Facebook or X.
- The original row remains `status="failed"` as audit history; on success it
  gets `superseded_by_message_id` pointing at the newly created sent row. A
  repeat request returns the existing replacement without calling the provider
  again.
- On failure the provider error is written back to the original failed row and
  the row stays resendable.
- WhatsApp resends consume plan/quota through the normal send path. A
  human-authored resend restores human mode for the thread; AI resends keep
  AI attribution.
- Inbox bubble shows **Resend** only for failed text rows that are not already
  superseded; superseded rows render as failed history labelled Resent.

## Multi-part WhatsApp AI replies

Migration `20261230120000_dm_reliability` adds:

- `channel_messages.ai_reply_plan` — encrypted JSON plan of the rendered reply
  (parts, interactive choices, follow-up markers) stored before the first send.
- `channel_messages.reply_part_key` — `<inbound wamid>:<part index>` recorded
  on each delivered outbound part.

On retry after a transient failure, `_handle_message_received` checks the
stored plan instead of treating the first delivered part as the whole reply.
The retry reuses the exact rendered parts (no second LLM/splitter call), skips
parts already recorded as `sent`/`delivered`/`read`, and sends only the
remaining parts. Plan data is encrypted at rest and cleared when the reply
closes or fails permanently.

## Admin replay

- `GET /api/v1/admin/meta/events?status=dead|ambiguous&limit=...` lists
  `meta.message.received` outbox rows (max 100) with envelope metadata, never
  message text.
- `POST /api/v1/admin/meta/events/replay` (`{"ids": [...], "limit": 20}`)
  re-enqueues only rows whose stored payload is a valid normalized
  `message.received` envelope for WhatsApp/Instagram/Facebook, bounded to 100
  per call. Each old row is atomically retired `dead|ambiguous -> recovered`
  under a row lock and replaced by one `pending` row keyed
  `admin-replay:<old id>` (unique dedupe key), so repeated/concurrent calls are
  idempotent. Linked raw webhook rows in `rejected`/`unresolved` return to
  `received`. Malformed payloads are skipped and left untouched.
- Admin console page: `/meta-events` (Operations → Meta events) with status
  filters, per-row Replay, and bounded Replay oldest 20.

## Tests

- `tests/test_graph_transport.py`: Retry-After parsing, 429 header plumbing,
  bounded retry helper (429, connect, no retry on ambiguous/permanent).
- `tests/test_instagram_messaging.py`, `tests/test_facebook_messaging.py`:
  429/connect retry to success, ambiguous visible failed row + raise, exhausted
  429 failed row.
- `tests/test_ai_reply_recovery.py`: multi-part WhatsApp part-2 transient
  failure resumes remaining parts without resending part 1 or regenerating.
- `tests/test_inbox_resend.py`: exact single resend, history/supersede marker,
  idempotent repeat, failed-resend error update, ownership/validation gates,
  Instagram support.
- `tests/test_meta_admin_replay.py`: list filtering/bounds, replay payload copy,
  idempotency, malformed skip, admin HTTP endpoints.

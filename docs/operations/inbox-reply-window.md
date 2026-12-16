# Inbox 24-hour reply window and active / expired sections

Meta's standard messaging window applies to **WhatsApp, Instagram and Facebook
Messenger** DMs: a free-form reply is only allowed within 24 hours of the
customer's last inbound message. X DMs and Google reviews have no such window.

## Where the window is evaluated

- **Thread detail** (`GET /api/v1/inbox/threads/{channel_id}/{contact_phone}`):
  `thread.reply_window_open` is computed from the newest inbound
  `ChannelMessage.created_at` for that contact. It is platform-aware: Meta
  channels return false when there is no inbound or the last inbound is ≥24h
  old; X and Google channels return true. A read failure falls back to false
  (closed) on Meta channels, which is the safe side for sending.
- **Thread list** (`GET /api/v1/inbox/threads`): every thread now includes
  `last_inbound_at` (newest inbound timestamp, independent of any later
  outbound reply). One indexed grouped query per page fills it; the legacy
  pre-backfill list path derives it from the already-loaded message window.
- **Frontend helpers** (`apps/web/lib/inbox-window.ts`): `replyWindowExpiresAt`
  is `last_inbound_at + 24h` for WhatsApp/Instagram/Facebook and null for other
  platforms; `replyWindowOpen` returns false for a Meta thread with no inbound.
  Older API payloads without `last_inbound_at` fall back to `last_message_at`.

## Composer outside the window

When the window is closed the composer is disabled and an amber notice explains
that Meta only allows free-form replies within 24 hours.

- **WhatsApp**: shows **Send a template**, the recorded opt-in (or "No opt-in
  on record — templates need one." with **Record consent**) and the approved
  utility template picker. Templates remain WhatsApp-only.
- **Instagram / Facebook**: shows the closed-window notice plus a line that
  templates are WhatsApp-only; wait for the customer to message again to reopen
  the conversation. No unusable template/consent buttons are shown. Meta's
  Human Agent tag (7 days, manual support replies, requires Meta App Review)
  and paid/marketing messages are not wired into the inbox.

## Chat list divider

`InboxView.tsx` partitions the filtered thread list with
`partitionThreadsByWindow()` into active (above) and expired (below), keeping
the pinned-first / server order inside each bucket. The list is virtualized
over a unified row array:

1. Active threads, or a centered skeleton placeholder saying "You don't have
   an active conversation here." when there are none.
2. A horizontal divider labelled **Expired conversations**.
3. Expired threads, or a centered skeleton placeholder saying "You currently
   don't have any expired conversations." / "When a conversation expires,
   you'll find it here." when there are none.

Both sections and the divider stay visible when only one side has threads; the
existing empty state only replaces the whole list when no threads match at all.
`last_inbound_at` is also updated on inbound realtime events, so a customer
reply moves the thread back above the divider live. All strings exist in
English and Arabic.

## Tests

- `services/api/tests/test_inbox_api.py`: `last_inbound_at` ignores later
  outbound replies; `reply_window_open` is false for WhatsApp/Instagram/Facebook
  outside 24h (even with a recent outbound) and true for X/Google and fresh
  inbound.
- `apps/web/lib/inbox-window.test.ts`: platform gating, last-inbound basis,
  no-inbound closed state, legacy fallback, non-Meta always open, and ordered
  active/expired partitioning.

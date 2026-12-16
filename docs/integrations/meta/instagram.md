# Meta Integration — Instagram (Business/Professional, via Page)

One stack only: **Instagram API with Facebook Login** (via Messenger
Platform, `graph.facebook.com`). The `graph.instagram.com` (Instagram Login)
stack is deliberately not built — revisit only if product needs it.

## Relationship (modelled explicitly)

```
Meta Business Portfolio → Facebook Page → Instagram Business/Professional account
```

`meta_assets.parent_asset_id` links the IG asset to its Page.

## Tenant flow

1. Tenant connects Facebook (Login for Business) first.
2. Discover: `GET /{page-id}?fields=instagram_business_account` per Page →
   persist IG asset (IG id, username, `parent_asset_id` = Page).
3. **Eligibility check at connect** (fail with actionable message):
   - Professional account (Business/Creator), not personal.
   - Public account (required for comment webhooks).
   - Page admin granted MODERATE (comments) / MESSAGE (messaging) tasks.
   - `IG Settings → Messages and story replies → Message controls →
     Connected Tools → Allow Access to Messages` enabled (operator step —
     shown in UI copy).

## Capabilities → scopes (verify in dashboard)

`instagram_basic`, `instagram_manage_messages`, `instagram_manage_comments`,
`instagram_content_publish` (a `..._publishing` variant also appears in Meta
docs — confirm exact string in App Dashboard), `instagram_manage_insights`,
plus Page-side `pages_show_list`, `pages_read_engagement`,
`pages_manage_metadata`. Old `business_*` scopes were deprecated Jan 2025.

## Webhooks

`instagram` object: `comments`, `messages`, … Business verification required
for webhooks; Advanced access required for non-owned accounts.

Webhook ingress (`app/modules/channels/meta/webhooks/`) verifies the
signature, stores the raw event in `meta_webhook_events`, and enqueues the
normalized envelope. The ledger's dedupe key `(provider, external_event_id,
event_type)` uses a content fingerprint for `comment.received` events so an
**edited comment** (same comment id, new text) is stored and delivered to the
consumer (which updates the row), while an identical replay is still dropped
as a duplicate. The normalized envelope always carries the real platform
comment id.

## Direct messages

- Inbound DMs (`messages` change field and the top-level `messaging` array)
  are stored encrypted in `channel_messages`; photos/video/files are kept in
  private storage and served through the authenticated inbox route; voice
  notes are transcribed before storage and an unreadable one is stored but
  never answered.
- AI replies ride the parent Page's token (`get_instagram_page_credentials`),
  with typing indicator, multi-part rendering, 24h staleness skip, human
  takeover (`conversation_mode=human`), lead capture/follow-ups and the
  WhatsApp bridge. Human replies from the inbox use the same Page token.
- Merchant replies sent from Meta's inbox or the IG app arrive as `is_echo`
  messages: stored as outbound history and broadcast to an open inbox over
  realtime, never auto-answered.
- Deleting a conversation (`DELETE /api/v1/inbox/threads/{channel}/{contact}`)
  permanently removes its messages, stored conversation context and thread
  row, and cancels pending lead follow-ups for that contact. It requires
  `inbox.reply` and edit access to the channel (a read-only Viewer cannot
  delete a thread).

## Publishing and deleting posts

Two-step Graph flow: create a container from a public image URL, then publish
it. Images and image carousels process synchronously; stories are 9:16 images
published as STORIES containers. Two compose surfaces exist:

- The cross-platform composer (`POST /api/v1/channels/publish`) queues publish
  jobs per destination+format.
- The Instagram hub composer (`POST /api/v1/meta/instagram/{ig_id}/posts/publish`)
  publishes directly (single image, carousel, and optional story images).

Both surfaces record a succeeded `post.publish` job per published media object
(`result.media_id`, `payload.external_asset_id = ig id`), so the post appears
in the published-posts feed and can be removed from there
(`POST /api/v1/channels/publish/{job_id}/delete` and the batch endpoints).
Removal (`InstagramAdapter.delete_post`) calls `DELETE /{media-id}` with the
parent Page token; the channel is resolved by matching `platform_user_id` to
the job's `external_asset_id` so a tenant with several Instagram accounts
deletes with the right account's token.

## Comment inbox

- Comments on the tenant's own media arrive by webhook, are stored encrypted
  in `channel_comments` with platform timestamp, author and threading parent,
  and fan out over realtime. An edited redelivery updates the text.
- The Comments tab reads from the stored rows (never live Graph), supports
  reply (public reply through Graph; a failed reply is a failed row plus a
  502), hide/unhide and delete (permanent on Meta; the row keeps history with
  `deleted_at` set). Every stored comment/reply is encrypted at rest — the
  API decrypts on read and realtime frames carry plaintext.
- A comment's sentiment, themes and top questions are computed on read
  (`comment_insights.py`).

## Comment Autopilot

Every new comment is triaged by the tenant's model against the business facts:
it may be answered, hidden (spam/abuse only - never criticism), escalated to a
ticket, or left. It is configured per channel in the hub Settings tab
(Autopilot, reply, hide, dry run, minimum confidence, daily cap) and runs
exactly once per comment (an atomic claim; a failed one is terminal and can be
re-done by posting a new comment).

The decision reads more than the comment text when those switches are on
(default): the post it sits on (caption and media type via
`GET /{media_id}`) and, in a thread, the parent comment. Both are bounded and
best-effort - a refused read degrades to "no context", never to a failed
triage. The credential is resolved once before any read, so the post-context
lookup uses the same parent Page token as the action that follows. Complaints
and low-confidence comments open a ticket whose body is the plaintext comment
(never double-encrypted). After a reply or hide the outcome is published over
realtime so an open Comments tab updates without a reload.

## Deletion semantics (what is removed where)

- **Delete post** from the published-posts feed deletes the media on Instagram
  via Graph (`DELETE /{media-id}`) and marks the Sayvors job row deleted
  (status cancelled, `result.deleted = true`; the feed keeps the history card
  with a "Deleted" chip). Queued/failed/cancelled jobs are cancelled or
  dismissed in Sayvors only.
- **Delete comment** deletes it on Instagram via Graph and marks the Sayvors
  row `deleted_at` (history kept, struck through).
- **Delete chat / Remove message** in the inbox is Sayvors-side only
  (messages, stored context, thread row, pending follow-ups); Meta's API has
  no delete-for-everyone endpoint for business DMs. Both require `inbox.reply`
  and edit access to the channel.

## Failure / recovery

IG unlinked from Page, switched to personal/private, or messaging access
revoked → asset `unavailable` / connection `needs_reauth`; tenant
reconnects and re-selects.

## Tests

- `tests/test_instagram_messaging.py` — inbound/echo/media/voice, replies,
  handover, webhook subscription.
- `tests/test_instagram_comments_pipeline.py` — comment store, replay dedupe,
  edit update.
- `tests/test_instagram_comment_actions.py` — reply/hide/delete endpoints and
  at-rest encryption.
- `tests/test_ig_automation.py` — gate, exactly-once autopilot, prefilter,
  post/thread context, tickets.
- `tests/test_instagram_publish.py`, `test_instagram_publish_methods.py`,
  `test_instagram_posts_lifecycle.py` — hub publish, story, job recording,
  post deletion, multi-account resolution.
- `tests/test_meta_webhooks.py` — signature, ingress, dedupe including
  edited-comment redelivery.

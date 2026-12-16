# Meta Integration — Facebook Pages (Login for Business)

## Tenant flow

1. Tenant → Connect → backend creates OAuth transaction → returns Login
   for Business dialog URL built from the dashboard **configuration id**
   (token type + assets + permissions; no `scope` param).
2. Tenant logs in with their business portfolio, grants permissions.
3. Callback → validate state → exchange for business system-user token
   (continuous background access) → encrypt + persist connection.
4. Discover: `GET /me/accounts` → tenant selects Page(s) →
   persist Page assets (id, name, business info, granted permissions) +
   per-Page access tokens.
5. `POST /{page-id}/subscribed_apps {subscribed_fields: ["feed"]}`.

Sayvors operates on the **tenant's Page assets** — never store only the
user's Facebook id and assume it is enough.

## Capabilities → scopes (see `capabilities.py`; verify in dashboard)

- read_page: `pages_show_list`, `pages_read_engagement`, `read_insights`
- read_comments: `pages_read_user_content`
- manage_comments: `pages_manage_engagement`
- manage_page: `pages_manage_posts`, `pages_manage_metadata`
- messaging: `pages_messaging`
- manage_business_assets: `business_management`

Reference names from the Meta Permissions Reference (2026). The
`Manage a Page` guide mentions `pages_read_user_engagement`, which does not
exist in the Reference — use `pages_read_user_content`. Confirm exact
strings in App Dashboard before requesting review.

## Webhooks

`page` object: `feed` (posts/comments/reactions), `messages` (Messenger).
App-level subscription + per-Page `subscribed_apps`.

## Messenger DMs

Inbound Messenger messages are stored in the shared inbox (`ChannelMessage`,
tenant resolved from the Page asset) and answered by the AI through the
Page token, with typing indicators and the 24-hour reply window enforced
(older deliveries are stored for a human, never answered).

Attachments use the same Meta CDN shape as Instagram, so they share its
pipeline: images/video/files are downloaded through the SSRF-pinned client
into private storage (served by the authenticated inbox route), and voice
notes are transcribed before the row is written - the inbox shows what the
customer said and the assistant answers the transcript. An unreadable voice
note is stored with an honest placeholder and never handed to the AI.
Echoes of the tenant's own sends are stored as outbound history without a
reply loop, and a redelivery is deduped by message id.

The messaging loop matches Instagram's: lead capture/merge on every inbound,
the human/urgent guard (handover when the customer asks for a person or is
urgent), the silent `LEAD:` / `OPEN_TICKET` markers stripped from every reply
(never sent to the customer), ticket opening on the lead, and lead follow-up
nudges (the follow-up worker now dispatches Messenger actions through the
Page token as well). Auto-reply off and `conversation_mode=human` silence the
AI exactly like the other messaging channels. Deleting a conversation thread
from the inbox permanently removes the Sayvors-side history and cancels its
pending follow-ups (Meta has no delete-for-everyone DM endpoint).

Contact names/avatars need Meta's "Business Asset User Profile Access"
capability; without it the inbox shows the numeric PSID (the refusal is
logged, not swallowed).

## Publishing and deleting Page posts

- The cross-platform composer publishes through `post.publish` jobs.
- The Page hub composer (`POST /api/v1/meta/facebook/{page_id}/posts/publish`)
  publishes directly: text, link, 1-10 photos (single photo or unpublished
  children + one feed post), and optional `schedule_at` scheduling. It now
  records a succeeded `post.publish` job (`result.id` = the feed post id,
  payload carries the asset id, caption and first image) so the post appears
  in the published-posts feed and can be removed from there.
- Removal (`FacebookAdapter.delete_post`) calls `DELETE /{post_id}` on Graph
  with the Page token; channel resolution matches `platform_user_id` to the
  job's `external_asset_id`, so a tenant managing several Pages deletes with
  the correct Page's token. The feed row stays in Sayvors as history with a
  "Deleted" chip (`result.deleted = true`).

## Comments and comment Autopilot

- `feed` comment webhooks (`verb: add` / `edited`) are stored encrypted in
  `channel_comments` and fanned out over realtime. An edit reuses the comment
  id; the webhook ledger fingerprints `comment.received` payloads so the
  edited text is delivered and updates the row instead of being dropped as a
  duplicate.
- The Comments tab reads stored rows; reply, hide/unhide and delete call
  Graph with the Page token (delete is permanent on Facebook; Sayvors keeps
  the row with `deleted_at` set). Every stored comment/reply - including
  manually sent replies and failed attempts - is encrypted at rest; realtime
  frames carry plaintext.
- Comment Autopilot shares `ig_automation`'s gate, atomic claim, daily cap,
  dry-run, prefilter, thread context and ticket opening. The post-context
  switch is real for Facebook too: `FacebookAdapter.get_media_context` reads
  `GET /{post_id}?fields=message,type` and the shared executor passes the
  caption/type into the decision. A ticket opened from a complaint carries
  the plaintext comment inside the ticket's own at-rest encryption, and the
  auto-reply/hide outcome is published over realtime.

## Deletion semantics (what is removed where)

- **Delete post** from the feed deletes the object on Facebook/Instagram via
  Graph and marks the Sayvors job row deleted (history card stays with a
  "Deleted" chip). Queued/failed/cancelled rows are cancelled/dismissed in
  Sayvors only.
- **Delete comment** deletes it on Facebook/Instagram and marks the Sayvors
  row `deleted_at` (history kept, struck through).
- **Delete chat / remove message** in the inbox is Sayvors-side only
  (messages, stored context, thread row, pending follow-ups); Meta's APIs
  expose no delete-for-everyone for business DMs. Both require `inbox.reply`
  and edit access to the channel.

## Failure / recovery

Permission revoked or token expired → status `needs_reauth`, tenant
reconnects. Page unpublished/deleted → asset `unavailable`.

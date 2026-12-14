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

Contact names/avatars need Meta's "Business Asset User Profile Access"
capability; without it the inbox shows the numeric PSID (the refusal is
logged, not swallowed).

## Failure / recovery

Permission revoked or token expired → status `needs_reauth`, tenant
reconnects. Page unpublished/deleted → asset `unavailable`.

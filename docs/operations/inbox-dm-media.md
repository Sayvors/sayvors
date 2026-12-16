# Outbound DM media (photos & voice notes)

Sending photos and voice notes from the unified inbox on Instagram,
Facebook Messenger and X. Implementation: `app/modules/channels/service.py`
(`send_media_message`), `channels/router.py` (`POST /api/v1/inbox/send-media`),
`components/dashboard/inbox/InboxView.tsx`.

## Endpoint

`POST /api/v1/inbox/send-media` (multipart/form-data) — fields `channel_id`,
`contact_phone`, `caption` (optional), `file`. Requires `inbox.reply` and edit
access to the channel (`can_edit_channel`); the WhatsApp quota gate is shared
with the other inbox send endpoints (it only applies to WhatsApp).

Validation errors (wrong type/size for the platform, unsupported platform,
X voice notes) are **422**; an empty file is 422 and more than 25 MB is 413.
A provider refusal is stored on a **failed outbound row** and returned as
`sent: false` with the error — the same contract as `/inbox/send` and
`/inbox/send-document`.

## Platform matrix

| Platform | Photos | Voice notes | Notes |
|---|---|---|---|
| Instagram | JPG, PNG, GIF ≤ 8 MB | AAC, M4A, WAV, MP4 ≤ 25 MB | Send API takes attachment OR text per message, so a caption is sent as a separate text message (stored as its own outbound row). Uses the parent Page token. |
| Messenger | JPG, PNG, GIF ≤ 8 MB | AAC, M4A, WAV, MP4 ≤ 25 MB | Caption rides the same attachment message. Uses the Page token. |
| X | JPG, PNG, WEBP, GIF ≤ 5 MB | **not supported** (X Media Upload has no audio category) | Uploaded with media category `dm_image` / `dm_gif`, then sent as a DM attachment with the caption text. |

Meta fetches attachments by **public URL**: a copy is written to the public
media store (`core.storage.put_media`, now allowing `audio/*` too) and the URL
comes from `public_media_base` (the `dev-api` tunnel in local dev, so the tunnel
must be running for Instagram/Messenger sends). X uploads the bytes directly.
Audio in a format Meta does not accept (WebM/Ogg/MP3 from a browser recorder or
upload) is converted to M4A (AAC) through `tts.audio.convert_audio` when ffmpeg
is installed; without ffmpeg the request returns a clear 422.

## Storage & inbox history

Every send stores a private copy first in the inbox document store
(`inbox-<tenant_id>` bucket, uuid key). The outbound `ChannelMessage` carries
`media_key`, `media_mime_type`, `media_filename`, `content_type` `image` or
`audio`, and the caption (or `[image message]` / `[audio message]` placeholder
when there is none). Files are served only by the authenticated,
tenant-scoped `GET /api/v1/inbox/media/{message_id}` route; raster images and
audio are served inline (audio elements cannot execute script), everything
else downloads as octet-stream.

A storage failure before any provider call records a failed row and never
contacts the platform. A successful send marks the conversation human-owned
(`_mark_human_owned`) and a caption message on Instagram is broadcast to an
open inbox over realtime.

## UI

In the inbox composer, non-WhatsApp DM threads (Instagram, Messenger, X) show:

- **📷 Send photo** — file picker + optional caption.
- **🎤 Send voice** (Instagram & Messenger) — record with `MediaRecorder`
  (prefers `audio/mp4`, falls back to WebM/Ogg which the server converts), or
  choose an audio file, with optional caption.

Message bubbles render image attachments as before and **audio attachments
with a native audio player** (inbound voice messages get the player too, with
their transcript underneath). All labels are bilingual (en/ar).

## Tests

`tests/test_inbox_dm_media.py`: Instagram photo + separate caption row,
Messenger voice note + caption, WebM→M4A conversion, X DM photo (endpoint and
`dm_image` media category unit), wrong type/platform refusals, and a provider
refusal becoming a failed row.

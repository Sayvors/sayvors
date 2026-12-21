"""X events worker: Kafka consumer for inbound X webhook events.

The webhook writes the raw XAA delivery to the ``x_webhook_events`` ledger and
the same payload to the transactional outbox in one DB transaction. The relay
publishes to ``x-events``; this worker consumes and normalises.

Delivery rules mirror the Meta worker: one message per poll, commit after the
DB outcome is durable, and idempotent handlers (X retries and duplicates).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ....database import async_session
from ..models import Channel, ChannelMessage, XWebhookEvent
from ..service import encrypt_contact_phone, encrypt_message_content
from .normalizer import InboundDm, normalize_dm

logger = logging.getLogger(__name__)

TOPIC = "x-events"
GROUP_ID = "x-events-replier"


def _decode_message(raw) -> dict | None:
    try:
        data = json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _attachment_media(attachment) -> tuple[str, str]:
    """(kind, url) for one X DM attachment, tolerant of both payload families.

    Legacy webhook DMs wrap media as ``{"media": {...}}``; the v2 DmEvent
    lookup can carry the fields directly. X calls images "photo" in the legacy
    shape, so that maps to the same "image" label the inbox uses.
    """
    if not isinstance(attachment, dict):
        return "", ""
    media = (
        attachment.get("media")
        if isinstance(attachment.get("media"), dict)
        else attachment
    )
    kind = str(media.get("type") or attachment.get("type") or "").lower()
    kind = {"photo": "image", "voice": "audio"}.get(kind, kind)
    url = str(
        media.get("media_url_https")
        or media.get("media_url")
        or media.get("url")
        or attachment.get("url")
        or ""
    )
    return kind, url


async def _store_dm_media(tenant_id: str, row: ChannelMessage, url: str) -> bool:
    """Download one X DM attachment into private storage (bounded, threaded).

    Same contract as the WhatsApp/Instagram inbound media: a failure keeps
    the message and logs; the file is served through the authenticated inbox
    route, never a public URL.
    """
    from ....core.pinned_http import fetch_pinned_media
    from ....core.storage import put_doc
    from ..attachments import display_name, normalize_mime, storage_suffix

    try:
        blob, mime = await asyncio.to_thread(
            fetch_pinned_media, url, max_bytes=32 * 1024 * 1024
        )
    except Exception as exc:  # noqa: BLE001 - the message still belongs in the inbox
        logger.warning(
            "X DM media download failed mid=%s: %s",
            (row.platform_message_id or "")[:32], str(exc)[:200],
        )
        return False
    mime = normalize_mime(mime, None) or "application/octet-stream"
    extension = storage_suffix(mime, None)
    key = f"{row.id}{extension}"
    try:
        await asyncio.to_thread(put_doc, f"inbox-{tenant_id}", key, blob)
    except Exception as exc:  # noqa: BLE001 - same rule as above
        logger.warning(
            "X DM media store failed mid=%s: %s",
            (row.platform_message_id or "")[:32], str(exc)[:200],
        )
        return False
    row.media_key = key
    row.media_mime_type = mime
    row.media_filename = display_name(None, extension)
    return True


async def _transcribe_dm_audio(
    url: str,
    event_id: str,
    *,
    tenant_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Transcribe one audio attachment; "" when unreadable (never guessed)."""
    from ...stt.provider import transcribe_bytes

    try:
        blob, mime = await fetch_pinned_media_safe(url)
    except Exception as e:  # noqa: BLE001 - caller keeps the placeholder
        logger.warning("X DM audio download failed mid=%s: %s", event_id[:32], e)
        return ""
    try:
        result = await transcribe_bytes(
            blob,
            filename="voice.m4a",
            content_type=mime or "audio/mp4",
            language=None,
            allow_local_fallback=False,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
        )
    except Exception as e:  # noqa: BLE001 - honest skip beats invention
        logger.warning(
            "X DM audio transcription failed mid=%s: %s: %s",
            event_id[:32], type(e).__name__, str(e)[:200],
        )
        return ""
    return (result.get("text") or "").strip()


async def fetch_pinned_media_safe(url: str) -> tuple[bytes, str]:
    from ....core.pinned_http import fetch_pinned_media

    return await asyncio.to_thread(
        fetch_pinned_media, url, max_bytes=32 * 1024 * 1024
    )


async def _with_transcript(
    dm: InboundDm, tenant_id: str | None = None
) -> InboundDm:
    """Fill an attachment-only audio DM's text with its transcript.

    Frozen dataclass, so it returns a replaced copy. Non-audio or already-
    written DMs pass through untouched.
    """
    if dm.text.strip() or not dm.attachments:
        return dm
    kind, url = _attachment_media(dm.attachments[0])
    if kind != "audio" or not url:
        return dm
    text = await _transcribe_dm_audio(
        url, dm.event_id, tenant_id=tenant_id,
        idempotency_key=f"asr:x:{dm.event_id[:120]}",
    )
    if not text:
        return dm
    from dataclasses import replace

    return replace(dm, text=text)


async def ingest_dm(db, channel: Channel, dm: InboundDm) -> bool:
    """Store one inbound DM; False when the platform id was already seen.

    X's user id goes in ``contact_phone``: it is the generic per-channel
    contact identity the inbox/thread code already keys on. The partial
    unique index on ``platform_message_id`` is the real dedupe; the pre-check
    just avoids an expected IntegrityError.
    """
    seen = (
        await db.execute(
            select(ChannelMessage.id).where(
                ChannelMessage.platform_message_id == dm.event_id
            )
        )
    ).scalar_one_or_none()
    if seen:
        return False
    kind, media_url = ("", "")
    if dm.attachments:
        kind, media_url = _attachment_media(dm.attachments[0])
    placeholder = f"[{kind} message]" if kind else "[non-text message]"
    message = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_message_id=dm.event_id,
        direction="inbound",
        # Same at-rest rule as every platform: message bodies are encrypted.
        # Attachment-only DMs carry a placeholder so the inbox shows
        # something honest instead of an empty bubble.
        content=encrypt_message_content(dm.text or placeholder),
        content_type=kind or "text",
        status="delivered",
        contact_phone=encrypt_contact_phone(dm.sender_id),
        contact_phone_hash=hashlib.sha256(dm.sender_id.encode()).hexdigest(),
        contact_name=dm.sender_name,
    )
    if media_url:
        await _store_dm_media(channel.user_id, message, media_url)
    try:
        async with db.begin_nested():
            db.add(message)
            await db.flush()
    except IntegrityError:
        # Another worker (webhook + poll) stored it first.
        return False
    return True


# profile.update.<field> -> (x_profile snapshot key, mirror onto Channel?)
_PROFILE_FIELDS = {
    "profile.update.bio": "description",
    "profile.update.profile_picture": "profile_image_url",
    "profile.update.banner_picture": "profile_banner_url",
    "profile.update.screenname": "name",
    "profile.update.handle": "username",
    "profile.update.geo": "location",
    "profile.update.url": "url",
}


async def apply_profile_update(db, channel: Channel, event_type: str, data: dict) -> None:
    """Apply one profile-update event's ``after`` value to the stored snapshot.

    X delivers before/after scalars (no full user object), so this is a pure
    local write — no API fetch, no charge beyond the delivered event itself.
    The daily followers read remains the heal path for any missed event.
    """
    field = _PROFILE_FIELDS.get(event_type)
    if field is None:
        return
    after = (data.get("payload") or {}).get("after")
    if not isinstance(after, str):
        return
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    profile = meta.get("x_profile")
    if not isinstance(profile, dict):
        profile = {}
    profile[field] = after
    meta["x_profile"] = profile
    if field == "username":
        meta["username"] = after
    channel.metadata_json = json.dumps(meta)
    if field == "profile_image_url":
        channel.avatar_url = after
    elif field == "name":
        channel.display_name = after
    await db.flush()


async def process_envelope(db, envelope: dict) -> None:
    """Handle one ``x-events`` outbox envelope (idempotent)."""
    payload = envelope.get("payload") or {}
    event_uuid = str(payload.get("event_uuid") or "")
    if not event_uuid:
        return
    row = (
        await db.execute(
            select(XWebhookEvent).where(XWebhookEvent.event_uuid == event_uuid)
        )
    ).scalar_one_or_none()
    if row is None or row.processed_at is not None:
        return

    data = row.payload or {}
    connected_user_id = str((data.get("filter") or {}).get("user_id") or "")
    # One X account maps to one Sayvors workspace (enforced at connect). If
    # legacy duplicate rows exist, the oldest owns routing deterministically
    # and the collision is logged rather than silently arbitrary.
    channels = (
        await db.execute(
            select(Channel)
            .where(
                Channel.platform == "x",
                Channel.platform_user_id == connected_user_id,
            )
            .order_by(Channel.created_at)
        )
    ).scalars().all()
    if len(channels) > 1:
        logger.warning(
            "x event user=%s matches %d channels; routing to oldest %s",
            connected_user_id, len(channels), channels[0].id,
        )
    channel = channels[0] if channels else None

    if channel is not None and row.event_type == "dm.received":
        from . import budget
        from .consumer import handle_inbound_dm

        dms = normalize_dm(data, connected_user_id=connected_user_id)
        # X bills per delivered event: meter the delivery itself, whether or
        # not the message was already stored by the poll path.
        if dms:
            await budget.record(
                db, channel.user_id, "dm_received", units=len(dms)
            )
        # Ingest the whole batch first so the consumer's burst rule ("the
        # newest message owns the reply") can see every message in it. Audio
        # attachments are transcribed first so the assistant reads words,
        # not a placeholder.
        prepared = [
            await _with_transcript(dm, channel.user_id) for dm in dms
        ]
        for dm in prepared:
            await ingest_dm(db, channel, dm)
        for dm in prepared:
            # Re-drive even when the row already existed: a crash between
            # storing and replying leaves ai_reply_status=pending, and a
            # redelivery is the only retry X's transport gives us.
            await handle_inbound_dm(db, channel, dm)
    elif channel is not None and row.event_type in {
        "post.mention.create", "post.reply.create",
        "post.quote.create", "post.repost.create",
    }:
        from . import budget
        from .mentions import upsert_mention
        from .normalizer import normalize_post_event

        post = normalize_post_event(data, connected_user_id=connected_user_id)
        if post is not None:
            await budget.record(db, channel.user_id, "mention_received", units=1)
            stored = await upsert_mention(db, channel, post)
            if stored is not None:
                # Autopilot (when the tenant turned it on) decides like/reply/
                # bookmark for this mention; it claims the row and never raises.
                from .mention_actions import automate

                await automate(db, channel, stored)
    elif channel is not None and row.event_type.startswith("profile.update."):
        from . import budget

        await apply_profile_update(db, channel, row.event_type, data)
        # X bills $0.005 per delivered profile-update event; metered, never
        # blocked (the update above already landed).
        await budget.record(db, channel.user_id, "profile_update_received", units=1)
    elif channel is None:
        logger.warning("x event has no channel user=%s", connected_user_id)

    row.processed_at = datetime.now(timezone.utc)
    # Retention: the raw delivery (DM text included) has done its job once
    # processed. Keep only the envelope keys needed for debugging/routing;
    # the message itself lives encrypted in channel_messages.
    row.payload = {
        k: data[k]
        for k in ("event_uuid", "event_type", "filter")
        if k in data
    }
    await db.commit()


async def run_x_events_worker() -> None:
    """Consume the x events stream until cancelled."""
    from ...kafka import client as kafka_client

    while True:
        consumer = None
        try:
            if not kafka_client.is_kafka_available(GROUP_ID):
                await asyncio.sleep(5)
                continue
            consumer = await kafka_client.create_consumer(
                GROUP_ID, [TOPIC], max_poll_records=1,
            )
            async for msg in consumer:
                envelope = _decode_message(msg.value)
                if envelope is None:
                    await consumer.commit()
                    continue
                async with async_session() as db:
                    try:
                        await process_envelope(db, envelope)
                    except Exception:  # noqa: BLE001 - the outbox row retries
                        logger.exception("x event failed; outbox retries")
                await consumer.commit()
        except asyncio.CancelledError:
            if consumer is not None:
                await consumer.stop()
            raise
        except Exception:
            logger.exception("x events consumer failed - re-creating")
            kafka_client.mark_kafka_unavailable(GROUP_ID)
            if consumer is not None:
                try:
                    await consumer.stop()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(5)

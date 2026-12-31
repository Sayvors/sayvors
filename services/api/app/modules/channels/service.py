import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import and_, case, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ...config import settings
from ...core.crypto import decrypt_secret as _decrypt_secret
from ...core.crypto import encrypt_secret as _encrypt_secret
from ...core.crypto import get_fernet as _get_fernet
from ..team.context import tenant_id_of
from ..users.models import User
from .models import Channel, ChannelMessage, ChannelThread, ContactProfile, Lead, WhatsAppQrCode
from .meta.quota import whatsapp_send_key
from . import thread_maintenance  # noqa: F401  registers event listeners
from .schemas import ChannelCreate, ChannelMessageSend

logger = logging.getLogger(__name__)

# Outbound attachments are bounded before they reach memory or Meta. A 32 MB
# ceiling covers invoices, menus and scanned PDFs while keeping one request
# from pinning an API worker; a sticker is a small WebP by design.
MAX_OUTBOUND_DOCUMENT_BYTES = 32 * 1024 * 1024
MAX_OUTBOUND_STICKER_BYTES = 500 * 1024
# DM photos and voice notes (Instagram, Messenger, X). Meta caps images at
# 8 MB and audio at 25 MB; X caps DM images at 5 MB and has no audio category.
MAX_OUTBOUND_MEDIA_BYTES = 25 * 1024 * 1024
MAX_META_IMAGE_BYTES = 8 * 1024 * 1024
MAX_X_IMAGE_BYTES = 5 * 1024 * 1024
# Meta's supported attachment types/formats for DMs.
META_IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif"}
META_AUDIO_MIMES = {
    "audio/aac", "audio/mp4", "audio/m4a", "audio/x-m4a",
    "audio/wav", "audio/x-wav",
}
X_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
DM_MEDIA_PLATFORMS = ("instagram", "facebook", "x")


@asynccontextmanager
async def _one_shot_whatsapp_adapter():
    """A WhatsApp adapter for a single request, closed on exit.

    The process-level adapter used by the consumer is a singleton and must
    stay open. These request-scoped sends used to instantiate an adapter and
    leave its httpx client (and connection tasks) behind, one leak per send.
    """
    from .meta.providers.whatsapp import WhatsAppAdapter

    adapter = WhatsAppAdapter()
    try:
        yield adapter
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001 - cleanup must not mask the result
            pass


def encrypt_token(token: str) -> str:
    """Encrypt an OAuth token at rest."""
    return _encrypt_secret(token)


def decrypt_token(encrypted: str) -> str:
    """Decrypt an OAuth token."""
    return _decrypt_secret(encrypted)


def encrypt_message_content(content: str | None) -> str | None:
    """Encrypt a customer message body at rest."""
    if not content:
        return content
    return _get_fernet().encrypt(content.encode()).decode()


def decrypt_message_content(encrypted: str | None) -> str | None:
    """Decrypt a customer message body at rest.

    Gracefully returns the input as-is if it is not valid Fernet ciphertext
    (e.g. legacy plaintext rows or test fixtures). Production data is always
    encrypted; this fallback exists only for migration safety.
    """
    if not encrypted:
        return encrypted
    try:
        return _get_fernet().decrypt(encrypted.encode()).decode()
    except Exception:
        return encrypted


def encrypt_contact_phone(phone: str | None) -> str | None:
    """Encrypt a customer phone number at rest (PII)."""
    if not phone:
        return phone
    return _get_fernet().encrypt(phone.encode()).decode()


def decrypt_contact_phone(phone: str | None) -> str | None:
    """Decrypt a customer phone number at rest.

    Gracefully returns the input as-is if it is not valid Fernet ciphertext
    (e.g. legacy plaintext rows or test fixtures). Production data is always
    encrypted; this fallback exists only for migration safety.
    """
    if not phone:
        return phone
    try:
        return _get_fernet().decrypt(phone.encode()).decode()
    except Exception:
        return phone


# The levels a conversation can carry, most urgent first. ONE scale for
# every source, so a filter means the same thing wherever the
# conversation came from.
PRIORITY_LEVELS = ("urgent", "high", "normal", "low")

# A conversation is important when it needs a human now. The rule spans
# every source: an urgent or high priority, OR a complaint — which is
# what a one- or two-star Google review and a "my order never arrived"
# message both are. The Leads board's "important" is a different thing
# (an AI-missed thread); this one is about the conversation's content.
IMPORTANT_PRIORITIES = frozenset({"urgent", "high"})


def is_important(priority: str | None, category: str | None) -> bool:
    """Whether a conversation needs a human's attention now.

    Deliberately derived rather than stored: "important" is a question
    about the conversation, and storing the answer would mean three
    writers keeping it in step with the priority and category they also
    write.
    """
    if (priority or "normal").strip().lower() in IMPORTANT_PRIORITIES:
        return True
    return (category or "").strip().lower() == "complaint"


def categorize_message(
    content: str | None,
    platform: str | None = None,
    rating: int | None = None,
) -> tuple[str, str]:
    """Auto-categorise an inbound message into (category, priority).

    Rules (in priority order):
      - Google reviews, by rating: 1 star -> urgent, 2 -> high,
        3 -> normal, 4-5 -> low. A rating is the one honest signal a
        public review carries, and it is mapped onto the SAME scale the
        chat path uses so one rule can rank both.
      - Messages containing complaint keywords -> complaint, high
      - Messages containing urgent keywords -> important, urgent
      - Default -> normal, normal
    """
    text = (content or "").lower()
    plat = (platform or "").lower()

    # Google review: categorise by rating.
    if plat == "google_reviews" and rating is not None:
        if rating <= 1:
            return "complaint", "urgent"
        if rating == 2:
            return "complaint", "high"
        if rating == 3:
            return "feedback", "normal"
        return "feedback", "low"

    # Conservative spam signals for chat messages. These are phrases and link
    # patterns that a real customer asking about a business does not send;
    # false positives would hide genuine leads behind the Spam inbox filter.
    spam_phrases = (
        "crypto giveaway",
        "free money",
        "click here to claim",
        "earn $",
        "buy followers",
        "buy likes",
        "lottery winner",
        "guaranteed profit",
        "free gift card",
        "send your otp",
        "verify your account now",
        "work from home and earn",
    )
    if any(phrase in text for phrase in spam_phrases) or text.count("http") >= 2:
        return "spam", "low"

    # Keyword-based heuristics for chat messages.
    complaint_words = {
        "complaint", "issue", "problem", "broken", "not working",
        "angry", "terrible", "worst", "refund", "cancel", "disappointed",
        "unhappy", "frustrated", "horrible", "awful", "scam", "fake",
    }
    urgent_words = {
        "urgent", "emergency", "asap", "immediately", "critical",
        "help", "sos", "911", "danger",
    }

    words = set(text.split())
    if complaint_words & words:
        return "complaint", "high"
    if urgent_words & words:
        return "important", "urgent"

    return "normal", "normal"


def encrypt_webhook_secret(secret: str | None) -> str | None:
    """Encrypt a channel webhook secret at rest."""
    if not secret:
        return secret
    return _get_fernet().encrypt(secret.encode()).decode()


def hash_contact_phone(phone: str) -> str:
    """Hash a phone number for lookup without encryption.

    Uses HMAC-SHA256 with CHANNEL_ENCRYPTION_KEY as the key so the same phone
    always hashes to the same value, enabling lookups while keeping the
    plaintext phone encrypted at rest.
    """
    import hmac
    key = settings.CHANNEL_ENCRYPTION_KEY or settings.JWT_SECRET
    return hmac.new(key.encode(), phone.encode(), hashlib.sha256).hexdigest()


async def create_channel(body: ChannelCreate, user: User, db: AsyncSession) -> Channel:
    import json as _json

    from sqlalchemy.exc import IntegrityError

    metadata: dict = {}
    if body.location_id:
        metadata["location_id"] = body.location_id

    key = channel_listing_key(body.platform, metadata)
    channel = Channel(
        id=str(uuid.uuid4()),
        user_id=tenant_id_of(user),
        platform=body.platform,
        platform_user_id=body.platform_user_id or "",
        display_name=body.display_name,
        access_token=encrypt_token(body.access_token) if body.access_token else None,
        refresh_token=encrypt_token(body.refresh_token) if body.refresh_token else None,
        webhook_secret=encrypt_webhook_secret(body.webhook_secret) if body.webhook_secret else None,
        metadata_json=_json.dumps(metadata) if metadata else None,
        listing_key=key,
    )
    db.add(channel)
    try:
        await db.commit()
    except IntegrityError:
        # Lost a race (or double-clicked): the row already exists.
        await db.rollback()
        raise ValueError("Channel already connected")
    await db.refresh(channel)
    return channel


def parse_channel_metadata(metadata_json: str | None) -> dict:
    """metadata_json parsed safely (never raises — {} on garbage)."""
    if not metadata_json:
        return {}
    try:
        meta = json.loads(metadata_json)
    except (ValueError, TypeError):
        return {}
    return meta if isinstance(meta, dict) else {}


def channel_listing_key(platform: str, metadata: dict) -> str | None:
    """Stable per-location identity for google_reviews channels.

    Native OAuth rows carry the Google location id. None for channels with
    no location identity (never deduped).
    """
    if not isinstance(metadata, dict):
        return None
    if platform == "google_reviews":
        key = metadata.get("location_id")
        return str(key) if key else None
    return None


def channel_location_ids(channel: Channel) -> set[str]:
    """Every id that identifies one Google location of this channel.

    Publishing resolves the channel from whichever id the client holds, so
    both the Google location id and the dedupe key are accepted.
    """
    ids: set[str] = set()
    try:
        import json as _json

        meta = _json.loads(channel.metadata_json or "{}")
    except (ValueError, TypeError):
        meta = {}
    if isinstance(meta, dict):
        value = meta.get("location_id")
        if value:
            ids.add(str(value))
    if channel.listing_key:
        ids.add(str(channel.listing_key))
    return ids


async def find_channel_by_key(
    db: AsyncSession, user_id: str, platform: str, listing_key: str
) -> Channel | None:
    """Indexed lookup of one location's channel (the get in get-or-create)."""
    result = await db.execute(
        select(Channel).where(
            Channel.user_id == user_id,
            Channel.platform == platform,
            Channel.listing_key == listing_key,
        )
    )
    return result.scalar_one_or_none()


async def list_channels(
    user: User,
    db: AsyncSession,
    limit: int = 20,
    offset: int = 0,
    include_disconnected: bool = False,
) -> tuple[list[Channel], int]:
    """List channels for the tenant.

    Disconnected channels are hidden by default: every product surface that
    reads channels must stop showing their reviews, metrics and locations the
    moment Google is disconnected. The connector page opts in explicitly so it
    can offer "Reconnect".
    """
    filters = [Channel.user_id == tenant_id_of(user)]
    if not include_disconnected:
        filters.append(Channel.status != "disconnected")
    count_result = await db.execute(select(func.count()).where(*filters))
    total = count_result.scalar() or 0
    result = await db.execute(
        select(Channel)
        .where(*filters)
        .order_by(Channel.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(result.scalars().all())
    return rows, total


async def get_channel(
    channel_id: str, user: User, db: AsyncSession
) -> Channel | None:
    result = await db.execute(
        select(Channel).where(Channel.id == channel_id, Channel.user_id == tenant_id_of(user))
    )
    return result.scalar_one_or_none()


async def delete_channel(channel_id: str, user: User, db: AsyncSession) -> bool:
    channel = await get_channel(channel_id, user, db)
    if not channel:
        return False
    if channel.platform == "x":
        # Best-effort X-side cleanup: leftover subscriptions keep delivering
        # (and billing) events for an account we no longer hold, and the
        # token stays valid until revoked. Failures are logged, never fatal
        # to the local delete.
        from .x.activity import delete_subscriptions
        from .x.oauth import revoke_token
        from .x.service import fresh_access_token

        token = ""
        try:
            token = await fresh_access_token(db, channel)
        except Exception as e:  # noqa: BLE001 - cleanup is best effort
            logger.warning("X disconnect token refresh failed channel=%s: %s", channel.id, e)
            token = decrypt_token(channel.access_token) if channel.access_token else ""
        if token:
            try:
                await delete_subscriptions(db, channel=channel, user_token=token)
            except Exception as e:  # noqa: BLE001 - local delete must proceed
                logger.warning("X unsubscribe cleanup failed channel=%s: %s", channel.id, e)
            try:
                await revoke_token(token)
            except Exception as e:  # noqa: BLE001 - best effort
                logger.warning("X token revoke failed channel=%s: %s", channel.id, e)
    await db.delete(channel)
    await db.commit()
    return True


async def sync_google_services(
    db: AsyncSession,
    channel: Channel,
    names: list[str],
    category: str | None = None,
) -> int:
    """Insert Google-declared service types that are not stored yet.

    Google's category `serviceTypes` are the merchant's declared services.
    They are inserted as source="google"; a local row with the same name is
    never overwritten or removed, and a user deletion is re-added on the next
    metadata sync because Google still declares it.
    """
    from .models import BusinessService

    existing = (
        await db.execute(
            select(BusinessService.name).where(BusinessService.channel_id == channel.id)
        )
    ).scalars().all()
    have = {str(name or "").strip().lower() for name in existing}
    inserted = 0
    for raw in names or []:
        name = str(raw or "").strip()
        if not name or name.lower() in have:
            continue
        db.add(BusinessService(
            channel_id=channel.id,
            name=name[:200],
            category=(category or "Google")[:120],
            source="google",
            is_offered=True,
            # A catalogue entry, not a choice: the merchant declares it.
            declared=False,
        ))
        have.add(name.lower())
        inserted += 1
    return inserted


async def send_message(
    channel_id: str,
    body: ChannelMessageSend,
    user: User,
    db: AsyncSession,
    *,
    reply_to_message_id: str | None = None,
) -> ChannelMessage:
    """Send a message to a contact and record the result.

    The row is written with the outcome, never optimistically: a message the
    provider rejected must not read as "sent" in the inbox. Meta's 24-hour
    customer-service window is enforced by Meta, not here, so an out-of-window
    send comes back as a failed row carrying Meta's own error text.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")

    contact_phone = (body.contact_phone or "").strip()
    if not contact_phone:
        raise ValueError("A recipient phone number is required to send")

    # Resolve the quote inside the same conversation, never from a bare id the
    # browser sent. A target with no provider id cannot be quoted.
    quoted_wamid: str | None = None
    if reply_to_message_id and channel.platform == "whatsapp":
        target = (
            await db.execute(
                select(ChannelMessage).where(
                    ChannelMessage.id == reply_to_message_id,
                    ChannelMessage.channel_id == channel_id,
                    ChannelMessage.contact_phone_hash
                    == hash_contact_phone(contact_phone),
                    ChannelMessage.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if target is None or not target.platform_message_id:
            raise ValueError("That message cannot be quoted in this conversation.")
        quoted_wamid = target.platform_message_id

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(body.content),
        content_type=body.content_type,
        status="sent",
        contact_phone=encrypt_contact_phone(contact_phone),
        contact_phone_hash=hash_contact_phone(contact_phone),
        contact_name=body.contact_name or None,
        handled_by="human",
        reply_to_message_id=quoted_wamid,
    )
    outbound.quota_idempotency_key = outbound.id

    try:
        if channel.platform == "instagram":
            provider_msg_id, error = await _dispatch_instagram(
                db, user, channel, contact_phone, body.content
            )
        elif channel.platform == "x":
            from .x.send import dispatch_x

            provider_msg_id, error = await dispatch_x(
                db, channel, contact_phone, body.content
            )
        elif channel.platform == "facebook":
            provider_msg_id, error = await _dispatch_facebook(
                db, user, channel, contact_phone, body.content
            )
        else:
            provider_msg_id, error = await _dispatch_whatsapp(
                db, user, channel, contact_phone, body.content,
                context_message_id=quoted_wamid,
                idempotency_key=outbound.id,
            )
    except Exception as exc:  # noqa: BLE001 - recorded on the row, not raised
        provider_msg_id, error = "", str(exc)[:500]

    if error:
        outbound.status = "failed"
        outbound.error = error
    else:
        outbound.platform_message_id = provider_msg_id[:200] or None
        outbound.status = "sent"

    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)

    # Any human outbound means a person owns this conversation: mute the AI,
    # cancel any queued AI follow-up, and reset the escalation clock so the
    # next customer message is not treated as an AI miss. A failed send is
    # excluded on purpose — the customer never saw a human reply, so the AI
    # must keep answering.
    if not error:
        from .conversation_mode import MODE_HUMAN, set_mode

        try:
            await set_mode(
                db,
                tenant_id=tenant_id_of(user),
                channel_id=channel_id,
                contact_phone=contact_phone,
                mode=MODE_HUMAN,
                by=user.id or "human_reply",
                reason="human_reply",
            )
        except Exception as exc:  # noqa: BLE001 - the message already landed
            logger.warning(
                "conversation mode switch failed after human reply "
                "channel=%s: %s", channel_id, exc,
            )
    return outbound


async def react_to_message(
    channel_id: str,
    message_id: str,
    emoji: str,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """React to one message. An empty emoji removes the reaction.

    Reactions are supported by the Cloud API; unlike a reply they do not
    change conversation ownership or mute the AI.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Reactions are only available on WhatsApp")

    target = (
        await db.execute(
            select(ChannelMessage).where(
                ChannelMessage.id == message_id,
                ChannelMessage.channel_id == channel_id,
            )
        )
    ).scalar_one_or_none()
    if target is None:
        raise ValueError("Message not found")
    if not target.platform_message_id:
        raise ValueError("This message has no WhatsApp id to react to")
    to = decrypt_contact_phone(target.contact_phone)
    if not to:
        raise ValueError("This message has no contact to reply to")

    value = (emoji or "").strip()
    if len(value) > 16:
        raise ValueError("A reaction must be a single emoji")

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(value),
        content_type="reaction",
        status="sent",
        contact_phone=target.contact_phone,
        contact_phone_hash=target.contact_phone_hash,
        contact_name=target.contact_name,
        handled_by="human",
        reply_to_message_id=target.platform_message_id,
    )

    from .meta.providers.base import MetaAPIError

    try:
        phone_number_id, token, error = await _whatsapp_credentials(
            db, user, channel
        )
        if error:
            raise ValueError(error)
        async with _one_shot_whatsapp_adapter() as adapter:
            with whatsapp_send_key(outbound.id):
                outbound.platform_message_id = (
                    await adapter.send_reaction(
                        phone_number_id, token, to, target.platform_message_id, value
                    )
                )[:200] or None
    except (ValueError, MetaAPIError) as exc:
        outbound.status = "failed"
        outbound.error = str(exc)[:500]
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        outbound.status = "failed"
        outbound.error = str(exc)[:500]

    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)
    return outbound


async def resend_failed_message(
    message_id: str,
    user: User,
    db: AsyncSession,
) -> tuple[ChannelMessage, ChannelMessage | None, str | None, bool]:
    """Resend one failed outbound text DM exactly once.

    Returns ``(original, replacement, error, sent_now)``. The old row stays
    ``failed`` as audit history and is stamped with ``superseded_by_message_id``
    pointing at the delivered replacement. A repeated request returns the
    existing replacement with ``sent_now=False`` and never calls the provider
    again. A failed resend updates the original row's error in place.
    """
    target = (
        await db.execute(
            select(ChannelMessage)
            .where(ChannelMessage.id == message_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if target is None:
        raise ValueError("Message not found")
    channel = await get_channel(target.channel_id, user, db)
    if channel is None:
        raise ValueError("Channel not found")
    if target.direction != "outbound":
        raise ValueError("Only outbound messages can be resent")
    if target.deleted_at is not None:
        raise ValueError("That message was removed from the inbox")
    if target.status != "failed":
        raise ValueError("Only failed messages can be resent")
    if target.superseded_by_message_id:
        replacement = await db.get(ChannelMessage, target.superseded_by_message_id)
        if replacement is None:
            raise ValueError("The resent message record is missing")
        return target, replacement, None, False
    if target.content_type != "text":
        raise ValueError("Only text messages can be resent")
    if channel.platform not in ("whatsapp", "instagram", "facebook", "x"):
        raise ValueError("Resending is only available on DM channels")

    contact = (decrypt_contact_phone(target.contact_phone) or "").strip()
    content = decrypt_message_content(target.content) or ""
    if not contact or not content:
        raise ValueError("The failed message has no recipient or content to resend")

    provider_msg_id = ""
    error: str | None = None
    try:
        if channel.platform == "instagram":
            provider_msg_id, error = await _dispatch_instagram(
                db, user, channel, contact, content
            )
        elif channel.platform == "facebook":
            provider_msg_id, error = await _dispatch_facebook(
                db, user, channel, contact, content
            )
        elif channel.platform == "x":
            from .x.send import dispatch_x

            provider_msg_id, error = await dispatch_x(
                db, channel, contact, content
            )
        else:
            provider_msg_id, error = await _dispatch_whatsapp(
                db, user, channel, contact, content,
                context_message_id=target.reply_to_message_id,
                idempotency_key=str(uuid.uuid4()),
            )
    except Exception as exc:  # noqa: BLE001 - recorded on the failed row
        logger.warning(
            "Resend of message %s failed before provider acceptance: %s: %s",
            message_id, type(exc).__name__, str(exc)[:200],
        )
        error = str(exc)[:500]
    if not error and not provider_msg_id:
        error = "The provider accepted the request but returned no message id."

    if error:
        target.error = error[:500]
        target.failed_at = target.failed_at or datetime.now(timezone.utc)
        db.add(target)
        await db.commit()
        await db.refresh(target)
        return target, None, target.error, False

    replacement_id = str(uuid.uuid4())
    replacement = ChannelMessage(
        id=replacement_id,
        channel_id=target.channel_id,
        platform_message_id=provider_msg_id[:200] or None,
        direction="outbound",
        content=target.content,
        content_type="text",
        status="sent",
        contact_phone=target.contact_phone,
        contact_phone_hash=target.contact_phone_hash,
        contact_name=target.contact_name,
        reply_to_message_id=target.reply_to_message_id,
        is_ai=bool(target.is_ai),
        handled_by=target.handled_by or "human",
    )
    replacement.quota_idempotency_key = replacement_id
    target.superseded_by_message_id = replacement_id
    db.add(replacement)
    db.add(target)
    await db.commit()
    if replacement.handled_by == "human":
        # Resending a human-authored reply restores human ownership just like
        # the original successful send would have.
        await _mark_human_owned(db, user, target.channel_id, contact)
    await db.refresh(replacement)
    await db.refresh(target)
    return target, replacement, None, True


async def soft_delete_message(
    channel_id: str,
    message_id: str,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """Hide one outbound message from this inbox.

    This is NOT a WhatsApp retraction: the Cloud API has no delete-for-
    everyone endpoint for business messages. The row stays for audit, is
    excluded from AI history, and the UI labels it as removed locally.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    target = (
        await db.execute(
            select(ChannelMessage).where(
                ChannelMessage.id == message_id,
                ChannelMessage.channel_id == channel_id,
            )
        )
    ).scalar_one_or_none()
    if target is None:
        raise ValueError("Message not found")
    if target.direction != "outbound":
        raise ValueError("Only messages this business sent can be removed")
    if target.deleted_at is not None:
        return target

    target.deleted_at = datetime.now(timezone.utc)
    target.deleted_by = user.id
    db.add(target)

    # If the removed message was the thread's newest, the list preview must
    # not keep showing its text. The row stays for audit; the preview becomes
    # the same neutral marker the thread view uses.
    thread = (
        await db.execute(
            select(ChannelThread).where(
                ChannelThread.channel_id == channel_id,
                ChannelThread.contact_phone_hash == target.contact_phone_hash,
            )
        )
    ).scalar_one_or_none()
    if thread is not None and thread.last_message_at is not None:
        last = thread.last_message_at
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        created = target.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created is None or created >= last:
            thread.last_message_preview = encrypt_message_content(
                "Message removed from inbox"
            )
            db.add(thread)

    await db.commit()
    await db.refresh(target)
    return target


async def _mark_human_owned(
    db: AsyncSession, user: User, channel_id: str, contact_phone: str
) -> None:
    """A human sent something: mute the AI for this thread. Best-effort."""
    from .conversation_mode import MODE_HUMAN, set_mode

    try:
        await set_mode(
            db,
            tenant_id=tenant_id_of(user),
            channel_id=channel_id,
            contact_phone=contact_phone,
            mode=MODE_HUMAN,
            by=user.id or "human_reply",
            reason="human_reply",
        )
    except Exception as exc:  # noqa: BLE001 - the message already landed
        logger.warning(
            "conversation mode switch failed after human send "
            "channel=%s: %s", channel_id, exc,
        )


async def send_location_message(
    channel_id: str,
    contact_phone: str,
    latitude: float,
    longitude: float,
    *,
    name: str | None,
    address: str | None,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """Send a native WhatsApp location card and store the outbound row."""
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Location messages are only available on WhatsApp")
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A recipient phone number is required to send")
    if not (math.isfinite(latitude) and -90 <= latitude <= 90):
        raise ValueError("Latitude must be between -90 and 90")
    if not (math.isfinite(longitude) and -180 <= longitude <= 180):
        raise ValueError("Longitude must be between -180 and 180")

    label = (name or "").strip()[:200]
    place = (address or "").strip()[:500]
    lines = [part for part in (label, place) if part]
    lines.append(f"https://maps.google.com/?q={latitude},{longitude}")
    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content("\n".join(lines)),
        content_type="location",
        status="sent",
        contact_phone=encrypt_contact_phone(to),
        contact_phone_hash=hash_contact_phone(to),
        handled_by="human",
    )

    from .meta.providers.base import MetaAPIError

    error = ""
    try:
        phone_number_id, token, error = await _whatsapp_credentials(
            db, user, channel
        )
        if not error:
            async with _one_shot_whatsapp_adapter() as adapter:
                with whatsapp_send_key(outbound.id):
                    outbound.platform_message_id = (
                        await adapter.send_location(
                            phone_number_id, token, to, latitude, longitude,
                            name=label or None, address=place or None,
                        )
                    )[:200] or None
    except MetaAPIError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        error = str(exc)

    if error:
        outbound.status = "failed"
        outbound.error = error[:500]
    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)
    if outbound.status != "failed":
        await _mark_human_owned(db, user, channel_id, to)
    return outbound


async def send_contact_message(
    channel_id: str,
    contact_phone: str,
    *,
    name: str,
    phone: str,
    email: str | None,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """Send a WhatsApp contact card and store the outbound row."""
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Contact cards are only available on WhatsApp")
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A recipient phone number is required to send")
    label = (name or "").strip()[:120]
    if not label:
        raise ValueError("A contact card needs a name")
    number = (phone or "").strip()[:32]
    digits = "".join(ch for ch in number if ch.isdigit())
    if len(digits) < 7:
        raise ValueError("A contact card needs a valid phone number")
    mail = (email or "").strip()[:200]

    card: dict = {
        "name": {"formatted_name": label},
        "phones": [{"phone": number, "type": "WORK"}],
    }
    if mail:
        card["emails"] = [{"email": mail, "type": "WORK"}]

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(f"{label} — {number}"),
        content_type="contact",
        status="sent",
        contact_phone=encrypt_contact_phone(to),
        contact_phone_hash=hash_contact_phone(to),
        handled_by="human",
    )

    from .meta.providers.base import MetaAPIError

    error = ""
    try:
        phone_number_id, token, error = await _whatsapp_credentials(
            db, user, channel
        )
        if not error:
            async with _one_shot_whatsapp_adapter() as adapter:
                with whatsapp_send_key(outbound.id):
                    outbound.platform_message_id = (
                        await adapter.send_contacts(
                            phone_number_id, token, to, [card]
                        )
                    )[:200] or None
    except MetaAPIError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        error = str(exc)

    if error:
        outbound.status = "failed"
        outbound.error = error[:500]
    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)
    if outbound.status != "failed":
        await _mark_human_owned(db, user, channel_id, to)
    return outbound


async def send_document_message(
    channel_id: str,
    contact_phone: str,
    *,
    data: bytes,
    filename: str,
    mime_type: str,
    caption: str | None,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """Upload a document and send it as a native WhatsApp attachment.

    The bytes are written to the private store first so the inbox can show the
    exact file that went out. A storage failure records a failed row and never
    calls Meta — the customer must not receive a file this inbox cannot show.
    """
    from .attachments import display_name, normalize_mime, storage_suffix

    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Documents are only available on WhatsApp")
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A recipient phone number is required to send")
    if not data:
        raise ValueError("The document is empty")
    if len(data) > MAX_OUTBOUND_DOCUMENT_BYTES:
        raise ValueError("Documents must be under 32 MB")

    mime = normalize_mime(mime_type, filename)
    suffix = storage_suffix(mime, filename)
    name = display_name(filename, suffix)
    body = (caption or "").strip()[:1024]
    key = f"{uuid.uuid4().hex}{suffix}"

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(body or name),
        content_type="document",
        status="sent",
        contact_phone=encrypt_contact_phone(to),
        contact_phone_hash=hash_contact_phone(to),
        handled_by="human",
        media_key=key,
        media_mime_type=mime,
        media_filename=name,
    )

    from ...core.storage import put_doc

    try:
        put_doc(f"inbox-{tenant_id_of(user)}", key, data)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        logger.warning(
            "Outbound document store failed channel=%s: %s: %s",
            channel_id, type(exc).__name__, str(exc)[:200],
        )
        outbound.status = "failed"
        outbound.error = "The document could not be stored; nothing was sent."
        # No URL may point at bytes that were never written.
        outbound.media_key = None
        db.add(outbound)
        await db.commit()
        await db.refresh(outbound)
        return outbound

    from .meta.providers.base import MetaAPIError

    error = ""
    try:
        phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
        if not error:
            async with _one_shot_whatsapp_adapter() as adapter:
                media_id = await adapter.upload_media(
                    phone_number_id, token, data, mime, filename=name
                )
                if not media_id:
                    raise MetaAPIError("WhatsApp returned no media id for the document")
                with whatsapp_send_key(outbound.id):
                    outbound.platform_message_id = (
                        await adapter.send_document(
                            phone_number_id, token, to, media_id,
                            filename=name, caption=body or None,
                        )
                    )[:200] or None
    except MetaAPIError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        error = str(exc)

    if error:
        outbound.status = "failed"
        outbound.error = error[:500]
    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)
    if outbound.status != "failed":
        await _mark_human_owned(db, user, channel_id, to)
    return outbound


async def _dispatch_instagram_attachment(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    kind: str,
    url: str,
) -> tuple[str, str]:
    """(message_id, error) for one Instagram photo/voice attachment URL."""
    from .meta.models import MetaAsset
    from .meta.providers.base import MetaAPIError
    from .meta.providers.instagram import InstagramAdapter
    from .meta.service import get_instagram_page_credentials

    ig_account_id = channel.platform_user_id
    if not ig_account_id:
        return "", "This channel has no Instagram account attached."
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.external_asset_id == ig_account_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        return "", "No Instagram account is connected for this channel."
    if not asset.active:
        return "", "This Instagram account is not active."
    page_id, page_token = await get_instagram_page_credentials(db, asset)
    if not page_id or not page_token:
        return (
            "",
            "The Facebook Page linked to this Instagram account has no page token. Reconnect Instagram.",
        )
    adapter = InstagramAdapter()
    try:
        provider_msg_id = await adapter.send_attachment(
            page_id, page_token, to, kind, url
        )
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001 - cleanup only
            pass
    if not provider_msg_id:
        return "", "Instagram accepted the request but returned no message id."
    return provider_msg_id, ""


async def _dispatch_facebook_attachment(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    kind: str,
    url: str,
    caption: str | None,
) -> tuple[str, str]:
    """(message_id, error) for one Messenger photo/voice attachment URL."""
    from .meta.models import MetaAsset
    from .meta.providers.base import MetaAPIError
    from .meta.providers.facebook import FacebookAdapter

    page_id = channel.platform_user_id
    if not page_id:
        return "", "This channel has no Facebook Page attached."
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "facebook",
                MetaAsset.external_asset_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        return "", "No Facebook Page is connected for this channel."
    if not asset.active:
        return "", "This Facebook Page is not active."
    page_token = str((asset.asset_metadata or {}).get("page_access_token") or "")
    if not page_token:
        return "", "The Facebook Page has no page token. Reconnect Facebook."
    adapter = FacebookAdapter()
    try:
        provider_msg_id = await adapter.send_attachment(
            page_id, page_token, to, kind, url, caption=caption
        )
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001 - cleanup only
            pass
    if not provider_msg_id:
        return "", "Facebook accepted the request but returned no message id."
    return provider_msg_id, ""


async def send_media_message(
    channel_id: str,
    contact_phone: str,
    *,
    data: bytes,
    filename: str,
    mime_type: str,
    caption: str | None,
    user: User,
    db: AsyncSession,
    media_base_url: str,
) -> ChannelMessage:
    """Send a photo or voice note from the inbox on Instagram, Messenger or X.

    The bytes are stored in the private inbox first (so the thread can always
    show exactly what was sent). Meta fetches attachments by URL, so a public
    copy is also written for Instagram/Messenger; X uploads the bytes directly
    with its DM media category. Non-Meta audio formats (WebM/Ogg from a browser
    recorder, MP3) are converted to M4A when ffmpeg is available.
    """
    from .attachments import display_name, normalize_mime, storage_suffix

    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform not in DM_MEDIA_PLATFORMS:
        raise ValueError(
            "Photos and voice notes are available on Instagram, Messenger and X"
        )
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A recipient is required to send")
    if not data:
        raise ValueError("The attachment is empty")
    if len(data) > MAX_OUTBOUND_MEDIA_BYTES:
        raise ValueError("Media must be under 25 MB")

    mime = normalize_mime(mime_type, filename)
    if mime.startswith("image/"):
        kind = "image"
    elif mime.startswith("audio/"):
        kind = "audio"
    else:
        raise ValueError("Only photos and voice notes can be sent here")

    if kind == "image":
        if channel.platform == "x":
            if mime not in X_IMAGE_MIMES:
                raise ValueError("X Direct Messages accept JPG, PNG, WEBP or GIF photos")
            if len(data) > MAX_X_IMAGE_BYTES:
                raise ValueError("Photos on X must be under 5 MB")
        else:
            if mime not in META_IMAGE_MIMES:
                raise ValueError("Instagram and Messenger accept JPG, PNG or GIF photos")
            if len(data) > MAX_META_IMAGE_BYTES:
                raise ValueError("Photos must be under 8 MB")
    else:
        if channel.platform == "x":
            raise ValueError(
                "X Direct Messages do not support voice notes — send a photo instead"
            )
        if mime not in META_AUDIO_MIMES:
            from ..tts.audio import AudioFormat, convert_audio

            converted = await convert_audio(data, mime, AudioFormat.M4A)
            if converted is None:
                raise ValueError(
                    "Voice notes must be AAC, M4A or WAV audio "
                    "(install ffmpeg to convert other formats)."
                )
            data, mime = converted
            filename = "voice-note.m4a"

    suffix = storage_suffix(mime, filename)
    name = display_name(filename, suffix)
    key = f"{uuid.uuid4().hex}{suffix}"
    body = (caption or "").strip()
    placeholder = "[image message]" if kind == "image" else "[audio message]"
    # Instagram takes attachment OR text per message, so its caption rides a
    # separate text message and the media row keeps the placeholder. Messenger
    # and X accept text with the attachment in one message.
    inline_caption = channel.platform != "instagram"

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(
            body if (body and inline_caption) else placeholder
        ),
        content_type=kind,
        status="sent",
        contact_phone=encrypt_contact_phone(to),
        contact_phone_hash=hash_contact_phone(to),
        handled_by="human",
        media_key=key,
        media_mime_type=mime,
        media_filename=name,
    )

    from ...core.storage import put_doc

    try:
        await asyncio.to_thread(
            put_doc, f"inbox-{tenant_id_of(user)}", key, data
        )
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        logger.warning(
            "Outbound media store failed channel=%s: %s: %s",
            channel_id, type(exc).__name__, str(exc)[:200],
        )
        outbound.status = "failed"
        outbound.error = "The attachment could not be stored; nothing was sent."
        outbound.media_key = None
        db.add(outbound)
        await db.commit()
        await db.refresh(outbound)
        return outbound

    public_url = ""
    if channel.platform in ("instagram", "facebook"):
        from ...core.storage import local_media_url, put_media

        try:
            media_key, public_url = await asyncio.to_thread(
                put_media, tenant_id_of(user), name, data, mime
            )
            if not public_url:
                public_url = local_media_url(
                    media_base_url, tenant_id_of(user), media_key
                )
        except Exception as exc:  # noqa: BLE001 - recorded on the row
            logger.warning(
                "Outbound media public copy failed channel=%s: %s: %s",
                channel_id, type(exc).__name__, str(exc)[:200],
            )
            outbound.status = "failed"
            outbound.error = (
                "The attachment could not be made reachable to the platform; "
                "nothing was sent."
            )
            db.add(outbound)
            await db.commit()
            await db.refresh(outbound)
            return outbound

    error = ""
    provider_msg_id = ""
    caption_row: ChannelMessage | None = None
    try:
        if channel.platform == "instagram":
            provider_msg_id, error = await _dispatch_instagram_attachment(
                db, user, channel, to, kind, public_url
            )
            if not error and body:
                cap_id, cap_err = await _dispatch_instagram(
                    db, user, channel, to, body
                )
                caption_row = ChannelMessage(
                    id=str(uuid.uuid4()),
                    channel_id=channel_id,
                    platform_message_id=(cap_id or "")[:200] or None,
                    direction="outbound",
                    content=encrypt_message_content(body),
                    content_type="text",
                    status="failed" if cap_err else "sent",
                    error=cap_err[:500] if cap_err else None,
                    contact_phone=encrypt_contact_phone(to),
                    contact_phone_hash=hash_contact_phone(to),
                    handled_by="human",
                )
        elif channel.platform == "facebook":
            provider_msg_id, error = await _dispatch_facebook_attachment(
                db, user, channel, to, kind, public_url, body or None
            )
        else:
            from .x.send import dispatch_x_media

            provider_msg_id, error = await dispatch_x_media(
                db, channel, to, data=data, mime=mime, caption=body or None
            )
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        error = str(exc)

    if error:
        outbound.status = "failed"
        outbound.error = error[:500]
    else:
        outbound.platform_message_id = (provider_msg_id or "")[:200] or None
    db.add(outbound)
    if caption_row is not None:
        db.add(caption_row)
    await db.commit()
    await db.refresh(outbound)
    if caption_row is not None:
        await db.refresh(caption_row)
        try:
            from .realtime import publish_inbox_event

            await publish_inbox_event(tenant_id_of(user), {
                "type": "message",
                "id": caption_row.id,
                "channel_id": caption_row.channel_id,
                "platform": "instagram",
                "direction": "outbound",
                "content": body,
                "content_type": "text",
                "status": caption_row.status,
                "error": caption_row.error,
                "contact_phone": decrypt_contact_phone(caption_row.contact_phone),
                "created_at": caption_row.created_at,
            })
        except Exception:  # noqa: BLE001 - realtime is best-effort
            pass
    if outbound.status != "failed":
        await _mark_human_owned(db, user, channel_id, to)
    return outbound


async def send_sticker_message(
    channel_id: str,
    contact_phone: str,
    *,
    data: bytes,
    filename: str,
    mime_type: str,
    user: User,
    db: AsyncSession,
) -> ChannelMessage:
    """Upload and send a WhatsApp sticker (WebP, bounded by Meta's limit)."""
    from .attachments import normalize_mime, storage_suffix

    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Stickers are only available on WhatsApp")
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A recipient phone number is required to send")
    if not data:
        raise ValueError("The sticker is empty")
    mime = normalize_mime(mime_type, filename)
    if mime != "image/webp":
        raise ValueError("Stickers must be a WebP image")
    if len(data) > MAX_OUTBOUND_STICKER_BYTES:
        raise ValueError("Stickers must be under 500 KB")

    suffix = storage_suffix(mime, filename)
    key = f"{uuid.uuid4().hex}{suffix}"
    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content("Sticker"),
        content_type="sticker",
        status="sent",
        contact_phone=encrypt_contact_phone(to),
        contact_phone_hash=hash_contact_phone(to),
        handled_by="human",
        media_key=key,
        media_mime_type=mime,
        media_filename=f"sticker{suffix}",
    )

    from ...core.storage import put_doc

    try:
        put_doc(f"inbox-{tenant_id_of(user)}", key, data)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        logger.warning(
            "Outbound sticker store failed channel=%s: %s: %s",
            channel_id, type(exc).__name__, str(exc)[:200],
        )
        outbound.status = "failed"
        outbound.error = "The sticker could not be stored; nothing was sent."
        # No URL may point at bytes that were never written.
        outbound.media_key = None
        db.add(outbound)
        await db.commit()
        await db.refresh(outbound)
        return outbound

    from .meta.providers.base import MetaAPIError

    error = ""
    try:
        phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
        if not error:
            async with _one_shot_whatsapp_adapter() as adapter:
                media_id = await adapter.upload_media(
                    phone_number_id, token, data, mime, filename=f"sticker{suffix}"
                )
                if not media_id:
                    raise MetaAPIError("WhatsApp returned no media id for the sticker")
                with whatsapp_send_key(outbound.id):
                    outbound.platform_message_id = (
                        await adapter.send_sticker(
                            phone_number_id, token, to, media_id
                        )
                    )[:200] or None
    except MetaAPIError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded on the row
        error = str(exc)

    if error:
        outbound.status = "failed"
        outbound.error = error[:500]
    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)
    if outbound.status != "failed":
        await _mark_human_owned(db, user, channel_id, to)
    return outbound


async def set_contact_blocked(
    channel_id: str,
    contact_phone: str,
    blocked: bool,
    user: User,
    db: AsyncSession,
) -> ChannelThread:
    """Block or unblock a customer on the provider, then mirror the state.

    WhatsApp owns the block. The thread columns are only a cache so the inbox
    can render the correct button without a Graph call per thread; a provider
    rejection is raised and leaves the cache untouched.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Blocking is only available on WhatsApp")
    to = (contact_phone or "").strip()
    if not to:
        raise ValueError("A contact phone number is required")

    phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
    if error:
        raise ValueError(error)

    from .meta.providers.base import MetaAPIError
    from .meta.providers.whatsapp import WhatsAppAdapter

    adapter = WhatsAppAdapter()
    try:
        if blocked:
            await adapter.block_user(phone_number_id, token, to)
        else:
            await adapter.unblock_user(phone_number_id, token, to)
    except MetaAPIError as exc:
        raise ValueError(str(exc)) from exc
    finally:
        # A one-shot adapter owns its own httpx client; leaving it open keeps
        # a connection (and its tasks) alive after the request.
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001 - cleanup must not mask the result
            pass

    from .conversation_mode import _ensure_thread

    thread = await _ensure_thread(
        db, tenant_id=tenant_id_of(user), channel_id=channel_id,
        contact_phone=to,
    )
    if thread is None:
        raise ValueError("Could not update this conversation")
    thread.blocked_at = datetime.now(timezone.utc) if blocked else None
    thread.blocked_by = (user.id or None) if blocked else None
    db.add(thread)
    await db.commit()
    await db.refresh(thread)
    return thread


async def _dispatch_whatsapp(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    text: str,
    *,
    context_message_id: str | None = None,
    idempotency_key: str | None = None,
) -> tuple[str, str]:
    """(provider_message_id, error). Exactly one of the two is meaningful.

    Ownership is re-resolved from the database rather than trusted from the
    channel row, mirroring the consumer: a channel must belong to this tenant
    before we use its credentials.
    """
    from .meta.providers.base import MetaAPIError

    phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
    if error:
        return "", error

    try:
        async with _one_shot_whatsapp_adapter() as adapter:
            with whatsapp_send_key(idempotency_key or str(uuid.uuid4())):
                provider_msg_id = await adapter.send_text_message(
                    phone_number_id, token, to, text,
                    context_message_id=context_message_id,
                )
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    if not provider_msg_id:
        return "", "WhatsApp accepted the request but returned no message id."
    return provider_msg_id, ""


async def _whatsapp_credentials(
    db: AsyncSession, user: User, channel: Channel
) -> tuple[str, str, str]:
    """(phone_number_id, token, error) for a channel's WhatsApp number."""
    from .meta.credentials import decrypt_connection_token
    from .meta.models import MetaAsset

    phone_number_id = channel.platform_user_id
    if not phone_number_id:
        return "", "", "This channel has no WhatsApp number attached."

    result = await db.execute(
        select(MetaAsset)
        .where(
            MetaAsset.tenant_id == tenant_id_of(user),
            MetaAsset.provider == "whatsapp",
            MetaAsset.external_asset_id == phone_number_id,
        )
        .options(selectinload(MetaAsset.connection))
    )
    asset = result.scalar_one_or_none()
    if asset is None:
        return "", "", "No WhatsApp account is connected for this number."
    if not asset.active:
        return "", "", "This WhatsApp number is not active."

    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        return "", "", "WhatsApp credentials are missing. Reconnect the account."
    return phone_number_id, token, ""


async def _dispatch_whatsapp_interactive(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    kind: str,
    payload: dict,
) -> tuple[str, str]:
    """(provider_message_id, error) for buttons / list / CTA messages."""
    from .meta.providers.base import MetaAPIError
    from .meta.providers.whatsapp import WhatsAppAdapter

    phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
    if error:
        return "", error

    adapter = WhatsAppAdapter()
    try:
        if kind == "buttons":
            provider_msg_id = await adapter.send_interactive_buttons(
                phone_number_id, token, to,
                payload["body"], payload["buttons"],
                header=payload.get("header"), footer=payload.get("footer"),
            )
        elif kind == "list":
            provider_msg_id = await adapter.send_interactive_list(
                phone_number_id, token, to,
                payload["body"], payload["button_text"], payload["sections"],
                header=payload.get("header"), footer=payload.get("footer"),
            )
        elif kind == "cta":
            provider_msg_id = await adapter.send_cta_url_message(
                phone_number_id, token, to,
                payload["body"], payload["display_text"], payload["url"],
                header=payload.get("header"), footer=payload.get("footer"),
            )
        else:
            return "", f"Unknown interactive kind {kind!r}"
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    except ValueError as exc:
        return "", str(exc)[:500]
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001 - cleanup must not mask the result
            pass
    if not provider_msg_id:
        return "", "WhatsApp accepted the request but returned no message id."
    return provider_msg_id, ""


async def send_interactive_message(
    channel_id: str,
    *,
    contact_phone: str,
    kind: str,
    payload: dict,
    user: User,
    db: AsyncSession,
    contact_name: str | None = None,
) -> ChannelMessage:
    """Send buttons / a list / a CTA link and record the outcome.

    Same persistence and ownership rules as ``send_message``: the row carries
    the provider's verdict (never optimistic), and a *successful* send means a
    human now owns the thread, so the AI steps back.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    recipient = (contact_phone or "").strip()
    if not recipient:
        raise ValueError("A recipient phone number is required to send")
    if channel.platform != "whatsapp":
        raise ValueError("Interactive messages are only available on WhatsApp")

    from .meta.interactive import readable_content

    if kind == "buttons":
        shown = list(payload.get("buttons") or [])
    elif kind == "list":
        shown = [str(payload.get("button_text") or "")]
        for section in payload.get("sections") or []:
            shown += [str(r.get("title") or "") for r in section.get("rows") or []]
    elif kind == "cta":
        shown = [str(payload.get("display_text") or "")]
    else:
        raise ValueError(f"Unknown interactive kind {kind!r}")

    outbound = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        direction="outbound",
        content=encrypt_message_content(
            readable_content(str(payload.get("body") or ""), shown)
        ),
        content_type="interactive",
        status="sent",
        contact_phone=encrypt_contact_phone(recipient),
        contact_phone_hash=hash_contact_phone(recipient),
        contact_name=contact_name or None,
        handled_by="human",
    )

    try:
        with whatsapp_send_key(outbound.id):
            provider_msg_id, error = await _dispatch_whatsapp_interactive(
                db, user, channel, recipient, kind, payload,
            )
    except Exception as exc:  # noqa: BLE001 - recorded on the row, not raised
        provider_msg_id, error = "", str(exc)[:500]

    if error:
        outbound.status = "failed"
        outbound.error = error
    else:
        outbound.platform_message_id = provider_msg_id[:200] or None
        outbound.status = "sent"

    db.add(outbound)
    await db.commit()
    await db.refresh(outbound)

    if not error:
        from .conversation_mode import MODE_HUMAN, set_mode

        try:
            await set_mode(
                db,
                tenant_id=tenant_id_of(user),
                channel_id=channel_id,
                contact_phone=recipient,
                mode=MODE_HUMAN,
                by=user.id or "human_reply",
                reason="human_reply",
            )
        except Exception as exc:  # noqa: BLE001 - the message already landed
            logger.warning(
                "conversation mode switch failed after interactive send "
                "channel=%s: %s", channel_id, exc,
            )
    return outbound


async def whatsapp_number_health(
    channel_id: str, user: User, db: AsyncSession
) -> dict:
    """Meta's quality rating + messaging limit for this channel's number."""
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Number health is only available on WhatsApp")
    phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
    if error:
        raise ValueError(error)

    async with _one_shot_whatsapp_adapter() as adapter:
        return await adapter.get_number_health(phone_number_id, token)


async def whatsapp_conversation_analytics(
    channel_id: str, user: User, db: AsyncSession, *, days: int = 30
) -> dict:
    """Meta-side conversation categories for this channel's number."""
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("Conversation analytics are only available on WhatsApp")
    phone_number_id, token, error = await _whatsapp_credentials(db, user, channel)
    if error:
        raise ValueError(error)
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=max(1, min(int(days), 90)) - 1)
    async with _one_shot_whatsapp_adapter() as adapter:
        return await adapter.get_conversation_analytics(
            phone_number_id, token,
            start=start.isoformat(), end=end.isoformat(),
        )


_QR_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_QR_CODE_LENGTH = 8


async def _whatsapp_qr_phone(db: AsyncSession, user: User, channel: Channel) -> str:
    """The number a customer scans into, from the connected Meta asset.

    Never inferred from the channel name: a wrong number prints a QR that
    reaches a stranger. A connected number always has its asset row, so a
    missing phone means the connection needs refreshing.
    """
    from .meta.models import MetaAsset

    row = (
        await db.execute(
            select(MetaAsset.phone, MetaAsset.active)
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.external_asset_id == channel.platform_user_id,
            )
            .limit(1)
        )
    ).first()
    if row is None or not row.phone:
        raise ValueError(
            "This number has no display phone on record. Reconnect WhatsApp "
            "to refresh it."
        )
    if not row.active:
        raise ValueError("This WhatsApp number is not active.")
    digits = "".join(ch for ch in row.phone if ch.isdigit())
    if not digits:
        raise ValueError(
            "This number has no display phone on record. Reconnect WhatsApp "
            "to refresh it."
        )
    return digits


def _qr_payload(row: WhatsAppQrCode) -> dict:
    return {
        "code": row.code,
        "prefilled_message": row.prefilled_message,
        "deep_link_url": row.deep_link_url,
        # Kept in the shape for older clients; the QR image is rendered in the
        # browser from the deep link, so no remote image is needed.
        "qr_image_url": None,
    }


async def list_whatsapp_qr_codes(
    channel_id: str, user: User, db: AsyncSession
) -> list[dict]:
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("QR codes are only available on WhatsApp")
    rows = (
        await db.execute(
            select(WhatsAppQrCode)
            .where(
                WhatsAppQrCode.tenant_id == tenant_id_of(user),
                WhatsAppQrCode.channel_id == channel_id,
            )
            .order_by(WhatsAppQrCode.created_at.desc())
        )
    ).scalars().all()
    return [_qr_payload(row) for row in rows]


async def create_whatsapp_qr_code(
    channel_id: str,
    prefilled_message: str,
    user: User,
    db: AsyncSession,
    *,
    image_format: str = "PNG",
) -> dict:
    """Create a local `wa.me` link. No Meta permission and no expiry.

    `image_format` is accepted for the existing API shape; the image is
    rendered client-side, so the value does not matter.
    """
    message = (prefilled_message or "").strip()
    if not message:
        raise ValueError("a QR code needs a pre-filled message")
    if len(message) > 140:
        raise ValueError("the pre-filled message must be 140 characters or fewer")

    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("QR codes are only available on WhatsApp")

    # A repeated create with the same wording should not litter the list.
    existing = (
        await db.execute(
            select(WhatsAppQrCode)
            .where(
                WhatsAppQrCode.tenant_id == tenant_id_of(user),
                WhatsAppQrCode.channel_id == channel_id,
                WhatsAppQrCode.prefilled_message == message,
            )
            .order_by(WhatsAppQrCode.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _qr_payload(existing)

    phone = await _whatsapp_qr_phone(db, user, channel)
    deep_link = f"https://wa.me/{phone}?text={quote(message, safe='')}"

    code = "".join(secrets.choice(_QR_ALPHABET) for _ in range(_QR_CODE_LENGTH))
    for _ in range(5):
        taken = (
            await db.execute(
                select(WhatsAppQrCode.id)
                .where(
                    WhatsAppQrCode.tenant_id == tenant_id_of(user),
                    WhatsAppQrCode.code == code,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if taken is None:
            break
        code = "".join(
            secrets.choice(_QR_ALPHABET) for _ in range(_QR_CODE_LENGTH)
        )

    row = WhatsAppQrCode(
        tenant_id=tenant_id_of(user),
        channel_id=channel_id,
        code=code,
        prefilled_message=message,
        deep_link_url=deep_link,
        created_by=user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _qr_payload(row)


async def delete_whatsapp_qr_code(
    channel_id: str, code: str, user: User, db: AsyncSession
) -> bool:
    channel = await get_channel(channel_id, user, db)
    if not channel:
        raise ValueError("Channel not found")
    if channel.platform != "whatsapp":
        raise ValueError("QR codes are only available on WhatsApp")
    row = (
        await db.execute(
            select(WhatsAppQrCode).where(
                WhatsAppQrCode.tenant_id == tenant_id_of(user),
                WhatsAppQrCode.channel_id == channel_id,
                WhatsAppQrCode.code == code,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def _dispatch_instagram(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    text: str,
) -> tuple[str, str]:
    """(provider_message_id, error) for Instagram DMs. `to` is the
    customer's IGSID.

    Sends ride the parent Facebook Page's token — the IG connection holds a
    user token, useless for messaging — so unlike the WhatsApp path there is
    no connection-token decryption here, just the parent asset lookup.
    """
    from .meta.models import MetaAsset
    from .meta.providers.base import MetaAPIError
    from .meta.providers.instagram import InstagramAdapter
    from .meta.service import get_instagram_page_credentials

    ig_account_id = channel.platform_user_id
    if not ig_account_id:
        return "", "This channel has no Instagram account attached."

    result = await db.execute(
        select(MetaAsset).where(
            MetaAsset.tenant_id == tenant_id_of(user),
            MetaAsset.provider == "instagram",
            MetaAsset.external_asset_id == ig_account_id,
        )
    )
    asset = result.scalar_one_or_none()
    if asset is None:
        return "", "No Instagram account is connected for this channel."
    if not asset.active:
        return "", "This Instagram account is not active."

    page_id, page_token = await get_instagram_page_credentials(db, asset)
    if not page_id or not page_token:
        return (
            "",
            "The Facebook Page linked to this Instagram account has no page "
            "token. Reconnect Instagram.",
        )

    try:
        provider_msg_id = await InstagramAdapter().send_text_message(
            page_id, page_token, to, text
        )
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    if not provider_msg_id:
        return "", "Instagram accepted the request but returned no message id."
    return provider_msg_id, ""


async def _dispatch_facebook(
    db: AsyncSession,
    user: User,
    channel: Channel,
    to: str,
    text: str,
) -> tuple[str, str]:
    """(provider_message_id, error) for Messenger DMs. `to` is the customer PSID.

    The Page access token stored on the asset is what sends; the channel row
    only names which Page.
    """
    from .meta.models import MetaAsset
    from .meta.providers.base import MetaAPIError
    from .meta.providers.facebook import FacebookAdapter

    page_id = channel.platform_user_id
    if not page_id:
        return "", "This channel has no Facebook Page attached."
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "facebook",
                MetaAsset.external_asset_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        return "", "No Facebook Page is connected for this channel."
    if not asset.active:
        return "", "This Facebook Page is not active."
    page_token = str((asset.asset_metadata or {}).get("page_access_token") or "")
    if not page_token:
        return "", "The Facebook Page has no page token. Reconnect Facebook."
    try:
        provider_msg_id = await FacebookAdapter().send_text_message(
            page_id, page_token, to, text
        )
    except MetaAPIError as exc:
        detail = f"{exc.status_code}: {exc}" if exc.status_code else str(exc)
        return "", detail[:500]
    if not provider_msg_id:
        return "", "Facebook accepted the request but returned no message id."
    return provider_msg_id, ""


async def list_messages(
    channel_id: str, user: User, db: AsyncSession, limit: int = 50, offset: int = 0
) -> tuple[list[ChannelMessage], int]:
    channel = await get_channel(channel_id, user, db)
    if not channel:
        return [], 0

    count_result = await db.execute(
        select(func.count()).where(ChannelMessage.channel_id == channel_id)
    )
    total = count_result.scalar() or 0
    result = await db.execute(
        select(ChannelMessage)
        .where(ChannelMessage.channel_id == channel_id)
        .order_by(ChannelMessage.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


# --- inbox: per-customer threads ------------------------------------------
#
# A channel is a phone number serving many customers, so the inbox cannot be a
# flat message list. Threads are derived at read time by grouping on
# (channel_id, contact_phone) rather than stored: there is no per-thread state
# worth its own table, and a new inbound message should never need to
# back-fill anything.

UNKNOWN_THREAD_KEY = "unknown"

# Message content is encrypted at rest (SEC-M2), so Postgres cannot index it
# or answer a LIKE against it. Search therefore decrypts a bounded window of
# the newest messages instead of the tenant's whole history: one keystroke
# must never become a full-table scan of a multi-year archive. 5,000 rows is
# a few MB of ciphertext and tens of milliseconds of AES per request.
INBOX_SEARCH_MESSAGE_LIMIT = 5000
# Per-channel slice of that budget. One channel gets the whole window; many
# channels each get a fair share so one busy number cannot starve the rest.
# The slice is derived from the total (never a fixed floor) so a tenant with
# thousands of channels still fetches at most INBOX_SEARCH_MESSAGE_LIMIT rows.
# The page size is at most 100; a search for a common word can match
# thousands of threads. Cap the keys we ask Postgres to resolve.
INBOX_SEARCH_MAX_THREADS = 500
# One-character queries match nearly everything. Treat them as "no filter"
# rather than letting them drive the bounded scan.
INBOX_SEARCH_MIN_QUERY_CHARS = 2
# Pre-backfill fallback only (no channel_threads rows exist yet). Bounded so
# a tenant whose summary rows are missing cannot make one inbox load read
# the entire message table.
INBOX_FALLBACK_MESSAGE_LIMIT = 5000


def thread_key(contact_phone: str | None) -> str:
    return contact_phone or UNKNOWN_THREAD_KEY


def _as_utc(value: datetime | None) -> datetime:
    """Normalise SQLite's naive datetimes so Python-side sorts never mix
    aware and naive values."""
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _thread_profiles(
    db: AsyncSession,
    tenant_id: str,
    threads: list[ChannelThread],
    by_id: dict[str, Channel],
) -> dict:
    """Load cached contact profiles for a page of threads in one query."""
    profile_keys = {
        (by_id[t.channel_id].platform, decrypt_contact_phone(t.contact_phone))
        for t in threads
        if t.contact_phone is not None and t.channel_id in by_id
    }
    if not profile_keys:
        return {}
    rows = (
        await db.execute(
            select(ContactProfile).where(
                ContactProfile.tenant_id == tenant_id,
                # Match the exact (platform, contact) pairs. Two separate IN
                # clauses would also fetch the cross-product pairs.
                tuple_(
                    ContactProfile.platform, ContactProfile.contact_id
                ).in_(profile_keys),
            )
        )
    ).scalars().all()
    return {(r.platform, r.contact_id): r for r in rows}


async def _google_thread_profiles(
    db: AsyncSession,
    threads: list[ChannelThread],
    by_id: dict[str, Channel],
) -> dict:
    """Resolve Google reviewer names/avatars for a page of threads.

    Google reviewers have no ContactProfile row. Their identity lives on the
    ReviewInsight created from the review payload, so the inbox resolves the
    latest review per thread in two bulk queries rather than showing the
    synthetic ``google:<digest>`` key.
    """
    from types import SimpleNamespace

    from ..analytics.models import ReviewInsight

    google_threads = [
        t for t in threads
        if t.contact_phone_hash
        and t.channel_id in by_id
        and by_id[t.channel_id].platform == "google_reviews"
    ]
    if not google_threads:
        return {}
    hashes = {t.contact_phone_hash for t in google_threads if t.contact_phone_hash}
    channel_ids = {t.channel_id for t in google_threads}
    rows = (
        await db.execute(
            select(
                ChannelMessage.channel_id,
                ChannelMessage.contact_phone_hash,
                ChannelMessage.platform_message_id,
            )
            .where(
                ChannelMessage.channel_id.in_(channel_ids),
                ChannelMessage.contact_phone_hash.in_(hashes),
                ChannelMessage.direction == "inbound",
            )
            .order_by(ChannelMessage.created_at.desc())
            .limit(2000)
        )
    ).all()
    latest_review: dict[tuple[str, str], str] = {}
    for channel_id, phone_hash, review_id in rows:
        if review_id:
            latest_review.setdefault((channel_id, phone_hash), review_id)
    if not latest_review:
        return {}
    review_ids = set(latest_review.values())
    insights = (
        await db.execute(
            select(
                ReviewInsight.channel_id,
                ReviewInsight.review_id,
                ReviewInsight.reviewer_name,
                ReviewInsight.reviewer_photo_url,
            ).where(
                ReviewInsight.channel_id.in_(channel_ids),
                ReviewInsight.review_id.in_(review_ids),
            )
        )
    ).all()
    by_review = {
        (channel_id, review_id): (name, photo)
        for channel_id, review_id, name, photo in insights
    }
    out: dict = {}
    for thread in google_threads:
        review_id = latest_review.get(
            (thread.channel_id, thread.contact_phone_hash)
        )
        name, photo = by_review.get(
            (thread.channel_id, review_id), (None, None)
        )
        phone = decrypt_contact_phone(thread.contact_phone)
        if phone and (name or photo):
            out[(by_id[thread.channel_id].platform, phone)] = SimpleNamespace(
                name=name,
                username=None,
                avatar_url=photo,
                profile_fetched_at=None,
            )
    return out


async def _thread_lead_categories(
    db: AsyncSession,
    tenant_id: str,
    pairs: set[tuple[str, str]],
) -> dict[tuple[str, str], str]:
    """Canonical lead label for a page of threads, in one indexed query.

    The inbox row stores the per-message conversation category (complaint,
    question); the lead's own category lives on `leads`. Loading it here
    keeps the inbox labels identical to the lead card, digest and escalation
    email instead of re-deriving a label in the browser.
    """
    if not pairs:
        return {}
    rows = (
        await db.execute(
            select(Lead.channel_id, Lead.contact_id, Lead.category).where(
                Lead.tenant_id == tenant_id,
                Lead.merged_into_id.is_(None),
                tuple_(Lead.channel_id, Lead.contact_id).in_(pairs),
            )
        )
    ).all()
    return {
        (channel_id, contact_id): category
        for channel_id, contact_id, category in rows
        if category
    }


def _thread_lead_pairs(threads: list[ChannelThread]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for t in threads:
        if t.contact_phone is None:
            continue
        phone = decrypt_contact_phone(t.contact_phone)
        if phone:
            pairs.add((t.channel_id, phone))
    return pairs


async def _thread_assignee_names(
    db: AsyncSession, threads: list[ChannelThread]
) -> dict[str, str]:
    """Display names for the owners on a page of threads, in one query."""
    ids = {t.assigned_to for t in threads if t.assigned_to}
    if not ids:
        return {}
    rows = (
        await db.execute(select(User).where(User.id.in_(ids)))
    ).scalars().all()
    return {
        u.id: (
            f"{u.first_name or ''} {u.last_name or ''}".strip() or u.email
        )
        for u in rows
    }


# Meta's standard 24-hour customer-service window applies to WhatsApp,
# Instagram and Messenger (Facebook Page) DMs. X DMs and Google reviews have
# no such window.
META_REPLY_WINDOW_PLATFORMS = frozenset({"whatsapp", "instagram", "facebook"})
REPLY_WINDOW_HOURS = 24


async def _thread_last_inbound_map(
    db: AsyncSession, threads: list[ChannelThread]
) -> dict[tuple[str, str], datetime]:
    """The newest inbound message timestamp for each thread on one page.

    One indexed grouped query for the page instead of a per-thread query.
    ChannelThread stores ``__unknown__`` for the null-hash catch-all thread,
    while ChannelMessage keeps that hash NULL.
    """
    known: set[tuple[str, str]] = set()
    unknown_channels: set[str] = set()
    for t in threads:
        h = t.contact_phone_hash
        if not h or h == "__unknown__":
            unknown_channels.add(t.channel_id)
        else:
            known.add((t.channel_id, h))
    result: dict[tuple[str, str], datetime] = {}
    if known:
        rows = await db.execute(
            select(
                ChannelMessage.channel_id,
                ChannelMessage.contact_phone_hash,
                func.max(ChannelMessage.created_at),
            )
            .where(
                ChannelMessage.direction == "inbound",
                tuple_(
                    ChannelMessage.channel_id,
                    ChannelMessage.contact_phone_hash,
                ).in_(list(known)),
            )
            .group_by(
                ChannelMessage.channel_id,
                ChannelMessage.contact_phone_hash,
            )
        )
        for channel_id, phone_hash, last_at in rows.all():
            if last_at is not None:
                result[(channel_id, phone_hash)] = last_at
    if unknown_channels:
        rows = await db.execute(
            select(
                ChannelMessage.channel_id,
                func.max(ChannelMessage.created_at),
            )
            .where(
                ChannelMessage.direction == "inbound",
                ChannelMessage.channel_id.in_(unknown_channels),
                ChannelMessage.contact_phone_hash.is_(None),
            )
            .group_by(ChannelMessage.channel_id)
        )
        for channel_id, last_at in rows.all():
            if last_at is not None:
                result[(channel_id, "__unknown__")] = last_at
    return result


def _thread_last_inbound_for(
    last_inbound: dict[tuple[str, str], datetime],
    thread: ChannelThread,
) -> datetime | None:
    key_hash = thread.contact_phone_hash or "__unknown__"
    return last_inbound.get((thread.channel_id, key_hash))


def _thread_payloads(
    threads: list[ChannelThread],
    by_id: dict[str, Channel],
    profiles: dict,
    lead_categories: dict[tuple[str, str], str] | None = None,
    assignee_names: dict[str, str] | None = None,
    last_inbound: dict[tuple[str, str], datetime] | None = None,
) -> list[dict]:
    """Serialise thread rows for the inbox response."""
    lead_categories = lead_categories or {}
    assignee_names = assignee_names or {}
    last_inbound = last_inbound or {}
    out: list[dict] = []
    for t in threads:
        ch = by_id.get(t.channel_id)
        if ch is None:
            continue
        phone = t.contact_phone
        decrypted_phone = decrypt_contact_phone(phone) if phone is not None else None
        profile = (
            profiles.get((ch.platform, decrypted_phone))
            if decrypted_phone is not None
            else None
        )
        name = t.contact_name
        if profile is not None and profile.name:
            name = profile.name
        # A Google reviewer has no phone number; never show the synthetic
        # `google:<digest>` thread key as their name.
        fallback_name = (
            "Google reviewer"
            if ch.platform == "google_reviews"
            else decrypted_phone
        )
        decrypted_last = (
            decrypt_message_content(t.last_message_preview)
            if t.last_message_preview
            else ""
        )
        category = t.category or "normal"
        priority = t.priority or "normal"
        last_inbound_at = _thread_last_inbound_for(last_inbound, t)
        out.append(
            {
                "key": thread_key(decrypted_phone),
                "contact_phone": decrypted_phone,
                "display_name": name or fallback_name,
                "username": profile.username if profile else None,
                "avatar_url": profile.avatar_url if profile else None,
                "channel_id": t.channel_id,
                "channel_name": ch.display_name,
                "platform": ch.platform,
                "last_message": (decrypted_last or "")[:280],
                "last_message_at": t.last_message_at.isoformat() if t.last_message_at else None,
                "last_inbound_at": (
                    last_inbound_at.isoformat() if last_inbound_at else None
                ),
                "last_direction": t.last_direction,
                "message_count": int(t.total_count or 0),
                "unread": 0 if phone is None else int(t.unread_count or 0),
                "is_unknown": phone is None,
                "category": category,
                "priority": priority,
                "lead_category": (
                    lead_categories.get((t.channel_id, decrypted_phone))
                    if decrypted_phone is not None
                    else None
                ),
                "assigned_to": t.assigned_to,
                "assigned_at": (
                    t.assigned_at.isoformat() if t.assigned_at else None
                ),
                "assignee_name": (
                    assignee_names.get(t.assigned_to)
                    if t.assigned_to
                    else None
                ),
                "important": is_important(priority, category),
                "can_reply": ch.platform != "google_reviews" and phone is not None,
                "archived": t.archived_at is not None,
                "pinned": t.pinned_at is not None,
                "mode": t.conversation_mode or "ai",
                "mode_changed_at": (
                    t.mode_changed_at.isoformat() if t.mode_changed_at else None
                ),
                "mode_changed_by": t.mode_changed_by,
            }
        )
    return out


async def _active_user_channels(
    user: User,
    db: AsyncSession,
    *,
    visible_channel_ids: set[str] | None = None,
    platform: str | None = None,
) -> tuple[list[Channel], dict[str, Channel]]:
    """Channels this tenant can actually see, with RBAC and platform applied.

    Disconnected channels and deactivated Meta assets are excluded for the
    same reason as before: their history is preserved, but they are not
    reachable until reconnected.
    """
    tenant_id = tenant_id_of(user)
    channels = list(
        (
            await db.execute(select(Channel).where(Channel.user_id == tenant_id))
        ).scalars().all()
    )
    if not channels:
        return [], {}

    from .meta.models import MetaAsset

    inactive_assets = {
        (provider, external)
        for provider, external in (
            await db.execute(
                select(MetaAsset.provider, MetaAsset.external_asset_id).where(
                    MetaAsset.tenant_id == tenant_id,
                    MetaAsset.active.is_(False),
                )
            )
        ).all()
    }
    channels = [
        c
        for c in channels
        if c.status != "disconnected"
        and (c.platform, c.platform_user_id) not in inactive_assets
        and (platform is None or c.platform == platform)
        and (visible_channel_ids is None or c.id in visible_channel_ids)
    ]
    return channels, {c.id: c for c in channels}


def _thread_importance_expr():
    """SQL mirror of is_important() for filtering and ordering."""
    return or_(
        func.lower(func.coalesce(ChannelThread.priority, "normal")).in_(
            list(IMPORTANT_PRIORITIES)
        ),
        func.lower(func.coalesce(ChannelThread.category, "")) == "complaint",
    )


def _thread_rank_expr(sort: str):
    if sort == "pinned":
        return case((ChannelThread.pinned_at.is_not(None), 0), else_=1)
    if sort == "important":
        return case((_thread_importance_expr(), 0), else_=1)
    return None


def _thread_rank_value(thread: ChannelThread, sort: str) -> int:
    if sort == "pinned":
        return 0 if thread.pinned_at is not None else 1
    if sort == "important":
        return 0 if is_important(thread.priority, thread.category) else 1
    if sort == "messages":
        return int(thread.total_count or 0)
    return 0


def _thread_sort_at(thread: ChannelThread) -> datetime:
    return _as_utc(thread.last_message_at or thread.created_at)


def _encode_thread_cursor(
    sort: str, primary: int, sort_at: datetime, thread_id: str
) -> str:
    payload = json.dumps(
        {
            "s": sort,
            "p": int(primary),
            "t": _as_utc(sort_at).isoformat(),
            "id": thread_id,
        },
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_thread_cursor(
    cursor: str, expected_sort: str
) -> tuple[int, datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode())
        if data.get("s") != expected_sort:
            raise ValueError("cursor sort mismatch")
        primary = int(data["p"])
        sort_at = datetime.fromisoformat(str(data["t"]))
        thread_id = str(data["id"])
    except (ValueError, TypeError, KeyError, UnicodeDecodeError):
        raise ValueError("invalid thread cursor") from None
    return primary, _as_utc(sort_at), thread_id


def _thread_cursor_filter(
    sort: str,
    primary: int,
    sort_at: datetime,
    thread_id: str,
    *,
    rank_expr,
    sort_at_expr,
):
    """Keyset condition for the requested thread ordering."""
    if sort in ("pinned", "important"):
        return or_(
            rank_expr > primary,
            and_(rank_expr == primary, sort_at_expr < sort_at),
            and_(
                rank_expr == primary,
                sort_at_expr == sort_at,
                ChannelThread.id < thread_id,
            ),
        )
    if sort == "messages":
        return or_(
            ChannelThread.total_count < primary,
            and_(ChannelThread.total_count == primary, sort_at_expr < sort_at),
            and_(
                ChannelThread.total_count == primary,
                sort_at_expr == sort_at,
                ChannelThread.id < thread_id,
            ),
        )
    return or_(
        sort_at_expr < sort_at,
        and_(
            sort_at_expr == sort_at,
            ChannelThread.id < thread_id,
        ),
    )


async def _search_thread_keys(
    db: AsyncSession,
    channel_ids: list[str],
    needle: str,
) -> list[tuple[str, str]]:
    """Bounded recent-message search; returns matched thread keys."""
    total_budget = INBOX_SEARCH_MESSAGE_LIMIT
    per_channel = max(1, total_budget // len(channel_ids))

    scanned: list = []
    for channel_id in channel_ids:
        rows = (
            await db.execute(
                select(
                    ChannelMessage.channel_id,
                    ChannelMessage.contact_phone_hash,
                    ChannelMessage.content,
                    ChannelMessage.created_at,
                )
                .where(
                    ChannelMessage.channel_id == channel_id,
                    ChannelMessage.deleted_at.is_(None),
                )
                .order_by(ChannelMessage.created_at.desc())
                .limit(per_channel)
            )
        ).all()
        scanned.extend(rows)

    scanned.sort(key=lambda r: _as_utc(r.created_at), reverse=True)
    del scanned[total_budget:]

    matched: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in scanned:
        text = decrypt_message_content(row.content) or ""
        if needle not in text.lower():
            continue
        key = (row.channel_id, row.contact_phone_hash or "__unknown__")
        if key in seen:
            continue
        seen.add(key)
        matched.append(key)
        if len(matched) >= INBOX_SEARCH_MAX_THREADS:
            break
    return matched


async def _search_threads(
    db: AsyncSession,
    channel_ids: list[str],
    needle: str,
    limit: int,
    cursor: str | None,
) -> list[ChannelThread]:
    """Legacy search helper used by list_inbox_threads()."""
    keys = await _search_thread_keys(db, channel_ids, needle)
    if not keys:
        return []
    stmt = (
        select(ChannelThread)
        .where(
            tuple_(
                ChannelThread.channel_id, ChannelThread.contact_phone_hash
            ).in_(keys)
        )
        .order_by(ChannelThread.last_message_at.desc())
        .limit(limit)
    )
    if cursor:
        try:
            cursor_dt = datetime.fromisoformat(cursor)
            if cursor_dt.tzinfo is None:
                cursor_dt = cursor_dt.replace(tzinfo=timezone.utc)
            stmt = stmt.where(ChannelThread.last_message_at < cursor_dt)
        except (ValueError, TypeError):
            pass
    return list((await db.execute(stmt)).scalars().all())


async def list_inbox_threads(
    user: User,
    db: AsyncSession,
    search: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
    include_archived: bool = False,
) -> list[dict]:
    """Threads across every channel the user owns, newest activity first.

    Built in SQL rather than by loading messages and grouping in Python: a
    busy inbox can hold tens of thousands of rows, and the aggregate here
    (last message, count, unread) is exactly what the database is for.
    """
    channels, by_id = await _active_user_channels(user, db)
    if not channels:
        return []
    channel_ids = [c.id for c in channels]

    needle = search.strip().lower() if search and search.strip() else None
    if needle and len(needle) < INBOX_SEARCH_MIN_QUERY_CHARS:
        # A one-character query matches almost everything; show the normal
        # inbox instead of spending the bounded scan on it.
        needle = None

    # Fallback: if no thread rows exist yet (pre-backfill), use the old
    # GROUP BY approach so the inbox is never empty. EXISTS stops at the
    # first row; COUNT(*) would scan every thread a large tenant has on
    # every inbox load just to answer a yes/no question.
    has_threads = (await db.execute(
        select(ChannelThread.id)
        .where(ChannelThread.channel_id.in_(channel_ids))
        .limit(1)
    )).scalar_one_or_none() is not None

    if not has_threads:
        # --- Legacy fallback: GROUP BY (pre-backfill only) ---
        stmt = (
            select(
                ChannelMessage.contact_phone_hash,
                func.max(ChannelMessage.contact_phone).label("contact_phone"),
                ChannelMessage.channel_id,
                func.max(ChannelMessage.created_at).label("last_at"),
                func.count(ChannelMessage.id).label("total"),
            )
            .where(ChannelMessage.channel_id.in_(channel_ids))
            .group_by(ChannelMessage.contact_phone_hash, ChannelMessage.channel_id)
        )
        if cursor:
            try:
                cursor_dt = datetime.fromisoformat(cursor)
                if cursor_dt.tzinfo is None:
                    cursor_dt = cursor_dt.replace(tzinfo=timezone.utc)
                stmt = stmt.having(func.max(ChannelMessage.created_at) < cursor_dt)
            except (ValueError, TypeError):
                pass
        stmt = stmt.order_by(func.max(ChannelMessage.created_at).desc()).limit(limit)

        summaries = (await db.execute(stmt)).all()
        if not summaries:
            return []

        # Bounded on purpose: this path only runs before the channel_threads
        # backfill, but a missing backfill must not turn one dashboard load
        # into a full-history read. Newest messages win; older threads are
        # still reachable once the backfill runs.
        all_msgs = (
            await db.execute(
                select(ChannelMessage)
                .where(ChannelMessage.channel_id.in_(channel_ids))
                .order_by(ChannelMessage.created_at.desc())
                .limit(INBOX_FALLBACK_MESSAGE_LIMIT)
            )
        ).scalars().all()

        msgs_by_thread: dict[tuple, list] = {}
        for m in all_msgs:
            key = (m.channel_id, m.contact_phone_hash)
            msgs_by_thread.setdefault(key, []).append(m)

        if needle:
            filtered_summaries = []
            for phone_hash, phone, channel_id, last_at, total in summaries:
                msgs = msgs_by_thread.get((channel_id, phone_hash), [])
                if any(
                    m.deleted_at is None
                    and needle in (decrypt_message_content(m.content) or "").lower()
                    for m in msgs
                ):
                    filtered_summaries.append((phone_hash, phone, channel_id, last_at, total))
            summaries = filtered_summaries
            if not summaries:
                return []

        profile_keys = {
            (by_id[cid].platform, decrypt_contact_phone(phone))
            for phone_hash, phone, cid, _la, _t in summaries
            if phone is not None
        }
        profiles: dict = {}
        if profile_keys:
            rows = (
                await db.execute(
                    select(ContactProfile).where(
                        ContactProfile.tenant_id == tenant_id_of(user),
                        ContactProfile.platform.in_({p for p, _ in profile_keys}),
                        ContactProfile.contact_id.in_({c for _, c in profile_keys}),
                    )
                )
            ).scalars().all()
            profiles = {(r.platform, r.contact_id): r for r in rows}

        lead_pairs: set[tuple[str, str]] = set()
        for _phone_hash, phone, cid, _la, _t in summaries:
            if phone is None:
                continue
            decrypted = decrypt_contact_phone(phone)
            if decrypted:
                lead_pairs.add((cid, decrypted))
        lead_categories = await _thread_lead_categories(
            db, tenant_id_of(user), lead_pairs
        )

        out: list[dict] = []
        for phone_hash, phone, channel_id, last_at, total in summaries:
            msgs = msgs_by_thread.get((channel_id, phone_hash), [])
            if not msgs:
                continue

            last_row = msgs[0]

            last_outbound_at = None
            for m in msgs:
                if m.direction == "outbound":
                    last_outbound_at = m.created_at
                    break
            unread = 0
            if last_outbound_at:
                unread = sum(1 for m in msgs if m.direction == "inbound" and m.created_at > last_outbound_at)
            else:
                unread = total if phone is not None else 0

            name = last_row.contact_name
            profile = (
                profiles.get((by_id[channel_id].platform, decrypt_contact_phone(phone)))
                if phone is not None
                else None
            )
            if profile is not None and profile.name:
                name = profile.name
            decrypted_phone = decrypt_contact_phone(phone) if phone is not None else None
            decrypted_last = decrypt_message_content(last_row.content) if last_row.content else ""
            category = last_row.category or "normal"
            priority = last_row.priority or "normal"
            platform = by_id[channel_id].platform
            last_inbound_at = next(
                (m.created_at for m in msgs if m.direction == "inbound"), None
            )
            out.append(
                {
                    "key": thread_key(decrypted_phone),
                    "contact_phone": decrypted_phone,
                    "display_name": name or decrypted_phone,
                    "username": profile.username if profile else None,
                    "avatar_url": profile.avatar_url if profile else None,
                    "channel_id": channel_id,
                    "channel_name": by_id[channel_id].display_name,
                    "platform": platform,
                    "last_message": (decrypted_last or "")[:280],
                    "last_message_at": last_at.isoformat() if last_at else None,
                    "last_inbound_at": (
                        last_inbound_at.isoformat() if last_inbound_at else None
                    ),
                    "last_direction": last_row.direction,
                    "message_count": total,
                    "unread": int(unread or 0),
                    "is_unknown": phone is None,
                    "category": category,
                    "priority": priority,
                    "lead_category": (
                        lead_categories.get((channel_id, decrypted_phone))
                        if decrypted_phone is not None
                        else None
                    ),
                    "important": is_important(priority, category),
                    "can_reply": platform != "google_reviews" and phone is not None,
                    # No thread row exists on this path, so nothing has ever
                    # switched the conversation: the AI owns it.
                    "mode": "ai",
                    "mode_changed_at": None,
                    "mode_changed_by": None,
                }
            )
        return out

    # --- Search path: bounded recent-message scan + thread table lookup ---
    if needle:
        threads = await _search_threads(db, channel_ids, needle, limit, cursor)
        if not threads:
            return []
        profiles = await _thread_profiles(db, tenant_id_of(user), threads, by_id)
        profiles.update(await _google_thread_profiles(db, threads, by_id))
        lead_categories = await _thread_lead_categories(
            db, tenant_id_of(user), _thread_lead_pairs(threads)
        )
        assignee_names = await _thread_assignee_names(db, threads)
        last_inbound = await _thread_last_inbound_map(db, threads)
        return _thread_payloads(
            threads, by_id, profiles, lead_categories, assignee_names,
            last_inbound,
        )

    # --- Fast path: read from denormalized thread table (1 query) ---
    t_stmt = (
        select(ChannelThread)
        .where(ChannelThread.channel_id.in_(channel_ids))
        .order_by(ChannelThread.pinned_at.desc().nullslast(), ChannelThread.last_message_at.desc())
    )
    if not include_archived:
        t_stmt = t_stmt.where(ChannelThread.archived_at.is_(None))
    if cursor:
        try:
            cursor_dt = datetime.fromisoformat(cursor)
            if cursor_dt.tzinfo is None:
                cursor_dt = cursor_dt.replace(tzinfo=timezone.utc)
            t_stmt = t_stmt.where(ChannelThread.last_message_at < cursor_dt)
        except (ValueError, TypeError):
            pass
    t_stmt = t_stmt.limit(limit)

    threads = (await db.execute(t_stmt)).scalars().all()
    if not threads:
        return []

    profiles = await _thread_profiles(db, tenant_id_of(user), threads, by_id)
    profiles.update(await _google_thread_profiles(db, threads, by_id))
    lead_categories = await _thread_lead_categories(
        db, tenant_id_of(user), _thread_lead_pairs(threads)
    )
    assignee_names = await _thread_assignee_names(db, threads)
    last_inbound = await _thread_last_inbound_map(db, threads)
    return _thread_payloads(
        threads, by_id, profiles, lead_categories, assignee_names,
        last_inbound,
    )


THREAD_PAGE_SORTS = frozenset({"pinned", "recent", "important", "messages"})


def _thread_row_matches(
    row: dict,
    category: str | None,
    priority: str | None,
    important: bool | None,
    lead_category: str | None = None,
) -> bool:
    if category and (row.get("category") or "normal").strip().lower() != category.strip().lower():
        return False
    if priority and (row.get("priority") or "normal").strip().lower() != priority.strip().lower():
        return False
    if important is not None and bool(row.get("important")) is not important:
        return False
    if lead_category and (row.get("lead_category") or "").strip().lower() != lead_category.strip().lower():
        return False
    return True


_LEAD_FILTER_CHUNK = 500


async def _lead_category_thread_pairs(
    db, tenant_id: str, lead_category: str
) -> set[tuple[str, str]]:
    """(channel_id, contact_phone_hash) pairs for leads in one category.

    Lead.contact_id holds the plaintext contact while ChannelThread stores
    only its hash. Hashing the matched leads here lets the thread query stay
    in SQL with bounded IN clauses instead of paging unrelated threads.
    """
    rows = (
        await db.execute(
            select(Lead.channel_id, Lead.contact_id).where(
                Lead.tenant_id == tenant_id,
                Lead.merged_into_id.is_(None),
                func.lower(func.coalesce(Lead.category, ""))
                == lead_category.strip().lower(),
            )
        )
    ).all()
    return {
        (channel_id, hash_contact_phone(contact_id))
        for channel_id, contact_id in rows
        if contact_id
    }


def _iso_ts(value: object) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0


async def list_inbox_threads_page(
    user: User,
    db: AsyncSession,
    *,
    search: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
    include_archived: bool = False,
    category: str | None = None,
    priority: str | None = None,
    important: bool | None = None,
    lead_category: str | None = None,
    platform: str | None = None,
    visible_channel_ids: set[str] | None = None,
    sort: str = "pinned",
) -> tuple[list[dict], int, str | None]:
    """One filtered, RBAC-scoped, keyset-paginated page of inbox threads.

    Filters, channel visibility and ordering are applied in SQL before LIMIT;
    the old route applied them in Python after a fixed fetch, so pages were
    short and every thread beyond the page was unreachable.

    Returns ``(threads, total, next_cursor)``. ``total`` counts the filtered
    result set, not the page. Cursors are opaque and encode the sort key.
    """
    if sort not in THREAD_PAGE_SORTS:
        raise ValueError("invalid thread sort")
    limit = max(1, limit)
    decoded_cursor = _decode_thread_cursor(cursor, sort) if cursor else None

    channels, by_id = await _active_user_channels(
        user,
        db,
        visible_channel_ids=visible_channel_ids,
        platform=platform,
    )
    if not channels:
        return [], 0, None
    channel_ids = [c.id for c in channels]

    needle = search.strip().lower() if search and search.strip() else None
    if needle and len(needle) < INBOX_SEARCH_MIN_QUERY_CHARS:
        needle = None

    # Legacy pre-backfill path: the thread table is empty. Keep the old
    # message-grouped implementation, but apply the same filters and RBAC
    # before slicing so it cannot return a short/wrong page either.
    has_threads = (
        await db.execute(
            select(ChannelThread.id)
            .where(ChannelThread.channel_id.in_(channel_ids))
            .limit(1)
        )
    ).scalar_one_or_none() is not None
    if not has_threads:
        rows = await list_inbox_threads(
            user,
            db,
            search=search,
            limit=10000,
            include_archived=include_archived,
        )
        allowed = set(channel_ids)
        rows = [r for r in rows if r.get("channel_id") in allowed]
        rows = [
            r
            for r in rows
            if _thread_row_matches(r, category, priority, important, lead_category)
        ]
        if sort == "important":
            rows.sort(
                key=lambda r: (
                    0 if r.get("important") else 1,
                    -_iso_ts(r.get("last_message_at")),
                )
            )
        elif sort == "messages":
            rows.sort(
                key=lambda r: (
                    -int(r.get("message_count") or 0),
                    -_iso_ts(r.get("last_message_at")),
                )
            )
        elif sort == "recent":
            rows.sort(key=lambda r: -_iso_ts(r.get("last_message_at")))
        total = len(rows)
        return rows[:limit], total, None

    filters = [ChannelThread.channel_id.in_(channel_ids)]
    if not include_archived:
        filters.append(ChannelThread.archived_at.is_(None))
    if category:
        filters.append(
            func.lower(func.coalesce(ChannelThread.category, "normal"))
            == category.strip().lower()
        )
    if priority:
        filters.append(
            func.lower(func.coalesce(ChannelThread.priority, "normal"))
            == priority.strip().lower()
        )
    if important is not None:
        importance = _thread_importance_expr()
        filters.append(importance if important else ~importance)
    if lead_category and lead_category.strip():
        pairs = sorted(
            await _lead_category_thread_pairs(
                db, tenant_id_of(user), lead_category
            )
        )
        if not pairs:
            return [], 0, None
        # Bounded IN clauses keep the query plan stable for large lead sets.
        filters.append(
            or_(
                *[
                    tuple_(ChannelThread.channel_id, ChannelThread.contact_phone_hash).in_(
                        pairs[i : i + _LEAD_FILTER_CHUNK]
                    )
                    for i in range(0, len(pairs), _LEAD_FILTER_CHUNK)
                ]
            )
        )
    if needle:
        keys = await _search_thread_keys(db, channel_ids, needle)
        if not keys:
            return [], 0, None
        filters.append(
            tuple_(
                ChannelThread.channel_id, ChannelThread.contact_phone_hash
            ).in_(keys)
        )

    total = int(
        (
            await db.execute(
                select(func.count()).select_from(ChannelThread).where(*filters)
            )
        ).scalar_one()
        or 0
    )
    if total == 0:
        return [], 0, None

    sort_at_expr = func.coalesce(
        ChannelThread.last_message_at, ChannelThread.created_at
    )
    rank_expr = _thread_rank_expr(sort)
    stmt_filters = list(filters)
    if decoded_cursor:
        primary, cursor_at, thread_id = decoded_cursor
        stmt_filters.append(
            _thread_cursor_filter(
                sort,
                primary,
                cursor_at,
                thread_id,
                rank_expr=rank_expr,
                sort_at_expr=sort_at_expr,
            )
        )

    stmt = select(ChannelThread).where(*stmt_filters)
    if rank_expr is not None:
        stmt = stmt.order_by(
            rank_expr.asc(), sort_at_expr.desc(), ChannelThread.id.desc()
        )
    elif sort == "messages":
        stmt = stmt.order_by(
            ChannelThread.total_count.desc(),
            sort_at_expr.desc(),
            ChannelThread.id.desc(),
        )
    else:
        stmt = stmt.order_by(sort_at_expr.desc(), ChannelThread.id.desc())
    threads = list(
        (await db.execute(stmt.limit(limit + 1))).scalars().all()
    )
    has_more = len(threads) > limit
    threads = threads[:limit]
    if not threads:
        return [], total, None

    profiles = await _thread_profiles(db, tenant_id_of(user), threads, by_id)
    profiles.update(await _google_thread_profiles(db, threads, by_id))
    lead_categories = await _thread_lead_categories(
        db, tenant_id_of(user), _thread_lead_pairs(threads)
    )
    assignee_names = await _thread_assignee_names(db, threads)
    last_inbound = await _thread_last_inbound_map(db, threads)
    payloads = _thread_payloads(
        threads, by_id, profiles, lead_categories, assignee_names,
        last_inbound,
    )
    next_cursor = (
        _encode_thread_cursor(
            sort,
            _thread_rank_value(threads[-1], sort),
            _thread_sort_at(threads[-1]),
            threads[-1].id,
        )
        if has_more
        else None
    )
    return payloads, total, next_cursor


async def list_thread_messages(
    user: User,
    db: AsyncSession,
    channel_id: str,
    contact_phone: str | None,
    limit: int = 200,
    before: str | None = None,
) -> list[ChannelMessage]:
    """One page of a thread, oldest first for display.

    ``before`` is the id of the oldest message the client already has. The
    query walks strictly older than that message's ``(created_at, id)`` pair,
    so messages with identical timestamps cannot be skipped or repeated.
    """
    channel = await get_channel(channel_id, user, db)
    if not channel:
        return []
    contact_hash = (
        hash_contact_phone(contact_phone) if contact_phone is not None else None
    )
    conditions = [
        ChannelMessage.channel_id == channel_id,
        ChannelMessage.contact_phone_hash.is_(None)
        if contact_hash is None
        else ChannelMessage.contact_phone_hash == contact_hash,
    ]
    if before:
        cursor = await db.get(ChannelMessage, before)
        if (
            cursor is None
            or cursor.channel_id != channel_id
            or cursor.contact_phone_hash != contact_hash
        ):
            raise ValueError("invalid message cursor")
        conditions.append(
            tuple_(ChannelMessage.created_at, ChannelMessage.id)
            < tuple_(cursor.created_at, cursor.id)
        )
    result = await db.execute(
        select(ChannelMessage)
        .where(*conditions)
        .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
        .limit(limit)
    )
    rows = list(result.scalars().all())
    rows = await _attach_missing_review_replies(db, channel, rows)
    return list(reversed(rows))


async def _attach_missing_review_replies(
    db: AsyncSession, channel: Channel, rows: list[ChannelMessage]
) -> list[ChannelMessage]:
    """Show existing Google replies even when no mirror row was written.

    Replies posted before the inbox mirroring landed (or on a database where
    the backfill never ran) exist only in ``review_replies``. Synthesizing the
    outbound bubble here — never writing on a read path — makes the thread
    complete on every environment without a data migration.
    """
    if channel.platform != "google_reviews":
        return rows
    review_ids = [
        m.platform_message_id
        for m in rows
        if m.direction == "inbound"
        and m.content_type == "review"
        and m.platform_message_id
    ]
    if not review_ids:
        return rows

    from .models import ReviewReply

    replies = (
        await db.execute(
            select(ReviewReply).where(
                ReviewReply.channel_id == channel.id,
                ReviewReply.review_id.in_(review_ids),
                ReviewReply.status == "posted",
                ReviewReply.reply_text.isnot(None),
            )
        )
    ).scalars().all()
    if not replies:
        return rows

    mirrored = {m.platform_message_id for m in rows}
    inbound_by_review = {
        m.platform_message_id: m
        for m in rows
        if m.direction == "inbound" and m.content_type == "review"
    }
    extra: list[ChannelMessage] = []
    for reply in replies:
        platform_id = f"google-reply:{reply.id}"[:200]
        if platform_id in mirrored:
            continue
        parent = inbound_by_review.get(reply.review_id)
        if parent is None:
            continue
        extra.append(
            ChannelMessage(
                id=platform_id,
                channel_id=channel.id,
                platform_message_id=platform_id,
                direction="outbound",
                content=encrypt_message_content(reply.reply_text),
                content_type="review_reply",
                status="read",
                contact_phone=parent.contact_phone,
                contact_phone_hash=parent.contact_phone_hash,
                contact_name=parent.contact_name,
                created_at=reply.created_at,
            )
        )
    if not extra:
        return rows
    return sorted([*rows, *extra], key=lambda m: (m.created_at, m.id))

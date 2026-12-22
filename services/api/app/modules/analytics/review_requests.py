"""Review-request delivery + click tracking + per-request attribution.

The ask loop has three stages the Growth funnel needs to be honest about:

1. Record  - a request row exists with a unique click token.
2. Deliver - email goes through Resend; WhatsApp goes through the tenant's
             connected Cloud API number and consumes the plan's monthly
             message allowance. A provider failure is stored on the row
             (status "failed", error text), never hidden.
3. Click   - the public redirect marks clicked_at and forwards to the listing's
             Google review composer.

Attribution is deliberately conservative: a review is credited to a request
only when that request was clicked within the attribution window before the
review's timestamp. Multiple reviews can never be credited to the same click
because the matcher walks clicks and reviews in time order.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..channels.meta.credentials import decrypt_connection_token
from ..channels.meta.models import MetaAsset
from ..channels.meta.service import get_adapter
from ..channels.models import Channel
from ..channels.service import hash_contact_phone, parse_channel_metadata
from ..email.service import send_email
from .models import ReviewRequest

logger = logging.getLogger(__name__)

ATTRIBUTION_WINDOW_DAYS = 7
_CONTACT_NAME_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_CONTACT_NAME_SPACE_RE = re.compile(r"\s+")


def clean_contact_name(value: str | None) -> str | None:
    """Normalise a customer name for attribution without trusting its shape.

    Names are displayed in the tenant dashboard and stored on the request
    row; they are bounded and stripped of control characters but never used
    for auth or routing.
    """
    if not isinstance(value, str):
        return None
    cleaned = _CONTACT_NAME_CONTROL_RE.sub(" ", value).strip()
    cleaned = _CONTACT_NAME_SPACE_RE.sub(" ", cleaned)
    if not cleaned:
        return None
    return cleaned[:120].strip() or None


async def resolve_contact_name(
    db: AsyncSession,
    user_id: str,
    contact: str | None,
    provided_name: str | None = None,
) -> str | None:
    """Best-effort name lookup when a caller only knows the contact handle.

    Priority: explicit name from the send call -> Foodics customer (matched by
    phone hash) -> the most recent inbox thread with a stored display name.
    Failures are logged and ignored: a missing name must never block a send.
    """
    explicit = clean_contact_name(provided_name)
    if explicit:
        return explicit
    raw_contact = str(contact or "").strip()
    digits = "".join(ch for ch in raw_contact if ch.isdigit())
    if len(digits) < 6:
        return None
    phone_hash = hash_contact_phone(digits)
    try:
        from ..channels.models import ChannelThread
        from ..integrations.foodics.models import PosConnection, PosCustomer

        connection = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == user_id,
                    PosConnection.provider == "foodics",
                    PosConnection.status == "active",
                )
            )
        ).scalar_one_or_none()
        if connection is not None:
            pos_name = (
                await db.execute(
                    select(PosCustomer.name)
                    .where(
                        PosCustomer.connection_id == connection.id,
                        PosCustomer.phone_hash == phone_hash,
                        PosCustomer.name.is_not(None),
                    )
                    .order_by(PosCustomer.updated_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            cleaned = clean_contact_name(pos_name)
            if cleaned:
                return cleaned
        thread_name = (
            await db.execute(
                select(ChannelThread.contact_name)
                .join(Channel, Channel.id == ChannelThread.channel_id)
                .where(
                    Channel.user_id == user_id,
                    ChannelThread.contact_phone_hash == phone_hash,
                    ChannelThread.contact_name.is_not(None),
                )
                .order_by(ChannelThread.last_message_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return clean_contact_name(thread_name)
    except Exception as exc:  # noqa: BLE001 - optional attribution lookup
        logger.warning(
            "Review contact-name lookup skipped tenant=%s contact_suffix=%s: %s",
            user_id,
            digits[-4:],
            exc,
        )
        return None


def _review_url_from_place(place_id: str | None, maps_url: str | None) -> str | None:
    if place_id:
        return f"https://search.google.com/local/writereview?placeid={place_id}"
    return maps_url or None


async def resolve_review_channel(
    db: AsyncSession, user_id: str, channel_id: str | None
) -> Channel | None:
    """The active Google channel a review ask belongs to.

    A selected channel wins only if it belongs to the tenant and is an active
    Google location; otherwise the tenant's first active Google location is
    used. Shared by review URL resolution and the public landing-page resolver.
    """
    channel = await db.get(Channel, channel_id) if channel_id else None
    if channel is not None and (
        channel.user_id != user_id
        or channel.platform != "google_reviews"
        or channel.status != "active"
    ):
        channel = None
    if channel is None:
        channel = (
            await db.execute(
                select(Channel)
                .where(
                    Channel.user_id == user_id,
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
                .order_by(Channel.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()
    return channel


def review_url_for_channel(channel: Channel | None) -> str | None:
    """Google review composer URL for one Google channel, from metadata."""
    if channel is None:
        return None
    meta = parse_channel_metadata(channel.metadata_json)
    return _review_url_from_place(meta.get("place_id"), meta.get("maps_url"))


async def resolve_review_url(db: AsyncSession, user_id: str, channel_id: str | None) -> str | None:
    """The listing's Google review composer URL, from the native channel.

    The Place ID / Maps URL is stored in the Google channel metadata; when no
    channel is selected, the tenant's first active Google location is used.
    """
    channel = await resolve_review_channel(db, user_id, channel_id)
    return review_url_for_channel(channel)


def tracked_link(token: str | None) -> str | None:
    """Public Sayvors-hosted review page URL for a review-request token.

    The page collects the star rating and private feedback, then hands 3-5
    star visitors to the listing's Google review composer. Existing legacy
    API ``/click`` URLs keep working and redirect here.
    """
    if not token:
        return None
    base = settings.FRONTEND_URL.rstrip("/")
    return f"{base}/review/{quote(token, safe='')}"


# Public links shareable from MCP/QR/chat are deterministic per Google channel
# so a read-only MCP tool can hand one out without writing a row. New links use
# a human-readable location slug plus a short reversible channel code; opening
# one creates a fresh single-visitor request row so two friends using the same
# shared URL never overwrite each other's response. The old HMAC ``rs.`` format
# remains accepted for links that were already shared.
REVIEW_SHARE_LEGACY_PREFIX = "rs."
REVIEW_SHARE_TOKEN_PREFIX = REVIEW_SHARE_LEGACY_PREFIX
REVIEW_SHARE_SLUG_SEPARATOR = "~"
REVIEW_SHARE_TOKEN_MAX_LENGTH = 64
_SHARE_SLUG_MAX_CHARS = 36
_SHARE_SIGNATURE_CHARS = 22  # 16 HMAC bytes, base64url without "=" padding
_SHARE_CHANNEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,36}$")
_SHARE_SIGNATURE_RE = re.compile(
    r"^[A-Za-z0-9_-]{%d}$" % _SHARE_SIGNATURE_CHARS
)
_SHARE_SLUG_STRIP_RE = re.compile(r"[^\w]+", re.UNICODE)
_SHARE_SLUG_DASH_RE = re.compile(r"-{2,}")


def _review_share_key() -> bytes:
    """Stable key for legacy HMAC-signed review-share tokens.

    CHANNEL_ENCRYPTION_KEY is mandatory outside local/test deployments and is
    already the key used for stored channel secrets; JWT_SECRET is the local
    fallback so tests and dev environments work without a second secret.
    """
    secret = settings.CHANNEL_ENCRYPTION_KEY or settings.JWT_SECRET or ""
    return hashlib.sha256(secret.encode("utf-8")).digest()


def _review_share_signature(channel_id: str, user_id: str) -> str:
    message = f"sayvors:review-share:{user_id}:{channel_id}".encode("utf-8")
    digest = hmac.new(_review_share_key(), message, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _legacy_review_share_token(
    channel_id: str | None, user_id: str | None
) -> str | None:
    cid = str(channel_id or "").strip()
    uid = str(user_id or "").strip()
    if not cid or not uid or not _SHARE_CHANNEL_ID_RE.fullmatch(cid):
        return None
    token = (
        f"{REVIEW_SHARE_LEGACY_PREFIX}{cid}."
        f"{_review_share_signature(cid, uid)}"
    )
    if len(token) > REVIEW_SHARE_TOKEN_MAX_LENGTH:
        return None
    return token


def _review_share_slug(name: str | None) -> str:
    raw = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    raw = _SHARE_SLUG_STRIP_RE.sub("-", raw).replace("_", "-")
    raw = _SHARE_SLUG_DASH_RE.sub("-", raw).strip("-")
    if not raw:
        raw = "location"
    return raw[:_SHARE_SLUG_MAX_CHARS].strip("-") or "location"


def _encode_share_channel_id(channel_id: str) -> str:
    """Encode a channel id into a short URL-safe code.

    Real channels carry a 36-char UUID -> 16 bytes -> 22 base64url chars. The
    prefix distinguishes UUIDs from arbitrary ids used in local/test fixtures.
    """
    cid = str(channel_id or "").strip()
    try:
        raw = uuid.UUID(cid).bytes
        tag = "u"
    except (ValueError, AttributeError, TypeError):
        raw = cid.encode("utf-8")
        tag = "s"
    code = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{tag}{code}"


def _decode_share_channel_id(code: str) -> str | None:
    if not isinstance(code, str) or len(code) < 2 or code[0] not in ("u", "s"):
        return None
    body = code[1:]
    try:
        padded = body + "=" * (-len(body) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:  # noqa: BLE001 - malformed public path token
        return None
    # Reject non-canonical encodings so changing the trailing padding bits
    # cannot produce an alternate token that still resolves to the channel.
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != body:
        return None
    if code[0] == "u":
        if len(raw) != 16:
            return None
        return str(uuid.UUID(bytes=raw))
    try:
        cid = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not cid or len(cid) > 36:
        return None
    return cid


def review_share_token(
    channel_id: str | None,
    user_id: str | None = None,
    name: str | None = None,
) -> str | None:
    """Readable public share token: ``<location-name>~<short-code>``.

    The location name is cosmetic; the code identifies the unguessable
    channel UUID so resolving needs one primary-key lookup and no DB write or
    migration. ``user_id`` is accepted for compatibility with older callers.
    """
    cid = str(channel_id or "").strip()
    if not cid or len(cid) > 36:
        return None
    code = _encode_share_channel_id(cid)
    max_slug = min(
        _SHARE_SLUG_MAX_CHARS,
        REVIEW_SHARE_TOKEN_MAX_LENGTH
        - len(code)
        - len(REVIEW_SHARE_SLUG_SEPARATOR),
    )
    if max_slug < 1:
        return None
    slug = _review_share_slug(name)
    if len(slug) > max_slug:
        slug = slug[:max_slug].rstrip("-") or "location"
    token = f"{slug}{REVIEW_SHARE_SLUG_SEPARATOR}{code}"
    if len(token) > REVIEW_SHARE_TOKEN_MAX_LENGTH:
        return None
    return token


def review_share_channel_id(token: str | None) -> str | None:
    """Extract the channel id from a new or legacy share token."""
    if not isinstance(token, str) or len(token) > REVIEW_SHARE_TOKEN_MAX_LENGTH:
        return None
    if token.startswith(REVIEW_SHARE_LEGACY_PREFIX):
        cid, sep, sig = token[len(REVIEW_SHARE_LEGACY_PREFIX):].rpartition(".")
        if not sep or not _SHARE_CHANNEL_ID_RE.fullmatch(cid):
            return None
        if not _SHARE_SIGNATURE_RE.fullmatch(sig):
            return None
        return cid
    if REVIEW_SHARE_SLUG_SEPARATOR not in token:
        return None
    slug, _, code = token.rpartition(REVIEW_SHARE_SLUG_SEPARATOR)
    if not slug or len(slug) > 256:
        return None
    return _decode_share_channel_id(code)


def verify_review_share_token(
    token: str | None, channel_id: str, user_id: str
) -> bool:
    """Whether ``token`` belongs to this channel (legacy HMAC or new code)."""
    if isinstance(token, str) and token.startswith(REVIEW_SHARE_LEGACY_PREFIX):
        expected = _legacy_review_share_token(channel_id, user_id)
        return bool(expected) and hmac.compare_digest(token, expected)
    return bool(token) and review_share_channel_id(token) == channel_id


def review_share_link(
    channel_id: str | None,
    user_id: str | None = None,
    name: str | None = None,
) -> str | None:
    """Public Sayvors-hosted review page URL for sharing with anyone."""
    return tracked_link(review_share_token(channel_id, user_id, name))


def review_share_link_for_channel(channel: Channel | None) -> str | None:
    """Readable public review URL for a resolved Google channel row."""
    if channel is None:
        return None
    name = getattr(channel, "display_name", None) or getattr(
        channel, "listing_key", None
    )
    return review_share_link(channel.id, channel.user_id, name)


async def create_share_session(
    db: AsyncSession, channel: Channel
) -> ReviewRequest:
    """Create a single-visitor request row when a public share link opens.

    Shared links intentionally map one stable URL to one location, but each
    visitor needs their own token so ``review_responses`` stays one row per
    person instead of overwriting previous ratings/feedback.
    """
    row = ReviewRequest(
        user_id=channel.user_id,
        channel_id=channel.id,
        contact=None,
        contact_name=None,
        channel="link",
        trigger="share",
        status="sent",
        token=secrets.token_urlsafe(24),
        review_url=review_url_for_channel(channel),
        sent_via="link",
        sent_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    return row


def _message(name: str | None, link: str | None) -> str:
    greeting = f"Hi {name}!" if name else "Hi!"
    if link:
        return (
            f"{greeting} Thanks for visiting. Would you mind leaving us a quick review? "
            f"It really helps: {link}"
        )
    return f"{greeting} Thanks for visiting. Would you mind leaving us a quick review? It really helps."


def render_template(body: str | None, name: str | None, link: str | None) -> str | None:
    """Replace {name} / {link} in a saved template. Missing values are safe."""
    if not body:
        return None
    return body.replace("{name}", name or "there").replace("{link}", link or "")


async def send_whatsapp_text(
    db: AsyncSession, user_id: str, to: str, text: str,
    *, idempotency_key: str | None = None,
) -> str:
    """Send through the tenant's connected WhatsApp Cloud API number.

    Raises when no number is connected or Meta rejects the send. The caller
    stores the failure on the request row; it is never silent. A message
    outside the 24-hour customer window will be rejected by Meta unless an
    approved template is used - that limitation is surfaced as the error.
    """
    asset = (
        await db.execute(
            select(MetaAsset)
            .where(
                MetaAsset.tenant_id == user_id,
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.status == "connected",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if asset is None:
        raise RuntimeError("No connected WhatsApp number.")
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise RuntimeError("WhatsApp credentials are not available.")
    adapter = get_adapter("whatsapp")
    if idempotency_key:
        from ..channels.meta.quota import whatsapp_send_key

        with whatsapp_send_key(f"review-request:{idempotency_key}"):
            return await adapter.send_text_message(asset.external_asset_id, token, to, text)
    return await adapter.send_text_message(asset.external_asset_id, token, to, text)


async def deliver_request(db: AsyncSession, row: ReviewRequest) -> ReviewRequest:
    """Send one request through its channel and persist the real outcome."""
    if row.status in ("sent", "delivered", "clicked", "reviewed"):
        return row

    tracked = tracked_link(row.token)
    message = render_template(row.body, row.contact_name, tracked) or _message(row.contact_name, tracked)
    subject = row.subject or "Would you leave us a quick review?"

    if row.channel == "whatsapp":
        try:
            if not row.contact:
                raise RuntimeError("Missing WhatsApp number.")
            await send_whatsapp_text(
                db, row.user_id, row.contact, message,
                idempotency_key=row.id,
            )
            row.status = "sent"
            row.sent_via = "whatsapp"
            row.error = None
        except Exception as e:
            row.status = "failed"
            row.sent_via = "whatsapp"
            row.error = str(e)[:300]
            logger.warning("WhatsApp review request failed for %s: %s", row.user_id, e)
    elif row.channel == "email":
        try:
            if not row.contact:
                raise RuntimeError("Missing email address.")
            from ...config import settings as _settings
            from ..email import outbox as email_outbox
            from ..email import templates as email_templates
            from ..email.service import SUPPORT_EMAIL

            base = (_settings.FRONTEND_URL or "https://sayvors.com").rstrip("/")
            html = email_templates.review_request_email(
                message=message,
                cta_url=tracked,
                frontend_url=base,
                support_email=SUPPORT_EMAIL,
                help_url=f"{base}/dashboard",
                privacy_url=f"{base}/privacy",
                email=row.contact,
            )
            await send_email(
                to=row.contact,
                subject=subject,
                html=html,
                text=message,
                kind="review_request",
                tenant_id=row.user_id,
                idempotency_key=f"review-request:{row.id}",
                headers=email_outbox.marketing_headers(row.contact),
            )
            row.status = "sent"
            row.sent_via = "email"
            row.error = None
        except Exception as e:
            row.status = "failed"
            row.sent_via = "email"
            row.error = str(e)[:300]
            logger.warning("Email review request failed for %s: %s", row.user_id, e)
    else:
        row.status = "sent"
        row.sent_via = "in_person" if row.channel == "in_person" else None

    await db.commit()
    await db.refresh(row)
    return row


async def create_and_deliver(
    db: AsyncSession,
    user_id: str,
    *,
    channel_id: str | None,
    contact: str | None,
    contact_name: str | None,
    channel: str,
    trigger: str,
    deliver: bool,
    subject: str | None = None,
    body: str | None = None,
    campaign_id: str | None = None,
) -> ReviewRequest:
    """Create the request, optionally deliver it, and commit once.

    Send-path gating (FACT-9): new sends must belong to an active campaign.
    """
    from .campaigns import get_active_campaign

    campaign = await get_active_campaign(db, user_id, campaign_id=campaign_id)
    token = secrets.token_urlsafe(24)
    review_channel = await resolve_review_channel(db, user_id, channel_id)
    review_url = review_url_for_channel(review_channel)
    resolved_name = await resolve_contact_name(
        db, user_id, contact, contact_name
    )
    row = ReviewRequest(
        user_id=user_id,
        channel_id=review_channel.id if review_channel is not None else None,
        campaign_id=campaign.id,
        contact=(contact or "")[:255] or None,
        contact_name=resolved_name,
        channel=channel,
        trigger=trigger,
        status="queued",
        token=token,
        review_url=review_url,
        subject=(subject or "")[:200] or None,
        body=(body or "")[:8000] or None,
        sent_at=datetime.now(timezone.utc),
    )
    db.add(row)
    if deliver:
        await db.flush()
        return await deliver_request(db, row)
    row.status = "sent"
    row.sent_via = "in_person" if channel == "in_person" else None
    await db.commit()
    await db.refresh(row)
    return row


async def email_requests_in_window(
    db: AsyncSession, tenant_id: str, *, hours: int = 24
) -> int:
    """Review-request emails this tenant queued in the rolling window.

    Counting at enqueue time (not delivery) is deliberate: the cap bounds how
    much a tenant can hand to Resend, including rows scheduled days ahead.
    """
    from sqlalchemy import func

    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    result = await db.execute(
        select(func.count())
        .select_from(ReviewRequest)
        .where(
            ReviewRequest.user_id == tenant_id,
            ReviewRequest.channel == "email",
            ReviewRequest.created_at >= since,
        )
    )
    return int(result.scalar() or 0)


async def create_queued(
    db: AsyncSession,
    user_id: str,
    *,
    channel_id: str | None,
    contact: str | None,
    contact_name: str | None,
    channel: str,
    trigger: str,
    subject: str | None,
    body: str | None,
    campaign_id: str | None = None,
) -> ReviewRequest:
    """Create a queued row for the scheduled job, without sending.

    Send-path gating (FACT-9): new queued sends must belong to an active campaign.
    """
    from .campaigns import get_active_campaign

    campaign = await get_active_campaign(db, user_id, campaign_id=campaign_id)
    token = secrets.token_urlsafe(24)
    review_channel = await resolve_review_channel(db, user_id, channel_id)
    review_url = review_url_for_channel(review_channel)
    resolved_name = await resolve_contact_name(
        db, user_id, contact, contact_name
    )
    row = ReviewRequest(
        user_id=user_id,
        channel_id=review_channel.id if review_channel is not None else None,
        campaign_id=campaign.id,
        contact=(contact or "")[:255] or None,
        contact_name=resolved_name,
        channel=channel,
        trigger=trigger,
        status="queued",
        token=token,
        review_url=review_url,
        subject=(subject or "")[:200] or None,
        body=(body or "")[:8000] or None,
        sent_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    return row


ASSISTANT_ASK_DEDUPE_DAYS = 7


async def prepare_assistant_ask(db: AsyncSession, user_id: str) -> tuple[str, str]:
    """The review-ask prompt block for a chat assistant, plus its token.

    Returns ("", "") when the tenant has no connected Google listing (nothing
    to link to — the assistant must not invent one). The token is generated
    here but NO row is written yet: the row exists only once the assistant's
    reply actually carried the link and was sent (see record_assistant_ask),
    so an ask that never reached a customer never pollutes the funnel.
    """
    review_url = await resolve_review_url(db, user_id, None)
    if not review_url:
        return "", ""
    token = secrets.token_urlsafe(24)
    tracked = tracked_link(token)
    block = (
        "REVIEW LINK POLICY:\n"
        f"- This business's only real review link: {tracked}\n"
        "- Share it EXACTLY as written when the customer asks how to leave a "
        "review or give feedback, or right after you resolved something and "
        "they sound satisfied (a thank-you is the natural moment). One short "
        "warm line, in the customer's language.\n"
        "- Never invent, shorten, or alter the link. Ask at most once per "
        "conversation."
    )
    return block, token


async def record_assistant_ask(
    db: AsyncSession,
    user_id: str,
    *,
    token: str,
    contact: str | None,
    contact_name: str | None,
) -> ReviewRequest | None:
    """Record the review ask whose tracked link the assistant just sent.

    The row uses the SAME token the customer received, so their click and
    any resulting review attribute honestly — to the active campaign when
    one is running. Deduplicated per contact for
    ``ASSISTANT_ASK_DEDUPE_DAYS`` so one chatty customer cannot inflate the
    funnel (they may still receive the link again; repeat clicks just do
    not create rows). Returns the row, or None when a recent ask exists.
    """
    now = datetime.now(timezone.utc)
    contact_value = (contact or "")[:255] or None
    dedupe_since = now - timedelta(days=ASSISTANT_ASK_DEDUPE_DAYS)
    contact_condition = (
        ReviewRequest.contact == contact_value
        if contact_value
        else ReviewRequest.contact.is_(None)
    )
    recent = (
        await db.execute(
            select(ReviewRequest.id)
            .where(
                ReviewRequest.user_id == user_id,
                ReviewRequest.trigger == "assistant",
                contact_condition,
                ReviewRequest.created_at >= dedupe_since,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if recent:
        return None

    from .campaigns import campaign_status
    from .models import ReviewCampaign

    candidates = (
        await db.execute(
            select(ReviewCampaign)
            .where(
                ReviewCampaign.tenant_id == user_id,
                ReviewCampaign.status != "cancelled",
            )
            .order_by(ReviewCampaign.created_at.desc())
            .limit(10)
        )
    ).scalars().all()
    # campaign_status coerces datetime/date mixes, so the comparison lives in
    # Python instead of SQL where a mixed column type would raise.
    active = next(
        (
            c for c in candidates
            if campaign_status(c, today=now.date()) == "active"
        ),
        None,
    )
    review_channel = await resolve_review_channel(db, user_id, None)
    resolved_name = await resolve_contact_name(
        db, user_id, contact, contact_name
    )
    row = ReviewRequest(
        user_id=user_id,
        channel_id=review_channel.id if review_channel is not None else None,
        contact=contact_value,
        contact_name=resolved_name,
        channel="whatsapp",
        trigger="assistant",
        status="sent",
        sent_via="whatsapp",
        token=token,
        review_url=review_url_for_channel(review_channel),
        sent_at=now,
        campaign_id=active.id if active else None,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def track_click(db: AsyncSession, token: str) -> str | None:
    """Mark a click and return the redirect target. None for unknown tokens."""
    row = (
        await db.execute(select(ReviewRequest).where(ReviewRequest.token == token))
    ).scalar_one_or_none()
    if row is None:
        return None
    now = datetime.now(timezone.utc)
    row.clicked_at = now
    if row.status in ("sent", "delivered"):
        row.status = "clicked"
    await db.commit()
    return row.review_url


def attribute_reviews(
    click_times: list[datetime | None],
    review_times: list[datetime | None],
    window_days: int = ATTRIBUTION_WINDOW_DAYS,
) -> int:
    """Count reviews creditable to a click, at most one review per click.

    A review is credited when the most recent unclaimed click is within
    ``window_days`` before the review. This is a conservative time-window
    attribution, not a claim that Google told us who wrote the review.
    """
    def _aware(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

    clicks = sorted(t for t in (_aware(c) for c in click_times) if t is not None)
    if not clicks:
        return 0
    window = timedelta(days=window_days)
    used = [False] * len(clicks)
    attributed = 0
    for when in sorted(t for t in (_aware(r) for r in review_times) if t is not None):
        for i in range(len(clicks) - 1, -1, -1):
            click = clicks[i]
            if click > when:
                continue
            if when - click > window:
                break
            if not used[i]:
                used[i] = True
                attributed += 1
                break
    return attributed

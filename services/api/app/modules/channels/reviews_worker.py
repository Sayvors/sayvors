"""Google Reviews polling worker.

Google sends no webhooks for reviews, so connected Google Business Profile
channels are polled periodically. New (un-replied) reviews on channels with
auto-reply enabled are turned into replies:

  - rating >= config.min_rating_auto  -> generated and POSTED automatically
  - rating <  config.min_rating_auto  -> generated and queued as
                                         `pending_approval` for the merchant

Mock policy: GOOGLE_REVIEWS_MOCK mode NEVER persists anything. Fabricated
sample reviews used to be written as inbound messages and pipeline events —
that path is removed. In mock mode polling a channel is a logged no-op.

Leasing: each poll claims its channel via an atomic UPDATE on
`polling_locked_until`, so multiple worker instances never double-process
the same channel. The lock expires on its own (crash-safe).
"""
import asyncio
import json
import logging
import uuid
import weakref
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..outbox.service import enqueue_event
from .connect_import import auto_action_cutoff
from .google_reviews import GoogleReview, GoogleReviewsClient, GoogleReviewsError
from .models import AutoReplyConfig, Channel, ChannelMessage, ReviewReply
from ..analytics.models import GoogleQuestionAnswer
from .review_reply import generate_auto_reply
from ..notifications.service import MAX_PER_SYNC, notify
from .service import decrypt_token, encrypt_message_content

logger = logging.getLogger(__name__)

LOCK_SECONDS = 120

# Overlap applied to the incremental fetch cursor. Google's reviews.list
# lags Maps by minutes: a review posted just before a pass may not be in
# that pass's response yet. Without overlap, last_polled_at marches past it
# and every later pass filters it out permanently (updateTime is fixed) —
# a healthy-looking poller that silently misses reviews. Re-fetched rows are
# deduped by platform_message_id / reply state, so the overlap only replays
# cheap read paths.
POLL_OVERLAP = timedelta(minutes=15)

# Max reviews the daily sweep may import per pass. The heal exists for
# reviews the incremental path missed (list-API lag, a failed pass, a lost
# push); connect-import already does unbounded backfill at connect time, so
# the sweep heal only needs to cover small gaps — the bound keeps one
# pathological channel from monopolizing the pass. Anything above the cap
# heals on the next daily sweep.
SWEEP_HEAL_BATCH = 100

# Reviews are processed concurrently within a channel, but the bound is
# process-wide across all channels and all triggers (poll, push, direct call).
# The old serial loop handled one review at a time per channel; five channels
# therefore meant at most five concurrent LLM pipelines. Ten keeps the same
# order of magnitude of provider spend while cutting a 100-review channel
# from ~5-13 minutes to roughly one. Raise only with the provider's rate
# limits and the tenant's LLM budget in view.
REVIEW_CONCURRENCY = 10

# Per-review sessions must never be the channel's session: _handle_fetched_review
# commits and rolls back internally. Tests point this at the shared in-memory
# engine the same way the billing modules do. None means "use the real factory".
_session_factory: Callable[[], AsyncSession] | None = None

# One semaphore per event loop. A module-level semaphore would bind to the
# first loop that used it and break under TestClient's portal loops; a
# WeakKeyDictionary keeps the bound global within a loop without leaking
# semaphores for loops that have gone away.
_review_semaphores: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _review_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _review_semaphores.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(REVIEW_CONCURRENCY)
        _review_semaphores[loop] = semaphore
    return semaphore


def _review_session():
    """An async context manager owning exactly one review task's session.

    Synchronous on purpose: callers use `async with _review_session() as db`.
    Production returns an AsyncSession; tests return a borrowed or fake session
    with the same context-manager contract.
    """
    if _session_factory is not None:
        return _session_factory()
    from ...database import async_session

    return async_session()

# Channel ids already reported as having no stored Google credentials, so the
# poll loop warns once instead of on every cycle. Process-local by design: a
# restart re-surfaces the state, which is what you want after a redeploy.
_no_token_warned: set[str] = set()

# Kafka topics (delivered via the transactional outbox, modules/outbox)
REVIEW_EVENTS_TOPIC = "review-events"


def _channel_meta(channel: Channel) -> dict:
    try:
        return json.loads(channel.metadata_json or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}


def _channel_health(channel: Channel) -> dict:
    """Read the per-channel health block from metadata_json.

    Tracks consecutive poll failures so a struggling channel (e.g. Google
    returning sustained 429s) gets backed off instead of hammered on every
    cycle. Stored under the ``health`` key of the channel's metadata JSON —
    no schema migration required.
    """
    return _channel_meta(channel).get("health", {})


def _is_in_health_backoff(channel: Channel, now: datetime) -> bool:
    """True when this channel's health backoff window hasn't elapsed yet."""
    health = _channel_health(channel)
    until = health.get("backoff_until")
    if not until:
        return False
    try:
        return datetime.fromisoformat(until) > now
    except (ValueError, TypeError):
        return False


def _qa_due(channel: Channel, now: datetime) -> bool:
    """True when this channel's Q&A has not been polled within the interval."""
    last = _channel_meta(channel).get("qa", {}).get("last_polled_at")
    if not last:
        return True
    try:
        stamp = datetime.fromisoformat(str(last))
    except (ValueError, TypeError):
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return now - stamp >= timedelta(seconds=settings.GOOGLE_QA_POLL_INTERVAL_SECONDS)


def _mark_qa_polled(channel: Channel, now: datetime) -> None:
    """Record the attempt time so Q&A is not fetched on every review cycle."""
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (json.JSONDecodeError, TypeError):
        meta = {}
    meta["qa"] = {"last_polled_at": now.isoformat()}
    channel.metadata_json = json.dumps(meta)


async def _update_channel_health(
    db: AsyncSession, channel: Channel, success: bool, error_code: str | None = None
) -> None:
    """Persist per-channel health after a poll attempt.

    Success resets the failure counter; failure increments it and schedules
    an exponential backoff (2^failures minutes, capped at 24h) so a channel
    Google is rate-limiting gets breathing room instead of being retried
    every poll cycle.
    """
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (json.JSONDecodeError, TypeError):
        meta = {}

    health = meta.get("health", {})
    ts = datetime.now(timezone.utc).isoformat()

    if success:
        health["consecutive_failures"] = 0
        health["last_success_at"] = ts
        health.pop("last_failure_code", None)
        health.pop("backoff_until", None)
    else:
        failures = int(health.get("consecutive_failures", 0)) + 1
        health["consecutive_failures"] = failures
        health["last_failure_at"] = ts
        if error_code:
            health["last_failure_code"] = error_code
        backoff_minutes = min(2 ** failures, 1440)  # cap at 24h
        health["backoff_until"] = (
            datetime.now(timezone.utc) + timedelta(minutes=backoff_minutes)
        ).isoformat()

    meta["health"] = health
    channel.metadata_json = json.dumps(meta)
    db.add(channel)


# Google failures are NOT one bucket. Only a 401 (token revoked/rejected after
# a failed refresh) genuinely needs the merchant to re-authorize.
#
# 404 means the location itself is gone from the Business Profile (deleted,
# merged into another listing, or moved). Reconnecting does not bring it back,
# so marking the channel "expired" told the merchant to reconnect forever over
# a listing that no longer exists. Its sibling locations stay perfectly
# healthy, which is why the tenant saw "connection expired" while reviews kept
# syncing.
#
# 403 is ambiguous by nature: quota exhaustion, an API disabled on the Cloud
# project, or permission propagation all return it, and none of them need a
# reconnect. Treating the first 403 as permanent killed working channels, so
# it takes repeated consecutive failures before we conclude the grant is gone.
TOKEN_DEAD_STATUSES = (401,)
LOCATION_GONE_STATUSES = (404,)
PERMISSION_DENIED_STATUSES = (403,)
PERMISSION_FAILURES_BEFORE_EXPIRED = 3


async def _mark_channel_expired(db: AsyncSession, channel: Channel, reason: str) -> None:
    """Mark a channel expired (once) and tell the merchant to reconnect.

    Reserved for a dead grant (401, or a sustained 403): the token no longer
    works and only re-authorizing fixes it. Leaving the channel "active" means
    the worker keeps polling a dead connection every cycle and the merchant is
    told nothing at all - a silently dead channel, which is what this fixes.
    """
    if channel.status == "expired":
        return
    channel.status = "expired"
    db.add(channel)
    await notify(
        db,
        channel.user_id,
        "channel_expired",
        f"Your {channel.platform} connection expired",
        (reason or "Reconnect to keep receiving reviews.")[:160],
        data={"channel_id": channel.id, "platform": channel.platform},
        href="/dashboard/channels",
    )


async def _mark_location_removed(db: AsyncSession, channel: Channel, reason: str) -> None:
    """Retire a channel whose Google location no longer exists.

    A 404 means the listing was deleted or merged on Google's side. The grant
    is still valid - the sibling locations on the same account keep syncing -
    so this is NOT a reconnect problem and must not raise the "connection
    expired" banner. The channel leaves the poll set and the merchant gets one
    accurate message instead of a permanent nag to re-authorize.
    """
    if channel.status in ("disconnected", "removed"):
        return
    channel.status = "disconnected"
    db.add(channel)
    await notify(
        db,
        channel.user_id,
        "channel_removed",
        "A Google location is no longer available",
        (
            "Google reports this location was removed, so it stopped syncing. "
            "Your other locations are unaffected."
        )[:160],
        data={"channel_id": channel.id, "platform": channel.platform},
        href="/dashboard/channels",
    )


async def _claim_channel(db: AsyncSession, config_id: str, last_polled_at) -> bool:
    """Atomically claim a channel for polling (multi-instance safe)."""
    now = datetime.now(timezone.utc)
    stmt = (
        update(AutoReplyConfig)
        .where(
            AutoReplyConfig.id == config_id,
            (AutoReplyConfig.polling_locked_until.is_(None))
            | (AutoReplyConfig.polling_locked_until < now),
        )
        .values(polling_locked_until=now + timedelta(seconds=LOCK_SECONDS))
    )
    result = await db.execute(stmt)
    await db.commit()
    return (result.rowcount or 0) > 0


async def _renew_channel_claim(db: AsyncSession, config_id: str) -> None:
    """Extend the poll claim so a long pass doesn't expire mid-processing.

    A pass with many reviews can run past the 120s claim TTL. Without a
    renewal, another replica sees the expired lock, claims the channel,
    and both workers double-process the same reviews. Renew before the
    TTL elapses so the claim stays ours for the whole pass.
    """
    now = datetime.now(timezone.utc)
    await db.execute(
        update(AutoReplyConfig)
        .where(AutoReplyConfig.id == config_id)
        .values(polling_locked_until=now + timedelta(seconds=LOCK_SECONDS))
    )
    await db.commit()


async def _release_channel(db: AsyncSession, config_id: str) -> None:
    """Release the poll claim WITHOUT moving the cursor.

    The cursor (last_polled_at) advances only in _mark_polled, after a real
    fetch. Releasing used to stamp it unconditionally, so a skipped pass
    (health backoff) or a failed pass moved the cursor past reviews Google
    had not returned yet — and later passes filtered them out forever.
    """
    await db.execute(
        update(AutoReplyConfig)
        .where(AutoReplyConfig.id == config_id)
        .values(polling_locked_until=None)
    )
    await db.commit()


async def _mark_polled(db: AsyncSession, config_id: str) -> None:
    """Advance the incremental cursor after a real provider fetch."""
    await db.execute(
        update(AutoReplyConfig)
        .where(AutoReplyConfig.id == config_id)
        .values(last_polled_at=datetime.now(timezone.utc))
    )
    await db.commit()


def _fetch_cursor(last_polled_at: datetime | None) -> datetime | None:
    """Fetch window start: the stored cursor minus the propagation overlap.

    Returns None (fetch everything) when no cursor was ever stored.
    """
    if last_polled_at is None:
        return None
    if last_polled_at.tzinfo is None:
        last_polled_at = last_polled_at.replace(tzinfo=timezone.utc)
    return last_polled_at - POLL_OVERLAP


async def _mark_reviews_seen(db: AsyncSession, channel: Channel, reviews) -> None:
    """Record that this poll returned these reviews.

    Removal detection only trusts `last_seen_at` written by a real provider
    fetch (never a replayed Kafka event). The incremental poll is a real
    fetch, so this is the writer that keeps the daily sweep's evidence warm.
    """
    from ..analytics.models import ReviewInsight

    ids = [r.review_id for r in reviews if r.review_id]
    if not ids:
        return
    now = datetime.now(timezone.utc)
    for start in range(0, len(ids), 200):
        chunk = ids[start:start + 200]
        rows = (
            await db.execute(
                select(ReviewInsight).where(
                    ReviewInsight.channel_id == channel.id,
                    ReviewInsight.review_id.in_(chunk),
                )
            )
        ).scalars().all()
        for row in rows:
            row.last_seen_at = now
            row.removed_at = None
    await db.commit()


async def _already_replied(db: AsyncSession, review_id: str) -> bool:
    """True if this review already has a queued or posted reply.

    Only `pending_approval`/`posted` rows count: `failed` rows are
    retried on later polls, `rejected` rows were withdrawn on purpose.
    """
    result = await db.execute(
        select(ReviewReply.id)
        .where(
            ReviewReply.review_id == review_id,
            ReviewReply.status.in_(["pending_approval", "posted", "approved"]),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _draft_dismissed(db: AsyncSession, channel_id: str, review_id: str) -> bool:
    """True if the merchant rejected the draft for this review.

    The analytics consumer owns ReviewInsight rows and may not have created
    this one yet — missing row means "not dismissed", never an error.
    """
    from ..analytics.models import ReviewInsight

    try:
        row = (
            await db.execute(
                select(ReviewInsight.draft_dismissed).where(
                    ReviewInsight.channel_id == channel_id,
                    ReviewInsight.review_id == review_id,
                )
            )
        ).scalar_one_or_none()
    except Exception:
        return False
    return bool(row)


async def _clear_dismissal(db: AsyncSession, channel_id: str, review_id: str) -> None:
    """New review content re-arms drafting after a dismissal.

    One UPDATE, no savepoint: a savepoint inside the caller's poll transaction
    bought nothing (a missing insight row is a no-op, not an error) while
    swallowing real failures. Errors propagate so the pass is retried and the
    reason is logged instead of the draft silently never appearing.
    """
    from ..analytics.models import ReviewInsight

    await db.execute(
        update(ReviewInsight)
        .where(
            ReviewInsight.channel_id == channel_id,
            ReviewInsight.review_id == review_id,
            ReviewInsight.draft_dismissed.is_(True),
        )
        .values(draft_dismissed=False)
    )


async def _dismissal_matches_review(
    db: AsyncSession, channel_id: str, review
) -> bool:
    """Does the dismissal still describe what the customer wrote?

    The merchant dismissed a draft for specific content (stored on the
    rejected row). If the customer has since edited the review, that decision
    no longer applies — the earlier comment said an edit clears the marker,
    but nothing ever did, so an edited review stayed permanently skipped.
    Without a rejected row there is no baseline: keep the dismissal.
    """
    row = (
        await db.execute(
            select(ReviewReply)
            .where(
                ReviewReply.channel_id == channel_id,
                ReviewReply.review_id == review.review_id,
                ReviewReply.status == "rejected",
            )
            .order_by(ReviewReply.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return True
    return (
        row.rating == review.rating
        and (row.review_text or None) == (review.text or None)
    )


async def _resume_failed_row(
    db: AsyncSession, channel_id: str, review_id: str
) -> ReviewReply | None:
    """Newest `failed` row for this review, or None.

    Resuming that row (instead of inserting a fresh draft) keeps one row
    per review cycle: the failed list self-cleans when the retry succeeds
    or the draft is re-queued. Older failed duplicates — left behind by
    earlier polls — are collapsed to `rejected` here too.
    """
    result = await db.execute(
        select(ReviewReply)
        .where(
            ReviewReply.channel_id == channel_id,
            ReviewReply.review_id == review_id,
            ReviewReply.status == "failed",
        )
        .order_by(ReviewReply.created_at.desc())
        .limit(1)
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None
    siblings = await db.execute(
        select(ReviewReply).where(
            ReviewReply.channel_id == channel_id,
            ReviewReply.review_id == review_id,
            ReviewReply.status == "failed",
            ReviewReply.id != row.id,
        )
    )
    for sibling in siblings.scalars().all():
        sibling.status = "rejected"
        sibling.error = None
    return row


def _save_reply_row(
    db: AsyncSession,
    row: ReviewReply | None,
    channel_id: str,
    review_id: str,
    rating: int,
    review_text: str | None,
    reviewer_name: str | None,
    reply_text: str,
    status: str,
    error: str | None = None,
    google_reply_state: str | None = None,
    replied_at: datetime | None = None,
    reply_external_id: str | None = None,
) -> ReviewReply:
    """Write `status` onto the resumed failed row in place, or insert a new row.

    `replied_at`/`reply_external_id` identify the provider-side reply when one
    went live. Persisting them on publish is what stops the next poll from
    treating our own reply as a new one (and re-stamping the review's current
    content onto the row).
    """
    if row is not None:
        row.reply_text = reply_text
        row.rating = rating
        row.review_text = review_text
        row.reviewer_name = reviewer_name
        row.status = status
        # A fresh draft was generated to get here — count it.
        row.generation_attempt = (row.generation_attempt or 1) + 1
        row.error = error
        row.google_reply_state = google_reply_state
        if replied_at is not None:
            row.replied_at = replied_at
        if reply_external_id is not None:
            row.reply_external_id = reply_external_id
        return row
    row = ReviewReply(
        channel_id=channel_id,
        review_id=review_id,
        rating=rating,
        review_text=review_text,
        reviewer_name=reviewer_name,
        reply_text=reply_text,
        status=status,
        error=error,
        google_reply_state=google_reply_state,
        replied_at=replied_at,
        reply_external_id=reply_external_id,
    )
    db.add(row)
    return row


async def _adopt_existing_reply(db: AsyncSession, channel: Channel, review) -> bool:
    """Import the merchant reply Google already shows for this review.

    Without this, `_already_replied` only knew about rows Sayvors wrote, so a
    review answered directly in the Business Profile looked unanswered and the
    AI could overwrite that reply. The Google reply is the source of truth:
    a pending/failed draft is superseded, the posted row is corrected if the
    owner edited the reply in GBP, and analytics receives the provider's
    publish time.

    A reply we already recorded (matching provider update time) is never
    re-adopted: Google trimming the comment is not a new reply, and stamping
    the review's current rating/text onto that row would mark an edited review
    as answered by the response written for its previous content.

    Returns True when the live reply is new to us and becomes the response.
    """
    if not getattr(review, "has_reply", False):
        return False

    text = (getattr(review, "reply_text", None) or "").strip()
    reply_updated_at = getattr(review, "reply_updated_at", None)
    external_id = (
        f"google:{reply_updated_at.isoformat()}" if reply_updated_at else None
    )
    rows = (
        await db.execute(
            select(ReviewReply)
            .where(
                ReviewReply.channel_id == channel.id,
                ReviewReply.review_id == review.review_id,
            )
            .order_by(ReviewReply.created_at.desc())
        )
    ).scalars().all()
    latest = rows[0] if rows else None

    # What the row answered is NOT the same fact as what the review says now.
    # `rating`/`review_text` on a reply row describe the content that reply was
    # written for; Google's reply update time is what identifies which provider
    # reply we are looking at. When that id matches the one we recorded, Google
    # is showing our reply — it may have trimmed or re-encoded the comment, but
    # it is not a new reply and the review's current content must not be stamped
    # onto the row. Doing that made an edited review look answered by the reply
    # written for its old content, so no follow-up draft was ever generated.
    same_provider_reply = (
        latest is not None
        and external_id is not None
        and latest.reply_external_id == external_id
    )
    if (
        same_provider_reply
        and latest.status in ("pending_approval", "posted")
        and (latest.reply_text.strip() or not text)
    ):
        # A pending row is a follow-up draft for an edited review: leave it.
        # A posted row keeps its stored content so the edit-refresh path can
        # still detect the mismatch and draft a follow-up. The one exception
        # is a blank posted row: when Google finally returns the comment for
        # the same provider timestamp, adopt it to heal the old text-loss bug.
        return False

    if latest is None:
        latest = ReviewReply(
            channel_id=channel.id,
            review_id=review.review_id,
            rating=review.rating,
            review_text=review.text,
            reviewer_name=review.reviewer_name,
            reply_text="",
            status="posted",
        )
        db.add(latest)
    else:
        # Google's live reply outranks an unsent/failed draft. The merchant
        # can still replace it deliberately, but the app must not silently
        # publish over a response that is already public.
        for sibling in rows[1:]:
            if sibling.status in ("pending_approval", "failed", "approved"):
                sibling.status = "rejected"
                sibling.error = None

    latest.rating = review.rating
    latest.review_text = review.text
    latest.reviewer_name = review.reviewer_name
    # Google can expose a reply envelope before its comment is readable. That
    # is still evidence of a provider reply, but it must not erase the text we
    # successfully posted (especially after onboarding's readback was absent).
    if text or latest.status != "posted" or not latest.reply_text:
        latest.reply_text = text
    latest.status = "posted"
    latest.error = None
    latest.reply_external_id = external_id
    latest.replied_at = reply_updated_at
    latest.google_reply_state = (
        (getattr(review, "reply_state", None) or "approved").lower()
    )
    await _store_reply_message(
        db, channel, review.review_id, review.reviewer_name, latest,
        status="read", handled_by="human",
    )
    await db.commit()

    try:
        await _enqueue_review_replied(
            db, channel, review, "posted", replied_at=reply_updated_at
        )
    except Exception as e:
        logger.warning(
            "review.replied enqueue failed for adopted reply %s: %s",
            review.review_id, e,
        )
    return True


async def _ensure_location_metadata(
    db: AsyncSession, channel: Channel, client, location_id: str
) -> None:
    """Backfill Place ID, Maps URL, address, category, phone and website.

    Channels created before `metadata` (and the profile fields) were requested
    during OAuth have only the location id. The QR/review-request surfaces need
    the Place ID; the dashboard completeness checks need phone/website. Fetch
    once and persist; `profile_fields_checked` records that the answer is real,
    including "Google returned no phone".
    """
    meta = _channel_meta(channel)
    if meta.get("profile_fields_checked") and meta.get("place_metadata_checked"):
        return
    try:
        loc = await client.get_location(location_id)
    except Exception as e:
        logger.warning("location metadata backfill failed for %s: %s", channel.id, e)
        return
    from .google_reviews import (
        location_address,
        location_category,
        location_coordinates,
        location_phone,
        location_website,
        location_description,
        location_hours,
        location_categories,
        location_attributes,
        location_service_area,
        location_service_types,
    )

    try:
        attributes = await client.get_attributes(location_id)
    except Exception as e:  # noqa: BLE001
        logger.debug("attributes backfill failed for %s: %s", channel.id, e)
        attributes = []

    loc_meta = loc.get("metadata") or {}
    meta["place_id"] = loc_meta.get("placeId")
    # v1 Location.Metadata uses mapsUri (v4 used mapsUrl).
    meta["maps_url"] = loc_meta.get("mapsUri")
    meta["country"] = (
        ((loc.get("storefrontAddress") or {}).get("regionCode") or "")
        .strip()
        .upper()[:2]
    ) or None
    meta["address"] = location_address(loc)
    coords = location_coordinates(loc)
    meta["latitude"], meta["longitude"] = coords
    meta["category"] = location_category(loc)
    meta["phone"] = location_phone(loc)
    meta["website"] = location_website(loc)
    meta["description"] = location_description(loc)
    meta["hours"] = location_hours(loc)
    meta["categories"] = location_categories(loc)
    meta["attributes"] = location_attributes(attributes)
    meta["service_area"] = location_service_area(loc)
    meta["services"] = location_service_types(loc)
    meta["profile_fields_checked"] = True
    # Separate marker: a location with no Place ID yet (new/unverified) must
    # not be re-fetched on every poll.
    meta["place_metadata_checked"] = True
    channel.metadata_json = json.dumps(meta)
    from .service import sync_google_services

    await sync_google_services(
        db, channel, meta["services"], meta.get("category")
    )
    await db.commit()


async def _backfill_existing_replies(
    db: AsyncSession,
    channel: Channel,
    config: AutoReplyConfig,
    client,
    account_id: str,
    location_id: str,
) -> int:
    """One-time full read so replies written before this fix are imported.

    The regular poll only asks for reviews updated after the last poll, so
    reviews imported before reply adoption existed would never be revisited.
    This fetches the full feed once, adopts any live merchant replies, and
    re-emits `review.discovered` so the analytics rating/content is corrected.
    It never generates or publishes an AI reply.
    """
    reviews = await client.list_reviews(account_id, location_id)
    adopted = 0
    rolled_back = False
    for review in reviews:
        try:
            await _store_inbound_review(db, channel.id, review)
        except Exception as e:
            # A failed flush leaves the session unusable for every following
            # review. Roll back before continuing; the next poll retries.
            await db.rollback()
            rolled_back = True
            logger.warning("reply backfill inbound store failed for %s: %s", review.review_id, e)
        try:
            if await _adopt_existing_reply(db, channel, review):
                adopted += 1
        except Exception as e:
            await db.rollback()
            rolled_back = True
            logger.warning("reply backfill adoption failed for %s: %s", review.review_id, e)
        try:
            await _enqueue_review_discovered(db, channel, review)
        except Exception as e:
            await db.rollback()
            rolled_back = True
            logger.warning("reply backfill review.discovered failed for %s: %s", review.review_id, e)

    if rolled_back:
        # rollback() expires every loaded attribute; reload both rows before
        # touching channel.metadata_json or config.min_rating_auto, otherwise
        # the next sync attribute read raises MissingGreenlet.
        await db.refresh(channel)
        await db.refresh(config)
    meta = _channel_meta(channel)
    meta["reply_backfill_done"] = True
    channel.metadata_json = json.dumps(meta)
    await db.commit()
    return adopted


async def _store_inbound_review(db: AsyncSession, channel_id: str, review) -> bool:
    """Mirror the inbound review as a ChannelMessage so the UI can show it.

    Returns True only when this call created the row — callers use it to
    count genuinely-new reviews so notifications never fire on replays.
    """
    import uuid

    # The unique index on platform_message_id is global, so the existence
    # check must be global too. A per-channel check passes when the same
    # Google location is connected twice (or two tenants connect it), then
    # the insert dies on the index and poisons the whole poll session.
    existing = await db.execute(
        select(ChannelMessage.id)
        .where(ChannelMessage.platform_message_id == review.review_id[:200])
        .limit(1)
    )
    if existing.scalar_one_or_none():
        return False
    from .service import categorize_message as _categorize
    from .service import encrypt_contact_phone, hash_contact_phone

    category, priority = _categorize(
        review.text or "", platform="google_reviews", rating=review.rating
    )
    # A Google reviewer has no phone number, so without an identity of
    # their own EVERY review on the channel collapses into the catch-all
    # "unknown" thread — one bucket, no reviewer names, nothing that can
    # be flagged or answered. Google gives us a profile URL and a display
    # name; either identifies the reviewer, so the thread key is derived
    # from whichever is available and namespaced so it can never collide
    # with a real phone number.
    reviewer_key = _google_reviewer_key(review)
    db.add(
        ChannelMessage(
            id=str(uuid.uuid4()),
            channel_id=channel_id,
            platform_message_id=review.review_id[:200],
            direction="inbound",
            content=encrypt_message_content(
                review.text or f"({review.rating}/5 stars, no comment)"
            ),
            content_type="review",
            status="read",
            contact_name=getattr(review, "reviewer_name", None) or None,
            contact_phone=encrypt_contact_phone(reviewer_key),
            contact_phone_hash=hash_contact_phone(reviewer_key),
            category=category,
            priority=priority,
        )
    )
    try:
        await db.commit()
        return True
    except IntegrityError:
        # Lost a race with another poller between the check and the insert.
        # The review is already mirrored by the winner; roll back so this
        # session can continue with the rest of the feed.
        await db.rollback()
        logger.debug(
            "duplicate inbound review %s ignored", review.review_id[:64]
        )
        return False


async def _store_reply_message(
    db: AsyncSession,
    channel: Channel,
    review_id: str,
    reviewer_name: str | None,
    reply,
    *,
    status: str = "read",
    handled_by: str = "human",
) -> None:
    """Mirror a Google review reply as an outbound chat message.

    The inbox is message-based; without this row the customer's review appears
    in the chat but the merchant's public response is invisible. The inbound
    row owns the synthetic Google contact key, so the reply joins the same
    thread instead of creating a second one.
    """
    if not getattr(reply, "reply_text", None):
        return
    inbound = (
        await db.execute(
            select(ChannelMessage)
            .where(
                ChannelMessage.channel_id == channel.id,
                ChannelMessage.platform_message_id == review_id[:200],
            )
            .order_by(ChannelMessage.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if inbound is None:
        logger.debug("No inbound review message for %s; reply not mirrored", review_id)
        return

    platform_id = f"google-reply:{reply.id}"[:200]
    # Global, for the same reason as the inbound row: the unique index is not
    # scoped by channel. If another channel/tenant already mirrored this
    # Google reply, leave their row alone and do not create a twin.
    existing = (
        await db.execute(
            select(ChannelMessage)
            .where(ChannelMessage.platform_message_id == platform_id)
            .limit(1)
        )
    ).scalar_one_or_none()
    content = encrypt_message_content(reply.reply_text)
    name = inbound.contact_name or reviewer_name
    if existing is not None:
        if existing.channel_id != channel.id:
            return
        existing.content = content
        existing.status = status
        existing.contact_name = name
        db.add(existing)
    else:
        import uuid

        db.add(
            ChannelMessage(
                id=str(uuid.uuid4()),
                channel_id=channel.id,
                platform_message_id=platform_id,
                direction="outbound",
                content=content,
                content_type="review_reply",
                status=status,
                contact_phone=inbound.contact_phone,
                contact_phone_hash=inbound.contact_phone_hash,
                contact_name=name,
                handled_by=handled_by,
                is_ai=handled_by == "ai",
            )
        )
    await db.flush()


def _google_reviewer_key(review) -> str:
    """A stable, namespaced identity for a Google reviewer.

    Google does not expose a stable user id for a reviewer, so the
    profile URL is the best identifier available, with the display name
    as a fallback and the review id as the last resort. Whichever is
    used, it is hashed rather than stored raw:

    - a profile URL is long and full of characters that would have to
      survive being a URL path segment, a query parameter, a JSON
      payload and an encrypted column;
    - a fixed-length digest cannot overflow the column;
    - the digest is one-way, so the reviewer's Google profile URL is not
      recoverable from what we store — the same posture the repo takes
      with contact phone numbers, which are HMAC'd into
      `contact_phone_hash`.

    The "google:" prefix keeps the key from ever colliding with a real
    phone number, which is what the inbox groups threads by.

    The attributes are read defensively: a review object that does not
    carry them must not cost the tenant the review itself.
    """
    import hashlib

    identity = (
        getattr(review, "author_profile_url", None)
        or getattr(review, "reviewer_photo_url", None)
        or getattr(review, "author_name", None)
        or getattr(review, "reviewer_name", None)
        or ""
    ).strip().lower()
    if not identity:
        # Nothing identifies this reviewer — fall back to the review id so
        # the message still lands in a thread of its own.
        identity = str(review.review_id)
    return f"google:{hashlib.sha256(identity.encode()).hexdigest()[:32]}"


async def _store_question_answer(
    db: AsyncSession, channel: Channel, question: dict
) -> None:
    """Upsert one Q&A pair from Google's questions list.

    Google returns questions with optional answers. We store both the
    question and any merchant answer. Customer answers are read-only;
    only merchant answers are ever posted back to Google.
    """
    question_id = question.get("name", "")
    if not question_id:
        return

    existing = (
        await db.execute(
            select(GoogleQuestionAnswer).where(
                GoogleQuestionAnswer.channel_id == channel.id,
                GoogleQuestionAnswer.question_id == question_id,
            )
        )
    ).scalar_one_or_none()

    asker = question.get("author") or {}
    top_answers = question.get("topAnswers") or []
    merchant_answer = next(
        (
            a
            for a in top_answers
            if str(((a.get("author") or {}).get("type") or "")).upper() == "MERCHANT"
        ),
        None,
    )
    answer = merchant_answer or {}
    answer_text = (answer.get("text") or "").strip() or None
    answer_author = answer.get("author") or {}

    if existing is None:
        db.add(
            GoogleQuestionAnswer(
                id=str(uuid.uuid4()),
                user_id=channel.user_id,
                channel_id=channel.id,
                question_id=question_id,
                question_text=question.get("text", "") or "",
                asker_name=asker.get("displayName"),
                asker_profile_photo_url=asker.get("profilePhotoUrl"),
                question_created_at=_parse_google_time(question.get("createTime")),
                answer_text=answer_text,
                answerer_name=answer_author.get("displayName"),
                answer_type=answer_author.get("type"),
                answer_created_at=_parse_google_time(
                    answer.get("createTime") or answer.get("updateTime")
                ),
                is_answered=bool(answer_text),
                upvote_count=int(question.get("upvoteCount", 0) or 0),
                draft_status="posted" if answer_text else "none",
                draft_approved_at=(
                    _parse_google_time(answer.get("createTime"))
                    if answer_text
                    else None
                ),
                last_synced_at=datetime.now(timezone.utc),
            )
        )
    else:
        existing.question_text = question.get("text", "") or ""
        existing.asker_name = asker.get("displayName")
        existing.asker_profile_photo_url = asker.get("profilePhotoUrl")
        existing.question_created_at = _parse_google_time(
            question.get("createTime")
        )
        existing.answer_text = answer_text
        existing.answerer_name = answer_author.get("displayName")
        existing.answer_type = answer_author.get("type")
        existing.answer_created_at = _parse_google_time(
            answer.get("createTime") or answer.get("updateTime")
        )
        existing.is_answered = bool(answer_text)
        existing.upvote_count = int(question.get("upvoteCount", 0) or 0)
        if answer_text:
            existing.draft_status = "posted"
            existing.draft_approved_at = (
                existing.draft_approved_at
                or _parse_google_time(answer.get("createTime"))
            )
        existing.last_synced_at = datetime.now(timezone.utc)
        db.add(existing)


def _parse_google_time(value: str | None) -> datetime | None:
    """Parse a Google API RFC-3339 timestamp into an aware datetime."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None



async def _enqueue_review_discovered(db: AsyncSession, channel: Channel, review) -> None:
    """Emit review.discovered (outbox → Kafka) for the analytics pipeline.

    Idempotent: skips reviews already enriched by the analytics consumer —
    unless the content changed, which means the reviewer edited it and the
    consumer must re-enrich and flag the edit.
    """
    from ..analytics.models import ReviewInsight

    existing = (
        await db.execute(
            select(ReviewInsight).where(
                ReviewInsight.channel_id == channel.id,
                ReviewInsight.review_id == review.review_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        same_content = (
            existing.rating == review.rating
            and (existing.review_text or None) == (review.text or None)
        )
        if same_content and existing.enrichment_status == "done":
            return
    from ..outbox.service import enqueue_event_in

    await enqueue_event_in(
        db,
        "review.discovered",
        {
            "user_id": channel.user_id,
            "channel_id": channel.id,
            "review_id": review.review_id,
            "rating": review.rating,
            "text": review.text,
            "reviewer_name": review.reviewer_name,
            "reviewer_photo_url": getattr(review, "reviewer_photo_url", None),
            "review_updated_at": review.updated_at.isoformat() if review.updated_at else None,
            # Reviewer-attached photos. The consumer downloads and stores the
            # bytes, because Google's thumbnail URLs expire within hours.
            "media": getattr(review, "media", None) or [],
        },
        topic=REVIEW_EVENTS_TOPIC,
    )


async def _enqueue_review_replied(
    db: AsyncSession,
    channel: Channel,
    review,
    status: str,
    replied_at: datetime | None = None,
) -> None:
    """Emit review.replied so analytics tracks response rate/time.

    An adopted Google reply carries the provider's `reviewReply.updateTime`,
    so response-time metrics use the real publish time instead of the moment
    Sayvors happened to import it.
    """
    from ..outbox.service import enqueue_event_in

    await enqueue_event_in(
        db,
        "review.replied",
        {
            "user_id": channel.user_id,
            "channel_id": channel.id,
            "review_id": review.review_id,
            "status": status,
            "replied_at": (replied_at or datetime.now(timezone.utc)).isoformat(),
        },
        topic=REVIEW_EVENTS_TOPIC,
    )
    await db.commit()


async def _announce_new_issue(
    db: AsyncSession, *, tenant_id: str, outcome: dict
) -> None:
    """Tell the merchant a ticket just appeared, and ring the bell once.

    Only ticketed issues are announced. A classified review with nothing to
    act on (praise, a passing question) is still stored, but pinging about it
    would train merchants to ignore ticket alerts — and the earlier decision
    is explicit: praise never becomes a ticket.

    Commits so the notification row survives: the poll loop's `continue`
    paths below skip the reply work entirely, and without this commit the
    insert would be rolled back with the session. Failures are swallowed —
    an unannounced ticket is a missed alert, not a failed poll.
    """
    from .models import ReviewIssue
    from .review_issue_events import notify_review_issue, publish_review_issue_event

    issue_id = outcome.get("issue_id")
    if not issue_id:
        return
    try:
        issue = (
            await db.execute(
                select(ReviewIssue).where(ReviewIssue.id == issue_id)
            )
        ).scalar_one_or_none()
        if issue is None or not issue.ticket_number:
            return
        await publish_review_issue_event(tenant_id, issue, "created")
        await notify_review_issue(db, tenant_id=tenant_id, issue=issue, action="created")
        await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("review ticket announcement failed for %s: %s", issue_id, e)


async def _refresh_edited_review_reply(
    db: AsyncSession, channel: Channel, config: AutoReplyConfig, review, client=None
) -> None:
    """Bring a queued/live response back in step with an edited review.

    Google polls return reviews updated since the last pass. When the text
    or rating changed after a reply was queued or posted, the response on
    file answers content that no longer exists: a still-pending draft is
    regenerated in place, and a posted reply is rewritten into a follow-up
    draft on the same row (the schema allows one live row per review; the
    published text stays in the review thread). An edit follow-up waits for
    approval by default; the edited_review_autopost opt-in posts it through
    the same gates as a fresh reply (approval_mode "auto" + rating at/above
    min_rating_auto).
    """
    latest = (
        await db.execute(
            select(ReviewReply)
            .where(
                ReviewReply.channel_id == channel.id,
                ReviewReply.review_id == review.review_id,
                ReviewReply.status.in_(["pending_approval", "posted", "approved"]),
            )
            .order_by(ReviewReply.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None:
        return
    # Missing stored text (legacy rows, stars-only replies) gives no
    # baseline to compare — leave those alone.
    content_matches = (
        latest.rating == review.rating
        and (
            not latest.review_text
            or (latest.review_text or None) == (review.text or None)
        )
    )
    if content_matches:
        return  # reply already reflects the current content
    # New content re-arms drafting after a past dismissal.
    await _clear_dismissal(db, channel.id, review.review_id)
    is_pending = latest.status == "pending_approval"
    failed_row = None
    if is_pending:
        target_row = latest
        attempt = (latest.generation_attempt or 1) + 1
        previous_draft = latest.reply_text
    else:
        # posted/approved: a fresh follow-up draft cycle. The partial unique
        # index allows exactly one live row per (channel, review), so the row
        # Google already shows is rewritten in place — inserting a second row
        # raises UniqueViolationError, which is why every edit follow-up used
        # to be generated and then thrown away. The previously published text
        # stays in channel_messages, so history is not lost.
        failed_row = await _resume_failed_row(db, channel.id, review.review_id)
        target_row = failed_row or latest
        attempt = (target_row.generation_attempt or 1) + 1
        previous_draft = target_row.reply_text
    try:
        reply_text, needs_review = await generate_auto_reply(
            config, channel, review.rating, review.text, review.reviewer_name, db,
            review_id=review.review_id,
            attempt=attempt,
            previous_draft=previous_draft,
        )
    except Exception as e:
        # Keep whatever is on file; the next poll retries the refresh.
        logger.warning("Edit follow-up draft failed for %s: %s", review.review_id, e)
        return
    if is_pending:
        latest.reply_text = reply_text
        latest.rating = review.rating
        latest.review_text = review.text
        latest.reviewer_name = review.reviewer_name
        latest.generation_attempt = attempt
        latest.error = None
        await db.commit()
        return

    # posted/approved: an edit follow-up waits for a human by default.
    # With the merchant's opt-in it may auto-post, but only through the
    # same gates as a fresh reply: approval_mode "auto" and a rating
    # at/above min_rating_auto.
    autopost = (
        bool(getattr(config, "edited_review_autopost", False))
        and getattr(config, "approval_mode", "auto") != "approval"
        and review.rating >= config.min_rating_auto
        # Same gate as a fresh reply: a reply the engine flagged (failed
        # validation, off-topic, injection-suspected review) is never posted
        # publicly without a human.
        and not needs_review
    )
    status = "pending_approval"
    reply_state = None
    replied_at = None
    reply_external_id = None
    if autopost and client is not None:
        try:
            await client.reply_to_review(review.review_id, reply_text)
            state = await client.read_reply_state(review.review_id)
            reply_state = state["state"]
            if reply_state == "rejected":
                raise GoogleReviewsError(
                    "Google rejected the reply"
                    + (f": {state['policy_violation']}" if state["policy_violation"] else "")
                )
            replied_at = state.get("updated_at")
            if replied_at is not None:
                reply_external_id = f"google:{replied_at.isoformat()}"
        except GoogleReviewsError as e:
            _save_reply_row(
                db, target_row, channel.id, review.review_id,
                review.rating, review.text, review.reviewer_name,
                reply_text, "failed", str(e)[:2000],
                google_reply_state=reply_state,
            )
            await notify(
                db, channel.user_id, "reply_failed",
                f"Auto-reply failed for ★{review.rating} review",
                str(e)[:160],
                data={"review_id": review.review_id, "channel_id": channel.id},
                href="/dashboard/outbox",
            )
            try:
                await db.commit()
            except IntegrityError:
                # Another worker may have inserted this review's row between
                # the lookup and the commit. The winner's row is authoritative.
                await db.rollback()
                logger.info(
                    "review reply for %s already created by another worker; skipping",
                    review.review_id,
                )
                return
            return
        status = "posted"
    _save_reply_row(
        db, target_row, channel.id, review.review_id,
        review.rating, review.text, review.reviewer_name,
        reply_text, status, google_reply_state=reply_state,
        replied_at=replied_at, reply_external_id=reply_external_id,
    )
    if status == "posted":
        posted_row = (
            await db.execute(
                select(ReviewReply)
                .where(
                    ReviewReply.channel_id == channel.id,
                    ReviewReply.review_id == review.review_id,
                )
                .order_by(ReviewReply.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if posted_row is not None:
            await _store_reply_message(
                db, channel, review.review_id, review.reviewer_name,
                posted_row, status="sent", handled_by="ai",
            )
    if status == "posted":
        await notify(
            db, channel.user_id, "reply_posted",
            f"Auto-replied to ★{review.rating} review from {review.reviewer_name or 'a customer'}",
            (reply_text or "")[:160],
            data={"review_id": review.review_id, "channel_id": channel.id},
            href="/dashboard/reviews",
        )
    try:
        await db.commit()
    except IntegrityError:
        # The unique (channel_id, review_id) index can be won by a concurrent
        # poll between _already_replied and this insert. Roll back so the
        # session stays usable; the winner's row is the source of truth.
        await db.rollback()
        logger.info(
            "review reply for %s already created by another worker; skipping",
            review.review_id,
        )
        return
    if status == "posted":
        try:
            await _enqueue_review_replied(db, channel, review, "posted")
        except Exception as e:
            logger.warning("review.replied enqueue failed for %s: %s", review.review_id, e)


def _utc(value: datetime) -> datetime:
    """SQLite returns naive timestamps; Postgres returns aware ones."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _handle_fetched_review(
    db: AsyncSession,
    channel: Channel,
    config: AutoReplyConfig,
    client: GoogleReviewsClient,
    review: GoogleReview,
    stats: dict,
    *,
    force: bool = False,
) -> None:
    """Run one fetched review through the full pipeline: store, classify, draft, post.

    Shared by the incremental poll and the daily sweep heal so a review the
    cursor missed is handled exactly like a live one. Every stage is
    idempotent (unique platform_message_id, replied-checks, issue-exists
    checks), which is what makes sweep re-processing safe.
    """
    stats["reviews"] += 1
    # P2: a historical backfill must not flood tickets, bell alerts or LLM
    # spend. Reviews are still stored and visible in the inbox; `force=True`
    # is used only when the owner explicitly asks to analyze one old review.
    cutoff = None if force else await auto_action_cutoff(db, channel.user_id)
    historical = bool(
        cutoff is not None
        and review.updated_at is not None
        and _utc(review.updated_at) < cutoff
    )
    if await _store_inbound_review(db, channel.id, review):
        stats["new"] += 1
        # One bell per genuinely-new review, capped per pass so a big
        # backfill (connect import, sweep heal) can't flood the feed —
        # beyond the cap the sync_completed summary still counts them.
        if not historical and stats["new"] <= MAX_PER_SYNC:
            reviewer = review.reviewer_name or "a customer"
            await notify(
                db, channel.user_id, "review_pulled",
                f"New {review.rating}-star review from {reviewer}",
                (review.text or "").strip()[:200] or None,
                data={
                    "review_id": review.review_id,
                    "rating": review.rating,
                    "listing": channel.display_name or "",
                },
                href="/dashboard/reviews",
            )
    # Analytics events run before the replied-check so content
    # changes on already-answered reviews (reviewer edits) still
    # reach the consumer. The enqueue is content-gated, so
    # steady-state polls stay quiet.
    try:
        await _enqueue_review_discovered(db, channel, review)
    except Exception as e:
        # Analytics events must never break auto-reply
        logger.warning("review.discovered enqueue failed for %s: %s", review.review_id, e)
    if historical:
        # Stored and visible in the Reviews inbox, but no automatic ticket,
        # announcement alert or AI draft for a pre-connection review.
        stats["skipped"] += 1
        return
    # Persist the structured classification so the WhatsApp handoff and
    # the "Status: Review" surface have facts to look up. Orchestrated by
    # the review pipeline graph (classify -> ticket -> handoff); it falls
    # back to running the same nodes inline if langgraph is unavailable.
    # Never break the auto-reply pipeline if classification fails (no
    # model, no network, unreachable provider) -- retried next poll.
    try:
        from ..channels.models import ReviewIssue
        from ..users.models import User
        from ..review_engine.graph import run_review_pipeline
        from ..channels.meta.lead_engine import normalize_lead_settings

        # Serialize per-review processing across worker replicas so only one
        # pays for the classification LLM call. Transaction-scoped advisory
        # lock; releases on commit at the end of _handle_fetched_review. Only
        # available on PostgreSQL; SQLite (tests) has no advisory locks and
        # processes reviews single-threaded, so skip there.
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k)::bigint)"),
                {"k": f"review:{channel.id}:{review.review_id}"},
            )
        existing = await db.execute(
            select(ReviewIssue).where(
                ReviewIssue.channel_id == channel.id,
                ReviewIssue.review_id == review.review_id,
            ).limit(1)
        )
        if existing.scalar_one_or_none() is None:
            model = getattr(config, "model", None)
            if not model:
                try:
                    from ..review_engine.service import _resolve_engine_model
                    from ..review_engine.schemas import ReviewEngineRequest
                    req = ReviewEngineRequest(rating=review.rating, channel_id=channel.id)
                    # Best-effort; ignored on failure.
                    model, _ = await _resolve_engine_model(
                        req,
                        channel.user_id,
                        db,
                    )
                except Exception:
                    model = None
            try:
                urow = (await db.execute(
                    select(User.lead_settings).where(User.id == channel.user_id)
                )).scalar_one_or_none()
                subcats = normalize_lead_settings(urow).get(
                    "review_issue_subcategories"
                ) or []
            except Exception:
                subcats = []
            outcome = await run_review_pipeline(
                db,
                tenant_id=channel.user_id,
                channel_id=channel.id,
                review_id=review.review_id,
                rating=review.rating,
                review_text=review.text,
                reviewer_name=review.reviewer_name,
                model=model,
                tenant_subcategories=subcats,
            )
            if outcome.get("classification_error"):
                logger.warning(
                    "review issue classification failed for %s: %s",
                    review.review_id, outcome["classification_error"],
                )
            elif outcome.get("issue_created"):
                logger.info(
                    "review issue %s -> ticket=%s handoff=%s code=%s",
                    review.review_id, outcome.get("ticket_number"),
                    outcome.get("handoff_eligible"),
                    outcome.get("handoff_code"),
                )
                await _announce_new_issue(
                    db, tenant_id=channel.user_id, outcome=outcome,
                )
    except IntegrityError:
        # Another replica won the unique (channel_id, review_id) index.
        # Treat as "already handled": rollback our (empty) transaction slice
        # and skip. No LLM spend was duplicated because the advisory lock
        # above serializes, but the index is the defence-in-depth backstop.
        await db.rollback()
        logger.info(
            "review issue for %s already created by another worker; skipping",
            review.review_id,
        )
    except Exception as e:
        logger.warning("review issue classification failed for %s: %s", review.review_id, e)
    if await _adopt_existing_reply(db, channel, review):
        stats["adopted"] += 1
        stats["skipped"] += 1
        return
    if await _already_replied(db, review.review_id):
        # Idempotency: a draft is already queued (or posted) for
        # this review — polling it again must not create a duplicate.
        # But if the reviewer edited the review since we replied or
        # queued a draft, first bring that response up to date.
        await _refresh_edited_review_reply(db, channel, config, review, client)
        stats["skipped"] += 1
        return
    if await _draft_dismissed(db, channel.id, review.review_id):
        # The merchant rejected the draft: don't auto-draft again — unless the
        # customer edited the review the rejection was written for.
        if await _dismissal_matches_review(db, channel.id, review):
            stats["skipped"] += 1
            return
        await _clear_dismissal(db, channel.id, review.review_id)
    failed_row = await _resume_failed_row(db, channel.id, review.review_id)

    try:
        reply_text, needs_review = await generate_auto_reply(
            config, channel, review.rating, review.text, review.reviewer_name, db,
            review_id=review.review_id,
            attempt=(failed_row.generation_attempt or 1) + 1 if failed_row else 1,
            previous_draft=failed_row.reply_text if failed_row else None,
        )
    except Exception as e:
        logger.error("Reply generation failed for %s: %s", review.review_id, e)
        if failed_row is not None:
            failed_row.error = str(e)[:2000]
        else:
            db.add(
                ReviewReply(
                    channel_id=channel.id,
                    review_id=review.review_id,
                    rating=review.rating,
                    review_text=review.text,
                    reviewer_name=review.reviewer_name,
                    reply_text="",
                    status="failed",
                    error=str(e)[:2000],
                )
            )
        try:
            await db.commit()
        except IntegrityError:
            # Another replica won the unique (channel_id, review_id) index
            # for this review's reply row. Roll back so the session stays
            # usable, then skip — the winner's row is the source of truth.
            await db.rollback()
            logger.info(
                "review reply for %s already created by another worker; skipping",
                review.review_id,
            )
            stats["skipped"] += 1
            return
        stats["errors"] += 1
        return

    needs_approval = (
        getattr(config, "approval_mode", "auto") == "approval"
        or review.rating < config.min_rating_auto
        or needs_review
    )
    if not needs_approval:
        reply_state = None
        replied_at = None
        reply_external_id = None
        try:
            await client.reply_to_review(review.review_id, reply_text)
            state = await client.read_reply_state(review.review_id)
            reply_state = state["state"]
            if reply_state == "rejected":
                raise GoogleReviewsError(
                    "Google rejected the reply"
                    + (f": {state['policy_violation']}" if state["policy_violation"] else "")
                )
            replied_at = state.get("updated_at")
            if replied_at is not None:
                reply_external_id = f"google:{replied_at.isoformat()}"
            stats["replied"] += 1
        except GoogleReviewsError as e:
            stats["errors"] += 1
            _save_reply_row(
                db, failed_row, channel.id, review.review_id,
                review.rating, review.text, review.reviewer_name,
                reply_text, "failed", str(e)[:2000],
                google_reply_state=reply_state,
            )
            await notify(
                db, channel.user_id, "reply_failed",
                f"Auto-reply failed for ★{review.rating} review",
                str(e)[:160],
                data={"review_id": review.review_id, "channel_id": channel.id},
                href="/dashboard/outbox",
            )
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                logger.info(
                    "review reply for %s already created by another worker; skipping",
                    review.review_id,
                )
                stats["skipped"] += 1
                return
            return
        _save_reply_row(
            db, failed_row, channel.id, review.review_id,
            review.rating, review.text, review.reviewer_name,
            reply_text, "posted", google_reply_state=reply_state,
            replied_at=replied_at, reply_external_id=reply_external_id,
        )
        await notify(
            db, channel.user_id, "reply_posted",
            f"Auto-replied to ★{review.rating} review from {review.reviewer_name or 'a customer'}",
            (reply_text or "")[:160],
            data={"review_id": review.review_id, "channel_id": channel.id},
            href="/dashboard/reviews",
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            logger.info(
                "review reply for %s already created by another worker; skipping",
                review.review_id,
            )
            stats["skipped"] += 1
            return
        try:
            await _enqueue_review_replied(db, channel, review, "posted")
        except Exception as e:
            logger.warning("review.replied enqueue failed for %s: %s", review.review_id, e)
    else:
        # Low rating: never auto-post — queue for human approval.
        _save_reply_row(
            db, failed_row, channel.id, review.review_id,
            review.rating, review.text, review.reviewer_name,
            reply_text, "pending_approval",
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            logger.info(
                "review reply for %s already created by another worker; skipping",
                review.review_id,
            )
            stats["skipped"] += 1
            return
        stats["queued"] += 1
        try:
            await _enqueue_review_replied(db, channel, review, "pending_approval")
        except Exception as e:
            logger.warning("review.replied enqueue failed for %s: %s", review.review_id, e)


def _make_review_client(
    *,
    access_token: str,
    refresh_token: str | None,
    expires_at,
    channel_id: str,
    db: AsyncSession,
) -> GoogleReviewsClient:
    """Build a client whose token persister writes to this task's session.

    The outer channel client keeps its own persister for the list/sweep reads.
    A per-review client must not write a refreshed token back through the
    channel's session: concurrent tasks committing on one session is exactly
    the race this split exists to remove. Refresh tokens are not rotated, so
    two tasks persisting the same new access token is harmless.
    """
    from .service import encrypt_token as _encrypt_token

    client = GoogleReviewsClient(access_token, refresh_token)
    client.set_known_expiry(expires_at)

    async def _persist(new_access_token: str, new_expires_at) -> None:
        row = await db.get(Channel, channel_id)
        if row is None:
            return
        row.access_token = _encrypt_token(new_access_token)
        row.token_expires_at = new_expires_at
        db.add(row)
        try:
            await db.commit()
        except Exception as e:
            logger.error("Failed to persist refreshed token for %s: %s", channel_id, e)
            await db.rollback()

    client.set_token_persister(_persist)
    return client


async def _process_reviews(
    db: AsyncSession,
    channel: Channel,
    config: AutoReplyConfig,
    *,
    reviews: list,
    stats: dict,
    access_token: str,
    refresh_token: str | None,
) -> None:
    """Run each fetched review through the pipeline with bounded concurrency.

    `_handle_fetched_review` is deliberately untouched: it commits, rolls back
    and takes advisory locks, so it must receive a session and a client owned
    by one task. This helper only owns the fan-out, the stats merge and the
    claim-renewal cadence.
    """
    semaphore = _review_semaphore()
    channel_id = channel.id
    config_id = config.id
    expires_at = channel.token_expires_at

    async def _one(review) -> dict:
        async with semaphore:
            task_stats = {key: 0 for key in stats}
            async with _review_session() as review_db:
                ch = await review_db.get(Channel, channel_id)
                cfg = await review_db.get(AutoReplyConfig, config_id)
                if ch is None or cfg is None:
                    logger.error(
                        "Review task lost its channel/config rows: channel=%s config=%s",
                        channel_id, config_id,
                    )
                    task_stats["errors"] += 1
                    return task_stats
                client = _make_review_client(
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expires_at=expires_at,
                    channel_id=channel_id,
                    db=review_db,
                )
                await _handle_fetched_review(review_db, ch, cfg, client, review, task_stats)
                return task_stats

    # Renew on a clock, not every N reviews: with concurrency, "10 reviews"
    # can finish in a second or take ten minutes. A third of the lease TTL
    # keeps the claim ours however slow the provider is. The channel session
    # is idle while the tasks run, so it is safe for this one writer.
    keep_claim = asyncio.create_task(_keep_claim_alive(db, config_id))
    try:
        results = await asyncio.gather(*[_one(r) for r in reviews], return_exceptions=True)
    finally:
        keep_claim.cancel()
        with suppress(asyncio.CancelledError):
            await keep_claim

    for review, result in zip(reviews, results):
        if isinstance(result, BaseException):
            # One bad review must not fail the channel pass; the claim and the
            # unique indexes make the next poll pick it up again safely.
            logger.error(
                "Review task failed for channel %s review %s: %r",
                channel_id, getattr(review, "review_id", "?"), result,
                exc_info=result if isinstance(result, Exception) else None,
            )
            stats["errors"] += 1
            continue
        for key, value in result.items():
            stats[key] += value


async def _keep_claim_alive(db: AsyncSession, config_id: str) -> None:
    """Renew the channel lease while a concurrent review batch is running."""
    while True:
        await asyncio.sleep(max(10, LOCK_SECONDS // 3))
        try:
            await _renew_channel_claim(db, config_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Review batch claim renewal failed for %s: %s", config_id, e)


async def process_channel(db: AsyncSession, channel: Channel, config: AutoReplyConfig) -> dict:
    """Poll one Google Reviews channel and auto-reply to new reviews."""
    stats = {"reviews": 0, "new": 0, "replied": 0, "queued": 0, "skipped": 0, "adopted": 0, "errors": 0}
    # Captured before any rollback: after rollback(), reading channel.id
    # triggers a lazy load that raises MissingGreenlet in a sync logging call.
    channel_id = channel.id

    mock_mode = settings.GOOGLE_REVIEWS_MOCK
    if mock_mode:
        logger.info(
            "Reviews poll: mock mode — skipping persistence for channel %s",
            channel.id,
        )
        return stats
    client = None

    access_token = decrypt_token(channel.access_token) if channel.access_token else None
    refresh_token = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access_token and not refresh_token:
        # A channel with no Google token is expected state (never connected,
        # or credentials cleared), not a failure — logging it at ERROR put
        # three identical lines in front of every real error, five minutes
        # apart, forever. Warn once per channel per process so a reconnect
        # problem stays visible without becoming the background noise.
        if channel.id not in _no_token_warned:
            _no_token_warned.add(channel.id)
            logger.warning(
                "Channel %s has no Google credentials stored; skipping its review poll",
                channel.id,
            )
        return stats

    client = GoogleReviewsClient(access_token or "", refresh_token)
    # Seed the client with stored expiry so it can refresh proactively
    # before the first API call (avoids the first request always hitting 401).
    client.set_known_expiry(channel.token_expires_at)
    # Register a persister so any refresh-driven token is encrypted + written
    # back to the DB row — subsequent worker passes won't re-refresh.
    from .service import encrypt_token as _encrypt_token

    async def _persist_token(new_access_token: str, new_expires_at) -> None:
        channel.access_token = _encrypt_token(new_access_token)
        channel.token_expires_at = new_expires_at
        db.add(channel)
        try:
            await db.commit()
        except Exception as e:
            logger.error("Failed to persist refreshed token for %s: %s", channel.id, e)
            await db.rollback()

    client.set_token_persister(_persist_token)

    try:
        account_id = channel.platform_user_id or ""
        # Location is stored in channel metadata: {"location_id": "..."}
        location_id = _channel_meta(channel).get("location_id", "")
        try:
            if not account_id or not location_id:
                # Fall back: list locations and use the first.
                locations = await client.list_locations(account_id) if account_id else []
                if not locations:
                    logger.warning("Channel %s: no account/location configured", channel.id)
                    return stats
                location_id = locations[0]["name"].split("/")[3]
            await _ensure_location_metadata(db, channel, client, location_id)
            if not _channel_meta(channel).get("reply_backfill_done"):
                try:
                    stats["adopted"] += await _backfill_existing_replies(
                        db, channel, config, client, account_id, location_id
                    )
                except Exception as e:
                    # A failed backfill is retried next poll; it must not stop
                    # normal review polling. Roll back first: the session may
                    # be poisoned by the failed flush, and the next query would
                    # raise PendingRollbackError instead of the real error.
                    await db.rollback()
                    # rollback() expires the channel; reload it so the
                    # permanent-error branch below can still mark it expired.
                    try:
                        await db.refresh(channel)
                        await db.refresh(config)
                    except Exception:
                        logger.exception(
                            "Could not reload channel %s after a failed backfill",
                            channel_id,
                        )
                    logger.warning(
                        "reply backfill failed for channel %s: %s", channel_id, e
                    )
            reviews = await client.list_reviews(
                account_id, location_id,
                updated_after=_fetch_cursor(config.last_polled_at),
            )
        except GoogleReviewsError as e:
            # Classify before condemning the channel. Only a dead grant means
            # "reconnect"; a removed location means "this listing is gone".
            if e.status_code in TOKEN_DEAD_STATUSES:
                await _mark_channel_expired(db, channel, str(e))
                await db.commit()
            elif e.status_code in LOCATION_GONE_STATUSES:
                await _mark_location_removed(db, channel, str(e))
                await db.commit()
            elif e.status_code in PERMISSION_DENIED_STATUSES:
                # Ambiguous: quota, a disabled API or permission propagation
                # all land here. Only a sustained run of them means the grant
                # itself is gone, so a single 403 backs off instead of
                # permanently killing a working channel.
                prior = int(_channel_health(channel).get("consecutive_failures", 0) or 0)
                if prior + 1 >= PERMISSION_FAILURES_BEFORE_EXPIRED:
                    await _mark_channel_expired(db, channel, str(e))
                    await db.commit()
            # Tell the tenant the sync broke (Syncs tab). Backoff and the
            # health machinery throttle how often this can fire; a
            # notification must never mask the original error, so re-raise
            # regardless of whether the insert succeeded.
            await notify(
                db, channel.user_id, "sync_failed",
                "Google review sync failed",
                str(e)[:300],
                data={"error": f"google_{e.status_code}"},
                href="/dashboard/reviews",
            )
            raise

        await _mark_reviews_seen(db, channel, reviews)

        # Reviews are handled concurrently in one bounded batch. Claim renewal
        # moves to a timer inside _process_reviews: with concurrency, "10
        # reviews" is not a meaningful duration. The unique index on
        # (channel_id, review_id) remains the backstop if a lease ever lapses.
        await _process_reviews(
            db, channel, config,
            reviews=reviews, stats=stats,
            access_token=access_token, refresh_token=refresh_token,
        )

        # A complete sweep is intentionally rare: the normal poll is
        # incremental, so removal detection needs one full read per day.
        # The same read is the heal pass: reviews the incremental cursor
        # skipped (Google list lag outrunning the overlap window, a pass
        # that failed before the cursor-advance fix, a push we never
        # received) have no inbox row — importing them here bounds the
        # miss to one sweep interval instead of forever.
        meta = _channel_meta(channel)
        last_sweep = meta.get("removal_sweep_at")
        try:
            last_sweep_at = (
                datetime.fromisoformat(last_sweep) if last_sweep else None
            )
        except (TypeError, ValueError):
            last_sweep_at = None
        now = datetime.now(timezone.utc)
        if last_sweep_at is None or (now - last_sweep_at) > timedelta(hours=24):
            try:
                all_reviews = await client.list_reviews(account_id, location_id)
                seen_ids = {r.review_id for r in all_reviews}

                # Heal: a review with no inbox mirror was never processed.
                # Push the unseen ones through the same pipeline as live
                # reviews — every stage is idempotent, so a race with the
                # incremental path dedups harmlessly.
                fetched_ids = [r.review_id[:200] for r in all_reviews]
                known_ids: set[str] = set()
                for start in range(0, len(fetched_ids), 200):
                    chunk = fetched_ids[start:start + 200]
                    known = await db.execute(
                        select(ChannelMessage.platform_message_id).where(
                            ChannelMessage.platform_message_id.in_(chunk)
                        )
                    )
                    known_ids.update(k for (k,) in known.all())
                unseen = [
                    r for r in all_reviews if r.review_id[:200] not in known_ids
                ][:SWEEP_HEAL_BATCH]
                # Same bounded fan-out as the incremental path; the sweep is
                # capped at SWEEP_HEAL_BATCH so this cannot run unbounded.
                await _process_reviews(
                    db, channel, config,
                    reviews=unseen, stats=stats,
                    access_token=access_token, refresh_token=refresh_token,
                )
                if unseen:
                    logger.info(
                        "Sweep healed %d missed review(s) for channel %s",
                        len(unseen), channel.id,
                    )

                from .review_removal import mark_removed_reviews

                removed = await mark_removed_reviews(
                    db, channel, channel.user_id, seen_ids
                )
                meta["removal_sweep_at"] = now.isoformat()
                channel.metadata_json = json.dumps(meta)
                await db.commit()
                if removed:
                    logger.info(
                        "Removal sweep marked %d review(s) for channel %s",
                        len(removed), channel.id,
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Removal sweep failed for channel %s: %s", channel.id, e
                )

        # Sync activity for the Notifications page: only a pass that
        # actually imported something new announces itself — the steady
        # 60s "nothing new" heartbeat would be 1440 bells a day per
        # channel. Healed sweep reviews count too: they are imports.
        if stats["new"]:
            listing = channel.display_name or location_id
            await notify(
                db, channel.user_id, "sync_completed",
                f"{stats['new']} new review{'s' if stats['new'] != 1 else ''} synced from Google",
                None,
                data={"new_reviews": stats["new"], "listing": listing},
                href="/dashboard/reviews",
            )

        # Google discontinued the My Business Q&A API on 2025-11-03. There
        # is no replacement; every native call now returns 404. Keep any
        # previously stored questions read-only and never poll Google again.
        # (`_store_question_answer` / `_qa_due` remain for the historical
        # tests and for imported rows, but the worker no longer calls them.)

        return stats
    finally:
        if client:
            await client.close()


_POLL_CONCURRENCY = 5


def _channel_poll_jitter(channel_id: str) -> int:
    """Stable 0..JITTER offset per channel id.

    Deterministic (same channel always gets the same offset) so the spread is
    even across runs and restarts, and a channel never drifts into a thundering
    herd with the rest.
    """
    import zlib

    max_jitter = max(0, settings.GOOGLE_REVIEWS_POLL_JITTER_SECONDS)
    return zlib.crc32(channel_id.encode("utf-8")) % (max_jitter + 1)


async def _poll_one_channel(
    channel_id: str,
    config_id: str,
    semaphore: asyncio.Semaphore,
) -> dict:
    """Poll one channel: claim → check backoff → process → release.

    Each channel gets its own DB session so concurrent polls don't share
    a transaction. The semaphore caps concurrent in-flight API calls to
    Google so we don't overwhelm the endpoint.
    """
    from ...database import async_session

    stats = {"channels": 0, "reviews": 0, "new": 0, "replied": 0, "queued": 0, "skipped": 0, "adopted": 0, "errors": 0}

    async with semaphore:
        async with async_session() as session:
            channel = await session.get(Channel, channel_id)
            config = await session.get(AutoReplyConfig, config_id)

            if channel is None or config is None:
                return stats

            if not await _claim_channel(session, config.id, config.last_polled_at):
                return stats  # another instance has it

            channel_id = channel.id
            config_id = config.id
            try:
                now = datetime.now(timezone.utc)

                # Channel health backoff: a channel Google is rate-limiting
                # gets breathing room instead of being retried every poll.
                if _is_in_health_backoff(channel, now):
                    logger.info(
                        "Channel %s in health backoff — skipping this poll pass",
                        channel.id,
                    )
                    await _release_channel(session, config.id)
                    return stats

                stats["channels"] += 1
                try:
                    channel_stats = await process_channel(session, channel, config)
                    for k in ("reviews", "new", "replied", "queued", "skipped", "adopted", "errors"):
                        stats[k] += channel_stats[k]
                except Exception as e:
                    # Clean the failed transaction before touching the model
                    # again. Without this, every access to channel.* raises
                    # PendingRollbackError and hides the original failure.
                    await session.rollback()
                    logger.error("Poll failed for channel %s: %s", channel_id, e)
                    stats["errors"] += 1
                    try:
                        # The failed transaction may have detached `channel`
                        # (refresh() then raises "not persistent within this
                        # Session"). Re-read it by id to get a live instance.
                        channel = await session.get(Channel, channel_id)
                        if channel is not None:
                            await _update_channel_health(
                                session, channel, False, type(e).__name__
                            )
                    except Exception:
                        logger.exception(
                            "Channel health update failed for %s", channel_id
                        )
                else:
                    await _update_channel_health(session, channel, True)
                    await _mark_polled(session, config.id)
            finally:
                try:
                    await _release_channel(session, config_id)
                except Exception:
                    # A poisoned session must not leave the channel claimed
                    # until the lock expires: roll back and release again.
                    await session.rollback()
                    try:
                        await _release_channel(session, config_id)
                    except Exception:
                        logger.exception("Could not release channel %s", channel_id)

    return stats


async def poll_once(*, channel_ids: set[str] | None = None) -> dict:
    """One polling pass over due Google Reviews channels. Returns totals.

    Channels are polled concurrently (bounded by _POLL_CONCURRENCY) instead
    of serially, so a slow Google response on one channel doesn't block
    all the others.

    ``channel_ids`` is the scope, and it is not optional by accident:
    ``None`` means the whole fleet and belongs to the background worker
    alone. A set restricts the pass to exactly those channels, which is what
    the tenant-facing manual trigger must pass — it previously called this
    with no argument, polling every tenant and returning their counts.
    An empty set is a valid no-op and polls nothing.
    """
    from ...database import async_session

    totals = {"channels": 0, "reviews": 0, "new": 0, "replied": 0, "queued": 0, "skipped": 0, "adopted": 0, "errors": 0}
    now = datetime.now(timezone.utc)
    due_before = now - timedelta(seconds=settings.GOOGLE_REVIEWS_POLL_INTERVAL_SECONDS)

    async with async_session() as db:
        stmt = (
            select(Channel, AutoReplyConfig)
            .join(AutoReplyConfig, AutoReplyConfig.channel_id == Channel.id)
            .where(
                Channel.platform == "google_reviews",
                Channel.status == "active",
                # No `enabled` filter: the engine always generates and
                # queues. Auto Pilot alone decides auto-post vs approval.
                (AutoReplyConfig.last_polled_at.is_(None))
                | (AutoReplyConfig.last_polled_at < due_before),
            )
        )
        if channel_ids is not None:
            # Applied in SQL rather than after the fact so an unscoped row can
            # never reach the poll loop, whatever else the query returns.
            stmt = stmt.where(Channel.id.in_(channel_ids))
        rows = (await db.execute(stmt)).all()

    # Per-channel jitter: each channel's effective interval is the base plus a
    # stable 0..JITTER offset derived from its id, so 500 listings never all
    # hit Google in the same second. The SQL above already narrowed to the
    # base window; this final filter applies each channel's own deadline.
    selected = []
    for ch, cfg in rows:
        deadline = now - timedelta(
            seconds=(
                settings.GOOGLE_REVIEWS_POLL_INTERVAL_SECONDS
                + _channel_poll_jitter(str(ch.id))
            )
        )
        if cfg.last_polled_at is None or cfg.last_polled_at < deadline:
            selected.append((str(ch.id), str(cfg.id)))

    channel_configs = selected

    semaphore = asyncio.Semaphore(_POLL_CONCURRENCY)

    results = await asyncio.gather(
        *[
            _poll_one_channel(ch_id, cfg_id, semaphore)
            for ch_id, cfg_id in channel_configs
        ],
        return_exceptions=True,
    )

    for (ch_id, _cfg_id), result in zip(channel_configs, results):
        if isinstance(result, Exception):
            # Name the channel and keep the traceback: a bare "'channels'" told
            # nobody which channel broke or where, and the pass moved on.
            logger.error("Poll task failed for channel %s: %r", ch_id, result, exc_info=result)
            totals["errors"] += 1
        else:
            for k in ("channels", "reviews", "new", "replied", "queued", "skipped", "adopted", "errors"):
                totals[k] += result[k]

    return totals


async def run_google_reviews_worker() -> None:
    """Background loop started from app lifespan."""
    while True:
        try:
            totals = await poll_once()
            if totals["reviews"] or totals["errors"]:
                logger.info("Google reviews poll: %s", totals)
        except Exception as e:
            logger.error("Google reviews poll pass failed: %s", e)
        await asyncio.sleep(max(30, settings.GOOGLE_REVIEWS_POLL_INTERVAL_SECONDS))

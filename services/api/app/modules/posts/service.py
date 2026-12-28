"""Posts service: CRUD + native Google Business Profile publishing.

Sayvors is the schedule of record. Publishing creates a GBP `localPost`
right away (publish now) or when its time comes (background worker over due
scheduled rows). One row is one post; editing/deleting updates our copy, and
the Google-side copy follows its own lifecycle.
"""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..jobs.models import Job
from ..notifications.service import notify
from .models import LocationPost

logger = logging.getLogger(__name__)

PUBLISHABLE_FROM = ("draft", "scheduled", "failed")

# Scheduling primitives live in one place (app.modules.scheduling) and are
# re-exported here under their historic names so callers and tests don't
# churn. Same behavior, single implementation.
from ..scheduling import (
    MAX_PUBLISH_ATTEMPTS,
    is_postgres as _is_postgres,
    provider_post_id as _google_post_id,
    release_lock,
    retry_delay as _retry_delay,
    take_lock,
)

# Safety cap per worker pass (API quotas + bounded pass duration).
MAX_PER_PASS = 50

# Per-post advisory locks: publishing is NOT idempotent (double call =
# double Google post), so the same post never publishes twice at once —
# across workers, manual clicks, and the background loop. Different posts
# proceed in parallel.
_POST_LOCK_PREFIX = "sayvors:post-publish:"


async def _acquire_post_lock(db: AsyncSession, post_id: str) -> bool:
    """Blocking take. Trivially held where Postgres locks don't exist."""
    return await take_lock(db, True, _POST_LOCK_PREFIX, post_id)


async def _try_post_lock(db: AsyncSession, post_id: str) -> bool:
    """Non-blocking take for worker passes: miss means SKIP, not wait."""
    return await take_lock(db, False, _POST_LOCK_PREFIX, post_id)


async def _release_post_lock(db: AsyncSession, post_id: str) -> None:
    await release_lock(db, _POST_LOCK_PREFIX, post_id)


def _serialize(p: LocationPost) -> dict:
    return {
        "id": p.id,
        "listing_id": p.listing_id,
        "location_name": p.location_name,
        "business_name": p.business_name,
        "title": p.title,
        "post_type": p.post_type,
        "description": p.description,
        "tags": list(p.tags or []),
        "keywords": list(p.keywords or []),
        "image_urls": list(p.image_urls or []),
        "cta_type": p.cta_type,
        "cta_url": p.cta_url,
        "status": p.status,
        "scheduled_on": p.scheduled_on.isoformat() if p.scheduled_on else None,
        "published_at": p.published_at.isoformat() if p.published_at else None,
        "delete_at": p.delete_at.isoformat() if p.delete_at else None,
        "end_date": p.end_date.isoformat() if p.end_date else None,
        "start_date": p.start_date.isoformat() if p.start_date else None,
        "coupon_code": p.coupon_code,
        "terms_conditions": p.terms_conditions,
        "google_post_id": p.google_post_id,
        "views": p.views,
        "cta_clicks": p.cta_clicks,
        "metrics_synced_at": p.metrics_synced_at.isoformat() if p.metrics_synced_at else None,
        "error": p.error,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


async def _owned_post(db: AsyncSession, user_id: str, post_id: str) -> LocationPost | None:
    result = await db.execute(
        select(LocationPost).where(
            LocationPost.id == post_id,
            LocationPost.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def _require_google_channel(db: AsyncSession, user_id: str, listing_id: str):
    """Posts publish to a connected native Google location only."""
    from ..locations.service import channel_for_listing

    channel = await channel_for_listing(
        db, user_id, listing_id, statuses=("active", "expired")
    )
    if channel is None:
        raise ValueError(
            "Connect that Google location in Channels before publishing posts."
        )
    return channel


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Bad datetime: {value}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _validate_delete_at(delete_at: datetime | None, scheduled_on: datetime | None) -> None:
    """Auto-deletion must be in the future — and after the scheduled
    publish when both are set (deleting before publishing is nonsense)."""
    if delete_at is None:
        return
    if delete_at <= datetime.now(timezone.utc):
        raise ValueError("delete_at must be in the future.")
    if scheduled_on is not None and delete_at <= scheduled_on:
        raise ValueError("delete_at must be after the scheduled publish time.")


def _google_caption(description: str | None, terms: str | None = None) -> str:
    """The post summary Google shows. Offer terms are sent in Google's
    dedicated `termsConditions` field, not concatenated into the summary."""
    return (description or "").strip()


def _effective_end_date(post: LocationPost) -> datetime | None:
    """Google-side removal for dated posts: an event/offer ends when its
    end date passes — Google takes it down itself. When the merchant set a
    scheduled deletion but no explicit end, the deletion time doubles as
    the end date, so the Google copy actually disappears too (updates
    ignore end dates on Google's side, so this only affects event/offer)."""
    if post.end_date is not None:
        return post.end_date
    if post.post_type in ("event", "offer") and post.delete_at is not None:
        return post.delete_at
    return None


async def list_posts(
    db: AsyncSession, user_id: str, listing_id: str | None = None
) -> list[dict]:
    from ..locations.service import disconnected_listing_ids

    filters = [LocationPost.user_id == user_id]
    hidden = await disconnected_listing_ids(db, user_id)
    if hidden:
        filters.append(LocationPost.listing_id.notin_(hidden))
    if listing_id:
        filters.append(LocationPost.listing_id == listing_id)
    rows = (
        await db.execute(
            select(LocationPost).where(*filters).order_by(LocationPost.created_at.desc()).limit(200)
        )
    ).scalars().all()
    return [_serialize(p) for p in rows]


async def post_stats(db: AsyncSession, user_id: str) -> dict:
    """Accurate per-status counts for the dashboard glance card.

    The list endpoint caps at the newest 200 rows, so it cannot back a
    counter. This runs one grouped COUNT over the same tenant + hidden-listing
    filter, so the totals always match what the feed shows.
    """
    from ..locations.service import disconnected_listing_ids

    filters = [LocationPost.user_id == user_id]
    hidden = await disconnected_listing_ids(db, user_id)
    if hidden:
        filters.append(LocationPost.listing_id.notin_(hidden))
    rows = (
        await db.execute(
            select(LocationPost.status, func.count())
            .where(*filters)
            .group_by(LocationPost.status)
        )
    ).all()
    counts = {
        "total": 0,
        "published": 0,
        "scheduled": 0,
        "draft": 0,
        "failed": 0,
        "archived": 0,
    }
    for status, n in rows:
        if status in counts:
            counts[status] = n
        counts["total"] += n
    return counts


async def create_post(db: AsyncSession, user_id: str, data: dict) -> dict:
    action = data.get("action", "publish")
    scheduled_on = _parse_dt(data.get("scheduled_on"))
    if action == "schedule" and scheduled_on is None:
        raise ValueError("scheduled_on is required to schedule a post.")
    if action == "schedule" and scheduled_on <= datetime.now(timezone.utc):  # type: ignore[operator]
        raise ValueError("scheduled_on must be in the future.")
    delete_at = _parse_dt(data.get("delete_at"))
    _validate_delete_at(delete_at, scheduled_on)
    end_date = _parse_dt(data.get("end_date"))
    start_date = _parse_dt(data.get("start_date"))
    post_type = data.get("post_type", "update")
    if post_type not in ("update", "event", "offer"):
        raise ValueError("post_type must be update, event or offer.")
    if post_type == "event" and start_date is None:
        raise ValueError("Events need a start date — Google requires it.")
    if post_type == "offer":
        if start_date is None or end_date is None:
            raise ValueError("Offers need both start and end dates — Google requires a complete offer schedule.")
        if end_date <= start_date:
            raise ValueError("Offer end date must be after its start date.")

    post = LocationPost(
        id=str(uuid.uuid4()),
        user_id=user_id,
        listing_id=data["listing_id"],
        location_name=(data.get("location_name") or "")[:255],
        business_name=(data.get("business_name") or "Sayvors")[:255],
        title=(data.get("title") or "")[:500],
        post_type=post_type,
        description=(data.get("description") or "")[:1500],
        tags=[str(t)[:80] for t in data.get("tags", [])][:20],
        keywords=[str(k)[:80] for k in data.get("keywords", [])][:20],
        image_urls=[str(u)[:2000] for u in data.get("image_urls", [])][:5],
        cta_type=data.get("cta_type"),
        cta_url=data.get("cta_url"),
        status="scheduled" if action == "schedule" else "draft",
        scheduled_on=scheduled_on,
        delete_at=delete_at,
        end_date=end_date,
        start_date=start_date,
        coupon_code=(str(data.get("coupon_code") or "")[:64] or None),
        terms_conditions=(str(data.get("terms_conditions") or "")[:2000] or None),
    )
    db.add(post)
    await db.flush()

    if action == "publish":
        return await publish_post(db, user_id, post.id)
    if action == "schedule":
        when = scheduled_on.strftime("%b %d, %H:%M") if scheduled_on else "soon"
        await notify(
            db, user_id, "post_scheduled",
            f"Post scheduled — {post.title or 'Untitled'}",
            f"Publishes {when}.",
            data={"post_id": post.id, "listing_id": post.listing_id},
            href="/dashboard/posts",
        )
    await db.commit()
    await db.refresh(post)
    return {"post": _serialize(post), "google_published": False, "images_sent": 0, "images_skipped": 0}


async def update_post(
    db: AsyncSession, user_id: str, post_id: str, data: dict
) -> dict:
    post = await _owned_post(db, user_id, post_id)
    if post is None:
        raise ValueError("Post not found.")
    if post.status == "published":
        raise ValueError("Published posts live on Google now — archive instead of editing.")

    for field in ("location_name", "business_name", "title", "description", "cta_type", "cta_url"):
        if data.get(field) is not None:
            setattr(post, field, data[field])
    for field in ("tags", "keywords", "image_urls"):
        if data.get(field) is not None:
            setattr(post, field, list(data[field]))
    if "coupon_code" in data:
        post.coupon_code = (str(data.get("coupon_code") or "")[:64] or None)
    if "terms_conditions" in data:
        post.terms_conditions = (str(data.get("terms_conditions") or "")[:2000] or None)
    if "start_date" in data:
        post.start_date = _parse_dt(data.get("start_date"))
    if data.get("post_type") in ("update", "event", "offer"):
        post.post_type = data["post_type"]
        if post.post_type == "event" and post.start_date is None:
            raise ValueError("Events need a start date — Google requires it.")

    # delete_at: explicit null cancels, absent key leaves untouched
    # (router passes exclude_unset).
    if "delete_at" in data:
        post.delete_at = _parse_dt(data.get("delete_at"))
    if "end_date" in data:
        post.end_date = _parse_dt(data.get("end_date"))

    if post.post_type == "offer":
        if post.start_date is None or post.end_date is None:
            raise ValueError("Offers need both start and end dates — Google requires a complete offer schedule.")
        if post.end_date <= post.start_date:
            raise ValueError("Offer end date must be after its start date.")

    new_status = data.get("status")
    if new_status is not None and new_status != post.status:
        if new_status == "published" and post.status in PUBLISHABLE_FROM:
            # Publish now (scheduled/draft/failed -> Google).
            await db.flush()
            return await publish_post(db, user_id, post.id)
        if new_status == "published":
            # Restore an archived record: it already went live on Google
            # once, so flip the flag without re-pushing.
            post.status = "published"
        elif new_status in ("draft", "scheduled", "archived"):
            post.status = new_status
            if new_status == "scheduled":
                post.scheduled_on = _parse_dt(data.get("scheduled_on")) or post.scheduled_on
                if post.scheduled_on is None:
                    raise ValueError("scheduled_on is required to schedule a post.")
        else:
            raise ValueError(f"Cannot transition to {new_status}.")
    if "delete_at" in data or "scheduled_on" in data:
        _validate_delete_at(post.delete_at, post.scheduled_on)
    post.error = None
    await db.commit()
    await db.refresh(post)
    return {"post": _serialize(post), "google_published": False, "images_sent": 0, "images_skipped": 0}


async def delete_post(db: AsyncSession, user_id: str, post_id: str) -> None:
    post = await _owned_post(db, user_id, post_id)
    if post is None:
        raise ValueError("Post not found.")
    await db.delete(post)
    await db.commit()


# ── Editing posts that already live on Google ─────────────────────────────
#
# Posts imported from Google (or published by Sayvors) carry a
# ``google_post_id``. Google lets the text, button and event/offer window of a
# live local post be changed in place via ``localPosts.patch``; the Sayvors
# row is then a mirror of that remote post.

def _google_patch_fields(post: LocationPost, data: dict) -> dict:
    """Map the editable Sayvors fields onto Google LocalPost PATCH fields.

    Uses the same builders as the create path so a post made at publish time
    and one edited later always take the same shape. ``None`` for a field
    means "clear it" (Google reads a JSON null as a removal).
    """
    from ..channels.meta.providers.google_post_fields import (
        build_summary,
        call_to_action_block,
        event_block,
        resolve_event_title,
        offer_block,
        resolve_window,
    )

    def pick(field: str, current):
        return data[field] if field in data else current

    caption = pick("title", post.title)
    description = pick("description", post.description)
    cta_type = pick("cta_type", post.cta_type)
    cta_url = pick("cta_url", post.cta_url)

    fields: dict = {}
    summary = build_summary(caption, description)
    if summary:
        fields["summary"] = summary

    if post.post_type == "offer":
        # An offer's link is its redeem URL; Google gives an offer no button.
        fields["offer"] = offer_block(
            pick("terms_conditions", post.terms_conditions),
            pick("coupon_code", post.coupon_code),
            cta_url,
        )
    else:
        fields["callToAction"] = call_to_action_block(cta_type, cta_url)

    if post.post_type in ("event", "offer"):
        start = pick("start_date", post.start_date)
        end = pick("end_date", post.end_date)
        if start is not None:
            begin, finish = resolve_window(
                _as_datetime(start), _as_datetime(end), datetime.now(timezone.utc)
            )
            fields["event"] = event_block(
                resolve_event_title(post.title, caption, description), begin, finish
            )
    return fields


def _as_datetime(value) -> datetime | None:
    """An aware UTC datetime from a stored value.

    SQLite (the test DB) drops timezone info from ``DateTime(timezone=True)``,
    so a value read back can be naive; normalise it rather than comparing
    naive to aware and raising.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return _parse_dt(str(value))


async def _google_publisher_for(db: AsyncSession, user_id: str, listing_id: str):
    """Build a Google publisher bound to the listing's connected channel."""
    from ..channels.meta.providers.google_publish import GoogleBusinessPublisher
    from ..channels.service import decrypt_token, encrypt_token

    channel = await _require_google_channel(db, user_id, listing_id)
    access = decrypt_token(channel.access_token) if channel.access_token else None
    refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access and not refresh:
        raise ValueError("Reconnect Google in Channels before editing posts.")

    publisher = GoogleBusinessPublisher(access or "", refresh)
    publisher.set_known_expiry(channel.token_expires_at)

    async def _persist(new_access: str, new_expires) -> None:
        channel.access_token = encrypt_token(new_access)
        channel.token_expires_at = new_expires
        db.add(channel)
        try:
            await db.commit()
        except Exception as e:  # noqa: BLE001 — token write must not break the edit
            await db.rollback()
            logger.error("Failed to persist refreshed Google token: %s", e)

    publisher.set_token_persister(_persist)
    return publisher


async def update_google_post(
    db: AsyncSession, user_id: str, post_id: str, data: dict
) -> dict:
    """Edit a post that lives on Google and mirror the change locally.

    Raises ValueError for a post that is not on Google; RuntimeError when
    Google refuses the change (surfaced as a 502 with a safe message).
    """
    post = await _owned_post(db, user_id, post_id)
    if post is None:
        raise ValueError("Post not found.")
    if not post.google_post_id:
        raise ValueError("This post is not on Google.")

    fields = _google_patch_fields(post, data)
    if not fields:
        return {"post": _serialize(post), "google_published": False}

    publisher = await _google_publisher_for(db, user_id, post.listing_id)
    try:
        response = await publisher.update_post(post.google_post_id, fields)
    except Exception as e:  # noqa: BLE001 — Google refusal, surfaced by the router
        await db.rollback()
        raise RuntimeError(f"Google update failed: {e}") from e
    finally:
        await publisher.close()

    for field in (
        "title", "description", "cta_type", "cta_url",
        "start_date", "end_date", "coupon_code", "terms_conditions",
    ):
        if field in data and data[field] is not None:
            value = data[field]
            if field in ("start_date", "end_date"):
                value = _parse_dt(value)
            setattr(post, field, value)
    post.google_response = response
    post.error = None
    await db.commit()
    await db.refresh(post)
    return {"post": _serialize(post), "google_published": True}


async def delete_google_post(db: AsyncSession, user_id: str, post_id: str) -> None:
    """Remove a post from Google, then drop the local mirror row."""
    post = await _owned_post(db, user_id, post_id)
    if post is None:
        raise ValueError("Post not found.")
    if not post.google_post_id:
        raise ValueError("This post is not on Google.")

    publisher = await _google_publisher_for(db, user_id, post.listing_id)
    try:
        await publisher.delete_post("", post.google_post_id)
    except Exception as e:  # noqa: BLE001
        await db.rollback()
        raise RuntimeError(f"Google delete failed: {e}") from e
    finally:
        await publisher.close()

    await db.delete(post)
    await db.commit()


async def publish_post(
    db: AsyncSession, user_id: str, post_id: str, notify_user: bool = True
) -> dict:
    """Publish one post natively to Google right now.

    Publishing is NOT idempotent (a double call posts twice on Google), so
    the post's advisory lock is held for the whole call: manual clicks, the
    background loop, and racing workers serialize per post while different
    posts proceed in parallel. notify_user=False lets batch callers (worker)
    emit one summary instead of a row per post.
    """
    locked = await _acquire_post_lock(db, post_id)
    try:
        return await _publish_post_inner(db, user_id, post_id, notify_user)
    finally:
        if locked:
            await _release_post_lock(db, post_id)


def _google_timezone(channel) -> str:
    """Per-location IANA timezone, falling back to the deployment default."""
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    value = str(meta.get("timezone") or "").strip() if isinstance(meta, dict) else ""
    if value:
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(value)
            return value
        except Exception:
            logger.warning("Ignoring invalid stored location timezone: %s", value[:64])
    return settings.GOOGLE_POST_TIMEZONE


async def _publish_post_inner(
    db: AsyncSession, user_id: str, post_id: str, notify_user: bool = True
) -> dict:
    from ..channels.meta.providers.google_publish import GoogleBusinessPublisher
    from ..channels.service import decrypt_token, encrypt_token
    from ..locations.service import listing_id_of

    post = await _owned_post(db, user_id, post_id)
    if post is None:
        raise ValueError("Post not found.")
    if post.status not in PUBLISHABLE_FROM:
        raise ValueError(f"Cannot publish a {post.status} post.")
    channel = await _require_google_channel(db, user_id, post.listing_id)
    if channel.status != "active":
        raise ValueError(
            "Google connection expired — reconnect Google before publishing."
        )

    sent = [u for u in (post.image_urls or []) if u.startswith("http")]
    skipped = len(post.image_urls or []) - len(sent)
    effective_end = _effective_end_date(post)

    access = decrypt_token(channel.access_token) if channel.access_token else None
    refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access and not refresh:
        raise ValueError("Reconnect Google in Channels before publishing posts.")

    publisher = GoogleBusinessPublisher(access or "", refresh)
    publisher.set_known_expiry(channel.token_expires_at)

    async def _persist(new_access: str, new_expires) -> None:
        channel.access_token = encrypt_token(new_access)
        channel.token_expires_at = new_expires
        await db.commit()

    publisher.set_token_persister(_persist)
    try:
        response = await publisher.publish_post(
            "",
            listing_id_of(channel),
            post.post_type,
            sent[0] if sent else None,
            "image",
            _google_caption(post.description, post.terms_conditions),
            post.description or "",
            # Our scheduler owns timing: the worker calls this only when the
            # post is due, so Google must publish immediately.
            None,
            account_id=channel.platform_user_id,
            media_urls=sent,
            cta_type=post.cta_type,
            cta_url=post.cta_url,
            start_date=post.start_date.isoformat() if post.start_date else None,
            end_date=effective_end.isoformat() if effective_end else None,
            coupon_code=post.coupon_code,
            terms_conditions=post.terms_conditions,
            tenant_id=user_id,
            event_title=post.title or None,
            timezone_name=_google_timezone(channel),
        )
    except Exception as e:
        _register_publish_failure(post, str(e)[:500])
        if notify_user and post.status == "failed":
            # Parked (not merely retrying): this needs the human.
            await notify(
                db, user_id, "post_failed",
                f"Post failed to publish — {post.title or 'Untitled'}",
                (post.error or "")[:160],
                data={"post_id": post.id, "listing_id": post.listing_id},
                href="/dashboard/posts",
            )
        await db.commit()
        raise RuntimeError(f"Google publish failed: {e}")
    finally:
        await publisher.close()

    post.status = "published"
    post.published_at = datetime.now(timezone.utc)
    post.error = None
    post.attempts = 0
    post.next_retry_at = None
    post.google_response = response
    google_id = _google_post_id(response)
    if google_id:
        post.google_post_id = google_id
    if notify_user:
        await notify(
            db, user_id, "post_published",
            f"Published to Google — {post.title or 'Untitled'}",
            (post.description or "")[:160] or None,
            data={"post_id": post.id, "listing_id": post.listing_id},
            href="/dashboard/posts",
        )
    await db.commit()
    await db.refresh(post)
    return {
        "post": _serialize(post),
        "google_published": True,
        "images_sent": len(sent),
        "images_skipped": skipped,
    }


async def submit_publish_job(
    db: AsyncSession, tenant_id: str, post_id: str
) -> Job:
    """Submit a post.publish job instead of publishing inline.

    Returns the Job row. The caller commits the session. The handler
    does the actual publishing in the publishing lane.
    """
    from ...modules.jobs.service import submit_job
    from ...modules.jobs.types import JobType

    post = await _owned_post(db, tenant_id, post_id)
    if post is None:
        raise ValueError("Post not found")
    if post.status not in PUBLISHABLE_FROM:
        raise ValueError(f"Cannot publish a {post.status} post.")

    payload = {
        "post_id": post.id,
        "tenant_id": tenant_id,
        "listing_id": post.listing_id,
        "title": post.title,
        "content": post.content,
        "media_url": post.media_url,
        "scheduled_at": post.scheduled_on.isoformat() if post.scheduled_on else None,
    }

    job = await submit_job(
        db,
        tenant_id=tenant_id,
        job_type=JobType.post_publish.value,
        payload=payload,
        lane="publishing",
        priority=40,
        max_attempts=5,
        subject_type="location_post",
        subject_id=post.id,
        lane_key=str(post.listing_id or post.id),
    )

    post.status = "scheduled"
    db.add(post)

    return job

def _register_publish_failure(post: LocationPost, error: str) -> None:
    """Retry-then-park: stay scheduled with backoff until MAX_PUBLISH_ATTEMPTS,
    then park as failed for the manual Retry button. Non-scheduled rows
    (manual draft publishes) park immediately — the UI already shows the
    error and offers Retry."""
    post.error = error
    post.attempts = (post.attempts or 0) + 1
    if post.status == "scheduled" and post.attempts < MAX_PUBLISH_ATTEMPTS:
        post.next_retry_at = datetime.now(timezone.utc) + _retry_delay(post.attempts)
    else:
        post.status = "failed"
        post.next_retry_at = None


async def publish_due(db: AsyncSession) -> dict:
    """Publish due scheduled posts across all users. Returns counts.

    Due = publish time passed AND (never tried OR retry time passed).
    Each post is try-locked: a parallel worker or manual click holding it
    means SKIP, not wait — publishing twice on Google is the one outcome
    that must never happen.
    """
    now = datetime.now(timezone.utc)
    rows = (
        await db.execute(
            select(LocationPost)
            .where(
                LocationPost.status == "scheduled",
                LocationPost.scheduled_on.is_not(None),
                LocationPost.scheduled_on <= now,
                (LocationPost.next_retry_at.is_(None))
                | (LocationPost.next_retry_at <= now),
            )
            .order_by(LocationPost.scheduled_on)
            .limit(MAX_PER_PASS)
        )
    ).scalars().all()
    totals = {
        "checked": len(rows), "published": 0, "failed": 0,
        "retried": 0, "skipped": 0, "errors": [],
    }
    # Snapshot ids before the loop: a failure path rolls the session back,
    # which expires ORM instances; reading attributes off later rows then
    # raises MissingGreenlet.
    targets = [(post.id, post.user_id) for post in rows]
    per_user: dict[str, dict[str, int]] = {}
    for post_id, user_id in targets:
        held = await _try_post_lock(db, post_id)
        if not held:
            totals["skipped"] += 1
            continue
        try:
            await publish_post(db, user_id, post_id, notify_user=False)
            totals["published"] += 1
            per_user.setdefault(user_id, {"published": 0, "failed": 0})
            per_user[user_id]["published"] += 1
        except Exception as e:
            fresh = await _owned_post(db, user_id, post_id)
            if fresh is not None and fresh.status == "scheduled":
                totals["retried"] += 1
            else:
                totals["failed"] += 1
                per_user.setdefault(user_id, {"published": 0, "failed": 0})
                per_user[user_id]["failed"] += 1
            totals["errors"].append(f"{post_id[:8]}: {str(e)[:120]}")
            try:
                await db.rollback()
            except Exception:
                pass
        finally:
            await _release_post_lock(db, post_id)
    # One summary row per active user per pass — never a row per post.
    for uid, counts in per_user.items():
        parts = []
        if counts["published"]:
            parts.append(f"published {counts['published']}")
        if counts["failed"]:
            parts.append(f"{counts['failed']} failed")
        await notify(
            db, uid,
            "post_published" if counts["published"] else "post_failed",
            f"Scheduled posts: {', '.join(parts)}",
            None,
            data={"published": counts["published"], "failed": counts["failed"]},
            href="/dashboard/posts",
        )
    try:
        await db.commit()
    except Exception:
        pass
    return totals


async def delete_due(db: AsyncSession) -> dict:
    """Delete rows whose delete_at has passed.

    A published post is taken down on Google first: Google expires EVENT and
    OFFER posts on their own end_date, but a STANDARD (What's New) post never
    does, so a "remove it on this date" request has to call the API. If the
    platform delete fails the row is kept and the next pass retries — a promo
    that must come down should not be silently forgotten.
    """
    now = datetime.now(timezone.utc)
    rows = (
        await db.execute(
            select(LocationPost).where(
                LocationPost.delete_at.is_not(None),
                LocationPost.delete_at <= now,
            )
        )
    ).scalars().all()
    totals = {"checked": len(rows), "deleted": 0, "platform_deleted": 0}
    for post in rows:
        if post.status == "published" and post.google_post_id:
            try:
                from ..channels.publish.service import delete_published_from_platform
                from ..locations.service import channel_for_listing

                channel = await channel_for_listing(
                    db, post.user_id, post.listing_id, statuses=("active",)
                )
                if channel is None:
                    raise ValueError("no active Google channel for the listing")
                await delete_published_from_platform(
                    platform="google_reviews",
                    post_id=post.google_post_id,
                    channel=channel,
                    db=db,
                )
                totals["platform_deleted"] += 1
            except Exception as e:
                logger.warning(
                    "Scheduled Google deletion failed for post %s (%s) — row kept, "
                    "next pass retries",
                    post.id, e,
                )
                try:
                    await db.rollback()
                except Exception:
                    pass
                continue
        try:
            await db.delete(post)
            await db.flush()
            totals["deleted"] += 1
        except Exception as e:
            logger.warning("Scheduled post deletion failed for %s: %s", post.id, e)
            try:
                await db.rollback()
            except Exception:
                pass
    try:
        await db.commit()
    except Exception:
        pass
    return totals


def _parse_ai_draft(text: str) -> dict:
    """Parse the model reply into description/tags/keywords. Never raises:
    garbage in gives empty fields out (the composer stays usable)."""
    import json as _json
    import re as _re

    try:
        data = _json.loads(text)
    except Exception:
        match = _re.search(r"\{.*\}", text, _re.S)
        try:
            data = _json.loads(match.group(0)) if match else {}
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}

    def _words(value: object) -> list[str]:
        if isinstance(value, str):
            parts = [p.strip().lower() for p in value.replace(",", " ").split()]
        elif isinstance(value, list):
            parts = [str(x).strip().lower() for x in value]
        else:
            parts = []
        seen: list[str] = []
        for part in parts:
            part = part.strip("# ")[:40]
            if part and part not in seen:
                seen.append(part)
        return seen[:5]

    description = str(data.get("description") or "")[:1500]
    return {
        "description": description,
        "tags": _words(data.get("tags")),
        "keywords": _words(data.get("keywords")),
    }


async def draft_post_content(
    db: AsyncSession,
    user_id: str,
    title: str,
    post_type: str = "update",
    business_name: str | None = None,
    location_name: str | None = None,
) -> dict:
    """AI-draft the composer fields (description + tags + keywords) from a
    title. Model comes from the tenant's enabled list — no default, no
    fallback. Raises ValueError for bad input, RuntimeError when the
    single attempt fails."""
    from ..llm.gateway import LLMMessage, complete, resolve_tenant_model

    title = (title or "").strip()
    if not title:
        raise ValueError("A title is required to draft content.")
    if post_type not in ("update", "offer", "event"):
        post_type = "update"
    kind_line = {
        "update": "a general news/announcement post",
        "offer": "a promotional offer post",
        "event": "an event announcement post",
    }[post_type]
    model_id = await resolve_tenant_model(db)
    # Ground the draft in the tenant's own facts via the Retrieval Layer:
    # owner identity (category, sells, services) + business-profile evidence
    # from the Data Bank (structured, hybrid — never invented specifics).
    from ..retrieval.evidence import EvidenceNeed
    from ..retrieval.layer import identity as _layer_identity
    from ..retrieval.layer import retrieve_evidence

    identity_block = ""
    bank_facts = ""
    try:
        identity_block = await _layer_identity(db, user_id)
    except Exception as e:
        logger.warning("Business identity unavailable for post draft: %s", e)
    try:
        res = await retrieve_evidence(
            [EvidenceNeed(kind="business_profile", query=title)],
            tenant_id=user_id, db=db,
        )
        bank_facts = (res.get("business_profile").rendered
                      if res.get("business_profile") else "")
    except Exception as e:
        logger.warning("Databank facts unavailable for post draft: %s", e)
    system = (
        "You write Google Business Profile posts for small businesses. "
        "Reply with STRICT JSON only, no other text: "
        '{"description": "<120-400 chars of post text>", '
        '"tags": ["up to 5 short lowercase labels"], '
        '"keywords": ["up to 5 search terms"]}. No em dashes."'
    )
    context_parts = []
    if identity_block:
        context_parts.append(identity_block)
    if bank_facts:
        context_parts.append(
            "Facts from the business Databank (use these for specifics):\n" + bank_facts
        )
    grounding_rule = (
        "Write ONLY about what the business facts above support — never invent "
        "products, prices, offers, hours or services not stated there."
    )
    user_msg = (
        f"Business: {(business_name or '').strip() or 'local business'}\n"
        + (f"Location/branch: {location_name.strip()}\n"
           if location_name and location_name.strip() else "")
        + ("\n".join(context_parts) + "\n" if context_parts else "")
        + f"{grounding_rule}\n"
        f"Post type: {kind_line}\nTitle: {title}\nWrite the post content."
    )

    async def _generate(mid: str):
        return await complete(
            model=mid,
            messages=[LLMMessage(role="user", content=user_msg)],
            system_prompt=system,
            temperature=0.7,
            # Reasoning models spend tokens thinking before the answer —
            # a tight cap makes them return 200 with EMPTY content
            # (finish_reason="length"). Keep generous headroom.
            max_tokens=2000,
            tenant_id=user_id,
            purpose="posts.ai_draft",
        )

    try:
        resp = await _generate(model_id)
    except Exception as e:
        logger.warning("Post drafting failed on first attempt: %s", e)
        raise RuntimeError("AI drafting failed.")
    content = (resp.content or "").strip()
    if not content:
        # Empty replies happen when a reasoning model exhausts its token
        # budget thinking, or on provider hiccups: log WHY, retry once on
        # the SAME model, then give up loudly.
        logger.warning(
            "Post drafting returned empty content (finish_reason=%s); retrying once",
            getattr(resp, "finish_reason", "?"),
        )
        try:
            resp = await _generate(model_id)
        except Exception as e:
            raise RuntimeError("AI drafting failed.")
        content = (resp.content or "").strip()
    if not content:
        raise RuntimeError("AI drafting returned nothing.")
    return _parse_ai_draft(content)


# ── Per-post Google metrics (localPosts:reportInsights) ──────────────
#
# Google local-post insights are per-post; the row is matched to the remote
# post by caption + publish-time proximity, then views/clicks are filled in.
# numbers come from Google's own API — which needs a native OAuth channel
# (the same `business.manage` grant the reviews client uses). Rows are
# matched to Google's copies by normalized caption prefix (the provider
# publishes our caption verbatim); publish-time proximity (±30 min) is
# the fallback for shapes where Google stores no caption.

_CAPTION_KEY_LEN = 120
_PUBLISH_MATCH_WINDOW = timedelta(minutes=30)


def _caption_key(text: str | None) -> str:
    return " ".join((text or "").split()).lower()[:_CAPTION_KEY_LEN]


def match_google_posts(
    rows: list[LocationPost], google_posts: list[dict]
) -> dict[str, dict]:
    """Sayvors row id → Google LocalPost for the posts we can identify.

    Each Google post matches at most one row; caption match wins, nearest
    publish time breaks ties.
    """
    used: set[str] = set()
    out: dict[str, dict] = {}

    by_caption: dict[str, dict] = {}
    for gp in google_posts:
        key = _caption_key(gp.get("summary"))
        if key and key not in by_caption:
            by_caption[key] = gp

    for row in rows:
        gp = by_caption.get(
            _caption_key(_google_caption(row.description, row.terms_conditions))
        )
        name = gp.get("name") if isinstance(gp, dict) else None
        if gp and name and name not in used:
            out[row.id] = gp
            used.add(name)

    def _create_time(gp: dict) -> datetime | None:
        raw = gp.get("createTime")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return None

    for row in rows:
        if row.id in out or not row.published_at:
            continue
        published = (
            row.published_at
            if row.published_at.tzinfo
            else row.published_at.replace(tzinfo=timezone.utc)
        )
        candidates: list[tuple[float, str, dict]] = []
        for gp in google_posts:
            name = gp.get("name")
            if not name or name in used:
                continue
            created = _create_time(gp)
            if created is None:
                continue
            gap = abs((created - published).total_seconds())
            if gap <= _PUBLISH_MATCH_WINDOW.total_seconds():
                candidates.append((gap, name, gp))
        if candidates:
            candidates.sort(key=lambda c: c[0])
            out[row.id] = candidates[0][2]
            used.add(candidates[0][1])
    return out


def _insight_totals(resp: dict) -> dict[str, dict[str, int]]:
    """ReportLocalPostInsightsResponse → {localPostName: {METRIC: int}}.

    Google omits ``totalValue`` when a metric has no data yet — that reads
    as 0, which is what a just-published post's numbers are.
    """
    out: dict[str, dict[str, int]] = {}
    for entry in resp.get("localPostMetrics", []) or []:
        name = str(entry.get("localPostName") or "")
        if not name:
            continue
        vals: dict[str, int] = {}
        for mv in entry.get("metricValues", []) or []:
            metric = str(mv.get("metric") or "")
            total = mv.get("totalValue") or {}
            try:
                vals[metric] = int(total.get("value") or 0)
            except (TypeError, ValueError):
                vals[metric] = 0
        out[name] = vals
    return out


async def sync_post_metrics(
    db: AsyncSession, user_id: str, listing_id: str | None = None
) -> dict:
    """Pull per-post views + call-to-action clicks from Google.

    Requires a connected native Google channel. Returns {checked, matched, synced, posts, note};
    ``posts`` carries the matched rows serialized with fresh numbers so
    the UI can update in place. Google errors raise RuntimeError (502).
    """
    from ..channels.google_reviews import GoogleReviewsClient, GoogleReviewsError
    from ..channels.service import decrypt_token, encrypt_token
    from ..locations.service import listing_id_of, native_channels

    filters = [LocationPost.user_id == user_id, LocationPost.status == "published"]
    if listing_id:
        filters.append(LocationPost.listing_id == listing_id)
    rows = list((await db.execute(select(LocationPost).where(*filters))).scalars())
    if not rows:
        return {"checked": 0, "matched": 0, "synced": 0, "posts": [], "note": None}

    def _result(matched: int = 0, synced: int = 0, note: str | None = None) -> dict:
        return {"checked": len(rows), "matched": matched, "synced": synced,
                "posts": [_serialize(r) for r in matched_rows], "note": note}

    matched_rows: list[LocationPost] = []

    listings: dict[str, list[LocationPost]] = {}
    for row in rows:
        listings.setdefault(row.listing_id, []).append(row)
    channels = [
        ch for ch in await native_channels(db, user_id)
        if ch.access_token or ch.refresh_token
    ]
    targets = {
        listing_id_of(ch): ch
        for ch in channels
        if listing_id_of(ch) in listings
    }
    if not targets:
        return _result(note=(
            "Views and clicks need a connected Google location — "
            "reconnect Google Business Profile in Channels."
        ))

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=540)  # Google caps insight ranges at 18 months
    matched = 0
    synced = 0
    for lid, channel in targets.items():
        access = decrypt_token(channel.access_token) if channel.access_token else None
        refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
        client = GoogleReviewsClient(access or "", refresh)

        async def _persist(new_access: str, new_expires, ch=channel) -> None:
            ch.access_token = encrypt_token(new_access)
            ch.token_expires_at = new_expires
            await db.commit()

        client.set_token_persister(_persist)
        client.set_known_expiry(channel.token_expires_at)
        try:
            account_id = (channel.platform_user_id or "").strip()
            if not account_id:
                continue
            gid = listing_id_of(channel)
            google_posts = await client.list_local_posts(account_id, gid)
            listing_rows = listings[lid]
            pairs = match_google_posts(listing_rows, google_posts)
            by_id = {r.id: r for r in listing_rows}
            names = [gp["name"] for gp in pairs.values() if gp.get("name")]
            totals: dict[str, dict[str, int]] = {}
            for i in range(0, len(names), 100):  # Google: ≤100 posts per call
                resp = await client.report_local_post_insights(
                    account_id, gid, names[i:i + 100], start, end)
                totals.update(_insight_totals(resp))
            for row_id, gp in pairs.items():
                row = by_id[row_id]
                vals = totals.get(gp.get("name") or "")
                if vals is None:
                    continue
                matched += 1
                if row not in matched_rows:
                    matched_rows.append(row)
                views = vals.get("LOCAL_POST_VIEWS_SEARCH", 0)
                clicks = vals.get("LOCAL_POST_ACTIONS_CALL_TO_ACTION", 0)
                if row.views != views or row.cta_clicks != clicks:
                    row.views = views
                    row.cta_clicks = clicks
                    synced += 1
                row.metrics_synced_at = end
        except GoogleReviewsError as e:
            await db.rollback()
            raise RuntimeError(f"Google metrics sync failed: {e}") from e
        finally:
            await client.close()
    await db.commit()

    return _result(matched=matched, synced=synced)

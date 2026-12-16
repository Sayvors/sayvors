"""Publish pipeline helpers shared by the HTTP router and the job runner.

Removing a published post is needed in two places: the "Remove" action
an operator clicks, and the scheduled removal of a promotional post when
its date arrives. Both must reach the provider the same way, so the call
lives here and both callers use it — one implementation, one set of
rules about which platforms can be removed from.

The account surfaces (profile picture / banner) are NOT posts: there is
nothing on the platform to delete, only to replace. Callers must skip
them, and `is_removable_method` is the single place that says so.
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...jobs.models import Job
from ...jobs.service import submit_job
from ...jobs.types import JobType
from ..meta.providers.facebook import FacebookAdapter
from ..meta.providers.google_publish import GoogleBusinessPublisher
from ..meta.providers.instagram import InstagramAdapter
from ..meta.providers.whatsapp import WhatsAppAdapter
from ..models import Channel
from ..service import channel_location_ids, decrypt_token, encrypt_token

logger = logging.getLogger(__name__)

# Methods that publish into a feed. The account surfaces (profile /
# banner) are excluded — they replace an image on the account and have
# no post to delete.
REMOVABLE_METHODS = {
    "post",
    "story",
    "reel",
    "status",
    "update",
    "event",
    "offer",
}

# What each provider can actually deliver today (mirrors the web composer's
# fail-closed list). Anything else is refused at the API boundary instead of
# being silently published as a different format.
SUPPORTED_PUBLISH_METHODS: dict[str, set[str]] = {
    "facebook": {"post", "story", "profile", "banner"},
    "instagram": {"post", "story"},
    "whatsapp": {"status", "profile"},
    "google_reviews": {"update", "event", "offer", "gallery", "profile", "banner"},
    "x": {"post"},
}


def is_removable_method(method: str | None) -> bool:
    """Whether this format publishes something that can be taken down."""
    return (method or "post") in REMOVABLE_METHODS


def provider_for(platform: str):
    """Return the provider instance for a platform, or None if unsupported."""
    from ..x.publish import XAdapter

    providers = {
        "whatsapp": WhatsAppAdapter(),
        "facebook": FacebookAdapter(),
        "instagram": InstagramAdapter(),
        "x": XAdapter(),
    }
    return providers.get(platform)


async def resolve_publish_channel(
    db: AsyncSession, tenant_id: str, platform: str, external_asset_id: str
) -> Channel | None:
    """The tenant's active channel for a publish destination, if any.

    Google branches can be identified by their Google location id or their
    dedupe key, so either matches. Meta channels are identified by the asset
    id stored in platform_user_id; matching it is what picks the right
    account's token when a tenant has more than one Page or IG account.
    """
    result = await db.execute(
        select(Channel).where(
            Channel.user_id == tenant_id,
            Channel.platform == platform,
            Channel.status == "active",
        )
    )
    channels = list(result.scalars().all())
    asset = str(external_asset_id or "")
    if platform == "google_reviews":
        for ch in channels:
            if asset in channel_location_ids(ch):
                return ch
        return None
    if platform in ("facebook", "instagram", "whatsapp"):
        for ch in channels:
            if str(ch.platform_user_id or "") == asset:
                return ch
        return None
    for ch in channels:
        if asset and asset in {
            str(ch.platform_user_id or ""),
            str(ch.listing_key or ""),
            str(ch.id),
        }:
            return ch
    return channels[0] if channels else None


async def validate_publish_methods(destinations) -> None:
    """Refuse a destination+format the provider cannot actually deliver.

    The composer is fail-closed on the same set, but the API is public: a
    direct call could otherwise queue e.g. a Facebook reel that the adapter
    silently publishes as a feed post.
    """
    for dest in destinations:
        supported = SUPPORTED_PUBLISH_METHODS.get(dest.platform)
        if supported is None:
            raise ValueError(f"Unknown publish platform: {dest.platform}")
        for method in dest.methods:
            if method not in supported:
                raise ValueError(
                    f"{dest.platform} cannot publish '{method}'."
                )


def is_already_gone(exc: Exception) -> bool:
    """True when the platform says the object no longer exists.

    A post the tenant already removed in the native Instagram/Facebook app
    (or on Google) is the state we wanted: the removal succeeds instead of
    failing with "not found" and pinning the card in the feed forever.
    """
    if getattr(exc, "status_code", None) == 404:
        return True
    low = str(exc).lower()
    return any(marker in low for marker in (
        "does not exist",
        "doesn't exist",
        "not found",
        "been deleted",
        "was deleted",
        "no longer exists",
    ))


async def delete_published_from_platform(
    *,
    platform: str,
    post_id: str,
    channel: Channel | None,
    db: AsyncSession,
) -> dict:
    """Remove one published post from its platform.

    Raises on a provider failure so the caller decides what to do: the
    HTTP route records the error per platform and carries on with the
    rest, while the scheduled-removal job lets the runner retry — a
    promo that must come down on a date should not be lost to one
    flaky call.
    """
    access_token = (
        decrypt_token(channel.access_token)
        if channel is not None and channel.access_token
        else None
    )
    refresh_token = (
        decrypt_token(channel.refresh_token)
        if channel is not None and channel.refresh_token
        else None
    )
    if not access_token and channel is not None and platform in ("facebook", "instagram"):
        # Meta tokens live on the Page asset, not the channel row.
        from ..meta.service import channel_page_token

        access_token = await channel_page_token(db, channel) or None

    if platform == "google_reviews":
        publisher = GoogleBusinessPublisher(access_token or "", refresh_token)
        if channel is not None:
            # Google's tokens expire in ~1 hour, so a refreshed token is
            # written back to the channel row.
            async def _persist(new_access_token: str, new_expires_at) -> None:
                channel.access_token = encrypt_token(new_access_token)
                channel.token_expires_at = new_expires_at
                db.add(channel)
                try:
                    await db.commit()
                except Exception as e:
                    logger.error("Failed to persist refreshed Google token: %s", e)
                    await db.rollback()

            publisher.set_token_persister(_persist)
            publisher.set_known_expiry(channel.token_expires_at)
        try:
            return await publisher.delete_post(access_token or "", post_id)
        except Exception as e:
            if is_already_gone(e):
                return {"deleted": True, "already_gone": True,
                        "platform": platform, "post_id": post_id}
            raise

    provider = provider_for(platform)
    if provider is None:
        raise ValueError(f"delete not supported for {platform}")
    if platform == "x" and channel is not None:
        from ..x.service import fresh_access_token

        access_token = await fresh_access_token(db, channel)
        # Deleting a Post is a billable X call; draw on the tenant's monthly
        # delete cap before making it (raise = caller records the failure).
        from ..x import budget as x_budget

        meter = await x_budget.reserve(db, channel.user_id, "post_delete")
        if not meter.allowed:
            raise ValueError(meter.reason or "X monthly limit reached")
    if not access_token and not refresh_token:
        # No credential for this platform: say it plainly instead of letting
        # the provider fail with an opaque 401.
        raise ValueError("the channel for this post is not connected")
    try:
        return await provider.delete_post(access_token or "", post_id)
    except Exception as e:
        if is_already_gone(e):
            return {"deleted": True, "already_gone": True,
                    "platform": platform, "post_id": post_id}
        raise


async def schedule_removal(
    db: AsyncSession,
    *,
    tenant_id: str,
    publish_job: Job,
    delete_at: datetime,
) -> Job:
    """Queue the removal of a published post for a given time.

    The removal is a job of its own so it rides the same lane, lease,
    retry and idempotency machinery as every other piece of work. A post
    that must come down on a date is scheduled work, not a cron entry
    bolted onto the side.

    The removal job points at the publish job rather than copying the
    platform post id: that id only exists once the publish succeeds, and
    reading it from the publish job keeps the two in step.
    """
    return await submit_job(
        db,
        tenant_id=tenant_id,
        job_type=JobType.post_delete.value,
        payload={"publish_job_id": publish_job.id},
        lane="publishing",
        priority=50,
        max_attempts=5,
        idempotency_key=f"post-delete:{publish_job.id}",
        subject_type="post_publish",
        subject_id=publish_job.id,
        lane_key=publish_job.lane_key,
        next_run_at=delete_at,
    )


async def batch_remove_published_posts(
    db: AsyncSession,
    *,
    tenant_id: str,
    job_ids: list[str],
    platforms: list[str] | None = None,
) -> list[dict]:
    """Remove/cancel/dismiss publish jobs now. Returns JobOut-like dicts.

    Mirrors the /publish/delete endpoint behavior so UI and background jobs
    share one implementation.
    """
    from ...jobs.models import Job

    requested_platforms = platforms or []
    rows = await db.execute(select(Job).where(Job.id.in_(job_ids), Job.tenant_id == tenant_id))
    jobs = list(rows.scalars().all())
    if not jobs:
        return []

    out: list[dict] = []
    for job_row in jobs:
        payload = job_row.payload or {}
        platform = payload.get("platform")
        external_asset_id = payload.get("external_asset_id")

        if not requested_platforms or "all" in requested_platforms:
            target_platforms = [platform] if platform else []
        else:
            target_platforms = [p for p in requested_platforms if p == platform]
        if not target_platforms:
            continue

        base = {
            "job_id": job_row.id,
            "status": job_row.status,
            "lane": job_row.lane,
            "created_at": job_row.created_at.isoformat(),
            "platform": platform,
            "method": payload.get("method"),
            "external_asset_id": external_asset_id,
            "scheduled_at": payload.get("scheduled_at"),
            "delete_at": payload.get("delete_at"),
            "result": job_row.result,
            "last_error": job_row.last_error,
            "updated_at": job_row.updated_at.isoformat() if job_row.updated_at else None,
            "batch_id": payload.get("batch_id"),
            "caption": payload.get("caption"),
            "media_url": payload.get("media_url"),
        }

        if job_row.status in {"failed", "dead", "cancelled"}:
            await db.delete(job_row)
            await db.commit()
            base["status"] = "cancelled"
            out.append(base)
            continue

        if job_row.status in {"accepted", "queued", "retrying", "blocked"}:
            job_row.status = "cancelled"
            job_row.last_error = "deleted by user before publish"
            await db.commit()
            base["status"] = job_row.status
            base["last_error"] = job_row.last_error
            base["updated_at"] = job_row.updated_at.isoformat() if job_row.updated_at else None
            out.append(base)
            continue

        if job_row.status != "succeeded":
            continue

        if payload.get("method") in {"profile", "banner"}:
            base["status"] = "cancelled"
            base["last_error"] = (
                "dismissed — a profile picture or banner cannot be deleted, only replaced by publishing a new one"
            )
            await db.delete(job_row)
            await db.commit()
            out.append(base)
            continue

        channel = await resolve_publish_channel(
            db, tenant_id, str(platform or ""), str(external_asset_id or "")
        )

        job_result = job_row.result or {}
        post_id = job_result.get("id") or job_result.get("name") or job_result.get("media_id")
        failure: str | None = None
        if not post_id:
            failure = "the job has no recorded platform post id"
        elif channel is None:
            # Meta channel rows carry no token (the Page asset does), so a
            # missing row is the only hard stop; the resolver below decides
            # whether a credential exists.
            failure = "the channel for this post is not connected"
        else:
            try:
                r = await delete_published_from_platform(
                    platform=platform,
                    post_id=str(post_id),
                    channel=channel,
                    db=db,
                )
                job_row.result = {
                    **(job_row.result or {}),
                    "deleted": True,
                    "delete_results": [r],
                    "delete_error": None,
                }
            except Exception as e:
                failure = str(e)[:200]

        if failure is not None:
            job_row.result = {**(job_row.result or {}), "delete_error": failure}
            await db.commit()
            base["result"] = job_row.result
            base["updated_at"] = job_row.updated_at.isoformat() if job_row.updated_at else None
            out.append(base)
            continue

        job_row.status = "cancelled"
        job_row.last_error = "deleted from the platform by user"
        await db.commit()
        base["status"] = job_row.status
        base["last_error"] = job_row.last_error
        base["result"] = job_row.result
        base["updated_at"] = job_row.updated_at.isoformat() if job_row.updated_at else None
        out.append(base)

    return out

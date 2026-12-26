"""X connection API: start the OAuth flow, handle the callback, list accounts.

Tenant scope always comes from the authenticated context (or the server-side
OAuth state), never from a query parameter.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....config import settings
from ....core.deps import get_current_user, get_db
from ....modules.team.context import TenantContext, require_perm, tenant_id_of
from ...users.models import User
from ..models import Channel
from ..oauth_binding import clear_binding_cookie, read_binding, set_binding_cookie
from . import service as _service
from .client import XError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/channels/x", tags=["x"])

# Echo only known codes back to the browser: a crafted callback URL must not
# be able to put arbitrary text in the redirect query.
_ERROR_CODES = {
    "access_denied", "missing_code", "invalid_state", "token_exchange_failed",
    "provider_disabled", "server_error", "forbidden", "payment_required",
    "rate_limited", "account_in_use",
}


def _safe_error(error: str | None) -> str:
    return error if error in _ERROR_CODES else "oauth_error"


def _error_code(error: Exception) -> str:
    """A fixed, safe code for a failed X call (the detail stays in the log)."""
    if isinstance(error, XError):
        if error.status in (401, 403):
            return "forbidden"
        if error.status == 402:
            return "payment_required"
        if error.status == 429:
            return "rate_limited"
    return "token_exchange_failed"


def _hub_url() -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/channels/x"


@router.post("/connect")
async def connect(
    request: Request,
    response: Response,
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create the OAuth transaction and return the URL the browser opens."""
    if not settings.X_CONNECT_ENABLED:
        raise HTTPException(403, "X connections are paused for now.")
    from ...billing.entitlements import entitlement_403, get_entitlements

    ent = await get_entitlements(tenant_id_of(user), db)
    if not ent.has_feature("social_inbox"):
        raise entitlement_403(
            "WhatsApp and social inbox are not included in your plan.",
            "social_inbox",
        )
    try:
        url, nonce = await _service.start_connect(db, tenant_id_of(user))
    except _service.XConnectError as e:
        raise HTTPException(503, str(e))
    # The nonce binds the state to THIS browser; the callback must present it.
    set_binding_cookie(response, "x", nonce, request)
    return {"authorize_url": url}


@router.get("/callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """X's redirect target. Public by nature; the state is the credential."""
    if error:
        resp = RedirectResponse(f"{_hub_url()}?x_error={_safe_error(error)}")
        clear_binding_cookie(resp, "x", request)
        return resp
    if not code or not state:
        resp = RedirectResponse(f"{_hub_url()}?x_error=missing_code")
        clear_binding_cookie(resp, "x", request)
        return resp
    try:
        channel = await _service.complete_connect(
            db, state=state, code=code, browser_nonce=read_binding(request, "x")
        )
    except _service.XAccountInUseError:
        resp = RedirectResponse(f"{_hub_url()}?x_error=account_in_use")
        clear_binding_cookie(resp, "x", request)
        return resp
    except _service.XConnectError:
        resp = RedirectResponse(f"{_hub_url()}?x_error=invalid_state")
        clear_binding_cookie(resp, "x", request)
        return resp
    except Exception as e:  # noqa: BLE001 - never show provider detail to a browser
        # The detail (X's status and message) belongs in the server log; the
        # browser only gets a fixed code from the allowlist above.
        logger.error("X OAuth exchange failed: %s", e)
        resp = RedirectResponse(f"{_hub_url()}?x_error={_error_code(e)}")
        clear_binding_cookie(resp, "x", request)
        return resp
    resp = RedirectResponse(f"{_hub_url()}?x_connected={channel.platform_user_id}")
    clear_binding_cookie(resp, "x")
    return resp


@router.get("/status")
async def status(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Connected X accounts for this tenant, for the hub page."""
    rows = (
        await db.execute(
            select(Channel)
            .where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "x",
            )
            .order_by(Channel.created_at)
        )
    ).scalars().all()
    # Follower trend from the daily metric rows the analytics pass writes —
    # the hub sparkline reads it from this same fetch.
    history: dict[str, list[dict]] = {}
    if rows:
        from datetime import datetime, timedelta, timezone

        from ...analytics.models import ChannelDailyMetric

        since = datetime.now(timezone.utc).date() - timedelta(days=30)
        points = (
            await db.execute(
                select(
                    ChannelDailyMetric.channel_id,
                    ChannelDailyMetric.date,
                    ChannelDailyMetric.followers_count,
                )
                .where(
                    ChannelDailyMetric.channel_id.in_([r.id for r in rows]),
                    ChannelDailyMetric.date >= since,
                    ChannelDailyMetric.followers_count.is_not(None),
                )
                .order_by(ChannelDailyMetric.date)
            )
        ).all()
        for channel_id, day, followers in points:
            history.setdefault(str(channel_id), []).append(
                {"date": day.isoformat(), "followers": int(followers)}
            )
    # Usage rides along so the hub card renders from the same fetch. A
    # metering failure must not blank the connection status, hence the guard.
    try:
        from .budget import usage_summary

        usage = await usage_summary(db, tenant_id_of(user))
    except Exception as e:  # noqa: BLE001 - status stays available without metering
        logger.warning("X usage summary failed: %s", e)
        usage = None
    return {
        "enabled": bool(settings.X_CONNECT_ENABLED),
        "accounts": [
            _account_out(row, follower_history=history.get(row.id, [])) for row in rows
        ],
        "usage": usage,
    }


@router.get("/usage")
async def usage(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """This tenant's X usage vs monthly limits (own tenant only, from auth)."""
    from .budget import usage_summary

    return await usage_summary(db, tenant_id_of(user))


class XAutomationIn(BaseModel):
    """Partial update of one X channel's Autopilot settings."""

    enabled: bool | None = None
    auto_like: bool | None = None
    auto_reply: bool | None = None
    dry_run: bool | None = None
    min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    daily_action_cap: int | None = Field(None, ge=0, le=1000)
    hourly_action_cap: int | None = Field(None, ge=0, le=1000)


async def _owned_x_channel(db: AsyncSession, tenant_id: str, channel_id: str):
    from ..models import Channel

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.id == channel_id,
                Channel.user_id == tenant_id,
                Channel.platform == "x",
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(404, "X channel not found")
    return channel


@router.get("/automation")
async def get_automation(
    channel_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One X channel's Autopilot switches (safe defaults when unset)."""
    from .mention_actions import get_settings, settings_out

    channel = await _owned_x_channel(db, tenant_id_of(user), channel_id)
    return settings_out(await get_settings(db, channel.id), channel.id)


@router.put("/automation")
async def set_automation(
    channel_id: str,
    body: XAutomationIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update Autopilot for one X channel; only named fields change."""
    from .mention_actions import get_or_create_settings, settings_out

    channel = await _owned_x_channel(db, tenant_id_of(user), channel_id)
    row = await get_or_create_settings(db, channel.id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    return settings_out(row, channel.id)


@router.get("/posts")
async def post_analytics(
    limit: int = Query(10, ge=1, le=50),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """This tenant's published X Posts with their latest public metrics.

    Post ids and metrics live on the publish jobs (the hourly analytics pass
    writes metrics back onto each job's result), so the numbers always refer
    to what was actually posted through Sayvors. Totals cover the newest
    500 X publish jobs — the same bound the metrics sync applies.
    """
    from ...jobs.models import Job, JobStatus

    jobs = (
        await db.execute(
            select(Job)
            .where(
                Job.tenant_id == tenant_id_of(user),
                Job.job_type == "post.publish",
                Job.status == JobStatus.succeeded,
            )
            .order_by(Job.updated_at.desc())
            .limit(500)
        )
    ).scalars().all()
    x_jobs = [
        job for job in jobs
        if (job.payload or {}).get("platform") == "x" and (job.result or {}).get("id")
    ]

    def _metric(job, key: str) -> int:
        value = ((job.result or {}).get("metrics") or {}).get(key)
        return int(value) if isinstance(value, (int, float)) else 0

    posts = []
    for job in x_jobs[:limit]:
        post_id = str((job.result or {}).get("id"))
        when = job.updated_at or job.created_at
        posts.append({
            "post_id": post_id,
            "text": (job.payload or {}).get("caption") or (job.result or {}).get("text") or "",
            "published_at": when.isoformat() if when else None,
            "metrics": (job.result or {}).get("metrics") or {},
            "url": f"https://x.com/i/status/{post_id}",
        })
    return {
        "posts": posts,
        "totals": {
            "posts": len(x_jobs),
            "impressions": sum(_metric(j, "impression_count") for j in x_jobs),
            "likes": sum(_metric(j, "like_count") for j in x_jobs),
            "replies": sum(_metric(j, "reply_count") for j in x_jobs),
            "reposts": sum(_metric(j, "retweet_count") for j in x_jobs),
            "bookmarks": sum(_metric(j, "bookmark_count") for j in x_jobs),
        },
    }


def _account_out(row: Channel, follower_history: list[dict] | None = None) -> dict:
    """Public account fields only; tokens never leave the server."""
    try:
        meta = json.loads(row.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    profile = meta.get("x_profile") or {}
    metrics = profile.get("public_metrics") or {}
    return {
        "id": row.id,
        "display_name": row.display_name,
        "avatar_url": row.avatar_url,
        "status": row.status,
        "platform_user_id": row.platform_user_id,
        "username": meta.get("username") or profile.get("username"),
        "description": profile.get("description") or "",
        "followers": metrics.get("followers_count"),
        "profile_image_url": profile.get("profile_image_url") or row.avatar_url,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "follower_history": follower_history or [],
    }


@router.post("/metrics/sync")
async def sync_metrics(
    channel_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Refresh this X account's follower count and its published Posts' metrics.

    Same work the hourly worker does, on demand. Bounded and billable, so it
    answers with what it actually fetched instead of pretending everything is
    current when the budget is spent.
    """
    from .analytics import sync_followers, sync_post_metrics

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.id == channel_id,
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "x",
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(404, "X channel not found")
    followers = await sync_followers(db, channel)
    posts = await sync_post_metrics(db, tenant_id_of(user), channel)
    return {"followers": followers, **posts}

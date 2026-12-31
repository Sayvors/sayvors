"""Immediately sever Google access on account deletion (O2).

Google's policy gives a client exclusive control of their Business Profile
within seven business days of leaving. Both deletion paths therefore call
`disconnect_google_on_deletion` up front:

- revoke the OAuth grant at Google,
- remove any named Sayvors GBP manager (when configured via
  SAYVORS_GBP_MANAGER_EMAILS),
- mark Google channels disconnected and clear stored tokens,
- cancel every queued reply, scheduled post and pending job (including Guard
  restore actions) for the tenant.

External calls are best-effort and logged loudly; local state changes always
commit so Sayvors cannot keep acting even if Google is unreachable.
"""
from __future__ import annotations

import logging
import os
import httpx
from sqlalchemy import select, update

from ..guard.models import GuardChange
from ..jobs.models import Job, JobStatus
from ..posts.models import LocationPost
from .models import Channel, ReviewReply
from .service import decrypt_token

logger = logging.getLogger(__name__)

GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GBP_ACCOUNT_MANAGEMENT_API = "https://mybusinessaccountmanagement.googleapis.com/v1"
HTTP_TIMEOUT_SECONDS = 10
_ACTIVE_JOB_STATUSES = (
    JobStatus.accepted.value,
    JobStatus.queued.value,
    JobStatus.running.value,
    JobStatus.retrying.value,
    JobStatus.blocked.value,
)


def _sayvors_manager_emails() -> set[str]:
    raw = os.getenv("SAYVORS_GBP_MANAGER_EMAILS", "")
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def _location_id(channel: Channel) -> str:
    meta = channel.metadata_json if isinstance(channel.metadata_json, dict) else {}
    return str(meta.get("location_id") or "").split("/")[-1]


async def _remove_named_managers(
    client: httpx.AsyncClient, channel: Channel, access: str
) -> int:
    """Remove configured Sayvors manager entries from a GBP location."""
    emails = _sayvors_manager_emails()
    location_id = _location_id(channel)
    if not emails or not location_id:
        return 0
    headers = {"Authorization": f"Bearer {access}"}
    try:
        resp = await client.get(
            f"{GBP_ACCOUNT_MANAGEMENT_API}/locations/{location_id}/admins",
            headers=headers,
        )
        if resp.status_code != 200:
            logger.warning("GBP admins list failed (%s) for %s", resp.status_code, location_id)
            return 0
        removed = 0
        for admin in (resp.json() or {}).get("admins") or []:
            name = str(admin.get("name") or "")
            email = str(admin.get("admin") or "").lower()
            if not name or email not in emails:
                continue
            del_resp = await client.delete(
                f"{GBP_ACCOUNT_MANAGEMENT_API}/{name}", headers=headers
            )
            if del_resp.status_code in (200, 204):
                removed += 1
            else:
                logger.warning("GBP manager remove failed (%s) for %s", del_resp.status_code, name)
        return removed
    except Exception as exc:  # noqa: BLE001 - external best-effort
        logger.warning("GBP manager removal failed for %s: %s", location_id, exc)
        return 0


async def disconnect_google_on_deletion(db, tenant_id: str) -> dict:
    """Sever Google access and stop queued outbound work for one tenant."""
    channels = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
                Channel.status != "disconnected",
            )
        )
    ).scalars().all()
    revoked = 0
    managers_removed = 0
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
        for channel in channels:
            refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
            access = decrypt_token(channel.access_token) if channel.access_token else None
            token = refresh or access
            if token:
                try:
                    resp = await client.post(GOOGLE_REVOKE_URL, params={"token": token})
                    if resp.status_code == 200:
                        revoked += 1
                    else:
                        logger.warning("Google revoke failed (%s) for %s", resp.status_code, channel.id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Google revoke failed for %s: %s", channel.id, exc)
            if access:
                managers_removed += await _remove_named_managers(client, channel, access)
            channel.status = "disconnected"
            channel.access_token = None
            channel.refresh_token = None
            channel.token_expires_at = None

    channel_ids = [c.id for c in channels]
    replies = (
        await db.execute(
            update(ReviewReply)
            .where(
                ReviewReply.channel_id.in_(channel_ids),
                ReviewReply.status == "pending_approval",
            )
            .values(status="rejected")
        )
    ).rowcount if channel_ids else 0
    posts = (
        await db.execute(
            update(LocationPost)
            .where(
                LocationPost.user_id == tenant_id,
                LocationPost.status == "scheduled",
            )
            .values(status="archived")
        )
    ).rowcount or 0
    jobs = (
        await db.execute(
            update(Job)
            .where(
                Job.tenant_id == tenant_id,
                Job.status.in_(_ACTIVE_JOB_STATUSES),
            )
            .values(
                status=JobStatus.cancelled.value,
                error_code="account_deleted",
            )
        )
    ).rowcount or 0
    guard_requests = (
        await db.execute(
            update(GuardChange)
            .where(
                GuardChange.tenant_id == tenant_id,
                GuardChange.restore_request_id.is_not(None),
                GuardChange.restored_at.is_(None),
            )
            .values(restore_request_id=None)
        )
    ).rowcount or 0
    await db.commit()

    try:
        from ..profile.facts_store import rebuild_facts_safe

        await rebuild_facts_safe(db, tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Facts rebuild after deletion disconnect failed: %s", exc)

    result = {
        "channels_disconnected": len(channels),
        "tokens_revoked": revoked,
        "managers_removed": managers_removed,
        "queued_replies_cancelled": replies or 0,
        "scheduled_posts_cancelled": posts,
        "jobs_cancelled": jobs,
        "guard_restore_requests_cleared": guard_requests,
    }
    logger.warning("Google deletion disconnect tenant=%s %s", tenant_id[:8], result)
    return result

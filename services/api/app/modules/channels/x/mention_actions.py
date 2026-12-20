"""Execute the Autopilot decision for one X mention, exactly once.

The mention row is the idempotency boundary: ``action_status`` is claimed with
a conditional UPDATE (NULL -> running) before the LLM or any X call, so a
webhook redelivery, a poll overlap or two workers can never like/reply to the
same mention twice. A failure is recorded on the row, never raised into the
event worker.

Actions use only what X offers: like, reply and a private bookmark. Each
billable call reserves the tenant's monthly meter first (like_create,
bookmark; the reply goes through mentions.send_reply, which meters itself).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update

from ..models import XAutomationSettings, XMention
from . import budget, mention_policy
from .client import XClient
from .service import fresh_access_token

logger = logging.getLogger(__name__)

_WINDOW = timedelta(hours=mention_policy.AUTOMATION_WINDOW_HOURS)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def get_settings(db, channel_id: str) -> XAutomationSettings | None:
    return (
        await db.execute(
            select(XAutomationSettings).where(
                XAutomationSettings.channel_id == channel_id
            )
        )
    ).scalar_one_or_none()


def settings_out(row: XAutomationSettings | None, channel_id: str) -> dict:
    """The API shape with the safe defaults when no row exists yet."""
    def cap(field: str, default: int) -> int:
        value = getattr(row, field, default)
        return int(default if value is None else value)

    return {
        "channel_id": channel_id,
        "enabled": bool(getattr(row, "enabled", False)),
        "auto_like": bool(getattr(row, "auto_like", True)),
        "auto_reply": bool(getattr(row, "auto_reply", True)),
        "dry_run": bool(getattr(row, "dry_run", False)),
        "min_confidence": float(getattr(row, "min_confidence", 0.75) or 0.75),
        "daily_action_cap": cap("daily_action_cap", 20),
        "hourly_action_cap": cap("hourly_action_cap", 5),
    }


async def get_or_create_settings(db, channel_id: str) -> XAutomationSettings:
    row = await get_settings(db, channel_id)
    if row is None:
        row = XAutomationSettings(channel_id=channel_id)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


async def _actions_in_window(db, channel_id: str, since: datetime) -> int:
    """Done or in-flight automated actions started at/after ``since``.

    A partial failure that already produced a like/reply still counts: the
    billable action happened. Manual replies have no ``action_started_at``
    and stay outside the Autopilot cap.
    """
    total = (
        await db.execute(
            select(func.count())
            .select_from(XMention)
            .where(
                XMention.channel_id == channel_id,
                or_(
                    and_(
                        XMention.action_status.in_(("done", "running")),
                        XMention.action_started_at.is_not(None),
                        XMention.action_started_at >= since,
                    ),
                    and_(
                        XMention.action_status == "failed",
                        or_(
                            XMention.liked_at >= since,
                            XMention.replied_at >= since,
                        ),
                    ),
                ),
            )
        )
    ).scalar_one()
    return int(total or 0)


async def automate(db, channel, mention) -> None:
    """Decide and (unless dry-run) act on one mention, at most once."""
    settings = await get_settings(db, channel.id)
    if settings is None or not settings.enabled:
        return
    created = _as_aware(mention.created_at)
    if created is not None and created < datetime.now(timezone.utc) - _WINDOW:
        # Backfill can return a month of history; only fresh mentions act.
        return

    claimed_here = False
    try:
        # Claim the mention and reserve its action slot under a lock on the
        # channel's settings row. Concurrent mentions for this channel
        # serialize here, so neither the hourly nor the daily cap can be
        # exceeded by a burst; in-flight rows count until they finish.
        locked = (
            await db.execute(
                select(XAutomationSettings)
                .where(XAutomationSettings.channel_id == channel.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if locked is None or not locked.enabled:
            await db.commit()
            return
        settings = locked
        now = datetime.now(timezone.utc)
        claimed = await db.execute(
            update(XMention)
            .where(XMention.id == mention.id, XMention.action_status.is_(None))
            .values(action_status="running", action_started_at=now)
        )
        if (claimed.rowcount or 0) == 0:
            await db.commit()
            return  # another delivery/worker owns it
        claimed_here = True
        actions_today = await _actions_in_window(
            db, channel.id,
            now.replace(hour=0, minute=0, second=0, microsecond=0),
        )
        actions_hour = await _actions_in_window(
            db, channel.id, now - timedelta(hours=1)
        )
        cap_error = None
        if actions_today > int(settings.daily_action_cap):
            cap_error = "daily automation cap reached"
        elif actions_hour > int(settings.hourly_action_cap):
            cap_error = "hourly automation cap reached"
        if cap_error is not None:
            mention.action_status = "skipped"
            mention.action_error = cap_error
            mention.action_started_at = None
            await db.commit()
            return
        await db.commit()

        decision = await mention_policy.decide(db, channel, mention, settings)
        mention.decision = decision.action
        mention.decision_reason = decision.reason
        mention.decision_confidence = decision.confidence
        await db.commit()

        # A complaint or a low-confidence mention is a business ticket, not
        # just a row: open it in the unified queue (idempotent by Post id) so
        # the right branch owns it with an SLA. Internal triage, so it happens
        # even in dry-run.
        if decision.intent == "complaint" or decision.action == "escalate":
            from ...tickets.service import open_ticket

            await open_ticket(
                db,
                channel.user_id,
                source="mention",
                source_ref=mention.post_id,
                subject=f"X mention from @{mention.author_username or mention.author_id}",
                body=mention.text or "",
                severity="high" if decision.action == "escalate" else "medium",
                channel_id=channel.id,
            )
            await db.commit()

        if settings.dry_run:
            mention.action_status = "dry_run"
            await db.commit()
            return
        if decision.action in ("none", "escalate"):
            # escalate = low confidence: stays in the human draft queue.
            mention.action_status = "skipped"
            await db.commit()
            return

        token = await fresh_access_token(db, channel)
        client = XClient(token)
        user_id = channel.platform_user_id

        if decision.action in ("like", "like_reply"):
            meter = await budget.reserve(db, channel.user_id, "like_create")
            if not meter.allowed:
                mention.action_status = "skipped"
                mention.action_error = meter.reason
                await db.commit()
                return
            await client.post(f"/users/{user_id}/likes", {"tweet_id": mention.post_id})
            mention.liked_at = datetime.now(timezone.utc)

        if decision.action == "bookmark":
            meter = await budget.reserve(db, channel.user_id, "bookmark")
            if not meter.allowed:
                mention.action_status = "skipped"
                mention.action_error = meter.reason
                await db.commit()
                return
            await client.post(
                f"/users/{user_id}/bookmarks", {"tweet_id": mention.post_id}
            )

        if decision.reply_text:
            from . import mentions as _mentions

            await _mentions.send_reply(
                db,
                tenant_id=channel.user_id,
                mention_id=mention.id,
                text=decision.reply_text,
            )

        mention.action_status = "done"
        mention.action_error = None
        await db.commit()
    except Exception as e:  # noqa: BLE001 - recorded on the row, worker survives
        logger.warning("X mention automation failed mention=%s: %s", mention.id, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        if not claimed_here:
            return
        try:
            mention.action_status = "failed"
            mention.action_error = str(e)[:500]
            await db.commit()
        except Exception:  # noqa: BLE001 - nothing left to record on
            pass

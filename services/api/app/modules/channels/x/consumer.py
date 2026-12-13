"""X inbound DM -> AI reply -> outbound DM.

The reply text comes from the same generator WhatsApp/Instagram use (it takes
the platform as an argument); this module owns only X's transport, the reply
lifecycle on the inbound row, and the guards that stop it answering twice or
answering history.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..conversation_mode import MODE_AI, get_mode
from ..meta.consumer import _auto_reply_enabled, _generate_reply
from ..models import ChannelMessage
from ..service import hash_contact_phone
from . import budget
from .client import XClient, XError, XRateLimited
from .normalizer import InboundDm
from .send import send_dm, store_outbound
from .service import fresh_access_token

logger = logging.getLogger(__name__)

# Older than this is history (polling backfill), not a conversation to answer.
# X retains 30 days; nobody wants a reply to last week's DM.
REPLY_WINDOW = timedelta(minutes=10)


async def handle_inbound_dm(db, channel, dm: InboundDm) -> None:
    """Answer one inbound DM if the AI may, exactly once.

    The inbound row's ``ai_reply_status`` is the lifecycle: pending rows may
    be re-driven by a redelivery, terminal ones (sent/skipped/failed) never
    produce a second DM.
    """
    row = (
        await db.execute(
            select(ChannelMessage).where(
                ChannelMessage.platform_message_id == dm.event_id
            )
        )
    ).scalar_one_or_none()
    if row is None or row.ai_reply_status not in (None, "pending"):
        return

    async def _close(status: str, error: str | None = None) -> None:
        row.ai_reply_status = status
        row.ai_reply_error = error
        await db.commit()

    if not dm.text.strip():
        # Media-only DM: the generator only sees text, so there is nothing
        # honest to answer with. The placeholder row stays for a human.
        await _close("skipped")
        return

    if dm.created_at < datetime.now(timezone.utc) - REPLY_WINDOW:
        await _close("skipped")
        return

    # The newest inbound owns the reply: a burst of messages must produce one
    # answer, not one per message.
    newer = (
        await db.execute(
            select(ChannelMessage.id)
            .where(
                ChannelMessage.channel_id == channel.id,
                ChannelMessage.contact_phone_hash
                == hash_contact_phone(dm.sender_id),
                ChannelMessage.direction == "inbound",
                ChannelMessage.created_at > row.created_at,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if newer:
        await _close("skipped")
        return

    if not await _auto_reply_enabled(db, channel.id):
        await _close("skipped")
        return
    if await get_mode(db, channel.id, dm.sender_id) != MODE_AI:
        await _close("skipped")
        return
    meter = await budget.reserve(db, channel.user_id, "dm_create")
    if not meter.allowed:
        await _close("failed", meter.reason or "X monthly limit reached")
        return

    try:
        reply = await _generate_reply(
            db, channel, channel.user_id, dm.text,
            platform="X", contact=dm.sender_id,
        )
    except Exception as e:  # noqa: BLE001 - recorded on the row
        logger.warning("X reply generation failed channel=%s: %s", channel.id, e)
        await _close("failed", str(e)[:500])
        return

    try:
        token = await fresh_access_token(db, channel)
        sent = await send_dm(
            XClient(token), participant_id=dm.sender_id, text=reply
        )
    except XRateLimited as e:
        # The endpoint allows 15 requests / 15 min per user. A failed row is
        # honest; blindly retrying could double-send once the window resets.
        await _close("failed", f"rate limited; retry after {e.retry_after}s")
        return
    except XError as e:
        await _close("failed", str(e)[:500])
        return
    except Exception as e:  # noqa: BLE001 - recorded on the row
        await _close("failed", str(e)[:500])
        return

    await store_outbound(
        db, channel,
        contact_id=dm.sender_id,
        text=reply,
        dm_event_id=str(sent.get("dm_event_id") or ""),
        is_ai=True,
    )
    await _close("sent")

"""Outbound X DMs: send through the API and record the inbox row."""
from __future__ import annotations

import hashlib
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Channel, ChannelMessage
from ..service import encrypt_contact_phone, encrypt_message_content
from . import budget as x_budget
from .client import XClient, XError
from .service import fresh_access_token

logger = logging.getLogger(__name__)


async def send_dm(
    client: XClient,
    *,
    participant_id: str,
    text: str,
    media_ids: list[str] | None = None,
) -> dict:
    """Send one 1:1 DM; returns X's ``{dm_conversation_id, dm_event_id}``.

    The participant-addressed endpoint creates the conversation on the first
    message and reuses it afterwards, so no conversation id needs storing.
    """
    body: dict = {"text": text[:10_000]}
    if media_ids:
        body["attachments"] = [{"media_id": media_id} for media_id in media_ids]
    data = await client.post(
        f"/dm_conversations/with/{participant_id}/messages", body
    )
    return data["data"]


async def store_outbound(
    db: AsyncSession,
    channel: Channel,
    *,
    contact_id: str,
    text: str,
    dm_event_id: str,
    is_ai: bool,
) -> ChannelMessage:
    """Persist the sent DM with the same at-rest rules as every platform."""
    row = ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_message_id=dm_event_id[:200],
        direction="outbound",
        content=encrypt_message_content(text),
        content_type="text",
        status="sent",
        contact_phone=encrypt_contact_phone(contact_id),
        contact_phone_hash=hashlib.sha256(contact_id.encode()).hexdigest(),
        handled_by="ai" if is_ai else "human",
        is_ai=is_ai,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def dispatch_x(
    db, channel: Channel, contact_id: str, text: str
) -> tuple[str, str | None]:
    """The inbox send path's X branch: ``(provider id, error text)``.

    Errors are returned, not raised: ``send_message`` records the failure on
    the outbound row so the inbox never shows a rejected DM as sent.
    """
    try:
        # A human-sent DM costs the same X call as an AI one, so it draws on
        # the same monthly cap; refusing here records the failure on the row.
        meter = await x_budget.reserve(db, channel.user_id, "dm_create")
        if not meter.allowed:
            return "", (meter.reason or "X monthly limit reached")[:500]
        token = await fresh_access_token(db, channel)
        sent = await send_dm(
            XClient(token), participant_id=contact_id, text=text
        )
        return str(sent.get("dm_event_id") or ""), None
    except XError as e:
        return "", str(e)[:500]
    except Exception as e:  # noqa: BLE001 - recorded on the row, not raised
        logger.warning("X DM send failed channel=%s: %s", channel.id, e)
        return "", str(e)[:500]

"""XAA envelopes -> the internal shapes the inbox already understands."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class InboundDm:
    event_id: str
    sender_id: str
    sender_name: str
    sender_username: str
    sender_avatar: str
    text: str
    created_at: datetime
    conversation_id: str | None = None
    attachments: tuple[dict, ...] = ()


def _user(users: dict, user_id: str) -> dict:
    return (users.get(user_id) or {}).get("data") or {}


def normalize_dm(envelope: dict, *, connected_user_id: str) -> list[InboundDm]:
    """One envelope -> inbound DMs only; echoes of our own sends are dropped.

    The payload is X's legacy DM shape (``direct_message_events`` plus a
    ``users`` map) even when it arrived through the Activity API. Encrypted
    X Chat messages are a different event type and do not come through here.
    """
    payload = envelope.get("payload") or {}
    users = payload.get("users") or {}
    out: list[InboundDm] = []
    for event in payload.get("direct_message_events") or []:
        if not isinstance(event, dict) or event.get("type") != "message_create":
            continue
        create = event.get("message_create") or {}
        sender = str(create.get("sender_id") or "")
        recipient = str((create.get("target") or {}).get("recipient_id") or "")
        if not sender or sender == connected_user_id or recipient != connected_user_id:
            continue
        data = create.get("message_data") or {}
        author = _user(users, sender)
        attachments = data.get("attachments") or data.get("attachment") or ()
        out.append(InboundDm(
            event_id=str(event.get("id") or ""),
            sender_id=sender,
            sender_name=str(author.get("name") or author.get("username") or sender),
            sender_username=str(author.get("username") or ""),
            sender_avatar=str(author.get("profile_image_url") or ""),
            text=str(data.get("text") or ""),
            created_at=datetime.fromtimestamp(
                int(event.get("created_timestamp") or 0) / 1000, tz=timezone.utc
            ),
            attachments=tuple(attachments) if isinstance(attachments, list) else (),
        ))
    return [dm for dm in out if dm.event_id]


def normalize_dm_event(
    event: dict, users: list[dict], *, connected_user_id: str
) -> InboundDm | None:
    """One ``GET /2/dm_events`` item -> InboundDm, or None when not inbound.

    The lookup endpoint returns modern DmEvent objects with an
    ``includes.users`` list, not the legacy webhook shape.
    """
    if not isinstance(event, dict) or event.get("event_type") != "MessageCreate":
        return None
    sender = str(event.get("sender_id") or "")
    if not sender or sender == connected_user_id:
        return None
    author = next((u for u in users if str(u.get("id")) == sender), {})
    return InboundDm(
        event_id=str(event.get("id") or ""),
        sender_id=sender,
        sender_name=str(author.get("name") or author.get("username") or sender),
        sender_username=str(author.get("username") or ""),
        sender_avatar=str(author.get("profile_image_url") or ""),
        text=str(event.get("text") or ""),
        created_at=_parse_ts(event.get("created_at")),
        conversation_id=str(event.get("dm_conversation_id") or "") or None,
        attachments=tuple(event.get("attachments") or ())
        if isinstance(event.get("attachments"), list)
        else (),
    )


def _parse_ts(value) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)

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
    # When X includes the conversation's participants, the authenticated user
    # must be one of them; otherwise this event is not addressed to them (a
    # group DM they were removed from, or a malformed item).
    participants = event.get("participant_ids")
    if isinstance(participants, list) and participants:
        if connected_user_id not in {str(p) for p in participants}:
            return None
    author = next((u for u in users if str(u.get("id")) == sender), {})
    raw_attachments = event.get("attachments")
    if isinstance(raw_attachments, dict):
        attachments = (raw_attachments,)
    elif isinstance(raw_attachments, list):
        attachments = tuple(raw_attachments)
    else:
        attachments = ()
    return InboundDm(
        event_id=str(event.get("id") or ""),
        sender_id=sender,
        sender_name=str(author.get("name") or author.get("username") or sender),
        sender_username=str(author.get("username") or ""),
        sender_avatar=str(author.get("profile_image_url") or ""),
        text=str(event.get("text") or ""),
        created_at=_parse_ts(event.get("created_at")),
        conversation_id=str(event.get("dm_conversation_id") or "") or None,
        attachments=attachments,
    )


def _parse_ts(value) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        # A malformed timestamp must not masquerade as "now" (that would make
        # stale history look fresh and trigger a reply). Epoch sorts oldest
        # and the consumer's reply window skips it.
        return datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class InboundPost:
    post_id: str
    author_id: str
    author_name: str
    author_username: str
    text: str
    kind: str            # mention | reply | quote | repost
    conversation_id: str | None
    in_reply_to_post_id: str | None
    referenced_post_id: str | None
    created_at: datetime


_KINDS = {
    "post.mention.create": "mention",
    "post.reply.create": "reply",
    "post.quote.create": "quote",
    "post.repost.create": "repost",
}


def normalize_post_event(
    envelope: dict, *, connected_user_id: str
) -> InboundPost | None:
    """One XAA post event -> InboundPost, or None when it is not inbound.

    Covers mentions, replies, quotes and reposts; the Events worker decides
    which kinds are worth storing. The payload is a Post object and
    ``includes.users`` carries the author.
    """
    kind = _KINDS.get(str(envelope.get("event_type") or ""))
    payload = envelope.get("payload") or {}
    post_id = str(payload.get("id") or "")
    if kind is None or not post_id:
        return None
    author_id = str(payload.get("author_id") or "")
    if not author_id or author_id == connected_user_id:
        return None
    users = {
        str(user.get("id")): user
        for user in (envelope.get("includes") or {}).get("users") or []
    }
    author = users.get(author_id) or {}
    refs = payload.get("referenced_tweets") or []
    referenced = str((refs[0] or {}).get("id") or "") if refs else ""
    return InboundPost(
        post_id=post_id,
        author_id=author_id,
        author_name=str(author.get("name") or author.get("username") or author_id),
        author_username=str(author.get("username") or ""),
        text=str(payload.get("text") or ""),
        kind=kind,
        conversation_id=str(payload.get("conversation_id") or "") or None,
        in_reply_to_post_id=str(payload.get("in_reply_to_tweet_id") or "") or None,
        referenced_post_id=referenced or None,
        created_at=_parse_ts(payload.get("created_at")),
    )


def normalize_mention_item(
    item: dict, users: dict, *, connected_user_id: str
) -> InboundPost | None:
    """One ``GET /2/users/:id/mentions`` item -> InboundPost.

    The lookup endpoint returns Post objects with ``includes.users`` keyed by
    author, not the XAA envelope. The referenced Post tells a reply from a
    quote; no reference means a plain mention.
    """
    post_id = str(item.get("id") or "")
    author_id = str(item.get("author_id") or "")
    if not post_id or not author_id or author_id == connected_user_id:
        return None
    refs = item.get("referenced_tweets") or []
    ref = refs[0] if refs and isinstance(refs[0], dict) else {}
    kind = {
        "replied_to": "reply",
        "quoted": "quote",
        "retweeted": "repost",
    }.get(str(ref.get("type") or ""), "mention")
    author = users.get(author_id) or {}
    return InboundPost(
        post_id=post_id,
        author_id=author_id,
        author_name=str(author.get("name") or author.get("username") or author_id),
        author_username=str(author.get("username") or ""),
        text=str(item.get("text") or ""),
        kind=kind,
        conversation_id=str(item.get("conversation_id") or "") or None,
        in_reply_to_post_id=str(item.get("in_reply_to_tweet_id") or "") or None,
        referenced_post_id=str(ref.get("id") or "") or None,
        created_at=_parse_ts(item.get("created_at")),
    )

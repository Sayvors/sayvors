"""Approval-gated Google review reply edit/delete/batch action tools (P2).

Request-only tools for replies that live on Google (or pending drafts for the
batch publisher). Every tool writes an executable approval request; nothing
is posted, edited or deleted on Google until a human with ``reviews.publish``
and branch edit access approves (or workspace MCP Auto Pilot is enabled).
"""
from __future__ import annotations

from sqlalchemy import select

from ..auth import current_tenant
from ..scope import apply_channel_scope
from ..tooling import register_publish_request_tool
from .actions import _action_markdown, _create_action
from .common import location_label, session, short

_MAX_BATCH_REPLIES = 10
_MAX_REPLY_CHARS = 4000


def _owned_reply_query(tenant: str, reply_ids: list[str]):
    from ...channels.models import Channel, ReviewReply

    return apply_channel_scope(
        select(ReviewReply, Channel)
        .join(Channel, Channel.id == ReviewReply.channel_id)
        .where(
            Channel.user_id == tenant,
            ReviewReply.id.in_(reply_ids),
        ),
        Channel.id,
    )


@register_publish_request_tool
async def sayvors_request_review_reply_edit(
    reply_id: str,
    reply_text: str,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to edit a Google review reply and publish it.

    Works for a pending approval draft, a failed draft (retry with new text)
    or a reply already posted on Google. The text is not saved locally when
    the request is created; approval pushes it to Google through the existing
    ``updateReply`` pipeline and reports moderation/rejection visibly.

    Args:
        reply_id: Sayvors ReviewReply id from sayvors_list_review_replies.
        reply_text: new public reply text (1-4000 chars).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes on Google
        until a human with reviews.publish + branch edit approves (or
        workspace Auto Pilot is enabled).
    """
    tenant = current_tenant()
    ident = str(reply_id or "").strip()
    if not ident:
        return "A reply_id is required."
    text = str(reply_text or "").strip()
    if not text:
        return "reply_text cannot be empty."
    if len(text) > _MAX_REPLY_CHARS:
        return f"reply_text must be at most {_MAX_REPLY_CHARS} characters."

    async with session() as db:
        result = (
            await db.execute(_owned_reply_query(tenant, [ident]))
        ).first()
        if result is None:
            return f"Review reply '{ident}' not found in this workspace."
        reply, channel = result
        if reply.status not in ("pending_approval", "failed", "posted"):
            return (
                f"Reply cannot be edited in status '{reply.status}'. Only "
                "pending, failed or posted replies are editable."
            )
        old_text = (reply.reply_text or "").strip()
        if old_text == text and reply.status == "posted":
            return "reply_text is unchanged."
        label = location_label(channel)
        payload = {
            "title": f"Edit reply to {reply.rating}★ review at {short(label, 60)}",
            "text": text[:500],
            "reply_text": text,
            "old_reply_text": old_text[:4000],
            "citations": [
                f"Reply id: {reply.id} · Review: {reply.review_id}",
                f"Location: {label} · Reviewer: {short(reply.reviewer_name or 'Guest', 40)}",
            ],
            "warnings": [
                "Approving updates the public reply on Google (or publishes the edited draft).",
                "Google moderates review replies; a rejected update is reported visibly and the reply row is marked failed.",
                "Nothing changes until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "reply_id": reply.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="review_reply_edit",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_review_reply_delete(
    reply_id: str,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to delete a review reply posted on Google.

    Args:
        reply_id: Sayvors ReviewReply id from sayvors_list_review_replies
            whose status is posted.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is deleted until a
        human with reviews.publish + branch edit approves (or workspace Auto
        Pilot is enabled). Deletion is permanent on Google.
    """
    tenant = current_tenant()
    ident = str(reply_id or "").strip()
    if not ident:
        return "A reply_id is required."
    async with session() as db:
        result = (
            await db.execute(_owned_reply_query(tenant, [ident]))
        ).first()
        if result is None:
            return f"Review reply '{ident}' not found in this workspace."
        reply, channel = result
        if reply.status != "posted":
            return (
                f"Only a reply posted on Google can be deleted (status={reply.status}). "
                "Discard pending/failed drafts instead."
            )
        label = location_label(channel)
        payload = {
            "title": f"Delete Google reply to {reply.rating}★ review at {short(label, 60)}",
            "text": (
                f"Delete the public Google review reply from {label}.\n"
                f"- Reply: {short(reply.reply_text or '', 300)}"
            ),
            "citations": [
                f"Reply id: {reply.id} · Review: {reply.review_id}",
                f"Location: {label} · Reviewer: {short(reply.reviewer_name or 'Guest', 40)}",
            ],
            "warnings": [
                "Nothing has been deleted yet. Approving removes the public reply from Google.",
                "Deletion is permanent on Google and cannot be undone by Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "reply_id": reply.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="review_reply_delete",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_batch_review_replies(
    reply_ids: list[str],
    idempotency_key: str | None = None,
) -> str:
    """Request approval to publish up to 10 pending review replies at once.

    All replies must belong to the same Google location and be pending
    approval drafts (created by sayvors_draft_review_reply or the Outbox).
    One approval executes them sequentially through the same Google publish
    pipeline; each reply's published/failed/skipped result is reported.

    Args:
        reply_ids: 1-10 pending ReviewReply ids from
            sayvors_list_review_replies, all for one location.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link and the batch preview. Nothing
        is posted until a human with reviews.publish + branch edit approves
        (or workspace Auto Pilot is enabled).
    """
    tenant = current_tenant()
    ids = list(
        dict.fromkeys(str(rid).strip() for rid in (reply_ids or []) if str(rid).strip())
    )
    if not ids:
        return "Provide at least one pending review reply id."
    if len(ids) > _MAX_BATCH_REPLIES:
        return (
            f"A batch can publish at most {_MAX_BATCH_REPLIES} review replies."
        )
    async with session() as db:
        rows = (await db.execute(_owned_reply_query(tenant, ids))).all()
        by_id = {reply.id: (reply, channel) for reply, channel in rows}
        missing = [rid for rid in ids if rid not in by_id]
        if missing:
            return (
                "Review reply not found in this workspace: "
                + ", ".join(missing[:5])
            )
        channel_ids = {by_id[rid][1].id for rid in ids}
        if len(channel_ids) != 1:
            return "Select pending replies from one Google location at a time."
        channel = by_id[ids[0]][1]
        for rid in ids:
            reply, _channel = by_id[rid]
            if reply.status != "pending_approval":
                return (
                    f"Reply '{rid}' is not pending approval "
                    f"(status={reply.status}). Batch publish only handles "
                    "pending drafts."
                )
            if not (reply.reply_text or "").strip():
                return f"Reply '{rid}' has no text to publish."
        label = location_label(channel)
        items = [
            {
                "reply_id": by_id[rid][0].id,
                "review_id": by_id[rid][0].review_id,
                "rating": by_id[rid][0].rating,
                "reviewer": short(by_id[rid][0].reviewer_name or "Guest", 60),
                "reply_text": (by_id[rid][0].reply_text or "")[:300],
            }
            for rid in ids
        ]
        payload = {
            "title": f"Publish {len(ids)} review replies — {short(label, 60)}",
            "text": "\n".join(
                f"- {item['rating']}★ {item['reviewer']}: {item['reply_text']}"
                for item in items
            )[:4000],
            "reply_ids": ids,
            "items": items,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · replies: {len(ids)}"
            ],
            "warnings": [
                f"Approving publishes {len(ids)} replies sequentially to Google.",
                "Each reply is re-checked as still pending approval before posting; anything already posted, rejected or removed is skipped and reported.",
                "No reply is posted until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "reply_ids": ids}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="review_reply_batch_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

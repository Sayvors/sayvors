"""MCP Phase 3 action tools: routine writes + approval-gated action requests.

Write tools (``sayvors:write``) perform low-blast-radius internal ticket
changes. Publish/send/moderation tools (``sayvors:publish``) create approval
requests with ``execution_kind`` set; by default nothing external happens until
a logged-in Sayvors user with the matching permission approves in the web UI,
then the executor runs the existing domain pipeline and re-checks policy gates.
A workspace can explicitly enable MCP Auto Pilot (Settings -> Connections) so
new executable requests are approved by the workspace Auto Pilot actor and run
through the same executor immediately; drafts remain decision-only.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select

from ..approvals import (
    EXECUTABLE_KINDS,
    KIND_LABELS,
    REVIEW_REQUEST_FORBIDDEN_PATTERNS,
    create_request,
    decode_payload,
)
from ..auth import current_credential, current_tenant
from ..scope import (
    allowed_channel_ids,
    apply_channel_scope,
    is_channel_allowed,
    resolve_target_channel_id,
)
from ..tooling import register_publish_request_tool, register_write_tool
from .common import (
    as_of_line,
    clamp_int,
    location_label,
    no_location_message,
    now_utc,
    resolve_channel,
    resolve_google_channel,
    session,
    short,
    when,
)

_MODERATION_REASONS = ("spam", "abuse", "harassment", "policy_violation")


def _actor():
    cred = current_credential()
    if cred is None:
        return "direct", None, None
    return cred.kind, cred.credential_id, cred.client_id


async def _create_action(
    db,
    tenant: str,
    *,
    kind: str,
    target: dict,
    payload: dict,
    idempotency_key: str | None,
):
    if kind not in EXECUTABLE_KINDS:
        raise ValueError("Unsupported action kind.")
    actor_kind, actor_id, client_id = _actor()
    row, created = await create_request(
        db,
        tenant_id=tenant,
        kind=kind,
        target=target,
        payload=payload,
        idempotency_key=idempotency_key,
        execution_kind=kind,
        actor_kind=actor_kind,
        actor_id=actor_id,
        actor_client_id=client_id,
    )
    if created and row.execution_kind is not None:
        from .. import autopilot

        if await autopilot.auto_approve_enabled(db, tenant, kind):
            queued_row = await autopilot.auto_approve_and_execute(
                db, tenant_id=tenant, request_id=row.id
            )
            if queued_row is not None:
                row = queued_row
    return row, created


def _action_markdown(row, created: bool) -> str:
    payload = decode_payload(row.payload_encrypted)
    lines = [
        f"# Action request — {KIND_LABELS.get(row.kind, row.kind)}",
        as_of_line(),
        f"- Request id: {row.id} · Status: {row.status} · Approval link: /dashboard/approvals/{row.id}",
        f"- Execution kind: {row.execution_kind} · Scope: sayvors:publish",
    ]
    if not created:
        lines.append("- Existing request returned (idempotent replay).")
    display_title = payload.get("action_title") or payload.get("title")
    if display_title:
        lines.append(f"- Title: {short(display_title, 140)}")
    if payload.get("text"):
        lines.extend(["", "## Text", str(payload["text"])])
    if payload.get("contact"):
        lines.append(f"- Recipient: {short(payload['contact'], 80)}")
    if payload.get("channel"):
        lines.append(f"- Channel: {payload['channel']}")
    if payload.get("action"):
        lines.append(f"- Moderation action: {payload['action']} · reason: {payload.get('reason_code') or '-'}")
    citations = payload.get("citations") or []
    if citations:
        lines.extend(["", "## Grounding / target"])
        lines.extend(f"- {item}" for item in citations[:10])
    warnings = payload.get("warnings") or []
    if warnings:
        lines.extend(["", "## Warnings"])
        lines.extend(f"- {item}" for item in warnings[:10])
    if row.status == "executed":
        result = row.result_ref if isinstance(row.result_ref, dict) else {}
        summary = str(result.get("summary") or "").strip()
        lines.extend(["", "## Result", "- Executed via workspace MCP Auto Pilot (no manual approval required)."])
        if summary:
            lines.append(f"- Result: {summary}")
        if result:
            lines.append(f"- Details: {str(result)[:1500]}")
    elif row.status == "failed":
        lines.extend(
            [
                "",
                "## Result",
                f"- Auto Pilot execution failed: {short(row.error or 'unknown error', 500)}",
                "- The request is recorded as failed; fix the cause and create a new request.",
            ]
        )
    elif row.status in ("queued", "executing"):
        auto = "Auto Pilot " in str(row.decision_note or "")
        lines.extend(
            [
                "",
                "## Result",
                (
                    "- Approved via workspace MCP Auto Pilot and queued for background execution."
                    if auto
                    else "- Approved and queued for background execution."
                ),
                "- The unified jobs worker runs it with the same permission and policy checks; "
                f"track status at /dashboard/approvals/{row.id}.",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "- Nothing has run yet. Approving this request in Sayvors executes it through the "
                "existing domain pipeline after re-checking permission and policy gates. "
                "It never executes from an MCP tool call unless workspace MCP Auto Pilot is enabled.",
            ]
        )
    return "\n".join(lines)


async def _resolve_comment(db, tenant: str, comment_id: str):
    from ...channels.models import Channel, ChannelComment

    ident = str(comment_id or "").strip()
    if not ident:
        return None, None
    result = (
        await db.execute(
            apply_channel_scope(
                select(ChannelComment, Channel)
                .join(Channel, Channel.id == ChannelComment.channel_id)
                .where(
                    Channel.user_id == tenant,
                    ChannelComment.deleted_at.is_(None),
                    (ChannelComment.id == ident)
                    | (ChannelComment.platform_comment_id == ident),
                )
                .order_by(ChannelComment.created_at.desc())
                .limit(1),
                Channel.id,
            )
        )
    ).first()
    return result if result else (None, None)


async def _resolve_mention(db, tenant: str, mention_id: str):
    from ...channels.models import Channel, XMention

    result = (
        await db.execute(
            apply_channel_scope(
                select(XMention, Channel)
                .join(Channel, Channel.id == XMention.channel_id)
                .where(
                    Channel.user_id == tenant,
                    XMention.id == str(mention_id or "").strip(),
                ),
                Channel.id,
            )
        )
    ).first()
    return result if result else (None, None)


async def _resolve_thread(db, tenant: str, thread_id: str | None, channel_id: str | None, contact: str | None):
    from ...channels.models import Channel, ChannelThread
    from ...channels.service import hash_contact_phone

    if thread_id:
        result = (
            await db.execute(
                apply_channel_scope(
                    select(ChannelThread, Channel)
                    .join(Channel, Channel.id == ChannelThread.channel_id)
                    .where(
                        ChannelThread.id == str(thread_id).strip(),
                        Channel.user_id == tenant,
                    ),
                    Channel.id,
                )
            )
        ).first()
        return result if result else (None, None)
    if not channel_id:
        return None, None
    channel = await resolve_channel(db, tenant, channel_id)
    if channel is None:
        return None, None
    conds = []
    if contact and contact != "unknown":
        conds.append(ChannelThread.contact_phone == contact)
        digits = "".join(ch for ch in contact if ch.isdigit())
        if len(digits) >= 6:
            conds.append(ChannelThread.contact_phone_hash == hash_contact_phone(digits))
        cond = (
            conds[0]
            if len(conds) == 1
            else (conds[0] | conds[1])
        )
    else:
        cond = ChannelThread.contact_phone.is_(None)
    thread = (
        await db.execute(
            select(ChannelThread).where(
                ChannelThread.channel_id == channel.id, cond
            )
        )
    ).scalar_one_or_none()
    return (thread, channel) if thread is not None else (None, None)


@register_write_tool
async def sayvors_open_ticket(
    source: str = "manual",
    source_ref: str | None = None,
    channel_id: str | None = None,
    subject: str = "",
    body: str = "",
    severity: str = "medium",
    idempotency_key: str | None = None,
) -> str:
    """Open a support ticket (write scope, idempotent by source ref).

    Args:
        source: manual, review, comment, mention, dm, survey.
        source_ref: caller reference; defaults to idempotency_key for manual.
        channel_id: optional owned channel/location id.
        subject: short ticket subject.
        body: ticket body (plain text, stored encrypted).
        severity: critical, high, medium or low.
        idempotency_key: alias for source_ref when source_ref is omitted.

    Returns:
        Markdown with ticket id/status/severity and link, or the existing
        ticket when the source reference already exists.
    """
    from ...tickets import service as tickets_service
    from ...tickets.models import Ticket

    tenant = current_tenant()
    src = (source or "manual").strip().lower()
    if src not in tickets_service.SOURCES:
        return "source must be one of: manual, review, comment, mention, dm, survey."
    sev = (severity or "medium").strip().lower()
    if sev not in tickets_service.SEVERITIES:
        sev = "medium"
    ref = (source_ref or idempotency_key or "").strip()
    if not ref:
        return "Provide source_ref or idempotency_key so ticket creation is idempotent."
    if len(ref) > 200:
        return "source_ref/idempotency_key must be at most 200 characters."
    subj = (subject or "").strip()[:300]
    text = (body or "").strip()[:4000]
    if not subj and not text:
        return "Provide a subject or body for the ticket."
    if not subj:
        subj = text[:80]
    async with session() as db:
        channel = None
        if channel_id:
            channel = await resolve_channel(db, tenant, channel_id)
            if channel is None:
                return f"No channel '{channel_id}' in this workspace."
        elif allowed_channel_ids() is not None:
            return (
                "This MCP connection is restricted to selected locations: "
                "provide channel_id when opening a ticket."
            )
        row = await tickets_service.open_ticket(
            db,
            tenant,
            source=src,
            source_ref=ref,
            subject=subj,
            body=text,
            severity=sev,
            channel_id=channel.id if channel else None,
        )
        if row is None:
            existing = (
                await db.execute(
                    select(Ticket).where(
                        Ticket.tenant_id == tenant,
                        Ticket.source == src,
                        Ticket.source_ref == ref,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                return "Ticket could not be opened."
            return (
                f"Ticket already exists (idempotent): id {existing.id} · "
                f"status {existing.status} · severity {existing.severity} · link /dashboard/tickets"
            )
        await db.commit()
        await db.refresh(row)
        return "\n".join(
            [
                "# Ticket opened",
                as_of_line(),
                f"- Ticket id: {row.id} · Status: {row.status} · Severity: {row.severity}",
                f"- Source: {row.source} ({row.source_ref})"
                + (f" · Channel: {location_label(channel)}" if channel else ""),
                f"- SLA due: {when(row.sla_due_at)}",
                "- Dashboard: /dashboard/tickets",
            ]
        )


@register_write_tool
async def sayvors_assign_ticket(
    ticket_id: str,
    assignee_id: str | None = None,
    assignee_email: str | None = None,
    acknowledge: bool = True,
) -> str:
    """Assign a ticket to a workspace member (optionally acknowledge it).

    Args:
        ticket_id: ticket id from sayvors_list_tickets.
        assignee_id: user id of a workspace member.
        assignee_email: workspace member email (alternative to assignee_id).
        acknowledge: also move an open ticket to acknowledged.

    Returns:
        Markdown with updated ticket assignment/status. Idempotent by design.
    """
    from ...team.models import TeamMember
    from ...tickets import service as tickets_service
    from ...tickets.models import Ticket
    from ...users.models import User

    tenant = current_tenant()
    if not assignee_id and not assignee_email:
        return "Provide assignee_id or assignee_email."
    async with session() as db:
        ticket = (
            await db.execute(
                apply_channel_scope(
                    select(Ticket).where(
                        Ticket.id == str(ticket_id or "").strip(),
                        Ticket.tenant_id == tenant,
                    ),
                    Ticket.channel_id,
                )
            )
        ).scalar_one_or_none()
        if ticket is None:
            return f"Ticket '{ticket_id}' not found in this workspace."
        if ticket.status not in ("open", "acknowledged"):
            return f"Only open or acknowledged tickets can be assigned (status={ticket.status})."
        assignee = None
        if assignee_id:
            assignee = await db.get(User, str(assignee_id).strip())
            if assignee is None or not (
                assignee.id == tenant or getattr(assignee, "tenant_id", None) == tenant
            ):
                assignee = None
        elif assignee_email:
            email = str(assignee_email).strip().lower()
            member = (
                await db.execute(
                    select(TeamMember).where(
                        TeamMember.tenant_id == tenant,
                        TeamMember.email == email,
                    )
                )
            ).scalar_one_or_none()
            if member is not None and member.user_id:
                candidate = await db.get(User, member.user_id)
                if candidate is not None:
                    assignee = candidate
            if assignee is None:
                owner = await db.get(User, tenant)
                if owner is not None and (getattr(owner, "email", "") or "").lower() == email:
                    assignee = owner
        if assignee is None:
            return "Assignee not found as an active member of this workspace."
        updated = await tickets_service.update_ticket(
            db,
            ticket,
            status="acknowledged" if acknowledge else None,
            assigned_to=assignee.id,
        )
        return "\n".join(
            [
                "# Ticket updated",
                as_of_line(),
                f"- Ticket id: {updated.id} · Status: {updated.status} · Severity: {updated.severity}",
                f"- Assigned to: {assignee.id} · SLA due: {when(updated.sla_due_at)}",
                "- Dashboard: /dashboard/tickets",
            ]
        )


@register_write_tool
async def sayvors_resolve_ticket(ticket_id: str, resolution_note: str) -> str:
    """Resolve a support ticket with a bounded resolution note.

    Args:
        ticket_id: ticket id from sayvors_list_tickets.
        resolution_note: what was done (max 2000 chars).

    Returns:
        Markdown with updated ticket status/resolution time. Idempotent when
        the ticket is already resolved with the same state.
    """
    from ...tickets import service as tickets_service
    from ...tickets.models import Ticket

    tenant = current_tenant()
    note = (resolution_note or "").strip()[:2000]
    if not note:
        return "A resolution_note is required."
    async with session() as db:
        ticket = (
            await db.execute(
                apply_channel_scope(
                    select(Ticket).where(
                        Ticket.id == str(ticket_id or "").strip(),
                        Ticket.tenant_id == tenant,
                    ),
                    Ticket.channel_id,
                )
            )
        ).scalar_one_or_none()
        if ticket is None:
            return f"Ticket '{ticket_id}' not found in this workspace."
        if ticket.status == "resolved":
            return (
                f"Ticket {ticket.id} is already resolved (idempotent). "
                f"Resolution note: {short(ticket.resolution_note or '-', 160)}"
            )
        if ticket.status == "dismissed":
            return "A dismissed ticket cannot be resolved."
        updated = await tickets_service.update_ticket(
            db, ticket, status="resolved", resolution_note=note
        )
        return "\n".join(
            [
                "# Ticket resolved",
                as_of_line(),
                f"- Ticket id: {updated.id} · Status: {updated.status} · Resolved at: {when(updated.resolved_at)}",
                f"- Resolution note: {short(updated.resolution_note or '', 300)}",
                "- Dashboard: /dashboard/tickets",
            ]
        )


@register_write_tool
async def sayvors_cancel_draft(request_id: str) -> str:
    """Cancel a pending draft or action request created by this workspace.

    Args:
        request_id: approval request id from a draft/action tool response.

    Returns:
        Markdown confirming cancellation (idempotent if already cancelled).
        Only pending requests can be cancelled; approved/executed rows are
        immutable history.
    """
    from ..models import McpApprovalEvent, McpApprovalRequest

    tenant = current_tenant()
    ident = str(request_id or "").strip()
    if not ident:
        return "A request_id is required."
    async with session() as db:
        row = (
            await db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.id == ident,
                    McpApprovalRequest.tenant_id == tenant,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return f"Draft/request '{ident}' not found in this workspace."
        if allowed_channel_ids() is not None:
            target_channel = await resolve_target_channel_id(
                db, tenant, row.target or {}
            )
            if not target_channel or not is_channel_allowed(target_channel):
                return f"Draft/request '{ident}' not found in this workspace."
        if row.status == "cancelled":
            return f"Draft/request {row.id} is already cancelled (idempotent)."
        if row.status != "pending":
            return f"Only pending drafts/requests can be cancelled (status={row.status})."
        row.status = "cancelled"
        actor_kind, actor_id, _client = _actor()
        db.add(
            McpApprovalEvent(
                request_id=row.id,
                tenant_id=row.tenant_id,
                action="cancelled",
                actor_kind=actor_kind,
                actor_id=actor_id,
                note="Cancelled via MCP write tool",
            )
        )
        await db.commit()
        return "\n".join(
            [
                "# Draft cancelled",
                as_of_line(),
                f"- Request id: {row.id} · Kind: {row.kind} · Status: {row.status}",
                "- Nothing was executed.",
            ]
        )


# ── Publish/send/moderation requests (approval-gated execution) ───────────────


@register_publish_request_tool
async def sayvors_request_review_reply_publish(
    reply_id: str, idempotency_key: str | None = None
) -> str:
    """Request approval to publish an existing pending Google review reply.

    Args:
        reply_id: pending ReviewReply id from sayvors_list_review_replies.
        idempotency_key: optional key; replaying it returns the same request.

    Returns:
        Markdown with request id and approval link. Nothing is posted until a
        human with reviews.publish approves; then the Google publish pipeline
        runs and re-checks the reply is still pending.
    """
    from ...channels.models import Channel, ReviewReply

    tenant = current_tenant()
    ident = str(reply_id or "").strip()
    if not ident:
        return "A reply_id is required."
    async with session() as db:
        result = (
            await db.execute(
                apply_channel_scope(
                    select(ReviewReply, Channel)
                    .join(Channel, Channel.id == ReviewReply.channel_id)
                    .where(
                        Channel.user_id == tenant,
                        ReviewReply.id == ident,
                    ),
                    Channel.id,
                )
            )
        ).first()
        if result is None:
            return f"Review reply '{ident}' not found in this workspace."
        reply, channel = result
        if reply.status != "pending_approval":
            return f"Reply is not pending approval (status={reply.status})."
        payload = {
            "title": f"Publish reply to {reply.rating}★ review at {location_label(channel)}",
            "text": (reply.reply_text or "")[:500],
            "citations": [
                f"Reply id: {reply.id} · Review: {reply.review_id}",
                f"Location: {location_label(channel)} · Reviewer: {short(reply.reviewer_name or 'Guest', 40)}",
            ],
            "warnings": [
                "Publishing sends the public reply to Google; approval re-checks that the reply is still pending.",
                "Nothing is posted until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "reply_id": reply.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="review_reply_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_comment_reply_publish(
    comment_id: str | None = None,
    text: str | None = None,
    draft_request_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to publish a public IG/FB comment reply.

    Args:
        comment_id: stored comment id/platform id.
        text: reply text (1-2000 chars); optional when draft_request_id supplies it.
        draft_request_id: optional approved/pending comment_reply draft to reuse.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is posted until approved.
    """
    from ...channels.models import ChannelComment

    tenant = current_tenant()
    draft_text = None
    draft_channel_id = None
    draft_comment_id = None
    if draft_request_id:
        from ..models import McpApprovalRequest

        async with session() as db:
            draft = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.id == str(draft_request_id).strip(),
                        McpApprovalRequest.tenant_id == tenant,
                    )
                )
            ).scalar_one_or_none()
            if draft is None or draft.kind != "comment_reply":
                return "draft_request_id is not a comment_reply draft in this workspace."
            if draft.status not in ("pending", "approved"):
                return f"Draft is {draft.status}; create a new draft instead."
            draft_payload = decode_payload(draft.payload_encrypted)
            draft_text = str(draft_payload.get("text") or "").strip()
            draft_channel_id = str((draft.target or {}).get("channel_id") or "")
            draft_comment_id = str((draft.target or {}).get("comment_id") or "")
    comment_id = (comment_id or draft_comment_id or "").strip()
    reply_text = (text if text is not None else draft_text or "").strip()[:2000]
    if not comment_id:
        return "A comment_id (or draft_request_id) is required."
    if not reply_text:
        return "Reply text is required."
    async with session() as db:
        comment, channel = await _resolve_comment(db, tenant, comment_id)
        if comment is None or channel is None:
            return "Comment not found in this workspace."
        if draft_channel_id and channel.id != draft_channel_id:
            return "Draft comment does not match the referenced comment."
        if comment.direction != "inbound":
            return "Only inbound comments can be replied to."
        if channel.platform not in ("instagram", "facebook"):
            return "Only Instagram/Facebook comment replies are supported."
        payload = {
            "title": f"Publish comment reply on {location_label(channel)}",
            "text": reply_text,
            "citations": [
                f"Comment id: {comment.platform_comment_id or comment.id} · Channel: {channel.platform}",
                "Draft id: " + str(draft_request_id) if draft_request_id else "Provided directly by caller",
            ],
            "warnings": [
                "Public comment replies are public speech; approving posts the exact text shown.",
                "Nothing is posted until you approve in Sayvors.",
            ],
        }
        target = {
            "channel_id": channel.id,
            "comment_id": comment.platform_comment_id or comment.id,
        }
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="comment_reply_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_comment_moderation(
    comment_id: str,
    action: str,
    reason_code: str,
    note: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to hide or delete an IG/FB comment for spam/abuse.

    Args:
        comment_id: stored comment id/platform id.
        action: hide or delete.
        reason_code: spam, abuse, harassment or policy_violation.
        note: optional reviewer note stored with the request.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Requires an allowed abuse
        reason code; criticism alone is never hidden. Nothing changes until
        a human with channels.edit approves.
    """
    tenant = current_tenant()
    act = (action or "").strip().lower()
    if act not in ("hide", "delete"):
        return "action must be hide or delete."
    reason = (reason_code or "").strip().lower()
    if reason not in _MODERATION_REASONS:
        return "reason_code must be one of: spam, abuse, harassment, policy_violation."
    async with session() as db:
        comment, channel = await _resolve_comment(db, tenant, comment_id)
        if comment is None or channel is None:
            return "Comment not found in this workspace."
        if comment.direction != "inbound":
            return "Only inbound comments can be moderated."
        if channel.platform not in ("instagram", "facebook"):
            return "Only Instagram/Facebook comments can be moderated."
        payload = {
            "title": f"{'Hide' if act == 'hide' else 'Delete'} comment on {location_label(channel)} ({reason})",
            "action": act,
            "reason_code": reason,
            "note": (note or "").strip()[:500] or None,
            "text": f"Comment excerpt: {short(comment.content or '', 160)}",
            "citations": [
                f"Comment id: {comment.platform_comment_id or comment.id} · Channel: {channel.platform}",
                f"Reason code: {reason}",
            ],
            "warnings": [
                "Moderation must only target spam/abuse/harassment/policy violations; never hide legitimate criticism.",
                "Nothing is changed until you approve in Sayvors.",
            ],
        }
        target = {
            "channel_id": channel.id,
            "comment_id": comment.platform_comment_id or comment.id,
        }
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="comment_moderation",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_mention_reply_publish(
    mention_id: str | None = None,
    text: str | None = None,
    draft_request_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to post a <=280 char public X reply to a mention.

    Args:
        mention_id: mention id from sayvors_list_mentions.
        text: reply text (<=280 chars); optional with draft_request_id.
        draft_request_id: optional mention_reply draft to reuse.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is posted until a
        human with channels.edit approves; X budget is re-checked at execution.
    """
    tenant = current_tenant()
    draft_text = None
    draft_mention_id = None
    draft_channel_id = None
    if draft_request_id:
        from ..models import McpApprovalRequest

        async with session() as db:
            draft = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.id == str(draft_request_id).strip(),
                        McpApprovalRequest.tenant_id == tenant,
                    )
                )
            ).scalar_one_or_none()
            if draft is None or draft.kind != "mention_reply":
                return "draft_request_id is not a mention_reply draft in this workspace."
            if draft.status not in ("pending", "approved"):
                return f"Draft is {draft.status}; create a new draft instead."
            draft_payload = decode_payload(draft.payload_encrypted)
            draft_text = str(draft_payload.get("text") or "").strip()
            draft_mention_id = str((draft.target or {}).get("mention_id") or "")
            draft_channel_id = str((draft.target or {}).get("channel_id") or "")
    mention_id = (mention_id or draft_mention_id or "").strip()
    reply_text = (text if text is not None else draft_text or "").strip()
    if not mention_id:
        return "A mention_id (or draft_request_id) is required."
    if not reply_text:
        return "Reply text is required."
    if len(reply_text) > 280:
        return "X reply text must be at most 280 characters."
    async with session() as db:
        mention, channel = await _resolve_mention(db, tenant, mention_id)
        if mention is None or channel is None:
            return "Mention not found in this workspace."
        if draft_channel_id and channel.id != draft_channel_id:
            return "Draft mention does not match the referenced mention."
        if mention.status in ("sent", "sending") or mention.reply_post_id:
            return "This mention already has a sent/in-flight reply."
        payload = {
            "title": f"Publish X reply to @{mention.author_username or 'mention'}",
            "text": reply_text,
            "citations": [
                f"Mention id: {mention.id} · Post id: {mention.post_id}",
                "Draft id: " + str(draft_request_id) if draft_request_id else "Provided directly by caller",
            ],
            "warnings": [
                "X API calls are metered; execution re-checks the X budget and that the mention is still open.",
                "Nothing is posted until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "mention_id": mention.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="mention_reply_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_dm_reply_publish(
    thread_id: str | None = None,
    channel_id: str | None = None,
    contact: str | None = None,
    text: str | None = None,
    draft_request_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to send a DM reply in an inbox conversation.

    Args:
        thread_id: thread id from sayvors_list_conversations.
        channel_id: optional channel id with contact alternative.
        contact: thread contact key with channel_id.
        text: reply text (1-4000 chars); optional with draft_request_id.
        draft_request_id: optional dm_reply draft to reuse.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is sent until a human
        with inbox.reply approves; execution re-checks the 24h window/consent
        and stores visible failed rows if the provider rejects.
    """
    tenant = current_tenant()
    draft_text = None
    draft_thread_id = None
    draft_channel_id = None
    if draft_request_id:
        from ..models import McpApprovalRequest

        async with session() as db:
            draft = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.id == str(draft_request_id).strip(),
                        McpApprovalRequest.tenant_id == tenant,
                    )
                )
            ).scalar_one_or_none()
            if draft is None or draft.kind != "dm_reply":
                return "draft_request_id is not a dm_reply draft in this workspace."
            if draft.status not in ("pending", "approved"):
                return f"Draft is {draft.status}; create a new draft instead."
            draft_payload = decode_payload(draft.payload_encrypted)
            draft_text = str(draft_payload.get("text") or "").strip()
            draft_thread_id = str((draft.target or {}).get("thread_id") or "")
            draft_channel_id = str((draft.target or {}).get("channel_id") or "")
    thread_id = (thread_id or draft_thread_id or "").strip() or None
    channel_id = (channel_id or draft_channel_id or "").strip() or None
    reply_text = (text if text is not None else draft_text or "").strip()[:4000]
    if not reply_text:
        return "Reply text is required."
    async with session() as db:
        thread, channel = await _resolve_thread(
            db, tenant, thread_id, channel_id, contact
        )
        if thread is None or channel is None:
            return "Conversation not found in this workspace."
        if draft_thread_id and thread.id != draft_thread_id:
            return "Draft conversation does not match the referenced thread."
        payload = {
            "title": f"Send DM reply to {short(thread.contact_name or 'contact', 50)}",
            "text": reply_text,
            "citations": [
                f"Thread id: {thread.id} · Channel: {channel.platform} · {location_label(channel)}",
                "Draft id: " + str(draft_request_id) if draft_request_id else "Provided directly by caller",
            ],
            "warnings": [
                "Execution re-checks the 24h WhatsApp/Instagram/Facebook window and template/consent rules; provider failures stay visible as failed inbox rows.",
                "Nothing is sent until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "thread_id": thread.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="dm_reply_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_post_publish(
    platform: str,
    location_id: str | None = None,
    channel_id: str | None = None,
    text: str = "",
    title: str | None = None,
    link: str | None = None,
    image_urls: list[str] | None = None,
    post_type: str = "update",
    schedule_at: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to publish a Google, Instagram or Facebook post.

    Args:
        platform: google, instagram or facebook.
        location_id: Google location id (google platform).
        channel_id: owned social channel id (instagram/facebook) or Google channel id.
        text: caption/description/message (required).
        title: optional Google post title.
        link: optional Facebook link URL.
        image_urls: optional public http(s) image URLs (required for Instagram).
        post_type: Google post type update, event or offer.
        schedule_at: optional ISO datetime future (Google only).
        start_date/end_date: required for Google event/offer.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing publishes until a human
        with posts.publish approves; execution re-checks provider inputs.
    """
    from ...profile.facts_store import get_facts

    tenant = current_tenant()
    plat = (platform or "").strip().lower()
    if plat not in ("google", "instagram", "facebook"):
        return "platform must be google, instagram or facebook."
    body_text = (text or "").strip()[:2000]
    if not body_text:
        return "text is required for a post."
    urls = [str(u).strip() for u in (image_urls or []) if str(u).strip()]
    if len(urls) > 10:
        return "At most 10 image URLs are supported."
    for url in urls:
        if not re.match(r"^https?://", url, re.IGNORECASE):
            return "image_urls must be public http(s) URLs."
    if plat == "instagram" and not urls:
        return "Instagram posts require at least one public image URL."
    if plat != "google" and schedule_at:
        return "Scheduling is supported for Google posts only in this phase."
    if plat == "google":
        ptype = (post_type or "update").strip().lower()
        if ptype not in ("update", "event", "offer"):
            return "post_type must be update, event or offer."
        if ptype == "event" and not start_date:
            return "Google events require start_date."
        if ptype == "offer" and (not start_date or not end_date):
            return "Google offers require start_date and end_date."
        if schedule_at:
            try:
                when_dt = datetime.fromisoformat(schedule_at.replace("Z", "+00:00"))
                if when_dt.tzinfo is None:
                    when_dt = when_dt.replace(tzinfo=timezone.utc)
                if when_dt <= now_utc():
                    return "schedule_at must be in the future."
            except ValueError:
                return "schedule_at must be an ISO datetime."
    async with session() as db:
        if plat == "google":
            reference = location_id or channel_id
            if not reference:
                return "location_id (or channel_id) is required for a Google post."
            channel = await resolve_google_channel(db, tenant, reference)
            if channel is None:
                return no_location_message(reference)
        else:
            if not channel_id:
                return "channel_id is required for Instagram/Facebook posts."
            channel = await resolve_channel(db, tenant, channel_id)
            if channel is None or channel.platform != plat:
                return f"No {plat} channel '{channel_id}' in this workspace."
        facts = await get_facts(db, tenant) or {}
        business = (facts.get("business") or {}).get("name") or "Sayvors"
        payload = {
            "action_title": f"Publish {plat} post — {short(title or body_text, 60)}",
            "platform": plat,
            "text": body_text,
            "title": (title or "").strip()[:500] or None,
            "link": (link or "").strip()[:1000] or None,
            "image_urls": urls,
            "post_type": (post_type or "update").strip().lower(),
            "schedule_at": schedule_at,
            "start_date": start_date,
            "end_date": end_date,
            "business_name": str(business)[:255],
            "citations": [
                f"Target: {location_label(channel)} · Platform: {plat}",
                "Content provided by caller; no prices/claims were invented.",
            ],
            "warnings": [
                "Publishing posts to the live profile; approving is the final human check.",
                "Use real photos of your own business and verify claims/offer terms before approving.",
                "Nothing is published until you approve in Sayvors.",
            ],
        }
        target = {"channel_id": channel.id, "platform": plat}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="post_publish",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_review_request_send(
    location_id: str | None = None,
    contact: str | None = None,
    channel: str | None = None,
    contact_name: str | None = None,
    timing: str | None = None,
    text: str | None = None,
    draft_request_id: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to send one compliant review request to a contact.

    Args:
        location_id: Google location id (required unless draft_request_id).
        contact: recipient phone/email (stored encrypted in the request).
        channel: whatsapp, email or sms.
        contact_name: optional recipient name.
        timing: optional timing note.
        text: optional ask text; otherwise built from stored facts/review link.
        draft_request_id: optional review_request draft to reuse its text/target.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing is sent until a human
        with reviews.reply approves; execution requires an active campaign,
        re-runs the compliance gate, and uses the per-recipient hosted tracked
        link rendered from the public Sayvors review page URL.
    """
    from ...analytics.review_requests import (
        resolve_review_url,
        review_share_link_for_channel,
    )

    tenant = current_tenant()
    ask_channel = (channel or "whatsapp").strip().lower()
    if channel is not None and ask_channel not in ("whatsapp", "email", "sms"):
        return "channel must be whatsapp, email or sms."
    recipient = (contact or "").strip()[:255]
    if not recipient:
        return "A recipient contact (phone or email) is required."
    draft_text = None
    draft_channel_id = None
    draft_ask_channel = None
    if draft_request_id:
        from ..models import McpApprovalRequest

        async with session() as db:
            draft = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.id == str(draft_request_id).strip(),
                        McpApprovalRequest.tenant_id == tenant,
                    )
                )
            ).scalar_one_or_none()
            if draft is None or draft.kind != "review_request":
                return "draft_request_id is not a review_request draft in this workspace."
            if draft.status not in ("pending", "approved"):
                return f"Draft is {draft.status}; create a new draft instead."
            draft_payload = decode_payload(draft.payload_encrypted)
            draft_text = str(draft_payload.get("text") or "").strip()
            draft_channel_id = str((draft.target or {}).get("channel_id") or "")
            draft_ask_channel = str((draft.target or {}).get("review_channel") or "")
    async with session() as db:
        if draft_channel_id:
            channel_id = draft_channel_id
            channel_row = await resolve_google_channel(db, tenant, channel_id)
        else:
            if not location_id:
                return "location_id (or draft_request_id) is required."
            channel_row = await resolve_google_channel(db, tenant, location_id)
        if channel_row is None:
            if draft_request_id and not location_id:
                return "Review-request draft not found in this workspace."
            return no_location_message(location_id or "")
        if (
            channel is None
            and ask_channel == "whatsapp"
            and draft_ask_channel in ("whatsapp", "email", "sms")
        ):
            ask_channel = draft_ask_channel
        if ask_channel not in ("whatsapp", "email", "sms"):
            return "channel must be whatsapp, email or sms."
        google_review_url = await resolve_review_url(db, tenant, channel_row.id)
        if not google_review_url:
            return "No Google review link is configured for this location."
        review_url = (
            review_share_link_for_channel(channel_row) or google_review_url
        )
        facts = await get_facts_safe(db, tenant)
        business = _business_name_from(facts)
        if business == "our business":
            business = location_label(channel_row)
        body_text = (text if text is not None else draft_text or "").strip()
        if not body_text:
            if any("\u0600" <= ch <= "\u06ff" for ch in (contact_name or "")):
                greeting = (contact_name or "").strip() or "بك"
                body_text = (
                    f"أهلاً {greeting}، شكراً لزيارتك {business}! إذا أمكن، شاركنا تجربتك "
                    f"على Google — رأيك يساعدنا على التحسن: {review_url}"
                )
            else:
                greeting = f"Hi {contact_name}" if contact_name else "Hi there"
                body_text = (
                    f"{greeting}, thanks for visiting {business}! If you have a moment, "
                    "would you share your experience on Google? It helps our team improve: "
                    f"{review_url}"
                )
        if review_url not in body_text:
            body_text = body_text + "\n" + review_url
        lowered = body_text.lower()
        violations = [
            pattern
            for pattern in REVIEW_REQUEST_FORBIDDEN_PATTERNS
            if pattern.lower() in lowered
        ]
        if violations:
            return (
                "Blocked by review-request compliance gate: remove incentive/gating/quota "
                f"language ({', '.join(violations[:4])})."
            )
        payload = {
            "title": f"Send review request via {ask_channel}",
            "text": body_text[:4000],
            "contact": recipient,
            "contact_name": (contact_name or "").strip()[:120] or None,
            "channel": ask_channel,
            "timing": (timing or "").strip()[:80] or None,
            "subject": "Would you leave us a quick review?",
            "citations": [
                f"Public Sayvors review page link for {location_label(channel_row)}",
                f"Business name from stored facts: {business}",
            ],
            "warnings": [
                "Every guest must receive the same public link; no incentives or rating filters.",
                "Execution requires an active review campaign and re-checks this compliance gate.",
                "Nothing is sent until you approve in Sayvors.",
            ],
        }
        target = {
            "channel_id": channel_row.id,
            "review_channel": ask_channel,
            "timing": (timing or "").strip()[:80] or "manual",
        }
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="review_request_send",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


async def get_facts_safe(db, tenant: str) -> dict:
    from ...profile.facts_store import get_facts

    try:
        return await get_facts(db, tenant) or {}
    except Exception:  # noqa: BLE001
        return {}


def _business_name_from(facts: dict) -> str:
    business = facts.get("business") if isinstance(facts, dict) else None
    if isinstance(business, dict):
        name = str(business.get("name") or "").strip()
        if name:
            return name[:80]
    return "our business"


@register_publish_request_tool
async def sayvors_trigger_report(
    location_id: str,
    month: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to generate one archived monthly location report.

    Args:
        location_id: Google location id from sayvors_list_locations.
        month: optional YYYY-MM; defaults to the current UTC month.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Approving generates the stored
        report snapshot (HTML archive; no email is sent).
    """
    tenant = current_tenant()
    month_value = (month or now_utc().strftime("%Y-%m")).strip()
    if not re.fullmatch(r"\d{4}-\d{2}", month_value):
        return "month must be YYYY-MM."
    try:
        year, mon = [int(part) for part in month_value.split("-")]
        datetime(year, mon, 1)
    except ValueError:
        return "month must be a valid YYYY-MM."
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        payload = {
            "title": f"Generate monthly report — {location_label(channel)} · {month_value}",
            "month": month_value,
            "text": (
                f"Generate the archived monthly report for {location_label(channel)} "
                f"({month_value})."
            ),
            "citations": [f"Location: {location_label(channel)} · Channel id: {channel.id}"],
            "warnings": [
                "Approving generates the stored report snapshot only; no email is sent.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="report_generate",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


# ── Google Business Profile updates (approval-gated) ─────────────────────

_WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_DAY_ALIASES = {
    "mon": "Monday",
    "monday": "Monday",
    "tue": "Tuesday",
    "tues": "Tuesday",
    "tuesday": "Tuesday",
    "wed": "Wednesday",
    "weds": "Wednesday",
    "wednesday": "Wednesday",
    "thu": "Thursday",
    "thur": "Thursday",
    "thurs": "Thursday",
    "thursday": "Thursday",
    "fri": "Friday",
    "friday": "Friday",
    "sat": "Saturday",
    "saturday": "Saturday",
    "sun": "Sunday",
    "sunday": "Sunday",
}
_TIME_RANGE_RE = re.compile(
    r"^\s*(\d{1,2}:\d{2})\s*(?:-|–|—|\bto\b)\s*(\d{1,2}:\d{2})\s*$",
    re.IGNORECASE,
)


def _hhmm(value) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", value)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _bool_flag(value, *, field: str) -> tuple[bool | None, str | None]:
    if isinstance(value, bool):
        return value, None
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "y", "on"):
            return True, None
        if low in ("0", "false", "no", "n", "off", ""):
            return False, None
    return None, f"{field} must be true or false."


def _normalise_regular_entry(day: str, raw) -> tuple[dict | None, str | None]:
    if isinstance(raw, str):
        token = raw.strip()
        low = token.lower()
        if low in ("closed", "close", "off"):
            return {"open": "", "close": "", "closed": True}, None
        if low in (
            "24h",
            "24/7",
            "all_day",
            "all day",
            "open 24 hours",
            "24 hours",
        ):
            return {
                "open": "00:00",
                "close": "00:00",
                "closed": False,
                "all_day": True,
            }, None
        match = _TIME_RANGE_RE.match(token)
        if not match:
            return None, f"{day}: use 'HH:MM-HH:MM', 'closed' or '24h'."
        opened = _hhmm(match.group(1))
        closed = _hhmm(match.group(2))
        if not opened or not closed:
            return None, f"{day}: times must be valid 24-hour HH:MM."
        return {"open": opened, "close": closed, "closed": False}, None
    if not isinstance(raw, dict):
        return None, (
            f"{day}: use 'HH:MM-HH:MM', 'closed', '24h' or an object "
            "with open/close/closed/all_day."
        )
    unknown = set(raw) - {"open", "close", "start", "end", "closed", "all_day"}
    if unknown:
        return None, (
            f"{day}: unsupported fields: {', '.join(sorted(str(k) for k in unknown))}."
        )
    closed_flag, err = _bool_flag(raw.get("closed", False), field=f"{day}.closed")
    if err:
        return None, err
    all_day_flag, err = _bool_flag(raw.get("all_day", False), field=f"{day}.all_day")
    if err:
        return None, err
    if closed_flag:
        return {"open": "", "close": "", "closed": True}, None
    if all_day_flag:
        return {
            "open": "00:00",
            "close": "00:00",
            "closed": False,
            "all_day": True,
        }, None
    opened_raw = raw.get("open", raw.get("start"))
    closed_raw = raw.get("close", raw.get("end"))
    if not opened_raw or not closed_raw:
        return None, f"{day}: open and close are required unless closed or all_day."
    opened = _hhmm(str(opened_raw))
    closed = _hhmm(str(closed_raw))
    if not opened or not closed:
        return None, f"{day}: times must be valid 24-hour HH:MM."
    return {"open": opened, "close": closed, "closed": False}, None


def _normalise_regular_input(regular: dict) -> tuple[dict | None, str | None]:
    if not isinstance(regular, dict):
        return None, "regular must be a mapping of day names to hours."
    if not regular:
        return None, "regular must include at least one day (or omit regular)."
    out: dict[str, dict] = {}
    for raw_day, raw_cfg in regular.items():
        day = _DAY_ALIASES.get(str(raw_day or "").strip().lower())
        if day is None:
            return None, (
                f"Unknown day '{short(raw_day, 40)}'. Use Monday-Sunday "
                "(or mon-sun)."
            )
        entry, err = _normalise_regular_entry(day, raw_cfg)
        if err:
            return None, err
        out[day] = entry
    return out, None


def _normalise_special_input(special) -> tuple[list[dict] | None, str | None]:
    if not isinstance(special, list):
        return None, "special must be a list of {date, hours, reason?} objects."
    if len(special) > 100:
        return None, "special supports at most 100 entries."
    out: list[dict] = []
    for index, entry in enumerate(special, 1):
        if not isinstance(entry, dict):
            return None, f"special[{index}] must be an object."
        unknown = set(entry) - {"date", "hours", "reason"}
        if unknown:
            return None, (
                f"special[{index}] has unsupported fields: "
                f"{', '.join(sorted(str(k) for k in unknown))}."
            )
        date_raw = str(entry.get("date") or "").strip()
        try:
            datetime.strptime(date_raw, "%Y-%m-%d")
        except ValueError:
            return None, f"special[{index}].date must be YYYY-MM-DD."
        hours_raw = str(entry.get("hours") or "").strip()
        if not hours_raw:
            return None, f"special[{index}].hours is required (closed or HH:MM-HH:MM)."
        if hours_raw.lower() == "closed":
            hours = "closed"
        else:
            match = _TIME_RANGE_RE.match(hours_raw)
            if not match:
                return None, (
                    f"special[{index}].hours must be 'closed' or 'HH:MM-HH:MM'."
                )
            opened = _hhmm(match.group(1))
            closed = _hhmm(match.group(2))
            if not opened or not closed:
                return None, (
                    f"special[{index}].hours times must be valid 24-hour HH:MM."
                )
            hours = f"{opened}-{closed}"
        item: dict = {"date": date_raw, "hours": hours}
        reason = str(entry.get("reason") or "").strip()[:120]
        if reason:
            item["reason"] = reason
        out.append(item)
    return out, None


def _normalise_more_input(more) -> tuple[list[dict] | None, str | None]:
    from ...channels.google_business import MORE_HOURS_TYPES

    if not isinstance(more, list):
        return None, "more must be a list of {type, open, close} objects."
    if len(more) > 100:
        return None, "more supports at most 100 entries."
    out: list[dict] = []
    for index, entry in enumerate(more, 1):
        if not isinstance(entry, dict):
            return None, f"more[{index}] must be an object."
        unknown = set(entry) - {"type", "open", "close"}
        if unknown:
            return None, (
                f"more[{index}] has unsupported fields: "
                f"{', '.join(sorted(str(k) for k in unknown))}."
            )
        type_raw = re.sub(r"\s+", " ", str(entry.get("type") or "").strip())
        type_key = type_raw.upper().replace("_", " ")
        if type_key == "ONLINE SERVICE HOURS":
            type_key = "ONLINE SERVICE"
        if not type_raw or type_key not in MORE_HOURS_TYPES:
            supported = ", ".join(
                sorted({key.title() for key in MORE_HOURS_TYPES})
            )
            return None, (
                f"more[{index}].type '{short(type_raw, 40)}' is not supported. "
                f"Use one of: {supported}."
            )
        opened = _hhmm(str(entry.get("open") or ""))
        closed = _hhmm(str(entry.get("close") or ""))
        if not opened or not closed:
            return None, (
                f"more[{index}] open/close must be valid 24-hour HH:MM times."
            )
        out.append(
            {
                "type": type_key.title(),
                "open": opened,
                "close": closed,
            }
        )
    return out, None


def _format_regular_hours(regular: dict) -> list[str]:
    lines: list[str] = []
    for day in _WEEKDAYS:
        cfg = regular.get(day) or {}
        if cfg.get("closed") or (not cfg.get("open") and not cfg.get("close")):
            token = "closed"
        elif cfg.get("all_day"):
            token = "open 24 hours"
        else:
            token = f"{cfg.get('open', '')}-{cfg.get('close', '')}"
        lines.append(f"- {day}: {token}")
    return lines


def _format_special_hours(entries: list[dict]) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        suffix = f" ({entry['reason']})" if entry.get("reason") else ""
        lines.append(f"- {entry['date']}: {entry['hours']}{suffix}")
    return lines


def _format_more_hours(entries: list[dict]) -> list[str]:
    return [
        f"- {entry['type']}: {entry['open']}-{entry['close']}"
        for entry in entries
    ]


async def _current_hours_for_channel(db, tenant: str, channel) -> dict:
    from ...locations.models import LocationProfile
    from ...locations.service import channel_meta, listing_id_of

    listing_id = listing_id_of(channel)
    result = await db.execute(
        select(LocationProfile).where(
            LocationProfile.user_id == tenant,
            LocationProfile.listing_id == listing_id,
        )
    )
    row = result.scalar_one_or_none()
    local = (
        dict(row.hours or {})
        if row is not None and isinstance(row.hours, dict)
        else {}
    )
    stored = dict(channel_meta(channel).get("hours") or {})
    for section in ("regular", "special", "more"):
        if section in local:
            stored[section] = local[section]
    return stored


def _canonical_stored_regular(raw) -> dict:
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for key, cfg in raw.items():
        day = _DAY_ALIASES.get(str(key or "").strip().lower())
        if day is None:
            continue
        entry, err = _normalise_regular_entry(day, cfg)
        if err or entry is None:
            continue
        out[day] = entry
    return out


@register_publish_request_tool
async def sayvors_request_hours_update(
    location_id: str,
    regular: dict | None = None,
    special: list[dict] | None = None,
    more: list[dict] | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to change a Google location's working hours.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.
        regular: optional day -> hours mapping. Days are Monday-Sunday (or
            mon-sun). Each day accepts "HH:MM-HH:MM", "closed", "24h" or
            an object {"open", "close", "closed"?, "all_day"?}. Only the
            supplied days change; omitted days keep their current hours.
        special: optional full list of special-hour entries
            {"date": "YYYY-MM-DD", "hours": "closed" | "HH:MM-HH:MM",
            "reason"?: "..."}; replaces the stored special-hours list ([] clears).
        more: optional full list of extra service hours
            {"type": "Delivery" | "Takeout" | "Breakfast" | "Brunch" |
            "Lunch" | "Dinner" | "Happy Hour" | "Kitchen" | "Access" |
            "Senior Hours" | "Drive Through" | "Pickup" | "Online Service",
            "open": "HH:MM", "close": "HH:MM"}; replaces the stored list
            ([] clears).
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes until a human
        with locations.manage approves in Sayvors; execution saves the hours
        and pushes them to Google, reporting whether each section is pending,
        accepted, rejected or skipped by Google.
    """
    tenant = current_tenant()
    if regular is None and special is None and more is None:
        return "Provide regular, special or more hours to update."

    hours_payload: dict = {}
    summary: list[str] = []
    normalized_regular = None
    if regular is not None:
        normalized_regular, err = _normalise_regular_input(regular)
        if err:
            return err
    normalized_special = None
    if special is not None:
        normalized_special, err = _normalise_special_input(special)
        if err:
            return err
    normalized_more = None
    if more is not None:
        normalized_more, err = _normalise_more_input(more)
        if err:
            return err

    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google before requesting a working-hours update."
            )
        if not channel.access_token and not channel.refresh_token:
            return "Google account is not connected; reconnect Google first."
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)

        if normalized_regular is not None:
            current = await _current_hours_for_channel(db, tenant, channel)
            merged = _canonical_stored_regular(current.get("regular"))
            merged.update(normalized_regular)
            for day in _WEEKDAYS:
                merged.setdefault(day, {"open": "", "close": "", "closed": True})
            hours_payload["regular"] = {day: merged[day] for day in _WEEKDAYS}
            summary.extend(
                [
                    "## Regular hours (resulting week)",
                    *_format_regular_hours(hours_payload["regular"]),
                ]
            )
        if normalized_special is not None:
            hours_payload["special"] = normalized_special
            if summary:
                summary.append("")
            summary.append("## Special hours")
            summary.extend(
                _format_special_hours(normalized_special)
                or ["- (none; clears special hours)"]
            )
        if normalized_more is not None:
            hours_payload["more"] = normalized_more
            if summary:
                summary.append("")
            summary.append("## More hours")
            summary.extend(
                _format_more_hours(normalized_more)
                or ["- (none; clears more hours)"]
            )

        payload = {
            "title": f"Update working hours — {location_label(channel)}",
            "text": (
                f"Proposed working-hours update — {location_label(channel)}\n"
                + "\n".join(summary)
            ),
            "hours": hours_payload,
            "location_id": listing_id,
            "citations": [
                f"Location: {location_label(channel)} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has been changed yet. Approving saves these hours in Sayvors and submits changed sections to Google.",
                "Google may review changes: a section can stay pending on Google before it appears publicly. Execution reports Google's per-section status (pending/accepted/rejected/skipped).",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="hours_update",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


@register_publish_request_tool
async def sayvors_request_location_details_update(
    location_id: str,
    name: str | None = None,
    phone: str | None = None,
    website: str | None = None,
    description: str | None = None,
    categories: dict | None = None,
    service_area: list[str] | None = None,
    attributes: dict[str, bool | str | None] | None = None,
    opening_date: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Request approval to update a Google location's business details.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.
        name: optional new business/location name (max 255).
        phone: optional primary phone in international format (max 40).
        website: optional http(s) website URL (max 255).
        description: optional business description (max 750).
        categories: optional {"primary": "Category", "additional":
            ["Category", ...]} to change categories (max 50 additional).
        service_area: optional non-empty list of place names (max 100).
        attributes: optional {attribute: value} map. Keys may be Google
            attribute IDs (e.g. has_wheelchair_accessible_entrance, wi_fi,
            url_facebook) or supported friendly aliases (free wifi, outdoor
            seating, wheelchair accessible entrance, ...). BOOL attributes
            take true/false; ENUM attributes take an allowed enum value
            (wi_fi: free_wi_fi / paid_wi_fi); URL attributes take an http(s)
            URL; REPEATED_ENUM takes comma-separated values. Use null to
            remove a stored attribute.
        opening_date: optional YYYY-MM-DD opening date.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes until a human
        with locations.manage approves in Sayvors; execution saves the details
        and pushes changed sections to Google, reporting whether each section
        is pending, accepted, rejected or skipped by Google. Address changes
        are read-only in Sayvors and must use the Locations page.
    """
    tenant = current_tenant()
    updates: dict = {}
    summary_lines: list[str] = []
    provided_attributes: dict[str, str] | None = None
    provided_remove_keys: list[str] = []

    if name is not None:
        clean_name = str(name).strip()
        if not clean_name:
            return "name cannot be empty."
        if len(clean_name) > 255:
            return "name must be at most 255 characters."
        updates["name"] = clean_name
        summary_lines.append(f"- Name: {clean_name}")
    if phone is not None:
        clean_phone = str(phone).strip()
        if not clean_phone:
            return "phone cannot be empty."
        if len(clean_phone) > 40:
            return "phone must be at most 40 characters."
        updates["phone"] = clean_phone
        summary_lines.append(f"- Phone: {clean_phone}")
    if website is not None:
        clean_website = str(website).strip()
        if not clean_website:
            return "website cannot be empty."
        if len(clean_website) > 255:
            return "website must be at most 255 characters."
        if not re.match(r"^https?://", clean_website, re.IGNORECASE):
            return "website must be a valid http:// or https:// URL."
        updates["website"] = clean_website
        summary_lines.append(f"- Website: {clean_website}")
    if description is not None:
        clean_description = str(description).strip()
        if not clean_description:
            return "description cannot be empty."
        if len(clean_description) > 750:
            return "description must be at most 750 characters."
        updates["description"] = clean_description
        summary_lines.append(f"- Description: {clean_description}")
    if categories is not None:
        if not isinstance(categories, dict):
            return "categories must be an object with primary and/or additional."
        unknown = set(categories) - {"primary", "additional"}
        if unknown:
            return (
                "categories has unsupported fields: "
                f"{', '.join(sorted(str(k) for k in unknown))}."
            )
        clean_categories: dict = {}
        if categories.get("primary") is not None:
            primary = str(categories["primary"]).strip()
            if not primary:
                return "categories.primary cannot be empty."
            if len(primary) > 255:
                return "categories.primary must be at most 255 characters."
            clean_categories["primary"] = primary
        if categories.get("additional") is not None:
            raw_additional = categories["additional"]
            if not isinstance(raw_additional, list):
                return "categories.additional must be a list of category names."
            additional: list[str] = []
            for item in raw_additional:
                value = str(item).strip()
                if not value:
                    continue
                if len(value) > 255:
                    return "categories.additional entries must be at most 255 characters."
                additional.append(value)
            if len(additional) > 50:
                return "categories.additional supports at most 50 entries."
            clean_categories["additional"] = additional
        if not clean_categories:
            return "categories must include primary and/or additional."
        updates["categories"] = clean_categories
        cat_parts = []
        if "primary" in clean_categories:
            cat_parts.append(f"primary={clean_categories['primary']}")
        if "additional" in clean_categories:
            cat_parts.append(
                "additional="
                + (", ".join(clean_categories["additional"]) or "(none)")
            )
        summary_lines.append("- Categories: " + "; ".join(cat_parts))
    if service_area is not None:
        if not isinstance(service_area, list):
            return "service_area must be a list of place names."
        areas = [str(item).strip() for item in service_area if str(item).strip()]
        if not areas:
            return "service_area must contain at least one place name."
        if len(areas) > 100:
            return "service_area supports at most 100 entries."
        if any(len(area) > 255 for area in areas):
            return "service_area entries must be at most 255 characters."
        updates["service_area"] = areas
        summary_lines.append("- Service area: " + ", ".join(areas))
    if attributes is not None:
        if not isinstance(attributes, dict):
            return "attributes must be an object mapping attribute names to values."
        if not attributes:
            return "attributes must include at least one attribute."
        if len(attributes) > 100:
            return "attributes supports at most 100 entries."
        from ...channels.google_business import (
            build_attributes,
            resolve_attribute_id,
        )

        cleaned_attrs: dict[str, str] = {}
        remove_keys: list[str] = []
        for raw_key, raw_value in attributes.items():
            key = str(raw_key).strip()[:120]
            if not key:
                return "Attribute names cannot be empty."
            if raw_value is None:
                if resolve_attribute_id(key) is None:
                    return f"attributes not supported: {key}."
                remove_keys.append(key)
                continue
            if isinstance(raw_value, bool):
                value = "true" if raw_value else "false"
            else:
                value = str(raw_value).strip()
            if not value:
                return f"Attribute '{key}' needs a value or null to remove."
            cleaned_attrs[key] = value[:500]
        if cleaned_attrs:
            entries, _mask, skipped, unsupported = build_attributes(cleaned_attrs)
            bad = skipped + unsupported
            if bad:
                return f"attributes not supported or invalid: {', '.join(bad[:10])}."
            if not entries:
                return "attributes must include at least one supported attribute."
        if remove_keys:
            remove_ids = {
                resolved
                for key in remove_keys
                if (resolved := resolve_attribute_id(key)) is not None
            }
            # Nothing to remove still creates a no-op request; require that
            # the key exists on the location before accepting the request.
            async with session() as check_db:
                channel = await resolve_google_channel(check_db, tenant, location_id)
                if channel is None:
                    return no_location_message(location_id)
                from ...locations.models import LocationProfile
                from ...locations.service import listing_id_of

                profile_row = (
                    await check_db.execute(
                        select(LocationProfile).where(
                            LocationProfile.user_id == tenant,
                            LocationProfile.listing_id == listing_id_of(channel),
                        )
                    )
                ).scalar_one_or_none()
                existing_now = (
                    dict(profile_row.attributes or {})
                    if profile_row is not None
                    and isinstance(profile_row.attributes, dict)
                    else {}
                )
                existing_ids = {
                    resolved
                    for existing_key in existing_now
                    if (resolved := resolve_attribute_id(existing_key)) is not None
                }
            if not (remove_ids & existing_ids):
                return "attributes to remove are not currently set on this location."
        provided_attributes = cleaned_attrs
        provided_remove_keys = remove_keys
    if opening_date is not None:
        date_raw = str(opening_date).strip()
        try:
            parsed = datetime.strptime(date_raw, "%Y-%m-%d")
        except ValueError:
            return "opening_date must be YYYY-MM-DD."
        updates["opening_date"] = parsed.date().isoformat()
        summary_lines.append(f"- Opening date: {updates['opening_date']}")
    if not updates and provided_attributes is None:
        return (
            "Provide at least one field to update: name, phone, website, "
            "description, categories, service_area, attributes or opening_date."
        )

    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google before requesting a location details update."
            )
        if not channel.access_token and not channel.refresh_token:
            return "Google account is not connected; reconnect Google first."
        from ...locations.models import LocationProfile
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)
        if provided_attributes is not None:
            from ...channels.google_business import resolve_attribute_id

            profile_row = (
                await db.execute(
                    select(LocationProfile).where(
                        LocationProfile.user_id == tenant,
                        LocationProfile.listing_id == listing_id,
                    )
                )
            ).scalar_one_or_none()
            existing_attrs = (
                dict(profile_row.attributes or {})
                if profile_row is not None
                and isinstance(profile_row.attributes, dict)
                else {}
            )
            remove_ids = {
                resolved
                for key in provided_remove_keys
                if (resolved := resolve_attribute_id(key)) is not None
            }
            provided_ids = {
                resolved
                for key in provided_attributes
                if (resolved := resolve_attribute_id(key)) is not None
            }
            merged_attrs = {
                key: value
                for key, value in existing_attrs.items()
                if resolve_attribute_id(key) not in (remove_ids | provided_ids)
            }
            merged_attrs.update(provided_attributes)
            updates["attributes"] = merged_attrs
            summary_lines.append(
                "- Attributes (resulting set): "
                + (", ".join(f"{k}={v}" for k, v in merged_attrs.items()) or "(none)")
            )
            if provided_remove_keys:
                summary_lines.append(
                    "- Attributes removed: " + ", ".join(provided_remove_keys)
                )
        payload = {
            "title": f"Update location details — {location_label(channel)}",
            "text": (
                f"Proposed location-details update — {location_label(channel)}\n"
                + "\n".join(summary_lines)
            ),
            "updates": updates,
            "location_id": listing_id,
            "citations": [
                f"Location: {location_label(channel)} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": [
                "Nothing has been changed yet. Approving saves these details in Sayvors and submits changed sections to Google.",
                "Google may review profile changes: sections can stay pending on Google before they appear publicly. Execution reports Google's per-section status (pending/accepted/rejected/skipped).",
                "Address changes are read-only in Sayvors and are not supported by this tool.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="location_details_update",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)


def _normalise_services_input(services) -> tuple[list[dict] | None, str | None]:
    if not isinstance(services, list):
        return None, (
            "services must be a list of service names or {name, category?, "
            "description?, is_offered?} objects."
        )
    if len(services) > 100:
        return None, "services supports at most 100 entries."
    out: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(services, 1):
        if isinstance(raw, str):
            item: dict = {"name": raw.strip()}
        elif isinstance(raw, dict):
            unknown = set(raw) - {"name", "category", "description", "is_offered"}
            if unknown:
                return None, (
                    f"services[{index}] has unsupported fields: "
                    f"{', '.join(sorted(str(k) for k in unknown))}."
                )
            item = {"name": str(raw.get("name") or "").strip()}
            if "category" in raw:
                category = str(raw.get("category") or "").strip()
                if not category:
                    return None, f"services[{index}].category cannot be empty."
                if len(category) > 120:
                    return None, (
                        f"services[{index}].category must be at most 120 characters."
                    )
                item["category"] = category
            if "description" in raw:
                description = raw.get("description")
                description = str(description).strip() if description is not None else ""
                if len(description) > 250:
                    return None, (
                        f"services[{index}].description must be at most 250 characters."
                    )
                item["description"] = description or None
            if "is_offered" in raw:
                flag, err = _bool_flag(
                    raw.get("is_offered"),
                    field=f"services[{index}].is_offered",
                )
                if err:
                    return None, err
                item["is_offered"] = bool(flag)
        else:
            return None, f"services[{index}] must be a name string or an object."
        name = item["name"]
        if not name:
            return None, f"services[{index}].name is required."
        if len(name) > 200:
            return None, f"services[{index}].name must be at most 200 characters."
        key = name.lower()
        if key in seen:
            return None, f"services contains duplicate name '{short(name, 80)}'."
        seen.add(key)
        out.append(item)
    return out, None


@register_publish_request_tool
async def sayvors_request_services_update(
    location_id: str,
    services: list[str | dict],
    idempotency_key: str | None = None,
) -> str:
    """Request approval to replace a Google location's declared services.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.
        services: full desired list of services to publish on the Google
            profile. Each item is a service name string or an object
            {"name": str, "category"?: str (max 120), "description"?: str
            (max 250), "is_offered"?: bool}. Existing services with the same
            case-insensitive name keep their stored id/source; new names
            become custom services. Services omitted from the list are
            undeclared and removed from Google. Pass [] to remove all
            declared services.
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id/approval link. Nothing changes until a human
        with channels.edit approves in Sayvors; execution saves the declared
        services, rebuilds AI facts, pushes the complete serviceItems list to
        Google and reports the Google edit status (pending/accepted/rejected)
        plus any skipped service names.
    """
    tenant = current_tenant()
    parsed, err = _normalise_services_input(services)
    if err or parsed is None:
        return err or "services must be a list."

    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google before requesting a services update."
            )
        if not channel.access_token and not channel.refresh_token:
            return "Google account is not connected; reconnect Google first."
        from ...channels.models import BusinessService
        from ...locations.service import listing_id_of

        listing_id = listing_id_of(channel)
        existing_rows = (
            await db.execute(
                select(BusinessService)
                .where(BusinessService.channel_id == channel.id)
                .order_by(BusinessService.created_at)
            )
        ).scalars().all()
        by_name: dict[str, object] = {}
        for row in existing_rows:
            key = str(row.name or "").strip().lower()
            if key and key not in by_name:
                by_name[key] = row

        resolved: list[dict] = []
        for item in parsed:
            key = item["name"].lower()
            existing = by_name.get(key)
            category = item.get(
                "category",
                (existing.category if existing is not None else "Custom") or "Custom",
            )
            if "description" in item:
                description = item["description"]
            else:
                description = existing.description if existing is not None else None
            resolved.append(
                {
                    "name": item["name"],
                    "category": category,
                    "description": description,
                    "is_offered": item.get("is_offered", True),
                }
            )

        requested_keys = {item["name"].lower() for item in resolved}
        current_declared = [row for row in existing_rows if bool(row.declared)]
        current_keys = {
            str(row.name or "").strip().lower() for row in current_declared
        }
        added = [
            item["name"]
            for item in resolved
            if item["name"].lower() not in current_keys
        ]
        removed = [
            str(row.name or "")
            for row in current_declared
            if str(row.name or "").strip().lower() not in requested_keys
        ]

        lines = [f"Proposed services update — {location_label(channel)}", ""]
        if resolved:
            lines.append(f"## Services after approval ({len(resolved)})")
            for item in resolved:
                parts = [
                    f"category: {item['category']}",
                    f"offered: {'yes' if item['is_offered'] else 'no'}",
                ]
                if item.get("description"):
                    parts.append(f"description: {short(item['description'], 120)}")
                lines.append(f"- {short(item['name'], 80)} ({'; '.join(parts)})")
        else:
            lines.extend(
                [
                    "## Services after approval (0)",
                    "- (none; removes all declared services)",
                ]
            )
        if added or removed:
            lines.extend(["", "## Changes"])
            if added:
                lines.append(
                    "- add: " + ", ".join(short(name, 60) for name in added[:20])
                )
            if removed:
                lines.append(
                    "- remove: " + ", ".join(short(name, 60) for name in removed[:20])
                )

        warnings = [
            "Nothing has been changed yet. Approving saves this list in Sayvors and publishes only declared services to Google serviceItems (complete replacement).",
            "Services omitted from the list are removed from Google; include every service you want to keep.",
            "Google may review service changes: execution reports the services section as pending, accepted, rejected or skipped.",
        ]
        if not resolved:
            warnings.append(
                "This removes every declared service from Sayvors and Google."
            )
        payload = {
            "title": f"Update services — {location_label(channel)}",
            "text": "\n".join(lines),
            "services": resolved,
            "location_id": listing_id,
            "citations": [
                f"Location: {location_label(channel)} · channel id: {channel.id} · Google location id: {listing_id}"
            ],
            "warnings": warnings,
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="services_update",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)

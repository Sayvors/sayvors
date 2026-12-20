"""MCP read tools: inbox summary, conversations, leads, templates, ticket detail."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select

from ..auth import current_tenant
from ..scope import allowed_channel_ids, apply_channel_scope
from ..tooling import register_read_tool
from .common import (
    as_of_line,
    as_utc,
    clamp_days,
    clamp_int,
    cursor_for,
    location_label,
    mask_contact,
    no_location_message,
    now_utc,
    parse_cursor,
    percent,
    resolve_channel,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


@register_read_tool
async def sayvors_inbox_summary(
    channel_id: str | None = None,
    platform: str | None = None,
    days: int = 7,
) -> str:
    """Messaging rollup: volume, response health, unanswered, comments, mentions, leads.

    Args:
        channel_id: optional channel id to narrow to one connected channel.
        platform: optional platform filter (whatsapp, instagram, facebook, x).
        days: lookback window in days (1-365).

    Returns:
        Markdown totals, pooled response-time stats, a per-channel rollup
        table, mention/comment counts and leads pipeline counts.
    """
    from ...analytics.models import ChannelDailyMetric
    from ...channels.models import (
        Channel,
        ChannelComment,
        ChannelThread,
        Lead,
        XMention,
    )

    tenant = current_tenant()
    days = clamp_days(days, 7)
    today = now_utc().date()
    start_date = today - timedelta(days=days - 1)
    since_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)
    plat = (platform or "").strip().lower() or None

    async with session() as db:
        channels_stmt = apply_channel_scope(
            select(Channel).where(
                Channel.user_id == tenant,
                Channel.platform.in_(
                    ("whatsapp", "instagram", "facebook", "x", "telegram", "linkedin")
                ),
            ),
            Channel.id,
        )
        if channel_id:
            channels_stmt = channels_stmt.where(Channel.id == channel_id)
        if plat:
            channels_stmt = channels_stmt.where(Channel.platform == plat)
        channels = list(
            (await db.execute(channels_stmt.order_by(Channel.created_at))).scalars().all()
        )
        if channel_id and not channels:
            return f"No channel '{channel_id}' in this workspace. Use sayvors_list_integrations."
        channel_ids = [c.id for c in channels]
        if not channel_ids:
            return (
                f"No messaging channels match that filter.\n{as_of_line()}"
            )
        metric_rows = list(
            (
                await db.execute(
                    select(ChannelDailyMetric)
                    .where(
                        ChannelDailyMetric.channel_id.in_(channel_ids),
                        ChannelDailyMetric.date >= start_date,
                    )
                    .order_by(ChannelDailyMetric.channel_id, ChannelDailyMetric.date)
                )
            ).scalars().all()
        )
        # Latest snapshot per channel for followers/unanswered, even if the
        # channel had no rows inside the window.
        latest_metric_by_channel: dict[str, ChannelDailyMetric] = {}
        for row in metric_rows:
            latest_metric_by_channel[row.channel_id] = row
        if len(latest_metric_by_channel) < len(channel_ids):
            for cid in channel_ids:
                if cid in latest_metric_by_channel:
                    continue
                latest = (
                    await db.execute(
                        select(ChannelDailyMetric)
                        .where(ChannelDailyMetric.channel_id == cid)
                        .order_by(ChannelDailyMetric.date.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if latest is not None:
                    latest_metric_by_channel[cid] = latest
        comment_counts = dict(
            (
                await db.execute(
                    select(ChannelComment.channel_id, func.count(ChannelComment.id))
                    .where(
                        ChannelComment.channel_id.in_(channel_ids),
                        ChannelComment.created_at >= since_dt,
                        ChannelComment.direction == "inbound",
                        ChannelComment.deleted_at.is_(None),
                    )
                    .group_by(ChannelComment.channel_id)
                )
            ).all()
        )
        mention_counts = dict(
            (
                await db.execute(
                    select(XMention.channel_id, func.count(XMention.id))
                    .where(
                        XMention.channel_id.in_(channel_ids),
                        XMention.created_at >= since_dt,
                    )
                    .group_by(XMention.channel_id)
                )
            ).all()
        )
        thread_rows = (
            await db.execute(
                select(
                    ChannelThread.channel_id,
                    func.count(ChannelThread.id),
                )
                .where(
                    ChannelThread.channel_id.in_(channel_ids),
                    ChannelThread.archived_at.is_(None),
                    ChannelThread.unread_count > 0,
                    ChannelThread.last_direction == "inbound",
                )
                .group_by(ChannelThread.channel_id)
            )
        ).all()
        waiting_by_channel = {cid: int(count or 0) for cid, count in thread_rows}
        lead_rows = (
            await db.execute(
                apply_channel_scope(
                    select(Lead.stage, func.count(Lead.id)).where(
                        Lead.tenant_id == tenant
                    ),
                    Lead.channel_id,
                ).group_by(Lead.stage)
            )
        ).all()

    total = {
        "messages_in": 0,
        "messages_out": 0,
        "conversations_in": 0,
        "conversations_replied": 0,
        "comments_in": 0,
        "comments_replied": 0,
        "ai_handled_out": 0,
        "human_handled_out": 0,
        "contacts_new": 0,
    }
    per_channel: dict[str, dict] = {
        cid: {**total, "samples": [], "waiting": waiting_by_channel.get(cid, 0)}
        for cid in channel_ids
    }
    for row in metric_rows:
        entry = per_channel[row.channel_id]
        for key in total:
            entry[key] += int(getattr(row, key) or 0)
        if row.frt_samples:
            entry["samples"].extend(
                float(v) for v in row.frt_samples[:200] if isinstance(v, (int, float))
            )
    pooled = sorted(
        sample for entry in per_channel.values() for sample in entry["samples"][:5000]
    )
    median_frt = pooled[len(pooled) // 2] if pooled else None
    p90_frt = pooled[int(len(pooled) * 0.9)] if pooled else None

    lines = [f"# Inbox summary — last {days} days", as_of_line(), ""]
    if not metric_rows:
        lines.append("- No daily messaging metrics synced for this window (rollup worker may not have run yet).")
    totals_in = sum(v["conversations_in"] for v in per_channel.values())
    totals_replied = sum(v["conversations_replied"] for v in per_channel.values())
    lines.extend(
        [
            f"- Messages: {sum(v['messages_in'] for v in per_channel.values())} in · {sum(v['messages_out'] for v in per_channel.values())} out",
            f"- Conversations: {totals_in} started · {totals_replied} replied ({percent(totals_replied, totals_in)})",
            f"- First response (pooled from stored samples): median {median_frt if median_frt is not None else '-'}s · p90 {p90_frt if p90_frt is not None else '-'}s",
            f"- AI handled: {sum(v['ai_handled_out'] for v in per_channel.values())} outbound · human handled: {sum(v['human_handled_out'] for v in per_channel.values())} outbound",
            f"- Comments: {sum(v['comments_in'] for v in per_channel.values())} inbound · replies tracked on-channel: {sum(v['comments_replied'] for v in per_channel.values())}",
            f"- Mentions: {sum(int(v or 0) for v in mention_counts.values())} in window",
            "- Leads pipeline: "
            + (
                ", ".join(f"{stage}: {count}" for stage, count in sorted(lead_rows, key=lambda p: str(p[0])))
                if lead_rows
                else "none"
            ),
        ]
    )
    lines.extend(["", "## By channel"])
    table_rows = []
    for ch in channels:
        entry = per_channel[ch.id]
        latest = latest_metric_by_channel.get(ch.id)
        followers = latest.followers_count if latest is not None else None
        unanswered = latest.unanswered_open if latest is not None else None
        table_rows.append(
            [
                location_label(ch),
                ch.platform,
                entry["messages_in"],
                entry["messages_out"],
                f"{entry['conversations_in']}/{entry['conversations_replied']}",
                int(unanswered) if unanswered is not None else 0,
                entry["waiting"],
                entry["comments_in"],
                int(mention_counts.get(ch.id, 0) or 0),
                followers if followers is not None else "-",
            ]
        )
    lines.extend(
        table(
            [
                "Channel",
                "Platform",
                "In",
                "Out",
                "Conversations replied",
                "Unanswered (latest day)",
                "Threads waiting",
                "Comments in",
                "Mentions",
                "Followers",
            ],
            table_rows,
        )
    )
    lines.append("")
    lines.append("- Sources: stored channel_daily_metrics rollups + live thread/comment/mention/lead tables.")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_conversations(
    channel_id: str | None = None,
    platform: str | None = None,
    unread_only: bool = False,
    category: str | None = None,
    priority: str | None = None,
    mode: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Inbox threads with unread state, mode, assignee and preview.

    Args:
        channel_id: optional channel id.
        platform: optional platform filter.
        unread_only: only threads with unread inbound messages.
        category: optional conversation category.
        priority: optional priority (low, normal, high, urgent).
        mode: optional conversation mode (ai or human).
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows with thread id, channel/platform, masked contact,
        unread count, mode, assignee, last direction/time and preview.
    """
    from ...channels.models import Channel, ChannelThread

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(ChannelThread, Channel)
            .join(Channel, Channel.id == ChannelThread.channel_id)
            .where(Channel.user_id == tenant, ChannelThread.archived_at.is_(None)),
            Channel.id,
        )
        if channel_id:
            stmt = stmt.where(ChannelThread.channel_id == channel_id)
        if platform:
            stmt = stmt.where(Channel.platform == platform.strip().lower())
        if unread_only:
            stmt = stmt.where(ChannelThread.unread_count > 0)
        if category:
            stmt = stmt.where(ChannelThread.category == category.strip().lower())
        if priority:
            stmt = stmt.where(ChannelThread.priority == priority.strip().lower())
        if mode:
            stmt = stmt.where(ChannelThread.conversation_mode == mode.strip().lower())
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    ChannelThread.last_message_at < t,
                    and_(
                        ChannelThread.last_message_at == t,
                        ChannelThread.id < cid,
                    ),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        ChannelThread.last_message_at.desc().nullslast(),
                        ChannelThread.id.desc(),
                    ).limit(limit + 1)
                )
            ).all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = ["# Conversations", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No conversations match this filter."])
    lines.extend(
        table(
            [
                "Last message",
                "Platform",
                "Contact",
                "Thread id",
                "Unread",
                "Mode",
                "Assigned",
                "Category/Priority",
                "Preview",
            ],
            [
                [
                    when(thread.last_message_at),
                    channel.platform,
                    thread.contact_name or mask_contact(thread.contact_phone),
                    thread.id,
                    thread.unread_count,
                    thread.conversation_mode,
                    thread.assigned_to or "-",
                    f"{thread.category or '-'}/{thread.priority or '-'}",
                    short(thread.last_message_preview, 120),
                ]
                for thread, channel in rows
            ],
        )
    )
    lines.append("")
    lines.append("- Dashboard: /dashboard/inbox")
    if has_more and rows:
        lines.append(
            f"- next_cursor: {cursor_for(rows[-1][0].last_message_at, rows[-1][0].id)}"
        )
    return "\n".join(lines)


@register_read_tool
async def sayvors_get_conversation(
    thread_id: str | None = None,
    channel_id: str | None = None,
    contact: str | None = None,
    limit: int = 20,
) -> str:
    """One inbox thread: recent messages, stored summary, lead/ticket, reply window.

    Args:
        thread_id: thread id from sayvors_list_conversations.
        channel_id: channel id (alternative to thread_id) with contact.
        contact: exact thread contact key (phone/IGSID/PSID) with channel_id.
        limit: recent messages to return (1-50).

    Returns:
        Markdown: thread state, latest stored summary, recent decrypted
        messages (bounded), linked lead/ticket and reply-window state.
    """
    from ...channels.models import (
        Channel,
        ChannelMessage,
        ChannelThread,
        ConversationContext,
        Lead,
    )
    from ...channels.service import decrypt_message_content, hash_contact_phone

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 50)
    async with session() as db:
        thread = None
        channel = None
        if thread_id:
            row = (
                await db.execute(
                    apply_channel_scope(
                        select(ChannelThread, Channel)
                        .join(Channel, Channel.id == ChannelThread.channel_id)
                        .where(
                            ChannelThread.id == thread_id,
                            Channel.user_id == tenant,
                        ),
                        Channel.id,
                    )
                )
            ).first()
            if row:
                thread, channel = row
        elif channel_id:
            channel = await resolve_channel(db, tenant, channel_id)
            if channel is not None:
                if contact and contact != "unknown":
                    conditions = [ChannelThread.contact_phone == contact]
                    digits = "".join(ch for ch in contact if ch.isdigit())
                    if len(digits) >= 6:
                        conditions.append(
                            ChannelThread.contact_phone_hash
                            == hash_contact_phone(digits)
                        )
                    cond = or_(*conditions)
                else:
                    cond = ChannelThread.contact_phone.is_(None)
                thread = (
                    await db.execute(
                        select(ChannelThread).where(
                            ChannelThread.channel_id == channel.id, cond
                        )
                    )
                ).scalar_one_or_none()
        if thread is None or channel is None:
            return (
                "Conversation not found in this workspace. Use sayvors_list_conversations "
                "for a thread id."
            )
        msg_stmt = select(ChannelMessage).where(
            ChannelMessage.channel_id == channel.id
        )
        if thread.contact_phone_hash is not None:
            msg_stmt = msg_stmt.where(
                ChannelMessage.contact_phone_hash == thread.contact_phone_hash
            )
        elif thread.contact_phone is not None:
            msg_stmt = msg_stmt.where(
                ChannelMessage.contact_phone == thread.contact_phone
            )
        else:
            msg_stmt = msg_stmt.where(ChannelMessage.contact_phone.is_(None))
        messages = list(
            (
                await db.execute(
                    msg_stmt.order_by(
                        ChannelMessage.created_at.desc(), ChannelMessage.id.desc()
                    ).limit(limit)
                )
            ).scalars().all()
        )
        messages.reverse()
        context = None
        ctx_stmt = select(ConversationContext).where(
            ConversationContext.tenant_id == tenant,
            ConversationContext.channel_id == channel.id,
        )
        if thread.contact_phone_hash is not None:
            ctx_stmt = ctx_stmt.where(
                ConversationContext.contact_phone_hash == thread.contact_phone_hash
            )
        else:
            ctx_stmt = ctx_stmt.where(ConversationContext.contact_phone.is_(None))
        context = (
            await db.execute(
                ctx_stmt.order_by(ConversationContext.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
        lead = None
        if thread.contact_phone:
            lead = (
                await db.execute(
                    select(Lead)
                    .where(
                        Lead.tenant_id == tenant,
                        Lead.channel_id == channel.id,
                        Lead.contact_id == thread.contact_phone,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        last_inbound = None
        if channel.platform in ("whatsapp", "instagram", "facebook"):
            inbound_stmt = select(func.max(ChannelMessage.created_at)).where(
                ChannelMessage.channel_id == channel.id,
                ChannelMessage.direction == "inbound",
            )
            if thread.contact_phone_hash is not None:
                inbound_stmt = inbound_stmt.where(
                    ChannelMessage.contact_phone_hash == thread.contact_phone_hash
                )
            elif thread.contact_phone is not None:
                inbound_stmt = inbound_stmt.where(
                    ChannelMessage.contact_phone == thread.contact_phone
                )
            last_inbound = (await db.execute(inbound_stmt)).scalar_one()

    lines = [
        f"# Conversation — {channel.platform} · {short(thread.contact_name or mask_contact(thread.contact_phone), 60)}",
        as_of_line(),
        f"- Thread id: {thread.id} · Channel id: {channel.id} · Platform: {channel.platform}",
        f"- Mode: {thread.conversation_mode} · Unread: {thread.unread_count} · Assigned: {thread.assigned_to or '-'} · "
        f"Category: {thread.category or '-'} · Priority: {thread.priority or '-'}",
        f"- Last message: {when(thread.last_message_at)} ({thread.last_direction or '-'}) · Pinned: {'yes' if thread.pinned_at else 'no'} · Blocked: {'yes' if thread.blocked_at else 'no'}",
    ]
    if channel.platform in ("whatsapp", "instagram", "facebook"):
        if last_inbound is None:
            lines.append("- Reply window: no inbound message recorded")
        else:
            end = (as_utc(last_inbound) or now_utc()) + timedelta(hours=24)
            is_open = now_utc() < end
            lines.append(
                f"- 24h reply window: {'open until ' + when(end) if is_open else 'closed (last inbound ' + when(last_inbound) + ')'}"
            )
    else:
        lines.append("- Reply window: none for this platform")

    lines.extend(["", "## Stored summary"])
    if context is None:
        lines.append("- no conversation summary stored")
    else:
        decrypted = ""
        try:
            decrypted = decrypt_message_content(context.summary) or ""
        except Exception:  # noqa: BLE001
            decrypted = ""
        lines.append(
            f"- {short(decrypted, 600) if decrypted else '(summary unavailable)'} "
            f"(covers {context.message_count} messages, {when(context.created_at)})"
        )
    lines.extend(["", "## Linked lead/ticket"])
    if lead is None:
        lines.append("- no lead/ticket linked to this thread")
    else:
        lines.append(
            f"- Ticket {lead.ticket_number or '-'} · status {lead.ticket_status} · stage {lead.stage} · "
            f"priority {lead.priority} · category {lead.category or '-'} · opt-out: {'yes' if lead.opt_out else 'no'}"
        )
    lines.extend(["", f"## Recent messages ({len(messages)})"])
    if not messages:
        lines.append("- no messages stored")
    else:
        out_rows = []
        for message in messages:
            text = ""
            try:
                text = decrypt_message_content(message.content) or ""
            except Exception:  # noqa: BLE001
                text = ""
            kind = message.content_type or ("deleted" if message.deleted_at else "text")
            if message.media_mime_type:
                kind += f" ({message.media_mime_type})"
            if message.deleted_at:
                text = "(removed locally)"
            out_rows.append(
                [
                    when(message.created_at),
                    message.direction,
                    kind,
                    message.handled_by or "unknown",
                    message.status,
                    short(text, 500) if text else "-",
                ]
            )
        lines.extend(table(["When", "Dir", "Type", "Handled by", "Status", "Text"], out_rows))
    lines.extend(["", "- Dashboard: /dashboard/inbox"])
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_leads(
    stage: str | None = None,
    category: str | None = None,
    priority: str | None = None,
    assigned_to: str | None = None,
    due_before: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> str:
    """Leads pipeline: ticket identity, stage, category, priority and next action.

    Args:
        stage: optional new, qualified, follow_up, converted or lost.
        category: optional lead category (wholesale, retail, booking, quote,
            support, info).
        priority: optional normal or important.
        assigned_to: optional assignee user id.
        due_before: optional ISO datetime (UTC) limiting next_action_at.
        limit: maximum rows (1-100).
        cursor: next_cursor from a previous call.

    Returns:
        Markdown rows: created, ticket number/status, stage, category,
        priority, summary, next action, assigned, opt-out, masked contact.
    """
    from ...channels.models import Lead

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    due_dt = None
    if due_before:
        try:
            due_dt = datetime.fromisoformat(due_before.replace("Z", "+00:00"))
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return "due_before must be an ISO datetime, e.g. 2026-12-20T12:00:00Z."
    try:
        cursor_parts = parse_cursor(cursor)
    except ValueError as exc:
        return str(exc)
    async with session() as db:
        stmt = apply_channel_scope(
            select(Lead).where(Lead.tenant_id == tenant), Lead.channel_id
        )
        if stage:
            stmt = stmt.where(Lead.stage == stage.strip().lower())
        if category:
            stmt = stmt.where(Lead.category == category.strip().lower())
        if priority:
            stmt = stmt.where(Lead.priority == priority.strip().lower())
        if assigned_to:
            stmt = stmt.where(Lead.assigned_to == assigned_to)
        if due_dt is not None:
            stmt = stmt.where(
                Lead.next_action_at.isnot(None), Lead.next_action_at <= due_dt
            )
        if cursor_parts:
            t, cid = cursor_parts
            stmt = stmt.where(
                or_(
                    Lead.created_at < t,
                    and_(Lead.created_at == t, Lead.id < cid),
                )
            )
        rows = list(
            (
                await db.execute(
                    stmt.order_by(Lead.created_at.desc(), Lead.id.desc()).limit(limit + 1)
                )
            ).scalars().all()
        )
    has_more = len(rows) > limit
    rows = rows[:limit]
    lines = ["# Leads", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No leads match this filter."])
    lines.extend(
        table(
            [
                "Created",
                "Ticket",
                "Stage",
                "Category",
                "Priority",
                "Summary/request",
                "Next action",
                "Assigned",
                "Opt-out",
                "Contact",
            ],
            [
                [
                    when(row.created_at),
                    f"{row.ticket_number or '-'} ({row.ticket_status})",
                    row.stage,
                    row.category or "-",
                    row.priority,
                    short(row.summary or row.request or "", 110),
                    when(row.next_action_at),
                    row.assigned_to or "-",
                    "yes" if row.opt_out else "no",
                    (
                        f"{short(row.contact_name, 40)} ({mask_contact(row.contact_id)})"
                        if row.contact_name
                        else mask_contact(row.contact_id)
                    ),
                ]
                for row in rows
            ],
        )
    )
    lines.append("")
    lines.append("- Dashboard: /dashboard/leads")
    if has_more and rows:
        lines.append(f"- next_cursor: {cursor_for(rows[-1].created_at, rows[-1].id)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_message_templates(
    status: str | None = None,
    category: str | None = None,
    limit: int = 25,
) -> str:
    """Workspace WhatsApp message templates and their approval status.

    Args:
        status: optional approved, pending, rejected, paused, disabled, draft.
        category: optional utility, marketing or authentication.
        limit: maximum rows (1-100).

    Returns:
        Markdown rows: name, language, category, status, variables, synced.
    """
    from ...whatsapp_templates.models import WhatsAppTemplate

    tenant = current_tenant()
    limit = clamp_int(limit, 25, 1, 100)
    async with session() as db:
        stmt = select(WhatsAppTemplate).where(WhatsAppTemplate.tenant_id == tenant)
        if status:
            stmt = stmt.where(WhatsAppTemplate.status == status.strip().lower())
        if category:
            stmt = stmt.where(WhatsAppTemplate.category == category.strip().lower())
        rows = list(
            (
                await db.execute(
                    stmt.order_by(WhatsAppTemplate.name, WhatsAppTemplate.language).limit(
                        limit
                    )
                )
            ).scalars().all()
        )
    lines = ["# Message templates", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No WhatsApp templates stored for this workspace."])
    lines.extend(
        table(
            ["Name", "Language", "Category", "Status", "Variables", "Last synced", "Preview"],
            [
                [
                    row.name,
                    row.language,
                    row.category,
                    row.status,
                    row.variables,
                    when(row.last_synced_at),
                    short(row.body, 100),
                ]
                for row in rows
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_get_ticket(ticket_id: str) -> str:
    """One support ticket in full: subject, SLA, body, assignee and resolution.

    Args:
        ticket_id: ticket id from sayvors_list_tickets.

    Returns:
        Markdown detail with the decrypted body (bounded), timeline fields
        and deep link.
    """
    from ...channels.models import Channel
    from ...channels.service import decrypt_message_content
    from ...tickets.models import Ticket

    tenant = current_tenant()
    ident = str(ticket_id or "").strip()
    if not ident:
        return "A ticket_id is required."
    async with session() as db:
        ticket = (
            await db.execute(
                apply_channel_scope(
                    select(Ticket).where(
                        Ticket.id == ident, Ticket.tenant_id == tenant
                    ),
                    Ticket.channel_id,
                )
            )
        ).scalar_one_or_none()
        if ticket is None:
            return f"Ticket '{ident}' not found in this workspace. Use sayvors_list_tickets."
        channel = await db.get(Channel, ticket.channel_id) if ticket.channel_id else None
    body = ""
    try:
        body = decrypt_message_content(ticket.body) or ""
    except Exception:  # noqa: BLE001
        body = ""
    now = now_utc()
    due = as_utc(ticket.sla_due_at)
    overdue = bool(
        ticket.status in ("open", "acknowledged") and due is not None and due < now
    )
    lines = [
        f"# Ticket — {short(ticket.subject or '(no subject)', 120)}",
        as_of_line(),
        f"- Ticket id: {ticket.id} · Source: {ticket.source} ({ticket.source_ref})",
        f"- Channel: {location_label(channel) if channel else (ticket.channel_id or '-')} · Channel id: {ticket.channel_id or '-'}",
        f"- Severity: {ticket.severity} · Status: {ticket.status} · SLA due: {when(ticket.sla_due_at)} · Overdue: {'yes' if overdue else 'no'}",
        f"- Assigned to: {ticket.assigned_to or '-'} · First response: {when(ticket.first_response_at)} · Resolved: {when(ticket.resolved_at)}",
        f"- Created: {when(ticket.created_at)} · Updated: {when(ticket.updated_at)}",
        "- Dashboard: /dashboard/tickets",
        "",
        "## Body",
        (body[:2000] + ("…" if len(body) > 2000 else "")) if body else "(no body)",
    ]
    if ticket.resolution_note:
        lines.extend(["", "## Resolution note", short(ticket.resolution_note, 800)])
    return "\n".join(lines)

"""MCP draft tools (Phase 2): prepare drafts/approval requests, never send.

Every tool in this module requires ``sayvors:draft`` and creates either an
existing-Sayvors draft (review replies -> ReviewReply pending_approval) or a
tenant-scoped ``mcp_approval_requests`` row. Nothing here sends, publishes,
spends or promises compensation; a logged-in Sayvors member with the matching
domain permission must decide in the web UI.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import or_, select

from ..approvals import (
    KIND_LABELS,
    create_request,
    decode_payload,
)
from ..auth import current_credential, current_tenant
from ..scope import apply_channel_scope, is_channel_allowed
from ..tooling import register_draft_tool
from .common import (
    as_of_line,
    as_utc,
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

_ALLOWED_CHANNELS = ("google", "instagram", "facebook", "whatsapp", "x", "linkedin", "email")
_REVIEW_REQUEST_CHANNELS = ("whatsapp", "email", "sms")
_FORBIDDEN_REQUEST_PATTERNS = (
    "discount",
    "coupon",
    "voucher",
    "free ",
    "freebie",
    "gift",
    "reward",
    "cashback",
    "only if",
    "if you enjoyed",
    "if you're happy",
    "if you are happy",
    "5-star",
    "5 star",
    "five star",
    "positive review",
    "quota",
    "خصم",
    "قسيمة",
    "كوبون",
    "مجاني",
    "هدية",
    "مكافأة",
    "إذا أعجبتك",
    "اذا اعجبتك",
    "إذا كنت راضي",
    "إذا كنت راضياً",
    "فلترة",
)


def _actor():
    cred = current_credential()
    if cred is None:
        return "direct", None, None
    return cred.kind, cred.credential_id, cred.client_id


def _has_arabic(text: str | None) -> bool:
    value = text or ""
    letters = [ch for ch in value if ch.isalpha()]
    if not letters:
        return False
    arabic = sum(1 for ch in letters if "\u0600" <= ch <= "\u06ff")
    return arabic * 2 >= len(letters)


def _resolve_language(explicit: str | None, sample: str | None) -> str:
    if explicit:
        wanted = explicit.strip().lower()
        if wanted in ("en", "ar"):
            return wanted
    return "ar" if _has_arabic(sample) else "en"


async def _business_facts(db, tenant: str) -> dict:
    from ...profile.facts_store import get_facts
    from ..scope import filter_facts_for_scope

    try:
        facts = await get_facts(db, tenant) or {}
        return await filter_facts_for_scope(db, tenant, facts)
    except Exception:  # noqa: BLE001 - missing facts must not block a draft
        return {}


def _business_name(facts: dict) -> str:
    business = facts.get("business") if isinstance(facts, dict) else None
    if isinstance(business, dict):
        name = str(business.get("name") or "").strip()
        if name:
            return name[:80]
    return "our business"


def _business_or_branch(facts: dict, channel) -> str:
    """Prefer business name; fall back to the branch name, never 'our business'."""
    name = _business_name(facts)
    if name != "our business":
        return name
    return location_label(channel)


def _website_from_facts(facts: dict) -> str | None:
    if not isinstance(facts, dict):
        return None
    contact = facts.get("contact")
    if isinstance(contact, dict):
        value = str(contact.get("website") or contact.get("url") or "").strip()
        if value:
            return value[:1000]
    value = str(facts.get("website") or "").strip()
    return value[:1000] or None


def _offered_services(facts: dict) -> list[str]:
    services = facts.get("services") if isinstance(facts, dict) else None
    raw = services.get("offered") if isinstance(services, dict) else services
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text[:60])
    return out[:8]


async def _draft_markdown(row, payload: dict, created: bool) -> str:
    if not created:
        payload = decode_payload(row.payload_encrypted)
    kind_label = KIND_LABELS.get(row.kind, row.kind)
    lines = [
        f"# Draft — {kind_label}",
        as_of_line(),
        f"- Draft id: {row.id} · Status: {row.status} · Approval link: /dashboard/approvals/{row.id}",
    ]
    if payload.get("title"):
        lines.append(f"- Title: {short(payload['title'], 160)}")
    if not created:
        lines.append("- Existing draft returned (idempotent replay).")
    if payload.get("reviewer_note"):
        lines.append(f"- Reviewer note: {short(payload['reviewer_note'], 400)}")
    if payload.get("text"):
        lines.extend(["", "## Draft", str(payload["text"])])
    sections = payload.get("sections") or []
    if sections:
        lines.extend(["", "## Draft"])
        for section in sections:
            if not isinstance(section, dict):
                continue
            lines.append(f"### {section.get('title') or 'Section'}")
            lines.append(str(section.get("text") or ""))
            lines.append("")
    citations = payload.get("citations") or []
    if citations:
        lines.extend(["", "## Grounding / citations"])
        lines.extend(f"- {item}" for item in citations[:15])
    warnings = payload.get("warnings") or []
    if warnings:
        lines.extend(["", "## Warnings"])
        lines.extend(f"- {item}" for item in warnings[:10])
    lines.append("")
    if row.kind == "review_request":
        lines.append(
            "- Nothing was sent. Approving records the decision only in this phase; sending "
            "requires an active campaign and is not enabled yet."
        )
    else:
        lines.append(
            "- Nothing was sent or published. A human must decide in Sayvors; external "
            "sending/publishing is not enabled in this phase."
        )
    return "\n".join(lines)


async def _save_draft(
    db,
    tenant: str,
    *,
    kind: str,
    target: dict,
    payload: dict,
    idempotency_key: str | None,
) -> tuple[object, bool]:
    actor_kind, actor_id, client_id = _actor()
    return await create_request(
        db,
        tenant_id=tenant,
        kind=kind,
        target=target,
        payload=payload,
        idempotency_key=idempotency_key,
        actor_kind=actor_kind,
        actor_id=actor_id,
        actor_client_id=client_id,
    )


@register_draft_tool
async def sayvors_draft_review_reply(review_id: str) -> str:
    """Draft an AI review reply into the existing Outbox approval queue.

    Args:
        review_id: internal review id or Google review resource id from
            sayvors_list_reviews.

    Returns:
        Markdown with the pending draft, review basis, warnings and a link to
        /dashboard/outbox. Never posts. If a pending draft already exists for
        the review it is returned instead of creating a duplicate.
    """
    from ...channels.models import AutoReplyConfig, Channel, ReviewReply
    from ...analytics.models import ReviewInsight

    tenant = current_tenant()
    ident = str(review_id or "").strip()
    if not ident:
        return "A review_id is required."
    async with session() as db:
        review = (
            await db.execute(
                apply_channel_scope(
                    select(ReviewInsight).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.removed_at.is_(None),
                        (
                            (ReviewInsight.id == ident)
                            | (ReviewInsight.review_id == ident)
                        ),
                    ),
                    ReviewInsight.channel_id,
                )
            )
        ).scalar_one_or_none()
        if review is None:
            return "Review not found in this workspace. Use sayvors_list_reviews."
        channel = await db.get(Channel, review.channel_id)
        if (
            channel is None
            or channel.user_id != tenant
            or channel.platform != "google_reviews"
            or not is_channel_allowed(channel.id)
        ):
            return "Review channel not found in this workspace."
        existing = (
            await db.execute(
                select(ReviewReply)
                .where(
                    ReviewReply.channel_id == channel.id,
                    ReviewReply.review_id == review.review_id,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None and existing.status == "pending_approval":
            return _pending_review_markdown(
                existing,
                channel,
                existing=True,
                review=review,
            )
        if existing is not None and existing.status == "posted":
            return (
                "A reply is already posted for this review. Edit it in the Outbox or "
                "Google directly; no new draft was created."
            )
        if existing is not None:
            await db.delete(existing)
            await db.flush()
        config = (
            await db.execute(
                select(AutoReplyConfig).where(
                    AutoReplyConfig.channel_id == channel.id
                )
            )
        ).scalar_one_or_none()
        if config is None:
            config = AutoReplyConfig(channel_id=channel.id)
            db.add(config)
        from ...channels.review_reply import generate_auto_reply

        try:
            reply_text, _ = await generate_auto_reply(
                config,
                channel,
                review.rating,
                review.review_text,
                review.reviewer_name,
                db,
                review_id=review.review_id,
            )
        except Exception as exc:  # noqa: BLE001 - provider failure stays visible
            channel_ref = channel.id
            await db.rollback()
            import logging

            logging.getLogger(__name__).warning(
                "MCP draft review reply generation failed tenant=%s channel=%s: %s",
                tenant,
                channel_ref,
                exc,
            )
            raise ToolError(
                "Review reply generation failed; nothing was drafted. Try again shortly."
            ) from exc
        reply_text = (reply_text or "").strip()
        if not reply_text:
            await db.rollback()
            raise ToolError(
                "Review reply generation returned no text; nothing was drafted."
            )
        reply = ReviewReply(
            channel_id=channel.id,
            review_id=review.review_id,
            rating=review.rating,
            review_text=review.review_text,
            reviewer_name=review.reviewer_name,
            reply_text=reply_text,
            status="pending_approval",
            generation_attempt=1,
        )
        db.add(reply)
        await db.commit()
        # Commit expires loaded rows; refresh everything the response renders
        # so no lazy attribute access happens outside the async session.
        await db.refresh(reply)
        await db.refresh(review)
        await db.refresh(channel)
        return _pending_review_markdown(reply, channel, existing=False, review=review)


def _pending_review_markdown(
    reply, channel, *, existing: bool, review
) -> str:
    lines = [
        "# Draft — Review reply",
        as_of_line(),
        f"- Reply id: {reply.id} · Status: {reply.status} · Review id: {review.id}",
        f"- Location: {location_label(channel)} · Reviewer: {short(reply.reviewer_name or 'Guest', 40)} · {reply.rating}★",
    ]
    if existing:
        lines.append("- Existing pending draft returned (idempotent; no duplicate created).")
    lines.extend(
        [
            "",
            "## Draft",
            (reply.reply_text or "").strip()[:4000],
            "",
            "## Grounding",
            f"- Review: {short(reply.review_text or '(star rating only)', 160)}",
            f"- Generated via Sayvors review reply pipeline (generation attempt {reply.generation_attempt})",
            "",
            "## Warnings",
            "- Nothing was posted to Google. Approve or edit it in the Outbox; "
            "posting is an explicit human action there.",
            "",
            "- Approval link: /dashboard/outbox",
        ]
    )
    return "\n".join(lines)


@register_draft_tool
async def sayvors_draft_dm_reply(
    thread_id: str | None = None,
    channel_id: str | None = None,
    contact: str | None = None,
    instructions: str | None = None,
    language: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a reply for an inbox conversation into the Sayvors approval queue.

    Args:
        thread_id: thread id from sayvors_list_conversations (preferred).
        channel_id: channel id alternative to thread_id (with contact).
        contact: exact thread contact key with channel_id.
        instructions: optional reviewer note stored with the draft (not sent).
        language: optional en or ar; otherwise detected from the latest inbound.
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with draft text, context citations, warnings, expiry/reply
        window caveat and /dashboard/approvals/<id>. Never sends a message.
    """
    from ...channels.models import Channel, ChannelMessage, ChannelThread
    from ...channels.service import decrypt_message_content, hash_contact_phone

    tenant = current_tenant()
    if language and language.strip().lower() not in ("en", "ar"):
        return "language must be en or ar."
    note = (instructions or "").strip()[:500] or None
    async with session() as db:
        channel = None
        thread = None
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
            if result:
                thread, channel = result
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
                "Conversation not found in this workspace. Use "
                "sayvors_list_conversations for a thread id."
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
                    msg_stmt.order_by(ChannelMessage.created_at.desc()).limit(6)
                )
            ).scalars().all()
        )
        messages.reverse()
        facts = await _business_facts(db, tenant)

        last_inbound = None
        for message in reversed(messages):
            if message.direction == "inbound":
                try:
                    last_inbound = decrypt_message_content(message.content) or ""
                except Exception:  # noqa: BLE001
                    last_inbound = ""
                break
        lang = _resolve_language(language, last_inbound)
        business = _business_or_branch(facts, channel)
        name = (thread.contact_name or "").strip()[:60] or ("there" if lang == "en" else "بك")
        complaint = (thread.category or "").lower() == "complaint" or (
            thread.priority or ""
        ).lower() in ("high", "urgent")
        if lang == "ar":
            if complaint:
                text = (
                    f"أهلاً {name}، نعتذر عن التجربة التي مررت بها مع {business}. "
                    "استلمنا رسالتك وفريقنا يراجعها الآن وسيتابع معك قريباً."
                )
            else:
                text = (
                    f"أهلاً {name}، شكراً لتواصلك مع {business}. "
                    "استلمنا رسالتك وسيتابع معك فريقنا هنا قريباً."
                )
        else:
            if complaint:
                text = (
                    f"Hi {name}, we're sorry about your experience with {business}. "
                    "We've received your message and our team is reviewing it now; "
                    "we'll follow up with you here shortly."
                )
            else:
                text = (
                    f"Hi {name}, thanks for reaching out to {business}. "
                    "We've received your message and our team will follow up with you here shortly."
                )
        if channel.platform in ("whatsapp", "instagram", "facebook"):
            inbound_times = [
                as_utc(m.created_at)
                for m in messages
                if m.direction == "inbound" and m.created_at is not None
            ]
            last_time = max(inbound_times) if inbound_times else None
            window_closed = (
                last_time is None
                or now_utc() > last_time + timedelta(hours=24)
            )
        else:
            window_closed = False
        warnings = [
            "Sending is not enabled in this phase; approval records the decision only.",
        ]
        if window_closed and channel.platform in ("whatsapp", "instagram", "facebook"):
            warnings.append(
                "24h reply window is closed or unknown; a free-form reply would be rejected "
                "(WhatsApp requires an approved template, IG/Messenger require a human-agent tag)."
            )
        if not last_inbound:
            warnings.append("No recent inbound message text found; review context before approving.")
        citations = [
            f"Business name from stored facts: {business}",
            f"Thread: {len(messages)} recent message(s); category {(thread.category or '-')}; priority {(thread.priority or '-')}",
            f"Language: {lang}",
        ]
        payload = {
            "text": text,
            "citations": citations,
            "warnings": warnings,
            "reviewer_note": note,
            "language": lang,
        }
        target = {"channel_id": channel.id, "thread_id": thread.id}
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="dm_reply",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)


@register_draft_tool
async def sayvors_draft_comment_reply(
    comment_id: str,
    instructions: str | None = None,
    language: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a public reply to a stored Instagram/Facebook comment.

    Args:
        comment_id: internal comment id or platform comment id.
        instructions: optional reviewer note stored with the draft.
        language: optional en or ar; detected from the comment otherwise.
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with the draft, citations, warnings and approval link. Never
        posts a comment.
    """
    from ...channels.models import Channel, ChannelComment
    from ...channels.service import decrypt_message_content

    tenant = current_tenant()
    if language and language.strip().lower() not in ("en", "ar"):
        return "language must be en or ar."
    ident = str(comment_id or "").strip()
    if not ident:
        return "A comment_id is required."
    note = (instructions or "").strip()[:500] or None
    async with session() as db:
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
        if result is None:
            return "Comment not found in this workspace. Use sayvors_list_comments."
        comment, channel = result
        if comment.direction != "inbound":
            return "Only inbound comments can have a reply drafted."
        try:
            content = decrypt_message_content(comment.content) or ""
        except Exception:  # noqa: BLE001
            content = ""
        facts = await _business_facts(db, tenant)
        business = _business_or_branch(facts, channel)
        lang = _resolve_language(language, content)
        author = (comment.author_name or comment.author_id or "").strip()[:40]
        greeting_name = author or ("there" if lang == "en" else "بك")
        is_question = "?" in content or "؟" in content
        lowered_content = content.lower()
        wants_link = any(
            token in lowered_content
            for token in ("link", "url", "رابط", "الرابط", "لينك")
        )
        link_url = None
        link_source = None
        if wants_link:
            link_url = _website_from_facts(facts)
            if link_url:
                link_source = "stored business website"
            else:
                try:
                    from ...analytics.review_requests import (
                        review_share_link_for_channel,
                    )

                    google_channel = (
                        await db.execute(
                            apply_channel_scope(
                                select(Channel)
                                .where(
                                    Channel.user_id == tenant,
                                    Channel.platform == "google_reviews",
                                    Channel.status == "active",
                                )
                                .order_by(Channel.created_at)
                                .limit(1),
                                Channel.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if google_channel is not None:
                        link_url = review_share_link_for_channel(google_channel)
                except Exception:  # noqa: BLE001
                    link_url = None
                if link_url:
                    link_source = (
                        "Sayvors public review page link (no website stored in facts)"
                    )
        warnings = [
            "Nothing was posted. Public comment replies are public speech; a human must edit/approve.",
            "Sending is not enabled in this phase; approval records the decision only.",
        ]
        if (comment.sentiment or "").lower() == "negative":
            warnings.append(
                "Comment is classified negative: keep the public reply brief and move the resolution to a private channel."
            )
        citations = [
            f"Comment excerpt: {short(content, 140) or '(no text)'}",
            f"Channel: {channel.platform} · {location_label(channel)}",
            f"Business: {business}",
        ]
        if lang == "ar":
            if wants_link and link_url:
                text = f"أهلاً {greeting_name}، شكراً لتعليقك! هذا هو الرابط: {link_url}"
                citations.append(f"Link source: {link_source}")
                warnings.append(
                    f"Comment asks for a link; used {link_source}. Verify it is the right link before approving."
                )
            elif wants_link:
                text = (
                    f"أهلاً {greeting_name}، شكراً لتعليقك! راسلنا في الرسائل الخاصة "
                    "وسنرسل لك الرابط."
                )
                warnings.append(
                    "Comment asks for a link but no website/review link is stored; add the correct link before approving."
                )
            elif is_question:
                text = (
                    f"أهلاً {greeting_name}، شكراً لسؤالك! يسعدنا مساعدتك — "
                    "راسلنا في الرسائل الخاصة وسيتابع معك فريقنا."
                )
            else:
                text = f"أهلاً {greeting_name}، شكراً لتعليقك ومشاركتك مع {business}!"
        else:
            if wants_link and link_url:
                text = f"Hi {greeting_name}, thanks for commenting! Here's the link: {link_url}"
                citations.append(f"Link source: {link_source}")
                warnings.append(
                    f"Comment asks for a link; used {link_source}. Verify it is the right link before approving."
                )
            elif wants_link:
                text = (
                    f"Hi {greeting_name}, thanks for commenting! Please check your DMs "
                    "and we'll send you the link."
                )
                warnings.append(
                    "Comment asks for a link but no website/review link is stored; add the correct link before approving."
                )
            elif is_question:
                text = (
                    f"Hi {greeting_name}, thanks for your question! We'd be glad to help "
                    "— please send us a DM and our team will follow up with you."
                )
            else:
                text = (
                    f"Hi {greeting_name}, thanks for commenting and sharing your thoughts "
                    f"about {business}!"
                )
        payload = {
            "text": text,
            "citations": citations,
            "warnings": warnings,
            "reviewer_note": note,
            "language": lang,
        }
        target = {
            "channel_id": channel.id,
            "comment_id": comment.platform_comment_id or comment.id,
        }
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="comment_reply",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)


@register_draft_tool
async def sayvors_draft_mention_reply(
    mention_id: str,
    instructions: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a public X reply to a stored mention (max 280 chars).

    Args:
        mention_id: mention id from sayvors_list_mentions.
        instructions: optional reviewer note stored with the draft.
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with a <=280 character draft, citations, warnings and
        approval link. Never posts or edits the mention.
    """
    from ...channels.models import Channel, XMention

    tenant = current_tenant()
    ident = str(mention_id or "").strip()
    if not ident:
        return "A mention_id is required."
    note = (instructions or "").strip()[:500] or None
    async with session() as db:
        result = (
            await db.execute(
                apply_channel_scope(
                    select(XMention, Channel)
                    .join(Channel, Channel.id == XMention.channel_id)
                    .where(Channel.user_id == tenant, XMention.id == ident),
                    Channel.id,
                )
            )
        ).first()
        if result is None:
            return "Mention not found in this workspace. Use sayvors_list_mentions."
        mention, channel = result
        if mention.status in ("sent", "sending") or mention.reply_post_id:
            return "This mention already has a sent/in-flight reply; no new draft was created."
        facts = await _business_facts(db, tenant)
        business = _business_or_branch(facts, channel)
        username = (mention.author_username or "").strip()
        handle = f"@{username}" if username else "there"
        lang = "ar" if _has_arabic(mention.text) else "en"
        negative = (mention.decision or "") == "escalate"
        if lang == "ar":
            text = (
                f"شكراً لك {handle} على ذكرنا! نعتذر عن التجربة وسعداء بمساعدتك — راسلنا في الرسائل."
                if negative
                else f"شكراً لك {handle} على ذكرنا! يسعدنا أن تجربتك كانت رائعة. — {business}"
            )
        else:
            text = (
                f"Thanks for reaching out, {handle}. We're sorry to hear this — please DM us so we can make it right. — {business}"
                if negative
                else f"Thanks for the shout-out, {handle}! We're glad you enjoyed it. — {business}"
            )
        text = text[:280]
        payload = {
            "text": text,
            "citations": [
                f"Mention excerpt: {short(mention.text, 120)}",
                f"Decision: {mention.decision or '-'} · Kind: {mention.kind}",
                f"Business name from stored facts: {business}",
            ],
            "warnings": [
                "Nothing was posted. X replies are limited to 280 characters and require explicit approval.",
                "Sending is not enabled in this phase; approval records the decision only.",
            ],
            "reviewer_note": note,
            "language": lang,
        }
        target = {"channel_id": channel.id, "mention_id": mention.id}
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="mention_reply",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)


@register_draft_tool
async def sayvors_draft_review_request(
    location_id: str,
    channel: str = "whatsapp",
    timing: str | None = None,
    template_id: str | None = None,
    contact_name: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a compliant review request (no incentives, no gating).

    Args:
        location_id: Google location id from sayvors_list_locations.
        channel: whatsapp, email or sms.
        timing: optional human note (e.g. after_visit, after_order).
        template_id: optional approved WhatsAppTemplate id to use as the body.
        contact_name: optional recipient name used only in the encrypted draft.
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with the exact ask text including the public Sayvors-hosted
        review page link, compliance checks and approval link. Never sends; a
        compliance gate blocks incentives, rating filters and quota wording.
    """
    from ...analytics.review_requests import (
        resolve_review_url,
        review_share_link_for_channel,
    )
    from ...whatsapp_templates.models import WhatsAppTemplate

    tenant = current_tenant()
    ask_channel = (channel or "whatsapp").strip().lower()
    if ask_channel not in _REVIEW_REQUEST_CHANNELS:
        return "channel must be whatsapp, email or sms."
    note = (timing or "").strip()[:80] or None
    name = (contact_name or "").strip()[:80] or None
    async with session() as db:
        google_channel = await resolve_google_channel(db, tenant, location_id)
        if google_channel is None:
            return no_location_message(location_id)
        google_review_url = await resolve_review_url(db, tenant, google_channel.id)
        if not google_review_url:
            return (
                "No Google review link is configured for this location. Connect/verify the "
                "Google profile (or set its Place ID) before drafting a review request."
            )
        review_url = (
            review_share_link_for_channel(google_channel) or google_review_url
        )
        facts = await _business_facts(db, tenant)
        business = _business_or_branch(facts, google_channel)
        template = None
        if template_id:
            template = (
                await db.execute(
                    select(WhatsAppTemplate).where(
                        WhatsAppTemplate.id == str(template_id).strip(),
                        WhatsAppTemplate.tenant_id == tenant,
                    )
                )
            ).scalar_one_or_none()
            if template is None:
                return "Template not found in this workspace."
            if template.status != "approved":
                return (
                    f"Template '{template.name}' is not approved (status: {template.status}); "
                    "choose an approved template or omit template_id."
                )
        if template is not None:
            body = (template.body or "").strip()
            body = body.replace("{{link}}", review_url).replace("{link}", review_url)
            if review_url not in body:
                body = (body + "\n" + review_url).strip()
            placeholders = sorted(set(re.findall(r"\{\{\d+\}\}", body)))
            text = body
        else:
            if _has_arabic(name):
                greeting = name or "بك"
                text = (
                    f"أهلاً {greeting}، شكراً لزيارتك {business}! إذا أمكن، شاركنا تجربتك "
                    f"على Google — رأيك يساعدنا على التحسن: {review_url}"
                )
            else:
                greeting = f"Hi {name}" if name else "Hi there"
                text = (
                    f"{greeting}, thanks for visiting {business}! If you have a moment, "
                    "would you share your experience on Google? It helps our team improve: "
                    f"{review_url}"
                )
            placeholders = []
        lowered = text.lower()
        violations = [
            pattern
            for pattern in _FORBIDDEN_REQUEST_PATTERNS
            if pattern.lower() in lowered
        ]
        if violations:
            return (
                "Draft blocked by review-request compliance gate: remove incentive/gating/quota "
                f"language ({', '.join(violations[:4])}). Google requires the same public link "
                "for every guest and bans incentives or rating filters."
            )
        warnings = [
            "Nothing was sent. Every guest must receive the same public Google link; no incentives, "
            "rating filters or quota wording are allowed.",
            "Sending requires an active review campaign and is not enabled in this phase.",
        ]
        if placeholders:
            warnings.append(
                "Template still contains placeholders: " + ", ".join(placeholders)
            )
        if google_channel.status != "active":
            warnings.append(
                f"Google location status is '{google_channel.status}', not active."
            )
        payload = {
            "text": text,
            "citations": [
                "Public Sayvors review page link for the connected location",
                "Business name from stored facts",
                f"Channel: {ask_channel} · timing: {note or 'unspecified'}",
            ],
            "warnings": warnings,
            "reviewer_note": note,
            "template_id": template.id if template is not None else None,
        }
        target = {
            "channel_id": google_channel.id,
            "review_channel": ask_channel,
            "timing": note or "unspecified",
        }
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="review_request",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)


@register_draft_tool
async def sayvors_draft_content_calendar(
    location_id: str,
    days: int = 14,
    goal: str | None = None,
    channels: list[str] | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a grounded multi-channel content calendar (planning only).

    Args:
        location_id: Google location id from sayvors_list_locations.
        days: number of days to plan (1-30).
        goal: optional short goal note stored with the draft.
        channels: optional channels subset (google, instagram, facebook,
            whatsapp, x, linkedin, email); default google/instagram/facebook.
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with dated post ideas/captions grounded in services, branch
        data and review themes, plus warnings and approval link. Never
        schedules or publishes.
    """
    from ...analytics.models import ReviewInsight
    from ...channels.models import BusinessService

    tenant = current_tenant()
    days = clamp_int(days, 14, 1, 30)
    selected = [
        str(item).strip().lower()
        for item in (channels or ["google", "instagram", "facebook"])
        if str(item).strip()
    ]
    if not selected:
        selected = ["google", "instagram", "facebook"]
    invalid = [item for item in selected if item not in _ALLOWED_CHANNELS]
    if invalid:
        return (
            "Unsupported channel(s): "
            + ", ".join(invalid[:5])
            + ". Use google, instagram, facebook, whatsapp, x, linkedin or email."
        )
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        facts = await _business_facts(db, tenant)
        business = _business_or_branch(facts, channel)
        services = _offered_services(facts)
        if not services:
            rows = list(
                (
                    await db.execute(
                        select(BusinessService)
                        .where(
                            BusinessService.channel_id == channel.id,
                            BusinessService.is_offered.is_(True),
                            BusinessService.declared.is_(True),
                        )
                        .order_by(BusinessService.name)
                        .limit(8)
                    )
                ).scalars().all()
            )
            services = [row.name for row in rows if row.name]
        since = now_utc() - timedelta(days=90)
        review_rows = list(
            (
                await db.execute(
                    select(ReviewInsight)
                    .where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.removed_at.is_(None),
                        ReviewInsight.created_at >= since,
                        ReviewInsight.rating >= 4,
                    )
                    .order_by(ReviewInsight.created_at.desc())
                    .limit(30)
                )
            ).scalars().all()
        )

    topics: list[str] = []
    for review in review_rows:
        for item in review.topics or []:
            name = str((item or {}).get("name") or "").strip()
            if name and name not in topics:
                topics.append(name)
    themes: list[str] = []
    for item in services[:6] + topics[:4]:
        if item not in themes:
            themes.append(item)
    if not themes:
        themes = ["Customer favorite", "Behind the scenes", "Meet the team", "Visit us this week"]
    branch = location_label(channel)
    goal_text = (goal or "").strip()[:200]
    start = now_utc().date()
    sections = []
    for index in range(days):
        day = start + timedelta(days=index)
        theme = themes[index % len(themes)]
        target_channel = selected[index % len(selected)]
        format_hint = {
            "google": "Google Business Profile post/offer",
            "instagram": "Instagram photo or carousel (real photo of the dish/team)",
            "facebook": "Facebook photo post",
            "whatsapp": "WhatsApp status/update",
            "x": "Short X post",
            "linkedin": "LinkedIn post",
            "email": "Email snippet",
        }.get(target_channel, "Post")
        service_line = (
            f" We offer {', '.join(services[:3])}."
            if services
            else ""
        )
        if target_channel == "instagram":
            caption = (
                f"{theme} at {branch}.{service_line} Come say hi or message us to learn more."
            )
        elif target_channel in ("google",):
            caption = (
                f"{theme} at {branch}.{service_line} Visit us this week — see our profile for hours and directions."
            )
        elif target_channel == "x":
            caption = f"{theme} at {branch}.{service_line} Come visit us soon."
        else:
            caption = (
                f"{theme} at {branch}.{service_line} Message us with any questions and we'll be glad to help."
            )
        if goal_text and index == 0:
            caption += f" Goal: {goal_text}"
        sections.append(
            {
                "title": f"Day {index + 1} · {day.isoformat()} · {target_channel}",
                "text": f"Format: {format_hint}\nTheme: {theme}\nCaption/idea: {caption}",
            }
        )
    citations = [
        f"Business: {business} · Location: {branch}",
        "Services: " + (", ".join(services[:5]) if services else "none recorded (add services for sharper ideas)"),
        "Recent positive review themes: " + (", ".join(topics[:5]) if topics else "none in last 90 days"),
    ]
    if goal_text:
        citations.append(f"Owner goal: {goal_text}")
    payload = {
        "title": f"Content calendar — {branch} ({days} days)",
        "sections": sections,
        "citations": citations,
        "warnings": [
            "Nothing was scheduled or published. This is a planning draft for human review.",
            "Use real photos of your own dishes/team; do not present AI-generated food photos as real.",
            "Confirm current hours, prices and offers before publishing.",
            "Sending/publishing is not enabled in this phase; approval records the decision only.",
        ],
    }
    async with session() as db:
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="content_calendar",
                target={"channel_id": channel.id, "days": days},
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)


@register_draft_tool
async def sayvors_draft_campaign_pack(
    location_id: str,
    offer: str,
    objective: str,
    channels: list[str] | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Draft a one-brief campaign pack across owned/channel copy surfaces.

    Args:
        location_id: Google location id from sayvors_list_locations.
        offer: the offer/update text from the owner's brief (verbatim basis).
        objective: the goal of the campaign (short text).
        channels: optional channel subset note (google, instagram, facebook,
            whatsapp, email, x, linkedin).
        idempotency_key: optional key; replaying it returns the same draft.

    Returns:
        Markdown with GBP offer copy, IG/FB caption, 15s reel script,
        WhatsApp template suggestion and email copy, grounded in the brief
        and stored facts, plus warnings and approval link. Nothing published
        or sent.
    """
    tenant = current_tenant()
    offer_text = (offer or "").strip()[:300]
    objective_text = (objective or "").strip()[:500]
    if not offer_text:
        return "An offer/update text is required."
    if not objective_text:
        return "An objective is required."
    selected = [
        str(item).strip().lower() for item in (channels or []) if str(item).strip()
    ]
    if selected:
        invalid = [item for item in selected if item not in _ALLOWED_CHANNELS]
        if invalid:
            return (
                "Unsupported channel(s): "
                + ", ".join(invalid[:5])
                + "."
            )
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        facts = await _business_facts(db, tenant)
        business = _business_or_branch(facts, channel)
        services = _offered_services(facts)
    branch = location_label(channel)
    service_text = f"Featuring: {', '.join(services[:3])}. " if services else ""
    sections = [
        {
            "title": "Google Business Profile — Offer post",
            "text": (
                f"Title: {offer_text[:55]}\n"
                f"Body: {offer_text}. {objective_text} {service_text}"
                f"Visit {branch} for details."
            ),
        },
        {
            "title": "Instagram / Facebook caption",
            "text": f"{offer_text}\n\n{objective_text}\n\n{service_text}Visit us at {branch} or message us to learn more.",
        },
        {
            "title": "Reel / short video script (15s)",
            "text": (
                f"0-3s hook: on-screen text '{offer_text[:70]}' + close-up of the dish.\n"
                f"3-10s: show the team/product at {branch}; voiceover: '{objective_text[:140]}'.\n"
                f"10-15s: call to action: 'Visit us at {branch} or message us today.'\n"
                "Use real footage of your own food/team; no AI-generated food footage."
            ),
        },
        {
            "title": "WhatsApp template suggestion (needs Meta approval)",
            "text": (
                f"Hi {{{{1}}}}, {offer_text}. {objective_text} "
                f"Reply to this message or visit {branch} for details."
            ),
        },
        {
            "title": "Email copy",
            "text": (
                f"Subject: {offer_text[:70]} — {business}\n"
                f"Preview text: {objective_text[:90]}\n"
                f"Body: Hi {{{{name}}}}, {offer_text}. {objective_text} {service_text}"
                f"Visit {branch} or reply to this email for details.\n"
                "Include your business address and an unsubscribe link in the real send."
            ),
        },
    ]
    if selected:
        sections.append(
            {
                "title": "Requested channel scope",
                "text": ", ".join(selected),
            }
        )
    payload = {
        "title": f"Campaign pack — {short(offer_text, 60)}",
        "sections": sections,
        "citations": [
            f"Offer text (owner brief): {offer_text}",
            f"Objective (owner brief): {objective_text}",
            f"Business facts: {business} · Location: {branch}",
            "Services: " + (", ".join(services[:5]) if services else "none recorded"),
        ],
        "warnings": [
            "Nothing was scheduled, published or sent. This is a draft for human review.",
            "Verify price/discount/availability terms in the offer before publishing; no prices or claims were invented.",
            "WhatsApp templates must be approved by Meta before sending.",
            "Use real photos/videos of your own business; avoid AI-generated food imagery.",
            "Sending/publishing is not enabled in this phase; approval records the decision only.",
        ],
    }
    async with session() as db:
        try:
            row, created = await _save_draft(
                db,
                tenant,
                kind="campaign_pack",
                target={
                    "channel_id": channel.id,
                    "channels": selected or list(_ALLOWED_CHANNELS[:3]),
                },
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Draft not created: {exc}"
        return await _draft_markdown(row, payload, created)

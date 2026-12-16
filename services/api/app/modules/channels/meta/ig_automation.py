"""Autopilot for Instagram comments: classify, then reply or hide.

Instagram's Graph API lets a business reply to a comment and hide/unhide it
(there is no like or bookmark on another user's comment for a business
account, so those actions simply do not exist here - unlike X).

Two stages, like the X mention policy:

1. ``decide`` asks the tenant's LLM to classify one comment and draft a reply,
   grounded in the identity + business facts.
2. ``gate`` is a pure rule layer over that answer. The model proposes, the
   rules veto. The non-negotiable rule: **criticism is never hidden.** Hiding
   is only for spam/abuse (and is reversible); a complaint gets an honest
   answer or goes to a human.

``automate`` claims ``action_status`` on the comment row before the LLM or any
Graph call, so a webhook replay can never act twice.
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update

from ..models import ChannelComment, InstagramAutomationSettings
from ..service import decrypt_token, encrypt_message_content

logger = logging.getLogger(__name__)

# Only fresh comments are automated (backfill/history stays human).
AUTOMATION_WINDOW = timedelta(hours=24)
REPLY_MAX_CHARS = 300  # a comment reply is a conversation, not a caption

_SYSTEM = (
    "You triage public Instagram comments on a small business's own posts "
    "and decide what the brand account should do. Reply with STRICT JSON "
    "only, no other text: "
    '{"intent": "praise|question|complaint|spam|abuse|neutral", '
    '"sentiment": "positive|neutral|negative", '
    '"should_reply": true|false, '
    '"reply": "<public reply, max 300 chars, same language as the comment, '
    'empty when not replying>", '
    '"should_hide": true|false, '
    '"confidence": <0..1>, "reason": "<max 200 chars>"}. '
    "Rules: answer questions only from the business facts; never invent "
    "services, prices, hours or offers. Complaints: acknowledge, stay calm, "
    "never argue, never promise refunds; invite to DM when details are "
    "needed. Praise: short genuine thank-you, no marketing. Spam or abuse: "
    "hide, no reply. NEVER hide criticism, complaints or negative feedback - "
    "hiding is only for spam, scams, harassment or abusive content. Replies "
    "are public: no personal data, no em dashes, no hashtags unless asked. "
    "confidence is how sure you are of the intent AND the reply."
)


@dataclass(frozen=True)
class CommentDecision:
    action: str  # reply | hide | none | escalate
    reply_text: str | None
    confidence: float
    reason: str
    intent: str = "neutral"
    sentiment: str = "neutral"


def gate(
    raw: dict,
    *,
    min_confidence: float = 0.75,
    auto_reply: bool = True,
    auto_hide: bool = True,
) -> CommentDecision:
    """Pure rule layer: the model proposes, these rules dispose."""
    intent = str(raw.get("intent") or "neutral").lower().strip()
    sentiment = str(raw.get("sentiment") or "neutral").lower().strip()
    if sentiment not in ("positive", "neutral", "negative"):
        sentiment = "neutral"
    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence"))))
    except (TypeError, ValueError):
        confidence = 0.0
    reason = str(raw.get("reason") or "")[:500]
    reply = str(raw.get("reply") or "").strip()[:REPLY_MAX_CHARS]
    should_reply = bool(raw.get("should_reply")) and bool(reply)
    should_hide = bool(raw.get("should_hide"))

    # Hiding is censorship for anything but spam/abuse, whatever the model says.
    if sentiment == "negative" or intent == "complaint":
        should_hide = False
    if intent in ("spam", "abuse"):
        return CommentDecision(
            "hide" if auto_hide else "none", None, confidence,
            reason or "spam", intent, sentiment,
        )
    if confidence < min_confidence:
        return CommentDecision(
            "escalate", None, confidence,
            reason or "low confidence; needs a human", intent, sentiment,
        )
    if not auto_reply:
        should_reply = False
    if should_reply:
        return CommentDecision("reply", reply, confidence, reason, intent, sentiment)
    if should_hide and auto_hide:
        return CommentDecision("hide", None, confidence, reason, intent, sentiment)
    return CommentDecision("none", None, confidence, reason, intent, sentiment)


def _parse_json(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("model returned no JSON object")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("model returned non-object JSON")
    return data


async def decide(
    db, channel, comment, settings=None, *,
    platform: str = "Instagram",
    media_context: dict | None = None,
    thread_context: str | None = None,
) -> CommentDecision:
    """Classify one comment and propose an action (never executes it).

    ``media_context`` (the post's caption/type) and ``thread_context`` (the
    parent comment) are gathered by the caller - they need a token and a DB
    read - and only shape the prompt here.
    """
    from ....modules.llm.gateway import LLMMessage, complete, resolve_tenant_model
    from ...retrieval.evidence import EvidenceNeed
    from ...retrieval.layer import identity as _layer_identity
    from ...retrieval.layer import retrieve_evidence

    model_id = await resolve_tenant_model(db)
    context_parts: list[str] = []
    try:
        identity_block = await _layer_identity(db, channel.user_id)
        if identity_block:
            context_parts.append(identity_block)
    except Exception as e:  # noqa: BLE001 - triage can proceed without it
        logger.warning("Business identity unavailable for IG comment policy: %s", e)

    text = comment.content or ""
    try:
        from ..service import decrypt_message_content

        text = decrypt_message_content(text) or ""
    except Exception:  # noqa: BLE001 - keep the raw text
        pass
    try:
        res = await retrieve_evidence(
            [EvidenceNeed(kind="business_profile", query=text or "comment")],
            tenant_id=channel.user_id, db=db,
        )
        rendered = (res.get("business_profile").rendered
                    if res.get("business_profile") else "")
        if rendered:
            context_parts.append(
                "Facts from the business Databank (use these for specifics):\n"
                + rendered
            )
    except Exception as e:  # noqa: BLE001 - facts are optional
        logger.warning("Databank facts unavailable for IG comment policy: %s", e)

    user_msg = (
        ("\n".join(context_parts) + "\n" if context_parts else "")
        + "Write ONLY what the facts above support.\n"
        + _post_and_thread_block(media_context, thread_context)
        + f"Commenter: @{comment.author_name or comment.author_id or 'someone'}\n"
        f"Comment:\n{text[:2000]}"
    )
    resp = await complete(
        model=model_id,
        messages=[LLMMessage(role="user", content=user_msg)],
        # The prompt names the platform: Instagram and Facebook share the
        # same triage rules but read as the right network to the model.
        system_prompt=_SYSTEM.replace("Instagram", platform),
        temperature=0.3,
        max_tokens=1200,
        tenant_id=channel.user_id,
        purpose="instagram.comment_autopilot",
    )
    return gate(
        _parse_json(resp.content or ""),
        min_confidence=float(getattr(settings, "min_confidence", 0.75) or 0.75),
        auto_reply=bool(getattr(settings, "auto_reply", True)),
        auto_hide=bool(getattr(settings, "auto_hide", True)),
    )


# ── settings + execution ─────────────────────────────────────────────────


# Signals that the comment wants something back. Deliberately generous: a
# false "needs the model" only costs a call, a false "no reply" loses a
# customer. English and Arabic forms, plus the Arabic question mark.
_NEEDS_ATTENTION = (
    "?", "\u061f",
    "how", "what", "where", "when", "which", "why", "can i", "could", "do you",
    "is there", "price", "cost", "link", "available", "open", "closed",
    "order", "deliver", "book", "reserve", "help", "menu", "wifi", "parking",
    "\u0643\u0645", "\u0647\u0644", "\u0648\u064a\u0646", "\u0645\u062a\u0649",
    "\u0628\u0643\u0645", "\u0623\u0628\u063a\u0649", "\u0627\u0628\u063a\u0649",
    "\u0643\u064a\u0641", "\u0644\u064a\u0634", "\u0639\u0646\u062f\u0643\u0645",
)

# A short thank-you with no question is settled: a reply would only add noise.
_THANKS = (
    "thanks", "thank you", "thx", "much appreciated",
    "\u0634\u0643\u0631\u0627", "\u0634\u0643\u0631\u0627\u064b",
    "\u0645\u0634\u0643\u0648\u0631", "\u064a\u0639\u0637\u064a\u0643 \u0627\u0644\u0639\u0627\u0641\u064a\u0629",
)

# Bounds the free stage: longer text is judged by the model, not by a regex.
_PREFILTER_MAX_CHARS = 80


def prefilter(text: str, *, author_is_self: bool = False) -> tuple[str, str] | None:
    """(action, reason) when the outcome is certain without a model, else None.

    Free and deliberately narrow - it only ever concludes "nothing to do":
    - the account's own comment (no self-replies);
    - a comment with no letters at all (pure emoji) - nothing to answer;
    - a short thank-you with no question signal.
    Anything with a question signal, a link-ish ask or a complaint word goes
    to the model. It never hides and never replies: those need judgement.
    """
    stripped = (text or "").strip()
    if author_is_self:
        return ("none", "prefilter: the account's own comment")
    if not any(ch.isalpha() for ch in stripped):
        return ("none", "prefilter: no text (emoji only)")
    lowered = stripped.lower()
    if any(signal in lowered for signal in _NEEDS_ATTENTION):
        return None
    if len(stripped) <= _PREFILTER_MAX_CHARS and any(word in lowered for word in _THANKS):
        return ("none", "prefilter: a thank-you with no question")
    return None


async def _fast_needs_answer(db, channel, text: str) -> bool | None:
    """A five-token yes/no from the cheapest model; None when unavailable.

    Only ever saves money: a NO settles the comment, anything else (YES,
    doubt, a missing model, an error) falls through to the full decision.
    """
    from ....modules.llm.gateway import (
        LLMMessage,
        complete,
        resolve_fast_model,
    )

    try:
        model_id = await resolve_fast_model(db)
        if not model_id:
            return None
        resp = await complete(
            model=model_id,
            messages=[LLMMessage(role="user", content=(
                "Does this customer comment need a public reply from the "
                f"business?\nComment: {text[:500]}\n"
                "Answer with exactly one word: YES or NO."
            ))],
            system_prompt="You classify social comments. Answer YES or NO only.",
            temperature=0,
            max_tokens=5,
            tenant_id=channel.user_id,
            purpose="instagram.comment_prefilter",
        )
        verdict = (resp.content or "").strip().upper()
        if verdict.startswith("NO"):
            return False
        return True
    except Exception as e:  # noqa: BLE001 - the full decision still runs
        logger.warning("Fast comment pre-filter unavailable: %s", e)
        return None


def _post_and_thread_block(
    media_context: dict | None, thread_context: str | None
) -> str:
    """The context lines above the comment: what it is on, what it answers.

    Bounded on purpose - a long caption must not crowd out the comment or
    the facts.
    """
    lines: list[str] = []
    if media_context:
        caption = str(media_context.get("caption") or "").strip()
        kind = str(media_context.get("media_type") or "").strip().lower()
        if caption or kind:
            head = f"The comment is on your post ({kind or 'media'})"
            lines.append(
                f"{head}: \"{caption[:600]}\"" if caption else f"{head}."
            )
    if thread_context:
        lines.append(
            f"It replies to this earlier comment: \"{thread_context[:400]}\""
        )
    return ("\n".join(lines) + "\n" if lines else "")


async def get_settings(
    db, channel_id: str, model=InstagramAutomationSettings
):
    return (
        await db.execute(select(model).where(model.channel_id == channel_id))
    ).scalar_one_or_none()


def settings_out(row: InstagramAutomationSettings | None, channel_id: str) -> dict:
    return {
        "channel_id": channel_id,
        "enabled": bool(getattr(row, "enabled", False)),
        "auto_reply": bool(getattr(row, "auto_reply", True)),
        "auto_hide": bool(getattr(row, "auto_hide", True)),
        "dry_run": bool(getattr(row, "dry_run", False)),
        "min_confidence": float(getattr(row, "min_confidence", 0.75) or 0.75),
        "daily_action_cap": int(getattr(row, "daily_action_cap", 20) or 0),
        "use_post_context": bool(getattr(row, "use_post_context", True)),
        "use_thread_context": bool(getattr(row, "use_thread_context", True)),
        "use_prefilter": bool(getattr(row, "use_prefilter", True)),
    }


async def get_or_create_settings(db, channel_id: str, model=InstagramAutomationSettings):
    row = await get_settings(db, channel_id, model)
    if row is None:
        row = model(channel_id=channel_id)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


def _day_start() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


async def automate(
    db, channel, comment, *,
    settings_model=InstagramAutomationSettings,
    platform: str = "instagram",
) -> None:
    """Decide and (unless dry-run) reply/hide for one comment, at most once.

    Shared by Instagram and Facebook: the platform only changes the settings
    table and the Graph adapter, the rules, claim, cap and storage are one.
    """
    settings = await get_settings(db, channel.id, settings_model)
    if settings is None or not settings.enabled:
        return
    when = comment.platform_timestamp or comment.created_at
    if when is not None:
        aware = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        if aware < datetime.now(timezone.utc) - AUTOMATION_WINDOW:
            return

    claimed = await db.execute(
        update(ChannelComment)
        .where(ChannelComment.id == comment.id, ChannelComment.action_status.is_(None))
        .values(action_status="running")
    )
    await db.commit()
    if (claimed.rowcount or 0) == 0:
        return

    try:
        done_today = (
            await db.execute(
                select(func.count())
                .select_from(ChannelComment)
                .where(
                    ChannelComment.channel_id == channel.id,
                    ChannelComment.action_status == "done",
                    ChannelComment.updated_at >= _day_start(),
                )
            )
        ).scalar_one()
        if int(done_today or 0) >= int(settings.daily_action_cap):
            comment.action_status = "skipped"
            comment.action_error = "daily automation cap reached"
            await db.commit()
            return

        # Free stage first: emoji-only, the account's own comment and a bare
        # thank-you need no model at all. Anything uncertain goes to decide().
        pre = None
        if getattr(settings, "use_prefilter", True):
            try:
                from ..service import decrypt_message_content

                plain = decrypt_message_content(comment.content) or ""
            except Exception:  # noqa: BLE001 - the raw text is still triageable
                plain = comment.content or ""
            pre = prefilter(
                plain,
                author_is_self=bool(
                    comment.author_id
                    and comment.author_id == channel.platform_user_id
                ),
            )
            if pre is None:
                # Ambiguous middle: the cheapest model answers one yes/no
                # question before the full prompt is paid for.
                if await _fast_needs_answer(db, channel, plain) is False:
                    pre = ("none", "fast-model: no public reply needed")

        # Resolve the credential once, before any read: the post-context
        # lookup needs it and the executor needs it below. Meta channels hold
        # no token of their own - comments are answered with the parent Page
        # token stored on the asset (same rule as publishing). A missing or
        # unreadable token is not fatal here: the context read is skipped and
        # an action that needs Meta fails loudly at execution time.
        from .service import channel_page_token, get_adapter

        try:
            token = decrypt_token(channel.access_token) if channel.access_token else ""
        except Exception as e:  # noqa: BLE001 - surfaces as "no token" on action
            logger.warning("Comment automation token decrypt failed channel=%s: %s", channel.id, e)
            token = ""
        if not token and channel.platform in ("instagram", "facebook"):
            try:
                token = await channel_page_token(db, channel)
            except Exception as e:  # noqa: BLE001 - same rule
                logger.warning("Comment automation Page token lookup failed channel=%s: %s", channel.id, e)
                token = ""

        # Context the commenter had: the post being commented on and the
        # comment being answered. Both are optional and switched in settings;
        # a failed read degrades to "no context", never to a failed triage.
        media_context = None
        thread_context = None
        if (
            pre is None
            and token
            and getattr(settings, "use_post_context", True)
            and comment.media_id
        ):
            try:
                if platform in ("instagram", "facebook"):
                    adapter_ctx = get_adapter(platform)
                    media_context = await adapter_ctx.get_media_context(
                        comment.media_id, token
                    )
            except Exception as e:  # noqa: BLE001 - context is a bonus
                logger.warning("Comment post context unavailable: %s", e)
        if getattr(settings, "use_thread_context", True) and comment.parent_platform_comment_id:
            try:
                parent = (
                    await db.execute(
                        select(ChannelComment.content).where(
                            ChannelComment.platform_comment_id
                            == comment.parent_platform_comment_id
                        )
                    )
                ).scalar_one_or_none()
                if parent:
                    from ..service import decrypt_message_content

                    thread_context = decrypt_message_content(parent) or None
            except Exception as e:  # noqa: BLE001 - context is a bonus
                logger.warning("Comment thread context unavailable: %s", e)

        decision = (
            CommentDecision(pre[0], None, 1.0, pre[1])
            if pre is not None
            else await decide(
                db, channel, comment, settings, platform=platform,
                media_context=media_context, thread_context=thread_context,
            )
        )
        comment.decision = decision.action
        comment.decision_reason = decision.reason
        comment.decision_confidence = decision.confidence
        # Stored once: the comments dashboard aggregates it without re-calling
        # the model.
        comment.sentiment = decision.sentiment or None
        await db.commit()

        # Complaints and low-confidence comments become tickets for the branch
        # (idempotent by comment id), even in dry-run: internal triage.
        if decision.intent == "complaint" or decision.action == "escalate":
            from ...tickets.service import open_ticket
            from ..service import decrypt_message_content

            await open_ticket(
                db,
                channel.user_id,
                source="comment",
                source_ref=comment.platform_comment_id or comment.id,
                subject=f"{platform} comment from @{comment.author_name or comment.author_id or 'someone'}",
                # The stored comment is ciphertext; open_ticket encrypts its
                # own body, so hand it the plaintext or the ticket shows a
                # Fernet token instead of the customer's words.
                body=decrypt_message_content(comment.content) or "",
                severity="high" if decision.action == "escalate" else "medium",
                channel_id=channel.id,
            )
            await db.commit()

        if settings.dry_run:
            comment.action_status = "dry_run"
            await db.commit()
            return
        if decision.action in ("none", "escalate"):
            comment.action_status = "skipped"
            await db.commit()
            return

        if not token:
            raise RuntimeError(f"{platform} account has no access token stored")
        adapter = get_adapter(platform)

        outbound_row = None
        if decision.action == "hide":
            await adapter.set_comment_hidden(comment.platform_comment_id, token, True)
            comment.hidden = True
        elif decision.action == "reply":
            provider_id = await adapter.reply_to_comment(
                comment.platform_comment_id, token, decision.reply_text
            )
            outbound_row = ChannelComment(
                id=str(uuid.uuid4()),
                channel_id=channel.id,
                platform_comment_id=(provider_id or "")[:200] or None,
                parent_platform_comment_id=comment.platform_comment_id,
                media_id=comment.media_id,
                direction="outbound",
                # Same at-rest rule as inbound comments.
                content=encrypt_message_content(decision.reply_text),
                status="sent",
            )
            db.add(outbound_row)

        comment.action_status = "done"
        comment.action_error = None
        await db.commit()

        # An open Comments tab already refreshed on the inbound "comment"
        # event, which fires before the model/Graph round-trip. Publish the
        # outcome so an auto-reply or hide shows up without a manual reload.
        try:
            from ...channels.realtime import publish_inbox_event

            if decision.action == "hide":
                await publish_inbox_event(channel.user_id, {
                    "type": "comment_updated",
                    "id": comment.id,
                    "channel_id": channel.id,
                    "platform": platform,
                    "hidden": True,
                })
            elif decision.action == "reply" and outbound_row is not None:
                await publish_inbox_event(channel.user_id, {
                    "type": "comment",
                    "id": outbound_row.id,
                    "channel_id": channel.id,
                    "platform": platform,
                    "comment_id": outbound_row.platform_comment_id,
                    "parent_comment_id": comment.platform_comment_id,
                    "media_id": outbound_row.media_id,
                    "direction": "outbound",
                    "content": decision.reply_text,
                    "status": "sent",
                    "created_at": outbound_row.created_at,
                })
        except Exception as e:  # noqa: BLE001 - realtime is best-effort
            logger.warning("%s comment realtime publish failed: %s", platform, e)
    except Exception as e:  # noqa: BLE001 - recorded on the row, worker survives
        logger.warning("%s comment automation failed comment=%s: %s", platform, comment.id, e)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - session already unusable
            pass
        try:
            comment.action_status = "failed"
            comment.action_error = str(e)[:500]
            await db.commit()
        except Exception:  # noqa: BLE001 - nothing left to record on
            pass

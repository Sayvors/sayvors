"""Autopilot policy for public X mentions: classify, then decide the action.

Two stages, deliberately separate:

1. ``decide`` asks the tenant's LLM to classify one mention and draft a reply,
   grounded in the same identity + business facts the DM assistant uses. It
   never acts.
2. ``gate`` is a pure rule layer over that answer. The model proposes; the
   rules veto. This is where brand-safety lives: never like a complaint, never
   reply to spam/abuse, never act below the confidence threshold.

Only actions X actually offers are produced: like, reply, bookmark (private),
or none. Quote-posting and reposting are never automated - they would put the
mention's words in the brand's mouth.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Only mentions from this recent are automated: backfill can return 30 days of
# history, and nobody wants an AI reply to last week's post.
AUTOMATION_WINDOW_HOURS = 24

# X's reply limit for a normal account.
REPLY_MAX_CHARS = 280

ACTIONS = ("like", "reply", "like_reply", "bookmark", "none", "escalate")

_SYSTEM = (
    "You triage public X mentions for a small business and decide what the "
    "brand account should do. Reply with STRICT JSON only, no other text: "
    '{"intent": "praise|question|complaint|spam|abuse|neutral", '
    '"sentiment": "positive|neutral|negative", '
    '"should_reply": true|false, '
    '"reply": "<public reply, max 280 chars, same language as the mention, '
    'empty when not replying>", '
    '"should_like": true|false, "should_bookmark": true|false, '
    '"confidence": <0..1>, "reason": "<max 200 chars>"}. '
    "Rules: answer questions only from the business facts; never invent "
    "services, prices, hours or offers. Complaints: acknowledge, stay calm, "
    "never argue, never promise refunds; invite to DM when details are "
    "needed. Praise: a short genuine thank-you, no marketing. Spam or abuse: "
    "no reply, no like. Never like a negative mention. Replies are public: "
    "no personal data, no em dashes, no hashtags unless asked. The reply "
    "MUST be in the same language as the mention text, never the business "
    "facts or any earlier context. confidence is how sure you are of the "
    "intent AND the reply."
)


@dataclass(frozen=True)
class MentionDecision:
    action: str
    reply_text: str | None
    confidence: float
    reason: str
    intent: str = "neutral"
    sentiment: str = "neutral"


def _clamp(value, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def gate(
    raw: dict,
    *,
    min_confidence: float = 0.75,
    auto_like: bool = True,
    auto_reply: bool = True,
) -> MentionDecision:
    """Pure rule layer: the model proposes, these rules dispose.

    - spam/abuse never gets a public reaction;
    - a negative mention is never liked (it reads as tone-deaf);
    - below ``min_confidence`` nothing is sent and the mention goes to the
      human queue (``escalate``);
    - the tenant's switches can remove like/reply but never add an action the
      model did not propose.
    """
    intent = str(raw.get("intent") or "neutral").lower().strip()
    sentiment = str(raw.get("sentiment") or "neutral").lower().strip()
    if sentiment not in ("positive", "neutral", "negative"):
        sentiment = "neutral"
    confidence = _clamp(raw.get("confidence"), 0.0, 1.0, 0.0)
    reason = str(raw.get("reason") or "")[:500]
    reply = str(raw.get("reply") or "").strip()[:REPLY_MAX_CHARS]
    should_reply = bool(raw.get("should_reply")) and bool(reply)
    should_like = bool(raw.get("should_like"))
    should_bookmark = bool(raw.get("should_bookmark"))

    if intent in ("spam", "abuse"):
        return MentionDecision("none", None, confidence, reason or "spam", intent, sentiment)
    if sentiment == "negative":
        should_like = False
    if confidence < min_confidence:
        return MentionDecision(
            "escalate", None, confidence,
            reason or "low confidence; needs a human", intent, sentiment,
        )
    if not auto_reply:
        should_reply = False
    if not auto_like:
        should_like = False

    if should_reply and should_like:
        action = "like_reply"
    elif should_reply:
        action = "reply"
    elif should_like:
        action = "like"
    elif should_bookmark:
        action = "bookmark"
    else:
        action = "none"
    return MentionDecision(
        action=action,
        reply_text=reply if should_reply else None,
        confidence=confidence,
        reason=reason,
        intent=intent,
        sentiment=sentiment,
    )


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


async def decide(db, channel, mention, settings=None) -> MentionDecision:
    """Classify one mention and propose an action (never executes it).

    ``settings`` (XAutomationSettings or None) supplies the tenant's
    confidence threshold and like/reply switches; without a row the safe
    defaults apply.
    """
    from ....core.language import (
        detect_language,
        language_label,
        reply_language_matches,
    )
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
    except Exception as e:  # noqa: BLE001 - a mention can still be triaged
        logger.warning("Business identity unavailable for mention policy: %s", e)
    try:
        res = await retrieve_evidence(
            [EvidenceNeed(kind="business_profile", query=mention.text or "mention")],
            tenant_id=channel.user_id, db=db,
        )
        rendered = (res.get("business_profile").rendered
                    if res.get("business_profile") else "")
        if rendered:
            context_parts.append(
                "Facts from the business Databank (use these for specifics):\n"
                + rendered
            )
    except Exception as e:  # noqa: BLE001 - facts are optional here
        logger.warning("Databank facts unavailable for mention policy: %s", e)

    mention_text = mention.text or ""
    verdict = detect_language(mention_text)
    language = language_label(verdict.code)
    author = mention.author_username or mention.author_name or mention.author_id
    user_msg = (
        ("\n".join(context_parts) + "\n" if context_parts else "")
        + "Write ONLY what the facts above support.\n"
        + f"Mention language: {language} ({verdict.code}).\n"
        + f"Write the public reply in {language} only; the business facts "
        f"may be in another language, never switch to them.\n"
        f"Mention kind: {mention.kind}\n"
        f"Author: @{author}\n"
        f"Mention text:\n{mention_text[:2000]}"
    )

    async def _ask_model(user_content: str, system: str):
        return await complete(
            model=model_id,
            messages=[LLMMessage(role="user", content=user_content)],
            system_prompt=system,
            temperature=0.3,
            max_tokens=1200,
            tenant_id=channel.user_id,
            purpose="x.mention_autopilot",
        )

    resp = await _ask_model(user_msg, _SYSTEM)
    raw = _parse_json(resp.content or "")
    proposed_reply = str(raw.get("reply") or "").strip()
    if raw.get("should_reply") and not reply_language_matches(verdict, proposed_reply):
        logger.warning(
            "X mention reply language mismatch channel=%s expected=%s; retrying once",
            channel.id, verdict.code,
        )
        resp = await _ask_model(
            user_msg
            + f"\nYour previous reply was in the wrong language. Rewrite the "
            f"entire JSON object with the reply field in {language} only "
            f"({verdict.code}).",
            _SYSTEM + f" The reply MUST be written in {language} only.",
        )
        raw = _parse_json(resp.content or "")
        proposed_reply = str(raw.get("reply") or "").strip()
        if raw.get("should_reply") and not reply_language_matches(
            verdict, proposed_reply
        ):
            logger.warning(
                "X mention reply language still mismatched channel=%s expected=%s; escalating",
                channel.id, verdict.code,
            )
            return MentionDecision(
                "escalate",
                None,
                0.0,
                f"reply language mismatch (expected {language})",
                intent=str(raw.get("intent") or "neutral").lower().strip(),
                sentiment=str(raw.get("sentiment") or "neutral").lower().strip(),
            )
    return gate(
        raw,
        min_confidence=float(getattr(settings, "min_confidence", 0.75) or 0.75),
        auto_like=bool(getattr(settings, "auto_like", True)),
        auto_reply=bool(getattr(settings, "auto_reply", True)),
    )

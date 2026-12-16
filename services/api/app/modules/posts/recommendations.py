"""The post recommendation engine.

Ideas are grounded in THIS tenant's own signals, gathered server-side:
- review themes (topics + sentiment) from the last 90 days,
- the services the business declares,
- its connected locations,
- when its audience actually messages (peak hours),
- follower movement over 30 days.

The model proposes; validation and dedupe dispose: an idea without a title
and description is dropped, and a repeated title is never stored twice. Every
idea keeps the signals it was generated from, so the tenant can see WHY it
was suggested - and so nobody mistakes it for a fact.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from ..analytics.models import ChannelDailyMetric, ReviewInsight
from ..channels.models import BusinessService, Channel, ChannelMessage
from .models import PostRecommendation

logger = logging.getLogger(__name__)

IDEAS_PER_RUN = 3
LOOKBACK_DAYS = 90
MAX_IDEA_DESCRIPTION = 4000
MAX_TAGS = 5


def _parse_json_array(content: str) -> list[dict]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise ValueError("model returned no JSON array")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, list):
        raise ValueError("model returned a non-array")
    return [item for item in data if isinstance(item, dict)]


def _clean_list(raw, limit: int = MAX_TAGS) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        value = str(item or "").strip().lstrip("#")[:40]
        if value and value.lower() not in {v.lower() for v in out}:
            out.append(value)
        if len(out) >= limit:
            break
    return out


def _clamp(value, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


async def gather_signals(db, tenant_id: str) -> dict:
    """Everything the generator may cite. Each source is best effort."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=LOOKBACK_DAYS)
    signals: dict = {
        "themes": [],
        "services": [],
        "locations": [],
        "peak_hours": [],
        "follower_growth_30d": None,
    }

    try:
        rows = (
            await db.execute(
                select(ReviewInsight.topics, ReviewInsight.sentiment)
                .where(
                    ReviewInsight.user_id == tenant_id,
                    ReviewInsight.created_at >= since,
                )
                .limit(500)
            )
        ).all()
        tally: Counter[tuple[str, str]] = Counter()
        for topics, sentiment in rows:
            for item in topics or []:
                name = str((item or {}).get("name") or "").strip().lower()[:40]
                if not name:
                    continue
                sent = str((item or {}).get("sentiment") or sentiment or "neutral")
                tally[(name, sent)] += 1
        signals["themes"] = [
            {"topic": name, "sentiment": sent, "count": count}
            for (name, sent), count in tally.most_common(6)
        ]
    except Exception as e:  # noqa: BLE001 - a missing source narrows the ideas
        logger.warning("Recommendation signal (themes) failed tenant=%s: %s", tenant_id, e)

    try:
        names = (
            await db.execute(
                select(BusinessService.name)
                .join(Channel, Channel.id == BusinessService.channel_id)
                .where(Channel.user_id == tenant_id)
                .distinct()
                .limit(10)
            )
        ).scalars().all()
        signals["services"] = [str(n)[:80] for n in names if n]
    except Exception as e:  # noqa: BLE001
        logger.warning("Recommendation signal (services) failed tenant=%s: %s", tenant_id, e)

    try:
        rows = (
            await db.execute(
                select(Channel.display_name)
                .where(
                    Channel.user_id == tenant_id,
                    Channel.platform == "google_reviews",
                    Channel.status == "active",
                )
                .limit(10)
            )
        ).scalars().all()
        signals["locations"] = [str(n)[:80] for n in rows if n]
    except Exception as e:  # noqa: BLE001
        logger.warning("Recommendation signal (locations) failed tenant=%s: %s", tenant_id, e)

    # Peak hours: when this audience actually writes (inbound, 60 days).
    try:
        hour_col = func.extract("hour", ChannelMessage.created_at)
        rows = (
            await db.execute(
                select(hour_col, func.count())
                .select_from(ChannelMessage)
                .join(Channel, Channel.id == ChannelMessage.channel_id)
                .where(
                    Channel.user_id == tenant_id,
                    ChannelMessage.direction == "inbound",
                    ChannelMessage.created_at >= now - timedelta(days=60),
                )
                .group_by(hour_col)
            )
        ).all()
        ranked = sorted(
            ((int(h or 0), int(n or 0)) for h, n in rows), key=lambda pair: -pair[1]
        )[:3]
        signals["peak_hours"] = [f"{hour:02d}:00" for hour, _count in ranked]
    except Exception as e:  # noqa: BLE001
        logger.warning("Recommendation signal (hours) failed tenant=%s: %s", tenant_id, e)

    try:
        values = (
            await db.execute(
                select(ChannelDailyMetric.followers_count)
                .where(
                    ChannelDailyMetric.user_id == tenant_id,
                    ChannelDailyMetric.date >= (now - timedelta(days=30)).date(),
                    ChannelDailyMetric.followers_count.isnot(None),
                )
                .order_by(ChannelDailyMetric.date)
            )
        ).scalars().all()
        if len(values) >= 2:
            signals["follower_growth_30d"] = int(values[-1]) - int(values[0])
    except Exception as e:  # noqa: BLE001
        logger.warning("Recommendation signal (growth) failed tenant=%s: %s", tenant_id, e)

    return signals


async def _tenant_language(db, tenant_id: str) -> str:
    """The language the tenant works in: Arabic when their setting is ar."""
    from ..users.models import User

    row = await db.get(User, tenant_id)
    code = str(getattr(row, "language", "") or "en").lower()
    return "Arabic" if code.startswith("ar") else "English"


async def generate(
    db, tenant_id: str, *, count: int = IDEAS_PER_RUN
) -> list[PostRecommendation]:
    """Draft, validate and store up to ``count`` new ideas (deduped)."""
    from ..llm.gateway import LLMMessage, complete, resolve_tenant_model

    count = max(1, min(int(count), 5))
    signals = await gather_signals(db, tenant_id)
    # The output language is a decision, not a model mood: it follows the
    # tenant's own setting and is recorded with the idea.
    language = await _tenant_language(db, tenant_id)
    signals["language"] = language
    model_id = await resolve_tenant_model(db)

    system = (
        "You plan social-media posts for a small business. Reply with STRICT "
        "JSON only, no other text: "
        '[{"title": "<60 chars>", "description": "<90-500 chars, ready to post>", '
        '"hashtags": ["up to 5 without #"], "keywords": ["up to 5 search terms"], '
        '"rationale": "<max 200 chars, name the signal you used>", '
        '"best_time": "<e.g. 18:00-20:00 local>", "score": <0..1>}]. '
        f"Give exactly {count} DIFFERENT ideas. Write ONLY what the signals "
        "support - never invent products, prices, offers, hours or events. "
        f"Write every idea in {language}. "
        "Tone: warm, confident and human, like the owner talking to a regular "
        "customer - short sentences, no hype words, no em dashes, at most one "
        "emoji. "
        + (
            "The Arabic must read as natural native Arabic (Gulf-friendly "
            "Modern Standard Arabic), never machine-translation style. "
            if language == "Arabic"
            else ""
        )
    )
    user_msg = (
        "Business signals (JSON):\n"
        + json.dumps(signals, ensure_ascii=False)[:3000]
        + f"\n\nWrite {count} post ideas."
    )
    resp = await complete(
        model=model_id,
        messages=[LLMMessage(role="user", content=user_msg)],
        system_prompt=system,
        temperature=0.8,
        max_tokens=1600,
        tenant_id=tenant_id,
        purpose="posts.recommendations",
    )
    ideas = _parse_json_array(resp.content or "")

    created: list[PostRecommendation] = []
    for idea in ideas:
        if len(created) >= count:
            break
        title = str(idea.get("title") or "").strip()[:200]
        description = str(idea.get("description") or "").strip()[:MAX_IDEA_DESCRIPTION]
        if not title or not description:
            continue
        dedupe_key = hashlib.sha1(title.lower().encode()).hexdigest()
        seen = (
            await db.execute(
                select(PostRecommendation.id).where(
                    PostRecommendation.tenant_id == tenant_id,
                    PostRecommendation.dedupe_key == dedupe_key,
                )
            )
        ).scalar_one_or_none()
        if seen is not None:
            continue
        row = PostRecommendation(
            tenant_id=tenant_id,
            dedupe_key=dedupe_key,
            title=title,
            description=description,
            hashtags=_clean_list(idea.get("hashtags")),
            keywords=_clean_list(idea.get("keywords")),
            rationale=str(idea.get("rationale") or "")[:600] or None,
            best_time=str(idea.get("best_time") or "")[:60] or None,
            score=_clamp(idea.get("score"), 0.0, 1.0, 0.5),
            signals=signals,
        )
        db.add(row)
        await db.flush()
        created.append(row)
    await db.commit()
    for row in created:
        await db.refresh(row)
    return created


async def list_recent(
    db, tenant_id: str, *, status: str = "new", limit: int = 20
) -> list[PostRecommendation]:
    where = [PostRecommendation.tenant_id == tenant_id]
    if status in ("new", "published", "dismissed"):
        where.append(PostRecommendation.status == status)
    return list(
        (
            await db.execute(
                select(PostRecommendation)
                .where(*where)
                .order_by(PostRecommendation.created_at.desc())
                .limit(max(1, min(limit, 50)))
            )
        ).scalars().all()
    )


async def owned(db, tenant_id: str, recommendation_id: str) -> PostRecommendation | None:
    return (
        await db.execute(
            select(PostRecommendation).where(
                PostRecommendation.id == recommendation_id,
                PostRecommendation.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()


async def set_status(db, row: PostRecommendation, status: str) -> PostRecommendation:
    now = datetime.now(timezone.utc)
    row.status = status
    if status == "published":
        row.published_at = now
    elif status == "dismissed":
        row.dismissed_at = now
    await db.commit()
    await db.refresh(row)
    return row

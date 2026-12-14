"""Comment insights: the sentiment split, top words and top questions.

Computed on read from the stored comments of one channel over a window -
small data, no worker, no new aggregate table. Words are extracted locally
(no model call): lowercase, strip punctuation and Arabic diacritics/tatweel,
drop stopwords and very short tokens. Questions are comments that carry a
question signal, grouped by a normalized form so "where is my order??" and
"Where is my order?" count once.

Everything is tenant scoped by the caller's channel; nothing here reads a
foreign channel.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..service import decrypt_message_content
from ..models import ChannelComment

# Kept local and small on purpose: the point is "which words are used most",
# not a linguistics pipeline. English and Arabic function words plus the
# chatty filler that dominates social comments.
_STOPWORDS = frozenset(
    """
    a an the and or but if then than that this these those is are was were be been being
    to of in on at for from with by as it its i you your we our they their he she his her
    my me us them do does did doing done have has had having can could would should will
    just so very really too also not no yes ok okay hi hello hey please thanks thank
    good great nice awesome amazing love loved best cool wow omg lol
    في من على الى إلى عن مع هذا هذه ذلك تلك هو هي هم ان أن إن كان كانت يكون التي الذي
    لا نعم او أو و لكن كل بعض ما ماذا كيف وين أين اين متى لماذا ليش هل عندكم عندك بك كم
    يا حبيبي يا صديقي شكرا شكراً جزيلا جدا أيضاً ايضا فقط الان الآن
    """.split()
)

_QUESTION_RE = re.compile(r"[?\u061f]|\b(how|what|where|when|which|why|can|could|do|does|is|are)\b|\b(هل|كم|وين|أين|اين|متى|ليش|كيف|بكم)\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z\u0600-\u06FF]{3,}")


def _normalize_word(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw).lower()
    # Arabic diacritics (harakat) and tatweel carry no meaning for counting.
    text = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", text)
    # Normalize the Arabic alef/ya/ta-marbuta variants so one word counts once.
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    return text


def _is_question(text: str) -> bool:
    return bool(_QUESTION_RE.search(text or ""))


def _normalize_question(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    cleaned = re.sub(r"[?\u061f!.,]+", "", cleaned)
    return cleaned[:120]


def summarize_comments(rows: list, *, days: int) -> dict:
    """The dashboard summary for one channel's stored comments."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    sentiment = Counter({"positive": 0, "neutral": 0, "negative": 0, "unknown": 0})
    words: Counter[str] = Counter()
    questions: Counter[str] = Counter()
    needs_reply = 0
    inbound = 0
    for row in rows:
        when = row.platform_timestamp or row.created_at
        if when is not None:
            aware = when if getattr(when, "tzinfo", None) else when.replace(tzinfo=timezone.utc)
            if aware < cutoff:
                continue
        if row.direction != "inbound" or row.deleted_at is not None:
            continue
        inbound += 1
        label = row.sentiment if row.sentiment in ("positive", "neutral", "negative") else "unknown"
        sentiment[label] += 1
        if row.action_status is None or row.decision in (None, "escalate"):
            needs_reply += 1
        text = decrypt_message_content(row.content) or ""
        for token in _WORD_RE.findall(text):
            word = _normalize_word(token)
            if len(word) < 3 or word in _STOPWORDS:
                continue
            words[word] += 1
        if _is_question(text):
            questions[_normalize_question(text)] += 1

    judged = sentiment["positive"] + sentiment["neutral"] + sentiment["negative"]
    return {
        "days": days,
        "total": inbound,
        "needs_reply": needs_reply,
        "sentiment": {
            "positive": sentiment["positive"],
            "neutral": sentiment["neutral"],
            "negative": sentiment["negative"],
            "unknown": sentiment["unknown"],
            # Share of the comments the model actually judged.
            "positive_pct": round(sentiment["positive"] * 100 / judged) if judged else None,
            "negative_pct": round(sentiment["negative"] * 100 / judged) if judged else None,
        },
        "top_words": [
            {"word": word, "count": count} for word, count in words.most_common(10)
        ],
        "top_questions": [
            {"text": text, "count": count} for text, count in questions.most_common(5)
        ],
    }


async def summarize_channel(db, channel_id: str, *, days: int = 30, limit: int = 500) -> dict:
    """Load one channel's recent comments (bounded) and summarize them."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        await db.execute(
            select(ChannelComment)
            .where(
                ChannelComment.channel_id == channel_id,
                ChannelComment.created_at >= cutoff,
            )
            .order_by(ChannelComment.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return summarize_comments(list(rows), days=days)

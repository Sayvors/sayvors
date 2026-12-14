"""Comment insights: sentiment split, top words, top questions - tenant scoped."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.modules.channels.meta.comment_insights import (
    _normalize_word,
    _is_question,
    summarize_comments,
)

pytestmark = pytest.mark.asyncio


def _row(text, *, sentiment=None, direction="inbound", action_status="done",
         decision="none", when=None, deleted_at=None):
    # content is stored encrypted in production; summarize_comments reads it
    # through decrypt_message_content, which passes plaintext through.
    return SimpleNamespace(
        content=text,
        sentiment=sentiment,
        direction=direction,
        action_status=action_status,
        decision=decision,
        deleted_at=deleted_at,
        platform_timestamp=when or datetime.now(timezone.utc),
        created_at=when or datetime.now(timezone.utc),
    )


def test_the_summary_counts_sentiment_and_pending_work():
    rows = [
        _row("The burger was amazing", sentiment="positive"),
        _row("Where is my order?", sentiment="neutral", action_status=None, decision=None),
        _row("cold food, never again", sentiment="negative", decision="escalate"),
        _row("We replied to this", direction="outbound", sentiment=None),
        _row("❤️", sentiment=None),
    ]

    out = summarize_comments(rows, days=30)

    assert out["total"] == 4  # inbound, not deleted; outbound excluded
    assert out["sentiment"]["positive"] == 1
    assert out["sentiment"]["negative"] == 1
    assert out["sentiment"]["neutral"] == 1
    assert out["sentiment"]["unknown"] == 1
    assert out["sentiment"]["positive_pct"] == 33
    assert out["needs_reply"] == 2  # the undecided one + the one awaiting escalation


def test_top_words_drop_stopwords_and_normalize_arabic():
    rows = [
        _row("The burger is so good burger please"),
        _row("البرجر لذيذ جداً البرجر"),
    ]

    out = summarize_comments(rows, days=30)

    words = {w["word"]: w["count"] for w in out["top_words"]}
    assert words.get("burger") == 2
    assert "the" not in words and "please" not in words
    # أ/إ/آ -> ا and ة -> ه, so both Arabic spellings collapse into one word.
    assert words.get("البرجر") == 2
    assert words.get("لذيذ") == 1
    assert "جداً" not in words  # a stopword


def test_questions_are_grouped_by_their_normalized_text():
    rows = [
        _row("Where is my order??"),
        _row("where is my order"),
        _row("هل عندكم توصيل؟"),
        _row("great coffee"),
    ]

    out = summarize_comments(rows, days=30)

    questions = {q["text"]: q["count"] for q in out["top_questions"]}
    assert questions["where is my order"] == 2
    assert any("توصيل" in text for text in questions)
    assert len(out["top_questions"]) == 2


def test_old_and_deleted_comments_are_out_of_the_window():
    old = datetime.now(timezone.utc) - __import__("datetime").timedelta(days=40)
    rows = [
        _row("ancient comment", when=old),
        _row("deleted", deleted_at=datetime.now(timezone.utc)),
    ]

    out = summarize_comments(rows, days=30)

    assert out["total"] == 0


def test_helper_shapes():
    assert _is_question("where is it?") is True
    assert _is_question("هل عندكم؟") is True
    assert _is_question("nice photo") is False
    assert _normalize_word("أحمد") == _normalize_word("احمد")


async def test_the_summary_endpoint_is_tenant_scoped(client, db, user_id, other_user_id):
    from app.modules.channels.models import Channel, ChannelComment

    db.add(Channel(
        id="ig-ins", user_id=user_id, platform="instagram",
        platform_user_id="178", listing_key="ig-ins", status="active",
    ))
    db.add(Channel(
        id="ig-ins-other", user_id=other_user_id, platform="instagram",
        platform_user_id="179", listing_key="ig-ins-other", status="active",
    ))
    db.add(ChannelComment(
        id="ins-c1", channel_id="ig-ins", platform_comment_id="c1",
        direction="inbound", content="love it", author_name="other",
        status="received", sentiment="positive",
    ))
    await db.commit()

    res = client.get("/api/v1/meta/instagram/178/comments/summary?days=30")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 1
    assert body["sentiment"]["positive"] == 1

    # Another tenant's IG account is a 404, never its data.
    assert client.get("/api/v1/meta/instagram/179/comments/summary").status_code == 404

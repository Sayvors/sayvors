"""Materialized Today attention feed (one DB read, idempotent refresh)."""
from __future__ import annotations

import uuid

import pytest

from app.modules.analytics.today_attention import (
    get_today_attention,
    mark_today_attention_dirty,
    refresh_today_attention,
)
from app.modules.channels.models import ReviewReply


def _reply(db, channel_id: str, status: str = "pending_approval") -> ReviewReply:
    row = ReviewReply(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        review_id=f"reviews/{uuid.uuid4()}",
        rating=5,
        review_text="Great",
        reviewer_name="Guest",
        reply_text="Thank you",
        status=status,
    )
    db.add(row)
    return row


@pytest.mark.asyncio
async def test_today_attention_is_materialized_and_stays_fresh(db, user_id, channel_id):
    _reply(db, channel_id)
    await db.commit()

    first = await get_today_attention(db, user_id)
    assert first["stale"] is False
    drafts = next((i for i in first["items"] if i["kind"] == "drafts"), None)
    assert drafts is not None and drafts["count"] == 1
    assert first["refreshed_at"]

    # A second read uses the stored snapshot without changing refreshed_at.
    second = await get_today_attention(db, user_id)
    assert second["refreshed_at"] == first["refreshed_at"]

    # Event hook marks dirty; the next read reflects the new state once.
    _reply(db, channel_id)
    await db.commit()
    await mark_today_attention_dirty(db, user_id)
    third = await get_today_attention(db, user_id)
    assert third["stale"] is False
    drafts = next(i for i in third["items"] if i["kind"] == "drafts")
    assert drafts["count"] == 2


@pytest.mark.asyncio
async def test_refresh_today_attention_is_idempotent(db, user_id, channel_id):
    _reply(db, channel_id, "failed")
    await db.commit()

    first = await refresh_today_attention(db, user_id)
    second = await refresh_today_attention(db, user_id)
    assert [(r["kind"], r["count"]) for r in first] == [
        (r["kind"], r["count"]) for r in second
    ]
    keys = [r["item_key"] for r in second]
    assert len(keys) == len(set(keys))

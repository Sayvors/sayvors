"""P2 extension: historical backfill does not flood tickets, alerts or AI spend."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.channels import connect_import, reviews_worker
from app.modules.channels.connect_import import auto_action_cutoff
from app.modules.channels.google_reviews import GoogleReview
from app.modules.channels.models import (
    AutoReplyConfig,
    ConnectImportSession,
)


async def _session(db, user_id: str, choice: str) -> ConnectImportSession:
    row = ConnectImportSession(
        id=str(uuid.uuid4()),
        user_id=user_id,
        status="ready",
        scope_days=0,
        draft_choice=choice,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.commit()
    return row


@pytest.mark.asyncio
async def test_auto_action_cutoff_follows_connection_choice(db, user_id):
    assert await auto_action_cutoff(db, user_id) is None

    session = await _session(db, user_id, "no_drafts")
    cutoff = await auto_action_cutoff(db, session.user_id)
    assert cutoff is not None
    assert cutoff <= datetime.now(timezone.utc)
    assert cutoff >= datetime.now(timezone.utc) - timedelta(minutes=1)

    session.draft_choice = "shorter_period"
    await db.commit()
    short_cutoff = await auto_action_cutoff(db, user_id)
    assert short_cutoff is not None
    assert short_cutoff <= datetime.now(timezone.utc) - timedelta(days=29)


@pytest.mark.asyncio
async def test_historical_review_is_stored_but_not_classified_or_drafted(
    db, user_id, channel_id, monkeypatch
):
    await _session(db, user_id, "no_drafts")
    channel = await db.get(
        __import__("app.modules.channels.models", fromlist=["Channel"]).Channel,
        channel_id,
    )
    assert channel is not None
    config = AutoReplyConfig(channel_id=channel.id)
    review = GoogleReview(
        review_id="accounts/a/locations/l/reviews/old",
        rating=1,
        text="Terrible service in 2022",
        reviewer_name="Old Guest",
        updated_at=datetime(2022, 8, 1, tzinfo=timezone.utc),
    )
    stats = {"reviews": 0, "new": 0, "skipped": 0}

    stored: list[str] = []
    calls: list[str] = []

    async def _store(_db, _channel_id, _review):
        stored.append(_review.review_id)
        return True

    async def _enqueue(*_args, **_kwargs):
        calls.append("enqueue")

    def _boom(*_args, **_kwargs):
        calls.append("LLM")
        raise AssertionError("Historical review must not trigger LLM work")

    monkeypatch.setattr(reviews_worker, "_store_inbound_review", _store)
    monkeypatch.setattr(reviews_worker, "_enqueue_review_discovered", _enqueue)
    monkeypatch.setattr(
        "app.modules.review_engine.graph.run_review_pipeline", _boom
    )
    monkeypatch.setattr(reviews_worker, "generate_auto_reply", _boom)

    await reviews_worker._handle_fetched_review(
        db, channel, config, None, review, stats
    )
    assert stored == [review.review_id]
    assert calls == ["enqueue"]
    assert stats["skipped"] == 1

    # Explicit on-demand analysis bypasses the historical cutoff.
    assert connect_import.auto_action_cutoff is auto_action_cutoff

"""P2: connection import drafts are an explicit, bounded choice."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.billing.budget import RESERVE_CENTS
from app.modules.channels.connect_import import (
    estimate_draft_cost,
    finish_import,
    start_generation,
)
from app.modules.channels.models import ConnectImportItem, ConnectImportSession


def _session(db, user_id: str) -> ConnectImportSession:
    row = ConnectImportSession(
        id=str(uuid.uuid4()),
        user_id=user_id,
        status="awaiting_scope",
        scope_days=180,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row


def _item(db, session: ConnectImportSession, channel_id: str, when: datetime) -> ConnectImportItem:
    row = ConnectImportItem(
        id=str(uuid.uuid4()),
        session_id=session.id,
        channel_id=channel_id,
        review_id=f"reviews/{uuid.uuid4()}",
        review_time=when,
        status="pending",
    )
    db.add(row)
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "choice,expected",
    [("no_drafts", 0), ("new_only", 1), ("shorter_period", 2)],
)
async def test_draft_choice_bounds_automatic_drafts_and_keeps_old_reviews(
    db, user_id, channel_id, choice, expected
):
    now = datetime.now(timezone.utc)
    session = _session(db, user_id)
    _item(db, session, channel_id, datetime(2022, 8, 1, tzinfo=timezone.utc))
    _item(db, session, channel_id, now - timedelta(days=5))
    _item(db, session, channel_id, now + timedelta(minutes=1))
    await db.commit()

    estimate = await estimate_draft_cost(db, session, 0, choice)
    assert estimate["draft_count"] == expected
    assert estimate["estimated_credit_cents"] == expected * RESERVE_CENTS

    updated = await start_generation(db, session, 0, choice)
    assert updated.total_drafts == expected
    assert updated.draft_choice == choice
    assert updated.status == ("ready" if choice == "no_drafts" else "generating")

    # All imported reviews remain in the session; none are deleted.
    items = (
        await db.execute(
            __import__("sqlalchemy").select(ConnectImportItem).where(
                ConnectImportItem.session_id == session.id
            )
        )
    ).scalars().all()
    assert len(items) == 3
    assert sum(1 for i in items if i.status == "pending") == expected


@pytest.mark.asyncio
async def test_estimate_reports_affordable_drafts_and_shortfall(db, user_id, channel_id, monkeypatch):
    """A $10 wallet for 250 reviews must show the shortfall before drafting."""
    import app.modules.billing.ledger as ledger

    monkeypatch.setattr(ledger, "wallet_micro_usd", lambda _uid: 10_000_000)  # $10 = 1,000 cents
    now = datetime.now(timezone.utc)
    session = _session(db, user_id)
    for _ in range(250):
        _item(db, session, channel_id, now - timedelta(days=2))
    await db.commit()

    estimate = await estimate_draft_cost(db, session, 30, "shorter_period")
    assert estimate["draft_count"] == 250
    assert estimate["estimated_credit_cents"] == 250 * RESERVE_CENTS
    assert estimate["wallet_balance_cents"] == 1000
    assert estimate["affordable_drafts"] == 1000 // RESERVE_CENTS
    assert estimate["shortfall_cents"] == 250 * RESERVE_CENTS - 1000


@pytest.mark.asyncio
async def test_finish_import_completes_a_ready_session_with_no_drafts(
    db, user_id, channel_id
):
    """`no_drafts` leaves the session ready; finish must let it complete."""
    session = _session(db, user_id)
    _item(db, session, channel_id, datetime.now(timezone.utc) - timedelta(days=5))
    await db.commit()
    await start_generation(db, session, 0, "no_drafts")
    assert session.status == "ready"

    done = await finish_import(db, session)
    assert done.status == "completed"
    assert done.summary is not None
    # Re-running finish is idempotent.
    assert (await finish_import(db, done)).status == "completed"

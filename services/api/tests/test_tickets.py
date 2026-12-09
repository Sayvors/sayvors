"""Unified tickets: idempotent opening, tenant/branch scoping, SLA lifecycle."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.tickets import service
from app.modules.tickets.models import Ticket

TENANT = "ticket-tenant-1"


@pytest.mark.asyncio
async def test_open_is_idempotent_per_source_row(db):
    first = await service.open_ticket(
        db, TENANT, source="mention", source_ref="p1", subject="X", body="angry"
    )
    await db.commit()
    assert first is not None
    again = await service.open_ticket(
        db, TENANT, source="mention", source_ref="p1", subject="X", body="angry"
    )
    assert again is None
    rows = (await db.execute(select(Ticket))).scalars().all()
    assert len(rows) == 1
    # Customer text is encrypted at rest and reads back plain through the API.
    assert rows[0].body != "angry"
    assert service.serialize(rows[0])["body"] == "angry"


@pytest.mark.asyncio
async def test_list_is_tenant_and_branch_scoped(db):
    await service.open_ticket(
        db, TENANT, source="review", source_ref="r1", subject="a", body="x", channel_id="ch-a"
    )
    await service.open_ticket(
        db, TENANT, source="comment", source_ref="c1", subject="b", body="y", channel_id="ch-b"
    )
    await service.open_ticket(
        db, "other-tenant", source="review", source_ref="r9", subject="c", body="z", channel_id="ch-a"
    )
    await db.commit()

    rows, total = await service.list_tickets(db, TENANT)
    assert total == 2
    # A branch manager sees only their branch.
    rows, total = await service.list_tickets(db, TENANT, visible_channel_ids={"ch-a"})
    assert total == 1 and rows[0].channel_id == "ch-a"
    # No tenant ever sees another's rows.
    _, other_total = await service.list_tickets(db, "other-tenant")
    assert other_total == 1


@pytest.mark.asyncio
async def test_status_lifecycle_and_sla_stats(db):
    row = await service.open_ticket(
        db, TENANT, source="review", source_ref="r1", subject="s", body="b",
        severity="critical",
    )
    await db.commit()
    assert row.sla_minutes == 60

    acked = await service.update_ticket(db, row, status="acknowledged")
    assert acked.first_response_at is not None

    resolved = await service.update_ticket(
        db, row, status="resolved", resolution_note="fixed"
    )
    assert resolved.resolved_at is not None and resolved.resolution_note == "fixed"

    with pytest.raises(ValueError):
        await service.update_ticket(db, row, status="bogus")

    # Overdue is computed from the deadline, not stored stale.
    late = await service.open_ticket(
        db, TENANT, source="dm", source_ref="d1", subject="late", body="b"
    )
    late.sla_due_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db.commit()
    s = await service.stats(db, TENANT)
    assert s["open"] == 1 and s["overdue"] == 1
    assert s["avg_first_response_minutes"] is not None


@pytest.mark.asyncio
async def test_tickets_api_roundtrip(client, db, user_id):
    row = await service.open_ticket(
        db, user_id, source="manual", source_ref="m1", subject="hello", body="world"
    )
    await db.commit()

    listed = client.get("/api/v1/tickets")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1

    detail = client.get(f"/api/v1/tickets/{row.id}")
    assert detail.status_code == 200 and detail.json()["body"] == "world"

    patched = client.patch(
        f"/api/v1/tickets/{row.id}", json={"status": "acknowledged"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["first_response_at"] is not None

    stats = client.get("/api/v1/tickets/stats")
    assert stats.status_code == 200
    assert "by_severity" in stats.json()


@pytest.mark.asyncio
async def test_a_complaint_mention_opens_a_ticket(db, monkeypatch):
    from app.modules.channels.models import Channel, XAutomationSettings, XMention
    from app.modules.channels.x import mention_actions, mentions
    from app.modules.channels.x.mention_policy import MentionDecision

    channel = Channel(
        id="x-ticket-ch", user_id=TENANT, platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    mention = XMention(
        channel_id=channel.id, post_id="p1", author_id="222",
        author_username="other", text="my order never arrived, terrible",
        kind="mention", created_at=datetime.now(timezone.utc),
    )
    db.add_all([
        channel, mention, XAutomationSettings(channel_id=channel.id, enabled=True),
    ])
    await db.commit()

    async def fake_decide(db_, ch, m, settings):
        return MentionDecision(
            "reply", "Sorry - sending you a DM.", 0.9, "complaint",
            intent="complaint", sentiment="negative",
        )

    monkeypatch.setattr(mention_actions.mention_policy, "decide", fake_decide)

    async def fake_token(db_, ch):
        return "at"

    monkeypatch.setattr(mention_actions, "fresh_access_token", fake_token)
    sent = []

    async def fake_send(db_, **kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(mentions, "send_reply", fake_send)

    await mention_actions.automate(db, channel, mention)

    ticket = (
        await db.execute(select(Ticket).where(Ticket.source == "mention"))
    ).scalar_one()
    assert ticket.source_ref == "p1"
    assert ticket.channel_id == channel.id
    assert ticket.severity == "medium"
    assert sent  # the reply still went out

"""MCP Phase 2 draft tools + approval queue: creation, gates, decisions."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)


@contextmanager
def _draft_context(tenant: str, *, scopes=None, credential=None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(
        frozenset(scopes if scopes is not None else {"sayvors:read", "sayvors:draft"})
    )
    credential_token = auth._current_credential.set(
        credential or auth.McpCredential(kind="pat", credential_id="tok-draft-1")
    )
    try:
        yield
    finally:
        auth._current_credential.reset(credential_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


@pytest_asyncio.fixture
async def seeded(db, user_id, other_user_id):
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import (
        Channel,
        ChannelComment,
        ChannelMessage,
        ChannelThread,
        ReviewReply,
        XMention,
    )
    from app.modules.channels.service import (
        encrypt_message_content,
        hash_contact_phone,
    )
    from app.modules.profile.models import TenantFacts
    from app.modules.users.models import User
    from app.modules.whatsapp_templates.models import WhatsAppTemplate

    now = datetime.now(timezone.utc)
    db.add(
        User(
            id=user_id,
            email="owner@example.com",
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
        )
    )
    db.add(
        TenantFacts(
            tenant_id=user_id,
            facts={
                "business": {"name": "Test Burgers", "type": "restaurant"},
                "services": {"offered": ["delivery", "dinner"], "not_offered": []},
            },
            updated_at=now,
        )
    )
    db.add_all(
        [
            Channel(
                id="loc-ch-1",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="google-acct-1",
                listing_key="loc-1",
                display_name="Main Branch",
                status="active",
                metadata_json='{"location_id": "loc-1", "place_id": "ChIJ-place-1"}',
            ),
            Channel(
                id="ig-ch-1",
                user_id=user_id,
                platform="instagram",
                platform_user_id="ig-1",
                display_name="Test Insta",
                status="active",
            ),
            Channel(
                id="x-ch-1",
                user_id=user_id,
                platform="x",
                platform_user_id="x-1",
                display_name="Test X",
                status="active",
            ),
            Channel(
                id="other-ch",
                user_id=other_user_id,
                platform="google_reviews",
                platform_user_id="other-acct",
                listing_key="other-loc",
                display_name="Other Branch",
                status="active",
            ),
        ]
    )
    db.add_all(
        [
            ReviewInsight(
                id="rev-1",
                user_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r1",
                rating=2,
                review_text="Cold food and slow service on Friday.",
                reviewer_name="Sara",
                sentiment="negative",
                topics=[{"name": "food", "sentiment": "negative"}],
                replied=False,
                created_at=now - timedelta(hours=2),
            ),
            ReviewInsight(
                id="rev-2",
                user_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r2",
                rating=5,
                review_text="Great burger and friendly staff.",
                reviewer_name="Omar",
                sentiment="positive",
                topics=[{"name": "burger", "sentiment": "positive"}],
                replied=True,
                created_at=now - timedelta(days=1),
            ),
            ReviewInsight(
                id="rev-3",
                user_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r3",
                rating=4,
                review_text="Lovely place.",
                reviewer_name="Lina",
                sentiment="positive",
                topics=[],
                replied=False,
                created_at=now - timedelta(days=2),
            ),
            ReviewReply(
                id="rr-posted",
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r2",
                rating=5,
                reviewer_name="Omar",
                review_text="Great burger and friendly staff.",
                reply_text="Thanks Omar!",
                status="posted",
                generation_attempt=1,
            ),
        ]
    )
    contact = "966500000002"
    contact_hash = hash_contact_phone(contact)
    db.add_all(
        [
            ChannelThread(
                id="th-1",
                channel_id="ig-ch-1",
                contact_phone=contact,
                contact_phone_hash=contact_hash,
                contact_name="Nora",
                last_message_at=now - timedelta(minutes=10),
                last_direction="inbound",
                last_message_preview="Where is my order?",
                total_count=1,
                unread_count=1,
                category="complaint",
                priority="high",
                conversation_mode="ai",
            ),
            ChannelComment(
                id="cm-1",
                channel_id="ig-ch-1",
                platform_comment_id="c-1",
                media_id="m-1",
                direction="inbound",
                content=encrypt_message_content("Do you deliver to Jeddah?") or "",
                author_id="ig-user-1",
                author_name="nora",
                like_count=1,
                hidden=False,
                status="received",
                decision="reply",
                action_status="done",
                sentiment="positive",
                created_at=now - timedelta(hours=1),
            ),
            ChannelComment(
                id="cm-link",
                channel_id="ig-ch-1",
                platform_comment_id="c-link",
                media_id="m-1",
                direction="inbound",
                content=encrypt_message_content("nice service, please give me link") or "",
                author_id="ig-user-2",
                author_name="syedsyab",
                like_count=0,
                hidden=False,
                status="received",
                decision="reply",
                action_status="done",
                sentiment="positive",
                created_at=now - timedelta(hours=2),
            ),
            XMention(
                id="xm-1",
                channel_id="x-ch-1",
                post_id="x-post-1",
                author_id="u1",
                author_username="someone",
                text="Loved the burger @sayvors",
                kind="mention",
                created_at=now - timedelta(hours=2),
                status="new",
                decision="reply",
            ),
            WhatsAppTemplate(
                id="wt-ok",
                tenant_id=user_id,
                name="review_ask",
                language="en",
                category="utility",
                status="approved",
                body="Thanks for visiting Test Burgers! Share your experience: {{1}}",
                variables=1,
                last_synced_at=now,
            ),
            WhatsAppTemplate(
                id="wt-incentive",
                tenant_id=user_id,
                name="bribe",
                language="en",
                category="utility",
                status="approved",
                body="Leave a 5-star review and get a free dessert!",
                variables=0,
                last_synced_at=now,
            ),
            WhatsAppTemplate(
                id="wt-pending",
                tenant_id=user_id,
                name="waiting",
                language="en",
                category="utility",
                status="pending",
                body="Please review us at {{link}}",
                variables=0,
                last_synced_at=now,
            ),
        ]
    )
    await db.commit()
    # Core insert avoids the ChannelMessage ORM listener trying to upsert a
    # second ChannelThread for the seeded th-1 row.
    await db.execute(
        ChannelMessage.__table__.insert().values(
            id="msg-1",
            channel_id="ig-ch-1",
            platform_message_id="wamid-1",
            direction="inbound",
            contact_phone=contact,
            contact_phone_hash=contact_hash,
            contact_name="Nora",
            content=encrypt_message_content("Where is my order?") or "",
            content_type="text",
            status="delivered",
            handled_by="unknown",
            created_at=now - timedelta(minutes=20),
        )
    )
    await db.commit()
    return db


async def _requests(factory):
    from sqlalchemy import select

    from app.modules.mcp_server.models import McpApprovalRequest

    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(McpApprovalRequest).order_by(McpApprovalRequest.created_at)
                )
            ).scalars().all()
        )


async def test_draft_tools_require_draft_scope(seeded, user_id, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError

    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.drafts import sayvors_draft_dm_reply

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _draft_context(user_id, scopes={"sayvors:read"}):
        with pytest.raises(ToolError) as excinfo:
            await sayvors_draft_dm_reply(thread_id="th-1")
    assert "sayvors:draft" in str(excinfo.value)
    async with factory() as session:
        from sqlalchemy import select

        count = len(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
    assert count == 0


async def test_review_reply_draft_uses_outbox_and_is_idempotent(
    seeded, user_id, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy import select

    from app.modules.channels.models import ReviewReply
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.drafts import sayvors_draft_review_reply

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    generated = []

    async def _fake_generate(config, channel, rating, text, name, db, **kwargs):
        generated.append((rating, text, name, kwargs.get("review_id")))
        return "Sorry about the cold food, Sara. We would love to make it right.", True

    monkeypatch.setattr(
        "app.modules.channels.review_reply.generate_auto_reply", _fake_generate
    )
    with _draft_context(user_id):
        first = await sayvors_draft_review_reply("rev-1")
        assert "Sorry about the cold food" in first
        assert "pending_approval" in first
        assert "/dashboard/outbox" in first
        assert "Nothing was posted" in first
        second = await sayvors_draft_review_reply("rev-1")
        assert "Existing pending draft" in second
        assert len(generated) == 1
        posted = await sayvors_draft_review_reply("rev-2")
        assert "already posted" in posted
        assert "not found" in await sayvors_draft_review_reply("missing")

    async with factory() as session:
        replies = list(
            (
                await session.execute(
                    select(ReviewReply).where(ReviewReply.review_id.like("%/r1"))
                )
            ).scalars().all()
        )
        approvals_count = len(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
    assert len(replies) == 1
    assert replies[0].status == "pending_approval"
    assert replies[0].channel_id == "loc-ch-1"
    assert approvals_count == 0  # review replies stay in existing Outbox

    async def _fail_generate(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        "app.modules.channels.review_reply.generate_auto_reply", _fail_generate
    )
    with _draft_context(user_id):
        with pytest.raises(ToolError) as excinfo:
            await sayvors_draft_review_reply("rev-3")
    assert "generation failed" in str(excinfo.value).lower()
    async with factory() as session:
        rows = list(
            (
                await session.execute(
                    select(ReviewReply).where(ReviewReply.review_id.like("%/r3"))
                )
            ).scalars().all()
        )
    assert rows == []


async def test_dm_comment_and_mention_drafts_with_idempotency(
    seeded, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.analytics.review_requests import review_share_link
    from app.modules.channels.models import ChannelComment, XMention
    from app.modules.mcp_server.approvals import decode_payload
    from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
    from app.modules.mcp_server.tools.drafts import (
        sayvors_draft_comment_reply,
        sayvors_draft_dm_reply,
        sayvors_draft_mention_reply,
    )

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    expected_review_link = review_share_link("loc-ch-1", user_id, "Main Branch")
    assert expected_review_link
    with _draft_context(user_id):
        dm = await sayvors_draft_dm_reply(
            thread_id="th-1",
            instructions="Keep it warm",
            language="en",
            idempotency_key="dm-key-1",
        )
        assert "Draft — Direct message reply" in dm
        assert "we're sorry about your experience" in dm
        assert "Keep it warm" in dm
        assert "Sending is not enabled" in dm
        assert "/dashboard/approvals/" in dm
        first_id = dm.split("Draft id: ")[1].split(" ")[0]

        replay = await sayvors_draft_dm_reply(
            thread_id="th-1", language="en", idempotency_key="dm-key-1"
        )
        assert "idempotent replay" in replay
        assert replay.split("Draft id: ")[1].split(" ")[0] == first_id
        assert "Keep it warm" in replay

        conflict = await sayvors_draft_comment_reply(
            comment_id="cm-1", idempotency_key="dm-key-1"
        )
        assert "idempotency_key was already used" in conflict

        comment = await sayvors_draft_comment_reply("cm-1")
        assert "Draft — Comment reply" in comment
        assert "thanks for your question" in comment
        assert "Do you deliver to Jeddah?" in comment
        assert "public speech" in comment

        link_draft = await sayvors_draft_comment_reply("cm-link")
        assert f"Here's the link: {expected_review_link}" in link_draft
        assert "Sayvors public review page link" in link_draft
        assert "search.google.com/local/writereview" not in link_draft
        assert "Verify it is the right link" in link_draft

        mention = await sayvors_draft_mention_reply("xm-1")
        assert "Draft — X mention reply" in mention
        assert "Thanks for the shout-out, @someone!" in mention
        assert "/dashboard/approvals/" in mention

    async with factory() as session:
        requests = list(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
        events = list(
            (await session.execute(select(McpApprovalEvent))).scalars().all()
        )
        comments = list(
            (await session.execute(select(ChannelComment))).scalars().all()
        )
        mentions = list((await session.execute(select(XMention))).scalars().all())
    assert len(requests) == 4  # dm + 2 comments + mention; replay did not add one
    by_kind = {}
    for row in requests:
        by_kind.setdefault(row.kind, []).append(row)
    assert set(by_kind) == {"dm_reply", "comment_reply", "mention_reply"}
    assert len(by_kind["comment_reply"]) == 2
    assert {
        row.target["comment_id"] for row in by_kind["comment_reply"]
    } == {"c-1", "c-link"}
    dm_row = by_kind["dm_reply"][0]
    assert dm_row.status == "pending"
    assert dm_row.idempotency_key == "dm-key-1"
    assert dm_row.created_by_kind == "pat"
    assert dm_row.created_by_id == "tok-draft-1"
    assert dm_row.scope_required == "sayvors:draft"
    assert dm_row.target == {"channel_id": "ig-ch-1", "thread_id": "th-1"}
    assert "we're sorry about your experience" not in dm_row.payload_encrypted
    dm_payload = decode_payload(dm_row.payload_encrypted)
    assert "we're sorry about your experience" in dm_payload["text"]
    assert dm_payload["reviewer_note"] == "Keep it warm"
    assert dm_payload["warnings"]
    assert dm_payload["citations"]
    mention_payload = decode_payload(by_kind["mention_reply"][0].payload_encrypted)
    assert len(mention_payload["text"]) <= 280
    assert len(events) == 4 and all(e.action == "created" for e in events)
    assert len(comments) == 2  # no outbound comment created
    assert len(mentions) == 1 and mentions[0].status == "new"  # unchanged


async def test_review_request_draft_compliance_and_templates(
    seeded, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.analytics.models import ReviewRequest
    from app.modules.analytics.review_requests import review_share_link
    from app.modules.mcp_server.approvals import decode_payload
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.drafts import sayvors_draft_review_request

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    url = review_share_link("loc-ch-1", user_id, "Main Branch")
    assert url and "/review/" in url
    google_url = "https://search.google.com/local/writereview?placeid=ChIJ-place-1"
    with _draft_context(user_id):
        draft = await sayvors_draft_review_request(location_id="loc-1")
        assert "Draft — Review request" in draft
        assert url in draft
        assert google_url not in draft
        assert "thanks for visiting Test Burgers!" in draft
        assert "Nothing was sent" in draft
        assert "active review campaign" in draft
        arabic = await sayvors_draft_review_request(
            location_id="loc-1", contact_name="نورة", channel="email"
        )
        assert "شكراً لزيارتك" in arabic and "نورة" in arabic

        template_draft = await sayvors_draft_review_request(
            location_id="loc-1", template_id="wt-ok"
        )
        assert "Thanks for visiting Test Burgers! Share your experience" in template_draft
        assert "{{1}}" in template_draft and "placeholders" in template_draft
        assert url in template_draft

        blocked = await sayvors_draft_review_request(
            location_id="loc-1", template_id="wt-incentive"
        )
        assert "compliance gate" in blocked
        assert "5-star" in blocked or "free" in blocked

        pending = await sayvors_draft_review_request(
            location_id="loc-1", template_id="wt-pending"
        )
        assert "is not approved" in pending
        assert "channel must be" in await sayvors_draft_review_request(
            location_id="loc-1", channel="pigeon"
        )
        assert "No location" in await sayvors_draft_review_request(location_id="nope")
        assert "Template not found" in await sayvors_draft_review_request(
            location_id="loc-1", template_id="missing"
        )

    async with factory() as session:
        requests = list(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
        review_requests = list(
            (await session.execute(select(ReviewRequest))).scalars().all()
        )
    assert len(requests) == 3  # default, arabic/email, template wt-ok
    assert all(r.kind == "review_request" for r in requests)
    assert review_requests == []  # no sends / no ReviewRequest rows created
    first = [r for r in requests if r.target.get("review_channel") == "whatsapp"]
    assert first and "thanks for visiting Test Burgers!" in decode_payload(first[0].payload_encrypted)["text"]


async def test_calendar_and_campaign_pack_drafts(seeded, user_id, monkeypatch):
    from sqlalchemy import select

    from app.modules.mcp_server.approvals import decode_payload
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.drafts import (
        sayvors_draft_campaign_pack,
        sayvors_draft_content_calendar,
    )
    from app.modules.posts.models import LocationPost

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _draft_context(user_id):
        calendar = await sayvors_draft_content_calendar(
            location_id="loc-1",
            days=3,
            goal="weekend traffic",
            channels=["google", "instagram"],
            idempotency_key="cal-key-1",
        )
        assert "Content calendar" in calendar
        assert "Day 1 ·" in calendar and "Day 3 ·" in calendar
        assert "instagram" in calendar and "google" in calendar
        assert "delivery" in calendar  # grounded in offered services
        assert "real photos" in calendar.lower()
        assert "Nothing was scheduled or published" in calendar
        cal_id = calendar.split("Draft id: ")[1].split(" ")[0]
        replay = await sayvors_draft_content_calendar(
            location_id="loc-1",
            days=3,
            goal="weekend traffic",
            channels=["google", "instagram"],
            idempotency_key="cal-key-1",
        )
        assert cal_id in replay and "idempotent replay" in replay
        bad_channel = await sayvors_draft_content_calendar(
            location_id="loc-1", channels=["tiktok"]
        )
        assert "Unsupported channel" in bad_channel
        assert "No location" in await sayvors_draft_content_calendar(location_id="nope")

        pack = await sayvors_draft_campaign_pack(
            location_id="loc-1",
            offer="Free coffee with breakfast",
            objective="Increase weekday footfall",
            channels=["google", "instagram"],
        )
        assert "Campaign pack" in pack
        assert "Google Business Profile — Offer post" in pack
        assert "Instagram / Facebook caption" in pack
        assert "Reel / short video script" in pack
        assert "WhatsApp template suggestion" in pack
        assert "Email copy" in pack
        assert "Free coffee with breakfast" in pack
        assert "Verify price/discount/availability terms" in pack
        assert "Meta approval" in pack or "approved by Meta" in pack
        assert "An offer/update text is required" in await sayvors_draft_campaign_pack(
            location_id="loc-1", offer=" ", objective="x"
        )
        assert "An objective is required" in await sayvors_draft_campaign_pack(
            location_id="loc-1", offer="x", objective=" "
        )
        assert "Unsupported channel" in await sayvors_draft_campaign_pack(
            location_id="loc-1", offer="x", objective="y", channels=["tiktok"]
        )
        assert "No location" in await sayvors_draft_campaign_pack(
            location_id="nope", offer="x", objective="y"
        )

    async with factory() as session:
        requests = list(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
        posts = list((await session.execute(select(LocationPost))).scalars().all())
    assert len(requests) == 2
    by_kind = {r.kind: r for r in requests}
    assert set(by_kind) == {"content_calendar", "campaign_pack"}
    cal_payload = decode_payload(by_kind["content_calendar"].payload_encrypted)
    assert len(cal_payload["sections"]) == 3
    assert by_kind["content_calendar"].target == {"channel_id": "loc-ch-1", "days": 3}
    pack_payload = decode_payload(by_kind["campaign_pack"].payload_encrypted)
    assert any(
        "Google Business Profile" in (s.get("title") or "")
        for s in pack_payload["sections"]
    )
    assert posts == []  # nothing scheduled or published


async def test_approvals_api_list_decide_edit_events_and_isolation(
    seeded, user_id, other_user_id, monkeypatch, client
):
    from sqlalchemy import select

    from app.modules.channels.models import ChannelMessage
    from app.modules.mcp_server import approvals, auth
    from app.modules.mcp_server.models import (
        McpApprovalEvent,
        McpApprovalRequest,
    )
    from app.modules.mcp_server.tools.drafts import (
        sayvors_draft_campaign_pack,
        sayvors_draft_dm_reply,
    )

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _draft_context(user_id):
        dm = await sayvors_draft_dm_reply(thread_id="th-1", idempotency_key="api-dm")
        dm_id = dm.split("Draft id: ")[1].split(" ")[0]
        await sayvors_draft_dm_reply(thread_id="th-1", idempotency_key="api-dm-2")
        pack = await sayvors_draft_campaign_pack(
            location_id="loc-1",
            offer="Lunch combo",
            objective="Weekday visits",
        )
        pack_id = pack.split("Draft id: ")[1].split(" ")[0]

    # A draft owned by another tenant must never appear or be decidable.
    async with factory() as session:
        other_row, _created = await approvals.create_request(
            session,
            tenant_id=other_user_id,
            kind="dm_reply",
            target={"channel_id": "other-ch", "thread_id": "other-th"},
            payload={"text": "Other tenant secret draft"},
            actor_kind="pat",
            actor_id="other-token",
        )
        other_id = other_row.id

    listed = client.get("/api/v1/mcp/approvals", params={"status": "pending"})
    assert listed.status_code == 200, listed.text
    body = listed.json()
    ids = {item["id"] for item in body["items"]}
    assert dm_id in ids and pack_id in ids
    assert other_id not in ids
    assert "payload_encrypted" not in body["items"][0]
    assert "Other tenant secret" not in listed.text
    dm_item = next(item for item in body["items"] if item["id"] == dm_id)
    assert dm_item["kind"] == "dm_reply"
    assert dm_item["editable"] is True and dm_item["can_decide"] is True
    assert "we're sorry about your experience" in dm_item["text"]
    assert dm_item["warnings"] and dm_item["citations"]
    pack_item = next(item for item in body["items"] if item["id"] == pack_id)
    assert pack_item["editable"] is False and len(pack_item["sections"]) >= 5
    assert body["total"] == len(ids)

    # Offset pagination returns a bounded, non-overlapping page with exact total.
    first = client.get(
        "/api/v1/mcp/approvals", params={"status": "pending", "limit": 1, "offset": 0}
    )
    second = client.get(
        "/api/v1/mcp/approvals", params={"status": "pending", "limit": 1, "offset": 1}
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["total"] == body["total"]
    assert len(first.json()["items"]) == 1 and len(second.json()["items"]) == 1
    assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]

    # Unknown filters/cursor are rejected cleanly.
    assert client.get("/api/v1/mcp/approvals", params={"status": "weird"}).status_code == 400
    assert client.get("/api/v1/mcp/approvals", params={"kind": "weird"}).status_code == 400
    assert client.get("/api/v1/mcp/approvals", params={"cursor": "bad"}).status_code == 400

    # Approve with an edit: records decision, edits text, executes nothing.
    decided = client.post(
        f"/api/v1/mcp/approvals/{dm_id}/decision",
        json={"decision": "approve", "text": "Edited DM reply text", "note": "Looks good"},
    )
    assert decided.status_code == 200, decided.text
    result = decided.json()
    assert result["executed"] is False
    assert result["request"]["status"] == "approved"
    assert result["request"]["text"] == "Edited DM reply text"
    assert result["request"]["decision_note"] == "Looks good"
    assert result["request"]["can_decide"] is False
    assert "No message was sent" in result["message"]

    # Same decision replays idempotently; a conflicting decision is 409.
    again = client.post(
        f"/api/v1/mcp/approvals/{dm_id}/decision",
        json={"decision": "approve"},
    )
    assert again.status_code == 200
    conflict = client.post(
        f"/api/v1/mcp/approvals/{dm_id}/decision",
        json={"decision": "reject"},
    )
    assert conflict.status_code == 409

    # Multi-section packs cannot be text-edited; reject works.
    not_editable = client.post(
        f"/api/v1/mcp/approvals/{pack_id}/decision",
        json={"decision": "approve", "text": "override"},
    )
    assert not_editable.status_code == 409
    rejected = client.post(
        f"/api/v1/mcp/approvals/{pack_id}/decision",
        json={"decision": "reject", "note": "Need a different offer"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["request"]["status"] == "rejected"

    # Another tenant's draft is 404 (not a permission leak).
    hidden = client.post(
        f"/api/v1/mcp/approvals/{other_id}/decision",
        json={"decision": "approve"},
    )
    assert hidden.status_code == 404

    # Events are append-only and complete.
    events_res = client.get(f"/api/v1/mcp/approvals/{dm_id}/events")
    assert events_res.status_code == 200, events_res.text
    actions = [event["action"] for event in events_res.json()["events"]]
    assert actions == ["created", "edited", "approved"]

    async with factory() as session:
        messages = list((await session.execute(select(ChannelMessage))).scalars().all())
        events = list((await session.execute(select(McpApprovalEvent))).scalars().all())
        rows = list(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
    assert len(messages) == 1  # no outbound message was sent
    assert len(events) >= 5
    assert len(rows) == 4  # dm1, dm2, pack, other tenant

    # Permission/branch helpers fail closed.
    class _Ctx:
        tenant_id = user_id
        user = SimpleNamespace(id="staff-1")

        def __init__(self, perms, level="edit"):
            self._perms = set(perms)
            self._level = level

        def has(self, perm):
            return perm in self._perms

        def channel_level(self, channel_id):
            return self._level

    assert approvals.can_decide(
        _Ctx({"inbox.reply"}), "dm_reply", {"channel_id": "ig-ch-1"}
    ) is True
    assert approvals.can_decide(
        _Ctx({"inbox.reply"}, level="view"), "dm_reply", {"channel_id": "ig-ch-1"}
    ) is False
    assert approvals.can_decide(
        _Ctx({"channels.edit"}), "dm_reply", {"channel_id": "ig-ch-1"}
    ) is False
    assert approvals.can_view(
        _Ctx({"inbox.reply"}, level="none"), {"channel_id": "ig-ch-1"}
    ) is False
    assert approvals.can_decide(
        _Ctx({"posts.publish"}), "campaign_pack", {"channel_id": "loc-ch-1"}
    ) is True


async def test_approval_requests_dedupe_without_client_idempotency_key(
    db, user_id, other_user_id
):
    from sqlalchemy import select

    from app.modules.mcp_server import approvals
    from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest

    target = {"channel_id": "ig-ch-1", "thread_id": "th-1"}
    payload = {"text": "Same reply"}
    first, created = await approvals.create_request(
        db, tenant_id=user_id, kind="dm_reply", target=target, payload=payload
    )
    assert created is True
    second, created_again = await approvals.create_request(
        db, tenant_id=user_id, kind="dm_reply", target=target, payload=payload
    )
    assert created_again is False
    assert second.id == first.id

    # Different content/target remains a distinct request.
    differing, created_diff = await approvals.create_request(
        db,
        tenant_id=user_id,
        kind="dm_reply",
        target=target,
        payload={"text": "Different reply"},
    )
    assert created_diff is True and differing.id != first.id

    # Explicit distinct idempotency keys are caller-controlled intents.
    keyed1, _ = await approvals.create_request(
        db,
        tenant_id=user_id,
        kind="dm_reply",
        target=target,
        payload={"text": "Keyed reply"},
        idempotency_key="dedupe-k1",
    )
    keyed2, created_keyed2 = await approvals.create_request(
        db,
        tenant_id=user_id,
        kind="dm_reply",
        target=target,
        payload={"text": "Keyed reply"},
        idempotency_key="dedupe-k2",
    )
    assert created_keyed2 is True and keyed2.id != keyed1.id

    # Same content in another tenant is isolated.
    other, created_other = await approvals.create_request(
        db, tenant_id=other_user_id, kind="dm_reply", target=target, payload=payload
    )
    assert created_other is True and other.id != first.id

    events = (
        await db.execute(
            select(McpApprovalEvent).where(McpApprovalEvent.request_id == first.id)
        )
    ).scalars().all()
    assert [event.action for event in events] == ["created"]

    # Terminal rows leave the active partial index, allowing a later repeat.
    first.status = "rejected"
    await db.commit()
    later, created_later = await approvals.create_request(
        db, tenant_id=user_id, kind="dm_reply", target=target, payload=payload
    )
    assert created_later is True and later.id != first.id
    rows = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "dm_reply",
            )
        )
    ).scalars().all()
    assert len(rows) == 5  # first, differing, keyed1, keyed2, later


async def test_old_terminal_approval_requests_are_pruned_with_events(
    db, user_id, other_user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules import retention
    from app.modules.mcp_server import approvals
    from app.modules.mcp_server.models import (
        McpApprovalEvent,
        McpApprovalRequest,
        McpExecutionEffect,
    )

    factory = _factory(db, monkeypatch)
    monkeypatch.setattr("app.modules.retention.async_session", factory)
    now = datetime.now(timezone.utc)
    async with factory() as session:
        old_approved, _ = await approvals.create_request(
            session,
            tenant_id=user_id,
            kind="dm_reply",
            target={"channel_id": "ig-ch-1"},
            payload={"text": "Old approved draft"},
            actor_kind="pat",
            actor_id="tok-1",
        )
        old_approved.status = "approved"
        old_approved.created_at = now - timedelta(days=366)
        old_pending, _ = await approvals.create_request(
            session,
            tenant_id=user_id,
            kind="dm_reply",
            target={"channel_id": "ig-ch-1"},
            payload={"text": "Old pending draft stays"},
            actor_kind="pat",
            actor_id="tok-1",
        )
        old_pending.created_at = now - timedelta(days=400)
        old_rejected, _ = await approvals.create_request(
            session,
            tenant_id=other_user_id,
            kind="dm_reply",
            target={"channel_id": "other-ch"},
            payload={"text": "Other tenant old rejected"},
            actor_kind="pat",
            actor_id="tok-2",
        )
        old_rejected.status = "rejected"
        old_rejected.created_at = now - timedelta(days=500)
        session.add_all(
            [
                McpExecutionEffect(
                    request_id=old_approved.id,
                    tenant_id=user_id,
                    attempt=1,
                    kind="dm_reply",
                    status="succeeded",
                    result={"ok": True},
                ),
                McpExecutionEffect(
                    request_id=old_pending.id,
                    tenant_id=user_id,
                    attempt=1,
                    kind="dm_reply",
                    status="started",
                ),
            ]
        )
        await session.commit()
        old_approved_id = old_approved.id
        old_pending_id = old_pending.id
        old_rejected_id = old_rejected.id

    deleted = await retention.cleanup_mcp_approval_requests()
    assert deleted == 2
    async with factory() as session:
        remaining = list(
            (await session.execute(select(McpApprovalRequest))).scalars().all()
        )
        remaining_events = list(
            (await session.execute(select(McpApprovalEvent))).scalars().all()
        )
        remaining_effects = list(
            (await session.execute(select(McpExecutionEffect))).scalars().all()
        )
    assert [row.id for row in remaining] == [old_pending_id]
    assert all(event.request_id == old_pending_id for event in remaining_events)
    assert [effect.request_id for effect in remaining_effects] == [old_pending_id]
    assert old_approved_id not in {row.id for row in remaining}
    assert old_rejected_id not in {row.id for row in remaining}

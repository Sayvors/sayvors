"""MCP Phase 3 action tools + executor: writes, requests, approvals, execution."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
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
def _action_context(tenant: str, *, scopes=None, credential=None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(
        frozenset(
            scopes
            if scopes is not None
            else {
                "sayvors:read",
                "sayvors:draft",
                "sayvors:write",
                "sayvors:publish",
            }
        )
    )
    credential_token = auth._current_credential.set(
        credential or auth.McpCredential(kind="pat", credential_id="tok-action-1")
    )
    try:
        yield
    finally:
        auth._current_credential.reset(credential_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


async def _run_mcp_execution_job(factory, tenant_id: str, request_id: str):
    """Run the queued mcp.execute_action job handler like the lane worker."""
    from sqlalchemy import select

    from app.modules.jobs.handlers.mcp_execute_action import (
        handle_mcp_execute_action,
    )
    from app.modules.jobs.models import Job

    async with factory() as session:
        job = (
            await session.execute(
                select(Job).where(
                    Job.tenant_id == tenant_id,
                    Job.idempotency_key == f"mcp-exec:{request_id}",
                )
            )
        ).scalar_one()
        assert job.job_type == "mcp.execute_action"
        result = await handle_mcp_execute_action(job, session)
        await session.commit()
        return result


class _Ctx:
    def __init__(self, tenant, user_id):
        self.tenant_id = tenant
        self.user = SimpleNamespace(id=user_id)

    def has(self, perm):
        return True

    def channel_level(self, channel_id):
        return "edit"


@pytest_asyncio.fixture
async def seeded(db, user_id, other_user_id):
    from app.modules.channels.meta.credentials import encrypt_credential
    from app.modules.channels.meta.models import MetaAsset, MetaConnection
    from app.modules.channels.models import (
        Channel,
        ChannelComment,
        ChannelThread,
        ReviewReply,
        XMention,
    )
    from app.modules.channels.service import (
        encrypt_message_content,
        encrypt_token,
        hash_contact_phone,
    )
    from app.modules.profile.models import TenantFacts
    from app.modules.users.models import User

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
                access_token=encrypt_token("google-access-token"),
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
                id="fb-ch-1",
                user_id=user_id,
                platform="facebook",
                platform_user_id="page-1",
                display_name="Test Page",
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
                id="wa-ch-1",
                user_id=user_id,
                platform="whatsapp",
                platform_user_id="wa-1",
                display_name="Test WhatsApp",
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
                metadata_json='{"location_id": "other-loc", "place_id": "ChIJ-other"}',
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
                conversation_mode="ai",
            ),
            ChannelComment(
                id="cm-1",
                channel_id="ig-ch-1",
                platform_comment_id="c-1",
                media_id="m-1",
                direction="inbound",
                content=encrypt_message_content("Spam comment with a link") or "",
                author_id="ig-user-1",
                author_name="spammer",
                hidden=False,
                status="received",
                decision="hide",
                sentiment="negative",
                created_at=now - timedelta(hours=1),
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
            ReviewReply(
                id="rr-1",
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r1",
                rating=2,
                reviewer_name="Sara",
                review_text="Cold food",
                reply_text="Sorry about the cold food, Sara.",
                status="pending_approval",
                generation_attempt=1,
            ),
            ReviewReply(
                id="rr-posted",
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r0",
                rating=5,
                reviewer_name="Omar",
                review_text="Great",
                reply_text="Thanks!",
                status="posted",
                generation_attempt=1,
            ),
            MetaConnection(
                id="mc-ig",
                tenant_id=user_id,
                provider="instagram",
                status="active",
                access_token_encrypted=encrypt_credential("ig-token"),
            ),
            MetaAsset(
                id="ma-ig",
                tenant_id=user_id,
                connection_id="mc-ig",
                provider="instagram",
                asset_type="ig_account",
                external_asset_id="ig-1",
                name="Test Insta",
                active=True,
            ),
            MetaConnection(
                id="mc-fb",
                tenant_id=user_id,
                provider="facebook",
                status="active",
                access_token_encrypted=encrypt_credential("fb-token"),
            ),
            MetaAsset(
                id="ma-fb",
                tenant_id=user_id,
                connection_id="mc-fb",
                provider="facebook",
                asset_type="page",
                external_asset_id="page-1",
                name="Test Page",
                active=True,
                asset_metadata={"page_access_token": "page-token"},
            ),
        ]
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


async def test_write_tools_tickets_and_cancel(seeded, user_id, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy import select

    from app.modules.mcp_server.approvals import create_request
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.actions import (
        sayvors_assign_ticket,
        sayvors_cancel_draft,
        sayvors_open_ticket,
        sayvors_resolve_ticket,
    )
    from app.modules.tickets.models import Ticket

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _action_context(user_id, scopes={"sayvors:write"}):
        opened = await sayvors_open_ticket(
            source="manual",
            subject="Need follow-up",
            body="Customer asked for the manager.",
            severity="high",
            idempotency_key="manual-ref-1",
        )
        assert "Ticket opened" in opened
        assert "Ticket id:" in opened
        ticket_id = opened.split("Ticket id: ")[1].split(" ")[0]
        replay = await sayvors_open_ticket(
            source="manual",
            subject="Need follow-up",
            idempotency_key="manual-ref-1",
        )
        assert "already exists (idempotent)" in replay
        assert "Provide source_ref or idempotency_key" in await sayvors_open_ticket()
        assert "source must be one of" in await sayvors_open_ticket(
            source="weird", source_ref="x"
        )
        assert "No channel" in await sayvors_open_ticket(
            source="manual", source_ref="x2", subject="s", channel_id="nope"
        )

        assigned = await sayvors_assign_ticket(
            ticket_id=ticket_id, assignee_id=user_id, acknowledge=True
        )
        assert "Ticket updated" in assigned
        assert "Status: acknowledged" in assigned
        assert f"Assigned to: {user_id}" in assigned
        assert "Assignee not found" in await sayvors_assign_ticket(
            ticket_id=ticket_id, assignee_id="nobody"
        )
        # Email lookup for the owner also works.
        assigned_by_email = await sayvors_assign_ticket(
            ticket_id=ticket_id,
            assignee_email="owner@example.com",
            acknowledge=True,
        )
        assert f"Assigned to: {user_id}" in assigned_by_email

        resolved = await sayvors_resolve_ticket(
            ticket_id=ticket_id, resolution_note="Called customer and fixed it."
        )
        assert "Ticket resolved" in resolved
        assert "Status: resolved" in resolved
        again = await sayvors_resolve_ticket(
            ticket_id=ticket_id, resolution_note="anything"
        )
        assert "already resolved (idempotent)" in again
        assert "A resolution_note is required" in await sayvors_resolve_ticket(
            ticket_id=ticket_id, resolution_note=" "
        )
        assert "not found" in await sayvors_resolve_ticket(
            ticket_id="missing", resolution_note="x"
        )
        assert "Only open or acknowledged" in await sayvors_assign_ticket(
            ticket_id=ticket_id, assignee_id=user_id
        )

        async with factory() as session:
            pending, _ = await create_request(
                session,
                tenant_id=user_id,
                kind="dm_reply",
                target={"channel_id": "ig-ch-1"},
                payload={"text": "Draft"},
            )
            approved, _ = await create_request(
                session,
                tenant_id=user_id,
                kind="dm_reply",
                target={"channel_id": "ig-ch-1"},
                payload={"text": "Approved"},
            )
            approved.status = "approved"
            await session.commit()
            pending_id, approved_id = pending.id, approved.id
        cancelled = await sayvors_cancel_draft(pending_id)
        assert "Draft cancelled" in cancelled and "Status: cancelled" in cancelled
        assert "already cancelled (idempotent)" in await sayvors_cancel_draft(pending_id)
        assert "Only pending" in await sayvors_cancel_draft(approved_id)
        assert "not found" in await sayvors_cancel_draft("missing")

    # Draft/write tools cannot be called with a read-only credential.
    with _action_context(user_id, scopes={"sayvors:read"}):
        with pytest.raises(ToolError):
            await sayvors_open_ticket(source="manual", source_ref="denied")
    with _action_context(user_id, scopes={"sayvors:draft"}):
        with pytest.raises(ToolError):
            await sayvors_cancel_draft("x")

    async with factory() as session:
        tickets = list((await session.execute(select(Ticket))).scalars().all())
    assert len(tickets) == 1 and tickets[0].status == "resolved"
    assert tickets[0].assigned_to == user_id


async def test_publish_request_tools_validate_and_create_pending_requests(
    seeded, user_id, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ToolError

    from app.modules.analytics.review_requests import review_share_link
    from app.modules.mcp_server.approvals import decode_payload
    from app.modules.mcp_server.tools.actions import (
        sayvors_request_comment_moderation,
        sayvors_request_comment_reply_publish,
        sayvors_request_dm_reply_publish,
        sayvors_request_hours_update,
        sayvors_request_location_details_update,
        sayvors_request_mention_reply_publish,
        sayvors_request_post_publish,
        sayvors_request_review_reply_publish,
        sayvors_request_review_request_send,
        sayvors_trigger_report,
    )
    from app.modules.mcp_server.tools.drafts import (
        sayvors_draft_comment_reply,
        sayvors_draft_review_request,
    )

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _action_context(user_id):
        reply_req = await sayvors_request_review_reply_publish(
            "rr-1", idempotency_key="rr-pub-1"
        )
        assert "Action request — Publish review reply" in reply_req
        assert "/dashboard/approvals/" in reply_req
        assert "Nothing has run yet" in reply_req
        replay = await sayvors_request_review_reply_publish(
            "rr-1", idempotency_key="rr-pub-1"
        )
        assert "idempotent replay" in replay
        assert "not found" in await sayvors_request_review_reply_publish("missing")
        assert "not pending approval" in await sayvors_request_review_reply_publish(
            "rr-posted"
        )

        comment_req = await sayvors_request_comment_reply_publish(
            comment_id="cm-1", text="Thanks for reaching out!"
        )
        assert "Publish comment reply" in comment_req
        assert "Reply text is required" in await sayvors_request_comment_reply_publish(
            comment_id="cm-1"
        )
        assert "Comment not found" in await sayvors_request_comment_reply_publish(
            comment_id="nope", text="hi"
        )
        # Reuse a Phase 2 draft as the action request's text.
        draft = await sayvors_draft_comment_reply("cm-1")
        draft_id = draft.split("Draft id: ")[1].split(" ")[0]
        from_draft = await sayvors_request_comment_reply_publish(
            draft_request_id=draft_id
        )
        assert "Publish comment reply" in from_draft
        assert "not a comment_reply draft" in await sayvors_request_comment_reply_publish(
            draft_request_id="nope"
        )

        mod = await sayvors_request_comment_moderation(
            comment_id="cm-1", action="hide", reason_code="spam", note="link spam"
        )
        assert "Moderate comment" in mod and "spam" in mod
        assert "reason_code must be one of" in await sayvors_request_comment_moderation(
            comment_id="cm-1", action="hide", reason_code="dislike"
        )
        assert "action must be hide or delete" in await sayvors_request_comment_moderation(
            comment_id="cm-1", action="ban", reason_code="spam"
        )
        assert "Comment not found" in await sayvors_request_comment_moderation(
            comment_id="nope", action="delete", reason_code="spam"
        )

        mention = await sayvors_request_mention_reply_publish(
            mention_id="xm-1", text="Thanks for the shout-out!"
        )
        assert "Publish X mention reply" in mention
        assert "at most 280" in await sayvors_request_mention_reply_publish(
            mention_id="xm-1", text="x" * 281
        )
        assert "Mention not found" in await sayvors_request_mention_reply_publish(
            mention_id="nope", text="hi"
        )

        dm = await sayvors_request_dm_reply_publish(
            thread_id="th-1", text="Your order is on the way."
        )
        assert "Send DM reply" in dm
        assert "Conversation not found" in await sayvors_request_dm_reply_publish(
            thread_id="nope", text="hi"
        )
        assert "Reply text is required" in await sayvors_request_dm_reply_publish(
            thread_id="th-1"
        )

        google_post = await sayvors_request_post_publish(
            platform="google",
            location_id="loc-1",
            text="Weekend special",
            title="Weekend special",
        )
        assert "Publish google post" in google_post
        ig_post = await sayvors_request_post_publish(
            platform="instagram",
            channel_id="ig-ch-1",
            text="Fresh burger",
            image_urls=["https://example.com/burger.jpg"],
        )
        assert "Publish instagram post" in ig_post
        assert "require at least one" in await sayvors_request_post_publish(
            platform="instagram", channel_id="ig-ch-1", text="No image"
        )
        assert "public http(s)" in await sayvors_request_post_publish(
            platform="facebook",
            channel_id="fb-ch-1",
            text="Bad url",
            image_urls=["ftp://example.com/x.jpg"],
        )
        assert "Scheduling is supported for Google" in await sayvors_request_post_publish(
            platform="facebook",
            channel_id="fb-ch-1",
            text="hi",
            schedule_at="2027-01-01T10:00:00Z",
        )
        assert "Google offers require" in await sayvors_request_post_publish(
            platform="google", location_id="loc-1", text="offer", post_type="offer"
        )
        assert "No facebook channel" in await sayvors_request_post_publish(
            platform="facebook", channel_id="ig-ch-1", text="hi"
        )
        assert "text is required" in await sayvors_request_post_publish(
            platform="google", location_id="loc-1", text=" "
        )

        expected_review_link = review_share_link(
            "loc-ch-1", user_id, "Main Branch"
        )
        assert expected_review_link and "/review/" in expected_review_link
        review_send = await sayvors_request_review_request_send(
            location_id="loc-1", contact="+966500000001", contact_name="Nora"
        )
        assert "Send review request" in review_send
        assert expected_review_link in review_send
        assert "search.google.com/local/writereview" not in review_send
        assert "A recipient contact" in await sayvors_request_review_request_send(
            location_id="loc-1", contact=""
        )
        blocked = await sayvors_request_review_request_send(
            location_id="loc-1",
            contact="a@example.com",
            channel="email",
            text="Leave a 5-star review and get a free dessert!",
        )
        assert "compliance gate" in blocked
        draft_req = await sayvors_draft_review_request(location_id="loc-1")
        draft_req_id = draft_req.split("Draft id: ")[1].split(" ")[0]
        from_draft = await sayvors_request_review_request_send(
            draft_request_id=draft_req_id, contact="+966500000001"
        )
        assert "Send review request" in from_draft

        report_req = await sayvors_trigger_report("loc-1", month="2026-12")
        assert "Generate monthly report" in report_req and "2026-12" in report_req
        assert "month must be" in await sayvors_trigger_report("loc-1", month="bad")
        assert "No location" in await sayvors_trigger_report("nope")

        hours_req = await sayvors_request_hours_update(
            location_id="loc-1",
            regular={
                "Friday": "14:00-23:00",
                "Monday": "09:00-17:00",
                "Tuesday": "closed",
            },
            special=[{"date": "2026-12-25", "hours": "closed", "reason": "Holiday"}],
            more=[{"type": "Delivery", "open": "10:00", "close": "22:00"}],
            idempotency_key="hours-update-1",
        )
        assert "Update working hours" in hours_req
        assert "Friday: 14:00-23:00" in hours_req
        assert "Monday: 09:00-17:00" in hours_req
        assert "Tuesday: closed" in hours_req
        assert "2026-12-25: closed (Holiday)" in hours_req
        assert "Delivery: 10:00-22:00" in hours_req
        assert "pending on Google" in hours_req
        assert "Provide regular, special or more" in await sayvors_request_hours_update(
            location_id="loc-1"
        )
        assert "Unknown day" in await sayvors_request_hours_update(
            location_id="loc-1", regular={"Funday": "09:00-17:00"}
        )
        assert "HH:MM-HH:MM" in await sayvors_request_hours_update(
            location_id="loc-1", regular={"Friday": "late"}
        )
        assert "valid 24-hour" in await sayvors_request_hours_update(
            location_id="loc-1", regular={"Friday": "25:00-23:00"}
        )
        assert "No location" in await sayvors_request_hours_update(
            location_id="nope", regular={"Friday": "09:00-17:00"}
        )
        assert "date must be YYYY-MM-DD" in await sayvors_request_hours_update(
            location_id="loc-1", special=[{"date": "bad", "hours": "closed"}]
        )
        assert "not supported" in await sayvors_request_hours_update(
            location_id="loc-1",
            more=[{"type": "Teleport", "open": "10:00", "close": "11:00"}],
        )

        details_req = await sayvors_request_location_details_update(
            location_id="loc-1",
            description="Family burger spot in Riyadh.",
            website="https://test-burgers.example",
            attributes={"free wifi": True, "outdoor seating": True},
            opening_date="2020-01-15",
            idempotency_key="details-update-1",
        )
        assert "Update location details" in details_req
        assert "Description: Family burger spot in Riyadh." in details_req
        assert "Website: https://test-burgers.example" in details_req
        assert "free wifi=true" in details_req
        assert "Opening date: 2020-01-15" in details_req
        assert "pending on Google" in details_req
        assert "Provide at least one field" in await sayvors_request_location_details_update(
            location_id="loc-1"
        )
        assert "http:// or https://" in await sayvors_request_location_details_update(
            location_id="loc-1", website="ftp://bad.example"
        )
        assert "not supported" in await sayvors_request_location_details_update(
            location_id="loc-1", attributes={"teleport": True}
        )
        assert "opening_date must be" in await sayvors_request_location_details_update(
            location_id="loc-1", opening_date="15-01-2020"
        )
        assert "No location" in await sayvors_request_location_details_update(
            location_id="nope", name="X"
        )

    # Publish tools cannot run with draft/write-only credentials.
    with _action_context(user_id, scopes={"sayvors:draft", "sayvors:write"}):
        with pytest.raises(ToolError):
            await sayvors_request_review_reply_publish("rr-1")

    rows = await _requests(factory)
    assert len(rows) >= 12
    assert all(row.execution_kind == row.kind for row in rows if row.execution_kind)
    assert all(row.status == "pending" for row in rows)
    assert all(
        row.scope_required == ("sayvors:publish" if row.execution_kind else "sayvors:draft")
        for row in rows
    )
    kinds = {row.kind for row in rows}
    assert {
        "review_reply_publish",
        "comment_reply_publish",
        "comment_moderation",
        "mention_reply_publish",
        "dm_reply_publish",
        "post_publish",
        "review_request_send",
        "report_generate",
        "hours_update",
        "location_details_update",
    } <= kinds
    dm_row = next(r for r in rows if r.kind == "dm_reply_publish")
    dm_payload = decode_payload(dm_row.payload_encrypted)
    assert dm_payload["text"] == "Your order is on the way."
    assert "reply is on the way" not in dm_row.payload_encrypted
    rr_row = next(r for r in rows if r.kind == "review_reply_publish")
    assert rr_row.target == {"channel_id": "loc-ch-1", "reply_id": "rr-1"}
    report_row = next(r for r in rows if r.kind == "report_generate")
    assert decode_payload(report_row.payload_encrypted)["month"] == "2026-12"


async def test_executor_runs_all_action_kinds_and_rechecks_policy(
    seeded, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.channels.models import ChannelComment, ReviewReply
    from app.modules.channels.x import mentions as x_mentions
    from app.config import settings
    from app.modules.mcp_server import approvals, executor
    from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
    from app.modules.mcp_server.tools.actions import (
        sayvors_request_comment_moderation,
        sayvors_request_comment_reply_publish,
        sayvors_request_dm_reply_publish,
        sayvors_request_hours_update,
        sayvors_request_location_details_update,
        sayvors_request_mention_reply_publish,
        sayvors_request_post_publish,
        sayvors_request_review_reply_publish,
        sayvors_request_review_request_send,
        sayvors_trigger_report,
    )

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    ctx = _Ctx(user_id, user_id)

    async def _decide_and_execute(request_id: str):
        async with factory() as session:
            decided = await approvals.decide_request(
                session, ctx=ctx, request_id=request_id, decision="approve"
            )
            assert decided.status == "queued"
        async with factory() as session:
            return await executor.execute_approved_request(
                session, request_id=request_id, actor_user_id=user_id
            )

    # 1. review_reply_publish -> Google client mocked
    requests = {}
    with _action_context(user_id):
        out = await sayvors_request_review_reply_publish("rr-1")
        requests["review_reply_publish"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_comment_reply_publish(
            comment_id="cm-1", text="Thanks for your comment!"
        )
        requests["comment_reply_publish"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_comment_moderation(
            comment_id="cm-1", action="hide", reason_code="spam"
        )
        requests["comment_moderation"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_mention_reply_publish(
            mention_id="xm-1", text="Thanks for the shout-out!"
        )
        requests["mention_reply_publish"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_dm_reply_publish(
            thread_id="th-1", text="Your order is on the way."
        )
        requests["dm_reply_publish"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_post_publish(
            platform="google", location_id="loc-1", text="Weekend special"
        )
        requests["post_publish"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_request_review_request_send(
            location_id="loc-1", contact="+966500000001", contact_name="Nora"
        )
        requests["review_request_send"] = out.split("Request id: ")[1].split(" ")[0]
        out = await sayvors_trigger_report("loc-1", month="2026-12")
        requests["report_generate"] = out.split("Request id: ")[1].split(" ")[0]

    # Google review reply
    class _FakeGoogleClient:
        def __init__(self, access, refresh=None):
            self.access, self.refresh = access, refresh
            self.closed = False

        async def refresh_access_token(self):
            return None

        async def reply_to_review(self, review_id, text):
            assert review_id.endswith("/r1")

        async def read_reply_state(self, review_id):
            return {
                "state": "approved",
                "policy_violation": None,
                "updated_at": datetime.now(timezone.utc),
            }

        async def close(self):
            self.closed = True

    monkeypatch.setattr(settings, "GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(settings, "TESTING", True)
    monkeypatch.setattr(
        "app.modules.channels.google_reviews.GoogleReviewsClient",
        _FakeGoogleClient,
    )

    async def _noop_store(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "app.modules.channels.reviews_worker._store_reply_message", _noop_store
    )
    row = await _decide_and_execute(requests["review_reply_publish"])
    assert row.status == "executed", row.error
    assert row.result_ref["review_reply_id"] == "rr-1"
    async with factory() as session:
        reply = await session.get(ReviewReply, "rr-1")
        assert reply.status == "posted"
        assert reply.error is None

    # Meta comment reply + moderation
    class _FakeMetaAdapter:
        def __init__(self):
            self.replies = []
            self.hidden = []
            self.deleted = []
            self.posts = []
            self.media = []

        async def reply_to_comment(self, comment_id, token, message):
            self.replies.append((comment_id, token, message))
            return "ig-reply-1"

        async def set_comment_hidden(self, comment_id, token, hidden):
            self.hidden.append((comment_id, token, hidden))

        async def delete_comment(self, comment_id, token):
            self.deleted.append((comment_id, token))

        async def create_media_container(
            self, ig_id, token, image_url=None, caption=None, **kwargs
        ):
            return "container-1"

        async def publish_media_container(self, ig_id, token, container):
            return "media-1"

    fake_meta = _FakeMetaAdapter()
    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter",
        lambda provider: fake_meta,
    )
    row = await _decide_and_execute(requests["comment_reply_publish"])
    assert row.status == "executed", row.error
    assert row.result_ref["platform_comment_id"] == "ig-reply-1"
    async with factory() as session:
        outbound = list(
            (
                await session.execute(
                    select(ChannelComment).where(ChannelComment.direction == "outbound")
                )
            ).scalars().all()
        )
        assert len(outbound) == 1
        assert outbound[0].status == "sent"
        assert outbound[0].parent_platform_comment_id == "c-1"
        assert outbound[0].channel_id == "ig-ch-1"

    row = await _decide_and_execute(requests["comment_moderation"])
    assert row.status == "executed", row.error
    assert fake_meta.hidden and fake_meta.hidden[0][0] == "c-1"
    async with factory() as session:
        comment = await session.get(ChannelComment, "cm-1")
        assert comment.hidden is True

    # X mention reply
    async def _fake_send_reply(db, *, tenant_id, mention_id, text=None):
        assert tenant_id == user_id and mention_id == "xm-1"
        assert text == "Thanks for the shout-out!"
        return SimpleNamespace(
            id="xm-1", status="sent", reply_post_id="x-reply-1", last_error=None
        )

    monkeypatch.setattr(x_mentions, "send_reply", _fake_send_reply)
    row = await _decide_and_execute(requests["mention_reply_publish"])
    assert row.status == "executed", row.error
    assert row.result_ref["reply_post_id"] == "x-reply-1"

    # DM reply (mock channel send service)
    calls = []

    async def _fake_send_message(channel_id, body, user, db):
        calls.append((channel_id, body.content, body.contact_phone, user.id))
        return SimpleNamespace(
            id="msg-out", status="sent", platform_message_id="wamid-out", error=None
        )

    monkeypatch.setattr(
        "app.modules.channels.service.send_message", _fake_send_message
    )
    row = await _decide_and_execute(requests["dm_reply_publish"])
    assert row.status == "executed", row.error
    assert row.result_ref == {
        "message_id": "msg-out",
        "platform_message_id": "wamid-out",
        "status": "sent",
    }
    assert calls == [("ig-ch-1", "Your order is on the way.", "966500000002", user_id)]

    # Post publish (Google)
    async def _fake_create_post(db, tenant_id, data):
        assert tenant_id == user_id
        assert data["listing_id"] == "loc-1"
        assert data["description"] == "Weekend special"
        return {"post": {"id": "post-1", "status": "published"}}

    monkeypatch.setattr("app.modules.posts.service.create_post", _fake_create_post)
    row = await _decide_and_execute(requests["post_publish"])
    assert row.status == "executed", row.error
    assert row.result_ref["post_id"] == "post-1"

    # Review request send
    sent_payloads = []

    async def _fake_create_and_deliver(db, user_id_arg, **kwargs):
        sent_payloads.append((user_id_arg, kwargs))
        return SimpleNamespace(
            id="rq-1", status="sent", channel=kwargs["channel"], token="tok", error=None
        )

    monkeypatch.setattr(
        "app.modules.analytics.review_requests.create_and_deliver",
        _fake_create_and_deliver,
    )
    row = await _decide_and_execute(requests["review_request_send"])
    assert row.status == "executed", row.error
    assert row.result_ref == {
        "review_request_id": "rq-1",
        "status": "sent",
        "channel": "whatsapp",
        "tracked": True,
    }
    assert sent_payloads[0][1]["contact"] == "+966500000001"
    sent_body = sent_payloads[0][1]["body"]
    assert "{link}" in sent_body
    assert "search.google.com/local/writereview" not in sent_body
    assert "/review/rs." not in sent_body

    # Report generate
    async def _fake_generate_report(db, tenant_id, channel_id, month, with_pdf=True):
        assert tenant_id == user_id and channel_id == "loc-ch-1"
        assert month.isoformat() == "2026-12-01"
        return SimpleNamespace(
            id="rep-1", month=date(2026, 12, 1), version=1, status="ready"
        )

    monkeypatch.setattr(
        "app.modules.reports.service.generate_report", _fake_generate_report
    )
    row = await _decide_and_execute(requests["report_generate"])
    assert row.status == "executed", row.error
    assert row.result_ref == {
        "report_id": "rep-1",
        "month": "2026-12",
        "version": 1,
        "status": "ready",
    }

    # Google working-hours + location-details updates report Google status.
    fake_push_calls: list[tuple[str, dict]] = []
    skip_mode = {"enabled": False}

    async def _fake_push_profile(self, location_id, **kwargs):
        fake_push_calls.append((location_id, dict(kwargs)))
        if skip_mode["enabled"]:
            return {
                "pushed": [],
                "skipped": {"hours.regular": "Google rejected hours"},
            }
        pushed: list[str] = []
        hours_arg = kwargs.get("hours") or {}
        for section in ("regular", "special", "more"):
            if hours_arg.get(section) is not None:
                pushed.append(f"hours.{section}")
        for key in (
            "name",
            "phone",
            "website",
            "description",
            "categories",
            "service_area",
            "attributes",
            "opening_date",
        ):
            if kwargs.get(key) is not None:
                pushed.append(key)
        return {"pushed": pushed, "skipped": {}}

    async def _fake_close(self):
        return None

    async def _fake_invalidate(channel, listing_id):
        return None

    async def _fake_status_snapshot(channel, listing_id, *, force=False):
        return {
            "sections": {
                "hours.regular": {"stage": "pending", "rejection_reason": None},
                "hours.special": {"stage": "accepted", "rejection_reason": None},
                "hours.more": {"stage": "accepted", "rejection_reason": None},
                "name": {"stage": "accepted", "rejection_reason": None},
                "description": {"stage": "pending", "rejection_reason": None},
                "website": {"stage": "accepted", "rejection_reason": None},
                "attributes": {"stage": "pending", "rejection_reason": None},
                "opening_date": {"stage": "accepted", "rejection_reason": None},
            },
            "current": {},
            "checked_at": "2026-12-17T10:00:05Z",
        }

    monkeypatch.setattr(
        "app.modules.channels.google_business.GoogleBusinessClient.push_profile",
        _fake_push_profile,
    )
    monkeypatch.setattr(
        "app.modules.channels.google_business.GoogleBusinessClient.close",
        _fake_close,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.invalidate_google_status",
        _fake_invalidate,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.google_status_snapshot",
        _fake_status_snapshot,
    )

    with _action_context(user_id):
        hours_out = await sayvors_request_hours_update(
            location_id="loc-1",
            regular={"Friday": "14:00-23:00"},
            special=[{"date": "2026-12-25", "hours": "closed", "reason": "Holiday"}],
            more=[{"type": "Delivery", "open": "10:00", "close": "22:00"}],
        )
        hours_id = hours_out.split("Request id: ")[1].split(" ")[0]
        details_out = await sayvors_request_location_details_update(
            location_id="loc-1",
            name="Test Burgers",
            description="Family burger spot.",
            website="https://test-burgers.example",
            attributes={"free wifi": True},
            opening_date="2020-01-15",
        )
        details_id = details_out.split("Request id: ")[1].split(" ")[0]

    row = await _decide_and_execute(hours_id)
    assert row.status == "executed", row.error
    hours_ref = row.result_ref
    assert set(hours_ref["google_pushed"]) == {
        "hours.regular",
        "hours.special",
        "hours.more",
    }
    assert hours_ref["pending_google_review"] == ["hours.regular"]
    assert hours_ref["accepted_by_google"] == ["hours.more", "hours.special"]
    assert "pending on Google review" in hours_ref["summary"]
    pushed_hours = fake_push_calls[0][1]["hours"]
    assert pushed_hours["regular"]["Friday"] == {
        "open": "14:00",
        "close": "23:00",
        "closed": False,
    }
    assert pushed_hours["regular"]["Monday"]["closed"] is True
    assert pushed_hours["special"][0]["date"] == "2026-12-25"
    assert pushed_hours["more"][0]["type"] == "Delivery"

    row = await _decide_and_execute(details_id)
    assert row.status == "executed", row.error
    details_ref = row.result_ref
    assert set(details_ref["google_pushed"]) == {
        "name",
        "description",
        "website",
        "attributes",
        "opening_date",
    }
    assert details_ref["pending_google_review"] == ["attributes", "description"]
    assert details_ref["accepted_by_google"] == ["name", "opening_date", "website"]
    assert "pending on Google review" in details_ref["summary"]
    async with factory() as session:
        from app.modules.locations.models import LocationProfile

        stored = (
            await session.execute(
                select(LocationProfile).where(
                    LocationProfile.user_id == user_id,
                    LocationProfile.listing_id == "loc-1",
                )
            )
        ).scalar_one()
        assert stored.hours["regular"]["Friday"]["open"] == "14:00"
        assert stored.description == "Family burger spot."
        assert stored.opening_date.isoformat() == "2020-01-15"

    # Every executed request has executing + executed events and cannot run twice.
    async with factory() as session:
        events = list(
            (await session.execute(select(McpApprovalEvent))).scalars().all()
        )
        event_actions = [event.action for event in events]
        assert event_actions.count("executed") == 10
        assert event_actions.count("executing") == 10
        again = await executor.execute_approved_request(
            session, request_id=requests["report_generate"], actor_user_id=user_id
        )
        assert again.status == "executed"
        assert again.execution_attempts == 1
    assert event_actions.count("executed") == 10

    # A legacy Phase 2 draft (execution_kind NULL) is never executed.
    async with factory() as session:
        legacy, _ = await approvals.create_request(
            session,
            tenant_id=user_id,
            kind="dm_reply",
            target={"channel_id": "ig-ch-1", "thread_id": "th-1"},
            payload={"text": "Legacy draft text"},
        )
        await approvals.decide_request(
            session, ctx=ctx, request_id=legacy.id, decision="approve"
        )
        legacy_id = legacy.id
    async with factory() as session:
        result = await executor.execute_approved_request(
            session, request_id=legacy_id, actor_user_id=user_id
        )
        assert result.status == "approved"
        assert result.execution_kind is None
        assert result.executed_at is None

    # Failure stays visible on the request and in events.
    with _action_context(user_id):
        out = await sayvors_request_mention_reply_publish(
            mention_id="xm-1", text="Will fail"
        )
        fail_id = out.split("Request id: ")[1].split(" ")[0]

    async def _boom(*args, **kwargs):
        raise ValueError("X monthly limit reached")

    monkeypatch.setattr(x_mentions, "send_reply", _boom)
    row = await _decide_and_execute(fail_id)
    assert row.status == "failed"
    assert "X monthly limit reached" in (row.error or "")
    async with factory() as session:
        failed_events = list(
            (
                await session.execute(
                    select(McpApprovalEvent).where(
                        McpApprovalEvent.request_id == fail_id,
                        McpApprovalEvent.action == "failed",
                    )
                )
            ).scalars().all()
        )
        assert len(failed_events) == 1
        assert "X monthly limit reached" in (failed_events[0].note or "")

    # A Google section rejection is recorded as a visible execution failure.
    skip_mode["enabled"] = True
    with _action_context(user_id):
        out = await sayvors_request_hours_update(
            location_id="loc-1", regular={"Saturday": "10:00-16:00"}
        )
        skip_id = out.split("Request id: ")[1].split(" ")[0]
    row = await _decide_and_execute(skip_id)
    assert row.status == "failed"
    assert "Google did not accept" in (row.error or "")
    assert "Google rejected hours" in (row.error or "")
    skip_mode["enabled"] = False


async def test_services_list_update_request_executor_and_failure(
    seeded, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.channels.models import BusinessService
    from app.modules.mcp_server import approvals, executor
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.actions import sayvors_request_services_update
    from app.modules.mcp_server.tools.locations import (
        sayvors_get_location_context,
        sayvors_list_services,
    )
    from app.modules.profile.models import TenantFacts

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    push_calls: list[str] = []
    push_result = {"pushed": True, "error": None, "skipped": []}
    google_sections = {
        "services": {
            "stage": "pending",
            "rejection_reason": None,
            "update_time": "2026-12-19T06:30:00Z",
        }
    }

    async with factory() as session:
        session.add_all(
            [
                BusinessService(
                    id="svc-delivery",
                    channel_id="loc-ch-1",
                    name="Delivery",
                    category="Custom",
                    description="Hot delivery",
                    is_offered=True,
                    source="custom",
                    declared=True,
                ),
                BusinessService(
                    id="svc-catalogue",
                    channel_id="loc-ch-1",
                    name="Data center management",
                    category="Google",
                    is_offered=True,
                    source="google",
                    declared=False,
                ),
            ]
        )
        await session.commit()

    async def _fake_push_services(db, channel):
        push_calls.append(channel.id)
        return dict(push_result)

    async def _fake_invalidate(channel, listing_id):
        return None

    async def _fake_google_status(db, tenant_id, listing_id, *, force=False):
        return {"sections": google_sections, "current": {}, "checked_at": None}

    monkeypatch.setattr(
        "app.modules.channels.google_services.push_services",
        _fake_push_services,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.invalidate_google_status",
        _fake_invalidate,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.get_google_status",
        _fake_google_status,
    )

    with _action_context(user_id):
        listed = await sayvors_list_services("loc-1")
        assert "Delivery" in listed and "svc-delivery" in listed
        assert "Data center management" not in listed
        suggested = await sayvors_list_services("loc-1", include_suggested=True)
        assert "Data center management" in suggested
        assert "Suggested Google catalogue" in suggested
        context = await sayvors_get_location_context("loc-1")
        assert "Offered: Delivery" in context
        assert "Data center management" not in context

        assert "services must be a list" in await sayvors_request_services_update(
            "loc-1", "Delivery"
        )
        assert "at most 100" in await sayvors_request_services_update(
            "loc-1", [f"Service {i}" for i in range(101)]
        )
        assert "duplicate name" in await sayvors_request_services_update(
            "loc-1", ["Delivery", "delivery"]
        )
        assert "name is required" in await sayvors_request_services_update(
            "loc-1", [{"name": " "}]
        )
        assert "unsupported fields" in await sayvors_request_services_update(
            "loc-1", [{"name": "X", "price": 10}]
        )
        assert "at most 250" in await sayvors_request_services_update(
            "loc-1", [{"name": "X", "description": "x" * 251}]
        )
        assert "must be true or false" in await sayvors_request_services_update(
            "loc-1", [{"name": "X", "is_offered": "maybe"}]
        )
        assert "No location" in await sayvors_request_services_update(
            "nope", ["Delivery"]
        )

        clear_req = await sayvors_request_services_update("loc-1", [])
        assert "Update services" in clear_req
        assert "removes every declared service" in clear_req

        req = await sayvors_request_services_update(
            "loc-1",
            [
                {
                    "name": "Catering",
                    "category": "Food",
                    "description": "Event catering",
                },
                {"name": "Data center management"},
            ],
            idempotency_key="svc-update-1",
        )
        assert "Update services" in req
        assert "Catering" in req and "Data center management" in req
        assert "remove: Delivery" in req
        assert "add: Catering" in req
        request_id = req.split("Request id: ")[1].split(" ")[0]
        replay = await sayvors_request_services_update(
            "loc-1",
            ["Delivery"],
            idempotency_key="svc-update-1",
        )
        assert "idempotent replay" in replay

    async with factory() as session:
        row = await session.get(McpApprovalRequest, request_id)
        assert row is not None
        assert row.kind == "services_update"
        assert row.execution_kind == "services_update"
        assert row.status == "pending"

    ctx = _Ctx(user_id, user_id)

    async def _decide_and_execute(target_id: str):
        async with factory() as session:
            decided = await approvals.decide_request(
                session, ctx=ctx, request_id=target_id, decision="approve"
            )
            assert decided.status == "queued"
        async with factory() as session:
            return await executor.execute_approved_request(
                session, request_id=target_id, actor_user_id=user_id
            )

    row = await _decide_and_execute(request_id)
    assert row.status == "executed", row.error
    ref = row.result_ref
    assert ref["services_declared"] == ["Catering", "Data center management"]
    assert ref["services_undeclared"] == ["Delivery"]
    assert ref["google_pushed"] is True
    assert ref["pending_google_review"] == ["services"]
    assert "pending on Google review (services)" in ref["summary"]
    assert push_calls == ["loc-ch-1"]

    async with factory() as session:
        rows = {
            row.name: row
            for row in (
                await session.execute(
                    select(BusinessService).where(
                        BusinessService.channel_id == "loc-ch-1"
                    )
                )
            ).scalars().all()
        }
        assert rows["Delivery"].declared is False
        assert rows["Delivery"].is_offered is False
        assert rows["Catering"].declared is True
        assert rows["Catering"].source == "custom"
        assert rows["Catering"].category == "Food"
        assert rows["Catering"].description == "Event catering"
        assert rows["Data center management"].declared is True
        assert rows["Data center management"].source == "google"
        assert rows["Data center management"].category == "Google"
        facts = (
            await session.execute(
                select(TenantFacts).where(TenantFacts.tenant_id == user_id)
            )
        ).scalar_one()
        offered = set((facts.facts or {}).get("services", {}).get("offered", []))
        assert {"Catering", "Data center management"} <= offered
        assert "Delivery" not in offered

    # Google refusal is visible as a failed execution and keeps local rows.
    push_result.update({"pushed": False, "error": "Google 403 serviceItems", "skipped": []})
    with _action_context(user_id):
        fail_req = await sayvors_request_services_update("loc-1", ["Catering"])
        fail_id = fail_req.split("Request id: ")[1].split(" ")[0]
    failed = await _decide_and_execute(fail_id)
    assert failed.status == "failed"
    assert "Saved in Sayvors, but Google service push failed" in (failed.error or "")
    assert "Google 403 serviceItems" in (failed.error or "")
    async with factory() as session:
        catering = (
            await session.execute(
                select(BusinessService).where(BusinessService.name == "Catering")
            )
        ).scalar_one()
        assert catering.declared is True


async def test_mcp_auto_pilot_setting_auto_approves_new_actions(
    seeded, user_id, monkeypatch, client
):
    from sqlalchemy import select

    from app.modules.channels.models import BusinessService
    from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
    from app.modules.mcp_server.tools.actions import sayvors_request_services_update

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    push_result = {"pushed": True, "error": None, "skipped": []}

    async def _fake_push_services(db, channel):
        return dict(push_result)

    async def _fake_invalidate(channel, listing_id):
        return None

    async def _fake_google_status(db, tenant_id, listing_id, *, force=False):
        return {
            "sections": {
                "services": {
                    "stage": "pending",
                    "rejection_reason": None,
                    "update_time": "2026-12-19T08:00:00Z",
                }
            },
            "current": {},
            "checked_at": None,
        }

    monkeypatch.setattr(
        "app.modules.channels.google_services.push_services",
        _fake_push_services,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.invalidate_google_status",
        _fake_invalidate,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.get_google_status",
        _fake_google_status,
    )

    # Default is off and visible through the settings API.
    out = client.get("/api/v1/mcp/settings")
    assert out.status_code == 200, out.text
    assert out.json() == {
        "auto_approve_actions": False,
        "auto_approve_features": [],
    }

    # Create an old pending request with Auto Pilot off.
    with _action_context(user_id):
        old = await sayvors_request_services_update(
            "loc-1", ["Auto Pilot Old"], idempotency_key="auto-old"
        )
    assert "Nothing has run yet" in old
    assert "Status: pending" in old
    old_id = old.split("Request id: ")[1].split(" ")[0]

    enabled = client.put(
        "/api/v1/mcp/settings", json={"auto_approve_actions": True}
    )
    assert enabled.status_code == 200, enabled.text
    enabled_body = enabled.json()
    assert enabled_body["auto_approve_actions"] is True
    assert len(enabled_body["auto_approve_features"]) == 10
    async with factory() as session:
        from app.modules.users.models import User

        owner = await session.get(User, user_id)
        assert owner is not None
        assert owner.mcp_settings == enabled_body

    # Existing pending requests are not retroactively auto-approved.
    with _action_context(user_id):
        replay = await sayvors_request_services_update(
            "loc-1", ["Auto Pilot Old"], idempotency_key="auto-old"
        )
    assert "idempotent replay" in replay
    assert "Status: pending" in replay

    # New request is auto-approved and queued for the background worker.
    with _action_context(user_id):
        auto = await sayvors_request_services_update("loc-1", ["AI Review Management"])
    assert "Status: queued" in auto
    assert "queued for background execution" in auto
    auto_id = auto.split("Request id: ")[1].split(" ")[0]
    await _run_mcp_execution_job(factory, user_id, auto_id)

    async with factory() as session:
        row = await session.get(McpApprovalRequest, auto_id)
        assert row is not None
        assert row.status == "executed"
        assert row.execution_kind == "services_update"
        assert row.result_ref["pending_google_review"] == ["services"]
        events = list(
            (
                await session.execute(
                    select(McpApprovalEvent)
                    .where(McpApprovalEvent.request_id == auto_id)
                    .order_by(McpApprovalEvent.created_at.asc())
                )
            ).scalars().all()
        )
        actions = [e.action for e in events]
        assert "created" in actions
        assert "auto_approved" in actions
        assert "queued" in actions
        assert "executing" in actions
        assert "executed" in actions
        assert next(e for e in events if e.action == "auto_approved").actor_kind == "autopilot"
        services = (
            await session.execute(
                select(BusinessService).where(
                    BusinessService.channel_id == "loc-ch-1",
                    BusinessService.name == "AI Review Management",
                )
            )
        ).scalars().all()
        assert len(services) == 1 and services[0].declared is True
        old_row = await session.get(McpApprovalRequest, old_id)
        assert old_row is not None and old_row.status == "pending"

    # A failed background execution is visible on the approval row as failed.
    push_result.update(
        {"pushed": False, "error": "Google refused serviceItems", "skipped": []}
    )
    with _action_context(user_id):
        failed = await sayvors_request_services_update("loc-1", ["Broken Service"])
    assert "Status: queued" in failed
    assert "queued for background execution" in failed
    failed_id = failed.split("Request id: ")[1].split(" ")[0]
    await _run_mcp_execution_job(factory, user_id, failed_id)
    async with factory() as session:
        failed_row = await session.get(McpApprovalRequest, failed_id)
        assert failed_row is not None and failed_row.status == "failed"
        assert "Google refused serviceItems" in (failed_row.error or "")

    # Turning Auto Pilot off restores approval-required behavior.
    off = client.put(
        "/api/v1/mcp/settings", json={"auto_approve_actions": False}
    )
    assert off.status_code == 200
    assert off.json() == {
        "auto_approve_actions": False,
        "auto_approve_features": [],
    }
    push_result.update({"pushed": True, "error": None, "skipped": []})
    with _action_context(user_id):
        pending = await sayvors_request_services_update("loc-1", ["Manual Service"])
    assert "Status: pending" in pending
    assert "Nothing has run yet" in pending

    # Selective Auto Pilot: only chosen feature areas run without approval.
    partial = client.put(
        "/api/v1/mcp/settings",
        json={
            "auto_approve_actions": False,
            "auto_approve_features": ["reports"],
        },
    )
    assert partial.status_code == 200, partial.text
    assert partial.json() == {
        "auto_approve_actions": False,
        "auto_approve_features": ["reports"],
    }
    with _action_context(user_id):
        gated = await sayvors_request_services_update("loc-1", ["Gated Service"])
    assert "Status: pending" in gated
    assert "Nothing has run yet" in gated
    profile_on = client.put(
        "/api/v1/mcp/settings",
        json={"auto_approve_features": ["google_profile"]},
    )
    assert profile_on.status_code == 200
    with _action_context(user_id):
        allowed = await sayvors_request_services_update("loc-1", ["Allowed Service"])
    assert "Status: queued" in allowed
    assert "queued for background execution" in allowed
    bad = client.put(
        "/api/v1/mcp/settings",
        json={"auto_approve_actions": False, "auto_approve_features": ["nope"]},
    )
    assert bad.status_code == 400


async def test_pending_approval_count_endpoint(
    seeded, user_id, monkeypatch, client
):
    from app.modules.mcp_server.tools.actions import sayvors_request_services_update

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    empty = client.get("/api/v1/mcp/approvals/pending-count")
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"pending": 0}

    with _action_context(user_id):
        await sayvors_request_services_update("loc-1", ["Pending Count Service"])
    counted = client.get("/api/v1/mcp/approvals/pending-count")
    assert counted.status_code == 200, counted.text
    assert counted.json() == {"pending": 1}


async def test_approval_endpoint_executes_action_and_reports_result(
    seeded, user_id, monkeypatch, client
):
    from sqlalchemy import select

    from app.modules.channels.meta.providers.base import MetaAPIError
    from app.modules.jobs.models import Job
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.actions import (
        sayvors_request_comment_reply_publish,
    )

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            return "provider-c-9"

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter",
        lambda provider: _Adapter(),
    )
    with _action_context(user_id):
        out = await sayvors_request_comment_reply_publish(
            comment_id="cm-1", text="Approved reply", idempotency_key="e2e-1"
        )
        request_id = out.split("Request id: ")[1].split(" ")[0]

    # The request is pending; listing shows it as executable.
    listed = client.get("/api/v1/mcp/approvals", params={"status": "pending"})
    assert listed.status_code == 200, listed.text
    item = next(i for i in listed.json()["items"] if i["id"] == request_id)
    assert item["will_execute"] is True
    assert item["execution_kind"] == "comment_reply_publish"

    decided = client.post(
        f"/api/v1/mcp/approvals/{request_id}/decision",
        json={"decision": "approve", "note": "Go ahead"},
    )
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["executed"] is False
    assert body["queued"] is True
    assert body["request"]["status"] == "queued"
    assert "queued" in body["message"].lower()

    # The Approved tab includes the full post-approval lifecycle, and the
    # explicit queued filter finds the fresh job waiting for the worker.
    queued_list = client.get(
        "/api/v1/mcp/approvals", params={"status": "queued"}
    )
    assert queued_list.status_code == 200, queued_list.text
    assert request_id in {i["id"] for i in queued_list.json()["items"]}
    decided_list = client.get(
        "/api/v1/mcp/approvals", params={"status": "decided"}
    )
    assert decided_list.status_code == 200, decided_list.text
    decided_item = next(
        i for i in decided_list.json()["items"] if i["id"] == request_id
    )
    assert decided_item["status"] == "queued"

    async with factory() as session:
        jobs = (
            await session.execute(
                select(Job).where(
                    Job.tenant_id == user_id,
                    Job.idempotency_key == f"mcp-exec:{request_id}",
                )
            )
        ).scalars().all()
        assert len(jobs) == 1
        assert jobs[0].job_type == "mcp.execute_action"
        assert jobs[0].status == "queued"
        assert jobs[0].payload["request_id"] == request_id

    # Repeated approve is idempotent, returns the queued request, and does not
    # enqueue a second job.
    again = client.post(
        f"/api/v1/mcp/approvals/{request_id}/decision",
        json={"decision": "approve"},
    )
    assert again.status_code == 200
    assert again.json()["request"]["status"] == "queued"
    assert again.json()["request"]["execution_attempts"] == 0

    # The jobs worker handler executes and records the result.
    await _run_mcp_execution_job(factory, user_id, request_id)
    async with factory() as session:
        done = await session.get(McpApprovalRequest, request_id)
        assert done is not None and done.status == "executed"
        assert done.result_ref["platform_comment_id"] == "provider-c-9"
        assert done.execution_attempts == 1
    after = client.post(
        f"/api/v1/mcp/approvals/{request_id}/decision",
        json={"decision": "approve"},
    )
    assert after.status_code == 200
    assert after.json()["executed"] is True
    assert after.json()["request"]["status"] == "executed"

    # A failing executor reports status failed with visible error, not a 500.
    class _FailAdapter:
        async def reply_to_comment(self, comment_id, token, message):
            raise MetaAPIError("provider down", 500, public="Provider unavailable")

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter",
        lambda provider: _FailAdapter(),
    )
    with _action_context(user_id):
        out = await sayvors_request_comment_reply_publish(
            comment_id="cm-1", text="Will fail", idempotency_key="e2e-2"
        )
        fail_id = out.split("Request id: ")[1].split(" ")[0]
    failed = client.post(
        f"/api/v1/mcp/approvals/{fail_id}/decision",
        json={"decision": "approve"},
    )
    assert failed.status_code == 200, failed.text
    failed_body = failed.json()
    assert failed_body["executed"] is False
    assert failed_body["queued"] is True
    assert failed_body["request"]["status"] == "queued"
    await _run_mcp_execution_job(factory, user_id, fail_id)
    async with factory() as session:
        failed_row = await session.get(McpApprovalRequest, fail_id)
        assert failed_row is not None
        assert failed_row.status == "failed"
        assert "Meta refused" in (failed_row.error or "")


async def test_approval_endpoint_reports_google_pending_status(
    seeded, user_id, monkeypatch, client
):
    from app.modules.mcp_server.tools.actions import sayvors_request_hours_update

    factory = _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)

    async def _fake_push_profile(self, location_id, **kwargs):
        return {"pushed": ["hours.regular"], "skipped": {}}

    async def _fake_close(self):
        return None

    async def _fake_invalidate(channel, listing_id):
        return None

    async def _fake_status_snapshot(channel, listing_id, *, force=False):
        return {
            "sections": {
                "hours.regular": {
                    "stage": "pending",
                    "rejection_reason": None,
                    "update_time": "2026-12-17T10:00:00Z",
                }
            },
            "current": {},
            "checked_at": "2026-12-17T10:00:05Z",
        }

    monkeypatch.setattr(
        "app.modules.channels.google_business.GoogleBusinessClient.push_profile",
        _fake_push_profile,
    )
    monkeypatch.setattr(
        "app.modules.channels.google_business.GoogleBusinessClient.close",
        _fake_close,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.invalidate_google_status",
        _fake_invalidate,
    )
    monkeypatch.setattr(
        "app.modules.locations.service.google_status_snapshot",
        _fake_status_snapshot,
    )

    with _action_context(user_id):
        out = await sayvors_request_hours_update(
            location_id="loc-1",
            regular={"Friday": "09:00-18:00"},
            idempotency_key="e2e-hours-1",
        )
        request_id = out.split("Request id: ")[1].split(" ")[0]

    decided = client.post(
        f"/api/v1/mcp/approvals/{request_id}/decision",
        json={"decision": "approve"},
    )
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["executed"] is False
    assert body["queued"] is True
    assert body["request"]["status"] == "queued"
    assert body["request"]["execution_kind"] == "hours_update"

    await _run_mcp_execution_job(factory, user_id, request_id)
    after = client.post(
        f"/api/v1/mcp/approvals/{request_id}/decision",
        json={"decision": "approve"},
    )
    assert after.status_code == 200, after.text
    completed = after.json()
    assert completed["executed"] is True
    assert completed["request"]["status"] == "executed"
    assert completed["request"]["result_ref"]["pending_google_review"] == [
        "hours.regular"
    ]
    assert "pending on Google review" in completed["message"]
    assert "hours.regular" in completed["message"]

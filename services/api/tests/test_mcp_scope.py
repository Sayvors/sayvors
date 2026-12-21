"""Location-scoped MCP credentials: API, auth context, tool/resource filters, executor."""
from __future__ import annotations

import base64
import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import settings

pytestmark = pytest.mark.asyncio

BASE_URL = lambda: settings.PUBLIC_API_URL.rstrip("/")


@contextmanager
def _scope_ctx(
    tenant: str,
    scope_ids: set[str] | None,
    *,
    scopes: set[str] | None = None,
    credential_kind: str = "pat",
    credential_id: str = "tok-scope-test",
):
    from app.modules.mcp_server import auth

    scopes = scopes or {
        "sayvors:read",
        "sayvors:draft",
        "sayvors:write",
        "sayvors:publish",
    }
    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(frozenset(scopes))
    channel_token = auth._current_channel_scope.set(
        frozenset(scope_ids) if scope_ids is not None else None
    )
    cred_token = auth._current_credential.set(
        auth.McpCredential(kind=credential_kind, credential_id=credential_id)
    )
    try:
        yield
    finally:
        auth._current_credential.reset(cred_token)
        auth._current_channel_scope.reset(channel_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)


async def _seed_channels(db, user_id: str, other_user_id: str):
    from app.modules.channels.models import Channel

    db.add_all(
        [
            Channel(
                id="ch-a",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="acct-a",
                display_name="Branch A",
                listing_key="loc-a",
                status="active",
                metadata_json=json.dumps(
                    {
                        "location_id": "loc-a",
                        "place_id": "place-a",
                        "rank_center": {"lat": 27.0, "lng": 49.65},
                        "country": "SA",
                    }
                ),
            ),
            Channel(
                id="ch-b",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="acct-b",
                display_name="Branch B",
                listing_key="loc-b",
                status="active",
                metadata_json=json.dumps(
                    {
                        "location_id": "loc-b",
                        "place_id": "place-b",
                        "country": "SA",
                    }
                ),
            ),
            Channel(
                id="ch-wa-a",
                user_id=user_id,
                platform="whatsapp",
                platform_user_id="wa-a",
                display_name="WhatsApp A",
                status="active",
            ),
            Channel(
                id="ch-wa-b",
                user_id=user_id,
                platform="whatsapp",
                platform_user_id="wa-b",
                display_name="WhatsApp B",
                status="active",
            ),
            Channel(
                id="ch-x",
                user_id=other_user_id,
                platform="google_reviews",
                platform_user_id="acct-x",
                display_name="Other Tenant Branch",
                listing_key="loc-x",
                status="active",
                metadata_json='{"location_id":"loc-x"}',
            ),
        ]
    )
    await db.commit()


async def _seed_scope_data(db, user_id: str, other_user_id: str):
    from app.modules.analytics.models import (
        LocationDailyMetric,
        ReviewInsight,
    )
    from app.modules.channels.models import (
        ChannelThread,
        Lead,
        ReviewReply,
    )
    from app.modules.guard.models import GuardChange
    from app.modules.local_rank.models import LocalRankRun
    from app.modules.profile.models import TenantFacts
    from app.modules.reports.models import LocationReport
    from app.modules.tickets.models import Ticket
    from app.modules.users.models import User

    now = datetime.now(UTC)
    await _seed_channels(db, user_id, other_user_id)
    db.add(
        User(
            id=user_id,
            email="scope-owner@example.com",
            first_name="Scope",
            last_name="Owner",
            password_hash="x",
            business_name="Scope Group",
        )
    )
    db.add(
        TenantFacts(
            tenant_id=user_id,
            facts={
                "business": {"name": "Scope Group", "type": "Cafe"},
                "contact": {
                    "phone": "+966500000000",
                    "websites": ["https://scope.example"],
                },
                "services": {"offered": ["coffee"], "not_offered": []},
                "team": [{"name": "Hidden Team", "role": "Staff"}],
                "locations": [
                    {
                        "listing_id": "loc-a",
                        "name": "Branch A",
                        "address": "Riyadh A",
                    },
                    {
                        "listing_id": "loc-b",
                        "name": "Branch B",
                        "address": "Riyadh B",
                    },
                ],
            },
            updated_at=now,
        )
    )
    db.add_all(
        [
            ReviewInsight(
                id="rev-a",
                user_id=user_id,
                channel_id="ch-a",
                review_id="google-rev-a",
                rating=2,
                review_text="Review A text",
                reviewer_name="Alice",
                sentiment="negative",
                topics=[{"name": "food"}],
                problems=[{"name": "slow"}],
                replied=False,
                created_at=now - timedelta(hours=1),
            ),
            ReviewInsight(
                id="rev-b",
                user_id=user_id,
                channel_id="ch-b",
                review_id="google-rev-b",
                rating=1,
                review_text="Review B secret",
                reviewer_name="Bob",
                sentiment="negative",
                topics=[{"name": "hidden"}],
                replied=False,
                created_at=now - timedelta(hours=1),
            ),
            ReviewReply(
                id="reply-a",
                channel_id="ch-a",
                review_id="google-rev-a",
                rating=2,
                review_text="Review A text",
                reviewer_name="Alice",
                reply_text="Thanks A",
                status="pending_approval",
            ),
            ReviewReply(
                id="reply-b",
                channel_id="ch-b",
                review_id="google-rev-b",
                rating=1,
                review_text="Review B secret",
                reviewer_name="Bob",
                reply_text="Thanks B",
                status="pending_approval",
            ),
            Ticket(
                id="ticket-a",
                tenant_id=user_id,
                channel_id="ch-a",
                source="manual",
                source_ref="scope-ref-a",
                subject="Ticket A",
                body="encrypted",
                severity="high",
                status="open",
                sla_due_at=now + timedelta(hours=3),
            ),
            Ticket(
                id="ticket-b",
                tenant_id=user_id,
                channel_id="ch-b",
                source="manual",
                source_ref="scope-ref-b",
                subject="Ticket B secret",
                body="encrypted",
                severity="high",
                status="open",
                sla_due_at=now + timedelta(hours=3),
            ),
            Ticket(
                id="ticket-null",
                tenant_id=user_id,
                channel_id=None,
                source="manual",
                source_ref="scope-ref-null",
                subject="No branch ticket",
                body="encrypted",
                severity="low",
                status="open",
                sla_due_at=now + timedelta(hours=3),
            ),
            LocalRankRun(
                id="rank-a",
                tenant_id=user_id,
                channel_id="ch-a",
                keyword="keyword a",
                grid_size=3,
                radius_m=1000,
                avg_rank=2.0,
                top3_share=0.5,
                found_share=0.75,
                points=[{"row": 0, "col": 0, "rank": 1, "found": True}],
                competitors=[],
                status="done",
                created_at=now,
            ),
            LocalRankRun(
                id="rank-b",
                tenant_id=user_id,
                channel_id="ch-b",
                keyword="keyword b secret",
                grid_size=3,
                radius_m=1000,
                avg_rank=9.0,
                top3_share=0.0,
                found_share=0.5,
                points=[],
                competitors=[],
                status="done",
                created_at=now,
            ),
            LocationReport(
                id="rep-a",
                tenant_id=user_id,
                channel_id="ch-a",
                month=date(2026, 12, 1),
                version=1,
                status="ready",
                size_bytes=100,
                metrics={"health": {"score": 80, "grade": "A"}},
                created_at=now,
            ),
            LocationReport(
                id="rep-b",
                tenant_id=user_id,
                channel_id="ch-b",
                month=date(2026, 12, 1),
                version=1,
                status="ready",
                size_bytes=100,
                metrics={"health": {"score": 10, "grade": "D"}},
                created_at=now,
            ),
            LocationReport(
                id="rep-all",
                tenant_id=user_id,
                channel_id="all-locations",
                month=date(2026, 12, 1),
                version=1,
                status="ready",
                size_bytes=100,
                metrics={},
                created_at=now,
            ),
            GuardChange(
                id="chg-a",
                tenant_id=user_id,
                channel_id="ch-a",
                location_id="loc-a",
                field="title",
                label="Title",
                old_value="Old A",
                new_value="New A",
                source="scheduled",
                detected_at=now,
            ),
            GuardChange(
                id="chg-b",
                tenant_id=user_id,
                channel_id="ch-b",
                location_id="loc-b",
                field="title",
                label="Title",
                old_value="Old B",
                new_value="New B",
                source="scheduled",
                detected_at=now,
            ),
            ChannelThread(
                id="thr-a",
                channel_id="ch-wa-a",
                contact_phone="+966500000001",
                contact_name="Customer A",
                unread_count=1,
                last_direction="inbound",
                last_message_preview="Hello A",
                last_message_at=now,
            ),
            ChannelThread(
                id="thr-b",
                channel_id="ch-wa-b",
                contact_phone="+966500000002",
                contact_name="Customer B secret",
                unread_count=1,
                last_direction="inbound",
                last_message_preview="Hello B",
                last_message_at=now,
            ),
            Lead(
                id="lead-a",
                tenant_id=user_id,
                channel_id="ch-wa-a",
                platform="whatsapp",
                contact_id="+966500000001",
                contact_name="Customer A",
                ticket_number=1,
                ticket_status="open",
                stage="new",
                category="retail",
                priority="normal",
                summary="Lead A",
                created_at=now,
            ),
            Lead(
                id="lead-b",
                tenant_id=user_id,
                channel_id="ch-wa-b",
                platform="whatsapp",
                contact_id="+966500000002",
                contact_name="Customer B secret",
                ticket_number=2,
                ticket_status="open",
                stage="new",
                category="retail",
                priority="normal",
                summary="Lead B secret",
                created_at=now,
            ),
            LocationDailyMetric(
                id="metric-a",
                user_id=user_id,
                channel_id="ch-a",
                date=now.date(),
                impressions_maps_desktop=10,
                impressions_maps_mobile=0,
                call_clicks=1,
                website_clicks=2,
                direction_requests=3,
                extra={"impressions_search": 4},
            ),
            LocationDailyMetric(
                id="metric-b",
                user_id=user_id,
                channel_id="ch-b",
                date=now.date(),
                impressions_maps_desktop=999,
                impressions_maps_mobile=0,
                call_clicks=0,
                website_clicks=0,
                direction_requests=0,
                extra={"impressions_search": 0},
            ),
        ]
    )
    await db.commit()


async def test_pat_channel_scope_validation_and_identity(
    client, db, user_id, other_user_id, monkeypatch
):
    from app.modules.mcp_server import auth

    _factory(db, monkeypatch)
    await _seed_channels(db, user_id, other_user_id)

    options = client.get("/api/v1/mcp/scope-options")
    assert options.status_code == 200, options.text
    ids = {row["id"] for row in options.json()["channels"]}
    assert {"ch-a", "ch-b"} <= ids
    assert "ch-x" not in ids

    default = client.post("/api/v1/mcp/tokens", json={"name": "All locations"})
    assert default.status_code == 201, default.text
    default_body = default.json()
    assert default_body["channel_scope"] == []
    default_identity = await auth.resolve_auth(default_body["token"])
    assert default_identity is not None and default_identity.channel_scope is None

    scoped = client.post(
        "/api/v1/mcp/tokens",
        json={
            "name": "Branch B",
            "channel_scope": ["ch-b", "ch-b"],
        },
    )
    assert scoped.status_code == 201, scoped.text
    scoped_body = scoped.json()
    assert scoped_body["channel_scope"] == ["ch-b"]
    identity = await auth.resolve_auth(scoped_body["token"])
    assert identity is not None
    assert identity.channel_scope == frozenset({"ch-b"})
    assert identity.credential_id == scoped_body["id"]

    listed = client.get("/api/v1/mcp/tokens")
    assert listed.status_code == 200
    by_name = {row["name"]: row for row in listed.json()}
    assert by_name["All locations"]["channel_scope"] == []
    assert by_name["Branch B"]["channel_scope"] == ["ch-b"]

    for bad_scope in (["ch-x"], ["missing-channel"]):
        rejected = client.post(
            "/api/v1/mcp/tokens",
            json={"name": "Bad scope", "channel_scope": bad_scope},
        )
        assert rejected.status_code == 400, rejected.text
        assert "Unknown or out-of-workspace" in rejected.json()["detail"]


async def test_scoped_pat_middleware_sets_channel_scope(
    client, db, user_id, other_user_id, monkeypatch
):
    from app.modules.mcp_server import auth

    _factory(db, monkeypatch)
    await _seed_channels(db, user_id, other_user_id)
    created = client.post(
        "/api/v1/mcp/tokens",
        json={"name": "Branch A", "channel_scope": ["ch-a"]},
    )
    assert created.status_code == 201, created.text
    raw = created.json()["token"]

    seen: dict = {}

    async def inner(scope, receive, send):
        seen["tenant"] = auth.current_tenant()
        seen["channel_scope"] = auth.current_channel_scope()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        seen.setdefault("messages", []).append(message)

    middleware = auth.McpAuthMiddleware(inner)
    await middleware(
        {
            "type": "http",
            "headers": [(b"authorization", f"Bearer {raw}".encode())],
        },
        None,
        send,
    )
    assert seen["tenant"] == user_id
    assert seen["channel_scope"] == frozenset({"ch-a"})
    assert seen["messages"][0]["status"] == 204


async def test_oauth_channel_scope_flow_and_refresh(
    client, db, user_id, other_user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.mcp_server import auth
    from app.modules.mcp_server.models import McpOAuthCode, McpOAuthConnection

    _factory(db, monkeypatch)
    await _seed_channels(db, user_id, other_user_id)

    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)
    reg = client.post(
        "/api/v1/mcp/oauth/register",
        json={
            "client_name": "Muse Scoped",
            "redirect_uris": ["http://localhost:9999/callback"],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert reg.status_code == 201, reg.text
    client_id = reg.json()["client_id"]

    verifier = "s" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "http://localhost:9999/callback",
        "state": "scope-state",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "sayvors:read",
        "resource": f"{BASE_URL()}/api/v1/mcp",
    }

    client.cookies.set("csrf_token", "test")
    client.headers["x-csrf-token"] = "test"
    info = client.get("/api/v1/mcp/oauth/authorize/info", params=params)
    assert info.status_code == 200, info.text
    channel_ids = {row["id"] for row in info.json()["channels"]}
    assert {"ch-a", "ch-b"} <= channel_ids
    assert "ch-x" not in channel_ids

    bad = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "allow", "channel_scope": ["ch-x"]},
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_request"

    decision = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "allow", "channel_scope": ["ch-b"]},
    )
    assert decision.status_code == 200, decision.text
    redirect = urlsplit(decision.json()["redirect_to"])
    code = parse_qs(redirect.query)["code"][0]
    code_row = (
        await db.execute(select(McpOAuthCode))
    ).scalars().first()
    assert code_row is not None and code_row.channel_scope == ["ch-b"]

    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)
    exchange = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://localhost:9999/callback",
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert exchange.status_code == 200, exchange.text
    tokens = exchange.json()
    identity = await auth.resolve_auth(tokens["access_token"])
    assert identity is not None
    assert identity.channel_scope == frozenset({"ch-b"})
    connection = (
        await db.execute(
            select(McpOAuthConnection).where(
                McpOAuthConnection.tenant_id == user_id
            )
        )
    ).scalar_one()
    assert connection.channel_scope == ["ch-b"]

    refreshed = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client_id,
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    refreshed_identity = await auth.resolve_auth(refreshed.json()["access_token"])
    assert refreshed_identity is not None
    assert refreshed_identity.channel_scope == frozenset({"ch-b"})

    client.cookies.set("csrf_token", "test")
    client.headers["x-csrf-token"] = "test"
    listed = client.get("/api/v1/mcp/oauth/connections")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["channel_scope"] == ["ch-b"]


async def test_scoped_context_filters_reads_and_blocks_wide_tools(
    db, user_id, other_user_id, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ResourceError, ToolError

    from app.modules.mcp_server import executor
    from app.modules.mcp_server.approvals import encode_payload
    from app.modules.mcp_server.models import McpApprovalRequest, McpToolCall
    from app.modules.mcp_server.tools.actions import (
        sayvors_cancel_draft,
        sayvors_open_ticket,
        sayvors_request_review_reply_publish,
    )
    from app.modules.mcp_server.tools.guard import (
        sayvors_acknowledge_guard_changes,
        sayvors_guard_performance_history,
        sayvors_guard_status,
        sayvors_list_guard_changes,
        sayvors_request_guard_restore,
    )
    from app.modules.mcp_server.tools.inbox import (
        sayvors_get_conversation,
        sayvors_inbox_summary,
        sayvors_list_conversations,
        sayvors_list_leads,
    )
    from app.modules.mcp_server.tools.insights import (
        sayvors_get_report,
        sayvors_google_performance,
    )
    from app.modules.mcp_server.tools.local_rank import (
        sayvors_list_local_rank_runs,
        sayvors_local_rank_latest,
        sayvors_request_local_rank_scan,
    )
    from app.modules.mcp_server.tools.locations import (
        sayvors_today_brief,
    )
    from app.modules.mcp_server.tools.overview import (
        sayvors_business_facts,
        sayvors_business_overview,
        sayvors_list_locations,
        sayvors_list_reports,
        sayvors_list_reviews,
        sayvors_list_tickets,
        sayvors_reviews_summary,
    )
    from app.modules.mcp_server.tools.reviews import (
        sayvors_get_review,
    )

    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    await _seed_scope_data(db, user_id, other_user_id)

    db.add_all(
        [
            McpApprovalRequest(
                id="req-a",
                tenant_id=user_id,
                kind="review_request",
                target={"channel_id": "ch-a"},
                payload_encrypted=encode_payload({"title": "A draft"}),
                status="pending",
                scope_required="sayvors:draft",
            ),
            McpApprovalRequest(
                id="req-b",
                tenant_id=user_id,
                kind="review_request",
                target={"channel_id": "ch-b"},
                payload_encrypted=encode_payload({"title": "B draft"}),
                status="pending",
                scope_required="sayvors:draft",
            ),
        ]
    )
    await db.commit()

    scoped = {"ch-a", "ch-wa-a"}
    with _scope_ctx(user_id, scoped):
        locations = await sayvors_list_locations()
        assert "Branch A" in locations and "ch-a" in locations
        assert "Branch B" not in locations and "ch-b" not in locations

        reviews = await sayvors_list_reviews()
        assert "Review A text" in reviews and "Review B secret" not in reviews
        summary = await sayvors_reviews_summary(days=30)
        assert "Reviews: 1" in summary and "Average rating: 2.00" in summary
        assert "not found" in await sayvors_get_review("rev-b")
        assert "No location" in await sayvors_reviews_summary(
            days=30, location_id="ch-b"
        )

        brief = await sayvors_today_brief(since_hours=24)
        assert "Ticket A" in brief and "Ticket B secret" not in brief
        assert "No branch ticket" not in brief

        tickets = await sayvors_list_tickets()
        assert "Ticket A" in tickets and "Ticket B secret" not in tickets
        assert "No branch ticket" not in tickets

        rank = await sayvors_local_rank_latest()
        assert "keyword a" in rank and "keyword b secret" not in rank
        runs = await sayvors_list_local_rank_runs()
        assert "rank-a" in runs and "rank-b" not in runs

        guard = await sayvors_guard_status()
        assert "Branch A" in guard and "Branch B" not in guard
        changes = await sayvors_list_guard_changes()
        assert "chg-a" in changes and "chg-b" not in changes
        assert "outside this MCP connection's location scope" in (
            await sayvors_guard_performance_history(location_id="ch-b")
        )
        assert "pass location_id" in await sayvors_guard_performance_history()
        perf = await sayvors_guard_performance_history(location_id="ch-a", days=7)
        assert "10 map views" in perf and "999" not in perf

        reports = await sayvors_list_reports()
        assert "rep-a" in reports
        assert "rep-b" not in reports and "rep-all" not in reports
        assert "not found" in await sayvors_get_report("rep-b")
        assert "not found" in await sayvors_get_report("rep-all")
        performance = await sayvors_google_performance(days=30)
        assert "10" in performance and "999" not in performance

        facts = await sayvors_business_facts()
        assert "Branch A" in facts and "Branch B" not in facts
        assert "Hidden Team" not in facts
        overview = await sayvors_business_overview()
        assert "Branch A" in overview and "Branch B" not in overview
        assert "Reviews (all time): 1" in overview

        inbox = await sayvors_inbox_summary(days=7)
        assert "WhatsApp A" in inbox and "WhatsApp B" not in inbox
        convs = await sayvors_list_conversations()
        assert "Customer A" in convs and "Customer B secret" not in convs
        assert "not found" in await sayvors_get_conversation(thread_id="thr-b")
        leads = await sayvors_list_leads()
        assert "Lead A" in leads and "Lead B secret" not in leads

        # The wrapper denies tools that return workspace-wide data.
        from app.modules.mcp_server.tools.locations import sayvors_list_team

        with pytest.raises(ToolError, match="Location-restricted MCP connection"):
            await sayvors_list_team()

        # Actions: cross-branch ids are not found; allowed request snapshots scope.
        assert "not found" in await sayvors_request_review_reply_publish("reply-b")
        assert "not found" in await sayvors_cancel_draft("req-b")
        assert "No channel" in await sayvors_open_ticket(
            channel_id="ch-b", subject="Bad ticket", idempotency_key="bad-ticket"
        )
        assert "provide channel_id" in await sayvors_open_ticket(
            subject="No branch", idempotency_key="no-branch-ticket"
        )
        assert "outside" in await sayvors_request_guard_restore(["chg-b"])
        ack_b = await sayvors_acknowledge_guard_changes(["chg-b"])
        assert "No unacknowledged" in ack_b
        ack_a = await sayvors_acknowledge_guard_changes(["chg-a"])
        assert "Acknowledged 1" in ack_a

        publish = await sayvors_request_review_reply_publish("reply-a")
        assert "Action request" in publish
        scan = await sayvors_request_local_rank_scan("ch-a", "keyword a", grid_size=3)
        assert "Action request" in scan

        # Resources intersect the same credential scope.
        from app.modules.mcp_server.server import mcp

        fact_resource = (await mcp.read_resource("sayvors://facts"))[0].content
        assert "Branch A" in fact_resource and "Branch B" not in fact_resource
        rank_resource = json.loads(
            (await mcp.read_resource("sayvors://rank-grid/latest"))[0].content
        )
        assert [item["id"] for item in rank_resource["items"]] == ["rank-a"]
        approvals_resource = json.loads(
            (await mcp.read_resource("sayvors://approvals"))[0].content
        )
        approval_ids = {item["id"] for item in approvals_resource["items"]}
        assert "req-a" in approval_ids and "req-b" not in approval_ids
        with pytest.raises(ResourceError):
            await mcp.read_resource("sayvors://guard/performance")

    # Audit row records the location_scope_denied policy.
    async with factory() as check_db:
        from sqlalchemy import select

        denied = (
            await check_db.execute(
                select(McpToolCall).where(
                    McpToolCall.tenant_id == user_id,
                    McpToolCall.error_code == "location_scope_denied",
                )
            )
        ).scalars().first()
        assert denied is not None
        requests = (
            await check_db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == user_id,
                    McpApprovalRequest.kind == "review_reply_publish",
                )
            )
        ).scalars().all()
        assert len(requests) == 1
        assert requests[0].requester_channel_scope == ["ch-a", "ch-wa-a"]

        # Executor re-checks the snapshotted scope even if the target changes.
        scan_row = (
            await check_db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == user_id,
                    McpApprovalRequest.kind == "local_rank_scan",
                )
            )
        ).scalars().first()
        assert scan_row is not None
        scan_row.target = {"channel_id": "ch-b"}
        scan_row.status = "approved"
        await check_db.commit()
        failed = await executor.execute_approved_request(
            check_db, request_id=scan_row.id
        )
        assert failed is not None and failed.status == "failed"
        assert "location scope" in (failed.error or "")

        # Guard acknowledgement did not touch branch B's change.
        from app.modules.guard.models import GuardChange

        change_b = await check_db.get(GuardChange, "chg-b")
        change_a = await check_db.get(GuardChange, "chg-a")
        assert change_b is not None and change_b.acknowledged_at is None
        assert change_a is not None and change_a.acknowledged_at is not None
        # Sanity: explicit location argument helper rejects out-of-scope.
        from app.modules.mcp_server.tools.common import resolve_google_channel

        with _scope_ctx(user_id, scoped):
            assert await resolve_google_channel(db, user_id, "ch-b") is None
            assert (await resolve_google_channel(db, user_id, "ch-a")).id == "ch-a"


async def test_scoped_connection_benchmarks_allowed_locations(
    db, user_id, other_user_id, monkeypatch
):
    """A location-scoped token can benchmark its allowed Google branch only."""
    from sqlalchemy import select

    from app.modules.analytics import competitors
    from app.modules.analytics.models import CompetitorChange, CompetitorSnapshot
    from app.modules.benchmark.models import BenchmarkPlace
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.tools.competitors import (
        sayvors_competitor_report,
        sayvors_list_competitor_changes,
        sayvors_request_competitor_refresh,
    )
    from app.modules.mcp_server.tools.insights import (
        sayvors_ai_visibility,
        sayvors_compare_benchmark,
    )

    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    await _seed_scope_data(db, user_id, other_user_id)
    now = datetime.now(UTC)
    db.add_all(
        [
            BenchmarkPlace(
                id="bp-scope",
                tenant_id=user_id,
                place_id="google-peer-scope",
                name="Saved Peer",
                rating=4.4,
                review_count=50,
                in_bench_set=True,
            ),
            CompetitorSnapshot(
                id="cs-scope",
                user_id=user_id,
                place_id="nearby-rival",
                name="Nearby Rival",
                category="Cafe",
                rating=4.5,
                review_count=100,
                query_radius_m=5000,
                query_category="Cafe",
                fetched_at=now,
                source="google_places",
            ),
            CompetitorChange(
                id="cc-scope",
                tenant_id=user_id,
                place_id="nearby-rival",
                competitor_name="Nearby Rival",
                field="rating",
                label="Rating",
                old_value=4.4,
                new_value=4.5,
                source="google_places",
                detected_at=now,
            ),
        ]
    )
    await db.commit()
    monkeypatch.setattr(competitors, "places_configured", lambda: True)

    with _scope_ctx(user_id, {"ch-a"}):
        bench = await sayvors_compare_benchmark()
        assert "Branch A" in bench and "Branch B" not in bench
        assert "Saved Peer" in bench
        assert "No location" in await sayvors_compare_benchmark("ch-b")

        report = await sayvors_competitor_report()
        assert "Nearby Rival" in report and "Pro feature" not in report

        changes = await sayvors_list_competitor_changes()
        assert "Nearby Rival" in changes and "Rating" in changes

        ai = await sayvors_ai_visibility("ch-a", days=30)
        assert "Branch A" in ai
        assert "No location" in await sayvors_ai_visibility("ch-b", days=30)

        refresh = await sayvors_request_competitor_refresh(
            idempotency_key="scope-refresh-a"
        )
        assert "Action request" in refresh

    # A token scoped to ch-b must not default to the older ch-a channel.
    with _scope_ctx(user_id, {"ch-b"}):
        refresh_b = await sayvors_request_competitor_refresh(
            idempotency_key="scope-refresh-b"
        )
        assert "Action request" in refresh_b
        assert "Branch A" not in await sayvors_compare_benchmark()

    # A social-only scope must not inherit workspace competitor datasets.
    with _scope_ctx(user_id, {"ch-wa-a"}):
        for message in (
            await sayvors_compare_benchmark(),
            await sayvors_competitor_report(),
            await sayvors_list_competitor_changes(),
        ):
            assert "No Google location is available in this connection's location scope." in message
        assert "No location" in await sayvors_ai_visibility("ch-a", days=30)

    async with factory() as check_db:
        rows = (
            await check_db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == user_id,
                    McpApprovalRequest.kind == "competitor_refresh",
                )
            )
        ).scalars().all()
        assert {row.target["channel_id"] for row in rows} == {"ch-a", "ch-b"}

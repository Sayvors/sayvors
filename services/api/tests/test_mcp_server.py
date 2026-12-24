"""The Sayvors MCP connector: bearer gate, read-only catalog, tenant scoping."""
import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio


async def _token(db, user_id: str) -> str:
    from app.modules.mcp_server.auth import new_token
    from app.modules.mcp_server.models import McpToken

    raw, prefix, digest = new_token()
    db.add(McpToken(
        id="tok-1", tenant_id=user_id, name="Test client",
        prefix=prefix, token_hash=digest,
    ))
    await db.commit()
    return raw


async def test_without_a_token_it_is_401(client):
    res = client.post(
        "/api/v1/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )

    assert res.status_code == 401
    assert res.headers.get("www-authenticate", "").startswith("Bearer")


async def test_mcp_endpoint_is_csrf_exempt_but_token_api_is_not(
    client, db, user_id, monkeypatch,
):
    """External MCP clients have no CSRF cookie/header; token management does."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.mcp_server import auth

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    raw = await _token(db, user_id)
    # PATs remain valid alongside OAuth access tokens.
    assert await auth.resolve_token(raw) == user_id
    client.headers.pop("x-csrf-token", None)
    client.cookies.clear()
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}

    # Without trailing slash: no 307, no 403 CSRF rejection — auth answers 401.
    res = client.post("/api/v1/mcp", json=body, follow_redirects=False)
    assert res.status_code == 401, res.text
    assert res.history == []

    # The browser token API under the same prefix is still CSRF-protected.
    tokens = client.post("/api/v1/mcp/tokens", json={"name": "X"})
    assert tokens.status_code == 403


async def test_a_revoked_token_is_refused(client, db, user_id, monkeypatch):
    from datetime import datetime, timezone

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    raw = await _token(db, user_id)
    from app.modules.mcp_server.models import McpToken

    row = await db.get(McpToken, "tok-1")
    row.revoked_at = datetime.now(timezone.utc)
    await db.commit()

    res = client.post(
        "/api/v1/mcp/",
        headers={"Authorization": f"Bearer {raw}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )

    assert res.status_code == 401


async def test_the_catalog_keeps_scope_classes_and_risk_annotations():
    """Read tools cannot mutate; draft/write/publish tools are annotated."""
    from app.modules.mcp_server.server import mcp

    tools = await mcp.list_tools()
    names = {getattr(t, "name", str(t)) for t in tools}

    assert {
        "sayvors_business_overview",
        "sayvors_business_facts",
        "sayvors_list_locations",
        "sayvors_list_reviews",
        "sayvors_reviews_summary",
        "sayvors_list_tickets",
        "sayvors_list_reports",
    } <= names
    # Action tools exist only as drafts, low-risk ticket writes and
    # approval-gated request tools; no direct external-publish tool exists.
    assert "sayvors_open_ticket" in names
    assert "sayvors_request_review_reply_publish" in names
    assert "sayvors_request_hours_update" in names
    assert "sayvors_request_location_details_update" in names
    assert "sayvors_list_services" in names
    assert "sayvors_request_services_update" in names
    assert not any(
        name.startswith("sayvors_publish_") or name.startswith("sayvors_send_")
        for name in names
    )
    for tool in tools:
        description = getattr(tool, "description", "") or ""
        assert description.strip(), f"{getattr(tool, 'name', tool)} has no description"
        annotations = getattr(tool, "annotations", None)
        assert annotations is not None, tool.name
        if "sayvors_draft_" in tool.name:
            assert annotations.read_only_hint is False
            assert annotations.destructive_hint is False
        elif "sayvors_request_" in tool.name or tool.name == "sayvors_trigger_report":
            assert annotations.read_only_hint is False
            assert annotations.destructive_hint is True
            assert annotations.open_world_hint is True
        elif tool.name in {
            "sayvors_open_ticket",
            "sayvors_assign_ticket",
            "sayvors_resolve_ticket",
            "sayvors_cancel_draft",
            "sayvors_monitor_location",
            "sayvors_check_guard_now",
            "sayvors_acknowledge_guard_changes",
            "sayvors_run_guard_brand_scan",
            "sayvors_update_guard_alert_status",
            "sayvors_whitelist_guard_alert",
            "sayvors_update_guard_brand_profile",
            "sayvors_add_guard_brand_keyword",
            "sayvors_remove_guard_brand_keyword",
        }:
            assert annotations.read_only_hint is False
            assert annotations.destructive_hint is True
        else:
            assert annotations.read_only_hint is True, tool.name
            assert annotations.destructive_hint is not True, tool.name


async def test_a_tool_reads_only_its_tenant(db, user_id, other_user_id, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.channels.models import Channel
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.server import sayvors_list_locations

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    db.add_all([
        Channel(id="mcp-own", user_id=user_id, platform="google_reviews", platform_user_id="a", listing_key="mcp-own", status="active", display_name="Mine"),
        Channel(id="mcp-other", user_id=other_user_id, platform="google_reviews", platform_user_id="b", listing_key="mcp-other", status="active", display_name="Theirs"),
    ])
    await db.commit()

    token = auth._current_tenant.set(user_id)
    try:
        out = await sayvors_list_locations()
    finally:
        auth._current_tenant.reset(token)

    assert "Mine" in out
    assert "Theirs" not in out


async def test_a_tool_without_a_tenant_context_is_refused():
    from app.modules.mcp_server.server import sayvors_list_locations

    with pytest.raises(RuntimeError):
        await sayvors_list_locations()


async def test_the_token_api_shows_the_value_once(client):
    created = client.post("/api/v1/mcp/tokens", json={"name": "ChatGPT"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["token"].startswith("svm_")
    assert body["mcp_url"].endswith("/api/v1/mcp")

    listed = client.get("/api/v1/mcp/tokens")
    assert listed.status_code == 200
    row = listed.json()[0]
    assert "token" not in row  # never again
    assert row["prefix"] == body["token"][:12]

    assert client.delete(f"/api/v1/mcp/tokens/{body['id']}").status_code == 204
    again = client.get("/api/v1/mcp/tokens").json()[0]
    assert again["revoked_at"] is not None


async def test_every_mcp_tool_runs_against_real_tables(
    db, user_id, monkeypatch,
):
    """Each tool is exercised against seeded rows.

    Regression guard for the Muse test run where `sayvors_business_facts`
    raised ImportError at call time: the catalog test alone only listed names.
    """
    from datetime import date, datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import Channel
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.server import (
        sayvors_business_facts,
        sayvors_business_overview,
        sayvors_list_locations,
        sayvors_list_reports,
        sayvors_list_reviews,
        sayvors_list_tickets,
        sayvors_reviews_summary,
    )
    from app.modules.profile.models import TenantFacts
    from app.modules.reports.models import LocationReport
    from app.modules.tickets.models import Ticket
    from app.modules.users.models import User

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    db.add(User(
        id=user_id, email="mcp@example.com", first_name="M", last_name="C",
        password_hash="x",
    ))
    db.add(Channel(
        id="mcp-loc-1", user_id=user_id, platform="google_reviews",
        platform_user_id="acct-1", listing_key="loc-1", status="active",
        display_name="Main Branch",
        metadata_json='{"location_id": "loc-1"}',
    ))
    db.add(ReviewInsight(
        id="mcp-review-1", user_id=user_id, channel_id="mcp-loc-1",
        review_id="accounts/1/locations/loc-1/reviews/r1", rating=2,
        review_text="Cold food", reviewer_name="Sara", sentiment="negative",
        topics=[{"name": "food", "sentiment": "negative"}], replied=False,
    ))
    db.add(Ticket(
        id="mcp-ticket-1", tenant_id=user_id, channel_id="mcp-loc-1",
        source="review", source_ref="r1", subject="Cold order",
        body="encrypted", severity="high", status="open",
        sla_due_at=datetime.now(timezone.utc) + timedelta(hours=1),
    ))
    db.add(LocationReport(
        id="mcp-report-1", tenant_id=user_id, channel_id="all-locations",
        month=date(2026, 12, 1), version=1, status="ready", size_bytes=2048,
    ))
    db.add(TenantFacts(
        tenant_id=user_id,
        facts={
            "business": {"name": "Test Burgers", "type": "restaurant"},
            "services": {"offered": ["delivery"], "not_offered": []},
        },
        updated_at=datetime.now(timezone.utc),
    ))
    await db.commit()

    token = auth._current_tenant.set(user_id)
    try:
        overview = await sayvors_business_overview()
        assert "Test Burgers" in overview
        assert "Reviews (all time): 1" in overview
        assert "Average rating: 2.00 / 5" in overview
        assert "Open tickets: 1 (0 overdue)" in overview
        assert "| Main Branch | 1 | 2.00 / 5 | 1 |" in overview
        facts = await sayvors_business_facts()
        assert "Test Burgers" in facts
        services = await sayvors_business_facts(topic="services")
        assert "delivery" in services
        locations = await sayvors_list_locations()
        assert "loc-1" in locations and "Main Branch" in locations
        reviews = await sayvors_list_reviews(location_id="loc-1", max_rating=2)
        assert "Cold food" in reviews and "Sara" in reviews
        summary = await sayvors_reviews_summary(days=30)
        assert "Reviews: 1" in summary and "Average rating: 2.00" in summary
        tickets = await sayvors_list_tickets()
        assert "Cold order" in tickets and "high" in tickets
        reports = await sayvors_list_reports()
        assert "2026-12" in reports and "All locations" in reports
    finally:
        auth._current_tenant.reset(token)

"""MCP Apps interactive widgets: catalog metadata, HTML resources and structured results."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest

pytestmark = pytest.mark.asyncio


@contextmanager
def _mcp_ctx(tenant: str, scopes: set[str] | None = None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scope_token = auth._current_scopes.set(
        frozenset(scopes) if scopes is not None else None
    )
    try:
        yield
    finally:
        auth._current_scopes.reset(scope_token)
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


async def _seed(db, user_id: str):
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import Channel
    from app.modules.local_rank.models import LocalRankRun
    from app.modules.reports.models import LocationReport
    from app.modules.tickets.models import Ticket
    from app.modules.users.models import User

    now = datetime.now(UTC)
    db.add(
        User(
            id=user_id,
            email="widgets@example.com",
            first_name="Widget",
            last_name="Owner",
            password_hash="x",
            business_name="Widget Cafe",
        )
    )
    db.add(
        Channel(
            id="apps-loc",
            user_id=user_id,
            platform="google_reviews",
            platform_user_id="apps-acct",
            listing_key="loc-apps",
            display_name="Main Branch",
            status="active",
            metadata_json=json.dumps({"location_id": "loc-apps"}),
        )
    )
    db.add_all(
        [
            ReviewInsight(
                id="apps-rev-1",
                user_id=user_id,
                channel_id="apps-loc",
                review_id="apps-review-1",
                rating=5,
                review_text="Great coffee and fast service.",
                reviewer_name="Sara",
                sentiment="positive",
                topics=[{"name": "coffee"}],
                replied=True,
                created_at=now - timedelta(hours=25),
            ),
            ReviewInsight(
                id="apps-rev-2",
                user_id=user_id,
                channel_id="apps-loc",
                review_id="apps-review-2",
                rating=2,
                review_text="Slow service on Friday.",
                reviewer_name="Omar",
                sentiment="negative",
                topics=[{"name": "service"}],
                problems=[{"name": "slow service"}],
                replied=False,
                created_at=now - timedelta(days=2),
            ),
            Ticket(
                id="apps-ticket-1",
                tenant_id=user_id,
                channel_id="apps-loc",
                source="review",
                source_ref="apps-review-2",
                subject="Cold order complaint",
                body="encrypted",
                severity="high",
                status="open",
                sla_due_at=now + timedelta(hours=3),
            ),
            LocalRankRun(
                id="apps-rank-1",
                tenant_id=user_id,
                channel_id="apps-loc",
                keyword="coffee near me",
                grid_size=3,
                radius_m=1500,
                avg_rank=3.2,
                top3_share=0.5,
                found_share=0.75,
                points=[
                    {"row": 0, "col": 0, "rank": 1, "found": True},
                    {"row": 0, "col": 1, "rank": 4, "found": True},
                    {"row": 1, "col": 0, "rank": None, "found": False},
                    {"row": 1, "col": 1, "found": False, "error": "lookup failed"},
                ],
                competitors=[
                    {"place_id": "p-rival", "name": "Cafe Rival"},
                ],
                source="places",
                status="done",
                cost_requests=9,
                created_at=now,
            ),
            LocationReport(
                id="apps-report-1",
                tenant_id=user_id,
                channel_id="apps-loc",
                month=date(2026, 12, 1),
                version=2,
                status="ready",
                size_bytes=4096,
                metrics={
                    "branch": {"name": "Main Branch"},
                    "health": {"score": 78, "grade": "B"},
                    "reviews": {
                        "count": 2,
                        "avg_rating": 3.5,
                        "reply_rate_pct": 50,
                    },
                    "tickets": {"opened": 1},
                    "next_steps": [{"fix": "Add weekend hours"}],
                },
                created_at=now,
            ),
        ]
    )
    await db.commit()


async def test_mcp_apps_catalog_and_html_resources():
    from app.modules.mcp_server.server import mcp
    from app.modules.mcp_server.widgets import WIDGET_RESOURCE_BY_TOOL, WIDGET_URIS

    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert len(tools) == 114
    for name, uri in WIDGET_RESOURCE_BY_TOOL.items():
        meta = (tools[name].meta or {}).get("ui") or {}
        assert meta["resourceUri"] == uri
        assert meta["visibility"] == ["model", "app"]
        assert tools[name].output_schema is None

    resources = {str(resource.uri): resource for resource in await mcp.list_resources()}
    for uri in WIDGET_URIS:
        resource = resources[uri]
        assert resource.mime_type == "text/html;profile=mcp-app"
        assert resource.meta["ui"]["prefersBorder"] is True
        contents = await mcp.read_resource(uri)
        html = contents[0].content
        assert contents[0].mime_type == "text/html;profile=mcp-app"
        assert html.startswith("<!DOCTYPE html>")
        assert "SayvorsWidget" in html
        assert "ui/initialize" in html
        assert "ui/notifications/tool-result" in html

    rank_html = (await mcp.read_resource("ui://sayvors/rank-grid.html"))[0].content
    assert "heat-grid" in rank_html and "Top-3 share" in rank_html
    review_html = (await mcp.read_resource("ui://sayvors/review-sentiment.html"))[0].content
    assert "Sentiment split" in review_html and "Recurring topics" in review_html
    report_html = (await mcp.read_resource("ui://sayvors/report-snapshot.html"))[0].content
    assert "Stored snapshot" in report_html and "Next steps" in report_html
    assert "io.modelcontextprotocol/ui" in mcp._lowlevel_server.extensions


async def test_mcp_apps_tools_return_text_and_structured_content(
    db, user_id, monkeypatch
):
    from mcp.types import CallToolResult

    from app.modules.mcp_server.server import mcp
    from app.modules.mcp_server.tools.locations import sayvors_today_brief

    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    await _seed(db, user_id)

    with _mcp_ctx(user_id, {"sayvors:read"}):
        direct = await sayvors_today_brief()
        assert isinstance(direct, str)
        assert "Today brief" in direct
        assert isinstance(getattr(direct, "structured_content", None), dict)

        async def call(name: str, arguments: dict):
            result = await mcp.call_tool(name, arguments)
            assert isinstance(result, CallToolResult)
            assert result.is_error is False
            assert result.content[0].text
            assert isinstance(result.structured_content, dict)
            json.dumps(result.structured_content)
            return result

        brief = await call("sayvors_today_brief", {"since_hours": 72})
        brief_data = brief.structured_content
        assert brief_data["reviews"]["new"] == 2
        assert brief_data["reviews"]["avg_rating"] == 3.5
        assert brief_data["reviews"]["low_unreplied"] == 1
        assert brief_data["reviews"]["low_unreplied_items"][0]["reviewer"] == "Omar"
        assert brief_data["tickets"]["open"] == 1
        assert brief_data["tickets"]["items"][0]["subject"] == "Cold order complaint"
        assert brief_data["links"]["reviews"].endswith("/dashboard/reviews")

        rank = await call("sayvors_local_rank_latest", {"location_id": "apps-loc"})
        assert "Local rank grid" in rank.content[0].text
        rank_data = rank.structured_content
        assert rank_data["location"] == "Main Branch"
        assert rank_data["keyword"] == "coffee near me"
        assert rank_data["grid_size"] == 3
        assert rank_data["avg_rank"] == 3.2
        assert rank_data["top3_share"] == 50.0
        assert rank_data["found_share"] == 75.0
        assert rank_data["competitors"] == ["Cafe Rival"]
        assert {p["row"]: p for p in rank_data["points"]}[1]["error"] is True
        assert len(rank_data["points"]) == 4

        reviews = await call("sayvors_reviews_summary", {"days": 30})
        assert "Reviews: 2" in reviews.content[0].text
        reviews_data = reviews.structured_content
        assert reviews_data["total"] == 2
        assert reviews_data["average_rating"] == 3.5
        assert reviews_data["replied"] == 1
        assert reviews_data["reply_rate_pct"] == 50
        assert reviews_data["sentiment"] == {
            "positive": 1,
            "neutral": 0,
            "negative": 1,
        }
        assert reviews_data["topics"][0] in (
            {"name": "coffee", "count": 1},
            {"name": "service", "count": 1},
        )
        assert reviews_data["problems"] == [{"name": "slow service", "count": 1}]
        assert reviews_data["prior"] is None

        empty_reviews = await call("sayvors_reviews_summary", {"days": 1})
        assert empty_reviews.structured_content["empty"] is True
        assert empty_reviews.structured_content["total"] == 0
        assert "No reviews" in empty_reviews.content[0].text
        no_location = await call(
            "sayvors_reviews_summary", {"days": 30, "location_id": "missing"}
        )
        assert "No location" in no_location.content[0].text
        assert no_location.structured_content["reason"] == "no_location"

        report = await call("sayvors_get_report", {"report_id": "apps-report-1"})
        assert "Monthly report — 2026-12" in report.content[0].text
        report_data = report.structured_content
        assert report_data["month"] == "2026-12"
        assert report_data["version"] == 2
        assert report_data["branch"] == "Main Branch"
        assert report_data["health"] == {"score": 78, "grade": "B"}
        assert report_data["reviews"]["count"] == 2
        assert report_data["reviews"]["avg_rating"] == 3.5
        labels = [block["label"] for block in report_data["blocks"]]
        assert {"Profile health", "Reviews", "Tickets"} <= set(labels)
        assert report_data["next_steps"] == ["Add weekend hours"]
        assert report_data["links"]["dashboard"].endswith("/dashboard/reports")
        missing_report = await call("sayvors_get_report", {"report_id": "missing"})
        assert "not found" in missing_report.content[0].text
        assert missing_report.structured_content["empty"] is True


async def test_mcp_apps_http_wire_shape(db, user_id, monkeypatch):
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.main import app
    from app.modules.mcp_server.auth import new_token
    from app.modules.mcp_server.models import McpToken
    from app.modules.mcp_server.server import session_lifespan

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    _allow_rate_limit(monkeypatch)
    await _seed(db, user_id)
    raw, prefix, digest = new_token()
    db.add(
        McpToken(
            id="tok-apps-http",
            tenant_id=user_id,
            name="Widgets test",
            prefix=prefix,
            token_hash=digest,
        )
    )
    await db.commit()
    headers = {
        "Authorization": f"Bearer {raw}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with session_lifespan():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:

            async def rpc(method: str, params: dict | None = None, req_id: int = 1):
                res = await client.post(
                    "/api/v1/mcp/",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": method,
                        "params": params or {},
                    },
                )
                assert res.status_code == 200, res.text
                return res.json()

            init = await rpc(
                "initialize",
                {
                    "protocolVersion": "2026-01-26",
                    "capabilities": {
                        "extensions": {
                            "io.modelcontextprotocol/ui": {
                                "mimeTypes": ["text/html;profile=mcp-app"]
                            }
                        }
                    },
                    "clientInfo": {"name": "widgets-test", "version": "1.0.0"},
                },
                req_id=1,
            )
            assert init["result"]["serverInfo"]["name"] == "sayvors_mcp"
            from app.modules.mcp_server.server import mcp

            # The installed SDK sieves legacy handshake capabilities, while the
            # extension remains advertised on the live server capability model
            # (used by modern discovery and by the server itself).
            self_extensions = mcp._lowlevel_server.create_initialization_options()
            assert "io.modelcontextprotocol/ui" in self_extensions.capabilities.extensions

            listed = await rpc("tools/list", {}, req_id=2)
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            ui_meta = tools["sayvors_reviews_summary"]["_meta"]["ui"]
            assert ui_meta["resourceUri"] == "ui://sayvors/review-sentiment.html"

            resources = await rpc("resources/list", {}, req_id=3)
            uris = {item["uri"] for item in resources["result"]["resources"]}
            assert "ui://sayvors/today-brief.html" in uris
            read = await rpc(
                "resources/read",
                {"uri": "ui://sayvors/today-brief.html"},
                req_id=4,
            )
            item = read["result"]["contents"][0]
            assert item["mimeType"] == "text/html;profile=mcp-app"
            assert "SayvorsWidget" in item["text"]

            called = await rpc(
                "tools/call",
                {"name": "sayvors_reviews_summary", "arguments": {"days": 30}},
                req_id=5,
            )
            result = called["result"]
            assert result["content"][0]["type"] == "text"
            assert "Reviews: 2" in result["content"][0]["text"]
            structured = result["structuredContent"]
            assert structured["total"] == 2
            assert structured["average_rating"] == 3.5
            assert structured["links"]["dashboard"].endswith("/dashboard/reviews")

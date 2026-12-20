"""MCP prompts, resources, public llms.txt/docs and workflow skills."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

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


async def test_mcp_prompts_catalog_and_render():
    from app.modules.mcp_server.server import mcp
    from app.modules.mcp_server.prompts import PROMPT_NAMES

    prompts = await mcp.list_prompts()
    names = {prompt.name for prompt in prompts}
    assert set(PROMPT_NAMES) <= names
    for prompt in prompts:
        assert (prompt.description or "").strip(), prompt.name

    weekly = await mcp.get_prompt("weekly_business_review", {})
    text = weekly.messages[0].content.text
    assert "sayvors_business_overview" in text
    assert "sayvors_today_brief" in text
    assert "/dashboard" in text

    reply = await mcp.get_prompt(
        "draft_review_reply", {"review_id": "review-123"}
    )
    assert "review-123" in reply.messages[0].content.text
    assert "sayvors_draft_review_reply" in reply.messages[0].content.text


async def test_mcp_resources_links_and_skills(monkeypatch):
    from mcp.server.mcpserver.exceptions import ResourceError

    from app.config import settings
    from app.modules.mcp_server.server import mcp

    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.example")
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "https://api.example")

    resources = await mcp.list_resources()
    uris = {str(resource.uri) for resource in resources}
    assert {
        "sayvors://facts",
        "sayvors://locations",
        "sayvors://today-brief",
        "sayvors://approvals",
        "sayvors://rank-grid/latest",
        "sayvors://guard/changes",
        "sayvors://links",
        "sayvors://skills",
    } <= uris
    templates = await mcp.list_resource_templates()
    assert any(
        str(template.uri_template) == "sayvors://skills/{slug}"
        for template in templates
    )

    with _mcp_ctx("tenant-resource-test", {"sayvors:read"}):
        links_raw = (await mcp.read_resource("sayvors://links"))[0].content
        links = json.loads(links_raw)
        assert links["dashboard"] == "https://app.example/dashboard"
        assert links["settings_connections"] == (
            "https://app.example/dashboard/settings#mcp-connections"
        )
        assert links["mcp_docs"] == "https://api.example/api/v1/mcp/docs"
        assert links["llms_txt"] == "https://api.example/llms.txt"

        index = (await mcp.read_resource("sayvors://skills"))[0].content
        assert "weekly_business_review" in index
        skill = (
            await mcp.read_resource("sayvors://skills/weekly_business_review")
        )[0].content
        assert "name: weekly_business_review" in skill
        assert "sayvors_business_overview" in skill
        with pytest.raises(ResourceError):
            await mcp.read_resource("sayvors://skills/not-a-real-skill")

    # A token without sayvors:read is refused even for static resources.
    with _mcp_ctx("tenant-resource-test", {"sayvors:publish"}):
        with pytest.raises(ResourceError):
            await mcp.read_resource("sayvors://links")


async def test_mcp_resources_are_tenant_scoped(
    db, user_id, other_user_id, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.analytics.models import LocationDailyMetric
    from app.modules.channels.models import Channel
    from app.modules.local_rank.models import LocalRankRun
    from app.modules.mcp_server.approvals import encode_payload
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server.server import mcp
    from app.modules.profile.models import TenantFacts
    from app.modules.users.models import User

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            User(
                id=user_id,
                email="mcp-resource@example.com",
                first_name="M",
                last_name="C",
                password_hash="x",
            ),
            User(
                id=other_user_id,
                email="mcp-resource-other@example.com",
                first_name="O",
                last_name="C",
                password_hash="x",
            ),
            Channel(
                id="res-loc-1",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="acct-1",
                listing_key="res-loc-1",
                status="active",
                display_name="Main Branch",
                metadata_json='{"location_id": "res-loc-1"}',
            ),
            Channel(
                id="res-loc-other",
                user_id=other_user_id,
                platform="google_reviews",
                platform_user_id="acct-2",
                listing_key="res-loc-other",
                status="active",
                display_name="Hidden Branch",
                metadata_json='{"location_id": "res-loc-other"}',
            ),
            TenantFacts(
                tenant_id=user_id,
                facts={
                    "business": {"name": "Test Burgers", "type": "restaurant"},
                    "services": {"offered": ["delivery"], "not_offered": []},
                },
                updated_at=now,
            ),
            McpApprovalRequest(
                id="res-approval-own",
                tenant_id=user_id,
                kind="dm_reply",
                target={},
                payload_encrypted=encode_payload({"title": "Reply to Sara"}),
                status="pending",
                created_at=now,
            ),
            McpApprovalRequest(
                id="res-approval-other",
                tenant_id=other_user_id,
                kind="dm_reply",
                target={},
                payload_encrypted=encode_payload({"title": "Hidden"}),
                status="pending",
                created_at=now,
            ),
            LocalRankRun(
                id="res-rank-own",
                tenant_id=user_id,
                channel_id="res-loc-1",
                keyword="coffee",
                grid_size=3,
                points=[
                    {"row": 0, "col": 0, "rank": 1, "found": True},
                ],
                competitors=[],
                status="done",
                created_at=now,
            ),
            LocalRankRun(
                id="res-rank-other",
                tenant_id=other_user_id,
                channel_id="res-loc-other",
                keyword="hidden",
                grid_size=3,
                points=[],
                competitors=[],
                status="done",
                created_at=now,
            ),
            LocationDailyMetric(
                id="res-gdm-own",
                user_id=user_id,
                channel_id="res-loc-1",
                date=now.date(),
                impressions_maps_desktop=12,
                call_clicks=2,
            ),
            LocationDailyMetric(
                id="res-gdm-other",
                user_id=other_user_id,
                channel_id="res-loc-other",
                date=now.date(),
                impressions_maps_desktop=999,
            ),
        ]
    )
    await db.commit()

    with _mcp_ctx(user_id, {"sayvors:read"}):
        facts = (await mcp.read_resource("sayvors://facts"))[0].content
        assert "Test Burgers" in facts
        locations = (await mcp.read_resource("sayvors://locations"))[0].content
        assert "Main Branch" in locations
        assert "Hidden Branch" not in locations

        approvals = json.loads(
            (await mcp.read_resource("sayvors://approvals"))[0].content
        )
        assert [item["id"] for item in approvals["items"]] == [
            "res-approval-own"
        ]
        assert approvals["items"][0]["title"] == "Reply to Sara"
        assert approvals["items"][0]["approval_url"].endswith(
            "/dashboard/approvals/res-approval-own"
        )

        rank = json.loads(
            (await mcp.read_resource("sayvors://rank-grid/latest"))[0].content
        )
        assert [item["id"] for item in rank["items"]] == ["res-rank-own"]
        assert rank["items"][0]["points"][0]["rank"] == 1
        assert rank["dashboard_url"].endswith("/dashboard/local-rank")

        perf = json.loads(
            (await mcp.read_resource("sayvors://guard/performance"))[0].content
        )
        assert perf["totals"]["impressions_maps"] == 12
        assert perf["totals"]["calls"] == 2


async def test_public_llms_txt_and_docs(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "PUBLIC_API_URL", "https://api.example")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.example")

    llms = client.get("/llms.txt")
    assert llms.status_code == 200, llms.text
    body = llms.text
    assert "https://api.example/api/v1/mcp" in body
    assert "Workspace MCP Auto Pilot" in body
    assert "Permissions for this new connection" in body
    assert "weekly_business_review" in body
    assert "sayvors://facts" in body
    alias = client.get("/api/v1/mcp/llms.txt")
    assert alias.status_code == 200
    assert alias.text == body

    docs = client.get("/api/v1/mcp/docs")
    assert docs.status_code == 200
    html = docs.text
    assert "Prompts, resources and skills" in html
    assert "weekly_business_review" in html
    assert "sayvors://skills" in html
    assert "One-click setup guides" in html
    assert "/llms.txt" in html


async def test_mcp_http_prompts_and_resources(db, user_id, monkeypatch):
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.main import app
    from app.modules.mcp_server.auth import new_token
    from app.modules.mcp_server.models import McpToken
    from app.modules.mcp_server.server import session_lifespan

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)
    raw, prefix, digest = new_token()
    db.add(
        McpToken(
            id="tok-resource-http",
            tenant_id=user_id,
            name="Prompts test",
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
        ) as async_client:

            async def rpc(
                method: str, params: dict | None = None, req_id: int = 1
            ):
                res = await async_client.post(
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

            prompts = await rpc("prompts/list", req_id=1)
            names = {item["name"] for item in prompts["result"]["prompts"]}
            assert {"weekly_business_review", "guard_restore_plan"} <= names

            resources = await rpc("resources/list", req_id=2)
            uris = {item["uri"] for item in resources["result"]["resources"]}
            assert {"sayvors://links", "sayvors://skills"} <= uris

            templates = await rpc("resources/templates/list", req_id=3)
            assert any(
                "sayvors://skills/" in item["uriTemplate"]
                for item in templates["result"]["resourceTemplates"]
            )

            prompt = await rpc(
                "prompts/get",
                {"name": "visibility_audit", "arguments": {}},
                req_id=4,
            )
            assert (
                "sayvors_google_performance"
                in prompt["result"]["messages"][0]["content"]["text"]
            )

            read = await rpc(
                "resources/read", {"uri": "sayvors://links"}, req_id=5
            )
            link_text = read["result"]["contents"][0]["text"]
            links = json.loads(link_text)
            assert "dashboard" in links
            assert "approvals" in links


async def test_mcp_smoke_script_help():
    repo_root = Path(__file__).resolve().parents[3]
    script = repo_root / "scripts" / "mcp_smoke.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--base-url" in proc.stdout
    assert "--token" in proc.stdout
